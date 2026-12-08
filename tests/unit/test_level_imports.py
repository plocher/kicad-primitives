"""Level 1 is built from public level-0 names (owner, PR #101 review)."""

import ast
import unittest
from pathlib import Path

import kicad_primitives

PACKAGE = Path(kicad_primitives.__file__).parent

# Known debt for #93: the ERC context keeps its own private table walk.
LEVEL_ONE_MODULES = ("kicad.py",)


class LevelOneImportTests(unittest.TestCase):
    def test_level_one_imports_only_public_package_names(self) -> None:
        for module in LEVEL_ONE_MODULES:
            tree = ast.parse((PACKAGE / module).read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if not isinstance(node, ast.ImportFrom) or node.level == 0:
                    continue
                parts = (node.module or "").split(".")
                names = [alias.name for alias in node.names]
                with self.subTest(module=module, source=node.module, names=names):
                    self.assertFalse(any(p.startswith("_") for p in parts if p))
                    self.assertFalse(any(n.startswith("_") for n in names))


if __name__ == "__main__":
    unittest.main()
