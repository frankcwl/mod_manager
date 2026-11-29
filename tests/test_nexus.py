from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

from modmanager.nexus import (
    NexusAuthError,
    NexusClient,
    NexusDownloadLink,
    NexusFile,
    NexusGame,
    NexusMod,
    NexusPremiumRequiredError,
    NexusRateLimitError,
    NexusSearchPage,
    _parse_mod,
    download_file,
    load_nexus_api_key,
    match_game,
    normalize_game_name,
)


class FakeResponse:
    def __init__(self, payload: object) -> None:
        self._raw = json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._raw

    def __enter__(self) -> "FakeResponse":
        return self

    def __exit__(self, *args: object) -> None:
        return None


class NexusTests(unittest.TestCase):
    def test_normalize_game_name(self) -> None:
        self.assertEqual(
            normalize_game_name("Street Fighter™ 6"),
            "street fighter 6",
        )
        self.assertEqual(
            normalize_game_name("GUILTY GEAR -STRIVE-"),
            "guilty gear strive",
        )
        self.assertEqual(
            normalize_game_name("Rune Factory: Guardians of Azuma"),
            "rune factory guardians of azuma",
        )
        self.assertEqual(
            normalize_game_name("Final Fantasy VII & IX"),
            "final fantasy 7 and 9",
        )

    def test_match_game_respects_numbers_and_uses_fuzzy_match(self) -> None:
        games = (
            NexusGame(id=1, name="Street Fighter V", domain="streetfighter5"),
            NexusGame(id=2, name="Street Fighter 6", domain="streetfighter6"),
            NexusGame(
                id=3,
                name="Rune Factory: Guardians of Azuma",
                domain="runefactoryguardiansofazuma",
            ),
        )

        self.assertEqual(match_game("Street Fighter™ 6", games).domain, "streetfighter6")
        self.assertEqual(
            match_game("Rune Factory Guardians of Azuma", games).domain,
            "runefactoryguardiansofazuma",
        )
        self.assertIsNone(match_game("Street Fighter 4", games))
        self.assertIsNone(match_game("Pummel Party", games))

    def test_search_builds_v3_payload_and_parses_response(self) -> None:
        response = {
            "data": {
                "mods": [
                    {
                        "id": "mod-uuid",
                        "game_scoped_id": "1234",
                        "game": {
                            "domain_name": "teamfortress2",
                            "name": "Team Fortress 2",
                        },
                        "name": "Test Mod",
                        "summary": "A test mod.",
                        "version": "1.2",
                        "author": {"name": "Author"},
                        "category": {"name": "Gameplay"},
                        "endorsements": 12,
                        "downloads": 345,
                        "unique_downloads": 300,
                        "file_size_kilobytes": 2048,
                        "created_at": "2024-01-01T00:00:00Z",
                        "updated_at": "2024-02-01T00:00:00Z",
                        "adult": False,
                        "supports_vortex": True,
                    }
                ]
            },
            "meta": {"page": 2, "page_size": 20, "total_count": 149},
        }
        captured: list[object] = []

        def fake_urlopen(request: object, timeout: float) -> FakeResponse:
            captured.append(request)
            return FakeResponse(response)

        with patch("modmanager.nexus.urlopen", side_effect=fake_urlopen):
            result = NexusClient("test-key").search_mods(
                "teamfortress2",
                query="test",
                page=2,
                page_size=20,
            )

        request = captured[0]
        self.assertEqual(request.full_url, "https://api.nexusmods.com/v3/mods/search")
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(
            json.loads(request.data.decode("utf-8")),
            {
                "filters": {"games": ["teamfortress2"]},
                "sort": {"field": "endorsements", "direction": "desc"},
                "pagination": {"type": "page", "page": 2, "page_size": 20},
                "query": "test",
            },
        )
        self.assertIn("test-key", request.headers.values())

        self.assertEqual(result.page, 2)
        self.assertEqual(result.total_count, 149)
        self.assertEqual(result.total_pages, 8)
        self.assertEqual(len(result.mods), 1)
        self.assertEqual(result.mods[0].mod_id, "1234")
        self.assertEqual(result.mods[0].author, "Author")
        self.assertEqual(result.mods[0].file_size_kb, 2048)

    def test_games_uses_v1_endpoint_and_parses_fields(self) -> None:
        captured: list[object] = []

        def fake_urlopen(request: object, timeout: float) -> FakeResponse:
            captured.append(request)
            return FakeResponse(
                [
                    {
                        "id": 1,
                        "name": "Team Fortress 2",
                        "domain_name": "teamfortress2",
                        "mods": 10,
                        "downloads": 20,
                        "nexusmods_url": "https://www.nexusmods.com/teamfortress2",
                    }
                ]
            )

        with patch("modmanager.nexus.urlopen", side_effect=fake_urlopen):
            games = NexusClient("test-key").games()

        self.assertEqual(captured[0].full_url, "https://api.nexusmods.com/v1/games.json")
        self.assertEqual(games[0].domain, "teamfortress2")
        self.assertEqual(games[0].mods, 10)

    def test_files_uses_v1_endpoint_and_parses_file_metadata(self) -> None:
        captured: list[object] = []

        def fake_urlopen(request: object, timeout: float) -> FakeResponse:
            captured.append(request)
            return FakeResponse(
                {
                    "files": [
                        {
                            "file_id": 207,
                            "uid": "file-uid",
                            "name": "Main file",
                            "file_name": "TestMod.zip",
                            "version": "1.0",
                            "category_id": 1,
                            "category_name": "MAIN",
                            "is_primary": True,
                            "size_kb": 1024,
                            "size_in_bytes": 1048576,
                            "uploaded_time": "2025-01-01T00:00:00Z",
                            "description": "First release.",
                        }
                    ]
                }
            )

        with patch("modmanager.nexus.urlopen", side_effect=fake_urlopen):
            files = NexusClient("test-key").files(
                "runefactoryguardiansofazuma",
                "63",
            )

        self.assertEqual(
            captured[0].full_url,
            "https://api.nexusmods.com/v1/games/runefactoryguardiansofazuma/mods/63/files.json",
        )
        self.assertEqual(len(files), 1)
        self.assertEqual(files[0].file_id, "207")
        self.assertEqual(files[0].file_name, "TestMod.zip")
        self.assertEqual(files[0].size_bytes, 1048576)
        self.assertTrue(files[0].is_primary)

    def test_download_link_parses_cdn_links(self) -> None:
        captured: list[object] = []

        def fake_urlopen(request: object, timeout: float) -> FakeResponse:
            captured.append(request)
            return FakeResponse(
                [
                    {
                        "name": "Nexus CDN",
                        "short_name": "CDN",
                        "URI": "https://files.nexus-cdn.com/example.zip",
                    }
                ]
            )

        with patch("modmanager.nexus.urlopen", side_effect=fake_urlopen):
            links = NexusClient("test-key").download_link(
                "runefactoryguardiansofazuma",
                "63",
                "207",
            )

        self.assertEqual(
            captured[0].full_url,
            "https://api.nexusmods.com/v1/games/runefactoryguardiansofazuma/mods/63/files/207/download_link.json",
        )
        self.assertEqual(len(links), 1)
        self.assertEqual(links[0].uri, "https://files.nexus-cdn.com/example.zip")
        self.assertEqual(links[0].short_name, "CDN")

    def test_http_403_premium_maps_to_premium_error(self) -> None:
        error = HTTPError(
            "https://api.nexusmods.com/v1/games/x/mods/1/files/2/download_link.json",
            403,
            "Forbidden",
            hdrs={},
            fp=io.BytesIO(
                b'{"message":"You must be a premium user to download files larger than 1MB"}'
            ),
        )
        self.addCleanup(error.close)
        with patch("modmanager.nexus.urlopen", side_effect=error):
            with self.assertRaises(NexusPremiumRequiredError):
                NexusClient("free-key").download_link("x", "1", "2")

    def test_download_file_streams_to_destination(self) -> None:
        payload = b"abcdefghij"
        progress: list[tuple[int, int]] = []

        class ChunkedResponse:
            def __init__(self) -> None:
                self._stream = io.BytesIO(payload)
                self.headers = {"Content-Length": str(len(payload))}

            def read(self, size: int = -1) -> bytes:
                return self._stream.read(size)

            def __enter__(self) -> "ChunkedResponse":
                return self

            def __exit__(self, *args: object) -> None:
                return None

        with tempfile.TemporaryDirectory() as temp_dir:
            destination = Path(temp_dir) / "archive.zip"
            with patch(
                "modmanager.nexus.urlopen",
                return_value=ChunkedResponse(),
            ):
                result = download_file(
                    "https://example.invalid/archive.zip",
                    destination,
                    progress=lambda done, total: progress.append((done, total)),
                )

            self.assertEqual(result, destination)
            self.assertEqual(destination.read_bytes(), payload)
            self.assertFalse(destination.with_name("archive.zip.part").exists())
            self.assertEqual(progress[-1], (len(payload), len(payload)))

    def test_search_validates_query_and_paging(self) -> None:
        client = NexusClient("test-key")
        with self.assertRaises(ValueError):
            client.search_mods("teamfortress2", query="x")
        with self.assertRaises(ValueError):
            client.search_mods("teamfortress2", page=0)
        with self.assertRaises(ValueError):
            client.search_mods("teamfortress2", page_size=101)
        with self.assertRaises(ValueError):
            client.search_mods("teamfortress2", sort="unknown")

    def test_http_401_maps_to_auth_error(self) -> None:
        error = HTTPError(
            "https://api.nexusmods.com/v3/mods/search",
            401,
            "Unauthorized",
            hdrs={},
            fp=io.BytesIO(b'{"message":"invalid key"}'),
        )
        self.addCleanup(error.close)
        with patch("modmanager.nexus.urlopen", side_effect=error):
            with self.assertRaises(NexusAuthError):
                NexusClient("bad-key").search_mods("teamfortress2")

    def test_http_429_maps_to_rate_limit_error(self) -> None:
        error = HTTPError(
            "https://api.nexusmods.com/v3/mods/search",
            429,
            "Too Many Requests",
            hdrs={},
            fp=io.BytesIO(b""),
        )
        self.addCleanup(error.close)
        with patch("modmanager.nexus.urlopen", side_effect=error):
            with self.assertRaises(NexusRateLimitError):
                NexusClient("test-key").search_mods("teamfortress2")

    def test_load_api_key_from_config_file(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            config = Path(temp_dir) / "config.json"
            config.write_text(
                json.dumps({"nexus_api_key": "from-file"}),
                encoding="utf-8",
            )
            with patch.dict(
                os.environ,
                {"NEXUS_CONFIG": str(config)},
                clear=True,
            ):
                self.assertEqual(load_nexus_api_key(), "from-file")

    def test_total_pages_handles_zero_page_size(self) -> None:
        page = NexusSearchPage(
            mods=(),
            page=1,
            page_size=0,
            total_count=10,
        )
        self.assertEqual(page.total_pages, 10)

    def test_parse_mod_handles_missing_optional_objects(self) -> None:
        mod = _parse_mod(
            {
                "id": "uuid",
                "game_scoped_id": "9",
                "name": "Loose Mod",
            }
        )
        self.assertEqual(mod.mod_id, "9")
        self.assertEqual(mod.author, "")
        self.assertEqual(mod.downloads, 0)
        self.assertFalse(mod.adult)


class FakeNexusClient:
    def __init__(self) -> None:
        self.search_calls: list[dict[str, object]] = []

    def games(self) -> tuple[NexusGame, ...]:
        return (
            NexusGame(
                id=1,
                name="Team Fortress 2",
                domain="teamfortress2",
                url="https://www.nexusmods.com/teamfortress2",
            ),
        )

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
        self.search_calls.append(
            {
                "domain": game_domain,
                "query": query,
                "page": page,
                "page_size": page_size,
            }
        )
        mod = NexusMod(
            id="uuid",
            mod_id="1234",
            game_domain="teamfortress2",
            game_name="Team Fortress 2",
            name="Test Mod",
            summary="A test mod for the fake client.",
            version="1.0",
            author="Author",
            category="Gameplay",
            endorsements=12,
            downloads=345,
            unique_downloads=300,
            file_size_kb=2048,
            created_at="2024-01-01T00:00:00Z",
            updated_at="2024-02-01T00:00:00Z",
            adult=False,
            supports_vortex=True,
        )
        return NexusSearchPage(
            mods=(mod,),
            page=page,
            page_size=page_size,
            total_count=1,
        )


if __name__ == "__main__":
    unittest.main()
