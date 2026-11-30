from __future__ import annotations

import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

from modmanager.gamebanana import (
    GameBananaClient,
    GameBananaError,
    GameBananaFile,
    GameBananaGame,
    GameBananaMod,
    GameBananaSearchPage,
    match_game,
)


class FakeResponse:
    def __init__(self, payload: object, headers: dict[str, str] | None = None) -> None:
        if isinstance(payload, bytes):
            raw = payload
        else:
            raw = json.dumps(payload).encode("utf-8")
        self._stream = io.BytesIO(raw)
        self.headers = headers or {}

    def read(self, size: int = -1) -> bytes:
        return self._stream.read(size)

    def __enter__(self) -> "FakeResponse":
        return self

    def __exit__(self, *args: object) -> None:
        return None


def mod_record(mod_id: int, name: str, model: str = "Mod") -> dict[str, object]:
    return {
        "_idRow": mod_id,
        "_sModelName": model,
        "_sName": name,
        "_sProfileUrl": f"https://gamebanana.com/mods/{mod_id}",
        "_tsDateAdded": 1700000000,
        "_tsDateModified": 1700000100,
        "_bHasFiles": True,
        "_aSubmitter": {"_sName": "Author"},
        "_aRootCategory": {"_sName": "Skins"},
        "_sVersion": "1.0",
        "_nLikeCount": 12,
        "_nViewCount": 345,
    }


class GameBananaClientTests(unittest.TestCase):
    def test_match_game_handles_trademark_and_numeric_tokens(self) -> None:
        games = (
            GameBananaGame(1, "Street Fighter V"),
            GameBananaGame(2, "Street Fighter™ 6"),
        )
        self.assertEqual(match_game("Street Fighter 6", games).game_id, 2)
        self.assertIsNone(match_game("Street Fighter 4", games))

    def test_search_games_parses_catalogue(self) -> None:
        captured: list[object] = []

        def fake_urlopen(request: object, timeout: float) -> FakeResponse:
            captured.append(request)
            return FakeResponse([{"id": 11534, "name": "GUILTY GEAR -STRIVE-"}])

        with patch("modmanager.gamebanana.urlopen", side_effect=fake_urlopen):
            games = GameBananaClient().search_games("GUILTY GEAR")

        self.assertEqual(games[0].game_id, 11534)
        self.assertIn("itemtype=Game", captured[0].full_url)
        self.assertIn("match=GUILTY+GEAR", captured[0].full_url)

    def test_find_game_matches_normalized_name(self) -> None:
        client = GameBananaClient()
        with patch.object(
            client,
            "search_games",
            return_value=(GameBananaGame(11534, "GUILTY GEAR -STRIVE-"),),
        ):
            game = client.find_game("Guilty Gear Strive")
        self.assertIsNotNone(game)
        assert game is not None
        self.assertEqual(game.game_id, 11534)

    def test_search_mods_filters_non_mod_records_and_builds_query(self) -> None:
        captured: list[object] = []

        def fake_urlopen(request: object, timeout: float) -> FakeResponse:
            captured.append(request)
            return FakeResponse(
                {
                    "_aMetadata": {
                        "_nRecordCount": 205,
                        "_nPerpage": 15,
                        "_bIsComplete": False,
                    },
                    "_aRecords": [
                        mod_record(1, "Female Chipp Zanuff"),
                        mod_record(2, "A Sound", model="Sound"),
                    ],
                }
            )

        with patch("modmanager.gamebanana.urlopen", side_effect=fake_urlopen):
            page = GameBananaClient().search_mods(11534, query="Chipp", page=2)

        self.assertEqual(page.total_count, 205)
        self.assertEqual(page.total_pages, 14)
        self.assertEqual(page.page, 2)
        self.assertEqual(len(page.mods), 1)
        self.assertEqual(page.mods[0].mod_id, "1")
        self.assertEqual(page.mods[0].submitter, "Author")
        self.assertEqual(page.mods[0].category, "Skins")
        self.assertIn("_sName=Chipp", captured[0].full_url)
        self.assertIn("_nPage=2", captured[0].full_url)

    def test_search_rejects_query_shorter_than_three_characters(self) -> None:
        client = GameBananaClient()
        with self.assertRaises(GameBananaError):
            client.search_mods(11534, query="Ch")

    def test_files_parses_file_dict(self) -> None:
        captured: list[object] = []

        def fake_urlopen(request: object, timeout: float) -> FakeResponse:
            captured.append(request)
            return FakeResponse(
                [
                    "Test Mod",
                    "GUILTY GEAR -STRIVE-",
                    "https://gamebanana.com/mods/1",
                    {
                        "1912294": {
                            "_idRow": 1912294,
                            "_sFile": "test.rar",
                            "_nFilesize": 6813721,
                            "_tsDateAdded": 1700000000,
                            "_nDownloadCount": 2,
                            "_sDownloadUrl": "https://gamebanana.com/dl/1912294",
                            "_sMd5Checksum": "abc",
                        }
                    },
                ]
            )

        with patch("modmanager.gamebanana.urlopen", side_effect=fake_urlopen):
            files = GameBananaClient().files("1")

        self.assertEqual(len(files), 1)
        self.assertEqual(files[0].file_id, "1912294")
        self.assertEqual(files[0].file_name, "test.rar")
        self.assertEqual(files[0].download_url, "https://gamebanana.com/dl/1912294")
        self.assertIn("itemtype=Mod", captured[0].full_url)

    def test_download_file_streams_and_replaces_part_file(self) -> None:
        captured: list[object] = []

        def fake_urlopen(request: object, timeout: float) -> FakeResponse:
            captured.append(request)
            return FakeResponse(
                b"archive-bytes",
                headers={"Content-Length": "13"},
            )

        with tempfile.TemporaryDirectory() as temp_dir:
            destination = Path(temp_dir) / "nested" / "test.rar"
            file = GameBananaFile(
                file_id="1912294",
                file_name="test.rar",
                size_bytes=13,
                download_url="https://gamebanana.com/dl/1912294",
                md5="",
                download_count=0,
                uploaded_at=0,
            )
            with patch("modmanager.gamebanana.urlopen", side_effect=fake_urlopen):
                result = GameBananaClient().download_file(file, destination)

            self.assertEqual(result, destination)
            self.assertEqual(destination.read_bytes(), b"archive-bytes")
            self.assertFalse(destination.with_name("test.rar.part").exists())

    def test_http_error_is_wrapped(self) -> None:
        error = HTTPError(
            "https://gamebanana.com/",
            404,
            "Not Found",
            {},
            io.BytesIO(b'{"error": "missing"}'),
        )
        with patch("modmanager.gamebanana.urlopen", side_effect=error):
            with self.assertRaises(GameBananaError):
                GameBananaClient().search_games("missing")


class FakeGameBananaClient:
    def __init__(
        self,
        *,
        game: GameBananaGame | None = None,
        download_bytes: bytes | None = None,
    ) -> None:
        self.game = game or GameBananaGame(11534, "GUILTY GEAR -STRIVE-")
        self.download_bytes = download_bytes
        self.search_calls: list[dict[str, object]] = []

    def find_game(self, app_name: str) -> GameBananaGame:
        return self.game

    def search_mods(
        self,
        game_id: int,
        *,
        query: str | None = None,
        page: int = 1,
    ) -> GameBananaSearchPage:
        self.search_calls.append(
            {"game_id": game_id, "query": query, "page": page}
        )
        mod = GameBananaMod(
            mod_id="777",
            name="GB Test Mod",
            profile_url="https://gamebanana.com/mods/777",
            submitter="GB Author",
            category="Skins",
            version="1.0",
            likes=12,
            views=345,
            added_at=1700000000,
            updated_at=1700000100,
            has_files=True,
        )
        return GameBananaSearchPage(
            mods=(mod,),
            page=page,
            page_size=15,
            total_count=1,
            query=query or "",
        )

    def files(self, mod_id: str) -> tuple[GameBananaFile, ...]:
        return (
            GameBananaFile(
                file_id="1912294",
                file_name="GameBananaTestMod.zip",
                size_bytes=len(self.download_bytes or b""),
                download_url="https://gamebanana.com/dl/1912294",
                md5="",
                download_count=1,
                uploaded_at=1700000000,
            ),
        )

    def download_file(
        self,
        file: GameBananaFile,
        destination: Path,
        *,
        progress: object = None,
    ) -> Path:
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(self.download_bytes or b"")
        return destination


if __name__ == "__main__":
    unittest.main()
