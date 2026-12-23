# 标准规范与设计导则完整原文索引（docs/standards）

> 状态：**30 份旧摘要在前期已全部删除，本目录只保留完整原文（本地 PDF/HTML/TXT）、官方对照件、来源清单、OCR/HTML 图表派生结果（本地）与索引/规则/阅读笔记。**
> 完整原文文件体积大且版权归原权利人，按 `.gitignore` 仅本地保存、不推送到 GitHub；Git 跟踪本 README、`sources.json`、`COLLATION_RULES.md`、`CS2_CONVERSION_MAP.md`、`TAXONOMY_REVIEW.md`、`READING_LEDGER.json`、阅读笔记与工具脚本。
> 来源、URL、字节数、SHA-256、页数/章节、完整性证据、OCR 统计与缺口说明见 `docs/standards/sources.json`；扫描 PDF OCR 与 HTML 图表转写规则见 `docs/standards/COLLATION_RULES.md`。

## 完整性总览

- 主清单 179 项：有完整原文 157 项，缺口 20 项（逐条原因见下表），已被新版代替、不再追的 2 项。2026-12-23 补入法规、标准和指南 79 份，并把 GB 5768.2-2022 从可选缺口转为已收。
- 官方对照/补充 PDF 3 份（住建部公开正文/局部修订等）。
- **扫描 PDF 旋转对齐/纠偏/精细 OCR：47 份完成（含 3 篇论文）并通过 `scripts/archive_ocr.py verify`（逐页轴转/拼版拆分/deskew/置信度/页覆盖/标准号核验）；结果本地在 `docs/standards/_ocr/`。**
- **HTML 内嵌/外链图片：5 份 HTML 共 231 张图片已提取并 OCR（含 GB51143 外链 40 张）；关键表格经多模态逐格核对写入 `assets_manifest.json` 的 `verified_transcription`；本地在 `docs/standards/_html_assets/`。**
- **OCR 独立视觉抽查（本地 `_ocr/spot_check_report.json`）**：13 个指定页 3 页完全一致、9 页部分一致（正文骨架与多数关键值可用）、1 页不一致（CJJ37-2016 p18 表4.2.3 数值/符号错）；补充抽查 GB50180 p15 表4.0.4 亦发现 OCR 漏列（原图核实值为十分钟最小宽度 50 m、五分钟最小规模 0.4 hm²，注意报告文字中“0.3”系误读）；这些页的表格/公式不得直接写入手册，关键值均回原图/已验证转写核对。
- 阅读台账 `READING_LEDGER.json` 按章节如实登记：标准和论文合计全读 166 份、选读 124 份、扫读 15 份，每份写明占比和没有全读的章节。2026-12-20 登记的“100% 全文阅读”是编写时自报，已作废。笔记见 `reading-notes/` 与 `docs/papers/reading-notes/`，转换卡见 `CS2_CONVERSION_MAP.md`。
- **CS2 适配铁律**：手册只写 CS2 真实模拟机制/字段与概念；不模拟工程细节不进入手册；所有标准/论文数据先转换为 CS2 游戏内机制/字段/阈值或标注参考/排除。

## 中国标准、规程与法规（CJJ、GB、GB/T、TD、HJ、MH、JTS、TB、LB、建标、法律法规等）

| 标准/文件 | 题名 | 状态 | 阅读范围 | 本地原文 | 格式·页 | SHA-256 前12 |
|---|---|---|---|---|---|---|
| CJJ 129-2009 | 城市快速路设计规程 | 完整 | 全读 100% | `CJJ129-2009_城市快速路设计规程.pdf` | PDF·38 | `b4b5dd3e6162` |
| CJJ 152-2010 | 城市道路交叉口设计规程 | 完整 | 全读 90% | `CJJ152-2010_城市道路交叉口设计规程.pdf` | PDF·127 | `3b9a322e2b48` |
| CJJ 193-2012 | 城市道路路线设计规范 | 完整 | 全读 90% | `CJJ193-2012_城市道路路线设计规范.pdf` | PDF·117 | `de9d21040882` |
| CJJ 221-2015 | 城市地下道路工程设计规范 | 完整 | 选读 81% | `CJJ221-2015_城市地下道路工程设计规范.pdf` | PDF·122 | `39281c575ca1` |
| CJJ/T 141-2010 | 建设项目交通影响评价技术标准 | 完整 | 全读 100% | `CJJT141-2010_建设项目交通影响评价技术标准.pdf` | PDF·54 | `eeea3e41ebfa` |
| GB 50137-2011 | 城市用地分类与规划建设用地标准 | 完整 | 全读 100% | `GB50137-2011_城市用地分类与规划建设用地标准.pdf` | PDF·34 | `4bd011a8c0c0` |
| GB 50180-2018 | 城市居住区规划设计标准 | 完整 | 全读 100% | `GB50180-2018_城市居住区规划设计标准.pdf` | PDF·43 | `78c0b54c96b5` |
| GB/T 36670-2018 | 城市道路交通组织设计规范 | 完整 | 全读 100% | `GBT36670-2018_城市道路交通组织设计规范.pdf` | PDF·20 | `ccda2cc133be` |
| GB/T 51328-2018 | 城市综合交通体系规划标准 | 完整 | 选读 87% | `GBT51328-2018_城市综合交通体系规划标准.pdf` | PDF·62 | `e174c3a9f880` |
| GB 3096-2008 | 声环境质量标准 | 完整 | 全读 79% | `GB3096-2008_声环境质量标准.pdf` | PDF·15 | `59bac5c26c78` |
| GB 50157-2013 | 地铁设计规范 | 完整 | 选读 1% | `GB50157-2013_地铁设计规范.pdf` | PDF·643 | `506b02139965` |
| GB 55033-2022 | 城市轨道交通工程项目规范 | 完整 | 选读 3% | `GB55033-2022_城市轨道交通工程项目规范.pdf` | PDF·97 | `3fcc222b774b` |
| GB 50282-2016 | 城市给水工程规划规范 | 完整 | 全读 89% | `GB50282-2016_城市给水工程规划规范.pdf` | PDF·48 | `baa59b6fb766` |
| GB 50318-2017 | 城市排水工程规划规范 | 完整 | 全读 85% | `GB50318-2017_城市排水工程规划规范.pdf` | PDF·60 | `bbe525b2c603` |
| GB 50647-2011 | 城市道路交叉口规划规范 | 完整 | 全读 94% | `GB50647-2011_城市道路交叉口规划规范.pdf` | PDF·154 | `4afeca498b56` |
| GB 51080-2015 | 城市消防规划规范 | 完整 | 全读 89% | `GB51080-2015_城市消防规划规范.pdf` | PDF·37 | `760131680f17` |
| GB/T 33171-2016 | 城市交通运行状况评价规范 | 完整 | 全读 100% | `GBT33171-2016_城市交通运行状况评价规范.pdf` | PDF·15 | `d3d260e07bbe` |
| GB/T 50293-2014 | 城市电力规划规范 | 完整 | 全读 93% | `GBT50293-2014_城市电力规划规范.pdf` | PDF·61 | `f61a8f863047` |
| GB/T 50337-2018 | 城市环境卫生设施规划标准 | 完整 | 全读 82% | `GBT50337-2018_城市环境卫生设施规划标准.pdf` | PDF·53 | `708f7f2800e2` |
| GB/T 50546-2018 | 城市轨道交通线网规划标准 | 完整 | 选读 21% | `GBT50546-2018_城市轨道交通线网规划标准.pdf` | PDF·82 | `3e432235c981` |
| GB/T 51149-2016 | 城市停车规划规范 | 完整 | 全读 88% | `GBT51149-2016_城市停车规划规范.pdf` | PDF·44 | `d5924a5bc6b3` |
| GB/T 51263-2017 | 轻轨交通设计标准 | 完整 | 选读 4% | `GBT51263-2017_轻轨交通设计标准.html` | HTML | `dc98f9a3d21a` |
| GB/T 51327-2018 | 城市综合防灾规划标准 | 完整 | 选读 86% | `GBT51327-2018_城市综合防灾规划标准.html` | HTML | `e830699de719` |
| GB/T 51346-2019 | 城市绿地规划标准 | 完整 | 全读 100% | `GBT51346-2019_城市绿地规划标准.html` | HTML | `04217b50d074` |
| GB/T 51439-2021 | 城市步行和自行车交通系统规划标准 | 完整 | 全读 75% | `GBT51439-2021_城市步行和自行车交通系统规划标准.pdf` | PDF·66 | `89fea0581c47` |
| CJJ 37-2012 | 城市道路工程设计规范（2016电子版） | 完整 | 选读 15% | `CJJ37-2012_2016_城市道路工程设计规范.pdf` | PDF·75 | `8c87ef0bf2e5` |
| CJJ 37-2012 | 城市道路工程设计规范（2012原版文本） | 完整（已被取代） | 选读 55% | `CJJ37-2012_城市道路工程设计规范_2012原版文本.pdf` | PDF·118 | `9399c9245021` |
| GB 55011-2021 | 城市道路交通工程项目规范 | 完整 | 全读 100% | `GB55011-2021_城市道路交通工程项目规范.pdf` | PDF·34 | `4329faf0f6c5` |
| GB 55026-2022 | 城市给水工程项目规范 | 完整 | 全读 85% | `GB55026-2022_城市给水工程项目规范.pdf` | PDF·22 | `f15f0f24e5cb` |
| GB 55027-2022 | 城乡排水工程项目规范 | 完整 | 全读 85% | `GB55027-2022_城乡排水工程项目规范.pdf` | PDF·20 | `60bfe78380e9` |
| GB 55014-2021 | 园林绿化工程项目规范 | 完整 | 全读 100% | `GB55014-2021_园林绿化工程项目规范.pdf` | PDF·23 | `03a03e335a40` |
| GB 55012-2021 | 生活垃圾处理处置工程项目规范 | 完整 | 全读 86% | `GB55012-2021_生活垃圾处理处置工程项目规范.pdf` | PDF·27 | `6d055e3d8653` |
| GB 55013-2021 | 市容环卫工程项目规范 | 完整 | 全读 85% | `GB55013-2021_市容环卫工程项目规范.pdf` | PDF·23 | `eb59eb36ba70` |
| TD/T 1065-2021 | 国土空间规划城市设计指南 | 完整 | 全读 84% | `TDT1065-2021_国土空间规划城市设计指南.pdf` | PDF·13 | `082128f0335a` |
| 自然资发〔2023〕234号 | 国土空间调查、规划、用途管制用地用海分类指南 | 完整 | 全读 100% | `自然资发2023-234号_国土空间调查规划用途管制用地用海分类指南.pdf` | PDF·32 | `032dc5269617` |
| CJJ/T 85-2017 | 城市绿地分类标准 | 完整 | 全读 100% | `CJJT85-2017_城市绿地分类标准.pdf` | PDF·34 | `b2a25160122a` |
| GB/T 51150-2016 | 城市轨道交通客流预测规范 | 完整 | 扫读 0% | `GBT51150-2016_城市轨道交通客流预测规范.pdf` | PDF·46 | `b75143aa73ad` |
| CJJ/T 114-2007 | 城市公共交通分类标准 | 完整 | 扫读 0% | `CJJT114-2007_城市公共交通分类标准.pdf` | PDF·29 | `183259688330` |
| CJJ 27-2012 | 环境卫生设施设置标准 | 完整 | 选读 38% | `CJJ27-2012_环境卫生设施设置标准.pdf` | PDF·48 | `5e9f0788e4ae` |
| GB/T 21334-2017 | 物流园区分类与规划基本要求 | 完整 | 全读 100% | `GBT21334-2017_物流园区分类与规划基本要求.pdf` | PDF·6 | `875336aa6b1e` |
| GB/T 51402-2021 | 城市客运交通枢纽设计标准 | 完整 | 选读 6% | `GBT51402-2021_城市客运交通枢纽设计标准.html` | HTML | `de73885bfaa5` |
| CJJ/T 15-2011 | 城市道路公共交通站、场、厂工程设计规范 | 完整 | 选读 14% | `CJJT15-2011_城市道路公共交通站场厂工程设计规范.pdf` | PDF·68 | `c573a1040345` |
| GB 51192-2016 | 公园设计规范 | 完整 | 选读 66% | `GB51192-2016_公园设计规范.pdf` | PDF·92 | `b91f2e8649d5` |
| GB 51157-2016 | 物流建筑设计规范 | 完整 | 选读 3% | `GB51157-2016_物流建筑设计规范.pdf` | PDF·145 | `ff3f93a6c013` |
| CJJ 136-2010 | 快速公共汽车交通系统设计规范 | 完整 | 选读 5% | `CJJ136-2010_快速公共汽车交通系统设计规范.pdf` | PDF·75 | `344bd545fe3e` |
| GB/T 18971-2025 | 旅游规划通则 General principles for tourism planning | 完整 | 全读 100% | `GBT18971-2025_旅游规划通则.pdf` | PDF·15 | `054b6b9ab055` |
| LB/T 034-2014 | 景区最大承载量核定导则（文化和旅游部公开页名：景区最大承载量核定工作导则） | 完整 | 全读 100% | `LBT034-2014_景区最大承载量核定导则.pdf` | PDF·12 | `eaa123bb873a` |
| 工业项目建设用地控制指标（2023） | 自然资源部关于发布《工业项目建设用地控制指标》的通知（2023-05-11）及附件《工业项目建设用地控制指标》 | 完整 | 选读 38% | `工业项目建设用地控制指标_2023.pdf` | PDF·25 | `86b5c1a1c51c` |
| HJ 131-2021 | 规划环境影响评价技术导则 产业园区（代替 HJ/T 131—2003） | 完整 | 全读 100% | `HJ131-2021_规划环境影响评价技术导则_产业园区.pdf` | PDF·15 | `85b041b5ae17` |
| 建标 152-2017 | 城市消防站建设标准（建标 152-2017，2017-09-01施行，原建标[2011]118号同时废止） | 完整 | 选读 35% | `建标152-2017_城市消防站建设标准.pdf` | PDF·77 | `ac7760d42e0c` |
| 建标 130-2010 | 公安机关业务技术用房建设标准（建标 130-2010，2010-10-01施行） | 完整 | 选读 18% | `建标130-2010_公安机关业务技术用房建设标准.pdf` | PDF·22 | `c07b2e015037` |
| GB 51143-2015（2021年版） | 防灾避难场所设计规范 GB 51143-2015（2021年版）全文（含条文说明，含2021年局部修订） | 完整 | 选读 60% | `GB51143-2015_2021年版_防灾避难场所设计规范_全文.html` | HTML·39 | `08fe85468a14` |
| GB 51143-2015（2021局部修订） | 防灾避难场所设计规范 GB 51143-2015 局部修订条文（2021年版，住建部公告2021年第213号附件） | 完整 | 全读 100% | `GB51143-2015_2021局部修订_住建部公告附件.pdf` | PDF·9 | `f835476f9b77` |
| MH/T 5002-2020 | 运输机场总体规划规范 | 完整 | 选读 54% | `MHT5002-2020_运输机场总体规划规范.pdf` | PDF·104 | `bac88550f919` |
| MH 5001-2021 | 民用机场飞行区技术标准（MH 5001-2021基准版） | 完整 | 选读 3% | `MH5001-2021_民用机场飞行区技术标准.pdf` | PDF·281 | `d16892bd2248` |
| HJ 87-2023 | 环境影响评价技术导则 民用机场建设工程 | 完整 | 选读 54% | `HJ87-2023_环境影响评价技术导则_民用机场建设工程.pdf` | PDF·43 | `f4ca53e80f20` |
| JTS 165-2025 | 海港总体设计规范 | 完整 | 选读 8% | `JTS165-2025_海港总体设计规范.pdf` | PDF·318 | `652b94f98777` |
| JTS 166-2020 | 河港总体设计规范 | 完整 | 选读 31% | `JTS166-2020_河港总体设计规范.pdf` | PDF·160 | `1bd0e2f58a31` |
| JTS 181-2016 | 航道工程设计规范 | 完整 | 选读 5% | `JTS181-2016_航道工程设计规范.pdf` | PDF·112 | `45dbdd5d07e7` |
| GB 50139-2014 | 内河通航标准 | 完整 | 选读 37% | `GB50139-2014_内河通航标准.pdf` | PDF·65 | `96957c390e22` |
| TB 10099-2017 | 铁路车站及枢纽设计规范 | 完整 | 选读 3% | `TB10099-2017_铁路车站及枢纽设计规范.pdf` | PDF·429 | `effedb2cac59` |
| GB 14886-2016 | 道路交通信号灯设置与安装规范 Specifications for road traffic signal settin | 完整 | 选读 56% | `GB14886-2016_道路交通信号灯设置与安装规范.pdf` | PDF·58 | `21255b716535` |
| GB 5768.3-2025 | 道路交通标志和标线 第3部分：道路交通标线 Traffic signs and markings—Part 3: Tra | 完整 | 扫读 0% | `GB5768.3-2025_道路交通标志和标线_第3部分_道路交通标线.pdf` | PDF·123 | `687ed0f61506` |
| GB 5768.5-2017 | 道路交通标志和标线 第5部分：限制速度 Road traffic signs and markings—Part 5:  | 完整 | 全读 100% | `GB5768.5-2017_道路交通标志和标线_第5部分_限制速度.pdf` | PDF·14 | `131f6cd1834d` |
| GB 5768.7-2018 | 道路交通标志和标线 第7部分：非机动车和行人 Road traffic signs and markings—Part  | 完整 | 全读 100% | `GB5768.7-2018_道路交通标志和标线_第7部分_非机动车和行人.pdf` | PDF·17 | `788f963790ec` |
| GB 5768.8-2018 | 道路交通标志和标线 第8部分：学校区域 Road traffic signs and markings—Part 8:  | 完整 | 全读 100% | `GB5768.8-2018_道路交通标志和标线_第8部分_学校区域.pdf` | PDF·7 | `4e2d77060a0c` |
| 中华人民共和国预算法（2018） | 中华人民共和国预算法（2018年12月29日第二次修正） | 完整 | 全读 100% | `中华人民共和国预算法-2018_中国人大网.html` | HTML | `f93a9f3c1d1f` |
| 国务院令第712号 | 政府投资条例（2019） | 完整 | 全读 100% | `国令712_政府投资条例.html` | HTML | `5e4d2a05d8f9` |
| 国办发〔2024〕52号 | 国务院办公厅关于优化完善地方政府专项债券管理机制的意见（2024） | 完整 | 全读 100% | `国办发2024-52_优化完善地方政府专项债券管理机制的意见.html` | HTML | `4c16eb232638` |
| 国家发展改革委、住房城乡建设部令第46号 | 城镇供水价格管理办法（2021） | 完整 | 全读 100% | `令46-2021_城镇供水价格管理办法.pdf` | PDF·12 | `0bd1e60d4ee5` |
| 中华人民共和国资源税法（2019） | 中华人民共和国资源税法（含资源税税目税率表） | 完整 | 全读 100% | `中华人民共和国资源税法-2019_生态环境部.html` | HTML | `e61be068b76d` |
| 中华人民共和国矿产资源法（2024） | 中华人民共和国矿产资源法（2024年11月8日修订） | 完整 | 全读 100% | `中华人民共和国矿产资源法-2024_中国政府网.html` | HTML | `962ba99a0f0d` |
| 国发〔2013〕45号 | 全国资源型城市可持续发展规划（2013-2020年） | 完整 | 全读 85% | `国发2013-45_全国资源型城市可持续发展规划2013-2020.html` | HTML | `bf252f01fa7c` |
| 中华人民共和国生态环境法典（2026） | 中华人民共和国生态环境法典 | 完整 | 选读 43% | `中华人民共和国生态环境法典_2026.html` | HTML | `5e262512554d` |
| GB 3095-2026 | 环境空气质量标准 | 完整 | 全读 100% | `GB3095-2026_环境空气质量标准.pdf` | PDF·10 | `f9f937e95d11` |
| GB 3838-2002 | 地表水环境质量标准 | 完整 | 全读 53% | `GB3838-2002_地表水环境质量标准.pdf` | PDF·12 | `fdd26799ac2b` |
| GB 36600-2018 | 土壤环境质量 建设用地土壤污染风险管控标准（试行） | 完整 | 全读 45% | `GB36600-2018_建设用地土壤污染风险管控标准.pdf` | PDF·18 | `63accde7d08e` |
| GB 12348-2008 | 工业企业厂界环境噪声排放标准 | 完整 | 全读 100% | `GB12348-2008_工业企业厂界环境噪声排放标准.pdf` | PDF·11 | `098e87129239` |
| HJ 338-2018 | 饮用水水源保护区划分技术规范 | 完整 | 选读 83% | `HJ338-2018_饮用水水源保护区划分技术规范.pdf` | PDF·35 | `d740be66382f` |
| GB 50201-2014 | 防洪标准 | 完整 | 全读 39% | `GB50201-2014_防洪标准.pdf` | PDF·51 | `5e3806d4d1c2` |
| 中华人民共和国城乡规划法（2019年修正） | 中华人民共和国城乡规划法 | 完整 | 全读 100% | `中华人民共和国城乡规划法_2019修正.html` | HTML | `d3469fbb5759` |
| 住房和城乡建设部令第35号（2017） | 城市设计管理办法 | 完整 | 全读 100% | `城市设计管理办法_住建部令第35号_2017.html` | HTML | `7e0fea29b672` |
| 国务院令第524号（2008公布，2017年修订） | 历史文化名城名镇名村保护条例 | 完整 | 全读 100% | `历史文化名城名镇名村保护条例_2017修订.html` | HTML | `ce42a62ae519` |
| 建科〔2021〕63号 | 住房和城乡建设部关于在实施城市更新行动中防止大拆大建问题的通知 | 完整 | 全读 100% | `城市更新防止大拆大建通知_建科2021-63号.html` | HTML | `648cb742972a` |
| 中共中央办公厅、国务院办公厅意见（2025-05-02） | 中共中央办公厅 国务院办公厅关于持续推进城市更新行动的意见 | 完整 | 全读 100% | `持续推进城市更新行动的意见_中办国办_2025.html` | HTML | `b43bfc36b5bb` |
| GB 55038-2025 | 住宅项目规范 | 完整 | 全读 100% | `GB55038-2025_住宅项目规范.pdf` | PDF·26 | `91ef6593dda5` |
| 建办科〔2021〕55号 | 完整居住社区建设指南 | 完整 | 全读 100% | `完整居住社区建设指南_住房和城乡建设部办公厅_2021.pdf` | PDF·79 | `4d6e30e9e2be` |
| GB 5768.2-2022 | 道路交通标志和标线 第2部分：道路交通标志（含第1号修改单） | 完整 | 全读 100% | `GB5768.2-2022_道路交通标志和标线_第2部分道路交通标志.pdf` | PDF·375 | `a18fc2a69e21` |
| 中华人民共和国道路交通安全法（2021修正） | 中华人民共和国道路交通安全法（2021修正） | 完整 | 全读 100% | `中华人民共和国道路交通安全法2021_全国人大常委会.pdf` | PDF·39 | `6dc917b6715c` |
| 中华人民共和国道路交通安全法实施条例（2017修订） | 中华人民共和国道路交通安全法实施条例 | 完整 | 全读 100% | `中华人民共和国道路交通安全法实施条例2017_国务院.html` | HTML | `6a81c958cebf` |
| 发改价格〔2015〕2975号 | 关于进一步完善机动车停放服务收费政策的指导意见 | 完整 | 全读 100% | `发改价格2015-2975号_机动车停放服务收费政策指导意见.html` | HTML | `46f4fa645fd9` |
| 国办函〔2021〕46号 | 国务院办公厅转发国家发展改革委等部门关于推动城市停车设施发展意见的通知 | 完整 | 全读 100% | `国办函2021-46号_关于推动城市停车设施发展的意见.html` | HTML | `7ff68204405f` |
| 中共中央 国务院关于进一步加强城市规划建设管理工作的若干意见（2016） | 中共中央 国务院关于进一步加强城市规划建设管理工作的若干意见 | 完整 | 全读 100% | `中共中央国务院2016_进一步加强城市规划建设管理工作的若干意见.html` | HTML | `2a1d37fd3602` |
| 中华人民共和国消防法（2021修正） | 中华人民共和国消防法（2021年4月29日第二次修正） | 完整 | 全读 100% | `中华人民共和国消防法_2021修正.html` | HTML | `ef848c30d32d` |
| 中华人民共和国突发事件应对法（2024修订） | 中华人民共和国突发事件应对法（2024年6月28日修订） | 完整 | 全读 100% | `中华人民共和国突发事件应对法_2024修订.html` | HTML | `3c1ccc10a381` |
| 中华人民共和国民用航空法（2025修订）（主席令第六十五号） | 中华人民共和国民用航空法（2025年12月27日修订，2026年7月1日起施行） | 完整 | 全读 100% | `中华人民共和国民用航空法_2025修订.html` | HTML | `756ba6b321e7` |
| 民用机场管理条例（国务院令第553号，2019年3月2日修订） | 民用机场管理条例（2019修订） | 完整 | 全读 100% | `民用机场管理条例_2019修订.pdf` | PDF·21 | `fe2c636f1d62` |
| 中华人民共和国港口法（2018修正） | 中华人民共和国港口法（2018年12月29日第三次修正） | 完整 | 全读 100% | `中华人民共和国港口法_2018修正.html` | HTML | `8f57dcbe2276` |
| 港口规划管理规定（交通部令2007年第11号） | 港口规划管理规定 | 完整 | 全读 100% | `港口规划管理规定_交通部令2007年第11号.pdf` | PDF·17 | `137365dfdce0` |
| GB 9660-1988 | 机场周围飞机噪声环境标准 | 完整 | 全读 100% | `GB9660-1988_机场周围飞机噪声环境标准.pdf` | PDF·1 | `1fb02ebb8d8d` |
| 国卫医发〔2020〕19号 | 关于印发进一步完善院前医疗急救服务指导意见的通知（九部门） | 完整 | 全读 100% | `国卫医发2020-19号_进一步完善院前医疗急救服务的指导意见.html` | HTML | `64c4e3547084` |
| 中华人民共和国旅游法（2018修正） | 中华人民共和国旅游法 | 完整 | 全读 100% | `中华人民共和国旅游法_2018修正.html` | HTML | `613f869bea67` |
| 中华人民共和国义务教育法（2018修正） | 中华人民共和国义务教育法 | 完整 | 全读 100% | `中华人民共和国义务教育法_2018修正.html` | HTML | `d2b0703d6ccc` |
| 中华人民共和国基本医疗卫生与健康促进法（2019） | 中华人民共和国基本医疗卫生与健康促进法 | 完整 | 全读 100% | `中华人民共和国基本医疗卫生与健康促进法_2019.html` | HTML | `5db91ffda6bc` |
| 国务院令第824号 | 殡葬管理条例（2025年修订） | 完整 | 全读 100% | `国务院令第824号_殡葬管理条例_2025修订.html` | HTML | `7feb9a6538bf` |
| 住房和城乡建设部令第59号 | 城市公园管理办法 | 完整 | 全读 100% | `住房和城乡建设部令第59号_城市公园管理办法_2024.html` | HTML | `0e43c861678c` |
| 国务院令第474号 | 风景名胜区条例（2026年第二次修订） | 完整 | 全读 100% | `国务院令第474号_风景名胜区条例_2026修订.txt` | TXT | `9d85530330b0` |
| 建科规〔2020〕7号 | 完整居住社区建设标准（试行）（《关于开展城市居住社区建设补短板行动的意见》附件） | 完整 | 全读 100% | `建科规2020-7号_完整居住社区建设标准试行_附件.txt` | TXT | `5894cdad0909` |
| 建标163-2013 | 社区卫生服务中心、站建设标准 | 完整 | 全读 95% | `建标163-2013_社区卫生服务中心站建设标准.pdf` | PDF·17 | `861444199afe` |
| 中华人民共和国国务院令第793号（2024） | 城市公共交通条例 | 完整 | 全读 94% | `城市公共交通条例_国令793号_2024.html` | HTML | `39841bb5abbd` |
| 国发〔2012〕64号 | 国务院关于城市优先发展公共交通的指导意见 | 完整 | 全读 91% | `国发2012-64号_城市优先发展公共交通指导意见.html` | HTML | `7df3c739f921` |
| 国办发〔2018〕52号 | 国务院办公厅关于进一步加强城市轨道交通规划建设管理的意见 | 完整 | 全读 84% | `国办发2018-52号_城市轨道交通规划建设管理意见.html` | HTML | `87b7fab69061` |
| 交通运输部令2026年第18号 | 城市轨道交通运营管理规定 | 完整 | 全读 94% | `交通运输部令2026-18号_城市轨道交通运营管理规定.html` | HTML | `9e76982894ea` |
| 交通运输部令2017年第5号 | 城市公共汽车和电车客运管理规定 | 完整 | 全读 97% | `交通运输部令2017-5号_城市公共汽车和电车客运管理规定.html` | HTML | `411247b83062` |
| GB 48334-2026 | 城市轨道交通噪声排放标准（第一阶段） | 完整 | 全读 100% | `GB48334-2026_城市轨道交通噪声排放标准第一阶段.pdf` | PDF·9 | `54955da91ea8` |
| 交运发〔2013〕138号 | 交通运输部等七部门关于加强和改进城市配送管理工作的意见 | 完整 | 全读 94% | `交运发2013-138号_加强和改进城市配送管理工作意见.html` | HTML | `6374cfcaaed7` |
| 交运发〔2026〕124号 | 交通运输部等十二部门关于印发《推动多式联运高质量发展 优化调整运输结构攻坚行动方案（2026－2030年）》的通知 | 完整 | 全读 85% | `交运发2026-124号_多式联运高质量发展攻坚行动方案.html` | HTML | `e453ee6e0f38` |
| 国务院令第641号（2026年修订） | 城镇排水与污水处理条例（2013公布，2026修订） | 完整 | 全读 100% | `城镇排水与污水处理条例2026修订.html` | HTML | `345407a349db` |
| 国务院令第831号 | 供水条例（2025） | 完整 | 全读 100% | `供水条例2025_国务院令831号.html` | HTML | `1082857bb868` |
| 国务院令第239号（1998修订，2011第二次修订） | 电力设施保护条例（2011修订） | 完整 | 全读 100% | `电力设施保护条例2011修订.pdf` | PDF·9 | `71372363c73f` |
| GB 16889-2024 | 生活垃圾填埋场污染控制标准 | 完整 | 选读 79% | `GB16889-2024_生活垃圾填埋场污染控制标准.pdf` | PDF·17 | `cf51592ecf40` |
| GB 18485-2014 | 生活垃圾焚烧污染控制标准 | 完整 | 全读 96% | `GB18485-2014_生活垃圾焚烧污染控制标准.pdf` | PDF·13 | `f7a8f1443374` |
| GB 18485-2014修改单（2019） | 生活垃圾焚烧污染控制标准修改单 | 完整 | 全读 100% | `GB18485-2014修改单2019_生活垃圾焚烧污染控制标准修改单.pdf` | PDF·5 | `3da731255a23` |
| GB 18918-2002（含2006年、2025年修改单） | 城镇污水处理厂污染物排放标准 | 完整 | 选读 41% | `GB18918-2002_城镇污水处理厂污染物排放标准_含2006与2025修改单.pdf` | PDF·12 | `a86f8fa1cb22` |
| 环办环评〔2018〕20号 | 生活垃圾焚烧发电建设项目环境准入条件（试行） | 完整 | 全读 100% | `环办环评2018-20号_生活垃圾焚烧发电建设项目环境准入条件试行.html` | HTML | `f39931e2f369` |

## 国际导则、手册与官方文献（FHWA、NACTO、ITDP、NCHRP、HCM、WHO、UN-Habitat、世界银行等）

| 标准/文件 | 题名 | 状态 | 阅读范围 | 本地原文 | 格式·页 | SHA-256 前12 |
|---|---|---|---|---|---|---|
| ITDP TOD Standard 3.0 (3rd ed., 2017) | TOD Standard, 3rd Edition (TOD Standard 3.0) | 完整 | 选读 15% | `ITDP_TOD_Standard_3.0_2017_EN.pdf` | PDF·120 | `0f37e34d342f` |
| NACTO Transit Street Design Guide | Transit Street Design Guide (NACTO, Official Web Edition Ful | 完整 | 选读 26% | `NACTO_Transit_Street_Design_Guide_Official_Web_FullText.txt` | TXT·122 | `25ecc208842e` |
| NACTO Urban Street Design Guide | Urban Street Design Guide (NACTO, Official Web Edition Full  | 完整 | 选读 7% | `NACTO_Urban_Street_Design_Guide_Official_Web_FullText.txt` | TXT·89 | `b30d345375c2` |
| FHWA-OP-04-003 | Freeway Management and Operations Handbook (September 2003), | 完整 | 选读 2% | `FHWA_Freeway_Management_and_Operations_Handbook_2003_FHWA-OP-04-003.pdf` | PDF·565 | `ae7d3743d04a` |
| FHWA-HOP-06-001 | Ramp Management and Control Handbook (January 2006); supplem | 完整 | 选读 15% | `FHWA_Ramp_Management_and_Control_Handbook_2006_FHWA-HOP-06-001.pdf` | PDF·342 | `0621e28560a2` |
| FHWA-SA-10-002 | Access Management in the Vicinity of Intersections — Technic | 完整 | 全读 96% | `FHWA_Access_Management_in_the_Vicinity_of_Intersections_FHWA-SA-10-002.pdf` | PDF·20 | `9695a77799fb` |
| FHWA Highway Functional Classification (2023 Edition) | Highway Functional Classification: Concepts, Criteria and Pr | 完整 | 选读 42% | `FHWA_Highway_Functional_Classification.pdf` | PDF·69 | `904bf279b10d` |
| FHWA MUTCD 11th Edition (December 2023) | Manual on Uniform Traffic Control Devices for Streets and Hi | 完整（已被取代） | 选读 3% | `FHWA_MUTCD_11th_Edition_Dec2023.pdf` | PDF·1161 | `a3fd296d8fe2` |
| FHWA-HOP-08-024 | Traffic Signal Timing Manual | 完整 | 选读 13% | `FHWA_Traffic_Signal_Timing_Manual_FHWA-HOP-08-024_2008.pdf` | PDF·274 | `675df7afec87` |
| FHWA-HRT-04-091 | Signalized Intersections: Informational Guide | 完整 | 选读 37% | `FHWA_Signalized_Intersections_Informational_Guide_FHWA-HRT-04-091_2004.pdf` | PDF·372 | `ef69d6fae007` |
| NCHRP Report 672 | Roundabouts: An Informational Guide, Second Edition | 完整（已被取代） | 扫读 0% | `NCHRP_Report_672_Roundabouts_Informational_Guide_2nd_Ed_2010.pdf` | PDF·407 | `b4f129270274` |
| World Bank Report 88878 (2014) | Municipal Finances: A Handbook for Local Governments | 完整 | 选读 24% | `WorldBank88878-2014_Municipal_Finances_Handbook.pdf` | PDF·521 | `374fa82acac2` |
| UNIDO/WBG/GIZ EIP Framework 2.0 (2021) | An International Framework for Eco-Industrial Parks, Version | 完整 | 选读 60% | `UNIDO_WBG_GIZ-2021_Eco_Industrial_Parks_Framework_v2.pdf` | PDF·88 | `e027d0ce440d` |
| World Bank (2018) | Managing Coal Mine Closure: Achieving a Just Transition for  | 完整 | 全读 92% | `WorldBank-2018_Managing_Coal_Mine_Closure.pdf` | PDF·33 | `8898bbcd126e` |
| WHO 2021 (ISBN 9789240034228) | WHO global air quality guidelines | 完整 | 选读 10% | `WHO-2021_Global_Air_Quality_Guidelines.pdf` | PDF·300 | `32f3bf1470e2` |
| WHO 2018 (ISBN 9789289053563) | Environmental Noise Guidelines for the European Region | 完整 | 选读 22% | `WHO-2018_Environmental_Noise_Guidelines_European_Region.pdf` | PDF·181 | `bebd6a3aade1` |
| CARB April 2005 | Air Quality and Land Use Handbook: A Community Health Perspe | 完整 | 选读 62% | `CARB-2005_Air_Quality_and_Land_Use_Handbook.pdf` | PDF·109 | `a7f1b7500278` |
| HS/059/15E | International Guidelines on Urban and Territorial Planning | 完整 | 全读 100% | `UN-Habitat_IG-UTP_2015_International_Guidelines_Urban_Territorial_Planning.pdf` | PDF·40 | `c84a23f8f61e` |
| UN-Habitat Urban Planning Discussion Note 3 | A New Strategy of Sustainable Neighbourhood Planning: Five P | 完整 | 全读 100% | `UN-Habitat_Five_Principles_Sustainable_Neighbourhood_Planning_2014.pdf` | PDF·8 | `4c19f38bd116` |
| UN-Habitat GUMF（2022-03） | The Global Urban Monitoring Framework: A Guide for urban mon | 完整 | 选读 32% | `UN-Habitat_Global_Urban_Monitoring_Framework_2022.pdf` | PDF·220 | `3ce118271b70` |
| NCHRP Research Report 1043 (2023) | Guide for Roundabouts | 完整 | 选读 15% | `NCHRP1043_环岛指南_GuideForRoundabouts.pdf` | PDF·428 | `8ac2fe617a08` |
| FHWA MUTCD 11th Edition with Revision 1 (December 2025) | Manual on Uniform Traffic Control Devices for Streets and Hi | 完整 | 选读 0% | `MUTCD11R1_2025_ManualOnUniformTrafficControlDevices.pdf` | PDF·1162 | `90297fb5e48c` |
| FHWA-SA-14-028 | Road Diet Informational Guide (2014) | 完整 | 选读 66% | `FHWA-SA-14-028_RoadDietInformationalGuide.pdf` | PDF·72 | `b20c6a2d44b4` |
| FHWA-SA-18-077 | Bikeway Selection Guide (2019) | 完整 | 全读 100% | `FHWA-SA-18-077_BikewaySelectionGuide.pdf` | PDF·52 | `b586351d5a42` |
| FHWA-HOP-12-026 | Contemporary Approaches to Parking Pricing: A Primer (2012) | 完整 | 全读 94% | `FHWA-HOP-12-026_ParkingPricingPrimer.pdf` | PDF·48 | `6e371144c045` |
| FAA AC 150/5190-4B | Airport Land Use Compatibility Planning | 完整 | 选读 84% | `FAA_AC150-5190-4B_Airport_Land_Use_Compatibility_Planning_2022.pdf` | PDF·127 | `064a79be54b8` |
| TD/B/C.4/175/Rev.1 | Port development: a handbook for planners in developing coun | 完整 | 选读 19% | `UNCTAD_TD-B-C4-175-Rev1_Port_Development_Handbook_1985.pdf` | PDF·243 | `6690c0184926` |
| WHO/EURO:2016-3352-43111-60341 | Urban green spaces and health: a review of evidence | 完整 | 选读 67% | `WHO-EURO-2016-3352_城市绿地与健康证据综述_2016.pdf` | PDF·91 | `9798c6465319` |
| European Parliament PE 629.184 | Research for TRAN Committee – Overtourism: impact and possib | 完整 | 选读 32% | `欧洲议会PE629-184_过度旅游影响与政策应对_2018.pdf` | PDF·260 | `88940a68782a` |
| EU SUMP Topic Guide: Sustainable Urban Logistics Planning (2019) | Topic Guide: Sustainable Urban Logistics Planning | 完整 | 全读 96% | `EU_SUMP_可持续城市物流规划专题指南_2019.pdf` | PDF·52 | `6d0fe86012de` |
| World Bank (2019), ISBN 978-1-4648-1381-8 | The Rail Freight Challenge for Emerging Economies: How to Re | 完整 | 全读 100% | `WorldBank_铁路货运份额挑战_2019.pdf` | PDF·65 | `6a0db175ed75` |
| NREL/TP-6A20-65023 | Overgeneration from Solar Energy in California: A Field Guid | 完整 | 全读 89% | `NREL_TP-6A20-65023_Duck_Chart_Field_Guide_2015.pdf` | PDF·46 | `3696181d5c4d` |

## 缺口/未取得完整本（不用摘要或盗版冒充）

| 标准/文件 | 题名 | 状态 | 没拿到的原因 |
|---|---|---|---|
| TRB HCM 7th Edition (HCM7) | Highway Capacity Manual, 7th Edition: A Guide for Multimodal | 缺口 | GAP（非完整 HCM7）：仅取得 NAP 官方公开的 HCM Edition 7.1（2025-11）替换章节 PDF，PDF-1.7 (header %PDF-1.7)；pypdf 153 页；第1页标题“Highway Capacity Manual Edition 7.1 November 2025”，说明为 Volume 2, Edition 7 的 replacement Chapters 13, 14, 27, 28（基于 |
| MH/T 5037-2019 | 民用运输机场选址规范 | 缺口 | GAP（未取得公开完整原文）：中国民用航空局标准页（2023-02-16归档路径）确认MH/T 5037-2019《民用运输机场选址规范》为现行行业标准，公告附件PDF原位于http://www.caac.gov.cn/XXGK/XXGK/BZGF/HYBZ/202302/P020230216564533244590.pdf；2026-12实测该CAAC原始PDF及对应页面返回404，Internet Archive无该PDF快照，公开 |
| TB 10098-2017 | 铁路线路设计规范 | 缺口 | GAP（未取得公开完整原文）：国家铁路局公告（工程建设标准2017年第7批，国铁科法〔2017〕62号）及国家铁路局新闻确认TB 10098-2017《铁路线路设计规范》自2017-12-01实施，替代GB 50090-2006（同批TB 10099-2017已另行完整归档）；但国家铁路局官网仅公开公告/标准目录，不附标准正文。协筑资源页面（https://www.webfree.net/download/2972）标称422页/47. |
| GA/T 527 系列 |  | 缺口 | 沿用既有记录 |
| 发改投资〔2006〕1325号 | 建设项目经济评价方法与参数（第3版） | 缺口 | 检索摘要显示官网通知只附《若干规定》，《经济评价方法》《经济评价参数》两个附件标注为略；本次直接请求该页返回404，未取得任何全文。未使用转载站。 |
| TD/T 1062-2021 | 社区生活圈规划技术指南 | 缺口 | 自然资源部2021年第36号公告确认2021-07-01实施，但公告页无附件；部标准专题页链到 http://www.nrsis.org.cn/portal/stdDetail/240432，本次多次返回502；搜到的政府附件为报批稿（未采用）。可待nrsis恢复后人工下载。 |
| TD/T 1063（2025 年修订版，编号未核实） | 国土空间规划城市体检评估规程（2025年修订版） | 缺口 | 已核实2025-05-16发布、110项指标，自然资办发〔2025〕20号通知要求按该版开展评价；未找到官方全文、标准编号或代替表述。不以2021版或报批稿替代。 |
| ISO 37120 | Sustainable cities and communities — Indicators for city ser | 缺口 | ISO标准全文为付费出版物，现行版次未核实；以UN-Habitat GUMF替代。 |
| 建标100-2007 | 公安派出所建设标准（建标100-2007；另有2016修订版） | 缺口 | 未找到发布机关的公开完整原文。检索到的地方文件称2017年1月起施行2016修订版（二手信息，未核实公告）；商业文库、付费站未采用；深圳附件PDF下载过慢且无法确认是该标准本身。 |
| OECD: The Competitiveness of Global Port-Cities (Merk, 2013 synthesis report) | OECD: The Competitiveness of Global Port-Cities (Merk, 2013  | 缺口 | oecd.org 返回403机器人拦截，未绕过。 |
| GB 50099-2011 | 中小学校设计规范 | 缺口 | 广东省政府附件多次TLS握手失败，广州市教育局与深圳住建局等附件超时或握手失败；只见非政府站点副本，未取。现行状态与局部修订未核实。 |
| 建标110-2021 | 综合医院建设标准 | 缺口 | 深圳卫健委链接404；新疆自然资源厅附件（约4.7MB）传输极慢且反复超时，仅得约170KB残件。批准发布：建标〔2021〕36号，2021-07-01施行（搜索摘要，未读原文）。 |
| TCRP Report 262（TCQSM 第4版，2026） | Transit Capacity and Quality of Service Manual, Fourth Editi | 缺口 | nationalacademies.org 与 nap.edu 返回 403，PDF 下载需账户；onlinepubs.trb.org、trb.org 在本网络 TLS 握手失败。未绕过。建议用户在浏览器中自行免费下载。 |
| TCRP Report 165（TCQSM 第3版，2013） | Transit Capacity and Quality of Service Manual, Third Editio | 缺口 | onlinepubs.trb.org 分章 PDF 存在（检索可见），但本网络 TLS 握手失败，多次重试无果。 |
| NCFRP Report 33 | Improving Freight System Performance in Metropolitan Areas:  | 缺口 | onlinepubs.trb.org TLS 握手失败；NAP 403。报告编号和网址为按 TRB 命名规则推定，未能核实页面。 |
| 公安部交管局指导意见（约2020-12至2021-01，文号未核实） | 关于优化和改进城市配送货车通行管理工作的指导意见 | 缺口 | 未找到官方全文：mps.gov.cn 返回 521，gov.cn 政策库检索无结果，仅见行业网站转载，不采用。 |
| YZ/T 0129-2016 | 邮政普遍服务 | 缺口 | 仅取得非官方转录文本。官方正文: hbba.sacinfo.org.cn 显示该标准文本未公开，spb.gov.cn 各站点连接超时。引用数值前应对照官方版本。 |
| GB 51222-2017 | 城镇内涝防治技术规范 | 缺口 | 只找到第三方转载站PDF(不采用)与北京市标准摘录(非全文)；住建部官网未提供全文附件。2017-07-01实施的现行状态仅有第三方目录佐证 |
| GB/T 50853-2013 | 城市通信工程规划规范 | 缺口 | 推荐性工程建设国标，未找到政府网站发布的全文；只见第三方站点与地方规划引用 |
| GB 38755-2019 | 电力系统安全稳定导则 | 缺口 | 国家标准全文公开平台下载需验证码且本次连接超时，国家能源局未找到全文附件；全国标准平台检索结果显示现行(未直接打开页面) |
| TD/T 1063-2021 | 国土空间规划城市体检评估规程 | 已被新版代替 | 改找 TD/T 1063（2025 年修订版，编号未核实） |
| GB 5768.3-2009 |  | 已被新版代替 | 沿用既有记录 |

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
