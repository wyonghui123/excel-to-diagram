# 运输域头部 TMS 产品对照：Manhattan / Blue Yonder / Descartes / Alpega / Transporeon / E2open

> 版本 v1.0 · 2026-11-24 · 性质：只读竞品确认研究（不改代码、不动 schema、不提交）
> 目的：为运输域 P1（承运商档案、运输方式、库位地理位、线路与时效、运价两层）提供 OTM/SAP 之外的第三方佐证，避免只跟着两家走。
> 前序研究：[Oracle Fusion TMS（OTM）](file:///d:/filework/excel-to-diagram/docs/specs/research-fusion-tms-2026-11-24.md)、[SAP TM](file:///d:/filework/excel-to-diagram/docs/specs/research-sap-tm-2026-11-24.md)。
> 证据口径：〔高〕厂商官方文档/帮助中心/产品数据表直述；〔中〕厂商官方产品页、白皮书或开发者文档间接支撑；〔低〕实施商/行业媒体或推断。**未抓到的内容一律写"未取证"，不补字段名。**
> 本次限制：Manhattan 的 `docs.manh.com` 返回空、部分 `/releases` 页触发机器人校验；Blue Yonder 的开发者文档站返回空；Alpega 未检索到公开帮助中心。故这几家的对象细节多为〔中/低〕，已在表中标注。

---

## 0. 结论先行

| # | 结论 | 置信度 / 来源 |
|---|---|---|
| 1 | **承运商普遍是"独立档案 + 合同"两件套，不是业务伙伴角色的一种**。E2open 明设 `Carriers` 对象（含 SCAC、US DOT#、时区、3PL 标记），Descartes 用 carrier profile 承载线路地理、时效与保险；只有 OTM 把承运商物理实现成"带地址的 Location"，SAP 走"BP + 角色"。我们建独立 `carrier` 与两家主流一致，与 OTM/SAP 各有取舍。 | 〔高〕[17][9]；〔中〕[3][10] |
| 2 | **线路"地理层级对"是行业共识，但端点比 OTM 更自由**。Descartes 允许 Country / State / 3 位邮编 / 完整邮编 / City+State / 自定义区域 / Location Number 任意组合；E2open 另有 anywhere 与 9 位邮编、邮编范围。OTM 的"层级排名"是打分实现，不是建模前提。**与 OTM/SAP 的层级对建模一致，端点自由度上是取舍。** | 〔高〕[9][17]；〔高〕OTM [1] |
| 3 | **距离与在途时间没有统一挂法，这是真正的产品取舍**：Descartes 写进 carrier profile，E2open 在合同上选距离源，OTM 挂 Rate Service，SAP 挂 Lane/Schedule。P1 必须显式选一个落点，否则后续接任何一家都要迁移。 | 〔高〕[9][17]；〔高〕[1][2] |
| 4 | **运输方式与设备是两层，不是一张表**。E2open 在合同上选 mode、在费率行上选 equipment type；OTM 是 Transport Mode vs Equipment Group；SAP 是 Mode/Means of Transport vs Equipment Type。"两张表"判断成立。**与 OTM/SAP 一致。** | 〔高〕[17]；〔高〕[1][2] |
| 5 | **运价不是"2 层还是 5 层"的二分，最小公倍数是 3 层**：合同头 → 线路价 → 附加费。E2open 是 Carrier→Contract→Rate/Accessorial，Descartes 是 Contract→Rate base/line→Accessorial，OTM 是 Offering→Record(+Accessorial)，SAP 是五层。我们的"报价头 + 线路价"正确，但要把附加费显式作为第三层。**与两家一致，SAP 更细属取舍。** | 〔高〕[17][9]；〔高〕[1][2] |
| 6 | **最低收费是普遍能力，不是可选项**。E2open 费率行明确有 `minimum cost`，Descartes 有 deficit rating（跳档更便宜时按跳档计），Transporeon 的费率查询含燃油/附加费与体积换算。P1 若不落 `min_charge`，上线即失真。**与 OTM/SAP 一致。** | 〔高〕[17]；〔中〕[9][13] |
| 7 | **独立的 Service Level 对象在上述各家均未取证**。Blue Yonder 只说"平衡 service levels"，Manhattan 只说"改善 service levels"，E2open 把服务写进合同名（如 Economy LTL）与 Routing Guide，Descartes 把时效塞进 carrier profile。只有 OTM 有显式 Rate Service。 | 〔中〕[3][5][17][9]；〔高〕[1] |
| 8 | **取送货点复用地点主数据是共识，但没有一家要求经纬度必填**。E2open 的 lane 可落到 specific location，Descartes 用 Location Number，距离靠 PC Miler / 直线×迂回系数。经纬度是距离引擎的输入，不是地点主数据的准入条件。**较 OTM/SAP 更宽松，属取舍。** | 〔高〕[17][9] |
| 9 | **月台/时间窗在可取证的产品里都是独立模块或平台能力**：Descartes 有独立 Dock Appointment Scheduling，Alpega 有 Smart Booking 时间窗模块，Manhattan 把月台与场院并入统一执行平台。没有一家把月台塞进 lane 或 rate。**与 OTM/SAP 的模块边界不同，属取舍。** | 〔中〕[8][11][3] |
| 10 | **对 P1 的判断**：承运商、运输方式、地点、运价两层的方向正确；需要修的是"lane 端点字段化"与"计价基准/最低收费落在费率行"，以及把时效做成轻对象而非承运商属性。 | 〔推断〕本文件 §3 |

### 0.1 取证强度分布（先看这张表再读结论）

| 产品 | 实际抓到的材料 | 对象级证据 | 本文件对其最高置信度 |
|---|---|---|---|
| Manhattan Active TM | 产品页 + 26.2 发布说明 | 只有功能口径，无字段表 | 〔中〕 |
| Blue Yonder TM | 产品页 + 优化页 + 官方 FAQ | 合同与费率关系清楚，无对象表 | 〔中〕 |
| Descartes TM | 产品页 + 官方白皮书 | 有 lane 端点、费率基准、附加费明细 | 〔高〕 |
| Alpega TMS | 产品页 + Smart Booking 页 | 合同/招标/时间窗，无字段表 | 〔中〕 |
| Transporeon | 费率产品页 + Fact Sheet + 两篇官方页 | 费率结构清楚，无承运商对象 | 〔高/中〕 |
| E2open TMS | 产品页 + Shipper User Guide | 有 Carrier/Contract/Rate/Accessorial 操作级细节 | 〔高〕 |

---

## 1. 六问对照表

| 产品 | Q1 承运商主数据 | Q2 线路表达与距离/时效 | Q3 方式与设备 | Q4 运价模型 | Q5 服务等级对象 | Q6 地点模型 |
|---|---|---|---|---|---|---|
| **Manhattan Active TM** | 独立承运商档案 + 合同/采购；SCAC 放哪层未取证 | 产品口径有 lane/route，端点与距离归属未取证 | mode 选择与装载优化分离；表结构未取证 | 合同 + "carrier flex rates"；层数与附加费未取证 | 仅有 service level 说法，独立对象未取证 | 与 WMS/Yard 同平台；取送点复用未取证 |
| **Blue Yonder TM** | 承运商合同与中标费率集中管理；主表形态未取证 | 按 carrier lane + rate 取价（非官方）；端点未取证 | 优化覆盖 mode/route/carrier/capacity；两表未取证 | 招标中标→tariff→执行价；附加费/最低收费未取证 | 强调平衡 service levels；独立对象未取证 | 与 BY WMS 同栈；复用与坐标要求未取证 |
| **Descartes TM** | carrier profile 承载线路地理、时效、保险；SCAC 未取证 | 端点 7 类任选组合；距离用外部引擎，时效写入档案 | mode 规则在合同/费率层，equipment 作计价维度 | Contract→Rate base/line→Accessorial；含最低与亏损计价 | 无独立对象；服务是取价维度，时效在档案 | Location Number 可作端点；月台为独立模块 |
| **Alpega TMS** | 承运商合同/招标/评分；主表字段未取证 | 按 lane 计划与取价；端点未取证 | 建网时映射 lane/mode/carrier；设备未取证 | 合同价 + 招标 + 自动匹配费率；结构未取证 | 未取证 | Smart Booking 时间窗模块（TMS 内） |
| **Transporeon** | 网络侧承运商接入；主数据未取证 | 费率区按 lane、承运商、服务特征触发 | 计价按目的地、车辆类型、附加费 | 集中费率库、多币种、燃油/附加费、版本历史 | 价格与服务等级并列比较；对象未取证 | 未取证 |
| **E2open TMS** | 独立 Carrier 对象；SCAC/DOT# 为属性 | Lane 端点 6 类；距离源在合同上；在途时间未取证 | 合同选 mode，费率行选 equipment type | 3 层：Carrier→Contract→Rate/Accessorial；有 minimum cost | 无独立对象；服务在合同名与 Routing Guide | Lane 可到 specific location；时区在承运商上 |

---

## 2. 分问题详述

### 2.1 Q1 承运商主数据

- **E2open**：`Carriers` 是独立对象，新建时必填名称与至少一个门户用户；SCAC 与 US DOT# 是可选属性（可勾选 "not available"），另有承运商时区、EDI 编码、Pronumber 格式、是否 3PL。承运商同名时系统提示"导入网络中既有承运商"，说明主数据是"网络级 + 租户档案"。〔高〕[17]
- **Descartes**：carrier profile 里可以定义 lane / zone 的地理口径与 transit time，还能管保险有效期，且只向保险有效的承运商招标。承运商档案因此同时承担部分"线路与时效果"的职责。〔高〕[9]
- **Manhattan / Blue Yonder / Alpega**：都明确有"承运商管理 + 合同/寻源"能力（Manhattan 的 Procurement 自动管合同，Blue Yonder 的 Logistics Procurement 把中标价变成 tariff，Alpega 明确"TMS owns the carrier: contracts, tendering, scoring"），但公开材料没有给出承运商表与合同表的字段边界。〔中〕[3][7][10]
- **建议**：保持独立 `carrier` 主表 + 地址子表；SCAC/DOT# 作为属性并允许多编码（同一承运商多 SCAC 的场景真实存在），不要拿 SCAC 当业务主键。另加 `network_ref`（可空）用于未来接入承运商网络。

### 2.2 Q2 线路（Lane）

- **Descartes**：给出最完整的端点清单——Country、State、3 位邮编、完整邮编、City+State、自定义区域（Custom Region）、Location Number，且"可任意组合"；距离来源为 PC Miler、Rand McNally 或直线×迂回系数；transit time 可写进 carrier profile。〔高〕[9]
- **E2open**：lane 由费率行的起点/终点构成，端点可为 anywhere、country、state、city、zip（3/5/9 位或范围）或 specific location；距离不由 lane 自带，而是在合同上选距离源（PC Miler / OSRM / Distance Guide / Google Maps / MileMaker）。在途时间未取证。〔高〕[17]
- **Transporeon**：费率区（rate zones / freight cost lines）由 lane、承运商与服务特征共同触发，说明 lane 是取价的输入维度之一，而非独立主数据。〔中〕[15]
- **Manhattan / Blue Yonder / Alpega**：产品口径均出现 lane/route，Blue Yonder 的非官方资料称按 lane + mode + equipment type + carrier 组合取价，但端点与距离归属未取证。〔低〕[6][21]
- **建议**：保持"地理层级对"，但把端点存成"层级 + 编码"（如 `from_level=POSTAL3, from_code=200`），不要外键到 `location`；同时允许自定义区域。距离放在合同/lane 的可选字段，并允许配置外部距离源，不要把距离写死成必填。

### 2.3 Q3 运输方式与设备

- **E2open**：合同头选 mode；费率行可选 equipment type 与 freight terms。两层分离是明确证据。〔高〕[17]
- **OTM**：Transport Mode 是独立轻主数据，Equipment Group 承载容积/载重/尺寸，Equipment Type 只是组上的代码信息。〔高〕[1]
- **SAP**：Transportation Mode 与 Means of Transport 在上一层，Equipment Type / Equipment Group 在资源层。〔高〕[2]
- **MercuryGate**（补充证据）：开发者文档把 Modes（LTL/TRUCKLOAD/AIR/OCEAN/RAIL/SMALL_PACKAGE/DRAYAGE/CARTAGE/INTERMODAL）与 Equipment（TRAILER_40、FLATBED 等）定义为两套独立取值域，另有 Package Types。〔中〕[19]
- **建议**：维持两张表。mode 做受控枚举（含 parcel/rail/air/ocean/drayage），equipment type 单独一张表承载容量/尺寸/温控；**容量字段放 equipment，不放 mode**。

### 2.4 Q4 运价模型

- **E2open**：三层结构最清晰。Carrier → Contract（名称、生效/到期、mode、距离源、关联合约公司）→ Rate（起点/终点、rate type、min cost、equipment type、freight terms、criteria、生效/到期）+ Accessorial。rate type 有 Flat、Per Distance、Per Stop、Per Pallet、Per Weight、Per Hundredweight、SMC Rateware；criteria 可按 Weight / Volume / Pallets / Distance / Dimensional Size / Units 分档；附加费成本型有 Flat、Per Distance、Percentage、Stop Off。〔高〕[17]
- **Descartes**：合同可管理多式协议与数百万条费率行；支持 referential rate management（一套 tariff 供多份承运商合同引用，调一条 lane 影响所有引用合同）；计价基准含 $/distance、$/weight、$/quantity、$/container type 及其矩阵；附加费含 $/stop、$/shipment、$/unit、$/weight multiple、$/volume、% of base；支持 dim weight、密度与 deficit rating。〔高〕[9]
- **Transporeon**：集中费率库支持多币种、燃油与其他附加费、体积换算，费率表与结构可自定义，保留历史版本与审批流。〔高〕[13][12]
- **Manhattan**：26.2 官方发布说明提到 "carrier flex rates"，并可按起终点、尺寸、重量、体积、装载米计算计费重。〔中〕[4]
- **建议**：保持两层（报价头 + 线路价），但线路价行必须能表达"计价基准 + 分档 + 最低收费"三件事；若分档用子表，代价是行数膨胀，建议用同一张表的 `tier_from/tier_to` 表达。

### 2.5 Q5 时效 / 服务等级

- **没有一家被取证到独立的 Service Level 主数据**。E2open 把服务写进合同命名（示例 "FedEx Freight - Economy LTL"），并用 Routing Guide 决定用哪份合同；Descartes 把 transit time 放进 carrier profile；Blue Yonder 与 Manhattan 只在产品页提"service levels"，无对象定义；Alpega 未取证。〔中〕[17][9][3][5][10]
- **OTM 是唯一显式实现**：Rate Service 承载算法、日历与等待惩罚，被 Rate Offering/Record 引用。〔高〕[1]
- **MercuryGate** 的服务等级是一套取值域（STANDARD / PRIORITY / EXPEDITED / GUARANTEED / DEFERRED / SAME_DAY / NEXT_DAY_* / SECOND_DAY_* / GROUND 等），随运价请求返回，更像"费率响应上的服务码"，未见独立对象。〔中〕[19]
- **建议**：P1 建轻量 `service_level`（code、transit_days、cutoff_time、可选日历），由 lane 与 rate_record 引用；不要把时效写进 carrier 主表（那是 Descartes 的取舍，不适合我们多承运商比价）。

### 2.6 Q6 库位 / 地点模型

- **E2open**：lane 端点可落到 specific location，说明取送点直接复用地点编号；承运商对象上有 time zone 字段（时区在承运商侧，不在地点侧）；经纬度未取证。〔高〕[17]
- **Descartes**：Location Number 是合法端点类型；dock appointment scheduling 是 Delivery Management Suite 的独立模块，与运价、lane 解耦。〔高/中〕[9][8]
- **Alpega**：Smart Booking 做时间窗管理，可按货物类型与参数配置时段长度，并沟通到离场时间，属 TMS 套件内的时间窗模块。〔中〕[11]
- **Manhattan**：与 WMS/Yard 同一平台，"dock door to customer door"；26.2 提到自动化入库预约与统一包裹/干线追踪，但取送点是否直接复用 WMS 库位未取证。〔中〕[3][4]
- **建议**：P1 复用现有仓库/库位/地点主数据，但只强制 `country + postal_code + timezone`，经纬度可空；月台预约不并入 P1（与 Descartes/Alpega 的模块化做法一致）。

### 2.7 跨产品一致性矩阵（哪些是共识，哪些是取舍）

| 判断项 | 共识（≥3 家） | 分歧 | 对 P1 的含义 |
|---|---|---|---|
| 承运商是否独立对象 | E2open、Descartes、Manhattan、Blue Yonder、Alpega 均按独立承运商档案管理 | OTM 实现为 Location、SAP 实现为 BP + 角色 | 独立表正确，无需改 |
| lane 端点粒度 | Descartes 与 E2open 都支持国家→州→城市→邮编→地点多级，并允许自定义区域 | OTM 用层级排名计分；SAP 允许 Location/Zone | 层级 + 编码，不绑库位外键 |
| 距离归属 | Descartes 放档案、E2open 放合同、SAP 放线路、OTM 放服务 | 四家四种落点，无行业统一 | P1 放 lane/合同的可选字段，可配外部距离源 |
| 运价最小层数 | E2open、Descartes、Transporeon 都有"合同/费率/附加费"三段 | OTM 两层 + 类型元数据；SAP 五层 | 两层 + 附加费第三层 |
| 服务等级对象 | 仅 OTM 有显式 Rate Service | 其余用合同名、服务码或档案字段 | P1 用轻对象，不做算法 |
| 月台/时间窗归属 | Descartes 独立模块、Alpega Smart Booking 模块、Manhattan 平台内 | 三家三种归属，但没有一家放进 lane/rate | P1 不并入，留接口 |

**一致性小结**：六家里真正"必须跟随"的只有三条——承运商独立、mode 与 equipment 分开、运价至少三层（含附加费）；其余都是产品取舍，应按我们自己的维护能力选。

---

## 3. 对 P1 规格的 5 条修正建议

| # | 改什么 | 为什么 | 代价 |
|---|---|---|---|
| **P1-R1** | **保持** `carrier` 独立主表 + 地址子表；**新增** `network_ref`（可空）与 `timezone` 两个字段；SCAC/DOT# 允许多值 | E2open 承运商对象天然带时区与网络导入语义；Descartes 档案承载线路地理与保险。SCAC 当主键会在多编码/无编码承运商上直接卡住 | 2 个可空字段 + 1 条唯一性规则；接网络时需去重策略 |
| **P1-R2** | **改**：lane 端点从 `location_id` 外键改为 `from_level/from_code/to_level/to_code` 四字段，允许 LOCATION / POSTAL3 / POSTAL5 / CITY / STATE / COUNTRY / ZONE 七类 | Descartes 7 类端点、E2open 6 类端点都不要求端点是库位；OTM 也只是层级对计分。硬绑库位会让"华东→华南"这类区域价无法表达 | 费率匹配需写层级优先级函数；索引从单列变复合；历史数据要回填 |
| **P1-R3** | **改**：在线路价行增加 `rate_basis`（flat / per_distance / per_weight / per_pallet / per_volume / per_container / matrix）、`tier_from/tier_to`、`min_charge` 三组字段，不新开阶梯表 | E2open 的 rate type + criteria + minimum cost、Descartes 的 $/distance、$/container、matrix 与 deficit rating 证明这是最小集。缺最低收费会直接算错小票货 | 同一 lane 多档 = 多行；按 lane 聚合的报表要重写 |
| **P1-R4** | **改**：时效不挂承运商，新建轻量 `service_level`（code、transit_days、cutoff_time、可选 calendar），由 lane 与 rate_record 引用；不做 OTM 式算法型 Rate Service | 上述各家无一取证到 Service Level 重对象；E2open 用合同名、Descartes 用档案、MercuryGate 用服务码。轻对象足够支撑 P1，且可映射到 OTM/SAP | 未来接 OTM 需字段映射；P1 无法做"按路况动态时效" |
| **P1-R5** | **保持**复用仓库/库位主数据并**改**：只强制 `country/postal_code/timezone`，经纬度可空；月台预约明确不进 P1 | E2open 可到 specific location、Descartes 用 Location Number，均不要求坐标；月台在 Descartes/Alpega/Manhattan 都是独立模块或平台能力，塞进 lane/rate 会污染模型 | 无坐标时距离依赖外部引擎（调用成本）；月台需求后置到 P2 |

> 另有一条**保持**：运输方式与设备继续做成两张表（mode 受控枚举 + equipment 容量/尺寸），与 E2open、OTM、SAP 三方一致，无修正必要。

**P1 明确不跟进的 3 项**（避免把竞品能力当成规格）：

| 不跟进项 | 竞品出处 | 理由 |
|---|---|---|
| 在线招标/寻源工作流 | Blue Yonder Logistics Procurement、Alpega 招标、E2open 采购服务 | P1 只建档案与价格底座，寻源是 P2/P3 的业务流程 |
| 共享费率库多合同复用（referential rate management） | Descartes 白皮书 | 需要"费率模板 + 合同引用"的额外抽象，P1 数据量不足 |
| 承运商门户与 AI Agent | E2open 门户用户、Manhattan 26.2 自动化 agent | 依赖账号体系与运行数据，先不做 |

---

## 4. 参考来源

> 类型：〔官方〕厂商官网/官方文档/官方发布说明；〔官方文档·第三方托管〕内容为厂商白皮书但托管在非厂商域名；〔非官方〕实施商或行业媒体，仅作交叉印证。
> 仅列本次实际抓取成功的 URL；抓取失败者不列（Manhattan `docs.manh.com` 与 Blue Yonder `docs.blueyonder.com` 返回空，Alpega 未检索到公开帮助中心）。

[1] 【内部交叉引用】Oracle Fusion TMS（OTM）研究，2026-11-24 — file:///d:/filework/excel-to-diagram/docs/specs/research-fusion-tms-2026-11-24.md
[2] 【内部交叉引用】SAP TM 研究，2026-11-24 — file:///d:/filework/excel-to-diagram/docs/specs/research-sap-tm-2026-11-24.md
[3] 【官方】Manhattan Active Transportation Management 产品页（carrier/rate/route/load、mode and carrier selection、contract management、dock door to customer door） — https://www.manh.com/solutions/supply-chain-management-software/transportation-management-system
[4] 【官方】Manhattan Waypoints Supply Chain Execution 26.2 发布说明（TO 行/包裹级计费重、carrier flex rates、统一包裹与干线追踪、自动化入库预约） — https://www.manh.com/releases/2026/waypoints-supply-chain-execution-26.2
[5] 【官方】Blue Yonder Transportation Management 产品页（优化 modes/routes/carriers/hubs/rates/capacity、service levels） — https://blueyonder.com/solutions/transportation-management
[6] 【官方】Blue Yonder Transportation Optimization and Load Planning 页（multi-mode、last mile、load planning） — https://blueyonder.com/solutions/transportation-management/transportation-planning
[7] 【官方】Blue Yonder FAQ：What is Blue Yonder Logistics Procurement（承运商合同、carrier lanes and rates、中标价转 tariff） — https://info.blueyonder.com/transportation-management/what-is-blue-yonder-logistics-procurement
[8] 【官方】Descartes Transportation Management 产品页（含独立 Dock Appointment Scheduling 模块） — https://www.descartes.com/solutions/transportation-management?language=en
[9] 【官方文档·第三方托管】Descartes Networked Transportation Management Solution 白皮书（lane 端点 7 类、距离源、carrier profile 含 zone/transit time/保险、contract/rate/accessorial、referential rate management、deficit rating） — https://device.report/m/8145efa697496eec9f0256105e56c277b8cc637644aa723f029283e097d46f2f.pdf
[10] 【官方】Alpega TMS 产品页（lane/mode/carrier base、合同/招标/评分、按 lane 取价） — https://www.alpegagroup.com/en-en/transport-management-system/
[11] 【官方】Alpega Smart Booking 时间窗管理页 — https://www.alpegagroup.com/en/tms/solutions/smart-booking
[12] 【官方】Transporeon Freight Rate Management 产品页（集中费率库、多币种、附加费、历史数据） — https://www.transporeon.com/en/platform/transport-execution-visibility-hub/shipper/rate-management
[13] 【官方】Transporeon Rate Management Fact Sheet（PDF：费率查询引擎、多币种、燃油附加费、体积换算、可自定义费率结构） — https://www.transporeon.com/website/Fact%20Sheet/FactSheet_Rate_Management_PM_EN_final.pdf
[14] 【官方】Transporeon No-Touch Order 页（按合同价与目的地、车辆类型、附加费计价） — https://www.transporeon.com/en/platform/transport-execution-visibility-hub/shipper/no-touch-order
[15] 【官方】Transporeon 博客：跨模式运输自动化（rate zones / freight cost lines 由 lane、承运商、服务特征触发） — https://www.transporeon.com/en_US/community/blog/automate-transports-across-all-modes-and-flows
[16] 【官方】E2open Transportation Management 产品页（多式联运、承运商采购、比价、结算、5 万承运商网络） — https://www.e2open.com/logistics/transportation-management
[17] 【官方】E2open Knowledge Center：Add Carrier, Setup Carrier Contract, and Add to Routing Guides（Carrier 字段、Contract 字段、lane 端点 6 类、距离源、rate type、criteria、minimum cost、accessorial 成本型） — https://knowledge.e2open.com/knowledgecenter/knowledgecenter/wp-content/documents/Prod_communication/CloudLogistics_Help/Shipper%20User%20Guide/Add_Carrier,_Setup_Carrier_Contract,_and_Add_to_Routing_Guides.html
[18] 【官方】E2open Transportation Procurement Services 页（lane data aggregation 与承运商 bidding） — https://www.e2open.com/by-need/transportation-procurement-services/
[19] 【官方开发者文档·beta】MercuryGate Standard Data and Codes（Modes、Service Levels、Equipment、Package Types 取值域） — https://qa-api-docs.mercurygate.net/documentation/standard-data.html
[20] 【官方开发者文档·beta】MercuryGate API 文档首页（Rating API：contracted rates 与 quote 的区别、有效期） — https://qa-api-docs.mercurygate.net/documentation/
[21] 【非官方】bluegistics：Blue Yonder TMS tariff management（按 lane、mode、equipment type、carrier 组合取价） — https://bluegistics.com/route-planning-which-tms-capabilities-not-using/

---

## 5. 补遗（2026-11-24 二次）：计划对象模型

> 前四节覆盖主数据与运价；本节只补「计划/执行单据与停靠」的对象链，用于校准 `freight_unit / freight_order / stop` 三层。

### 5.1 取证

| 产品 | 对象链 | 证据 | 置信度 |
|---|---|---|---|
| **MercuryGate** | Order → **Shipping Order**（含 stops）→ Load | REST 路径 `/tms/v1/shipping-orders/{primaryReference}/stops/{stopId}/...` | 〔高〕路径级 |
| **Infor LN** | **Load → Shipping Container → Shipment → Shipment Line** | 官方帮助「Shipments and loads」：load 含一个或多个 container，container 含一个或多个 shipment，shipment 含行 | 〔高〕 |
| **oTMS** | 订单 → **运单**（整合/分配）→ 车次/司机；可多级分包 | 官方 API「订单导入」；产品页「订单整合及分配」「多级分配到下游分包商和司机」；Handover/Handshake 扫码交接 | 〔中-高〕 |

### 5.2 三个结论

1. **执行单据挂 stops 是共识**。MercuryGate 的 shipping order 直接挂 stops；OTM 的 shipment、SAP 的 FO 同理。我们的 `freight_order_stop` 方向正确。
2. **`Load` 是「装车/车辆」维度的上一层，但各家命名不统一**。Infor LN 明确 Load → Container → Shipment；OTM 用 Shipment Group / Work Assignment、SAP 用 TU / 装载空间做同类事。**自营「一趟一 FO」不需要 load 层；只有「多 FO 同车」才需要，留 P3。**
3. **订单→运单整合是通用动作，且可多级分包**。oTMS 明确按最低成本 / 时效 / 自定义规则自动分配，并支持分包商与司机多级指派。这验证 `freight_unit → FO line` 的拆分方向；但**多级分包不属于自营范围**。

### 5.3 落地提醒

oTMS 的 Handover / Handshake 是移动端扫码交接，实时产生货物流转数据——与 `transport_handover` 同构。差别是它把交接当**移动端事件**而非后台表；我们的 handover 必须配移动端入口（扫码/拍照/签名），否则现场不会用。

### 5.4 对附录 A 的影响

- 四层对象不变：`freight_order / stop / freight_unit / line`。
- 明确不做 `load`：一趟 = 一个 FO；多 FO 同车留 P3。
- `transport_handover` 增加「移动端扫码」为交互要求（非 schema 字段）。

### 5.5 本节来源

[22] 【官方 API 文档】MercuryGate TMS API（shipping-orders 下挂 stops） — https://qa-api-docs.mercurygate.net/documentation/api-docs
[23] 【官方帮助】Infor LN「Shipments and loads」（Load → Shipping Container → Shipment → Shipment Line） — https://docs.infor.com/ln/10.3/en-us/lnolh/help/wh/onlinemanual/000351.html
[24] 【官方 API】oTMS 订单导入 — https://open.otms.com/docs/html/order_import.html
[25] 【官方产品页】oTMS Manage Shipments（订单整合及分配、多级分包、报价比价） — https://www.otms.com/products/product-feature/manage-shipments/
[26] 【官方白皮书】oTMS 数字化运输白皮书（Handover/Handshake 扫码交接） — https://www.otms.com/wp-content/uploads/2018/11/oTMS-2018%E6%95%B0%E5%AD%97%E5%8C%96%E8%BF%90%E8%BE%93%E7%99%BD%E7%9A%AE%E4%B9%A6.pdf
