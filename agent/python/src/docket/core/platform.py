"""What differs between Linux, macOS and Windows, in one place. The Rust side is `agent/platform`.

Rule: where a protection cannot be provided on a system, the caller reports the feature as not available. Nothing here
quietly turns a check into a pass.
"""

from __future__ import annotations

import errno
import os
import signal
import stat
import subprocess
import sys
from pathlib import Path
from typing import Mapping

WINDOWS = sys.platform == "win32"
MACOS = sys.platform == "darwin"
LINUX = sys.platform.startswith("linux")

# Windows opens files in text mode unless told otherwise, which changes the bytes that are read and written.
BINARY = getattr(os, "O_BINARY", 0)
NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
NONBLOCK = getattr(os, "O_NONBLOCK", 0)
CLOEXEC = getattr(os, "O_CLOEXEC", getattr(os, "O_NOINHERIT", 0))

#: Windows locks are mandatory, so the one locked byte lies far beyond any content. Must match `agent/platform`.
WINDOWS_LOCK_OFFSET = 1 << 32


def register_at_fork(after_in_child) -> None:
    """Windows starts no process by forking, so there is nothing to clean up there."""
    if hasattr(os, "register_at_fork"):
        os.register_at_fork(after_in_child=after_in_child)


# --- files -----------------------------------------------------------------------------------------------------------


def _is_link(info: os.stat_result) -> bool:
    if stat.S_ISLNK(info.st_mode):
        return True
    return bool(getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))


def open_nofollow(path: str | os.PathLike, flags: int, mode: int = 0o600) -> int:
    """`os.open` that refuses a link at `path` itself. Bytes are never translated."""
    flags |= BINARY | CLOEXEC
    if not WINDOWS:
        return os.open(path, flags | NOFOLLOW, mode)
    # No such flag on Windows: look before and after, and require both to be the same file.
    refused = OSError(errno.ELOOP, "Refusing to open a link", os.fspath(path))
    try:
        before = os.lstat(path)
    except FileNotFoundError:
        before = None
    if before is not None and _is_link(before):
        raise refused
    fd = os.open(path, flags, mode)
    try:
        opened, now = os.fstat(fd), os.lstat(path)
        if _is_link(now) or (opened.st_dev, opened.st_ino) != (now.st_dev, now.st_ino):
            raise refused
    except BaseException:
        os.close(fd)
        raise
    return fd


def path_of(fd: int) -> str:
    """Where an open descriptor really is, with every link resolved. Raises if the system cannot say."""
    if LINUX:
        entry = f"/proc/self/fd/{fd}"
        return os.readlink(entry)
    if MACOS:
        import fcntl

        answer = fcntl.fcntl(fd, getattr(fcntl, "F_GETPATH", 50), b"\0" * 1024)
        return os.fsdecode(answer.split(b"\0", 1)[0])
    if WINDOWS:
        import ctypes
        import msvcrt
        from ctypes import wintypes

        query = ctypes.WinDLL("kernel32", use_last_error=True).GetFinalPathNameByHandleW
        query.argtypes = [wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD]
        query.restype = wintypes.DWORD
        buffer = ctypes.create_unicode_buffer(32768)
        length = query(msvcrt.get_osfhandle(fd), buffer, len(buffer), 0)
        if not 0 < length < len(buffer):
            raise ctypes.WinError(ctypes.get_last_error())
        text = buffer.value
        if text.startswith("\\\\?\\UNC\\"):
            return "\\\\" + text[8:]
        return text.removeprefix("\\\\?\\")
    raise OSError(errno.ENOTSUP, "This system cannot say where an open file is")


def same_path(left: str | os.PathLike, right: str | os.PathLike) -> bool:
    left, right = os.path.normpath(left), os.path.normpath(right)
    if LINUX:
        return left == right
    return left.casefold() == right.casefold()


def sync_folder(path: str | os.PathLike) -> None:
    """Make the names in a folder durable. Windows offers no such call; NTFS journals the names itself."""
    if WINDOWS:
        return
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def sync_file(path: str | os.PathLike) -> None:
    """Make a closed file's content durable. Windows only flushes a handle that may write."""
    with open(path, "r+b" if WINDOWS else "rb") as stream:
        os.fsync(stream.fileno())


# --- locks -----------------------------------------------------------------------------------------------------------


if WINDOWS:
    import ctypes
    import msvcrt
    from ctypes import wintypes

    class _Overlapped(ctypes.Structure):
        _fields_ = [("Internal", ctypes.c_void_p), ("InternalHigh", ctypes.c_void_p), ("Offset", wintypes.DWORD),
                    ("OffsetHigh", wintypes.DWORD), ("hEvent", wintypes.HANDLE)]

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.LockFileEx.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
                                     wintypes.DWORD, ctypes.POINTER(_Overlapped)]
    _kernel32.UnlockFileEx.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
                                       ctypes.POINTER(_Overlapped)]

    def _region() -> _Overlapped:
        return _Overlapped(Offset=WINDOWS_LOCK_OFFSET & 0xFFFFFFFF, OffsetHigh=WINDOWS_LOCK_OFFSET >> 32)

    def lock(fd: int, *, shared: bool = False, blocking: bool = True) -> None:
        """Lock the file behind `fd`; `BlockingIOError` when it is held and `blocking` is false."""
        flags = (0 if shared else 2) | (0 if blocking else 1)
        if not _kernel32.LockFileEx(msvcrt.get_osfhandle(fd), flags, 0, 1, 0, ctypes.byref(_region())):
            error = ctypes.get_last_error()
            if error in (33, 997):  # ERROR_LOCK_VIOLATION, ERROR_IO_PENDING
                raise BlockingIOError(errno.EAGAIN, "The file is locked")
            raise ctypes.WinError(error)

    def unlock(fd: int) -> None:
        if not _kernel32.UnlockFileEx(msvcrt.get_osfhandle(fd), 0, 1, 0, ctypes.byref(_region())):
            error = ctypes.get_last_error()
            if error != 158:  # ERROR_NOT_LOCKED, as flock allows unlocking what is not held
                raise ctypes.WinError(error)

else:
    import fcntl

    def lock(fd: int, *, shared: bool = False, blocking: bool = True) -> None:
        """Lock the file behind `fd`; `BlockingIOError` when it is held and `blocking` is false."""
        flags = fcntl.LOCK_SH if shared else fcntl.LOCK_EX
        fcntl.flock(fd, flags if blocking else flags | fcntl.LOCK_NB)

    def unlock(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_UN)


# --- processes -------------------------------------------------------------------------------------------------------


def kill_tree(process: subprocess.Popen) -> None:
    """End a child started with `start_new_session=True` and what it started."""
    try:
        if WINDOWS:
            taskkill = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "taskkill.exe")
            subprocess.run([taskkill, "/T", "/F", "/PID", str(process.pid)], capture_output=True, timeout=10,
                           check=False)
        else:
            os.killpg(process.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError, subprocess.SubprocessError):
        pass
    try:
        process.kill()
    except OSError:
        pass


# --- default folders -------------------------------------------------------------------------------------------------
# The same table as `agent/platform/src/places.rs`.


def _base(env: Mapping[str, str]) -> Path | None:
    if WINDOWS:
        local = env.get("LOCALAPPDATA") or (
            os.path.join(env["USERPROFILE"], "AppData", "Local") if env.get("USERPROFILE") else "")
        return Path(local) / "Docket" if local else None
    home = env.get("HOME")
    return Path(home) / "Library" / "Application Support" / "Docket" if home else None


def config_dir(environ: Mapping[str, str] | None = None) -> Path | None:
    """The folder of Docket's settings files; None when the environment names no home."""
    env = os.environ if environ is None else environ
    if WINDOWS or MACOS:
        base = _base(env)
        return base / "config" if base else None
    base = env.get("XDG_CONFIG_HOME") or (os.path.join(env["HOME"], ".config") if env.get("HOME") else "")
    return Path(base) / "docket" if base else None


def library_dir() -> Path:
    """The library folder used when none was chosen."""
    if WINDOWS or MACOS:
        base = _base(os.environ)
        if base:
            return base / "library"
        return Path.home() / ("AppData/Local" if WINDOWS else "Library/Application Support") / "Docket" / "library"
    return Path.home() / ".local" / "share" / "docket"


# --- memory ----------------------------------------------------------------------------------------------------------


def windows_available_memory() -> int | None:
    if not WINDOWS:
        return None
    import ctypes

    class Status(ctypes.Structure):
        _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong)] + [
            (name, ctypes.c_ulonglong)
            for name in ("ullTotalPhys", "ullAvailPhys", "ullTotalPageFile", "ullAvailPageFile",
                         "ullTotalVirtual", "ullAvailVirtual", "ullAvailExtendedVirtual")]

    status = Status(dwLength=ctypes.sizeof(Status))
    if not ctypes.WinDLL("kernel32").GlobalMemoryStatusEx(ctypes.byref(status)):
        return None
    return int(status.ullAvailPhys)
