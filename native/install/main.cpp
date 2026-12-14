// Instance-scoped installation. Never use UpdateDriverForPlugAndPlayDevices:
// multiple paired headsets may share the same Bluetooth Audio Sink ID.
#include <windows.h>
#include <shlobj.h>
#include <setupapi.h>
#include <newdev.h>
#include <cfgmgr32.h>
#include <initguid.h>
#include <devguid.h>
#include <devpkey.h>
#include <bcrypt.h>

#include <algorithm>
#include <filesystem>
#include <iostream>
#include <fstream>
#include <string>
#include <vector>
#include "repair_task.h"

namespace fs = std::filesystem;
using std::wstring;
constexpr wchar_t sink[] = L"BTHENUM\\{0000110b-0000-1000-8000-00805f9b34fb}";
constexpr wchar_t audio[] = L"ROOT\\L2hcAudio";
constexpr wchar_t original[] = L"microsoft_bluetooth_a2dp_src.inf";
constexpr wchar_t originalSection[] = L"BthA2dpSrc";

struct Failure {
    wstring message;
    DWORD code;
};
[[noreturn]] void fail(const wstring &text, DWORD error = GetLastError()) {
    throw Failure{text, error};
}
void require(bool ok, const wstring &text) {
    if (!ok)
        fail(text, ERROR_INVALID_DATA);
}
bool equal(const wstring &a, const wstring &b) { return _wcsicmp(a.c_str(), b.c_str()) == 0; }
bool starts(const wstring &s, const wstring &prefix) {
    return s.size() >= prefix.size() && _wcsnicmp(s.c_str(), prefix.c_str(), prefix.size()) == 0;
}

struct Devices {
    HDEVINFO set;
    explicit Devices(HDEVINFO h) : set(h) {
        if (set == INVALID_HANDLE_VALUE)
            fail(L"Cannot open the device list");
    }
    Devices(const Devices &) = delete;
    Devices &operator=(const Devices &) = delete;
    ~Devices() { SetupDiDestroyDeviceInfoList(set); }
};

struct Device {
    HDEVINFO set;
    SP_DEVINFO_DATA dev{};
    explicit Device(HDEVINFO h) : set(h) { dev.cbSize = sizeof(dev); }
    wstring id() {
        wchar_t text[MAX_DEVICE_ID_LEN]{};
        if (!SetupDiGetDeviceInstanceId(set, &dev, text, ARRAYSIZE(text), nullptr))
            fail(L"Cannot get device instance ID");
        return text;
    }
    std::vector<wstring> values(const DEVPROPKEY &key) {
        DEVPROPTYPE type = 0;
        DWORD size = 0;
        if (!SetupDiGetDeviceProperty(set, &dev, &key, &type, nullptr, 0, &size, 0)) {
            const auto error = GetLastError();
            if (error == ERROR_NOT_FOUND)
                return {};
            if (error != ERROR_INSUFFICIENT_BUFFER)
                fail(L"Cannot query PnP property", error);
        }
        std::vector<wchar_t> buf(size / sizeof(wchar_t) + 2);
        if (!SetupDiGetDeviceProperty(set, &dev, &key, &type, reinterpret_cast<PBYTE>(buf.data()), size,
                                      nullptr, 0))
            fail(L"Cannot read PnP property");
        require(type == DEVPROP_TYPE_STRING || type == DEVPROP_TYPE_STRING_LIST,
                L"Unexpected PnP property type");
        std::vector<wstring> result;
        for (auto p = buf.data(); *p; p += wcslen(p) + 1)
            result.emplace_back(p);
        return result;
    }
    wstring value(const DEVPROPKEY &key) {
        auto vals = values(key);
        return vals.empty() ? L"" : vals.front();
    }
    bool matches(const DEVPROPKEY &key, const wstring &target) {
        auto vals = values(key);
        return std::any_of(vals.begin(), vals.end(), [&](const auto &v) { return equal(v, target); });
    }
    bool rootAudio() { return starts(id(), L"ROOT\\") && matches(DEVPKEY_Device_HardwareIds, audio); }
    bool audioSink() {
        return starts(id(), sink) && (matches(DEVPKEY_Device_CompatibleIds, sink) ||
                                      matches(DEVPKEY_Device_HardwareIds, sink));
    }
    void openExact(const wstring &target) {
        require(!target.empty() && target.find_first_of(L"*?") == wstring::npos,
                L"Use one complete, non-wildcard instance ID from list");
        if (!SetupDiOpenDeviceInfo(set, target.c_str(), nullptr, 0, &dev))
            fail(L"Cannot open the specified instance");
        require(equal(id(), target) && IsEqualGUID(dev.ClassGuid, GUID_DEVCLASS_MEDIA),
                L"Unexpected device instance or setup class");
    }
    void present() {
        DEVINST instance;
        auto path = id();
        if (CM_Locate_DevNode(&instance, path.data(), CM_LOCATE_DEVNODE_NORMAL) != CR_SUCCESS)
            fail(L"The selected device is not present", ERROR_NO_SUCH_DEVICE);
    }
};

bool supportedSink(const wstring &name, const wstring &service, const wstring &path,
                   const wstring &section) {
    return equal(name, L"HUAWEI FreeClip 2") && equal(service, L"BthA2dp") && equal(path, original) &&
           equal(section, originalSection);
}
bool canInstall(Device &d) {
    return d.audioSink() &&
           supportedSink(d.value(DEVPKEY_Device_FriendlyName), d.value(DEVPKEY_Device_Service),
                         d.value(DEVPKEY_Device_DriverInfPath),
                         d.value(DEVPKEY_Device_DriverInfSection));
}

struct Inventory {
    std::vector<wstring> stock, active, endpoints;
};
void enumerate(bool checkForExistingRoot = false, Inventory *found = nullptr) {
    Devices devices(SetupDiGetClassDevs(&GUID_DEVCLASS_MEDIA, nullptr, nullptr, 0));
    Device d(devices.set);
    for (DWORD i = 0;; ++i) {
        if (!SetupDiEnumDeviceInfo(devices.set, i, &d.dev)) {
            if (GetLastError() == ERROR_NO_MORE_ITEMS)
                break;
            fail(L"Cannot enumerate devices");
        }
        const bool isRoot = d.rootAudio();
        if (checkForExistingRoot) {
            require(!isRoot, L"L2HC Audio already registered. Refusing to create a duplicate.");
            continue;
        }
        if (!isRoot && !d.audioSink())
            continue;
        const auto service = d.value(DEVPKEY_Device_Service);
        if (!isRoot && !canInstall(d) && !equal(service, L"L2hcBth"))
            continue;
        auto path = d.id();
        DEVINST instance;
        const bool attached =
            CM_Locate_DevNode(&instance, path.data(), CM_LOCATE_DEVNODE_NORMAL) == CR_SUCCESS;
        if (found) {
            if (isRoot)
                found->endpoints.push_back(path);
            else if (equal(service, L"L2hcBth"))
                found->active.push_back(path);
            else if (attached)
                found->stock.push_back(path);
            continue;
        }
        std::wcout << (attached ? L"present " : L"offline ") << service << L" \"" << path << L"\"\n";
    }
}

// Match the exact unsigned files produced alongside this helper.
void checkHash(const fs::path &path, const char *expected) {
    std::ifstream input(path, std::ios::binary | std::ios::ate);
    const auto size = input.tellg();
    require(size > 0 && size <= 16 * 1024 * 1024, L"Missing or invalid " + path.wstring());
    std::vector<BYTE> bytes(static_cast<size_t>(size));
    if (!input.seekg(0).read(reinterpret_cast<char *>(bytes.data()), size))
        fail(L"Cannot read " + path.wstring(), ERROR_READ_FAULT);
    BYTE digest[32]{};
    require(BCryptHash(BCRYPT_SHA256_ALG_HANDLE, nullptr, 0, bytes.data(),
                       static_cast<ULONG>(bytes.size()), digest, sizeof(digest)) == 0,
            L"SHA-256 failed");
    constexpr char hex[] = "0123456789abcdef";
    std::string hash;
    for (BYTE byte : digest) {
        hash += hex[byte >> 4];
        hash += hex[byte & 15];
    }
    require(hash == expected, L"Driver file mismatch: " + path.wstring());
}

fs::path systemInf() {
    wchar_t windows[MAX_PATH]{};
    auto length = GetSystemWindowsDirectory(windows, ARRAYSIZE(windows));
    require(length && length < ARRAYSIZE(windows), L"Cannot locate Windows");
    return fs::path(windows) / L"INF" / original;
}

struct Package {
    fs::path base;
    wstring stem;
    const char *infHash, *sysHash, *catHash;
    fs::path file(const wstring &suffix) const { return base / (stem + suffix); }
    void check() const {
        checkHash(file(L".inf"), infHash);
        checkHash(file(L".sys"), sysHash);
        checkHash(file(L".cat"), catHash);
        std::wcout << stem << L": SHA-256 OK\n";
    }
    fs::path stage() const {
        wchar_t published[MAX_PATH]{};
        if (!SetupCopyOEMInf(file(L".inf").c_str(), nullptr, SPOST_PATH, 0, published,
                             ARRAYSIZE(published), nullptr, nullptr))
            fail(L"Cannot stage driver package");
        return published;
    }
};

SP_DRVINFO_DATA findDriver(Device &d, const fs::path &inf, const wstring &section) {
    SP_DEVINSTALL_PARAMS params{};
    params.cbSize = sizeof(params);
    if (!SetupDiGetDeviceInstallParams(d.set, &d.dev, &params))
        fail(L"Cannot get install parameters");
    params.Flags |= DI_ENUMSINGLEINF | DI_QUIETINSTALL;
    require(inf.native().size() < ARRAYSIZE(params.DriverPath), L"INF path is too long");
    wcscpy_s(params.DriverPath, inf.c_str());
    if (!SetupDiSetDeviceInstallParams(d.set, &d.dev, &params))
        fail(L"Cannot select exact INF");
    if (!SetupDiBuildDriverInfoList(d.set, &d.dev, SPDIT_COMPATDRIVER))
        fail(L"Cannot enumerate compatible drivers");
    SP_DRVINFO_DATA driver{};
    driver.cbSize = sizeof(driver);
    if (!SetupDiEnumDriverInfo(d.set, &d.dev, SPDIT_COMPATDRIVER, 0, &driver))
        fail(L"No matching driver in " + inf.wstring());
    SP_DRVINFO_DETAIL_DATA detail{};
    detail.cbSize = sizeof(detail);
    // The trailing multi-string of compatible IDs is not needed.
    if (!SetupDiGetDriverInfoDetail(d.set, &d.dev, &driver, &detail, sizeof(detail), nullptr) &&
        GetLastError() != ERROR_INSUFFICIENT_BUFFER)
        fail(L"Cannot read matching driver");
    require(equal(detail.SectionName, section), L"Unexpected INF section");
    return driver;
}

bool bind(Device &d, SP_DRVINFO_DATA &driver, const wstring &service) {
    BOOL reboot = FALSE;
    if (!DiInstallDevice(nullptr, d.set, &d.dev, &driver, DIIDFLAG_NOFINISHINSTALLUI, &reboot))
        fail(L"DiInstallDevice failed");
    if (!reboot) {
        auto target = d.id();
        for (int attempt = 0; attempt < 40; ++attempt) {
            DEVINST node;
            ULONG status = 0, problem = 0;
            if (CM_Locate_DevNode(&node, target.data(), CM_LOCATE_DEVNODE_NORMAL) == CR_SUCCESS &&
                CM_Get_DevNode_Status(&status, &problem, node, 0) == CR_SUCCESS &&
                (status & DN_STARTED) && !(status & DN_HAS_PROBLEM) &&
                equal(d.value(DEVPKEY_Device_Service), service))
                return false;
            Sleep(125);
        }
        fail(L"Expected device service did not start", ERROR_NOT_READY);
    }
    return !!reboot;
}
bool removeDevice(Device &d) {
    BOOL reboot = FALSE;
    if (!DiUninstallDevice(nullptr, d.set, &d.dev, 0, &reboot))
        fail(L"Cannot remove selected audio endpoint");
    return !!reboot;
}
bool installAudio(const Package &pkg) {
    enumerate(true);
    const auto inf = pkg.stage();
    Devices list(SetupDiCreateDeviceInfoList(&GUID_DEVCLASS_MEDIA, nullptr));
    Device d(list.set);
    if (!SetupDiCreateDeviceInfo(list.set, L"MEDIA", &GUID_DEVCLASS_MEDIA, L"L2HC Audio", nullptr,
                                 DICD_GENERATE_ID, &d.dev))
        fail(L"Cannot create audio instance");
    const wchar_t ids[] = L"ROOT\\L2hcAudio\0";
    if (!SetupDiSetDeviceRegistryProperty(list.set, &d.dev, SPDRP_HARDWAREID,
                                          reinterpret_cast<const BYTE *>(ids), sizeof(ids)))
        fail(L"Cannot set root hardware ID");
    if (!SetupDiCallClassInstaller(DIF_REGISTERDEVICE, list.set, &d.dev))
        fail(L"Cannot register audio endpoint");
    try {
        std::wcout << L"Registered " << d.id() << L"\n";
        auto driver = findDriver(d, inf, L"L2hc");
        return bind(d, driver, L"L2hcAudio");
    } catch (...) {
        removeDevice(d);
        throw;
    }
}

bool restore(Device &d) {
    SetupDiDestroyDriverInfoList(d.set, &d.dev, SPDIT_COMPATDRIVER);
    auto driver = findDriver(d, systemInf(), originalSection);
    return bind(d, driver, L"BthA2dp");
}

bool change(const wstring &verb, const wstring &target, const Package &bth) {
    Devices list(SetupDiCreateDeviceInfoList(&GUID_DEVCLASS_MEDIA, nullptr));
    Device d(list.set);
    d.openExact(target);
    if (verb == L"remove-audio") {
        require(d.rootAudio() && equal(d.value(DEVPKEY_Device_Service), L"L2hcAudio"),
                L"Only an L2HC Audio root instance may be removed");
        return removeDevice(d);
    }
    d.present();
    require(d.audioSink(), L"Expected a Bluetooth Audio Sink instance");
    if (verb == L"restore-bth") {
        require(equal(d.value(DEVPKEY_Device_Service), L"L2hcBth"), L"Selected driver is not L2hcBth");
        return restore(d);
    }
    require(verb == L"install-bth" && canInstall(d), L"Expected a stock FreeClip 2 Audio Sink");
    // Do not replace the selected driver until the exact stock package can
    // be located and enumerated against this child PDO.
    findDriver(d, systemInf(), originalSection);
    if (!SetupDiDestroyDriverInfoList(d.set, &d.dev, SPDIT_COMPATDRIVER))
        fail(L"Cannot release rollback candidate");
    const auto staged = bth.stage();
    auto driver = findDriver(d, staged, L"Profile");
    try {
        return bind(d, driver, L"L2hcBth");
    } catch (...) {
        std::wcerr << L"Install failed. Attempting to restore stock A2DP.\n";
        if (restore(d))
            std::wcerr << L"Restart required for recovery.\n";
        throw;
    }
}
int targetStatus(const Inventory &devices) {
    if (devices.active.size() > 1 || devices.endpoints.size() > 1 ||
        (devices.active.empty() && devices.stock.size() > 1))
        return ERROR_DUP_NAME;
    if (devices.active.empty() && devices.stock.empty())
        return ERROR_NOT_FOUND;
    return 0;
}

wstring address(const wstring &id) {
    const auto pos = id.rfind(L'&');
    if (pos == wstring::npos || id.size() <= pos + 13 || id[pos + 13] != L'_')
        return {};
    const auto value = id.substr(pos + 1, 12);
    return value.find_first_not_of(L"0123456789abcdefABCDEF") == wstring::npos ? value : L"";
}

int selectTarget(Inventory &devices, const wstring &selected) {
    if (!selected.empty()) {
        if (!devices.active.empty()) {
            if (devices.active.size() != 1 || !equal(address(devices.active.front()), selected))
                return ERROR_NOT_FOUND;
        } else {
            auto &ids = devices.stock;
            ids.erase(std::remove_if(ids.begin(), ids.end(), [&](const auto &id) {
                return !equal(address(id), selected);
            }), ids.end());
        }
    }
    return targetStatus(devices);
}

int preflight(const Package &bth, const Package &endpoint, const wstring &selected) {
    Inventory devices;
    enumerate(false, &devices);
    if (int code = selectTarget(devices, selected))
        return code;
    if (devices.active.empty()) {
        Devices list(SetupDiCreateDeviceInfoList(&GUID_DEVCLASS_MEDIA, nullptr));
        Device d(list.set);
        d.openExact(devices.stock.front());
        d.present();
        findDriver(d, systemInf(), originalSection);
    }
    try {
        bth.check();
        endpoint.check();
    } catch (const Failure &e) {
        std::wcerr << e.message << L" (0x" << std::hex << e.code << L")\n";
        return ERROR_INVALID_IMAGE_HASH;
    }
    return 0;
}

// Only manage one unambiguous FreeClip and the matching root endpoint.
int manage(bool install, const Package &bth, const Package &endpoint, const wstring &selected) {
    Inventory devices;
    enumerate(false, &devices);
    if (devices.active.size() > 1 || devices.endpoints.size() > 1)
        return ERROR_DUP_NAME;
    if (!install && devices.active.empty() && devices.endpoints.empty())
        return 0;
    if (!IsUserAnAdmin())
        return ERROR_ELEVATION_REQUIRED;
    if (!install) {
        if (!devices.active.empty() && change(L"restore-bth", devices.active.front(), bth))
            return ERROR_SUCCESS_REBOOT_REQUIRED;
        if (!devices.endpoints.empty() && change(L"remove-audio", devices.endpoints.front(), endpoint))
            return ERROR_SUCCESS_REBOOT_REQUIRED;
        return 0;
    }
    if (int code = selectTarget(devices, selected))
        return code;
    if (devices.active.empty()) bth.check();
    if (devices.endpoints.empty()) endpoint.check();
    const bool create = devices.endpoints.empty();
    if (create && installAudio(endpoint))
        return ERROR_SUCCESS_REBOOT_REQUIRED;
    try {
        if (devices.active.empty() && change(L"install-bth", devices.stock.front(), bth))
            return ERROR_SUCCESS_REBOOT_REQUIRED;
    } catch (...) {
        if (create) {
            Inventory after;
            enumerate(false, &after);
            if (after.endpoints.size() == 1)
                change(L"remove-audio", after.endpoints.front(), endpoint);
        }
        throw;
    }
    return 0;
}

void selfTest() {
    Inventory picks{{L"dev&0123456789AB_C0", L"dev&ABCDEF012345_C0"}, {}, {}};
    require(selectTarget(picks, L"ABCDEF012345") == 0 && picks.stock.size() == 1 &&
                picks.stock.front() == L"dev&ABCDEF012345_C0", L"Wrong device selected");
    require(selectTarget(picks, L"0123456789AB") == ERROR_NOT_FOUND, L"Stale selection");
    require(targetStatus({}) == ERROR_NOT_FOUND, L"No target accepted");
    require(targetStatus({{L"a", L"b"}, {}, {}}) == ERROR_DUP_NAME, L"Ambiguous target accepted");
    require(targetStatus({{}, {L"a"}, {L"ep"}}) == 0, L"Repair rejected");
    require(supportedSink(L"HUAWEI FreeClip 2", L"BthA2dp", original, originalSection),
            L"Target rejected");
    require(!supportedSink(L"Bose QuietComfort 45", L"BthA2dp", original, originalSection),
            L"Unrelated sink accepted");
    require(!supportedSink(L"HUAWEI FreeClip 2", L"BthA2dp", L"oem9.inf", originalSection),
            L"Unknown INF accepted");
    require(!supportedSink(L"HUAWEI FreeClip 2", L"BthHfEnum", original, originalSection),
            L"Wrong service accepted");
    require(!supportedSink(L"HUAWEI FreeClip 2", L"BthA2dp", original, L"Another"),
            L"Wrong section accepted");
}

int wmain(int argc, wchar_t **argv) try {
    const wstring verb = argc > 1 ? argv[1] : L"list";
    if (argc == 2 && (verb == L"validate-repair" || verb == L"check-repair" || verb == L"run-repair")) {
        const auto hr = repairTask(verb == L"validate-repair" ? RepairTask::Validate :
                                   verb == L"check-repair" ? RepairTask::Check : RepairTask::Run);
        if (FAILED(hr))
            fail(L"Audio repair task unavailable", static_cast<DWORD>(hr));
        return 0;
    }
    if (argc == 2 && verb == L"targets") {
        Inventory devices;
        enumerate(false, &devices);
        for (const auto &id : devices.active.empty() ? devices.stock : devices.active) {
            const auto value = address(id);
            if (!value.empty()) std::wcout << value << L"|";
        }
        return 0;
    }
    if (argc <= 2 && verb == L"list") {
        enumerate();
        return 0;
    }
    if (argc == 2 && verb == L"self-test") {
        selfTest();
        return 0;
    }
    if (argc == 3 && verb == L"check-bth") {
        Devices list(SetupDiCreateDeviceInfoList(&GUID_DEVCLASS_MEDIA, nullptr));
        Device d(list.set);
        d.openExact(argv[2]);
        d.present();
        require(canInstall(d), L"Expected a stock FreeClip 2 Audio Sink");
        findDriver(d, systemInf(), originalSection);
        std::wcout << L"Exact FreeClip 2 instance and stock rollback candidate verified\n";
        return 0;
    }
    wchar_t filename[MAX_PATH]{};
    const auto length = GetModuleFileName(nullptr, filename, ARRAYSIZE(filename));
    require(length && length < ARRAYSIZE(filename), L"Cannot resolve executable location");
    const auto build = fs::path(filename).parent_path().parent_path().parent_path();
    const Package bth{build / L"native" / L"bth" / L"package", L"L2hcBth",
                      L2hcBth_inf, L2hcBth_sys, L2hcBth_cat};
    const Package endpoint{build / L"audio" / L"package", L"L2hcAudio",
                           L2hcAudio_inf, L2hcAudio_sys, L2hcAudio_cat};
    const wstring selected = argc == 3 ? argv[2] : L"";
    if ((argc == 2 || argc == 3) && verb == L"preflight")
        return preflight(bth, endpoint, selected);
    if ((argc == 2 && verb == L"revert") ||
        ((argc == 2 || argc == 3) && (verb == L"deploy" || verb == L"deploy-player"))) {
        const bool install = verb != L"revert";
        const int code = manage(install, bth, endpoint, selected);
        if (code != 0 && code != ERROR_SUCCESS_REBOOT_REQUIRED)
            return code;
        if (verb == L"deploy-player" || !install) {
            const auto hr = repairTask(install ? RepairTask::Install : RepairTask::Remove);
            if (FAILED(hr)) {
                std::wcerr << L"Audio repair task: 0x" << std::hex << hr << L"\n";
                if (!install)
                    return static_cast<int>(hr);
                // The drivers are usable even if task scheduling is restricted.
                if (!code)
                    return 0x20000001;
            }
        }
        return code;
    }
    if (argc == 2 && verb == L"check") {
        bth.check();
        endpoint.check();
        return 0;
    }
    const bool add = verb == L"install-audio" && argc == 2;
    if (!(add || (argc == 3 &&
                  (verb == L"install-bth" || verb == L"restore-bth" || verb == L"remove-audio")))) {
        std::wcerr << L"l2hc-install [list|preflight|deploy|revert|check|check-bth ID|install-audio|remove-audio ID|install-bth ID|restore-bth ID]\n";
        return 2;
    }
    if (add)
        endpoint.check();
    if (verb == L"install-bth")
        bth.check();
    if (!IsUserAnAdmin())
        fail(L"Explicit installation or rollback needs an elevated terminal", ERROR_ELEVATION_REQUIRED);
    const bool reboot = add ? installAudio(endpoint) : change(verb, argv[2], bth);
    std::wcout << (reboot ? L"Restart required\n" : L"Completed\n");
    return reboot ? ERROR_SUCCESS_REBOOT_REQUIRED : 0;
} catch (const Failure &error) {
    std::wcerr << error.message << L" (0x" << std::hex << error.code << L")\n";
    return 1;
} catch (const std::exception &error) {
    std::cerr << error.what() << '\n';
    return 1;
}
