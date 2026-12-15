//! AudioEndpointBuilder can remove the render endpoint without stopping
//! the root audio device. Never restart an active or user-disabled output.
use super::*;
use std::time::{Duration, Instant};
use windows_sys::{
    Win32::Devices::{DeviceAndDriverInstallation::*, Properties::*},
    core::w,
};

const ACTIVE_OR_DISABLED: DEVICE_STATE =
    DEVICE_STATE(DEVICE_STATE_ACTIVE.0 | DEVICE_STATE_DISABLED.0);

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Action {
    Toggle,
    Configure,
    Enable,
    Connecting,
}

// Keep the ordinary connection controls available even while PnP briefly
// withdraws the device instance. Only the supervisor can request a restart.
static WAITING_SINCE: std::sync::Mutex<Option<Instant>> = std::sync::Mutex::new(None);
pub fn waiting() -> bool {
    WAITING_SINCE
        .lock()
        .unwrap()
        .is_some_and(|t| t.elapsed() < Duration::from_secs(12))
}
pub fn stalled() -> bool {
    WAITING_SINCE
        .lock()
        .unwrap()
        .is_some_and(|t| t.elapsed() >= Duration::from_secs(12))
}

pub fn action(installed: bool, has_volume: bool) -> Action {
    if !installed {
        return Action::Configure;
    }
    if has_volume {
        return Action::Toggle;
    }
    let state = output_state();
    if matches!(state, Ok(Some(DEVICE_STATE_DISABLED))) {
        return Action::Enable;
    }
    if WAITING_SINCE.lock().unwrap().is_some() {
        return Action::Connecting;
    }
    diagnose(state, running_instance).0
}

fn restart_target() -> Option<String> {
    diagnose(output_state(), running_instance).1
}

// Capture and the reconnect loop run on the same thread. Never include
// diagnostic loopbacks or volume controls for unrelated Windows outputs.
thread_local! {
    static LAST_VOLUME: std::cell::Cell<Option<(f32, bool)>> = const { std::cell::Cell::new(None) };
}

pub(super) fn remember_volume(level: f32, muted: bool) {
    LAST_VOLUME.set(Some((level, muted)));
}

fn protect_volume(level: f32, muted: bool) -> Result<()> {
    unsafe {
        let v: IAudioEndpointVolume = endpoint()?.1.Activate(CLSCTX_ALL, None)?;
        if muted && !v.GetMute()?.as_bool() {
            v.SetMute(true, std::ptr::null())?;
        }
        if v.GetMasterVolumeLevelScalar()? > level {
            v.SetMasterVolumeLevelScalar(level, std::ptr::null())?;
        }
    }
    Ok(())
}

// Driven by the playback supervisor, including when both windows are hidden.
#[derive(Default)]
pub struct AutoRepair {
    missing: Option<(String, Instant)>,
    attempted: bool,
    last_attempt: Option<Instant>,
    volume: Option<(f32, bool)>,
}

impl AutoRepair {
    fn due(&mut self, now: Instant, target: Option<String>) -> bool {
        let Some(id) = target else {
            self.missing = None;
            return false;
        };
        let Some((_, since)) = self.missing.as_ref().filter(|(old, _)| old == &id) else {
            self.missing = Some((id, now));
            return false;
        };
        if self.attempted
            || now.duration_since(*since) < Duration::from_millis(600)
            || self
                .last_attempt
                .is_some_and(|t| now.duration_since(t) < Duration::from_secs(30))
        {
            return false;
        }
        self.attempted = true;
        self.last_attempt = Some(now);
        true
    }

    fn recovered(&mut self) {
        self.missing = None;
        self.attempted = false;
    }

    pub fn probe(&mut self) -> Result<()> {
        if crate::home().join("winclip-hidden-output").is_file() {
            session_output(true)?;
        }
        let result = ready();
        if result.is_ok() {
            if let Some((level, muted)) = self.volume {
                protect_volume(level, muted)?;
                self.volume = None;
            }
            if let Some(start) = WAITING_SINCE.lock().unwrap().take() {
                crate::write_log(&format!(
                    "L2HC Audio output ready after {} ms",
                    start.elapsed().as_millis()
                ));
            }
            self.recovered();
        } else if !self.attempted && !crate::paused() && !crate::STOP.load(crate::SeqCst) {
            let target = restart_target();
            let now = Instant::now();
            if target.is_some() {
                WAITING_SINCE.lock().unwrap().get_or_insert(now);
            }
            if crate::paused() || crate::STOP.load(crate::SeqCst) || !self.due(now, target) {
                return result;
            }
            match request_restart() {
                Ok(()) => {
                    self.volume = LAST_VOLUME.get();
                    crate::write_log("L2HC Audio automatic repair requested");
                }
                Err(e) => {
                    crate::write_log(&format!("L2HC Audio automatic repair unavailable: {e}"))
                }
            }
        }
        result
    }
}

fn request_restart() -> Result<()> {
    use std::os::windows::process::CommandExt;
    use windows_sys::Win32::System::Threading::CREATE_NO_WINDOW;
    // No elevation or interactive fallback. The pre-authorized task accepts
    // no parameters and runs only the system PnPUtil for ROOT\L2hcAudio.
    let helper = crate::tray::helper();
    let mut command = if helper.is_file() {
        // Installed builds verify the task definition before running it.
        let mut cmd = std::process::Command::new(helper);
        cmd.arg("run-repair");
        cmd
    } else {
        // Portable builds can reuse the task registered by a previous install.
        let mut cmd = std::process::Command::new(crate::tray::system_tool("schtasks.exe")?);
        cmd.args(["/Run", "/TN", r"\L2HC-AudioRepair-v1"]);
        cmd
    };
    let status = command.creation_flags(CREATE_NO_WINDOW).status()?;
    ensure!(status.success(), "repair task {status}");
    Ok(())
}

#[test]
fn auto_repair_once_per_confirmed_outage() {
    let mut repair = AutoRepair::default();
    let start = Instant::now();
    let time = |seconds| start + Duration::from_secs(seconds);
    let target = || Some(r"ROOT\MEDIA\0001".to_owned());
    assert!(!repair.due(time(0), target()));
    assert!(!repair.due(start + Duration::from_millis(400), target()));
    assert!(!repair.due(time(3), None));
    assert!(!repair.due(time(6), target()));
    assert!(repair.due(time(6) + Duration::from_millis(600), target()));
    assert!(!repair.due(time(12), target()));
    repair.recovered();
    assert!(!repair.due(time(15), target()));
    assert!(!repair.due(time(18), target()));
    assert!(!repair.due(time(36), target()));
    assert!(repair.due(time(37), target()));
    assert!(!repair.due(time(99), target()));
}

fn output_state() -> Result<Option<DEVICE_STATE>> {
    let (_, device) = find_endpoint(ACTIVE_OR_DISABLED)?;
    Ok(device.map(|d| unsafe { d.GetState() }).transpose()?)
}

fn diagnose(
    state: Result<Option<DEVICE_STATE>>,
    instance: impl FnOnce() -> Option<String>,
) -> (Action, Option<String>) {
    match state {
        Ok(Some(DEVICE_STATE_DISABLED)) => (Action::Enable, None),
        Ok(None) => match instance() {
            Some(id) => (Action::Connecting, Some(id)),
            None => (Action::Configure, None),
        },
        _ => (Action::Configure, None),
    }
}

fn unique_instance(ids: &[u16]) -> Option<String> {
    let mut list = ids.split(|&v| v == 0).filter(|id| !id.is_empty());
    let id = String::from_utf16(list.next()?).ok()?.to_ascii_uppercase();
    let number = id.strip_prefix(r"ROOT\MEDIA\")?;
    (list.next().is_none() && number.len() == 4 && number.bytes().all(|b| b.is_ascii_digit()))
        .then_some(id)
}

fn running_instance() -> Option<String> {
    let flags = CM_GETIDLIST_FILTER_SERVICE | CM_GETIDLIST_FILTER_PRESENT;
    let service = w!("L2hcAudio");
    unsafe {
        let mut n = 0;
        if CM_Get_Device_ID_List_SizeW(&mut n, service, flags) != CR_SUCCESS {
            return None;
        }
        let mut ids = vec![0; n as usize];
        if CM_Get_Device_ID_ListW(service, ids.as_mut_ptr(), n, flags) != CR_SUCCESS {
            return None;
        }
        let id = unique_instance(&ids)?;
        let (mut node, mut status, mut problem) = (0, 0, 0);
        if CM_Locate_DevNodeW(&mut node, ids.as_ptr(), 0) != CR_SUCCESS
            || CM_Get_DevNode_Status(&mut status, &mut problem, node, 0) != CR_SUCCESS
            || status & DN_STARTED == 0
            || problem != 0
        {
            return None;
        }
        let mut hardware = [0u16; 256];
        let (mut size, mut ty) = (size_of_val(&hardware) as u32, 0);
        if CM_Get_DevNode_PropertyW(
            node,
            &DEVPKEY_Device_HardwareIds,
            &mut ty,
            hardware.as_mut_ptr().cast(),
            &mut size,
            0,
        ) != CR_SUCCESS
            || ty != DEVPROP_TYPE_STRING_LIST
        {
            return None;
        }
        hardware
            .split(|&v| v == 0)
            .any(|v| String::from_utf16_lossy(v).eq_ignore_ascii_case(r"ROOT\L2hcAudio"))
            .then_some(id)
    }
}

#[test]
fn repair_only_when_output_is_missing_and_driver_running() {
    let instance = || Some(r"ROOT\MEDIA\0001".to_owned());
    assert_eq!(
        diagnose(Ok(None), instance),
        (Action::Connecting, instance())
    );
    assert_eq!(diagnose(Ok(None), || None), (Action::Configure, None));
    assert_eq!(
        diagnose(Ok(Some(DEVICE_STATE_DISABLED)), instance),
        (Action::Enable, None)
    );
    assert_eq!(diagnose(Ok(Some(DEVICE_STATE_ACTIVE)), instance).1, None);
    assert_eq!(
        diagnose(Err(anyhow::anyhow!("multiple L2HC endpoints")), instance).1,
        None
    );
}

#[test]
fn restart_only_one_root_media_instance() {
    let parse = |s: &str| unique_instance(&s.encode_utf16().collect::<Vec<_>>());
    assert_eq!(
        parse("root\\media\\0001\0\0").as_deref(),
        Some(r"ROOT\MEDIA\0001")
    );
    for bad in [
        "",
        "ROOT\\MEDIA\\0001\0ROOT\\MEDIA\\0002\0\0",
        r"USB\MEDIA\0001",
        r"ROOT\MEDIA\0001 /force",
    ] {
        assert_eq!(parse(bad), None);
    }
}

#[test]
#[ignore = "read-only check requiring an active L2HC Audio endpoint"]
fn active_output_blocks_restart() {
    let _com = Com::new().unwrap();
    ready().unwrap();
    assert_eq!(output_state().unwrap(), Some(DEVICE_STATE_ACTIVE));
    assert!(running_instance().is_some());
    assert_eq!(restart_target(), None);
    assert_eq!(action(true, true), Action::Toggle);
    assert_ne!(action(true, false), Action::Connecting);
}
