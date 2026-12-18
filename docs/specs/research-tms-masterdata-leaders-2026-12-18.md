# 头部 TMS 产品主数据研究（2026-12-18 更新）

> 状态：研究完成
> 定位：在既有 [SAP TM 研究](research-sap-tm-2026-11-24.md)、[Fusion TMS 研究](research-fusion-tms-2026-11-24.md)、[TMS 头部产品 P1 研究](research-tms-leaders-p1-2026-11-24.md) 基础上，只聚焦**运输主数据（Transportation Master Data）**做 2026 年复核，并映射到本平台已有实现与待办 [spec-tm-masterdata-followup-2026-12-18.md](spec-tm-masterdata-followup-2026-12-18.md)。
> 方法：2026 年 Gartner MQ / IDC MarketScape 公开材料 + 厂商官方文档/产品页/版本说明；厂商营销口径与官方配置文档分开标注，不把“厂商宣布”当作完整能力证明。

---

## 1. 2026 市场格局与取样

### 1.1 取样对象

| 类别 | 产品 | 2026 可核对事实（公开材料） |
|---|---|---|
| 综合 ERP 套件 TMS | **SAP Transportation Management (SAP TM)** | 2026 Gartner MQ TMS 评为 Leader（公开 PDF 摘录）；客户以大型制造/流程/零售分销为主；主数据章节明确覆盖 Business Partner、Materials、Dangerous Goods、Locations、Transportation Lanes、Resources/Equipment |
| 综合 ERP 套件 TMS | **Oracle Transportation Management (OTM)** | 2026 Gartner MQ 公开页显示 Oracle 2014–2026 持续入选 Leader；官方 26A–26C 文档覆盖 Regions、Lanes、Equipment Group、Zones、Rate Offering |
| 云原生 TMS | **Manhattan Active Transportation Management** | 2026 Gartner MQ 连续第 8 年 Leader；26.2 版本增加计费重量规则、规则化 account coding、AI agents 读取承运协议/MSA 与生效期批量调价 |
| 云原生 TMS / 供应链套件 | **Blue Yonder Transportation Management** | 2026 Gartner MQ 连续第 19 年 Leader；采购中标后的费率直接流入 operational routing guide；覆盖 modeling、procurement、rating、tendering、settlement、appointment scheduling |
| 网络型 TMS / 承运商生态 | **E2open Transportation Management** | 2026 IDC MarketScape 公开新闻：30,000+ 已连接承运商、年运费在管 $18B+；承运商创建要求 DOT# / SCAC / 3PL 标记；承运商分级认证（Silver/Gold/Platinum） |
| 费率基准与网络平台 | **Transporeon** | 2026 公开材料：Rate Management 集中存储多渠道/多币种费率、附加费与体积换算；NEXT 2026 新增 150+ 标准挂车 relation、353 条 Mega/冷藏/Jumbo/Long-truck 指数 relation；Rate Benchmark 支持 postal code 级合同费率基准 |
| 中端/多式联运 TMS | **Descartes TMS** | 承运选择按合同义务、lane、优先级、成本、历史绩效等多准则；LTL 费率支持 SMC tariff、coverage table、class map、accessorial；Ocean 模块提供集中费率管理 |
| 欧洲网络型 TMS | **Alpega TMS** | 公开材料：80,000+ verified carriers（29 国网络），费率管理、合同谈判、采购到执行闭环；2026 Gartner MQ 页面有收录声明（具体象限以 Gartner 原报告为准） |

### 1.2 2026 三条明确趋势（仅取与主数据相关的）

1. **主数据从“表格维护”转向“规则 + 生效期治理”**
   - Manhattan 26.2/AI agents 强调读取承运协议/MSA 文本、维护附加费、按生效期批量更新（effective-dated bulk updates），并把变更一致性作为卖点。
   - Blue Yonder 把采购中标费率自动写入 routing guide（“live immediately”），说明**费率主数据必须与执行路由表同源**，不能两套维护。
2. **承运商主数据是“网络 + 合规 + 绩效”的复合对象**
   - E2open 以 30k+ 已连接且 credentialed 的承运商网络作为核心壁垒，承运商创建就带 DOT#、SCAC、3PL 标识与分级认证；
   - Descartes 承运选择同时看合同义务、lane、优先级、成本、历史绩效；
   - 说明承运商主数据除“名称/地址”外，至少需要：外部标识、可服务范围、合规资质/有效期、绩效/认证等级。
3. **区域/线路/设备粒度继续细化，费率向邮编/设备组下沉**
   - Oracle OTM 用 user-defined Regions 支撑 lane、rate offering、rate record、deconsolidation pool、dispatch-level tendering；26C 文档专门说明按 Zone 建费率（region group + rate unit break）；
   - Transporeon NEXT 2026 把指数 relation 细到冷藏、Mega、Jumbo、Long-truck 等设备维度，费率基准到 postal code 级；
   - Manhattan 26.2 将计费重量规则化到 origin/destination/dimensions/weight/volume/loading meters 级别。
4. **设备/装载约束从“车型字典”升级为“设备组模板 + 约束剖面”**
   - Oracle OTM 的 `Equipment Group` 有必填 effective weight、自有 Profile（如 Dry Vans 分组）、leg 级 equipment group profile；
   - SAP TM 以 Resources/Equipment 维护车型、挂车容量、隔舱限制、司机班次，并把容量/重量/兼容性列为主数据类型风险；
   - 这要求主数据模型同时承载“物理容量 + 兼容性 + 温控/危险品”三个维度。

---

## 2. 头部产品主数据对象矩阵

图例：● 原生核心对象；◐ 通过配置/扩展实现或较弱；○ 非重点/依赖外部。

| 主数据域 | SAP TM | Oracle OTM | Manhattan / BY | E2open / Transporeon / Descartes / Alpega | 本平台现状（2026-12-18） |
|---|---|---|---|---|---|
| 业务伙伴/承运商 | ● BP + carrier role；DOT/SCAC 等标识 | ● Carrier / Service Provider | ● Carrier + Procurement/Contract | ● Carrier（DOT/SCAC/3PL 标识、网络认证） | ● `carriers` + `carrier_external_codes` + `carrier_transport_modes`；但下游存在 `carrier_name` 文本与 `party_id` 并存 |
| 承运商能力/合规 | ● 资质/保险/设备兼容 | ◐ Carrier profile / equipment | ● Procurement 绩效 + 资质 | ● DOT/SCAC、credentialed、分级认证 | ◐ `carriers.status` + `carrier_capability`（按名称）；**无 `carrier_qualification`** |
| 运输方式 | ● Mode of Transport | ● Mode / Service | ● Mode | ● 多式联运/公路/仓配 | ● `transport_modes` 表 + 枚举；**无种子数据** |
| 地点/区域/Zone | ● Locations + Transportation Zones | ● Locations + Regions + Zones | ● Location / Region | ● 邮编/区域/覆盖表 | ◐ `locations`（已扩展 4 个地理位）+ `regions` 行政区划；**无 `transport_zones`，lane 的 zone/postal 为自由编码** |
| 运输线路 | ● Transportation Lanes + DDM | ● Lanes（geo hierarchy / region）+ Itinerary | ● Rating/routing lanes | ● Lane / relation（邮编级） | ◐ `transport_lanes`（7 类端点、距离、service、mode）；无有效期、无区域成员、无解析服务 |
| 时效服务 | ● 时效/日程（Schedule 为独立对象） | ● Rate Service + Itinerary Leg | ● Service level | ● Service / 班期 | ◐ `transport_services`（transit/cutoff/calendar）；**无 Schedule 班期** |
| 设备组/车型 | ● Equipment / Vehicle Type | ● Equipment Group + Profile | ● Equipment | ● 设备细分指数（冷藏/Mega/Jumbo 等） | ◐ 复用 `resource` + capability/capacity；**无 `transport_equipment_groups`** |
| 运价合同/附加费 | ● Freight Agreement + Charge Type + Rate Table | ● Rate Offering + Rate Record + Accessorial | ● Contract + Accessorial + 生效期批量 | ● Rate Management + surcharge + multi-currency | ◐ 复用定价引擎（`rate_tables`/`rate_records`/`rate_types`）；**无最低收费记录/适配器/有效期闭环** |
| 最低收费/计费规则 | ● Calculation Sheet / Minimum charge | ● Rate Unit Break + Min Charge | ● Rating rules + chargeable weight | ● 多币种、附加费、体积换算 | ◐ 无 `RT_MIN_FREIGHT`、无 floor 算子；计费重量规则未建 |
| 危险品/温控/商品属性 | ● Dangerous Goods + Materials | ● Commodity / DG | ● Product constraints | ◐ 依赖客户商品主数据 | ● 已有 `dangerous_goods` + `storage_condition`，可由 TM 规则引用（**不重复造**） |
| 资源/司机/车辆/日历 | ● Resources（车辆/司机/班次） | ● Driver / Power Unit / Trailer | ● Fleet / Driver / Carrier resources | ◐ 部分 | ◐ 复用 `resource` + `resource_capability` + `calendar`；缺温控能力与外部车辆/挂车模板 |
| 计划/执行产物 | ● Freight Unit / Freight Order / Stop | ● Order / Shipment / Stop | ● Order / Shipment / Stop | ● Transport Order / Shipment / Stop | ◐ 已有 `freight_orders`（**运费结算单**）；计划侧 `freight_unit`/stop 未建且命名冲突 |
| 配额/份额/分配 | ● Allocation / Business Share | ◐ Allocation / Constraint | ● Procurement allocation | ◐ | ○ 规则模型列入 P3（`TM_QUOTA_SHARE_DEVIATION` 依赖），尚未建模 |
| 月台/预约/交接 | ◐ Appointment（依托 TM/WM） | ◐ Dock / Appointment | ● Appointment Scheduling | ◐ | ● `transport_appointments`/`transport_handovers` 已实现，但引用关系元数据未补齐 |

---

## 3. 对头部产品做法的判断与不照搬项

### 3.1 值得吸收的 5 点

1. **费率与执行路由同源**：Blue Yonder 的“中标即上线”、OTM 的 Rate Offering/Lane/Region 统一关系，说明 lane + rate + routing guide 必须共享同一套区域/设备/承运商主键；本平台当前最大风险是同一承运商存在 `carrier.id` / `party.id` / `carrier_name` 三套口径。
2. **区域与邮编是独立可聚合主数据**：OTM Regions、Transporeon postal code、Descartes coverage table 都说明不能只存自由文本端点；本平台应补 `transport_zone`（成员可到省/市/邮编前缀/Location），lane 端点再做存在性校验。
3. **承运商资质与外部标识要可校验、可过期**：E2open DOT/SCAC、Descartes 多维承运选择、Manhattan 协议生效期，对应本平台需要 `carrier_external_codes`（已有）+ `carrier_qualification`（待建）+ 能力查询接口，而不是只靠 `carriers.status`。
4. **设备组是装载与费率的共同维度**：OTM Equipment Group/Profile、SAP Equipment、Transporeon 设备细分指数都指向独立的设备组主数据；仅靠 `resource_capacity` 无法支撑“planning 前置的设备组筛选”。
5. **生效期与批量变更是一等公民**：Manhattan 把 effective-dated bulk update 做成 AI 卖点，Oracle rate record 按有效期选价；本平台定价引擎已有 `rate_record.valid_from/valid_to`，但缺少不重叠守卫与协议级有效期聚合口径。

### 3.2 不照搬（明确不做）

- 不做承运商公共网络/30k+ 承运商接入与 marketplace（E2open/Alpega 模式）——本平台定位是企业管理软件，承运商目录由租户自维护；保留 `carrier_external_codes` 适配外部网络编码即可。
- 不做 AI 协议文本自动抽取与自动批量调价（Manhattan AI agents）——后续可作为独立增强，不在本轮主数据规格内；但主数据模型预留“协议附件/有效期/批量变更批次”的挂点。
- 不做完整招标/RFQ/业务份额分配（SAP Allocation、Blue Yonder Sourcing）——维持既有规则模型 P3 边界。
- 不照搬 SAP 的 DDM（Distance/Duration Matrix）独立矩阵对象——本平台以 `transport_lanes.distance` + `regions` 为现口径，距离矩阵列为后续可选。

---

## 4. 本平台差距映射（结论）

按“是否阻碍 TM 主数据可用 / 是否造成口径分裂”排序：

| 优先级 | 差距 | 来源对照 | 对应待办 |
|---|---|---|---|
| P0 | `transport_modes` 无种子数据，主数据链在空表上配不起来 | SAP/Oracle/Manhattan 均把 mode 作为必填主数据 | MD-T1 |
| P0 | 计划 `freight_order` 与结算单 `freight_orders` 同名冲突，计划对象未落地 | SAP TM FO/FU/Stop 与结算分离；OTM Order/Shipment/Stop 分离 | MD-T2 |
| P1 | 承运商身份三轨（carrier / party / name），`carrier_capability` 以名称作业务键 | E2open/Descartes 以承运商主键 + 外部标识/绩效为准 | MD-T3 |
| P1 | Region/Zone/Postal 端点不闭环、无 lane 有效期与解析服务 | OTM Regions/Zones、Descartes coverage、Transporeon postal code | MD-T4 |
| P1 | 运价缺最低收费、有效期聚合、适配器与 party/carrier 一致性 | OTM Rate Offering、Transporeon Rate Management、Manhattan 生效期 | MD-T5 |
| P2 | 缺设备组模板与温控/装载兼容能力 | OTM Equipment Group、SAP Equipment、Transporeon 设备指数 | MD-T6 |
| P2 | 缺承运商资质/保险有效期与查询 | E2open credentialed carrier、Descartes 承运选择 | MD-T7 |
| P2 | 预约/交接/结算的引用关系元数据缺失；`delivery_restrictions.service_code` 自由文本 | 头部产品都以结构化主键 + 生效期校验为主 | MD-T8 |
| P2 | 规则参数维度无 carrier/lane 维度，读取服务/状态过滤口径未统一 | SAP/OTM 规则与主数据强绑定 | MD-T9 |
| P2 | 缺少“承运商名称不得作为主数据业务键”的门禁与数据质量监控 | Manhattan/E2open 强调数据治理与变更审计 | MD-T10 |

---

## 5. 参考来源（2026-12 可访问）

- [Gartner Magic Quadrant for Transportation Management Systems（Oracle 公开页，2026-03-30 报告）](https://www.oracle.com/de/scm/logistics/transportation-management/report/)
- [Manhattan Named a Leader in 2026 Gartner Magic Quadrant for Transportation Management Systems](https://www.nasdaq.com/press-release/manhattan-named-leader-2026-gartnerr-magic-quadranttm-transportation-management)
- [Blue Yonder Named a Leader in the 2026 Gartner Magic Quadrant for TMS (19th Consecutive Time)](https://www.businesswire.com/news/home/20260401767012/en/Blue-Yonder-Named-a-Leader-in-the-2026-Gartner-Magic-Quadrant-for-Transportation-Management-Systems-TMS-for-the-19th-Consecutive-Time)
- [Gartner MQ TMS 2026 摘录（SAP 为 Leader 的第三方公开 PDF）](https://lp.shipsy.ai/hubfs/Shipsy%20Content%20Library/Gartner/Gartner%20MQ%20TMS%202026.pdf)
- [SAP Press: Transportation Management with SAP S/4HANA 目录（含 Master Data / Dangerous Goods / Transportation Network）](https://www.sap-press.com/transportation-management-with-sap-s4hana_5575/toc/4841)
- [LeverX: SAP TM Implementation Guide（主数据风险：BP / Lanes DDM / Equipment）](https://leverx.com/en-gb/newsroom/sap-tm-implementation-guide)
- [Oracle OTM 26C Docs: Regions](https://docs.oracle.com/en/cloud/saas/transportation/26c/otmol/planning/power_data/geography/regions.htm)
- [Oracle OTM 26A Docs: Lane Definitions](https://docs.oracle.com/en/cloud/saas/transportation/26a/otmol/planning/power_data/geography/add_new_lane.htm)
- [Oracle OTM 26C Docs: Creating Rates for Zones](http://docs.oracle.com/en/cloud/saas/transportation/26c/otmol/configuration/rates_zones.htm)
- [Oracle OTM Docs: Equipment Group Template](http://docs.oracle.com/en/cloud/saas/transportation/25c/otmol/modeling_network/importing_data/importing_simple_templates.htm)
- [Oracle OTM 26B Docs: Itinerary Leg Manager（Equipment Group Profile）](http://docs.oracle.com/en/cloud/saas/transportation/26b/otmol/planning/itinerary_manager/itinerary_leg_manager.htm)
- [Manhattan Active Transportation Management 2026 Training（base data / contract / rating & routing lanes）](https://www.manh.com/about-us/newsroom/events/2026/manhattan-active-transportation-management-system-training)
- [Manhattan Waypoints 26.2 Release（chargeable weight rules / account coding）](https://www.manh.com/releases/2026/waypoints-supply-chain-execution-26.2)
- [Manhattan Ready-to-deploy AI Agents（carrier agreement / accessorial / effective-dated bulk updates）](https://www.manh.com/en-au/our-solutions/manhattan-active-platform/ready-to-deploy-ai-agents)
- [E2open: 2026 IDC MarketScape for Worldwide TMS（30k+ carriers / $18B freight under management）](https://www.e2open.com/news/press-releases/2026-IDC-MarketScape-for-worldwide-transportation-management-systems)
- [E2open Shipper User Guide: Carrier Creation（DOT# / SCAC / 3PL）](https://knowledge.e2open.com/knowledgecenter/shipper_user_guide/)
- [E2open Shipper Configuration: Carrier Contract（effective date）](https://knowledge.e2open.com/knowledgecenter/knowledgecenter/wp-content/documents/Prod_communication/CloudLogistics_Help/Shipper%20User%20Guide/Configuration.html)
- [E2open LTLConnect（Carrier Scorecard / Certified Carrier Program）](https://www.e2open.com/carrier-marketplace/ltlconnect)
- [Transporeon Rate Management Fact Sheet](https://www.transporeon.com/website/Fact%20Sheet/FactSheet_Rate_Management_PM_EN_final.pdf)
- [Transporeon Rate Benchmark（postal code 级合同费率）](https://www.transporeon.com/en/community/blog/optimize-logistics-decisions-with-rate-benchmark)
- [Transporeon Market Insights（NEXT 2026 lanes / equipment index）](https://www.transporeon.com/de/plattform/freight-marketplace/spediteur-logistikdienstleister/market-insights)
- [Descartes Carrier Selection & Connectivity](https://routinguk.descartes.com/transportation-management/carrier-selection-and-connectivity)
- [Descartes Networked Transportation Management（LTL tariff / coverage / class map）](https://www.descartes.com/content/documents/wp_networked_transportation_management_2015.pdf)
- [Blue Yonder: Freight Procurement（中标费率上线 routing guide）](https://info.blueyonder.com/transportation-management/what-is-freight-procurement)
- [Blue Yonder: Transportation Management Solution](https://info.blueyonder.com/transportation-management/what-is-the-blue-yonder-transportation-management-solution)
- [Alpega TMS 产品页（80,000+ verified carriers / 2026 Gartner MQ 声明）](https://www.alpegagroup.com/en-en/transport-management-system/)
- [Alpega Freight Management / Rate Management](https://www.alpegagroup.com/en-en/transport-solutions/categories/freight-management/)

> 注：以上链接为 2026-12-18 检索时公开可访问材料；Gartner 原文受授权限制，本报告只引用厂商公开声明与公开 PDF 摘录，不将营销口径等同于完整产品能力。
