#![windows_subsystem = "windows"]
mod audio;
mod codec;
mod dashboard;
mod mdct;
mod radio;
mod signal;
mod tray;
mod update;
mod usb;

const USER_MODE: bool = cfg!(feature = "user-mode");
const SHARED_USB: bool = cfg!(feature = "shared-usb");
use anyhow::{Result, ensure};
use std::{
    io::Write,
    path::PathBuf,
    sync::{
        Mutex,
        atomic::{AtomicBool, AtomicUsize, Ordering::SeqCst},
        mpsc::sync_channel,
    },
    thread::{self, sleep},
    time::{Duration, Instant},
};
static STOP: AtomicBool = AtomicBool::new(false);
static CONNECTION: Mutex<Connection> = Mutex::new(Connection::new());
static MODE: AtomicUsize = AtomicUsize::new(0);
static HEARING_PROTECTION: AtomicBool = AtomicBool::new(true);
static VOLUME_WAIT: AtomicBool = AtomicBool::new(false);
static STATUS: Mutex<String> = Mutex::new(String::new());
static HISTORY: Mutex<Vec<dashboard::Sample>> = Mutex::new(Vec::new());
static STREAMING: AtomicBool = AtomicBool::new(false);
fn home() -> PathBuf {
    PathBuf::from(std::env::var_os("LOCALAPPDATA").unwrap()).join("L2HC")
}
fn write_log(s: &str) {
    let path = home().join("rust.log");
    let _ = std::fs::create_dir_all(home());
    if path.metadata().is_ok_and(|m| m.len() > 1048576) {
        let _ = std::fs::rename(&path, path.with_extension("old"));
    }
    if let Ok(mut f) = std::fs::OpenOptions::new()
        .create(true)
        .append(true)
        .open(path)
    {
        let _ = writeln!(f, "{:?} {s}", std::time::SystemTime::now());
    }
}
fn log(s: &str) {
    write_log(s);
    *STATUS.lock().unwrap() = s.into();
}
fn wait_until(t: Instant) {
    sleep(t.saturating_duration_since(Instant::now()))
}
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Idle {
    Waiting,
    Failed,
}
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Calls {
    Off,
    Switching,
    Windows,
    Disabled,
    Unavailable,
}
struct Connection {
    headset: Option<radio::FreeClip>,
    calls: Calls,
    resident: bool,
    restore_requested: bool,
    requested: bool,
    // Only an explicit user action may initiate a link to an offline peer.
    dialing: bool,
    generation: u64,
    busy: bool,
    online: Option<bool>,
    idle: Idle,
    disconnect: Option<u64>,
}
impl Connection {
    fn model(&self) -> &'static str {
        // The legacy driver installer only supports the second generation.
        if USER_MODE {
            self.headset.map_or("FreeClip", |peer| peer.model)
        } else {
            "FreeClip 2"
        }
    }

    const fn new() -> Self {
        Self {
            headset: None,
            calls: Calls::Off,
            resident: false,
            restore_requested: false,
            requested: false,
            dialing: false,
            generation: 0,
            busy: false,
            online: None,
            idle: Idle::Waiting,
            disconnect: None,
        }
    }
    fn request(&mut self, enabled: bool) {
        if enabled
            && (self.disconnect.is_some()
                || self.calls == Calls::Switching
                || self.restore_requested)
        {
            return;
        }
        if enabled {
            self.calls = Calls::Off;
        }
        if !enabled {
            self.generation += 1;
        }
        self.requested = enabled;
        self.dialing = enabled && self.online != Some(true);
        self.idle = Idle::Waiting;
    }
    fn hand_off(&mut self) {
        if SHARED_USB && !self.restore_requested && (self.resident || self.requested && self.busy) {
            self.request(false);
            self.calls = Calls::Switching;
            self.busy = true;
        }
    }
    fn request_restore(&mut self) {
        if SHARED_USB && !self.busy && !self.requested {
            self.online = Some(true);
            self.calls = Calls::Off;
            self.restore_requested = true;
            self.busy = true;
        }
    }
    fn observe(&mut self, online: Option<bool>) {
        // A transient query failure is not a Bluetooth disconnection.
        if online.is_none() || online == self.online {
            return;
        }
        self.online = online;
        if online == Some(false) {
            if self.dialing {
                return;
            }
            self.request(false);
            self.disconnect = None;
            self.idle = Idle::Waiting;
        } else {
            self.dialing = false;
            if !self.requested {
                self.request(true);
            }
        }
    }
    fn attempt(&self) -> Option<Attempt> {
        self.requested.then(|| Attempt {
            generation: self.generation,
            mode: MODE.load(SeqCst),
        })
    }
}
fn connection() -> std::sync::MutexGuard<'static, Connection> {
    CONNECTION.lock().unwrap()
}
fn paused() -> bool {
    !connection().requested
}
#[derive(Clone, Copy, PartialEq, Eq)]
struct Attempt {
    generation: u64,
    mode: usize,
}
impl Attempt {
    fn compatible(self, next: Self) -> bool {
        self.generation == next.generation
            && (self.mode == next.mode || USER_MODE && (self.mode == 48) == (next.mode == 48))
    }
    fn active(self) -> bool {
        !STOP.load(SeqCst) && connection().attempt().is_some_and(|a| self.compatible(a))
    }
}
#[test]
fn only_reuse_a_live_usb_stream_at_the_same_sample_rate() {
    let a = Attempt {
        generation: 1,
        mode: 0,
    };
    assert_eq!(a.compatible(Attempt { mode: 640, ..a }), USER_MODE);
    assert!(!a.compatible(Attempt { mode: 48, ..a }));
    assert!(!a.compatible(Attempt { generation: 2, ..a }));
}

type SendRtp<'a> = dyn FnMut(Vec<u8>, Option<u8>) -> Result<usize> + Send + 'a;

// Register only the shared-mode real-time audio pump. The same worker also
// does PnP and recovery outside this scope, at its normal priority.
struct AudioTask(windows_sys::Win32::Foundation::HANDLE);
impl AudioTask {
    fn enter() -> Option<Self> {
        use windows_sys::{Win32::System::Threading::AvSetMmThreadCharacteristicsW, core::w};
        let mut index = 0;
        let handle = unsafe { AvSetMmThreadCharacteristicsW(w!("Audio"), &mut index) };
        if handle.is_null() {
            write_log(&format!(
                "Audio scheduling unavailable: {}",
                std::io::Error::last_os_error()
            ));
            return None;
        }
        Some(Self(handle))
    }
}
impl Drop for AudioTask {
    fn drop(&mut self) {
        unsafe { windows_sys::Win32::System::Threading::AvRevertMmThreadCharacteristics(self.0) };
    }
}

fn session(attempt: Attempt, limit: u64) -> Result<()> {
    session_on(attempt, limit, None)
}
fn session_on(attempt: Attempt, limit: u64, engine: Option<&mut usb::Engine>) -> Result<()> {
    let mode = attempt.mode;
    let started = Instant::now();
    let hz = if mode == 48 { 48000 } else { 96000 };
    let mut enc = codec::Encoder::new(hz)?;
    // A suspended AVDTP stream keeps the same SSRC. Continue its RTP
    // sequence and sample clock across resume, without sending idle audio.
    let (mut seq, mut ts) = engine.as_deref().map_or((0, 0u32), |e| e.rtp);
    write_log(&format!("MDCT={}", enc.name()));
    let mut stream = |mtu: usize, signal: Option<&signal::Signal>, send: &mut SendRtp| {
        log(&format!("START accepted · MTU {mtu}"));
        if !attempt.active() {
            return Ok(());
        }
        let mut cap = audio::Capture::new(true)?;
        write_log(&format!(
            "Audio route ready in {} ms",
            started.elapsed().as_millis()
        ));
        HISTORY.lock().unwrap().clear();
        let (mut previous, mut down, mut up) = (0, 0, 0);
        let queued = AtomicUsize::new(0);
        let backlog = AtomicUsize::new(0);
        let voice = AtomicBool::new(false);
        let feedback = AtomicUsize::new(0);
        let skipped = AtomicUsize::new(0);
        let done = AtomicBool::new(false);
        let mut current = mode;
        let mut bitrate = codec::Bitrate::new(current);
        // Only --test-stream retains timings. Measure the encoder separately
        // from WASAPI, packetization, the pipe writer and controller credits.
        let mut encode_us = Vec::with_capacity(limit as usize);
        let mut writer_peak = 0;
        let mut low_frames = 0;
        let (mut frames, mut high, mut nonzero, mut peak, mut late) = (0u64, 0, 0, 0, 0);
        let result = thread::scope(|scope| -> Result<()> {
            let (tx, rx) = sync_channel::<(Vec<u8>, Option<u8>)>(100);
            let reader = signal.map(|signal| {
                scope.spawn(|| -> Result<()> {
                    while !done.load(SeqCst) {
                        signal.receive()?;
                    }
                    Ok(())
                })
            });
            let q = &queued;
            let acl = &backlog;
            let call = &voice;
            let remote = &feedback;
            let skip_count = &skipped;
            let writer = scope.spawn(move || -> Result<()> {
                for (packet, volume) in rx {
                    let ack = send(packet, volume)?;
                    if SHARED_USB {
                        if ack >> 16 != 0 {
                            remote.store(ack >> 16, SeqCst);
                        }
                        call.store(ack & usb::VOICE != 0, SeqCst);
                        if ack & usb::SKIPPED_FRAME != 0 {
                            skip_count.fetch_add(1, SeqCst);
                        }
                    }
                    acl.store(ack & usb::BACKLOG, SeqCst);
                    q.fetch_sub(1, SeqCst);
                }
                Ok(())
            });
            let mut deadline = Instant::now() + Duration::from_millis(20);
            let pump = (|| -> Result<()> {
                let _audio_task = if SHARED_USB { AudioTask::enter() } else { None };
                while attempt.active() && (limit == 0 || frames < limit) {
                    if reader.as_ref().is_some_and(|r| r.is_finished()) || writer.is_finished() {
                        break;
                    }
                    wait_until(deadline);
                    let delayed = deadline.elapsed() > Duration::from_millis(40);
                    if delayed {
                        late += 1;
                        deadline = Instant::now()
                    }
                    let drops_before = cap.drops;
                    let mut volume = cap.sync_volume(feedback.swap(0, SeqCst))?;
                    let pcm = cap.read(hz == 48000)?;
                    // USB owns the entire adapter. Reuse the link on a
                    // bitrate-only change and keep timestamps continuous.
                    let selected = MODE.load(SeqCst);
                    if USER_MODE && selected != current && (selected == 48) == (current == 48) {
                        current = selected;
                        bitrate = codec::Bitrate::new(current);
                    }
                    bitrate.prioritize_voice(voice.load(SeqCst));
                    let rate = bitrate.rate();
                    let timer = (limit != 0).then(Instant::now);
                    let data = enc.encode(pcm, rate)?;
                    if let Some(start) = timer {
                        encode_us
                            .push(u32::try_from(start.elapsed().as_micros()).unwrap_or(u32::MAX));
                    }
                    for (i, p) in codec::packets(data, mtu, &mut seq, ts)?
                        .into_iter()
                        .enumerate()
                    {
                        if i == 1 {
                            wait_until(deadline + Duration::from_millis(4))
                        }
                        let waiting = queued.fetch_add(1, SeqCst) + 1;
                        writer_peak = writer_peak.max(waiting);
                        ensure!(waiting <= 100, "send queue full");
                        tx.try_send((p, volume.take()))
                            .map_err(|_| anyhow::anyhow!("sender stopped"))?;
                    }
                    let pending = queued.load(SeqCst).max(backlog.load(SeqCst));
                    peak = peak.max(pending);
                    frames += 1;
                    high += i32::from(rate == 960);
                    low_frames += u64::from(rate == 320);
                    nonzero += i32::from(pcm.iter().any(|x| *x != 0));
                    bitrate.observe(pending, delayed || drops_before != cap.drops);
                    ts = ts.wrapping_add(hz / 100);
                    let changed = previous != rate;
                    if previous > rate {
                        down += 1;
                    }
                    if previous != 0 && previous < rate && down > 0 {
                        up += 1;
                    }
                    previous = rate;
                    if frames % 25 == 0 || changed {
                        let skipped = skipped.load(SeqCst);
                        let mut h = HISTORY.lock().unwrap();
                        if h.len() == 600 {
                            h.remove(0);
                        }
                        h.push(dashboard::Sample {
                            stamp: Instant::now(),
                            frames,
                            rate,
                            high,
                            low_frames,
                            down,
                            up,
                            pending,
                            peak,
                            late,
                            drops: cap.drops,
                            skipped,
                        });
                        drop(h);
                        STREAMING.store(true, SeqCst);
                        if changed && limit == 0 {
                            tray::refresh();
                        }
                        let s = format!(
                            "{} kHz   ·   {rate} kbps   ·   {:.1}% @960\n{frames} 帧    待发 {pending}    峰值 {peak}    迟到 {late}    丢帧 {}    发送跳帧 {skipped}",
                            hz / 1000,
                            high as f64 * 100. / frames as f64,
                            cap.drops
                        );
                        if frames % 500 == 0 || (changed && frames > 1) {
                            log(&s)
                        } else {
                            *STATUS.lock().unwrap() = s
                        }
                    }
                    deadline += Duration::from_millis(10);
                }
                Ok(())
            })();
            done.store(true, SeqCst);
            STREAMING.store(false, SeqCst);
            drop(tx);
            let sent = writer.join().unwrap();
            if let Some(reader) = reader {
                reader.join().unwrap()?;
            }
            sent?;
            pump
        });
        if !encode_us.is_empty() {
            encode_us.sort_unstable();
            let n = encode_us.len();
            write_log(&format!(
                "Encoder us n={n} mean={} p50={} p99={} max={} over_10ms={} writer_peak={writer_peak} pid={}",
                encode_us.iter().copied().map(u64::from).sum::<u64>() / n as u64,
                encode_us[(n - 1) / 2],
                encode_us[(99 * n).div_ceil(100) - 1],
                encode_us[n - 1],
                encode_us.iter().filter(|&&t| t > 10_000).count(),
                std::process::id(),
            ));
        }
        log(&format!(
            "frames={frames} high={high} nonzero={nonzero} peak={peak} late={late} drops={}",
            cap.drops
        ));
        drop(cap);
        result
    };
    if let Some(engine) = engine {
        let result = engine.play(hz, attempt, |mtu, link| {
            stream(mtu, None, &mut |packet, volume| link.send(&packet, volume))
        });
        engine.rtp = (seq, ts);
        return result;
    }
    ensure!(!USER_MODE, "missing USB bridge");
    let r = radio::Radio::new()?;
    if limit == 0 {
        tray::refresh();
    }
    radio::advertised(|| {
        let (mut signal, mtu) = signal::Signal::connect(&r, hz, attempt)?;
        stream(mtu, Some(&signal), &mut |mut packet, _| {
            packet.insert(0, 1); // KMDF media slot
            r.call(3, &packet, 0)?;
            Ok(0)
        })?;
        signal.finish()
    })
}
fn watch(limit: u64) -> Result<()> {
    watch_cycles(limit, 1, 0, false)
}
fn watch_cycles(limit: u64, cycles: u32, idle: u64, alternate: bool) -> Result<()> {
    let _com = audio::Com::new()?;
    let _lock = tray::mutex(r"Local\L2HC.Native.Session")?
        .ok_or_else(|| anyhow::anyhow!("session busy"))?;
    if USER_MODE {
        return usb::watch(limit, cycles, idle, alternate);
    }
    let mut repair = audio::repair::AutoRepair::default();
    supervise(
        limit,
        || {
            if limit == 0 {
                // Outgoing L2CAP requests can establish a Windows Bluetooth
                // link. Allow that only on a manual click, not an auto-retry.
                let address =
                    radio::installed_peer().ok_or_else(|| anyhow::anyhow!("找不到目标耳机"))?;
                let online = radio::connected(address);
                {
                    let mut state = connection();
                    state.observe(online);
                    ensure!(online == Some(true) || state.dialing, "等待耳机连接");
                }
                repair.probe()
            } else {
                radio::device()?;
                audio::ready()
            }
        },
        session,
        sleep,
        log,
    )
}
// Fast checks while Windows publishes the endpoint. Avoid repeated Bluetooth
// handshakes at that cadence when the headset stays in its case.
fn retry_ticks(probing: bool, failures: u32) -> u32 {
    let step = if probing {
        failures.saturating_sub(10)
    } else {
        failures
    };
    (2 << step.min(4)).min(30)
}
fn wait_retry(ticks: u32, mut delay: impl FnMut(Duration), mut wake: impl FnMut() -> bool) {
    for _ in 0..ticks {
        delay(Duration::from_millis(100));
        if wake() {
            break;
        }
    }
}
#[test]
fn wake_on_reconnect_during_backoff() {
    let mut elapsed = Duration::ZERO;
    let mut checks = 0;
    wait_retry(
        30,
        |d| elapsed += d,
        || {
            checks += 1;
            checks == 4
        },
    );
    assert_eq!(elapsed, Duration::from_millis(400));
}
#[test]
fn retries_back_off_when_offline() {
    assert_eq!(
        [0, 1, 2, 3, 4, 100].map(|n| retry_ticks(false, n)),
        [2, 4, 8, 16, 30, 30]
    );
    assert_eq!(
        [0, 3, 10, 11, 100].map(|n| retry_ticks(true, n)),
        [2, 2, 2, 4, 30]
    );
}
fn supervise(
    limit: u64,
    mut probe: impl FnMut() -> Result<()>,
    mut play: impl FnMut(Attempt, u64) -> Result<()>,
    mut delay: impl FnMut(Duration),
    mut report: impl FnMut(&str),
) -> Result<()> {
    let mut last_error = String::new();
    let mut failures = 0u32;
    let mut probing = false;
    while !STOP.load(SeqCst) {
        let current = connection().attempt();
        let Some(attempt) = current else {
            last_error.clear();
            failures = 0;
            *STATUS.lock().unwrap() = "等待耳机连接".into();
            delay(Duration::from_millis(100));
            continue;
        };
        // Windows may remove the render endpoint while Bluetooth stays up.
        // Avoid repeatedly starting and aborting the headset's media stream.
        let result = probe();
        if probing != result.is_err() {
            failures = 0;
            probing = result.is_err();
        }
        let started = Instant::now();
        let result = result.and_then(|()| {
            {
                let mut state = connection();
                if STOP.load(SeqCst) || state.attempt() != Some(attempt) {
                    return Ok(());
                }
                state.busy = true;
            }
            last_error.clear();
            report("正在连接 FreeClip 2…");
            let result = play(attempt, limit);
            connection().busy = false;
            result
        });
        if limit != 0 {
            return result;
        }
        // Count short media failures separately from local audio repair.
        if !probing
            && HISTORY
                .lock()
                .unwrap()
                .last()
                .is_some_and(|s| s.stamp >= started && s.frames >= 1000)
        {
            failures = 0;
        }
        let retry = {
            let mut state = connection();
            if state.attempt() != Some(attempt) || STOP.load(SeqCst) {
                failures = 0;
                continue;
            }
            // Keep serving an online headset. An explicit offline dial is bounded.
            let retry =
                state.online == Some(true) || (probing && audio::repair::waiting()) || failures < 2;
            if !retry {
                state.request(false);
                state.idle = Idle::Failed;
            }
            state.requested
        };
        if !retry {
            if let Err(e) = result {
                report(&format!("连接已结束 · {e:#}"));
            }
            tray::refresh();
            continue;
        }
        if let Err(e) = result {
            let message = format!("正在重试 · {e:#}");
            if message != last_error {
                report(&message);
                last_error = message;
            }
        }
        // Even a clean early close must not spin opening new channels.
        wait_retry(retry_ticks(probing, failures), &mut delay, || {
            !attempt.active()
        });
        failures = if attempt.active() {
            failures.saturating_add(1)
        } else {
            0
        };
    }
    Ok(())
}
#[cfg(test)]
static SUPERVISOR_TEST: Mutex<()> = Mutex::new(());

#[test]
#[ignore = "requires tray closed and an available FreeClip 2; connects, streams, disconnects and reconnects"]
fn real_headset_round_trip() -> Result<()> {
    let _guard = SUPERVISOR_TEST.lock().unwrap();
    let address = radio::installed_peer().expect("configured headset");
    let wait = |label: &str, seconds, ready: &dyn Fn() -> bool| -> Result<()> {
        let start = Instant::now();
        while !ready() {
            ensure!(
                start.elapsed() < Duration::from_secs(seconds),
                "{label}: {}",
                dashboard::status()
            );
            sleep(Duration::from_millis(100));
        }
        println!(
            "{label} after {:?}, Windows connected={:?}, {}",
            start.elapsed(),
            radio::connected(address),
            dashboard::status()
        );
        Ok(())
    };
    *connection() = Connection::new();
    let monitor = thread::spawn(radio::monitor);
    let worker = thread::spawn(|| watch(0));
    let result = (|| -> Result<()> {
        wait("initial state", 4, &|| connection().online.is_some())?;
        for pass in 0..2 {
            if pass == 1 {
                radio::request_disconnect()?;
                wait("disconnected", 15, &|| {
                    let s = connection();
                    s.online == Some(false) && !s.busy
                })?;
                sleep(Duration::from_millis(900));
                ensure!(paused() && radio::connected(address) == Some(false));
            }
            connection().request(true);
            wait("streaming", 32, &|| {
                STREAMING.load(SeqCst)
                    && radio::connected(address) == Some(true)
                    && HISTORY
                        .lock()
                        .unwrap()
                        .last()
                        .is_some_and(|s| s.frames >= 125)
            })?;
            println!("pass {}: {:?}", pass + 1, audio::output_name());
        }
        Ok(())
    })();
    STOP.store(true, SeqCst);
    monitor.join().unwrap();
    let finished = worker.join().unwrap();
    STOP.store(false, SeqCst);
    finished?;
    result
}

#[test]
fn explicit_connect_can_start_while_windows_is_offline() {
    let mut state = Connection::new();
    state.observe(Some(false));
    assert!(state.attempt().is_none());
    state.request(true);
    let dial = state
        .attempt()
        .expect("explicit connect must be able to bring the link up");
    state.observe(Some(false));
    state.observe(Some(true));
    assert!(state.attempt() == Some(dial));
    state.observe(Some(false));
    assert!(state.attempt().is_none());
}

#[test]
fn automatic_start_waits_for_windows() {
    let mut state = Connection::new();
    assert!(
        state.attempt().is_none(),
        "must not initiate a Bluetooth connection at launch"
    );
    state.observe(None);
    assert!(state.attempt().is_none());
    state.observe(Some(true));
    let first = state.attempt().unwrap();
    for sample in [Some(true), None, Some(true)] {
        state.observe(sample);
        assert!(state.attempt() == Some(first));
    }
    state.observe(Some(false));
    assert!(state.attempt().is_none());
    state.observe(Some(true));
    assert!(state.attempt().unwrap() != first);
}

#[test]
fn bluetooth_disconnect_cancels_the_old_session_and_rearms_after_link_loss() {
    let mut s = Connection::new();
    s.observe(Some(true));
    let original = s.attempt().unwrap();
    s.request(false);
    s.disconnect = Some(123);
    s.request(true);
    assert!(!s.requested);
    s.observe(Some(false));
    assert_eq!(s.disconnect, None);
    assert!(!s.requested);
    s.observe(Some(true));
    assert!(s.attempt().unwrap() != original);
}

#[test]
fn online_headset_recovers_after_repeated_errors() {
    let _guard = SUPERVISOR_TEST.lock().unwrap();
    *connection() = Connection::new();
    connection().observe(Some(true));
    let mut calls = 0;
    let mut ticks = 0;
    supervise(
        0,
        || Ok(()),
        |_, _| {
            calls += 1;
            if calls == 5 {
                connection().observe(Some(false));
            }
            anyhow::bail!("temporary error")
        },
        |_| {
            ticks += 1;
            if paused() || ticks > 500 {
                STOP.store(true, SeqCst);
            }
        },
        |_| {},
    )
    .unwrap();
    STOP.store(false, SeqCst);
    assert_eq!(calls, 5);
    assert!(paused());
}
#[test]
#[cfg(not(feature = "user-mode"))]
fn failed_offline_dial_stops_after_three_attempts() {
    let _guard = SUPERVISOR_TEST.lock().unwrap();
    *connection() = Connection::new();
    connection().request(true);
    let mut calls = 0;
    let mut ticks = 0;
    supervise(
        0,
        || Ok(()),
        |_, _| {
            calls += 1;
            anyhow::bail!("handshake failed")
        },
        |_| {
            ticks += 1;
            if paused() || ticks > 40 {
                STOP.store(true, SeqCst);
            }
        },
        |_| {},
    )
    .unwrap();
    STOP.store(false, SeqCst);
    assert_eq!(connection().idle, Idle::Failed);
    assert_eq!(dashboard::status(), "L2HC 启动失败");
    assert_eq!(calls, 3);
}

#[test]
#[cfg(not(feature = "user-mode"))]
fn cancel_invalidates_in_flight_offline_dial() {
    let _guard = SUPERVISOR_TEST.lock().unwrap();
    *connection() = Connection::new();
    assert!(paused());
    connection().request(true);
    let mut calls = 0;
    supervise(
        0,
        || Ok(()),
        |attempt, _| {
            calls += 1;
            assert!(calls <= 2);
            assert!(attempt.active());
            connection().request(false);
            assert_eq!(dashboard::status(), "正在取消连接…");
            if calls == 1 {
                connection().request(true);
            }
            assert!(!attempt.active());
            anyhow::bail!("cancelled")
        },
        |_| {
            assert!(paused());
            assert_eq!(dashboard::status(), "等待耳机连接");
            STOP.store(true, SeqCst);
        },
        |s| assert!(!s.contains("重试")),
    )
    .unwrap();
    STOP.store(false, SeqCst);
    assert_eq!(calls, 2);
}

#[test]
fn reconnect_after_link_loss_and_endpoint_removal() {
    let _guard = SUPERVISOR_TEST.lock().unwrap();
    *connection() = Connection::new();
    connection().observe(Some(true));
    let mut probes = 0;
    let mut calls = 0;
    let mut elapsed = Duration::ZERO;
    let mut messages = vec![];
    supervise(
        0,
        || {
            probes += 1;
            if matches!(probes, 2 | 3) {
                anyhow::bail!("L2HC Audio unavailable")
            }
            Ok(())
        },
        |_, _| {
            calls += 1;
            if calls == 1 {
                anyhow::bail!("0x88890004")
            }
            STOP.store(true, SeqCst);
            Ok(())
        },
        |d| elapsed += d,
        |s| messages.push(s.to_owned()),
    )
    .unwrap();
    STOP.store(false, SeqCst);
    assert_eq!(calls, 2);
    assert_eq!(probes, 4);
    assert_eq!(elapsed, Duration::from_millis(600));
    assert_eq!(
        messages,
        [
            "正在连接 FreeClip 2…",
            "正在重试 · 0x88890004",
            "正在重试 · L2HC Audio unavailable",
            "正在连接 FreeClip 2…",
        ]
    );
}
fn test_frames(seconds: Option<&str>) -> Result<u64> {
    let seconds = seconds.unwrap_or("18").parse::<u64>()?;
    ensure!(
        (1..=86400).contains(&seconds),
        "test duration must be 1..86400 seconds"
    );
    Ok(seconds * 100)
}

#[test]
fn bounded_hardware_test() {
    assert_eq!(test_frames(None).unwrap(), 1800);
    assert_eq!(test_frames(Some("600")).unwrap(), 60000);
    for invalid in ["0", "86401", "-1", "invalid"] {
        assert!(test_frames(Some(invalid)).is_err());
    }
}

fn run() -> Result<()> {
    let args = std::env::args().skip(1).collect::<Vec<_>>();
    #[cfg(not(feature = "fft-mdct"))]
    if args.first().is_some_and(|arg| arg == "--probe-avx2") {
        return codec::probe_avx2();
    }
    match args.first().map(String::as_str) {
        Some("--restore") if USER_MODE => usb::maintenance("--restore"),
        Some("--check-calls") if SHARED_USB => usb::windows_calls(),
        Some("--update-portable") if !USER_MODE => update::portable(),
        Some("--self-test") => {
            let mut encoder = codec::Encoder::configured(48000, false)?;
            encoder.encode(&[0; 2880], 320)?;
            Ok(())
        }
        Some("--check") => {
            let enabled = !args.iter().any(|a| a == "--no-avx2");
            let _com = audio::Com::new()?;
            if USER_MODE {
                usb::maintenance("--check")?;
                if SHARED_USB {
                    // The dedicated endpoint exists only in a live session.
                    // A preflight must never sample an unrelated speaker.
                    return Ok(());
                }
            } else {
                radio::device()?;
            }
            let mut c = audio::Capture::new(false)?;
            let mut e = codec::Encoder::configured(96000, enabled)?;
            let mut n = 0;
            for _ in 0..100 {
                sleep(Duration::from_millis(10));
                let p = c.read(false)?;
                n += usize::from(p.iter().any(|x| *x != 0));
                e.encode(p, 960)?;
            }
            log(&format!(
                "WASAPI check OK MDCT={} nonzero={n} volume={:?}",
                e.name(),
                audio::volume()?
            ));
            Ok(())
        }
        Some("--test-resident") if SHARED_USB => {
            let (frames, cycles, idle, alternate) = usb::test_plan(&args[1..])?;
            connection().request(true);
            watch_cycles(frames, cycles, idle, alternate)
        }
        Some("--test-stream") => {
            let frames = test_frames(args.get(1).map(String::as_str))?;
            ensure!(args.len() <= 2, "expected --test-stream [seconds]");
            connection().request(true);
            watch(frames)
        }
        Some("--deploy" | "--remove" | "--update-portable") if USER_MODE => {
            anyhow::bail!("unsupported user-mode command")
        }
        Some("--deploy" | "--remove") => tray::drivers(&args),
        _ => tray::run(&args),
    }
}
fn main() {
    if let Err(e) = run() {
        log(&format!("ERROR: {e:#}"));
        std::process::exit(1)
    }
}
