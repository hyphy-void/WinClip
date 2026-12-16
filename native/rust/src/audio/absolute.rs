//! Windows mixes this USB endpoint in software. Only remove that single
//! attenuation after the headset itself confirms the same volume.
use super::*;
use std::sync::atomic::Ordering::SeqCst;

const FULL: u8 = 127;
pub(crate) const LIMITED: u8 = 64;

#[derive(Default)]
pub(super) struct Absolute {
    local: Option<u8>,
    confirmed: Option<u8>,
    limit: u8,
    stable: u8,
    gain: f32,
}

fn percent(raw: u8, limit: u8) -> u8 {
    let max = u16::from(limit);
    ((u16::from(raw.min(limit)) * 100 + max / 2) / max) as u8
}

fn avrcp(level: u8, limit: u8) -> u8 {
    ((u16::from(level.min(100)) * u16::from(limit) + 50) / 100) as u8
}

impl Absolute {
    // Returns (write to Windows, request from headset). The first report
    // must never raise the quieter side. A physical gesture past the limit
    // needs a corrective command even if Windows already reads 100%.
    fn update(&mut self, level: u8, event: usize, limit: u8) -> (Option<u8>, Option<u8>) {
        let raw = (event & 127) as u8;
        let previous = self.local.replace(level);
        let old_limit = std::mem::replace(&mut self.limit, limit);
        let switched = old_limit != 0 && old_limit != limit;
        if previous != Some(level) || event != 0 || switched {
            self.stable = 0;
        }
        match event {
            0x8300 => self.confirmed = None,
            0x8000..=0x807f | 0x8100..=0x817f | 0x8200..=0x827f => self.confirmed = Some(raw),
            _ => {}
        }
        if switched {
            // Enabling scales down the current percentage. Disabling frees
            // the upper range without turning up the headphones.
            let before = avrcp(level, old_limit);
            let desired = before.min(avrcp(level, limit));
            let target = self.confirmed.map_or(desired, |v| v.min(desired));
            let pct = if avrcp(level, limit) == target {
                level
            } else {
                percent(target, limit)
            };
            self.local = Some(pct);
            return (
                (pct != level).then_some(pct),
                self.confirmed.map(|_| target),
            );
        }
        if matches!(event, 0x8000..=0x807f | 0x8100..=0x817f) {
            let target = percent(raw, limit);
            if event < 0x8100 {
                let local = avrcp(level, limit);
                if local == raw || (raw <= limit && target == level) {
                    return (None, None);
                }
                if local < raw {
                    return (None, Some(local));
                }
            }
            self.local = Some(target);
            return (
                (level != target).then_some(target),
                (raw > limit).then_some(limit),
            );
        }
        if self.confirmed.is_some() && (previous != Some(level) || raw > limit) {
            return (None, Some(avrcp(level, limit)));
        }
        (None, None)
    }

    fn waiting(&self) -> bool {
        self.limit == LIMITED && self.confirmed.is_none_or(|v| v > LIMITED)
    }

    pub(super) fn sync(&mut self, vol: &IAudioEndpointVolume, event: usize) -> Result<Option<u8>> {
        let limit = if crate::HEARING_PROTECTION.load(SeqCst) {
            LIMITED
        } else {
            FULL
        };
        unsafe {
            let level = (vol.GetMasterVolumeLevelScalar()? * 100.).round() as u8;
            let (write, request) = self.update(level, event, limit);
            crate::VOLUME_WAIT.store(self.waiting(), SeqCst);
            if let Some(target) = write {
                vol.SetMasterVolumeLevelScalar(f32::from(target) / 100., std::ptr::null())?;
                crate::write_log(&format!("AVRCP -> Windows {target}%"));
            }
            Ok(request)
        }
    }

    pub(super) fn compensation(&mut self, level: f32, db: f32) -> f32 {
        if self.waiting() {
            self.stable = 0;
            self.gain = 1.;
            return 0.;
        }
        let current = (level * 100.).round() as u8;
        if current == 0 || self.confirmed.is_none() || !(-96.0..=0.0).contains(&db) {
            self.stable = 0;
            self.gain = 1.;
            return 1.;
        }
        // Keep the quieter correction during a drag. Immediately reduce
        // compensation on volume-up. Never increase it until the headset
        // confirms and the old Windows samples drain (up to eight blocks).
        let inverse = 10f32.powf((-db / 20.).min(2.4));
        self.gain = self.gain.clamp(1., inverse);
        // Multiple Windows slider positions share one protected step.
        let matches = self
            .confirmed
            .is_some_and(|v| avrcp(current, self.limit) == v || percent(v, self.limit) == current);
        if !matches || self.local != Some(current) {
            self.stable = 0;
            return self.gain;
        }
        self.stable = self.stable.saturating_add(1);
        if self.stable > 10 {
            self.gain += (inverse - self.gain) / 23u8.saturating_sub(self.stable).max(1) as f32;
        }
        self.gain
    }
}

#[test]
fn protection_caps_both_directions_and_mutes_until_confirmed() {
    let mut v = Absolute::default();
    assert_eq!(v.update(100, 0, LIMITED), (None, None));
    assert_eq!(v.compensation(1., 0.), 0.);
    assert_eq!(v.update(100, 0x807f, LIMITED), (None, Some(64)));
    assert_eq!(v.compensation(1., 0.), 0.);
    assert_eq!(v.update(100, 0x8240, LIMITED), (None, None));
    assert_eq!(v.compensation(1., 0.), 1.);
    assert_eq!(v.update(100, 0x8143, LIMITED), (None, Some(64)));
    assert!(v.waiting());
    assert_eq!(v.update(100, 0x827f, LIMITED), (None, Some(64)));
    assert_eq!(v.update(100, 0x8120, LIMITED), (Some(50), None));
    assert!(!v.waiting());
    v.update(50, 0x8300, LIMITED);
    assert!(v.waiting());
    for pct in 0..=100 {
        let raw = avrcp(pct, LIMITED);
        assert!(raw <= 64 && percent(raw, LIMITED).abs_diff(pct) <= 1);
        assert_eq!(v.update(pct, 0x8000 | raw as usize, LIMITED), (None, None));
        assert!(!v.waiting());
    }
    for raw in 0..=127 {
        let (write, command) = v.update(50, 0x8100 | raw, LIMITED);
        assert!(write.is_none_or(|p| p <= 100));
        assert_eq!(command, (raw > 64).then_some(64));
    }
}

#[test]
fn changing_limit_never_raises_headset_level() {
    let mut v = Absolute::default();
    v.update(100, 0x807f, FULL);
    assert_eq!(v.update(100, 0, LIMITED), (None, Some(64)));
    assert!(v.waiting());
    v.update(100, 0x8240, LIMITED);
    assert_eq!(v.update(100, 0, FULL), (Some(50), Some(64)));
    assert_eq!(v.update(50, 0x8240, FULL), (None, None));
    assert_eq!(v.update(100, 0, FULL), (None, Some(127)));
    assert_eq!(v.update(50, 0, LIMITED), (None, Some(32)));
    assert_eq!(v.update(50, 0x8220, LIMITED), (None, None));
    assert_eq!(v.update(50, 0, FULL), (Some(25), Some(32)));
}

#[test]
fn quieter_start_gestures_and_stale_replies() {
    for pct in 0..=100 {
        assert_eq!(percent(avrcp(pct, FULL), FULL), pct);
    }
    let mut v = Absolute::default();
    assert_eq!(v.update(100, 0, FULL), (None, None));
    assert_eq!(v.update(100, 0x8000 | 37, FULL), (Some(29), None));
    assert_eq!(v.update(29, 0, FULL), (None, None));
    assert_eq!(v.update(14, 0, FULL), (None, Some(18)));
    assert_eq!(v.update(12, 0x8200 | 18, FULL), (None, Some(15)));
    assert_eq!(v.compensation(0.12, -32.), 1.);
    assert_eq!(v.update(12, 0x8100 | 50, FULL), (Some(39), None));
    assert_eq!(v.update(39, 0, FULL), (None, None));
    assert_eq!(v.update(39, 0x8300, FULL), (None, None));
    assert_eq!(v.update(14, 0x8000 | 37, FULL), (None, Some(18)));
    assert_eq!(v.update(0, 0, FULL), (None, Some(0)));
}

#[test]
fn only_invert_confirmed_stable_windows_master_attenuation() {
    let mut v = Absolute::default();
    assert_eq!(v.update(50, 0x8000 | 75, FULL), (None, Some(64)));
    for _ in 0..32 {
        assert_eq!(v.compensation(0.5, -10.51), 1.);
    }
    v.update(50, 0x8200 | 64, FULL);
    for _ in 0..10 {
        assert_eq!(v.compensation(0.5, -10.51), 1.);
    }
    for _ in 0..12 {
        v.compensation(0.5, -10.51);
    }
    assert!((v.compensation(0.5, -10.51) * 0.2982 - 1.).abs() < 0.001);
    // A small change must not drop playback back to double attenuation.
    v.update(49, 0, FULL);
    assert!((v.compensation(0.49, -10.8) * 0.2982 - 1.).abs() < 0.001);
    assert_eq!(v.compensation(1., 0.), 1.);
    assert_eq!(v.compensation(0., -96.), 1.);
    v.update(50, 0x8300, FULL);
    assert_eq!(v.compensation(0.5, -10.51), 1.);
}
