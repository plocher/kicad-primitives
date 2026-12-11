"""Strict JSON intake shared by the ERC and DRC report readers.

Every helper raises the caller's acquisition error, so a malformed report is
an acquisition failure and never a synthetic finding.
"""

from __future__ import annotations

import json
from math import isfinite
from typing import NoReturn, cast


class ReportReader:
    """Typed accessors for one report kind; *error* is raised on any mismatch."""

    def __init__(self, error: type[Exception], label: str) -> None:
        self._error = error
        self._label = label

    def load(self, raw: bytes) -> object:
        """Parse *raw*; duplicate keys and NaN or infinity constants are refused."""

        def pairs(items: list[tuple[str, object]]) -> dict[str, object]:
            result: dict[str, object] = {}
            for key, value in items:
                if key in result:
                    raise self._error(f"Ambiguous {self._label} JSON key: {key}")
                result[key] = value
            return result

        def constant(value: str) -> NoReturn:
            raise self._error(f"Invalid {self._label} JSON constant: {value}")

        try:
            return json.loads(raw, object_pairs_hook=pairs, parse_constant=constant)
        except (UnicodeError, json.JSONDecodeError) as exc:
            raise self._error(f"{self._label} report is malformed: {exc}") from exc

    def mapping(self, value: object) -> dict[str, object]:
        """*value* as a JSON object with string keys."""
        if not isinstance(value, dict) or any(not isinstance(k, str) for k in value):
            raise self._error(f"Expected an {self._label} JSON object")
        return cast(dict[str, object], value)

    def array(self, value: object) -> list[object]:
        """*value* as a JSON array."""
        if not isinstance(value, list):
            raise self._error(f"Expected an {self._label} JSON array")
        return cast(list[object], value)

    def string(self, value: object) -> str:
        """*value* as a JSON string."""
        if not isinstance(value, str):
            raise self._error(f"Expected an {self._label} JSON string")
        return value

    def number(self, value: object) -> float:
        """*value* as a finite JSON number (not a boolean)."""
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise self._error(f"Expected finite numeric {self._label} coordinates")
        try:
            number = float(value)
        except OverflowError as exc:
            raise self._error(
                f"{self._label} coordinate is outside finite numeric range"
            ) from exc
        if not isfinite(number):
            raise self._error(f"Expected finite numeric {self._label} coordinates")
        return number
