# 施工前 TIA 准入

对口规划局根据实际工单确定方案类型和受影响路口。`snapshot-analyst` 在审批前运行独立的 `audit_city_systems.py --tia-only`。城市快照继续使用原有数据契约，方案证据单独存放。

每个受影响路口交一份证据，两种来源可以混用，同一路口只用一种：

| 来源 | 证明什么 | 通过条件 |
|---|---|---|
| `game_road_panel` | 人工确认的 v/c 数值，取该路口最差进口道的值，不取全路口平均 | v/c ≤0.85 |
| `game_traffic_view`（路口通畅核实） | 路口现在不堵 | 见下文“路口通畅核实”，市长逐路口签字 |

游戏的道路面板只有“车流”和“交通量”两条曲线，引擎也不存通行能力，所以通常拿不到可信的 v/c，这时用路口通畅核实。**它依据游戏显示指数与堵塞图标判断当前通畅，不是 v/c，也不表示剩余通行能力。**不得把指数换算成 v/c，也不得据此声称还有余量。

## 车站、码头、机场、货运站、大学、大医院：先由对口局认定要不要做

总规里的这几类设施，建之前要有对口局的认定。没有有效认定的，连续施工一律推迟，编工单给 `TIA_APPLICABILITY` 警告；单独跑 `plan_executor.py` 也一样，要么有有效的“不适用”，要么附回执，否则停在 `TIA_REQUIRED`。车站先按预制件认，类别写成别的、写成车辆段、线路停不停都免不掉：线路先不停的站要么挪到以后的分期，要么照样等认定和回执（实机有过 5 座因为从停站表去掉而漏拦，没有回执就建成了）。登记里提到过的设施一律要判。高密分区、商业加密和地标不走这一条，照旧凭回执施工。未实机验证。

| 设施 | 谁认定 |
|---|---|
| 地铁、轻轨、客运铁路、公交车站 | `transit-rail-agent` |
| 码头、机场 | `aviation-maritime-agent` |
| 货运站 | `freight-logistics-agent` |
| 大学、大医院 | `public-services-agent` |

对口局写进自己的方案分块，只交认定、不改方案也行：

```json
"tia": [{"facilities": ["ST-1", "ST-2"], "result": "NOT_APPLICABLE", "basis": "普通中间站，不是枢纽，站旁没有同期的高密分区和商业加密"}]
```

`result` 只有 `NOT_APPLICABLE`（不用做）和 `APPLICABLE`（要做）。带大型枢纽的、说不准的写 `APPLICABLE`。

`plan_parts.py merge` 把认定逐座记进 `<proposal_id>.consultation.json` 的 `tia`，附派单编号、时间和设施内容指纹。只有“不适用”且下面几条都不沾的才放行，其余照旧推迟并写明是哪一种：

- 没登记，或登记的不是对口局；
- 认不出派单，或那次派单没写过也没 `check` 过本方案的这份分块：重跑 `merge`，带 `--agent-id 局=派单编号`，`--out` 换个文件名；
- 认定以后设施改过：预制件、位置、朝向、挂的路。同一次合并里路网局改了这条路也算，合并后重新认定。只挪期次不算；
- 同一座前后结论相反，又分不出先后。分得出的以后一次为准；
- 认定为要做：先按下文取得回执（`proposal_types` 含 `hub` 或 `landmark`；路口取样的地块用 `--site x,z,半径` 或 `--site-polygon`，要盖住整座占地，大机场、大港口的半径按占地对角线的一半取），再用 `plan_executor.py --tia-receipt` 单独建。

认定只免去这一条推迟，体检红灯、市长批准、预演和停手线照查。

## 两道门槛与先后顺序

总规批准和 TIA 放行是两道门槛，互不代替。总规批准后才能编制和执行工单；TIA 放行只管本期的高密分区、地标、枢纽或商业加密，在落这一步之前拿到即可。新路修好前路口还不存在，所以顺序是：

1. 市长批准总规，编制本期工单，先修道路与水电污。
2. 本期道路修完、工单停在检查点时，用当前工单的身份做**首次取样**。高密分区的地块用 `--plan <方案> --phase N` 从方案取，不手填；车站、机场这类设施 `--plan` 取不到，按上一节用 `--site` 或 `--site-polygon`。
3. 请市长在游戏里放开模拟，再走至少 262144 帧（1 游戏日）后暂停，期间不施工、不改这些路口的道路。
4. revision 加一，重新采集并跑 full 体检，再用新快照对同一期重新编制工单。
5. 用**新工单**的 `run_id` 和 `revision` 做**第二次取样**（`--append`），出核对单，市长签字。
6. 用同一身份运行 `--tia-only` 出回执，执行器带回执继续施工。

先做第二次取样再升 revision，回执就与新工单对不上，要重新取样和签字。

执行器收到回执后另行核对：`plan_sha256` 等于批准的方案；`housing.population` 等于本轮体检摘要的人口；`housing.population_increment` 不少于方案本期的 `population_add_max`；`housing.blocks` 不少于本期高密住宅实际覆盖的街坊；取样地块盖住每块高密分区。不符即停（`TIA_PLAN_MISMATCH`、`TIA_HOUSING_MISMATCH`、`TIA_SITE_MISMATCH`）。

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
- `ALLOW` 与 `NOT_APPLICABLE` 返回退出码 0。`DENY` 返回退出码 2 并给出违反项。审批前以及 builder 接单时，核对回执、full 体检与实际方案的工单 ID、方案 ID、存档、采集轮次、合成标记及 revision。方案内容或版本变更后重新取证与审批。

`gap_fill_allowed`、`traffic_fix_allowed` 都不替代 TIA 回执，零散补缺口、治堵工单仍须单独取得 `NOT_APPLICABLE`；总规里的补缺口和治堵由执行器核对市长批准，新增设施本身触发 TIA 时照常取回执。`build_allowed` 表示体检门禁结果，TIA 回执表示方案专项判定。审批记录与工单写锁分别承担人类授权和单写者控制。

## 路口通畅核实

### 已暂停时只读前置采样（候选，未实机验证）

已处于暂停状态、必须保持原帧时，用 `sample --paused-read-only --preflight --expected-frame <原帧>`，同时提供场址、本次存档、运行、版本、观察工单及方案身份。首次取样可用 `--site-polygon <场址文件>` 和 `--add-junction <路口编号>`，输出用独立的 `--out` 文件。采数员使用只读入口，施工员须另给现有观察锁的 `--lock-token`。

此模式全程只读。选速和有效速度都须实读为 0，首尾须同一载入、原帧和编辑计数。四项停手线、路口和进口数据均需完整。强制暂停原因按桥原值记录，具体界面类型可为未知。缺证、跨帧或任一停手线阳性时保留失败原因。有效结果仅供前置调查，禁止用于正式签核、代签或恢复模拟。

取数完整但交通指标不合格时，保留该次前置调查记录，回执为 `BLOCKED`。该记录只能用于复核拥堵原因。

### 施工员同锁短暂停采样（候选，未实机验证）

施工员先准备好场址、待核路口和输出路径。在一把已取得的普通观察工单锁内完成暂停、读取、复核和恢复。用同一把锁的存档、运行号、工单号及 revision，传入本次方案编号。锁由持有者在结束时按原流程释放。采样期间无需等待其他角色。

- 未登记场址用 `sample --brief --lock-token <令牌> --preflight --site-polygon <场址文件>`，另给下方的身份参数。输出是前置调查，不能生成签核单或用于 TIA 放行。
- 已批准的正式工单用 `sample --brief --lock-token <令牌> --work-order <工单文件> --facility <设施编号>`，可重复指定设施。高密分区按下方的 `--plan` 和 `--phase` 取场址。首次额外路口用 `--add-junction` 点名。
- 有车的路口仍须在同一路网至少间隔 262144 帧再次取样。按最新工单身份和原取样类别使用 `--append`。正式核对单仍由市长本人签字。

记录采样前后暂停帧、载入身份、各道路进口、原生四项读数、请求来源和耗时。遇死锁、缺水、缺电、污水倒灌立即停手。身份不符、跨帧、读取失败或证据不完整时保留失败回执，禁止用失败结果替换已有样本。正常完成才恢复原运行状态。路口显示指数只支持通畅核实。

### 采数员只读取样与市长核对

### 流程

1. `snapshot-analyst` 在游戏暂停时取样。首次取样时脚本自动列出受影响路口，规划局可用 `--add-junction` 追加，不能删。

   ```text
   python scripts/junction_review.py sample --plan <方案文件> --phase N --save-id … --run-id … --revision … --wo-id … --proposal-id …
   ```

   `--plan` 只取高密分区。同期还有地标、枢纽等工程时，用 `--site-polygon <文件>` 画一个盖住全部工程的地块；单独一处工程用 `--site x,z,半径`。

2. 返回 `NEEDS_SECOND_SAMPLE` 时，让模拟至少再走 262144 帧（1 游戏日），期间不改这些路口的道路，再用 `--append logs/snapshot/junction_review.json` 取第二次样。取样前先把 revision 加一、重采体检并重新编制工单，身份参数填新工单的。第二次取样的 `save_id`、`run_id`、revision、工单和方案须与 TIA 输入完全一致。第二次取样沿用首次的路口清单，不因车流涨落重算范围。
3. 返回 `BLOCKED` 时先处理列出的原因，再从第一次取样重新开始。此时不请市长签字。
4. 返回 `READY_FOR_SIGNOFF` 后生成核对单，交市长逐路口核对。

   ```text
   python scripts/junction_review.py sheet --input logs/snapshot/junction_review.json
   ```

5. 命令同时给出 `junction_review`、`observations`，有途经空路口时还有 `pass_through_confirmed`。照抄进 TIA 输入，再按市长的实际答复填写。模板默认全部未确认，任何人不得代签。签字后核对单被重采或改动，哈希对不上，须重新签字。

### 达标条件

每个路口全部满足才放行：

- 路口本体和每条相连道路靠路口一端的显示指数都 ≥50。显示指数 = 四时段平均的一半 + 四时段最低的一半，是游戏交通视图给道路着色用的数值，50 是配色中点。整段口径（旧桥）的读数已取整，下限改为 50.5。
- 驶入方向的指数 ≥25。50 线是双向合计的配色中点，驶入方向含红灯等待，正常的多相位信号路口也可能低于 50，所以驶入低于 50 时不直接拒绝，改为必须看排队；低于 25 仍拒绝。
- 路口和相连道路没有“交通堵塞”图标，也没有车辆互相锁死。没有图标不能证明通畅，有图标一定不通过。
- 有车的路口取两次样，间隔至少 1 游戏日，两次都达标，期间道路没变。没有车的路口（交通量 <1）取一次即可；没有交通量但指数（含驶入方向）低于 50，说明有车停在那里不动，拒绝。
- 出现以下任一情况，市长须在最差时段**逐个进口**看 3 次放行，确认每个进口的排队每次都能清空：相连道路的排队超过段长 0.8 倍、桥读不到有车道路的排队、驶入指数低于 50、旧桥的有车路口。
- 市长逐路口签字，记录签字人、时间和证据。签字时间须带时区，且不早于最后一次取样（核对单的 `sampled_at`）。重新取样后旧签字作废。画面颜色与核对单不符就不签通过。

受影响路口的范围：从距地块 48 m 内的道路出发，沿每个方向向外，直到第一个有车的路口、外部连接或断头路。三岔以上的路口分两类：

- **逐个签字**：距地块 48 m 内道路两端的路口，以及每个方向第一个有车的路口。规划局追加的路口也在内。
- **整体确认一次**：途经的空路口。机器照样核对图标、锁死和指数，市长对它们只签一次 `pass_through_confirmed`。第二次取样时有了车或排队的，自动改为逐个签字。

任一方向没有采全，或整片路网没有接到任何有车路口或外部连接，都不能准入：先把路接通再取样。“走到第一个有车的路口为止”“看 3 次放行”和驶入下限 25 是本项目自定的规则。

核对单里的某个路口改报 `game_road_panel` 的 v/c 时，仍要过图标、锁死、没有交通量却偏低和指数过低这四项检查；读数要求看排队的，不能改报 v/c。已经取过样的，即使全部改报 v/c 也要附 `junction_review`。只有 v/c 的回执带警告 `TIA_SCOPE_UNVERIFIED`，总规施工不接受这种回执。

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
      "checks": {"no_jam_icon": true, "colors_match_sheet": true, "queue_clears": true},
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

其余字段与前面的示例相同。`affected_intersection_ids` 只填逐个签字的路口。`pass_through_confirmed` 只在核对单列有途经空路口时填写。`queue_clears` 只在核对单要求看排队时必填。记录里不得出现 `v_c`。判定一律由核对单里的原始四时段重算。

| 错误码 | 含义 |
|---|---|
| `TIA_JUNCTION_REVIEW_INVALID` | 核对单缺失、被改动或读数不完整 |
| `TIA_IDENTITY_MISMATCH` | 核对单不属于当前存档、轮次、工单或方案 |
| `TIA_JUNCTION_SCOPE_INCOMPLETE` | 少报路口、影响范围没有采全、路网没有接通，或途经路口其实有车 |
| `TIA_JUNCTION_UNCONFIRMED` / `TIA_JUNCTION_CHECK_FAILED` | 没有有效签字（含途经空路口的整体确认、签字早于取样、时间不带时区） / 人工核对项未通过 |
| `TIA_JUNCTION_INDEX_LOW` / `TIA_JUNCTION_STUCK` | 指数低于下限（双向 50，旧桥 50.5，驶入 25） / 没有交通量却偏低 |
| `TIA_JUNCTION_JAM_ICON` / `TIA_JUNCTION_DEADLOCK` | 有堵塞图标 / 有锁死车辆 |
| `TIA_JUNCTION_SAMPLES_INSUFFICIENT` / `TIA_JUNCTION_NETWORK_CHANGED` | 取样次数或间隔不够 / 两次取样之间改了路 |

### 开通后必须复测

放行只管本批。回执的 `post_build_recheck` 列出须复测的路口：新建筑入住后至少再走 262144 帧，重新取样。复测不过就暂停下一批，先治堵。

### 旧桥的限制

当前桥不认识 `junctions` 参数时，脚本改用整段道路的车流，回执的 `basis` 为 `segment`，并带警告 `TIA_JUNCTION_DIRECTION_UNSPLIT`。这时读不到路口本体，不分行车方向，读数只有整数精度。单向拥堵可能被对向的通畅掩盖，而游戏的路段颜色本来就是双向合计，**看颜色看不出来**，所以有车的路口必须逐个进口看 3 次放行是否清空。旧桥也不标外部连接，脚本把贴着地图边（距边线 64 m 内）的路头当作外部连接。
