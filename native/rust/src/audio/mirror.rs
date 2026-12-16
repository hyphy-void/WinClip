//! User-mode capture from a default speaker or the dedicated USB headphones.
use super::*;
use std::sync::Mutex;
use windows::Win32::Devices::FunctionDiscovery::PKEY_Device_FriendlyName;

// Only the exclusive mirror has a private level. It must never adjust
// the physical speakers that happen to be the default output.
pub(super) static GAIN: Mutex<(i32, bool)> = Mutex::new((10, false));

pub(super) fn gain() -> f32 {
    let (percent, muted) = *GAIN.lock().unwrap();
    if muted { 0. } else { percent as f32 / 100. }
}

pub(super) fn source() -> Result<(IMMDeviceEnumerator, IMMDevice)> {
    unsafe {
        let en: IMMDeviceEnumerator = CoCreateInstance(&MMDeviceEnumerator, None, CLSCTX_ALL)?;
        let device = en.GetDefaultAudioEndpoint(eRender, eMultimedia)?;
        Ok((en, device))
    }
}

const USB_NAME: &str = "L2HC";

fn audio_usb_prefix() -> String {
    // Source builds use the non-unique private test PID. The distribution
    // build supplies exactly the same normalized VID:PID as the frozen bridge.
    let id = option_env!("WINCLIP_AUDIO_USB_ID").unwrap_or("1209:0002");
    let (vid, pid) = id.split_once(':').expect("expected audio VID:PID");
    format!(r"USB\VID_{vid}&PID_{pid}")
}

fn winclip_usb(name: &str, interface: &str, composite: &str) -> bool {
    let prefix = audio_usb_prefix();
    name == USB_NAME
        && interface
            .to_ascii_uppercase()
            .starts_with(&format!(r"{prefix}&MI_00\"))
        && composite.eq_ignore_ascii_case(&format!(r"{prefix}\WinClipAudio04"))
}

// The lab PID is shared. Verify both ancestors of the active MMDevice,
// including the composite device's serial number, before taking any role.
fn usb_parents(device: &IMMDevice) -> Option<(String, String)> {
    use windows_sys::Win32::Devices::DeviceAndDriverInstallation::*;
    let mut instance = r"SWD\MMDEVAPI\".encode_utf16().collect::<Vec<_>>();
    instance.extend(id(device).ok()?);
    unsafe {
        let mut node = 0;
        if CM_Locate_DevNodeW(&mut node, instance.as_ptr(), 0) != CR_SUCCESS {
            return None;
        }
        let mut parent = || {
            let mut buf = [0; MAX_DEVICE_ID_LEN as usize];
            let child = node;
            if CM_Get_Parent(&mut node, child, 0) != CR_SUCCESS
                || CM_Get_Device_IDW(node, buf.as_mut_ptr(), MAX_DEVICE_ID_LEN, 0) != CR_SUCCESS
            {
                return None;
            }
            String::from_utf16(&buf[..buf.iter().position(|&v| v == 0)?]).ok()
        };
        Some((parent()?, parent()?))
    }
}

fn active_shared(en: &IMMDeviceEnumerator) -> Result<Option<IMMDevice>> {
    let endpoints = unsafe { en.EnumAudioEndpoints(eRender, DEVICE_STATE_ACTIVE)? };
    let mut found = None;
    for i in 0..unsafe { endpoints.GetCount()? } {
        let device = unsafe { endpoints.Item(i)? };
        // UAC2 localizes the endpoint label ("Headphones", "耳机", ...).
        // The adapter property keeps the USB product name across languages.
        let adapter = unsafe {
            device
                .OpenPropertyStore(STGM_READ)
                .and_then(|p| p.GetValue(&ADAPTER_NAME))
        };
        if let Some(label) = adapter.ok().and_then(|v| text(&v).ok())
            && label == USB_NAME
            && let Some((interface, composite)) = usb_parents(&device)
            && winclip_usb(&label, &interface, &composite)
        {
            ensure!(found.is_none(), "发现多个 L2HC 播放设备");
            found = Some(device);
        }
    }
    Ok(found)
}

// The dashboard must not wait for USB enumeration, or fall back to a
// different endpoint while the virtual output is reconnecting.
pub(super) fn shared_volume() -> Result<IAudioEndpointVolume> {
    let en: IMMDeviceEnumerator =
        unsafe { CoCreateInstance(&MMDeviceEnumerator, None, CLSCTX_ALL)? };
    let d = active_shared(&en)?.ok_or_else(|| anyhow::anyhow!("L2HC 播放设备未就绪"))?;
    Ok(unsafe { d.Activate(CLSCTX_ALL, None)? })
}

// Windows appends the USB product as " (L2HC)". Keep the previous label
// when the paired name is temporarily unavailable during a reconnect.
fn label_output(en: &IMMDeviceEnumerator, device: &IMMDevice) -> Result<()> {
    let Some(peer) = crate::radio::freeclip_name() else {
        return Ok(());
    };
    let props = unsafe { device.OpenPropertyStore(STGM_READ)? };
    update_string(&props, &PKEY_Device_DeviceDesc, &peer, |key, value| {
        Route::prepare(en.clone(), device)?.property(key, value)
    })
}

pub(super) fn shared_source() -> Result<(IMMDeviceEnumerator, IMMDevice)> {
    use std::time::{Duration, Instant};
    let en: IMMDeviceEnumerator =
        unsafe { CoCreateInstance(&MMDeviceEnumerator, None, CLSCTX_ALL)? };
    let start = Instant::now();
    loop {
        if let Some(device) = active_shared(&en)? {
            if let Err(e) = label_output(&en, &device) {
                crate::write_log(&format!("WinClip USB name: {e}"));
            }
            return Ok((en, device));
        }
        ensure!(
            start.elapsed() < Duration::from_secs(5),
            "未找到 L2HC USB 播放设备"
        );
        std::thread::sleep(Duration::from_millis(100));
    }
}

#[test]
fn require_both_usb_ancestors_and_the_product_name() {
    let prefix = audio_usb_prefix();
    let interface = &format!(r"{prefix}&MI_00\3&513996f&0&0000");
    let composite = &format!(r"{prefix}\WINCLIPAUDIO04");
    assert!(winclip_usb(USB_NAME, interface, composite));
    assert!(!winclip_usb(
        USB_NAME,
        interface,
        &format!(r"{prefix}\WinClipAudio03")
    ));
    assert!(!winclip_usb(
        USB_NAME,
        interface,
        &composite.replace("PID_", "PID_0")
    ));
    assert!(!winclip_usb(USB_NAME, interface, &format!("{composite}2")));
    assert!(!winclip_usb(
        USB_NAME,
        &interface.replace("MI_00", "MI_01"),
        composite
    ));
    assert!(!winclip_usb("Speakers", interface, composite));
}

#[cfg(feature = "shared-usb")]
#[test]
#[ignore = "requires attached WinClip USB headphones and Windows render endpoints"]
fn shared_render_loopback() -> Result<()> {
    let _com = Com::new()?;
    let (en, device) = shared_source()?;
    let peer = crate::radio::freeclip_name().expect("paired Bluetooth name");
    assert_eq!(name(&device), format!("{peer} (L2HC)"));
    let props = unsafe { device.OpenPropertyStore(STGM_READ)? };
    let icon = unsafe { props.GetValue(&PKEY_DeviceClass_IconPath)? };
    assert_eq!(text(&icon)?, HEADPHONE_ICON);
    let form = unsafe { props.GetValue(&PKEY_AudioEndpoint_FormFactor)? };
    assert_eq!(unsafe { PropVariantToUInt32(&form)? }, Headphones.0 as u32);
    let roles = || -> Result<_> {
        [eConsole, eMultimedia, eCommunications]
            .into_iter()
            .map(|r| id(&unsafe { en.GetDefaultAudioEndpoint(eRender, r)? }))
            .collect::<Result<Vec<_>>>()
    };
    let old = roles()?;
    let mut cap = Capture::shared()?;
    assert!(cap._route.is_none());
    assert_eq!(roles()?, old);
    let vol = cap.vol.as_ref().unwrap();
    println!(
        "{} level={} muted={}",
        output_name(),
        unsafe { vol.GetMasterVolumeLevelScalar()? },
        unsafe { vol.GetMute()?.as_bool() }
    );
    let mut nonzero = 0;
    for _ in 0..100 {
        std::thread::sleep(std::time::Duration::from_millis(10));
        nonzero += usize::from(cap.read(false)?.iter().any(|&v| v != 0));
    }
    println!("non-silent frames={nonzero}/100 drops={}", cap.drops);
    drop(cap);
    assert_eq!(roles()?, old);
    Ok(())
}

pub(super) fn name(device: &IMMDevice) -> String {
    let prop = unsafe {
        device
            .OpenPropertyStore(STGM_READ)
            .and_then(|s| s.GetValue(&PKEY_Device_FriendlyName))
    };
    prop.ok()
        .and_then(|p| text(&p).ok())
        .unwrap_or_else(|| "默认播放设备".into())
}

pub(super) fn initialize(client: &IAudioClient) -> Result<()> {
    // Ask the shared engine to convert its mix to Capture's existing stereo
    // float input. It is common for the actual speaker mix to be 48 kHz.
    let format = WAVEFORMATEX {
        wFormatTag: 3, // WAVE_FORMAT_IEEE_FLOAT
        nChannels: 2,
        nSamplesPerSec: 96000,
        nAvgBytesPerSec: 96000 * 8,
        nBlockAlign: 8,
        wBitsPerSample: 32,
        cbSize: 0,
    };
    unsafe {
        client.Initialize(
            AUDCLNT_SHAREMODE_SHARED,
            AUDCLNT_STREAMFLAGS_LOOPBACK
                | AUDCLNT_STREAMFLAGS_AUTOCONVERTPCM
                | AUDCLNT_STREAMFLAGS_SRC_DEFAULT_QUALITY,
            800000,
            0,
            &format,
            None,
        )?;
    }
    Ok(())
}

#[cfg(feature = "shared-usb")]
#[test]
#[ignore = "temporarily lowers the attached WinClip USB endpoint volume"]
fn shared_volume_sync() -> Result<()> {
    let _com = Com::new()?;
    let (_, d) = shared_source()?;
    unsafe {
        let v: IAudioEndpointVolume = d.Activate(CLSCTX_ALL, None)?;
        let original = v.GetMasterVolumeLevelScalar()?;
        let muted = v.GetMute()?.as_bool();
        println!("Windows={original}, muted={muted}, WinClip={:?}", volume()?);
        ensure!(original >= 0.03, "requires at least 3% volume");
        struct Restore(IAudioEndpointVolume, f32, bool);
        impl Drop for Restore {
            fn drop(&mut self) {
                unsafe {
                    let _ = self.0.SetMasterVolumeLevelScalar(self.1, std::ptr::null());
                    let _ = self.0.SetMute(self.2, std::ptr::null());
                }
            }
        }
        let _restore = Restore(v.clone(), original, muted);
        let lower = (original * 100.).round() as i32 - 1;
        v.SetMasterVolumeLevelScalar(lower as f32 / 100., std::ptr::null())?;
        assert_eq!(volume()?, (lower, muted));
        set_level(lower - 1)?;
        assert_eq!(
            (v.GetMasterVolumeLevelScalar()? * 100.).round() as i32,
            lower - 1
        );
        if !muted {
            v.SetMute(true, std::ptr::null())?;
            assert_eq!(volume()?, (lower - 1, true));
            toggle_mute()?;
            assert!(!v.GetMute()?.as_bool());
        }
    }
    Ok(())
}

#[cfg(all(feature = "user-mode", not(feature = "shared-usb")))]
#[test]
fn send_level_works_without_com_or_a_virtual_device() -> Result<()> {
    assert_eq!(volume()?, (10, false));
    assert_eq!(gain(), 0.1);
    set_level(125)?;
    assert_eq!(gain(), 1.);
    toggle_mute()?;
    set_level(37)?;
    assert_eq!(volume()?, (37, true));
    assert_eq!(gain(), 0.);
    toggle_mute()?;
    assert_eq!(gain(), 0.37);
    set_level(-1)?;
    assert_eq!(gain(), 0.);
    set_level(10)?;
    Ok(())
}

#[cfg(feature = "user-mode")]
#[test]
#[ignore = "requires a Windows default render endpoint"]
fn default_render_loopback() -> Result<()> {
    let _com = Com::new()?;
    let source_id = id(&source()?.1)?;
    let mut cap = Capture::new(false)?;
    assert!(cap._route.is_none() && cap.vol.is_none());
    let mix_rate = unsafe {
        let fmt = cap.client.GetMixFormat()?;
        let hz = (*fmt).nSamplesPerSec;
        CoTaskMemFree(Some(fmt.cast()));
        hz
    };
    println!("{} ({mix_rate} Hz)", output_name());
    for half in [false, true] {
        let mut nonzero = 0;
        for _ in 0..25 {
            std::thread::sleep(std::time::Duration::from_millis(10));
            let frame = cap.read(half)?;
            assert_eq!(frame.len(), if half { 2880 } else { 5760 });
            nonzero += usize::from(frame.iter().any(|&x| x != 0));
        }
        println!("half={half}, non-silent frames={nonzero}/25");
    }
    drop(cap);
    assert_eq!(id(&source()?.1)?, source_id);
    Ok(())
}
