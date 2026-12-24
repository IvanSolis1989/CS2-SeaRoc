# 上游同步 SOP（CS2MCP 与 CS2 游戏版本双轨联动）

> 适用范围涵盖锁定组件、源码移植上游及《都市：天际线 2》游戏大版本或内容包更新。
> `docs/upstream-lock.json` 的 `game` 保留原对齐基线，`observed_installation` 保存本机 `26983845` 的安装核验。运行期接口须按下列流程对齐。 [本机版本证据](research/cs2-build-26983845.md)
> `vendor/`、`docs/papers/*.pdf`、`docs/standards/*.pdf` 不纳入本仓库提交，克隆仓库后需按本 SOP 恢复上游源码但不把大文件/构建产物带回提交区。

## 0. 触发条件（出现任一即启动）

1. `vendor/cities-skylines-2-mcp` 的 `git rev-parse HEAD` 与 `docs/upstream-lock.json.components.cs2_mcp.commit` 不一致，或上游 `mcp-server/src/index.ts`、`CS2MCP.Bridge/HttpBridgeServer.cs`、`RequestHandlers*.cs` 出现变更。
2. 注册工具总数不再是 **83**，或只读/写工具数不再是 **45 / 38**；`cs2_*` 工具增删、参数变化、返回字段变化，或 `IsMutatingPath`/桥接端点变化。
3. `cities2-kb`（机制百科/游戏百科）提交变化，或游戏内新版本/新 DLC 改变机制、建筑/道路/政策/服务字段。
4. 游戏大版本更新、Steam build ID 变化，或 `Cities2_Data/Content/*/Locale.cok` 的 SHA-256 与锁定基线不一致。`Locale.cok` 变化会直接影响游戏百科与术语，必须重新核对。
5. 发现运行期字段漂移、`UNOBSERVABLE_MANUAL_CHECK` 分类过期、或 `redteam-auditor` 要求复查。
6. 上游默认分支、发布版本或许可证发生变化，或新增源码移植。先记录观察，按实际涉及的契约确定后续核查范围。

### 0.1 上游登记与变更日志

1. [上游锁](upstream-lock.json) 的 `components` 保存各组件的仓库地址、角色、采用的完整提交、适用版本和固定提交的许可证证据。`source_ports` 保存按功能选定的源码捐赠者、对应固定源码、隔离宿主基线及实机状态。复用源码或素材时按固定版本核对适用的许可证、版权声明、归属和 NOTICE。
2. 查询各仓库默认分支及 HEAD 时，使用 `git ls-remote --symref <repository> HEAD`，把日期、分支和完整 SHA 写入 `upstream_observation`。与锁定 SHA 相同便记录无新增提交。SHA 不同时，先核对官方 release、旧 SHA 到新 SHA 的 compare 或逐提交证据。分支改名、分叉、证据无法访问或差异未确认时，记录具体缺口并保留锁定基线。
3. [CHANGELOG.md](../CHANGELOG.md) 按日期和组件记录以下状态。跨上游的移植记录捐赠提交和宿主提交两个 SHA。每条可独立采纳或验证的特性、修复、兼容性变化或移除单列，附范围、影响和直接证据。例行同 SHA 对表可作为一条观察。

| 状态 | 至少记录 |
| --- | --- |
| 观察 | 仓库或组件键、默认分支、锁定与观察 SHA、上游变化及 release、compare 或提交证据。 |
| 采纳 | 选用的 upstream SHA 或范围、实际采纳的行为、集成改动位置与验证证据。锁定组件正式同步后同时更新 `components` 中的基线。 |
| 待实机 | 已具备的离线证据、尚待复验的运行期行为和目标构建。实机完成后追加游戏 build、候选版本标识、验收结果与证据。保持原观察和采纳记录可追溯。 |

## 1. 恢复/更新本地上游源码（不提交 vendor）

在仓库根目录按 `docs/upstream-lock.json` 恢复或核对本地忽略目录。下列命令仅记录操作，不在运行时自动执行；执行前先确认远端来源与许可证。不要把 `vendor/`、编译产物加入暂存区。

```powershell
# 以 CS2MCP 为例：已有本地源码时核对，缺失时按锁定提交重新 clone
git -C vendor/cities-skylines-2-mcp rev-parse HEAD
# git clone https://github.com/LancerComet/cities-skylines-2-mcp.git vendor/cities-skylines-2-mcp
# git -C vendor/cities-skylines-2-mcp checkout d035511273b912bf505aece3f31355f8d370f22d
```

- 同时核对 `cities2-kb`、`cs2-carto-citymap`、`cs2-agent-helpers` 的锁定提交（见 `docs/upstream-lock.json.components`）。
- 源码移植从 `source_ports` 的宿主提交准备隔离候选，按记录的捐赠提交核对改动和归属。重建 CS2MCP 地形候选时将 `patches/cs2mcp/cs2-terraform.patch` 应用于该隔离宿主，读回 `LICENSE.nachocheesedog` 并核对锁定摘要。城市读数候选在该树上再应用 `patches/cs2mcp/cs2-city-facts.patch`，它是本项目自写的读取代码，没有捐赠者；游戏更新后须重新核对各分区算法并重新对表。规划与施工候选再叠加 `patches/cs2mcp/cs2-planning.patch`，核对 `cs2_planning.candidate_source_tree`；游戏更新后须重新核对预演状态机、放置标志和外部连接组件。体检脚本新增 critical 代码时，同时在 `scripts/gap_fill.py` 的 `FILLABLE` 或 `NOT_FILLABLE` 登记。地形移植继续受单 Mod、工单锁及重大地形操作审批约束。
- 保留本地 `vendor/` 的构建步骤见 `docs/mcp-setup.md`；构建后只部署/使用，不提交 `node_modules`、`dist`、`bin`、`obj`、`*.dll`、`*.pdb`。
- 记录游戏版本基线：Steam AppID `949230` 的 `appmanifest_949230.acf`（`buildid`）、`Cities2_Data/app.info`、`Cities2.exe` SHA-256、以及全部 `Cities2_Data/Content/*/Locale.cok` 的字节数与 SHA-256。

## 2. 源码 diff 核查（第一道门）

1. 先记录当前本地提交与工作区是否干净：`git -C vendor/cities-skylines-2-mcp rev-parse HEAD`、`git -C vendor/cities-skylines-2-mcp status --short`；不要把脏工作区的私有改动误当上游版本。
2. 对比 `mcp-server/src/index.ts` 中 `registerTool`/`registerJsonTool` 注册工具名、参数 schema、返回字段说明与 `isMutatingPath` 变更。
3. 对比 C# 桥接：`HttpBridgeServer.IsMutatingPath`、`RequestHandlers.cs` 路由表、`RequestHandlers.*.cs` 返回字段（状态/城市/交通/道路图/服务/生产/资源/轨交等）及 `TryGetCity`/组件读取。
4. 对工作区快照逐模块做 diff，确认新增工具/字段、移除字段、命名/嵌套变化、权限/读写分类变化；更新 `docs/capability-truth-matrix.md` 中的契约事实，禁止凭旧记忆猜测。
5. 核查并采纳差异后，按实际变化修订 `docs/upstream-lock.json`，包括提交哈希、工具数、工具名 SHA-256、源码文件 SHA-256、游戏 build ID 或 `Locale.cok` 基线及采集日期。同时记录变更日志和验证证据。只读观察记录使用 §0.1。

## 3. 同步代码与真值表（第二道门）

1. 先更新 `scripts/source_contract.py`：`READ_ONLY_TOOLS`、`WRITE_TOOLS`、`METRICS` 分类（`source_direct` / `derived` / `blind`）、字段说明、矩阵汇总、盲区面板提示；保持“源码不可见字段不得把 0 当正常”的契约。
2. 同步修订 `docs/capability-truth-matrix.md` 的工具表、指标矩阵、字段/嵌套与盲区统计；保持 `source_contract.py` 与文档/测试一致。
3. 更新受影响的 `scripts/*.py` 及 `scripts/tests/`（数据校验、归一化、审计规则、地图/驾驶舱、冷却/健康门禁与回归夹具）；不要只改真值表而放任脚本读取旧字段。
4. 如果新增/修改游戏机制或分册阈值：同步修改受影响的 `docs/manual/01–15`（建议 200–500 行软区间，保留关键阈值与溯源标签，不得截断或灌水）与 `docs/agents/*.md` 静态前缀/绑定分册。
5. 如权限/桥接端点/工具白名单变化：同步检查 `scripts/bridge_guard.py`、`scripts/sync_agents.py`、`.claude/settings.json`、`opencode.jsonc`、各角色 `tools` 清单与 SOP Skill；重新运行同步生成，不手改三端副本。
6. 更新 `docs/upstream-sync-sop.md`（仅在流程本身变化时）与 `logs/lessons-learned.md`（若有新教训，单行格式）。

## 4. 强制验证（第三道门）

```powershell
python scripts/sync_agents.py
python scripts/sync_agents.py --check
python -m unittest discover -s scripts/tests -p "test_*.py"
```

- `sync_agents.py` 必须 `ok: true`，`--check` 必须 `ok: true`（20 席、权限域、HTTP 守卫、Registry、四端 Skills 一致）。
- 全量 `unittest` 必须 0 FAIL / 0 ERROR；新增或变更契约必须有永久回归，不得删除或放宽旧反例来消红。
- 核对 `docs/manual/INDEX.md` 的当前与历史批准状态。上游、标准或分册的新修订先作为 `DRAFT`，独立复审、回归与人类批准后才能标记为 `AUDITED`。本机安装版本变化的发现见 [复盘](opencode-session-review.md)。

## 5. 红队复审（第四道门，强制）

1. 完成源码/真值/脚本/手册/权限差异后，必须唤醒独立只读 `redteam-auditor` 做五维复审：① 溯源防幻觉；② 引擎/MCP 能力边界；③ 跨分册冲突压力测试；④ Doc-Code Parity；⑤ 轻量模型可执行性。
2. 复审报告写入 `logs/manual-audit-report.md`；P0 未清零前 `docs/manual/INDEX.md` 不得改为 `AUDITED`。P1 按报告要求闭环并复测。
3. 只有独立复审结论无 P0 阻断、且 `sync_agents.py --check` 与全量 `unittest` 通过后，才可更新 `INDEX.md` 审核状态并提交最终上游同步变更。
4. 若变更涉及新增/修改 `Locale.cok`、游戏大版本或 `CS2MCP` 工具协议，复审前在 `docs/upstream-lock.json` 记录新的游戏/上游基线，禁止用旧锁文件冒充新基线。

## 6. 完成判定清单

- [ ] `docs/upstream-lock.json` 已记录新的本地 CS2MCP commit、83/45/38 工具口径与游戏/Locale 基线（若工具数变化，已同步修订矩阵与所有受影响断言）。
- [ ] `CHANGELOG.md` 已记录上游变化、采纳内容和实机状态，并与上游锁的证据对应。
- [ ] `source_contract.py` 与 `capability-truth-matrix.md` 一致，字段/盲区分类有源码证据。
- [ ] 受影响的 `scripts/*`、`docs/manual/01–15`、`docs/agents/*`、权限/桥接配置与 Skill 已同步。
- [ ] `python scripts/sync_agents.py` 与 `python scripts/sync_agents.py --check` 通过。
- [ ] `python -m unittest discover -s scripts/tests -p "test_*.py"` 全部通过。
- [ ] `redteam-auditor` 五维复审报告已落盘，P0 清零，`INDEX.md` 状态由复审流程决定。
- [ ] 未把 `vendor/`、构建二进制、PDF 或运行期 `logs/` 产物误提交到 Git。
