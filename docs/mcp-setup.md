# CS2MCP 三端接入备忘

> 新电脑先看[施工工具迁移指南](construction-portability.md)。本仓施工基线为 `0.9.0-searoc.8`，配套原版 83 工具服务。§10 记录当前 .8 的部署和恢复；其他桥版本保留历史索引。

> 文中 `<REPO_ROOT>`、`<CS2_GAME_DIR>`、`%USERPROFILE%` 为本机环境占位符；不要把真实用户名或绝对路径写入公开仓库。

- 初次接入记录日期：2026-12-19
- 工程目录：`<REPO_ROOT>`（本仓库根目录）
- 游戏安装目录：`<CS2_GAME_DIR>`（默认 Steam 路径形如 `<SteamLibrary>/steamapps/common/Cities Skylines II`）
- 上游仓库：`https://github.com/LancerComet/cities-skylines-2-mcp`（提交 `d035511273b912bf505aece3f31355f8d370f22d`，Apache-2.0）
- MCP 版本：`cs2-mcp 0.8.0`（运行时共注册 83 个工具）

## 1. 编译产物

| 组件 | 命令 | 产物 / 部署位置 |
|---|---|---|
| 游戏内桥（C#） | 由[迁移指南的 .8 构建流程](construction-portability.md#2-还原施工桥)生成 Release 产物 | 另获批准并确认退出后按 §10 安装 DLL 和 PDB |
| MCP Server（TypeScript） | 按迁移指南从锁定的原版服务检出构建 | <REPO_ROOT>/vendor/cities-skylines-2-mcp/mcp-server/dist/index.js |

- 构建环境：.NET SDK 8.0.428、Node.js v24.16.0、npm 11.13.0。
- 未创建 `mcp-server/.env`；全部使用默认值（桥接地址 `http://127.0.0.1:8642`，无共享令牌）。
- 启动冒烟测试（无游戏运行）：`initialize` 成功，`serverInfo = cs2-mcp 0.8.0`，`tools/list` 返回 83 个工具；调用 `cs2_ping` 返回可读错误“Cannot reach the CS2 bridge at http://127.0.0.1:8642”，进程不崩溃。

## 2. 三端注册结果

统一服务名：`cs2`；启动命令：`node "<REPO_ROOT>/vendor/cities-skylines-2-mcp/mcp-server/dist/index.js"`（JSON/TOML 中统一使用正斜杠）。

MCP 注册只说明客户端能挂载服务。项目为 Claude Code、OpenCode 和 Codex 生成 20 席角色与权限配置，并为三端同步 SOP Skills。派单锁的启用步骤：

- **Claude Code**：打开仓库并信任目录即可，钩子随 `.claude/settings.json` 生效，自身出错时按拒绝处理。
- **Codex**：信任项目目录后，还要对 `.codex/hooks.json` 里的钩子点一次信任（启动时会提示，也可以用 `/hooks` 查看）。没点信任时钩子不运行，派单锁不起作用；脚本更新不用重新信任，钩子定义变了才要。Codex 的钩子超时或 Python 起不来时会放行，这一点弱于 Claude Code。
- **OpenCode**：玩游戏时把入口切到 `cs2-director`，开发时用 `build`。`build` 等入口按权限规则拒绝直接用 `python` 跑联机脚本。规则覆盖直接调用，不能识别所有别名和包装形式。
- **边界**：这是协作式派单规则。实际执行联机脚本、调用获准的实机工具或派出游戏角色时，仍标记整个会话。钩子识别常见的 PowerShell 源码读取、行号展示和仅作数据的正文。把读取内容交给解释器运行时仍检查。Codex 若无法确认单条命令的执行目录，继续按仓库目录保守复核，命令中明确的切目录和绝对路径可用于定位。确认误锁时由市长移除 `logs/play-sessions/<会话编号>`。任意动态代码和终端面板操作的可见性仍有限。

实机执行应使用已核实能调用专职角色的客户端，并按项目工单、人工审批和写锁规程验收。

| 客户端 | 实际配置文件 | 作用域 | 写入方式 | 校验结果 |
|---|---|---|---|---|
| ChatGPT / Codex CLI `0.164.0` | `%USERPROFILE%\.codex\config.toml` → `[mcp_servers.cs2]` | 全局（所有项目） | `codex mcp add cs2 -- node "<REPO_ROOT>/vendor/cities-skylines-2-mcp/mcp-server/dist/index.js"`，随后在该表补写 `tool_timeout_sec = 120` | `codex mcp list` 显示 `cs2 | node | .../dist/index.js | enabled`；`codex mcp get cs2` 显示 `transport: stdio`、`tool_timeout_sec: 120` |
| Claude Code `2.1.351` | `%USERPROFILE%\.claude.json`（user 作用域 MCP 配置） | 用户全局（所有项目） | `claude mcp add --scope user --transport stdio cs2 -- node "<REPO_ROOT>/vendor/cities-skylines-2-mcp/mcp-server/dist/index.js"` | `claude mcp list` 列出 `cs2: node .../dist/index.js`；`claude mcp get cs2` 显示 `Scope: User config (available in all your projects)`、`Type: stdio`。首次在本项目使用需运行 `claude` 信任该目录后才会启动健康检查 |
| OpenCode `2.5.1`（V2） | `%USERPROFILE%\.config\opencode\opencode.jsonc` → `mcp.servers.cs2` | 全局（`--global`） | `opencode-cli.exe mcp add --global cs2 -- node "<REPO_ROOT>/vendor/cities-skylines-2-mcp/mcp-server/dist/index.js"` | `opencode mcp list` 显示 `✓ cs2 connected`；当前会话工具目录已出现 `cs2`（83 个工具） |

写入后的 Codex 片段（将 `<REPO_ROOT>` 替换为实际仓库路径并统一用正斜杠）：

```toml
[mcp_servers.cs2]
command = "node"
args = ["<REPO_ROOT>/vendor/cities-skylines-2-mcp/mcp-server/dist/index.js"]
tool_timeout_sec = 120
```

写入后的 OpenCode 片段（OpenCode V2 使用 `mcp.servers`）：

```jsonc
"cs2": {
  "type": "local",
  "command": [
    "node",
    "<REPO_ROOT>/vendor/cities-skylines-2-mcp/mcp-server/dist/index.js"
  ]
}
```

## 3. 修改前备份

下表为注册前备份的通用路径模板（时间戳为当次运行值）：

| 原文件 | 备份文件 | 校验 |
|---|---|---|
| `%USERPROFILE%\.codex\config.toml` | `%USERPROFILE%\.codex\config.toml.bak-cs2-<timestamp>` | 与原件比较 SHA-256 一致 |
| `%USERPROFILE%\.claude.json` | `%USERPROFILE%\.claude.json.bak-cs2-<timestamp>` | 与原件比较 SHA-256 一致 |
| `%USERPROFILE%\.claude\settings.json` | `%USERPROFILE%\.claude\settings.json.bak-cs2-<timestamp>` | 与原件比较 SHA-256 一致 |
| `%USERPROFILE%\.config\opencode\opencode.jsonc` | `%USERPROFILE%\.config\opencode\opencode.jsonc.bak-cs2-<timestamp>` | 与原件比较 SHA-256 一致 |

与原配置的差异检查：OpenCode 配置仅在 `mcp.servers` 内新增了 `cs2` 一项；原有模型、provider、plugins、commands 等字段均未改动；Codex 仅新增 `[mcp_servers.cs2]` 表；Claude 仅新增 `cs2` 用户级 server 条目。三端原有其他 MCP 条目均保留。

## 4. 回滚方式

```powershell
# 方案 A：使用客户端命令移除
codex mcp remove cs2
claude mcp remove cs2 -s user
& "$env:LOCALAPPDATA\Programs\ai.opencode.desktop\resources\opencode-cli.exe" mcp list   # 查看后手动从 opencode.jsonc 的 mcp.servers 删除 cs2

# 方案 B：恢复备份（会连同注册期间其他无关改动一起回退，先确认）
Copy-Item "$env:USERPROFILE\.codex\config.toml.bak-cs2-<timestamp>" "$env:USERPROFILE\.codex\config.toml" -Force
Copy-Item "$env:USERPROFILE\.claude.json.bak-cs2-<timestamp>" "$env:USERPROFILE\.claude.json" -Force
Copy-Item "$env:USERPROFILE\.config\opencode\opencode.jsonc.bak-cs2-<timestamp>" "$env:USERPROFILE\.config\opencode\opencode.jsonc" -Force
```

## 5. 常见问题

- **OpenCode CLI 不在 PATH**：本机复核的桌面版 2.6.4 在 `%LOCALAPPDATA%\Programs\ai.opencode.desktop\opencode-cli.exe`。从项目目录以 `debug agents --standalone` 检查加载后的角色权限，快照角色允许的动作示例为 `cs2_cs2_ping`（服务名加原始工具名）。
- **端口 / 令牌**：默认仅监听 `127.0.0.1:8642`。如需自定义，在 `vendor/cities-skylines-2-mcp/mcp-server/.env` 设置 `CS2_BRIDGE_URL`、`CS2MCP_TOKEN`，并给游戏进程设置同名 `CS2MCP_TOKEN`；修改后重启游戏与客户端。不要把带令牌的 `.env` 提交到仓库。
- **Claude Code 显示 Not checked**：在仓库根目录运行一次 `claude` 并信任该文件夹后，`claude mcp list` 会执行健康检查。
- **Codex 超时**：已设置 `tool_timeout_sec = 120`，覆盖大片区网格修路的异步轮询耗时。
- **游戏侧要求**：经市长恢复实机校准后，载入目标存档并确认 `Mods\CS2MCP\CS2MCP.dll` 已加载，由 `snapshot-analyst` 按只读探测流程确认桥接与真实字段。存档经济模式另由市长在游戏面板确认。

## 6. 二期接入：cities2-kb（机制百科 MCP）

- 上游：`vendor/Cities2-MCP`（`cities2-mcp 0.6.0`，Python 3.10+，`pip install -e`，纯标准库）；启动命令：`python -m cities2_mcp.mcp_server --game-dir "<CS2_GAME_DIR>"`（或设置环境变量 `CITIES2_GAME_DIR=<CS2_GAME_DIR>` 后运行 `python scripts/kb_query.py --status`）。
- 冒烟：tools=13；`source_status` 显示 wiki 148 页/1320 块、game_encyclopedia available=true、230 条目（`Locale.cok` 读取成功）。
- 备份路径模板：`~/.codex/config.toml.bak-cities2kb-<timestamp>`、`~/.claude.json.bak-cities2kb-<timestamp>`、`~/.config/opencode/opencode.jsonc.bak-cities2kb-<timestamp>`。
- 三端注册（服务名 `cities2-kb`，与 `cs2` 共存）：Codex `[mcp_servers.cities2-kb]`（`codex mcp get cities2-kb` 显示 command/args/env）；Claude user scope（`claude mcp get cities2-kb` 显示 User config + 环境变量）；OpenCode `opencode mcp list` 显示 `✓ cities2-kb connected` 且 `✓ cs2 connected`。当前会话已加载 `cities2-kb` 13 个工具。

## 7. 地形平整隔离候选

历史地形平整候选的构建及试验记录。现装没有经确认的原生平整工单入口时按人工接管。原记录见 Git 的 `ab740e5:docs/mcp-setup.md` 本节。

## 8. 城市读数隔离候选

历史城市读数对表。当前采集与面板核对按实际 .8 字段及 [面板补充证据](panel-evidence.md) 办理。原记录见 Git 的 `ab740e5:docs/mcp-setup.md` 本节。

## 9. 规划与施工隔离候选

历史规划与施工候选及试验记录。项目施工使用下面的 .8 部署说明及[点名施工](construction-portability.md#4-点名施工)。原记录见 Git 的 `ab740e5:docs/mcp-setup.md` 本节。

## 10. 换装 searoc.8

`0.9.0-searoc.8` 已用于实机点名建设和划区。以下是从旧版升级的操作记录，首次安装没有旧文件时跳过备份步骤。新机器须单独确认游戏版本、实际载入的桥和存档。构建与补丁见上游锁的 `cs2_junction_controls`、`cs2_city_actions`。

换装使用同批确认的本地脚本和桥文件，未经授权不更换。

### 10.1 停工和存档

1. 让总控停下施工：当前工单做完，或停在已经回读核对过的步骤。
2. 仓库里没有 `logs/work-order.lock`；`logs/rollback/ledger.json` 的 `pending` 是空的。
3. 保留市长确认的回退档及其身份。市长另批测试档时按批准范围单独保存。
4. 关掉游戏。

### 10.2 备份和换文件

要换的只有 Mod 目录里的 `CS2MCP.dll`，同名的 `CS2MCP.pdb` 一起换。备份放在 Mods 目录**外面**，免得游戏把两份都加载。在 PowerShell 里依次执行：

把第三行的 `<REPO_ROOT>` 换成仓库的实际路径。

```powershell
$mod = "$env:USERPROFILE\AppData\LocalLow\Colossal Order\Cities Skylines II\Mods\CS2MCP"
$bak = "$env:USERPROFILE\Documents\CS2MCP-backup\searoc.5"
$new = "<REPO_ROOT>\.local\upstreams\cs2mcp-actions\CS2MCP.Bridge\bin\Release"
New-Item -ItemType Directory -Force $bak | Out-Null
if (-not (Test-Path "$bak\CS2MCP.dll")) { Copy-Item "$mod\CS2MCP.dll","$mod\CS2MCP.pdb" $bak }
Get-FileHash "$bak\CS2MCP.dll","$new\CS2MCP.dll"
```

已经有备份时这段不会再覆盖它。下表是原机升级记录（不分大小写），仅适合核对原机同一批文件。

| 文件 | SHA-256 |
|---|---|
| 历史备份（searoc.5） | `ad261419563f18d2546b94bc92c72e22603fd5f59e35d6ec54ab6251fe22743a` |
| 新 DLL（searoc.8） | `286f9879b0a0569bbd29b29118fd848164448e4d87be562e616ca92ff264e00d` |

同批文件对不上就停下。新机从源码重建时，编译路径可能改变二进制哈希，按[迁移指南](construction-portability.md)核对锁定源码树、构建版本和本次产物。经批准并确认游戏已退出后，核对安装前后 DLL 和 PDB 与本次产物一致。

```powershell
New-Item -ItemType Directory -Force $mod | Out-Null
Copy-Item "$new\CS2MCP.dll","$new\CS2MCP.pdb" -Destination $mod -Force
Get-FileHash "$new\CS2MCP.dll","$mod\CS2MCP.dll","$new\CS2MCP.pdb","$mod\CS2MCP.pdb"
```

### 10.3 开游戏后确认版本

由市长重开游戏，载入获准的存档。由授权角色只读取 `cs2_ping`：`version` 应为 `0.9.0-searoc.8`，`capabilities` 应有 23 项，里面有 `companies`、`roadUpgradeEdit`、`junctionPreview`。版本不对就是没换上。

### 10.4 MCP 服务要不要一起换

**不用换，也不用重装。** 依据是 `mcp-server/src/index.ts`：

- Claude Code、Codex、OpenCode 注册的是 `vendor/cities-skylines-2-mcp/mcp-server/dist/index.js`（83 个工具）。工具清单写在服务里，不从游戏读；每次调用单独发一次请求，游戏重启后照常可用。万一报连不上，在客户端里重连 `cs2` 或重开会话。
- 新桥的新功能这套服务看不见。脚本经守卫直接读写，不需要它。
- 一处行为变化：`cs2_upgrade_road` 在新桥上只增加写明的升级件，不再整段覆盖原有的升级。
- 带 113 个工具的新服务在 `.local/upstreams/cs2mcp-actions/mcp-server`，本次不注册，新工具也没有写进任何角色的名单。

### 10.5 核对当前实际能力

使用已核的存档和桥版本。迁移核对限于当次部署实际涉及的接口，只有市长另行批准的部署试验才在对应测试档进行。游戏版本或桥版本变化后，沿用面板记录前先核当前来源是否仍适用。

.8 可用工具与读数见[源码能力真值表](capability-truth-matrix.md)。正常工程按[点名施工](construction-portability.md#4-点名施工)用当前原生预演和完工读回，不为进场运行旧候选的模拟或整套功能试验。

### 10.6 每类能力的最小实机验收

历史部署试验索引。旧试验用例见 Git 的 `ab740e5:docs/mcp-setup.md` 第 10.6 节。

### 10.7 换回去

关游戏，在 PowerShell 里执行：

```powershell
$mod = "$env:USERPROFILE\AppData\LocalLow\Colossal Order\Cities Skylines II\Mods\CS2MCP"
$bak = "$env:USERPROFILE\Documents\CS2MCP-backup\searoc.5"
Copy-Item "$bak\CS2MCP.dll","$bak\CS2MCP.pdb" $mod -Force
Get-FileHash "$mod\CS2MCP.dll"
```

哈希应回到 `ad261419…`。经市长批准回退后由本人重开、选择获准的回退档。由授权角色读实际版本并核对载入身份。

## 11. searoc.9 三网局部证据候选

历史候选。当前 .8 工程按[点名治堵](local-traffic-fix.md)现有证据范围办理。原记录见 Git 的 `ab740e5:docs/mcp-setup.md` 本节。

## 12. searoc.10 单段换型影响明细候选

历史候选。当前 .8 原生回执按实际字段记录。原记录见 Git 的 `ab740e5:docs/mcp-setup.md` 本节。
