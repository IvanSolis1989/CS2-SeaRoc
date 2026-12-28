---
name: cs2-live-probe
description: 进入或切换存档时只读确认存档身份、经济模式与现装桥的可读范围。
---
# cs2-live-probe — 首次进游戏只读对表

## 何时用

进入新存档、切换存档、初接现装桥或出现字段漂移、桥接失联时用。日常局部工程已有可用身份和数据时直接复用。

## 流程

1. 主控指明本次目标和存档，派 `snapshot-analyst` 只读使用 `cs2_ping`、`cs2_game_state` 及已有适用回执。记录实际桥版本、载入身份和只读覆盖。.8 为当前施工基线，参见 `docs/construction-portability.md`。模式未知时，请市长核对游戏内『选项/难度』，由既有 `detect_game_mode.py --confirm ... --save` 入口登记；锁定模式前不派建设类工单。全解锁未知照实留，只有本方案依赖的资产再查解锁和 DLC。
2. 有必要才用 `capture_snapshot.py` 和 `run_audit.py --profile probe` 核当前身份和返回字段，日常探测优先在运行中读。用当前统计和有效范围解释实际未就绪的数据，保持现有模拟速度及玩家暂停。探测结论供诊断。游戏日志已明确缺失资产且可能丢失内容时，在批准保存前将该事实交主控和市长。
3. 数据按 `save_id`、`run_id`、`synthetic`、`revision` 绑定，存档 ID 使用稳定身份。经济模式画像按 `save_id`+`synthetic` 持久复用；各轮快照、时序和地图按自己的真实身份登记。真机数据在正式 `logs/`，离线样例隔离在 `logs/demo/`。原生没提供、尚未对表或值无效的项标 `UNOBSERVABLE_MANUAL_CHECK` 并写面板位置，曲线只有端点时仅报告端点。
4. 桥不可用时回报 `BRIDGE_OFFLINE`，已存证据作为历史。可由 `carto-visual-inspector` 读用户提供的截图，列可见事实及缺证项。桥恢复后按需要取能代表当前存档的事实。截图不写成原生快照或时序。

- [CS2-BRIDGE-GUARD] 桥接边界：非 builder-ops 不得直接 HTTP/socket/curl/Python/PowerShell/WebFetch 访问桥接；所有获授权 HTTP 只能经 `scripts/bridge_guard.py`（只读 GET 白名单仅限授权只读角色 snapshot-analyst/carto-visual-inspector；builder-ops 写 POST 必须持有效 `logs/work-order.lock` 且 token 匹配，并限制在 `bridge_guard.py` 已知 mutating paths）。桥接地址覆盖 `127.0.0.1:8642`、`localhost:8642`、`[::1]:8642`、`127.1:8642` 或 `CS2_BRIDGE_URL`；CS2 实时只读优先只经白名单 MCP 工具。此为协作式执行边界，不声称能阻止恶意任意代码，残余 OS 层风险另报；不是 OS 防火墙或隔离。

## 回执

首行写模式。≤20 行给真实身份、桥版本、可用信息、盲区和影响本任务的首挡。探测角色不施工、控速或保存游戏。
