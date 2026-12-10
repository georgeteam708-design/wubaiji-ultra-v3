"""Shared type alias for legacy curated effect catalog entries."""

from __future__ import annotations

CuratedEntry = tuple[
    str,
    str,
    str,
    str,
    str,
    str,
    tuple[str, ...],
    str,
    tuple[str, ...],
    int,
]

__all__ = ["CuratedEntry"]
