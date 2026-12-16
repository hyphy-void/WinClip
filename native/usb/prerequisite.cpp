// Installer only. No command takes a URL or runs an executable. NSIS invokes
// the verified installer from a newly created, admin-owned Program Files tree.
#include <windows.h>
#include <shlobj.h>
#include <winhttp.h>
#include <wintrust.h>
#include <softpub.h>

#include <filesystem>
#include <iostream>
#include <memory>
#include <stdexcept>
#include <string_view>
#include <vector>

namespace {
using std::filesystem::path;
using File = std::unique_ptr<void, decltype(&CloseHandle)>;
using Http = std::unique_ptr<void, decltype(&WinHttpCloseHandle)>;
constexpr wchar_t asset[] = L"/vadimgrn/usbip-win2/releases/download/v.0.9.8.1/USBip-0.9.8.1-x64.exe";
constexpr DWORD assetSize = 26083632;
constexpr char setupHash[] = "38cad6d4432b52d5bb9409d9ad03b72fdffc4ada4cd3a48fbeca1a2752a8518a";
constexpr char clientHash[] = "817da219fa153b4b37c3bc1aa8fcc63f33e046188c57cc3dd2c60a6ef0883c56";

void ensure(bool ok, const char *message) {
    if (!ok) throw std::runtime_error(message);
}

void verify(const path &name, std::string_view expected) {
    File file(CreateFileW(name.c_str(), GENERIC_READ, FILE_SHARE_READ, nullptr, OPEN_EXISTING,
                          FILE_FLAG_OPEN_REPARSE_POINT, nullptr), CloseHandle);
    BY_HANDLE_FILE_INFORMATION info{};
    ensure(file.get() != INVALID_HANDLE_VALUE && GetFileInformationByHandle(file.get(), &info) &&
           !(info.dwFileAttributes & FILE_ATTRIBUTE_REPARSE_POINT) && !info.nFileSizeHigh &&
           info.nFileSizeLow && info.nFileSizeLow <= assetSize, "Invalid USBip executable");
    std::vector<BYTE> bytes(info.nFileSizeLow);
    DWORD n = 0;
    ensure(ReadFile(file.get(), bytes.data(), info.nFileSizeLow, &n, nullptr) && n == bytes.size(),
           "Cannot read USBip executable");
    BYTE digest[32]{};
    DWORD size = sizeof(digest);
    ensure(CryptHashCertificate2(L"SHA256", 0, nullptr, bytes.data(), n, digest, &size) &&
           size == sizeof(digest), "SHA-256 unavailable");
    constexpr char hex[] = "0123456789abcdef";
    std::string hash;
    for (BYTE b : digest) {
        hash += hex[b >> 4];
        hash += hex[b & 15];
    }
    ensure(hash == expected, "Unexpected USBip SHA-256");
    WINTRUST_FILE_INFO subject{};
    subject.cbStruct = sizeof(subject);
    subject.pcwszFilePath = name.c_str();
    subject.hFile = file.get();
    WINTRUST_DATA trust{};
    trust.cbStruct = sizeof(trust);
    trust.dwUIChoice = WTD_UI_NONE;
    trust.dwUnionChoice = WTD_CHOICE_FILE;
    trust.pFile = &subject;
    trust.dwStateAction = WTD_STATEACTION_VERIFY;
    GUID policy = WINTRUST_ACTION_GENERIC_VERIFY_V2;
    const LONG status = WinVerifyTrust(nullptr, &policy, &trust);
    trust.dwStateAction = WTD_STATEACTION_CLOSE;
    WinVerifyTrust(nullptr, &policy, &trust);
    ensure(status == ERROR_SUCCESS, "USBip Authenticode verification failed");
}

bool registered(const wchar_t *key, HKEY root = HKEY_LOCAL_MACHINE, REGSAM view = 0) {
    HKEY h{};
    const auto rc = RegOpenKeyExW(root, key, 0, KEY_READ | view, &h);
    if (rc == ERROR_FILE_NOT_FOUND) return false;
    ensure(rc == ERROR_SUCCESS, "Cannot inspect USBip registry");
    RegCloseKey(h);
    return true;
}

int check() {
    wchar_t root[MAX_PATH]{};
    ensure(SUCCEEDED(SHGetFolderPathW(nullptr, CSIDL_PROGRAM_FILES, nullptr, SHGFP_TYPE_CURRENT, root)),
           "Cannot locate Program Files");
    const path dir = path(root) / L"USBip";
    const bool ude = registered(LR"(SYSTEM\CurrentControlSet\Services\usbip2_ude)");
    const bool filter = registered(LR"(SYSTEM\CurrentControlSet\Services\usbip2_filter)");
    constexpr auto uninstall =
        LR"(SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\{199505b0-b93d-4521-a8c7-897818e0205a}_is1)";
    const bool installed = registered(uninstall);
    const DWORD attr = GetFileAttributesW(dir.c_str());
    if (attr == INVALID_FILE_ATTRIBUTES && GetLastError() == ERROR_FILE_NOT_FOUND &&
        !ude && !filter && !installed && !registered(uninstall, HKEY_LOCAL_MACHINE, KEY_WOW64_32KEY) &&
        !registered(uninstall, HKEY_CURRENT_USER)) return 10;
    ensure(ude && filter && installed && !(attr & FILE_ATTRIBUTE_REPARSE_POINT),
           "Incomplete or nonstandard USBip installation");
    verify(dir / L"usbip.exe", clientHash);
    return 0;
}

void download() {
    Http session(WinHttpOpen(L"WinClip Setup", WINHTTP_ACCESS_TYPE_AUTOMATIC_PROXY, nullptr,
                             nullptr, 0), WinHttpCloseHandle);
    ensure(session && WinHttpSetTimeouts(session.get(), 15000, 15000, 30000, 30000),
           "Cannot initialize WinHTTP");
    Http host(WinHttpConnect(session.get(), L"github.com", INTERNET_DEFAULT_HTTPS_PORT, 0),
              WinHttpCloseHandle);
    ensure(host != nullptr, "Cannot connect to GitHub");
    Http request(WinHttpOpenRequest(host.get(), L"GET", asset, nullptr, nullptr, nullptr,
                                    WINHTTP_FLAG_SECURE), WinHttpCloseHandle);
    DWORD redirects = WINHTTP_OPTION_REDIRECT_POLICY_DISALLOW_HTTPS_TO_HTTP;
    ensure(request && WinHttpSetOption(request.get(), WINHTTP_OPTION_REDIRECT_POLICY,
                                       &redirects, sizeof(redirects)) &&
           WinHttpSendRequest(request.get(), nullptr, 0, nullptr, 0, 0, 0) &&
           WinHttpReceiveResponse(request.get(), nullptr), "USBip download failed");
    DWORD status = 0, size = sizeof(status);
    ensure(WinHttpQueryHeaders(request.get(), WINHTTP_QUERY_STATUS_CODE | WINHTTP_QUERY_FLAG_NUMBER,
                               nullptr, &status, &size, nullptr) && status == HTTP_STATUS_OK,
           "Unexpected HTTP response");
    wchar_t self[MAX_PATH]{};
    const auto count = GetModuleFileNameW(nullptr, self, ARRAYSIZE(self));
    ensure(count && count < ARRAYSIZE(self), "Cannot locate installer directory");
    const path output = path(self).parent_path() / L"USBip-Setup.exe";
    File file(CreateFileW(output.c_str(), GENERIC_WRITE, 0, nullptr, CREATE_NEW,
                          FILE_ATTRIBUTE_NORMAL, nullptr), CloseHandle);
    ensure(file.get() != INVALID_HANDLE_VALUE, "Cannot create USBip installer");
    try {
        DWORD total = 0;
        BYTE buffer[65536];
        for (;;) {
            DWORD read = 0, written = 0;
            ensure(WinHttpReadData(request.get(), buffer, sizeof(buffer), &read) != FALSE,
                   "USBip transfer interrupted");
            if (!read) break;
            ensure(read <= assetSize - total && WriteFile(file.get(), buffer, read, &written, nullptr) &&
                   written == read, "Cannot save USBip installer");
            total += read;
        }
        ensure(total == assetSize, "Incomplete USBip download");
        file.reset();
        verify(output, setupHash);
    } catch (...) {
        file.reset();
        DeleteFileW(output.c_str());
        throw;
    }
}
} // namespace

int wmain(int argc, wchar_t **argv) try {
    if (argc < 2) return ERROR_INVALID_PARAMETER;
    const std::wstring_view command(argv[1]);
    if (argc == 2 && command == L"check") return check();
    if (argc == 2 && command == L"download") download();
    else if (argc == 3 && command == L"verify") verify(argv[2], setupHash);
    else return ERROR_INVALID_PARAMETER;
    return 0;
} catch (const std::exception &e) {
    std::cerr << e.what() << '\n';
    return 1;
}
