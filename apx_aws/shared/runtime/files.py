"""The repository's files, read through the context or from disk."""

from __future__ import annotations

from pathlib import Path
from typing import Protocol


class Files(Protocol):
    def exists(self, path: str) -> bool: ...

    def read_text(self, path: str) -> str | None: ...


class Disk:
    """The files under a directory, for a context from before `ctx.files`."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def exists(self, path: str) -> bool:
        return (self.root / path).exists()

    def read_text(self, path: str) -> str | None:
        file = self.root / path

        return (
            file.read_text(encoding="utf-8", errors="replace")
            if file.is_file()
            else None
        )
