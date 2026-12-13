# Level-0 edit audit beside untyped areas (2026-12-12)

Ticket: [#113](https://github.com/plocher/kicad-primitives/issues/113) (map #1).
KiCad: 10.0.1 (`kicad-cli` 10.0.1).

## Question

Can a shipped level-0 edit corrupt content that the package reads as opaque, for example a bus with labels?

## Result

No. No edit changed a byte outside its scope. In every edit, KiCad's own re-save of the edited file equals KiCad's re-save of the original outside the scope. KiCad loads every edited file. Each schematic edit keeps the KiCad netlist connections the same. No defect was found, so this PR changes no package code.

## Method

1. **Fixtures with untyped content.** All are real KiCad files, or files that KiCad 10.0.1 saved. The provenance and hashes are in `tests/fixtures/*/untyped-areas/PROVENANCE.txt` and `tests/fixtures/footprints/AUDIT-PROVENANCE.txt`.
   - Schematic (`schematics/untyped-areas`): the owner's cpNode-expander-23017 design. It has a bus, 32 bus entries, member labels, a bus-alias label (the alias is in the `.kicad_pro`, as in KiCad 10), a net-class flag, a net class and pattern in the project, a rule area, a text box, a table, top-level shapes (polyline, rectangle, circle, arc), and an embedded worksheet file.
   - Symbol library (`audit.kicad_sym`): owner SPCoast symbols and KiCad stock symbols, with `extends`, jumper pin groups, pin alternates, multi-unit bodies, and body text.
   - Footprints (`footprints/Audit.pretty`): zone, 3D model, net tie, group, text box, and private layers.
   - Table (`tables/untyped-areas`): a nested `Table` row, a `(disabled)` row, and a `(hidden)` row.
   - Board (`pcbs/untyped-areas`): stack-up, tracks, vias, zones, and inline nets.
2. **Byte gate, no KiCad** (`tests/functional/test_level0_edit_audit.py`). Each case makes one edit. The output must start with the original text before the scope and end with the original text after it. For multi-node scopes, every top-level node outside the scope must be byte-identical and in the same order. The untyped schematic nodes are compared one by one.
3. **Native gate, opt-in** (`tests/verify_level0_edit_audit.py --kicad-cli …`; 32 checks, all pass). For schematic edits: KiCad netlist before and after. For every edited file: `kicad-cli … upgrade --force` loads it, and its re-save equals the re-save of the original outside the scope.

## Edits and their scope

The scope is the set of nodes an edit may change. Everything else stays byte-identical.

### `SheetFile` (level 0)

| Edit | Scope | Evidence |
| --- | --- | --- |
| `PlacedSymbol.set_attribute` (update) | the value atom of one `(property …)` in one placed `(symbol …)` | byte gate; netlist `before == after`; KiCad re-save equal outside the symbol |
| `PlacedSymbol.set_attribute` (create) | one new hidden `(property …)` after the last property of that symbol | same |
| `PlacedSymbol.delete_attribute` | one `(property …)` and its leading separator, in that symbol | same |
| `EmbeddedSymbol.update_from_library` | one `lib_symbols` entry: the library definition, renamed to the embedded identity | byte gate (placements, buses, labels, and the other untyped nodes unchanged); netlist connections unchanged; KiCad re-save equal outside `lib_symbols`; the new entry's tokens equal KiCad's re-save of it |
| `save()` with no edit | none | the sheet and `.kicad_pro` keep every byte (`SheetFile.save`, `Project.save`) |
| `add_wire`, `add_junction`, `add_no_connect`, `add_label`, `add_global_label`, `add_hierarchical_label` (#120, added 2026-12-13) | one new top-level node at KiCad's save position (type, then UUID) | byte gate; netlist `before == after` for an add in empty space; KiCad re-save equal outside the new node; tokens equal KiCad's re-save (`verify_kicad_tokens.py`) |
| `Wire.move_end`, `Label.move` (and the global and hierarchical labels) (#120) | the coordinate atoms of one item; for a label also its fields' `at` | byte gate; KiCad re-save equal outside the item; the electrical effect is checked in `verify_wire_label_edits.py` |
| `remove()` on a wire, label, junction, or no-connect (#120) | one top-level node and its leading separator | same |

`update_from_library` outcomes on the fixture (`audit.kicad_sym` as the library):

- Changed, connections equal, 0 pin-type changes: `Device:C_Polarized_US`, `SPCoast:C`, `SPCoast:LED`, `SPCoast:MCP23017_SO`, `SPCoast:R`, `power:GND`.
- Refused before any change: `Display_Character:D1X8K-14BL` (inherited symbol), `Jumper:SolderJumper_2_Bridged` (pin geometry), `SPCoast:MOSFET-P_AO4443` (pin added).

A probe against the owner's full libraries (the real SPCoast library and the KiCad 10.0.1 stock libraries, all 24 embedded symbols) gave the same picture. 21 swaps changed the cache and kept every connection. `SPCoast:Conn_DC-POWER` changed three pin electrical types (`power_out`/`output` to `passive`). That is the documented type correction: `Netlist` equality then reports a difference, as ADR 0011 D9 intends, and the connections stay equal.

#### Pin-move cases (for #84)

The swap refuses every pin change that could disconnect a wire or label, before it changes anything:

- **Pin moved.** `Jumper:SolderJumper_2_Bridged`: the KiCad 10.0.1 stock pins moved from x = ±3.81 (length 2.54) to x = ±5.08 (length 3.81). The pin `at` is the connection point, so the 16 placed jumpers would lose their wires. Refused: "Pin names, geometry, visibility, alternates and opaque pin content must stay unchanged".
- **Pin added or removed.** `SPCoast:MOSFET-P_AO4443`: the library adds pin 9. Refused: "Pin addition/removal or unit/style changes are unsupported".
- **Inherited symbol.** `Display_Character:D1X8K-14BL` extends `D168K`. Refused: "Inherited restore is not implemented".

So today the swap cannot move a pin. The pin-change report, the point queries, and the repair edits of #84 are what will make these cases possible.

### `SymbolLibrary` (level 0)

| Edit | Scope |
| --- | --- |
| `Symbol.set_attribute`, `add_attribute` (also private), `delete_attribute` | one `(property …)` in one top-level symbol |
| `SymbolPin.set`, `SymbolBody.add_pin`, `SymbolPin.delete` | one `(pin …)` in one body |
| `SymbolRectangle.set`, `SymbolBody.add_rectangle`, `SymbolRectangle.delete` | one `(rectangle …)` in one body |
| `SymbolText.set`, `SymbolBody.add_text`, `SymbolText.delete` | one `(text …)` in one body |
| `Symbol.ensure_body` | one new body in one symbol |
| `create_symbol`, `copy_symbol`, `copy_symbol_from` | one new top-level symbol |
| `delete_symbol` | one top-level symbol |
| `rename_symbol` | the renamed symbol (name and body names) and the `extends` of its children in the library |

Evidence: byte gate for every edit above; KiCad loads the result and its re-save is equal outside the scope (13 edits in the native gate).

### `Footprint` (level 0)

| Edit | Scope |
| --- | --- |
| `set_attribute` (update) | the value atom of one `(property …)` |
| `set_attribute` (create), `add_attribute` | one new `(property …)` after the last property |
| `delete_attribute` | one `(property …)` and its leading separator |
| `rename` | the name atom and a `Value` equal to the old name |

Evidence: byte gate on five footprints; zones, models, groups, net ties, text boxes, and private layers unchanged; KiCad loads the set, add, and delete results, and each re-save is equal outside the properties.

### `FootprintLibrary` (level 0, directory operations)

| Edit | Scope |
| --- | --- |
| `rename` | the old file goes; the new file has the `Footprint.rename` content |
| `delete` | one file |

Evidence: the other files in the directory keep every byte.

### `LibraryTable` (level 0)

| Edit | Scope |
| --- | --- |
| `TableEntry.rename`, `TableEntry.set_uri` | one atom in one `(lib …)` row; the row flags stay |
| `TableEntry.delete` | one `(lib …)` row and its leading separator |
| `add_entry` | one new row after the last row |

Evidence: byte gate. KiCad has no table command, so there is no native load check.

### `Board` (level 0)

The board has no edit operations. `save()` and `save_as()` keep every byte, and KiCad loads the saved file.

## Observations (not defects)

- **Indentation of a swapped cache entry.** `update_from_library` copies the library block unchanged, so it keeps library indentation. KiCad writes that block one tab deeper. The tokens are identical, so the ADR 0003 part-1 gate passes. This is deliberate: `test_crlf_quoted_multiline_and_unknown_payload_are_not_reindented` keeps multi-line quoted text intact. KiCad's next save fixes the whitespace.
- **Save-as and symbolic links.** `save_as` refuses a destination when any parent directory is a symbolic link. On macOS, `/tmp` and `/var` are links, so a save-as into a temporary directory fails unless the path is resolved first. This is existing save-as policy, not an edit defect. The test resolves the path.

## Out of scope

New edits, typed reads of the untyped areas, and the #84 tools.
