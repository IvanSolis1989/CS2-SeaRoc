# 重大工程施工前 TIA 准入

高密住宅、地标、枢纽或商业加密按适用的 TIA 办理。对口规划局按实际工程影响认定范围，列出受影响路口。市长批准工程与 TIA 回执各有作用。普通工程明确不触发时记录 `NOT_APPLICABLE`。

| 路口证据 | 通过条件 |
|---|---|
| `game_road_panel` | 有可信的人工核实 v/c，取该路口最差进口，须 ≤0.85 |
| `game_traffic_view` | 无可信 v/c 时，由市长按当前实际通畅状况逐路口签字，或按下文授权代记 |

交通显示指数用于提示，不换算成 v/c，也不能证明有通行余量。全城体检、预测和盲区继续记录，按本项工程的真实影响和批准条件使用。

## 车站、码头、机场、货运站、大学、大医院：由对口局认定适用性

客运站由轨道公交局，码头机场由航空水运局，货运站由陆路货运局，大学和大医院由公共服务局认定。可在自己的方案分块填 `tia`，使用 `APPLICABLE` 或 `NOT_APPLICABLE` 并注明依据。实际位置、预制件、朝向、挂靠道路或工程影响改变时重新核认。已知是大型枢纽或影响仍不明确时按适用办理。沿用有据且未变化的有效认定。

## 两道门槛与先后顺序

1. 按原批准先做道路和生命线接入。道路实际形成后，从当前有效的工单和现场取受影响路口证据。高密分区用方案对应地块，其它设施按实际占地选取范围。
2. 有可信实测 v/c 时按最差进口核对。用路口通畅方式时按下文完成核对和签字。道路与有效证据未改变、当次已有足够实证时直接办理，不必等固定时段、不必为第二样本单独推进模拟或抬高 revision。
3. 由采数席使用正式 `--tia-only` 入口产出回执。以当前工单身份、方案哈希和实际影响按原入口核对。回执仅适用同一批准工单的对应步骤。

## 输入与命令

以下是零散工单的输入形状，路口和人口数据均为合成示例。总规工单另填 `plan_sha256`，并须附路口取样。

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
python scripts/audit_city_systems.py --tia-only --input logs/demo/tia-proposal.json --snapshot logs/demo/snapshot/raw_latest.json --out logs/demo/tia-receipt.json --save-id demo-save --run-id demo-run --synthetic true --revision 1 --wo-id demo-work-order --proposal-id demo-proposal
```

- `proposal_types` 可列 `high_density_housing`、`landmark`、`hub`、`commercial_intensification`。含 `high_density_housing` 时附 `housing`，现有人口取同次快照 `city_overview.population`，并且**必须用 `--snapshot` 给出这份快照**，脚本核对身份与人口，不一致即拒绝（`TIA_IDENTITY_MISMATCH` / `TIA_POPULATION_MISMATCH`）。不得填规划人口或旧人口。漏给即拒绝（`TIA_POPULATION_UNVERIFIED`）。其它适用类型只提交路口证据。
- `plan_sha256` 是总规文件的哈希，64 位小写十六进制，原样写进回执。方案来自总规时必填，其余情况省略。
- 路口观察应覆盖方案列出的每个受影响路口，每处一份证据。审批人核对路口范围、取证时间和引用原件，施工员领单时再核。拿不到可信 v/c，又没有完成路口通畅核实的，保持 `UNOBSERVABLE_MANUAL_CHECK` 并拒绝准入。`flowPercent` 无法替代 v/c。
- 普通方案明确填 `proposal_types: ["other"]` 并省略全部 TIA 证据字段。`NOT_APPLICABLE` 表示仅按其它规定审查该工单。
- `ALLOW` 与 `NOT_APPLICABLE` 返回退出码 0。`DENY` 返回退出码 2 并给出违反项。审批及施工席接单时，核对回执、当前证据与实际方案的工单 ID、方案 ID、存档、采集轮次、合成标记及 revision。方案内容或版本变更后重新取证与审批。

## 路口通畅核实

### 采数员只读取样与市长核对

1. 用当前身份运行正式采样。`--plan` 和 `--phase` 按高密地块取范围。单个枢纽可用 `--site x,z,半径`，复杂占地用 `--site-polygon <文件>`。`--add-junction` 可追加实际受影响路口。

   ```text
   python scripts/junction_review.py sample --plan <方案文件> --phase N --save-id … --run-id … --revision … --wo-id … --proposal-id …
   ```

2. 取证充足后生成核对单，保留出处和实际时间。需要消除实际不确定性才补样，可用 `--append` 沿用同一地块及路口范围；末次样本绑定本次工单。比对到路网变化时旧证据不得当作当前通畅证明。

   ```text
   python scripts/junction_review.py sheet --input logs/snapshot/junction_review.json
   ```

3. 市长核对实际堵塞标记、排队及下游是否能放行，逐路口本人签字。有途经空路口时依核对单整体确认这些路口。签名须对应当前核对单，时间带时区且不早于有效取样。实际堵塞、车辆互相锁死、已核实排队不能清空或影响范围未证，不得签为通畅。

### 市长授权代记

市长 2027-01-01 定：“改，读数没堵塞标记就由你代记，转给开发会话”。授权原话登记在本方案或本存档的委托文件后，核对单上没有堵塞标记和死锁的路口由主会话代记，不必请市长逐个看：

```text
python scripts/junction_review.py sheet --input <核对单.json> --delegation logs/plans/<委托文件>.md --quote "<市长授权原话，整句照抄>"
```

输出里的 `observations`（有途经空路口时还有 `pass_through_confirmed`）已填好，签字人写“市长委托代记”，证据写委托文件、原话和取样时刻。照原样放进 `--tia-only` 的输入，不改成市长看过。单子上有一处堵塞标记或死锁，整张都不出代记，先治堵或换时段重采；影响范围没走到头的也不出。投用后照常复测这些路口。

代记只说明取样那一刻没有堵塞标记，看不出高峰排队。已经核实排队清不掉的路口，没有标记也照旧不签。

### 市长知道路口堵着，仍要照建

市长已被告知哪些路口堵着、本人仍点名照建某座车站、港口这类设施时，不签通畅，也不改成不适用。把原话写成下面的文件，用 `plan_executor.py run … --tia-known-jam 文件` 办理，不另附 TIA 回执。

```json
{"save_id": "…", "proposal_id": "…", "steps": ["设施步骤编号"], "approved_by": "市长", "evidence": "市长原话和出处",
 "date": "带时区的时间", "jammed_intersection_ids": ["堵着的路口编号"]}
```

只放行点到名的设施，回执和工单照实记“路口未通畅，市长知情照建”。没点名的步骤、别的方案、高密住宅和商业加密照旧。预演、写锁和回读不变，投用后照常复测这些路口。

### 显示提示与缺读

双向指数 50、驶入 25、旧整段指数 50.5、排队占段长 80% 和采样间隔 262144 帧均为观察提示。低指数或提示不足本身不拒绝；实际回溢、堵塞、失效或未明的必要证据要按实况核对。旧桥有些道路只给整段车流，可能掩盖单向拥堵，签字须基于实际能看到的进口。缺读保留未知。

### 输入

```json
{
  "affected_intersection_ids": ["J1204_-388_512"],
  "junction_review": {"path": "logs/demo/junction_review.json", "sha256": "…"},
  "observations": [
    {
      "intersection_id": "J1204_-388_512",
      "source": "game_traffic_view",
      "confirmed": true,
      "confirmed_by": "市长",
      "confirmed_at": "2026-12-22T21:10:00+08:00",
      "checks": {"no_jam_icon": true},
      "evidence_ref": "logs/demo/junctions/J1204_-388_512.png"
    }
  ],
  "pass_through_confirmed": {
    "confirmed": true,
    "confirmed_by": "市长",
    "confirmed_at": "2026-12-22T21:15:00+08:00",
    "evidence_ref": "logs/demo/junction_review.html"
  }
}
```

其余字段与前面的示例相同。`affected_intersection_ids` 只填逐个签字的路口。`pass_through_confirmed` 只在核对单列有途经空路口时填写。`checks.no_jam_icon` 按实际填写。`colors_match_sheet` 和 `queue_clears` 可以省略；签明实际排队不能清空时仍拒绝。用通畅核实的观察记录不填 `v_c`。

### 开通后复测

按回执列出的受影响路口和实际使用情况复测。确认受影响范围、同口径流量、回溢及死锁。固定帧间隔只用于选择有代表性的观察时间；真实回堵或死锁按相关工程处置。
