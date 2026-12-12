"""The level-0 lock block: take, release, report, and break one file's lock.

ADR 0010 D1 and D3 item 5: :func:`open` takes a lock and :func:`close`
releases it; they do nothing else. No save consults a lock.

The lock is KiCad 10.0.7's: an exclusive create of ``~<name>.<ext>.lck``
beside the file, holding one line of compact JSON with ``hostname`` and
``username`` (research note ``docs/review/kicad-10.0.7-lock-files-2026-12-11.md``,
#88). The package adds ``token`` (KiCad master writes one too; 10.0.7
ignores it) and ``pid`` (owner decisions on #94, 2026-12-12). The token
tells the package's own lock from every other lock. The process ID lets a
reader on the same host see that the holder is gone.

The package never removes a lock on its own. :func:`break_lock` removes one
only when the client calls it, and only if the lock file still matches what
the client saw. See ``docs/locks.md``.
"""

from __future__ import annotations

import builtins
import getpass
import json
import os
import secrets
import socket
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from os import PathLike
from pathlib import Path

__all__ = [
    "LockHeldError",
    "LockIdentity",
    "LockInfo",
    "break_lock",
    "close",
    "lock_file",
    "lock_status",
    "open",
]

_SUFFIX = " (kicad-primitives)"


@dataclass(frozen=True)
class LockIdentity:
    """Who holds a lock: the fields that the package writes into the record.

    *username* and *hostname* are what KiCad shows in its "already open"
    prompt. *token* tells locks apart: a lock with the same token belongs
    to this identity. *pid* is the holder's process ID, for the staleness
    rule; ``None`` means "do not write one" (staleness is then unknown).

    :meth:`default` gives the per-process identity. Construct one yourself
    to share a token among cooperating tools, or to write the real KiCad
    user name on purpose (KiCad 10.0.7 then takes the lock over silently
    when the user and host match).

    Raises:
        ValueError: an empty *username*, *hostname*, or *token*, or a *pid*
            that is not a positive integer.
    """

    username: str
    hostname: str
    token: str
    pid: int | None = None

    def __post_init__(self) -> None:
        for name in ("username", "hostname", "token"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value:
                raise ValueError(f"LockIdentity.{name} must be a non-empty string")
        if self.pid is not None and (
            not isinstance(self.pid, int) or isinstance(self.pid, bool) or self.pid <= 0
        ):
            raise ValueError("LockIdentity.pid must be a positive integer or None")

    @classmethod
    def default(cls) -> LockIdentity:
        """Return this process's identity; the same object on every call.

        ``username`` is ``"<login> (kicad-primitives)"``, so KiCad never
        takes the lock over silently and its prompt says who holds it.
        ``hostname`` is the real host name without the domain, as KiCad's
        ``wxGetHostName()``. ``token`` is 128 random bits in hex. ``pid`` is
        this process. A forked child gets its own identity.
        """
        pid = os.getpid()
        cached = _DEFAULT.get(pid)
        if cached is None:
            cached = cls(
                username=f"{_login_name()}{_SUFFIX}",
                hostname=_host_name(),
                token=secrets.token_hex(16),
                pid=pid,
            )
            _DEFAULT.clear()
            _DEFAULT[pid] = cached
        return cached


_DEFAULT: dict[int, LockIdentity] = {}


@dataclass(frozen=True)
class LockInfo:
    """The facts about one lock file, read at one moment.

    *path* is the lock file and *target* the file it locks. *username*,
    *hostname*, *pid*, and *token* come from the record; each is ``None``
    when absent or not valid (an empty file, a broken record, a KiCad
    10.0.7 record with no ``pid`` or ``token``). *record* is the raw content
    (``b""`` when it cannot be read). *mtime_ns* is the lock file time.

    *stale* is ``True`` when the record names this host and a process ID
    that no longer exists; ``False`` when that process runs (it may be a
    reused ID); ``None`` (unknown) for another host or a record with no
    process ID.
    """

    path: Path
    target: Path
    username: str | None
    hostname: str | None
    pid: int | None
    token: str | None
    record: bytes
    mtime_ns: int
    stale: bool | None

    @property
    def modified(self) -> datetime:
        """The lock file time, as an aware UTC ``datetime``."""
        return datetime.fromtimestamp(self.mtime_ns / 1e9, tz=UTC)


class LockHeldError(Exception):
    """Another holder has the lock; :attr:`info` carries the facts.

    The client decides what to do, as a vim user does with a swap file:
    work read only (do not save), edit without the lock, or call
    :func:`break_lock` with :attr:`info` and open again.
    """

    def __init__(self, info: LockInfo) -> None:
        self.info = info
        holder = info.username or "unknown user"
        host = info.hostname or "unknown host"
        stale = {True: "stale", False: "live", None: "staleness unknown"}[info.stale]
        detail = f"pid {info.pid}, " if info.pid is not None else ""
        super().__init__(
            f"{info.target} is locked by '{holder}' at '{host}' "
            f"({detail}{stale}, since {info.modified.isoformat()}): {info.path}"
        )


def lock_file(path: str | PathLike[str]) -> Path:
    """Return KiCad's lock path for *path*: ``~<name>.<ext>.lck`` beside it."""
    target = Path(path)
    return target.with_name(f"~{target.name}.lck")


def lock_status(path: str | PathLike[str]) -> LockInfo | None:
    """Report the lock on *path* (any file), or ``None`` when there is none.

    A query: it reads the lock file and changes nothing. A dangling link
    counts as a lock with no facts.
    """
    return _read(_target(path))


def open(  # the ADR 0010 word; callers use locks.open (builtins.open inside)
    path: str | PathLike[str], *, identity: LockIdentity | None = None
) -> LockInfo | None:
    """Take the lock on *path*; do nothing else.

    It makes ``~<name>.<ext>.lck`` with an exclusive create and writes the
    record of *identity* (default :meth:`LockIdentity.default`). When the
    lock file exists with this identity's token, it succeeds and writes
    nothing. *path* itself need not exist, as KiCad locks a new file too.

    In a directory that this process cannot write, it succeeds with no lock
    and returns ``None``, as KiCad 10.0.7 does: no writer can change a file
    there, so there is no contention, and every save there fails on its own.
    A lock file that is already there is not consulted (``lock_status``
    still reports it).

    Returns:
        The facts of the lock now held, or ``None`` for a read-only
        directory.

    Raises:
        LockHeldError: the lock file exists with another token, no token,
            or a record that cannot be read. The file stays as it is.
        FileNotFoundError: the directory does not exist.
        OSError: the lock file cannot be made for another reason.
    """
    target = _target(path)
    who = identity if identity is not None else LockIdentity.default()
    location = lock_file(target)
    if location.parent.is_dir() and not os.access(location.parent, os.W_OK):
        return None
    record = _encode(who)
    try:
        descriptor = os.open(location, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    except FileExistsError:
        pass
    else:
        try:
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(record)
        except BaseException:
            location.unlink(missing_ok=True)
            raise
    # Read back before trusting it: a sync client or a racing writer can
    # leave another record in place.
    info = _read(target)
    if info is None:  # removed between the create and the read
        return open(target, identity=who)
    if info.token != who.token:
        raise LockHeldError(info)
    return info


def close(path: str | PathLike[str], *, identity: LockIdentity | None = None) -> bool:
    """Release this identity's lock on *path*; do nothing else.

    It removes the lock file only when its token is *identity*'s (default
    :meth:`LockIdentity.default`). Another holder's lock stays.

    Returns:
        ``True`` when it removed the lock; ``False`` when no lock of this
        identity was there (no lock, or another holder's), which is no error.
    """
    target = _target(path)
    who = identity if identity is not None else LockIdentity.default()
    info = _read(target)
    if info is None or info.token != who.token:
        return False
    info.path.unlink(missing_ok=True)
    return True


def break_lock(info: LockInfo) -> None:
    """Remove the lock that *info* describes, when the client asks for it.

    It removes the lock file only if it still matches *info* (the same
    record and file time). A lock file that is gone is no error. Then the
    client calls :func:`open` again; together they are KiCad's "Open
    Anyway". The check and the removal are two steps, so a writer in the
    instant between them is not seen.

    Raises:
        LockHeldError: the lock file changed since *info* was read; the
            exception carries the new facts and nothing is removed.
    """
    current = _read(info.target)
    if current is None:
        return
    if (current.record, current.mtime_ns) != (info.record, info.mtime_ns):
        raise LockHeldError(current)
    current.path.unlink(missing_ok=True)


# -- private ---------------------------------------------------------------


def _target(path: str | PathLike[str]) -> Path:
    return Path(os.path.normpath(Path(path).expanduser().absolute()))


def _encode(identity: LockIdentity) -> bytes:
    """KiCad's compact record, keys in KiCad's order, then the package's."""
    record: dict[str, object] = {
        "hostname": identity.hostname,
        "username": identity.username,
        "token": identity.token,
    }
    if identity.pid is not None:
        record["pid"] = identity.pid
    return json.dumps(record, separators=(",", ":")).encode("utf-8")


def _read(target: Path) -> LockInfo | None:
    location = lock_file(target)
    try:
        stamp = location.lstat()
    except FileNotFoundError:
        return None
    try:
        with builtins.open(location, "rb") as handle:
            raw = handle.read()
        stamp = os.stat(location)
    except OSError:
        raw = b""
    fields = _decode(raw)
    username = _text(fields.get("username"))
    hostname = _text(fields.get("hostname"))
    pid = fields.get("pid")
    pid = (
        pid if isinstance(pid, int) and not isinstance(pid, bool) and pid > 0 else None
    )
    return LockInfo(
        path=location,
        target=target,
        username=username,
        hostname=hostname,
        pid=pid,
        token=_text(fields.get("token")),
        record=raw,
        mtime_ns=stamp.st_mtime_ns,
        stale=_stale(hostname, pid),
    )


def _decode(raw: bytes) -> dict[str, object]:
    try:
        value = json.loads(raw)
    except (ValueError, UnicodeError):
        return {}
    return value if isinstance(value, dict) else {}


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _stale(hostname: str | None, pid: int | None) -> bool | None:
    """The owner's staleness rule (Q3b): certain only on this host."""
    if pid is None or hostname is None or hostname != _host_name():
        return None
    return not _process_exists(pid)


def _login_name() -> str:
    try:
        return getpass.getuser()
    except (OSError, KeyError, ImportError):
        return "unknown"


def _host_name() -> str:
    """The host name without the domain, as KiCad's ``wxGetHostName()``."""
    name = socket.gethostname().split(".", 1)[0]
    return name or "localhost"


def _process_exists(pid: int) -> bool:
    """Whether a process with *pid* exists on this host. No new dependencies.

    POSIX: signal 0 tests without sending. Windows (not tested here):
    ``OpenProcess`` and ``GetExitCodeProcess``; ``os.kill`` would end it.
    """
    if sys.platform == "win32":
        return _windows_process_exists(pid)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:  # PermissionError: it runs as another user
        return True
    return True


def _windows_process_exists(pid: int) -> bool:
    if sys.platform != "win32":
        raise OSError("Windows only")
    import ctypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    process_query_limited_information = 0x1000
    still_active = 259
    error_access_denied = 5
    handle = kernel32.OpenProcess(process_query_limited_information, False, pid)
    if not handle:
        return ctypes.get_last_error() == error_access_denied
    try:
        code = ctypes.c_ulong()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return True
        return code.value == still_active
    finally:
        kernel32.CloseHandle(handle)
