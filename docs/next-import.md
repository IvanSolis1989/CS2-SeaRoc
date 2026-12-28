# SeaRoc Next 离线导入

导入 Carto 空间要素和 InfoLoom 3 就业 CSV，输出 SeaRoc Next 可读取的 JSON。输出标为 **OFFLINE_REFERENCE_ONLY**。来源文件、导出日期、单位和缺项分别记录，无法凭同一城市名或同一天认定同一存档、同一原生帧，也无需连接游戏。

## 使用

    python scripts/next_import.py --carto D:/Exports/Carto --infoloom D:/Exports/InfoLoomTwo --output D:/Exports/next-import.json
    python scripts/searoc_next.py --out D:/Exports/next --import-result D:/Exports/next-import.json

每个输入选项可重复，可传单个文件或目录。导出中途、GIS 正在编辑文件时，使用保存完成后的副本。输出路径须为新文件，省略时输出到标准输出。若外部原件有可靠日期，用 --carto-date 登记。InfoLoom 的城市或区级作用域可用 --infoloom-scope city 或 --infoloom-scope district:东山 声明。一次只为同一已知作用域声明。如输入作用域不同，保持未核状态或分次导入。

InfoLoom CSV 和标准 WGS84 GeoJSON 只需 Python。坐标投影使用 pyproj。GeoPackage 矢量层另需 pyogrio、Shapely 2，建议仅安装在单独的 GIS 环境。

    python -m pip install pyproj pyogrio "shapely>=2"

GeoJSON 支持带 UTF-8 BOM 的 .json 或 .geojson FeatureCollection。目录扫描识别 Carto 的 Network、旧 Net、Route、Building、Area、Zoning 和 POI 文件名，GIS 重命名的 .json 可明确传入。GeoPackage 按矢量层读取，保留属性、孔洞、多部件、原 FID 和可见的高程，不导入瓦片及栅格。可用真 GeoPackage 验证由 GIS 转存的 Carto 矢量要素。Carto 上游不同提交和文档对 GeoPackage 的导出支持描述不一致，使用时确认已有文件和图层。

## 配准和坐标

- 默认将有坐标系的要素输出到 OGC:CRS84 的经度、纬度顺序。标准 GeoJSON 未声明 CRS 时使用 RFC 7946 约定，记录为未核默认。Carto 关闭投影也可能写无 CRS 的 .json。有明确关闭投影和轴向依据时，使用 game_local。未知轴向或无法解释的经纬度不配准。
- 如果文件明确使用自定义投影或 GIS 转存后缺少 CRS，而操作者持有可核定义，可提供 geospatial 模式与 source_crs，例如 {"mode":"geospatial","source_crs":"EPSG:32651"}。与文件内明确 CRS 冲突即拒绝。
- 对 CS2 局部配准，将至少三个不重复且不共线、可辨识的控制点分别记录为工作投影 [easting,northing] 和游戏 [x,z]。working_crs 需为米制投影，例如对应的 UTM 或自定义横轴墨卡托。先将原始水平坐标转换到工作投影，再进行平移、旋转和统一比例拟合。操作者明确两套轴的同手性或反手性。每点残差和最大／均方根误差均写入结果，高于声明的 max_error_m 即拒绝。误差是这些控制点的校核值，建议在需决策的街区另保留复核点。
- 未投影 Carto 已明确记录本地轴时用 {"mode":"game_local","source_vertical_axis":"game_z"} 或 opposite_game_z。如果文件已经声明地理 CRS，拒绝把它当作米。

控制点文件示意。下列数值仅用于演示输入结构，须替换成同一份导出与参考图中实测坐标和任务认可的误差。

    {
      "mode": "control_points",
      "working_crs": "EPSG:32631",
      "orientation": "opposite_handedness",
      "max_error_m": 0.5,
      "anchors": [
        {"source": [500000, 0], "game": [10, 20]},
        {"source": [500000, 100], "game": [10, -80]},
        {"source": [500100, 0], "game": [110, 20]}
      ]
    }

    python scripts/next_import.py --carto D:/Exports/Carto --registration D:/Exports/anchors.json --output D:/Exports/next-local.json

已配准的坐标为本地 [x,z] 米，有源顶点高程时保留第三量。features 使用 GeoJSON Feature 的形状，本地坐标结果供项目内部读入，和经纬度形式不能直接混用。顶点高程随来源保留，未换算基准面，缺失时不由水平坐标补造。Carto 网络 Form 对应平面、高架、隧道。缺字段或未知枚举标 unknown，绝对高程或相交外观不用于推断道路连接和相对层位。

## 就业数据

| 文件 | 可用口径 |
| --- | --- |
| workforce CSV | 教育分档及 Totals 行的人数、已就业、失业、外出就业和原生失业率百分值。源失业率保留导出值，其统计口径可与 Unemployed 列直接相除不同。 |
| workplaces CSV | 0–4 教育分档、-1 岗位总计和 -2 用工单位数。保留岗位、员工、空岗和通勤人数。单位数与岗位数不相加。 |
| demographics CSV | 只取明确的 totals/Workers 人数。年龄、五年、十年和生命周期行可能重复覆盖同一群体。 |

空白数字、缺列、缺总计和缺作用域都保留空值或缺项。支持导出器将失业率写成小数逗号且未加引号的正常格式。时间戳文件名保留城市文本及采样时间文本，导出器可能使用游戏时间或本机回退值，又可能只写固定文件名。文件名和磁盘修改时间不能作为独立原生帧。多个文件逐份展示，岗位与失业也不跨文件求差或拼接成同一时点。

## 复核

    python -m unittest scripts.tests.test_next_import -v

复核基于项目现有 Carto 地图来源限制、Carto Wiki 和实际公开样例、InfoLoom 3 导出代码及其两套系统的汇总定义。转换及二进制包读取复用成熟库，项目实现输入解释、来源记录和控制点配准。已有工程的地图来源约束见 [旧地图来源回归](../scripts/tests/test_carto_map_provenance.py)。[Carto Wiki](https://github.com/taipei-native/Carto/wiki) · [Carto GeoJSON 写出源](https://github.com/taipei-native/Carto/blob/3e021ccf74ac57b5cd8497346ae3292e07052a26/IO/GeoJson.cs) · [实际 Carto 小型导出样例](https://github.com/HamsterPark/cs2-carto-citymap/tree/main/tests/fixtures/carto-mini) · [InfoLoom 导出源](https://github.com/bruceyboy24804/InfoLoom/blob/master/InfoLoom/Exporter/DataExporter.cs) · [劳动力系统](https://github.com/bruceyboy24804/InfoLoom/blob/master/InfoLoom/Systems/WorkforceData/WorkforceSystem.cs) · [岗位系统](https://github.com/bruceyboy24804/InfoLoom/blob/master/InfoLoom/Systems/WorkplacesData/WorkplacesSystem.cs)
