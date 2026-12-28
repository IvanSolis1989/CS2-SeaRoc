# docs/agents 调用契约（Claude Code / OpenCode V2 / Codex 通用）
- 单一真源：`docs/agents/<name>.md`（YAML frontmatter + 静态 Prompt，无动态变量）。`python scripts/sync_agents.py` 生成 `.claude/agents/`、`.opencode/agents/`（含 `cs2-director` 主控入口）、`.codex/agents/`、`.codex/hooks.json`、`docs/agents/REGISTRY.json`、`.claude/settings.json`、`opencode.jsonc` 与项目 SOP Skill 副本；`python scripts/sync_agents.py --check` 只读全量计算并比对 20 个 Agent 正文、硬锁配置、Registry 与 Skill 同步，校验权限域、HTTP 桥守卫标记/`scripts/bridge_guard.py` 协作边界（cooperative execution boundary）、run_id/synthetic/revision 锁字段、builder 文档锁命令完整性、OpenCode deny 覆盖与 Claude hook fail-closed 字段，不写任何文件。
- 20 席固定编制：15 个规划局编自己专业的方案分块（无 CS2 工具；只能写 `logs/plans/<proposal_id>.parts/<局名>.json|.md`，Bash 只能跑 `plan_parts.py brief|check`）；plan-reviewer 审合并后的方案（无 CS2 工具；只能写自己的审核报告，Bash 只能跑几条离线校验）；snapshot-analyst 只读 CS2（源码确认的全部 45 个只读工具，零写权）+ Python/Bash（仅本地脚本，桥接 HTTP 只可经 `scripts/bridge_guard.py` 只读 GET 白名单）；builder-ops 全院唯一 CS2 写权限（game writer，Single-Writer 原子工单 + `scripts/work_order_lock.py` 锁含正整数 revision，写 POST 也须持有效锁并经 `bridge_guard.py`）；carto-visual-inspector 仅相机/截屏与相机视角只读 + Python/Bash 出图（桥接 HTTP 只可经 `bridge_guard.py` 只读 GET 白名单）；redteam-auditor 零 CS2 权限，只读核查 + 仅可写 `logs/manual-audit-report.md`（report-only writer 路径级例外，无 Bash，非桥接授权角色）。
- 权限继承与硬锁：OpenCode V2 使用有序 `permissions` 规则（最后匹配生效）；项目顶层对 `cs2_*` 与 shell/webfetch 访问桥接置 deny，覆盖 `127.0.0.1`、`127.1`、`[::1]`、`localhost`、`8642`、`str(8642)`、`8000+642`、`8000 + 642` 与 `CS2_BRIDGE_URL` 等常见形式，并给主/通用 Agent 追加同规则以覆盖全局 legacy `allow *`；仅 builder 子 Agent 追加最窄 `cs2_*` allow 例外，snapshot/carto 只追加各自只读 CS2 工具白名单，redteam 只追加 `edit` 到 `logs/manual-audit-report.md`。Claude Code 的全局 `deny` 无法被 allow 例外穿透，故 `.claude/settings.json` 不使用全局 `mcp__cs2__*` deny，改用带 `agent_type` 的 PreToolUse 守卫脚本（`sync_agents.py --claude-permission-hook`，exec 形态 `command`+`args`，`onFailure: "block"` fail-closed；已按官方文档与 Claude Code 2.1.351 静态核对，未做实机会话触发验证）+ 各子 Agent `tools` 白名单实现按角色放行/拒绝，并限制 redteam 仅写报告路径。正则/模式扫描只是纵深防御，不声称能覆盖混淆代码或作为最终证明。
- 工单写锁：`scripts/work_order_lock.py` 以 `os.O_CREAT|os.O_EXCL` 原子获取 `logs/work-order.lock`，身份字段 `owner/token/save_id/run_id/wo_id/synthetic/revision/pid/timestamp`；owner 只能 `builder-ops`，save_id/run_id/wo_id 非空，synthetic 必须显式布尔 `true`/`false`（CLI 显式传 `--synthetic true|false`），revision 必须为正整数（`>=1`，CLI 显式传 `--revision <revision>`），缺失/非法拒绝获取；只有持锁者凭 token 可释放，支持 `WorkOrderLock` 上下文管理器（异常也释放）；builder-ops 文档强制完整锁命令（`--owner builder-ops --save-id <save_id> --run-id <run_id> --wo-id <wo_id> --synthetic true|false --revision <revision>`）、先取锁、写身份、失败 `finally` 释放，空闲不得遗留锁文件。不做 OS 防火墙。
- 派单锁：判定只在 `scripts/play_session.py`，Claude Code 和 Codex 的 PreToolUse 钩子都调它，锁定记录在 `logs/play-sessions/`，每个会话一个文件（不入库）。OpenCode 用 `subagent`、`skill` 权限规则达到同样效果。会诊核对用 `scripts/agent_runs.py` 读三端本机的派单记录，编号写法：Claude Code 是派单返回的编号，Codex 是派单路径（如 `/root/road_wave1`）或会话编号，OpenCode 是子会话 `ses_…`。
- HTTP 桥守卫：唯一受控 HTTP wrapper 为 `scripts/bridge_guard.py`（CLI 默认仅校验不联网，`--execute` 才发送；Python API：`parse_bridge_url`/`normalize_bridge_url`、`authorize_request` 纯校验、`guarded_request` 可注入 transport、`validate_work_order_lock`）。严格解析 `CS2_BRIDGE_URL`/默认 `http://127.0.0.1:8642`：仅接受 loopback 等价形式（`127.0.0.1`、`127.1`、`localhost`、`[::1]` 等）并规范化到 `127.0.0.1:8642`；拒绝非 loopback、凭据/userinfo、query/fragment、base 路径前缀、非 http/https 与任意其他端口。只读 GET 白名单仅开放给授权只读角色 `snapshot-analyst`/`carto-visual-inspector`；POST 仅 `builder-ops`，必须同时校验 `logs/work-order.lock` 的 `owner/token/save_id/run_id/wo_id/synthetic/revision` 完整、调用方 lock token 匹配，并限制在已知 mutating paths，禁止任意路径/方法，不记录或回显 token。标记 `[CS2-BRIDGE-GUARD]`、`scripts/bridge_guard.py` 与协作式执行边界声明（含 cooperative execution boundary）写入 `AGENTS.md` 和全部生成 Agent 提示；`sync_agents.py --check` 强制校验标记/脚本/协作边界、run_id/synthetic/revision 锁字段、builder 文档锁命令完整性、配置 deny 覆盖与 hook fail-closed 字段。此为务实防线与协作式执行边界，不声称能阻止恶意任意代码，残余 OS 层风险另报。
- 源码真值表：`docs/capability-truth-matrix.md`（36 项源码直读 / 21 项间接推算 / 24 项盲区）；盲区统一 `status: UNOBSERVABLE_MANUAL_CHECK` 并提示人工查看游戏内面板。
- 项目 SOP Skill 单一真源 `docs/skills/<name>/SKILL.md`（`cs2-live-probe` / `cs2-city-checkup` / `cs2-fix-traffic` / `cs2-plan-district`），同步到 `.claude/skills/`、`.opencode/skills/` 与 Codex 0.164.0 原生发现目录 `.agents/skills/`，三处副本与真源逐字节一致。
- 派单格式：角色 ID + 稀疏动态快照摘要（尾插 User Message）+ 可用 `logs/agent-sessions.json` 记录 `session_id/turn_count`（≥12 轮 RETIRE_RECOMMENDED，硬上限 15）；期望 ≤20 行提案卡，builder-ops 验收回执 ≤15 行（`output_limit_lines: 15` 硬校验）；主控不传原始 JSON、不让用户在提示词里手写 `.py` 脚本名。
- 用户用自然语言说意图即可；主控按 `AGENTS.md` 的“自然语言意图 → 工作流映射”与双速通道路由（按实际工程影响确定参与角色和批准范围）。
- Codex/通用端按 `AGENTS.md` 与 `REGISTRY.json` 的角色/权限/分册绑定派生子会话；严禁给非 builder-ops 授予 CS2 写权限，redteam 仅限报告单文件写。

## 专家卡与分册的分工

分册保存本专业的版本证据、完整机制、字段、项目阈值和例外。专家卡提炼本专业最常用的判断原则，说明如何用这些规则判断一张实际提案。发生冲突时回到所绑分册和仲裁层级核对，避免在多个文件中维护同一组数值。

- **接单**：先识别当前目标和观察窗口，再检查模式、同轮证据及与本专业有关的资产或 DLC 条件。缺什么就点名应补的指标、对象 ID 或游戏面板。区分已读源字段、脚本代理、游戏面板与用户目标。
- **诊断**：列出足以改变动作的替代原因，为各原因给出支持证据、反例和可观察的区别。把上游输入、中间过程与下游结果联系起来，避免由一个拥堵率、余额、在车数或覆盖圆直接推导原因。
- **总规、批准与工单三份文件**：方案在 `logs/plans/<proposal_id>.json`，批准由 `city_plan.py approve` 登记在它旁边，工单在同级 `logs/work-orders/`。批准只登记市长已作的决定，方案内容一改即失效。施工时按批准的方案重算步骤并比对，改工单不能代替改方案和重新报批。提案卡引用方案里的要素 ID。
- **选案**：复用有效的既有方案、意见和事实；只为真实改动的范围调整或补充。先考虑现有设施、规则或接续能否调整，再比较扩容或重构。向主控写清受影响范围、邻接席位、预算或服务副作用、需要复核的前置条件和批准事项。执行由已有工单规则路由。
- **验收**：说明同口径前后采样的对象、时点与期望方向，列出可能造成误判的处置或样本变化。没有达到验收条件时描述具体观察、暂停或补证原因，保留现有批准和直接故障处置；无关诊断并行处理。

这套方法写在各角色的静态正文中。实际调用仍用原 `[依据]/[现状]/[提案]/[冲突仲裁]/[风险/审批]` 格式和原有行数、权限。主控看同一份摘要即可复核专家的因果判断、需要补的证据、推荐动作及预计影响。

## 上下文压缩与续接

分册绑定决定该去哪找原文。读取工具放入会话的分册内容可能随会话压缩变成摘要。磁盘分册与静态角色判据仍各按自身来源维护，聊天中的复述只用于定位。即使界面没有通知压缩，新派单也先读取当题小节。

静态前缀保持稳定有利于请求复用。提示缓存负责复用本次请求携带的前缀，分册回读负责让适用规则进入这次判断。两个环节分别核对。

客户端的项目指令与普通文件读取有不同加载方式。文件名被记住时仍须确认本轮确实读到了条款。本仓的 `book:` 是分册绑定，生成的角色提示保存专家方法；全文通过当题读取进入会话。 [OpenCode 压缩](https://opencode.ai/docs/compaction/) · [Claude Code 上下文](https://code.claude.com/docs/en/context-window#what-survives-compaction) · [Codex 项目指令发现](https://learn.chatgpt.com/docs/agent-configuration/agents-md)

- 新派单提供角色 ID、目标、同一存档身份与证据摘要，条件明确时可附小节定位。专家回读本册关联小节，按 `[依据]` 写原文位置和适用条件。原手册有多个适用分支时要确认当前分支；不能从刚才聊天中的一句结论还原其例外。
- 压缩后续接或换会话时，从现有会话账本、快照索引、批准工单及回执恢复身份、已证事实、阻断与下一检查点。涉及变更的规则按需从分册当题小节补证。保存仍有效的批准、事实和意见。
- 通常只重读相关小节和依赖条目，保持稀疏摘要。临近会话退休上限时用同一专家 ID 开新会话交接，角色能力沿用其生成文档，规则事实重新读取。
