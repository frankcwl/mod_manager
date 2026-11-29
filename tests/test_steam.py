from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from modmanager.steam import (
    STATE_FULLY_INSTALLED,
    STATE_UPDATE_REQUIRED,
    SteamNotFoundError,
    discover_steam,
    find_steam_root,
    human_size,
    scan_library,
    select_apps,
)


def write_manifest(
    steamapps: Path,
    appid: int,
    name: str,
    *,
    state: int = STATE_FULLY_INSTALLED,
    library: Path | None = None,
) -> None:
    install_dir = name.replace(" ", "_")
    content = f'''"AppState"
{{
    "appid"        "{appid}"
    "name"         "{name}"
    "StateFlags"   "{state}"
    "installdir"   "{install_dir}"
    "LastUpdated"  "1700000000"
    "LastPlayed"   "1700000100"
    "SizeOnDisk"   "123456789"
}}
'''
    # Steam keeps manifests at <library>/steamapps/appmanifest_<id>.acf even
    # when the library itself was supplied through libraryfolders.vdf.
    target = (library / "steamapps" if library else steamapps) / f"appmanifest_{appid}.acf"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")


class SteamDiscoveryTests(unittest.TestCase):
    def make_installation(self, temp_dir: Path) -> tuple[Path, Path]:
        root = temp_dir / "Steam"
        root_steamapps = root / "steamapps"
        root_steamapps.mkdir(parents=True)

        extra = temp_dir / "SteamLibrary"
        (extra / "steamapps").mkdir(parents=True)

        (root_steamapps / "libraryfolders.vdf").write_text(
            f'''"libraryfolders"
{{
    "0"
    {{
        "path" "{root}"
        "apps" {{ "440" "1" }}
    }}
    "1"
    {{
        "path" "{extra}"
        "apps" {{ "570" "2" }}
    }}
}}
''',
            encoding="utf-8",
        )

        write_manifest(root_steamapps, 440, "Team Fortress 2")
        write_manifest(
            root_steamapps,
            1070560,
            "Steam Linux Runtime 1.0 (scout)",
        )
        write_manifest(
            root_steamapps,
            730,
            "Counter-Strike 2",
            state=STATE_UPDATE_REQUIRED,
        )
        write_manifest(extra_steamapps := extra / "steamapps", 570, "Dota 2")
        self.assertTrue(extra_steamapps.is_dir())
        return root, extra

    def test_discovers_libraries_and_apps(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root, extra = self.make_installation(Path(temp_dir))
            installation = discover_steam(root)

        self.assertEqual(installation.root, root)
        self.assertEqual([library.path for library in installation.libraries], [root, extra])
        self.assertEqual(
            {(app.appid, app.name) for app in installation.apps},
            {
                (440, "Team Fortress 2"),
                (570, "Dota 2"),
                (730, "Counter-Strike 2"),
                (1070560, "Steam Linux Runtime 1.0 (scout)"),
            },
        )
        self.assertEqual(
            [app.appid for app in select_apps(installation.apps)],
            [570, 440],
        )
        self.assertEqual(
            [app.appid for app in select_apps(installation.apps, include_tools=True)],
            [570, 1070560, 440],
        )
        self.assertEqual(len(select_apps(installation.apps, include_incomplete=True)), 3)
        tf2 = next(app for app in installation.apps if app.appid == 440)
        self.assertTrue(tf2.is_fully_installed)
        self.assertEqual(tf2.size_on_disk, 123456789)

    def test_extra_library_argument(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            temp = Path(temp_dir)
            root = temp / "Steam"
            (root / "steamapps").mkdir(parents=True)
            extra = temp / "Extra"
            write_manifest(extra / "steamapps", 620, "Portal 2")

            installation = discover_steam(root, extra_libraries=[extra])

        self.assertEqual([library.path for library in installation.libraries], [root, extra])
        self.assertEqual([app.name for app in installation.apps], ["Portal 2"])

    def test_missing_library_manifest_and_bad_manifest_are_warnings(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "Steam"
            steamapps = root / "steamapps"
            steamapps.mkdir(parents=True)
            (steamapps / "appmanifest_broken.acf").write_text('"AppState" {', encoding="utf-8")
            (steamapps / "libraryfolders.vdf").write_text(
                '"libraryfolders" { "1" { "path" "/does/not/exist" } }',
                encoding="utf-8",
            )

            installation = discover_steam(root)

        self.assertEqual(len(installation.libraries), 2)
        self.assertFalse(installation.libraries[1].exists)
        self.assertTrue(any("appmanifest_broken.acf" in warning for warning in installation.warnings))
        self.assertTrue(any("missing steamapps" in warning for warning in installation.warnings))

    def test_duplicate_app_prefers_fully_installed_copy(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            temp = Path(temp_dir)
            root = temp / "Steam"
            root_apps = root / "steamapps"
            root_apps.mkdir(parents=True)
            extra = temp / "Extra"
            (extra / "steamapps").mkdir(parents=True)
            (root_apps / "libraryfolders.vdf").write_text(
                f'"libraryfolders" {{ "1" {{ "path" "{extra}" }} }}',
                encoding="utf-8",
            )
            write_manifest(root_apps, 440, "Team Fortress 2", state=STATE_UPDATE_REQUIRED)
            write_manifest(extra / "steamapps", 440, "Team Fortress 2")

            installation = discover_steam(root)

        self.assertEqual(len(installation.apps), 1)
        self.assertEqual(installation.apps[0].library_path, extra)
        self.assertTrue(installation.apps[0].is_fully_installed)
        self.assertTrue(any("appears in both" in warning for warning in installation.warnings))

    def test_find_steam_root_requires_valid_explicit_root(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            with self.assertRaises(SteamNotFoundError):
                find_steam_root(temp_dir)

    def test_scan_library_uses_appid_from_nonstandard_manifest_name(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            steamapps = Path(temp_dir) / "steamapps"
            steamapps.mkdir()
            (steamapps / "appmanifest_notanumber.acf").write_text(
                '"AppState" { "appid" "5" "name" "Odd" "StateFlags" "4" }',
                encoding="utf-8",
            )
            apps, warnings = scan_library(Path(temp_dir))

        self.assertEqual([app.appid for app in apps], [5])
        self.assertEqual(warnings, [])

    def test_human_size(self) -> None:
        self.assertEqual(human_size(0), "0 B")
        self.assertEqual(human_size(1024), "1.0 KiB")
        self.assertEqual(human_size(114550564954), "106.7 GiB")


if __name__ == "__main__":
    unittest.main()
