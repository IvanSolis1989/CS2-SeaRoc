# Traffic / TLE 存档重载验收

本工具读取已归档的工单和稀疏原生读回。它用于测试档或主城中已正式执行的车道连接、专用转向、车道优先权、TLE 保护左转和独立行人相位。主城命令见[主城怎么用](traffic-next.md#主城怎么用)。对应操作各验一次，支持重载后重新分配实体 ID 和车道原生索引。验收结果只用于事后记录。脚本不连接桥、不写工单、不选择或加载存档、不执行施工。

## 正常入口

```powershell
python scripts/traffic_reload.py --wo <正式工单.json> --op <工步编号> --saved <保存时证据.json> --reloaded <重载后证据.json>
```

两份证据各是一个 JSON 对象，直接保留下列原生响应。已有读数缺一项时保留未核结论。

| 键 | 原件 |
| --- | --- |
| state_before、state_after | 一组已保存的 /state 响应，夹住同一批观测。两端的城市、场景、实际载入代、帧和保存及载入来源须吻合，桥编辑计数为零。 |
| saves | /game/saves 完整响应。两侧均须有唯一且有效的同名本地档，原生资产 ID、文件时间及城市血统一致。 |
| road_graph | /city/road-graph 的稀疏输出，roadsMatched 与实际条数一致，覆盖目标路口所有原生道路路臂。 |
| lanes | /next/traffic/lanes 的 schema 1 原生响应，节点版号、场景、实际载入代、同城和帧均与该包对应。 |
| signals | 信号工步另附 /next/traffic/signals 的原生响应，含配置和引擎生成的运动与相位。 |

正式工步须有一次已发送并由桥确认应用且已清场的回执，以及原载入上的独立成功读回。保存侧须能证明独立存档已完成，保存帧与原生观察一致，存档发起时间和帧处于该次正式发送之后。重载侧核对已经切换的新原生场景和真实载入代，并将 loadedFrameIndex 对到该保存帧。用户菜单加载即使没有 lastLoad，也可凭游戏的原生 instigatorGuid 与保存清单资产 GUID 实证识别该档。若有 lastLoad，则其文件、GUID 和载入代必须一致。保存名、城市名或读回帧相同本身不足以证明已重载。测试档的新复制存档可处于隔离存储而 runtimeProfile 为空，原施工回执仍须来自已批准的隔离写入配置。主城见下节。

原生身份语义核到了本机发行程序集。Game.Assets.SaveGameMetadata.OnPostLoad 用 AssetData.identifier 设置 SaveInfo.id。Colossal.IO.AssetDatabase.AssetData.get_identifier 使用数据库标识与其元数据资产 GUID 组成字符串。桥的保存清单原样输出 SaveInfo.id，载入后的 instigatorGuid 取自游戏加载上下文。因此比较保存清单最后一个斜杠后的 GUID 与原生载入记录，不用存档名猜测。 [保存和载入接口源码](../patches/traffic/cs2mcp8-next-traffic.patch)

## 主城

主城工单按 `runtimeProfile=city_traffic_v1` 验收，两组读回都要来自主城构建，不能和测试档的证据混用。流程是：施工后用 `rollback_slots.py archive` 另存 `post-wo-…`，保持暂停读保存侧证据，从菜单载入这个档，再读重载侧证据。主城没有只读重载，重载后仍是可写的 `city_traffic_v1`。

## 同一目录的三档模式

在 `same_root_three_saves_v1` 模式下，正式保留档、交通测试档和备用恢复档使用同一 Windows 账号和游戏数据目录。此模式按独立存档资产及角色限制交通修改，物理目录隔离字段为 false。两组 /state 须保存 `trafficIsolationMode`、`trafficSaveCheckpoints` 和 `trafficSaveCheckpoint`。Traffic/TLE 读回及正式应用回执使用相应的 `isolationMode`、`saveCheckpoints` 和 `saveCheckpoint`。三角色凭原生 `checkpointGuid`、名称和城市血统，与两次 /game/saves 逐项对账。

原应用和保存时只有已绑定的「特拉普-交通测试」有写档资格。验收使用工单同修订和实存帧的 `post-traffic-r<revision>-f<frame>-<20digits>` 新进度档。重载后需原生识别其为该桥生成的 `test_output`，并回读 `runtimeProfile=null`。同名但找不到原生生成来源、仅作文件副本、复用原三档的任一资产 GUID、误读正式槽或用相同 GUID 登记两个档时均保留 UNVERIFIED。桥只在当前实例的内存中登记生成的进度档。同目录验收要求保存和重载的原生场景具有相同的桥实例前缀，且重载代严格增加。换桥实例即使回执声称有 `test_output`，也保留 UNVERIFIED。此前使用独立目录的证据按原物理隔离字段判断，仍支持重启后凭实际资产 GUID 和载入帧验收。

## 结果

- VERIFIED 表示原工步语义与实际保存记录、重载后生效行为均匹配。进程退出码为 0。路口以三维位置匹配，路臂用预制、方向、端点和长度做一一对应。位置差容许 0.25 米，原生切线方位容许 0.5 度，整数路长读出容许 1 米。车道按路臂、行驶方向、用途、横向序号对应。重载实体号与原实体号只作为原件定位。
- MISMATCH 表示至少一项有正面差异证据。UNVERIFIED 表示未能完成证据链。两种退出码均为 1。结果逐项给 persisted、effective 和可核的版本映射。歧义、截断、缺原生字段及不明来源都保留未核。这个结果不触发补发。
- Traffic 以正式应用响应内的完整原生读回为基准，比较独立保存和重载两次观测，分别核对持久自定义记录与实际连接、转向和优先权。两份观测若同时多出应用时没有的同类转向，也判差异。删除连接需要观察到该来源车道的已保存目标集，不能把未读到记录当作保存成功。
- TLE 另比对原应用回执、保存时与重载后的完整已生成相位。核对实际车道信号和让行掩码及相位时长，用运动种类和原生曲线几何重识别运动，不仅比较选择的预设。启用保护左转时，每条中心转向须有与非中心运动不共用的放行位。启用独立行人时，每条原生过街须获分离放行位。禁用保护左转后的 PermittedTurns 仍可能给中心转向安排普通绿灯。缺运动归属、相位字段或原相位覆盖时保留未核。此结果不评价实际通行改善。

## 离线回归

```powershell
python -m unittest discover -s scripts/tests -p 'test_traffic*.py' -v
```

测试使用合成原生形状，覆盖两种隔离模式、五类改动、实体及索引重排、三档互换和伪复制、错误存档身份、文件替换、菜单精确载入、同城未载回、失去车道或相位证据、错误掩码和无正式发送。待在受批准的独立游戏档上，用真实原生原件完成首次运行验收。
