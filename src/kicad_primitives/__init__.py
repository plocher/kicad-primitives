"""kicad_primitives — shared KiCad project and library services.

Package identity is locked in docs/PACKAGE_IDENTITY.md and ADRs 0001/0003.
Public services today: symbols, footprints, projects, schematics (placed-symbol
read), pcbs (board read, DRC, gerber and drill exports), library tables/resolution, settings (config directory and
``kicad_common.json``), locks (KiCad's lock files and the project lock), and
netlist exchange parse/obtain. File kinds with no
loader yet have placeholders. Other functional areas remain unimplemented;
this package is pre-alpha.
"""

from __future__ import annotations

__version__ = "0.0.0"
__all__: list[str] = ["__version__"]
