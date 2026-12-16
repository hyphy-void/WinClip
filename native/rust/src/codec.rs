use anyhow::{Result, ensure};
use std::{ffi::c_void, sync::Mutex};
#[repr(C, packed)]
struct Param {
    hz: u32,
    bits: i16,
    channels: i16,
    n: i16,
    kbps: i16,
}
type Handle = *mut c_void;
unsafe extern "C" {
    fn l2hc_create_with_mdct(transform: Option<crate::mdct::Transform>) -> Handle;
    fn l2hc_native_destroy(h: Handle);
    fn l2hc_native_set_v2_96k(h: Handle, p: &Param) -> i32;
    fn l2hc_native_set_param(h: Handle, p: &Param) -> i32;
    fn l2hc_native_encode(h: Handle, input: *const u8, n: u32, out: *mut u8, len: &mut u32) -> i32;
}
pub struct Encoder {
    h: Handle,
    accelerated: bool,
    hz: u32,
    kbps: i16,
    out: [u8; 1320],
}
impl Drop for Encoder {
    fn drop(&mut self) {
        unsafe { l2hc_native_destroy(self.h) }
    }
}
impl Encoder {
    pub fn new(hz: u32) -> Result<Self> {
        Self::configured(hz, true)
    }
    pub fn configured(hz: u32, prefer: bool) -> Result<Self> {
        let selected = crate::mdct::select(hz as usize / 100, prefer);
        match Self::with_transform(hz, selected) {
            Err(_) if selected.is_some() => Self::with_transform(hz, None),
            other => other,
        }
    }
    pub fn name(&self) -> &'static str {
        if !self.accelerated {
            "SSE"
        } else if cfg!(feature = "fft-mdct") {
            "FFT (experimental)"
        } else {
            "AVX2"
        }
    }
    fn with_transform(hz: u32, transform: Option<crate::mdct::Transform>) -> Result<Self> {
        static INIT: Mutex<()> = Mutex::new(());
        let _guard = INIT.lock().unwrap();
        ensure!(matches!(hz, 48000 | 96000));
        let h = unsafe { l2hc_create_with_mdct(transform) };
        ensure!(!h.is_null());
        Ok(Self {
            h,
            accelerated: transform.is_some(),
            hz,
            kbps: 0,
            out: [0; 1320],
        })
    }
    pub fn encode(&mut self, pcm: &[u8], kbps: i16) -> Result<&[u8]> {
        ensure!(pcm.len() == self.hz as usize / 100 * 6 && matches!(kbps, 320 | 640 | 960));
        if self.kbps != kbps {
            let p = Param {
                hz: self.hz,
                bits: 24,
                channels: 2,
                n: (self.hz / 100) as i16,
                kbps,
            };
            let set = if self.hz == 96000 {
                l2hc_native_set_v2_96k
            } else {
                l2hc_native_set_param
            };
            ensure!(unsafe { set(self.h, &p) } == 0);
            self.kbps = kbps;
        }
        let mut len = 0;
        ensure!(
            unsafe {
                l2hc_native_encode(
                    self.h,
                    pcm.as_ptr(),
                    pcm.len() as _,
                    self.out.as_mut_ptr(),
                    &mut len,
                )
            } == 0
                && len == kbps as u32 * 10 / 8
        );
        Ok(&self.out[..len as usize])
    }
}
// Exercise both supported frame sizes in a separate process before opening
// Bluetooth. An illegal instruction or a bad result must not kill the tray.
#[cfg(not(feature = "fft-mdct"))]
pub fn probe_avx2() -> Result<()> {
    for (hz, kbps) in [(48000, 320), (96000, 960)] {
        let transform = crate::mdct::exact(hz as usize / 100)
            .ok_or_else(|| anyhow::anyhow!("AVX2 unavailable"))?;
        let mut fast = Encoder::with_transform(hz, Some(transform))?;
        let mut reference = Encoder::with_transform(hz, None)?;
        let pcm: Vec<_> = (0..hz * 6 / 100).map(|i| (i * 31 + i / 11) as u8).collect();
        ensure!(
            fast.encode(&pcm, kbps)? == reference.encode(&pcm, kbps)?,
            "AVX2 self-test mismatch"
        );
    }
    Ok(())
}

// 10 ms per frame. A clear 640 kbps queue cannot prove that the two
// packets per frame at 960 will fit, so guard early promotion in both modes.
const FAST_START: u32 = 300;
const NORMAL_START: u32 = 1000;

#[derive(Default)]
pub struct Bitrate {
    mode: usize,
    high: bool,
    startup: u32,
    fast_clean: u32,
    cautious: bool,
    low: u32,
    clean: u32,
    busy: u32,
    hold: u32,
    stable: u32,
    dropped: bool,
    shared_fallback: bool,
    voice_recovery: Option<u32>,
}
impl Bitrate {
    pub fn new(mode: usize) -> Self {
        Self {
            mode,
            ..Self::default()
        }
    }
    pub fn rate(&self) -> i16 {
        if self.voice_recovery.is_some() {
            return 320;
        }
        match self.mode {
            0 if self.shared_fallback => 320,
            0 | 960 if self.high => 960,
            0 | 960 | 640 => 640,
            _ => 320,
        }
    }
    // The headset's synchronous voice channel reserves airtime before any
    // queue pressure is visible. Hold music low across short HFP restarts.
    pub fn prioritize_voice(&mut self, voice: bool) {
        if crate::SHARED_USB && voice {
            self.voice_recovery = Some(0);
        }
    }
    pub fn observe(&mut self, q: usize, disrupted: bool) {
        if let Some(clean) = &mut self.voice_recovery {
            *clean = if q <= 5 && !disrupted { *clean + 1 } else { 0 };
            if *clean >= 100 {
                *self = Self {
                    mode: self.mode,
                    high: self.mode == 960,
                    // The same ACL is still up. Repeating the cold-start
                    // guard here turned a short post-call burst into a
                    // ten-second 640 kbps hold on a healthy connection.
                    startup: if self.mode == 960 { NORMAL_START } else { 0 },
                    ..Self::default()
                };
            }
            return;
        }
        if !matches!(self.mode, 0 | 960) {
            return;
        }
        let guarding = self.startup < NORMAL_START;
        self.startup = (self.startup + 1).min(NORMAL_START);
        if crate::SHARED_USB && self.mode == 0 && !self.high {
            // A second Windows A2DP stream can exhaust the airtime even at
            // 640. Avoid oscillation by requiring five clean seconds at 320.
            if self.shared_fallback {
                self.clean = if q <= 5 && !disrupted {
                    self.clean + 1
                } else {
                    0
                };
                if self.clean >= 500 {
                    self.shared_fallback = false;
                    self.clean = 0;
                    self.low = 0;
                }
                return;
            }
            self.busy = if q >= 12 { self.busy + 1 } else { 0 };
            if q >= 20 || self.busy >= 10 {
                self.shared_fallback = true;
                self.dropped = true;
                self.hold = self.hold.max(1500);
                self.busy = 0;
                self.clean = 0;
                return;
            }
        }
        if self.high {
            if self.mode == 960 && !guarding && !(crate::SHARED_USB && q >= 32) {
                // Shared airtime can collapse mid-stream. At 32 pending,
                // use one RTP packet per frame until two clean seconds.
                return;
            }
            self.stable = self.stable.saturating_add(1);
            if self.stable >= 4500 {
                self.hold = 0;
            }
            self.busy = if q >= 12 { self.busy + 1 } else { 0 };
            if q >= 24 || self.busy >= 5 {
                let adaptive = self.mode == 0;
                *self = Self {
                    mode: self.mode,
                    startup: self.startup,
                    cautious: true,
                    hold: if adaptive {
                        (self.hold + 1500).min(6000)
                    } else {
                        0
                    },
                    dropped: adaptive,
                    ..Self::default()
                };
            }
            return;
        }

        self.low = self.low.saturating_add(1);
        self.clean = if q <= 5 && !disrupted {
            self.clean.saturating_add(1)
        } else {
            0
        };
        if self.dropped {
            // Never use the startup shortcut for adaptive recovery.
            self.high = self.low >= self.hold && self.clean >= 1500;
            return;
        }
        self.cautious |= disrupted || q > 5;
        self.fast_clean = if q <= 2 {
            self.fast_clean.saturating_add(1)
        } else {
            0
        };
        self.high = (!self.cautious && self.fast_clean >= FAST_START)
            || (self.startup >= NORMAL_START && self.clean >= 200);
    }
}
pub fn packets(frame: &[u8], mtu: usize, seq: &mut u16, ts: u32) -> Result<Vec<Vec<u8>>> {
    ensure!(mtu > 13);
    let mut room = mtu - 13;
    if frame.len() > room && frame.len() <= room * 2 {
        room = frame.len().div_ceil(2)
    }
    Ok(frame
        .chunks(room)
        .enumerate()
        .map(|(i, data)| {
            let mut v = Vec::with_capacity(data.len() + 14);
            v.extend([128, 96]);
            v.extend(seq.to_be_bytes());
            *seq = seq.wrapping_add(1);
            v.extend(ts.to_be_bytes());
            v.extend([0, 0, 0, 1, (i == 0) as u8]);
            v.extend(data);
            v
        })
        .collect())
}
#[test]
fn all_desktop_formats() {
    for (hz, kbps) in [(48000, 320), (96000, 320), (96000, 640), (96000, 960)] {
        let mut e = Encoder::new(hz).unwrap();
        assert!(e.encode(&[0; 12], kbps).is_err());
        let data = e.encode(&vec![0; hz as usize / 100 * 6], kbps).unwrap();
        assert_eq!(data.len(), kbps as usize * 10 / 8);
        let mut seq = u16::MAX;
        let p = packets(data, 895, &mut seq, u32::MAX).unwrap();
        assert_eq!(p[0][..4], [128, 96, 255, 255]);
        assert_eq!(seq, p.len() as u16 - 1);
        assert!(p.iter().all(|v| v[4..8] == [255; 4] && v.len() <= 895));
    }
}
#[test]
fn stable_start_reaches_960_after_three_seconds() {
    for mode in [0, 960] {
        let mut a = Bitrate::new(mode);
        for _ in 0..300 {
            assert_eq!(a.rate(), 640);
            a.observe(2, false);
        }
        assert_eq!(a.rate(), 960);
    }
}
#[test]
fn warmup_requires_consistent_headroom() {
    for mode in [0, 960] {
        let mut a = Bitrate::new(mode);
        for _ in 0..250 {
            a.observe(1, false);
        }
        a.observe(3, false);
        for _ in 0..299 {
            a.observe(1, false);
        }
        assert_eq!(a.rate(), 640);
        a.observe(1, false);
        assert_eq!(a.rate(), 960);
        for (queue, disrupted) in [(6, false), (1, true)] {
            let mut b = Bitrate::new(mode);
            b.observe(queue, disrupted);
            for _ in 1..999 {
                b.observe(1, false);
                assert_eq!(b.rate(), 640);
            }
            b.observe(1, false);
            assert_eq!(b.rate(), 960);
        }
    }
}
#[test]
fn fixed_960_protects_early_start_then_locks() {
    let mut b = Bitrate::new(960);
    for _ in 0..300 {
        b.observe(1, false);
    }
    for _ in 0..4 {
        b.observe(12, false);
    }
    assert_eq!(b.rate(), 960);
    b.observe(12, false);
    assert_eq!(b.rate(), 640);
    for _ in 305..999 {
        b.observe(1, false);
    }
    assert_eq!(b.rate(), 640);
    b.observe(6, false);
    for _ in 0..199 {
        b.observe(1, false);
    }
    assert_eq!(b.rate(), 640);
    b.observe(1, false);
    assert_eq!(b.rate(), 960);
    b.observe(24, false);
    assert_eq!(b.rate(), 960);
}
#[test]
#[cfg(feature = "shared-usb")]
fn shared_960_recovers_from_sustained_backlog_after_warmup() {
    let mut fixed = Bitrate::new(960);
    for _ in 0..1200 {
        fixed.observe(1, false);
    }
    assert_eq!(fixed.rate(), 960);
    fixed.observe(36, false);
    assert_eq!(fixed.rate(), 640);
    for _ in 0..199 {
        fixed.observe(1, false);
    }
    assert_eq!(fixed.rate(), 640);
    fixed.observe(1, false);
    assert_eq!(fixed.rate(), 960);
}
#[test]
#[cfg(feature = "shared-usb")]
fn headset_voice_takes_priority_until_the_queue_recovers() {
    for (mode, restored) in [(960, 960), (640, 640), (320, 320), (48, 320), (0, 640)] {
        let mut b = Bitrate::new(mode);
        for _ in 0..1200 {
            b.observe(1, false);
        }
        for _ in 0..500 {
            b.prioritize_voice(true);
            assert_eq!(b.rate(), 320);
            b.observe(1, false);
        }
        for _ in 0..200 {
            b.prioritize_voice(false);
            b.observe(8, false);
            assert_eq!(b.rate(), 320);
        }
        for _ in 0..99 {
            b.observe(1, false);
            assert_eq!(b.rate(), 320);
        }
        b.observe(1, true);
        for _ in 0..100 {
            b.observe(1, false);
        }
        assert_eq!(b.rate(), restored);
        if mode == 960 {
            for _ in 0..5 {
                b.observe(12, false);
            }
            assert_eq!(b.rate(), 960);
            b.observe(32, false);
            assert_eq!(b.rate(), 640);
        }
    }
}
#[test]
fn lower_modes_do_not_ramp() {
    for (mode, rate) in [(48, 320), (320, 320), (640, 640)] {
        let mut a = Bitrate::new(mode);
        for _ in 0..1500 {
            assert_eq!(a.rate(), rate);
            a.observe(1, false);
        }
    }
}
#[test]
fn shared_link_can_back_off_below_640_without_changing_fixed_modes() {
    let mut auto = Bitrate::new(0);
    auto.observe(20, false);
    assert_eq!(auto.rate(), if crate::SHARED_USB { 320 } else { 640 });
    if crate::SHARED_USB {
        for _ in 0..499 {
            auto.observe(1, false);
        }
        auto.observe(6, false);
        for _ in 0..499 {
            auto.observe(1, false);
        }
        assert_eq!(auto.rate(), 320);
        auto.observe(1, false);
        assert_eq!(auto.rate(), 640);
        for _ in 0..10 {
            auto.observe(12, false);
        }
        assert_eq!(auto.rate(), 320);
    }
    let mut fixed = Bitrate::new(640);
    fixed.observe(44, false);
    assert_eq!(fixed.rate(), 640);
}
#[test]
fn switches() {
    let mut a = Bitrate::new(0);
    for _ in 0..300 {
        a.observe(1, false)
    }
    assert_eq!(a.rate(), 960);
    for _ in 0..5 {
        a.observe(12, false)
    }
    assert_eq!(a.rate(), 640);
    for _ in 0..1499 {
        a.observe(0, false)
    }
    assert_eq!(a.rate(), 640);
    a.observe(0, false);
    assert_eq!(a.rate(), 960);
    a.observe(24, false);
    for _ in 0..2999 {
        a.observe(0, false)
    }
    assert_eq!(a.rate(), 640);
    a.observe(0, false);
    assert_eq!(a.rate(), 960)
}
#[test]
fn frame() {
    let mut e = Encoder::new(96000).unwrap();
    let mut seq = 65535;
    for b in [640, 960, 640] {
        let f = e.encode(&[1; 5760], b).unwrap();
        let p = packets(f, 895, &mut seq, 960).unwrap();
        assert_eq!(p.len(), if b == 960 { 2 } else { 1 });
        assert_eq!(p[0][12], 1);
        if b == 960 {
            assert_eq!(p[1].len(), 613);
            assert_eq!(p[1][12], 0)
        }
        assert_eq!(
            p.iter()
                .flat_map(|v| v[13..].iter().copied())
                .collect::<Vec<_>>(),
            f
        )
    }
}

#[cfg(test)]
mod comparison {
    use super::*;
    use crate::mdct;
    use std::time::Instant;
    fn compare(count: usize) {
        for (rate, kbps) in [(48000, 320), (96000, 640), (96000, 960)] {
            let n = rate as usize / 100;
            let mut encoders = [
                Encoder::with_transform(rate, None).unwrap(),
                Encoder::with_transform(rate, mdct::exact(n)).unwrap(),
                Encoder::with_transform(rate, Some(mdct::fft::transform)).unwrap(),
            ];
            let mut times: [Vec<u128>; 3] = Default::default();
            let mut diffs = 0;
            let mut seed = 42u32;
            let mut pcm = vec![0u8; 6 * n];
            let mut results: [Vec<u8>; 3] = Default::default();
            for frame in 0..count {
                for v in &mut pcm {
                    seed = seed.wrapping_mul(1664525).wrapping_add(1013904223);
                    *v = (seed >> 24) as u8;
                }
                if frame == 0 {
                    pcm.fill(0)
                }
                if frame == 1 {
                    pcm.fill(0);
                    pcm[2] = 127
                }
                if frame == 2 {
                    pcm.fill(0x55)
                }
                for j in 0..3 {
                    let i = (frame + j) % 3;
                    let start = Instant::now();
                    let data = encoders[i].encode(&pcm, kbps).unwrap();
                    times[i].push(start.elapsed().as_nanos());
                    results[i].clear();
                    results[i].extend_from_slice(data);
                }
                assert!(
                    results[0] == results[1],
                    "AVX2 mismatch {rate}/{kbps} frame {frame}"
                );
                if results[0] != results[2] {
                    diffs += 1
                }
            }
            let median = times.map(|mut v| {
                v.sort_unstable();
                v[count / 2] as f64 / 1000.
            });
            println!(
                "{rate}/{kbps} {count} frames: median us [C SSE, Rust exact (AVX2={}), Rust FFT] = {median:?}, FFT frames different = {diffs}",
                mdct::exact(n).is_some()
            );
        }
    }
    #[test]
    fn compare_encoders() {
        compare(25)
    }

    #[test]
    fn stereo_tones_across_rate_changes() {
        let mut reference = Encoder::with_transform(96000, None).unwrap();
        let mut exact = Encoder::with_transform(96000, mdct::exact(960)).unwrap();
        let mut fft = Encoder::with_transform(96000, Some(mdct::fft::transform)).unwrap();
        let mut pcm = Vec::with_capacity(5760);
        let mut changed = 0;
        for frame in 0..120 {
            pcm.clear();
            for i in 0..960 {
                let phase = std::f64::consts::TAU * (frame * 960 + i) as f64 / 96000.;
                for pitch in [440., 659.255] {
                    let x = (phase * pitch).sin() + 0.2 * (phase * 3. * pitch).sin();
                    pcm.extend_from_slice(&((x * 4_000_000.) as i32).to_le_bytes()[..3]);
                }
            }
            let kbps = [640, 960, 320, 960][frame / 30];
            let expected = reference.encode(&pcm, kbps).unwrap();
            assert_eq!(exact.encode(&pcm, kbps).unwrap(), expected);
            let experimental = fft.encode(&pcm, kbps).unwrap();
            assert_eq!(experimental.len(), expected.len());
            assert_eq!(experimental[0] >> 1, expected[0] >> 1);
            changed += usize::from(experimental != expected);
        }
        println!("Stereo tones: FFT differing frames {changed}/120");
    }
    #[test]
    #[ignore = "release benchmark"]
    fn bench_mdct() {
        compare(1000)
    }
}
