//! One shared bridge owns the adapter across playback attempts.
//! stdin EOF (including a tray crash) tells it to restore the OEM driver.
use super::*;
use std::{
    io::Read,
    os::windows::{fs::OpenOptionsExt, process::CommandExt},
    process::{ChildStdin, Command, Stdio},
    sync::mpsc::{Receiver, RecvTimeoutError},
};
use windows_sys::Win32::System::Threading::CREATE_NO_WINDOW;

fn command() -> Result<Command> {
    let path = std::env::current_exe()?
        .with_file_name("usb")
        .join("bridge.exe");
    ensure!(path.is_file(), "缺少 WinClip 蓝牙组件 usb/bridge.exe");
    std::fs::create_dir_all(home())?;
    let log = std::fs::OpenOptions::new()
        .append(true)
        .create(true)
        // Keep the bridge and the Rust footer together. While stderr is
        // inherited, allow readers and writers but defer rename/rotation.
        .share_mode(0x01 | 0x02)
        .open(home().join("rust.log"))?;
    let mut command = Command::new(path);
    if SHARED_USB {
        command.arg("--shared");
    }
    command.creation_flags(CREATE_NO_WINDOW).stderr(log);
    Ok(command)
}

pub fn maintenance(option: &str) -> Result<()> {
    let status = command()?
        .arg(option)
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .status()?;
    ensure!(status.success(), "WinUSB {option} failed: {status}");
    write_log(&format!("WinUSB {option} OK"));
    Ok(())
}

pub fn windows_calls() -> Result<()> {
    ensure!(
        SHARED_USB && !home().join("restore.json").try_exists()?,
        "请先恢复 Windows 蓝牙"
    );
    let peer = audio::calls::freeclip()?;
    audio::calls::wait(peer)?;
    write_log("Windows FreeClip render and call input endpoints active");
    Ok(())
}

// START can request a Windows reconnect before its final MTU response.
// A system disconnect must not trigger an automatic redial.
const REQUEST_WINDOWS: u16 = 0xfffd;
const WINDOWS_DOWN: u16 = 0xfffe;
const MEDIA_LOST: u16 = u16::MAX;
const END_MEDIA: u16 = 0;
const DISCONNECT: u16 = 3;
const CANCEL_START: u16 = 4;
// Only shared RTP acknowledgments carry these flags. Handshake words and
// terminal status codes use the entire word.
pub const VOICE: usize = 0x100;
pub const SKIPPED_FRAME: usize = 0x200;
pub const BACKLOG: usize = 0xff;

#[derive(Debug)]
struct WindowsDown;
impl std::fmt::Display for WindowsDown {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("Windows 蓝牙已断开")
    }
}
impl std::error::Error for WindowsDown {}

#[derive(Debug)]
struct MediaLost;
impl std::fmt::Display for MediaLost {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("FreeClip 媒体连接已断开")
    }
}
impl std::error::Error for MediaLost {}

#[derive(Clone, Copy, PartialEq, Debug)]
enum Phase {
    Idle,
    Starting,
    Cancelling,
    Playing(usize),
    Stopping,
    Failed,
}
impl Phase {
    fn reply(&mut self, word: u16) -> Result<()> {
        let before = *self;
        *self = match (before, word) {
            // CANCEL can cross either the terminal START reply or the MTU.
            // Only the latter is followed by a separate SUSPEND reply.
            (Self::Cancelling, WINDOWS_DOWN | MEDIA_LOST) if SHARED_USB => Self::Idle,
            (Self::Cancelling, mtu) if SHARED_USB && (14..REQUEST_WINDOWS).contains(&mtu) => {
                Self::Stopping
            }
            (Self::Starting | Self::Playing(_) | Self::Stopping, WINDOWS_DOWN) if SHARED_USB => {
                *self = Self::Idle;
                anyhow::bail!(WindowsDown)
            }
            (Self::Starting | Self::Playing(_) | Self::Stopping, MEDIA_LOST) if SHARED_USB => {
                *self = Self::Idle;
                anyhow::bail!(MediaLost)
            }
            (Self::Starting, mtu) if (14..REQUEST_WINDOWS).contains(&mtu) => {
                Self::Playing(mtu.into())
            }
            (Self::Playing(_), 0..=100) => before,
            (Self::Playing(_), ack)
                if SHARED_USB && usize::from(ack) & !(VOICE | SKIPPED_FRAME) <= 100 =>
            {
                before
            }
            (Self::Stopping, END_MEDIA) => Self::Idle,
            _ => Self::Failed,
        };
        ensure!(
            *self != Self::Failed,
            "Unexpected bridge reply {word} in {before:?}"
        );
        Ok(())
    }
}

pub struct Link {
    output: ChildStdin,
    replies: Receiver<u16>,
    phase: Phase,
}

fn write_packet(mut out: impl Write, packet: &[u8], mtu: usize) -> Result<()> {
    ensure!(
        (14..=mtu).contains(&packet.len()),
        "invalid RTP packet size"
    );
    out.write_all(&u16::try_from(packet.len())?.to_le_bytes())?;
    out.write_all(packet)?;
    Ok(())
}

impl Link {
    fn receive(&mut self, timeout: Duration) -> Result<u16> {
        let word = self
            .replies
            .recv_timeout(timeout)
            .inspect_err(|_| self.phase = Phase::Failed)?;
        self.phase.reply(word)?;
        Ok(word)
    }

    pub fn send(&mut self, packet: &[u8], volume: Option<u8>) -> Result<usize> {
        let Phase::Playing(mtu) = self.phase else {
            anyhow::bail!("USB link is not streaming")
        };
        if let Some(value) = volume {
            ensure!(SHARED_USB && value <= 127);
            // The user may have enabled protection while RTP was queued.
            let value = if HEARING_PROTECTION.load(SeqCst) {
                value.min(audio::absolute::LIMITED)
            } else {
                value
            };
            self.output
                .write_all(&(0x8000 | u16::from(value)).to_le_bytes())?;
        }
        write_packet(&mut self.output, packet, mtu).inspect_err(|_| self.phase = Phase::Failed)?;
        let timeout = Duration::from_secs(10);
        let word = self
            .replies
            .recv_timeout(timeout)
            .inspect_err(|_| self.phase = Phase::Failed)?;
        // Volume events prefix a single normal ACK, never an MTU or STOP.
        if SHARED_USB
            && matches!(word, 0x8000..=0x807f | 0x8100..=0x817f | 0x8200..=0x827f | 0x8300)
        {
            return Ok((usize::from(word) << 16) | usize::from(self.receive(timeout)?));
        }
        self.phase.reply(word)?;
        Ok(word.into())
    }
}

// Owned by the worker, never the UI. A resident child holds the lease
// across multiple independent Capture instances and L2HC encoder runs.
pub struct Engine {
    pub rtp: (u16, u32),
    child: std::process::Child,
    reader: thread::JoinHandle<()>,
    link: Link,
}

impl Engine {
    fn start(mode: usize) -> Result<Self> {
        let headset = radio::freeclip()?;
        connection().headset = Some(headset);
        let mut cmd = command()?;
        if SHARED_USB {
            cmd.arg("--resident");
        } else {
            cmd.args(["--rate", if mode == 48 { "48000" } else { "96000" }]);
        }
        let mut child = cmd.stdin(Stdio::piped()).stdout(Stdio::piped()).spawn()?;
        let mut input = child.stdout.take().unwrap();
        let (tx, replies) = sync_channel(1);
        let reader = thread::spawn(move || {
            let mut word = [0; 2];
            while input.read_exact(&mut word).is_ok() {
                if tx.send(u16::from_le_bytes(word)).is_err() {
                    break;
                }
            }
        });
        let link = Link {
            output: child.stdin.take().unwrap(),
            replies,
            phase: Phase::Idle,
        };
        write_log(&format!(
            "USB engine started pid={} resident={SHARED_USB}",
            child.id()
        ));
        Ok(Self {
            rtp: (0, 0),
            child,
            reader,
            link,
        })
    }

    pub fn play(
        &mut self,
        hz: u32,
        attempt: Attempt,
        stream: impl FnOnce(usize, &mut Link) -> Result<()>,
    ) -> Result<()> {
        let link = &mut self.link;
        ensure!(link.phase == Phase::Idle, "USB engine not idle");
        link.phase = Phase::Starting;
        if SHARED_USB {
            let command: u16 = if hz == 48000 { 2 } else { 1 };
            link.output.write_all(&command.to_le_bytes())?;
        }
        let start = Instant::now();
        let mtu = loop {
            if STOP.load(SeqCst) {
                return Ok(());
            }
            if link.phase == Phase::Starting && !attempt.active() {
                let mut state = connection();
                if !state.resident {
                    return Ok(());
                }
                if !state.requested {
                    // Ignore a late Windows connection until a stable offline
                    // sample re-arms follow. Never disconnect a call on cancel.
                    state.online = Some(true);
                    drop(state);
                    link.phase = Phase::Cancelling;
                    link.output.write_all(&CANCEL_START.to_le_bytes())?;
                }
            }
            ensure!(
                start.elapsed() < Duration::from_secs(120),
                "USB handshake timed out"
            );
            match link.replies.recv_timeout(Duration::from_millis(100)) {
                Ok(REQUEST_WINDOWS) if SHARED_USB => {
                    // Re-establish the OEM link after takeover or on a click.
                    // A warm auto-start or codec retry must never undo a
                    // Windows disconnect that raced the START command.
                    let dial = {
                        let state = connection();
                        !state.resident || state.dialing
                    };
                    if dial && let Err(e) = audio::calls::connect_shared(|| attempt.active()) {
                        write_log(&format!("Windows headset connect: {e:#}"));
                    }
                }
                Ok(word) => {
                    if SHARED_USB && word == MEDIA_LOST {
                        // The bridge still sees a Windows ACL. A media
                        // failure must not re-arm automatic Bluetooth dialing.
                        let mut state = connection();
                        state.online = Some(true);
                        state.dialing = false;
                    }
                    link.phase.reply(word)?;
                    if link.phase == Phase::Stopping {
                        link.receive(Duration::from_secs(30))?;
                        return Ok(());
                    }
                    if link.phase == Phase::Idle {
                        return Ok(());
                    }
                    break usize::from(word);
                }
                Err(RecvTimeoutError::Timeout) => continue,
                Err(_) => anyhow::bail!("WinUSB handshake failed"),
            }
        };
        if SHARED_USB {
            let mut state = connection();
            state.resident = true;
            state.online = Some(true);
            state.dialing = false;
        }
        let cancelled = !attempt.active();
        let result = if cancelled { Ok(()) } else { stream(mtu, link) };
        // Capture has already been dropped here.
        if SHARED_USB && matches!(link.phase, Phase::Playing(_)) {
            link.phase = Phase::Stopping;
            let command = {
                let state = connection();
                if !cancelled && !state.requested && state.calls == Calls::Off && !STOP.load(SeqCst)
                {
                    DISCONNECT
                } else {
                    END_MEDIA
                }
            };
            link.output.write_all(&command.to_le_bytes())?;
            link.receive(Duration::from_secs(30))?;
            write_log(&format!("USB engine idle pid={}", self.child.id()));
        }
        result
    }

    fn close(mut self) -> Result<()> {
        // EOF also covers a desktop crash. Never kill a child during PnP.
        drop(self.link);
        write_log("Waiting for Windows Bluetooth restoration");
        let status = self.child.wait()?;
        self.reader.join().unwrap();
        let record = home().join("restore.json");
        // The task still releases WinUSB if the bridge dies. Its missing
        // final verification must not leave the next launch blocked.
        finish_restore(&record, || {
            ensure!(SHARED_USB, "蓝牙尚未恢复，请运行 WinClip.exe --restore");
            maintenance("--restore")
        })?;
        ensure!(status.success(), "WinUSB session failed: {status}");
        Ok(())
    }
}

fn finish_restore(record: &std::path::Path, restore: impl FnOnce() -> Result<()>) -> Result<()> {
    if record.try_exists()? {
        restore()?;
        ensure!(!record.try_exists()?, "原厂蓝牙驱动尚未确认");
    }
    Ok(())
}

#[test]
fn only_recover_an_unfinished_session() -> Result<()> {
    let dir = std::env::temp_dir().join(format!("WinClip-restore-{}", std::process::id()));
    std::fs::create_dir(&dir)?;
    let record = dir.join("restore.json");
    finish_restore(&record, || panic!("clean exit must not start a helper"))?;
    std::fs::write(&record, b"pending")?;
    assert!(finish_restore(&record, || Ok(())).is_err());
    assert!(finish_restore(&record, || anyhow::bail!("offline")).is_err());
    finish_restore(&record, || Ok(std::fs::remove_file(&record)?))?;
    std::fs::remove_dir(dir)?;
    Ok(())
}

fn release(engine: &mut Option<Engine>) -> Result<()> {
    let result = engine.take().map_or(Ok(()), Engine::close);
    connection().resident = false;
    result
}

fn play(engine: &mut Option<Engine>, attempt: Attempt, limit: u64) -> Result<()> {
    if engine.is_none() {
        *engine = Some(Engine::start(attempt.mode)?);
    }
    let result = session_on(attempt, limit, engine.as_mut());
    let reusable = SHARED_USB
        && engine
            .as_ref()
            .is_some_and(|e| e.link.phase == Phase::Idle && !e.reader.is_finished());
    if reusable {
        connection().resident = true;
    } else {
        let cleanup = release(engine);
        if let Err(ref err) = cleanup {
            write_log(&format!("USB release: {err:#}"));
        }
        result?;
        cleanup?;
        return Ok(());
    }
    result
}

fn handoff(engine: &mut Option<Engine>) {
    let result = release(engine).and_then(|_| windows_calls());
    let calls = match result {
        Ok(()) => Calls::Windows,
        Err(e) => {
            write_log(&format!("Windows call handoff: {e:#}"));
            if e.is::<audio::calls::DisabledMicrophone>() {
                Calls::Disabled
            } else {
                Calls::Unavailable
            }
        }
    };
    let mut state = connection();
    state.calls = calls;
    state.busy = false;
}

pub fn test_plan(args: &[String]) -> Result<(u64, u32, u64, bool)> {
    ensure!(
        args.len() <= 4 && args.get(3).is_none_or(|a| a == "--alternate"),
        "expected --test-resident [seconds [cycles [idle_seconds [--alternate]]]]"
    );
    let frames = test_frames(args.first().map(String::as_str))?;
    let cycles = args.get(1).map_or(Ok(3), |s| s.parse::<u32>())?;
    let idle = args.get(2).map_or(Ok(5), |s| s.parse::<u64>())?;
    ensure!(
        (2..=100).contains(&cycles) && (1..=600).contains(&idle),
        "invalid cycle count or idle duration"
    );
    Ok((frames, cycles, idle, args.len() == 4))
}

fn exercise(limit: u64, cycles: u32, idle: u64, alternate: bool) -> Result<()> {
    let mut engine = None;
    let result = (|| -> Result<()> {
        for cycle in 0..cycles {
            if alternate {
                MODE.store(if cycle % 2 == 1 { 48 } else { 0 }, SeqCst);
            }
            let attempt = {
                let mut state = connection();
                state.request(true);
                state.busy = true;
                state.attempt().unwrap()
            };
            play(&mut engine, attempt, limit)?;
            {
                let mut state = connection();
                state.request(false);
                state.busy = false;
            }
            if cycles > 1 {
                ensure!(
                    engine.is_some() && connection().resident,
                    "engine lost during cycle"
                );
                sleep(Duration::from_secs(idle));
                ensure!(
                    !engine.as_ref().unwrap().reader.is_finished(),
                    "engine exited while idle"
                );
            }
        }
        Ok(())
    })();
    let cleanup = release(&mut engine);
    result.and(cleanup)
}

// The paired device is visible through both the OEM and shared controllers.
fn can_follow(state: &Connection) -> bool {
    SHARED_USB
        && !state.busy
        && !state.requested
        && !state.restore_requested
        && state.calls == Calls::Off
}

#[derive(Default)]
struct BluetoothFollow {
    last: Option<(u64, bool)>,
}
impl BluetoothFollow {
    fn sample(&mut self, state: &mut Connection, sample: Option<(u64, bool)>) -> bool {
        let previous = self.last;
        self.last = sample;
        // Require two matching observations. Missing devices and failed
        // queries cannot re-arm a cancelled or failed connection.
        if sample != previous || !can_follow(state) {
            return false;
        }
        let Some((_, online)) = sample else {
            return false;
        };
        if state.online == Some(online) {
            return false;
        }
        state.online = Some(online);
        if online {
            state.request(true);
        } else {
            state.idle = Idle::Waiting;
        }
        true
    }

    fn interval(&self, state: &Connection) -> Duration {
        // Confirm a new connection promptly, but keep the full offline
        // debounce before re-arming a cancelled or failed connection.
        if matches!(self.last, Some((_, true))) && state.online != Some(true) && can_follow(state) {
            Duration::from_millis(200)
        } else {
            Duration::from_secs(1)
        }
    }

    fn poll(&mut self) {
        let (enabled, resident) = {
            let state = connection();
            (can_follow(&state), state.resident)
        };
        if !enabled || (!resident && home().join("restore.json").try_exists().unwrap_or(true)) {
            self.last = None;
            return;
        }
        // Never hold the UI mutex across Bluetooth or Core Audio calls.
        // The resident bridge owns one peer until the adapter is released.
        let headset = if resident {
            connection().headset
        } else {
            let detected = radio::freeclip().ok();
            connection().headset = detected;
            detected
        };
        let sample = headset.and_then(|headset| {
            let peer = headset.address;
            let online = radio::connected(peer)?;
            if online
                && connection().online != Some(true)
                && audio::calls::mic_in_use(peer).unwrap_or(true)
            {
                return None;
            }
            Some((peer, online))
        });
        if !STOP.load(SeqCst) && self.sample(&mut connection(), sample) {
            tray::refresh();
        }
    }
}

// Retry only the media negotiation on an existing Windows link.
fn recover_media(state: &Connection, attempt: Attempt, error: &anyhow::Error) -> bool {
    SHARED_USB
        && state.resident
        && error.is::<MediaLost>()
        && state
            .attempt()
            .is_some_and(|current| attempt.compatible(current))
}

pub fn watch(limit: u64, cycles: u32, idle: u64, alternate: bool) -> Result<()> {
    if limit != 0 {
        return exercise(limit, cycles, idle, alternate);
    }
    let mut engine: Option<Engine> = None;
    if !SHARED_USB {
        let detected = radio::freeclip().ok();
        connection().headset = detected;
    }
    let mut follow = BluetoothFollow::default();
    let mut next_poll = Instant::now();
    while !STOP.load(SeqCst) {
        if SHARED_USB && Instant::now() >= next_poll {
            follow.poll();
            next_poll = Instant::now() + follow.interval(&connection());
        }
        let (restore, switching, attempt) = {
            let mut state = connection();
            let attempt = state.attempt();
            state.busy =
                state.restore_requested || state.calls == Calls::Switching || attempt.is_some();
            (
                state.restore_requested,
                state.calls == Calls::Switching,
                attempt,
            )
        };
        if STOP.load(SeqCst) {
            break;
        }
        if restore {
            let result = if engine.is_some() {
                release(&mut engine)
            } else {
                maintenance("--restore")
            };
            {
                let mut state = connection();
                state.restore_requested = false;
                state.busy = false;
                state.idle = if result.is_ok() {
                    Idle::Waiting
                } else {
                    Idle::Failed
                };
            }
            if let Err(error) = result {
                write_log(&format!("Bluetooth recovery: {error:#}"));
                tray::warning("无法恢复蓝牙。请检查是否已有播放器在运行，并查看日志。");
            }
            tray::refresh();
            continue;
        }
        if switching {
            handoff(&mut engine);
            tray::refresh();
            continue;
        }
        let result = if let Some(attempt) = attempt {
            follow.last = None;
            let mut result = play(&mut engine, attempt, 0);
            let lost = |err: &anyhow::Error| recover_media(&connection(), attempt, err);
            if result.as_ref().is_err_and(lost) && attempt.active() {
                write_log("FreeClip media lost, retrying on the shared radio");
                tray::refresh();
                result = play(&mut engine, attempt, 0);
            }
            let mut state = connection();
            state.busy = state.calls == Calls::Switching;
            if result.as_ref().is_err_and(|e| e.is::<WindowsDown>()) {
                state.request(false);
                state.online = Some(false);
                drop(state);
                write_log("Windows Bluetooth disconnected, waiting for the next connection");
                tray::refresh();
                continue;
            }
            if state.attempt().is_some_and(|a| attempt.compatible(a)) || result.is_err() {
                let failed = state.requested && result.is_err();
                state.request(false);
                if failed {
                    state.idle = Idle::Failed;
                }
            }
            result
        } else if engine.as_ref().is_some_and(|e| e.reader.is_finished()) {
            {
                let mut state = connection();
                // A Resume click racing an idle crash must not start a
                // fresh adapter takeover.
                state.request(false);
                state.resident = false;
                state.busy = true;
            }
            let result = release(&mut engine);
            let mut state = connection();
            state.busy = false;
            state.idle = Idle::Failed;
            result.and(Err(anyhow::anyhow!("蓝牙共享引擎意外退出")))
        } else {
            sleep(Duration::from_millis(100));
            continue;
        };
        if let Err(e) = result {
            write_log(&format!("WinUSB: {e:#}"));
            if !STOP.load(SeqCst) && !connection().resident && home().join("restore.json").exists()
            {
                tray::warning("Windows 蓝牙尚未恢复。请运行 WinClip.exe --restore。");
            }
        }
        tray::refresh();
    }
    release(&mut engine)
}

#[cfg(feature = "shared-usb")]
#[test]
#[ignore = "reads paired Windows FreeClip status only, without starting a worker"]
fn check_windows_follow() -> Result<()> {
    let _com = audio::Com::new()?;
    let peer = radio::freeclip()?.address;
    let connected = radio::connected(peer);
    let mic = audio::calls::mic_in_use(peer)?;
    println!("Windows connected={connected:?}, microphone active={mic}");
    let mut follow = BluetoothFollow::default();
    follow.poll();
    sleep(Duration::from_secs(1));
    follow.poll();
    assert_eq!(connection().requested, connected == Some(true) && !mic);
    Ok(())
}

#[cfg(feature = "shared-usb")]
#[test]
fn fast_confirmation_only_for_a_new_online_sample() {
    let mut state = Connection::new();
    let mut follow = BluetoothFollow::default();
    let up = Some((7, true));
    let down = Some((7, false));
    let idle = Duration::from_secs(1);
    assert_eq!(follow.interval(&state), idle);
    assert!(!follow.sample(&mut state, up));
    assert_eq!(follow.interval(&state), Duration::from_millis(200));
    assert!(!follow.sample(&mut state, None));
    assert_eq!(follow.interval(&state), idle);
    assert!(!follow.sample(&mut state, up));
    assert!(follow.sample(&mut state, up));
    state.request(false);
    assert_eq!(follow.interval(&state), idle);
    assert!(!follow.sample(&mut state, down));
    assert_eq!(follow.interval(&state), idle);
    assert!(!follow.sample(&mut state, up));
    assert!(!state.requested);
}

#[cfg(feature = "shared-usb")]
#[test]
fn follow_windows_once_per_stable_connection() {
    let mut state = Connection::new();
    let mut follow = BluetoothFollow::default();
    let up = Some((7, true));
    let down = Some((7, false));
    for sample in [up, None, Some((8, true)), up] {
        assert!(!follow.sample(&mut state, sample));
        assert!(!state.requested);
    }
    assert!(follow.sample(&mut state, up));
    assert!(state.requested && !state.dialing);
    state.request(false);
    state.idle = Idle::Failed;
    for sample in [None, up, up, down, up, up, down] {
        assert!(!follow.sample(&mut state, sample));
        assert!(!state.requested);
    }
    assert!(follow.sample(&mut state, down));
    assert_eq!(state.idle, Idle::Waiting);
    assert!(!follow.sample(&mut state, up));
    assert!(follow.sample(&mut state, up));
    assert!(state.requested);
}

#[cfg(feature = "shared-usb")]
#[test]
fn follow_never_interrupts_manual_controls_or_calls() {
    let mut state = Connection::new();
    assert!(can_follow(&state));
    state.request(true);
    assert!(!can_follow(&state));
    state.request(false);
    state.resident = true;
    assert!(can_follow(&state));
    state.request_restore();
    assert!(!can_follow(&state));
    state.resident = false;
    state.restore_requested = false;
    state.busy = false;
    let mut follow = BluetoothFollow::default();
    for _ in 0..3 {
        assert!(!follow.sample(&mut state, Some((7, true))));
    }
    for calls in [
        Calls::Windows,
        Calls::Disabled,
        Calls::Unavailable,
        Calls::Switching,
    ] {
        state.calls = calls;
        assert!(!can_follow(&state));
    }
}

#[test]
#[cfg(feature = "shared-usb")]
fn windows_disconnect_waits_for_a_new_link_on_the_same_radio() {
    for mut phase in [Phase::Starting, Phase::Playing(895), Phase::Stopping] {
        let mut state = Connection::new();
        state.resident = true;
        state.request(true);
        let error = phase.reply(WINDOWS_DOWN).unwrap_err();
        assert!(error.is::<WindowsDown>());
        assert_eq!(phase, Phase::Idle);
        assert!(!recover_media(&state, state.attempt().unwrap(), &error));
        state.request(false);
        state.online = Some(false);
        let mut follow = BluetoothFollow::default();
        for sample in [Some((7, false)), None, Some((7, true))] {
            assert!(!follow.sample(&mut state, sample));
            assert!(!state.requested);
        }
        assert!(follow.sample(&mut state, Some((7, true))));
        assert!(state.resident && state.requested && !state.dialing);
    }
}

#[test]
#[cfg(feature = "shared-usb")]
fn cancelled_start_consumes_exactly_one_terminal_reply() {
    for word in [WINDOWS_DOWN, MEDIA_LOST] {
        let mut phase = Phase::Cancelling;
        phase.reply(word).unwrap();
        assert_eq!(phase, Phase::Idle);
    }
    let mut phase = Phase::Cancelling;
    phase.reply(895).unwrap();
    assert_eq!(phase, Phase::Stopping);
    phase.reply(END_MEDIA).unwrap();
    assert_eq!(phase, Phase::Idle);
    assert!(Phase::Cancelling.reply(END_MEDIA).is_err());
}

#[test]
#[cfg(feature = "shared-usb")]
fn suspended_link_requires_ack_before_another_start() {
    let mut phase = Phase::Starting;
    phase.reply(895).unwrap();
    phase.reply(0).unwrap();
    for flags in [VOICE, SKIPPED_FRAME, VOICE | SKIPPED_FRAME] {
        phase.reply((flags | 40) as u16).unwrap();
    }
    assert_eq!(phase, Phase::Playing(895));
    phase = Phase::Stopping;
    phase.reply(0).unwrap();
    assert_eq!(phase, Phase::Idle);
    for mut phase in [Phase::Starting, Phase::Playing(895), Phase::Stopping] {
        let error = phase.reply(MEDIA_LOST).unwrap_err();
        let mut state = Connection::new();
        state.request(true);
        let attempt = state.attempt().unwrap();
        assert!(!recover_media(&state, attempt, &error));
        state.resident = true;
        assert!(recover_media(&state, attempt, &error));
        assert!(!recover_media(
            &state,
            attempt,
            &anyhow::anyhow!("other failure")
        ));
        state.hand_off();
        assert!(!recover_media(&state, attempt, &error));
        assert_eq!(phase, Phase::Idle);
    }
    for (mut phase, invalid) in [
        (Phase::Starting, 0),
        (Phase::Playing(895), 101),
        (Phase::Playing(895), VOICE as u16 | 101),
        (Phase::Playing(895), 0x400),
        (Phase::Stopping, 1),
        (Phase::Idle, 0),
    ] {
        assert!(phase.reply(invalid).is_err());
        assert_eq!(phase, Phase::Failed);
    }
}

#[test]
fn resident_test_bounds() {
    assert_eq!(test_plan(&[]).unwrap(), (1800, 3, 5, false));
    let plan = |s: &str| test_plan(&s.split_whitespace().map(str::to_string).collect::<Vec<_>>());
    assert_eq!(plan("12 4 3 --alternate").unwrap(), (1200, 4, 3, true));
    for bad in ["0", "1 1", "1 101", "1 2 0", "1 2 601", "1 2 3 --typo"] {
        assert!(plan(bad).is_err());
    }
}

#[test]
#[cfg(feature = "shared-usb")]
fn recovery_and_streaming_are_mutually_exclusive() {
    let mut state = Connection::new();
    state.request(true);
    state.request_restore();
    assert!(!state.restore_requested);
    state.request(false);
    state.request_restore();
    state.request(true);
    assert!(state.busy && state.restore_requested && state.attempt().is_none());
}

#[test]
#[cfg(feature = "shared-usb")]
fn handoff_waits_for_worker_and_prevents_early_reconnect() {
    let mut state = Connection::new();
    state.hand_off();
    assert_eq!(state.calls, Calls::Off);
    state.request(true);
    state.busy = true;
    let previous = state.attempt().unwrap();
    state.hand_off();
    state.request(true);
    assert!(state.attempt().is_none());
    assert_eq!(state.calls, Calls::Switching);
    state.calls = Calls::Windows;
    state.busy = false;
    state.request(true);
    assert_eq!(state.calls, Calls::Off);
    assert!(!previous.compatible(state.attempt().unwrap()));
}

#[test]
fn bridge_receives_framed_rtp_without_driver_slot() {
    let frames = codec::packets(&[42; 1200], 895, &mut 0, 960).unwrap();
    let mut bytes = vec![];
    for packet in frames {
        write_packet(&mut bytes, &packet, 895).unwrap();
    }
    assert_eq!(bytes.len(), 2 * 615);
    for (i, record) in bytes.as_chunks::<615>().0.iter().enumerate() {
        assert_eq!(record[..6], [101, 2, 128, 96, 0, i as u8]);
        assert_eq!(record[14], u8::from(i == 0));
    }
    assert!(write_packet(&mut bytes, &[0; 896], 895).is_err());
    assert!(write_packet(&mut bytes, &[0; 13], 895).is_err());
    assert_eq!(bytes.len(), 1230);
}
