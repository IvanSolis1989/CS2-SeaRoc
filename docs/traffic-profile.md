# 同一游戏资料目录的三份交通存档

用已经保存的一份原生 /game/saves 完整回执生成实验桥配置候选。该工具只读 JSON 并输出到标准输出。它不启动游戏、不保存或载入档案，也不写入 Mods 或游戏资料目录。

~~~powershell
python scripts/traffic_profile.py --saves "D:\review\native-game-saves.json"
~~~

成功返回可供核对的七字段 JSON。失败返回退出码 2，原因在标准错误，标准输出为空。需要保存候选时，可把成功输出保存在隔离评审目录。

| 配置字段 | 来源 |
| --- | --- |
| schema、mode | 2、same_root_three_saves_v1 |
| userDataPath | 同份回执中由桥确认的实际游戏资料目录，要求 userDataPathVerified=true |
| citySessionGuid | 三档共有的原生 sessionGuid，且三档城市为特拉普 |
| formalSaveGuid | 特拉普-正式保留的原生 checkpointGuid |
| testSaveGuid | 特拉普-交通测试的原生 checkpointGuid |
| recoverySaveGuid | 特拉普-备用恢复的原生 checkpointGuid |

三档分别按游戏内“另存为”得到，留在同一 Windows 用户和同一游戏资料目录。固定显示名各须在回执中唯一，三档均须显式 local=true、valid=true、autoSave=false，原生存档 GUID 必须非零且不同。检查全清单中已知的原生 GUID，另一名称或云档如共用同一 GUID 也会拒绝。无关旧档缺少原生 GUID 可保留。三份指定档的 id 或名称不能代替原生 checkpointGuid。默认槽位摘要、隐藏条目、同名重号、缺档、未知根或城市身份都不产出候选。

候选只绑定该份回执的存档身份，不能证明当前存档已载入，不能代替实验授权、工单锁、预演或施工回执。实际激活前，桥仍按运行时本地存档清单和当前原生载入身份判定。正式保留与备用恢复不授予交通实验写权限。
