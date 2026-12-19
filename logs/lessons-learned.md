# 规划院热生效教训本（logs/lessons-learned.md）
## 规则：主控每次启动先读本文件；每行一条教训（单行格式：- [日期] [标签] 现象/根因 | 证据 | 生效动作）；攒满 10 条再批量汇入对应分册并交 redteam-auditor 复核。
- [2026-12-19] [permissions] snapshot-analyst 曾漏配 CS2 只读工具导致 sync_agents 漏计 cs2_non_writer_users | docs/agents/snapshot-analyst.md + sync_agents.py 校验 | 非 writer 只读用户必须恰为 carto-visual-inspector 与 snapshot-analyst，新增只读用户先过源码真值表。
- [2026-12-19] [truth-matrix] CS2MCP /state 不暴露经济模式/全解锁，traffic 只给 flowPercent 而非 v/c | docs/capability-truth-matrix.md | 盲区统一输出 UNOBSERVABLE_MANUAL_CHECK 并提示人工看游戏内面板，禁止按 0 报绿。
- [2026-12-19] [cooldown] 调税/票价 2 月、新轨交/立交 3 月、小学/大学 6 月冷却期内短期阵痛易误判回滚 | scripts/forecast_trends.py IN_COOLDOWN | 冷却期只观察并记录 interventions，T1 存亡红线才允许立即覆盖处置。
