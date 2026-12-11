# KiCad 10.0.7 lock files (research for #88)

Date: 2026-12-11. Ticket: #88. Map: #1. Input to ADR 0010 step 4 (the lock block, #94).

This note states facts and open risks. It does not design the lock block.

## Sources and method

- Primary source: KiCad tag `10.0.7` (commit `69cafb907e`, 2026-10-06), read with `git show 10.0.7:<path>` in `~/Dropbox/workspace/kicad`. Line numbers below are at that tag unless the text says "master".
- Comparison: master at `10.99.0-5580-gd4f4523276`, the checkout that the #78 session read.
- Tests: the installed KiCad on this machine is **10.0.1**, not 10.0.7. I ran `kicad-cli` 10.0.1 on a disposable copy of `tests/fixtures/schematics/attribute-edit` under `/tmp`. I did not run the GUI. Section 8 lists what changed in the lock code between 10.0.1 and 10.0.7, so a reader can judge each test.
- Scripts: `/tmp/lck88/run.sh` and `/tmp/lck88/crash.sh` (scratch, not committed).

## Summary

1. On `10.0.7` the lock is **the file only**. KiCad holds no operating-system lock on it. The file is `~<name>.<ext>.lck` beside the locked file, with the JSON record `{"hostname":…,"username":…}`.
2. KiCad locks three kinds of file: the project file, the schematic that the schematic editor opens as its root, and the board. No symbol library, footprint library, library table, or `kicad_common.json` gets a lock.
3. `kicad-cli` also takes the project lock for the time it runs (tested on 10.0.1). It removes the lock at exit. It does not touch a lock that exists.
4. A lock is advisory. Every prompt has an "Open Anyway" button. A lock whose record names the same user and host is taken over **without a prompt** when no other instance of the same KiCad program runs.
5. A crashed session leaves its lock file (tested). On `10.0.7`, only the same user on the same host gets it back without a prompt.
6. Master changes the mechanism. It holds an exclusive `flock` (POSIX) or `LockFileEx` (Windows) on the lock file, and it writes a random `token` into the record. The record stays compatible in both directions. The package must tell the versions apart for liveness, not for the file format.
7. `Project.is_locked` (presence of a lock file) gives KiCad's own `10.0.7` answer for "a lock exists". It does not prove that a session is live, and its candidate set is wider than what KiCad locks. On master, presence is not the right test.

## 1. Which files get a lock

All lock code goes through the class `LOCKFILE` in `include/lockfile.h`. A search of the tag for `LOCKFILE`, `LockFile(`, and `OverrideLock` finds these callers:

- **Project file** (`<name>.kicad_pro`):
  - `SETTINGS_MANAGER::LoadProject` takes it (`common/settings/settings_manager.cpp:1005`) and gives it to the project when `aSetActive` is true (`:1082-1083`). The project stores it in `PROJECT::m_project_lock` (`common/project.cpp:465-467`, `include/project.h:394`).
  - `KICAD_MANAGER_FRAME::ProjectChanged` takes it when the project has no lock yet (`kicad/kicad_manager_frame.cpp:1249-1281`).
  - Callers of `SETTINGS_MANAGER::LoadProject`: the project manager (`kicad/kicad_manager_frame.cpp:976`), the stand-alone schematic editor (`eeschema/files-io.cpp:202`) and board editor (`pcbnew/files.cpp:606`), and `kicad-cli` through `EESCHEMA_HELPERS::LoadSchematic` (`eeschema/eeschema_helpers.cpp:115`, called with `aSetActive = true` from `eeschema/eeschema_jobs_handler.cpp:193,206`), `LoadBoard` (`pcbnew/python/scripting/pcbnew_scripting_helpers.cpp:175`, called with `aSetActive = true` from `pcbnew/pcbnew_jobs_handler.cpp:437,450`), and `jobset run` (`kicad/cli/command_jobset_run.cpp:77`).
- **Root schematic**: `SCH_EDIT_FRAME::OpenProjectFiles` locks the one file that it receives (`eeschema/files-io.cpp:122`). The project manager sends `<name>.kicad_sch` (`kicad/tools/kicad_manager_control.cpp:784-788`, `kicad/kicad_manager_frame.cpp:568-574`). Child sheet files get no lock. A sheet file opened alone in the stand-alone editor is the root of that session, so it gets a lock.
- **Board**: `PCB_EDIT_FRAME::OpenProjectFiles` locks the board that it opens (`pcbnew/files.cpp:495`) and keeps the lock in `m_file_checker` (`pcbnew/files.cpp:893`).
- **Local history** (not a design file): `HISTORY_LOCK_MANAGER` uses `LOCKFILE` on `.history/.repo` and also writes `.history/.repo.lock` with a stale timeout (`common/history_lock.cpp:143-165, 270-290`). It is internal to the `.history` feature (deferred work #58).

No call exists in `eeschema/symbol_editor`, `pcbnew/footprint_editor*`, `pagelayout_editor`, `gerbview`, the library-table code, or the common-settings code. So no symbol library, footprint library, `sym-lib-table`, `fp-lib-table`, or `kicad_common.json` gets a lock. This confirms the #78 finding for `10.0.7`.

`_autosave-*.kicad_pcb` gets a lock only when a user opens that file as a board; the owner's Dropbox has one such lock from January 2025.

## 2. When a lock is taken and released

Take:

- Project: when the project loads (project manager, stand-alone editor, `kicad-cli`). A non-active load (`aSetActive = false`, used by the "import settings from another project" dialogs at `eeschema/dialogs/dialog_schematic_setup.cpp:189` and `pcbnew/dialogs/dialog_board_setup.cpp:394`, and by `pcbnew.LoadBoard(path)` from Python at `pcbnew_scripting_helpers.cpp:151`) still runs the `LOCKFILE` constructor. So it creates the lock file for a moment and removes it when the function returns.
- Root schematic: in `OpenProjectFiles` (`eeschema/files-io.cpp:122`), and again after a successful "Save As" (`eeschema/files-io.cpp:1423-1424`).
- Board: in `OpenProjectFiles` (`pcbnew/files.cpp:495`), and again after **every** board save (`pcbnew/files.cpp:1058-1059`, "in case it was a Save As").

Release:

- `EDA_DRAW_FRAME::LockFile` first resets the old lock (`common/eda_draw_frame.cpp:286`), so a new lock in the same frame releases the old one.
- `EDA_DRAW_FRAME::ReleaseFile` (`common/eda_draw_frame.cpp:275-279`) runs when the frame closes (`:195`), before a revert (`eeschema/tools/sch_editor_control.cpp:487`, `pcbnew/files.cpp:323`), on "new board" (`pcbnew/initpcb.cpp:57`), and from the board API (`pcbnew/api/api_handler_pcb.cpp:289`).
- The project lock goes when the `PROJECT` object goes (`SETTINGS_MANAGER::UnloadProject`, `common/settings/settings_manager.cpp:1111`), that is, when the user closes or changes the project, or when `kicad-cli` exits.
- Release removes the file only if the record still names this user and host (`include/lockfile.h:163-176`, `checkUserAndHost` at `:288-325`).

Consequence of the board save: each board save removes the board lock and creates it again. Between the two steps no board lock exists. The return value of that `LockFile` call is not checked (`pcbnew/files.cpp:1059`).

## 3. The lock file

- Name: `FILEEXT::LockFilePrefix` + name + `.` + ext + `.` + `FILEEXT::LockFileExtension` (`include/lockfile.h:53-55`), with prefix `~` and extension `lck` (`common/wildcards_and_files_ext.cpp:126-127`). Example: `~board.kicad_pcb.lck`.
- Place: the same directory as the locked file.
- Content: one line of compact JSON with no newline, keys `hostname` and `username` (`include/lockfile.h:86-92`), from `wxGetHostName()` and `wxGetUserId()`. Observed on 10.0.1: `{"hostname":"ultra","username":"jplocher"}` (42 bytes). On this Mac, Python `socket.gethostname()` and `getpass.getuser()` give the same values. `scutil --get LocalHostName` gives `ultra-130`, which is different.
- Creation order: KiCad creates the file, then writes the record (`include/lockfile.h:76, 92`). The test saw the file **empty** for a moment during a `kicad-cli` run (T1).

## 4. The mechanism

On `10.0.7` the lock is the file alone:

- Take: `wxFile::Open(…, wxFile::write_excl)` (`include/lockfile.h:76`). That is an exclusive create (`O_CREAT|O_EXCL` on POSIX). If the file exists, KiCad opens it to read, reads the record, and closes it (`:78-120`). It keeps no handle and no OS lock.
- Hold: nothing. The file on disk is the whole state.
- Take over ("override"): `wxFile::Open(…, wxFile::write)` truncates the existing file and writes this session's record (`include/lockfile.h:183-234`).
- Read-only directory: no lock, and the lock counts as valid (section 6).

The master mechanism in the #78 note (an OS lock held while KiCad runs) is **not** in `10.0.7`. It arrived on master in commit `9ededb57e9` "Reclaim crash-orphaned project locks on load" (2026-08-14). The `10.0` branch (`origin/10.0` at 2026-10-16) has no backport.

## 5. An existing lock

The decision is in `LOCKFILE` plus each caller. `Valid()` is true when this session holds the lock or when the directory is not writable. `IsLockedByMe()` compares the record with this user and host, and is also true when the record is empty or not valid JSON (`include/lockfile.h:236-244`).

Same user and host (for example, after a crash):

- Each caller checks `!Valid() && IsLockedByMe()`. Then, if `Pgm().SingleInstance()->IsAnotherRunning()` is false, KiCad takes the lock over **without a prompt** (`common/eda_draw_frame.cpp:290-297`, `pcbnew/files.cpp:497-505`, `kicad/kicad_manager_frame.cpp:936-943, 1254-1264`).
- `IsAnotherRunning` is a `wxSingleInstanceChecker` named `<program>-<major.minor>` (for example `kicad-10.0`) in `<temp>/org.kicad.kicad/instances/` (`common/pgm_base.cpp:348-394`, `common/paths.cpp:497-504`). The program name comes from `argv[0]`. So it sees another process of the same program only: the project manager does not see a stand-alone `pcbnew`, and no KiCad sees a non-KiCad process.
- If another instance runs, the user gets the same prompt as for another user, with this user's own name and host in it.

Another user or host:

- Project manager: "Project '<path>' is already open by '<user>' at '<host>'." (`kicad/kicad_manager_frame.cpp:948-951`).
- Schematic editor: "Schematic '<path>' is already open by '<user>' at '<host>'." (`eeschema/files-io.cpp:131-132`).
- Board editor: "PCB '<name>' is already open by '<user>' at '<host>'." (`pcbnew/files.cpp:516-519`).
- The dialog is `AskOverrideLock` (`common/confirm.cpp:42-61`): title "File Open Warning", extended text "Interleaved saves may produce very unexpected results.", buttons "Cancel" and "Open Anyway".
- An empty or broken record gives empty user and host names in the message, but `IsLockedByMe()` is true, so the same-user path applies first.

What "Open Anyway" does:

- Schematic or board: `OverrideLock()` writes this session's record into the existing file (`eeschema/files-io.cpp:137`, `pcbnew/files.cpp:524`). The editor opens read-write. When the first session closes, it does not remove the file, because the record no longer names it. If both sessions have the same user and host, the first one to close removes the file while the other still works.
- Project (project manager): `OverrideLock()` writes this session's record; the local `LOCKFILE` then goes out of scope and removes the file; `SETTINGS_MANAGER::LoadProject` creates a new lock (`kicad/kicad_manager_frame.cpp:953-961, 976`). The project sets `SetLockOverrideGranted(true)` (`:979-980`). After that, the schematic and board editors take over their own locks **without a prompt** (`eeschema/files-io.cpp:125-128`, `pcbnew/files.cpp:510-513`).
- "Cancel" on the project prompt stops the load (`kicad/kicad_manager_frame.cpp:953-954`). In `ProjectChanged`, "Cancel" keeps the project open with no lock and marks it "[Read Only]" (`:1274-1293`).
- A project that is read-only does not save its `.kicad_pro` (`common/settings/settings_manager.cpp:1242-1243`). The schematic and board editors do not check the project's read-only flag.

Crashed session (tested on 10.0.1, T6): after `kill -9` of `kicad-cli`, `~cpNode-IOX.kicad_pro.lck` stayed with the full record. A second `kicad-cli` run succeeded, did not remove it, and did not change it. The owner's Dropbox has orphans of this kind from January 2025 and April 2026 (section 9).

`kicad-cli` and an existing lock (tested on 10.0.1): with a foreign record (T2) or an empty file (T3), `sch export netlist` succeeded and left the file unchanged. `SETTINGS_MANAGER::LoadProject` then opens the project read-only without a prompt (`common/settings/settings_manager.cpp:1007-1010, 1080`).

## 6. Hard cases

- **Read-only directory**: `LOCKFILE` sees that the directory is not writable, sets `Valid()` true, creates nothing, and removes nothing (`include/lockfile.h:57-63`). KiCad opens the files read-write with no lock. Test T5 (10.0.1): `kicad-cli` ran and left no lock. A read-only `.kicad_pro` file in a writable directory still gets a lock, but the project is read-only (`settings_manager.cpp:1080`).
- **Removable path**: `10.0.7` has no special case. Master reclaims any lock that no process holds on a removable drive, whoever the owner is (commit `0d7f97ef10`; master `include/lockfile.h:96-97`, `KIPLATFORM::ENV::IsRemovablePath`).
- **Cloud-synced folder**:
  - `10.0.7` treats an empty or broken record as reclaimable, because a sync client can show the file before its content (`include/lockfile.h:102-116, 238-241`; commit `25002b8cc6`, 2026-06-01, not in 10.0.1).
  - The lock files sync. The owner's Dropbox has `~*.lck` files (section 9). A lock written on another computer carries that computer's host name, so the local KiCad prompts and does not reclaim it.
  - Exclusive create is local to each computer. Two computers can each create the file before the sync client sees the other. The sync client then keeps one file or makes a conflict copy. KiCad has no handling for this. (Not tested.)
- **Network shares** (not tested): exclusive create works on SMB and on NFSv3 and later. `10.0.7` has nothing more.

## 7. Taking part as a non-KiCad process

These are facts about what KiCad does. They are not a design.

### KiCad 10.0.7 honors a lock of another process when

- The file `~<name>.<ext>.lck` exists beside the target. KiCad reads it only by path. The same rule holds on macOS, Linux, and Windows. On Windows, `wxFile` opens with no share restriction, so KiCad can read the file while another process has it open.
- The record parses as JSON with string keys `username` and `hostname` (`include/lockfile.h:106-108`). A missing key or bad JSON counts as "mine" (reclaimable).
- The record does **not** equal KiCad's own `wxGetUserId()` and `wxGetHostName()`. If it does, KiCad takes the lock over without a prompt unless another process of the same KiCad program runs (section 5). A non-KiCad process that writes the real user and host is therefore not honored.
- Even then the user can press "Open Anyway", and after a project-level override the editors take over without asking.
- To take the lock, the process must use an exclusive create so that it does not write over a KiCad lock. KiCad itself writes the record after the create, so a reader can see an empty file for a moment.

Identity facts: `wxGetUserId()` is the login name (`getpwuid` on POSIX, `GetUserName` on Windows). `wxGetHostName()` gives the host name without the domain. On this Mac it equals Python `socket.gethostname()`. Other machines can differ (for example, a host name that includes a domain). Not checked on Linux or Windows.

### A non-KiCad process honors KiCad's lock on 10.0.7 when

- It treats the presence of `~<name>.<ext>.lck` as "KiCad may hold this file". The file alone cannot tell a live session from a crash orphan.
- KiCad's own liveness check for the same user and host is the single-instance checker in `<temp>/org.kicad.kicad/instances/`. On POSIX `wxSingleInstanceChecker` uses a lock file with a PID in that directory; on Windows it uses a named mutex. A process on another host has no liveness signal.
- It does not remove or rewrite a lock that it did not create. KiCad removes a lock at release only if the record names it.
- It takes the lock with an exclusive create, then reads back the record before it trusts the lock.

### On master, in addition

- KiCad holds an exclusive non-blocking OS lock on the lock file for as long as the lock lives (master `libs/kiplatform/include/kiplatform/io.h:70-159`):
  - macOS and Linux: `flock(fd, LOCK_EX | LOCK_NB)` on a descriptor opened `O_RDWR | O_CREAT | O_EXCL | O_CLOEXEC`, or `O_RDWR` if the file exists (master `libs/kiplatform/os/common/io.cpp:362-395`). `flock` locks do not interact with `fcntl`/`lockf` record locks on Linux or macOS, so a process must use `flock` (Python: `fcntl.flock`).
  - Windows: `CreateFileW` with `FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE`, then `LockFileEx(LOCKFILE_EXCLUSIVE_LOCK | LOCKFILE_FAIL_IMMEDIATELY)` on **one byte at offset `0x40000000`** (master `libs/kiplatform/os/windows/io.cpp:618-676`). The content before that offset stays readable.
- To be honored, a process must hold that OS lock. A lock file with no OS lock on it is free to master KiCad if the record names the same user and host, or if the path is removable (master `include/lockfile.h:96-101`).
- To honor KiCad's lock, a process can test without taking: open read-only, try the same lock non-blocking, and release at once. `EWOULDBLOCK` (POSIX) or `ERROR_LOCK_VIOLATION` (Windows) means a live holder (master `LOCKFILE::Inspect`, `include/lockfile.h:113-129`; `FILE_LOCK::OpenForInspect`, `common/io.cpp:398-416`, `windows/io.cpp:679-709`).
- If the filesystem cannot lock (state `UNSUPPORTED`), master falls back to the exclusive create alone (master `include/lockfile.h`, constructor, "Exclusive creation decides only where the filesystem cannot lock at all").
- Windows releases the locks of a dead process with some delay, so a lock can still read as held just after a crash (master `io.h:83-85`).
- Master writes and reads the record through the locked descriptor, and rewrites it in place (`ftruncate` and write, same inode), so a process must not replace the file by rename while the lock is held.

## 8. Version differences

### 10.0.1 (tested here) to 10.0.7

- `include/lockfile.h`: only the empty or broken record handling (commit `25002b8cc6`). In 10.0.1 a broken record throws, KiCad logs "Failed to access lock file", and `IsLockedByMe()` is false.
- `common/settings/settings_manager.cpp`: commit `93decc3c80` keeps the lock when the project file fails to parse (`:1080-1083`). Before it, a new project could warn "already open" by its own creator.
- In the editors and the project manager, the diff has no change on lines that touch the lock. The `kicad-cli` tests (T1–T6) do not depend on these changes, except T3: on 10.0.1 an empty lock takes the "Failed to access lock file" path; on 10.0.7 it is "mine". Both leave the file alone in `kicad-cli`.

### 10.0.7 to master

- Mechanism: file only versus file plus OS lock (section 4 and 7).
- Record: master adds `"token"`, a 128-bit random hex value (master `include/lockfile.h:243-273`). Release removes the file only if the token still matches (`stillOwnLock`, `:327-350`), not the user and host.
- Crash orphans: master reclaims any lock that no process holds when the record names this user and host, with no single-instance check. The `IsAnotherRunning` calls are gone from `EDA_DRAW_FRAME::LockFile` (master `common/eda_draw_frame.cpp:276-287`) and `pcbnew/files.cpp`.
- Removable drives: master reclaims a free lock of any owner.
- Project manager: master inspects without creating (`LOCKFILE::Inspect`, master `kicad/kicad_manager_frame.cpp:929-950`), and a non-active project load only inspects (master `common/settings/settings_manager.cpp:1028-1029`).
- "Open Anyway": master `OverrideLock()` claims through the held descriptor and returns `Valid()` (master `include/lockfile.h:188-198`).

Compatibility of the record: `10.0.7` reads a master record (it ignores `token`). Master reads a `10.0.7` record (`token` empty).

Mixed versions on one host: master sees a lock that a live `10.0.7` session holds as free, because `10.0.7` holds no OS lock. If the record names the same user and host, master takes it over without a prompt. (From the source; not tested.)

Must the package tell the versions apart? The file name and record are the same, so a reader can use one parser. Liveness differs: an OS-lock probe answers on master and says nothing on `10.0.7`. A writer that holds only a file is honored by `10.0.7` (with a foreign identity) but not by master; a writer that holds the OS lock and a file is honored by both under the identity rules above. The installed KiCad version can be read with `kicad-cli --version` (ADR 0007 machinery), but several KiCad versions can use one project.

## 9. `Project.is_locked`

The package (`src/kicad_primitives/projects.py:608-633`) reports true when a `~<file>.lck` exists for the project file, any root sheet file, the board, or **any** sheet file of the hierarchy.

On `10.0.7`:

- Presence is the signal that KiCad itself uses to decide "a lock exists". In that sense the answer is correct.
- Presence does not prove a live session. Crash orphans stay until the same user on the same host opens the project in KiCad (T6). In the owner's Dropbox, a read-only search found `~*.lck` files dated 2025-01-31 (`LightDimmer-v1B`) and 2026-04-18 (`Obsolete/cpNode-Xiao-80x70`), which are very likely orphans, and current ones for `SPCoast` while a KiCad process ran. `is_locked` is true for all of them.
- `kicad-cli` makes `is_locked` true for the time it runs on the real project. The package's own `netlist()`, `erc()`, and `export_svgs()` run `kicad-cli` on a staged copy, so they lock the copy, not the project.
- The candidate set is wider than KiCad's. KiCad never locks a child sheet file in a project session, and it locks `<name>.kicad_sch` rather than each `top_level_sheets` entry. A lock on a child sheet file exists only when a user opened that file alone, so checking it is not wrong, but it is not a project lock.
- A read-only directory has no lock while KiCad edits; `is_locked` is false, which matches KiCad.
- An empty lock file is "present" to the package and "reclaimable" to KiCad.

On master:

- Presence is not the right test. KiCad decides by the OS lock: a file that no process holds is free to the same user and host, and to anyone on a removable path. `is_locked` reports true for those files.

## Open risks

- **Tests ran on 10.0.1, not 10.0.7.** The GUI was not run. GUI facts come from the source only.
- **Identity collision.** On `10.0.7` a lock written with the real user and host is treated as KiCad's own crashed session and taken over without a prompt. On master the same is true unless the OS lock is held.
- **Host name mismatch.** A Python reader can get a host name that differs from `wxGetHostName()` on some machines. Not checked on Linux or Windows.
- **Empty-file window.** KiCad creates the lock file, then writes it. A reader can see an empty file. `10.0.7` treats an empty file as reclaimable.
- **Board save gap.** Each board save in `10.0.7` removes and recreates the board lock.
- **Cloud sync.** Lock files sync between computers. Exclusive create is not atomic across computers. Orphans from one computer show as another host's lock on the next.
- **Mixed versions.** A master KiCad can take over a live `10.0.7` lock of the same user and host.
- **Windows crash delay** (master only): a dead holder's OS lock can read as held for a short time.
- **Advisory only.** Every KiCad path has "Open Anyway". A lock prevents surprise, not access.

## Test log (kicad-cli 10.0.1, macOS, `/tmp/lck88/work`)

- T1, no lock present, `sch export netlist`: rc 0. During the run the poller saw `~cpNode-IOX.kicad_pro.lck`, first empty, then `{"hostname":"ultra","username":"jplocher"}`. After exit: no lock file.
- T2, foreign record present: rc 0. File unchanged after exit.
- T3, empty lock file present: rc 0. File unchanged (size 0).
- T4, board: skipped; the fixture has no board.
- T5, directory not writable: rc 0. No lock file seen.
- T6, `kill -9` during the run: lock file stayed with the full record. A second run: rc 0, file still present and unchanged.
