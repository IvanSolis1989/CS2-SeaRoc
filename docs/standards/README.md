# 标准规范与设计导则完整原文索引（docs/standards）

> 状态：**30 份旧摘要在前期已全部删除，本目录只保留完整原文（本地 PDF/HTML/TXT）、官方对照件、来源清单、OCR/HTML 图表派生结果（本地）与索引/规则/阅读笔记。**
> 完整原文文件体积大且版权归原权利人，按 `.gitignore` 仅本地保存、不推送到 GitHub；Git 跟踪本 README、`sources.json`、`COLLATION_RULES.md`、`CS2_CONVERSION_MAP.md`、`TAXONOMY_REVIEW.md`、`READING_LEDGER.json`、阅读笔记与工具脚本。
> 来源、URL、字节数、SHA-256、页数/章节、完整性证据、OCR 统计与缺口说明见 `docs/standards/sources.json`；扫描 PDF OCR 与 HTML 图表转写规则见 `docs/standards/COLLATION_RULES.md`。

## 完整性总览

- 主清单 84 项：完整原文 73 项 + 既有完整 4 项；缺口 5 项（HCM 7 完整手册为付费版权缺口，仅存官方免费 HCM 7.1 替换章节 13/14/27/28 部分原文；另有 TD/T 1063、MH/T 5037、TB 10098、GA/T 527 未取得合法完整本）、可选缺口 1 项（GB 5768.2-2022 未下载 349MB 完整本）、已废止替代说明 1 项（GB 5768.3-2009 → 2025 已归档）。
- 官方对照/补充 PDF 3 份（住建部公开正文/局部修订等）。
- **扫描 PDF 旋转对齐/纠偏/精细 OCR：37 份完成并通过 `scripts/archive_ocr.py verify`（逐页轴转/拼版拆分/deskew/置信度/页覆盖/标准号核验）；结果本地在 `docs/standards/_ocr/`。**
- **HTML 内嵌/外链图片：5 份 HTML 共 231 张图片已提取并 OCR（含 GB51143 外链 40 张）；关键表格经多模态逐格核对写入 `assets_manifest.json` 的 `verified_transcription`；本地在 `docs/standards/_html_assets/`。**
- **OCR 独立视觉抽查（本地 `_ocr/spot_check_report.json`）**：13 个指定页 3 页完全一致、9 页部分一致（正文骨架与多数关键值可用）、1 页不一致（CJJ37-2016 p18 表4.2.3 数值/符号错）；补充抽查 GB50180 p15 表4.0.4 亦发现 OCR 漏列（原图核实值为十分钟最小宽度 50 m、五分钟最小规模 0.4 hm²，注意报告文字中“0.3”系误读）；这些页的表格/公式不得直接写入手册，关键值均回原图/已验证转写核对。
- 全本阅读台账与概念/转换笔记：`READING_LEDGER.json` 已登记 80 条非缺口标准条目 + 65 篇论文的全文阅读笔记（100% 覆盖笔记见 `reading-notes/`、`docs/papers/reading-notes/`）；CS2 转换卡：`CS2_CONVERSION_MAP.md`；手册已于 2026-12-20 经独立红队复核 P0=0/P1=0 与人类市长验收批准封板为 `AUDITED / 已封板`。
- **CS2 适配铁律**：手册只写 CS2 真实模拟机制/字段与概念；不模拟工程细节不进入手册；所有标准/论文数据先转换为 CS2 游戏内机制/字段/阈值或标注参考/排除。

## 中国标准、规程与法规（CJJ、GB、GB/T、TD、HJ、MH、JTS、TB、LB、建标等）

| 标准/文件 | 题名 | 状态 | 本地完整原文 | 格式·页 | SHA-256 前12 |
|---|---|---|---|---|---|
| CJJ 129-2009 | 城市快速路设计规程 | 完整 | `CJJ129-2009_城市快速路设计规程.pdf` | PDF·38 | `b4b5dd3e6162` |
| CJJ 152-2010 | 城市道路交叉口设计规程 | 完整 | `CJJ152-2010_城市道路交叉口设计规程.pdf` | PDF·127 | `3b9a322e2b48` |
| CJJ 193-2012 | 城市道路路线设计规范 | 完整 | `CJJ193-2012_城市道路路线设计规范.pdf` | PDF·117 | `de9d21040882` |
| CJJ 221-2015 | 城市地下道路工程设计规范 | 完整 | `CJJ221-2015_城市地下道路工程设计规范.pdf` | PDF·122 | `39281c575ca1` |
| CJJ/T 141-2010 | 建设项目交通影响评价技术标准 | 完整 | `CJJT141-2010_建设项目交通影响评价技术标准.pdf` | PDF·54 | `eeea3e41ebfa` |
| GB 50137-2011 | 城市用地分类与规划建设用地标准 | 完整 | `GB50137-2011_城市用地分类与规划建设用地标准.pdf` | PDF·34 | `4bd011a8c0c0` |
| GB 50180-2018 | 城市居住区规划设计标准 | 完整 | `GB50180-2018_城市居住区规划设计标准.pdf` | PDF·43 | `78c0b54c96b5` |
| GB/T 36670-2018 | 城市道路交通组织设计规范 | 完整 | `GBT36670-2018_城市道路交通组织设计规范.pdf` | PDF·20 | `ccda2cc133be` |
| GB/T 51328-2018 | 城市综合交通体系规划标准 | 完整 | `GBT51328-2018_城市综合交通体系规划标准.pdf` | PDF·62 | `e174c3a9f880` |
| GB 3096-2008 | 声环境质量标准 | 完整 | `GB3096-2008_声环境质量标准.pdf` | PDF·15 | `59bac5c26c78` |
| GB 50157-2013 | 地铁设计规范 | 完整 | `GB50157-2013_地铁设计规范.pdf` | PDF·643 | `506b02139965` |
| GB 55033-2022 | 城市轨道交通工程项目规范 | 完整 | `GB55033-2022_城市轨道交通工程项目规范.pdf` | PDF·97 | `3fcc222b774b` |
| GB 50282-2016 | 城市给水工程规划规范 | 完整 | `GB50282-2016_城市给水工程规划规范.pdf` | PDF·48 | `baa59b6fb766` |
| GB 50318-2017 | 城市排水工程规划规范 | 完整 | `GB50318-2017_城市排水工程规划规范.pdf` | PDF·60 | `bbe525b2c603` |
| GB 50647-2011 | 城市道路交叉口规划规范 | 完整 | `GB50647-2011_城市道路交叉口规划规范.pdf` | PDF·154 | `4afeca498b56` |
| GB 51080-2015 | 城市消防规划规范 | 完整 | `GB51080-2015_城市消防规划规范.pdf` | PDF·37 | `760131680f17` |
| GB/T 33171-2016 | 城市交通运行状况评价规范 | 完整 | `GBT33171-2016_城市交通运行状况评价规范.pdf` | PDF·15 | `d3d260e07bbe` |
| GB/T 50293-2014 | 城市电力规划规范 | 完整 | `GBT50293-2014_城市电力规划规范.pdf` | PDF·61 | `f61a8f863047` |
| GB/T 50337-2018 | 城市环境卫生设施规划标准 | 完整 | `GBT50337-2018_城市环境卫生设施规划标准.pdf` | PDF·53 | `708f7f2800e2` |
| GB/T 50546-2018 | 城市轨道交通线网规划标准 | 完整 | `GBT50546-2018_城市轨道交通线网规划标准.pdf` | PDF·82 | `3e432235c981` |
| GB/T 51149-2016 | 城市停车规划规范 | 完整 | `GBT51149-2016_城市停车规划规范.pdf` | PDF·44 | `d5924a5bc6b3` |
| GB/T 51263-2017 | 轻轨交通设计标准 | 完整 | `GBT51263-2017_轻轨交通设计标准.html` | HTML·— | `dc98f9a3d21a` |
| GB/T 51327-2018 | 城市综合防灾规划标准 | 完整 | `GBT51327-2018_城市综合防灾规划标准.html` | HTML·— | `e830699de719` |
| GB/T 51346-2019 | 城市绿地规划标准 | 完整 | `GBT51346-2019_城市绿地规划标准.html` | HTML·— | `04217b50d074` |
| GB/T 51439-2021 | 城市步行和自行车交通系统规划标准 | 完整 | `GBT51439-2021_城市步行和自行车交通系统规划标准.pdf` | PDF·66 | `89fea0581c47` |
| CJJ 37-2012 | 城市道路工程设计规范（2016电子版） | 既有完整 | `CJJ37-2012_2016_城市道路工程设计规范.pdf` | PDF·75 | `8c87ef0bf2e5` |
| CJJ 37-2012 | 城市道路工程设计规范（2012原版文本） | 既有完整 | `CJJ37-2012_城市道路工程设计规范_2012原版文本.pdf` | PDF·118 | `9399c9245021` |
| GB 55011-2021 | 城市道路交通工程项目规范 | 完整 | `GB55011-2021_城市道路交通工程项目规范.pdf` | PDF·34 | `4329faf0f6c5` |
| GB 55026-2022 | 城市给水工程项目规范 | 完整 | `GB55026-2022_城市给水工程项目规范.pdf` | PDF·22 | `f15f0f24e5cb` |
| GB 55027-2022 | 城乡排水工程项目规范 | 完整 | `GB55027-2022_城乡排水工程项目规范.pdf` | PDF·20 | `60bfe78380e9` |
| GB 55014-2021 | 园林绿化工程项目规范 | 完整 | `GB55014-2021_园林绿化工程项目规范.pdf` | PDF·23 | `03a03e335a40` |
| GB 55012-2021 | 生活垃圾处理处置工程项目规范 | 完整 | `GB55012-2021_生活垃圾处理处置工程项目规范.pdf` | PDF·27 | `6d055e3d8653` |
| GB 55013-2021 | 市容环卫工程项目规范 | 完整 | `GB55013-2021_市容环卫工程项目规范.pdf` | PDF·23 | `eb59eb36ba70` |
| TD/T 1063-2021 | 国土空间规划城市体检评估规程 | ⚠ 缺口 | `—` | PDF·— | `—` |
| TD/T 1065-2021 | 国土空间规划城市设计指南 | 完整 | `TDT1065-2021_国土空间规划城市设计指南.pdf` | PDF·13 | `082128f0335a` |
| 自然资发〔2023〕234号 | 国土空间调查、规划、用途管制用地用海分类指南 | 完整 | `自然资发2023-234号_国土空间调查规划用途管制用地用海分类指南.pdf` | PDF·32 | `032dc5269617` |
| CJJ/T 85-2017 | 城市绿地分类标准 | 完整 | `CJJT85-2017_城市绿地分类标准.pdf` | PDF·34 | `b2a25160122a` |
| GB/T 51150-2016 | 城市轨道交通客流预测规范 | 完整 | `GBT51150-2016_城市轨道交通客流预测规范.pdf` | PDF·46 | `b75143aa73ad` |
| CJJ/T 114-2007 | 城市公共交通分类标准 | 完整 | `CJJT114-2007_城市公共交通分类标准.pdf` | PDF·29 | `183259688330` |
| CJJ 27-2012 | 环境卫生设施设置标准 | 完整 | `CJJ27-2012_环境卫生设施设置标准.pdf` | PDF·48 | `5e9f0788e4ae` |
| GB/T 21334-2017 | 物流园区分类与规划基本要求 | 完整 | `GBT21334-2017_物流园区分类与规划基本要求.pdf` | PDF·6 | `875336aa6b1e` |
| GB/T 51402-2021 | 城市客运交通枢纽设计标准 | 完整 | `GBT51402-2021_城市客运交通枢纽设计标准.html` | HTML·— | `de73885bfaa5` |
| CJJ/T 15-2011 | 城市道路公共交通站、场、厂工程设计规范 | 完整 | `CJJT15-2011_城市道路公共交通站场厂工程设计规范.pdf` | PDF·68 | `c573a1040345` |
| GB 51192-2016 | 公园设计规范 | 完整 | `GB51192-2016_公园设计规范.pdf` | PDF·92 | `b91f2e8649d5` |
| GB 51157-2016 | 物流建筑设计规范 | 完整 | `GB51157-2016_物流建筑设计规范.pdf` | PDF·145 | `ff3f93a6c013` |
| CJJ 136-2010 | 快速公共汽车交通系统设计规范 | 完整 | `CJJ136-2010_快速公共汽车交通系统设计规范.pdf` | PDF·75 | `344bd545fe3e` |
| GB/T 18971-2025 | 旅游规划通则 General principles for tourism planning | 完整 | `GBT18971-2025_旅游规划通则.pdf` | PDF·15 | `054b6b9ab055` |
| LB/T 034-2014 | 景区最大承载量核定导则（文化和旅游部公开页名：景区最大承载量核定工作导则） | 完整 | `LBT034-2014_景区最大承载量核定导则.pdf` | PDF·12 | `eaa123bb873a` |
| 工业项目建设用地控制指标（2023） | 自然资源部关于发布《工业项目建设用地控制指标》的通知（2023-05-11）及附件《工业项目 | 完整 | `工业项目建设用地控制指标_2023.pdf` | PDF·25 | `86b5c1a1c51c` |
| HJ 131-2021 | 规划环境影响评价技术导则 产业园区（代替 HJ/T 131—2003） | 完整 | `HJ131-2021_规划环境影响评价技术导则_产业园区.pdf` | PDF·15 | `85b041b5ae17` |
| 建标 152-2017 | 城市消防站建设标准（建标 152-2017，2017-09-01施行，原建标[2011]11 | 完整 | `建标152-2017_城市消防站建设标准.pdf` | PDF·77 | `ac7760d42e0c` |
| 建标 130-2010 | 公安机关业务技术用房建设标准（建标 130-2010，2010-10-01施行） | 完整 | `建标130-2010_公安机关业务技术用房建设标准.pdf` | PDF·22 | `c07b2e015037` |
| GB 51143-2015（2021年版） | 防灾避难场所设计规范 GB 51143-2015（2021年版）全文（含条文说明，含2021 | 完整 | `GB51143-2015_2021年版_防灾避难场所设计规范_全文.html` | HTML·39 | `08fe85468a14` |
| GB 51143-2015（2021局部修订） | 防灾避难场所设计规范 GB 51143-2015 局部修订条文（2021年版，住建部公告20 | 完整 | `GB51143-2015_2021局部修订_住建部公告附件.pdf` | PDF·9 | `f835476f9b77` |
| MH/T 5002-2020 | 运输机场总体规划规范 | 完整 | `MHT5002-2020_运输机场总体规划规范.pdf` | PDF·104 | `bac88550f919` |
| MH 5001-2021 | 民用机场飞行区技术标准（MH 5001-2021基准版） | 完整 | `MH5001-2021_民用机场飞行区技术标准.pdf` | PDF·281 | `d16892bd2248` |
| HJ 87-2023 | 环境影响评价技术导则 民用机场建设工程 | 完整 | `HJ87-2023_环境影响评价技术导则_民用机场建设工程.pdf` | PDF·43 | `f4ca53e80f20` |
| JTS 165-2025 | 海港总体设计规范 | 完整 | `JTS165-2025_海港总体设计规范.pdf` | PDF·318 | `652b94f98777` |
| JTS 166-2020 | 河港总体设计规范 | 完整 | `JTS166-2020_河港总体设计规范.pdf` | PDF·160 | `1bd0e2f58a31` |
| JTS 181-2016 | 航道工程设计规范 | 完整 | `JTS181-2016_航道工程设计规范.pdf` | PDF·112 | `45dbdd5d07e7` |
| GB 50139-2014 | 内河通航标准 | 完整 | `GB50139-2014_内河通航标准.pdf` | PDF·65 | `96957c390e22` |
| TB 10099-2017 | 铁路车站及枢纽设计规范 | 完整 | `TB10099-2017_铁路车站及枢纽设计规范.pdf` | PDF·429 | `effedb2cac59` |
| MH/T 5037-2019 | 民用运输机场选址规范 | ⚠ 缺口 | `—` | PDF·— | `—` |
| TB 10098-2017 | 铁路线路设计规范 | ⚠ 缺口 | `—` | PDF·— | `—` |
| GB 14886-2016 | 道路交通信号灯设置与安装规范 Specifications for road traffic | 完整 | `GB14886-2016_道路交通信号灯设置与安装规范.pdf` | PDF·58 | `21255b716535` |
| GB 5768.3-2025 | 道路交通标志和标线 第3部分：道路交通标线 Traffic signs and markin | 完整 | `GB5768.3-2025_道路交通标志和标线_第3部分_道路交通标线.pdf` | PDF·123 | `687ed0f61506` |
| GB 5768.5-2017 | 道路交通标志和标线 第5部分：限制速度 Road traffic signs and mar | 完整 | `GB5768.5-2017_道路交通标志和标线_第5部分_限制速度.pdf` | PDF·14 | `131f6cd1834d` |
| GB 5768.7-2018 | 道路交通标志和标线 第7部分：非机动车和行人 Road traffic signs and  | 完整 | `GB5768.7-2018_道路交通标志和标线_第7部分_非机动车和行人.pdf` | PDF·17 | `788f963790ec` |
| GB 5768.8-2018 | 道路交通标志和标线 第8部分：学校区域 Road traffic signs and mar | 完整 | `GB5768.8-2018_道路交通标志和标线_第8部分_学校区域.pdf` | PDF·7 | `4e2d77060a0c` |
| GA/T 527 系列 |  | ⚠ 缺口 | `—` | ·— | `—` |
| GB 5768.2-2022 |  | 缺口(可选) | `—` | ·— | `—` |
| GB 5768.3-2009 |  | excluded_superseded | `—` | ·— | `—` |

## 国际导则/手册/官方文献（FHWA、NACTO、ITDP、NCHRP、HCM）

| 标准/文件 | 题名 | 状态 | 本地完整原文 | 格式·页 | SHA-256 前12 |
|---|---|---|---|---|---|
| TRB HCM 7th Edition (HCM7) | Highway Capacity Manual, 7th Edition: A Guide  | ⚠ 缺口 | `HCM_Edition_7.1_Nov2025_Replacement_Chapters_13_14_27_28_NAP.pdf` | PDF·153 | `e96dcb526e95` |
| ITDP TOD Standard 3.0 (3rd ed., 2017) | TOD Standard, 3rd Edition (TOD Standard 3.0) | 完整 | `ITDP_TOD_Standard_3.0_2017_EN.pdf` | PDF·120 | `0f37e34d342f` |
| NACTO Transit Street Design Guide | Transit Street Design Guide (NACTO, Official W | 完整 | `NACTO_Transit_Street_Design_Guide_Official_Web_FullText.txt` | TXT·122 | `25ecc208842e` |
| NACTO Urban Street Design Guide | Urban Street Design Guide (NACTO, Official Web | 完整 | `NACTO_Urban_Street_Design_Guide_Official_Web_FullText.txt` | TXT·89 | `b30d345375c2` |
| FHWA-OP-04-003 | Freeway Management and Operations Handbook (Se | 完整 | `FHWA_Freeway_Management_and_Operations_Handbook_2003_FHWA-OP-04-003.pdf` | PDF·565 | `ae7d3743d04a` |
| FHWA-HOP-06-001 | Ramp Management and Control Handbook (January  | 完整 | `FHWA_Ramp_Management_and_Control_Handbook_2006_FHWA-HOP-06-001.pdf` | PDF·342 | `0621e28560a2` |
| FHWA-SA-10-002 | Access Management in the Vicinity of Intersect | 既有完整 | `FHWA_Access_Management_in_the_Vicinity_of_Intersections_FHWA-SA-10-002.pdf` | PDF·20 | `9695a77799fb` |
| FHWA Highway Functional Classification (2023 Edition) | Highway Functional Classification: Concepts, C | 既有完整 | `FHWA_Highway_Functional_Classification.pdf` | PDF·69 | `904bf279b10d` |
| FHWA MUTCD 11th Edition (December 2023) | Manual on Uniform Traffic Control Devices for  | 完整 | `FHWA_MUTCD_11th_Edition_Dec2023.pdf` | PDF·1161 | `a3fd296d8fe2` |
| FHWA-HOP-08-024 | Traffic Signal Timing Manual | 完整 | `FHWA_Traffic_Signal_Timing_Manual_FHWA-HOP-08-024_2008.pdf` | PDF·274 | `675df7afec87` |
| FHWA-HRT-04-091 | Signalized Intersections: Informational Guide | 完整 | `FHWA_Signalized_Intersections_Informational_Guide_FHWA-HRT-04-091_2004.pdf` | PDF·372 | `ef69d6fae007` |
| NCHRP Report 672 | Roundabouts: An Informational Guide, Second Ed | 完整 | `NCHRP_Report_672_Roundabouts_Informational_Guide_2nd_Ed_2010.pdf` | PDF·407 | `b4f129270274` |

## 缺口/未取得完整本（诚实披露，不用摘要或盗版冒充）

| 标准/文件 | 题名/说明 | 状态 |
|---|---|---|
| TRB HCM 7th Edition (HCM7) | Highway Capacity Manual, 7th Edition: A Guide for Multimodal Mobility Analysis（完整手册 GAP；仅附官方公开 HCM Edition 7.1 替换章节 13/14/27/28 部分原文） | gap |
| TD/T 1063-2021 | 国土空间规划城市体检评估规程 | gap |
| MH/T 5037-2019 | 民用运输机场选址规范 | gap |
| TB 10098-2017 | 铁路线路设计规范 | gap |
| GA/T 527 系列 | 已核实现行部分与年份，但未找到任何合法免费完整本，故未收录（不伪造、不以部分预览冒充完整本）。 | gap |
| GB 5768.2-2022 | 可选部分未纳入本轮（为控制在6–10份核心规范并避免349 MB超大文件）；现行状态已核验。 | gap_optional |

## HTML 图表转换结果（本地）

| HTML 标准 | 图片数 | 视觉逐格复核（关键表） |
|---|---:|---|
| GB51143-2015_2021年版_防灾避难场所设计规范_全文 | 40 | 3 张已完成 verified_transcription（其余为公式/工程图/重复图等 OCR 已归档，关键表另行复核） |
| GBT51263-2017_轻轨交通设计标准 | 52 | 1 张已完成 verified_transcription（其余为公式/工程图/重复图等 OCR 已归档，关键表另行复核） |
| GBT51327-2018_城市综合防灾规划标准 | 25 | 5 张已完成 verified_transcription（其余为公式/工程图/重复图等 OCR 已归档，关键表另行复核） |
| GBT51346-2019_城市绿地规划标准 | 23 | 4 张已完成 verified_transcription（其余为公式/工程图/重复图等 OCR 已归档，关键表另行复核） |
| GBT51402-2021_城市客运交通枢纽设计标准 | 91 | 3 张已完成 verified_transcription（其余为公式/工程图/重复图等 OCR 已归档，关键表另行复核） |

## 官方对照/补充件

| 标准 | 本地对照 PDF | 页数 | SHA-256 前12 | 说明 |
|---|---|---:|---|---|
| GB/T 51327-2018 | `GBT51327-2018_城市综合防灾规划标准_住建部公开正文.pdf` | 62 | `998b853793ed` | 住建设部公开正文PDF（不含封面/条文说明），作为完整HTML条的官方对照件。 |
| GB/T 51346-2019 | `GBT51346-2019_城市绿地规划标准_住建部公开正文.pdf` | 33 | `f0d80e4356be` | 住建设部公开正文PDF（不含封面/条文说明），作为完整HTML条的官方对照件。 |
| GB/T 51402-2021 | `GBT51402-2021_城市客运交通枢纽设计标准_住建部公开正文.pdf` | 59 | `a0ac14eef0dc` | 住建部/官方公开对照件（主条目为完整 HTML 或官方局部修订附件）。 |

## 复验命令

```powershell
python scripts/fetch_standards.py verify
python scripts/archive_ocr.py scan
python scripts/archive_ocr.py verify-all
python scripts/archive_extract.py --verify
```

- 重新克隆后本地完整原文不会随 Git 下来；需按 `sources.json` 的来源页/URL 重新取得完整原文并放回 `docs/standards/`，再运行 verify；HCM 7 完整手册缺口需合法购买/机构授权，不能从盗版渠道补齐。
