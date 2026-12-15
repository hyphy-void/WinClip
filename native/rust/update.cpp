// Blocking work runs on a worker thread. No browser cookies, shell or external feed.
#include <windows.h>
#include <winhttp.h>
#include <QtCore/QCryptographicHash>
#include <QtCore/QDir>
#include <QtCore/QFile>
#include <QtCore/QJsonArray>
#include <QtCore/QJsonDocument>
#include <QtCore/QJsonObject>
#include <QtCore/QTemporaryDir>
#include <QtCore/QVersionNumber>
#include <memory>
#include <stdexcept>

namespace {
using Http = std::unique_ptr<void, decltype(&WinHttpCloseHandle)>;
void require(bool ok) {
    if (!ok) throw std::runtime_error("update validation failed");
}
QByteArray get(const wchar_t *host, const QString &path, qsizetype limit) {
    Http session(WinHttpOpen(L"WinClip-Updater", WINHTTP_ACCESS_TYPE_AUTOMATIC_PROXY,
                             nullptr, nullptr, 0), WinHttpCloseHandle);
    require(session && WinHttpSetTimeouts(session.get(), 10000, 10000, 20000, 30000));
    Http connection(WinHttpConnect(session.get(), host, INTERNET_DEFAULT_HTTPS_PORT, 0), WinHttpCloseHandle);
    require(connection != nullptr);
    Http request(WinHttpOpenRequest(connection.get(), L"GET", path.toStdWString().c_str(),
                                    nullptr, nullptr, nullptr, WINHTTP_FLAG_SECURE), WinHttpCloseHandle);
    DWORD disable = WINHTTP_DISABLE_COOKIES | WINHTTP_DISABLE_AUTHENTICATION;
    DWORD redirect = WINHTTP_OPTION_REDIRECT_POLICY_DISALLOW_HTTPS_TO_HTTP;
    require(request && WinHttpSetOption(request.get(), WINHTTP_OPTION_DISABLE_FEATURE, &disable, sizeof(disable))
            && WinHttpSetOption(request.get(), WINHTTP_OPTION_REDIRECT_POLICY, &redirect, sizeof(redirect)));
    require(WinHttpSendRequest(request.get(), nullptr, 0, nullptr, 0, 0, 0)
            && WinHttpReceiveResponse(request.get(), nullptr));
    DWORD status = 0, size = sizeof(status);
    require(WinHttpQueryHeaders(request.get(), WINHTTP_QUERY_STATUS_CODE | WINHTTP_QUERY_FLAG_NUMBER,
                                nullptr, &status, &size, nullptr) && status == 200);
    QByteArray body;
    char buffer[32768];
    for (;;) {
        DWORD n = 0;
        require(WinHttpReadData(request.get(), buffer, sizeof(buffer), &n));
        if (!n) return body;
        require(body.size() + n <= limit);
        body.append(buffer, n);
    }
}

struct Asset {
    QString tag, path;
    QByteArray hash;
    qint64 size = 0;
};
Asset parse(const QJsonObject &release, const QString &current) {
    require(release["draft"].isBool() && !release["draft"].toBool()
            && release["prerelease"].isBool() && !release["prerelease"].toBool());
    const auto tag = release["tag_name"].toString();
    const auto version = QVersionNumber::fromString(tag.mid(1));
    require(version.segmentCount() == 3 && "v" + version.toString() == tag);
    for (int i : version.segments()) require(i >= 0 && i <= 65535);
    if (version <= QVersionNumber::fromString(current)) return {};
    const QString name = "WinClip-Setup.exe";
    const QString path = "/hyphy-void/WinClip/releases/download/" + tag + "/" + name;
    Asset asset;
    for (const auto &entry : release["assets"].toArray()) {
        const auto item = entry.toObject();
        if (item["name"].toString() != name) continue;
        require(asset.tag.isEmpty() && item["state"].toString() == "uploaded"
                && item["browser_download_url"].toString() == "https://github.com" + path);
        const auto digest = item["digest"].toString().toLatin1();
        const auto hash = QByteArray::fromHex(digest.mid(7));
        const auto size = item["size"].toInteger();
        require(hash.size() == 32 && "sha256:" + hash.toHex() == digest
                && size > 0 && size <= 128 * 1024 * 1024);
        asset = {tag, path, hash, size};
    }
    require(!asset.tag.isEmpty());
    return asset;
}
bool verified(const Asset &asset, const QByteArray &bytes) {
    return bytes.size() == asset.size &&
           QCryptographicHash::hash(bytes, QCryptographicHash::Sha256) == asset.hash;
}
void install(const Asset &asset, const QString &portable) {
    const auto bytes = get(L"github.com", asset.path, asset.size);
    require(verified(asset, bytes));
    QTemporaryDir temp(QDir::tempPath() + "/WinClip-XXXXXX");
    require(temp.isValid());
    const auto file = QDir::toNativeSeparators(temp.filePath("WinClip-Setup.exe"));
    QFile out(file);
    require(out.open(QIODevice::WriteOnly | QIODevice::NewOnly)
            && out.write(bytes) == bytes.size() && out.flush());
    out.close();
    // Hold the validated file against writes/deletion through process creation.
    const auto exe = file.toStdWString();
    HANDLE raw = CreateFileW(exe.c_str(), GENERIC_READ, FILE_SHARE_READ, nullptr, OPEN_EXISTING,
                             FILE_FLAG_OPEN_REPARSE_POINT, nullptr);
    require(raw != INVALID_HANDLE_VALUE);
    std::unique_ptr<void, decltype(&CloseHandle)> locked(raw, CloseHandle);
    QFile check(file);
    require(check.open(QIODevice::ReadOnly) && verified(asset, check.read(asset.size + 1)));
    check.close();
    auto command = L"\"" + exe + L"\"";
    if (!portable.isEmpty())
        command += L" /S /PORTABLE /D=" + portable.toStdWString();
    STARTUPINFOW si{sizeof(si)};
    PROCESS_INFORMATION pi{};
    require(CreateProcessW(exe.c_str(), command.data(), nullptr, nullptr, FALSE, 0, nullptr,
                           temp.path().toStdWString().c_str(), &si, &pi));
    CloseHandle(pi.hThread);
    CloseHandle(pi.hProcess);
    // NSIS must be able to reopen its own image after WinClip exits.
    temp.setAutoRemove(false);
}
}

extern "C" int check_update(bool manual, const wchar_t *destination) noexcept {
    bool confirmed = false;
    try {
        const auto portable = destination ? QString::fromWCharArray(destination) : QString();
        const auto json = get(L"api.github.com", "/repos/hyphy-void/WinClip/releases/latest", 1024 * 1024);
        const auto asset = parse(QJsonDocument::fromJson(json).object(), WINCLIP_VERSION);
        if (asset.tag.isEmpty()) {
            if (manual && !destination)
                MessageBoxW(nullptr, L"当前已是最新版本。", L"WinClip", MB_OK | MB_ICONINFORMATION);
            return 0;
        }
        if (!destination) {
            const auto question = QStringLiteral("发现 WinClip %1，当前为 v%2。\n\n现在从 GitHub 下载、校验并打开安装向导吗？安装时会中断播放并请求管理员授权。驱动尚未签名。")
                .arg(asset.tag, WINCLIP_VERSION).toStdWString();
            if (MessageBoxW(nullptr, question.c_str(), L"WinClip", MB_YESNO | MB_DEFBUTTON2 | MB_ICONQUESTION) != IDYES)
                return 0;
        }
        confirmed = true;
        install(asset, portable);
        return 1;
    } catch (...) {
        return confirmed ? -2 : -1;
    }
}

extern "C" bool update_self_test() noexcept {
    try {
        const QByteArray bytes("sample");
        QJsonObject item{{"name", "WinClip-Setup.exe"}, {"state", "uploaded"}, {"size", bytes.size()},
            {"digest", QString("sha256:") + QCryptographicHash::hash(bytes, QCryptographicHash::Sha256).toHex()},
            {"browser_download_url", "https://github.com/hyphy-void/WinClip/releases/download/v0.1.10/WinClip-Setup.exe"}};
        QJsonObject data{{"tag_name", "v0.1.10"}, {"draft", false}, {"prerelease", false}, {"assets", QJsonArray{item}}};
        const auto asset = parse(data, "0.1.9");
        require(verified(asset, bytes) && !verified(asset, "tamper") && !verified(asset, "cut"));
        require(parse(data, "0.1.10").tag.isEmpty() && parse(data, "1.0.0").tag.isEmpty());
        auto rejects = [](const QJsonObject &input) {
            try { parse(input, "0.1.9"); } catch (...) { return true; }
            return false;
        };
        for (const auto key : {"draft", "prerelease"}) {
            auto copy = data;
            copy[key] = true;
            require(rejects(copy));
        }
        for (const auto key : {"browser_download_url", "digest", "size", "state"}) {
            auto copy = item;
            copy.remove(key);
            data["assets"] = QJsonArray{copy};
            require(rejects(data));
        }
        data["assets"] = QJsonArray{item, item};
        require(rejects(data));
        data["assets"] = QJsonArray{item};
        data["tag_name"] = "v0.1.10-rc";
        require(rejects(data));
        return true;
    } catch (...) { return false; }
}
