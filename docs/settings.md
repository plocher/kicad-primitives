# Settings: the configuration directory and `kicad_common.json`

## Scope

`kicad_primitives.settings` has two level-0 building blocks ([ADR 0010](adr/0010-load-save-locks-and-three-levels.md) D3):

- `find_config_dir()` finds the KiCad configuration directory.
- `Settings` is the model of one `kicad_common.json` file: path variables and plain settings data.

Each call does one job. `find_config_dir()` reads no file. `Settings.load(path)` reads one file and nothing else.
This module reads no library table and no project. Library tables: [tables.md](tables.md). Project files: [projects.md](projects.md).
The package remains pre-alpha (`0.0.0` informational).

## Surface (ADR 0006 A)

- **Supported:** `find_config_dir()`; `Settings.load(path)`; `Settings.empty(path)`; `path`, `path_variables`, `auto_backup`, and `data`.
- **Defined, explicit failure:** a missing file (`FileNotFoundError`); a file that is not UTF-8 JSON with an object at the root (`InvalidSettingsError`); `save()` and `save_as(path)`, which exist and raise `OperationNotImplementedError` before they touch the disk (owner, 2026-12-08). The model has no edit operations yet.
- **Later work:** the `KiCad` root (`KiCad.begin`, `KiCad.load`) joins the settings with the global tables (#92).

## Find the configuration directory

```python
from kicad_primitives.settings import find_config_dir

config_dir = find_config_dir()
```

The order is:

1. `KICAD_CONFIG_HOME` from the process environment, used as the directory itself.
2. The first platform candidate that holds a `sym-lib-table` or an `fp-lib-table`. The candidates are the `10.0`, `9.0`, and `8.0` directories, then the unversioned directory, under macOS `~/Library/Preferences/kicad`, Linux `~/.config/kicad`, or Windows `%APPDATA%\kicad`.
3. The `10.0` candidate, also when it does not exist.

The call creates nothing. A test or a converter that must not depend on the machine passes its own directory and does not call `find_config_dir()`.

## Load

```python
from kicad_primitives.settings import Settings

settings = Settings.load(config_dir / "kicad_common.json")
settings = Settings.empty(config_dir / "kicad_common.json")   # no file needed
```

Every `load(path)` reads the file again and returns a new, independent model.
`empty(path)` makes a model with no data. It reads and writes nothing. Use it when the file does not exist, for example on a test machine with no KiCad configuration.

## Use

```python
print(dict(settings.path_variables))   # environment.vars
backup = settings.auto_backup
print(backup.enabled, backup.format, backup.location, backup.limit_total_size)
data = settings.data                    # a deep copy of the whole JSON object
```

- `path_variables` is a read-only `str`→`str` map of `environment.vars`. Entries that are not string pairs are skipped. A missing or invalid block gives an empty map.
- `auto_backup` is an `AutoBackup` value with four fields. Each field holds the value as the file holds it, or `None` when the key is absent or has the wrong JSON type:
  - `enabled`: `bool`.
  - `format`: KiCad's integer. `0` is incremental (Git-based local history), `1` is ZIP archives.
  - `location`: KiCad's integer. `0` is the project directory, `1` is the user directory.
  - `limit_total_size`: `int`, in bytes.
  KiCad 10.0 files can have no `format` and no `location` keys; KiCad's later settings schema adds them. The model does not invent defaults.
- `data` returns a deep copy of the whole JSON object. A change to the copy changes nothing in the model.

## Save

```python
from kicad_primitives.settings import OperationNotImplementedError

try:
    settings.save()
except OperationNotImplementedError as exc:
    print(exc)
```

`save()` and `save_as(path)` are part of the model's shape (ADR 0010: every file is a load and save model), but they have no implementation yet. Each raises `OperationNotImplementedError` (a `NotImplementedError`) before it reads or writes anything. A client sees the gap at once.

## Limits

- No edit operations, and `save()` and `save_as()` raise (see Save).
- Path variables here are only the file's `environment.vars`. The merge with project variables and the process environment for library resolution is in [tables.md](tables.md#path-variables).
- `find_config_dir()` uses `KICAD_CONFIG_HOME` as the directory itself. KiCad appends its version directory (for example `KICAD_CONFIG_HOME/10.0`). This difference is a known defect for a later ticket.

## Errors

- `InvalidSettingsError` (a `ValueError`): the file is not UTF-8 JSON, or its root is not a JSON object.
- `OperationNotImplementedError` (a `NotImplementedError`): `save()` and `save_as()`. `FileKindNotImplementedError` of the placeholders is a subclass, so one `except OperationNotImplementedError` catches both kinds of gap.
- `FileNotFoundError` and other `OSError` subclasses: the file is missing or cannot be read.

## Tests

Gates for `find_config_dir`, `Settings`, and the empty model are in `tests/functional/test_level0_files.py`.
`tests/unit/test_one_reader.py` proves that the table and ERC code read `kicad_common.json` through `Settings`.

```bash
uv run python -m unittest discover -s tests -q
```
