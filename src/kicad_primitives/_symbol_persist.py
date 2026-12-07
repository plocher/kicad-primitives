"""Level-0 single-file persistence: bare atomic writes and separate checks.

ADR 0010 D3: a save writes and checks nothing. The "changed on disk" check
(:func:`changed_on_disk`) and the symbol-library backup (:func:`backup_source`)
are separate calls. This is not a lock, session, or transaction system.
"""

import os
import stat
import tempfile
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from ._symbol_types import UnsupportedOperationError


@dataclass(frozen=True)
class Fingerprint:
    """What an artifact remembers about the file it read: size, stamp, and hash.

    It is the record for the "changed on disk" check (ADR 0010, ADR 0011 D6),
    without keeping the original bytes in memory.

    ``stamp`` is the file's (device, inode, modification time) when known.
    A check is a cheap ``stat()`` first: a different size means changed; the
    same size and stamp mean unchanged; otherwise the content hash decides.
    """

    size: int
    digest: str
    stamp: tuple[int, int, int] | None = None

    @classmethod
    def of(cls, raw: bytes, info: os.stat_result | None = None) -> "Fingerprint":
        """Fingerprint *raw*; *info* is a stat taken before the read, or after our write."""
        stamp = (
            None
            if info is None or info.st_size != len(raw)
            else (info.st_dev, info.st_ino, info.st_mtime_ns)
        )
        return cls(len(raw), sha256(raw).hexdigest(), stamp)

    @classmethod
    def read(cls, path: Path) -> "tuple[Fingerprint, bytes]":
        """Read *path* and fingerprint it, with the stat taken before the read."""
        info = path.stat()
        raw = path.read_bytes()
        return cls.of(raw, info), raw

    def quick(self, info: os.stat_result) -> bool | None:
        """Decide from a stat alone: False if changed, True if unchanged, else None."""
        if info.st_size != self.size:
            return False
        if self.stamp is not None and self.stamp == (
            info.st_dev,
            info.st_ino,
            info.st_mtime_ns,
        ):
            return True
        return None

    def matches(self, raw: bytes) -> bool:
        """Whether *raw* is the content this fingerprint was taken from."""
        return len(raw) == self.size and sha256(raw).hexdigest() == self.digest

    def matches_path(self, path: Path) -> bool:
        """Whether the file at *path* is unchanged; hash only when stat cannot tell."""
        decision = self.quick(path.stat())
        return self.matches(path.read_bytes()) if decision is None else decision


Baseline = bytes | Fingerprint


def _matches(baseline: Baseline, raw: bytes) -> bool:
    if isinstance(baseline, Fingerprint):
        return baseline.matches(raw)
    return raw == baseline


def _matches_disk(baseline: Baseline, path: Path, info: os.stat_result) -> bool:
    """Compare the file at *path* (stat *info*) with *baseline*, reading only if needed."""
    if isinstance(baseline, Fingerprint):
        decision = baseline.quick(info)
        if decision is not None:
            return decision
    return _matches(baseline, path.read_bytes())


def _check_new_destination(
    path: Path, *, unsupported_error: type[Exception] = UnsupportedOperationError
) -> None:
    if path.exists() or path.is_symlink():
        raise FileExistsError(f"Destination already exists: {path}")
    for parent in (path.parent, *path.parent.parents):
        info = parent.lstat()
        if not stat.S_ISDIR(info.st_mode):
            raise unsupported_error(
                f"Destination requires existing non-symlink directories: {parent}"
            )
    mode = stat.S_IMODE(path.parent.stat().st_mode)
    if (
        not mode & 0o222
        or not mode & 0o111
        or not os.access(path.parent, os.W_OK | os.X_OK)
    ):
        raise PermissionError(f"Destination directory is not writable: {path.parent}")


def save_new_source(
    path: Path,
    output: bytes,
    *,
    mode: int = 0o600,
    unsupported_error: type[Exception] = UnsupportedOperationError,
) -> os.stat_result:
    """Create one new file without overwrite, symlink traversal, or implicit parents."""
    path = path.absolute()
    _check_new_destination(path, unsupported_error=unsupported_error)
    fd, name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(output)
            stream.flush()
            os.fchmod(stream.fileno(), mode)
            os.fsync(stream.fileno())
            staged = os.fstat(stream.fileno())
        _check_new_destination(path, unsupported_error=unsupported_error)
        # Linking a staged regular file is atomic and refuses a racing destination.
        os.link(temporary, path)
        return staged
    finally:
        temporary.unlink(missing_ok=True)


def _file_version(info: os.stat_result) -> tuple[int, ...]:
    return (
        info.st_dev,
        info.st_ino,
        info.st_mode,
        info.st_nlink,
        info.st_size,
        info.st_mtime_ns,
        info.st_ctime_ns,
    )


def _check_baseline(
    path: Path,
    baseline: Baseline | None,
    *,
    conflict_error: type[Exception],
    unsupported_error: type[Exception] = UnsupportedOperationError,
    label: str = "File",
) -> os.stat_result:
    """Check file shape and, unless *baseline* is ``None``, unchanged content."""
    try:
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise unsupported_error(
                "Save requires a regular, non-symlink, singly linked file"
            )
        if baseline is not None and not _matches_disk(baseline, path, info):
            raise conflict_error(f"{label} changed on disk: {path}")
    except FileNotFoundError as exc:
        raise conflict_error(f"{label} no longer exists: {path}") from exc
    return info


def changed_on_disk(fingerprint: Fingerprint | None, path: Path) -> bool:
    """Whether *path* differs from the file that *fingerprint* recorded.

    A ``stat()`` decides first; the file is read and hashed only when the
    size is equal and the stamp differs. A missing file is a change. With
    no *fingerprint* (the file did not exist at load), only a file that now
    exists is a change.
    """
    try:
        info = path.stat()
    except FileNotFoundError:
        return fingerprint is not None
    if fingerprint is None:
        return True
    decision = fingerprint.quick(info)
    if decision is not None:
        return not decision
    try:
        return not fingerprint.matches(path.read_bytes())
    except FileNotFoundError:
        return True


def _check_target(
    path: Path, *, unsupported_error: type[Exception], label: str
) -> os.stat_result | None:
    """Refuse a target that an in-place replace would damage; ``None`` if missing."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise unsupported_error(
            f"Save requires a regular, non-symlink, singly linked file: {path}"
        )
    if not stat.S_IMODE(info.st_mode) & 0o222:
        raise PermissionError(f"{label} has no write permission bits: {path}")
    return info


def write_source(
    path: Path,
    output: bytes,
    *,
    mode: int = 0o644,
    unsupported_error: type[Exception] = UnsupportedOperationError,
    label: str = "File",
) -> os.stat_result:
    """Replace or create one file atomically; check nothing about its content.

    The bytes go to a same-directory dotfile with a ``.tmp`` suffix (never a
    KiCad file name), are flushed, and are renamed over *path*, so a reader
    sees the old file or the new file. An existing file keeps its mode; a
    missing file is created with *mode*. A symlink, a multiply linked or
    non-regular file, and a file with no write permission bits are refused
    before any write. Return the stat of the file as written.
    """
    info = _check_target(path, unsupported_error=unsupported_error, label=label)
    final_mode = mode if info is None else stat.S_IMODE(info.st_mode)
    fd, name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(output)
            stream.flush()
            os.fchmod(stream.fileno(), final_mode)
            os.fsync(stream.fileno())
            installed = os.fstat(stream.fileno())
        os.replace(temporary, path)
        return installed
    finally:
        temporary.unlink(missing_ok=True)


def current_mode(path: Path, default: int) -> int:
    """The permission bits of *path* now, or *default* when it is missing."""
    try:
        return stat.S_IMODE(path.stat().st_mode)
    except FileNotFoundError:
        return default


def backup_path(path: Path) -> Path:
    """KiCad's native backup name: the suffix is replaced (``Foo.bak``)."""
    return path.parent.resolve() / path.with_suffix(".bak").name


def backup_source(path: Path) -> Path:
    """Copy the bytes on disk at *path* to native ``Foo.bak``; return its path.

    The copy holds the disk bytes now, not an in-memory original. An
    existing ``.bak`` is replaced atomically, as KiCad does. A missing
    *path* raises ``FileNotFoundError``. A backup that would collide with the
    source, or that is a link or non-regular file, is refused before any
    write.
    """
    info = path.stat()
    raw = path.read_bytes()
    backup = backup_path(path)
    if backup == path.resolve():
        raise UnsupportedOperationError("Library and backup destinations collide")
    try:
        existing = backup.lstat()
    except FileNotFoundError:
        existing = None
    if existing is not None and (existing.st_dev, existing.st_ino) == (
        info.st_dev,
        info.st_ino,
    ):
        raise UnsupportedOperationError("Library and backup destinations collide")
    if existing is None:
        save_new_source(backup, raw, mode=stat.S_IMODE(info.st_mode))
    else:
        write_source(backup, raw, label="Library backup")
    return backup
