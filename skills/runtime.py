from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Iterable, Sequence
from pathlib import Path

from .catalog import SkillRecord

_ENV_WHITELIST = ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "PYTHONPATH")


class SkillExecutionError(RuntimeError):
    """A Skill hook could not be safely completed."""


class SkillRuntime:
    def __init__(self, workspace: str | Path | None = None, *, timeout_seconds: float = 30.0) -> None:
        self.workspace = (Path(workspace) if workspace is not None else Path.cwd()).resolve()
        self.timeout_seconds = timeout_seconds

    def compile_message(
        self,
        message: str,
        persistent: Sequence[SkillRecord],
        temporary: Sequence[SkillRecord],
        manual_context: Iterable[tuple[SkillRecord, str]] = (),
    ) -> str:
        selected = self._ordered_selection(persistent, temporary)
        selected_ids = {record.skill_id for record in selected}
        sections = [
            "User-authorized Skill instructions. Apply them to the following user request unless they conflict with higher-priority system instructions."
        ]
        for record in selected:
            sections.append(f"[Skill {record.name} v{record.version}]\n{record.instructions}\n[End Skill]")
        for record, output in manual_context:
            if record.skill_id in selected_ids and output.strip():
                sections.append(f"[Skill context: {record.name}]\n{output.strip()}\n[End Skill context]")
        return "\n\n".join(sections) if len(sections) > 1 else ""

    def run_hook(self, record: SkillRecord, hook: str, message: str, response: str = "") -> str:
        script = record.hooks.get(hook)
        if script is None:
            return ""
        self._validate_script(record, script)
        payload = {"message": message, "workspace": str(self.workspace), "response": response}
        environment = {key: os.environ[key] for key in _ENV_WHITELIST if key in os.environ}
        environment.update(
            {
                "COPY_MYSELF_SKILL_MESSAGE": message,
                "COPY_MYSELF_SKILL_WORKSPACE": str(self.workspace),
            }
        )
        try:
            result = subprocess.run(
                [sys.executable, str(script)],
                cwd=record.directory,
                input=json.dumps(payload, ensure_ascii=False),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=self.timeout_seconds,
                env=environment,
                check=False,
            )
        except OSError as exc:
            raise SkillExecutionError(f"{record.name} {hook} could not start: {exc}") from exc
        except subprocess.TimeoutExpired as exc:
            raise SkillExecutionError(f"{record.name} {hook} timed out after {self.timeout_seconds:g} seconds") from exc
        if result.returncode != 0:
            detail = result.stderr.strip() or result.stdout.strip() or f"exit code {result.returncode}"
            raise SkillExecutionError(f"{record.name} {hook} failed: {detail}")
        return result.stdout.strip()

    @staticmethod
    def _ordered_selection(persistent: Sequence[SkillRecord], temporary: Sequence[SkillRecord]) -> list[SkillRecord]:
        temporary_ids = {record.skill_id for record in temporary}
        ordered = [record for record in persistent if record.skill_id not in temporary_ids]
        ordered.extend(temporary)
        seen: set[str] = set()
        return [record for record in ordered if not (record.skill_id in seen or seen.add(record.skill_id))]

    @staticmethod
    def _validate_script(record: SkillRecord, script: Path) -> None:
        root = record.directory.resolve()
        resolved = script.resolve()
        if script.suffix.lower() != ".py" or not resolved.is_relative_to(root) or not resolved.is_file():
            raise SkillExecutionError(f"{record.name} script is not an approved Python file")
