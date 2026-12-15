use crate::radio::Radio;
use anyhow::{Result, bail, ensure};
use std::thread::sleep;
use std::time::{Duration, Instant};
const PROFILE: &[u8] = &[63, 5, 1, 9, 9, 0, 0, 1, 90, 129, 232, 3, 1, 2, 5, 33, 144];
const CIE: &[u8] = &[125, 2, 0, 0, 55, 76, 2, 20, 1, 96];
fn services(cie: &[u8]) -> Vec<u8> {
    [&[1, 0, 7, (cie.len() + 2) as u8, 0, 255], cie].concat()
}
fn choose(mut caps: &[u8], mask: u8) -> Result<Option<Vec<u8>>> {
    let mut transport = false;
    let mut choice = None;
    while !caps.is_empty() {
        ensure!(
            caps.len() >= 2 && caps.len() >= 2 + caps[1] as usize,
            "truncated capability"
        );
        let (item, rest) = caps.split_at(2 + caps[1] as usize);
        caps = rest;
        if item == [1, 0] {
            transport = true
        }
        if item[0] == 7
            && item.len() >= 14
            && item[2] >> 4 == 0
            && item[3] == 255
            && item[4..11] == CIE[..7]
            && item[11] & mask != 0
            && item[12] & 1 != 0
        {
            let mut cie = item[4..].to_vec();
            cie[7] = mask;
            cie[8] = 1;
            choice = Some(cie)
        }
    }
    Ok(if transport { choice } else { None })
}
// Windows may answer the profile queries before allowing the first AVDTP
// channel. Never replay configuration or retry the media channel in place.
fn open_signaling(
    mut open: impl FnMut() -> Result<usize>,
    mut wait: impl FnMut(u64) -> bool,
) -> Result<usize> {
    let mut result = open();
    for ms in [200, 400, 800] {
        let busy = result.as_ref().is_err_and(|e| {
            e.downcast_ref::<std::io::Error>()
                .and_then(std::io::Error::raw_os_error)
                == Some(71)
        });
        if !busy || !wait(ms) {
            break;
        }
        result = open();
    }
    result
}

#[test]
fn retry_initial_channel_only_when_busy() {
    let busy = || anyhow::Error::from(std::io::Error::from_raw_os_error(71));
    let mut replies = [Err(busy()), Err(busy()), Ok(895)].into_iter();
    let mut waited = 0;
    let mtu = open_signaling(
        || replies.next().unwrap(),
        |ms| {
            waited += ms;
            true
        },
    );
    assert_eq!(mtu.unwrap(), 895);
    assert_eq!(waited, 600);
    let mut attempts = 0;
    assert!(
        open_signaling(
            || {
                attempts += 1;
                Err(busy())
            },
            |_| true
        )
        .is_err()
    );
    assert_eq!(attempts, 4);
    assert!(open_signaling(|| Err(busy()), |_| false).is_err());
    assert!(
        open_signaling(
            || Err(std::io::Error::from_raw_os_error(121).into()),
            |_| panic!("offline")
        )
        .is_err()
    );
}
pub struct Signal<'a> {
    radio: &'a Radio,
    attempt: crate::Attempt,
    label: u8,
    remote: u8,
    config: Vec<u8>,
    mtu: usize,
}
impl<'a> Signal<'a> {
    pub fn connect(radio: &'a Radio, hz: u32, attempt: crate::Attempt) -> Result<(Self, usize)> {
        for (msg, ms) in [
            (
                &[63, 1, 1, 1, 10, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 18, 101][..],
                80,
            ),
            (PROFILE, 160),
            (
                &[
                    63, 8, 10, 1, 4, 0, 19, 0, 0, 0, 2, 1, 0, 1, 3, 2, 0, 129, 1, 4, 6, 0, 24, 1,
                    24, 1, 24, 1, 154, 8,
                ],
                300,
            ),
        ] {
            ensure!(attempt.active(), "connection cancelled");
            if let Err(e) = radio.call(1, msg, 44)
                && matches!(e.raw_os_error(), Some(121 | 1167))
                && ms == 80
            {
                return Err(e.into());
            }
            sleep(Duration::from_millis(ms))
        }
        let mtu = open_signaling(
            || {
                ensure!(attempt.active(), "connection cancelled");
                radio.open(0)
            },
            |ms| {
                for _ in 0..ms / 100 {
                    if !attempt.active() {
                        return false;
                    }
                    sleep(Duration::from_millis(100));
                }
                attempt.active() && crate::audio::ready().is_ok()
            },
        )?;
        let mut s = Self {
            radio,
            attempt,
            label: 0,
            remote: 0,
            config: vec![],
            mtu,
        };
        ensure!(attempt.active(), "connection cancelled");
        let _ = radio.call(1, PROFILE, 44);
        sleep(Duration::from_millis(200));
        let list = s.cmd(1, &[])?;
        ensure!(list.len() % 2 == 0);
        for ep in list.as_chunks::<2>().0 {
            let id = ep[0] & 252;
            if ep[1] & 248 != 8 || ep[0] & 2 != 0 || id == 0 || id == 252 {
                continue;
            }
            let Some(caps) = (match s.request(12, &[id])? {
                Some(x) => Some(x),
                None => s.request(2, &[id])?,
            }) else {
                continue;
            };
            if let Some(cie) = choose(&caps, if hz == 96000 { 16 } else { 4 })? {
                s.cmd(3, &[vec![id, 4], services(&cie)].concat())?;
                s.remote = id;
                s.config = cie;
                s.cmd(6, &[id])?;
                ensure!(attempt.active(), "connection cancelled");
                let media = radio.open(1)?;
                s.cmd(7, &[id])?;
                return Ok((s, media));
            }
        }
        bail!("No free L2HC v2 sink")
    }
    fn send(&self, header: u8, id: u8, body: &[u8]) -> Result<()> {
        ensure!(2 + body.len() <= self.mtu);
        self.radio.call(3, &[&[0, header, id], body].concat(), 0)?;
        Ok(())
    }
    fn read(&self) -> Result<Option<Vec<u8>>> {
        match self.radio.call(4, &[0], 2048) {
            Err(e) if matches!(e.raw_os_error(), Some(121 | 258 | 1460)) => {
                sleep(Duration::from_millis(5));
                Ok(None)
            }
            v => {
                let p = v?;
                ensure!(!p.is_empty(), "signal disconnected");
                Ok(Some(p))
            }
        }
    }
    pub fn receive(&self) -> Result<Option<(u8, u8, Vec<u8>)>> {
        let Some(p) = self.read()? else {
            return Ok(None);
        };
        ensure!(p.len() >= 2);
        let h = p[0];
        let (id, data) = match h & 12 {
            0 => (p[1] & 63, p[2..].to_vec()),
            4 if p.len() >= 3 && p[1] >= 2 => {
                let mut data = p[3..].to_vec();
                for i in 1..p[1] {
                    let part = self.read()?.ok_or(anyhow::anyhow!("fragment timeout"))?;
                    ensure!(part[0] == (h & 243) | if i + 1 == p[1] { 12 } else { 8 });
                    data.extend(&part[1..]);
                    ensure!(data.len() <= 65535)
                }
                (p[2] & 63, data)
            }
            _ => bail!("bad signal"),
        };
        if h & 3 != 0 {
            return Ok(Some((h, id, data)));
        }
        let active = !self.config.is_empty();
        let (kind, body) = match id {
            1 => (2, vec![if active { 6 } else { 4 }, 0]),
            0 | 14..=255 => (1, vec![]),
            _ if data.first() != Some(&4) => (3, vec![18]),
            2 | 12 => (2, services(CIE)),
            4 if active => (2, services(&self.config)),
            8..=10 if active => (2, vec![]),
            13 if active && data.len() == 3 => (2, vec![]),
            _ => (3, vec![49]),
        };
        self.send(h | kind, id, &body)?;
        ensure!(!(kind == 2 && (8..=10).contains(&id)), "peer stopped");
        Ok(None)
    }
    fn request(&mut self, id: u8, data: &[u8]) -> Result<Option<Vec<u8>>> {
        // SUSPEND and CLOSE still need to run on a cancelled stream.
        let closing = matches!(id, 8 | 9);
        ensure!(closing || self.attempt.active(), "connection cancelled");
        self.label = self.label.wrapping_add(16);
        self.send(self.label, id, data)?;
        let start = Instant::now();
        while start.elapsed() < Duration::from_secs(5) {
            ensure!(closing || self.attempt.active(), "connection cancelled");
            if let Some((h, s, v)) = self.receive()?
                && h & 240 == self.label
            {
                ensure!(s == id);
                return Ok((h & 3 == 2).then_some(v));
            }
        }
        bail!("AVDTP timeout {id}")
    }
    fn cmd(&mut self, id: u8, data: &[u8]) -> Result<Vec<u8>> {
        self.request(id, data)?
            .ok_or_else(|| anyhow::anyhow!("AVDTP rejected {id}"))
    }
    pub fn finish(&mut self) -> Result<()> {
        self.cmd(9, &[self.remote])?;
        self.cmd(8, &[self.remote])?;
        self.config.clear();
        Ok(())
    }
}
impl Drop for Signal<'_> {
    fn drop(&mut self) {
        if !self.config.is_empty() {
            let _ = self.send(self.label.wrapping_add(16), 10, &[self.remote]);
        }
        for i in [1, 0] {
            let _ = self.radio.call(5, &[i], 0);
        }
    }
}
#[test]
fn capabilities() {
    let v = services(CIE);
    assert_eq!(choose(&v, 16).unwrap().unwrap()[7], 16);
    assert!(choose(&v[..15], 16).is_err());
    assert!(choose(&v[2..], 16).unwrap().is_none())
}
