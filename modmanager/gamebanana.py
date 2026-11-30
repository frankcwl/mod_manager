"""Minimal, dependency-free client for the public GameBanana API."""

from __future__ import annotations

import json
import os
import time
from collections.abc import Callable
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from . import __version__
from .installer import archive_path
from .nexus import normalize_game_name

GAMEBANANA_API_BASE = "https://api.gamebanana.com"
GAMEBANANA_WEB_BASE = "https://gamebanana.com"
DEFAULT_TIMEOUT = 20.0
PAGE_SIZE = 15
USER_AGENT = f"linux-steam-mod-manager/{__version__}"


class GameBananaError(RuntimeError):
    """Base class for GameBanana integration failures."""


class GameBananaNotFoundError(GameBananaError):
    """Raised when GameBanana does not know the requested resource."""


class GameBananaRateLimitError(GameBananaError):
    """Raised when GameBanana rate-limits the client."""


@dataclass(frozen=True)
class GameBananaGame:
    game_id: int
    name: str

    @property
    def page_url(self) -> str:
        return f"{GAMEBANANA_WEB_BASE}/games/{self.game_id}"

    @property
    def mods_url(self) -> str:
        return f"{GAMEBANANA_WEB_BASE}/mods/games/{self.game_id}"


@dataclass(frozen=True)
class GameBananaFile:
    file_id: str
    file_name: str
    size_bytes: int
    download_url: str
    md5: str
    download_count: int
    uploaded_at: int


@dataclass(frozen=True)
class GameBananaMod:
    mod_id: str
    name: str
    profile_url: str
    submitter: str
    category: str
    version: str
    likes: int
    views: int
    added_at: int
    updated_at: int
    has_files: bool

    @property
    def page_url(self) -> str:
        return self.profile_url


@dataclass(frozen=True)
class GameBananaSearchPage:
    mods: tuple[GameBananaMod, ...]
    page: int
    page_size: int
    total_count: int
    query: str = ""

    @property
    def total_pages(self) -> int:
        if self.total_count <= 0:
            return 1
        return max(1, (self.total_count + self.page_size - 1) // self.page_size)


def _as_text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _as_id(value: Any) -> str:
    if isinstance(value, bool):
        return ""
    if isinstance(value, (int, str)):
        return str(value).strip()
    return ""


def _as_int(value: Any, default: int = 0) -> int:
    if isinstance(value, bool):
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _error_detail(raw: bytes) -> str:
    text = raw.decode("utf-8", errors="replace").strip()
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return text[:300]
    if isinstance(data, dict):
        for key in ("error", "message", "detail"):
            value = data.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()[:300]
    return text[:300]


def _name_score(target: str, candidate: str) -> float:
    if not target or not candidate:
        return 0.0
    if target == candidate:
        return 1.0
    target_numbers = {part for part in target.split() if part.isdigit()}
    candidate_numbers = {part for part in candidate.split() if part.isdigit()}
    if target_numbers != candidate_numbers:
        return 0.0
    return SequenceMatcher(None, target, candidate).ratio()


def match_game(
    app_name: str,
    games: tuple[GameBananaGame, ...] | list[GameBananaGame],
) -> GameBananaGame | None:
    """Find the GameBanana game corresponding to a Steam game name."""
    target = normalize_game_name(app_name)
    if not target:
        return None
    best: GameBananaGame | None = None
    best_score = 0.0
    for game in games:
        score = _name_score(target, normalize_game_name(game.name))
        if score > best_score:
            best = game
            best_score = score
    return best if best_score >= 0.9 else None


def _parse_game(raw: Any) -> GameBananaGame | None:
    if not isinstance(raw, dict):
        return None
    game_id = _as_int(raw.get("id"))
    name = _as_text(raw.get("name"))
    if game_id <= 0 or not name:
        return None
    return GameBananaGame(game_id=game_id, name=name)


def _parse_mod(raw: Any) -> GameBananaMod | None:
    if not isinstance(raw, dict):
        return None
    if _as_text(raw.get("_sModelName")) != "Mod":
        return None
    mod_id = _as_id(raw.get("_idRow"))
    name = _as_text(raw.get("_sName"))
    if not mod_id or not name:
        return None
    submitter = _as_dict(raw.get("_aSubmitter"))
    category = _as_dict(raw.get("_aRootCategory"))
    return GameBananaMod(
        mod_id=mod_id,
        name=name,
        profile_url=_as_text(raw.get("_sProfileUrl")),
        submitter=_as_text(submitter.get("_sName")),
        category=_as_text(category.get("_sName")),
        version=_as_text(raw.get("_sVersion")),
        likes=_as_int(raw.get("_nLikeCount")),
        views=_as_int(raw.get("_nViewCount")),
        added_at=_as_int(raw.get("_tsDateAdded")),
        updated_at=_as_int(raw.get("_tsDateModified")),
        has_files=bool(raw.get("_bHasFiles")),
    )


def _parse_file(key: str, raw: Any) -> GameBananaFile | None:
    if not isinstance(raw, dict):
        return None
    file_id = _as_id(raw.get("_idRow")) or _as_id(key)
    file_name = _as_text(raw.get("_sFile"))
    if not file_id or not file_name:
        return None
    return GameBananaFile(
        file_id=file_id,
        file_name=file_name,
        size_bytes=_as_int(raw.get("_nFilesize")),
        download_url=(
            _as_text(raw.get("_sDownloadUrl"))
            or f"{GAMEBANANA_WEB_BASE}/dl/{file_id}"
        ),
        md5=_as_text(raw.get("_sMd5Checksum")),
        download_count=_as_int(raw.get("_nDownloadCount")),
        uploaded_at=_as_int(raw.get("_tsDateAdded")),
    )


class GameBananaClient:
    """Small synchronous client for GameBanana's public read-only API."""

    def __init__(
        self,
        *,
        base_url: str = GAMEBANANA_API_BASE,
        web_base_url: str = GAMEBANANA_WEB_BASE,
        timeout: float = DEFAULT_TIMEOUT,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.web_base_url = web_base_url.rstrip("/")
        self.timeout = timeout

    @staticmethod
    def _open(request: Request, timeout: float) -> Any:
        """Open a URL with a few retries for transient TLS/network failures."""
        last: Exception | None = None
        for attempt in range(3):
            try:
                return urlopen(request, timeout=timeout)
            except HTTPError:
                raise
            except (URLError, TimeoutError, OSError) as exc:
                last = exc
                if attempt < 2:
                    time.sleep(0.4 * (attempt + 1))
        assert last is not None
        raise last

    def _request_json(
        self,
        path: str,
        params: dict[str, object] | None = None,
        *,
        web: bool = False,
    ) -> Any:
        base = self.web_base_url if web else self.base_url
        url = f"{base}{path}"
        if params:
            url = f"{url}?{urlencode(params)}"
        request = Request(
            url,
            headers={
                "Accept": "application/json",
                "User-Agent": USER_AGENT,
            },
        )
        try:
            with self._open(request, self.timeout) as response:
                raw = response.read()
        except HTTPError as exc:
            detail = _error_detail(exc.read())
            suffix = f": {detail}" if detail else ""
            if exc.code == 404:
                raise GameBananaNotFoundError(
                    f"GameBanana 未找到请求的资源（HTTP 404）{suffix}"
                ) from exc
            if exc.code == 429:
                raise GameBananaRateLimitError(
                    "GameBanana 请求过于频繁（HTTP 429），请稍后再试。"
                ) from exc
            raise GameBananaError(
                f"GameBanana 返回 HTTP {exc.code}{suffix}"
            ) from exc
        except (URLError, TimeoutError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            raise GameBananaError(f"无法连接 GameBanana: {reason}") from exc

        try:
            return json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise GameBananaError("GameBanana 返回了无法解析的响应。") from exc

    def search_games(self, name: str) -> tuple[GameBananaGame, ...]:
        """Search GameBanana's game catalogue by name."""
        query = name.strip()
        if not query:
            return ()
        data = self._request_json(
            "/Core/List/Like",
            {"itemtype": "Game", "field": "name", "match": query},
        )
        if not isinstance(data, list):
            raise GameBananaError("GameBanana 游戏列表格式异常。")
        return tuple(
            game
            for game in (_parse_game(item) for item in data)
            if game is not None
        )

    def find_game(self, app_name: str) -> GameBananaGame | None:
        """Find a GameBanana game, trying shorter name prefixes if needed."""
        target = normalize_game_name(app_name)
        if not target:
            return None
        tokens = target.split()
        queries = [app_name.strip()]
        for size in (3, 2, 1):
            if size <= len(tokens):
                query = " ".join(tokens[:size])
                if query and query not in queries:
                    queries.append(query)

        candidates: dict[int, GameBananaGame] = {}
        for query in queries:
            for game in self.search_games(query):
                candidates[game.game_id] = game
                if normalize_game_name(game.name) == target:
                    return game
        return match_game(app_name, list(candidates.values()))

    def search_mods(
        self,
        game_id: int,
        *,
        query: str | None = None,
        page: int = 1,
    ) -> GameBananaSearchPage:
        """List Mod submissions for a game, optionally filtered by name."""
        params: dict[str, object] = {
            "_nPage": max(1, int(page)),
            "_sSort": "default",
        }
        entered = (query or "").strip()
        if entered:
            if len(entered) < 3:
                raise GameBananaError("GameBanana 搜索词至少需要 3 个字符。")
            params["_sName"] = entered
        data = self._request_json(
            f"/apiv11/Game/{int(game_id)}/Subfeed",
            params,
            web=True,
        )
        if not isinstance(data, dict):
            raise GameBananaError("GameBanana 模组列表格式异常。")
        records = data.get("_aRecords")
        metadata = _as_dict(data.get("_aMetadata"))
        if not isinstance(records, list):
            raise GameBananaError("GameBanana 模组列表格式异常。")
        mods = tuple(
            mod
            for mod in (_parse_mod(item) for item in records)
            if mod is not None
        )
        page_size = _as_int(metadata.get("_nPerpage"), PAGE_SIZE) or PAGE_SIZE
        total_count = _as_int(metadata.get("_nRecordCount"), 0)
        return GameBananaSearchPage(
            mods=mods,
            page=max(1, int(page)),
            page_size=page_size,
            total_count=total_count,
            query=entered,
        )

    def files(self, mod_id: str) -> tuple[GameBananaFile, ...]:
        """Return downloadable files for one GameBanana Mod."""
        data = self._request_json(
            "/Core/Item/Data",
            {
                "itemtype": "Mod",
                "itemid": str(mod_id),
                "fields": (
                    "name,Game().name,Url().sProfileUrl(),"
                    "Files().aFiles()"
                ),
                "format": "json_min",
            },
        )
        if not isinstance(data, list) or len(data) < 4:
            raise GameBananaError("GameBanana 模组文件列表格式异常。")
        raw_files = data[3]
        if not isinstance(raw_files, dict):
            return ()
        files = [
            file
            for key, value in raw_files.items()
            for file in (_parse_file(str(key), value),)
            if file is not None
        ]
        return tuple(sorted(files, key=lambda item: item.file_name.casefold()))

    def download_file(
        self,
        file: GameBananaFile,
        destination: str | Path,
        *,
        timeout: float = 120.0,
        progress: Callable[[int, int], None] | None = None,
    ) -> Path:
        """Stream a GameBanana file into ``destination``."""
        destination = Path(destination).expanduser()
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = destination.with_name(destination.name + ".part")
        request = Request(
            file.download_url,
            headers={"Accept": "*/*", "User-Agent": USER_AGENT},
        )
        try:
            with self._open(request, timeout) as response:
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
            raise GameBananaError(
                f"GameBanana 下载失败（HTTP {exc.code}）{suffix}"
            ) from exc
        except (URLError, TimeoutError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            raise GameBananaError(f"GameBanana 下载失败: {reason}") from exc
        finally:
            if temporary.exists():
                temporary.unlink(missing_ok=True)


def ensure_gamebanana_archive(
    client: GameBananaClient,
    game_id: int,
    mod: GameBananaMod,
    file: GameBananaFile,
    *,
    progress: Callable[[int, int], None] | None = None,
) -> tuple[Path, bool]:
    """Return a manager-owned archive, downloading it when necessary."""
    destination = archive_path(
        f"gamebanana-{game_id}",
        mod.mod_id,
        file.file_name,
    )
    if destination.is_file() and destination.stat().st_size > 0:
        return destination, True
    client.download_file(file, destination, progress=progress)
    return destination, False
