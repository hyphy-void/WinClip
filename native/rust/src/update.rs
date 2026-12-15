use super::*;
use std::os::windows::ffi::OsStrExt;

unsafe extern "C" {
    fn check_update(manual: bool, portable: *const u16) -> i32;
    #[cfg(test)]
    fn update_self_test() -> bool;
}

#[test]
fn validates_release_and_rejects_tampering() {
    assert!(unsafe { update_self_test() });
}

static CHECKING: AtomicBool = AtomicBool::new(false);

pub fn check(manual: bool) {
    if CHECKING.swap(true, SeqCst) {
        if manual {
            tray::warning("正在检查或下载更新，请稍候。");
        }
        return;
    }
    thread::spawn(move || {
        let stamp = home().join("update-check");
        let recent = stamp
            .metadata()
            .and_then(|m| m.modified())
            .is_ok_and(|t| t.elapsed().is_ok_and(|d| d < Duration::from_secs(86400)));
        if manual || (!recent && !home().join("disable-updates").exists()) {
            let result = unsafe { check_update(manual, std::ptr::null()) };
            if result < 0 {
                write_log("GitHub update check, download or verification failed");
                if manual {
                    tray::warning("无法获取或验证 GitHub 更新，请检查网络后重试。");
                }
            } else {
                let _ = std::fs::create_dir_all(home());
                let _ = std::fs::write(stamp, []);
            }
        }
        CHECKING.store(false, SeqCst);
    });
}

// Explicit command for portable installations. No arbitrary source or target path.
pub fn portable() -> Result<()> {
    let exe = std::env::current_exe()?;
    let dir = exe.parent().unwrap();
    ensure!(dir.join("WinClip.portable").is_file() && !dir.join("Uninstall.exe").exists());
    let dest: Vec<u16> = dir.as_os_str().encode_wide().chain([0]).collect();
    ensure!(
        unsafe { check_update(false, dest.as_ptr()) } >= 0,
        "更新校验或下载失败"
    );
    Ok(())
}
