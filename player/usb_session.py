"""Client of the installed WinClip-UsbSession-v1 task, never elevated."""

import os
import subprocess
import sys
from contextlib import ExitStack, contextmanager
from pathlib import Path

import win32api
import win32event
import win32security
import winerror

HELPER = Path(sys.executable).with_name("winclip-usb.exe")
PREFIX = "Global\\WinClip.USB."


class SessionBusy(RuntimeError):
    """The previous helper may still be restoring an abandoned lease."""


def installed():
    return getattr(sys, "frozen", False) and HELPER.is_file()


def use_installed_task():
    """The shared preview can reuse an existing user-mode installation."""
    global HELPER
    if not installed():
        HELPER = Path(os.environ["ProgramW6432"]) / "WinClipUSB/usb/winclip-usb.exe"
    if not installed():
        raise RuntimeError("Install WinClip USB before using shared mode")


def invoke(command):
    subprocess.run(
        [HELPER, command],
        check=True,
        creationflags=subprocess.CREATE_NO_WINDOW,
        stdin=subprocess.DEVNULL,
        stdout=sys.stderr,
        stderr=sys.stderr,
    )


def permissions():
    # A different administrator may have approved installation. Only this
    # process owner, SYSTEM and elevated administrators can signal the events.
    token = win32security.OpenProcessToken(win32api.GetCurrentProcess(), 8)
    try:
        user = win32security.GetTokenInformation(token, win32security.TokenUser)[0]
        sid = win32security.ConvertSidToStringSid(user)
    finally:
        token.Close()
    sa = win32security.SECURITY_ATTRIBUTES()
    sa.bInheritHandle = False
    sa.SECURITY_DESCRIPTOR = (
        win32security.ConvertStringSecurityDescriptorToSecurityDescriptor(
            f"D:P(A;;GA;;;SY)(A;;GA;;;BA)(A;;GA;;;{sid})", 1
        )
    )
    return sa


@contextmanager
def session(*, restore_only=False):
    # A held mutex requests assignment. An unowned one requests only recovery.
    # Keep all handles alive through the acknowledgment, including after errors.
    with ExitStack() as stack:

        def keep(handle):
            exists = win32api.GetLastError() == winerror.ERROR_ALREADY_EXISTS
            stack.callback(handle.Close)
            if exists:
                raise SessionBusy("USB session already active")
            return handle

        sa = permissions()
        lease = keep(win32event.CreateMutex(sa, not restore_only, PREFIX + "Lease"))
        ready, done, failed = (
            keep(win32event.CreateEvent(sa, True, False, PREFIX + suffix))
            for suffix in ("Ready", "Done", "Failed")
        )

        def wait(event, operation):
            status = win32event.WaitForMultipleObjects([event, failed], False, 60000)
            if status != win32event.WAIT_OBJECT_0:
                raise RuntimeError(f"USB task {operation} failed (wait {status})")

        invoke("run")
        if restore_only:
            wait(done, "restore")
            yield
            return

        try:
            wait(ready, "assign")
            yield
        finally:
            win32event.ReleaseMutex(lease)
            wait(done, "restore")
