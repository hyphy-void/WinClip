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
    ensure!(path.is_file(), "缺少用户态蓝牙组件 usb/bridge.exe");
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

// In resident mode every command has exactly one u16 response. A down
// headset is recoverable and must not tear down the Windows HCI device.
const MEDIA_LOST: u16 = u16::MAX;
const END_MEDIA: u16 = 0;

#[derive(Clone, Copy, PartialEq, Debug)]
enum Phase {
    Idle,
    Starting,
    Playing(usize),
    Stopping,
    Failed,
}
impl Phase {
    fn reply(&mut self, word: u16) -> Result<()> {
        let before = *self;
        *self = match (before, word) {
            (Self::Starting | Self::Playing(_) | Self::Stopping, MEDIA_LOST) if SHARED_USB => {
                *self = Self::Idle;
                anyhow::bail!("FreeClip 2 媒体连接已断开，蓝牙共享仍在运行")
            }
            (Self::Starting, 14..) => Self::Playing(word.into()),
            (Self::Playing(_), 0..=100) => before,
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

    pub fn send(&mut self, packet: &[u8]) -> Result<usize> {
        let Phase::Playing(mtu) = self.phase else {
            anyhow::bail!("USB link is not streaming")
        };
        write_packet(&mut self.output, packet, mtu).inspect_err(|_| self.phase = Phase::Failed)?;
        Ok(self.receive(Duration::from_secs(10))?.into())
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
            // On a warm start consume the pending MTU even after cancellation,
            // so the following STOP cannot be mistaken for an RTP packet.
            if STOP.load(SeqCst) || (!attempt.active() && !connection().resident) {
                return Ok(());
            }
            ensure!(
                start.elapsed() < Duration::from_secs(120),
                "USB handshake timed out"
            );
            match link.replies.recv_timeout(Duration::from_millis(100)) {
                Ok(word) => {
                    link.phase.reply(word)?;
                    break usize::from(word);
                }
                Err(RecvTimeoutError::Timeout) => continue,
                Err(_) => anyhow::bail!("WinUSB handshake failed"),
            }
        };
        connection().resident = SHARED_USB;
        let result = stream(mtu, link);
        // Capture and its temporary route have already been dropped here.
        if SHARED_USB && matches!(link.phase, Phase::Playing(_)) {
            link.phase = Phase::Stopping;
            link.output.write_all(&END_MEDIA.to_le_bytes())?;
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
        ensure!(
            !home().join("restore.json").try_exists()?,
            "蓝牙尚未恢复，请运行 WinClip.exe --restore"
        );
        ensure!(status.success(), "WinUSB session failed: {status}");
        Ok(())
    }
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

// Do not take over on launch or retry a failed adapter switch automatically.
pub fn watch(limit: u64, cycles: u32, idle: u64, alternate: bool) -> Result<()> {
    if limit != 0 {
        return exercise(limit, cycles, idle, alternate);
    }
    let mut engine: Option<Engine> = None;
    while !STOP.load(SeqCst) {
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
            let result = play(&mut engine, attempt, 0);
            let mut state = connection();
            state.busy = state.calls == Calls::Switching;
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
                // A Resume click racing an idle crash must never start a
                // fresh adapter takeover without its own confirmation.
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
            if !connection().resident && home().join("restore.json").exists() {
                tray::warning("Windows 蓝牙尚未恢复。请运行 WinClip.exe --restore。");
            }
        }
        tray::refresh();
    }
    release(&mut engine)
}

#[test]
#[cfg(feature = "shared-usb")]
fn suspended_link_requires_ack_before_another_start() {
    let mut phase = Phase::Starting;
    phase.reply(895).unwrap();
    phase.reply(0).unwrap();
    assert_eq!(phase, Phase::Playing(895));
    phase = Phase::Stopping;
    phase.reply(0).unwrap();
    assert_eq!(phase, Phase::Idle);
    for mut phase in [Phase::Starting, Phase::Playing(895), Phase::Stopping] {
        assert!(phase.reply(MEDIA_LOST).is_err());
        assert_eq!(phase, Phase::Idle);
    }
    for (mut phase, invalid) in [
        (Phase::Starting, 0),
        (Phase::Playing(895), 101),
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
    for (i, record) in bytes.chunks_exact(615).enumerate() {
        assert_eq!(record[..6], [101, 2, 128, 96, 0, i as u8]);
        assert_eq!(record[14], u8::from(i == 0));
    }
    assert!(write_packet(&mut bytes, &[0; 896], 895).is_err());
    assert!(write_packet(&mut bytes, &[0; 13], 895).is_err());
    assert_eq!(bytes.len(), 1230);
}
