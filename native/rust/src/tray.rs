use super::*;
use std::os::windows::io::{AsRawHandle, FromRawHandle, OwnedHandle};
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
    if remove && target == "--purge" {
        return Ok("purge".into());
    }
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
    assert_eq!(driver_command(true, "--purge").unwrap(), "purge");
    assert!(driver_command(false, "--purge").is_err());
    assert!(driver_command(true, "--purge extra").is_err());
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

fn selected_address(value: &str) -> Option<u64> {
    if value.len() != 12 || !value.bytes().all(|b| b.is_ascii_hexdigit()) {
        return None;
    }
    u64::from_str_radix(value, 16).ok().filter(|&a| a != 0)
}
fn configured_address() -> Option<u64> {
    let mut path = [0u16; 260];
    if unsafe {
        SHGetFolderPathW(
            null_mut(),
            CSIDL_PROGRAM_FILES as i32,
            null_mut(),
            0,
            path.as_mut_ptr(),
        )
    } < 0
    {
        return None;
    }
    let dir = String::from_utf16(&path[..path.iter().position(|&x| x == 0)?]).ok()?;
    let config =
        std::fs::read_to_string(PathBuf::from(dir).join(r"WinClipDriver\device.txt")).ok()?;
    selected_address(config.split_whitespace().next()?)
}

#[test]
fn release_only_an_exact_configured_address() {
    assert_eq!(selected_address("0123456789ab"), Some(0x0123456789ab));
    for value in [
        "",
        "000000000000",
        "123456789ab",
        "0123456789ab extra",
        "0123456789ag",
    ] {
        assert_eq!(selected_address(value), None);
    }
}

// Run as the interactive user, never in the elevated driver helper. Don't
// follow junctions or recurse into backups, bonds, or unknown files.
fn clear_settings(dir: &std::path::Path) -> Result<()> {
    use std::io::ErrorKind;
    use std::os::windows::fs::MetadataExt;
    use windows_sys::Win32::Storage::FileSystem::FILE_ATTRIBUTE_REPARSE_POINT;
    let meta = match dir.symlink_metadata() {
        Err(e) if e.kind() == ErrorKind::NotFound => return Ok(()),
        result => result?,
    };
    ensure!(
        meta.is_dir() && meta.file_attributes() & FILE_ATTRIBUTE_REPARSE_POINT == 0,
        "设置目录异常，已保留"
    );
    for name in [
        "adaptive-default",
        "native.log",
        "native.stop",
        "preferences.json",
        "rust-auto-connect",
        "update-check",
        "disable-updates",
        "rust-mode",
        "rust-theme",
        "rust-hearing-protection",
        "rust.log",
        "rust.old",
        "tray.log",
        "winclip-hidden-output",
    ] {
        let path = dir.join(name);
        match path.symlink_metadata() {
            Err(e) if e.kind() == ErrorKind::NotFound => continue,
            result => {
                let file = result?;
                ensure!(
                    file.is_file() && file.file_attributes() & FILE_ATTRIBUTE_REPARSE_POINT == 0,
                    "设置文件异常，已保留"
                );
                std::fs::remove_file(path)?;
            }
        }
    }
    if dir.read_dir()?.next().is_none() {
        std::fs::remove_dir(dir)?;
    }
    Ok(())
}

#[test]
fn purge_preserves_backups_pairing_and_unrelated_files() -> Result<()> {
    use std::fs;
    let dir = std::env::temp_dir().join(format!(
        "winclip-test-{}-{}",
        std::process::id(),
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)?
            .as_nanos()
    ));
    fs::create_dir(&dir)?;
    fs::create_dir(dir.join("backups"))?;
    let keep = ["backups/rust.log", "pairing.dpapi", "notes.txt"];
    let clear = [
        "rust.log",
        "rust.old",
        "rust-theme",
        "rust-hearing-protection",
        "winclip-hidden-output",
        "preferences.json",
    ];
    for name in keep.iter().chain(&clear) {
        fs::write(dir.join(name), b"test")?;
    }
    clear_settings(&dir)?;
    clear_settings(&dir)?;
    for name in clear {
        assert!(!dir.join(name).exists());
    }
    for name in keep {
        assert_eq!(fs::read(dir.join(name))?, b"test");
        fs::remove_file(dir.join(name))?;
    }
    fs::remove_dir(dir.join("backups"))?;
    clear_settings(&dir)?;
    assert!(!dir.exists());
    clear_settings(&dir)
}

pub fn drivers(args: &[String]) -> Result<()> {
    ensure!(args.len() <= 2, "无效的驱动参数");
    let remove = args[0] == "--remove";
    let target = args.get(1).map_or("", String::as_str);
    let released = if !remove
        && let Some(peer) = selected_address(target)
        && audio::release_stereo(peer)?
    {
        Some(peer)
    } else {
        None
    };
    let result = elevate(remove, target);
    if !matches!(result, Ok(0 | REPAIR_UNAVAILABLE))
        && let Some(peer) = released
    {
        let _ = audio::resume_stereo(peer);
    }
    let code = result?;
    if remove && code == 0 {
        login(Some(false))?;
        if target == "--purge" {
            clear_settings(&home())?;
        }
    }
    std::process::exit(code as i32)
}
fn tooltip() -> Vec<u16> {
    let model = connection().model();
    wide(&format!("WinClip · {model}   |   {}", dashboard::status()))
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
        let tip = tooltip();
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

// The running copy can be portable. Use the same registered installation
// as Windows Apps, and never pass through command-line flags such as /S.
fn uninstall_command(value: &str, icon: &str) -> Result<std::process::Command> {
    let path = std::path::Path::new(
        value
            .strip_prefix('"')
            .and_then(|v| v.strip_suffix('"'))
            .unwrap_or(value),
    );
    let dir = path
        .parent()
        .filter(|_| path.is_absolute())
        .ok_or_else(|| anyhow::anyhow!("WinClip 卸载路径无效"))?;
    ensure!(
        path.file_name()
            .is_some_and(|s| s.eq_ignore_ascii_case("Uninstall.exe"))
            && ["WinClip.exe", "L2HC.exe", "ClipPatch.exe"]
                .iter()
                .any(|name| dir.join(name).as_os_str().eq_ignore_ascii_case(icon)),
        "WinClip 卸载信息不匹配，请检查 Windows 的「已安装的应用」"
    );
    Ok(std::process::Command::new(path))
}

fn registered_uninstaller() -> Result<std::process::Command> {
    let read = |name: *const u16| -> Result<String> {
        let mut buf = [0u16; 1024];
        let mut bytes = size_of_val(&buf) as u32;
        let rc = unsafe {
            RegGetValueW(
                HKEY_CURRENT_USER,
                w!("Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\L2HCNative"),
                name,
                RRF_RT_REG_SZ,
                null_mut(),
                buf.as_mut_ptr().cast(),
                &mut bytes,
            )
        };
        ensure!(
            rc == ERROR_SUCCESS,
            "未找到 WinClip 的卸载信息，请检查 Windows 的「已安装的应用」"
        );
        Ok(String::from_utf16(
            &buf[..buf.iter().position(|&v| v == 0).unwrap_or(buf.len())],
        )?)
    };
    let cmd = uninstall_command(&read(w!("UninstallString"))?, &read(w!("DisplayIcon"))?)?;
    ensure!(
        std::path::Path::new(cmd.get_program()).is_file(),
        "缺少 WinClip 卸载程序，请先修复安装"
    );
    Ok(cmd)
}

pub fn open_uninstaller() -> Result<()> {
    // NSIS asks first, then closes the tray. Waiting here would prevent
    // the tray from processing WM_CLOSE, and cancelling must leave it alive.
    registered_uninstaller()?
        .spawn()
        .map_err(|e| anyhow::anyhow!("无法打开 WinClip 卸载向导，{e}"))?;
    Ok(())
}

#[test]
#[ignore = "read-only check of a local installation"]
fn check_registered_uninstaller_without_launching() {
    let cmd = registered_uninstaller().unwrap();
    assert_eq!(cmd.get_args().count(), 0);
    println!("Uninstall wizard: {:?}", cmd.get_program());
}

#[test]
fn only_launch_the_registered_interactive_uninstaller() {
    let file = r"C:\Apps\测试 目录\Uninstall.exe";
    for player in ["WinClip.exe", "L2HC.exe", "ClipPatch.exe"] {
        let icon = format!(r"C:\Apps\测试 目录\{player}");
        let cmd = uninstall_command(&format!("\"{file}\""), &icon).unwrap();
        assert_eq!(cmd.get_program(), file);
        assert_eq!(cmd.get_args().count(), 0);
    }
    for bad in [
        r#""C:\Apps\测试 目录\Uninstall.exe" /S"#,
        r"C:\Other\Uninstall.exe",
        r"C:\Apps\测试 目录\WinClip.exe",
        r"Uninstall.exe",
        "",
    ] {
        assert!(uninstall_command(bad, r"C:\Apps\测试 目录\WinClip.exe").is_err());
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
unsafe extern "system" fn proc(hwnd: HWND, msg: u32, wp: usize, lp: isize) -> isize {
    unsafe {
        match msg {
            WM_CLOSE => dashboard::quit(),
            WM_TIMER if wp == 2 && !USER_MODE => update::check(false),
            WM_TIMER | REFRESH => {
                dashboard::tick();
                let text = tooltip();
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
// The authorized helper waits on this thread's mutex, including on crash.
// Never hold the lease for diagnostics, setup or a second tray invocation.
struct DriverSession {
    lease: OwnedHandle,
    done: OwnedHandle,
    failed: OwnedHandle,
}
impl DriverSession {
    fn start() -> Result<Self> {
        let create = |name: &str, mutex: bool| -> Result<OwnedHandle> {
            let name = wide(&format!(r"Global\WinClip.Driver.{name}"));
            unsafe {
                let raw = if mutex {
                    CreateMutexW(null(), 1, name.as_ptr())
                } else {
                    CreateEventW(null(), 1, 0, name.as_ptr())
                };
                let err = GetLastError();
                ensure!(!raw.is_null(), "driver IPC {err}");
                let handle = OwnedHandle::from_raw_handle(raw);
                ensure!(err != ERROR_ALREADY_EXISTS, "驱动切换尚未结束");
                Ok(handle)
            }
        };
        let lease = create("Lease", true)?;
        let ready = create("Ready", false)?;
        let done = create("Done", false)?;
        let failed = create("Failed", false)?;
        let mut released = None;
        if let Some(peer) = configured_address() {
            radio::complete_pending_sink(peer)?;
            if audio::release_stereo(peer)? {
                released = Some(peer);
            }
        }
        let result = Self::begin(lease, ready, done, failed);
        if result.is_err()
            && let Some(peer) = released
        {
            let _ = audio::resume_stereo(peer);
        }
        result
    }
    fn begin(
        lease: OwnedHandle,
        ready: OwnedHandle,
        done: OwnedHandle,
        failed: OwnedHandle,
    ) -> Result<Self> {
        use std::os::windows::process::CommandExt;
        let mut cmd = if helper().is_file() {
            let mut cmd = std::process::Command::new(helper());
            cmd.arg("run-session");
            cmd
        } else {
            let mut cmd = std::process::Command::new(system_tool("schtasks.exe")?);
            cmd.args(["/Run", "/TN", r"\WinClip-DriverSession-v1"]);
            cmd
        };
        let status = cmd.creation_flags(CREATE_NO_WINDOW).status()?;
        ensure!(
            status.success(),
            "无法启动驱动切换任务，请重新运行 WinClip 安装程序"
        );
        let session = Self {
            lease,
            done,
            failed,
        };
        let result = session.wait(&ready);
        if result != WAIT_OBJECT_0 {
            unsafe {
                ReleaseMutex(session.lease.as_raw_handle());
            }
            anyhow::bail!("无法启用 L2HC 驱动，请检查耳机配对和驱动安装 ({result})");
        }
        write_log("Driver session ready");
        Ok(session)
    }
    fn wait(&self, success: &OwnedHandle) -> u32 {
        let events = [success.as_raw_handle(), self.failed.as_raw_handle()];
        unsafe { WaitForMultipleObjects(2, events.as_ptr(), 0, 30000) }
    }
    fn finish(self) -> Result<()> {
        ensure!(unsafe { ReleaseMutex(self.lease.as_raw_handle()) } != 0);
        let result = self.wait(&self.done);
        ensure!(
            result == WAIT_OBJECT_0,
            "未能确认 Windows 原厂驱动已恢复 ({result})"
        );
        write_log("Driver session ended, Windows A2DP restored");
        Ok(())
    }
}

pub fn run(args: &[String]) -> Result<()> {
    let background = args.iter().any(|s| s == "--background");
    unsafe {
        // Wait out a previous tray's A2DP handoff instead of sending SHOW
        // to its stopped event loop.
        const RESTORING: &str = r"Local\WinClip.RestoringAudio";
        let start = Instant::now();
        let _lock = loop {
            if let Some(lock) = mutex(r"Local\L2HC.Tray")? {
                break lock;
            }
            if mutex(RESTORING)?.is_none() && start.elapsed() < Duration::from_secs(30) {
                sleep(Duration::from_millis(100));
                continue;
            }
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
        if SHARED_USB {
            // Only an explicit opt-out can remove the limit.
            let setting = std::fs::read_to_string(home().join("rust-hearing-protection"));
            HEARING_PROTECTION.store(setting.as_deref().ok() != Some("off"), SeqCst);
        }
        let drivers = if USER_MODE {
            None
        } else {
            let drivers = DriverSession::start().inspect_err(|e| {
                if !background {
                    warning(&format!("{e:#}"));
                }
            })?;
            let _com = audio::Com::new()?;
            if let Err(e) = audio::session_output(true) {
                write_log(&format!("Enable audio output: {e:#}"));
            }
            Some(drivers)
        };
        *connection() = Connection::new();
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
        if !USER_MODE {
            SetTimer(hwnd, 2, 3600000, None);
            update::check(false);
        }
        let bluetooth = drivers.as_ref().map(|_| thread::spawn(radio::monitor));
        let worker = thread::spawn(|| watch(0).inspect_err(|e| log(&format!("播放失败 {e}"))));
        let recovery = drivers.as_ref().map(|_| {
            thread::spawn(|| {
                if let Err(e) = audio::recovery::monitor() {
                    write_log(&format!("Loopback mute monitor unavailable: {e:#}"));
                }
            })
        });
        if !background {
            dashboard::show(false);
        }
        dashboard::exec();
        let _restoring = mutex(RESTORING).ok();
        STOP.store(true, SeqCst);
        TRAY.store(null_mut(), SeqCst);
        KillTimer(hwnd, 1);
        KillTimer(hwnd, 2);
        icon(hwnd, NIM_DELETE);
        let playback = worker.join().unwrap();
        for monitor in bluetooth.into_iter().chain(recovery) {
            let _ = monitor.join();
        }
        let Some(drivers) = drivers else {
            DestroyWindow(hwnd);
            dashboard::shutdown();
            if home().join("restore.json").try_exists()? {
                warning("未能确认原厂蓝牙驱动已恢复。请保留恢复记录并运行 WinClip.exe --restore。");
                anyhow::bail!("原厂蓝牙驱动尚未确认");
            }
            return playback;
        };
        // Qt owns the main thread's COM apartment by this point.
        if let Ok(Err(e)) = thread::spawn(|| {
            let _com = audio::Com::new()?;
            audio::session_output(false)
        })
        .join()
        {
            write_log(&format!("Hide audio output: {e:#}"));
        }
        let online = {
            let state = connection();
            state.online == Some(true) && state.disconnect.is_none() && state.requested
        };
        let peer =
            radio::installed_peer().filter(|&peer| online && radio::connected(peer) == Some(true));
        let restored = drivers.finish();
        if restored.is_ok()
            && let Some(peer) = peer
            && let Ok(Err(e)) = thread::spawn(move || audio::resume_stereo(peer)).join()
        {
            write_log(&format!(
                "Stock driver started, stereo output not confirmed: {e:#}"
            ));
        }
        DestroyWindow(hwnd);
        dashboard::shutdown();
        restored.inspect_err(|e| warning(&format!("{e:#}")))
    }
}
