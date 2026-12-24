# 规划院热生效教训本（logs/lessons-learned.md）
## 规则：主控每次启动先读本文件；每行一条教训（单行格式：- [日期] [标签] 现象/根因 | 证据 | 生效动作）；攒满 10 条再批量汇入对应分册并交 redteam-auditor 复核。
- [2026-12-19] [permissions] snapshot-analyst 曾漏配 CS2 只读工具导致 sync_agents 漏计 cs2_non_writer_users | docs/agents/snapshot-analyst.md + sync_agents.py 校验 | 非 writer 只读用户必须恰为 carto-visual-inspector 与 snapshot-analyst，新增只读用户先过源码真值表。
- [2026-12-19] [truth-matrix] CS2MCP /state 不暴露经济模式/全解锁，traffic 只给 flowPercent 而非 v/c | docs/capability-truth-matrix.md | 盲区统一输出 UNOBSERVABLE_MANUAL_CHECK 并提示人工看游戏内面板，禁止按 0 报绿。
- [2026-12-19] [cooldown] 调税/票价 2 月、新轨交/立交 3 月、小学/大学 6 月冷却期内短期阵痛易误判回滚 | scripts/forecast_trends.py IN_COOLDOWN | 冷却期只观察并记录 interventions，T1 存亡红线才允许立即覆盖处置。
- [2026-12-24] [preview] 南门直连路预演通过，但建成后是普通道路和高速平交；当时误以为问题出在拆了高速 | logs/plans/accept02-delegation.md | 暂停中拆路、拆高速再接回不算问题；恢复运行前查高速主线贯通、没有平交、线路没断，连带拆到的设施已重放、房屋用地已恢复划区；只有还不回去的才停。
- [2026-12-24] [traffic-gate] 有瓶颈却按“已确认”传入体检，revision 18 误放行一次 | logs/plans/accept02-manual-check-rev18.md | 瓶颈、死锁或低流畅加长排队时交通项只能报异常，走治堵单。
- [2026-12-24] [intake] 取水口落点会漂约 13 m，正面离路缘 8 m 就接不上水管，预演 0 警告也查不出；低岸取水口还被水淹毁 | logs/plans/accept02-handover.md | 贴路选点，留水面高差，另备不依赖同一水体的水源，建后回读出力。
- [2026-12-24] [growth] 一段推进 2 小时，人口多增 1,416 | logs/plans/accept02-delegation.md | 推进每段不超过 1 游戏小时，含迁入中人口一起看。
- [2026-12-24] [labour] 先开工业后缺工，水电厂跟着减产 | logs/city-log.md | 先住后业，岗位按劳动力配，余量按缺员后的出力算。
- [2026-12-24] [road-shape] 折线干路、直拉匝道、格网错位补斜路都能通过校验 | docs/manual/01-highway-and-grid.md §3.2、§3.3 | 报批前做折角自查和全图道路自查。
- [2026-12-24] [master-plan] 总规漏了大片平地，没有机场、海港和旅游区，被市长指出 | logs/plans/accept02-delegation.md | 每块可建地写明用途或不开发的原因，重要功能逐项交代。
- [2026-12-24] [reload] 读档后道路、节点、建筑的编号全部改变，建筑清单顺序也变，图外石堆曾被漏采 | revision 36 首次采集 796/797 | 按编号写的工单作废，按坐标重新对号；重采成功后再续办。
- [2026-12-24] [zoning] 按凌晨 4 点的路况放了第二批地，当天早高峰 4–7 处瓶颈、最长排队 76 辆 | 特拉普第 18 期，人口 23,441→28,642 | 放地只看日间平峰（12:00–16:00）连续两次的读数，夜间读数不算；派单写明取数时刻。
