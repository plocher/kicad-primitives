"""Level 1 is built from public level-0 names and calls (owner, PR #101 review)."""

import ast
import unittest
from pathlib import Path

import kicad_primitives

PACKAGE = Path(kicad_primitives.__file__).parent
LEVEL_ONE_MODULES = ("kicad.py",)


def _tree(module: str) -> ast.Module:
    return ast.parse((PACKAGE / module).read_text(encoding="utf-8"))


class LevelOneImportTests(unittest.TestCase):
    def test_level_one_imports_only_public_package_names(self) -> None:
        for module in LEVEL_ONE_MODULES:
            for node in ast.walk(_tree(module)):
                if not isinstance(node, ast.ImportFrom) or node.level == 0:
                    continue
                parts = (node.module or "").split(".")
                names = [alias.name for alias in node.names]
                with self.subTest(module=module, source=node.module, names=names):
                    self.assertFalse(any(p.startswith("_") for p in parts if p))
                    self.assertFalse(any(n.startswith("_") for n in names))

    def test_level_one_touches_no_private_attribute_of_another_object(self) -> None:
        # Only self and cls may reach a private attribute; a level-0 model's
        # private state is never read or set from level 1.
        for module in LEVEL_ONE_MODULES:
            for node in ast.walk(_tree(module)):
                if not isinstance(node, ast.Attribute):
                    continue
                private = node.attr.startswith("_") and not node.attr.startswith("__")
                own = isinstance(node.value, ast.Name) and node.value.id in (
                    "self",
                    "cls",
                )
                with self.subTest(module=module, line=node.lineno, attr=node.attr):
                    self.assertFalse(private and not own, ast.unparse(node))


if __name__ == "__main__":
    unittest.main()
