# Settings: the configuration directory, the KiCad version, and `kicad_common.json`

## Scope

`kicad_primitives.settings` has the level-0 building blocks ([ADR 0010](adr/0010-load-save-locks-and-three-levels.md) D3) for the configuration directory, and the `kicad_common.json` model:

- `config_home_hint()`, `default_config_base()`, `versioned_config_dirs(base)`, `kicad_cli_version(kicad_cli=None, *, use_cache=True)`, and the constant `TARGET_KICAD_VERSION`. Each does one job.
- `Settings` is the model of one `kicad_common.json` file: path variables and plain settings data.

`kicad_primitives.kicad` has the level-1 combination (ADR 0010 D4): `kicad_version(...)` and `config_dir(...)` apply KiCad's rules to the level-0 pieces.

Only `kicad_cli_version()` runs KiCad; running `kicad-cli --version` is its stated job. Level-1 calls may call it (ADR 0010 D2: ADR 0009's rule applies to level 0). No other call here reads a file, except `Settings.load(path)`, which reads one file.
This module reads no library table and no project. Library tables: [tables.md](tables.md). Project files: [projects.md](projects.md).
The package remains pre-alpha (`0.0.0` informational).

## Surface (ADR 0006 A)

- **Supported, level 0:** `config_home_hint()`; `default_config_base()`; `versioned_config_dirs(base)` and its `ConfigDirInfo` records; `kicad_cli_version(kicad_cli=None, *, use_cache=True)`; `TARGET_KICAD_VERSION`; `Settings.load(path)`; `Settings.empty(path)`; `path`, `path_variables`, `auto_backup`, and `data`.
- **Supported, level 1:** `kicad_primitives.kicad.kicad_version(version=None, *, kicad_cli=None, use_cache=True)` and `kicad_primitives.kicad.config_dir(version=None, *, kicad_cli=None, use_cache=True)`.
- **Defined, explicit failure:** a missing file (`FileNotFoundError`); a file that is not UTF-8 JSON with an object at the root (`InvalidSettingsError`); `save()` and `save_as(path)`, which exist and raise `OperationNotImplementedError` before they touch the disk (owner, 2026-12-08). The model has no edit operations yet.
- **Level 1:** the `KiCad` root (`KiCad.begin`, `KiCad.load`) joins the settings with the global tables ([kicad.md](kicad.md)).

## The configuration directory: level-0 pieces

```python
from kicad_primitives.settings import (
    TARGET_KICAD_VERSION,
    config_home_hint,
    default_config_base,
    kicad_cli_version,
    versioned_config_dirs,
)

hint = config_home_hint()              # KICAD_CONFIG_HOME as a Path, or None
base = default_config_base()           # the platform directory, for example ~/Library/Preferences/kicad
for info in versioned_config_dirs(base):   # newest version first
    print(info.version, info.path, info.modified,
          info.has_sym_lib_table, info.has_fp_lib_table, info.has_kicad_common)
version = kicad_cli_version()          # "10.0": runs kicad-cli --version, cached per process
version = kicad_cli_version(use_cache=False)   # runs it again and stores the fresh result
print(TARGET_KICAD_VERSION)            # "10.0"
```

- `config_home_hint()` reads `KICAD_CONFIG_HOME` from the process environment. An empty value counts as not set.
- `default_config_base()` is macOS `~/Library/Preferences/kicad`, Linux `$XDG_CONFIG_HOME/kicad` (else `~/.config/kicad`), or Windows `%APPDATA%\kicad`.
- `versioned_config_dirs(base)` lists the directories under `base` whose whole name is `major.minor`, newest version first. Each `ConfigDirInfo` (a frozen dataclass) has `version`, `path`, `modified` (the directory's `st_mtime`), and `has_sym_lib_table`, `has_fp_lib_table`, `has_kicad_common`. A missing `base` gives `()`. The list picks nothing and is not cached. A client that wants another rule builds it from the list, for example the newest directory that has tables: `next(i for i in versioned_config_dirs(base) if i.has_sym_lib_table)`.
- `kicad_cli_version(kicad_cli=None, *, use_cache=True)` runs `kicad-cli --version` and returns `major.minor` from the first line (`10.0.1` gives `10.0`; a nightly `10.99.0-…` gives `10.99`). It finds `kicad-cli` by the private ADR 0007 order: the explicit path, `KICAD_CLI`, the platform defaults, then `PATH`. The result is cached per process for each resolved executable. `use_cache=False` runs it again and stores the fresh result. Failures are not cached.

These calls read no file and create nothing, except that `kicad_cli_version()` runs KiCad, and KiCad can write its own configuration files when it starts.

## The configuration directory: level 1

```python
from kicad_primitives.kicad import config_dir, kicad_version

config = config_dir()                   # may run kicad-cli --version (cached)
config = config_dir("10.0")             # explicit version: runs nothing
```

`kicad_version()` chooses the version in this order (owner, 2026-12-08):

1. An explicit `version` argument (`major.minor`) wins and runs nothing. Use it in tests and on machines with no KiCad.
2. A: the installed KiCad's version, from `kicad_cli_version(kicad_cli, use_cache=use_cache)`. When nothing is configured (no `kicad_cli` argument and no `KICAD_CLI`) and discovery finds no `kicad-cli`, it goes to the next step. A configured `kicad-cli` that is not usable raises `KicadCliConfigError`. A `kicad-cli` that fails or prints no version raises `KicadVersionError`.
3. C: the newest `versioned_config_dirs()` entry under the config base, with tables or not, as KiCad 10 does.
4. B: `TARGET_KICAD_VERSION`.

`config_dir()` is the config base plus that version directory, as KiCad does (`CalculateUserSettingsPath`). The config base is `KICAD_CONFIG_HOME` when set, else `default_config_base()`. For example, `KICAD_CONFIG_HOME=/tmp/kc` gives `/tmp/kc/10.0`.

The call creates nothing. A test or a converter that must not depend on the machine passes its own directory, an explicit `version`, or a stand-in `kicad_cli`.

Caller: `KiCad.load()` without `config_home` uses the full order ([kicad.md](kicad.md)). ERC and project save-as do not call it: they use the model's library context, the root's when the project is in one (#93; [projects.md](projects.md)).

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

## Errors

- `KicadCliNotFoundError` (a `RuntimeError`): `kicad_cli_version()` found no `kicad-cli`, and nothing was configured. The level-1 calls catch it and go to the next step.
- `KicadCliConfigError` (a `KicadCliNotFoundError`): the explicit `kicad_cli` or `KICAD_CLI` is set but is not a usable executable. The level-1 calls do not catch it.
- `KicadVersionError` (a `RuntimeError`): `kicad-cli` was found, but it failed or printed no `major.minor` version. The level-1 calls do not guess around it.
- `ValueError`: an explicit `version` that is not `major.minor`.
- `InvalidSettingsError` (a `ValueError`): the file is not UTF-8 JSON, or its root is not a JSON object.
- `OperationNotImplementedError` (a `NotImplementedError`): `save()` and `save_as()`. `FileKindNotImplementedError` of the placeholders is a subclass, so one `except OperationNotImplementedError` catches both kinds of gap.
- `FileNotFoundError` and other `OSError` subclasses: the file is missing or cannot be read.

## Tests

Gates for the level-0 pieces, `Settings`, and the empty model are in `tests/functional/test_level0_files.py`. Gates for `kicad_version()` and `config_dir()` are in `tests/functional/test_kicad_root.py`. They use a stand-in `kicad-cli` script or a missing path, so the suite needs no KiCad.
`tests/unit/test_one_reader.py` proves that `KiCad.load` reads `kicad_common.json` through `Settings`, that the table code reads no settings, and that ERC reads no configuration file.

```bash
uv run python -m unittest discover -s tests -q
```
