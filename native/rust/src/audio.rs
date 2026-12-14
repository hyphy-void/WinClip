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
    endpoint().map(|_| ())
}
pub fn set_level(percent: i32) -> Result<()> {
    unsafe {
        let v: IAudioEndpointVolume = endpoint()?.1.Activate(CLSCTX_ALL, None)?;
        v.SetMasterVolumeLevelScalar(percent.clamp(0, 100) as f32 / 100., std::ptr::null())?;
    }
    Ok(())
}
pub fn toggle_mute() -> Result<()> {
    unsafe {
        let v: IAudioEndpointVolume = endpoint()?.1.Activate(CLSCTX_ALL, None)?;
        v.SetMute(!v.GetMute()?.as_bool(), std::ptr::null())?;
    }
    Ok(())
}
pub fn volume() -> Result<(i32, bool)> {
    unsafe {
        let v: IAudioEndpointVolume = endpoint()?.1.Activate(CLSCTX_ALL, None)?;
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
        "L2HC Audio".into()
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
struct Route {
    en: IMMDeviceEnumerator,
    target: Vec<u16>,
    old: Vec<(ERole, Vec<u16>)>,
    policy: IUnknown,
}
impl Route {
    // Windows 11 IPolicyConfig::SetPropertyValue, normal (non-FX) store.
    // Only called on the unique ROOT\L2hcAudio render endpoint.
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
    fn identify(&self, d: &IMMDevice) -> Result<()> {
        let props = unsafe { d.OpenPropertyStore(STGM_READ)? };
        let read = |k: &PROPERTYKEY| -> Result<String> { text(&unsafe { props.GetValue(k)? }) };
        let update = |key: &PROPERTYKEY, s: &str| -> Result<()> {
            if read(key).as_deref().ok() != Some(s) {
                let mut v = PROPVARIANT::default();
                unsafe {
                    PropVariantChangeType(
                        &mut v,
                        &PROPVARIANT::from(s),
                        PROPVAR_CHANGE_FLAGS(0),
                        VT_LPWSTR,
                    )?;
                }
                self.property(key, &v)?;
            }
            Ok(())
        };
        let form = unsafe { props.GetValue(&PKEY_AudioEndpoint_FormFactor)? };
        if unsafe { PropVariantToUInt32(&form)? } != Headphones.0 as u32 {
            self.property(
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
        update(
            &PKEY_DeviceClass_IconPath,
            r"%windir%\system32\mmres.dll,-3031",
        )?;
        // Windows builds the localized display string from DeviceDesc and
        // the endpoint adapter name. Keep a previously resolved name offline.
        let adapter = PROPERTYKEY {
            fmtid: GUID::from_u128(0xb3f8fa53_0004_438e_9003_51a46e139bfc),
            pid: 6,
        };
        if let Some(peer) = crate::radio::name() {
            let name = label(&peer);
            update(&adapter, &name)?;
        }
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
    fn new(en: IMMDeviceEnumerator, d: &IMMDevice) -> Result<Self> {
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
            let mut route = Self {
                en,
                target: id(d)?,
                old: vec![],
                policy,
            };
            if let Err(e) = route.identify(d) {
                crate::write_log(&format!("endpoint metadata: {e}"));
            }
            for role in [eConsole, eMultimedia] {
                let old = id(&route.en.GetDefaultAudioEndpoint(eRender, role)?)?;
                if old != route.target {
                    route.old.push((role, old))
                }
            }
            for (role, _) in &route.old {
                route.set(*role, &route.target)?
            }
            Ok(route)
        }
    }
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
    _route: Option<Route>,
    client: IAudioClient,
    reader: IAudioCaptureClient,
    vol: IAudioEndpointVolume,
    buf: VecDeque<f32>,
    pcm: Vec<u8>,
    hold: u32,
    tail: [f32; 256],
    pub drops: u64,
}
impl Capture {
    pub fn new(route: bool) -> Result<Self> {
        unsafe {
            let (en, d) = endpoint()?;
            let client: IAudioClient = d.Activate(CLSCTX_ALL, None)?;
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
            let reader = client.GetService()?;
            client.Start()?;
            let r = if route {
                Some(Route::new(en, &d)?)
            } else {
                None
            };
            Ok(Self {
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
    pub fn read(&mut self, half: bool) -> Result<&[u8]> {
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
            let muted = self.vol.GetMute()?.as_bool();
            let level = self.vol.GetMasterVolumeLevelScalar()?;
            if self._route.is_some() {
                repair::remember_volume(level, muted);
            }
            if muted || level <= 0. {
                self.hold = 10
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
            out.extend_from_slice(&((x.clamp(-1., 1.) * 8388607.) as i32).to_le_bytes()[..3])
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
        unsafe {
            let _ = self.client.Stop();
        }
    }
}
// 96 -> 48 kHz, 129 taps, 22 kHz cutoff, Kaiser beta=8.
include!("fir.rs");

pub(crate) mod recovery;
pub(crate) mod repair;
