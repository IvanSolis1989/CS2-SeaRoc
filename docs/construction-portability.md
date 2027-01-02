# 换机恢复施工与点名办理

当前组合为游戏内桥 `0.9.0-searoc.8`、原版 83 工具 MCP 服务、同一次检出的 Python 脚本与角色配置。已迁入实机点名入口，旧电脑的临时工作树、历史批量驱动、手填锁文件和 `CS2_Z3_ROOT` 均不需要。新机仍需自行安装游戏，并单独迁移私有城市资料。

## 1. 离线自检

在仓库根目录操作。准备 Git、Python 3.11 以上、Node.js、.NET SDK 8。具体环境见 [README](../README.md#环境依赖)。以下命令不访问游戏。

```powershell
python scripts/git_privacy_guard.py install
python scripts/sync_agents.py --check
python scripts/release-tools/z3/run.py --help
python -m unittest discover -s scripts/tests -p "test_release_tools.py"
python -m unittest discover -s scripts/tests -p "test_prepare_bridge.py"
```

Git 钩子按本次检出位置安装。另按[三端接入备忘](mcp-setup.md)配置本机 MCP 路径，并在 Codex 的 `/hooks` 确认信任。不要复制旧电脑的 Git 配置、客户端凭据或派单锁。

三个客户端均从仓库根目录使用下列完整脚本路径。OpenCode 按命令片段匹配权限，工作目录单独设置且命令只写 `python run.py` 时，单凭文件名无法确认是哪份脚本。不要用这种形式派单。这些项目规则用于协作，不能替代操作系统权限隔离。

## 2. 还原施工桥

在新检出中按[上游锁](upstream-lock.json)准备基版。已有正确的上游目录可跳过克隆。服务从原版目录构建，游戏桥在另一个目录构建。不要把带补丁的 113 工具服务注册到现有角色。

```powershell
git clone https://github.com/LancerComet/cities-skylines-2-mcp.git vendor/cities-skylines-2-mcp
git -C vendor/cities-skylines-2-mcp checkout --detach d035511273b912bf505aece3f31355f8d370f22d
python scripts/prepare_bridge.py
```

[还原工具](../scripts/prepare_bridge.py)从本地 Git 源码重放八份补丁，按锁校验并输出到 `.local/upstreams/cs2mcp-actions`。另有上游副本时可加 `--source "<本地上游仓库>"`。核对末层源码树为 `645d64246cc384dad6ab32f26b97d92df141afb2`。若已有目录校验冲突，保留现场副本，改在全新检出中重建。该命令不会向 Mods 写入文件。

核对目标游戏与锁表中已验证的 Steam build `26983845` 和游戏程序集。各命令成功后再进行下一步。把下方游戏路径替换为包含 `Cities2_Data` 的游戏安装目录。

```powershell
npm --prefix vendor/cities-skylines-2-mcp/mcp-server ci
npm --prefix vendor/cities-skylines-2-mcp/mcp-server run build
dotnet build .local/upstreams/cs2mcp-actions/CS2MCP.Bridge/CS2MCP.Bridge.csproj -c Release "-p:GamePath=<游戏安装目录>" -p:SkipDeploy=true -p:DeployToGame=false
```

另获换装批准、保存并确认游戏进程退出后，按[接入备忘第 10 节](mcp-setup.md#10-换装-searoc8)安装和回读本次 Release 产物。新机编译路径可能使 DLL 哈希不同。用安装前后的同批文件核对哈希，再由获授权的实机会话核对 `cs2_ping` 的桥版本。正式施工前确认对应存档与载入身份。

## 3. 续建已有城市

- 先让旧机完成在途请求，核清未定结果，留好最新独立存档、滚动槽和对应游戏资料。不要让两台电脑同时施工。
- **私下迁移**对应城市的方案、批准、会诊和分块，所有独立版本目录、工单与回执，存档画像、空间登记、时序、城市日志、`logs/rollback/` 台账及其引用的备份。保留各版本相对目录和历史证据。不要将这些文件、游戏存档、密钥、运行锁或用户配置推到 GitHub。仓库自带的模板不能恢复城市。
- 旧工单中的方案和批准可能是绝对路径。由实机会话在新机根据真实载入重采、按原批准和旧工单正规续编，核对工单实际指向。不要改写工单里的路径、已发记录或批准指纹来强行续办。若存在未定发送，先在原址回读。
- 现场能力分工见[施工席手册](agents/builder-ops.md)。用 `rollback_slots.py status` 读五槽和未决，`plan_executor.py compile` 编单，`verify` 只读核对，`observe` 按授权观察。分区逐格回读由授权角色经 `bridge_guard.py` 读取 `/city/zoning/cells`。独立存档回读 `/game/saves`。用 [work_order_log.py](../scripts/work_order_log.py) 记录收尾，不用历史临时脚本。

## 4. 点名施工

仅供 `builder-ops`。使用现有已批工单，把同一期、同一张工单本批准做的步骤按执行顺序逐个列出，一步也可。先确认现场已经按原有入口停稳。下面是同一操作的不同写法，只选一条。尖括号里的内容由操作人员填入。

```text
python scripts/release-tools/z3/run.py <期次> <步骤1> <步骤2> --proposal <已批方案编号>
python scripts/release-tools/z3/run.py <期次> <步骤1> <步骤2> --wo "<已编工单路径>"
python scripts/release-tools/z3/run.py <期次> <步骤1>
```

默认在 `logs/work-orders/` 中按期次和点名步骤查找唯一工单。同名时指定方案或工单。`--wo` 相对路径按命令运行目录解释。入口使用 [run.py](../scripts/release-tools/z3/run.py) 和 [drv.py](../scripts/release-tools/z2/drv.py)；脚本从项目根目录用完整仓库内路径调用。步骤要附 TIA 回执时（高密住宅、商业加密等）加 `--tia-receipt "<本工单的回执>"`，由执行器照原规则核对；预演和写回时不用。

在隔离副本里做成的步骤，用同一入口写回主工单，不碰游戏：

```text
python scripts/release-tools/z3/run.py <期次> <步骤1> <步骤2> --wo "<主工单>" --record-from "<副本工单>" --receipt "<那次执行的 z3 回执>"
```

两份工单的方案指纹、存档和工单编号须一致，步骤内容相同，副本和回执都记着已读回完成，回执还须是这份副本跑出来的（比回执里的工单路径；旧回执没记路径，比发送帧和随后存档的帧与时间）；有一步对不上就整批不写。`--record-from` 给真实施工时用的那份原文件，不要挪位置，也不要拿离线演练目录里的副本。主工单已按更新的现场重编时不用写回，直接点名运行，执行器看到现场已有就记完成、不重发。

全批使用同一工单锁，存一次可回退基准；按所列顺序一次只执行明确点名的一步。批量入口每完成一波设施（最多 30 座）独立另存，正常批尾有新成品也另存，两个节点重合时只存一次。遇到明确拒绝时保留已完工步骤及回执。场景已清且没有未决请求时，按原有保存入口另存尚未归档的进度，并读回实际存档。单步调用沿用原保存流程。存档后读回实际完成结果。命令不改变倍速。遇到拒绝、结果不明、受保护对象或真实相关故障时按原权限处理，不重发未定请求。对获准的已发送步骤照常回读，只有实际读回成功才计成品。

体检继续记录。已批独立步骤按真实接路、依赖、影响及相关停手条件办理。保护对象、适用 TIA、原生预演、原路与成品接续回读、滚动槽及工单锁继续生效。没有原生预演支持的按原适用范围标人工接管。持锁、基准保存、预演、发送、回读和另存会各自生成记录。

`PHASE_PARTIAL` 可能表示点名步骤已完成而本期还有其他事项。`ALREADY_COMPLETE` 表示工单已有完成记录。遇拒绝保留响应和工程状态，`sent=0` 不能单独证明没有请求发出。例如旧执行器可以把正式放置的 `409 would_demolish` 记为零。回执在 `logs/release-tools/z3/`；步骤状态和发送历史由原工单保管。修路涉及自动拆除且授权只允许一次实体写请求时，旧执行器的内部拆除重试不适用，按原工单权限处理。
