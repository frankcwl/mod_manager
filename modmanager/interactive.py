"""Interactive terminal front-end for the mod-manager prototype."""

from __future__ import annotations

import sys
import textwrap
from collections.abc import Callable, Iterable, Sequence
from datetime import datetime, timezone

from . import __version__
from .gamebanana import (
    GameBananaClient,
    GameBananaError,
    GameBananaFile,
    GameBananaGame,
    GameBananaMod,
    GameBananaSearchPage,
    ensure_gamebanana_archive,
)
from .installer import (
    InstallError,
    InstallManifest,
    InstalledFile,
    archive_path,
    disable_file,
    downloaded_archive_count,
    disable_mod,
    enable_file,
    enable_mod,
    ensure_archive,
    install_archive,
    install_rule_for,
    install_rule_for_appid,
    installed_mod_ids,
    manual_download_dir,
    state_path,
    uninstall_mod,
    wait_for_download,
)
from .nexus import (
    NexusClient,
    NexusError,
    NexusFile,
    NexusGame,
    NexusMod,
    NexusPremiumRequiredError,
    NexusSearchPage,
    load_nexus_api_key,
    local_nexus_config_path,
    match_game,
    nexus_config_path,
)
from .rules import InstallRuleError
from .steam import (
    SteamApp,
    SteamInstallation,
    SteamNotFoundError,
    discover_steam,
    format_timestamp,
    human_size,
    select_apps,
)
from .table import render_table

InputFn = Callable[[str], str]

_STATUS_LABELS = {
    "installed": "已安装",
    "files missing": "文件缺失",
    "update required": "需要更新",
    "update queued": "排队更新",
    "update optional": "可选更新",
    "uninstalled": "未安装",
}


def is_interactive_terminal() -> bool:
    """Return True when both sides of the terminal are attached to a TTY."""
    try:
        return sys.stdin.isatty() and sys.stdout.isatty()
    except (AttributeError, ValueError):
        return False


def _status_label(app: SteamApp) -> str:
    return _STATUS_LABELS.get(app.status, f"状态 {app.state_flags}")


def _short_date(value: str) -> str:
    return value[:10] if value else "—"


def _short_timestamp(value: int) -> str:
    if not value:
        return "—"
    try:
        return datetime.fromtimestamp(value, tz=timezone.utc).strftime("%Y-%m-%d")
    except (OverflowError, OSError, ValueError):
        return "—"


class InteractiveSession:
    def __init__(
        self,
        *,
        steam_root: str | None = None,
        extra_libraries: Iterable[str] = (),
        include_tools: bool = False,
        include_incomplete: bool = False,
        input_fn: InputFn | None = None,
        tty: bool | None = None,
        nexus_client: NexusClient | None = None,
        nexus_api_key: str | None = None,
        gamebanana_client: GameBananaClient | None = None,
    ) -> None:
        self._steam_root = steam_root
        self._extra_libraries = tuple(extra_libraries)
        self.include_tools = include_tools
        self.include_incomplete = include_incomplete
        self._input_fn: InputFn = input_fn or input
        self.tty = is_interactive_terminal() if tty is None else tty
        self.installation: SteamInstallation | None = None
        self._nexus_client = nexus_client
        self._nexus_api_key = nexus_api_key
        self._nexus_games: tuple[NexusGame, ...] | None = None
        self._nexus_matches: dict[int, NexusGame] = {}
        self._gamebanana_client = gamebanana_client
        self._gamebanana_matches: dict[int, GameBananaGame] = {}

    # ---- input / terminal helpers -------------------------------------

    def _ask(self, prompt: str) -> str:
        return self._input_fn(prompt)

    def _pause(self, prompt: str = "按回车继续...") -> None:
        self._ask(prompt)

    def _clear(self) -> None:
        if self.tty:
            sys.stdout.write("\033[2J\033[H")
            sys.stdout.flush()

    def _header(self) -> None:
        print("=" * 68)
        print(f" Steam Mod Manager {__version__}")
        print("=" * 68)

    # ---- lifecycle -----------------------------------------------------

    def run(self) -> int:
        try:
            if not self._load():
                print("未找到可用的 Steam 安装，已退出。")
                return 1
        except (EOFError, KeyboardInterrupt):
            print()
            return 0

        try:
            self._main_loop()
        except (EOFError, KeyboardInterrupt):
            print()
        print("再见。")
        return 0

    def _load(self) -> bool:
        while True:
            try:
                self.installation = discover_steam(
                    self._steam_root, self._extra_libraries
                )
                return True
            except SteamNotFoundError as exc:
                print()
                print("无法自动定位 Steam 安装。")
                print(f"原因: {str(exc).splitlines()[0]}")
                entered = self._ask(
                    "请输入 Steam 根目录路径（留空退出）: "
                ).strip()
                if not entered:
                    return False
                self._steam_root = entered
            except OSError as exc:
                print(f"读取 Steam 数据失败: {exc}")
                return False

    def _main_loop(self) -> None:
        while True:
            shown = self._shown_apps()
            self._render_main(shown)
            raw = self._ask("modmanager> ").strip()
            if not raw:
                continue

            command = raw.casefold()
            if command in {"q", "quit", "exit", "退出"}:
                return
            if command in {"h", "help", "?", "帮助"}:
                self._show_help()
                continue
            if command in {"l", "libs", "libraries", "库"}:
                self._show_libraries()
                continue
            if command in {"r", "refresh", "rescan", "刷新"}:
                self._rescan()
                continue
            if command in {"a", "tools", "工具"}:
                self.include_tools = not self.include_tools
                continue
            if command in {"i", "incomplete", "未完成"}:
                self.include_incomplete = not self.include_incomplete
                continue
            if command in {"s", "root", "根目录"}:
                self._change_root()
                continue

            if raw.isdigit():
                index = int(raw)
                if 1 <= index <= len(shown):
                    self._show_game(shown[index - 1])
                else:
                    self._invalid(f"序号超出范围: {raw}")
                continue

            self._invalid(f"未知命令: {raw}")

    # ---- screens -------------------------------------------------------

    def _shown_apps(self) -> list[SteamApp]:
        if self.installation is None:
            return []
        return select_apps(
            self.installation.apps,
            include_tools=self.include_tools,
            include_incomplete=self.include_incomplete,
        )

    def _render_main(self, shown: Sequence[SteamApp]) -> None:
        self._clear()
        self._header()
        installation = self.installation
        if installation is None:
            print("Steam 状态: 未加载")
            return

        installed = sum(1 for app in installation.apps if app.is_fully_installed)
        print(f"Steam 根目录 : {installation.root}")
        print(f"游戏库       : {len(installation.libraries)}")
        print(f"已安装 app   : {installed}")
        print(
            f"当前显示     : {len(shown)}"
            f"  (工具: {'显示' if self.include_tools else '隐藏'}，"
            f"未完成项: {'显示' if self.include_incomplete else '隐藏'})"
        )
        if installation.warnings:
            print(f"警告         : {len(installation.warnings)} 条")
            for warning in installation.warnings[:3]:
                print(f"  - {warning}")
            if len(installation.warnings) > 3:
                print(f"  ... 另有 {len(installation.warnings) - 3} 条")
        print()

        if shown:
            headers = ["#", "APP ID", "游戏名称", "大小", "最后游玩"]
            right_aligned = {0, 1, 3}
            max_widths: dict[int, int] = {2: 48, 4: 10}
            if self.include_incomplete:
                headers.append("状态")
                right_aligned.add(5)
                max_widths[5] = 12
            rows: list[list[str]] = []
            for index, app in enumerate(shown, start=1):
                row = [
                    str(index),
                    str(app.appid),
                    app.name,
                    human_size(app.size_on_disk),
                    format_timestamp(app.last_played) or "—",
                ]
                if self.include_incomplete:
                    row.append(_status_label(app))
                rows.append(row)
            print(render_table(headers, rows, right_aligned, max_widths))
        else:
            print("没有符合条件的游戏。")
            if installation.apps:
                print("提示: 可以按 a 显示工具，或按 i 显示未完成项。")

        print()
        print(
            "命令: <序号> 查看详情 | l 游戏库 | r 重新扫描 | a 工具 | "
            "i 未完成项 | s Steam 根目录 | h 帮助 | q 退出"
        )

    def _show_libraries(self) -> None:
        self._clear()
        self._header()
        installation = self.installation
        if installation is None:
            print("Steam 状态: 未加载")
            self._pause()
            return

        print("Steam 游戏库")
        print()
        rows = [
            [
                str(index),
                str(library.path),
                "可用" if library.exists else "缺失",
                str(library.manifest_count),
            ]
            for index, library in enumerate(installation.libraries, start=1)
        ]
        print(
            render_table(
                ["#", "路径", "状态", "Manifest 数量"],
                rows,
                right_aligned={0, 3},
            )
        )
        print()
        print(f"Steam 根目录: {installation.root}")
        self._pause()

    def _show_game(self, app: SteamApp) -> None:
        while True:
            self._clear()
            self._header()
            print(f"游戏详情: {app.name}")
            print("-" * 68)
            print(f"APP ID      : {app.appid}")
            print(f"状态        : {_status_label(app)}")
            print(f"类型        : {'工具 / Runtime' if app.is_tool else '游戏'}")
            print(f"大小        : {human_size(app.size_on_disk)}")
            print(f"最后更新    : {format_timestamp(app.last_updated) or '—'}")
            print(f"最后游玩    : {format_timestamp(app.last_played) or '—'}")
            print(f"游戏库      : {app.library_path}")
            print(f"安装目录    : {app.install_path or '—'}")
            print()
            print(
                "命令: n 浏览 Nexus Mods | g 浏览 GameBanana | "
                "m 管理已安装 Mod | 回车/q 返回游戏列表"
            )
            raw = self._ask("游戏详情> ").strip()
            if not raw:
                return
            command = raw.casefold()
            if command in {"q", "b", "back", "返回"}:
                return
            if command in {"n", "nexus", "mod", "模组"}:
                self._show_nexus_mods(app)
                continue
            if command in {"g", "gamebanana", "banana"}:
                self._show_gamebanana_mods(app)
                continue
            if command in {"m", "manage", "installed", "已安装", "管理"}:
                self._show_installed_mods(app)
                continue
            self._invalid(f"未知命令: {raw}")

    # ---- installed mods ------------------------------------------------

    def _installed_groups(
        self, manifest: InstallManifest
    ) -> list[tuple[str, list[InstalledFile]]]:
        groups: dict[str, list[InstalledFile]] = {}
        for record in manifest.files.values():
            groups.setdefault(record.mod_id, []).append(record)
        return sorted(
            groups.items(),
            key=lambda item: (item[1][0].mod_name.casefold(), item[0]),
        )

    @staticmethod
    def _parse_indexes(
        parts: Sequence[str], upper: int
    ) -> tuple[list[int] | None, str | None]:
        if not parts:
            return None, "至少需要一个序号。"
        indexes: list[int] = []
        for part in parts:
            if not part.isdigit():
                return None, f"无效序号: {part}"
            index = int(part)
            if not 1 <= index <= upper:
                return None, f"序号超出范围: {index}"
            if index not in indexes:
                indexes.append(index)
        return indexes, None

    def _show_installed_mods(self, app: SteamApp) -> None:
        manifest_file = state_path(app.appid)
        while True:
            self._clear()
            self._header()
            print(f"已安装 Mod: {app.name}")
            print("-" * 68)
            try:
                manifest = InstallManifest.load(manifest_file)
            except InstallError as exc:
                print(f"无法读取安装记录: {exc}")
                self._pause()
                return
            groups = self._installed_groups(manifest)
            if not groups:
                print("管理器还没有为这个游戏安装过 Mod。")
                print("请先在游戏详情按 n，进入 Nexus 模组详情按 d 下载安装。")
                self._pause()
                return

            print(f"安装目录: {manifest.install_root or '—'}")
            print(f"共 {len(groups)} 个 Mod，{len(manifest.files)} 个文件")
            conflict_paths = manifest.conflict_paths()
            print()
            rows = []
            for index, (mod_id, records) in enumerate(groups, 1):
                latest = max((r.installed_at for r in records), default="")
                state = manifest.mod_state_label(mod_id)
                conflict_count = sum(
                    1 for relative in conflict_paths
                    if manifest.files[relative].mod_id == mod_id
                )
                rows.append([
                    str(index),
                    mod_id,
                    records[0].mod_name or "（未知）",
                    str(len(records)),
                    state,
                    str(conflict_count) if conflict_count else "—",
                    latest.replace("T", " ")[:19] or "—",
                ])
            headers = [
                "#", "MOD ID", "MOD 名称", "文件数", "状态", "冲突", "最近安装"
            ]
            print(render_table(
                headers,
                rows,
                right_aligned={0, 3, 5},
                max_widths={1: 12, 2: 30, 4: 16, 5: 4, 6: 19},
            ))
            print()
            print(
                "命令: <序号> 查看文件 | e <序号...> 全部启用 | "
                "d <序号...> 全部禁用 | u <序号> 卸载 | q 返回"
            )
            raw = self._ask("已安装 Mod> ").strip()
            if not raw:
                continue
            if raw.casefold() in {"q", "b", "back", "返回"}:
                return
            if raw.casefold() in {"h", "help", "帮助"}:
                self._show_installed_help()
                continue

            parts = raw.split()
            command = parts[0].casefold()
            if command in {"e", "enable", "启用", "d", "disable", "禁用"}:
                indexes, error = self._parse_indexes(parts[1:], len(groups))
                if error is not None or indexes is None:
                    self._invalid(error or "无效序号。")
                    continue
                enabling = command in {"e", "enable", "启用"}
                print()
                for index in indexes:
                    mod_id, records = groups[index - 1]
                    name = records[0].mod_name or mod_id
                    try:
                        result = (
                            enable_mod(app.appid, mod_id)
                            if enabling
                            else disable_mod(app.appid, mod_id)
                        )
                    except InstallError as exc:
                        print(f"[{index}] {name}: {exc}")
                        continue
                    if result.changed:
                        print(
                            f"[{index}] {name}: 已"
                            f"{'启用' if enabling else '禁用'} "
                            f"{len(result.moved)} 个文件。"
                        )
                    if result.conflicts:
                        print(
                            f"[{index}] {name}: 跳过 "
                            f"{len(result.conflicts)} 个同名或路径冲突文件。"
                        )
                        for relative in result.conflicts[:5]:
                            print(f"    - {relative}")
                        if len(result.conflicts) > 5:
                            print(
                                f"    ... 另有 {len(result.conflicts) - 5} 个"
                            )
                    if not result.changed and not result.conflicts:
                        if result.missing:
                            print(
                                f"[{index}] {name}: 有 "
                                f"{len(result.missing)} 个备份文件已不存在。"
                            )
                        else:
                            print(f"[{index}] {name}: 状态没有变化。")
                    elif result.missing:
                        print(
                            f"    另有 {len(result.missing)} 个备份文件不存在。"
                        )
                    if result.internal_conflicts:
                        print(
                            "    内部同名文件按路径顺序启用，跳过 "
                            f"{len(result.internal_conflicts)} 个冲突文件。"
                        )
                self._pause()
                continue

            if command in {"u", "uninstall", "卸载"}:
                if len(parts) != 2:
                    self._invalid("用法: u <序号>")
                    continue
                try:
                    index = int(parts[1])
                except ValueError:
                    self._invalid(f"无效序号: {parts[1]}")
                    continue
                if not 1 <= index <= len(groups):
                    self._invalid(f"序号超出范围: {index}")
                    continue
                mod_id, records = groups[index - 1]
                try:
                    result = uninstall_mod(app.appid, mod_id)
                except InstallError as exc:
                    self._invalid(str(exc))
                    continue
                print()
                print(
                    f"已卸载 {records[0].mod_name or mod_id}："
                    f"删除 {len(result.removed)} 个文件"
                )
                if result.missing:
                    print(f"记录中有 {len(result.missing)} 个文件已不存在。")
                if result.archives_removed:
                    print(
                        "清理下载缓存 "
                        f"{len(result.archives_removed)} 个文件。"
                    )
                self._pause()
                continue

            try:
                index = int(raw)
            except ValueError:
                self._invalid(f"未知命令: {raw}")
                continue
            if not 1 <= index <= len(groups):
                self._invalid(f"序号超出范围: {index}")
                continue
            mod_id, _records = groups[index - 1]
            self._show_installed_mod(app, mod_id)

    def _show_installed_mod(
        self,
        app: SteamApp,
        mod_id: str,
    ) -> None:
        manifest_file = state_path(app.appid)
        while True:
            self._clear()
            self._header()
            try:
                manifest = InstallManifest.load(manifest_file)
            except InstallError as exc:
                print(f"无法读取安装记录: {exc}")
                self._pause()
                return
            records = manifest.mod_files(mod_id)
            if not records:
                print(f"Mod {mod_id} 没有安装记录了。")
                self._pause()
                return

            enabled_count = sum(1 for record in records if record.enabled)
            print(f"已安装 Mod: {records[0].mod_name or mod_id}")
            print("-" * 68)
            print(f"游戏      : {app.name}")
            print(f"MOD ID    : {mod_id}")
            if manifest.game_domain:
                print(
                    "Nexus 链接: "
                    f"https://www.nexusmods.com/{manifest.game_domain}"
                    f"/mods/{mod_id}"
                )
            else:
                print("Nexus 链接: —")
            print(f"状态      : {manifest.mod_state_label(mod_id)}")
            print(f"安装目录  : {manifest.install_root or '—'}")
            print(
                f"文件数量  : {len(records)}"
                f"（启用 {enabled_count}，禁用 {len(records) - enabled_count}）"
            )
            print()
            conflict_paths = manifest.conflict_paths()
            rows = [
                [
                    str(index),
                    "启用" if record.enabled else "禁用",
                    "是" if record.relative_path in conflict_paths else "—",
                    record.relative_path,
                    record.file_name or "—",
                    record.installed_at.replace("T", " ")[:19] or "—",
                ]
                for index, record in enumerate(records, 1)
            ]
            print(render_table(
                ["#", "状态", "冲突", "安装路径", "来源文件", "安装时间"],
                rows,
                right_aligned={0, 1, 2},
                max_widths={1: 4, 2: 4, 3: 38, 4: 30, 5: 19},
            ))
            print()
            print(
                "命令: e <序号...> 启用文件 | d <序号...> 禁用文件 | "
                "u 卸载整个 Mod | q 返回"
            )
            raw = self._ask("Mod 文件管理> ").strip()
            if not raw:
                return
            if raw.casefold() in {"q", "b", "back", "返回"}:
                return
            if raw.casefold() in {"h", "help", "帮助"}:
                self._show_installed_help()
                continue

            parts = raw.split()
            command = parts[0].casefold()
            if command in {"e", "enable", "启用", "d", "disable", "禁用"}:
                indexes, error = self._parse_indexes(parts[1:], len(records))
                if error is not None or indexes is None:
                    self._invalid(error or "无效序号。")
                    continue
                enabling = command in {"e", "enable", "启用"}
                print()
                for index in indexes:
                    record = records[index - 1]
                    try:
                        result = (
                            enable_file(app.appid, record.relative_path)
                            if enabling
                            else disable_file(app.appid, record.relative_path)
                        )
                    except InstallError as exc:
                        print(f"[{index}] {record.relative_path}: {exc}")
                        continue
                    if result.changed:
                        if result.missing and not enabling:
                            print(
                                f"[{index}] {record.relative_path}: "
                                "游戏目录中的文件已不存在，已标记为禁用。"
                            )
                        else:
                            print(
                                f"[{index}] {record.relative_path}: 已"
                                f"{'启用' if enabling else '禁用'}。"
                            )
                    elif result.missing and enabling:
                        print(
                            f"[{index}] {record.relative_path}: "
                            "备份文件不存在，无法启用。"
                        )
                    elif result.conflicts:
                        print(
                            f"[{index}] {record.relative_path}: "
                            f"未{'启用' if enabling else '禁用'}，"
                            f"有 {len(result.conflicts)} 个同名或路径冲突文件。"
                        )
                        for relative in result.conflicts[:5]:
                            print(f"    - {relative}")
                        if len(result.conflicts) > 5:
                            print(
                                f"    ... 另有 {len(result.conflicts) - 5} 个"
                            )
                    else:
                        print(
                            f"[{index}] {record.relative_path}: 状态没有变化。"
                        )
                self._pause()
                continue

            if command in {"u", "uninstall", "卸载"}:
                try:
                    result = uninstall_mod(app.appid, mod_id)
                except InstallError as exc:
                    self._invalid(str(exc))
                    continue
                print()
                print(f"已删除 {len(result.removed)} 个文件。")
                if result.missing:
                    print(f"记录中有 {len(result.missing)} 个文件已不存在。")
                if result.archives_removed:
                    print(
                        "清理下载缓存 "
                        f"{len(result.archives_removed)} 个文件。"
                    )
                self._pause()
                return
            self._invalid(f"未知命令: {raw}")

    def _show_installed_help(self) -> None:
        self._clear()
        self._header()
        print("已安装 Mod 管理命令")
        print("-" * 68)
        print("  <序号>    查看该 Mod 的文件列表")
        print("  e <序号...>  整体启用多个 Mod 的全部文件")
        print("  d <序号...>  整体禁用多个 Mod 的全部文件")
        print("  u <序号>  卸载该 Mod 安装的全部文件")
        print("  h         显示本帮助")
        print("  q         返回游戏详情（回车同样返回）")
        print()
        print("文件列表内")
        print("  e <序号...>  启用多个文件")
        print("  d <序号...>  禁用多个文件")
        print("  u         卸载整个 Mod")
        print("  q         返回 Mod 列表")
        self._pause("按回车继续...")

    # ---- Nexus Mods ----------------------------------------------------

    def _get_nexus_client(self) -> NexusClient | None:
        if self._nexus_client is not None:
            return self._nexus_client
        key = self._nexus_api_key or load_nexus_api_key()
        if not key:
            self._clear()
            self._header()
            print("未配置 Nexus Mods API Key。")
            print()
            print("请设置环境变量 NEXUS_API_KEY，或写入以下任一文件：")
            print(f"  {nexus_config_path()}")
            print(f"  {local_nexus_config_path()}")
            print('文件格式: {"nexus_api_key": "你的 API Key"}')
            self._pause()
            return None
        self._nexus_api_key = key
        self._nexus_client = NexusClient(key)
        return self._nexus_client

    def _nexus_game_for(self, app: SteamApp) -> NexusGame | None:
        cached = self._nexus_matches.get(app.appid)
        if cached is not None:
            return cached

        client = self._get_nexus_client()
        if client is None:
            return None

        if self._nexus_games is None:
            try:
                print()
                print("正在获取 Nexus Mods 游戏目录...")
                sys.stdout.flush()
                self._nexus_games = tuple(client.games())
            except NexusError as exc:
                print(f"Nexus Mods 请求失败: {exc}")
                self._pause()
                return None

        game = match_game(app.name, self._nexus_games)
        if game is None:
            print()
            print(f"Nexus Mods 中未找到与 “{app.name}” 匹配的游戏。")
            domain = self._ask(
                "可手动输入 Nexus 游戏域（如 skyrimspecialedition，留空取消）: "
            ).strip()
            if not domain:
                return None
            game = NexusGame(
                id=0,
                name=app.name,
                domain=domain,
                url=f"https://www.nexusmods.com/{domain}",
            )

        self._nexus_matches[app.appid] = game
        return game

    def _show_nexus_mods(self, app: SteamApp) -> None:
        game = self._nexus_game_for(app)
        if game is None:
            return
        client = self._nexus_client
        if client is None:
            return

        page = 1
        query = ""
        while True:
            try:
                result = client.search_mods(
                    game.domain,
                    query=query or None,
                    page=page,
                )
            except (NexusError, ValueError) as exc:
                self._clear()
                self._header()
                print(f"Nexus Mods 请求失败: {exc}")
                self._pause()
                return

            self._render_nexus_mods(app, game, result, query)
            raw = self._ask("nexus> ").strip()
            if not raw:
                return
            command = raw.casefold()
            if command in {"q", "b", "back", "返回", "退出"}:
                return
            if command in {"h", "help", "?", "帮助"}:
                self._show_nexus_help()
                continue
            if command in {"s", "search", "搜索"}:
                entered = self._ask(
                    "搜索关键词（留空清除，至少 3 个字符）: "
                ).strip()
                if not entered:
                    query = ""
                    page = 1
                elif len(entered) < 3:
                    self._invalid("GameBanana 搜索关键词至少需要 3 个字符。")
                elif len(entered) > 100:
                    self._invalid("搜索关键词不能超过 100 个字符。")
                else:
                    query = entered
                    page = 1
                continue
            if command in {"c", "clear", "清除"}:
                query = ""
                page = 1
                continue
            if command in {"n", "next", "下一页"}:
                if page < result.total_pages:
                    page += 1
                else:
                    self._invalid("已经是最后一页。")
                continue
            if command in {"p", "prev", "上一页"}:
                if page > 1:
                    page -= 1
                else:
                    self._invalid("已经是第一页。")
                continue
            if raw.isdigit():
                index = int(raw)
                if 1 <= index <= len(result.mods):
                    self._show_nexus_mod(app, result.mods[index - 1])
                else:
                    self._invalid(f"序号超出范围: {raw}")
                continue
            self._invalid(f"未知命令: {raw}")

    def _render_nexus_mods(
        self,
        app: SteamApp,
        game: NexusGame,
        result: NexusSearchPage,
        query: str,
    ) -> None:
        self._clear()
        self._header()
        print(f"Nexus Mods: {game.name}")
        print(f"Steam 游戏: {app.name}")
        print(f"游戏域    : {game.domain}")
        print(f"游戏页面  : {game.page_url}")
        line = (
            f"排序: 认可数 ↓ | 第 {result.page}/{result.total_pages} 页"
            f" | 共 {result.total_count} 个模组"
        )
        if query:
            line += f" | 搜索: {query}"
        print(line)
        print()

        if result.mods:
            installed_ids = installed_mod_ids(app.appid)
            headers = [
                "#",
                "MOD ID",
                "已安装",
                "模组名称",
                "作者",
                "下载",
                "认可",
                "大小",
                "更新",
            ]
            rows = [
                [
                    str(index),
                    mod.mod_id,
                    "是" if mod.mod_id in installed_ids else "—",
                    mod.name,
                    mod.author or "—",
                    f"{mod.downloads:,}",
                    f"{mod.endorsements:,}",
                    human_size(mod.file_size_kb * 1024),
                    _short_date(mod.updated_at),
                ]
                for index, mod in enumerate(result.mods, start=1)
            ]
            print(
                render_table(
                    headers,
                    rows,
                    right_aligned={0, 1, 2, 5, 6, 7, 8},
                    max_widths={3: 40, 4: 18, 7: 9, 8: 10},
                )
            )
        else:
            print("没有找到模组。")
            if query:
                print("提示: 按 c 清除搜索，或换一个关键词。")

        print()
        print(
            "命令: <序号> 详情 | s 搜索 | c 清除搜索 | n 下一页 | "
            "p 上一页 | h 帮助 | q/回车 返回"
        )

    def _show_nexus_mod(self, app: SteamApp, mod: NexusMod) -> None:
        while True:
            self._clear()
            self._header()
            print(f"Nexus Mod 详情: {mod.name}")
            print("-" * 68)
            print(f"MOD ID      : {mod.mod_id}")
            print(f"游戏        : {mod.game_name} ({mod.game_domain})")
            print(f"作者        : {mod.author or '—'}")
            print(f"版本        : {mod.version or '—'}")
            print(f"分类        : {mod.category or '—'}")
            print(f"下载        : {mod.downloads:,}")
            print(f"独立下载    : {mod.unique_downloads:,}")
            print(f"认可        : {mod.endorsements:,}")
            print(f"大小        : {human_size(mod.file_size_kb * 1024)}")
            print(f"创建        : {_short_date(mod.created_at)}")
            print(f"更新        : {_short_date(mod.updated_at)}")
            print(f"成人内容    : {'是' if mod.adult else '否'}")
            print(f"Vortex 支持 : {'是' if mod.supports_vortex else '否'}")
            print()
            print("简介:")
            summary = mod.summary.strip() or "—"
            for line in textwrap.wrap(summary, width=64) or ["—"]:
                print(f"  {line}")
            print()
            print(f"页面        : {mod.page_url}")
            downloaded = downloaded_archive_count(mod.game_domain, mod.mod_id)
            installed = mod.mod_id in installed_mod_ids(app.appid)
            print(f"安装状态    : {'已安装' if installed else '未安装'}")
            print(f"下载缓存    : {downloaded} 个文件")
            print()
            print("命令: d 下载并安装 | h 帮助 | q/回车 返回")

            raw = self._ask("mod> ").strip()
            if not raw:
                return
            command = raw.casefold()
            if command in {"q", "b", "back", "返回", "退出"}:
                return
            if command in {"h", "help", "?", "帮助"}:
                self._show_nexus_mod_help()
                continue
            if command in {"d", "download", "下载", "安装"}:
                self._download_and_install_mod(app, mod)
                continue
            self._invalid(f"未知命令: {raw}")

    def _render_nexus_files(self, mod: NexusMod, files: Sequence[NexusFile]) -> None:
        self._clear()
        self._header()
        print(f"Nexus Mod 文件: {mod.name}")
        print(f"游戏域: {mod.game_domain} | MOD ID: {mod.mod_id}")
        print("-" * 68)
        headers = ["#", "FILE ID", "文件名", "分类", "版本", "大小"]
        rows = []
        for index, item in enumerate(files, start=1):
            size = item.size_bytes or item.size_kb * 1024
            rows.append(
                [
                    str(index),
                    item.file_id,
                    item.file_name or item.name,
                    item.category_name or "—",
                    item.version or "—",
                    human_size(size),
                ]
            )
        print(
            render_table(
                headers,
                rows,
                right_aligned={0, 1, 5},
                max_widths={2: 40, 3: 16, 4: 14, 5: 9},
            )
        )
        print()
        print("下载文件统一保存到管理器目录，不会直接写入游戏目录。")

    def _download_and_install_mod(self, app: SteamApp, mod: NexusMod) -> None:
        client = self._nexus_client
        if client is None:
            return
        try:
            files = client.files(mod.game_domain, mod.mod_id)
        except NexusError as exc:
            self._clear()
            self._header()
            print(f"获取文件列表失败: {exc}")
            self._pause()
            return
        if not files:
            self._clear()
            self._header()
            print("该模组没有可下载文件。")
            self._pause()
            return

        if len(files) == 1:
            nexus_file = files[0]
            print(f"仅有一个可下载文件，自动选择: {nexus_file.file_name}")
        else:
            self._render_nexus_files(mod, files)
            raw = self._ask("文件序号（留空取消）: ").strip()
            if not raw:
                return
            if not raw.isdigit():
                self._invalid(f"无效的文件序号: {raw}")
                return
            index = int(raw)
            if not 1 <= index <= len(files):
                self._invalid(f"文件序号超出范围: {raw}")
                return
            nexus_file = files[index - 1]
        print(f"文件页面: {mod.files_url(nexus_file.file_id)}")

        try:
            rule = install_rule_for(app.appid, mod.game_domain)
        except InstallRuleError as exc:
            self._clear()
            self._header()
            print(f"安装规则配置错误: {exc}")
            self._pause()
            return
        destination = archive_path(
            mod.game_domain,
            mod.mod_id,
            nexus_file.file_name,
        )
        try:
            archive, existed = ensure_archive(client, mod.game_domain, mod, nexus_file)
        except NexusPremiumRequiredError as exc:
            destination.parent.mkdir(parents=True, exist_ok=True)
            self._clear()
            self._header()
            print(f"无法通过 Nexus API 下载: {exc}")
            print()
            print("Nexus 的下载链接接口通常只对 Premium 用户开放。")
            print("请在浏览器打开该文件的下载页，点击 Manual Download：")
            print(f"  {mod.files_url(nexus_file.file_id)}")
            print()
            print(f"程序会监听目录: {manual_download_dir()}")
            print(f"等待文件: {nexus_file.file_name}")
            print("下载完成后会自动移动到管理器目录并继续安装。")
            print("按 Ctrl+C 取消等待。")
            print()
            try:
                archive = wait_for_download(
                    nexus_file.file_name,
                    destination,
                )
            except KeyboardInterrupt:
                print()
                print("已取消等待下载。")
                self._pause()
                return
            except InstallError as exc:
                print(f"监听下载失败: {exc}")
                self._pause()
                return
            if archive is None:
                print("等待下载超时。")
                self._pause()
                return
            existed = False
            print(f"已从下载目录接收文件: {archive}")
        except NexusError as exc:
            self._clear()
            self._header()
            print(f"下载失败: {exc}")
            self._pause()
            return

        if existed:
            print(f"使用管理器目录中的已下载文件: {archive}")
        else:
            print(f"文件已下载到管理器目录: {archive}")

        if rule is None:
            print("当前游戏尚未配置自动安装规则，文件不会复制到游戏目录。")
            self._pause()
            return

        try:
            result = install_archive(archive, app, rule, mod, nexus_file)
        except InstallError as exc:
            print(f"安装失败: {exc}")
            self._pause()
            return

        print(f"安装目录: {result.install_root}")
        print(f"来源模组: {mod.name}（MOD ID {mod.mod_id}）")
        print(f"来源文件: {nexus_file.file_name}（FILE ID {nexus_file.file_id}）")
        if result.installed:
            print(f"已安装 {len(result.installed)} 个文件：")
            for item in result.installed:
                print(f"  + {item}")
        if result.overwritten:
            print(f"已覆盖 {len(result.overwritten)} 个同来源文件：")
            for item in result.overwritten:
                print(f"  ~ {item}")
        if result.disabled:
            print(f"因同名默认禁用 {len(result.disabled)} 个文件：")
            for item in result.disabled:
                print(f"  - {item}")
            print("  可在游戏详情中按需逐个启用。")
        if result.conflicts:
            print(f"跳过 {len(result.conflicts)} 个文件名冲突：")
            for item in result.conflicts:
                print(f"  ! {item}")
        if not result.installed and not result.overwritten and not result.disabled:
            print("没有文件被安装。")
        print()
        print("每个文件都已记录在管理器安装清单中，并标注来源模组。")
        self._pause()

    def _show_nexus_mod_help(self) -> None:
        self._clear()
        self._header()
        print("Nexus Mod 详情命令")
        print("-" * 68)
        print("  d       下载文件并尝试安装到游戏目录")
        print("  h       显示本帮助")
        print("  q       返回模组列表（回车同样返回）")
        self._pause("按回车继续...")

    def _show_nexus_help(self) -> None:
        self._clear()
        self._header()
        print("Nexus Mods 命令")
        print("-" * 68)
        print("  <序号>  查看该模组的详细信息")
        print("  s       按名称搜索当前游戏的模组")
        print("  c       清除搜索关键词，回到默认排序")
        print("  n       下一页")
        print("  p       上一页")
        print("  h       显示本帮助")
        print("  q       返回游戏详情（回车同样返回）")
        self._pause("按回车继续...")

    # ---- GameBanana ----------------------------------------------------

    def _gamebanana_game_for(self, app: SteamApp) -> GameBananaGame | None:
        cached = self._gamebanana_matches.get(app.appid)
        if cached is not None:
            return cached
        client = self._gamebanana_client
        if client is None:
            client = GameBananaClient()
            self._gamebanana_client = client
        try:
            game = client.find_game(app.name)
        except GameBananaError as exc:
            self._clear()
            self._header()
            print(f"GameBanana 游戏匹配失败: {exc}")
            self._pause()
            return None
        if game is None:
            self._clear()
            self._header()
            print(f"GameBanana 中未找到与 “{app.name}” 匹配的游戏。")
            raw = self._ask(
                "可手动输入 GameBanana 游戏 ID（如 11534，留空取消）: "
            ).strip()
            if not raw:
                return None
            if not raw.isdigit():
                self._invalid(f"无效的游戏 ID: {raw}")
                return None
            game = GameBananaGame(game_id=int(raw), name=app.name)
        self._gamebanana_matches[app.appid] = game
        return game

    def _show_gamebanana_mods(self, app: SteamApp) -> None:
        game = self._gamebanana_game_for(app)
        if game is None:
            return
        client = self._gamebanana_client
        if client is None:
            return

        page = 1
        query = ""
        while True:
            try:
                result = client.search_mods(
                    game.game_id,
                    query=query or None,
                    page=page,
                )
            except GameBananaError as exc:
                self._clear()
                self._header()
                print(f"GameBanana 请求失败: {exc}")
                self._pause()
                return

            self._render_gamebanana_mods(app, game, result, query)
            raw = self._ask("gamebanana> ").strip()
            if not raw:
                return
            command = raw.casefold()
            if command in {"q", "b", "back", "返回", "退出"}:
                return
            if command in {"h", "help", "?", "帮助"}:
                self._show_gamebanana_help()
                continue
            if command in {"s", "search", "搜索"}:
                entered = self._ask(
                    "搜索关键词（留空清除，至少 3 个字符）: "
                ).strip()
                if not entered:
                    query = ""
                    page = 1
                elif len(entered) < 3:
                    self._invalid("GameBanana 搜索关键词至少需要 3 个字符。")
                elif len(entered) > 100:
                    self._invalid("搜索关键词不能超过 100 个字符。")
                else:
                    query = entered
                    page = 1
                continue
            if command in {"c", "clear", "清除"}:
                query = ""
                page = 1
                continue
            if command in {"n", "next", "下一页"}:
                if page < result.total_pages:
                    page += 1
                else:
                    self._invalid("已经是最后一页。")
                continue
            if command in {"p", "prev", "上一页"}:
                if page > 1:
                    page -= 1
                else:
                    self._invalid("已经是第一页。")
                continue
            if raw.isdigit():
                index = int(raw)
                if 1 <= index <= len(result.mods):
                    self._show_gamebanana_mod(app, game, result.mods[index - 1])
                else:
                    self._invalid(f"序号超出范围: {raw}")
                continue
            self._invalid(f"未知命令: {raw}")

    def _render_gamebanana_mods(
        self,
        app: SteamApp,
        game: GameBananaGame,
        result: GameBananaSearchPage,
        query: str,
    ) -> None:
        self._clear()
        self._header()
        print(f"GameBanana: {game.name}")
        print(f"Steam 游戏: {app.name}")
        print(f"游戏 ID    : {game.game_id}")
        print(f"游戏页面  : {game.mods_url}")
        line = (
            f"第 {result.page}/{result.total_pages} 页"
            f" | 共 {result.total_count} 条提交"
            " | 仅显示 Mod"
        )
        if query:
            line += f" | 搜索: {query}"
        print(line)
        print()

        if result.mods:
            installed_ids = installed_mod_ids(app.appid)
            headers = [
                "#",
                "MOD ID",
                "已安装",
                "模组名称",
                "作者",
                "分类",
                "点赞",
                "浏览",
                "更新",
            ]
            rows = [
                [
                    str(index),
                    mod.mod_id,
                    "是" if mod.mod_id in installed_ids else "—",
                    mod.name,
                    mod.submitter or "—",
                    mod.category or "—",
                    f"{mod.likes:,}",
                    f"{mod.views:,}",
                    _short_timestamp(mod.updated_at),
                ]
                for index, mod in enumerate(result.mods, start=1)
            ]
            print(
                render_table(
                    headers,
                    rows,
                    right_aligned={0, 1, 2, 6, 7, 8},
                    max_widths={3: 38, 4: 18, 5: 16, 8: 10},
                )
            )
        else:
            print("本页没有 Mod 提交。")
            if query:
                print("提示: 按 c 清除搜索，或换一个关键词。")

        print()
        print(
            "命令: <序号> 详情 | s 搜索 | c 清除搜索 | n 下一页 | "
            "p 上一页 | h 帮助 | q/回车 返回"
        )

    def _show_gamebanana_mod(
        self,
        app: SteamApp,
        game: GameBananaGame,
        mod: GameBananaMod,
    ) -> None:
        while True:
            self._clear()
            self._header()
            print(f"GameBanana Mod 详情: {mod.name}")
            print("-" * 68)
            print(f"MOD ID      : {mod.mod_id}")
            print(f"游戏        : {game.name} ({game.game_id})")
            print(f"作者        : {mod.submitter or '—'}")
            print(f"版本        : {mod.version or '—'}")
            print(f"分类        : {mod.category or '—'}")
            print(f"点赞        : {mod.likes:,}")
            print(f"浏览        : {mod.views:,}")
            print(f"创建        : {_short_timestamp(mod.added_at)}")
            print(f"更新        : {_short_timestamp(mod.updated_at)}")
            print(f"有文件      : {'是' if mod.has_files else '否'}")
            print()
            print(f"页面        : {mod.page_url}")
            installed = mod.mod_id in installed_mod_ids(app.appid)
            print(f"安装状态    : {'已安装' if installed else '未安装'}")
            print()
            print("命令: d 下载并安装 | h 帮助 | q/回车 返回")

            raw = self._ask("mod> ").strip()
            if not raw:
                return
            command = raw.casefold()
            if command in {"q", "b", "back", "返回", "退出"}:
                return
            if command in {"h", "help", "?", "帮助"}:
                self._show_gamebanana_mod_help()
                continue
            if command in {"d", "download", "下载", "安装"}:
                self._download_and_install_gamebanana_mod(app, game, mod)
                continue
            self._invalid(f"未知命令: {raw}")

    def _render_gamebanana_files(
        self,
        mod: GameBananaMod,
        files: Sequence[GameBananaFile],
    ) -> None:
        self._clear()
        self._header()
        print(f"GameBanana Mod 文件: {mod.name}")
        print(f"MOD ID: {mod.mod_id}")
        print("-" * 68)
        headers = ["#", "FILE ID", "文件名", "大小", "下载", "上传"]
        rows = [
            [
                str(index),
                item.file_id,
                item.file_name,
                human_size(item.size_bytes) if item.size_bytes else "—",
                f"{item.download_count:,}",
                _short_timestamp(item.uploaded_at),
            ]
            for index, item in enumerate(files, start=1)
        ]
        print(
            render_table(
                headers,
                rows,
                right_aligned={0, 1, 3, 4, 5},
                max_widths={2: 42, 5: 10},
            )
        )
        print()
        print("下载文件统一保存到管理器目录，不会直接写入游戏目录。")

    def _download_and_install_gamebanana_mod(
        self,
        app: SteamApp,
        game: GameBananaGame,
        mod: GameBananaMod,
    ) -> None:
        client = self._gamebanana_client
        if client is None:
            return
        try:
            files = client.files(mod.mod_id)
        except GameBananaError as exc:
            self._clear()
            self._header()
            print(f"获取文件列表失败: {exc}")
            self._pause()
            return
        if not files:
            self._clear()
            self._header()
            print("该模组没有可下载文件。")
            self._pause()
            return

        if len(files) == 1:
            gb_file = files[0]
            print(f"仅有一个可下载文件，自动选择: {gb_file.file_name}")
        else:
            self._render_gamebanana_files(mod, files)
            raw = self._ask("文件序号（留空取消）: ").strip()
            if not raw:
                return
            if not raw.isdigit():
                self._invalid(f"无效的文件序号: {raw}")
                return
            index = int(raw)
            if not 1 <= index <= len(files):
                self._invalid(f"文件序号超出范围: {raw}")
                return
            gb_file = files[index - 1]
        print(f"页面: {mod.page_url}")

        try:
            rule = install_rule_for_appid(app.appid)
        except InstallRuleError as exc:
            self._clear()
            self._header()
            print(f"安装规则配置错误: {exc}")
            self._pause()
            return

        try:
            archive, existed = ensure_gamebanana_archive(
                client,
                game.game_id,
                mod,
                gb_file,
            )
        except GameBananaError as exc:
            self._clear()
            self._header()
            print(f"下载失败: {exc}")
            self._pause()
            return

        if existed:
            print(f"使用管理器目录中的已下载文件: {archive}")
        else:
            print(f"文件已下载到管理器目录: {archive}")

        if rule is None:
            print("当前游戏尚未配置自动安装规则，文件不会复制到游戏目录。")
            self._pause()
            return

        try:
            result = install_archive(archive, app, rule, mod, gb_file)
        except InstallError as exc:
            print(f"安装失败: {exc}")
            self._pause()
            return

        print(f"安装目录: {result.install_root}")
        print(f"来源模组: {mod.name}（MOD ID {mod.mod_id}）")
        print(f"来源文件: {gb_file.file_name}（FILE ID {gb_file.file_id}）")
        if result.installed:
            print(f"已安装 {len(result.installed)} 个文件：")
            for item in result.installed:
                print(f"  + {item}")
        if result.overwritten:
            print(f"已覆盖 {len(result.overwritten)} 个同来源文件：")
            for item in result.overwritten:
                print(f"  ~ {item}")
        if result.disabled:
            print(f"因同名默认禁用 {len(result.disabled)} 个文件：")
            for item in result.disabled:
                print(f"  - {item}")
            print("  可在游戏详情中按需逐个启用。")
        if result.conflicts:
            print(f"跳过 {len(result.conflicts)} 个文件名冲突：")
            for item in result.conflicts:
                print(f"  ! {item}")
        if not result.installed and not result.overwritten and not result.disabled:
            print("没有文件被安装。")
        print()
        print("每个文件都已记录在管理器安装清单中，并标注来源模组。")
        self._pause()

    def _show_gamebanana_mod_help(self) -> None:
        self._clear()
        self._header()
        print("GameBanana Mod 详情命令")
        print("-" * 68)
        print("  d       下载文件并尝试安装到游戏目录")
        print("  h       显示本帮助")
        print("  q       返回模组列表（回车同样返回）")
        self._pause("按回车继续...")

    def _show_gamebanana_help(self) -> None:
        self._clear()
        self._header()
        print("GameBanana 命令")
        print("-" * 68)
        print("  <序号>  查看该模组的详细信息")
        print("  s       按名称搜索当前游戏的 Mod（至少 3 个字符）")
        print("  c       清除搜索关键词，回到默认排序")
        print("  n       下一页")
        print("  p       上一页")
        print("  h       显示本帮助")
        print("  q       返回游戏详情（回车同样返回）")
        self._pause("按回车继续...")

    def _show_help(self) -> None:
        self._clear()
        self._header()
        print("命令说明")
        print("-" * 68)
        print("  <序号>  查看对应编号游戏的详细信息")
        print("  l       查看所有 Steam 游戏库")
        print("  r       重新扫描 Steam 库和 appmanifest")
        print("  a       显示/隐藏 Steam Runtime、Proton 等工具")
        print("  i       显示/隐藏未完全安装的 app")
        print("  s       手动切换 Steam 根目录")
        print("  h       显示本帮助")
        print("  q       退出")
        print()
        print(
            "在游戏详情中按 n 浏览 Nexus Mods，按 g 浏览 GameBanana，"
            "按 m 管理已安装 Mod。"
        )
        self._pause()

    # ---- actions -------------------------------------------------------

    def _rescan(self) -> None:
        previous = self.installation
        try:
            self.installation = discover_steam(
                self._steam_root, self._extra_libraries
            )
        except (SteamNotFoundError, OSError) as exc:
            self.installation = previous
            self._invalid(f"重新扫描失败: {str(exc).splitlines()[0]}")

    def _change_root(self) -> None:
        self._clear()
        self._header()
        current = (
            str(self.installation.root)
            if self.installation is not None
            else "未加载"
        )
        print(f"当前 Steam 根目录: {current}")
        entered = self._ask("新的 Steam 根目录（留空取消）: ").strip()
        if not entered:
            return

        old_root = self._steam_root
        old_installation = self.installation
        self._steam_root = entered
        try:
            self.installation = discover_steam(
                self._steam_root, self._extra_libraries
            )
        except (SteamNotFoundError, OSError) as exc:
            self._steam_root = old_root
            self.installation = old_installation
            self._invalid(f"切换失败: {str(exc).splitlines()[0]}")

    def _invalid(self, message: str) -> None:
        print(message)
        self._pause("按回车继续...")


def run_interactive(
    *,
    steam_root: str | None = None,
    extra_libraries: Iterable[str] = (),
    include_tools: bool = False,
    include_incomplete: bool = False,
    input_fn: InputFn | None = None,
    tty: bool | None = None,
    nexus_client: NexusClient | None = None,
    nexus_api_key: str | None = None,
    gamebanana_client: GameBananaClient | None = None,
) -> int:
    session = InteractiveSession(
        steam_root=steam_root,
        extra_libraries=extra_libraries,
        include_tools=include_tools,
        include_incomplete=include_incomplete,
        input_fn=input_fn,
        tty=tty,
        nexus_client=nexus_client,
        nexus_api_key=nexus_api_key,
        gamebanana_client=gamebanana_client,
    )
    return session.run()
