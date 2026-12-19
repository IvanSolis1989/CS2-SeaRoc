# 科研论文索引（docs/papers）

- 采集日期：2026-12-19
- 数量：**13 篇开放获取（OA）论文 PDF**，覆盖 4 个方向；全部通过 OpenAlex / arXiv / 期刊官方 OA 链接直接下载，已用 pypdf 校验可读、页码与标题。
- 方向代码：① 路网拓扑与韧性；② 瓶颈、死锁与 MFD 调控；③ 布雷斯悖论（Braess）；④ 职住平衡、TOD、路网密度与通勤效率。
- 引用格式中的年份、期刊、DOI 已与 OpenAlex 元数据或 PDF 首页交叉核对；核心结论基于摘要/正文提取，CS2 启发为本项目转译，不代表原作者观点。

| # | 方向 | 标题（年份） | 来源 / 作者 | PDF 文件 | 核心结论 | 对 CS2 建城的可迁移启发 |
|---|---|---|---|---|---|---|
| 1 | ① | *Resilient by Design: Simulating Street Network Disruptions across Every Urban Area in the World*（2024） | Transportation Research Part A；Geoff Boeing, Jaehyun Ha；DOI `10.1016/j.tra.2024.104016`；arXiv:2403.10636 | `Resilient_by_design_2024_arXiv2403.10636.pdf` | 模拟全球 8,000+ 城市 24 亿次出行及洪水、地震、定向攻击中断：高中心性节点被破坏对网络功能打击最大；连通性更高、瓶颈更少、绕行系数更低的网络更不脆弱。 | 不要把所有跨区交通压到一座桥/一个立交/一条主干路；每个片区至少 2 条独立对外通道，网格化次干路/支路提供冗余，杜绝单点瓶颈。 |
| 2 | ① | *Topological Structure of Urban Street Networks from the Perspective of Degree Correlations*（2014） | Environment and Planning B；Bin Jiang, Yingying Duan, Feng Lu 等；DOI `10.1068/b39110`；arXiv:1308.1533 | `Topological_Structure_of_Urban_Street_Networks_2014_arXiv1308.1533.pdf` | 6 个欧美城市路网的度相关性不显著，与生物/技术/社交网络不同；保留度分布重洗后的替代拓扑普遍偏离小世界特性，初始度相关性对网络性能无显著正负影响。 | 不要迷信“方格网/环放射”某种形状本身；更应关注实际连通度、交叉口密度与关键节点冗余，避免出现大量断头路和树状尽端路。 |
| 3 | ① | *Resilience of Self-Organised and Top-Down Planned Cities—A Case Study on London and Beijing Street Networks*（2015） | PLoS ONE；Jiaqiu Wang；DOI `10.1371/journal.pone.0141736` | `Resilience_of_Self_Organised_and_Top_Down_Planned_Cities_2015_PLoS_ONE.pdf` | 对比自组织伦敦与自上而下规划北京路网在随机/定向失效下的稳健性：北京在最大连通子图与网络效率指标上更稳健，得益于更高的对偶平均度与原空间同配性。 | 有规划地建立“主次干路+支路”高连通层级网格优于放任式蔓延；地方道路要接入干路形成网络，避免大片只有一条进出通道的“树枝状”小区。 |
| 4 | ① | *Comparative Analysis on Topological Structures of Urban Street Networks*（2017） | ISPRS International Journal of Geo-Information；Jingyi Lin, Yifang Ban；DOI `10.3390/ijgi6100295` | `Comparative_Analysis_Topological_Structures_Urban_Street_Network_2017_IJGI.pdf` | 用 α、β、γ 指数、密度与度/介数/接近中心性比较斯德哥尔摩、多伦多、南京路网，不同历史、规模与增长机制形成不同拓扑结构与中心性分布。 | 不同路网形态会产生不同的高介数瓶颈；建城/审图时用“介数中心性”思维找关键交叉口（全城交通都绕不开的路口），优先扩容或分流。 |
| 5 | ② | *Existence of urban-scale macroscopic fundamental diagrams: Some experimental findings*（2008） | Transportation Research Part B；Nikolas Geroliminis, Carlos F. Daganzo；DOI `10.1016/j.trb.2008.02.002` | `Existence_of_urban_scale_MFD_2008_TRB.pdf` | 横滨实测表明整个城市区域存在稳定的宏观基本图（MFD）：路网平均流量、密度、速度呈单峰关系；单个检测器散点杂乱，但区域聚合后规律清晰。 | 拥堵是“片区级”现象：以片区为单位监测在途车辆/拥堵，密度超过 MFD 峰值后继续加车只会让全片区流量下降；先稳片区总量，再谈单点优化。 |
| 6 | ② | *Macroscopic Relations of Urban Traffic Variables: An Analysis of Instability*（2010） | Transportation Research Part B；Carlos F. Daganzo, Vikash V. Gayah, Eric J. Gonzales；DOI `10.1016/j.trb.2010.06.006` | `Macroscopic_relations_urban_traffic_2010_TRB.pdf` | 即使完全均匀的网络，高密度下的对称均衡也不稳定，会自发分岔为畅通/拥堵并存的非均衡态；多路径重叠导致拥堵时流量低于理论值、在远低于平均阻塞密度时即死锁。 | 路网存在“临界密度”，跨过后小扰动即可触发死锁且难以自行恢复；控制片区开发强度与路网容量匹配，避免在过少主干路上重复叠加路径（减少交织冲突）。 |
| 7 | ② | *Optimal Perimeter Control for Two Urban Regions With Macroscopic Fundamental Diagrams: A Model Predictive Approach*（2013，在线 2012） | IEEE Transactions on Intelligent Transportation Systems；Nikolas Geroliminis, Jack Haddad, Mohsen Ramezani；DOI `10.1109/TITS.2012.2216877` | `Optimal_Perimeter_Control_MFD_2012_IEEE_TITS.pdf` | 基于两区域 MFD 建立模型预测边界控制，通过调控跨区流量比例最大化到达目的地的出行数；对 MFD 误差和噪声具鲁棒性。 | 对拥堵核心区采用“边界节流”而非继续往核心塞车：用环路/河道/铁路把城市划成若干交通小区，通过边界路口信号/单行/限速控制进入核心区的流量。 |
| 8 | ② / ③ | *Informational Braess' Paradox: The Effect of Information on Traffic Congestion*（2018） | Operations Research；Daron Acemoglu, Ali Makhdoumi, Azarakhsh Malekian, Asu Ozdaglar；DOI `10.1287/opre.2017.1712`；arXiv:1601.02039 | `Informational_Braess_Paradox_2018_Operations_Research.pdf` | 提出“信息受限 Wardrop 均衡”，证明给部分用户更多路径信息可能反而增加其自身或他人的均衡出行成本（信息型布雷斯悖论）。 | “捷径”与过度诱导会把车流吸到次级道路造成反噬；保持清晰的道路层级，避免修出让所有导航车辆蜂拥抄近路的捷径；单行/绕行方案需全网络评估。 |
| 9 | ③ | *Braess' paradox in a generalised traffic network*（2014） | Journal of Advanced Transportation；Vadim E. Zverovich, Erel Avineri；DOI `10.1002/atr.1269`；arXiv:1207.3251 | `Braess_paradox_generalised_traffic_network_2014_JAT.pdf` | 将经典布雷斯悖论推广到非对称、一般化交通网络，给出新增路段使均衡总出行时间上升的一般条件，说明悖论并非仅存在于教科书四节点网络。 | 新建道路/匝道/桥梁不是天然利好：动工前用 `dryRun`、绕行模拟和事后监测评估；扩容前先确认拥堵是“容量不足”还是“路径选择陷阱”。 |
| 10 | ④ | *Impact of the jobs-housing balance on urban commuting in Beijing in the transformation era*（2009，期刊卷期 2011） | Journal of Transport Geography 19(1):59-69；Pengjun Zhao, Bin Lü, Gert de Roo；DOI `10.1016/j.jtrangeo.2009.09.008` | `Jobs_housing_balance_Beijing_commuting_2009_JTG.pdf` | 控制可达性、人口密度和社会经济特征后，北京职住平衡越高，劳动者通勤时间显著越短。 | 职住平衡是缩短通勤最直接的用地杠杆：每个片区（尤其外围新区）同步配置就业岗位（商业/办公/工业）与住宅，避免睡城和单向潮汐交通。 |
| 11 | ④ | *Which Reduces Vehicle Travel More: Jobs-Housing Balance or Retail-Housing Mixing?*（2006） | Journal of the American Planning Association；Robert Cervero, Michael Duncan；DOI `10.1080/01944360608976767` | `Jobs_housing_balance_vs_retail_housing_mixing_2006_JAPA.pdf` | 旧金山湾区数据：职住平衡对减少小汽车出行的作用显著大于零售—住宅混合；就业可达性与工作出行减少强相关。 | 优先把“工作地”放到住宅旁边（工业园/办公/商业就业与住宅同片区平衡），其减堵效果大于只加便利店/商业；职住比建议纳入片区审图指标。 |
| 12 | ④ | *Transit-Oriented Development: Towards Achieving Sustainable Transport and Urban Development in Jakarta Metropolitan, Indonesia*（2022） | Sustainability 14(9):5244；Hayati Sari Hasibuan, Mari Mulyani；DOI `10.3390/su14095244` | `Transit_Oriented_Development_Sustainability_2022_MDPI.pdf` | 雅加达 TOD 8 年追踪：站点 1 km 内居住功能多样性提高，但通勤者选房更受亲属关系与成本约束；公共设施增加挤占了绿地；费用是选择公交的首要因素；TOD 对出行行为改变有限。 | TOD 不能只画高密度圈子：站点周边要同时保证可负担住房、绿地/公共设施不被挤占、公交频次与票价有吸引力；否则居民仍开车。 |
| 13 | ④ | *The Relationships between Urban Form and Urban Commuting: An Empirical Study in China*（2017） | Sustainability 9(7):1150；Yu Song, Guofan Shao, Xiaodong Song 等；DOI `10.3390/su9071150` | `Relationships_between_Urban_Form_and_Urban_Commuting_2017_MDPI_Sustainability.pdf` | 中国 35 城实证：较小的建成区面积、较高的空间集聚度和更高的人均铺装道路面积缩短通勤时间；东部城市空间分散、通勤更长；公交出行与建成区规模和通勤时间正相关。 | 紧凑连片开发 + 足够的人均道路面积（路网供给）能缩短通勤；反对飞地式跳建与超大街区；城市规模扩大时同步补强公交，避免摊大饼。 |

## 按方向汇总

- **① 路网拓扑与抗拥堵韧性**：第 1–4 篇（全球中断模拟、度相关性、伦敦/北京稳健性、三国城市中心性比较）。
- **② 瓶颈、死锁传播与 MFD 调控**：第 5–7 篇（MFD 实证存在性、高密度失稳/死锁机理、两区域边界控制）；第 8 篇兼跨信息型悖论。
- **③ 布雷斯悖论与扩容误区**：第 8–9 篇（信息型 Braess、一般化 Braess）。
- **④ 职住平衡、TOD、路网密度与通勤效率**：第 10–13 篇（北京职住平衡、湾区职住 vs 零售混合、雅加达 TOD、中国 35 城城市形态与通勤）。

## 直接下载来源（便于复核）

| # | 原始 PDF URL |
|---|---|
| 1 | https://arxiv.org/pdf/2403.10636 |
| 2 | https://arxiv.org/pdf/1308.1533 |
| 3 | https://journals.plos.org/plosone/article/file?id=10.1371/journal.pone.0141736&type=printable |
| 4 | https://www.mdpi.com/2220-9964/6/10/295/pdf |
| 5 | https://infoscience.epfl.ch/bitstreams/bbc0520c-3c35-4649-a933-5f0aee5a175b/download |
| 6 | https://www.escholarship.org/uc/item/7qd590bv.pdf |
| 7 | https://infoscience.epfl.ch/bitstreams/fba2a57a-d2fe-41b0-8be8-18102ace386e/download |
| 8 | https://arxiv.org/pdf/1601.02039 |
| 9 | https://arxiv.org/pdf/1207.3251 |
| 10 | https://pure.rug.nl/ws/files/144253475/Impact_of_the_jobs_housing_balance_on_urban_commuting_in_Beijing.pdf |
| 11 | https://escholarship.org/content/qt1s110395/qt1s110395.pdf?t=lan6f0 |
| 12 | https://www.mdpi.com/2071-1050/14/9/5244/pdf |
| 13 | https://www.mdpi.com/2071-1050/9/7/1150/pdf |

> 声明：各论文版权归原作者/期刊所有，均为开放获取版本（arXiv 预印本、PLoS/MDPI 金色 OA、eScholarship/机构库作者稿等），仅用于本项目研究参考。

---

# 二期—终期增补文献索引（按专题分组）
> 累计 OA PDF 见 `docs/papers/` 目录（下表示例为核心新增；全部已校验 PDF 头与页数）。`T1–T4` 为专题组。

## T1 多层耦合交通网络
| 论文/文件 | 年份/来源 | 核心结论 | CS2 落地 |
|---|---|---|---|
| Multimodal_urban_mobility_multilayer_transport_networks_2022.pdf | 2022, ITU | 多层（步行/公交/道路）耦合决定可达性与换乘效率 | 建多层线路叠合，以换乘≤1次检验 |
| Risk_Factors_Urban_Weaving_Sections_2019_IJERPH.pdf | 2019, MDPI | 城市交织区风险随交织长度缩短/换道增多上升 | 交织区<300m设集散车道或合并匝道 |

## T2 Downs-Thomson 与诱发需求
| Downs_Thomson_Paradox_responsive_transit_service_2014.pdf | 2014 | 道路扩容吸引公交客流流失→均衡时间不降反升；公交服务响应可逆转 | 先保公交专用道/频次，再谈扩路 |
| Overcoming_Downs_Thomson_Paradox_transit_subsidy_2016.pdf | 2016 | 公交补贴/服务提升可克服悖论 | 低票价+加密班次+独立路权压低均衡通勤时间 |

## T3 寻泊与 P+R
| Empirical_evidence_on_cruising_for_parking_2011.pdf | 2011 | 停车短缺导致寻泊巡游，制造隐性拥堵 | 中心区停车上限+收费+P+R |
| Integrated_model_downtown_parking_traffic_congestion_2006.pdf | 2006 | 停车定价与供给共同决定拥堵 | 外围低费/免费 P+R，核心高费 |
| Modeling_multimodal_urban_networks_limited_parking_2015.pdf | 2015 | 停车与多模式路网耦合，P+R 可截流 | 轨道外围枢纽预埋 P+R（高峰客流5%–15%） |

## T4 人车冲突与立体慢行
| Pedestrian_Access_1.pdf / Pedestrian_Access_2.pdf | 2022/2021, MDPI | 信号交叉口非机动车/行人过街服务水平与天桥价值 | 高密路口天桥/地下通道消除斑马线阻断（`[人工接管]` 近似） |
| Traffic_Noise_Residential_Buffer_1.pdf | 2026 | 交通噪声与绿化视听调节影响心理福祉 | 声屏障/退界优先，树带仅辅助 |

## T5 客货分离、物流与 MFD
| Last_mile_logistics_innovations_externalities_2018_MDPI.pdf | 2018 | 末端配送外部性高，需城市配送中心+小货车 | 外环设配送中心，重卡不穿城 |
| Freight_Macroscopic_Fundamental_Diagram_1.pdf | 2022 | 学习型交通控制/货运效率 | 货运廊道独立接入高速；重卡禁行配替代通道 |

## T6 地下道路、微观溢出与韧性
| Continuous_time_link_based_kinematic_wave_spillback_2015_arXiv.pdf | 2015 | 排队溢出（spillback）由短路段存储不足触发 | 短路段<80m/10格报警，Q>L 红灯 |
| Geometric_design_turbo_roundabouts_2017.pdf | 2017 | 涡轮环岛通过渠化提高容量、减少冲突 | 高流量环岛需曲化/信号，不盲目常规环岛 |
| Percolation_Urban_Road_Network_Resilience_1.pdf | 2025 | 渗流理论识别路网连通相变与关键连边 | 割边/割点检测，关键通道冗余 |
| Framework_robustness_analysis_road_networks_short_term_variations_2012.pdf | 2012 | 行程时间可靠性与网络鲁棒性评估 | 治堵 KPI 加行程时间波动/可靠性 |
| Underground_transport_overview_2019 相关（见 docs/papers 新增 2025 MDPI 地下道路几何风险） | 2025, MDPI | 地下道路几何参数与驾驶风险阈值 | 地下环道接地距交叉口≥50–100m，防回堵缓冲≥100–200m |
| Driving_risks_geometric_parameters_urban_underground_roads_2025_MDPI.pdf | 2025, MDPI | 地下道路纵坡/曲率影响行车风险 | 地下道路30–50 km/h，`[人工接管]` |

## T7 能源、热岛与生态
| Influence_extreme_weather_climate_change_power_resilience_2015.pdf | 2015 | 极端天气冲击电力系统，N-1/备用关键 | 冬季峰值+20%备用，高压环网 |
| Power_grid_vulnerabilities_stochastic_loads_2018.pdf | 2018 | 随机负荷+极端天气放大电网脆弱性 | 多点变电站+光伏阴天-25%校核 |
| CFD_GIS_urban_ventilation_corridors_2018_MDPI.pdf | 2018 | 通风廊道缓解热岛与污染 | 留≥100m连续绿廊，禁止高层板楼堵死 |
| Planning_urban_waterfront_transformation_2021_Water.pdf | 2021 | 滨水公共空间更新提升宜居与公平 | 滨水50–100m低密退界与公共开放带 |
| Chaos_in_motion_visual_pollution_tangential_view_2020_Land.pdf | 2020 | 视觉污染/视线通廊量化 | 保留≥3条视线通廊，地标限高 |

## T8 产业、教育、代际与绅士化
| Trends_determinants_China_industrial_agglomeration_2008.pdf | 2008 | 产业集聚受市场/资源/政策驱动 | 农林矿油→加工→商业闭环，降低进口依赖 |
| Commercial_Gentrification_Displacement_2.pdf | 2021 | TOD 需配套防置换/可负担住房政策 | 站点圈层配≥30%小地块/福利院兜底 |
| Social_spatial_accessibility_urban_educational_resources_2018_MDPI.pdf | 2018 | 教育资源空间可达性不平衡 | 小学500m/中学1000m盲区清零 |
| Population_Ageing_Public_Facilities_1.pdf / _2.pdf | 2023/2025 | 适老户外空间与社区公园需求 | 老龄化>18%补养老/医疗；分期平滑年龄队列 |
| World_report_on_ageing_and_health 相关内容（见人口手册） | 2015 | 老龄化带来健康/长期照护压力 | 福利院/医疗/墓园冗余 |

## T9 超级街区、空间句法与自行车快线
| Potential_implementing_superblocks_multifunctional_street_use_2022.pdf | 2022 | 3×3 超级街区减少过境交通、释放公共空间 | 3×3 街坊单元内部限速20，外围干路分流 |
| From_axial_to_road_centre_lines_space_syntax_2007.pdf | 2007 | 道路中心线模型可直接计算整合度/穿行度 | `audit_road_hierarchy.py` 空间句法清单：高穿行度禁开口、高整合度设枢纽 |
| Traffic_simulation_analysis_bicycle_highways_urban_2021_MDPI.pdf | 2021 | 自行车高速路提升骑行分担 | 独立慢行廊道4–6m，Bike+Rail |

## T10 数字孪生、LUTI 与其他
| Digital_twin_game_engine_traffic_simulations_visualizations_2023_Frontiers.pdf | 2023 | 游戏引擎数字孪生支持 What-if 与可视化闭环 | 基准档→施工→模拟→脚本KPI→恶化回滚 |
| Land_use_transport_interaction_modeling_review_2015_JTLU.pdf | 2015 | LUTI 闭环反馈是长期交通预测核心 | 新增住宅/就业前跑 TIA 与预测 |
| 其余已下载 PDF | — | 见 `docs/papers/` 目录 | 按需加载，禁止整本 PDF 进上下文 |
