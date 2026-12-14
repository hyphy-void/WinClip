use super::*;
use std::os::windows::io::{FromRawHandle, OwnedHandle};
use windows_sys::Win32::{Foundation::*, System::Threading::*};
fn wide(s: &str) -> Vec<u16> {
    s.encode_utf16().chain([0]).collect()
}
pub fn mutex(name: &str) -> Result<Option<OwnedHandle>> {
    unsafe {
        let h = CreateMutexW(std::ptr::null(), 0, wide(name).as_ptr());
        let err = GetLastError();
        ensure!(!h.is_null(), "mutex {err}");
        let h = OwnedHandle::from_raw_handle(h);
        Ok((err != ERROR_ALREADY_EXISTS).then_some(h))
    }
}

use std::ptr::{null, null_mut};
use windows_sys::{
    Win32::{
        System::{LibraryLoader::GetModuleHandleW, Registry::*},
        UI::{Shell::*, WindowsAndMessaging::*},
    },
    core::w,
};
const CLASS: *const u16 = w!("L2HC.Native.Tray");

const TITLE: *const u16 = w!("WinClip");
const CALLBACK: u32 = WM_APP + 1;
const SHOW: u32 = WM_APP + 2;
const REFRESH: u32 = WM_APP + 3;
static TRAY: std::sync::atomic::AtomicPtr<std::ffi::c_void> =
    std::sync::atomic::AtomicPtr::new(null_mut());
pub fn refresh() {
    let hwnd = TRAY.load(SeqCst);
    if !hwnd.is_null() {
        unsafe {
            PostMessageW(hwnd, REFRESH, 0, 0);
        }
    }
}
pub static THEME: AtomicUsize = AtomicUsize::new(0);
pub fn login(change: Option<bool>) -> Result<bool> {
    unsafe {
        let key = w!("Software\\Microsoft\\Windows\\CurrentVersion\\Run");
        let name = w!("L2HCNative");
        let mut value = [0u16; 1024];
        let mut n = size_of_val(&value) as u32;
        let rc = RegGetValueW(
            HKEY_CURRENT_USER,
            key,
            name,
            RRF_RT_REG_SZ,
            null_mut(),
            value.as_mut_ptr().cast(),
            &mut n,
        );
        ensure!(rc == 0 || rc == ERROR_FILE_NOT_FOUND, "登录项读取失败 {rc}");
        let exe = std::env::current_exe()?;
        let cmd = wide(&format!("\"{}\" --background", exe.display()));
        let current = String::from_utf16_lossy(
            &value[..value.iter().position(|x| *x == 0).unwrap_or(value.len())],
        );
        let path = exe.to_string_lossy();
        let owned = [
            path.to_string(),
            format!("\"{path}\""),
            format!("{path} --background"),
            format!("\"{path}\" --background"),
        ]
        .iter()
        .any(|v| v.eq_ignore_ascii_case(&current));
        match change {
            Some(true) => {
                ensure!(current.is_empty() || owned, "请先关闭旧版登录启动");
                ensure!(
                    cmd.len() <= 260
                        && RegSetKeyValueW(
                            HKEY_CURRENT_USER,
                            key,
                            name,
                            REG_SZ,
                            cmd.as_ptr().cast(),
                            (cmd.len() * 2) as _
                        ) == 0,
                    "登录项写入失败"
                )
            }
            Some(false) if owned => {
                ensure!(
                    RegDeleteKeyValueW(HKEY_CURRENT_USER, key, name) == 0,
                    "登录项移除失败"
                )
            }
            _ => {}
        }
        Ok(owned)
    }
}
// Driver setup succeeded but Task Scheduler rejected the optional action.
const REPAIR_UNAVAILABLE: u32 = 0x20000001;

fn driver_command(remove: bool, target: &str) -> Result<String> {
    ensure!(
        target.is_empty()
            || (!remove && target.len() == 12 && target.bytes().all(|c| c.is_ascii_hexdigit()))
    );
    Ok(if remove {
        "revert".into()
    } else if target.is_empty() {
        "deploy-player".into()
    } else {
        format!("deploy-player {target}")
    })
}

#[test]
fn driver_setup_includes_repair_in_one_invocation() {
    assert_eq!(driver_command(false, "").unwrap(), "deploy-player");
    assert_eq!(
        driver_command(false, "0123456789AB").unwrap(),
        "deploy-player 0123456789AB"
    );
    assert_eq!(driver_command(true, "").unwrap(), "revert");
    assert!(driver_command(false, "0123456789AB extra").is_err());
    assert!(driver_command(true, "0123456789AB").is_err());
}

fn elevate(remove: bool, target: &str) -> Result<u32> {
    let params = driver_command(remove, target)?;
    let tool = std::env::current_exe()?
        .parent()
        .unwrap()
        .join("build/native/install/l2hc-install.exe");
    ensure!(tool.is_file(), "请通过安装包管理驱动");
    let code = run_elevated(&tool, &params)?;
    if !remove && code == REPAIR_UNAVAILABLE {
        write_log("Drivers installed; automatic audio repair unavailable.");
    }
    Ok(code)
}
fn run_elevated(tool: &std::path::Path, args: &str) -> Result<u32> {
    let file = wide(&tool.to_string_lossy());
    let params = wide(args);
    unsafe {
        let mut exec = SHELLEXECUTEINFOW {
            cbSize: size_of::<SHELLEXECUTEINFOW>() as _,
            lpVerb: w!("runas"),
            lpFile: file.as_ptr(),
            lpParameters: params.as_ptr(),
            fMask: SEE_MASK_NOCLOSEPROCESS,
            nShow: SW_HIDE,
            ..Default::default()
        };
        if ShellExecuteExW(&mut exec) == 0 {
            return Ok(GetLastError());
        }
        let _h = OwnedHandle::from_raw_handle(exec.hProcess);
        let mut code = 1;
        WaitForSingleObject(exec.hProcess, INFINITE);
        ensure!(GetExitCodeProcess(exec.hProcess, &mut code) != 0);
        Ok(code)
    }
}
pub fn system_tool(name: &str) -> Result<PathBuf> {
    use std::os::windows::ffi::OsStringExt;
    use windows_sys::Win32::System::SystemInformation::GetSystemDirectoryW;

    let mut dir = [0; MAX_PATH as usize];
    let n = unsafe { GetSystemDirectoryW(dir.as_mut_ptr(), dir.len() as u32) } as usize;
    ensure!(n != 0 && n < dir.len(), "无法定位 Windows 系统目录");
    Ok(PathBuf::from(std::ffi::OsString::from_wide(&dir[..n])).join(name))
}

pub fn drivers(args: &[String]) -> Result<()> {
    let remove = args[0] == "--remove";
    let code = elevate(remove, args.get(1).map_or("", String::as_str))?;
    if remove && code == 0 {
        login(Some(false))?;
    }
    std::process::exit(code as i32)
}
fn icon(hwnd: HWND, action: u32) -> bool {
    unsafe {
        let mut n = NOTIFYICONDATAW {
            cbSize: size_of::<NOTIFYICONDATAW>() as _,
            hWnd: hwnd,
            uID: 1,
            uFlags: NIF_MESSAGE | NIF_ICON | NIF_TIP,
            uCallbackMessage: CALLBACK,
            hIcon: LoadIconW(GetModuleHandleW(null()), 1 as _),
            ..Default::default()
        };
        if n.hIcon.is_null() {
            n.hIcon = LoadIconW(null_mut(), IDI_APPLICATION)
        }
        let tip = wide(&format!(
            "WinClip · FreeClip 2   |   {}",
            dashboard::status()
        ));
        n.szTip[..tip.len()].copy_from_slice(&tip);
        Shell_NotifyIconW(action, &n) != 0
    }
}

pub fn helper() -> PathBuf {
    std::env::current_exe()
        .unwrap_or_default()
        .parent()
        .unwrap_or(std::path::Path::new("."))
        .join("build/native/install/l2hc-install.exe")
}
pub fn warning(s: &str) {
    unsafe {
        MessageBoxW(null_mut(), wide(s).as_ptr(), TITLE, MB_ICONWARNING);
    }
}
pub fn open(path: &str) -> Result<()> {
    unsafe {
        ensure!(
            ShellExecuteW(
                null_mut(),
                w!("open"),
                wide(path).as_ptr(),
                null(),
                null(),
                SW_SHOW
            ) as usize
                > 32,
            "无法打开 {path}"
        );
    }
    Ok(())
}
pub fn driver_action(remove: bool) -> Result<()> {
    use std::os::windows::process::CommandExt;
    let mut target = String::new();
    if !remove {
        let output = std::process::Command::new(helper())
            .arg("targets")
            .creation_flags(CREATE_NO_WINDOW)
            .output()?;
        let raw = String::from_utf8(output.stdout)?;
        let ids: Vec<_> = raw
            .trim()
            .split('|')
            .filter(|s| s.len() == 12 && s.bytes().all(|c| c.is_ascii_hexdigit()))
            .collect();
        ensure!(
            !ids.is_empty(),
            "请在 Windows 中配对并连接 FreeClip 2 后重试。"
        );
        let names = ids
            .iter()
            .map(|id| format!("FreeClip 2   ·   {id}"))
            .collect::<Vec<_>>()
            .join("|");
        let selected = dashboard::pick(&names);
        if selected < 0 {
            return Ok(());
        }
        target = ids[selected as usize].to_string();
    }
    let question = if remove {
        "停止播放、恢复 FreeClip 2 的原厂驱动并移除 L2HC 虚拟耳机？"
    } else {
        "为 FreeClip 2 安装 L2HC 驱动和虚拟耳机，并配置按需运行的音频连接任务？"
    };
    if unsafe {
        MessageBoxW(
            null_mut(),
            wide(question).as_ptr(),
            TITLE,
            MB_YESNO | MB_DEFBUTTON2,
        )
    } != IDYES
    {
        return Ok(());
    }
    PAUSE.store(true, SeqCst);
    let start = Instant::now();
    while *STATUS.lock().unwrap() != "已暂停" {
        ensure!(
            start.elapsed() < Duration::from_secs(20),
            "等待播放停止超时"
        );
        sleep(Duration::from_millis(50));
    }
    let rc = elevate(remove, &target)?;
    ensure!(
        rc == 0 || (!remove && rc == REPAIR_UNAVAILABLE),
        "驱动操作失败（{rc}），请检查驱动包和本次启动设置。"
    );
    if remove {
        login(Some(false))?;
    } else {
        PAUSE.store(false, SeqCst)
    }
    Ok(())
}
unsafe extern "system" fn proc(hwnd: HWND, msg: u32, wp: usize, lp: isize) -> isize {
    unsafe {
        match msg {
            WM_CLOSE => dashboard::quit(),
            WM_TIMER | REFRESH => {
                dashboard::tick();
                let text = wide(&format!(
                    "WinClip · FreeClip 2   |   {}",
                    dashboard::status()
                ));
                let mut old = [0u16; 128];
                GetWindowTextW(hwnd, old.as_mut_ptr(), 128);
                if old[..text.len()] != text {
                    SetWindowTextW(hwnd, text.as_ptr());
                    icon(hwnd, NIM_MODIFY);
                }
            }
            CALLBACK if lp as u32 == WM_RBUTTONUP => {
                SetForegroundWindow(hwnd);
                dashboard::show_menu()
            }
            CALLBACK if lp as u32 == WM_LBUTTONUP => dashboard::show(true),
            SHOW => dashboard::show(false),
            _ if msg >= 0xc000 && msg == RegisterWindowMessageW(w!("TaskbarCreated")) => {
                icon(hwnd, NIM_ADD);
            }
            _ => return DefWindowProcW(hwnd, msg, wp, lp),
        }
        0
    }
}
pub fn run(args: &[String]) -> Result<()> {
    let background = args.iter().any(|s| s == "--background");
    unsafe {
        let Some(_lock) = mutex(r"Local\L2HC.Tray")? else {
            let h = FindWindowW(CLASS, null());
            if !h.is_null() && !background {
                PostMessageW(h, SHOW, 0, 0);
            }
            return Ok(());
        };
        if let Ok(v) = std::fs::read_to_string(home().join("rust-mode"))
            && let Ok(mode @ (0 | 48 | 320 | 640 | 960)) = v.parse::<usize>()
        {
            MODE.store(mode, SeqCst)
        }
        if let Ok(v) = std::fs::read_to_string(home().join("rust-theme"))
            && let Ok(t @ 0..=2) = v.parse::<usize>()
        {
            THEME.store(t, SeqCst)
        }
        // Allow an update to restart a disconnected player without starting audio.
        PAUSE.store(args.iter().any(|s| s == "--paused"), SeqCst);
        dashboard::init();
        let inst = GetModuleHandleW(null());
        let wc = WNDCLASSW {
            lpfnWndProc: Some(proc),
            hInstance: inst,
            lpszClassName: CLASS,
            hCursor: LoadCursorW(null_mut(), IDC_ARROW),
            hIcon: LoadIconW(inst, 1 as _),
            ..Default::default()
        };
        ensure!(RegisterClassW(&wc) != 0);
        let hwnd = CreateWindowExW(
            0,
            CLASS,
            TITLE,
            0,
            0,
            0,
            0,
            0,
            null_mut(),
            null_mut(),
            inst,
            null(),
        );
        ensure!(!hwnd.is_null() && icon(hwnd, NIM_ADD), "tray icon");
        TRAY.store(hwnd, SeqCst);
        SetTimer(hwnd, 1, 500, None);
        let worker = thread::spawn(|| {
            if let Err(e) = watch(0) {
                log(&format!("播放失败 {e}"))
            }
        });
        let recovery = thread::spawn(|| {
            if let Err(e) = audio::recovery::monitor() {
                write_log(&format!("Loopback mute monitor unavailable: {e:#}"));
            }
        });
        if !background {
            dashboard::show(false);
        }
        dashboard::exec();
        STOP.store(true, SeqCst);
        TRAY.store(null_mut(), SeqCst);
        KillTimer(hwnd, 1);
        icon(hwnd, NIM_DELETE);
        worker.join().unwrap();
        let _ = recovery.join();
        DestroyWindow(hwnd);
        dashboard::shutdown();
        Ok(())
    }
}
