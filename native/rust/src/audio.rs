use anyhow::{Result, ensure};
use std::collections::VecDeque;
use windows::{
    Win32::{
        Devices::FunctionDiscovery::{
            PKEY_Device_DeviceDesc, PKEY_Device_MatchingDeviceId, PKEY_DeviceClass_IconPath,
            PKEY_DeviceInterface_FriendlyName,
        },
        Foundation::PROPERTYKEY,
        Media::Audio::{Endpoints::IAudioEndpointVolume, *},
        System::Com::{StructuredStorage::*, *},
        System::Variant::VT_LPWSTR,
        UI::Shell::PropertiesSystem::IPropertyStore,
    },
    core::{GUID, HRESULT, IUnknown, Interface},
};
pub struct Com;
impl Com {
    pub fn new() -> Result<Self> {
        unsafe {
            CoInitializeEx(None, COINIT_MULTITHREADED).ok()?;
        }
        Ok(Self)
    }
}
impl Drop for Com {
    fn drop(&mut self) {
        unsafe { CoUninitialize() }
    }
}
fn text(prop: &PROPVARIANT) -> Result<String> {
    unsafe {
        let name = PropVariantToStringAlloc(prop)?;
        let value = name.to_string();
        CoTaskMemFree(Some(name.0.cast()));
        Ok(value?)
    }
}
fn find_endpoint(states: DEVICE_STATE) -> Result<(IMMDeviceEnumerator, Option<IMMDevice>)> {
    unsafe {
        let en: IMMDeviceEnumerator = CoCreateInstance(&MMDeviceEnumerator, None, CLSCTX_ALL)?;
        let devices = en.EnumAudioEndpoints(eRender, states)?;
        let mut found = None;
        for i in 0..devices.GetCount()? {
            let d = devices.Item(i)?;
            let prop = d
                .OpenPropertyStore(STGM_READ)
                .and_then(|s| s.GetValue(&PKEY_Device_MatchingDeviceId));
            // An incomplete scan must never be treated as permission to
            // restart a device. Normal playback can ignore unrelated errors.
            let prop = match prop {
                Ok(prop) => prop,
                Err(_) if states == DEVICE_STATE_ACTIVE => continue,
                Err(e) => return Err(e.into()),
            };
            if text(&prop).is_ok_and(|s| s.eq_ignore_ascii_case(r"ROOT\L2hcAudio")) {
                ensure!(found.is_none(), "multiple L2HC endpoints");
                found = Some(d)
            }
        }
        Ok((en, found))
    }
}
fn endpoint() -> Result<(IMMDeviceEnumerator, IMMDevice)> {
    let (en, found) = find_endpoint(DEVICE_STATE_ACTIVE)?;
    Ok((
        en,
        found.ok_or_else(|| anyhow::anyhow!("L2HC Audio unavailable"))?,
    ))
}
pub fn ready() -> Result<()> {
    if crate::USER_MODE {
        return mirror::source().map(|_| ());
    }
    endpoint().map(|_| ())
}
const PRIVATE_GAIN: bool = crate::USER_MODE && !crate::SHARED_USB;

fn endpoint_volume() -> Result<IAudioEndpointVolume> {
    if crate::SHARED_USB {
        return mirror::shared_volume();
    }
    Ok(unsafe { endpoint()?.1.Activate(CLSCTX_ALL, None)? })
}
pub fn set_level(percent: i32) -> Result<()> {
    if PRIVATE_GAIN {
        mirror::GAIN.lock().unwrap().0 = percent.clamp(0, 100);
        return Ok(());
    }
    unsafe {
        let v = endpoint_volume()?;
        v.SetMasterVolumeLevelScalar(percent.clamp(0, 100) as f32 / 100., std::ptr::null())?;
    }
    Ok(())
}
pub fn toggle_mute() -> Result<()> {
    if PRIVATE_GAIN {
        let mut gain = mirror::GAIN.lock().unwrap();
        gain.1 = !gain.1;
        return Ok(());
    }
    unsafe {
        let v = endpoint_volume()?;
        v.SetMute(!v.GetMute()?.as_bool(), std::ptr::null())?;
    }
    Ok(())
}
pub fn volume() -> Result<(i32, bool)> {
    if PRIVATE_GAIN {
        return Ok(*mirror::GAIN.lock().unwrap());
    }
    unsafe {
        let v = endpoint_volume()?;
        Ok((
            (100. * v.GetMasterVolumeLevelScalar()?).round() as i32,
            v.GetMute()?.as_bool(),
        ))
    }
}
fn id(d: &IMMDevice) -> Result<Vec<u16>> {
    unsafe {
        let p = d.GetId()?;
        let mut v = p.as_wide().to_vec();
        v.push(0);
        CoTaskMemFree(Some(p.0.cast()));
        Ok(v)
    }
}
static OUTPUT: std::sync::Mutex<String> = std::sync::Mutex::new(String::new());
pub fn output_name() -> String {
    let s = OUTPUT.lock().unwrap();
    if s.is_empty() {
        if crate::USER_MODE {
            if crate::SHARED_USB {
                "L2HC 耳机"
            } else {
                "默认播放设备"
            }
        } else {
            "L2HC Audio"
        }
        .into()
    } else {
        s.clone()
    }
}
fn label(name: &str) -> String {
    let name = name.trim();
    if name
        .split_whitespace()
        .next_back()
        .is_some_and(|v| v.eq_ignore_ascii_case("L2HC"))
    {
        name.to_string()
    } else {
        format!("{name} L2HC")
    }
}
#[test]
fn bluetooth_label() {
    assert_eq!(label(" HUAWEI FreeClip 2 "), "HUAWEI FreeClip 2 L2HC");
    assert_eq!(label("我的耳机 L2HC"), "我的耳机 L2HC");
}
const ADAPTER_NAME: PROPERTYKEY = PROPERTYKEY {
    fmtid: GUID::from_u128(0xb3f8fa53_0004_438e_9003_51a46e139bfc),
    pid: 6,
};
const HEADPHONE_ICON: &str = r"%windir%\system32\mmres.dll,-3031";

fn update_string(
    props: &IPropertyStore,
    key: &PROPERTYKEY,
    value: &str,
    write: impl FnOnce(&PROPERTYKEY, &PROPVARIANT) -> Result<()>,
) -> Result<()> {
    if unsafe { props.GetValue(key) }
        .ok()
        .and_then(|v| text(&v).ok())
        .as_deref()
        == Some(value)
    {
        return Ok(());
    }
    let mut wide = PROPVARIANT::default();
    unsafe {
        PropVariantChangeType(
            &mut wide,
            &PROPVARIANT::from(value),
            PROPVAR_CHANGE_FLAGS(0),
            VT_LPWSTR,
        )?;
    }
    write(key, &wide)
}

#[test]
fn republished_speakers_recover_even_if_headset_name_arrives_late() -> Result<()> {
    use windows::Win32::UI::Shell::PropertiesSystem::PSCreateMemoryPropertyStore;
    let _com = Com::new()?;
    let props = unsafe {
        let mut raw = std::ptr::null_mut();
        PSCreateMemoryPropertyStore(&IPropertyStore::IID, &mut raw)?;
        IPropertyStore::from_raw(raw)
    };
    let write = |key: &PROPERTYKEY, value: &PROPVARIANT| -> Result<()> {
        unsafe { props.SetValue(key, value)? };
        Ok(())
    };
    let read = |key: &PROPERTYKEY| -> Result<String> { text(&unsafe { props.GetValue(key)? }) };
    write(
        &PKEY_AudioEndpoint_FormFactor,
        &PROPVARIANT::from(Speakers.0 as u32),
    )?;
    write(&PKEY_Device_DeviceDesc, &PROPVARIANT::from("扬声器"))?;
    write(&ADAPTER_NAME, &PROPVARIANT::from("L2HC Audio"))?;
    Route::update_identity(&props, None, write)?;
    assert_eq!(read(&PKEY_Device_DeviceDesc)?, "耳机");
    let form = unsafe { props.GetValue(&PKEY_AudioEndpoint_FormFactor)? };
    assert_eq!(unsafe { PropVariantToUInt32(&form)? }, Headphones.0 as u32);
    assert_eq!(read(&ADAPTER_NAME)?, "L2HC Audio");
    let peer = Some("HUAWEI FreeClip 2");
    Route::update_identity(&props, peer, write)?;
    assert_eq!(read(&ADAPTER_NAME)?, "HUAWEI FreeClip 2 L2HC");
    for name in [peer, None] {
        Route::update_identity(&props, name, |_, _| panic!("unexpected property rewrite"))?;
    }
    Ok(())
}

struct Route {
    en: IMMDeviceEnumerator,
    target: Vec<u16>,
    old: Vec<(ERole, Vec<u16>)>,
    policy: IUnknown,
}
impl Route {
    // Windows 11 IPolicyConfig::SetPropertyValue, normal (non-FX) store.
    // Only for our verified render endpoint. Shared USB sets the label alone.
    fn property(&self, key: &PROPERTYKEY, value: &PROPVARIANT) -> Result<()> {
        unsafe {
            type Set = unsafe extern "system" fn(
                *mut std::ffi::c_void,
                *const u16,
                i32,
                *const PROPERTYKEY,
                *const PROPVARIANT,
            ) -> HRESULT;
            let raw = self.policy.as_raw();
            let set: Set = std::mem::transmute(*(*(raw as *const *const usize)).add(12));
            set(raw, self.target.as_ptr(), 0, key, value).ok()?;
        }
        Ok(())
    }
    fn update_identity(
        props: &IPropertyStore,
        peer: Option<&str>,
        write: impl Fn(&PROPERTYKEY, &PROPVARIANT) -> Result<()>,
    ) -> Result<()> {
        let update = |key: &PROPERTYKEY, s: &str| update_string(props, key, s, &write);
        let form = unsafe { props.GetValue(&PKEY_AudioEndpoint_FormFactor)? };
        if unsafe { PropVariantToUInt32(&form)? } != Headphones.0 as u32 {
            write(
                &PKEY_AudioEndpoint_FormFactor,
                &PROPVARIANT::from(Headphones.0 as u32),
            )?;
        }
        // Legacy SysVAD installs expose KSNODETYPE_SPEAKER independently
        // of the endpoint form factor. Match the new headphone topology.
        update(
            &PKEY_AudioEndpoint_JackSubType,
            "{DFF21CE2-F70F-11D0-B917-00A0C9223196}",
        )?;
        update(&PKEY_Device_DeviceDesc, "耳机")?;
        update(&PKEY_DeviceClass_IconPath, HEADPHONE_ICON)?;
        // Windows builds the localized display string from DeviceDesc and
        // the endpoint adapter name. Keep a previously resolved name offline.
        if let Some(peer) = peer {
            update(&ADAPTER_NAME, &label(peer))?;
        }
        Ok(())
    }
    fn identify(&self, d: &IMMDevice) -> Result<()> {
        let props = unsafe { d.OpenPropertyStore(STGM_READ)? };
        Self::update_identity(&props, crate::radio::name().as_deref(), |key, value| {
            self.property(key, value)
        })?;
        let current = unsafe {
            d.OpenPropertyStore(STGM_READ)?
                .GetValue(&PKEY_DeviceInterface_FriendlyName)?
        };
        *OUTPUT.lock().unwrap() = text(&current)?;
        Ok(())
    }
    fn set(&self, role: ERole, path: &[u16]) -> Result<()> {
        unsafe {
            // IPolicyConfig::SetDefaultEndpoint follows IUnknown and ten methods.
            type Set = unsafe extern "system" fn(*mut std::ffi::c_void, *const u16, i32) -> HRESULT;
            let raw = self.policy.as_raw();
            let set: Set = std::mem::transmute(*(*(raw as *const *const usize)).add(13));
            set(raw, path.as_ptr(), role.0).ok()?;
            Ok(())
        }
    }
    // Metadata can be repaired without taking ownership of any default role.
    // With an empty 'old' list, dropping this handle cannot change routing.
    fn prepare(en: IMMDeviceEnumerator, d: &IMMDevice) -> Result<Self> {
        unsafe {
            let mut raw = std::ptr::null_mut();
            HRESULT(windows_sys::Win32::System::Com::CoCreateInstance(
                &windows_sys::core::GUID::from_u128(0x870af99c_171d_4f9e_af0d_e63df40c2bc9),
                std::ptr::null_mut(),
                23,
                &windows_sys::core::GUID::from_u128(0xf8679f50_850a_41cf_9c72_430f290290c8),
                &mut raw,
            ))
            .ok()?;
            let policy = IUnknown::from_raw(raw);
            Ok(Self {
                en,
                target: id(d)?,
                old: vec![],
                policy,
            })
        }
    }
    fn new(en: IMMDeviceEnumerator, d: &IMMDevice) -> Result<Self> {
        let route = Self::prepare(en, d)?;
        if let Err(e) = route.identify(d) {
            crate::write_log(&format!("endpoint metadata: {e}"));
        }
        route.take_defaults()
    }
    // Only the driver edition takes ownership of the two media roles.
    fn take_defaults(mut self) -> Result<Self> {
        unsafe {
            for role in [eConsole, eMultimedia] {
                let old = id(&self.en.GetDefaultAudioEndpoint(eRender, role)?)?;
                if old != self.target {
                    self.old.push((role, old))
                }
            }
            for (role, _) in &self.old {
                self.set(*role, &self.target)?
            }
            Ok(self)
        }
    }
}
// Some Windows audio clients veto stopping the root devnode. Withdraw the
// render endpoint first, and only re-enable an output we disabled ourselves.
pub fn session_output(show: bool) -> Result<()> {
    static OUTPUT_LOCK: std::sync::Mutex<()> = std::sync::Mutex::new(());
    let _lock = OUTPUT_LOCK.lock().unwrap();
    let marker = crate::home().join("winclip-hidden-output");
    if show && !marker.try_exists()? {
        return Ok(());
    }
    let states = DEVICE_STATE(DEVICE_STATE_ACTIVE.0 | DEVICE_STATE_DISABLED.0);
    let (en, Some(device)) = find_endpoint(states)? else {
        return Ok(());
    };
    let route = Route::prepare(en, &device)?;
    let key = String::from_utf16(&route.target[..route.target.len() - 1])?;
    let enabled = unsafe { device.GetState()? } == DEVICE_STATE_ACTIVE;
    if show {
        if std::fs::read_to_string(&marker)? != key {
            return Ok(());
        }
    } else if enabled {
        std::fs::create_dir_all(crate::home())?;
        std::fs::write(&marker, key)?;
    }
    if enabled != show {
        unsafe {
            // IPolicyConfig::SetEndpointVisibility follows SetDefaultEndpoint.
            type Set = unsafe extern "system" fn(*mut std::ffi::c_void, *const u16, i32) -> HRESULT;
            let raw = route.policy.as_raw();
            let set: Set = std::mem::transmute(*(*(raw as *const *const usize)).add(14));
            set(raw, route.target.as_ptr(), i32::from(show)).ok()?;
        }
        crate::write_log(if show {
            "L2HC output enabled"
        } else {
            "L2HC output hidden"
        });
    }
    if show {
        std::fs::remove_file(marker)?;
    }
    Ok(())
}

fn sync_identity() -> Result<()> {
    session_output(true)?;
    let (en, Some(d)) = find_endpoint(DEVICE_STATE_ACTIVE)? else {
        return Ok(());
    };
    Route::prepare(en, &d)?.identify(&d)
}
impl Drop for Route {
    fn drop(&mut self) {
        for (role, old) in &self.old {
            if let Ok(d) = unsafe { self.en.GetDefaultAudioEndpoint(eRender, *role) }
                && id(&d).ok().as_ref() == Some(&self.target)
                && let Err(e) = self.set(*role, old)
            {
                crate::log(&format!("restore {e}"))
            }
        }
    }
}
pub struct Capture {
    absolute: absolute::Absolute,
    _route: Option<Route>,
    client: IAudioClient,
    reader: IAudioCaptureClient,
    vol: Option<IAudioEndpointVolume>,
    buf: VecDeque<f32>,
    pcm: Vec<u8>,
    hold: u32,
    tail: [f32; 256],
    pub drops: u64,
}

impl Capture {
    pub fn shared() -> Result<Self> {
        ensure!(crate::SHARED_USB, "USB audio endpoint not enabled");
        let (en, d) = mirror::shared_source()?;
        Self::open(en, d, true)
    }
    pub fn new(route: bool) -> Result<Self> {
        if crate::SHARED_USB && route {
            return Self::shared();
        }
        let (en, d) = if crate::USER_MODE {
            mirror::source()?
        } else {
            endpoint()?
        };
        Self::open(en, d, route)
    }
    fn open(en: IMMDeviceEnumerator, d: IMMDevice, route: bool) -> Result<Self> {
        let shared = crate::SHARED_USB && route;
        unsafe {
            let client: IAudioClient = d.Activate(CLSCTX_ALL, None)?;
            let vol = if crate::USER_MODE {
                mirror::initialize(&client)?;
                shared.then(|| d.Activate(CLSCTX_ALL, None)).transpose()?
            } else {
                let vol = d.Activate(CLSCTX_ALL, None)?;
                let fmt = client.GetMixFormat()?;
                let f = *fmt;
                let float = f.wFormatTag == 3
                    || (f.wFormatTag == 65534 && f.cbSize >= 22 && {
                        let g = (*fmt.cast::<WAVEFORMATEXTENSIBLE>()).SubFormat;
                        g == GUID::from_u128(0x00000003_0000_0010_8000_00aa00389b71)
                    });
                let valid = float
                    && f.nSamplesPerSec == 96000
                    && f.nChannels == 2
                    && f.wBitsPerSample == 32
                    && f.nBlockAlign == 8;
                let init = valid.then(|| {
                    client.Initialize(
                        AUDCLNT_SHAREMODE_SHARED,
                        AUDCLNT_STREAMFLAGS_LOOPBACK,
                        800000,
                        0,
                        fmt,
                        None,
                    )
                });
                CoTaskMemFree(Some(fmt.cast()));
                init.ok_or_else(|| anyhow::anyhow!("expected float stereo 96 kHz"))??;
                Some(vol)
            };
            let reader = client.GetService()?;
            client.Start()?;
            let r = if crate::USER_MODE {
                // Windows owns the default outputs throughout USB playback.
                // Never take a route snapshot or restore one on disconnect.
                *OUTPUT.lock().unwrap() = mirror::name(&d);
                None
            } else if route {
                Some(Route::new(en, &d)?)
            } else {
                None
            };
            Ok(Self {
                absolute: absolute::Absolute::default(),
                _route: r,
                client,
                reader,
                vol,
                buf: VecDeque::with_capacity(1920 * 9),
                pcm: Vec::with_capacity(5760),
                hold: 0,
                tail: [0.; 256],
                drops: 0,
            })
        }
    }
    pub fn sync_volume(&mut self, event: usize) -> Result<Option<u8>> {
        if crate::SHARED_USB
            && let Some(vol) = &self.vol
        {
            return self.absolute.sync(vol, event);
        }
        Ok(None)
    }
    pub fn read(&mut self, half: bool) -> Result<&[u8]> {
        let mut gain = 1.0;
        unsafe {
            while self.reader.GetNextPacketSize()? > 0 {
                let (mut p, mut n, mut flags) = (std::ptr::null_mut(), 0, 0);
                self.reader
                    .GetBuffer(&mut p, &mut n, &mut flags, None, None)?;
                let len = n as usize * 2;
                if flags & 2 != 0 || p.is_null() {
                    self.buf.resize(self.buf.len() + len, 0.)
                } else {
                    self.buf
                        .extend(std::slice::from_raw_parts(p.cast::<f32>(), len))
                }
                self.reader.ReleaseBuffer(n)?;
                while self.buf.len() > 1920 * 8 {
                    self.buf.drain(..1920);
                    self.drops += 1
                }
            }
            if let Some(vol) = &self.vol {
                let muted = vol.GetMute()?.as_bool();
                let level = vol.GetMasterVolumeLevelScalar()?;
                if crate::SHARED_USB {
                    gain = self
                        .absolute
                        .compensation(level, vol.GetMasterVolumeLevel().unwrap_or(f32::NAN));
                }
                if !crate::USER_MODE && self._route.is_some() {
                    repair::remember_volume(level, muted);
                }
                if muted || level <= 0. || gain == 0. {
                    self.hold = 10
                }
            }
            // WASAPI loopback on the shared USB endpoint already contains
            // Windows' volume curve. Only the exclusive mirror needs gain.
            if PRIVATE_GAIN {
                gain = mirror::gain();
                if gain == 0. {
                    self.hold = self.hold.max(1);
                }
            }
        }
        let mut block = [0f32; 2176];
        block[..256].copy_from_slice(&self.tail);
        let count = self.buf.len().min(1920);
        for (dst, x) in block[256..].iter_mut().zip(self.buf.drain(..count)) {
            *dst = x
        }
        if self.hold > 0 {
            self.hold -= 1;
            block.fill(0.);
            self.buf.clear()
        }
        let out = &mut self.pcm;
        out.clear();
        let mut push = |x: f32| {
            out.extend_from_slice(
                &(((x * gain).clamp(-1., 1.) * 8388607.) as i32).to_le_bytes()[..3],
            )
        };
        if half {
            self.tail.copy_from_slice(&block[1920..]);
            for i in (0..1920).step_by(4) {
                for c in 0..2 {
                    push(
                        FIR.iter()
                            .enumerate()
                            .map(|(j, k)| block[i + c + 2 * j] * k)
                            .sum(),
                    )
                }
            }
        } else {
            for x in &block[256..] {
                push(*x)
            }
        }
        Ok(out)
    }
}
impl Drop for Capture {
    fn drop(&mut self) {
        if crate::SHARED_USB && self.vol.is_some() {
            crate::VOLUME_WAIT.store(false, std::sync::atomic::Ordering::SeqCst);
        }
        if crate::USER_MODE {
            OUTPUT.lock().unwrap().clear();
        }
        unsafe {
            let _ = self.client.Stop();
        }
    }
}
// 96 -> 48 kHz, 129 taps, 22 kHz cutoff, Kaiser beta=8.
include!("fir.rs");

pub(crate) mod absolute;
pub(crate) mod calls;
mod mirror;
pub(crate) mod recovery;
pub(crate) mod repair;

fn stereo_filter(path: &str, peer: u64) -> bool {
    let path = path.to_ascii_lowercase();
    path.contains(r"bthenum#{0000110b-0000-1000-8000-00805f9b34fb}")
        && path.contains(&format!("&{peer:012x}_"))
}

// Resolve again after every PnP transition. Windows replaces the endpoint ID
// on a rebind, and the old endpoint can linger while the new one appears.
fn stereo_endpoint(peer: u64) -> Result<Option<(DEVICE_STATE, IMMDevice)>> {
    unsafe {
        let en: IMMDeviceEnumerator = CoCreateInstance(&MMDeviceEnumerator, None, CLSCTX_ALL)?;
        let devices = en.EnumAudioEndpoints(
            eRender,
            DEVICE_STATE(
                DEVICE_STATE_ACTIVE.0 | DEVICE_STATE_UNPLUGGED.0 | DEVICE_STATE_DISABLED.0,
            ),
        )?;
        let mut found = None;
        for i in 0..devices.GetCount()? {
            let d = devices.Item(i)?;
            let Ok(topo) = d.Activate::<IDeviceTopology>(CLSCTX_ALL, None) else {
                continue;
            };
            let Ok(path) = topo
                .GetConnector(0)
                .and_then(|c| c.GetDeviceIdConnectedTo())
            else {
                continue;
            };
            let matched = path.to_string().is_ok_and(|s| stereo_filter(&s, peer));
            let filter = matched.then(|| en.GetDevice(windows::core::PCWSTR(path.0)));
            CoTaskMemFree(Some(path.0.cast()));
            if let Some(filter) = filter {
                let state = d.GetState()?;
                let entry = Some((state, filter?));
                if state == DEVICE_STATE_ACTIVE {
                    return Ok(entry);
                }
                if found.is_none() || state == DEVICE_STATE_DISABLED {
                    found = entry;
                }
            }
        }
        Ok(found)
    }
}

fn request_stereo(filter: IMMDevice, connect: bool) -> Result<()> {
    use windows::Win32::Media::KernelStreaming::*;
    unsafe {
        let control: IKsControl = filter.Activate(CLSCTX_ALL, None)?;
        let mut property = KSIDENTIFIER::default();
        property.Anonymous.Anonymous = KSIDENTIFIER_0_0 {
            Set: KSPROPSETID_BtAudio,
            Id: if connect {
                KSPROPERTY_ONESHOT_RECONNECT
            } else {
                KSPROPERTY_ONESHOT_DISCONNECT
            }
            .0 as u32,
            Flags: KSPROPERTY_TYPE_GET,
        };
        let mut returned = 0;
        control.KsProperty(
            &property,
            size_of::<KSIDENTIFIER>() as u32,
            std::ptr::null_mut(),
            0,
            &mut returned,
        )?;
    }
    Ok(())
}

// Release the music profile before rebinding. Leaving a live WASAPI render
// pin open causes PNP_VetoOutstandingOpen and a pending reboot on startup.
pub fn release_stereo(peer: u64) -> Result<bool> {
    if !crate::radio::stock_sink(peer) {
        return Ok(false);
    }
    let _com = Com::new()?;
    let Some((DEVICE_STATE_ACTIVE, filter)) = stereo_endpoint(peer)? else {
        return Ok(false);
    };
    request_stereo(filter, false)?;
    for _ in 0..25 {
        std::thread::sleep(std::time::Duration::from_millis(100));
        if !matches!(stereo_endpoint(peer)?, Some((DEVICE_STATE_ACTIVE, _))) {
            std::thread::sleep(std::time::Duration::from_millis(350));
            crate::write_log("Released Windows A2DP playback before driver switch");
            return Ok(true);
        }
    }
    anyhow::bail!("Windows 蓝牙音频仍被占用")
}

#[derive(Debug, PartialEq, Eq)]
enum StereoStep {
    Ready,
    Skip,
    Wait,
    Reconnect,
    Refresh,
}
fn stereo_step(online: Option<bool>, state: Option<DEVICE_STATE>, timed_out: bool) -> StereoStep {
    use StereoStep::*;
    match (online, state) {
        (_, Some(DEVICE_STATE_ACTIVE)) => Ready,
        (Some(true), Some(DEVICE_STATE_UNPLUGGED)) if timed_out => Refresh,
        (Some(true), Some(DEVICE_STATE_UNPLUGGED)) => Reconnect,
        (Some(true), None) | (None, _) => Wait,
        _ => Skip,
    }
}

// A successful KS request only acknowledges the attempt. When the old
// filter stays unplugged, republish just the paired Audio Sink once.
pub fn resume_stereo(peer: u64) -> Result<()> {
    let _com = Com::new()?;
    let mut refreshed = false;
    let mut requested = false;
    let mut ticks = 0;
    loop {
        let endpoint = stereo_endpoint(peer)?;
        let state = endpoint.as_ref().map(|v| v.0);
        match stereo_step(crate::radio::connected(peer), state, ticks >= 12) {
            StereoStep::Ready => {
                crate::write_log("Windows A2DP output active");
                return Ok(());
            }
            StereoStep::Skip => {
                crate::write_log("Windows A2DP restore skipped: offline or disabled");
                return Ok(());
            }
            StereoStep::Reconnect if !requested => {
                if let Some((_, filter)) = endpoint
                    && let Err(e) = request_stereo(filter, true)
                {
                    crate::write_log(&format!("Windows A2DP reconnect: {e:#}"));
                }
                requested = true;
            }
            StereoStep::Refresh if !refreshed => {
                drop(endpoint);
                crate::write_log("Re-registering paired A2DP sink after stale endpoint");
                crate::radio::refresh_stock_sink(peer)?;
                refreshed = true;
                requested = false;
                ticks = 0;
                continue;
            }
            _ => {}
        }
        ensure!(ticks < 40, "Windows A2DP output unavailable");
        ticks += 1;
        std::thread::sleep(std::time::Duration::from_millis(100));
    }
}

#[test]
#[cfg(feature = "shared-usb")]
#[ignore = "requires a second paired stereo headset"]
fn reconnect_second_headset() -> Result<()> {
    let _com = Com::new()?;
    let peer = u64::from_str_radix(&std::env::var("WINCLIP_TEST_PEER")?, 16)?;
    for tick in 0..50 {
        if let Some((state, filter)) = stereo_endpoint(peer)? {
            if state == DEVICE_STATE_ACTIVE {
                println!("A2DP ready at {tick}");
                return Ok(());
            }
            if state == DEVICE_STATE_UNPLUGGED && tick % 20 == 0 {
                println!("A2DP request {:?}", request_stereo(filter, true));
            }
        }
        std::thread::sleep(std::time::Duration::from_millis(200));
    }
    anyhow::bail!("A2DP not ready")
}

#[test]
fn match_only_the_selected_stereo_filter() {
    let filter = r"{2}.\\?\bthenum#{0000110b-0000-1000-8000-00805f9b34fb}_localmfg&0046#b&6329654&0&0123456789ab_c00000000#{6994ad04-93ef-11d0-a3cc-00a0c9223196}\src";
    assert!(stereo_filter(filter, 0x0123456789AB));
    assert!(!stereo_filter(filter, 0x0123456789AC));
    assert!(!stereo_filter(
        &filter.replace("110b", "111e"),
        0x0123456789AB
    ));
}

#[test]
fn stereo_handoff_only_repairs_an_online_unplugged_sink() {
    use StereoStep::*;
    assert_eq!(
        stereo_step(Some(true), Some(DEVICE_STATE_ACTIVE), true),
        Ready
    );
    assert_eq!(
        stereo_step(Some(true), Some(DEVICE_STATE_UNPLUGGED), false),
        Reconnect
    );
    assert_eq!(
        stereo_step(Some(true), Some(DEVICE_STATE_UNPLUGGED), true),
        Refresh
    );
    assert_eq!(
        stereo_step(Some(true), Some(DEVICE_STATE_DISABLED), true),
        Skip
    );
    assert_eq!(stereo_step(Some(true), None, true), Wait);
    assert_eq!(
        stereo_step(Some(false), Some(DEVICE_STATE_UNPLUGGED), true),
        Skip
    );
    assert_eq!(stereo_step(None, Some(DEVICE_STATE_UNPLUGGED), true), Wait);
}
