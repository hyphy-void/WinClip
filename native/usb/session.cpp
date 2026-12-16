// The scheduled task accepts no client-supplied arguments, files or device IDs.
// Its only input is the lifetime of a mutex owned by the interactive player.
#include <windows.h>
#include <aclapi.h>
#include <cfgmgr32.h>
#include <initguid.h>
#include <devpkey.h>
#include <sddl.h>
#include <shlobj.h>

#include <filesystem>
#include <iostream>
#include <memory>
#include <string>
#include <vector>

#include "../install/repair_task.h"

namespace {
using std::wstring;
using std::filesystem::path;
using Handle = std::unique_ptr<void, decltype(&CloseHandle)>;
using Local = std::unique_ptr<void, decltype(&LocalFree)>;
constexpr wchar_t target[] = LR"(USB\VID_0489&PID_E110&MI_00\)";
constexpr wchar_t helper[] = L"winclip-usb.exe";
constexpr wchar_t driver[] = L"bluecaster-driver.exe";
constexpr wchar_t config[] = L"adapter.txt";
constexpr wchar_t backup[] = L"previous.json";
constexpr wchar_t result[] = L"assignment.json";

struct Error {
    const char *message;
    DWORD code;
};
void require(bool ok, const char *message, DWORD code = ERROR_INVALID_DATA) {
    if (!ok) throw Error{message, code};
}
void check(BOOL ok, const char *message) {
    if (!ok) throw Error{message, GetLastError()};
}
bool equal(const wstring &a, const wstring &b) { return !_wcsicmp(a.c_str(), b.c_str()); }

// The MT6639 OEM INF includes bth.inf's BthLEExtendedAdvertisingOptIn.HW.
// Generic BTHUSB omits it and uses legacy advertising, rejected by this
// controller (LE Set Advertising Enable returns Invalid Parameters).
// Only change the virtual adapter. Never take a registry path from a client.
#ifdef WINCLIP_HCI_ID
constexpr wchar_t hciParameters[] = LR"(SYSTEM\CurrentControlSet\Enum\USB\)" WINCLIP_HCI_ID
                                    LR"(\WinClipHCI01\Device Parameters)";
constexpr wchar_t features[] = L"1a75888d-6e63-4978-b88e-b92747df5e8c";
constexpr wchar_t advertising[] = L"LEExtendedAdvertisingOptIn";
constexpr wchar_t owned[] = L"WinClipAddedExtendedAdvertising";

void advertisingPreference(HKEY key, bool remove) {
    DWORD value = 0, size = sizeof(value);
    const auto status = RegGetValueW(key, nullptr, advertising, RRF_RT_REG_DWORD,
                                     nullptr, &value, &size);
    if (remove) {
        DWORD marker = 0;
        size = sizeof(marker);
        if (RegGetValueW(key, nullptr, owned, RRF_RT_REG_DWORD, nullptr, &marker, &size)
                == ERROR_SUCCESS && marker == 1) {
            if (status == ERROR_SUCCESS && value == 1 &&
                RegDeleteValueW(key, advertising) != ERROR_SUCCESS) return;
            RegDeleteValueW(key, owned);
        }
    } else if (status == ERROR_FILE_NOT_FOUND) {
        const DWORD one = 1;
        const auto data = reinterpret_cast<const BYTE *>(&one);
        // Never leave a setting behind without a record that we added it.
        if (RegSetValueExW(key, owned, 0, REG_DWORD, data, sizeof(one)) == ERROR_SUCCESS &&
            RegSetValueExW(key, advertising, 0, REG_DWORD, data, sizeof(one)) != ERROR_SUCCESS)
            RegDeleteValueW(key, owned);
    }
}

void configureAdvertising(bool remove = false) {
    HKEY params{}, key{};
    // The first USB/IP attach creates this device key. Do not manufacture
    // a phantom PnP instance, and do not block driver recovery on a BLE error.
    if (RegOpenKeyExW(HKEY_LOCAL_MACHINE, hciParameters, 0,
                      remove ? KEY_READ : KEY_READ | KEY_CREATE_SUB_KEY, &params) != ERROR_SUCCESS) return;
    constexpr REGSAM access = KEY_QUERY_VALUE | KEY_SET_VALUE;
    const auto opened = remove ? RegOpenKeyExW(params, features, 0, access, &key)
        : RegCreateKeyExW(params, features, 0, nullptr, 0, access, nullptr, &key, nullptr);
    RegCloseKey(params);
    if (opened == ERROR_SUCCESS) {
        advertisingPreference(key, remove);
        RegCloseKey(key);
    }
}
#else
void configureAdvertising(bool = false) {}
#endif

path directory() {
    wchar_t base[MAX_PATH]{};
    require(SUCCEEDED(SHGetFolderPathW(nullptr, CSIDL_PROGRAM_FILES, nullptr, SHGFP_TYPE_CURRENT, base)),
            "Cannot locate Program Files");
    return path(base) / L"WinClipUSB" / L"usb";
}

bool trusted(PSID sid) {
    if (IsWellKnownSid(sid, WinBuiltinAdministratorsSid) || IsWellKnownSid(sid, WinLocalSystemSid))
        return true;
    // Program Files inherits full control for NT SERVICE\TrustedInstaller.
    PSID installer = nullptr;
    check(ConvertStringSidToSidW(L"S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464",
                                 &installer), "Cannot resolve TrustedInstaller");
    Local holder(installer, LocalFree);
    return EqualSid(sid, installer) != FALSE;
}

// Require a protected owner and reject non-administrator writes, junctions,
// symlinks and multiply linked files. Check parents before probing children.
bool protectedPath(const path &p, bool folder = false, bool optional = false) {
    HANDLE raw = CreateFileW(p.c_str(), READ_CONTROL | FILE_READ_ATTRIBUTES,
        FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, nullptr, OPEN_EXISTING,
        FILE_FLAG_OPEN_REPARSE_POINT | FILE_FLAG_BACKUP_SEMANTICS, nullptr);
    if (raw == INVALID_HANDLE_VALUE && optional && GetLastError() == ERROR_FILE_NOT_FOUND)
        return false;
    check(raw != INVALID_HANDLE_VALUE, "Missing or inaccessible program file");
    Handle file(raw, CloseHandle);
    BY_HANDLE_FILE_INFORMATION info{};
    check(GetFileInformationByHandle(raw, &info), "Cannot inspect program file");
    require(!(info.dwFileAttributes & FILE_ATTRIBUTE_REPARSE_POINT) &&
            ((info.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY) != 0) == folder &&
            (folder || info.nNumberOfLinks == 1), "Invalid program path");
    PSECURITY_DESCRIPTOR sd = nullptr;
    PSID owner = nullptr;
    PACL acl = nullptr;
    const auto rc = GetSecurityInfo(raw, SE_FILE_OBJECT, OWNER_SECURITY_INFORMATION | DACL_SECURITY_INFORMATION,
                                    &owner, nullptr, &acl, nullptr, &sd);
    require(rc == ERROR_SUCCESS, "Cannot inspect file permissions", rc);
    Local descriptor(sd, LocalFree);
    require(owner && trusted(owner) && acl, "Insecure owner or missing ACL");
    for (DWORD i = 0; i < acl->AceCount; ++i) {
        void *entry = nullptr;
        check(GetAce(acl, i, &entry), "Cannot inspect access rule");
        const auto ace = static_cast<ACCESS_ALLOWED_ACE *>(entry);
        if (ace->Header.AceType == ACCESS_DENIED_ACE_TYPE) continue;
        require(ace->Header.AceType == ACCESS_ALLOWED_ACE_TYPE, "Unsupported access rule");
        constexpr DWORD write = GENERIC_WRITE | GENERIC_ALL | WRITE_OWNER | WRITE_DAC | DELETE |
            FILE_WRITE_DATA | FILE_APPEND_DATA | FILE_WRITE_EA | FILE_WRITE_ATTRIBUTES | FILE_DELETE_CHILD;
        if (!(ace->Mask & write)) continue;
        auto sid = &ace->SidStart;
        if ((ace->Header.AceFlags & INHERIT_ONLY_ACE) && IsWellKnownSid(sid, WinCreatorOwnerSid))
            continue;
        require(trusted(sid), "Unprotected program path");
    }
    return true;
}

void installed(const path &dir) {
    wchar_t self[MAX_PATH]{};
    auto size = GetModuleFileNameW(nullptr, self, ARRAYSIZE(self));
    require(size && size < ARRAYSIZE(self) && equal(self, (dir / helper).wstring()),
            "Run the installed copy in Program Files");
    protectedPath(dir.parent_path().parent_path(), true);
    protectedPath(dir.parent_path(), true);
    protectedPath(dir, true);
    protectedPath(dir / helper);
    protectedPath(dir / driver);
}

void erase(const path &file) {
    if (protectedPath(file, false, true))
        check(DeleteFileW(file.c_str()), "Cannot remove session state");
}

// Never truncate an existing state file. Flush the original driver's identity
// before starting assign, even if the machine loses power during the switch.
void save(const path &file, const wstring &text) {
    HANDLE raw = CreateFileW(file.c_str(), GENERIC_WRITE, 0, nullptr, CREATE_NEW, FILE_ATTRIBUTE_NORMAL, nullptr);
    check(raw != INVALID_HANDLE_VALUE, "Cannot create session state");
    Handle h(raw, CloseHandle);
    try {
        std::string data;
        for (auto c : text) {
            require(c < 128, "Unexpected non-ASCII session state");
            data.push_back(static_cast<char>(c));
        }
        DWORD written = 0;
        check(WriteFile(raw, data.data(), static_cast<DWORD>(data.size()), &written, nullptr),
              "Cannot save session state");
        require(written == data.size(), "Incomplete session state");
        check(FlushFileBuffers(raw), "Cannot flush session state");
    } catch (...) {
        h.reset();
        DeleteFileW(file.c_str());
        throw;
    }
}

bool allowed(const wstring &id) {
    constexpr size_t n = ARRAYSIZE(target) - 1;
    return id.size() > n && id.size() < MAX_DEVICE_ID_LEN && !_wcsnicmp(id.c_str(), target, n)
        && id.find_first_not_of(L"0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ&_-.", n)
            == wstring::npos;
}
wstring readRecord(const path &file) {
    protectedPath(file);
    HANDLE raw = CreateFileW(file.c_str(), GENERIC_READ, FILE_SHARE_READ, nullptr, OPEN_EXISTING, 0, nullptr);
    check(raw != INVALID_HANDLE_VALUE, "Cannot open adapter record");
    Handle h(raw, CloseHandle);
    char data[1024]{};
    DWORD n = 0;
    check(ReadFile(raw, data, sizeof(data), &n, nullptr), "Cannot read adapter record");
    require(n < sizeof(data), "Oversize adapter record");
    return wstring(data, data + n);
}
wstring configured(const path &dir) {
    const auto id = readRecord(dir / config);
    require(allowed(id), "Invalid adapter configuration");
    return id;
}

wstring selectAdapter(bool optional = false) {
    const DWORD flags = CM_GETIDLIST_FILTER_ENUMERATOR | CM_GETIDLIST_FILTER_PRESENT;
    ULONG n = 0;
    require(CM_Get_Device_ID_List_SizeW(&n, L"USB", flags) == CR_SUCCESS, "Cannot count USB devices");
    std::vector<wchar_t> ids(n);
    require(CM_Get_Device_ID_ListW(L"USB", ids.data(), n, flags) == CR_SUCCESS, "Cannot list USB devices");
    wstring selected;
    for (auto p = ids.data(); *p; p += wcslen(p) + 1) {
        if (_wcsnicmp(p, target, ARRAYSIZE(target) - 1)) continue;
        require(selected.empty() && allowed(p), "Ambiguous or unsupported adapter");
        selected = p;
    }
    require(optional || !selected.empty(), "No MediaTek 0489:E110 MI_00 adapter");
    return selected;
}

struct Adapter {
    DEVINST node{};
    explicit Adapter(wstring id) {
        require(allowed(id) && CM_Locate_DevNodeW(&node, id.data(), CM_LOCATE_DEVNODE_NORMAL) == CR_SUCCESS,
                "Configured adapter missing");
    }
    wstring property(const DEVPROPKEY &key) const {
        wchar_t value[256]{};
        ULONG size = sizeof(value);
        DEVPROPTYPE type = 0;
        require(CM_Get_DevNode_PropertyW(node, &key, &type, reinterpret_cast<PBYTE>(value), &size, 0)
                == CR_SUCCESS && type == DEVPROP_TYPE_STRING, "Missing driver property");
        return value;
    }
    bool started() const {
        ULONG status = 0, problem = 0;
        return CM_Get_DevNode_Status(&status, &problem, node, 0) == CR_SUCCESS &&
            (status & DN_STARTED) && !(status & DN_HAS_PROBLEM);
    }
    bool stock() const { return equal(property(DEVPKEY_Device_Service), L"BTHUSB"); }
    bool usb() const {
        return equal(property(DEVPKEY_Device_Service), L"WinUSB") &&
               equal(property(DEVPKEY_Device_DriverInfPath), L"winusb.inf");
    }
    wstring snapshot() const {
        require(stock() && started(), "Expected a running Windows Bluetooth adapter");
        auto inf = property(DEVPKEY_Device_DriverInfPath);
        auto section = property(DEVPKEY_Device_DriverInfSection);
        for (const auto &s : {inf, section})
            require(!s.empty() && s.find_first_not_of(
                L"0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ_-.") == wstring::npos,
                "Invalid INF or section");
        return L"{\"class_guid\":\"{E0CBF06C-CD8B-4647-BB8A-263B43F0F974}\","
               L"\"service\":\"BTHUSB\",\"inf_name\":\"" + inf + L"\",\"inf_section\":\"" + section + L"\"}";
    }
};

void task(const path &dir, RepairTask op) {
    const auto hr = repairTask(op, dir.c_str(), true);
    require(hr == S_OK, "USB session task unavailable", static_cast<DWORD>(hr));
}

// No command interpreter, PATH lookup, inherited handles or caller arguments.
DWORD invoke(const path &dir, const wstring &id, const wchar_t *previous = nullptr) {
    const auto program = dir / driver;
    wstring cmd = L"\"" + program.wstring() + L"\" ";
    if (previous)
        cmd += L"restore \"" + id + L"\" --previous \"@" + (dir / previous).wstring() + L"\"";
    else
        cmd += L"assign \"" + id + L"\" --out \"" + (dir / result).wstring() + L"\"";
    STARTUPINFOW si{sizeof(si)};
    PROCESS_INFORMATION pi{};
    check(CreateProcessW(program.c_str(), cmd.data(), nullptr, nullptr, FALSE, CREATE_NO_WINDOW,
                         nullptr, dir.c_str(), &si, &pi), "Cannot launch BlueCaster");
    Handle process(pi.hProcess, CloseHandle), thread(pi.hThread, CloseHandle);
    require(WaitForSingleObject(process.get(), INFINITE) == WAIT_OBJECT_0, "Driver helper wait failed");
    DWORD code = 0;
    check(GetExitCodeProcess(process.get(), &code), "Missing driver helper status");
    return code;
}

void restore(const path &dir, const wstring &id) {
    // The virtual HCI preference is scoped to this lease, including a
    // failed startup or an abandoned mutex. Leave OEM settings alone.
    configureAdvertising(true);
    Adapter current(id);
    if (!current.stock()) {
        require(current.usb() && protectedPath(dir / backup, false, true), "No matching WinUSB session");
        // A crash or disk failure can leave a truncated --out record. In that
        // case use the independent pre-switch snapshot, also from Program Files.
        if (!protectedPath(dir / result, false, true) || invoke(dir, id, result) != 0) {
            if (Adapter(id).usb())
                require(invoke(dir, id, backup) == 0, "Cannot restore Bluetooth");
        }
    }
    // A running generic Bluetooth service alone doesn't establish that
    // the original INF and install section have been restored.
    const bool saved = protectedPath(dir / backup, false, true);
    const auto expected = saved ? readRecord(dir / backup) : wstring{};
    for (int attempt = 0; ; ++attempt) {
        try {
            const auto actual = Adapter(id).snapshot();
            require(!saved || (expected.size() == actual.size() && equal(expected, actual)),
                    "Original Bluetooth driver has not returned");
            break;
        } catch (const Error &) {
            if (attempt >= 19) throw;
            Sleep(250);
        }
    }
    erase(dir / result);
    erase(dir / backup);
}

void session(const path &dir) {
    Handle lease(OpenMutexW(SYNCHRONIZE, FALSE, L"Global\\WinClip.USB.Lease"), CloseHandle);
    Handle ready(OpenEventW(EVENT_MODIFY_STATE, FALSE, L"Global\\WinClip.USB.Ready"), CloseHandle);
    Handle done(OpenEventW(EVENT_MODIFY_STATE, FALSE, L"Global\\WinClip.USB.Done"), CloseHandle);
    Handle failed(OpenEventW(EVENT_MODIFY_STATE, FALSE, L"Global\\WinClip.USB.Failed"), CloseHandle);
    try {
        require(lease && ready && done && failed, "Player not running");
        const auto id = configured(dir);
        const auto wait = WaitForSingleObject(lease.get(), 0);
        if (wait == WAIT_TIMEOUT) {
            require(equal(id, selectAdapter()), "Adapter selection changed");
            require(!protectedPath(dir / result, false, true), "Previous assignment needs recovery");
            save(dir / backup, Adapter(id).snapshot());
            try {
                require(invoke(dir, id) == 0, "Cannot assign WinUSB");
                Adapter after(id);
                require(after.usb() && after.started(), "WinUSB not ready");
                configureAdvertising();
                check(SetEvent(ready.get()), "Cannot notify player");
                const auto end = WaitForSingleObject(lease.get(), INFINITE);
                require(end == WAIT_OBJECT_0 || end == WAIT_ABANDONED, "Player wait failed");
            } catch (...) {
                restore(dir, id);
                throw;
            }
        } else {
            require(wait == WAIT_OBJECT_0 || wait == WAIT_ABANDONED, "Invalid lease");
        }
        restore(dir, id);
        check(SetEvent(done.get()), "Cannot notify player");
    } catch (...) {
        if (failed) SetEvent(failed.get());
        throw;
    }
}

// Serialize maintenance with an active session. Task Scheduler's ignore-new
// setting alone cannot guard against an elevated upgrade or uninstall.
Handle exclusive() {
    Handle guard(CreateMutexW(nullptr, FALSE, L"Global\\WinClip.USB.Maintenance"), CloseHandle);
    check(guard != nullptr, "Cannot open maintenance lock");
    const auto rc = WaitForSingleObject(guard.get(), 0);
    require(rc == WAIT_OBJECT_0 || rc == WAIT_ABANDONED, "Active USB session", ERROR_BUSY);
    return guard;
}

void configure(const path &dir) {
    const auto id = selectAdapter();
    Adapter(id).snapshot();
    require(!protectedPath(dir / backup, false, true) && !protectedPath(dir / result, false, true),
            "Restore the previous session before installing");
    const bool fresh = !protectedPath(dir / config, false, true);
    if (fresh) save(dir / config, id);
    else require(equal(id, configured(dir)), "Configured adapter changed");
    try {
        task(dir, RepairTask::Install);
    } catch (...) {
        if (fresh) erase(dir / config);
        throw;
    }
}

void validate(const path &dir) {
#ifdef WINCLIP_HCI_ID
    // Test against an isolated volatile key, never the live Bluetooth adapter.
    HKEY scratch{};
    const auto name = L"Software\\WinClipBleTest-" + std::to_wstring(GetCurrentProcessId());
    DWORD disposition{};
    require(RegCreateKeyExW(HKEY_CURRENT_USER, name.c_str(), 0, nullptr, REG_OPTION_VOLATILE,
                            KEY_ALL_ACCESS, nullptr, &scratch, &disposition) == ERROR_SUCCESS
            && disposition == REG_CREATED_NEW_KEY, "Cannot create BLE test key");
    auto read = [scratch]() {
        DWORD value{}, size = sizeof(value);
        return RegGetValueW(scratch, nullptr, advertising, RRF_RT_REG_DWORD, nullptr,
                            &value, &size) == ERROR_SUCCESS ? value : MAXDWORD;
    };
    advertisingPreference(scratch, false);
    advertisingPreference(scratch, false);
    const bool enabled = read() == 1;
    advertisingPreference(scratch, true);
    const bool reverted = read() == MAXDWORD;
    const DWORD zero = 0;
    advertisingPreference(scratch, false);
    RegSetValueExW(scratch, advertising, 0, REG_DWORD, reinterpret_cast<const BYTE *>(&zero), sizeof(zero));
    advertisingPreference(scratch, true);
    const bool userChangeKept = read() == 0;
    advertisingPreference(scratch, false);
    advertisingPreference(scratch, true);
    const bool preserved = read() == 0;
    const DWORD one = 1;
    RegSetValueExW(scratch, advertising, 0, REG_DWORD, reinterpret_cast<const BYTE *>(&one), sizeof(one));
    advertisingPreference(scratch, false);
    advertisingPreference(scratch, true);
    const bool originalKept = read() == 1;
    RegCloseKey(scratch);
    RegDeleteKeyW(HKEY_CURRENT_USER, name.c_str());
    require(enabled && reverted && preserved && originalKept && userChangeKept,
            "Unexpected BLE opt-in ownership");
#endif
    require(allowed(target + wstring(L"9&5F03BC&0&0000")) && !allowed(target) &&
            !allowed(target + wstring(L"A\" --other")) && !allowed(target + wstring(L"..\\other")) &&
            !allowed(L"USB\\VID_0489&PID_E110&MI_01\\A"), "Unexpected adapter filter");
    protectedPath(dir.parent_path().parent_path(), true);
    if (auto id = selectAdapter(true); !id.empty()) {
        Adapter adapter(id);
        if (adapter.stock() && adapter.started()) {
            adapter.snapshot();
            std::cout << "MediaTek Bluetooth adapter ready\n";
        }
    }
    task(dir, RepairTask::Validate);
}
} // namespace

int wmain(int argc, wchar_t **argv) try {
    if (argc != 2) return ERROR_INVALID_PARAMETER;
    const wstring command = argv[1];
    const auto dir = directory();
    if (command == L"validate") {
        validate(dir);
        return 0;
    }
    installed(dir);
    if (command == L"run" || command == L"check") {
        configured(dir);
        task(dir, command == L"run" ? RepairTask::Run : RepairTask::Check);
        return 0;
    }
    require(IsUserAnAdmin() != FALSE, "Administrator required", ERROR_ELEVATION_REQUIRED);
    const auto lock = exclusive();
    if (command == L"preflight") {
        Adapter(selectAdapter()).snapshot();
    } else if (command == L"install") {
        configure(dir);
    } else if (command == L"remove") {
        if (protectedPath(dir / backup, false, true) || protectedPath(dir / result, false, true))
            restore(dir, configured(dir));
        task(dir, RepairTask::Remove);
        configureAdvertising(true);
        erase(dir / config);
    } else if (command == L"session") {
        session(dir);
    } else {
        return ERROR_INVALID_PARAMETER;
    }
    return 0;
} catch (const Error &e) {
    std::cerr << e.message << " (0x" << std::hex << e.code << ")\n";
    return e.code ? static_cast<int>(e.code) : ERROR_GEN_FAILURE;
} catch (const std::exception &e) {
    std::cerr << e.what() << "\n";
    return ERROR_GEN_FAILURE;
}
