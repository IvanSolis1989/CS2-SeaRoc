# cs2-agent-helpers 只读拆解与吸收（docs/helpers-audit.md）
- 上游 `vendor/cs2-agent-helpers/` 仅只读参考；**未运行**其 PowerShell/Agent Bridge 施工指令，未引入第二款游戏内 Mod。
## 可复用确定性算法
- grow.py 状态机：读取诊断 → 按幸福度因子阈值（Mail<-0.5/Healthcare<1/Education<1/Entertainment<0/Crime<-0.3）补服务 → 住宅集群按 800m 网格聚类 → 按 RCI 需求>30 分区 → 水负载≥80% 扩容 → 储备金保护。
- autopilot.py：单进程交替 grow 与施工队列（避免并发写）、每轮检查现金阈值、每 8 轮存档。
- district.py：150m 网格 + 8m 对齐；zoneall.py：按块聚合并大矩形拆四叉、连续 20 次失败熔断；mapscan.py：200m 栅格 + 三次贝塞尔曲线采样。
## 吸收进本项目的确定性逻辑
- 阈值化市政待办（city_growth_check.py）、80% 扩容线、储备金/CAPEX-OPEX 保护、聚类补点（check_service_coverage.py）、失败熔断与原子工单（work-order-state.json）。
## 明确不吸收
- 外部 Agent Bridge/PowerShell、硬杀进程、每步自动暂停后恢复速度、无审批大面积 zoneall；全部替换为 CS2MCP 原生工具 + 人工审批 + dryRun。
