"""Locate Steam installations/libraries and read installed apps from ACF files."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

from .vdf import VDFError, load_vdf

# StateFlags bits used by Steam's appmanifest files.  A bitwise combination is
# possible, so callers should test flags rather than compare equality.
STATE_UNINSTALLED = 1 << 0
STATE_UPDATE_REQUIRED = 1 << 1
STATE_FULLY_INSTALLED = 1 << 2
STATE_UPDATE_QUEUED = 1 << 3
STATE_UPDATE_OPTIONAL = 1 << 4
STATE_FILES_MISSING = 1 << 5

# Steam runtimes, Proton builds and redistributables are installed apps too,
# but they are not games.  These IDs/names are used only to make the default
# game list useful; ``--all`` still shows them.
KNOWN_TOOL_APPIDS = frozenset(
    {
        228980,   # Steamworks Common Redistributables
        1070560,  # Steam Linux Runtime 1.0 (scout)
        1391110,  # Steam Linux Runtime 2.0 (soldier)
        1493710,  # Proton Experimental
        1628350,  # Steam Linux Runtime 3.0 (sniper)
        2180100,  # Proton Hotfix
        4183110,  # Steam Linux Runtime 4.0
    }
)

_TOOL_NAME_PREFIXES = (
    "steam linux runtime",
    "steamworks common redistributables",
)


class SteamNotFoundError(RuntimeError):
    """Raised when no usable Steam installation can be found."""


@dataclass(frozen=True)
class SteamApp:
    appid: int
    name: str
    installdir: str
    library_path: Path
    state_flags: int
    size_on_disk: int
    last_updated: int | None
    last_played: int | None

    @property
    def steamapps_path(self) -> Path:
        return self.library_path / "steamapps"

    @property
    def install_path(self) -> Path | None:
        if not self.installdir:
            return None
        return self.steamapps_path / "common" / self.installdir

    @property
    def is_fully_installed(self) -> bool:
        return bool(self.state_flags & STATE_FULLY_INSTALLED)

    @property
    def is_tool(self) -> bool:
        folded = self.name.casefold().strip()
        if self.appid in KNOWN_TOOL_APPIDS:
            return True
        if any(folded.startswith(prefix) for prefix in _TOOL_NAME_PREFIXES):
            return True
        return folded == "proton" or folded.startswith(("proton ", "proton -"))

    @property
    def status(self) -> str:
        if self.state_flags & STATE_FULLY_INSTALLED:
            return "installed"
        if self.state_flags & STATE_FILES_MISSING:
            return "files missing"
        if self.state_flags & STATE_UPDATE_REQUIRED:
            return "update required"
        if self.state_flags & STATE_UPDATE_QUEUED:
            return "update queued"
        if self.state_flags & STATE_UPDATE_OPTIONAL:
            return "update optional"
        if self.state_flags & STATE_UNINSTALLED:
            return "uninstalled"
        return f"state {self.state_flags}"

    def to_dict(self) -> dict[str, Any]:
        install_path = self.install_path
        return {
            "appid": self.appid,
            "name": self.name,
            "installdir": self.installdir,
            "install_path": str(install_path) if install_path else None,
            "library": str(self.library_path),
            "state_flags": self.state_flags,
            "status": self.status,
            "size_on_disk": self.size_on_disk,
            "last_updated": format_timestamp(self.last_updated, iso=True),
            "last_played": format_timestamp(self.last_played, iso=True),
            "is_tool": self.is_tool,
        }


@dataclass(frozen=True)
class SteamLibrary:
    path: Path
    exists: bool
    manifest_count: int

    @property
    def steamapps_path(self) -> Path:
        return self.path / "steamapps"

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": str(self.path),
            "steamapps": str(self.steamapps_path),
            "exists": self.exists,
            "manifest_count": self.manifest_count,
        }


@dataclass(frozen=True)
class SteamInstallation:
    root: Path
    libraries: tuple[SteamLibrary, ...]
    apps: tuple[SteamApp, ...]
    warnings: tuple[str, ...]

    def installed_apps(self) -> list[SteamApp]:
        return [app for app in self.apps if app.is_fully_installed]


def _steamapps_dir(root: Path) -> Path | None:
    for name in ("steamapps", "SteamApps"):
        candidate = root / name
        if candidate.is_dir():
            return candidate
    return None


def _normalise_root(path: str | Path) -> Path:
    path = Path(path).expanduser()
    if not path.is_absolute():
        path = Path.cwd() / path
    if path.name.casefold() == "steamapps":
        path = path.parent
    return path


def _normalise_library(path: str | Path) -> Path:
    return _normalise_root(path)


def _registry_steam_paths() -> list[Path]:
    """Best-effort extraction of SteamPath values from ~/.steam/registry.vdf."""
    registry = Path.home() / ".steam" / "registry.vdf"
    if not registry.is_file():
        return []
    try:
        document = load_vdf(registry)
    except (OSError, VDFError):
        return []

    found: list[Path] = []

    def walk(value: Any) -> None:
        if not isinstance(value, dict):
            return
        for key, child in value.items():
            if key.casefold() == "steampath" and isinstance(child, str) and child:
                found.append(Path(child))
            elif isinstance(child, dict):
                walk(child)

    walk(document)
    return found


def candidate_steam_roots() -> list[Path]:
    """Return common Linux Steam installation roots in priority order."""
    home = Path.home()
    candidates: list[Path] = []

    for env_name in ("STEAM_ROOT", "STEAM_PATH", "STEAM_DIR"):
        value = os.environ.get(env_name)
        if value:
            candidates.append(Path(value))

    candidates.extend(
        [
            home / ".steam" / "steam",
            home / ".steam" / "root",
            home / ".local" / "share" / "Steam",
            home / ".steam" / "debian-installation",
            # Flatpak
            home / ".var" / "app" / "com.valvesoftware.Steam" / "data" / "Steam",
            home / ".var" / "app" / "com.valvesoftware.Steam" / ".local" / "share" / "Steam",
            # Snap
            home / "snap" / "steam" / "common" / ".local" / "share" / "Steam",
        ]
    )

    xdg_data_home = os.environ.get("XDG_DATA_HOME")
    if xdg_data_home:
        candidates.append(Path(xdg_data_home) / "Steam")

    candidates.extend(_registry_steam_paths())

    result: list[Path] = []
    seen: set[str] = set()
    for candidate in candidates:
        try:
            normalised = _normalise_root(candidate)
        except (OSError, RuntimeError):
            continue
        if _steamapps_dir(normalised) is None:
            continue
        key = _path_key(normalised)
        if key in seen:
            continue
        seen.add(key)
        result.append(normalised)
    return result


def _path_key(path: Path) -> str:
    try:
        return str(path.resolve(strict=False)).casefold()
    except OSError:
        return str(path.absolute()).casefold()


def find_steam_root(explicit: str | Path | None = None) -> Path:
    """Find a Steam root, preferring an explicitly supplied path."""
    if explicit is not None:
        root = _normalise_root(explicit)
        if _steamapps_dir(root) is None:
            raise SteamNotFoundError(
                f"{root} does not look like a Steam installation "
                f"(missing a steamapps directory)"
            )
        return root

    candidates = candidate_steam_roots()
    if candidates:
        return candidates[0]

    tried = "\n  ".join(str(path) for path in _standard_root_candidates())
    raise SteamNotFoundError(
        "could not locate a Steam installation; tried:\n  "
        + tried
        + "\nUse --steam-root PATH to point at your Steam installation."
    )


def _standard_root_candidates() -> list[Path]:
    home = Path.home()
    return [
        home / ".steam" / "steam",
        home / ".steam" / "root",
        home / ".local" / "share" / "Steam",
        home / ".var" / "app" / "com.valvesoftware.Steam" / "data" / "Steam",
        home / "snap" / "steam" / "common" / ".local" / "share" / "Steam",
    ]


def _get_casefold(mapping: dict[str, Any], wanted: str) -> Any:
    for key, value in mapping.items():
        if key.casefold() == wanted.casefold():
            return value
    return None


def read_library_paths(root: Path) -> tuple[list[Path], list[str]]:
    """Read library folders for *root*, always including the root library."""
    steamapps = _steamapps_dir(root)
    if steamapps is None:
        return [], [f"{root}: missing steamapps directory"]

    paths: list[Path] = [root]
    warnings: list[str] = []
    library_file = steamapps / "libraryfolders.vdf"
    if not library_file.is_file():
        return paths, warnings

    try:
        document = load_vdf(library_file)
    except (OSError, VDFError) as exc:
        warnings.append(f"could not read {library_file}: {exc}")
        return paths, warnings

    folder_data = _get_casefold(document, "libraryfolders")
    if not isinstance(folder_data, dict):
        warnings.append(f"{library_file}: missing 'libraryfolders' object")
        return paths, warnings

    for key, value in folder_data.items():
        if not str(key).isdigit():
            continue
        raw_path: str | None = None
        if isinstance(value, dict):
            raw = _get_casefold(value, "path")
            if isinstance(raw, str) and raw:
                raw_path = raw
        elif isinstance(value, str) and value:
            # Pre-2021 libraryfolders.vdf stored paths directly under numeric keys.
            raw_path = value
        if raw_path is None:
            warnings.append(f"{library_file}: library entry {key!r} has no path")
            continue
        try:
            paths.append(_normalise_library(raw_path))
        except (OSError, RuntimeError) as exc:
            warnings.append(f"{library_file}: invalid library path {raw_path!r}: {exc}")

    deduped: list[Path] = []
    seen: set[str] = set()
    for path in paths:
        key = _path_key(path)
        if key in seen:
            continue
        seen.add(key)
        deduped.append(path)
    return deduped, warnings


def _as_int(value: Any, default: int | None = None) -> int | None:
    if value is None or value == "":
        return default
    try:
        return int(str(value), 10)
    except (TypeError, ValueError):
        return default


def _timestamp_or_none(value: Any) -> int | None:
    parsed = _as_int(value)
    return parsed if parsed and parsed > 0 else None


def scan_library(library_path: str | Path) -> tuple[list[SteamApp], list[str]]:
    """Read all appmanifest_*.acf files in one Steam library."""
    library_path = _normalise_library(library_path)
    steamapps = _steamapps_dir(library_path)
    if steamapps is None:
        return [], [f"ignoring library {library_path}: missing steamapps directory"]

    apps: list[SteamApp] = []
    warnings: list[str] = []
    manifests = sorted(steamapps.glob("appmanifest_*.acf"))

    for manifest in manifests:
        try:
            document = load_vdf(manifest)
        except (OSError, VDFError) as exc:
            warnings.append(f"skipping {manifest}: {exc}")
            continue

        app_state = _get_casefold(document, "appstate")
        if not isinstance(app_state, dict):
            warnings.append(f"skipping {manifest}: missing AppState object")
            continue

        filename_match = re.search(r"appmanifest_(\d+)\.acf$", manifest.name)
        filename_appid = _as_int(filename_match.group(1)) if filename_match else None
        appid = _as_int(_get_casefold(app_state, "appid"), filename_appid)
        if appid is None or appid <= 0:
            warnings.append(f"skipping {manifest}: invalid appid")
            continue

        name = _get_casefold(app_state, "name")
        installdir = _get_casefold(app_state, "installdir")
        apps.append(
            SteamApp(
                appid=appid,
                name=str(name).strip() if name else f"Unknown App {appid}",
                installdir=str(installdir) if installdir else "",
                library_path=library_path,
                state_flags=_as_int(_get_casefold(app_state, "StateFlags"), 0) or 0,
                size_on_disk=_as_int(_get_casefold(app_state, "SizeOnDisk"), 0) or 0,
                last_updated=_timestamp_or_none(_get_casefold(app_state, "LastUpdated")),
                last_played=_timestamp_or_none(_get_casefold(app_state, "LastPlayed")),
            )
        )

    return apps, warnings


def _dedupe_apps(apps: Iterable[SteamApp]) -> tuple[list[SteamApp], list[str]]:
    best: dict[int, SteamApp] = {}
    warnings: list[str] = []

    for app in apps:
        existing = best.get(app.appid)
        if existing is None:
            best[app.appid] = app
            continue

        # Prefer a fully installed copy, then the most recently updated one.
        new_score = (app.is_fully_installed, app.last_updated or 0)
        old_score = (existing.is_fully_installed, existing.last_updated or 0)
        if new_score > old_score:
            best[app.appid] = app
        warnings.append(
            f"app {app.appid} ({app.name}) appears in both "
            f"{existing.library_path} and {app.library_path}; using one copy"
        )

    return sorted(best.values(), key=lambda app: (app.name.casefold(), app.appid)), warnings


def discover_steam(
    steam_root: str | Path | None = None,
    extra_libraries: Iterable[str | Path] = (),
) -> SteamInstallation:
    """Discover the Steam installation, all libraries, and their installed apps."""
    root = find_steam_root(steam_root)
    library_paths, warnings = read_library_paths(root)

    for extra in extra_libraries:
        try:
            library_paths.append(_normalise_library(extra))
        except (OSError, RuntimeError) as exc:
            warnings.append(f"invalid --library path {extra!r}: {exc}")

    deduped_paths: list[Path] = []
    seen: set[str] = set()
    for path in library_paths:
        key = _path_key(path)
        if key in seen:
            continue
        seen.add(key)
        deduped_paths.append(path)

    libraries: list[SteamLibrary] = []
    all_apps: list[SteamApp] = []
    for path in deduped_paths:
        apps, scan_warnings = scan_library(path)
        warnings.extend(scan_warnings)
        libraries.append(
            SteamLibrary(
                path=path,
                exists=_steamapps_dir(path) is not None,
                manifest_count=len(apps),
            )
        )
        all_apps.extend(apps)

    apps, dedupe_warnings = _dedupe_apps(all_apps)
    warnings.extend(dedupe_warnings)

    root_key = _path_key(root)
    libraries.sort(
        key=lambda library: (
            not library.exists,
            _path_key(library.path) != root_key,
            str(library.path).casefold(),
        )
    )
    return SteamInstallation(
        root=root,
        libraries=tuple(libraries),
        apps=tuple(apps),
        warnings=tuple(warnings),
    )


def select_apps(
    apps: Iterable[SteamApp],
    *,
    include_tools: bool = False,
    include_incomplete: bool = False,
) -> list[SteamApp]:
    result: list[SteamApp] = []
    for app in apps:
        if not include_incomplete and not app.is_fully_installed:
            continue
        if not include_tools and app.is_tool:
            continue
        result.append(app)
    return result


def human_size(size: int) -> str:
    """Format a byte count using binary units."""
    if size <= 0:
        return "0 B"
    units = ("B", "KiB", "MiB", "GiB", "TiB", "PiB")
    value = float(size)
    for unit in units:
        if value < 1024 or unit == units[-1]:
            if unit == "B":
                return f"{int(value)} B"
            return f"{value:.1f} {unit}"
        value /= 1024
    return f"{size} B"


def format_timestamp(timestamp: int | None, *, iso: bool = False) -> str | None:
    if not timestamp:
        return None
    try:
        moment = datetime.fromtimestamp(timestamp).astimezone()
    except (OSError, OverflowError, ValueError):
        return None
    return moment.isoformat(timespec="seconds") if iso else moment.strftime("%Y-%m-%d")
