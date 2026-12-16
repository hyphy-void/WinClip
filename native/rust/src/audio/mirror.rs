//! Mirror only the default render endpoint at stream start. Do not change its
//! format, volume, visibility or default roles.
use super::*;
use std::sync::Mutex;
use windows::Win32::Devices::FunctionDiscovery::PKEY_Device_FriendlyName;

// Per-process send level. A fresh launch always starts quietly.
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

#[cfg(feature = "user-mode")]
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
    let mut cap = Capture::new(true)?;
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
