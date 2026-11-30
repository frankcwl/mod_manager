# Linux Steam Mod Manager（原型）

一个使用 Python 编写、纯命令行界面的 Linux Steam 游戏 mod 管理器原型。

当前阶段已实现：

- 自动识别 Steam 安装位置；
- 读取所有 Steam 游戏库（包括 `libraryfolders.vdf` 中配置的额外磁盘/分区）；
- 扫描每个库中的 `appmanifest_*.acf`，列出当前已安装的游戏；
- 提供交互式中文命令行菜单，可浏览游戏、查看详情和 Steam 库；
- 对接 Nexus Mods API，按游戏名匹配 Nexus 游戏域，浏览、搜索和查看该游戏的 mod；
- 对接 GameBanana 公共 API，按游戏名匹配 GameBanana 游戏，浏览和搜索 Mod；
- 查看 mod 文件列表并下载到管理器自己的目录，不直接写入游戏目录；
- 按文件安装 mod：当前支持 Rune Factory: Guardians of Azuma 的 `Game/Content/Paks/~mods`，以及 GUILTY GEAR -STRIVE- 的 `RED/Content/Paks/~mods`；
- 每个安装文件都记录来源 mod、来源文件和压缩包路径；
- 支持按文件或整个 Mod 启用、禁用，按 Mod 卸载，禁用文件保存在管理器自己的备份目录；
- 免费 Nexus Key 下载时监听 `~/Downloads`，自动接收浏览器下载的文件；
- 同时保留表格与 JSON 非交互输出，方便脚本处理。

> 目前实现下载、按文件安装、按文件或整个 Mod 启用/禁用和按 Mod 卸载；加载顺序、依赖解析等功能尚未实现。

## 环境要求

- Linux
- Python 3.10+
- 无第三方运行时依赖

## 快速开始

```bash
cd /home/frankcwl/python/mod_manager

# 在终端中启动交互式菜单
python3 -m modmanager

# 直接列出已安装游戏（脚本/管道环境下的默认行为）
python3 -m modmanager list

# 查看自动识别到的 Steam 库
python3 -m modmanager libraries

# 以 JSON 输出（便于脚本处理）
python3 -m modmanager list --json

# 连 Steam Runtime、Proton、Redistributable 一起显示
python3 -m modmanager list --all

# 显式启动交互模式（即使输出被重定向）
python3 -m modmanager interactive
```

也可以安装成命令：

```bash
python3 -m pip install -e .
modmanager
```

## 交互模式

在终端里直接运行 `python3 -m modmanager`（或安装后的 `modmanager`）会进入交互菜单。主界面会显示游戏编号、APP ID、名称、大小和最后游玩时间。

| 输入 | 作用 |
| --- | --- |
| `<序号>` | 查看对应游戏的详细信息（APP ID、安装目录、状态等） |
| `l` | 查看所有 Steam 游戏库 |
| `r` | 重新扫描游戏库和 manifest |
| `a` | 显示/隐藏 Steam Runtime、Proton、Redistributable 等工具 |
| `i` | 显示/隐藏未完全安装的 app |
| `s` | 手动切换 Steam 根目录 |
| `h` | 查看命令帮助 |
| `q` | 退出 |

进入游戏详情后：

| 输入 | 作用 |
| --- | --- |
| `n` | 打开该游戏的 Nexus Mods 模组列表 |
| `g` | 打开该游戏的 GameBanana Mod 列表 |
| `m` | 管理管理器已安装的 Mod |
| `q` / 回车 | 返回游戏列表 |

Nexus 模组列表支持：

| 输入 | 作用 |
| --- | --- |
| `<序号>` | 查看 mod 详情 |
| `s` | 按名称搜索当前游戏的 mod |
| `c` | 清除搜索，恢复默认排序 |
| `n` / `p` | 下一页 / 上一页 |
| `h` | 查看 Nexus 命令帮助 |
| `q` / 回车 | 返回游戏详情 |

模组列表会显示 `已安装` 列：当前游戏的安装清单中存在该 Mod 的记录时标为 `是`。Mod 详情中会分别显示安装状态和下载缓存数量；卸载 Mod 时会同时删除管理器中的下载缓存。

模组详情支持：

| 输入 | 作用 |
| --- | --- |
| `d` | 查看文件列表，下载并尝试安装到游戏目录 |
| `h` | 查看详情命令帮助 |
| `q` / 回车 | 返回模组列表 |

### 管理已安装 Mod

在游戏详情中按 `m`，会读取 `.modmanager/installed/<appid>.json`，按 Mod 汇总显示：

- Mod ID、名称、文件数、启用比例、同名冲突文件数和最近安装时间；
- 进入某个 Mod 后，每个文件分别显示启用状态、是否与其他文件同名冲突、安装路径、来源文件和安装时间；页面顶部显示该 Mod 的 Nexus 链接。

Mod 列表支持：

| 输入 | 作用 |
| --- | --- |
| `<序号>` | 查看该 Mod 的文件列表 |
| `e <序号...>` | 整体启用一个或多个 Mod，可写多个序号，如 `e 1 2 3` |
| `d <序号...>` | 整体禁用一个或多个 Mod，可写多个序号，如 `d 1 2 3` |
| `u <序号>` | 卸载该 Mod 安装的全部文件，包括管理器备份 |
| `q` / 回车 | 返回游戏详情 |

文件列表支持：

| 输入 | 作用 |
| --- | --- |
| `e <序号...>` | 启用一个或多个文件，可写多个序号 |
| `d <序号...>` | 禁用一个或多个文件，可写多个序号 |
| `u` | 卸载整个 Mod |
| `q` / 回车 | 返回 Mod 列表 |

文件是独立管理的：同一个 Mod 压缩包里的多个文件可以分别启用/禁用，也可以对整个 Mod 执行整体启用/禁用。每个文件仍然保留来源 Mod、来源文件和压缩包信息。这样可以在同一个 Mod 内选择某个变体，或只关闭与其他 Mod 冲突的单个文件。禁用后的文件保存在：

```text
.modmanager/disabled/<appid>/<mod_id>/
```

启用单个文件或整体启用 Mod 时会检查同名冲突：只要任意两个已启用文件的文件名相同（不比较目录），就判定为冲突。整体启用按路径顺序逐个恢复文件；遇到同名冲突的文件会跳过，继续启用其余文件。因此同一个 Mod 内有多个同名变体时，默认只启用排序靠前的那个。卸载整个 Mod 会同时清理游戏目录、管理器备份和该 Mod 的下载缓存，并移除清单记录。

当标准输入或标准输出不是终端时（例如通过管道调用），不带参数的 `modmanager` 会自动回退到 `list`，避免交互提示卡住脚本。

## Nexus Mods 集成

在游戏详情中按 `n`，程序会：

1. 读取 Nexus 游戏目录；
2. 用 Steam 游戏名匹配 Nexus 游戏域（会处理 `™`、`&`、罗马数字等差异）；
3. 调用 Nexus Mods v3 搜索接口，按认可数从高到低列出 mod；
4. 支持关键词搜索、翻页和查看单个 mod 的详情；
5. 在 mod 详情中按 `d`，读取文件列表；只有一个可下载文件时自动选择，否则手动选择文件，然后下载并尝试安装；
6. 在游戏详情按 `m`，查看、按文件或整个 Mod 启用/禁用，或卸载管理器已经安装的 Mod。

如果自动匹配失败，程序会提示手动输入 Nexus 游戏域，例如 `skyrimspecialedition`。

### 配置 API Key

API Key 不会写入代码仓库。按优先级从以下位置读取：

1. 环境变量 `NEXUS_API_KEY` 或 `NEXUSMODS_API_KEY`；
2. `NEXUS_CONFIG` 指定的 JSON 文件；
3. `$XDG_CONFIG_HOME/modmanager/config.json`（默认 `~/.config/modmanager/config.json`）；
4. 当前目录或项目目录下的 `.modmanager/config.json`。

推荐使用环境变量：

```bash
export NEXUS_API_KEY='你的 API Key'
python3 -m modmanager
```

也可以创建配置文件：

```json
{
  "nexus_api_key": "你的 API Key"
}
```

项目内的 `.modmanager/` 已加入 `.gitignore`。如果配置目录不可写，可以把文件放在项目的 `.modmanager/config.json`，程序会自动读取。

## GameBanana 集成

GameBanana 使用公开只读 API，不需要 API Key，也不需要登录。

在游戏详情中按 `g` 会：

1. 用 Steam 游戏名搜索 GameBanana 游戏；
2. 优先匹配规范化后的完整名称，例如 `GUILTY GEAR -STRIVE-`；
3. 匹配失败时提示手动输入 GameBanana 游戏 ID；
4. 列出该游戏的 Mod 提交，支持按名称搜索、翻页和查看详情；搜索词至少需要 3 个字符；
5. 进入 Mod 后按 `d` 选择文件并下载安装。

GameBanana 列表接口返回的是该游戏下的混合提交类型（Mod、Sound、Tool 等），程序只显示其中 `_sModelName == "Mod"` 的条目，因此分页总数显示的是全部提交数，单页实际 Mod 数可能少于 15 个。

GameBanana 下载文件同样保存到管理器目录：

```text
.modmanager/downloads/gamebanana-<game_id>/<mod_id>/<文件名>
```

GameBanana 没有 Nexus 的 Premium 下载限制，文件通过 `https://gamebanana.com/dl/<file_id>` 直接下载。

## 下载与安装

### 下载位置

所有下载统一保存在管理器目录，默认是项目下的 `.modmanager/`，不会直接下载到游戏目录：

```text
.modmanager/
├── downloads/
│   └── <nexus游戏域>/<mod_id>/<文件名>
├── installed/
│   └── <appid>.json
└── staging/                 # 解压时的临时目录，完成后自动清理
```

可以用环境变量 `MODMANAGER_DATA_DIR` 改写管理器目录：

```bash
export MODMANAGER_DATA_DIR="$HOME/.local/share/linux-steam-mod-manager"
```

浏览器下载监听目录默认是 `~/Downloads`，可以用 `MODMANAGER_DOWNLOAD_WATCH_DIR` 改写：

```bash
export MODMANAGER_DOWNLOAD_WATCH_DIR="$HOME/下载"
```

### 安装规则

安装规则不写在代码里，默认放在项目根目录的 `install_rules.json`。内置配置有两条：

| 游戏 | APP ID | 目标目录（相对游戏安装目录） |
| --- | --- | --- |
| Rune Factory: Guardians of Azuma | 2864560 | `Game/Content/Paks/~mods` |
| GUILTY GEAR -STRIVE- | 1384160 | `RED/Content/Paks/~mods` |

可以用 `MODMANAGER_RULES` 指向其他规则文件：

```bash
export MODMANAGER_RULES="$HOME/.config/modmanager/install_rules.json"
```

文件格式：

```json
{
  "rules": [
    {
      "appid": 2864560,
      "game_domain": "runefactoryguardiansofazuma",
      "relative_target": "Game/Content/Paks/~mods",
      "display_name": "Rune Factory: Guardians of Azuma"
    },
    {
      "appid": 1384160,
      "game_domain": "guiltygearstrive",
      "relative_target": "RED/Content/Paks/~mods",
      "display_name": "GUILTY GEAR -STRIVE-"
    }
  ]
}
```

约束：

- `appid` 必须是正整数，不能重复；
- Nexus 安装时 `appid` 和 `game_domain` 必须同时匹配，否则不会应用；
- GameBanana 安装只按 `appid` 查找规则；`game_domain` 仍用于记录 Nexus 页面链接；
- `relative_target` 必须是相对路径，使用 `/` 分隔，不能是绝对路径或包含 `..`；
- `display_name` 可省略，默认使用 `game_domain`；
- 未知字段会被拒绝，避免拼写错误被静默忽略。

查看当前规则：

```bash
python3 -m modmanager rules
python3 -m modmanager rules --json
```

规则在每次安装时重新读取，修改配置文件后不需要重启程序。没有匹配规则时，文件仍会下载到管理器目录，但不会复制到游戏目录。

压缩包会被解压到临时目录，然后把其中的每个文件分别复制到目标目录。文件在压缩包内的相对路径会保留。每个文件都在 `.modmanager/installed/<appid>.json` 中单独记录，包括：

- 相对安装路径；
- 来源 mod ID / 名称；
- 来源文件 ID / 文件名；
- 压缩包路径和安装时间。

### 冲突处理

- 只要文件名相同就判定冲突，不比较所在目录；不分析 `.pak` 内部内容或加载顺序。
- 安装时，如果同名文件已被其他 Mod 启用，跳过该文件并在结果中标记冲突；同一个 Mod 内部的同名变体都会安装，但默认只启用路径排序最靠前的一个，其余文件进入禁用备份，避免刚下载完就产生同名冲突。
- 重新安装同一个 mod 的同一个文件时，允许覆盖它自己之前安装的文件。
- 整体启用 Mod 时按路径顺序逐个启用；与其他 Mod 或同一 Mod 内已启用文件的同名冲突会跳过该文件，继续处理其余文件。
- 其他游戏暂时没有安装规则：文件仍会下载到管理器目录，但不会复制到游戏目录。

### 支持的压缩格式

- `.zip`、`.tar`、`.tar.gz`/`.tgz`、`.tar.bz2`/`.tbz2`、`.tar.xz`/`.txz`：Python 标准库直接解压；
- `.rar`：需要系统安装 `unrar`；
- `.7z`：需要系统安装 `7zip` 或 `p7zip`（提供 `7z`/`7zz`/`7za`）。

解压时会拒绝绝对路径、`..` 路径逃逸和符号链接。

### Nexus 下载限制与浏览器下载监听

Nexus 的 `download_link` API 通常只对 Premium 用户开放。使用免费 API Key 时，选择文件（只有一个文件时自动选择）后会看到 403，程序会：

1. 打印该文件的 Nexus 下载页地址（带 `tab=files&file_id=...`，可直接打开对应文件）；
2. 让你在浏览器中点击 `Manual Download`；
3. 监听 `~/Downloads`（或 `MODMANAGER_DOWNLOAD_WATCH_DIR`）；
4. 匹配目标文件名，或浏览器自动生成的 `文件名 (1).zip` 形式；
5. 等文件大小稳定后，自动移动到 `.modmanager/downloads/...` 并继续安装。

程序会忽略 `.crdownload`、`.part`、`.download`、`.tmp` 等未完成文件。按 `Ctrl+C` 可以取消等待，默认等待超时为 600 秒。

使用 Premium Key 时可以直接由程序下载，不需要浏览器监听。

## 输出示例

```text
Steam root: /home/frankcwl/.local/share/Steam
Libraries:  1

 APP ID  NAME                                     SIZE  LAST PLAYED  LIBRARY
1384160  GUILTY GEAR -STRIVE-                 30.0 GiB  2026-11-29   default
1364780  Street Fighter™ 6                   106.7 GiB  2026-11-21   default

6 games shown (7 tools hidden; use --include-tools to show them).
```

`LIBRARY` 为 `default` 表示游戏位于 Steam 主库；其他库会显示完整路径。

## 常用参数

| 参数 | 说明 |
| --- | --- |
| `interactive` | 启动交互式菜单（TTY 下不带命令时默认） |
| `list` | 列出游戏（非 TTY 下不带命令时默认） |
| `libraries` | 列出识别到的 Steam 库路径 |
| `rules` | 查看当前安装规则配置文件 |
| `--steam-root PATH` | 手动指定 Steam 安装目录 |
| `--library PATH` | 追加 `libraryfolders.vdf` 中没有记录的库，可重复使用 |
| `--include-tools` | 显示 Steam Linux Runtime、Proton、Redistributable 等工具 |
| `--include-incomplete` | 显示未完全安装/正在更新的 app，并增加 STATUS 列 |
| `--all` | 等价于同时使用上面两个 include 参数 |
| `--json` | 输出 JSON |
| `--version` | 显示版本 |

示例：

```bash
# Steam 装在非标准位置，游戏库在另一块盘
python3 -m modmanager \
  --steam-root /mnt/ssd/Steam \
  --library /mnt/hdd/SteamLibrary

# 查看所有 manifest，包括正在下载/更新的项目
python3 -m modmanager --all
```

## 识别逻辑

1. **定位 Steam 根目录**，按优先级尝试：
   - `--steam-root`
   - 环境变量 `STEAM_ROOT` / `STEAM_PATH` / `STEAM_DIR`
   - `~/.steam/steam`、`~/.steam/root`、`~/.local/share/Steam`
   - Flatpak：`~/.var/app/com.valvesoftware.Steam/...`
   - Snap：`~/snap/steam/common/.local/share/Steam`
   - `$XDG_DATA_HOME/Steam`
   - `~/.steam/registry.vdf` 中的 `SteamPath`
2. **读取库列表**：解析 `<Steam>/steamapps/libraryfolders.vdf`，同时兼容旧版直接把路径放在数字键下的格式；主库始终会被加入。
3. **扫描已安装 app**：解析每个库的 `steamapps/appmanifest_*.acf`，读取 `appid`、`name`、`installdir`、`StateFlags`、`SizeOnDisk`、`LastUpdated`、`LastPlayed`。
4. **过滤**：
   - 默认只显示 `StateFlags & 4`（完全安装）的 app；
   - 默认隐藏已知的 Runtime/Proton/Redistributable；
   - 同一个 appid 出现在多个库时，优先保留完全安装、最近更新的那一份，并给出警告。

`libraryfolders.vdf` 和 `appmanifest_*.acf` 都由内置的轻量 VDF 解析器读取，不依赖 `vdf` 等第三方包。

## JSON 结构

`python3 -m modmanager --json` 的输出大致如下：

```json
{
  "steam_root": "/home/me/.local/share/Steam",
  "libraries": [
    {
      "path": "/home/me/.local/share/Steam",
      "steamapps": "/home/me/.local/share/Steam/steamapps",
      "exists": true,
      "manifest_count": 13
    }
  ],
  "apps": [
    {
      "appid": 440,
      "name": "Team Fortress 2",
      "installdir": "Team Fortress 2",
      "install_path": "/home/me/.local/share/Steam/steamapps/common/Team Fortress 2",
      "library": "/home/me/.local/share/Steam",
      "state_flags": 4,
      "status": "installed",
      "size_on_disk": 123456789,
      "last_updated": "2026-01-01T12:00:00+08:00",
      "last_played": null,
      "is_tool": false
    }
  ],
  "counts": {
    "shown": 1,
    "installed_total": 13,
    "tools_hidden": 7,
    "incomplete_hidden": 0
  }
}
```

`libraries` 命令的 JSON 输出为：

```json
{
  "steam_root": "/home/me/.local/share/Steam",
  "libraries": [
    {
      "path": "/home/me/.local/share/Steam",
      "steamapps": "/home/me/.local/share/Steam/steamapps",
      "exists": true,
      "manifest_count": 13
    }
  ]
}
```

## 项目结构

```text
mod_manager/
├── modmanager/
│   ├── __init__.py
│   ├── __main__.py
│   ├── cli.py        # 参数解析、表格/JSON 输出
│   ├── gamebanana.py # GameBanana 公共 API 客户端、游戏匹配和下载
│   ├── installer.py # 下载存储、解压、按文件安装和安装清单
│   ├── interactive.py# 交互式菜单
│   ├── nexus.py      # Nexus Mods API 客户端、下载、游戏名匹配
│   ├── rules.py      # 安装规则配置加载与校验
│   ├── table.py      # 支持中英文宽度的文本表格
│   ├── steam.py      # Steam 根目录/库发现、ACF 扫描、过滤
│   └── vdf.py        # 无依赖 VDF/ACF 解析器
├── install_rules.json # 用户可编辑的安装规则
├── tests/
│   ├── helpers.py
│   ├── test_cli.py
│   ├── test_gamebanana.py
│   ├── test_installer.py
│   ├── test_interactive.py
│   ├── test_nexus.py
│   ├── test_steam.py
│   └── test_vdf.py
├── pyproject.toml
└── README.md
```

## 测试

```bash
python3 -m unittest discover -v
```

## 已知限制

- 仅面向 Linux；未处理 Windows 路径或 Windows 盘符。
- 工具类 app（Runtime/Proton/Redistributable）通过已知 appid 和名称启发式识别，未来可改为读取更完整的 Steam 元数据。
- 只读取 `appmanifest_*.acf`；Steam 正在下载但尚未生成 manifest 的项目不会显示。
- 不解析 Steam 用户收藏、分类、游玩时长等云端/本地配置。
- Nexus 免费 API Key 通常无法直接生成下载链接；需要在浏览器点击 Manual Download，由程序监听 `~/Downloads` 自动接收。
- 默认配置包含 Rune Factory: Guardians of Azuma 和 GUILTY GEAR -STRIVE-；其他游戏可在 `install_rules.json` 中按需添加。
- GameBanana 列表只能过滤 Mod 提交，无法从 API 获取“仅 Mod”的总数；分页总数包含 Sound、Tool 等其他提交类型。
- GameBanana 集成只使用公开只读接口，不处理登录、点赞、评论或上传。
- 只处理文件名相同冲突（不比较目录）；整体启用时按路径顺序跳过冲突文件；程序不会自动分析 pak 内部资源覆盖、加载顺序或依赖。
- 已安装 Mod 管理只基于管理器自己写入的清单；手动复制进游戏目录的文件不会被识别或卸载。
- Nexus 列表的 `已安装` 标记来自安装清单，不来自下载缓存；未安装但仍有缓存的 Mod 不会显示为已安装。
- 文件启用/禁用通过移动文件到管理器备份实现，不处理加载顺序、依赖解析或原始游戏文件备份。
- 不处理 Nexus 登录/OAuth，只使用 API Key。
- Nexus API 需要有效的 API Key；无 Key 时只影响 mod 浏览，Steam 游戏列表仍可正常使用。

## 下一步

1. 在 `install_rules.json` 中为更多游戏增加安装规则（如 `BepInEx/plugins`、`mods/`、`Data/` 等）。
2. 增加加载顺序和依赖管理。
3. 处理更复杂的冲突，并备份/恢复原始文件。
4. 在现有交互菜单上增加更完整的 TUI 或 Web UI（后续阶段）。
