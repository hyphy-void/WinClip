#include <windows.h>
#include <comdef.h>
#include <sddl.h>
#include <taskschd.h>
#include <wrl/client.h>

#include <memory>
#include <string>
#include <vector>

#include "repair_task.h"

namespace {
using Microsoft::WRL::ComPtr;
using std::wstring;

constexpr wchar_t name[] = L"L2HC-AudioRepair-v1";
constexpr wchar_t description[] = L"L2HC player: restore the missing virtual audio output on demand.";
constexpr wchar_t arguments[] = LR"(/restart-device /deviceid "ROOT\L2hcAudio" /class MEDIA)";

struct Action {
    wstring directory;
    bool session;
    bool usb;
    const wchar_t *taskName() const {
        if (usb) return L"WinClip-UsbSession-v1";
        return session ? L"WinClip-DriverSession-v1" : name;
    }
    wstring executable() const {
        if (usb) return directory + L"\\winclip-usb.exe";
        return directory + (session ? L"\\l2hc-install.exe" : L"\\pnputil.exe");
    }
    const wchar_t *args() const {
        if (usb) return L"session";
        return session ? L"driver-session" : arguments;
    }
    const wchar_t *label() const {
        if (usb) return L"WinClip: temporarily assign WinUSB to the configured Bluetooth adapter.";
        return session ? L"WinClip: switch the configured headset while the player runs." : description;
    }
};

void check(HRESULT hr) {
    if (FAILED(hr))
        _com_issue_error(hr);
}

struct Apartment {
    Apartment() { check(CoInitializeEx(nullptr, COINIT_MULTITHREADED)); }
    ~Apartment() { CoUninitialize(); }
};

wstring userSid(HANDLE process) {
    HANDLE raw = nullptr;
    if (!OpenProcessToken(process, TOKEN_QUERY, &raw))
        _com_issue_error(HRESULT_FROM_WIN32(GetLastError()));
    std::unique_ptr<void, decltype(&CloseHandle)> token(raw, CloseHandle);
    DWORD length = 0;
    GetTokenInformation(raw, TokenUser, nullptr, 0, &length);
    std::vector<BYTE> data(length);
    if (!GetTokenInformation(raw, TokenUser, data.data(), length, &length))
        _com_issue_error(HRESULT_FROM_WIN32(GetLastError()));
    LPWSTR text = nullptr;
    if (!ConvertSidToStringSidW(reinterpret_cast<TOKEN_USER *>(data.data())->User.Sid, &text))
        _com_issue_error(HRESULT_FROM_WIN32(GetLastError()));
    std::unique_ptr<void, decltype(&LocalFree)> sid(text, LocalFree);
    return text;
}

// UAC may have been confirmed with a different administrator's credentials.
// Give the interactive user read/run access, never write access.
wstring desktopSid(const wstring &admin) {
    DWORD pid = 0;
    if (!GetWindowThreadProcessId(GetShellWindow(), &pid))
        return admin;
    std::unique_ptr<void, decltype(&CloseHandle)> process(
        OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, FALSE, pid), CloseHandle);
    return process ? userSid(process.get()) : admin;
}

ComPtr<ITaskDefinition> definition(ITaskService *service, const wstring &user,
                                   const Action &spec) {
    ComPtr<ITaskDefinition> task;
    check(service->NewTask(0, &task));
    ComPtr<IRegistrationInfo> info;
    check(task->get_RegistrationInfo(&info));
    check(info->put_Description(_bstr_t(spec.label())));
    ComPtr<IPrincipal> principal;
    check(task->get_Principal(&principal));
    check(principal->put_UserId(_bstr_t(user.c_str())));
    check(principal->put_LogonType(TASK_LOGON_S4U));
    check(principal->put_RunLevel(TASK_RUNLEVEL_HIGHEST));
    ComPtr<ITaskSettings> settings;
    check(task->get_Settings(&settings));
    check(settings->put_AllowDemandStart(VARIANT_TRUE));
    check(settings->put_DisallowStartIfOnBatteries(VARIANT_FALSE));
    check(settings->put_StopIfGoingOnBatteries(VARIANT_FALSE));
    check(settings->put_MultipleInstances(TASK_INSTANCES_IGNORE_NEW));
    check(settings->put_ExecutionTimeLimit(_bstr_t(spec.session ? L"PT0S" : L"PT1M")));
    ComPtr<IActionCollection> actions;
    check(task->get_Actions(&actions));
    ComPtr<IAction> action;
    check(actions->Create(TASK_ACTION_EXEC, &action));
    ComPtr<IExecAction> exec;
    check(action.As(&exec));
    check(exec->put_Path(_bstr_t(spec.executable().c_str())));
    check(exec->put_Arguments(_bstr_t(spec.args())));
    check(exec->put_WorkingDirectory(_bstr_t(spec.directory.c_str())));
    return task;
}

// Recognize both the original manually registered task and the packaged one.
// Never run, replace or delete an unrelated task with a colliding name.
bool matches(ITaskDefinition *task, const Action &spec) {
    if (spec.usb) {
        ComPtr<IPrincipal> principal;
        check(task->get_Principal(&principal));
        TASK_LOGON_TYPE logon;
        TASK_RUNLEVEL_TYPE level;
        check(principal->get_LogonType(&logon));
        check(principal->get_RunLevel(&level));
        if (logon != TASK_LOGON_S4U || level != TASK_RUNLEVEL_HIGHEST)
            return false;
    }
    ComPtr<IRegistrationInfo> info;
    check(task->get_RegistrationInfo(&info));
    _bstr_t label;
    check(info->get_Description(label.GetAddress()));
    if (label != _bstr_t(spec.label()))
        return false;
    ComPtr<ITriggerCollection> triggers;
    check(task->get_Triggers(&triggers));
    LONG count = 0;
    check(triggers->get_Count(&count));
    if (count != 0)
        return false;
    ComPtr<IActionCollection> actions;
    check(task->get_Actions(&actions));
    check(actions->get_Count(&count));
    if (count != 1)
        return false;
    ComPtr<IAction> action;
    check(actions->get_Item(1, &action));
    ComPtr<IExecAction> exec;
    if (FAILED(action.As(&exec)))
        return false;
    _bstr_t path, args, working;
    check(exec->get_Path(path.GetAddress()));
    check(exec->get_Arguments(args.GetAddress()));
    check(exec->get_WorkingDirectory(working.GetAddress()));
    return path.length() && working.length() && args == _bstr_t(spec.args()) &&
           !_wcsicmp(path, spec.executable().c_str()) &&
           !_wcsicmp(working, spec.directory.c_str());
}
} // namespace

HRESULT repairTask(RepairTask operation, const wchar_t *sessionDirectory, bool usbSession) try {
    if (usbSession && !sessionDirectory)
        return E_INVALIDARG;
    Apartment apartment;
    ComPtr<ITaskService> service;
    check(CoCreateInstance(CLSID_TaskScheduler, nullptr, CLSCTX_INPROC_SERVER,
                           IID_PPV_ARGS(&service)));
    const _variant_t empty;
    check(service->Connect(empty, empty, empty, empty));
    ComPtr<ITaskFolder> root;
    check(service->GetFolder(_bstr_t(L"\\"), &root));
    wchar_t path[MAX_PATH]{};
    const auto size = GetSystemDirectoryW(path, ARRAYSIZE(path));
    if (!size || size >= ARRAYSIZE(path))
        return E_FAIL;
    const Action spec{sessionDirectory ? sessionDirectory : path, sessionDirectory != nullptr, usbSession};
    const _bstr_t taskName(spec.taskName());
    ComPtr<IRegisteredTask> existing;
    if (operation != RepairTask::Validate) {
        const HRESULT hr = root->GetTask(taskName, &existing);
        if (hr == HRESULT_FROM_WIN32(ERROR_FILE_NOT_FOUND)) {
            if (operation != RepairTask::Install)
                return operation == RepairTask::Remove ? S_OK : hr;
        } else {
            check(hr);
            ComPtr<ITaskDefinition> current;
            check(existing->get_Definition(&current));
            if (!matches(current.Get(), spec))
                return operation == RepairTask::Remove ? S_FALSE : HRESULT_FROM_WIN32(ERROR_ALREADY_EXISTS);
            if (operation == RepairTask::Remove)
                return root->DeleteTask(taskName, 0);
            if (operation == RepairTask::Check || operation == RepairTask::Run) {
                ComPtr<IPrincipal> principal;
                check(current->get_Principal(&principal));
                TASK_LOGON_TYPE logon;
                check(principal->get_LogonType(&logon));
                if (logon != TASK_LOGON_S4U)
                    return E_ACCESSDENIED;
                if (operation == RepairTask::Check)
                    return S_OK;
                ComPtr<IRunningTask> running;
                return existing->Run(empty, &running);
            }
        }
    }
    const auto user = userSid(GetCurrentProcess());
    const auto acl = L"O:BAG:BAD:P(A;;FA;;;SY)(A;;FA;;;BA)(A;;FRFX;;;" + desktopSid(user) + L")";
    auto task = definition(service.Get(), user, spec);
    LONG flags = (existing ? TASK_UPDATE : TASK_CREATE) | TASK_DONT_ADD_PRINCIPAL_ACE;
    if (operation == RepairTask::Validate) {
        if (!matches(task.Get(), spec))
            return E_UNEXPECTED;
        ComPtr<ITriggerCollection> triggers;
        check(task->get_Triggers(&triggers));
        ComPtr<ITrigger> trigger;
        check(triggers->Create(TASK_TRIGGER_LOGON, &trigger));
        if (matches(task.Get(), spec))
            return E_UNEXPECTED;
        check(triggers->Clear());
        flags = TASK_VALIDATE_ONLY;
    }
    ComPtr<IRegisteredTask> registered;
    return root->RegisterTaskDefinition(taskName, task.Get(), flags, _variant_t(user.c_str()),
                                        empty, TASK_LOGON_S4U, _variant_t(acl.c_str()), &registered);
} catch (const _com_error &error) {
    return error.Error();
}
