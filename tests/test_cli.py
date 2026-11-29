from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from modmanager.cli import main
from tests.helpers import make_fixture


def run_cli(*args: str) -> tuple[int, str, str]:
    stdout = io.StringIO()
    stderr = io.StringIO()
    with redirect_stdout(stdout), redirect_stderr(stderr):
        code = main(args)
    return code, stdout.getvalue(), stderr.getvalue()


class CLITests(unittest.TestCase):
    def test_list_json_filters_tools_and_incomplete_apps(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_fixture(Path(temp_dir))
            code, stdout, stderr = run_cli("--steam-root", str(root), "--json")

        self.assertEqual(code, 0)
        self.assertEqual(stderr, "")
        payload = json.loads(stdout)
        self.assertEqual(payload["steam_root"], str(root))
        self.assertEqual([app["appid"] for app in payload["apps"]], [440])
        self.assertEqual(payload["counts"]["shown"], 1)
        self.assertEqual(payload["counts"]["installed_total"], 2)
        self.assertEqual(payload["counts"]["tools_hidden"], 1)
        self.assertEqual(payload["apps"][0]["install_path"], str(root / "steamapps" / "common" / "Team Fortress 2"))

    def test_table_output_has_full_headers(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_fixture(Path(temp_dir))
            code, stdout, _ = run_cli("--steam-root", str(root))

        self.assertEqual(code, 0)
        self.assertIn("APP ID", stdout)
        self.assertIn("LAST PLAYED", stdout)
        self.assertIn("Team Fortress 2", stdout)
        self.assertNotIn("Steam Linux Runtime", stdout)
        self.assertIn("1 game shown", stdout)

    def test_all_includes_tools_and_status(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_fixture(Path(temp_dir))
            code, stdout, _ = run_cli("--steam-root", str(root), "--all")

        self.assertEqual(code, 0)
        self.assertIn("Steam Linux Runtime", stdout)
        self.assertIn("Counter-Strike 2", stdout)
        self.assertIn("STATUS", stdout)
        self.assertIn("update required", stdout)
        self.assertIn("3 apps shown", stdout)

    def test_libraries_json(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_fixture(Path(temp_dir))
            code, stdout, _ = run_cli("libraries", "--steam-root", str(root), "--json")

        self.assertEqual(code, 0)
        payload = json.loads(stdout)
        self.assertEqual(payload["steam_root"], str(root))
        self.assertEqual(len(payload["libraries"]), 1)
        self.assertEqual(payload["libraries"][0]["manifest_count"], 3)

    def test_missing_steam_root_is_an_error(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            code, stdout, stderr = run_cli("--steam-root", temp_dir, "--json")

        self.assertEqual(code, 1)
        self.assertEqual(stdout, "")
        self.assertIn("does not look like a Steam installation", stderr)

    def test_no_command_falls_back_to_list_when_not_a_tty(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_fixture(Path(temp_dir))
            with patch("modmanager.cli.is_interactive_terminal", return_value=False):
                code, stdout, _ = run_cli("--steam-root", str(root), "--json")

        self.assertEqual(code, 0)
        self.assertEqual(json.loads(stdout)["counts"]["shown"], 1)

    def test_no_command_starts_interactive_in_a_tty(self) -> None:
        with patch("modmanager.cli.is_interactive_terminal", return_value=True):
            with patch("modmanager.cli.run_interactive", return_value=0) as interactive:
                code = main([])

        self.assertEqual(code, 0)
        interactive.assert_called_once()

    def test_json_forces_list_even_in_a_tty(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_fixture(Path(temp_dir))
            with patch("modmanager.cli.is_interactive_terminal", return_value=True):
                code, stdout, _ = run_cli("--steam-root", str(root), "--json")

        self.assertEqual(code, 0)
        self.assertEqual(json.loads(stdout)["counts"]["shown"], 1)


if __name__ == "__main__":
    unittest.main()
