# CS2MCP 三端接入备忘

> 新电脑先看[施工工具迁移指南](construction-portability.md)。本仓施工基线为 `0.9.0-searoc.8`，配套原版 83 工具服务。下文保留各版部署历史，§1 的上游原版桥、§11 以后的候选桥都不属于本次施工安装。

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

本候选在 LancerComet 的锁定版本上增加 `cs2_terraform`。§8、§9 的候选依次叠加在它之上，实机验收时只替换一次 DLL，用 §9 的产物即可。在一个单独检出上重放 [源码补丁](../patches/cs2mcp/cs2-terraform.patch)，保留原 vendor、生产工具注册和已安装的桥接。补丁与许可出处见 [上游锁](upstream-lock.json)，候选的实机状态见 [变更日志](../CHANGELOG.md)。

### 重建与证据

将已恢复的 LancerComet 基线独立克隆到 `.local/upstreams/cs2mcp-terraform`，再将 `$cs2TerrainCheckout` 指向这个候选。在 SeaRoc 根目录执行以下命令，先核对准确基线与干净状态再应用补丁。

```powershell
$cs2TerrainBase = 'd035511273b912bf505aece3f31355f8d370f22d'
$cs2TerrainPatch = (Resolve-Path 'patches/cs2mcp/cs2-terraform.patch').Path
if ((git -C $cs2TerrainCheckout rev-parse HEAD) -ne $cs2TerrainBase) { throw 'Wrong base' }
if (git -C $cs2TerrainCheckout status --porcelain) { throw 'Checkout must be clean' }
git -C $cs2TerrainCheckout apply --index --check --unidiff-zero $cs2TerrainPatch
if ($LASTEXITCODE -ne 0) { throw 'Patch preflight failed' }
git -C $cs2TerrainCheckout apply --index --unidiff-zero $cs2TerrainPatch
if ($LASTEXITCODE -ne 0) { throw 'Patch application failed' }
dotnet build (Join-Path $cs2TerrainCheckout 'CS2MCP.Bridge/CS2MCP.Bridge.csproj') -p:SkipDeploy=true
if ($LASTEXITCODE -ne 0) { throw 'Bridge build failed' }
npm --prefix (Join-Path $cs2TerrainCheckout 'mcp-server') ci
if ($LASTEXITCODE -ne 0) { throw 'MCP dependency restore failed' }
npm --prefix (Join-Path $cs2TerrainCheckout 'mcp-server') test
```

### 使用和实机放行

- 候选桥默认禁用地形端点。经批准在目标存档副本验收时，游戏进程才设置 `CS2MCP_TERRAFORM_ENABLED=1` 并启用现有 `CS2MCP_TOKEN` 鉴权。候选 DLL 只替换同一个桥，另存现用 DLL 以便恢复。源补丁重放和编译均使用 `SkipDeploy`，已安装桥在这两步中照常保留。
- 新工具当前用于 `level` 局部平整，每次提交 1–8 个有明确目标高程的刷点。默认 `dry_run=true`，回执包含刷心高程及原生笔刷范围。实际写入前按同档同 revision 逐刷确认完整范围落在批准边界内，并核实目标高程、基准档和停工条件。流向和改动结果须实机复测。
- 只有 `builder-ops` 持当前正式工单锁时走 `bridge_guard.py` 的专用候选路由，锁与真机身份、模式及批准记录逐项核对。用候选 MCP 时，在本工单的独立进程中以 `CS2_TERRAFORM_GUARD` 指向项目守卫脚本，并继承 `CS2_WORK_ORDER_TOKEN`。常驻客户端保持既有工具集。守卫也接受持锁者经 stdin 传入 `lock_token` 与请求 `body` 的专用调用，令牌值保留在工单进程范围内。
- 首验使用 `26983845` 的有备份副本，选远离道路、建筑和水岸的小块区域。先预检，再按已批准工单单次应用，用 `cs2_terrain` 及原版高度图层核对改动位置和周边。请求超时、中断或回执与目标不符时保留「可能有改动」结果，停工并读回，避免重复刷地。恢复走基准档，确认恢复结果，并在任何真实地形变化后按新 revision 复采。

## 8. 城市读数隔离候选

在 §7 的候选之上增加只读端点 `/city/facts`、MCP 工具 `cs2_city_facts`，以及 `/city/road-graph` 的可选参数 `curves=true`。读数来自游戏信息面板使用的系统和组件，算法按本机 build `26983845` 的程序集核对，尚未在游戏里对表。现有端点的默认返回不变。

### 重建

`$cs2FactsCheckout` 指向基线的独立克隆。先按 §7 的步骤应用地形补丁，再叠加 [读数补丁](../patches/cs2mcp/cs2-city-facts.patch)：

```powershell
$cs2FactsPatch = (Resolve-Path 'patches/cs2mcp/cs2-city-facts.patch').Path
git -C $cs2FactsCheckout apply --index --check $cs2FactsPatch
if ($LASTEXITCODE -ne 0) { throw 'Patch preflight failed' }
git -C $cs2FactsCheckout apply --index $cs2FactsPatch
if ($LASTEXITCODE -ne 0) { throw 'Patch application failed' }
git -C $cs2FactsCheckout write-tree   # 与 upstream-lock.json 的 candidate_source_tree 一致
dotnet build (Join-Path $cs2FactsCheckout 'CS2MCP.Bridge/CS2MCP.Bridge.csproj') -c Release -p:SkipDeploy=true
npm --prefix (Join-Path $cs2FactsCheckout 'mcp-server') ci
npm --prefix (Join-Path $cs2FactsCheckout 'mcp-server') test
```

### 实机验收

1. 退出游戏。备份 `Mods\CS2MCP\CS2MCP.dll`，再换成候选 `bin/Release/CS2MCP.dll`。三端的 MCP 注册不用改，采集脚本直接经守卫读取新端点。
2. 载入存档副本，放开时间约 40 秒后暂停。
3. 采集：`python scripts/capture_snapshot.py --save-id <save_id> --run-id <run_id> --revision <revision>`，回执应为 `CAPTURED_FULL` 且 `city_facts:true`。
4. 对表，保持暂停。回执 `panel_readings:true` 时先自动对账：`python scripts/city_facts.py reconcile --input logs/snapshot/raw_latest.json --out logs/snapshot/facts-check.md --evidence-out logs/snapshot/facts-check.json`，再看清单里不符和取不到的行。没有这项读数时用 `python scripts/city_facts.py table --input logs/snapshot/raw_latest.json --out logs/snapshot/facts-table.md` 逐项填写面板读数。选一座已有居民、电厂、学校和商业的城市，空白地图上多数读数为 0，比不出对错。
5. 整区一致的分区用 `python scripts/city_facts.py confirm-batch --input logs/snapshot/raw_latest.json --check logs/snapshot/facts-check.json --checked-by <核对人>` 一次登记。其余看完后用 `python scripts/city_facts.py confirm --input logs/snapshot/raw_latest.json --section <分区> --checked-by <核对人> --evidence <清单或截图位置>` 登记。不一致的把面板数字和读数一并记下，用于修正口径；看过后仍要登记，每个不符行加 `--explain "<行名>=<理由>"`。
6. 登记时序并体检：`python scripts/record_metrics.py --input logs/snapshot/raw_latest.json`，再运行 `run_audit.py --profile full`。
7. 恢复现用版本：退出游戏，换回备份的 DLL。登记按桥版本失效，盲区自动回到人工核对。

## 9. 规划与施工隔离候选

在 §8 的候选之上依次叠加 [规划补丁](../patches/cs2mcp/cs2-planning.patch)、[读档回滚补丁](../patches/cs2mcp/cs2-save-rollback.patch) 和 [路网、公交与面板补丁](../patches/cs2mcp/cs2-network-transit-panels.patch)，桥版本 `0.9.0-searoc.5`，能力见 [真值表 §2.5](capability-truth-matrix.md#25-候选桥的规划与施工能力待实机)。重建方法同 §8，每叠一层执行一次 `git apply --index`，`write-tree` 应依次等于上游锁 `cs2_planning`、`cs2_save_rollback`、`cs2_network_transit_panels` 的 `candidate_source_tree`。本机已重建在 `.local/upstreams/cs2mcp-network`，产物为 `CS2MCP.Bridge/bin/Release/CS2MCP.dll`。

实机验收后又叠加一层 [验收修复补丁](../patches/cs2mcp/cs2-acceptance-hardening.patch)，桥版本 `0.9.0-searoc.6`，`write-tree` 应等于上游锁 `cs2_acceptance_hardening` 的 `candidate_source_tree`，本机在 `.local/upstreams/cs2mcp-hardening`。它不改 searoc.5 的参数和旧字段，只增加字段；换装前先做下面的「searoc.6 补充验收」。

叠加读档回滚补丁后，编译默认不再复制进游戏目录，只有明确加 `-p:DeployToGame=true` 才复制；之前各层仍会默认复制，必须带 `-p:SkipDeploy=true`。

### 实机验收

先完成 §8 的步骤 1–6，再用同一存档副本依次验证，任一步不符就停，换回备份 DLL：

1. **外部连接与地形**：`capture_snapshot.py` 的回执不应再有缺少外部连接的说明；`find_buildable_zone.py --review-live` 返回 `REVIEWED_8M`。
2. **真预演不改城市**：暂停时采一次快照，对空地接路、压住宅接路、拆一栋带停车位的建筑各预演几次，再采一次。两次快照除时间外应一致，压住宅的预演应为 `needs_approval` 或 `blocked`（`errors` 只有 `WouldDemolishBuildings`）并列出那栋楼。
3. **预制立交**：预演并放一座，核对 `newNetEnds` 与 `netEnds` 换算的坐标，再接一条路。
4. **小总规**：用 `docs/examples/city-plan.sample.json` 的格式写一期小方案，走完 `validate`、`approve`、`compile`、`run`、`verify`。
5. **路口指数**：挑 10 个以上信号路口，记下显示指数和是否真堵，用来校准 50 和 25 两条线。
6. **存基准和回滚**：
   - 用 `rollback_slots.py save` 存一份，核对游戏存档列表里的槽名和时间。五个槽若都是旧档，第一次会要求批准，先把要留的几份在游戏里另存。
   - 暂停中接一条路，再 `restore` 预览，`unsaved_edits` 应不为 0。加 `--execute` 后核对那条路没了、人口和日期回到存档时、游戏保持暂停，记下读档用了多久。
   - 凭批准读回 `pre_restore_hold`，那条路应当回来。
   - 弹出错误提示时再读一次档，关掉提示后游戏应仍然暂停。
7. **成片路网**：
   - 空地上预演并落地 3×3 网格，核对 9 个路口都接通；再试丁字接反向、弯路与直路相交两次、三段接到同一条现有路上、新十字正好落在现有路上。
   - 在坡地重做一次网格，看共用路口有没有合上、路面是否正常。这是这项功能最大的未知。
   - 让其中一段坡度过大，整批应当一段不建，只有那段报错。
   - 记下 10、30、60、120 段时预演和落地各用多久，用来校准每批 60 段的上限。
8. **公交预演**：放站、建线前各预演一次，记下线路预演用了多久。预演后地图上不应有残线残站。把两站之间的路断开，预演应指出是哪两站。线路预演中途切换一次工具，看有没有残留。
9. **面板读数**：暂停、面板全关时采集一次，再打开电力、供水、垃圾、教育、交通面板，屏幕数字应与 `panel_readings` 相同。面板开着再采一次，数字不应翻倍，界面不闪。

### searoc.6 补充验收

换装前由市长退出游戏并备份现用 DLL；换装后用可丢弃的存档副本验证，施工中的城市先不动：

1. **缺资产存档**（期间不要另存，也不要存基准槽）：`cs2_game_state` 的 `missingAssets.missingPrefabs` 应大于 0；建筑清单、通知和 `cs2_city_facts` 全部分区都应成功；核对 `housing.unknownPrefab`、`landUse.unknownPrefabBuildings`。正常存档应为 0。
2. **拆除清单**：拆一栋派出所的预演，`demolition.target` 恰好 1 项；画一条与高速平面相接的路，高速应在 `rebuiltRoads`、不在 `collateral`；压住宅接路，住宅应在 `collateral`。三种各实建一次，核对结果与清单一致。
3. **换掉旧路**：在已直接相连的两个路口间换一种路，预演应见 `existingBetweenEnds`，实建回执 `replaced` 列出旧段；全新路段的 `replaced` 应为空。
4. **忽略错误**：开着游戏的忽略错误做一次违规摆放，`errorsIgnored` 应为 `true`；关掉后应为 `false`，违规仍被拒。
5. **立交和站牌**：`cs2_prefab_info` 能查站牌；放一座立交，核对 `netEnds` 的道路、朝向和高程。
6. **出图**：开着信息视图和面板，用 `cs2_screenshot` 的 `clean=true` 截图，图里应没有界面，截完原样恢复。

存档占用：每份约 285 MB，五个基准槽加一份保留档约 1.7 GB。`logs/rollback/abandoned/` 保留被放弃的登记表和时序，不自动清理。读回某个槽后，快速存档会写进那个槽，手动存档请另起名。

报「当前桥没有真预演，什么都没建」说明游戏里仍是旧 DLL，不要改用原路由重试。预演中断后看 `cs2_tool_status` 的 `residue.errorMarkers`，工具空闲时不为 0 就停止施工：残留标记会让下一次建造拆掉那栋楼。

## 10. 换装 searoc.8

`0.9.0-searoc.8` 已用于实机点名建设和划区。以下是从旧版升级的操作记录，首次安装没有旧文件时跳过备份步骤。新机器须单独确认游戏版本、实际载入的桥和存档。构建与补丁见上游锁的 `cs2_junction_controls`、`cs2_city_actions`。

换之前先确认主仓库里的脚本已经带上本批改动（守卫清单、采集、体检）。脚本是旧的，新接口会被守卫拦下。

### 10.1 停工和存档

1. 让总控停下施工：当前工单做完，或停在已经回读核对过的步骤。
2. 仓库里没有 `logs/work-order.lock`；`logs/rollback/ledger.json` 的 `pending` 是空的。
3. 在游戏里另存两次，起两个新名字并记下。“恢复用”那份只在换回去时读，验收时别动它；“验收用”那份给新桥做验收。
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

开游戏，载入 10.1 的**验收用**那份，保持暂停。让总控调 `cs2_ping`：`version` 应为 `0.9.0-searoc.8`，`capabilities` 应有 23 项，里面有 `companies`、`roadUpgradeEdit`、`junctionPreview`。版本不对就是没换上。

### 10.4 MCP 服务要不要一起换

**不用换，也不用重装。** 依据是 `mcp-server/src/index.ts`：

- Claude Code、Codex、OpenCode 注册的是 `vendor/cities-skylines-2-mcp/mcp-server/dist/index.js`（83 个工具）。工具清单写在服务里，不从游戏读；每次调用单独发一次请求，游戏重启后照常可用。万一报连不上，在客户端里重连 `cs2` 或重开会话。
- 新桥的新功能这套服务看不见。脚本经守卫直接读写，不需要它。
- 一处行为变化：`cs2_upgrade_road` 在新桥上只增加写明的升级件，不再整段覆盖原有的升级。
- 带 113 个工具的新服务在 `.local/upstreams/cs2mcp-actions/mcp-server`，本次不注册，新工具也没有写进任何角色的名单。

### 10.5 只读对表

暂停时采一次快照并跑全套体检。应看到：

- 回执有 `bridge_readings`，含 `companies`、`road_condition`、`service_vehicles`、`taxes_detail` 四项，`failed_blocks` 里没有以 `bridge_readings` 开头的项。
- 桥版本变了，以前按「游戏版本 + 桥版本」做的面板对表全部作废，体检会重新要求对表。按 §8 重对。
- 打开公司、道路养护、服务建筑和税收面板，抽几项和快照数字对一下。缺原料的混凝土厂、矿物厂要分清是没库存还是运费高。
- `/city/fees` 的 `sliderRange` 现在是滑块上下限，可能为 `null`。

任一步不符就按 10.7 换回去。

### 10.6 每类能力的最小实机验收

只在“验收用”那份存档上做。暂停中先预演，预演不改城市才实做。新接口没有客户端工具，由 `builder-ops` 持工单锁经 `scripts/bridge_guard.py` 发请求。下面每一项都是**未实机验证**。

| 能力 | 最小做法 | 通过标准 |
|---|---|---|
| searoc.6 全部 | §9「searoc.6 补充验收」六步 | 按那一节 |
| 路口禁转和斑马线 | 一个路口先预演再设置 | 预演不改城市；`/city/road-graph` 读回 `control`、`approaches` 与所设一致 |
| 开采区、填埋区预演 | 放置或重画都走 `/build/preview/specialized-area`；正式路径带 `dryRun=true` 会被守卫当成划区 | 城市不变，回执有 `verdict` |
| 建筑扩建件 | 一栋建筑先读清单，预演、装一个、再拆掉 | 装拆后清单对得上 |
| 停用、停车费、历史锁定、服务分区 | 各先 `dryRun`，改一项再改回 | 面板同步变化 |
| 重建 | 对完好建筑、清理中的废墟各试一次；再找一个清理完的废墟预演，要用服务建筑或地标的 | 前两次应拒绝，后一次能预演。分区自己长出来的住宅、商铺，清理完也会拒绝；没有合适的废墟就记为没验 |
| 收费和分项税率 | 越界值和正常值各 `dryRun` 一次，正常值改一项再改回 | 越界被拒；面板一致 |
| 发展树 | 只做 `dryRun`，不购买（买了不能退） | 回执的点数和节点与面板一致 |
| 渡轮和船线 | 预演后建一条客运线 | 线路列表能读回，类型为 `ferry` 或 `ship` |
| 工作路线（捕捞等） | 预演、建一条、删掉 | 删后列表里没有 |
| 道路升级 | 在一段空路上加 `busLane`、`bikeLane`，再移除 | 原有升级保留；预演或回执带 `effective=false` 时记下路型和画面上有没有效果（这种路型可能没有对应部件；总规施工遇到会停在 `UPGRADE_NOT_EFFECTIVE`，不记为建成）；`/city/road-upgrades` 的车道和画面一致 |
| 建筑接口接路 | 接一段路到发电厂接口（先预演） | 接上且通电 |
| 公司、磨损、车辆出勤、车流来去、水样、电信 | 各读一次 | 与面板大体一致 |

### 10.7 换回去

关游戏，在 PowerShell 里执行：

```powershell
$mod = "$env:USERPROFILE\AppData\LocalLow\Colossal Order\Cities Skylines II\Mods\CS2MCP"
$bak = "$env:USERPROFILE\Documents\CS2MCP-backup\searoc.5"
Copy-Item "$bak\CS2MCP.dll","$bak\CS2MCP.pdb" $mod -Force
Get-FileHash "$mod\CS2MCP.dll"
```

哈希应回到 `ad261419…`。开游戏，`cs2_ping` 显示 `0.9.0-searoc.5`，读 10.1 的“恢复用”那份，不要读“验收用”那份。

## 11. searoc.9 三网局部证据候选

对照 [上游锁](upstream-lock.json) 的 `cs2_road_utility_evidence`。将补丁叠加在严格匹配的 `.8` 源码树，核对新树、Release DLL 和 PDB 哈希。构建带 `SkipDeploy=true` 与 `DeployToGame=false`，保留实际换装审批和原候选回滚依据。此版未新增 MCP 工具，已配置的 MCP 服务继续使用。

换装前另存当前暂停帧，等存档报告同名同帧、工单锁空，再由市长正常退出游戏。确认游戏进程退出后才更换 DLL/PDB，保留换装前原文件和哈希。换好通知市长自行启动和选择验收存档。三网取证由采数员核对 `roadUtilityEvidence` 能力、桥版本、读档实例和实际暂停帧；重开后不得沿用旧加载实例的现场证据。 [局部入口](local-traffic-fix.md)

原生流图、真预演的目标结构和施工后的现场证据均需按各自阶段核对。北进口实例须验证同宽换型、两端按 `invert` 正确对应且三个频道分别有来源。三网保留、求解时效和实机行为仍待验证。

## 12. searoc.10 单段换型影响明细候选

在上游锁 `cs2_road_preview_impact` 指定的 `.9` 源码树上叠加候选补丁。隔离重放后核对源码树，按 §11 的构建和备份流程校验 Release DLL/PDB。安装窗口另行确认。此候选未实机验证。

采数员沿用 `.9` 的三网只读入口。施工员通过 `local_traffic_run.py --preview-only` 使用现有真预演路由读取影响对象。清单出现范围外实体、未知对象或缺项时保留拒绝回执。三网连续性、设施保护和四项停手线仍按 [局部准入](local-traffic-fix.md) 核验。
