"""User-editable installation rules for game-specific mod layouts."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

RULES_ENV = "MODMANAGER_RULES"
DEFAULT_RULES_FILENAME = "install_rules.json"


class InstallRuleError(ValueError):
    """Raised when the installation-rule configuration is invalid."""


@dataclass(frozen=True)
class InstallRule:
    appid: int
    game_domain: str
    relative_target: str
    display_name: str

    def to_dict(self) -> dict[str, object]:
        return {
            "appid": self.appid,
            "game_domain": self.game_domain,
            "relative_target": self.relative_target,
            "display_name": self.display_name,
        }


def default_rules_path() -> Path:
    """Return the checked-in default rule file."""
    return Path(__file__).resolve().parent.parent / DEFAULT_RULES_FILENAME


def install_rules_path(explicit: str | Path | None = None) -> Path:
    """Resolve the active rule file.

    Precedence: explicit argument, ``MODMANAGER_RULES``, project default.
    """
    if explicit is not None:
        return Path(explicit).expanduser()
    override = os.environ.get(RULES_ENV)
    if override:
        return Path(override).expanduser()
    return default_rules_path()


def load_install_rules(
    path: str | Path | None = None,
) -> dict[int, InstallRule]:
    """Load and validate installation rules keyed by Steam appid.

    A missing default file is treated as an empty rule set so downloading still
    works before the user creates one. A missing file explicitly configured by
    argument or environment variable is an error.
    """
    rules_path = install_rules_path(path)
    explicit = path is not None or bool(os.environ.get(RULES_ENV))
    try:
        text = rules_path.read_text(encoding="utf-8")
    except FileNotFoundError:
        if not explicit:
            return {}
        raise InstallRuleError(f"安装规则文件不存在: {rules_path}") from None
    except OSError as exc:
        raise InstallRuleError(f"无法读取安装规则文件 {rules_path}: {exc}") from exc

    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise InstallRuleError(
            f"安装规则文件不是有效 JSON {rules_path}: "
            f"line {exc.lineno}, column {exc.colno}: {exc.msg}"
        ) from exc

    return _parse_rules(payload, rules_path)


def install_rule_for_appid(
    appid: int,
    *,
    rules: dict[int, InstallRule] | None = None,
    path: str | Path | None = None,
) -> InstallRule | None:
    """Return the configured rule for an appid, regardless of source site."""
    if rules is None:
        rules = load_install_rules(path)
    return rules.get(appid)


def install_rule_for(
    appid: int,
    game_domain: str,
    *,
    rules: dict[int, InstallRule] | None = None,
    path: str | Path | None = None,
) -> InstallRule | None:
    """Return the configured rule for an appid and Nexus domain."""
    rule = install_rule_for_appid(appid, rules=rules, path=path)
    if rule is None or rule.game_domain != game_domain:
        return None
    return rule


def _parse_rules(payload: Any, path: Path) -> dict[int, InstallRule]:
    if isinstance(payload, dict):
        raw_rules = payload.get("rules")
        if raw_rules is None:
            raise InstallRuleError(
                f"安装规则文件 {path} 缺少顶层 \"rules\" 数组"
            )
    elif isinstance(payload, list):
        raw_rules = payload
    else:
        raise InstallRuleError(
            f"安装规则文件 {path} 顶层必须是对象或数组"
        )

    if not isinstance(raw_rules, list):
        raise InstallRuleError(f"安装规则文件 {path} 的 rules 必须是数组")

    rules: dict[int, InstallRule] = {}
    allowed = {"appid", "game_domain", "relative_target", "display_name"}
    for index, entry in enumerate(raw_rules, 1):
        if not isinstance(entry, dict):
            raise InstallRuleError(f"规则 #{index} 必须是对象")
        unknown = set(entry) - allowed
        if unknown:
            keys = ", ".join(sorted(unknown))
            raise InstallRuleError(f"规则 #{index} 包含未知字段: {keys}")

        appid = _parse_appid(entry.get("appid"), index)
        game_domain = _parse_string(entry.get("game_domain"), "game_domain", index)
        relative_target = _parse_target(entry.get("relative_target"), index)
        display_name = entry.get("display_name")
        if display_name is None:
            display_name = game_domain
        elif not isinstance(display_name, str) or not display_name.strip():
            raise InstallRuleError(f"规则 #{index} 的 display_name 必须是非空字符串")

        if appid in rules:
            raise InstallRuleError(f"规则 #{index} 的 appid 重复: {appid}")

        rules[appid] = InstallRule(
            appid=appid,
            game_domain=game_domain,
            relative_target=relative_target,
            display_name=display_name.strip(),
        )

    return rules


def _parse_appid(value: Any, index: int) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise InstallRuleError(f"规则 #{index} 的 appid 必须是正整数")
    try:
        appid = int(value)
    except (TypeError, ValueError):
        raise InstallRuleError(f"规则 #{index} 的 appid 必须是正整数") from None
    if appid <= 0:
        raise InstallRuleError(f"规则 #{index} 的 appid 必须是正整数")
    return appid


def _parse_string(value: Any, field: str, index: int) -> str:
    if not isinstance(value, str) or not value.strip():
        raise InstallRuleError(f"规则 #{index} 的 {field} 必须是非空字符串")
    return value.strip()


def _parse_target(value: Any, index: int) -> str:
    if not isinstance(value, str) or not value.strip():
        raise InstallRuleError(
            f"规则 #{index} 的 relative_target 必须是非空相对路径"
        )
    target = value.strip()
    if "\\" in target:
        raise InstallRuleError(
            f"规则 #{index} 的 relative_target 必须使用 / 分隔"
        )
    path = PurePosixPath(target)
    if (
        target in {".", ".."}
        or not path.parts
        or path.is_absolute()
        or any(part in {"", ".", ".."} for part in path.parts)
    ):
        raise InstallRuleError(
            f"规则 #{index} 的 relative_target 不能是绝对路径或包含 .."
        )
    return target
