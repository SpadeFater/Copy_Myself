from __future__ import annotations

import sys
from pathlib import Path


def module_command(module: str, frozen_executable: str | tuple[str, ...]) -> tuple[str, list[str]]:
    """Return a source-mode Python module command or a frozen sibling executable."""
    if getattr(sys, "frozen", False):
        executable = Path(sys.executable)
        names = (frozen_executable,) if isinstance(frozen_executable, str) else frozen_executable
        candidates = tuple(
            candidate
            for name in names
            for candidate in (executable.with_name(name), executable.parent.parent / name)
        )
        for candidate in candidates:
            if candidate.is_file():
                return str(candidate), []
        return str(candidates[0]), []
    return sys.executable, ["-m", module]
