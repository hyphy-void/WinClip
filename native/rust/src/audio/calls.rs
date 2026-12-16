//! Explicit handoff to the paired Windows headset after releasing WinUSB.
//! Production code inspects endpoint metadata only. The calling application
//! chooses the devices and starts HFP when it opens the microphone.

use super::*;
use crate::radio;
use std::time::{Duration, Instant};
use windows_sys::Win32::Devices::DeviceAndDriverInstallation::{
    CM_Get_Parent, CM_Locate_DevNodeW, CR_SUCCESS,
};

pub fn freeclip() -> Result<u64> {
    wait_for_pairing(|| !crate::STOP.load(crate::SeqCst))
}

fn wait_for_pairing(active: impl Fn() -> bool) -> Result<u64> {
    // BTHUSB may be started a little before the pairing cache reappears.
    let start = Instant::now();
    loop {
        match radio::freeclip().map(|peer| peer.address) {
            Err(_) if start.elapsed() < Duration::from_secs(2) && active() => {
                std::thread::sleep(Duration::from_millis(200));
            }
            result => return result,
        }
    }
}

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
enum Profile {
    HandsFree,
    Stereo,
}

fn profile(
    nodes: (Option<u32>, Option<u32>),
    parents: impl IntoIterator<Item = u32>,
) -> Option<Profile> {
    for node in parents {
        if nodes.0 == Some(node) {
            return Some(Profile::HandsFree);
        }
        if nodes.1 == Some(node) {
            return Some(Profile::Stereo);
        }
    }
    None
}

fn endpoint_profile(device: &IMMDevice, nodes: (Option<u32>, Option<u32>)) -> Option<Profile> {
    let mut path = r"SWD\MMDEVAPI\".encode_utf16().collect::<Vec<_>>();
    path.extend(id(device).ok()?);
    unsafe {
        let mut node = 0;
        if CM_Locate_DevNodeW(&mut node, path.as_ptr(), 0) != CR_SUCCESS {
            return None;
        }
        // SWD\MMDEVAPI -> [BTHHFENUM\BthHfPAudio ->] BTHENUM\{service}
        let parents = std::iter::from_fn(|| {
            let child = node;
            (CM_Get_Parent(&mut node, child, 0) == CR_SUCCESS).then_some(node)
        });
        profile(nodes, parents.take(3))
    }
}

fn request_connection(en: &IMMDeviceEnumerator, endpoint: &IMMDevice) -> Result<()> {
    unsafe {
        let topology: IDeviceTopology = endpoint.Activate(CLSCTX_ALL, None)?;
        let path = topology.GetConnector(0)?.GetDeviceIdConnectedTo()?;
        let filter = en.GetDevice(windows::core::PCWSTR(path.0));
        CoTaskMemFree(Some(path.0.cast()));
        request_stereo(filter?, true)
    }
}

#[derive(Default)]
struct Endpoints {
    hfp: Option<IMMDevice>,
    stereo: Option<IMMDevice>,
    mic: Option<IMMDevice>,
    unplugged: Option<IMMDevice>,
    disabled_mic: bool,
    unplugged_mic: bool,
}

#[derive(Debug)]
pub struct DisabledMicrophone;

impl std::fmt::Display for DisabledMicrophone {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("Windows 已禁用耳机麦克风。请在声音设置中检查输入设备。")
    }
}
impl std::error::Error for DisabledMicrophone {}

fn container(endpoint: &IMMDevice) -> Option<GUID> {
    use windows::Win32::Devices::FunctionDiscovery::PKEY_Device_ContainerId;
    unsafe {
        let store = endpoint.OpenPropertyStore(STGM_READ).ok()?;
        let value = store.GetValue(&PKEY_Device_ContainerId).ok()?;
        PropVariantToGUID(&value)
            .ok()
            .filter(|id| *id != GUID::zeroed())
    }
}

fn scan(en: &IMMDeviceEnumerator, peer: u64) -> Result<Endpoints> {
    let mut found = Endpoints::default();
    let nodes = radio::call_nodes(peer);
    if nodes == (None, None) {
        return Ok(found);
    }
    let states =
        DEVICE_STATE(DEVICE_STATE_ACTIVE.0 | DEVICE_STATE_UNPLUGGED.0 | DEVICE_STATE_DISABLED.0);
    for flow in [eRender, eCapture] {
        let devices = unsafe { en.EnumAudioEndpoints(flow, states)? };
        for i in 0..unsafe { devices.GetCount()? } {
            let endpoint = unsafe { devices.Item(i)? };
            let state = unsafe { endpoint.GetState()? };
            // Disabled MMDevices can have no live SWD node. The paired
            // output's container is sufficient for a diagnostic only.
            // Never open a microphone based on its container or name.
            if flow == eCapture
                && state == DEVICE_STATE_DISABLED
                && let Some(id) = container(&endpoint)
                && found
                    .stereo
                    .iter()
                    .chain(&found.hfp)
                    .any(|d| container(d) == Some(id))
            {
                found.disabled_mic = true;
            }
            let Some(service) = endpoint_profile(&endpoint, nodes) else {
                continue;
            };
            if flow == eCapture && service == Profile::HandsFree {
                found.disabled_mic |= state == DEVICE_STATE_DISABLED;
                found.unplugged_mic |= state == DEVICE_STATE_UNPLUGGED;
            }
            if state == DEVICE_STATE_UNPLUGGED {
                if service == Profile::HandsFree || found.unplugged.is_none() {
                    found.unplugged = Some(endpoint);
                }
            } else if state == DEVICE_STATE_ACTIVE {
                match (flow == eRender, service) {
                    (true, Profile::Stereo) => found.stereo = Some(endpoint),
                    (true, Profile::HandsFree) => found.hfp = Some(endpoint),
                    (false, Profile::HandsFree) => found.mic = Some(endpoint),
                    _ => {}
                }
            }
        }
    }
    Ok(found)
}

fn wait_endpoints(peer: u64, need_output: bool) -> Result<(Option<IMMDevice>, IMMDevice)> {
    ensure!((1..=0xffff_ffff_ffff).contains(&peer), "无效的蓝牙地址");
    let en: IMMDeviceEnumerator =
        unsafe { CoCreateInstance(&MMDeviceEnumerator, None, CLSCTX_ALL)? };
    let start = Instant::now();
    let mut next_request = Duration::from_millis(600);
    loop {
        ensure!(!crate::STOP.load(crate::SeqCst), "已取消通话切换");
        let endpoints = match scan(&en, peer) {
            Ok(endpoints) => endpoints,
            // A disappearing endpoint can invalidate the whole enumeration.
            Err(_) if start.elapsed() < Duration::from_secs(25) => {
                std::thread::sleep(Duration::from_millis(200));
                continue;
            }
            Err(e) => return Err(e),
        };
        // Windows 11 unifies the stereo and hands-free playback endpoint.
        // Older installations may additionally expose a dedicated HFP output.
        let render = endpoints.hfp.or(endpoints.stereo);
        let mic = endpoints.mic;
        let connected = radio::connected(peer);
        if connected == Some(true)
            && (!need_output || render.is_some())
            && let Some(input) = &mic
        {
            return Ok((render, input.clone()));
        }
        let elapsed = start.elapsed();
        if endpoints.disabled_mic && mic.is_none() && elapsed >= Duration::from_secs(1) {
            return Err(DisabledMicrophone.into());
        }
        if elapsed >= Duration::from_secs(25) {
            let nodes = radio::call_nodes(peer);
            let input = if mic.is_some() {
                "已激活"
            } else if endpoints.disabled_mic {
                "已禁用"
            } else if endpoints.unplugged_mic {
                "未连接"
            } else {
                "未枚举到"
            };
            let link = match connected {
                Some(true) => "已连接",
                Some(false) => "未连接",
                None => "无法查询",
            };
            anyhow::bail!(
                "等待耳机通话端点超时。蓝牙{link}，HFP 节点 {}，A2DP 节点 {}，播放端点激活 {}，HFP 麦克风{input}",
                nodes.0.is_some(),
                nodes.1.is_some(),
                render.is_some()
            );
        }
        if elapsed >= next_request
            && let Some(endpoint) = endpoints.unplugged
        {
            if let Err(e) = request_connection(&en, &endpoint) {
                crate::write_log(&format!("Windows call reconnect: {e:#}"));
            }
            next_request = elapsed + Duration::from_secs(4);
        }
        std::thread::sleep(Duration::from_millis(200));
    }
}

// Inspect only the paired headset. Dictation on another mic must not
// interrupt playback, and a live Windows HFP call must keep its radio.
pub fn mic_in_use(peer: u64) -> Result<bool> {
    let en = unsafe { CoCreateInstance(&MMDeviceEnumerator, None, CLSCTX_ALL)? };
    match scan(&en, peer)?.mic {
        Some(mic) => Ok(!recovery::sessions(&mic)?.is_empty()),
        None => Ok(false),
    }
}

// Ask the paired device's Windows audio driver to reconnect. Never open
// a capture stream or toggle the service registration.
pub fn connect_shared(active: impl Fn() -> bool) -> Result<()> {
    if !active() {
        return Ok(());
    }
    let peer = wait_for_pairing(&active)?;
    if !active() || radio::connected(peer) == Some(true) {
        return Ok(());
    }
    let en = unsafe { CoCreateInstance(&MMDeviceEnumerator, None, CLSCTX_ALL)? };
    let endpoint = scan(&en, peer)?.unplugged;
    // Enumeration can outlive a Cancel click or automatic Windows reconnect.
    if !active() || radio::connected(peer) == Some(true) {
        return Ok(());
    }
    match endpoint {
        Some(endpoint) => request_connection(&en, &endpoint),
        None => radio::reconnect_hands_free(peer),
    }
}

#[test]
#[cfg(feature = "shared-usb")]
fn cancelled_dial_skips_windows_device_discovery() {
    connect_shared(|| false).unwrap();
}

#[test]
#[ignore = "requests a real Windows FreeClip 2 connection with the shared controller active"]
fn reconnect_shared_headset() {
    let _com = Com::new().unwrap();
    let peer = freeclip().unwrap();
    assert_eq!(radio::connected(peer), Some(false));
    connect_shared(|| true).unwrap();
    for _ in 0..80 {
        if radio::connected(peer) == Some(true) {
            return;
        }
        std::thread::sleep(Duration::from_millis(200));
    }
    panic!("Windows did not reconnect");
}

pub fn wait(peer: u64) -> Result<()> {
    let _com = Com::new()?;
    wait_endpoints(peer, true).map(|_| ())
}

#[test]
fn reject_unrelated_audio_nodes() {
    let nodes = (Some(11), Some(12));
    assert_eq!(profile(nodes, [3, 11, 20]), Some(Profile::HandsFree));
    assert_eq!(profile(nodes, [12, 20]), Some(Profile::Stereo));
    assert_eq!(profile(nodes, [3, 13, 20]), None);
    assert_eq!(profile((None, None), [0, 1]), None);
}

#[test]
#[ignore = "opens paired FreeClip 2 mic locally for frame counts and renders silence"]
fn native_call_link() -> Result<()> {
    check_audio(true, true)
}

#[test]
#[ignore = "opens the specified second headset's HFP mic locally for frame counts"]
fn second_headset_mic() -> Result<()> {
    check_audio(false, false)
}

#[test]
#[ignore = "opens the specified second headset's HFP mic and renders silence"]
fn second_headset_duplex() -> Result<()> {
    check_audio(false, true)
}

#[cfg(test)]
fn test_address(value: &str) -> Result<u64> {
    let valid = value.len() == 12 && value.bytes().all(|c| c.is_ascii_hexdigit())
        || value.len() == 17
            && b":-".iter().any(|&sep| {
                value.bytes().enumerate().all(|(i, c)| {
                    if i % 3 == 2 {
                        c == sep
                    } else {
                        c.is_ascii_hexdigit()
                    }
                })
            });
    ensure!(valid, "expected WINCLIP_TEST_PEER as a Bluetooth address");
    let peer = u64::from_str_radix(&value.replace([':', '-'], ""), 16)?;
    ensure!(
        peer != 0 && peer != 0xffff_ffff_ffff,
        "invalid test address"
    );
    Ok(peer)
}

#[test]
fn test_address_must_be_explicit() {
    for s in [
        "",
        "00:00:00:00:00:00",
        "FFFFFFFFFFFF",
        "ABCD",
        "01:23-45:67:89:AB",
        "0123456789AZ",
    ] {
        assert!(test_address(s).is_err());
    }
    for s in ["0123456789AB", "01:23:45:67:89:ab", "01-23-45-67-89-AB"] {
        assert_eq!(test_address(s).unwrap(), 0x0123456789AB);
    }
}

#[cfg(test)]
fn check_audio(expect_freeclip: bool, duplex: bool) -> Result<()> {
    fn open(device: &IMMDevice) -> Result<(IAudioClient, usize, u32)> {
        unsafe {
            let client: IAudioClient = device.Activate(CLSCTX_ALL, None)?;
            let format = client.GetMixFormat()?;
            let stride = (*format).nBlockAlign as usize;
            let rate = (*format).nSamplesPerSec;
            let init = client.Initialize(AUDCLNT_SHAREMODE_SHARED, 0, 2_000_000, 0, format, None);
            CoTaskMemFree(Some(format.cast()));
            init?;
            ensure!(stride > 0 && rate > 0);
            Ok((client, stride, rate))
        }
    }
    let _com = Com::new()?;
    let peer = test_address(&std::env::var("WINCLIP_TEST_PEER")?)?;
    if expect_freeclip {
        ensure!(peer == freeclip()?, "expected the configured FreeClip 2");
    } else {
        use windows_sys::Win32::Devices::Bluetooth::{
            BLUETOOTH_DEVICE_INFO, BluetoothGetDeviceInfo,
        };
        let mut info = BLUETOOTH_DEVICE_INFO {
            dwSize: size_of::<BLUETOOTH_DEVICE_INFO>() as u32,
            ..Default::default()
        };
        info.Address.Anonymous.ullLong = peer;
        ensure!(
            unsafe { BluetoothGetDeviceInfo(std::ptr::null_mut(), &mut info) } == 0
                && info.fAuthenticated != 0
                && unsafe { info.Address.Anonymous.ullLong } == peer,
            "the specified headset must already be paired in Windows"
        );
        let name = String::from_utf16_lossy(&info.szName);
        ensure!(
            radio::freeclip_model(name.trim_end_matches('\0')).is_none(),
            "use native_call_link for FreeClip"
        );
    }
    let (speaker, microphone) = wait_endpoints(peer, duplex)?;
    ensure!(
        endpoint_profile(&microphone, radio::call_nodes(peer)) == Some(Profile::HandsFree),
        "HFP microphone changed during enumeration"
    );
    unsafe {
        // Start the input first so Windows can negotiate HFP before opening
        // the unified playback stream.
        let (input, stride, _) = open(&microphone)?;
        let capture: IAudioCaptureClient = input.GetService()?;
        let starting = Instant::now();
        input.Start()?;
        while capture.GetNextPacketSize()? == 0 {
            ensure!(
                starting.elapsed() < Duration::from_secs(3),
                "No WASAPI microphone packets before opening playback"
            );
            std::thread::sleep(Duration::from_millis(10));
        }
        println!("input_start_ms={}", starting.elapsed().as_millis());
        let playback = if duplex {
            let (output, _, rate) = open(&speaker.unwrap())?;
            let render: IAudioRenderClient = output.GetService()?;
            let clock: IAudioClock = output.GetService()?;
            let frames = output.GetBufferSize()?;
            render.GetBuffer(frames)?;
            render.ReleaseBuffer(frames, AUDCLNT_BUFFERFLAGS_SILENT.0 as u32)?;
            output.Start()?;
            Some((output, render, frames, rate, clock))
        } else {
            None
        };
        let start = Instant::now();
        let (mut played, mut received, mut silent, mut live) = (0, 0, 0, 0);
        while start.elapsed() < Duration::from_secs(1) {
            std::thread::sleep(Duration::from_millis(10));
            if let Some((output, render, frames, rate, _)) = &playback {
                // A profile switch can flush padding. Limit writes to real time
                // and check the render clock independently of accepted buffers.
                let due = (start.elapsed().as_secs_f64() * f64::from(*rate)) as u32;
                let free = frames
                    .saturating_sub(output.GetCurrentPadding()?)
                    .min(due.saturating_sub(played));
                if free > 0 {
                    render.GetBuffer(free)?;
                    render.ReleaseBuffer(free, AUDCLNT_BUFFERFLAGS_SILENT.0 as u32)?;
                    played += free;
                }
            }
            while capture.GetNextPacketSize()? > 0 {
                let (mut data, mut n, mut flags) = (std::ptr::null_mut(), 0, 0);
                capture.GetBuffer(&mut data, &mut n, &mut flags, None, None)?;
                received += n;
                // The first read can drain samples buffered before render started.
                if start.elapsed() >= Duration::from_millis(250) {
                    live += n;
                }
                // Count zeros in place. Never copy, log or send any input samples.
                if flags & AUDCLNT_BUFFERFLAGS_SILENT.0 as u32 != 0 || data.is_null() {
                    silent += n;
                } else {
                    let bytes = std::slice::from_raw_parts(data, n as usize * stride);
                    silent += bytes
                        .chunks_exact(stride)
                        .filter(|frame| frame.iter().all(|&v| v == 0))
                        .count() as u32;
                }
                capture.ReleaseBuffer(n)?;
            }
        }
        if let Some((output, _, _, rate, clock)) = playback {
            let mut position = 0;
            clock.GetPosition(&mut position, None)?;
            output.Stop()?;
            let frequency = clock.GetFrequency()?;
            ensure!(frequency > 0, "Invalid Windows audio clock frequency");
            let elapsed_ms = position * 1000 / frequency;
            println!("render_rate={rate} render_clock_ms={elapsed_ms}");
            ensure!(elapsed_ms > 0, "Windows render clock did not advance");
        }
        input.Stop()?;
        println!("submitted={played} mic_frames={received} silent={silent} live={live}");
        ensure!(
            (!duplex || played > 0) && live > 0 && received > silent,
            "Windows audio stream did not advance or the microphone remained silent"
        );
    }
    Ok(())
}
