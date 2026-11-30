from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from modmanager.installer import (
    InstallError,
    InstallManifest,
    InstalledFile,
    _list_7z,
    archive_path,
    disable_file,
    disable_mod,
    disabled_mod_dir,
    downloaded_archive_count,
    enable_file,
    enable_mod,
    ensure_archive,
    extract_archive,
    install_archive,
    install_rule_for,
    installed_mod_ids,
    downloads_dir,
    state_path,
    uninstall_mod,
    wait_for_download,
)
from modmanager.gamebanana import GameBananaFile, GameBananaMod
from modmanager.nexus import NexusDownloadLink, NexusFile, NexusMod
from modmanager.steam import SteamApp
from tests.helpers import make_rune_factory_fixture


def make_app(root: Path) -> SteamApp:
    return SteamApp(
        appid=2864560,
        name="Rune Factory: Guardians of Azuma",
        installdir="Rune Factory Guardians of Azuma",
        library_path=root,
        state_flags=4,
        size_on_disk=1048576,
        last_updated=1700000000,
        last_played=1700000100,
    )


def make_mod(mod_id: str = "63", name: str = "Test Mod") -> NexusMod:
    return NexusMod(
        id="uuid",
        mod_id=mod_id,
        game_domain="runefactoryguardiansofazuma",
        game_name="Rune Factory: Guardians of Azuma",
        name=name,
        summary="A test mod.",
        version="1.0",
        author="Author",
        category="Gameplay",
        endorsements=1,
        downloads=2,
        unique_downloads=2,
        file_size_kb=1024,
        created_at="2025-01-01T00:00:00Z",
        updated_at="2025-01-02T00:00:00Z",
        adult=False,
        supports_vortex=False,
    )


def make_file(file_id: str = "207", file_name: str = "TestMod.zip") -> NexusFile:
    return NexusFile(
        file_id=file_id,
        uid="uid",
        name="Test Mod File",
        file_name=file_name,
        version="1.0",
        category_id=1,
        category_name="MAIN",
        is_primary=True,
        size_kb=1024,
        size_bytes=1048576,
        uploaded_time="2025-01-01T00:00:00Z",
        description="A test file.",
    )


def write_zip(path: Path, files: dict[str, bytes]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as bundle:
        for name, payload in files.items():
            bundle.writestr(name, payload)


class InstallerTests(unittest.TestCase):
    def test_rune_factory_rule_targets_paks_mods_directory(self) -> None:
        rule = install_rule_for(2864560, "runefactoryguardiansofazuma")
        self.assertIsNotNone(rule)
        assert rule is not None
        self.assertEqual(rule.relative_target, "Game/Content/Paks/~mods")
        self.assertIsNone(install_rule_for(2864560, "wrongdomain"))
        self.assertIsNone(install_rule_for(440, "teamfortress2"))

    def test_manager_download_path_is_inside_data_dir(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            data = Path(temp_dir) / "data"
            with patch.dict(os.environ, {"MODMANAGER_DATA_DIR": str(data)}):
                path = archive_path(
                    "runefactoryguardiansofazuma",
                    "63",
                    "TestMod.zip",
                )
        self.assertEqual(
            path,
            data / "downloads" / "runefactoryguardiansofazuma" / "63" / "TestMod.zip",
        )

    def test_install_archive_tracks_each_file_and_source(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            temp = Path(temp_dir)
            root = make_rune_factory_fixture(temp)
            app = make_app(root)
            app.install_path.mkdir(parents=True, exist_ok=True)  # type: ignore[union-attr]
            archive = temp / "TestMod.zip"
            write_zip(
                archive,
                {
                    "mods/Test.pak": b"pak",
                    "mods/Test.ucas": b"ucas",
                },
            )
            mod = make_mod()
            nexus_file = make_file()

            with patch.dict(
                os.environ,
                {"MODMANAGER_DATA_DIR": str(temp / "data")},
            ):
                result = install_archive(archive, app, install_rule_for(2864560, mod.game_domain), mod, nexus_file)  # type: ignore[arg-type]
                manifest = InstallManifest.load(state_path(app.appid))

            target = app.install_path / "Game/Content/Paks/~mods"
            self.assertEqual(result.installed, ("mods/Test.pak", "mods/Test.ucas"))
            self.assertEqual(result.conflicts, ())
            self.assertEqual((target / "mods/Test.pak").read_bytes(), b"pak")
            self.assertEqual((target / "mods/Test.ucas").read_bytes(), b"ucas")
            self.assertEqual(manifest.files["mods/Test.pak"].mod_id, "63")
            self.assertEqual(manifest.files["mods/Test.pak"].mod_name, "Test Mod")
            self.assertEqual(manifest.files["mods/Test.ucas"].file_id, "207")

    def test_existing_unmanaged_file_is_a_conflict(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            temp = Path(temp_dir)
            root = make_rune_factory_fixture(temp)
            app = make_app(root)
            target = app.install_path / "Game/Content/Paks/~mods/mods/Test.pak"  # type: ignore[operator]
            target.parent.mkdir(parents=True)
            target.write_bytes(b"old")
            archive = temp / "TestMod.zip"
            write_zip(archive, {"mods/Test.pak": b"new"})

            with patch.dict(os.environ, {"MODMANAGER_DATA_DIR": str(temp / "data")}):
                result = install_archive(
                    archive,
                    app,
                    install_rule_for(2864560, make_mod().game_domain),  # type: ignore[arg-type]
                    make_mod(),
                    make_file(),
                )

            self.assertEqual(result.installed, ())
            self.assertEqual(result.conflicts, ("mods/Test.pak",))
            self.assertEqual(target.read_bytes(), b"old")

    def test_same_source_reinstall_overwrites_its_own_files(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            temp = Path(temp_dir)
            root = make_rune_factory_fixture(temp)
            app = make_app(root)
            app.install_path.mkdir(parents=True, exist_ok=True)  # type: ignore[union-attr]
            archive = temp / "TestMod.zip"
            write_zip(archive, {"mods/Test.pak": b"first"})

            with patch.dict(os.environ, {"MODMANAGER_DATA_DIR": str(temp / "data")}):
                install_archive(
                    archive,
                    app,
                    install_rule_for(2864560, make_mod().game_domain),  # type: ignore[arg-type]
                    make_mod(),
                    make_file(),
                )
                write_zip(archive, {"mods/Test.pak": b"second"})
                result = install_archive(
                    archive,
                    app,
                    install_rule_for(2864560, make_mod().game_domain),  # type: ignore[arg-type]
                    make_mod(),
                    make_file(),
                )

            self.assertEqual(result.installed, ())
            self.assertEqual(result.overwritten, ("mods/Test.pak",))
            self.assertEqual(result.conflicts, ())

    def test_disable_and_enable_individual_files(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            temp = Path(temp_dir)
            root = make_rune_factory_fixture(temp)
            app = make_app(root)
            app.install_path.mkdir(parents=True, exist_ok=True)  # type: ignore[union-attr]
            archive = temp / "TestMod.zip"
            write_zip(
                archive,
                {
                    "mods/Test.pak": b"pak",
                    "mods/Test.ucas": b"ucas",
                },
            )
            rule = install_rule_for(2864560, make_mod().game_domain)
            mod = make_mod()

            with patch.dict(os.environ, {"MODMANAGER_DATA_DIR": str(temp / "data")}):
                install_archive(archive, app, rule, mod, make_file())  # type: ignore[arg-type]
                target_root = app.install_path / "Game/Content/Paks/~mods"  # type: ignore[operator]
                backup_root = disabled_mod_dir(app.appid, mod.mod_id)

                disabled = disable_file(app.appid, "mods/Test.pak")
                manifest = InstallManifest.load(state_path(app.appid))

                self.assertFalse(disabled.enabled)
                self.assertTrue(disabled.changed)
                self.assertEqual(disabled.relative_path, "mods/Test.pak")
                self.assertFalse((target_root / "mods/Test.pak").exists())
                self.assertTrue((backup_root / "mods/Test.pak").is_file())
                self.assertFalse(manifest.files["mods/Test.pak"].enabled)
                self.assertTrue(manifest.files["mods/Test.ucas"].enabled)
                self.assertTrue((target_root / "mods/Test.ucas").is_file())
                self.assertEqual(manifest.mod_state_label(mod.mod_id), "部分启用 1/2")

                enabled = enable_file(app.appid, "mods/Test.pak")
                manifest = InstallManifest.load(state_path(app.appid))

            self.assertTrue(enabled.enabled)
            self.assertTrue(enabled.changed)
            self.assertEqual((target_root / "mods/Test.pak").read_bytes(), b"pak")
            self.assertFalse((backup_root / "mods/Test.pak").exists())
            self.assertTrue(manifest.files["mods/Test.pak"].enabled)
            self.assertEqual(manifest.mod_state_label(mod.mod_id), "全部启用")

    def test_enable_file_reports_target_conflict(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            temp = Path(temp_dir)
            root = make_rune_factory_fixture(temp)
            app = make_app(root)
            app.install_path.mkdir(parents=True, exist_ok=True)  # type: ignore[union-attr]
            archive = temp / "TestMod.zip"
            write_zip(archive, {"mods/Test.pak": b"pak"})
            rule = install_rule_for(2864560, make_mod().game_domain)
            mod = make_mod()

            with patch.dict(os.environ, {"MODMANAGER_DATA_DIR": str(temp / "data")}):
                install_archive(archive, app, rule, mod, make_file())  # type: ignore[arg-type]
                target_root = app.install_path / "Game/Content/Paks/~mods"  # type: ignore[operator]
                disable_file(app.appid, "mods/Test.pak")
                (target_root / "mods/Test.pak").mkdir(parents=True)

                result = enable_file(app.appid, "mods/Test.pak")
                manifest = InstallManifest.load(state_path(app.appid))

            self.assertFalse(result.enabled)
            self.assertEqual(result.conflicts, ("mods/Test.pak",))
            self.assertFalse(manifest.files["mods/Test.pak"].enabled)
            self.assertTrue((target_root / "mods/Test.pak").is_dir())


    def test_install_same_filename_in_different_directory_conflicts(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            temp = Path(temp_dir)
            root = make_rune_factory_fixture(temp)
            app = make_app(root)
            app.install_path.mkdir(parents=True, exist_ok=True)  # type: ignore[union-attr]
            rule = install_rule_for(2864560, make_mod().game_domain)  # type: ignore[arg-type]
            target_root = app.install_path / "Game/Content/Paks/~mods"  # type: ignore[operator]

            with patch.dict(os.environ, {"MODMANAGER_DATA_DIR": str(temp / "data")}):
                first_archive = temp / "First.zip"
                write_zip(first_archive, {"mods/A/Shared.pak": b"old"})
                first = install_archive(
                    first_archive,
                    app,
                    rule,  # type: ignore[arg-type]
                    make_mod(),
                    make_file(),
                )

                second_archive = temp / "Second.zip"
                write_zip(second_archive, {"mods/B/Shared.pak": b"new"})
                second = install_archive(
                    second_archive,
                    app,
                    rule,  # type: ignore[arg-type]
                    make_mod(mod_id="99", name="Other Mod"),
                    make_file(file_id="208"),
                )

            self.assertEqual(first.installed, ("mods/A/Shared.pak",))
            self.assertEqual(first.conflicts, ())
            self.assertEqual(second.installed, ())
            self.assertEqual(second.conflicts, ("mods/B/Shared.pak",))
            self.assertEqual((target_root / "mods/A/Shared.pak").read_bytes(), b"old")
            self.assertFalse((target_root / "mods/B/Shared.pak").exists())

    def test_same_mod_duplicate_names_install_second_disabled(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            temp = Path(temp_dir)
            root = make_rune_factory_fixture(temp)
            app = make_app(root)
            app.install_path.mkdir(parents=True, exist_ok=True)  # type: ignore[union-attr]
            target_root = app.install_path / "Game/Content/Paks/~mods"  # type: ignore[operator]
            archive = temp / "Variants.zip"
            write_zip(
                archive,
                {
                    "mods/A/Shared.pak": b"a",
                    "mods/B/Shared.pak": b"b",
                },
            )
            rule = install_rule_for(2864560, make_mod().game_domain)  # type: ignore[arg-type]

            with patch.dict(os.environ, {"MODMANAGER_DATA_DIR": str(temp / "data")}):
                result = install_archive(
                    archive,
                    app,
                    rule,  # type: ignore[arg-type]
                    make_mod(),
                    make_file(),
                )
                manifest = InstallManifest.load(state_path(app.appid))
                backup_root = disabled_mod_dir(app.appid, "63")

            self.assertEqual(result.installed, ("mods/A/Shared.pak",))
            self.assertEqual(result.disabled, ("mods/B/Shared.pak",))
            self.assertEqual(result.conflicts, ())
            self.assertEqual(manifest.mod_conflict_count("63"), 0)
            self.assertEqual(manifest.conflict_paths(), set())
            self.assertTrue(manifest.files["mods/A/Shared.pak"].enabled)
            self.assertFalse(manifest.files["mods/B/Shared.pak"].enabled)
            self.assertFalse((target_root / "mods/B/Shared.pak").exists())
            self.assertEqual(
                (backup_root / "mods/B/Shared.pak").read_bytes(),
                b"b",
            )

    def test_enable_file_and_mod_detect_same_filename_across_mods(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            temp = Path(temp_dir)
            root = make_rune_factory_fixture(temp)
            app = make_app(root)
            app.install_path.mkdir(parents=True, exist_ok=True)  # type: ignore[union-attr]
            rule = install_rule_for(2864560, make_mod().game_domain)  # type: ignore[arg-type]

            with patch.dict(os.environ, {"MODMANAGER_DATA_DIR": str(temp / "data")}):
                first_archive = temp / "First.zip"
                write_zip(first_archive, {"mods/A/Shared.pak": b"old"})
                install_archive(
                    first_archive,
                    app,
                    rule,  # type: ignore[arg-type]
                    make_mod(),
                    make_file(),
                )
                disable_file(app.appid, "mods/A/Shared.pak")

                second_archive = temp / "Second.zip"
                write_zip(second_archive, {"mods/B/Shared.pak": b"new"})
                install_archive(
                    second_archive,
                    app,
                    rule,  # type: ignore[arg-type]
                    make_mod(mod_id="99", name="Other Mod"),
                    make_file(file_id="208"),
                )

                file_result = enable_file(app.appid, "mods/A/Shared.pak")
                mod_result = enable_mod(app.appid, "63")
                disable_mod(app.appid, "99")
                enabled = enable_mod(app.appid, "63")
                manifest = InstallManifest.load(state_path(app.appid))

            self.assertEqual(
                file_result.conflicts, ("mods/B/Shared.pak",)
            )
            self.assertEqual(mod_result.conflicts, ("mods/A/Shared.pak",))
            self.assertTrue(enabled.changed)
            self.assertTrue(manifest.files["mods/A/Shared.pak"].enabled)
            self.assertFalse(manifest.files["mods/B/Shared.pak"].enabled)

    def test_disable_and_enable_whole_mod(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            temp = Path(temp_dir)
            root = make_rune_factory_fixture(temp)
            app = make_app(root)
            app.install_path.mkdir(parents=True, exist_ok=True)  # type: ignore[union-attr]
            archive = temp / "TestMod.zip"
            write_zip(
                archive,
                {
                    "mods/Test.pak": b"pak",
                    "mods/Test.ucas": b"ucas",
                },
            )
            rule = install_rule_for(2864560, make_mod().game_domain)  # type: ignore[arg-type]
            target_root = app.install_path / "Game/Content/Paks/~mods"  # type: ignore[operator]

            with patch.dict(os.environ, {"MODMANAGER_DATA_DIR": str(temp / "data")}):
                backup_root = disabled_mod_dir(app.appid, "63")
                install_archive(
                    archive,
                    app,
                    rule,  # type: ignore[arg-type]
                    make_mod(),
                    make_file(),
                )
                disabled = disable_mod(app.appid, "63")
                manifest = InstallManifest.load(state_path(app.appid))
                self.assertEqual(manifest.mod_state_label("63"), "全部禁用")
                self.assertFalse((target_root / "mods/Test.pak").exists())
                self.assertTrue((backup_root / "mods/Test.pak").is_file())

                enabled = enable_mod(app.appid, "63")
                manifest = InstallManifest.load(state_path(app.appid))

            self.assertEqual(disabled.moved, ("mods/Test.pak", "mods/Test.ucas"))
            self.assertTrue(enabled.changed)
            self.assertEqual(enabled.internal_conflicts, ())
            self.assertEqual(manifest.mod_state_label("63"), "全部启用")
            self.assertEqual((target_root / "mods/Test.pak").read_bytes(), b"pak")

    def test_enable_mod_reports_internal_duplicate_filenames(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            temp = Path(temp_dir)
            root = make_rune_factory_fixture(temp)
            app = make_app(root)
            app.install_path.mkdir(parents=True, exist_ok=True)  # type: ignore[union-attr]
            archive = temp / "Variants.zip"
            write_zip(
                archive,
                {
                    "mods/A/Shared.pak": b"a",
                    "mods/B/Shared.pak": b"b",
                },
            )
            rule = install_rule_for(2864560, make_mod().game_domain)  # type: ignore[arg-type]

            with patch.dict(os.environ, {"MODMANAGER_DATA_DIR": str(temp / "data")}):
                install_archive(
                    archive,
                    app,
                    rule,  # type: ignore[arg-type]
                    make_mod(),
                    make_file(),
                )
                disable_mod(app.appid, "63")
                enabled = enable_mod(app.appid, "63")
                manifest = InstallManifest.load(state_path(app.appid))

            self.assertTrue(enabled.changed)
            self.assertEqual(
                enabled.internal_conflicts,
                ("mods/B/Shared.pak",),
            )
            self.assertTrue(manifest.files["mods/A/Shared.pak"].enabled)
            self.assertFalse(manifest.files["mods/B/Shared.pak"].enabled)

    def test_install_cannot_take_over_disabled_file_path(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            temp = Path(temp_dir)
            root = make_rune_factory_fixture(temp)
            app = make_app(root)
            app.install_path.mkdir(parents=True, exist_ok=True)  # type: ignore[union-attr]
            archive = temp / "TestMod.zip"
            write_zip(archive, {"mods/Test.pak": b"old"})
            rule = install_rule_for(2864560, make_mod().game_domain)
            mod = make_mod()

            with patch.dict(os.environ, {"MODMANAGER_DATA_DIR": str(temp / "data")}):
                install_archive(archive, app, rule, mod, make_file())  # type: ignore[arg-type]
                disable_file(app.appid, "mods/Test.pak")
                write_zip(archive, {"mods/Test.pak": b"new"})
                other = make_mod(mod_id="99", name="Other Mod")
                result = install_archive(archive, app, rule, other, make_file(file_id="208"))  # type: ignore[arg-type]
                manifest = InstallManifest.load(state_path(app.appid))

            self.assertEqual(result.installed, ())
            self.assertEqual(result.conflicts, ("mods/Test.pak",))
            self.assertEqual(manifest.files["mods/Test.pak"].mod_id, "63")
            self.assertFalse(manifest.files["mods/Test.pak"].enabled)

    def test_mod_state_label_for_partial_enablement(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            temp = Path(temp_dir)
            root = make_rune_factory_fixture(temp)
            app = make_app(root)
            app.install_path.mkdir(parents=True, exist_ok=True)  # type: ignore[union-attr]
            archive = temp / "TestMod.zip"
            write_zip(
                archive,
                {
                    "mods/Test.pak": b"pak",
                    "mods/Test.ucas": b"ucas",
                },
            )
            rule = install_rule_for(2864560, make_mod().game_domain)
            mod = make_mod()

            with patch.dict(os.environ, {"MODMANAGER_DATA_DIR": str(temp / "data")}):
                install_archive(archive, app, rule, mod, make_file())  # type: ignore[arg-type]
                disable_file(app.appid, "mods/Test.pak")
                manifest = InstallManifest.load(state_path(app.appid))
                self.assertEqual(manifest.mod_state_label(mod.mod_id), "部分启用 1/2")

                disable_file(app.appid, "mods/Test.ucas")
                manifest = InstallManifest.load(state_path(app.appid))
                self.assertEqual(manifest.mod_state_label(mod.mod_id), "全部禁用")

                enable_file(app.appid, "mods/Test.pak")
                enable_file(app.appid, "mods/Test.ucas")
                manifest = InstallManifest.load(state_path(app.appid))
                self.assertEqual(manifest.mod_state_label(mod.mod_id), "全部启用")

    def test_legacy_disabled_mods_migrates_to_disabled_files(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "installed.json"
            path.write_text(
                json.dumps({
                    "appid": 2864560,
                    "game_name": "Rune Factory: Guardians of Azuma",
                    "game_domain": "runefactoryguardiansofazuma",
                    "install_root": "/tmp/mods",
                    "files": [
                        {
                            "relative_path": "mods/A.pak",
                            "mod_id": "63",
                            "mod_name": "Old Mod",
                            "file_id": "1",
                            "file_name": "Old.zip",
                            "archive": "/tmp/Old.zip",
                            "installed_at": "2026-01-01T00:00:00+00:00",
                        },
                        {
                            "relative_path": "mods/B.pak",
                            "mod_id": "99",
                            "mod_name": "Other Mod",
                            "file_id": "2",
                            "file_name": "Other.zip",
                            "archive": "/tmp/Other.zip",
                            "installed_at": "2026-01-01T00:00:00+00:00",
                        },
                    ],
                    "disabled_mods": ["63"],
                }),
                encoding="utf-8",
            )

            manifest = InstallManifest.load(path)
            self.assertFalse(manifest.files["mods/A.pak"].enabled)
            self.assertTrue(manifest.files["mods/B.pak"].enabled)

            manifest.save(path)
            saved = json.loads(path.read_text(encoding="utf-8"))
            self.assertNotIn("disabled_mods", saved)
            self.assertFalse(saved["files"][0]["enabled"])
            self.assertTrue(saved["files"][1]["enabled"])

    def test_zip_path_traversal_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            temp = Path(temp_dir)
            archive = temp / "evil.zip"
            write_zip(archive, {"../escaped.txt": b"bad"})
            staging = temp / "staging"
            with self.assertRaises(InstallError):
                extract_archive(archive, staging)
            self.assertFalse((temp / "escaped.txt").exists())

    def test_7z_listing_skips_archive_header_and_directories(self) -> None:
        listing = """7-Zip 26.00 (x64) : Copyright (c) 1999-2026 Igor Pavlov : 2026-02-12

Listing archive: /tmp/TestMod.7z

--
Path = /tmp/TestMod.7z
Type = 7z
Physical Size = 172
Headers Size = 165
Method = LZMA2:12
Solid = -
Blocks = 1

----------
Path = mods
Size = 0
Attributes = D drwxrwxr-x
CRC = 
Method = 

Path = mods/Test.pak
Size = 3
Packed Size = 7
Attributes = A -rw-rw-r--
CRC = 0D365374
Method = LZMA2:12
Block = 0
"""
        completed = subprocess.CompletedProcess(
            args=["7z", "l"],
            returncode=0,
            stdout=listing,
            stderr="",
        )
        with patch("modmanager.installer._run_tool", return_value=completed):
            names = _list_7z(Path("TestMod.7z"), "7z")

        self.assertEqual(names, ["mods/Test.pak"])

    @unittest.skipUnless(
        shutil.which("7z") or shutil.which("7zz") or shutil.which("7za"),
        "7z command is not installed",
    )
    def test_extract_real_7z_archive(self) -> None:
        tool = shutil.which("7z") or shutil.which("7zz") or shutil.which("7za")
        assert tool is not None
        with tempfile.TemporaryDirectory() as temp_dir:
            temp = Path(temp_dir)
            source = temp / "src"
            (source / "mods").mkdir(parents=True)
            (source / "mods" / "Test.pak").write_bytes(b"pak")
            (source / "mods" / "Test.ucas").write_bytes(b"ucas")
            archive = temp / "TestMod.7z"
            subprocess.run(
                [tool, "a", "-t7z", str(archive), "mods"],
                cwd=source,
                check=True,
                capture_output=True,
            )
            staging = temp / "staging"
            files = extract_archive(archive, staging)

            self.assertEqual(files, ("mods/Test.pak", "mods/Test.ucas"))
            self.assertEqual((staging / "mods" / "Test.pak").read_bytes(), b"pak")

    def test_wait_for_download_moves_new_matching_file(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            temp = Path(temp_dir)
            watch = temp / "Downloads"
            watch.mkdir()
            destination = temp / "manager" / "Mod.zip"

            def create_file() -> None:
                time.sleep(0.2)
                (watch / "Mod.zip").write_bytes(b"zip")

            thread = threading.Thread(target=create_file)
            thread.start()
            result = wait_for_download(
                "Mod.zip",
                destination,
                watch_dir=watch,
                timeout=3.0,
                poll_interval=0.1,
                settle_time=0.1,
            )
            thread.join()

            self.assertEqual(result, destination)
            self.assertEqual(destination.read_bytes(), b"zip")
            self.assertFalse((watch / "Mod.zip").exists())

    def test_wait_for_download_accepts_browser_duplicate_name(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            temp = Path(temp_dir)
            watch = temp / "Downloads"
            watch.mkdir()
            destination = temp / "manager" / "Mod.zip"

            def create_file() -> None:
                time.sleep(0.2)
                (watch / "Mod (1).zip").write_bytes(b"zip")

            thread = threading.Thread(target=create_file)
            thread.start()
            result = wait_for_download(
                "Mod.zip",
                destination,
                watch_dir=watch,
                timeout=3.0,
                poll_interval=0.1,
                settle_time=0.1,
            )
            thread.join()

            self.assertEqual(result, destination)
            self.assertEqual(destination.read_bytes(), b"zip")

    def test_wait_for_download_ignores_old_duplicate_file(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            temp = Path(temp_dir)
            watch = temp / "Downloads"
            watch.mkdir()
            (watch / "Mod (1).zip").write_bytes(b"old")
            destination = temp / "manager" / "Mod.zip"

            result = wait_for_download(
                "Mod.zip",
                destination,
                watch_dir=watch,
                timeout=0.2,
                poll_interval=0.05,
                settle_time=0.1,
            )

            self.assertIsNone(result)
            self.assertFalse(destination.exists())
            self.assertEqual((watch / "Mod (1).zip").read_bytes(), b"old")

    def test_uninstall_mod_removes_only_recorded_mod_files(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            temp = Path(temp_dir)
            install_root = temp / "install"
            (install_root / "mods").mkdir(parents=True)
            first = install_root / "mods" / "First.pak"
            second = install_root / "mods" / "Second.pak"
            first.write_bytes(b"first")
            second.write_bytes(b"second")

            manifest = InstallManifest(
                appid=2864560,
                game_name="Rune Factory: Guardians of Azuma",
                game_domain="runefactoryguardiansofazuma",
                install_root=str(install_root),
            )
            manifest.files["mods/First.pak"] = InstalledFile(
                relative_path="mods/First.pak",
                mod_id="63",
                mod_name="First Mod",
                file_id="207",
                file_name="First.zip",
                archive=str(temp / "First.zip"),
                installed_at="2026-01-01T00:00:00+00:00",
            )
            manifest.files["mods/Second.pak"] = InstalledFile(
                relative_path="mods/Second.pak",
                mod_id="64",
                mod_name="Second Mod",
                file_id="208",
                file_name="Second.zip",
                archive=str(temp / "Second.zip"),
                installed_at="2026-01-01T00:00:00+00:00",
            )

            with patch.dict(
                os.environ, {"MODMANAGER_DATA_DIR": str(temp / "data")}
            ):
                manifest.save(state_path(2864560))
                cache = downloads_dir("runefactoryguardiansofazuma", "63")
                cache.mkdir(parents=True)
                (cache / "First.zip").write_bytes(b"archive")
                result = uninstall_mod(2864560, "63")
                reloaded = InstallManifest.load(state_path(2864560))

            self.assertEqual(result.removed, ("mods/First.pak",))
            self.assertEqual(result.missing, ())
            self.assertEqual(result.archives_removed, ("First.zip",))
            self.assertFalse(cache.exists())
            self.assertFalse(first.exists())
            self.assertTrue(second.exists())
            self.assertNotIn("mods/First.pak", reloaded.files)
            self.assertIn("mods/Second.pak", reloaded.files)

    def test_installed_mod_ids_lists_only_recorded_mods(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            temp = Path(temp_dir)
            manifest = InstallManifest(
                appid=2864560,
                game_name="Rune Factory: Guardians of Azuma",
                game_domain="runefactoryguardiansofazuma",
                install_root=str(temp / "install"),
            )
            manifest.files["mods/First.pak"] = InstalledFile(
                relative_path="mods/First.pak",
                mod_id="63",
                mod_name="First Mod",
                file_id="207",
                file_name="First.zip",
                archive=str(temp / "First.zip"),
                installed_at="2026-01-01T00:00:00+00:00",
            )
            manifest.files["mods/Second.pak"] = InstalledFile(
                relative_path="mods/Second.pak",
                mod_id="64",
                mod_name="Second Mod",
                file_id="208",
                file_name="Second.zip",
                archive=str(temp / "Second.zip"),
                installed_at="2026-01-01T00:00:00+00:00",
            )
            with patch.dict(
                os.environ, {"MODMANAGER_DATA_DIR": str(temp / "data")}
            ):
                manifest.save(state_path(2864560))
                self.assertEqual(installed_mod_ids(2864560), {"63", "64"})
                uninstall_mod(2864560, "63")
                self.assertEqual(installed_mod_ids(2864560), {"64"})

    def test_uninstall_removes_gamebanana_archive(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            temp = Path(temp_dir)
            root = make_rune_factory_fixture(temp)
            data = temp / "data"
            mod = GameBananaMod(
                mod_id="777",
                name="GB Test Mod",
                profile_url="https://gamebanana.com/mods/777",
                submitter="Author",
                category="Skins",
                version="1.0",
                likes=1,
                views=2,
                added_at=0,
                updated_at=0,
                has_files=True,
            )
            file = GameBananaFile(
                file_id="888",
                file_name="GB.zip",
                size_bytes=4,
                download_url="https://gamebanana.com/dl/888",
                md5="",
                download_count=1,
                uploaded_at=0,
            )
            with patch.dict(os.environ, {"MODMANAGER_DATA_DIR": str(data)}):
                archive = archive_path("gamebanana-11534", "777", "GB.zip")
                archive.parent.mkdir(parents=True)
                with zipfile.ZipFile(archive, "w") as zipped:
                    zipped.writestr("mods/GB.pak", b"gb")
                app = make_app(root)
                rule = install_rule_for(app.appid, "runefactoryguardiansofazuma")
                self.assertIsNotNone(rule)
                assert rule is not None
                install_archive(archive, app, rule, mod, file)
                result = uninstall_mod(2864560, "777")
                self.assertFalse(archive.exists())
            self.assertIn("GB.zip", result.archives_removed)

    def test_uninstall_without_records_still_removes_download_cache(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            temp = Path(temp_dir)
            manifest = InstallManifest(
                appid=2864560,
                game_name="Rune Factory: Guardians of Azuma",
                game_domain="runefactoryguardiansofazuma",
                install_root=str(temp / "install"),
            )
            with patch.dict(
                os.environ, {"MODMANAGER_DATA_DIR": str(temp / "data")}
            ):
                manifest.save(state_path(2864560))
                cache = downloads_dir("runefactoryguardiansofazuma", "63")
                cache.mkdir(parents=True)
                (cache / "Old.zip").write_bytes(b"archive")
                result = uninstall_mod(2864560, "63")

            self.assertEqual(result.removed, ())
            self.assertEqual(result.archives_removed, ("Old.zip",))
            self.assertFalse(cache.exists())

    def test_ensure_archive_reuses_manager_owned_download(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            temp = Path(temp_dir)
            data = temp / "data"

            class NoNetworkClient:
                def download_link(self, *args: object) -> tuple[NexusDownloadLink, ...]:
                    raise AssertionError("download_link should not be called")

            with patch.dict(os.environ, {"MODMANAGER_DATA_DIR": str(data)}):
                destination = archive_path(
                    "runefactoryguardiansofazuma",
                    "63",
                    "TestMod.zip",
                )
                destination.parent.mkdir(parents=True)
                destination.write_bytes(b"zip")
                path, existed = ensure_archive(
                    NoNetworkClient(),  # type: ignore[arg-type]
                    "runefactoryguardiansofazuma",
                    make_mod(),
                    make_file(),
                )

            self.assertEqual(path, destination)
            self.assertTrue(existed)


if __name__ == "__main__":
    unittest.main()
