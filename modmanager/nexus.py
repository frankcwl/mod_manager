"""Minimal, dependency-free client for the Nexus Mods API."""

from __future__ import annotations

import json
import os
import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Iterable
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from . import __version__

NEXUS_API_BASE = "https://api.nexusmods.com"
DEFAULT_TIMEOUT = 20.0


class NexusError(RuntimeError):
    """Base class for Nexus Mods integration failures."""


class NexusAuthError(NexusError):
    """Raised when the API key is missing, invalid or expired."""


class NexusNotFoundError(NexusError):
    """Raised when Nexus Mods does not know the requested resource."""


class NexusRateLimitError(NexusError):
    """Raised when Nexus Mods rate-limits the client."""


class NexusPremiumRequiredError(NexusError):
    """Raised when an operation requires a Nexus Premium account."""


@dataclass(frozen=True)
class NexusGame:
    id: int
    name: str
    domain: str
    mods: int = 0
    downloads: int = 0
    url: str = ""

    @property
    def page_url(self) -> str:
        return self.url or f"https://www.nexusmods.com/{self.domain}"


@dataclass(frozen=True)
class NexusMod:
    id: str
    mod_id: str
    game_domain: str
    game_name: str
    name: str
    summary: str
    version: str
    author: str
    category: str
    endorsements: int
    downloads: int
    unique_downloads: int
    file_size_kb: int
    created_at: str
    updated_at: str
    adult: bool
    supports_vortex: bool

    @property
    def page_url(self) -> str:
        return (
            f"https://www.nexusmods.com/{self.game_domain}"
            f"/mods/{self.mod_id}"
        )

    def files_url(self, file_id: str | None = None) -> str:
        """Return the mod files tab URL, optionally focused on one file."""
        url = f"{self.page_url}?tab=files"
        if file_id:
            url = f"{url}&file_id={file_id}"
        return url


@dataclass(frozen=True)
class NexusFile:
    file_id: str
    uid: str
    name: str
    file_name: str
    version: str
    category_id: int
    category_name: str
    is_primary: bool
    size_kb: int
    size_bytes: int
    uploaded_time: str
    description: str


@dataclass(frozen=True)
class NexusDownloadLink:
    name: str
    short_name: str
    uri: str


@dataclass(frozen=True)
class NexusSearchPage:
    mods: tuple[NexusMod, ...]
    page: int
    page_size: int
    total_count: int

    @property
    def total_pages(self) -> int:
        if self.total_count <= 0:
            return 1
        page_size = self.page_size if self.page_size > 0 else 1
        return (self.total_count + page_size - 1) // page_size


def nexus_config_path() -> Path:
    """Return the preferred per-user config file for the API key."""
    override = os.environ.get("NEXUS_CONFIG")
    if override:
        return Path(override).expanduser()
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg).expanduser() if xdg else Path.home() / ".config"
    return base / "modmanager" / "config.json"


def local_nexus_config_path() -> Path:
    """Return the project-local fallback config path."""
    return Path(__file__).resolve().parent.parent / ".modmanager" / "config.json"


def _config_candidates() -> tuple[Path, ...]:
    paths = [
        nexus_config_path(),
        Path.cwd() / ".modmanager" / "config.json",
        local_nexus_config_path(),
    ]
    unique: list[Path] = []
    for path in paths:
        if path not in unique:
            unique.append(path)
    return tuple(unique)


def _api_key_from_file(path: Path) -> str | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    for name in ("nexus_api_key", "api_key"):
        value = data.get(name)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def load_nexus_api_key(explicit: str | None = None) -> str | None:
    """Load the API key from an argument, environment or user config.

    The key is never printed by this module. Config files are intentionally
    outside the repository so they do not get committed.
    """
    if explicit and explicit.strip():
        return explicit.strip()

    for name in ("NEXUS_API_KEY", "NEXUSMODS_API_KEY"):
        value = os.environ.get(name)
        if value and value.strip():
            return value.strip()

    for path in _config_candidates():
        value = _api_key_from_file(path)
        if value:
            return value
    return None


_TRADEMARK_SYMBOLS = ("™", "®", "©", "℠")
_ROMAN_NUMERALS = {
    "i": "1",
    "ii": "2",
    "iii": "3",
    "iv": "4",
    "v": "5",
    "vi": "6",
    "vii": "7",
    "viii": "8",
    "ix": "9",
    "x": "10",
}


def normalize_game_name(name: str) -> str:
    """Normalize a Steam/Nexus game name for matching."""
    value = name
    for symbol in _TRADEMARK_SYMBOLS:
        value = value.replace(symbol, " ")
    value = unicodedata.normalize("NFKD", value)
    value = "".join(ch for ch in value if not unicodedata.combining(ch))
    value = value.casefold().replace("&", " and ")
    value = re.sub(r"[^a-z0-9]+", " ", value)
    tokens = [_ROMAN_NUMERALS.get(token, token) for token in value.split()]
    return " ".join(tokens)


def match_game(app_name: str, games: Iterable[NexusGame]) -> NexusGame | None:
    """Find the Nexus game that corresponds to a Steam game name.

    Exact normalized names win. Fuzzy matching is deliberately conservative:
    numbers (including Roman numerals) must agree, and a candidate must reach
    a high similarity score. This avoids mapping Street Fighter 6 to
    Street Fighter V, for example.
    """
    target = normalize_game_name(app_name)
    if not target:
        return None
    target_tokens = target.split()
    target_numbers = {token for token in target_tokens if token.isdigit()}
    target_set = set(target_tokens)

    best: NexusGame | None = None
    best_score = 0.0
    for game in games:
        candidate = normalize_game_name(game.name)
        if not candidate:
            continue
        if candidate == target:
            return game

        candidate_tokens = candidate.split()
        candidate_numbers = {
            token for token in candidate_tokens if token.isdigit()
        }
        if target_numbers != candidate_numbers:
            continue

        candidate_set = set(candidate_tokens)
        overlap = len(target_set & candidate_set)
        union = len(target_set | candidate_set)
        jaccard = overlap / union if union else 0.0
        ratio = SequenceMatcher(None, target, candidate).ratio()
        score = max(ratio, (ratio + jaccard) / 2)
        if target_set <= candidate_set or candidate_set <= target_set:
            score = max(score, 0.9)
        if score > best_score:
            best = game
            best_score = score

    return best if best_score >= 0.9 else None


def _as_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _as_text(value: Any, default: str = "") -> str:
    return value if isinstance(value, str) else default


def _as_string(value: Any) -> str:
    return "" if value is None else str(value)


def _parse_game(raw: dict[str, Any]) -> NexusGame:
    return NexusGame(
        id=_as_int(raw.get("id")),
        name=_as_text(raw.get("name")),
        domain=_as_text(raw.get("domain_name")),
        mods=_as_int(raw.get("mods")),
        downloads=_as_int(raw.get("downloads")),
        url=_as_text(raw.get("nexusmods_url")),
    )


def _parse_file(raw: dict[str, Any]) -> NexusFile:
    return NexusFile(
        file_id=_as_string(raw.get("file_id")),
        uid=_as_string(raw.get("uid")),
        name=_as_text(raw.get("name")),
        file_name=_as_text(raw.get("file_name")),
        version=_as_text(raw.get("version") or raw.get("mod_version")),
        category_id=_as_int(raw.get("category_id")),
        category_name=_as_text(raw.get("category_name")),
        is_primary=bool(raw.get("is_primary")),
        size_kb=_as_int(raw.get("size_kb")),
        size_bytes=_as_int(raw.get("size_in_bytes")),
        uploaded_time=_as_text(raw.get("uploaded_time")),
        description=_as_text(raw.get("description")),
    )


def _parse_download_link(raw: Any) -> NexusDownloadLink | None:
    if isinstance(raw, str) and raw.strip():
        return NexusDownloadLink(name="", short_name="", uri=raw.strip())
    if not isinstance(raw, dict):
        return None
    uri = raw.get("URI") or raw.get("uri") or raw.get("url")
    if not isinstance(uri, str) or not uri.strip():
        return None
    return NexusDownloadLink(
        name=_as_text(raw.get("name")),
        short_name=_as_text(raw.get("short_name")),
        uri=uri.strip(),
    )


def _parse_mod(raw: dict[str, Any]) -> NexusMod:
    game = raw.get("game") if isinstance(raw.get("game"), dict) else {}
    author = raw.get("author") if isinstance(raw.get("author"), dict) else {}
    category = (
        raw.get("category") if isinstance(raw.get("category"), dict) else {}
    )
    return NexusMod(
        id=str(raw.get("id") or ""),
        mod_id=str(raw.get("game_scoped_id") or ""),
        game_domain=_as_text(game.get("domain_name")),
        game_name=_as_text(game.get("name")),
        name=_as_text(raw.get("name")),
        summary=_as_text(raw.get("summary")),
        version=_as_text(raw.get("version")),
        author=_as_text(author.get("name")),
        category=_as_text(category.get("name")),
        endorsements=_as_int(raw.get("endorsements")),
        downloads=_as_int(raw.get("downloads")),
        unique_downloads=_as_int(raw.get("unique_downloads")),
        file_size_kb=_as_int(raw.get("file_size_kilobytes")),
        created_at=_as_text(raw.get("created_at")),
        updated_at=_as_text(raw.get("updated_at")),
        adult=bool(raw.get("adult")),
        supports_vortex=bool(raw.get("supports_vortex")),
    )


def _error_detail(raw: bytes) -> str:
    text = raw.decode("utf-8", errors="replace").strip()
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return text[:300]
    if isinstance(data, dict):
        for key in ("message", "detail", "title", "error"):
            value = data.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()[:300]
    return text[:300]


def download_file(
    url: str,
    destination: Path,
    *,
    timeout: float = 120.0,
    progress: Callable[[int, int], None] | None = None,
) -> Path:
    """Stream a URL into ``destination`` without loading it into memory."""
    destination = destination.expanduser()
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(destination.name + ".part")
    request = Request(
        url,
        headers={
            "Accept": "*/*",
            "User-Agent": f"linux-steam-mod-manager/{__version__}",
        },
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            headers = getattr(response, "headers", {})
            total = _as_int(headers.get("Content-Length"), 0)
            done = 0
            with temporary.open("wb") as handle:
                while True:
                    chunk = response.read(1024 * 1024)
                    if not chunk:
                        break
                    handle.write(chunk)
                    done += len(chunk)
                    if progress is not None:
                        progress(done, total)
        os.replace(temporary, destination)
        return destination
    except HTTPError as exc:
        detail = _error_detail(exc.read())
        suffix = f": {detail}" if detail else ""
        raise NexusError(
            f"下载失败（HTTP {exc.code}）{suffix}"
        ) from exc
    except (URLError, TimeoutError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        raise NexusError(f"下载失败: {reason}") from exc
    finally:
        if temporary.exists():
            temporary.unlink(missing_ok=True)


class NexusClient:
    """Small synchronous client for the documented Nexus Mods API."""

    def __init__(
        self,
        api_key: str | None = None,
        *,
        base_url: str = NEXUS_API_BASE,
        timeout: float = DEFAULT_TIMEOUT,
    ) -> None:
        self.api_key = api_key.strip() if api_key else None
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def _headers(self, *, json_body: bool = False) -> dict[str, str]:
        headers = {
            "Accept": "application/json",
            "Application-Name": "Linux Steam Mod Manager",
            "User-Agent": f"linux-steam-mod-manager/{__version__}",
        }
        if self.api_key:
            headers["apikey"] = self.api_key
        if json_body:
            headers["Content-Type"] = "application/json"
        return headers

    def _request_json(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
    ) -> Any:
        url = f"{self.base_url}{path}"
        data = None
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        request = Request(
            url,
            data=data,
            headers=self._headers(json_body=payload is not None),
            method=method,
        )
        try:
            with urlopen(request, timeout=self.timeout) as response:
                raw = response.read()
        except HTTPError as exc:
            detail = _error_detail(exc.read())
            suffix = f": {detail}" if detail else ""
            if exc.code == 401:
                raise NexusAuthError(
                    "Nexus Mods API Key 无效、已过期或缺失。"
                ) from exc
            if exc.code == 403:
                lowered = detail.casefold()
                if "premium" in lowered or "download links" in lowered:
                    raise NexusPremiumRequiredError(
                        "Nexus Mods 拒绝生成下载链接：该接口仅对 Premium 用户开放。"
                    ) from exc
                raise NexusError(
                    f"Nexus Mods 拒绝访问（HTTP 403）{suffix}"
                ) from exc
            if exc.code == 404:
                raise NexusNotFoundError(
                    f"Nexus Mods 未找到请求的资源（HTTP 404）{suffix}"
                ) from exc
            if exc.code == 429:
                raise NexusRateLimitError(
                    "Nexus Mods 请求过于频繁（HTTP 429），请稍后再试。"
                ) from exc
            raise NexusError(
                f"Nexus Mods API 返回 HTTP {exc.code}{suffix}"
            ) from exc
        except (URLError, TimeoutError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            raise NexusError(f"无法连接 Nexus Mods: {reason}") from exc

        try:
            return json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise NexusError("Nexus Mods 返回了无法解析的响应。") from exc

    def games(self) -> tuple[NexusGame, ...]:
        """Fetch the game catalogue from the legacy v1 endpoint."""
        data = self._request_json("GET", "/v1/games.json")
        if not isinstance(data, list):
            raise NexusError("Nexus Mods 游戏列表格式异常。")
        return tuple(
            _parse_game(item)
            for item in data
            if isinstance(item, dict) and item.get("domain_name")
        )

    def find_game(
        self,
        app_name: str,
        *,
        games: Iterable[NexusGame] | None = None,
    ) -> NexusGame | None:
        catalogue = tuple(games) if games is not None else self.games()
        return match_game(app_name, catalogue)

    def files(self, game_domain: str, mod_id: str) -> tuple[NexusFile, ...]:
        """List the downloadable files of one mod."""
        path = (
            f"/v1/games/{quote(game_domain, safe='')}/mods/"
            f"{quote(str(mod_id), safe='')}/files.json"
        )
        data = self._request_json("GET", path)
        if isinstance(data, dict):
            raw_files = data.get("files")
        elif isinstance(data, list):
            raw_files = data
        else:
            raw_files = None
        if not isinstance(raw_files, list):
            raise NexusError("Nexus Mods 文件列表格式异常。")
        return tuple(
            _parse_file(item) for item in raw_files if isinstance(item, dict)
        )

    def download_link(
        self,
        game_domain: str,
        mod_id: str,
        file_id: str,
    ) -> tuple[NexusDownloadLink, ...]:
        """Ask Nexus for a CDN download link.

        Nexus only allows this endpoint for Premium accounts. Free accounts
        must download the archive manually from the website.
        """
        path = (
            f"/v1/games/{quote(game_domain, safe='')}/mods/"
            f"{quote(str(mod_id), safe='')}/files/"
            f"{quote(str(file_id), safe='')}/download_link.json"
        )
        data = self._request_json("GET", path)
        if isinstance(data, dict):
            raw_links = [data]
        elif isinstance(data, list):
            raw_links = data
        elif isinstance(data, str):
            raw_links = [data]
        else:
            raw_links = []
        links = [
            link
            for link in (_parse_download_link(item) for item in raw_links)
            if link is not None
        ]
        if not links:
            raise NexusError("Nexus Mods 没有返回可用的下载链接。")
        return tuple(links)

    def search_mods(
        self,
        game_domain: str,
        *,
        query: str | None = None,
        sort: str = "endorsements",
        direction: str = "desc",
        page: int = 1,
        page_size: int = 20,
    ) -> NexusSearchPage:
        """Search the mods of one game using the v3 search endpoint."""
        if sort not in {"new", "updated", "endorsements", "downloads"}:
            raise ValueError(f"不支持的排序方式: {sort}")
        if direction not in {"asc", "desc"}:
            raise ValueError(f"不支持的排序方向: {direction}")
        if page < 1:
            raise ValueError("页码必须大于等于 1。")
        if not 1 <= page_size <= 100:
            raise ValueError("每页数量必须在 1 到 100 之间。")

        payload: dict[str, Any] = {
            "filters": {"games": [game_domain]},
            "sort": {"field": sort, "direction": direction},
            "pagination": {
                "type": "page",
                "page": page,
                "page_size": page_size,
            },
        }

        if query is not None and query.strip():
            cleaned = query.strip()
            if len(cleaned) < 2:
                raise ValueError("搜索关键词至少需要 2 个字符。")
            if len(cleaned) > 100:
                raise ValueError("搜索关键词不能超过 100 个字符。")
            payload["query"] = cleaned

        response = self._request_json("POST", "/v3/mods/search", payload)
        if not isinstance(response, dict):
            raise NexusError("Nexus Mods 搜索响应格式异常。")
        data = response.get("data")
        if not isinstance(data, dict):
            raise NexusError("Nexus Mods 搜索响应缺少 data。")
        raw_mods = data.get("mods")
        if not isinstance(raw_mods, list):
            raise NexusError("Nexus Mods 搜索响应缺少 mods。")
        meta = response.get("meta")
        if not isinstance(meta, dict):
            meta = {}

        mods = tuple(
            _parse_mod(item) for item in raw_mods if isinstance(item, dict)
        )
        return NexusSearchPage(
            mods=mods,
            page=_as_int(meta.get("page"), page),
            page_size=_as_int(meta.get("page_size"), page_size),
            total_count=_as_int(meta.get("total_count"), len(mods)),
        )
