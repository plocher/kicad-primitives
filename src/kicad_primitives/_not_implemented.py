"""Explicit not-implemented errors: the shape is complete, the gap is visible.

Public modules re-export these classes; this module is private.
"""

from __future__ import annotations


class OperationNotImplementedError(NotImplementedError):
    """This operation exists in the surface but has no implementation yet.

    It is raised before any disk access, so nothing was read or written.
    """


class FileKindNotImplementedError(OperationNotImplementedError):
    """This KiCad file kind has no loader yet; nothing was read or written."""
