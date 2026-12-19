from __future__ import annotations

import os
import re
import shutil
import tempfile
import zipfile
from dataclasses import dataclass, field, replace
from pathlib import Path, PurePosixPath


def _default_skills_root() -> Path:
    configured = os.getenv("COPY_MYSELF_SKILLS_ROOT")
    if configured:
        return Path(configured).expanduser()
    if os.name == "nt":
        return Path(r"D:\CodexPlace\skills")
    return Path.home() / ".copy_myself" / "skills"


_HOOK_NAMES = ("before_send", "after_send", "on_demand")
_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]+$")


@dataclass(frozen=True)
class SkillRecord:
    skill_id: str
    name: str
    description: str
    version: str
    directory: Path
    instructions: str
    hooks: dict[str, Path] = field(default_factory=dict)
    available: bool = True
    issue: str = ""

    @property
    def has_scripts(self) -> bool:
        return bool(self.hooks)


class SkillCatalog:
    def __init__(self, root: str | Path | None = None) -> None:
        self.root = Path(root) if root is not None else _default_skills_root()

    def scan(self) -> tuple[SkillRecord, ...]:
        self.root.mkdir(parents=True, exist_ok=True)
        package_records = [
            record
            for record in (self._install_package(package) for package in sorted(self.root.glob("*.skill"), key=lambda path: path.name.casefold()))
            if not record.available
        ]
        directory_records = [self._read_directory(directory) for directory in sorted(self.root.iterdir(), key=lambda path: path.name.casefold()) if directory.is_dir() and not directory.name.startswith(".")]
        return tuple(self._mark_conflicts([*package_records, *directory_records]))

    def _install_package(self, package: Path) -> SkillRecord:
        target = self.root / package.stem
        if target.exists():
            return self._invalid(package.stem, package, "install target already exists")

        temporary = Path(tempfile.mkdtemp(prefix=f".{package.stem}-", dir=self.root))
        try:
            with zipfile.ZipFile(package) as archive:
                for info in archive.infolist():
                    self._extract_member(archive, info, temporary)
            record = self._read_directory(temporary, default_id=package.stem)
            if not record.available:
                return self._invalid(package.stem, package, record.issue)
            os.replace(temporary, target)
            package.unlink()
            return replace(record, directory=target)
        except (OSError, ValueError, zipfile.BadZipFile) as exc:
            return self._invalid(package.stem, package, f"unsafe archive: {exc}")
        finally:
            if temporary.exists():
                shutil.rmtree(temporary, ignore_errors=True)

    @staticmethod
    def _extract_member(archive: zipfile.ZipFile, info: zipfile.ZipInfo, destination: Path) -> None:
        relative = PurePosixPath(info.filename)
        if relative.is_absolute() or ".." in relative.parts or not info.filename or "\\" in info.filename:
            raise ValueError("archive contains an unsafe path")
        mode = info.external_attr >> 16
        if mode and (mode & 0o170000) == 0o120000:
            raise ValueError("archive contains a symbolic link")
        output = destination.joinpath(*relative.parts)
        if not output.resolve().is_relative_to(destination.resolve()):
            raise ValueError("archive path escapes destination")
        if info.is_dir():
            output.mkdir(parents=True, exist_ok=True)
            return
        output.parent.mkdir(parents=True, exist_ok=True)
        with archive.open(info) as source, output.open("wb") as target:
            shutil.copyfileobj(source, target)

    def _read_directory(self, directory: Path, *, default_id: str | None = None) -> SkillRecord:
        document = directory / "SKILL.md"
        if not document.is_file():
            return self._invalid(directory.name, directory, "missing SKILL.md")
        try:
            metadata, instructions = _read_skill_document(document)
            skill_id = metadata.get("id", default_id or directory.name).strip()
            name = _required(metadata, "name")
            description = _required(metadata, "description")
            version = _required(metadata, "version")
            if not _ID_PATTERN.fullmatch(skill_id):
                raise ValueError("id must contain only letters, numbers, '_' or '-'")
            if not instructions:
                raise ValueError("instructions cannot be empty")
            hooks = self._read_hooks(directory, metadata)
            return SkillRecord(skill_id, name, description, version, directory, instructions, hooks)
        except (OSError, ValueError) as exc:
            return self._invalid(directory.name, directory, str(exc))

    @staticmethod
    def _read_hooks(directory: Path, metadata: dict[str, str]) -> dict[str, Path]:
        hooks: dict[str, Path] = {}
        root = directory.resolve()
        for hook in _HOOK_NAMES:
            raw_path = metadata.get(hook, "").strip()
            if not raw_path:
                continue
            candidate = Path(raw_path)
            if candidate.is_absolute() or candidate.suffix.lower() != ".py":
                raise ValueError(f"{hook} must reference a relative Python file")
            resolved = (directory / candidate).resolve()
            if not resolved.is_relative_to(root) or not resolved.is_file():
                raise ValueError(f"{hook} must reference an existing file inside the Skill")
            hooks[hook] = resolved
        return hooks

    @staticmethod
    def _invalid(skill_id: str, location: Path, issue: str) -> SkillRecord:
        return SkillRecord(skill_id, location.stem, "", "", location, "", available=False, issue=issue)

    @staticmethod
    def _mark_conflicts(records: list[SkillRecord]) -> list[SkillRecord]:
        conflicts: dict[str, set[int]] = {}
        for index, record in enumerate(records):
            if not record.available:
                continue
            for prefix, value in (("id", record.skill_id.casefold()), ("name", record.name.casefold())):
                conflicts.setdefault(f"{prefix}:{value}", set()).add(index)
        for key, indexes in conflicts.items():
            if len(indexes) < 2:
                continue
            kind = key.partition(":")[0]
            for index in indexes:
                records[index] = replace(records[index], available=False, issue=f"duplicate {kind}: {records[index].skill_id if kind == 'id' else records[index].name}")
        return sorted(records, key=lambda record: (record.name.casefold(), record.directory.name.casefold()))


def _read_skill_document(path: Path) -> tuple[dict[str, str], str]:
    lines = path.read_text(encoding="utf-8").splitlines()
    if not lines or lines[0].strip() != "---":
        raise ValueError("SKILL.md must start with YAML front matter")
    try:
        end = next(index for index, line in enumerate(lines[1:], start=1) if line.strip() == "---")
    except StopIteration as exc:
        raise ValueError("SKILL.md front matter is not closed") from exc
    metadata: dict[str, str] = {}
    for line in lines[1:end]:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        key, separator, value = stripped.partition(":")
        if not separator or not key.strip() or not value.strip():
            raise ValueError("front matter must use scalar key: value entries")
        key = key.strip()
        if key in metadata:
            raise ValueError(f"duplicate metadata field: {key}")
        metadata[key] = value.strip().strip("'\"")
    return metadata, "\n".join(lines[end + 1 :]).strip()


def _required(metadata: dict[str, str], key: str) -> str:
    value = metadata.get(key, "").strip()
    if not value:
        raise ValueError(f"missing required metadata: {key}")
    return value
