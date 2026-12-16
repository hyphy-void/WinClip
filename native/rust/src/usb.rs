//! One bridge owns the USB function for the entire playback attempt.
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

pub struct Link {
    output: ChildStdin,
    replies: Receiver<u16>,
    mtu: usize,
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
    pub fn send(&mut self, packet: &[u8]) -> Result<usize> {
        write_packet(&mut self.output, packet, self.mtu)?;
        let pending = self.replies.recv_timeout(Duration::from_secs(3))?;
        ensure!(pending <= 100, "ACL backlog: {pending}");
        Ok(pending.into())
    }
}

pub fn with_link(
    hz: u32,
    attempt: Attempt,
    stream: impl FnOnce(usize, &mut Link) -> Result<()>,
) -> Result<()> {
    let mut child = command()?
        .args(["--rate", &hz.to_string()])
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()?;
    let mut input = child.stdout.take().unwrap();
    let (tx, replies) = sync_channel(1);
    // The first word is the negotiated MTU. Each subsequent word acknowledges
    // one complete SDU and carries the controller's outstanding ACL count.
    let reader = thread::spawn(move || {
        let mut word = [0; 2];
        while input.read_exact(&mut word).is_ok() {
            if tx.send(u16::from_le_bytes(word)).is_err() {
                break;
            }
        }
    });
    let mut link = Link {
        output: child.stdin.take().unwrap(),
        replies,
        mtu: 0,
    };
    let result = loop {
        if !attempt.active() {
            break Ok(());
        }
        match link.replies.recv_timeout(Duration::from_millis(100)) {
            Ok(mtu) if mtu >= 14 => {
                link.mtu = mtu.into();
                break stream(link.mtu, &mut link);
            }
            Ok(_) => break Err(anyhow::anyhow!("invalid WinUSB MTU")),
            Err(RecvTimeoutError::Timeout) => continue,
            Err(_) => break Err(anyhow::anyhow!("WinUSB handshake failed")),
        }
    };
    // Never terminate the process during a UAC prompt or a PnP transition.
    drop(link);
    write_log("Waiting for Windows Bluetooth restoration");
    let status = child.wait()?;
    reader.join().unwrap();
    ensure!(
        !home().join("restore.json").try_exists()?,
        "蓝牙尚未恢复，请运行 WinClip.exe --restore"
    );
    result?;
    ensure!(status.success(), "WinUSB session failed: {status}");
    Ok(())
}

// Unlike the Windows Bluetooth monitor, never initiate a USB takeover on
// launch, on an unsolicited connection or as a retry after a denied prompt.
pub fn watch(limit: u64) -> Result<()> {
    while !STOP.load(SeqCst) {
        if connection().restore_requested {
            let result = maintenance("--restore");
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
        let current = {
            let mut state = connection();
            if state.restore_requested {
                continue;
            }
            let attempt = state.attempt();
            state.busy = attempt.is_some();
            attempt
        };
        let Some(attempt) = current else {
            sleep(Duration::from_millis(100));
            continue;
        };
        let result = session(attempt, limit);
        // Holding the connection lock while waiting for PnP would freeze Qt.
        let switching = connection().calls == Calls::Switching;
        if switching && !STOP.load(SeqCst) {
            let calls = windows_calls();
            connection().calls = match calls {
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
        }
        {
            let mut state = connection();
            state.busy = false;
            // Only a change in audio format should restart the session.
            if state.attempt().is_some_and(|a| attempt.compatible(a)) || result.is_err() {
                let failed = state.requested && result.is_err();
                state.request(false);
                if failed {
                    state.idle = Idle::Failed;
                }
            }
        }
        if limit != 0 {
            return result;
        }
        if let Err(e) = result {
            write_log(&format!("WinUSB: {e:#}"));
            if home().join("restore.json").exists() {
                tray::warning("Windows 蓝牙尚未恢复。请运行 WinClip.exe --restore。");
            }
        }
        tray::refresh();
    }
    Ok(())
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
