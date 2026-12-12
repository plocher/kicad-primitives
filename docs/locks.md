# Locks: the level-0 lock block and the project lock

## Scope

`kicad_primitives.locks` is the level-0 lock block for one file path ([ADR 0010](adr/0010-load-save-locks-and-three-levels.md) D1, D3 item 5).
`locks.open(path)` takes a lock. `locks.close(path)` releases it. They do nothing else: no load, no save.
`Project.open()` and `Project.close()` are the level-1 project lock, built from the same block ([projects.md](projects.md#the-project-lock)).
No save, backup, or save-as consults a lock. A lock prevents surprise, not access: KiCad has "Open Anyway", and a client can edit without a lock.
The lock is KiCad 10.0.7's, from the research note [kicad-10.0.7-lock-files-2026-12-11.md](review/kicad-10.0.7-lock-files-2026-12-11.md) (#88). The design is the owner's decisions on [#94](https://github.com/plocher/kicad-primitives/issues/94) (2026-12-12).
The package remains pre-alpha (`0.0.0` informational).

## Surface (ADR 0006 A)

- **Supported:** `locks.open(path, *, identity=None)`, `locks.close(path, *, identity=None)`, `locks.lock_status(path)`, `locks.break_lock(info)`, `locks.lock_file(path)`; `LockIdentity` and `LockIdentity.default()`; `LockInfo`; `LockHeldError`. Level 1: `Project.open()`, `Project.close()`, `Project.lock_status()`, `Project.lock_targets`, `Project.lock_file`.
- **Defined, explicit failure:** a lock held by another holder raises `LockHeldError`; a missing directory, or a lock file that cannot be made for another reason, raises the `OSError`. A read-only directory is no failure: `open` returns `None` and makes no lock.
- **Deferred:** the operating-system lock of KiCad master (a probe comes when that version is supported); a lock of the package's own for libraries (ADR 0010 D7); a level-2 "ask the user" helper.

## The lock file

```python
from kicad_primitives import locks

locks.lock_file("/path/to/board/board.kicad_pcb")   # /path/to/board/~board.kicad_pcb.lck
```

The lock of a file is `~<name>.<ext>.lck` beside it. It holds one line of compact JSON.
KiCad 10.0.7 writes `{"hostname":…,"username":…}`. The package writes the same keys first, then `token` and `pid`:

```json
{"hostname":"ultra","username":"jplocher (kicad-primitives)","token":"9f…","pid":4242}
```

KiCad 10.0.7 reads only `hostname` and `username`. KiCad master also writes a `token`.

## Identity

```python
from kicad_primitives.locks import LockIdentity

me = LockIdentity.default()          # the same object for the life of this process
team = LockIdentity("bot (team)", me.hostname, "shared-token", pid=me.pid)
```

Each process is its own holder. `LockIdentity.default()` gives:

- `username`: `"<login> (kicad-primitives)"`, from `getpass.getuser()` (else `unknown`). It differs from the real user, so KiCad never takes the lock over silently, and KiCad's prompt says who holds it.
- `hostname`: the real host name without the domain, as KiCad's `wxGetHostName()`.
- `token`: 128 random bits in hex. The token tells this holder's locks from all others.
- `pid`: this process. A forked child gets its own default identity.

Pass `identity=` to share one token among cooperating tools, or to write the real KiCad user name on purpose. KiCad 10.0.7 takes over, with no prompt, a lock whose user and host are its own.
`LockIdentity` raises `ValueError` for an empty `username`, `hostname`, or `token`, or a `pid` that is not a positive integer. `pid=None` writes no process ID.

## Open and close

```python
from kicad_primitives import locks
from kicad_primitives.locks import LockHeldError

try:
    info = locks.open(path)
except LockHeldError as exc:
    print(exc.info.username, exc.info.hostname, exc.info.stale)
else:
    ...                                 # edit and save as usual
    locks.close(path)
```

`locks.open(path)` makes the lock file with an exclusive create, writes the record, and reads it back. It returns the `LockInfo` of the lock now held, or `None` in a read-only directory.

- When the lock file exists with this identity's token, `open` succeeds and writes nothing.
- When it exists with another token, with no token (a KiCad lock), or with a record that cannot be read (empty or broken), `open` raises `LockHeldError`. The file stays as it is.
- `path` itself need not exist; KiCad locks a new file too. Its directory must exist.
- In a directory that this process cannot write, `open` succeeds with no lock and returns `None`, as KiCad 10.0.7 does (owner, #94). No writer can change a file there, so there is no contention. Every save there fails with its own error, and a save-as to a writable place works. A lock file that is already there is not consulted; `lock_status` still reports it.
- Any other lock file that cannot be made raises the `OSError`.

`locks.close(path)` removes the lock file only when its token is this identity's. It returns `True` when it removed the lock and `False` when no lock of this identity was there. Another holder's lock stays. `close` is no error when nothing is held.

## Held locks and staleness

`LockHeldError.info` is a `LockInfo` with the facts:

- `path` (the lock file), `target` (the locked file);
- `username`, `hostname`, `pid`, `token`: from the record, each `None` when absent or not valid;
- `record`: the raw bytes (`b""` when the file cannot be read, for example a dangling link);
- `mtime_ns` and `modified` (an aware UTC `datetime`): the lock file time;
- `stale`: `True`, `False`, or `None`.

The staleness rule:

- The record names this host and a process ID that no longer exists: `stale` is `True`.
- The record names this host and a process ID that runs: `stale` is `False`. The ID can belong to a new process; the cost is a refusal, never a lost edit.
- Another host, or no process ID (KiCad 10.0.7 writes none): `stale` is `None` (unknown).

Process checks need no extra package: POSIX sends signal 0; Windows uses `OpenProcess` and `GetExitCodeProcess`. The Windows path is not tested on the development machine.

The package never removes a lock on its own, also when the lock is stale. The client decides, as a vim user does with a swap file:

- work read only (do not save);
- edit without the lock;
- remove the lock with `break_lock`, then open again.

## Query and break

```python
info = locks.lock_status(path)          # LockInfo, or None when there is no lock
if info is not None and info.stale:
    locks.break_lock(info)              # only if the file still matches info
    locks.open(path)                    # together: KiCad's "Open Anyway"
```

`locks.lock_status(path)` reports the lock of any file and changes nothing. A dangling link counts as a lock with no facts.
`locks.break_lock(info)` removes the lock file only if it still has the same record and file time as `info`. A changed lock raises `LockHeldError` with the new facts and stays. A lock that is gone is no error.
The check and the removal are two steps; a writer in the instant between them is not seen.

## Limits

- KiCad 10.0.7 only: the file alone is the lock. KiCad master holds an operating-system lock on the file too; the package does not take or probe it yet.
- Exclusive create is local to one computer. Lock files sync through cloud folders, and two computers can each create one before the sync client sees the other.
- KiCad creates its lock file, then writes the record, so a reader can see an empty file for a moment. The package treats it as held, with no facts.
- Each KiCad board save removes and makes the board lock again.

## Errors

- `LockHeldError`: `open` found another holder's lock; `break_lock` found a changed lock. `info` carries the facts.
- `ValueError`: an invalid `LockIdentity`.
- `OSError`: a lock file cannot be made or removed (for example `FileNotFoundError` for a missing directory). A read-only directory raises nothing; `open` returns `None`.

## Tests

Level-0 gates: `tests/functional/test_locks.py`. Project lock gates: `tests/functional/test_project_lock.py`. They use temporary directories only.
The opt-in native check takes the project lock on a disposable copy, runs `kicad-cli sch export netlist`, and checks that KiCad leaves the package's lock unchanged; then it checks that the package sees `kicad-cli`'s own lock as a KiCad record and refuses it:

```bash
python tests/verify_locks.py --kicad-cli /Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli
```
