---
name: cs2-city-checkup
description: 全城只读体检、时序诊断、2D 审计图与驾驶舱。
---
# cs2-city-checkup — 全城只读体检

## 何时用

用户要查拥堵、就业、财政或服务缺口、定期体检、出审计图，或比较干预前后状态时用。单项工程只复用与其有关的现成证据。

## 流程

1. 主控指定目标并锁定模式，`snapshot-analyst` 优先用运行中读取或能复用的现有快照。明确要求完整体检时，按 `capture_snapshot.py` 及 `validate_snapshot_schema.py` 的原有契约采集和验证。对应同帧证据确有需要才走原受控短停，现场采完即可按授权归还；时序、计算、出图和编案不占暂停。
2. 快照、审计和图标明 `save_id`/`run_id`/`synthetic`/`revision` 与实际范围，缺块、截断及不一致报具体原因。真实时序通过 `record_metrics.py --input <快照>` 登记，外来或缺身份的行确认来源。正式 `logs/` 与 `logs/demo/` 隔离，模式画像跨轮和 revision 继续有效。已有居民、缺需求样本的服务覆盖按数据缺失报；零居民且无需求点才标冷启动。
3. `python scripts/run_audit.py --profile full --input <快照> --save-id <存档ID> --synthetic false --revision <轮次> --state-profile logs/save-profile.json --timeseries logs/metrics/timeseries.jsonl` 产出 `audit_summary.json` 和各专项结果。已有专题任务可分别用 `traffic`、`economy`、`utility` 或 `probe`。当前回执绑定本轮 `run_id`；需要看历史斜率时，缺省保留同存档、同类真值和当前 revision 的有效行，显式 `--run-id` 只看指定一轮。
4. 手工确认按实际指标用 `--manual-check-confirm METRIC` 或 `--manual-check-abnormal METRIC[:类别]`，提供读数、来源和范围。缺项留 `UNOBSERVABLE_MANUAL_CHECK`，不以零填报。曲线只有端点时明确不能判断真实曲线；已有足够的专项证据时复用。已核对版本中的直读注明适用范围。
5. 按用户要求由 `carto-visual-inspector` 出 2D 图到 `logs/maps/` 并刷新 `logs/dashboard.html`。各产物与本轮身份一致；主控查看摘要与图，不读原始大块 JSON。

- [CS2-BRIDGE-GUARD] 桥接边界：非 builder-ops 不得直接 HTTP/socket/curl/Python/PowerShell/WebFetch 访问桥接；所有获授权 HTTP 只能经 `scripts/bridge_guard.py`（只读 GET 白名单仅限授权只读角色 snapshot-analyst/carto-visual-inspector；builder-ops 写 POST 必须持有效 `logs/work-order.lock` 且 token 匹配，并限制在 `bridge_guard.py` 已知 mutating paths）。桥接地址覆盖 `127.0.0.1:8642`、`localhost:8642`、`[::1]:8642`、`127.1:8642` 或 `CS2_BRIDGE_URL`；CS2 实时接口优先只经白名单 MCP 只读工具。此为协作式执行边界，不声称能阻止恶意任意代码，残余 OS 层风险另报；不是 OS 防火墙或隔离。

## 交付

报告模式、主要问题及位置、指标和游戏时间、影响范围、盲区及下一处可办项目。全城告警、学位、企业、预测、补缺排序及人工未知保留为诊断。现有的 `build_allowed`、`gap_fill_allowed`、`traffic_fix_allowed` 照实记录；独立工程按原批准和实际直接依赖判定。四项直接故障出现时注明原生对象和范围，立即报告并处理相关工程。高密住宅、商业加密、重大枢纽和地标等适用 TIA 时，按 `docs/tia-admission.md` 使用对应工单的逐路口证据和开通后复测。交通显示指数、排队占段比例及固定跨日取样间隔只作诊断提示。本次体检不写游戏。
