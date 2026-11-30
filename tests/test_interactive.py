from __future__ import annotations

import io
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from modmanager.installer import (
    InstallManifest,
    InstalledFile,
    disabled_mod_dir,
    state_path,
)
from modmanager.gamebanana import GameBananaGame
from modmanager.interactive import run_interactive
from tests.helpers import make_fixture, make_rune_factory_fixture
from tests.test_gamebanana import FakeGameBananaClient
from tests.test_nexus import FakeNexusClient


class FakeInput:
    def __init__(self, values: list[str]) -> None:
        self.values = iter(values)
        self.prompts: list[str] = []

    def __call__(self, prompt: str) -> str:
        self.prompts.append(prompt)
        return next(self.values)


class InteractiveTests(unittest.TestCase):
    def run_session(
        self,
        root: Path,
        inputs: list[str],
        **kwargs: object,
    ) -> tuple[int, str, FakeInput]:
        fake_input = FakeInput(inputs)
        output = io.StringIO()
        with redirect_stdout(output):
            code = run_interactive(
                steam_root=str(root),
                input_fn=fake_input,
                tty=False,
                **kwargs,
            )
        return code, output.getvalue(), fake_input

    def test_game_detail_lists_installed_mods(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            temp = Path(temp_dir)
            root = make_rune_factory_fixture(temp)
            data = temp / "data"
            install_root = (
                root
                / "steamapps"
                / "common"
                / "Rune Factory Guardians of Azuma"
                / "Game"
                / "Content"
                / "Paks"
                / "~mods"
            )
            (install_root / "mods").mkdir(parents=True)
            target = install_root / "mods" / "Test.pak"
            target.write_bytes(b"pak")

            manifest = InstallManifest(
                appid=2864560,
                game_name="Rune Factory: Guardians of Azuma",
                game_domain="runefactoryguardiansofazuma",
                install_root=str(install_root),
            )
            manifest.files["mods/Test.pak"] = InstalledFile(
                relative_path="mods/Test.pak",
                mod_id="63",
                mod_name="Test Mod",
                file_id="207",
                file_name="TestMod.zip",
                archive=str(temp / "TestMod.zip"),
                installed_at="2026-01-01T00:00:00+00:00",
            )

            with patch.dict(os.environ, {"MODMANAGER_DATA_DIR": str(data)}):
                manifest.save(state_path(2864560))
                code, output, _ = self.run_session(
                    root,
                    ["1", "m", "1", "q", "q", "q", "q"],
                )

            self.assertEqual(code, 0)
            self.assertIn("已安装 Mod", output)
            self.assertIn("Test Mod", output)
            self.assertIn("mods/Test.pak", output)
            self.assertIn("Game/Content/Paks/~mods", output)
            self.assertIn(
                "https://www.nexusmods.com/runefactoryguardiansofazuma/mods/63",
                output,
            )

    def test_installed_mod_can_be_disabled_and_enabled(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            temp = Path(temp_dir)
            root = make_rune_factory_fixture(temp)
            data = temp / "data"
            install_root = (
                root
                / "steamapps"
                / "common"
                / "Rune Factory Guardians of Azuma"
                / "Game"
                / "Content"
                / "Paks"
                / "~mods"
            )
            target = install_root / "mods" / "Test.pak"
            target.parent.mkdir(parents=True)
            target.write_bytes(b"pak")
            manifest = InstallManifest(
                appid=2864560,
                game_name="Rune Factory: Guardians of Azuma",
                game_domain="runefactoryguardiansofazuma",
                install_root=str(install_root),
            )
            manifest.files["mods/Test.pak"] = InstalledFile(
                relative_path="mods/Test.pak",
                mod_id="63",
                mod_name="Test Mod",
                file_id="207",
                file_name="TestMod.zip",
                archive=str(temp / "TestMod.zip"),
                installed_at="2026-01-01T00:00:00+00:00",
            )

            with patch.dict(os.environ, {"MODMANAGER_DATA_DIR": str(data)}):
                manifest.save(state_path(2864560))
                code, output, _ = self.run_session(
                    root,
                    ["1", "m", "1", "d 1", "", "e 1", "", "q", "q", "q", "q"],
                )
                manifest = InstallManifest.load(state_path(2864560))
                backup_root = disabled_mod_dir(2864560, "63")

            self.assertEqual(code, 0)
            self.assertIn("已禁用。", output)
            self.assertIn("已启用。", output)
            self.assertTrue(target.is_file())
            self.assertFalse(backup_root.exists())
            self.assertTrue(manifest.files["mods/Test.pak"].enabled)


    def test_installed_mod_can_be_disabled_and_enabled_as_a_whole(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            temp = Path(temp_dir)
            root = make_rune_factory_fixture(temp)
            data = temp / "data"
            install_root = (
                root
                / "steamapps"
                / "common"
                / "Rune Factory Guardians of Azuma"
                / "Game"
                / "Content"
                / "Paks"
                / "~mods"
            )
            target = install_root / "mods" / "Test.pak"
            target.parent.mkdir(parents=True)
            target.write_bytes(b"pak")
            manifest = InstallManifest(
                appid=2864560,
                game_name="Rune Factory: Guardians of Azuma",
                game_domain="runefactoryguardiansofazuma",
                install_root=str(install_root),
            )
            manifest.files["mods/Test.pak"] = InstalledFile(
                relative_path="mods/Test.pak",
                mod_id="63",
                mod_name="Test Mod",
                file_id="207",
                file_name="TestMod.zip",
                archive=str(temp / "TestMod.zip"),
                installed_at="2026-01-01T00:00:00+00:00",
            )

            with patch.dict(os.environ, {"MODMANAGER_DATA_DIR": str(data)}):
                manifest.save(state_path(2864560))
                code, output, _ = self.run_session(
                    root,
                    ["1", "m", "d 1", "", "e 1", "", "q", "q", "q", "q"],
                )
                manifest = InstallManifest.load(state_path(2864560))
                backup_root = disabled_mod_dir(2864560, "63")

            self.assertEqual(code, 0)
            self.assertIn("已禁用 1 个文件", output)
            self.assertIn("已启用 1 个文件", output)
            self.assertTrue(target.is_file())
            self.assertFalse(backup_root.exists())
            self.assertTrue(manifest.files["mods/Test.pak"].enabled)


    def test_multiple_mods_can_be_toggled_in_one_command(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            temp = Path(temp_dir)
            root = make_rune_factory_fixture(temp)
            data = temp / "data"
            install_root = (
                root
                / "steamapps"
                / "common"
                / "Rune Factory Guardians of Azuma"
                / "Game"
                / "Content"
                / "Paks"
                / "~mods"
            )
            manifest = InstallManifest(
                appid=2864560,
                game_name="Rune Factory: Guardians of Azuma",
                game_domain="runefactoryguardiansofazuma",
                install_root=str(install_root),
            )
            for relative, mod_id, name in (
                ("mods/A.pak", "14", "Mod A"),
                ("mods/B.pak", "83", "Mod B"),
            ):
                target = install_root / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(b"data")
                manifest.files[relative] = InstalledFile(
                    relative_path=relative,
                    mod_id=mod_id,
                    mod_name=name,
                    file_id="207",
                    file_name="TestMod.zip",
                    archive=str(temp / "TestMod.zip"),
                    installed_at="2026-01-01T00:00:00+00:00",
                )

            with patch.dict(os.environ, {"MODMANAGER_DATA_DIR": str(data)}):
                manifest.save(state_path(2864560))
                code, output, _ = self.run_session(
                    root,
                    [
                        "1", "m", "d 1 2", "", "e 1 2", "",
                        "q", "q", "q", "q",
                    ],
                )
                manifest = InstallManifest.load(state_path(2864560))

            self.assertEqual(code, 0)
            self.assertIn("[1] Mod A: 已禁用 1 个文件。", output)
            self.assertIn("[2] Mod B: 已禁用 1 个文件。", output)
            self.assertIn("[1] Mod A: 已启用 1 个文件。", output)
            self.assertIn("[2] Mod B: 已启用 1 个文件。", output)
            self.assertTrue(all(record.enabled for record in manifest.files.values()))

    def test_multiple_files_can_be_toggled_in_one_command(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            temp = Path(temp_dir)
            root = make_rune_factory_fixture(temp)
            data = temp / "data"
            install_root = (
                root
                / "steamapps"
                / "common"
                / "Rune Factory Guardians of Azuma"
                / "Game"
                / "Content"
                / "Paks"
                / "~mods"
            )
            manifest = InstallManifest(
                appid=2864560,
                game_name="Rune Factory: Guardians of Azuma",
                game_domain="runefactoryguardiansofazuma",
                install_root=str(install_root),
            )
            for relative in ("mods/A.pak", "mods/B.pak"):
                target = install_root / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(b"data")
                manifest.files[relative] = InstalledFile(
                    relative_path=relative,
                    mod_id="63",
                    mod_name="Test Mod",
                    file_id="207",
                    file_name="TestMod.zip",
                    archive=str(temp / "TestMod.zip"),
                    installed_at="2026-01-01T00:00:00+00:00",
                )

            with patch.dict(os.environ, {"MODMANAGER_DATA_DIR": str(data)}):
                manifest.save(state_path(2864560))
                code, output, _ = self.run_session(
                    root,
                    [
                        "1", "m", "1", "d 1 2", "", "e 1 2", "",
                        "q", "q", "q", "q",
                    ],
                )
                manifest = InstallManifest.load(state_path(2864560))

            self.assertEqual(code, 0)
            self.assertIn("[1] mods/A.pak: 已禁用。", output)
            self.assertIn("[2] mods/B.pak: 已禁用。", output)
            self.assertIn("[1] mods/A.pak: 已启用。", output)
            self.assertIn("[2] mods/B.pak: 已启用。", output)
            self.assertTrue(all(record.enabled for record in manifest.files.values()))

    def test_whole_mod_enable_skips_later_internal_duplicate(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            temp = Path(temp_dir)
            root = make_rune_factory_fixture(temp)
            data = temp / "data"
            install_root = (
                root
                / "steamapps"
                / "common"
                / "Rune Factory Guardians of Azuma"
                / "Game"
                / "Content"
                / "Paks"
                / "~mods"
            )
            manifest = InstallManifest(
                appid=2864560,
                game_name="Rune Factory: Guardians of Azuma",
                game_domain="runefactoryguardiansofazuma",
                install_root=str(install_root),
            )
            for relative in ("mods/A/Shared.pak", "mods/B/Shared.pak"):
                target = install_root / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(b"data")
                manifest.files[relative] = InstalledFile(
                    relative_path=relative,
                    mod_id="63",
                    mod_name="Test Mod",
                    file_id="207",
                    file_name="TestMod.zip",
                    archive=str(temp / "TestMod.zip"),
                    installed_at="2026-01-01T00:00:00+00:00",
                )

            with patch.dict(os.environ, {"MODMANAGER_DATA_DIR": str(data)}):
                manifest.save(state_path(2864560))
                code, output, _ = self.run_session(
                    root,
                    ["1", "m", "d 1", "", "e 1", "", "q", "q", "q", "q"],
                )
                manifest = InstallManifest.load(state_path(2864560))

            self.assertEqual(code, 0)
            self.assertIn(
                "内部同名文件按路径顺序启用，跳过 1 个冲突文件。",
                output,
            )
            self.assertIn("部分启用 1/2", output)
            self.assertTrue(manifest.files["mods/A/Shared.pak"].enabled)
            self.assertFalse(manifest.files["mods/B/Shared.pak"].enabled)

    def test_browse_gamebanana_mods_with_injected_client(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_fixture(Path(temp_dir))
            fake = FakeGameBananaClient()
            code, output, _ = self.run_session(
                root,
                ["1", "g", "1", "", "q", "q", "q"],
                gamebanana_client=fake,
            )

        self.assertEqual(code, 0)
        self.assertIn("GameBanana: GUILTY GEAR -STRIVE-", output)
        self.assertIn("GB Test Mod", output)
        self.assertIn("GameBanana Mod 详情", output)
        self.assertEqual(fake.search_calls[0]["game_id"], 11534)

    def test_install_gamebanana_mod_into_rune_factory(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            temp = Path(temp_dir)
            root = make_rune_factory_fixture(temp)
            data = temp / "data"
            import io as _io
            import zipfile

            payload = _io.BytesIO()
            with zipfile.ZipFile(payload, "w") as archive:
                archive.writestr("mods/GBTest.pak", b"gb-pak")
            fake = FakeGameBananaClient(
                game=GameBananaGame(246, "Rune Factory: Guardians of Azuma"),
                download_bytes=payload.getvalue(),
            )
            with patch.dict(os.environ, {"MODMANAGER_DATA_DIR": str(data)}):
                code, output, _ = self.run_session(
                    root,
                    ["1", "g", "1", "d", "", "q", "q", "q", "q"],
                    gamebanana_client=fake,
                )
                manifest = InstallManifest.load(state_path(2864560))

            target = (
                root
                / "steamapps"
                / "common"
                / "Rune Factory Guardians of Azuma"
                / "Game"
                / "Content"
                / "Paks"
                / "~mods"
                / "mods"
                / "GBTest.pak"
            )
            self.assertEqual(code, 0)
            self.assertIn("已安装 1 个文件", output)
            self.assertTrue(target.is_file())
            self.assertEqual(target.read_bytes(), b"gb-pak")
            record = manifest.files["mods/GBTest.pak"]
            self.assertEqual(record.mod_id, "777")
            self.assertEqual(record.mod_name, "GB Test Mod")
            self.assertTrue(record.enabled)

    def test_lists_games_and_opens_detail(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_fixture(Path(temp_dir))
            code, output, prompts = self.run_session(root, ["1", "", "q"])

        self.assertEqual(code, 0)
        self.assertIn("Team Fortress 2", output)
        self.assertIn("游戏详情: Team Fortress 2", output)
        self.assertIn("APP ID      : 440", output)
        self.assertIn(str(root / "steamapps" / "common" / "Team Fortress 2"), output)
        self.assertIn("命令: n 浏览 Nexus Mods | g 浏览 GameBanana", output)
        self.assertIn("再见。", output)
        self.assertEqual(prompts.prompts[0], "modmanager> ")

    def test_browse_nexus_mods_with_injected_client(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_fixture(Path(temp_dir))
            fake_nexus = FakeNexusClient()
            code, output, _ = self.run_session(
                root,
                ["1", "n", "1", "", "q", "q", "q"],
                nexus_client=fake_nexus,
            )

        self.assertEqual(code, 0)
        self.assertIn("Nexus Mods: Team Fortress 2", output)
        self.assertIn("Test Mod", output)
        self.assertIn("Nexus Mod 详情: Test Mod", output)
        self.assertIn(
            "https://www.nexusmods.com/teamfortress2/mods/1234",
            output,
        )
        self.assertEqual(fake_nexus.search_calls[0]["domain"], "teamfortress2")
        self.assertEqual(fake_nexus.search_calls[0]["page"], 1)

    def test_nexus_list_marks_installed_mods(self) -> None:
        import os

        with tempfile.TemporaryDirectory() as temp_dir:
            temp = Path(temp_dir)
            root = make_fixture(temp)
            data = temp / "data"
            archive = data / "downloads" / "teamfortress2" / "1234" / "Test.zip"
            archive.parent.mkdir(parents=True)
            archive.write_bytes(b"archive")
            manifest = InstallManifest(
                appid=440,
                game_name="Team Fortress 2",
                game_domain="teamfortress2",
                install_root=str(temp / "install"),
            )
            manifest.files["mods/Test.pak"] = InstalledFile(
                relative_path="mods/Test.pak",
                mod_id="1234",
                mod_name="Test Mod",
                file_id="1",
                file_name="Test.zip",
                archive=str(archive),
                installed_at="2026-01-01T00:00:00+00:00",
            )
            with patch.dict(os.environ, {"MODMANAGER_DATA_DIR": str(data)}):
                manifest.save(state_path(440))
                code, output, _ = self.run_session(
                    root,
                    ["1", "n", "1", "", "q", "q", "q"],
                    nexus_client=FakeNexusClient(),
                )

        self.assertEqual(code, 0)
        self.assertIn("已安装", output)
        self.assertTrue(
            any("1234" in line and "是" in line for line in output.splitlines())
        )
        self.assertIn("安装状态    : 已安装", output)
        self.assertIn("下载缓存    : 1 个文件", output)

    def test_nexus_list_ignores_cache_without_installed_record(self) -> None:
        import os

        with tempfile.TemporaryDirectory() as temp_dir:
            temp = Path(temp_dir)
            root = make_fixture(temp)
            data = temp / "data"
            archive = data / "downloads" / "teamfortress2" / "1234" / "Test.zip"
            archive.parent.mkdir(parents=True)
            archive.write_bytes(b"archive")
            with patch.dict(os.environ, {"MODMANAGER_DATA_DIR": str(data)}):
                code, output, _ = self.run_session(
                    root,
                    ["1", "n", "1", "", "q", "q", "q"],
                    nexus_client=FakeNexusClient(),
                )

        self.assertEqual(code, 0)
        self.assertFalse(
            any("1234" in line and "是" in line for line in output.splitlines())
        )
        self.assertIn("安装状态    : 未安装", output)
        self.assertIn("下载缓存    : 1 个文件", output)

    def test_missing_nexus_api_key_is_explained(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_fixture(Path(temp_dir))
            with patch(
                "modmanager.interactive.load_nexus_api_key",
                return_value=None,
            ):
                code, output, _ = self.run_session(
                    root,
                    ["1", "n", "", "q", "q"],
                )

        self.assertEqual(code, 0)
        self.assertIn("未配置 Nexus Mods API Key", output)
        self.assertIn("NEXUS_API_KEY", output)

    def test_toggle_tools_and_show_libraries(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_fixture(Path(temp_dir))
            code, output, _ = self.run_session(root, ["a", "l", "", "q"])

        self.assertEqual(code, 0)
        self.assertIn("Steam Linux Runtime 1.0 (scout)", output)
        self.assertIn("Steam 游戏库", output)
        self.assertIn("Manifest 数量", output)
        self.assertIn("可用", output)

    def test_toggle_incomplete_apps_shows_status(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_fixture(Path(temp_dir))
            code, output, _ = self.run_session(root, ["i", "q"])

        self.assertEqual(code, 0)
        self.assertIn("Counter-Strike 2", output)
        self.assertIn("需要更新", output)

    def test_invalid_number_pauses_then_continues(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_fixture(Path(temp_dir))
            code, output, fake_input = self.run_session(root, ["99", "", "q"])

        self.assertEqual(code, 0)
        self.assertIn("序号超出范围: 99", output)
        self.assertIn("按回车继续...", fake_input.prompts)

    def test_bad_root_can_be_replaced_at_startup(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            temp = Path(temp_dir)
            root = make_fixture(temp)
            fake_input = FakeInput([str(root), "q"])
            output = io.StringIO()
            with redirect_stdout(output):
                code = run_interactive(
                    steam_root=str(temp / "missing"),
                    input_fn=fake_input,
                    tty=False,
                )

        self.assertEqual(code, 0)
        self.assertIn("无法自动定位 Steam 安装", output.getvalue())
        self.assertIn("Team Fortress 2", output.getvalue())

    def test_change_root_failure_restores_previous_installation(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_fixture(Path(temp_dir))
            code, output, _ = self.run_session(root, ["s", "/does/not/exist", "", "q"])

        self.assertEqual(code, 0)
        self.assertIn("切换失败", output)
        self.assertIn("Team Fortress 2", output)

    def test_help_screen(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_fixture(Path(temp_dir))
            code, output, _ = self.run_session(root, ["h", "", "q"])

        self.assertEqual(code, 0)
        self.assertIn("命令说明", output)
        self.assertIn("重新扫描", output)


if __name__ == "__main__":
    unittest.main()


class FakeInstallNexusClient:
    def __init__(self, *, premium: bool = False) -> None:
        self.premium = premium
        self.files_calls: list[tuple[str, str]] = []

    def games(self) -> tuple[object, ...]:
        from modmanager.nexus import NexusGame

        return (
            NexusGame(
                id=1,
                name="Rune Factory: Guardians of Azuma",
                domain="runefactoryguardiansofazuma",
                url="https://www.nexusmods.com/runefactoryguardiansofazuma",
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
    ) -> object:
        from modmanager.nexus import NexusMod, NexusSearchPage

        mod = NexusMod(
            id="uuid",
            mod_id="63",
            game_domain="runefactoryguardiansofazuma",
            game_name="Rune Factory: Guardians of Azuma",
            name="Rune Test Mod",
            summary="A test mod for Rune Factory.",
            version="1.0",
            author="Author",
            category="Gameplay",
            endorsements=5,
            downloads=10,
            unique_downloads=9,
            file_size_kb=1024,
            created_at="2025-01-01T00:00:00Z",
            updated_at="2025-01-02T00:00:00Z",
            adult=False,
            supports_vortex=False,
        )
        return NexusSearchPage(
            mods=(mod,),
            page=page,
            page_size=page_size,
            total_count=1,
        )

    def files(self, game_domain: str, mod_id: str) -> tuple[object, ...]:
        from modmanager.nexus import NexusFile

        self.files_calls.append((game_domain, mod_id))
        return (
            NexusFile(
                file_id="207",
                uid="uid",
                name="Test Mod File",
                file_name="TestMod.zip",
                version="1.0",
                category_id=1,
                category_name="MAIN",
                is_primary=True,
                size_kb=1024,
                size_bytes=1048576,
                uploaded_time="2025-01-01T00:00:00Z",
                description="A test file.",
            ),
        )

    def download_link(self, game_domain: str, mod_id: str, file_id: str) -> object:
        from modmanager.nexus import NexusPremiumRequiredError

        if self.premium:
            raise NexusPremiumRequiredError(
                "Nexus Mods 拒绝生成下载链接：该接口仅对 Premium 用户开放。"
            )
        raise AssertionError("download_link should not be called when the archive exists")


class DownloadInstallInteractiveTests(unittest.TestCase):
    def test_download_and_install_rune_factory_archive(self) -> None:
        from modmanager.installer import archive_path
        import os
        import zipfile

        with tempfile.TemporaryDirectory() as temp_dir:
            temp = Path(temp_dir)
            root = make_rune_factory_fixture(temp)
            data = temp / "data"
            env = {"MODMANAGER_DATA_DIR": str(data)}
            with patch.dict(os.environ, env):
                archive = archive_path(
                    "runefactoryguardiansofazuma",
                    "63",
                    "TestMod.zip",
                )
                archive.parent.mkdir(parents=True)
                with zipfile.ZipFile(archive, "w") as bundle:
                    bundle.writestr("mods/Test.pak", b"pak")
                    bundle.writestr("mods/Test.ucas", b"ucas")

                fake_nexus = FakeInstallNexusClient()
                code, output, _ = InteractiveTests().run_session(
                    root,
                    ["1", "n", "1", "d", "", "q", "q", "q", "q"],
                    nexus_client=fake_nexus,
                )

            target = (
                root
                / "steamapps"
                / "common"
                / "Rune Factory Guardians of Azuma"
                / "Game"
                / "Content"
                / "Paks"
                / "~mods"
            )
            manifest = data / "installed" / "2864560.json"

            self.assertEqual(code, 0)
            self.assertIn("仅有一个可下载文件，自动选择: TestMod.zip", output)
            self.assertNotIn("文件序号（留空取消）", output)
            self.assertIn("使用管理器目录中的已下载文件", output)
            self.assertIn("已安装 2 个文件", output)
            self.assertTrue((target / "mods/Test.pak").is_file())
            self.assertTrue((target / "mods/Test.ucas").is_file())
            self.assertTrue(manifest.is_file())
            manifest_text = manifest.read_text(encoding="utf-8")
            self.assertIn('"mod_id": "63"', manifest_text)
            self.assertIn('"mod_name": "Rune Test Mod"', manifest_text)
            self.assertIn('"relative_path": "mods/Test.pak"', manifest_text)

    def test_free_key_premium_watches_downloads_and_installs(self) -> None:
        from functools import partial
        import os
        import threading
        import time
        import zipfile

        from modmanager.installer import archive_path, wait_for_download

        with tempfile.TemporaryDirectory() as temp_dir:
            temp = Path(temp_dir)
            root = make_rune_factory_fixture(temp)
            data = temp / "data"
            watch = temp / "Downloads"
            watch.mkdir()

            def create_archive() -> None:
                time.sleep(0.2)
                with zipfile.ZipFile(watch / "TestMod.zip", "w") as bundle:
                    bundle.writestr("mods/Test.pak", b"pak")
                    bundle.writestr("mods/Test.ucas", b"ucas")

            thread = threading.Thread(target=create_archive)
            env = {
                "MODMANAGER_DATA_DIR": str(data),
                "MODMANAGER_DOWNLOAD_WATCH_DIR": str(watch),
            }
            with patch.dict(os.environ, env):
                destination = archive_path(
                    "runefactoryguardiansofazuma",
                    "63",
                    "TestMod.zip",
                )
                with patch(
                    "modmanager.interactive.wait_for_download",
                    partial(
                        wait_for_download,
                        timeout=3.0,
                        poll_interval=0.05,
                        settle_time=0.1,
                    ),
                ):
                    thread.start()
                    code, output, _ = InteractiveTests().run_session(
                        root,
                        ["1", "n", "1", "d", "", "q", "q", "q", "q"],
                        nexus_client=FakeInstallNexusClient(premium=True),
                    )
                    thread.join()

            target = (
                root
                / "steamapps"
                / "common"
                / "Rune Factory Guardians of Azuma"
                / "Game"
                / "Content"
                / "Paks"
                / "~mods"
            )

            self.assertEqual(code, 0)
            self.assertIn("已从下载目录接收文件", output)
            self.assertIn("已安装 2 个文件", output)
            self.assertTrue(destination.is_file())
            self.assertFalse((watch / "TestMod.zip").exists())
            self.assertTrue((target / "mods/Test.pak").is_file())

    def test_free_key_premium_error_explains_manual_download(self) -> None:
        from modmanager.installer import archive_path
        import os

        with tempfile.TemporaryDirectory() as temp_dir:
            temp = Path(temp_dir)
            root = make_rune_factory_fixture(temp)
            data = temp / "data"
            with patch.dict(os.environ, {"MODMANAGER_DATA_DIR": str(data)}):
                destination = archive_path(
                    "runefactoryguardiansofazuma",
                    "63",
                    "TestMod.zip",
                )
                with patch(
                    "modmanager.interactive.wait_for_download",
                    return_value=None,
                ):
                    code, output, _ = InteractiveTests().run_session(
                        root,
                        ["1", "n", "1", "d", "", "q", "q", "q", "q"],
                        nexus_client=FakeInstallNexusClient(premium=True),
                    )

            self.assertEqual(code, 0)
            self.assertIn("Nexus 的下载链接接口通常只对 Premium 用户开放。", output)
            self.assertIn(
                "https://www.nexusmods.com/runefactoryguardiansofazuma"
                "/mods/63?tab=files&file_id=207",
                output,
            )
            self.assertIn("程序会监听目录", output)
            self.assertIn("等待下载超时。", output)
            self.assertFalse(destination.exists())
