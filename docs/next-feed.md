# SeaRoc Next 定向观察

采数席 `snapshot-analyst` 经 `scripts/next_feed.py` 读取 [可选 .8 扩展](next-bridge.md)。联机命令需要显式 `--live`，只经现有桥守卫发送 GET。角色限制依赖受信任的宿主钩子或 OpenCode 权限配置，属于协作权限边界。任意本地代码或宿主未触发钩子的工具调用不受这层检查保障。回放只读本地文件。施工、预演、存档、权限、T0/TIA 和体检继续走各自现有入口。

已有 .8 的路由表如果没有扩展，返回 `EXTENSION_UNAVAILABLE`。需要该对象时继续用原有授权只读工具核对，例如单实体 inspection 或路网读取。缺扩展、无载入、权限拒绝和通信失败各按实际回执处置。

## 定向读数

下例 ID 仅演示格式。用当前已授权读数提供的原生版本化 ID 替换。每次最多 64 个不同的实体。省略 `--scene` 时，初次实体读数和基线只代表当前载入的现场探索。需要对照之前保存的读数时，使用该读数的 `scene`，让原生拒绝跨场景查询。旧图里的实体 ID 即使数字和实体版本相同，也不能绑定到另一个城市或新载入。

```powershell
python scripts/next_feed.py entities --live --ids 12:3,17:1
python scripts/next_feed.py design --live --kind surface --query Stone --limit 15
```

`entities` 输出 `SNAPSHOT`、原生场景、加载代次、帧和所有请求实体。原生会区分当前存在、已删除、已损毁、临时和找不到该版本。铺面顶点是否完整按返回的 `surface.complete` 判断。目录 `design` 还支持 `tree` 和 `staticObject`，检索字段为 Prefab 原名或片段，会显示匹配数与是否截断。若原生标为 `complete=false`，`matches` 只是已扫描范围内的下限，即使匹配行全部返回也属于截断。已有树放置入口只是目录提示，实际使用仍依原授权。

## 变化记录与回放

```powershell
python scripts/next_feed.py baseline --live --ids 12:3,17:1 > baseline.json
python scripts/next_feed.py poll --live --baseline baseline.json --after 0 > page-1.json
python scripts/next_feed.py replay baseline.json page-1.json
```

基线保留服务端给出的 `scene`、`feed` 与 `loadGeneration`。每次成功轮询后，用回执的 `after` 查询下一页，按实际顺序保存页文件。每页最多四个变化批次。可将同一个基线与所有成功页依次传给 `replay`。若使用 PowerShell 重定向，`--baseline` 和 `replay` 可读带 BOM 的 JSON。

- 退出码 0 为有效回执，包括原生无新增变化的空页。
- 退出码 2 为已确认旧桥没有对应扩展路由。
- 退出码 3 为原生场景变更、订阅过期或历史溢出。保留已存证据，按当前场景重新取版本化 ID 与基线。
- 退出码 1 为其它请求、文件或数据证据错误。命令不会自动重试或模拟空成功。

回放核对同一场景、加载代次、订阅、连续序号和实体版本。订阅按墙钟过期，观察间没被采到的变化不在回放中。回放的 `materializedFrame` 说明结果实际应用到哪里。若 `more=true`，`sampleFrame` 可能来自尚未应用的页，所以仍需继续查询或显式保留部分状态。回放仅复核既存记录的身份、实体版本和序号。它不能证明几何正确、当前实体、全城覆盖、安全清场或正式建设资格，不能据此自动施工。

```powershell
python -m unittest scripts.tests.test_next_feed -q
python scripts/sync_agents.py --check
```

测试通过注入运输回应及本地回放文件运行，无需游戏进程。原生场景切换、实际 Prefab 可到达性、铺面返回及端到端耗时仍需授权后的实机验证。
