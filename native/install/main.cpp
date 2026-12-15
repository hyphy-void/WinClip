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
#include <sddl.h>
#include <memory>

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
        require(type == DEVPROP_TYPE_STRING || type == DEVPROP_TYPE_STRING_LIST ||
                type == DEVPROP_TYPE_SECURITY_DESCRIPTOR_STRING,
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
std::string fileHash(const fs::path &path) {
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
    return hash;
}
void checkHash(const fs::path &path, const char *expected) {
    require(fileHash(path) == expected, L"Driver file mismatch: " + path.wstring());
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

// Profile.NT.HW writes an instance property. DiInstallDevice replaces the
// driver, but the stock INF doesn't remove that property. Recognize only
// our own value (Windows can reorder the GR/GW rights on serialization).
bool ownsTransportSecurity(const wstring &sddl) {
    return sddl == L"D:P(A;;GA;;;SY)(A;;GA;;;BA)(A;;GRGW;;;IU)" ||
           sddl == L"D:P(A;;GA;;;SY)(A;;GA;;;BA)(A;;GWGR;;;IU)";
}

void checkStockSecurity(Device &d) {
    const auto policy = d.value(DEVPKEY_Device_SecuritySDS);
    require(policy.empty() || ownsTransportSecurity(policy),
            L"Refusing to overwrite an existing third-party device policy");
}

bool restore(Device &d) {
    SetupDiDestroyDriverInfoList(d.set, &d.dev, SPDIT_COMPATDRIVER);
    auto driver = findDriver(d, systemInf(), originalSection);
    const bool clear = ownsTransportSecurity(d.value(DEVPKEY_Device_SecuritySDS));
    if (clear && !SetupDiSetDeviceRegistryPropertyW(d.set, &d.dev, SPDRP_SECURITY, nullptr, 0))
        fail(L"Cannot restore default audio device permissions");
    try {
        return bind(d, driver, L"BthA2dp");
    } catch (...) {
        // Preserve the transport permissions if rebinding failed before
        // the stock driver took over.
        if (clear && equal(d.value(DEVPKEY_Device_Service), L"L2hcBth") &&
            d.value(DEVPKEY_Device_SecuritySDS).empty()) {
            constexpr wchar_t policy[] = L"D:P(A;;GA;;;SY)(A;;GA;;;BA)(A;;GRGW;;;IU)";
            if (!SetupDiSetDeviceRegistryPropertyW(d.set, &d.dev, SPDRP_SECURITY_SDS,
                    reinterpret_cast<const BYTE *>(policy), sizeof(policy)))
                fail(L"Cannot roll back transport permissions");
        }
        throw;
    }
}

bool change(const wstring &verb, const wstring &target, const Package &bth, const fs::path &published = {}) {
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
    checkStockSecurity(d);
    // Do not replace the selected driver until the exact stock package can
    // be located and enumerated against this child PDO.
    findDriver(d, systemInf(), originalSection);
    if (!SetupDiDestroyDriverInfoList(d.set, &d.dev, SPDIT_COMPATDRIVER))
        fail(L"Cannot release rollback candidate");
    const auto staged = published.empty() ? bth.stage() : published;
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
        checkStockSecurity(d);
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
int manage(bool install, const Package &bth, const Package &endpoint, const wstring &selected,
           const fs::path &cached = {}) {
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
        if (devices.active.empty() && change(L"install-bth", devices.stock.front(), bth, cached))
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

fs::path sessionDirectory() {
    wchar_t base[MAX_PATH]{};
    require(SUCCEEDED(SHGetFolderPathW(nullptr, CSIDL_PROGRAM_FILES, nullptr, SHGFP_TYPE_CURRENT, base)),
            L"Cannot locate Program Files");
    return fs::path(base) / L"WinClipDriver";
}

bool oemName(const wstring &name) {
    const auto last = name.find_first_not_of(L"0123456789", 3);
    return starts(name, L"oem") && last != wstring::npos && last > 3 && equal(name.substr(last), L".inf");
}
fs::path publishedInf(const wstring &name) {
    require(oemName(name), L"Expected a published driver INF");
    auto path = systemInf().parent_path() / name;
    checkHash(path, L2hcBth_inf);
    return path;
}

// Windows assigns a different oemNN.inf on each machine. Match the original
// filename and the pinned INF, never a device display name or a fixed number.
std::vector<wstring> cachedPackages() {
    std::vector<wstring> names;
    for (const auto &entry : fs::directory_iterator(systemInf().parent_path())) {
        const auto name = entry.path().filename().wstring();
        if (!oemName(name)) continue;
        wchar_t stored[MAX_PATH]{};
        if (!SetupGetInfDriverStoreLocation(entry.path().c_str(), nullptr, nullptr, stored,
                                            ARRAYSIZE(stored), nullptr))
            continue; // An unrelated, unpublished INF may remain in Windows\INF.
        const auto file = fs::path(stored).filename().wstring();
        if (equal(file, L"L2hcBth.inf")) checkHash(entry.path(), L2hcBth_inf);
        else if (equal(file, L"L2hcAudio.inf")) checkHash(entry.path(), L2hcAudio_inf);
        else continue;
        names.push_back(name);
    }
    return names;
}

bool staleTransport(const wstring &id, const wstring &parent, const wstring &name) {
    return starts(id, L"SWD\\MMDEVAPI\\{0.0.1.00000000}.") &&
           starts(parent, L"BTHHFENUM\\BthHFPAudio\\") &&
           name.find(L"(L2HC Bluetooth Audio Sink Transport)") != wstring::npos;
}

// A legacy driver could leave a disconnected software microphone node.
// Only remove the phantom leaf, never its Bluetooth parent or a live endpoint.
bool removeStaleTransport() {
    constexpr GUID endpoints{0xc166523c, 0xfe0c, 0x4a94, {0xa5,0x86,0xf1,0xa8,0x0c,0xfb,0xbf,0x3e}};
    Devices devices(SetupDiGetClassDevs(&endpoints, nullptr, nullptr, 0));
    Device d(devices.set);
    bool reboot = false;
    for (DWORD i = 0;; ++i) {
        if (!SetupDiEnumDeviceInfo(devices.set, i, &d.dev)) {
            if (GetLastError() == ERROR_NO_MORE_ITEMS) return reboot;
            fail(L"Cannot enumerate audio endpoints");
        }
        auto id = d.id();
        if (!staleTransport(id, d.value(DEVPKEY_Device_Parent), d.value(DEVPKEY_Device_BusReportedDeviceDesc)))
            continue;
        DEVINST node;
        if (CM_Locate_DevNode(&node, id.data(), CM_LOCATE_DEVNODE_NORMAL) == CR_NO_SUCH_DEVNODE)
            reboot |= removeDevice(d);
    }
}

int purgeDrivers() {
    Inventory devices;
    enumerate(false, &devices);
    require(devices.active.empty() && devices.endpoints.empty(), L"Drivers still in use");
    auto names = cachedPackages();
    if (removeStaleTransport()) return ERROR_SUCCESS_REBOOT_REQUIRED;
    for (const auto &name : names) {
        // No SUOI_FORCEDELETE. Windows must refuse if any device uses it.
        if (!SetupUninstallOEMInf(name.c_str(), 0, nullptr))
            fail(L"Could not remove unused driver package " + name);
    }
    return 0;
}

// Never execute a task from an installation directory writable by the player.
// The protected copy accepts no client-provided path, command or device ID.
void configureSession(const fs::path &source, bool install) {
    const auto dir = sessionDirectory();
    const auto program = dir / L"l2hc-install.exe";
    const auto config = dir / L"device.txt";
    if (!install) {
        auto hr = repairTask(RepairTask::Remove, dir.c_str());
        require(hr == S_OK, L"Cannot remove driver session task");
        if (!fs::exists(dir)) return;
        require(!(GetFileAttributesW(dir.c_str()) & FILE_ATTRIBUTE_REPARSE_POINT), L"Unexpected directory");
        fs::remove(dir / L"session.log");
        fs::remove(dir / L"output-error.log");
        fs::remove(config);
        fs::remove(program);
        RemoveDirectoryW(dir.c_str());
        return;
    }
    Inventory found;
    enumerate(false, &found);
    require(found.active.size() == 1 && found.endpoints.size() == 1, L"Expected one configured headset");
    Devices list(SetupDiCreateDeviceInfoList(&GUID_DEVCLASS_MEDIA, nullptr));
    Device device(list.set);
    device.openExact(found.active.front());
    const auto peer = address(device.id());
    require(!peer.empty(), L"Missing headset address");
    findDriver(device, systemInf(), originalSection);
    const auto inf = publishedInf(device.value(DEVPKEY_Device_DriverInfPath));
    PSECURITY_DESCRIPTOR sd = nullptr;
    if (!ConvertStringSecurityDescriptorToSecurityDescriptorW(
            L"D:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;GRGX;;;BU)", SDDL_REVISION_1, &sd, nullptr))
        fail(L"Cannot set session security");
    std::unique_ptr<void, decltype(&LocalFree)> security(sd, LocalFree);
    SECURITY_ATTRIBUTES sa{sizeof(sa), sd, FALSE};
    if (!CreateDirectoryW(dir.c_str(), &sa) && GetLastError() != ERROR_ALREADY_EXISTS)
        fail(L"Cannot create session directory");
    require(!(GetFileAttributesW(dir.c_str()) & FILE_ATTRIBUTE_REPARSE_POINT), L"Unexpected directory");
    // New files inherit the protected directory's ACL, not the source ACL.
    std::ifstream input(source, std::ios::binary);
    std::ofstream output(program, std::ios::binary);
    output << input.rdbuf();
    output.close();
    require(output.good() && fs::file_size(source) == fs::file_size(program), L"Cannot publish session helper");
    std::wofstream settings(config);
    settings << peer << L" " << inf.filename().wstring() << L"\n";
    settings.close();
    require(settings.good(), L"Cannot save headset selection");
    const auto hr = repairTask(RepairTask::Install, dir.c_str());
    if (FAILED(hr)) fail(L"Cannot register driver session", hr);
}

void switchOutput(bool enable) {
    Inventory found;
    enumerate(false, &found);
    require(found.endpoints.size() == 1, L"Expected one virtual output");
    Devices list(SetupDiCreateDeviceInfoList(&GUID_DEVCLASS_MEDIA, nullptr));
    Device device(list.set);
    device.openExact(found.endpoints.front());
    require(device.rootAudio() && equal(device.value(DEVPKEY_Device_Service), L"L2hcAudio"),
            L"Unexpected virtual output");
    ULONG flags = 0, problem = 0;
    require(CM_Get_DevNode_Status(&flags, &problem, device.dev.DevInst, 0) == CR_SUCCESS,
            L"Cannot query virtual output");
    if (enable == (problem != CM_PROB_DISABLED)) return;
    // Ask the media class installer to release any endpoint handles first.
    SP_PROPCHANGE_PARAMS params{};
    params.ClassInstallHeader.cbSize = sizeof(SP_CLASSINSTALL_HEADER);
    params.ClassInstallHeader.InstallFunction = DIF_PROPERTYCHANGE;
    params.StateChange = enable ? DICS_ENABLE : DICS_DISABLE;
    params.Scope = DICS_FLAG_GLOBAL;
    if (!SetupDiSetClassInstallParamsW(device.set, &device.dev, &params.ClassInstallHeader, sizeof(params)))
        fail(L"Cannot configure virtual output");
    const bool changed = !!SetupDiCallClassInstaller(DIF_PROPERTYCHANGE, device.set, &device.dev);
    auto complete = [&]() {
        return CM_Get_DevNode_Status(&flags, &problem, device.dev.DevInst, 0) == CR_SUCCESS &&
               (enable ? (flags & DN_STARTED) != 0 : problem == CM_PROB_DISABLED);
    };
    for (int i = 0; changed && i < 10; ++i) {
        if (complete()) return;
        Sleep(100);
    }
    auto result = enable ? CM_Enable_DevNode(device.dev.DevInst, 0)
                         : CM_Disable_DevNode(device.dev.DevInst,
                               CM_DISABLE_ABSOLUTE | CM_DISABLE_PERSIST | CM_DISABLE_UI_NOT_OK);
    if (!complete())
        fail(enable ? L"Cannot enable virtual output" : L"Cannot disable virtual output", result);
}

void stockAudio(const wstring &peer, const Package &bth) {
    Inventory current;
    enumerate(false, &current);
    if (!current.active.empty()) {
        require(current.active.size() == 1 && equal(address(current.active.front()), peer),
                L"Headset changed during session");
        require(!change(L"restore-bth", current.active.front(), bth), L"Restart required for A2DP");
    }
    // A veto by an audio client cannot undo a successful stock driver bind.
    try { switchOutput(false); }
    catch (const Failure &e) {
        std::wofstream(sessionDirectory() / L"output-error.log") << e.message << L" " << e.code;
    }
}

using Handle = std::unique_ptr<void, decltype(&CloseHandle)>;
int driverSession(const Package &bth) {
    require(IsUserAnAdmin(), L"Driver session requires administrator");
    Handle lease(OpenMutexW(SYNCHRONIZE, FALSE, L"Global\\WinClip.Driver.Lease"), CloseHandle);
    Handle ready(OpenEventW(EVENT_MODIFY_STATE, FALSE, L"Global\\WinClip.Driver.Ready"), CloseHandle);
    Handle done(OpenEventW(EVENT_MODIFY_STATE, FALSE, L"Global\\WinClip.Driver.Done"), CloseHandle);
    Handle failed(OpenEventW(EVENT_MODIFY_STATE, FALSE, L"Global\\WinClip.Driver.Failed"), CloseHandle);
    require(lease && ready && done && failed, L"Player not running");
    const auto dir = sessionDirectory();
    std::wofstream log(dir / L"session.log");
    wstring peer, name;
    bool selected = false;
    try {
        std::wifstream config(dir / L"device.txt");
        require((config >> peer >> name) && peer.size() == 12, L"Invalid session settings");
        Inventory found;
        enumerate(false, &found);
        require(!selectTarget(found, peer), L"Configured headset unavailable");
        selected = true;
        const auto inf = publishedInf(name);
        if (WaitForSingleObject(lease.get(), 0) == WAIT_TIMEOUT) {
            if (found.active.empty())
                require(!change(L"install-bth", found.stock.front(), bth, inf), L"Restart required for L2HC");
            switchOutput(true);
            log << L"L2HC ready" << std::endl;
            SetEvent(ready.get());
            // An abandoned mutex also ends a session after a player crash.
            const auto result = WaitForSingleObject(lease.get(), INFINITE);
            require(result == WAIT_OBJECT_0 || result == WAIT_ABANDONED, L"Player wait failed");
        }
        stockAudio(peer, bth);
        log << L"Stock A2DP restored" << std::endl;
        SetEvent(done.get());
        return 0;
    } catch (const Failure &e) {
        log << e.message << L" " << std::hex << e.code << std::endl;
        if (selected) {
            try { stockAudio(peer, bth); } catch (...) { log << L"Rollback failed" << std::endl; }
        }
        SetEvent(failed.get());
        throw;
    }
}

void selfTest() {
    require(oemName(L"oem13.inf") && !oemName(L"oem.inf") && !oemName(L"..\\oem1.inf") &&
            !oemName(L"oem1.inf.bak"), L"Invalid driver package filter");
    const wstring mic = L"SWD\\MMDEVAPI\\{0.0.1.00000000}.{example}";
    const wstring parent = L"BTHHFENUM\\BthHFPAudio\\example";
    const wstring label = L"耳机 (L2HC Bluetooth Audio Sink Transport)";
    require(staleTransport(mic, parent, label) && !staleTransport(mic, parent, L"FreeClip 2") &&
            !staleTransport(parent, parent, label) && !staleTransport(mic, L"USB", label),
            L"Unexpected legacy audio endpoint filter");
    require(ownsTransportSecurity(L"D:P(A;;GA;;;SY)(A;;GA;;;BA)(A;;GWGR;;;IU)"),
            L"Windows normalized transport descriptor not recognized");
    require(ownsTransportSecurity(L"D:P(A;;GA;;;SY)(A;;GA;;;BA)(A;;GRGW;;;IU)"),
            L"Transport INF descriptor not recognized");
    require(!ownsTransportSecurity(L"") && !ownsTransportSecurity(L"D:P(A;;GA;;;SY)(A;;GA;;;BA)") &&
            !ownsTransportSecurity(L"D:P(A;;GA;;;SY)(A;;GA;;;BA)(A;;GWGR;;;IU)(A;;GR;;;LS)"),
            L"Unrelated device policy accepted");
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
    if (argc == 2 && verb == L"list-cached") {
        for (const auto &name : cachedPackages()) std::wcout << name << L"\n";
        return 0;
    }
    if (argc == 3 && verb == L"check-bth") {
        Devices list(SetupDiCreateDeviceInfoList(&GUID_DEVCLASS_MEDIA, nullptr));
        Device d(list.set);
        d.openExact(argv[2]);
        d.present();
        require(canInstall(d), L"Expected a stock FreeClip 2 Audio Sink");
        checkStockSecurity(d);
        findDriver(d, systemInf(), originalSection);
        std::wcout << (ownsTransportSecurity(d.value(DEVPKEY_Device_SecuritySDS)) ?
                       L"Residual L2hcBth device policy detected\n" : L"Stock device policy\n");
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
    if (argc == 2 && verb == L"driver-session")
        return driverSession(bth);
    if (argc == 2 && (verb == L"run-session" || verb == L"validate-session" || verb == L"check-session")) {
        const auto op = verb == L"run-session" ? RepairTask::Run :
                        verb == L"validate-session" ? RepairTask::Validate : RepairTask::Check;
        const auto hr = repairTask(op, sessionDirectory().c_str());
        if (FAILED(hr)) fail(L"Driver session task unavailable", hr);
        return 0;
    }
    const wstring selected = argc == 3 ? argv[2] : L"";
    if ((argc == 2 || argc == 3) && verb == L"preflight")
        return preflight(bth, endpoint, selected);
    const bool purge = argc == 2 && verb == L"purge";
    if (purge || (argc == 2 && verb == L"revert") ||
        ((argc == 2 || argc == 3) && (verb == L"deploy" || verb == L"deploy-player"))) {
        const bool install = !purge && verb != L"revert";
        fs::path cached;
        if (verb == L"deploy-player" && !selected.empty()) {
            std::wifstream config(sessionDirectory() / L"device.txt");
            wstring peer, name;
            if (config >> peer >> name && equal(peer, selected)) {
                try { cached = publishedInf(name); }
                catch (const Failure &) { /* Stage the bundled package on upgrade. */ }
            }
        }
        const int code = manage(install, bth, endpoint, selected, cached);
        if (code != 0 && code != ERROR_SUCCESS_REBOOT_REQUIRED)
            return code;
        if (verb == L"deploy-player" || !install) {
            require(IsUserAnAdmin(), L"Session setup requires administrator");
            if (!code && install) {
                Inventory current;
                enumerate(false, &current);
                require(current.active.size() == 1, L"Expected a configured headset");
                const auto peer = address(current.active.front());
                try { configureSession(filename, true); }
                catch (...) { stockAudio(peer, bth); throw; }
                stockAudio(peer, bth);
            } else if (!install) {
                configureSession(filename, false);
            }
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
        if (purge && !code) return purgeDrivers();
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
