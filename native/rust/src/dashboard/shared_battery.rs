//! The tray timer drives polling. The worker never scans for peers, touches
//! Qt or holds the connection lock while Windows resolves the HFP property.
use crate::{radio, tray};
use std::{
    sync::mpsc::{Receiver, SyncSender, TryRecvError, sync_channel},
    thread,
    time::{Duration, Instant},
};

type Request = (u64, SyncSender<Option<u8>>);

fn worker() -> Option<SyncSender<Request>> {
    let (tx, rx) = sync_channel::<Request>(1);
    thread::Builder::new()
        .name("headset-battery".into())
        .spawn(move || {
            while let Ok((address, reply)) = rx.recv() {
                if reply.send(radio::battery(address)).is_ok() {
                    tray::refresh();
                }
            }
        })
        .ok()?;
    Some(tx)
}

#[derive(Default)]
pub(super) struct SharedBattery {
    requests: Option<SyncSender<Request>>,
    peer: Option<(u64, u64)>,
    pending: Option<Receiver<Option<u8>>>,
    next: Option<Instant>,
    level: Option<u8>,
}

impl SharedBattery {
    pub(super) fn clear(&mut self) {
        // Dropping the one-shot receiver discards even a late result for
        // the same address after a reconnect. Keep the idle worker asleep.
        self.pending = None;
        self.peer = None;
        self.next = None;
        self.level = None;
    }

    pub(super) fn poll(&mut self, now: Instant, peer: Option<(u64, u64)>) -> Option<u8> {
        if self.peer != peer {
            self.clear();
            self.peer = peer;
        }
        let (address, _) = peer?;
        if let Some(response) = &self.pending {
            match response.try_recv() {
                Ok(level) => self.level = level,
                Err(TryRecvError::Empty) => {
                    // Don't keep a stale percentage on screen if Windows stalls.
                    return self
                        .level
                        .filter(|_| self.next.is_some_and(|due| now < due));
                }
                Err(TryRecvError::Disconnected) => {
                    self.requests = None;
                    self.level = None;
                }
            }
            self.pending = None;
        }
        if self.next.is_none_or(|due| now >= due) {
            self.next = Some(now + Duration::from_secs(5));
            if self.requests.is_none() {
                self.requests = worker();
            }
            let (reply, response) = sync_channel(1);
            if let Some(tx) = &self.requests
                && tx.try_send((address, reply)).is_ok()
            {
                self.pending = Some(response);
            } else {
                self.level = None;
            }
        }
        self.level
    }
}

#[test]
fn battery_poll_is_lazy_nonblocking_and_scoped_to_one_connection() {
    let mut battery = SharedBattery::default();
    let now = Instant::now();
    assert_eq!(battery.poll(now, None), None);
    assert!(battery.requests.is_none());
    let (tx, rx) = sync_channel(1);
    battery.requests = Some(tx);
    let peer = Some((7, 1));
    assert_eq!(battery.poll(now, peer), None);
    let (address, first) = rx.try_recv().unwrap();
    assert_eq!(address, 7);
    assert_eq!(battery.poll(now, peer), None);
    assert!(rx.try_recv().is_err());
    first.send(Some(0)).unwrap();
    assert_eq!(battery.poll(now + Duration::from_secs(4), peer), Some(0));
    assert!(rx.try_recv().is_err());
    let later = now + Duration::from_secs(5);
    assert_eq!(battery.poll(later, peer), Some(0));
    let (_, stale) = rx.try_recv().unwrap();
    let reconnected = Some((7, 2));
    assert_eq!(battery.poll(later, reconnected), None);
    assert!(stale.send(Some(90)).is_err());
    let (_, fresh) = rx.try_recv().unwrap();
    fresh.send(Some(65)).unwrap();
    assert_eq!(battery.poll(later, reconnected), Some(65));
    let due = later + Duration::from_secs(5);
    assert_eq!(battery.poll(due, reconnected), Some(65));
    let (_, slow) = rx.try_recv().unwrap();
    let overdue = due + Duration::from_secs(5);
    assert_eq!(battery.poll(overdue, reconnected), None);
    assert!(rx.try_recv().is_err());
    slow.send(None).unwrap();
    assert_eq!(battery.poll(overdue, reconnected), None);
    let (_, retry) = rx.try_recv().unwrap();
    retry.send(Some(60)).unwrap();
    assert_eq!(battery.poll(overdue, reconnected), Some(60));
    assert_eq!(battery.poll(overdue, Some((8, 2))), None);
    let (address, hidden) = rx.try_recv().unwrap();
    assert_eq!(address, 8);
    battery.clear();
    assert!(hidden.send(Some(80)).is_err());
    assert!(rx.try_recv().is_err());
}

// Read the existing Windows property without opening a media or call session.
#[cfg(feature = "shared-usb")]
#[test]
#[ignore = "requires Qt and one paired FreeClip with a Windows battery reading"]
fn live_battery_panels() {
    use super::*;
    let headset = radio::freeclip().unwrap();
    init();
    let d = Dashboard::new();
    unsafe {
        qt_hidden(d.main.0);
        qt_hidden(d.quick.0);
    }
    connection().headset = Some(headset);
    connection().observe(Some(true));
    d.show(false);
    assert!(d.shared_power.borrow().requests.is_none());
    STREAMING.store(true, SeqCst);
    d.page(true);
    d.refresh();
    assert!(d.shared_power.borrow().requests.is_none());
    d.page(false);
    for quick in [false, true] {
        let start = Instant::now();
        d.show(quick);
        while d.shared_power.borrow().pending.is_some() {
            assert!(start.elapsed() < Duration::from_secs(3));
            sleep(Duration::from_millis(5));
            d.refresh();
        }
        let level = d.shared_power.borrow().level.expect("Windows HFP battery");
        println!(
            "quick={quick} level={level}% visible after {:?}",
            start.elapsed()
        );
        let parts = if quick { d.quick_power } else { d.battery };
        for part in parts {
            assert_eq!(part.get("visible"), 1);
        }
        unsafe { qt_show(if quick { d.quick.0 } else { d.main.0 }, 0) };
        d.refresh();
        assert!(d.shared_power.borrow().peer.is_none());
    }
    STREAMING.store(false, SeqCst);
    *connection() = Connection::new();
    unsafe {
        qt_delete(d.menu.window.0);
        qt_delete(d.quick.0);
        qt_delete(d.main.0);
    }
    shutdown();
}
