"""Download storage and per-file mod installation helpers."""

from __future__ import annotations

import json
import os
import re
import shutil
import stat
import subprocess
import tarfile
import tempfile
import time
import zipfile
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Protocol
from uuid import uuid4

from .nexus import NexusClient, NexusFile, NexusMod
from .rules import InstallRule, install_rule_for, install_rule_for_appid
from .steam import SteamApp

DATA_DIR_ENV = "MODMANAGER_DATA_DIR"
DOWNLOAD_WATCH_ENV = "MODMANAGER_DOWNLOAD_WATCH_DIR"

_TEMP_DOWNLOAD_SUFFIXES = {".crdownload", ".part", ".download", ".tmp"}


class InstallError(RuntimeError):
    """Raised when an archive cannot be extracted or installed."""


class ModSource(Protocol):
    mod_id: str
    name: str


class FileSource(Protocol):
    file_id: str
    file_name: str


def manager_data_dir() -> Path:
    """Return the manager-owned storage directory.

    By default this is the project's ignored ``.modmanager`` directory so the
    prototype keeps downloads and manifests next to the code. Set
    ``MODMANAGER_DATA_DIR`` to relocate it.
    """
    override = os.environ.get(DATA_DIR_ENV)
    if override:
        return Path(override).expanduser()
    return Path(__file__).resolve().parent.parent / ".modmanager"


def downloads_dir(game_domain: str, mod_id: str) -> Path:
    return (
        manager_data_dir()
        / "downloads"
        / _safe_component(game_domain)
        / _safe_component(str(mod_id))
    )


def archive_path(
    game_domain: str,
    mod_id: str,
    file_name: str,
) -> Path:
    return downloads_dir(game_domain, mod_id) / _safe_filename(file_name)


def downloaded_archive_count(game_domain: str, mod_id: str) -> int:
    """Return the number of completed archives stored for one Nexus mod."""
    directory = downloads_dir(game_domain, mod_id)
    try:
        return sum(
            1
            for path in directory.iterdir()
            if path.is_file()
            and path.suffix != ".part"
            and path.stat().st_size > 0
        )
    except OSError:
        return 0


def state_path(appid: int) -> Path:
    return manager_data_dir() / "installed" / f"{appid}.json"


def disabled_mod_dir(appid: int, mod_id: str) -> Path:
    """Manager-owned backup for files of a disabled mod."""
    return (
        manager_data_dir()
        / "disabled"
        / str(appid)
        / _safe_component(mod_id)
    )


def manual_download_dir() -> Path:
    """Return the directory watched for browser-downloaded mod archives."""
    override = os.environ.get(DOWNLOAD_WATCH_ENV)
    if override:
        return Path(override).expanduser()
    return Path.home() / "Downloads"


def _safe_component(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", value.strip())
    return cleaned.strip("._") or "_"


def _safe_filename(value: str) -> str:
    name = Path(value.replace("\\", "/")).name
    name = re.sub(r"[\x00-\x1f]", "_", name).strip()
    return name if name and name not in {".", ".."} else "download.bin"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass(frozen=True)
class InstalledFile:
    relative_path: str
    mod_id: str
    mod_name: str
    file_id: str
    file_name: str
    archive: str
    installed_at: str
    enabled: bool = True

    def to_dict(self) -> dict[str, object]:
        return {
            "relative_path": self.relative_path,
            "mod_id": self.mod_id,
            "mod_name": self.mod_name,
            "file_id": self.file_id,
            "file_name": self.file_name,
            "archive": self.archive,
            "installed_at": self.installed_at,
            "enabled": self.enabled,
        }

    @classmethod
    def from_dict(cls, data: dict[str, object]) -> "InstalledFile":
        return cls(
            relative_path=str(data.get("relative_path") or ""),
            mod_id=str(data.get("mod_id") or ""),
            mod_name=str(data.get("mod_name") or ""),
            file_id=str(data.get("file_id") or ""),
            file_name=str(data.get("file_name") or ""),
            archive=str(data.get("archive") or ""),
            installed_at=str(data.get("installed_at") or ""),
            enabled=bool(data.get("enabled", True)),
        )


@dataclass
class InstallManifest:
    appid: int
    game_name: str
    game_domain: str
    install_root: str
    files: dict[str, InstalledFile] = field(default_factory=dict)

    def mod_files(self, mod_id: str) -> list[InstalledFile]:
        return sorted(
            (record for record in self.files.values() if record.mod_id == mod_id),
            key=lambda record: record.relative_path,
        )

    def mod_enabled_count(self, mod_id: str) -> int:
        return sum(
            1 for record in self.files.values()
            if record.mod_id == mod_id and record.enabled
        )

    def mod_state_label(self, mod_id: str) -> str:
        records = self.mod_files(mod_id)
        enabled = self.mod_enabled_count(mod_id)
        if enabled == len(records):
            return "全部启用"
        if enabled == 0:
            return "全部禁用"
        return f"部分启用 {enabled}/{len(records)}"

    def conflicting_records(
        self,
        relative_path: str,
        *,
        include_same_mod: bool = True,
    ) -> list[InstalledFile]:
        record = self.files.get(relative_path)
        if record is None:
            return []
        key = _file_name_key(relative_path)
        conflicts = []
        for other_relative, other in self.files.items():
            if other_relative == relative_path or not other.enabled:
                continue
            if not include_same_mod and other.mod_id == record.mod_id:
                continue
            if _file_name_key(other_relative) == key:
                conflicts.append(other)
        return sorted(conflicts, key=lambda item: item.relative_path)

    def conflict_paths(self) -> set[str]:
        groups: dict[str, list[str]] = {}
        for relative, record in self.files.items():
            if record.enabled:
                groups.setdefault(_file_name_key(relative), []).append(relative)
        return {
            relative
            for paths in groups.values()
            if len(paths) > 1
            for relative in paths
        }

    def mod_conflict_count(self, mod_id: str) -> int:
        return sum(
            1 for relative in self.conflict_paths()
            if self.files[relative].mod_id == mod_id
        )

    @classmethod
    def load(cls, path: Path) -> "InstallManifest":
        if not path.exists():
            return cls(0, "", "", "")
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise InstallError(f"无法读取安装记录 {path}: {exc}") from exc
        if not isinstance(raw, dict):
            raise InstallError(f"安装记录格式异常: {path}")
        raw_disabled = raw.get("disabled_mods")
        legacy_disabled = {
            str(item)
            for item in raw_disabled
            if str(item)
        } if isinstance(raw_disabled, list) else set()
        files: dict[str, InstalledFile] = {}
        raw_files = raw.get("files")
        if isinstance(raw_files, list):
            for item in raw_files:
                if not isinstance(item, dict):
                    continue
                record = InstalledFile.from_dict(item)
                if "enabled" not in item and record.mod_id in legacy_disabled:
                    record = replace(record, enabled=False)
                if record.relative_path:
                    files[record.relative_path] = record
        return cls(
            appid=int(raw.get("appid") or 0),
            game_name=str(raw.get("game_name") or ""),
            game_domain=str(raw.get("game_domain") or ""),
            install_root=str(raw.get("install_root") or ""),
            files=files,
        )

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        data = {
            "appid": self.appid,
            "game_name": self.game_name,
            "game_domain": self.game_domain,
            "install_root": self.install_root,
            "files": [
                self.files[key].to_dict() for key in sorted(self.files)
            ],
        }
        temporary = path.with_name(path.name + ".tmp")
        temporary.write_text(
            json.dumps(data, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        os.replace(temporary, path)


def installed_mod_ids(appid: int) -> set[str]:
    """Return the Nexus mod IDs currently recorded as installed for a game."""
    try:
        manifest = InstallManifest.load(state_path(appid))
    except InstallError:
        return set()
    return {
        record.mod_id
        for record in manifest.files.values()
        if record.mod_id
    }


@dataclass(frozen=True)
class InstallResult:
    install_root: Path
    installed: tuple[str, ...]
    overwritten: tuple[str, ...]
    conflicts: tuple[str, ...]
    disabled: tuple[str, ...] = ()


@dataclass(frozen=True)
class UninstallResult:
    removed: tuple[str, ...]
    missing: tuple[str, ...]
    archives_removed: tuple[str, ...] = ()


@dataclass(frozen=True)
class FileToggleResult:
    enabled: bool
    changed: bool
    relative_path: str
    missing: bool = False
    conflicts: tuple[str, ...] = ()


@dataclass(frozen=True)
class ModToggleResult:
    enabled: bool
    changed: bool
    moved: tuple[str, ...]
    missing: tuple[str, ...]
    conflicts: tuple[str, ...] = ()
    internal_conflicts: tuple[str, ...] = ()


def _file_name_key(relative_path: str) -> str:
    return PurePosixPath(relative_path).name.casefold()


def _validate_relative(name: str) -> str:
    text = name.replace("\\", "/").strip()
    if not text or "\x00" in text:
        raise InstallError("压缩包包含空文件名。")
    path = PurePosixPath(text)
    if path.is_absolute():
        raise InstallError(f"压缩包包含绝对路径，已拒绝: {name}")
    parts = path.parts
    if not parts or any(part in {"", ".", ".."} for part in parts):
        raise InstallError(f"压缩包包含不安全路径，已拒绝: {name}")
    if re.match(r"^[A-Za-z]:", parts[0]):
        raise InstallError(f"压缩包包含 Windows 盘符路径，已拒绝: {name}")
    return "/".join(parts)


def _extract_zip(archive: Path, staging: Path) -> None:
    with zipfile.ZipFile(archive) as bundle:
        for info in bundle.infolist():
            if info.is_dir():
                continue
            relative = _validate_relative(info.filename)
            mode = info.external_attr >> 16
            if stat.S_ISLNK(mode):
                raise InstallError(f"压缩包包含符号链接，已拒绝: {relative}")
            target = staging / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            with bundle.open(info) as source, target.open("wb") as output:
                shutil.copyfileobj(source, output)


def _extract_tar(archive: Path, staging: Path) -> None:
    with tarfile.open(archive) as bundle:
        for member in bundle.getmembers():
            if member.isdir():
                continue
            relative = _validate_relative(member.name)
            if not member.isfile():
                raise InstallError(f"压缩包包含非普通文件，已拒绝: {relative}")
            source = bundle.extractfile(member)
            if source is None:
                raise InstallError(f"无法读取压缩包成员: {relative}")
            target = staging / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            with source, target.open("wb") as output:
                shutil.copyfileobj(source, output)


def _find_tool(*names: str) -> str | None:
    for name in names:
        found = shutil.which(name)
        if found:
            return found
    return None


def _run_tool(args: list[str]) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            args,
            check=True,
            capture_output=True,
            text=True,
        )
    except FileNotFoundError as exc:
        raise InstallError(f"找不到解压工具: {args[0]}") from exc
    except subprocess.CalledProcessError as exc:
        detail = (exc.stderr or exc.stdout or "").strip()
        raise InstallError(f"解压失败: {detail[:500]}") from exc


def _list_rar(archive: Path, tool: str) -> list[str]:
    result = _run_tool([tool, "lb", str(archive)])
    return [line.strip() for line in result.stdout.splitlines() if line.strip()]


def _list_7z(archive: Path, tool: str) -> list[str]:
    result = _run_tool([tool, "l", "-slt", str(archive)])
    entries: list[dict[str, str]] = []
    current: dict[str, str] = {}
    in_entries = False
    for line in result.stdout.splitlines():
        # 7z prints the archive itself as a "Path" entry before this separator.
        if line.strip().startswith("----------"):
            in_entries = True
            continue
        if not in_entries:
            continue
        if not line.strip():
            if current:
                entries.append(current)
                current = {}
            continue
        if " = " in line:
            key, value = line.split(" = ", 1)
            current[key.strip()] = value.strip()
    if current:
        entries.append(current)

    paths: list[str] = []
    for entry in entries:
        path = entry.get("Path")
        attributes = entry.get("Attributes", "")
        if not path or entry.get("Folder") == "+" or attributes.startswith("D"):
            continue
        paths.append(path)
    return paths


def _collect_staging(staging: Path) -> tuple[str, ...]:
    root = staging.resolve()
    files: list[str] = []
    for path in staging.rglob("*"):
        if path.is_symlink():
            raise InstallError(f"解压结果包含符号链接，已拒绝: {path}")
        if not path.is_file():
            continue
        resolved = path.resolve()
        if not resolved.is_relative_to(root):
            raise InstallError(f"解压结果越界，已拒绝: {path}")
        files.append(path.relative_to(staging).as_posix())
    return tuple(sorted(files))


def _extract_external(archive: Path, staging: Path, kind: str) -> tuple[str, ...]:
    if kind == "rar":
        tool = _find_tool("unrar")
        if tool is None:
            raise InstallError("解压 .rar 需要安装 unrar。")
        listed = _list_rar(archive, tool)
        expected = {_validate_relative(name) for name in listed}
        _run_tool([tool, "x", "-o+", "-idq", str(archive), str(staging) + os.sep])
    elif kind == "7z":
        tool = _find_tool("7z", "7zz", "7za")
        if tool is None:
            raise InstallError("解压 .7z 需要安装 7zip 或 p7zip（7z/7zz/7za）。")
        listed = _list_7z(archive, tool)
        expected = {_validate_relative(name) for name in listed}
        _run_tool([tool, "x", "-y", f"-o{staging}", str(archive)])
    else:
        raise InstallError(f"不支持的压缩格式: {kind}")

    actual = set(_collect_staging(staging))
    missing = expected - actual
    if missing:
        preview = ", ".join(sorted(missing)[:3])
        raise InstallError(f"解压后缺少文件: {preview}")
    return tuple(sorted(actual))


def extract_archive(archive: str | Path, staging: str | Path) -> tuple[str, ...]:
    """Extract an archive into ``staging`` and return relative file paths."""
    archive = Path(archive).expanduser()
    staging = Path(staging).expanduser()
    if not archive.is_file():
        raise InstallError(f"压缩包不存在: {archive}")
    staging.mkdir(parents=True, exist_ok=True)

    lowered = archive.name.casefold()
    if lowered.endswith(".zip") or zipfile.is_zipfile(archive):
        _extract_zip(archive, staging)
    elif lowered.endswith((".tar", ".tar.gz", ".tgz", ".tar.bz2", ".tbz2", ".tar.xz", ".txz")) or tarfile.is_tarfile(archive):
        _extract_tar(archive, staging)
    elif lowered.endswith(".rar"):
        return _extract_external(archive, staging, "rar")
    elif lowered.endswith(".7z"):
        return _extract_external(archive, staging, "7z")
    else:
        raise InstallError(f"不支持的压缩格式: {archive.name}")

    return _collect_staging(staging)


def _remove_empty_parents(root: Path, start: Path) -> None:
    parent = start
    while parent != root and parent.is_dir():
        try:
            parent.rmdir()
        except OSError:
            break
        parent = parent.parent


def install_archive(
    archive: str | Path,
    app: SteamApp,
    rule: InstallRule,
    mod: ModSource,
    nexus_file: FileSource,
) -> InstallResult:
    """Install every file in an archive into the game's mod directory.

    Each extracted file gets its own manifest entry with the source mod and
    file metadata. A file conflicts when its name matches an enabled file from
    another mod, or when its target path is already occupied. Duplicate names
    inside one archive are installed disabled after the first enabled variant.
    A reinstall of the same mod file is allowed to replace its own files.
    """
    archive = Path(archive).expanduser()
    if app.install_path is None:
        raise InstallError(f"游戏 {app.name} 没有安装目录。")
    if not app.install_path.is_dir():
        raise InstallError(f"游戏安装目录不存在: {app.install_path}")

    install_root = app.install_path / rule.relative_target
    install_root.mkdir(parents=True, exist_ok=True)

    manifest_file = state_path(app.appid)
    manifest = InstallManifest.load(manifest_file)
    manifest.appid = app.appid
    manifest.game_name = app.name
    manifest.game_domain = rule.game_domain
    manifest.install_root = str(install_root)

    staging_base = manager_data_dir() / "staging"
    staging_base.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(
        prefix=f"{app.appid}-{uuid4().hex[:8]}-",
        dir=staging_base,
    ))

    installed: list[str] = []
    overwritten: list[str] = []
    disabled: list[str] = []
    conflicts: list[str] = []
    disabled_root = disabled_mod_dir(app.appid, mod.mod_id)
    try:
        extracted = extract_archive(archive, staging)
        if not extracted:
            raise InstallError("压缩包中没有可安装的文件。")

        for relative in extracted:
            source = staging / relative
            target = install_root / relative
            previous = manifest.files.get(relative)
            same_source = (
                previous is not None
                and previous.mod_id == mod.mod_id
                and previous.file_id == nexus_file.file_id
            )
            if (
                previous is not None
                and previous.mod_id != mod.mod_id
                and not previous.enabled
            ):
                conflicts.append(relative)
                continue

            name_key = _file_name_key(relative)
            name_conflict = any(
                other.mod_id != mod.mod_id
                and other.enabled
                and _file_name_key(other_relative) == name_key
                for other_relative, other in manifest.files.items()
            )
            if name_conflict:
                conflicts.append(relative)
                continue

            # Files in one archive often contain alternative variants with the
            # same basename. Enable only the first one; install later variants
            # disabled so the user can choose without an immediate conflict.
            enabled = not any(
                other_relative != relative
                and other.enabled
                and _file_name_key(other_relative) == name_key
                for other_relative, other in manifest.files.items()
            )

            existed = target.exists() or target.is_symlink()
            if existed:
                if target.is_symlink() or target.is_dir():
                    conflicts.append(relative)
                    continue
                if not same_source:
                    conflicts.append(relative)
                    continue

            backup = disabled_root / relative
            record = InstalledFile(
                relative_path=relative,
                mod_id=mod.mod_id,
                mod_name=mod.name,
                file_id=nexus_file.file_id,
                file_name=nexus_file.file_name,
                archive=str(archive),
                installed_at=_now_iso(),
                enabled=enabled,
            )
            if enabled:
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target)
                if backup.is_file() or backup.is_symlink():
                    backup.unlink()
                _remove_empty_parents(disabled_root, backup.parent)
                if existed:
                    overwritten.append(relative)
                else:
                    installed.append(relative)
            else:
                backup.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, backup)
                if target.is_file() or target.is_symlink():
                    target.unlink()
                    _remove_empty_parents(install_root, target.parent)
                disabled.append(relative)
            manifest.files[relative] = record

        try:
            disabled_root.rmdir()
        except OSError:
            pass
    finally:
        shutil.rmtree(staging, ignore_errors=True)

    manifest.save(manifest_file)
    return InstallResult(
        install_root=install_root,
        installed=tuple(installed),
        overwritten=tuple(overwritten),
        conflicts=tuple(conflicts),
        disabled=tuple(disabled),
    )


def ensure_archive(
    client: NexusClient,
    game_domain: str,
    mod: NexusMod,
    nexus_file: NexusFile,
    *,
    progress: Callable[[int, int], None] | None = None,
) -> tuple[Path, bool]:
    """Return the local archive path and whether it already existed.

    Downloads are always stored under the manager data directory, never in the
    game installation.
    """
    from .nexus import download_file

    destination = archive_path(
        game_domain,
        mod.mod_id,
        nexus_file.file_name,
    )
    if destination.is_file() and destination.stat().st_size > 0:
        return destination, True

    links = client.download_link(
        game_domain,
        mod.mod_id,
        nexus_file.file_id,
    )
    download_file(links[0].uri, destination, progress=progress)
    return destination, False


def _remove_download_cache(game_domain: str, mod_id: str) -> tuple[str, ...]:
    """Delete the manager-owned archives for one Nexus mod."""
    if not game_domain:
        return ()
    directory = downloads_dir(game_domain, mod_id)
    if not directory.is_dir():
        return ()
    names = tuple(
        sorted(
            path.name
            for path in directory.rglob("*")
            if path.is_file() or path.is_symlink()
        )
    )
    shutil.rmtree(directory, ignore_errors=True)
    return names


def _remove_record_archives(records: Iterable[InstalledFile]) -> tuple[str, ...]:
    """Delete manager-owned archives referenced by records, if still present."""
    downloads_root = (manager_data_dir() / "downloads").resolve()
    names: set[str] = set()
    parents: set[Path] = set()
    for record in records:
        if not record.archive:
            continue
        archive = Path(record.archive).expanduser()
        try:
            resolved = archive.resolve()
            resolved.relative_to(downloads_root)
        except (OSError, ValueError):
            continue
        if archive.is_symlink() or archive.is_file():
            try:
                archive.unlink()
            except OSError:
                continue
            names.add(archive.name)
            parents.add(archive.parent)
    for parent in sorted(parents, key=lambda item: len(item.parts), reverse=True):
        current = parent
        while current != downloads_root and downloads_root in current.parents:
            try:
                current.rmdir()
            except OSError:
                break
            current = current.parent
    return tuple(sorted(names))


def uninstall_mod(appid: int, mod_id: str) -> UninstallResult:
    """Remove one mod from the game and from the manager's disabled backup.

    Only files recorded for ``mod_id`` are touched. Paths are revalidated and
    their parent directories must resolve inside the recorded install root.
    """
    manifest_file = state_path(appid)
    manifest = InstallManifest.load(manifest_file)
    records = [
        (relative, record)
        for relative, record in manifest.files.items()
        if record.mod_id == mod_id
    ]
    if not records:
        archives = _remove_download_cache(manifest.game_domain, mod_id)
        return UninstallResult((), (), archives)

    if not manifest.install_root:
        raise InstallError("安装记录缺少安装目录，无法卸载。")
    install_root = Path(manifest.install_root).expanduser()
    root_resolved = install_root.resolve()
    disabled_root = disabled_mod_dir(appid, mod_id)
    planned: list[tuple[str, Path]] = []
    for relative, _record in records:
        safe = _validate_relative(relative)
        target = install_root / safe
        parent_resolved = target.parent.resolve()
        if (
            parent_resolved != root_resolved
            and root_resolved not in parent_resolved.parents
        ):
            raise InstallError(f"安装记录路径越界，拒绝卸载: {relative}")
        if target.exists() and not target.is_symlink() and target.is_dir():
            raise InstallError(f"目标不是文件，拒绝卸载: {target}")
        planned.append((relative, target))

    removed: list[str] = []
    missing: list[str] = []
    for relative, target in planned:
        touched = False
        if target.is_symlink() or target.is_file():
            try:
                target.unlink()
            except OSError as exc:
                raise InstallError(f"删除文件失败 {target}: {exc}") from exc
            removed.append(relative)
            touched = True

        backup = disabled_root / relative
        if backup.is_symlink() or backup.is_file():
            try:
                backup.unlink()
            except OSError as exc:
                raise InstallError(f"删除备份文件失败 {backup}: {exc}") from exc
            if relative not in removed:
                removed.append(relative)
            touched = True
            _remove_empty_parents(disabled_root, backup.parent)

        if not touched:
            missing.append(relative)
        manifest.files.pop(relative, None)
        _remove_empty_parents(install_root, target.parent)

    archive_names = _remove_record_archives(record for _relative, record in records)
    manifest.save(manifest_file)
    try:
        disabled_root.rmdir()
    except OSError:
        pass
    cached_names = _remove_download_cache(manifest.game_domain, mod_id)
    archives = tuple(sorted(set(archive_names) | set(cached_names)))
    return UninstallResult(tuple(removed), tuple(missing), archives)


def _file_paths(
    manifest: InstallManifest,
    appid: int,
    relative_path: str,
) -> tuple[InstalledFile, Path, Path, Path, Path]:
    record = manifest.files.get(relative_path)
    if record is None:
        raise InstallError(f"找不到安装文件记录: {relative_path}")
    if not manifest.install_root:
        raise InstallError("安装记录缺少安装目录，无法操作文件。")
    install_root = Path(manifest.install_root).expanduser()
    root_resolved = install_root.resolve()
    safe = _validate_relative(relative_path)
    target = install_root / safe
    parent_resolved = target.parent.resolve()
    if (
        parent_resolved != root_resolved
        and root_resolved not in parent_resolved.parents
    ):
        raise InstallError(f"安装记录路径越界，拒绝操作: {relative_path}")
    backup_root = disabled_mod_dir(appid, record.mod_id)
    backup = backup_root / safe
    return record, install_root, backup_root, target, backup


def disable_file(appid: int, relative_path: str) -> FileToggleResult:
    """Move one installed file into the manager's disabled backup."""
    manifest_file = state_path(appid)
    manifest = InstallManifest.load(manifest_file)
    record, install_root, _backup_root, target, backup = _file_paths(
        manifest,
        appid,
        relative_path,
    )
    if not record.enabled:
        return FileToggleResult(False, False, relative_path)

    if target.exists() and not target.is_symlink() and target.is_dir():
        return FileToggleResult(
            False, False, relative_path, conflicts=(relative_path,)
        )
    if backup.exists() or backup.is_symlink():
        return FileToggleResult(
            False, False, relative_path, conflicts=(relative_path,)
        )

    missing = not (target.is_file() or target.is_symlink())
    if not missing:
        backup.parent.mkdir(parents=True, exist_ok=True)
        try:
            shutil.move(str(target), str(backup))
        except OSError as exc:
            raise InstallError(f"移动文件到禁用备份失败 {target}: {exc}") from exc
        _remove_empty_parents(install_root, target.parent)

    manifest.files[relative_path] = replace(record, enabled=False)
    manifest.save(manifest_file)
    return FileToggleResult(False, True, relative_path, missing=missing)


def enable_file(appid: int, relative_path: str) -> FileToggleResult:
    """Restore one disabled file from the manager's backup."""
    manifest_file = state_path(appid)
    manifest = InstallManifest.load(manifest_file)
    record, _install_root, backup_root, target, backup = _file_paths(
        manifest,
        appid,
        relative_path,
    )
    if record.enabled:
        return FileToggleResult(True, False, relative_path)

    if target.exists() or target.is_symlink():
        return FileToggleResult(
            False, False, relative_path, conflicts=(relative_path,)
        )
    if backup.exists() and not backup.is_symlink() and backup.is_dir():
        return FileToggleResult(
            False, False, relative_path, conflicts=(relative_path,)
        )
    if not (backup.is_file() or backup.is_symlink()):
        return FileToggleResult(False, False, relative_path, missing=True)
    name_conflicts = manifest.conflicting_records(relative_path)
    if name_conflicts:
        return FileToggleResult(
            False,
            False,
            relative_path,
            conflicts=tuple(item.relative_path for item in name_conflicts),
        )

    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        shutil.move(str(backup), str(target))
    except OSError as exc:
        raise InstallError(f"恢复文件失败 {backup}: {exc}") from exc
    _remove_empty_parents(backup_root, backup.parent)
    try:
        backup_root.rmdir()
    except OSError:
        pass

    manifest.files[relative_path] = replace(record, enabled=True)
    manifest.save(manifest_file)
    return FileToggleResult(True, True, relative_path)


def set_file_enabled(
    appid: int,
    relative_path: str,
    enabled: bool,
) -> FileToggleResult:
    if enabled:
        return enable_file(appid, relative_path)
    return disable_file(appid, relative_path)


def disable_mod(appid: int, mod_id: str) -> ModToggleResult:
    """Move every enabled file of one mod into disabled backups."""
    manifest_file = state_path(appid)
    manifest = InstallManifest.load(manifest_file)
    records = manifest.mod_files(mod_id)
    if not records:
        raise InstallError(f"找不到 Mod 安装记录: {mod_id}")
    enabled = [record for record in records if record.enabled]
    if not enabled:
        return ModToggleResult(False, False, (), ())

    plans: list[tuple[InstalledFile, Path, Path, Path]] = []
    missing: list[str] = []
    conflicts: list[str] = []
    for record in enabled:
        relative = record.relative_path
        _record, install_root, _backup_root, target, backup = _file_paths(
            manifest, appid, relative
        )
        if target.exists() and not target.is_symlink() and target.is_dir():
            conflicts.append(relative)
            continue
        if backup.exists() or backup.is_symlink():
            conflicts.append(relative)
            continue
        if not (target.is_file() or target.is_symlink()):
            missing.append(relative)
            continue
        plans.append((record, install_root, target, backup))

    if conflicts:
        return ModToggleResult(
            False, False, (), tuple(sorted(missing)), tuple(sorted(conflicts))
        )

    moved: list[str] = []
    for record, install_root, target, backup in plans:
        backup.parent.mkdir(parents=True, exist_ok=True)
        try:
            shutil.move(str(target), str(backup))
        except OSError as exc:
            raise InstallError(f"移动文件到禁用备份失败 {target}: {exc}") from exc
        _remove_empty_parents(install_root, target.parent)
        manifest.files[record.relative_path] = replace(record, enabled=False)
        moved.append(record.relative_path)

    for relative in missing:
        manifest.files[relative] = replace(
            manifest.files[relative], enabled=False
        )

    manifest.save(manifest_file)
    return ModToggleResult(
        False,
        bool(moved or missing),
        tuple(sorted(moved)),
        tuple(sorted(missing)),
    )


def enable_mod(appid: int, mod_id: str) -> ModToggleResult:
    """Restore disabled files in path order, skipping conflicting files."""
    manifest_file = state_path(appid)
    manifest = InstallManifest.load(manifest_file)
    records = manifest.mod_files(mod_id)
    if not records:
        raise InstallError(f"找不到 Mod 安装记录: {mod_id}")
    disabled = [record for record in records if not record.enabled]
    if not disabled:
        return ModToggleResult(True, False, (), ())

    moved: list[str] = []
    missing: list[str] = []
    conflicts: list[str] = []
    internal_conflicts: list[str] = []
    for record in disabled:
        relative = record.relative_path
        _record, _install_root, backup_root, target, backup = _file_paths(
            manifest, appid, relative
        )
        if target.exists() or target.is_symlink():
            conflicts.append(relative)
            continue
        if backup.exists() and not backup.is_symlink() and backup.is_dir():
            conflicts.append(relative)
            continue
        if not (backup.is_file() or backup.is_symlink()):
            missing.append(relative)
            manifest.files[relative] = replace(record, enabled=False)
            continue
        name_conflicts = manifest.conflicting_records(relative)
        if name_conflicts:
            conflicts.append(relative)
            if any(item.mod_id == mod_id for item in name_conflicts):
                internal_conflicts.append(relative)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            shutil.move(str(backup), str(target))
        except OSError as exc:
            raise InstallError(f"恢复文件失败 {backup}: {exc}") from exc
        _remove_empty_parents(backup_root, backup.parent)
        manifest.files[relative] = replace(record, enabled=True)
        moved.append(relative)

    try:
        disabled_mod_dir(appid, mod_id).rmdir()
    except OSError:
        pass
    manifest.save(manifest_file)
    return ModToggleResult(
        True,
        bool(moved or missing),
        tuple(sorted(moved)),
        tuple(sorted(missing)),
        conflicts=tuple(sorted(conflicts)),
        internal_conflicts=tuple(sorted(internal_conflicts)),
    )


def _download_name_pattern(file_name: str) -> re.Pattern[str]:
    expected = _safe_filename(file_name)
    dot = expected.find(".")
    if dot > 0:
        stem, suffix = expected[:dot], expected[dot:]
    else:
        stem, suffix = expected, ""
    return re.compile(
        rf"^{re.escape(stem)}(?: \(\d+\))?{re.escape(suffix)}$",
        re.IGNORECASE,
    )


def wait_for_download(
    file_name: str,
    destination: str | Path,
    *,
    watch_dir: str | Path | None = None,
    timeout: float = 600.0,
    poll_interval: float = 0.5,
    settle_time: float = 1.0,
) -> Path | None:
    """Wait for a completed browser download and move it into manager storage.

    The expected file name is matched exactly, or with the common browser
    duplicate suffix such as ``Name (1).zip``. Partial browser files are
    ignored. Returns ``None`` when the timeout expires.
    """
    expected = _safe_filename(file_name)
    destination = Path(destination).expanduser()
    watched = (
        Path(watch_dir).expanduser()
        if watch_dir is not None
        else manual_download_dir()
    )
    if not watched.is_dir():
        raise InstallError(f"下载监听目录不存在: {watched}")

    pattern = _download_name_pattern(expected)
    initial = {
        path.name.casefold()
        for path in watched.iterdir()
        if path.is_file()
    }
    expected_folded = expected.casefold()
    stable_sizes: dict[Path, int] = {}
    deadline = time.monotonic() + max(0.0, timeout)
    while True:
        def mtime(path: Path) -> float:
            try:
                return path.stat().st_mtime
            except OSError:
                return 0.0

        candidates = sorted(
            (path for path in watched.iterdir() if path.is_file()),
            key=mtime,
            reverse=True,
        )
        for candidate in candidates:
            if candidate.suffix.casefold() in _TEMP_DOWNLOAD_SUFFIXES:
                continue
            if not pattern.match(candidate.name):
                continue
            # A pre-existing exact file is accepted. Variants such as
            # "Name (1).zip" must be new so an old duplicate is not reused.
            if (
                candidate.name.casefold() != expected_folded
                and candidate.name.casefold() in initial
            ):
                continue
            try:
                size = candidate.stat().st_size
            except OSError:
                continue
            if size <= 0:
                continue
            if stable_sizes.get(candidate) == size:
                try:
                    quiet_for = time.time() - candidate.stat().st_mtime
                except OSError:
                    continue
                if quiet_for >= settle_time:
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(candidate), str(destination))
                    return destination
            stable_sizes[candidate] = size

        if time.monotonic() >= deadline:
            return None
        time.sleep(poll_interval)
