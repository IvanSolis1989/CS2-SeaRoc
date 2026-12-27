# 从已批工单中单独建一座停车场

适用范围为正式方案内已批准、原位放置且尚未发送的独立停车场。使用原步骤编号。不能用整期运行加一次操作额度代替点选，整期第一步可能是其他设施。

## 进场前

- 总控核对原批准、位置和朝向、会诊扣留、适用的 TIA 及是否有其他步骤必须先完成。先用 `rollback_slots.py status` 核槽位和未决事项。单独预演的历史回执可供选址复核，不是发送依据。
- 施工员按正常流程安排短暂停。采数席取得当次完整快照并运行正式 full 体检。使用同一份快照和批准复编原期工单。保持同一载入、暂停帧和现场，禁止同时手动建拆。编单、体检和采数身份不符时停止本项。
- 施工员使用与正式工单身份匹配的唯一施工锁，按规定保存、核实本单基准档。不要拿观察单的锁代用。先在暂停前准备好文件名和参数，避免现场等交接。

## 同帧执行

以下以 W 表示复编工单路径、ID 表示批准的停车场编号、T 表示该工单的锁令牌、S 表示已经登记的基准槽。采数席只读，使用新的输出路径，保留原始 JSON。不要把错误回执改成通过。

```text
python scripts/plan_executor.py verify --wo W --role snapshot-analyst --parking-utilities ID > utilities.json
```

核实命令成功及证据身份后，施工员在相同现场下执行。不要追加整期推进、跳步或自动复速参数。

```text
python scripts/plan_executor.py run --wo W --lock-token T --baseline S --parking-step ID --parking-utilities-evidence utilities.json
```

本次只允许该步。核对门前地面道路、低压、给水、污水的原生接续，检查相关交通和真实预演影响。预演有警告、拆改、未知影响或未证清场时不发。管网接续本身不能证明新楼已经取得服务。

## 已获单独授权的停车场分窗

全量快照、正式 full 体检和复编工单使用第一帧。优先用同载入且仍在现行时限内的合格全量快照。需要补采时由施工员按正规短暂停采集，首尾同帧并完成复速安全检查后交还原速。模拟运行期间完成体检、复编、核对原审批和 TIA，准备施工窗口。

`python scripts/plan_executor.py status --wo W --parking-short-window-template ID --approved-by "市长" --evidence "已获授权的原话或记录位置"` 从原工单和批准生成可直接保存的 JSON。主控将输出存为正式批准文件旁的 `<proposal_id>.parking-short-window.json`。一份记录只对应一个原位 ParkingHall02 步骤。原正式批准和工单照旧。分窗回执固定这份授权的文件指纹，发送前重新核对。

第二次暂停前用正式施工锁执行 `python scripts/construction_precheck.py --lock-token T` 检查工具和可用槽位。先读[背景创建记录的处理规则](construction-handoff.md#背景创建记录持续存在时)。有稳定隔离能力时，几千条休眠记录也无需等待清零。若默认工具仍持续发出清理指令，或存在玩家操作、其他任务的临时对象，先交回结果，不为同一原因反复停游戏。运行中的读数只供安排进场。

暂停后加 `--require-paused` 复核。正式准入仍由施工入口重验。停在普通暂停后，用该工单锁保存并读回当前帧基准档 S。随后采数席和施工员在这个新帧完成以下两步。

```text
python scripts/plan_executor.py verify --wo W --role snapshot-analyst --parking-utilities ID --parking-short-window > utilities.json
python scripts/plan_executor.py run --wo W --lock-token T --baseline S --parking-step ID --parking-utilities-evidence utilities.json --parking-short-window
```

第二帧重新核实同一原生载入、同一游戏和桥版本、同帧三网接续、水电污在役供需、四项停手线、场前地面道路、下游实际车道与回堵、工具和原位重复。原快照的全城建筑清单用于复编，现场影响由当帧原生真预演证实。回执分别记录全量体检帧和施工帧。超过既有工单时限、证据缺失或现场相关条件有变化时停止该单。

## 收尾

核对正式发送次数、目标实体和现场读回，其他步骤保持原状态。未定先查工单和现场，不重发、不另起编号。确认没有未决操作或临时对象，再按原有控速授权交还模拟、释放锁。复核实际接入与投用，记录本次新建和仍需处理的事项。其他独立工单按各自条件继续。
