# CS2MCP 三端接入备忘

> 文中 `<REPO_ROOT>`、`<CS2_GAME_DIR>`、`%USERPROFILE%` 为本机环境占位符；不要把真实用户名或绝对路径写入公开仓库。

- 部署日期：2026-12-19
- 工程目录：`<REPO_ROOT>`（本仓库根目录）
- 游戏安装目录：`<CS2_GAME_DIR>`（默认 Steam 路径形如 `<SteamLibrary>/steamapps/common/Cities Skylines II`）
- 上游仓库：`https://github.com/LancerComet/cities-skylines-2-mcp`（提交 `d035511273b912bf505aece3f31355f8d370f22d`，Apache-2.0）
- MCP 版本：`cs2-mcp 0.8.0`（运行时共注册 83 个工具）

## 1. 编译产物

| 组件 | 命令 | 产物 / 部署位置 |
|---|---|---|
| 游戏内 Mod（C#） | `dotnet build CS2MCP.Bridge\CS2MCP.Bridge.csproj -p:GamePath="<CS2_GAME_DIR>"` | `%USERPROFILE%\AppData\LocalLow\Colossal Order\Cities Skylines II\Mods\CS2MCP\CS2MCP.dll`（600,064 B）与 `CS2MCP.pdb` |
| MCP Server（TypeScript） | `cd mcp-server; npm install; npm run build` | `<REPO_ROOT>/vendor/cities-skylines-2-mcp/mcp-server/dist/index.js`（97,039 B） |

- 构建环境：.NET SDK 8.0.428、Node.js v24.16.0、npm 11.13.0。
- 未创建 `mcp-server/.env`；全部使用默认值（桥接地址 `http://127.0.0.1:8642`，无共享令牌）。
- 启动冒烟测试（无游戏运行）：`initialize` 成功，`serverInfo = cs2-mcp 0.8.0`，`tools/list` 返回 83 个工具；调用 `cs2_ping` 返回可读错误“Cannot reach the CS2 bridge at http://127.0.0.1:8642”，进程不崩溃。

## 2. 三端注册结果

统一服务名：`cs2`；启动命令：`node "<REPO_ROOT>/vendor/cities-skylines-2-mcp/mcp-server/dist/index.js"`（JSON/TOML 中统一使用正斜杠）。

MCP 注册只说明客户端能挂载服务。项目生成 OpenCode 和 Claude Code 的角色与工具权限配置，并为三端同步 SOP Skills。Codex 在本库只有 Skills 副本，没有生成 19 席原生角色权限配置。实机执行应使用已核实能调用专职角色的客户端，并按项目工单、人工审批和写锁规程验收。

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
