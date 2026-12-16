"""HID++ transports: stdlib hidraw on Linux, hidapi on macOS/Windows.

``Transport`` is the seam the rest of the package talks to; the daemon only
ever holds a ``Device``. Both concrete transports read with a timeout and
return ``None`` when the device stays silent for the whole window, which is
what makes "a successful changeHost never replies" detectable.

OS errors (device unplugged, permission denied on /dev/hidraw*) propagate as
``OSError``; only protocol-level failures raise ``HidppError``. Opening a
hidraw node needs write permission: install the udev rule mxswitch ships
(linux/42-logitech-hidpp.rules in that repo) or run the daemon as root.
"""
from __future__ import annotations

import ctypes
import logging
import os
import select
import sys
from typing import Protocol

from periflow.hidpp.framing import FRAME_LENGTHS, HidppError, LONG_REPORT_ID

logger = logging.getLogger(__name__)


def open_shared_on_darwin(lib) -> None:
    """Make hidapi open devices shared, not seized, on macOS.

    hidapi's macOS backend opens every device with kIOHIDOptionsTypeSeizeDevice
    by default (hid_init sets open_exclusive = 1). Seizing the mouse's HID
    interface takes its input away from macOS: in the field the MX Master
    went dead on the Mac the moment the daemon reopened its handle. The
    Python binding does not expose the switch, but the C symbols are
    exported, so call them directly. hid_init first: it resets the flag to 1
    the first time it runs.
    """
    lib.hid_init()
    lib.hid_darwin_set_open_exclusive(0)


def _ensure_shared_open(hid_module) -> None:
    if sys.platform != "darwin":
        return
    if getattr(hid_module, "__file__", None) is None:
        return  # an in-memory test double; there is no C library to configure
    try:
        open_shared_on_darwin(ctypes.CDLL(hid_module.__file__))
    except (OSError, AttributeError, TypeError) as exc:
        # Refuse rather than seize: a seized mouse is dead on this host.
        raise HidppError(
            f"cannot make hidapi open the mouse in shared mode ({exc}); "
            "refusing to open it exclusively, which would freeze it on macOS"
        ) from exc

# One read must be able to return the largest report the device can send.
_MAX_REPORT_LENGTH = FRAME_LENGTHS[LONG_REPORT_ID]


class Transport(Protocol):
    """One HID++ connection (a hidraw fd or a hidapi handle)."""

    def write_report(self, report: bytes) -> None: ...

    def read_report(self, timeout: float) -> bytes | None:
        """Return one input report, or None if nothing arrived in time."""
        ...

    def close(self) -> None: ...


class HidrawTransport:
    """Linux /dev/hidraw* transport using only the standard library.

    The fd stays blocking; the read timeout comes from ``select``. The kernel
    routes writes by the report id in byte 0, which is exactly how HID++
    frames are laid out (the same approach Solaar uses).
    """

    def __init__(self, path: str) -> None:
        self.path = path
        # O_CLOEXEC so a forked CLI process does not inherit the fd.
        self._fd: int | None = os.open(path, os.O_RDWR | os.O_CLOEXEC)

    def write_report(self, report: bytes) -> None:
        if self._fd is None:
            raise HidppError(f"{self.path}: transport is closed")
        os.write(self._fd, bytes(report))

    def read_report(self, timeout: float) -> bytes | None:
        if self._fd is None:
            return None
        readable, _, _ = select.select([self._fd], [], [], max(timeout, 0.0))
        if not readable:
            return None
        data = os.read(self._fd, _MAX_REPORT_LENGTH)
        # An empty read is EOF on a plain file and "device gone" on hidraw;
        # either way nothing useful arrived.
        return data or None

    def close(self) -> None:
        fd, self._fd = self._fd, None
        if fd is not None:
            os.close(fd)


class HidApiTransport:
    """Transport over the ``hid`` package (hidapi), for macOS and Windows.

    The import happens inside the constructor so this module (and the whole
    package) imports cleanly on Linux with hidapi not installed. The ``hid``
    extra is declared in pyproject.toml: ``pip install periflow[hid]``.
    """

    def __init__(self, path: str | bytes) -> None:
        try:
            import hid  # noqa: F401  (deliberately lazy: see class docstring)
        except ImportError as exc:  # pragma: no cover - depends on packaging
            raise HidppError(
                "HID++ on this platform needs the 'hid' package "
                "(pip install hidapi, or pip install periflow[hid])"
            ) from exc
        # hidapi paths are raw bytes; DeviceHandle keeps them as str so they
        # can be logged and configured. surrogateescape round-trips every
        # possible byte through str without loss.
        if isinstance(path, bytes):
            self.path = path.decode("utf-8", "surrogateescape")
        else:
            self.path = path
        raw_path = self.path.encode("utf-8", "surrogateescape")
        _ensure_shared_open(hid)
        self._device = hid.device()
        try:
            self._device.open_path(raw_path)
            # Blocking reads; the timeout is passed to each read instead.
            self._device.set_nonblocking(0)
        except Exception:
            self._device.close()
            raise

    def write_report(self, report: bytes) -> None:
        # hidapi routes by the report id in byte 0, same as hidraw; mxswitch
        # passes the frame through unchanged the same way.
        # cython-hidapi's write() returns -1 on failure instead of raising;
        # a silent failure here would let set_current_host read the device's
        # absence as a successful switch.
        written = self._device.write(bytes(report))
        if written is None or written < 0:
            raise OSError(f"hid write failed: {self._device.error()}")

    def read_report(self, timeout: float) -> bytes | None:
        # hidapi returns [] on timeout and the report (report id first) on
        # success; timeout_ms 0 polls without blocking.
        timeout_ms = max(int(timeout * 1000), 0)
        data = self._device.read(_MAX_REPORT_LENGTH, timeout_ms=timeout_ms)
        return bytes(data) if data else None

    def close(self) -> None:
        device = getattr(self, "_device", None)
        if device is not None:
            device.close()
