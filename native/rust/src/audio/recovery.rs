use super::*;
use std::collections::HashMap;
use std::sync::atomic::Ordering::SeqCst;
use std::time::{Duration, Instant};

const WINDOW: Duration = Duration::from_secs(1);
const GRACE: Duration = Duration::from_secs(2);
const RETRY_LIMIT: Duration = Duration::from_secs(30);

struct Pending {
    muted_at: Instant,
    last_recording: Option<Instant>,
}

#[derive(Default)]
struct Recovery {
    // No known start time for clients already present at the first poll.
    mics: HashMap<u32, Option<Instant>>,
    last_mute: Option<bool>,
    last_seen: Option<Instant>,
    pending: Option<Pending>,
}

impl Recovery {
    // None is a temporary loss of the loopback during a Bluetooth retry.
    // Never infer mute from silent samples or from the endpoint volume.
    fn update(&mut self, now: Instant, muted: Option<bool>, mics: &[u32]) -> bool {
        if self.last_seen.is_some_and(|t| now > t + RETRY_LIMIT) {
            *self = Self::default();
        }
        self.mics.retain(|pid, _| mics.contains(pid));
        for &pid in mics {
            self.mics.entry(pid).or_insert(self.last_mute.map(|_| now));
        }
        if let Some(mute) = muted {
            self.last_seen = Some(now);
            if !mute {
                self.pending = None;
            } else if self.last_mute == Some(false) {
                self.pending = Some(Pending {
                    muted_at: now,
                    last_recording: None,
                });
            }
            self.last_mute = muted;
        }
        let Some(p) = &mut self.pending else {
            return false;
        };
        // Ignore capture clients already running before dictation, such as
        // the Windows Settings input meter. Allow either event to arrive first.
        let recording = self.mics.values().flatten().any(|&start| {
            start + WINDOW >= p.muted_at
                && (start <= p.muted_at + WINDOW || p.last_recording.is_some())
        });
        if recording {
            p.last_recording = Some(now);
            return false;
        }
        let Some(last) = p.last_recording else {
            if now > p.muted_at + WINDOW {
                self.pending = None;
            }
            return false;
        };
        if now < last + GRACE || muted.is_none() {
            return false;
        }
        self.pending = None;
        true
    }
}

pub(super) fn sessions(device: &IMMDevice) -> Result<Vec<IAudioSessionControl2>> {
    unsafe {
        let manager: IAudioSessionManager2 = device.Activate(CLSCTX_ALL, None)?;
        let list = manager.GetSessionEnumerator()?;
        let mut active = Vec::new();
        for i in 0..list.GetCount()? {
            let session = list.GetSession(i)?;
            if session.GetState()? == AudioSessionStateActive {
                active.push(session.cast()?);
            }
        }
        Ok(active)
    }
}

// Read session metadata only. Never open a microphone stream.
fn recording_pids(en: &IMMDeviceEnumerator) -> Result<Vec<u32>> {
    unsafe {
        let devices = en.EnumAudioEndpoints(eCapture, DEVICE_STATE_ACTIVE)?;
        let mut pids = Vec::new();
        for i in 0..devices.GetCount()? {
            for session in sessions(&devices.Item(i)?)? {
                pids.push(session.GetProcessId()?);
            }
        }
        Ok(pids)
    }
}

fn own_volume() -> Result<Option<ISimpleAudioVolume>> {
    for s in sessions(&endpoint()?.1)? {
        if unsafe { s.GetProcessId()? } == std::process::id() {
            return Ok(Some(s.cast()?));
        }
    }
    Ok(None)
}

fn poll(
    state: &mut Recovery,
    now: Instant,
    mics: &[u32],
    volume: Option<&ISimpleAudioVolume>,
) -> Result<bool> {
    unsafe {
        let muted = volume
            .map(|v| v.GetMute().map(|m| m.as_bool()))
            .transpose()?;
        if state.update(now, muted, mics)
            && let Some(v) = volume
            && v.GetMute()?.as_bool()
        {
            v.SetMute(false, std::ptr::null())?;
            state.last_mute = Some(false);
            return Ok(true);
        }
        Ok(false)
    }
}

// Keep COM enumeration out of the 10 ms audio pump and keep tracking the
// recording even when the streaming session is being rebuilt.
pub(crate) fn monitor() -> Result<()> {
    let _com = Com::new()?;
    let en = unsafe { CoCreateInstance(&MMDeviceEnumerator, None, CLSCTX_ALL)? };
    let mut state = Recovery::default();
    let mut failed = false;
    let mut next_identity = Instant::now();
    let mut identity_failed = false;
    loop {
        std::thread::sleep(Duration::from_millis(400));
        if crate::STOP.load(SeqCst) {
            break;
        }
        // Windows can republish the virtual speakers with factory properties
        // while offline, or before a Bluetooth handshake that never succeeds.
        if Instant::now() >= next_identity {
            let result = sync_identity();
            if let Err(e) = &result
                && !identity_failed
            {
                crate::write_log(&format!("endpoint metadata: {e:#}"));
            }
            identity_failed = result.is_err();
            next_identity = Instant::now() + Duration::from_secs(2);
        }
        let streaming = crate::STREAMING.load(SeqCst);
        if crate::paused() || (!streaming && state.pending.is_none()) {
            state = Recovery::default();
            continue;
        }
        let was_muted = state.last_mute;
        let result = (|| -> Result<bool> {
            let mics = recording_pids(&en)?;
            let volume = if streaming { own_volume()? } else { None };
            poll(&mut state, Instant::now(), &mics, volume.as_ref())
        })();
        match &result {
            Ok(true) => crate::write_log("Restored L2HC loopback session after recording"),
            Ok(false) if state.last_mute == Some(true) && was_muted != Some(true) => {
                crate::write_log("L2HC loopback session muted");
            }
            Ok(false) if state.last_mute == Some(false) && was_muted == Some(true) => {
                crate::write_log("L2HC loopback session unmuted externally");
            }
            Err(e) if !failed => crate::write_log(&format!("Loopback mute monitor: {e:#}")),
            _ => {}
        }
        failed = result.is_err();
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    #[ignore = "syncs the real L2HC endpoint name without opening a playback session"]
    fn disconnected_endpoint_metadata() -> Result<()> {
        let _guard = crate::SUPERVISOR_TEST.lock().unwrap();
        *crate::connection() = crate::Connection::new();
        let _com = Com::new()?;
        let (en, _) = endpoint()?;
        let defaults = || {
            [eConsole, eMultimedia, eCommunications].map(|role| unsafe {
                en.GetDefaultAudioEndpoint(eRender, role)
                    .ok()
                    .and_then(|d| id(&d).ok())
            })
        };
        let before = (defaults(), volume()?);
        let expected = label(&crate::radio::name().expect("configured headset"));
        OUTPUT.lock().unwrap().clear();
        let worker = std::thread::spawn(monitor);
        let start = Instant::now();
        while !output_name().contains(&expected) && start.elapsed() < Duration::from_secs(3) {
            std::thread::sleep(Duration::from_millis(50));
        }
        crate::STOP.store(true, SeqCst);
        let result = worker.join().unwrap();
        crate::STOP.store(false, SeqCst);
        result?;
        assert_eq!(before, (defaults(), volume()?));
        assert!(crate::paused());
        assert_eq!(crate::radio::peer(), (0, 0));
        assert!(output_name().contains(&expected), "{}", output_name());
        let props = unsafe { endpoint()?.1.OpenPropertyStore(STGM_READ)? };
        assert_eq!(text(&unsafe { props.GetValue(&ADAPTER_NAME)? })?, expected);
        let form = unsafe { props.GetValue(&PKEY_AudioEndpoint_FormFactor)? };
        assert_eq!(unsafe { PropVariantToUInt32(&form)? }, Headphones.0 as u32);
        assert_eq!(
            text(&unsafe { props.GetValue(&PKEY_Device_DeviceDesc)? })?,
            "耳机"
        );
        Ok(())
    }

    // The settings level meter (PID 1) stays active throughout. The IME
    // starts a second capture stream and mutes the loopback before a retry.
    #[test]
    fn stuck_mute_after_recording_and_reconnect() {
        let t = Instant::now();
        let mut r = Recovery::default();
        assert!(!r.update(t, Some(false), &[1]));
        assert!(!r.update(t + Duration::from_secs(5), Some(true), &[1, 2]));
        assert!(!r.update(t + Duration::from_secs(9), None, &[1, 2]));
        assert!(!r.update(t + Duration::from_secs(10), None, &[1]));
        assert!(r.update(t + Duration::from_secs(14), Some(true), &[1]));
        assert!(!r.update(t + Duration::from_secs(15), Some(true), &[1]));
    }

    #[test]
    fn normal_restore_cancels_recovery_and_later_manual_mute_is_preserved() {
        let t = Instant::now();
        let mut r = Recovery::default();
        assert!(!r.update(t, Some(false), &[]));
        assert!(!r.update(t + WINDOW, Some(true), &[2]));
        assert!(!r.update(t + WINDOW * 2, Some(true), &[]));
        assert!(!r.update(t + WINDOW * 3, Some(false), &[]));
        assert!(!r.update(t + WINDOW * 4, Some(true), &[]));
        assert!(!r.update(t + WINDOW * 8, Some(true), &[2]));
        assert!(!r.update(t + WINDOW * 12, Some(true), &[]));
    }

    #[test]
    fn existing_mute_and_unrelated_capture_do_not_arm_recovery() {
        for initial in [true, false] {
            let mut r = Recovery::default();
            let t = Instant::now();
            assert!(!r.update(t, Some(initial), &[1]));
            assert!(!r.update(t + WINDOW * 5, Some(true), &[1]));
            assert!(!r.update(t + WINDOW * 6, Some(true), &[]));
            assert!(!r.update(t + WINDOW * 9, Some(true), &[3]));
            assert!(!r.update(t + WINDOW * 12, Some(true), &[]));
        }
    }

    #[test]
    fn ignore_startup_capture_and_discard_stale_recovery() {
        let t = Instant::now();
        let mut r = Recovery::default();
        assert!(!r.update(t, Some(false), &[1]));
        assert!(!r.update(t + WINDOW, Some(true), &[1]));
        assert!(!r.update(t + WINDOW * 4, Some(true), &[]));
        assert!(!r.update(t + WINDOW * 5, Some(false), &[]));
        assert!(!r.update(t + WINDOW * 6, Some(true), &[2]));
        assert!(!r.update(t + WINDOW * 7, None, &[]));
        assert!(!r.update(t + WINDOW * 8 + RETRY_LIMIT, Some(true), &[]));
    }

    #[test]
    fn wait_for_overlapping_recordings_and_allow_either_event_order() {
        for mute_first in [true, false] {
            let mut r = Recovery::default();
            let t = Instant::now();
            assert!(!r.update(t, Some(false), &[]));
            assert!(!r.update(
                t + WINDOW,
                Some(mute_first),
                if mute_first { &[] } else { &[2] }
            ));
            assert!(!r.update(t + WINDOW * 2, Some(true), &[2]));
            assert!(!r.update(t + WINDOW * 6, Some(true), &[2, 3]));
            assert!(!r.update(t + WINDOW * 9, Some(true), &[3]));
            assert!(!r.update(t + WINDOW * 10, Some(true), &[]));
            assert!(r.update(t + WINDOW * 13, Some(true), &[]));
        }
    }

    #[test]
    #[ignore = "requires L2HC Audio; mutes only this test process's loopback"]
    fn real_loopback_recovery() -> Result<()> {
        let _com = Com::new()?;
        let (en, device) = endpoint()?;
        let endpoint_vol: IAudioEndpointVolume = unsafe { device.Activate(CLSCTX_ALL, None)? };
        let before = unsafe { endpoint_vol.GetMute()? };
        let _capture = Capture::new(false)?;
        let v = own_volume()?.expect("test process loopback");
        let mut mics = recording_pids(&en)?;
        let t = Instant::now();
        let mut r = Recovery::default();
        unsafe {
            assert!(!v.GetMute()?.as_bool());
            assert!(!poll(&mut r, t, &mics, Some(&v))?);
            v.SetMute(true, std::ptr::null())?;
            mics.push(u32::MAX);
            assert!(!poll(&mut r, t + WINDOW * 3, &mics, Some(&v))?);
            assert!(v.GetMute()?.as_bool());
            mics.pop();
            assert!(!poll(&mut r, t + WINDOW * 4, &mics, None)?);
            assert!(poll(&mut r, t + WINDOW * 7, &mics, own_volume()?.as_ref())?);
            assert!(!v.GetMute()?.as_bool());
            assert_eq!(before, endpoint_vol.GetMute()?);
        }
        Ok(())
    }
}
