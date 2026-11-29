"""Tell systemd that the monitor is ready and alive, with the standard library only."""

import os
import socket


def notify(message):
    """Send one sd_notify message. Return False when not under systemd or on a send error."""
    path = os.environ.get("NOTIFY_SOCKET")
    if not path:
        return False
    # A leading "@" is an abstract socket: the kernel name starts with a NUL byte.
    address = "\0" + path[1:] if path.startswith("@") else path
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
            sock.settimeout(1.0)
            sock.connect(address)
            sock.sendall(message.encode())
    except OSError:
        return False
    return True
