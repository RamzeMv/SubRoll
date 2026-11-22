"""Stop only this workspace's Python bot, verifying its command and cwd."""
import os
import signal
import sys
from pathlib import Path

workspace = Path(__file__).resolve().parent.parent
for entry in Path("/proc").iterdir():
    if not entry.name.isdigit():
        continue
    handle = None
    try:
        pid = int(entry.name)
        handle = os.pidfd_open(pid)
        args = (entry / "cmdline").read_bytes().split(b"\0")
        is_bot = args[:4] in ([b".venv/bin/python", b"-u", b"-m", b"circlebot"],
                              [b".venv/bin/python", b"-m", b"circlebot", b""])
        is_old_tunnel = ("--include-tunnel" in sys.argv and args[0] == b"ssh"
                         and b"UserKnownHostsFile=.tools/known_hosts" in args
                         and b"80:127.0.0.1:8080" in args and b"nokey@localhost.run" in args)
        if not (is_bot or is_old_tunnel):
            continue
        if (entry / "cwd").resolve() != workspace:
            continue
        signal.pidfd_send_signal(handle, signal.SIGTERM)
        print(f"Stopped verified workspace {'bot' if is_bot else 'tunnel'} process {pid}")
    except (OSError, PermissionError):
        continue
    finally:
        if handle is not None:
            os.close(handle)
