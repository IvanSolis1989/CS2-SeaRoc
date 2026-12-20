# 施工前 TIA 准入

对口规划局根据实际工单确定方案类型和受影响路口。`snapshot-analyst` 在审批前运行独立的 `audit_city_systems.py --tia-only`。城市快照继续使用原有数据契约，方案证据单独存放。

以下是隔离演练的输入形状，路口和人口数据均为合成示例。

```json
{
  "save_id": "demo-save",
  "run_id": "demo-run",
  "synthetic": true,
  "revision": 1,
  "wo_id": "demo-work-order",
  "proposal_id": "demo-proposal",
  "proposal_types": ["high_density_housing"],
  "affected_intersection_ids": ["demo-junction"],
  "observations": [
    {
      "intersection_id": "demo-junction",
      "v_c": 0.75,
      "confirmed": true,
      "source": "game_road_panel",
      "evidence_ref": "demo-road-panel"
    }
  ],
  "housing": {
    "blocks": 1,
    "population": 5000,
    "population_increment": 500,
    "population_evidence_ref": "demo-city-overview"
  }
}
```

```text
python scripts/audit_city_systems.py --tia-only --input logs/demo/tia-proposal.json --out logs/demo/tia-receipt.json --save-id demo-save --run-id demo-run --synthetic true --revision 1 --wo-id demo-work-order --proposal-id demo-proposal
```

- `proposal_types` 可列 `high_density_housing`、`landmark`、`hub`、`commercial_intensification`。含 `high_density_housing` 时附 `housing`，现有人口取同次快照 `city_overview.population`。其它适用类型只提交路口证据。
- 路口观察应覆盖方案列出的每个受影响路口，每处一份证据。审批人核对路口范围、取证时间和引用原件，施工员领单时再核。若面板不能提供可信 v/c，保持 `UNOBSERVABLE_MANUAL_CHECK` 并拒绝准入。`flowPercent` 无法替代 v/c。
- 普通方案明确填 `proposal_types: ["other"]` 并省略三个 TIA 证据字段。`NOT_APPLICABLE` 表示仅按其它规定审查该工单。
- `ALLOW` 与 `NOT_APPLICABLE` 返回退出码 0。`DENY` 返回退出码 2 并给出违反项。审批前以及 builder 接单时，核对回执、full 体检与实际方案的工单 ID、方案 ID、存档、采集轮次、合成标记及 revision。方案内容或版本变更后重新取证与审批。

`build_allowed` 表示体检门禁结果，TIA 回执表示方案专项判定。审批记录与工单写锁分别承担人类授权和单写者控制。
