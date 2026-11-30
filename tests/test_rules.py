from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from modmanager.rules import (
    InstallRuleError,
    install_rule_for,
    install_rule_for_appid,
    install_rules_path,
    load_install_rules,
)


def write_rules(path: Path, payload: object) -> None:
    path.write_text(json.dumps(payload), encoding="utf-8")


class RuleTests(unittest.TestCase):
    def test_default_rule_file_targets_rune_factory(self) -> None:
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("MODMANAGER_RULES", None)
            rules = load_install_rules()
        self.assertIn(2864560, rules)
        rule = rules[2864560]
        self.assertEqual(rule.game_domain, "runefactoryguardiansofazuma")
        self.assertEqual(rule.relative_target, "Game/Content/Paks/~mods")
        ggst = rules[1384160]
        self.assertEqual(ggst.relative_target, "RED/Content/Paks/~mods")

    def test_env_override_loads_custom_rules(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "rules.json"
            write_rules(
                path,
                {
                    "rules": [
                        {
                            "appid": 440,
                            "game_domain": "teamfortress2",
                            "relative_target": "tf/custom",
                        }
                    ]
                },
            )
            with patch.dict(
                os.environ,
                {"MODMANAGER_RULES": str(path)},
                clear=False,
            ):
                self.assertEqual(install_rules_path(), path)
                rule = install_rule_for(440, "teamfortress2")
        self.assertIsNotNone(rule)
        assert rule is not None
        self.assertEqual(rule.relative_target, "tf/custom")
        self.assertEqual(rule.display_name, "teamfortress2")

    def test_rule_can_be_looked_up_by_appid_only(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "rules.json"
            write_rules(
                path,
                {
                    "rules": [
                        {
                            "appid": 11534,
                            "game_domain": "guiltygearstrive",
                            "relative_target": "RED/Content/Paks/~mods",
                            "display_name": "GUILTY GEAR -STRIVE-",
                        }
                    ]
                },
            )
            rule = install_rule_for_appid(11534, path=path)
        self.assertIsNotNone(rule)
        assert rule is not None
        self.assertEqual(rule.relative_target, "RED/Content/Paks/~mods")

    def test_missing_explicit_rules_file_is_an_error(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "missing.json"
            with self.assertRaisesRegex(InstallRuleError, "不存在"):
                load_install_rules(path)

    def test_invalid_json_is_an_error(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "rules.json"
            path.write_text("{", encoding="utf-8")
            with self.assertRaisesRegex(InstallRuleError, "有效 JSON"):
                load_install_rules(path)

    def test_absolute_target_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "rules.json"
            write_rules(
                path,
                {
                    "rules": [
                        {
                            "appid": 1,
                            "game_domain": "game",
                            "relative_target": "/etc",
                        }
                    ]
                },
            )
            with self.assertRaisesRegex(InstallRuleError, "绝对路径"):
                load_install_rules(path)

    def test_dot_target_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "rules.json"
            write_rules(
                path,
                {
                    "rules": [
                        {
                            "appid": 1,
                            "game_domain": "game",
                            "relative_target": ".",
                        }
                    ]
                },
            )
            with self.assertRaisesRegex(InstallRuleError, "绝对路径|包含"):
                load_install_rules(path)

    def test_parent_target_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "rules.json"
            write_rules(
                path,
                {
                    "rules": [
                        {
                            "appid": 1,
                            "game_domain": "game",
                            "relative_target": "Content/../../etc",
                        }
                    ]
                },
            )
            with self.assertRaisesRegex(InstallRuleError, "包含 \\.\\."):
                load_install_rules(path)

    def test_duplicate_appid_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "rules.json"
            write_rules(
                path,
                {
                    "rules": [
                        {
                            "appid": 1,
                            "game_domain": "one",
                            "relative_target": "mods",
                        },
                        {
                            "appid": 1,
                            "game_domain": "two",
                            "relative_target": "mods",
                        },
                    ]
                },
            )
            with self.assertRaisesRegex(InstallRuleError, "重复"):
                load_install_rules(path)

    def test_unknown_field_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "rules.json"
            write_rules(
                path,
                {
                    "rules": [
                        {
                            "appid": 1,
                            "game_domain": "game",
                            "relative_target": "mods",
                            "typo_target": "bad",
                        }
                    ]
                },
            )
            with self.assertRaisesRegex(InstallRuleError, "未知字段"):
                load_install_rules(path)

    def test_domain_mismatch_returns_none(self) -> None:
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("MODMANAGER_RULES", None)
            rule = install_rule_for(2864560, "wrongdomain")
        self.assertIsNone(rule)


if __name__ == "__main__":
    unittest.main()
