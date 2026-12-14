#![windows_subsystem = "windows"]
mod audio;
mod codec;
mod dashboard;
mod mdct;
mod radio;
mod signal;
mod tray;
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
static PAUSE: AtomicBool = AtomicBool::new(false);
static MODE: AtomicUsize = AtomicUsize::new(0);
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
fn active(mode: usize) -> bool {
    !STOP.load(SeqCst) && !PAUSE.load(SeqCst) && MODE.load(SeqCst) == mode
}
fn session(mode: usize, limit: u64) -> Result<()> {
    let started = Instant::now();
    let hz = if mode == 48 { 48000 } else { 96000 };
    let mut enc = codec::Encoder::new(hz)?;
    write_log(&format!("MDCT={}", enc.name()));
    let r = radio::Radio::new()?;
    if limit == 0 {
        tray::refresh();
    }
    radio::advertised(|| {
        let (mut signal, mtu) = signal::Signal::connect(&r, hz, mode)?;
        log(&format!("START accepted · MTU {mtu}"));
        if !active(mode) {
            return signal.finish();
        }
        let mut cap = audio::Capture::new(true)?;
        write_log(&format!(
            "Audio route ready in {} ms",
            started.elapsed().as_millis()
        ));
        HISTORY.lock().unwrap().clear();
        let (mut previous, mut down, mut up) = (0, 0, 0);
        let queued = AtomicUsize::new(0);
        let done = AtomicBool::new(false);
        let mut bitrate = codec::Bitrate::new(mode);
        let (mut seq, mut ts, mut frames, mut high, mut nonzero, mut peak, mut late) =
            (0, 0u32, 0u64, 0, 0, 0, 0);
        let result = thread::scope(|scope| -> Result<()> {
            let (tx, rx) = sync_channel::<Vec<u8>>(100);
            let reader = scope.spawn(|| -> Result<()> {
                while !done.load(SeqCst) {
                    signal.receive()?;
                }
                Ok(())
            });
            let radio = &r;
            let q = &queued;
            let writer = scope.spawn(move || -> Result<()> {
                for packet in rx {
                    radio.call(3, &packet, 0)?;
                    q.fetch_sub(1, SeqCst);
                }
                Ok(())
            });
            let mut deadline = Instant::now() + Duration::from_millis(20);
            let pump = (|| -> Result<()> {
                while active(mode) && (limit == 0 || frames < limit) {
                    if reader.is_finished() || writer.is_finished() {
                        break;
                    }
                    wait_until(deadline);
                    let delayed = deadline.elapsed() > Duration::from_millis(40);
                    if delayed {
                        late += 1;
                        deadline = Instant::now()
                    }
                    let drops_before = cap.drops;
                    let pcm = cap.read(hz == 48000)?;
                    let rate = bitrate.rate();
                    let data = enc.encode(pcm, rate)?;
                    for (i, p) in codec::packets(data, mtu, &mut seq, ts)?
                        .into_iter()
                        .enumerate()
                    {
                        if i == 1 {
                            wait_until(deadline + Duration::from_millis(4))
                        }
                        ensure!(queued.fetch_add(1, SeqCst) < 100, "send queue full");
                        tx.try_send(p)
                            .map_err(|_| anyhow::anyhow!("sender stopped"))?;
                    }
                    let pending = queued.load(SeqCst);
                    peak = peak.max(pending);
                    frames += 1;
                    high += i32::from(rate == 960);
                    nonzero += i32::from(pcm.iter().any(|x| *x != 0));
                    bitrate.observe(pending, delayed || drops_before != cap.drops);
                    ts = ts.wrapping_add(hz / 100);
                    let changed = previous != rate;
                    if previous == 960 && rate == 640 {
                        down += 1;
                    }
                    if previous == 640 && rate == 960 && down > 0 {
                        up += 1;
                    }
                    previous = rate;
                    if frames % 25 == 0 || changed {
                        let mut h = HISTORY.lock().unwrap();
                        if h.len() == 600 {
                            h.remove(0);
                        }
                        h.push(dashboard::Sample {
                            stamp: Instant::now(),
                            frames,
                            rate,
                            high,
                            down,
                            up,
                            pending,
                            peak,
                            late,
                            drops: cap.drops,
                        });
                        drop(h);
                        STREAMING.store(true, SeqCst);
                        if changed && limit == 0 {
                            tray::refresh();
                        }
                        let s = format!(
                            "{} kHz   ·   {rate} kbps   ·   {:.1}% @960\n{frames} 帧    待发 {pending}    峰值 {peak}    迟到 {late}    丢帧 {}",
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
            let received = reader.join().unwrap();
            sent?;
            received?;
            pump
        });
        log(&format!(
            "frames={frames} high={high} nonzero={nonzero} peak={peak} late={late} drops={}",
            cap.drops
        ));
        drop(cap);
        result?;
        signal.finish()
    })
}
fn watch(limit: u64) -> Result<()> {
    let _com = audio::Com::new()?;
    let _lock = tray::mutex(r"Local\L2HC.Native.Session")?
        .ok_or_else(|| anyhow::anyhow!("session busy"))?;
    let mut repair = audio::repair::AutoRepair::default();
    supervise(
        limit,
        || {
            radio::device()?;
            if limit == 0 {
                repair.probe()
            } else {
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
    mut play: impl FnMut(usize, u64) -> Result<()>,
    mut delay: impl FnMut(Duration),
    mut report: impl FnMut(&str),
) -> Result<()> {
    let mut last_error = String::new();
    let mut failures = 0u32;
    let mut probing = false;
    while !STOP.load(SeqCst) {
        if PAUSE.load(SeqCst) {
            last_error.clear();
            failures = 0;
            *STATUS.lock().unwrap() = "已暂停".into();
            sleep(Duration::from_millis(100));
            continue;
        }
        let mode = MODE.load(SeqCst);
        // Windows may remove the render endpoint while Bluetooth stays up.
        // Avoid repeatedly starting and aborting the headset's media stream.
        let result = probe();
        if probing != result.is_err() {
            failures = 0;
            probing = result.is_err();
        }
        let started = Instant::now();
        let result = result.and_then(|()| {
            if !active(mode) {
                return Ok(());
            }
            last_error.clear();
            report("正在连接 FreeClip 2…");
            play(mode, limit)
        });
        if limit != 0 {
            return result;
        }
        if let Err(e) = result {
            let message = format!("正在重试 · {e:#}");
            if message != last_error {
                report(&message);
                last_error = message;
            }
            if !probing && started.elapsed() >= Duration::from_secs(10) {
                failures = 0;
            }
            let ticks = retry_ticks(probing, failures);
            failures = failures.saturating_add(1);
            // Only wake on an offline -> online edge. An already connected
            // headset refusing a media channel still needs the full backoff.
            let address = radio::last_peer();
            let offline = !probing && radio::connected(address) == Some(false);
            wait_retry(ticks, &mut delay, || {
                if !active(mode) || (offline && radio::connected(address) == Some(true)) {
                    failures = 0;
                    return true;
                }
                false
            });
        } else {
            failures = 0;
        }
    }
    Ok(())
}
#[test]
fn reconnect_after_link_loss_and_endpoint_removal() {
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
fn run() -> Result<()> {
    let args = std::env::args().skip(1).collect::<Vec<_>>();
    #[cfg(not(feature = "fft-mdct"))]
    if args.first().is_some_and(|arg| arg == "--probe-avx2") {
        return codec::probe_avx2();
    }
    match args.first().map(String::as_str) {
        Some("--check") => {
            let enabled = !args.iter().any(|a| a == "--no-avx2");
            let _com = audio::Com::new()?;
            radio::device()?;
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
        Some("--test-stream") => watch(1800),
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
