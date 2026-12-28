# Placemaker 2.0.5 离线建筑体块与预览

SeaRoc Next 可调用用户本地的 Placemaker 发布包生成建筑体块和 PNG。输出可用于西门、临港、东山的建筑风貌对照。样片由 Placemaker 原生生成器运算，不是已批准的现场建筑或可用于进场的资产包。

## 使用方法

需有本机 Node 24 和完整解包的官方 Placemaker 2.0.5，其中根目录含 `Generator/`。已用本机 Node 24.16.0 实测。无需 npm、编译、模组安装或游戏连接。

```powershell
python scripts/next_placemaker.py --package-root PATH_TO_PLACEMAKER_2_0_5 --demo --out OUTPUT_DIRECTORY
python scripts/next_placemaker.py --package-root PATH_TO_PLACEMAKER_2_0_5 --input REQUEST.json --out OUTPUT_DIRECTORY
```

`--out` 指向供应商包外、尚不存在的目录，父目录应已存在。演示输出西门临街商住楼 `west-gate-street`、临港砖楼 `waterfront-block` 和东山排屋 `east-hill-row`。显式输入输出同样结构、前缀为 `concept`。每件保留请求 JSON、原始体块 JSON 和 PNG，并在 `gallery.json` 写入尺寸、体块数和逐文件 SHA-256。体块耗时 `ms` 来自供应商程序，重复运行可能变化。PNG 通过尺寸、分块完整性和 CRC 检查。

## 自定义请求

```json
{
  "plot": {
    "form": "rowhouse",
    "width": 24,
    "depth": 12,
    "floors": 3,
    "sides": ["street", "party", "open", "party"],
    "use": "residential"
  },
  "style": "london-terrace",
  "seed": 7,
  "view": {"width": 768, "height": 576, "azimuth": 35, "elevation": 30, "level": 0}
}
```

`plot.sides` 的顺序是前、右、后、左。建筑本地坐标为米，`Y` 为竖轴，前面朝 `+Z`。体块 `h` 是相对建筑基面的顶部高度。体块是快速布置估计，PNG 则来自网格和材质渲染，屋顶与立面细部的几何不直接用于现场净空计算。

支持低层 `rowhouse`、`house`、`smallblock`、`shophouse` 和 `tower`、`slab`。风格取确切的随包目录 ID。建筑、分辨率和楼层有离线运行范围，超出时明确报错。输入仅接受正文所列字段，以及低层可选的 `plot.floorHeight`、`plot.roof`。

## 可复核边界

工具校验随包运行文件的发布字节及 SHA-256，将已验证的文件临时复制到干净目录，只调用 `--massing` 和 `--preview`。CLI 以 shell 外的独立参数传固定入口与 Base64 JSON，剥离 Node 环境注入。Node 以只读文件权限运行，供应商包保持原样。

工具输出请求、图纸和量体。现场用途、地块、道路、坡度、预制件许可和批准仍按 SeaRoc 原规划流程处理。工程台账、桥和游戏均不依赖该脚本。

入口依据是官方发布包随附的 `Generator/README.md`、`build.js`、`massing.js` 和 `lib/render.js`。[Placemaker 官方发布页](https://mods.paradoxplaza.com/mods/163638/Windows)
