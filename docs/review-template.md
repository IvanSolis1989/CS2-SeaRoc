# 规划合规与治堵审计报告模板
- 审计时间/城市/模式（finite/unlimited）/审核人：
## 1. 数据证据
- snapshot：`logs/snapshot/audit_*.json`；2D 图：`logs/maps/planning_audit_*.png`；时序预测：`forecast_trends.py` 输出。
## 2. 合规打分（每项：通过/黄/红 + 数值 + 来源标签）
| 项 | 阈值 | 实测 | 结论 |
|---|---|---|---|
| 路网密度/交叉口间距/短路段溢出/割边割点/过境捷径 | 手册 01/INDEX | | |
| 公交满载/换乘/货运穿城/高速开口 | audit_multimodal_transit.py | | |
| 电力/冬季/光伏阴天/给排/垃圾/邮政/电信 | 手册 07 / audit_city_systems | | |
| 教育/15分钟盲区/Health vs Well-being/犯罪/休闲 | 手册 08 / check_service_coverage | | |
| 声环境/五维污染/含水层/防灾/资源枯竭 | 手册 09 | | |
| 双轨财政/供应链/OPEX/维护费/公园盈亏 | 手册 06 / city_growth_check | | |
| 美学留白/滨水/人类审批项 | 手册 10 | | |
## 3. 结论与审批
- P0 缺陷（阻断施工）/P1 建议；需人类市长拍板的 2 个备选方案；治堵前后 KPI 对比；审批签字。
