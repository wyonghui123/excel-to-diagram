# SAP Transportation Management（SAP TM）研究：对象模型、主数据分层与仓储边界

> 版本 v1.0 · 2026-11-24 · 性质：只读研究（不改代码、不动 schema、不提交）
> 定位：本系列第 4 篇。前三篇是 [Fusion WMS 深度研究](file:///d:/filework/excel-to-diagram/docs/specs/research-fusion-wms-deep-dive-2026-11-23.md)、[Oracle Fusion TMS（OTM）研究](file:///d:/filework/excel-to-diagram/docs/specs/research-fusion-tms-2026-11-24.md)、[SAP 工厂内主数据](file:///d:/filework/excel-to-diagram/docs/specs/research-sap-factory-masterdata-2026-11-24.md)。
> 本篇回答：SAP TM 有哪些对象、主数据怎么分层、与 EWM/场院/月台的交接点在哪、和 OTM 的本质差异是什么。
> 证据口径与限制：SAP Help Portal（help.sap.com）为 JS 渲染，本次抓取返回空壳，**未能直接引用其正文**。因此证据来自 SAP 官方产品页与官方 PDF、SAP PRESS（SAP 官方合作出版方，作者含 SAP TM 产品专家）、以及 SAP 合作咨询方公开文章。置信度：〔高〕官方文档/产品页直述；〔中〕官方出版物或多个二手来源一致；〔低〕推断或未核实。
> 版本命名提醒：本次**未核实到「S/4HANA 2026」发布**。官方材料给出的节奏是 2023 → 2025；"2027"属推断，见 §8 Q8。

---

## 0. 结论先行

| # | 结论 | 证据 |
|---|---|---|
| 1 | **SAP TM 在 S/4HANA 里是一个可嵌入的能力，不是一个独立产品**。自 S/4HANA 1709 起 TM 随 S/4HANA 交付，官方名称为 "SAP S/4HANA Supply Chain for Transportation Management"；另有 decentralized（独立 S/4HANA TM 实例）与旧版 SAP TM 9.x（NetWeaver/SCM 独立系统）两种形态。 | 〔中〕[15][16][17] |
| 2 | **9.x 有明确死线**：standalone SAP TM 9.6 主流维护 2027-12-31 结束（与 ECC 同日），延长维护可到 2030；decentralized S/4HANA TM 不受此限。 | 〔中〕[16][19] |
| 3 | **许可分两档，决定了能力边界**：Basic Shipping 含在 S/4HANA 标准许可内，只面向发货人、只做"交货单驱动的后置计划 + 手工计划 + 手工选承运商 + 基础运费与结算"；**不含 Transportation Cockpit，也不支持自动创建 Freight Order**。Advanced（官方许可名 **Advanced Shipping and Receiving，ASR**；部分合作方材料称 Professional）才有优化器、装载计划与 LSP 场景。 | 〔中〕[15][17][9] |
| 4 | **核心对象链是「需求 → 计划单元 → 执行单据 → 结算单据」四段**：运输需求（TRQ，order-based 或 delivery-based）→ Freight Unit（FU）→ Freight Order（FO）/ Freight Booking / Forwarding Order → Freight Settlement Document（FSD）。 | 〔中〕[17][10] |
| 5 | **FU 描述"需求"，FO 描述"执行"**：FO 可含多个 FU（合并），一个 FU 也可拆到多个 FO（拆分）；FU 由 Freight Unit Building Rules 从源单据生成。 | 〔中〕[17][9] |
| 6 | **主数据是三簇，不是一张大表**：①运输网络（BP / Location / Transportation Zone / Transportation Lane / Schedule / Transshipment Location）②资源（Transportation Mode / Means of Transport / Equipment Type / Vehicle / Container / Calendar）③商务（Freight Agreement / Calculation Sheet / Charge Type / Rate Table / Scale）。 | 〔中〕[10] |
| 7 | **运价是五层且顺序敏感**：Agreement 定合同与有效期 → Calculation Sheet 定"哪些费用、按什么顺序算" → Charge Type 定费用性质 → Rate Table 定价格 → Scale 定阶梯。Calculation Sheet 的行序即计算顺序，百分比型附加费必须排在基价之后。 | 〔中〕[18][10] |
| 8 | **状态是多维的，且另有 block 与 exception 作为控制层**：执行单据状态按生命周期、计划、执行、货物移动、开票、结算等维度分别维护，文档中各自可查；单据还可被计划/执行 block，异常用 exception 记录。具体值域未取到官方原文（Q1）。 | 〔中/低〕[10][19] |
| 9 | **结算分买卖两侧**：买付侧 FSD 与 Freight Order 是 **n:m**（不再像 LE-TRA 的 1:1），落到 MM 发票校验并进 FI/CO；卖付侧（LSP/开票给客户）用 Forwarding Settlement Document 走 SD 开票。 | 〔中〕[17][11] |
| 10 | **门资源与月台排程不在 TM 核心里**：EWM 自带 **Dock Appointment Scheduling**（管 loading point / door 的日历与时段）；SAP Yard Logistics 做预约计划与 gate-in/out；SAP Business Network Freight Collaboration 提供承运商自助预约；LGM（SaaS）也把 dock appointment scheduling 作为卖点。**但 TM 计划可以把月台预约窗当作约束读取**（"计划层 vs 执行层"分工），TM 自身只保留 FO 上的计划/实际时间。 | 〔中/高〕[13][6][7][3][24] |
| 11 | **TM↔EWM 集成有两代**：旧版以 Transportation Unit 为桥（TM 的 FO 与 EWM 的 TU 双文档）；**ASR（Advanced Shipping and Receiving）**以 FO 为两侧唯一文档，并区分「运输主导 / 仓储主导」两种控制模式。 | 〔中〕[14][12][11] |
| 12 | **优化器叫 VSR（Vehicle Scheduling and Routing）**：目标函数 = 固定车辆成本 + 距离成本 + 时间成本 + 惩罚成本，硬约束（载重/危险品/时间窗）与软约束（用惩罚系数折中）分开建模；与 OTM 的 bulk plan 属同类元启发式求解。 | 〔中〕[19][10] |
| 13 | **事件与追踪是外挂组件**：SAP Event Management 自 2021 起提供 S/4HANA add-on（不再需要独立 NetWeaver 安装）；SAP Business Network Global Track and Trace 是云端选择，且有两种许可范围。 | 〔中〕[12] |
| 14 | **与 OTM 最大的三点差异**：①对象链与"可计划单元"的切法不同（OTM Order Release vs SAP FU，且 SAP Basic 只做交货单驱动）；②**月台归属不同**（OTM 26C 把 Dock Manager 做进 TMS；SAP 放在 EWM/场院/网络）；③结算链不同（OTM 自带 Invoice→Match→Voucher；SAP 用 FSD 复用 MM/FI）。 | 〔推断，基于 1–13 与 [20]〕 |
| 15 | **对本平台最关键的三个判断**：承运商与线路必须先建"主数据"，运价可后置；月台/门只能存一份且应留在 WMS 域；TM 侧只接收 WMS 的 Check-In/门/装车/收货事实，不反向记录箱内明细。 | 〔推断〕 |

---

## 1. 产品边界与版本地图

### 1.1 产品与版本

| 名称 | 形态 | 关键事实 | 依据 |
|---|---|---|---|
| **SAP S/4HANA TM（embedded）** | 与 S/4HANA 同库同实例 | 自 1709 起可用；共享主数据、无复制、升级跟随 S/4HANA；含 Basic Shipping，ASR（Advanced）需另购许可 | 〔中〕[15][17] |
| **SAP S/4HANA TM（decentralized / side-by-side）** | 独立 S/4HANA TM 实例 | 通过接口连一个或多个 ERP（含 ECC 与非 SAP）；适合多 ERP、全球高运量；有独立发布与升级节奏 | 〔中〕[15][17] |
| **SAP TM 9.6（standalone）** | NetWeaver/SCM 独立系统 | 与 ECC 同日：主流维护 2027-12-31 结束，延长维护 2028–2030；功能被 S/4HANA TM 取代 | 〔中〕[16][19] |
| **SAP S/4HANA 2023** | 私有云/本地发布 | FPS 每年 3 个；S/4HANA 2023 起主流维护由 5 年延长到 7 年 | 〔高〕[8] |
| **SAP S/4HANA 2025** | 私有云/本地发布 | 官方材料写明 Q4-2025 发布，含新技栈；FPS01 于 2026-03，TM 侧引入 Joule 处理运费单据 | 〔高/中〕[8][15] |
| **SAP Business Network Freight Collaboration** | 云端 SaaS（网络侧） | 承运商询价/招标、FO 协同、单证交换（B/L 等）、**dock appointment scheduling 与 gate check-in/out**、POD 里程碑 | 〔高〕[7] |
| **SAP Business Network Global Track and Trace** | 云端 SaaS | 协同追踪；作为 Freight Collaboration 一部分时只支持固定事件集，独立许可时可自定义事件 | 〔中〕[12] |
| **SAP Event Management（EM）** | 私有组件 | 2021 起提供 S/4HANA add-on，功能等同 TM 9.2 的 NetWeaver 版；管事件处理器、事件消息、状态与 KPI | 〔中〕[12] |
| **SAP Yard Logistics** | 独立云应用 | 场院管理：预约计划与 check-in、gate-in/gate-out、场内作业（调车/装卸资源）、移动执行；按 TU 进出场单据计费 | 〔高〕[6][14] |
| **SAP Transportation Resource Planning（TRP）** | 独立解决方案 | 与承运商做运力/资源计划（容量协议、可用性），与 TM 集成；非 TM 内功能 | 〔中〕[10] |
| **SAP Logistics Management（LGM）** | BTP 上的新 SaaS | 面向中小型站点的仓配一体：仓储执行 + 运输调度 + 网络协同 + Joule；与 SAP Cloud ERP Private 的 TM/EWM 互操作；含 dock appointment scheduling | 〔高〕[3][4][5] |

### 1.2 能力归属：哪些在 TM、哪些不在

| 能力 | 归属 | 说明 | 依据 |
|---|---|---|---|
| 运输需求、计划、优化、选承运商、招标 | **TM**（Advanced 才有优化器与 Cockpit） | Basic 仅手工计划与手工选承运商 | 〔中〕[15][17] |
| 运价协议、计算表、费率表、运费计算 | **TM** | 五层主数据；Excel 集成维护费率 | 〔中〕[18][17] |
| 买付侧结算（FSD）、卖付侧开票（Forwarding Settlement） | **TM**（FSD 落到 MM/FI；卖付走 SD） | 不自建总账 | 〔中〕[17][11] |
| 门/月台时段资源与检查（DAS） | **EWM** | EWM 内置 Dock Appointment Scheduling | 〔中〕[15][24] |
| 场院、闸口、司机签到、场内任务 | **SAP Yard Logistics** | 独立云应用，按 TU 计费 | 〔高〕[6] |
| 承运商自助预约、网络侧单证与追踪 | **SAP Business Network Freight Collaboration / GTT** | 云侧，与 TM 标准 API 集成 | 〔高〕[7] |
| 仓内收货/上架/拣配/装车作业与 HU | **EWM** | TM 不感知库位与容器 | 〔中〕[13][14] |
| 中小企业仓配一体（含预约） | **SAP LGM** | 另一条产品线，不与 TM 混用 | 〔高〕[3] |

**三条边界结论**：
1. **TM 不管仓库的物理空间**。TM 里没有"门"这个主数据对象；门与时段属于 EWM/DAS、场院或网络侧，TM 只把月台预约窗当计划约束。〔中〕[15][6][7][24]
2. **TM 也不管场院**。场院是独立产品（Yard Logistics），它与 TM/EWM 集成的目的正是"把计划落到实际进场与装卸"。〔高〕[6][14]
3. **Basic Shipping 不是"简化版 TM"，而是"LE-TRA 的替代品"**：只覆盖发货人、交货单驱动、手工计划、手工选承运商、基础计费与结算；用它做承运商协同或优化会直接缺件。〔中〕[17]

### 1.3 部署形态怎么选（四条判据）

| 判据 | 倾向 embedded | 倾向 decentralized |
|---|---|---|
| ERP 数量 | 单一 S/4HANA 实例 | 多 ERP（含 ECC、非 SAP） |
| 主数据 | 共享、免复制 | 需复制/同步，接受主数据双份 |
| 升级节奏 | 跟随 ERP 升级窗口 | 运输团队要独立发布节奏 |
| 运量/复杂度 | 单国或单区域、标准流程 | 全球高运量、多式联运、多法人 |

〔中〕[15][17]
**代价提醒**：decentralized 不是"更高级"，而是"多一套系统要养"。选择它通常意味着接受主数据复制、接口监控与两套发布窗口。〔推断〕

---

## 2. 主数据清单

| # | 对象 | 用途 | 关键属性（可确认的） | 唯一键 / 编码 | 依据 |
|---|---|---|---|---|---|
| 1 | **Business Partner（BP）** | 承运商、货代、发货人、收货人、开票方等统一伙伴主数据 | BP 编号、角色（Carrier / Forwarding Agent / Shipper / Consignee 等）、地址（可多地址）、组织归属、与 S/4HANA 共享 | BP 编号（中央主数据） | 〔中〕[17][10] |
| 2 | **Location（地点）** | 取送货点、场站、港口、工厂、客户/供应商地点 | Location ID、Location Type、地址与地理编码、所属 Zone、可用资源 | Location ID | 〔中〕[10] |
| 3 | **Transportation Zone（运输区域）** | 线路与选择的聚合维度（区域对区域） | Zone ID、层级/父子结构、成员 Location 或地理单元 | Zone ID | 〔中〕[10][19] |
| 4 | **Transportation Lane（运输线路）** | 表达"从 A 到 B 用某种方式怎么走" | 起点/终点（Location 或 Zone）、Transportation Mode / Means of Transport、距离与时长、班期与中转、可选成本 | Lane ID（系统生成） | 〔中〕[10] |
| 5 | **Schedule（班期）** | 海运/空运固定班次（船期/航班） | Schedule ID、承运商、起讫港、出发/到达、截关时间、有效期 | Schedule ID | 〔中〕[10] |
| 6 | **Transshipment Location / Default Route** | 中转点与默认路径模板 | 中转点类型、可换装模式、默认路径序列 | 各自 ID | 〔中〕[10] |
| 7 | **Transportation Mode（运输方式）** | 公路/铁路/海运/空运/多式联运，决定计算与计划口径 | Mode 代码、名称、是否多式联运、与计算表/费率表绑定 | Mode 代码 | 〔中〕[10][18] |
| 8 | **Means of Transport（运输工具类别）** | 比 Mode 更细的运输工具类别，参与线路与运价 | MTr 代码、所属 Mode、计量口径（如 TEU/重量） | MTr 代码 | 〔中〕[10] |
| 9 | **Equipment Type / Equipment Group** | 可装载设备（箱型/车型/挂车）模板，计划算容量用 | Equipment Type、尺寸、容积/载重、可用 Mode | Equipment Type 代码 | 〔中〕[10] |
| 10 | **Vehicle / Vehicle Resource** | 自有或合同车队的可用资源（主动资源） | 资源 ID、所属地点、容量、可用日历、司机 | Resource ID | 〔中〕[10][19] |
| 11 | **Container Type / Container Resource** | 集装箱类型与被动资源（拖车/箱） | 箱型代码、尺寸、皮重、可用性 | Container Type 代码 | 〔中〕[10] |
| 12 | **Calendar / Handling Resource** | 作业日历与装卸/处理资源可用性 | 日历 ID、工作时间、节假日；处理资源类型与产能 | Calendar / Resource ID | 〔中〕[10] |
| 13 | **Freight Agreement（运费协议）** | 与承运商（或客户）的商务合同头 | 协议号、伙伴、有效期、适用 Mode、货币、包含的 Calculation Sheet | Agreement 编号 | 〔中〕[18][10] |
| 14 | **Calculation Sheet（计算表）** | 决定费用项清单与**计算顺序** | 表 ID、行项目（引用 Charge Type）、行序/依赖、适用 Mode 与运输段 | Calculation Sheet ID | 〔中〕[18][10] |
| 15 | **Charge Type / Charge Category** | 费用项定义（基价、燃油、等候、折扣…） | Charge Type 代码、类别/子类、正负向、绝对额或百分比、可用于哪些表 | Charge Type 代码 | 〔中〕[18] |
| 16 | **Rate Table（费率表）** | 某费用项的具体价格表 | 表 ID、绑定 Charge Type、计价维度（重量/体积/距离/件数）、行值、有效期 | Rate Table ID | 〔中〕[18] |
| 17 | **Scale（阶梯）** | 费率表的分档规则 | Scale 类型（按重量/体积/距离）、档位上下限、档内单价 | Scale ID | 〔中〕[18] |
| 18 | **Material / Product 运输属性** | 商品/物料在运输侧的属性 | 重量、体积、包装、危险品标识、运输组（影响 HBL 合并策略） | 物料号 | 〔中〕[12][10] |
| 19 | **Capacity / Allocation / Business Share** | 与承运商的运力承诺与配额分配 | 班期或线路维度、容量、已分配量、业务份额比例 | Allocation ID | 〔中〕[10] |
| 20 | **Trade Lane（贸易线路）** | 采购/招投标侧的线路口径（与 Lane 并行存在） | 起讫区域、模式、货量口径 | Trade Lane ID | 〔中〕[10] |

**三条建模提醒**：
1. **BP 比"承运商表"更强**：一个 BP 可挂多角色、多地址，且与 S/4HANA 共享同一套伙伴主数据；把承运商做成独立表会与 BP 双写。〔中〕[17][10]
2. **Lane 的两端允许是 Zone**，不是只允许 Location；否则无法表达"华东→华南"这类区域级运价与计划。〔中〕[10]
3. **费率不要压成一张表**：Calculation Sheet 的价值在于"顺序"与"可组合"，把顺序丢掉后，百分比附加费与折扣都会算错。〔中〕[18]

---

## 3. 交易与状态机

### 3.1 对象层级

| 对象 | 定义（可确认口径） | 关键关系 |
|---|---|---|
| **Transportation Requirement（TRQ）** | 运输需求，来源为销售订单/采购订单（order-based，OTR）或交货单（delivery-based）；由 TOR 业务对象承载 | 1 : N FU；可先行计划，交货单到达后再对齐 |
| **Freight Unit（FU）** | 最小的可计划需求单元，不可再分；含起讫点、时间、重量/体积/件数 | N : N FO；可按规则拆分/合并 |
| **Freight Order（FO）** | 执行单据：某个承运商、某条路线、某个资源上的一次运输 | 1 : N Stop/Item；N : N FSD；ASR 下同时是 EWM 的作业依据 |
| **Freight Booking（FB）** | 海运/空运的舱位预订（订舱） | 与 FO 并存，偏"卖/买舱位" |
| **Forwarding Order（FWO）** | 货代侧订单（LSP 替客户安排运输） | 1 : N FU/FO；触发 Forwarding Settlement |
| **Consignment Order** | 合并/集运单，把多票货合成一个主运单 | 多 FU → 1 主单 |
| **Service Order** | 纯服务类订单（非货物位移，如增值服务） | 与 FO 并列 |
| **Transportation Unit（TU）** | 物理运输单元（挂车/车厢/集装箱/包裹单元） | 旧集成下与 FO 双文档；ASR 下被 FO 取代 |
| **Freight Settlement Document（FSD）** | 买付侧结算单据 | N : N FO；落 MM 发票校验 |
| **Forwarding Settlement Document** | 卖付侧结算（向客户开票） | 落 SD 开票 |

〔中〕[17][10][11][14]

### 3.2 需求从哪来（两条路）

| 路径 | 触发 | 优点 | 代价 |
|---|---|---|---|
| **Order-based（OTR）** | 销售订单/采购订单即可生成，早于交货单 | 计划提前量长，可先锁运力与承运商 | 交货单生成后需对齐/替换，数据易反复 |
| **Delivery-based** | 交货单创建后生成 FU | 数量、包装、时间更准 | 计划启动晚；Basic Shipping 只支持这一条 |

〔中〕[17][15]

### 3.3 状态：多维，不是单枚举

| 状态维度 | 管什么 | 说明 |
|---|---|---|
| **Lifecycle** | 单据整体所处阶段（新建 → 计划中 → 已计划 → 执行中 → 已执行 → 可结算 → 已结算） | 决定能否进入下一业务阶段 |
| **Planning** | 是否已上计划、是否被 block、是否计划失败 | 计划轴；与优化器/手工计划结果联动 |
| **Execution** | 承运商是否确认、是否已发运、在途/部分完成/已完成 | 执行轴 |
| **Goods Movement** | 装货、卸货、货物移动是否完成 | 与 EWM/ASR 回写强相关 |
| **Invoicing / Charge Calculation** | 运费是否已计算、是否可开票 | 计费轴 |
| **Settlement** | FSD 是否已创建、是否已过账 | 财务轴 |
| **Warehouse（EWM）** | 仓库侧是否 Ready for Shipping、是否已装车 | ASR 下的关键回写 |
| **Yard** | 是否已 check-in、是否已分配门、是否已离场 | 由场院/网络侧提供 |

〔中〕[10][19]；具体值域未取到官方原文，见 §8 Q1。
**控制层**：除状态外，单据还有 **block（计划/执行阻塞）** 与 **exception（异常）** 两类控制信息，用于"不让它继续走"和"记录为什么没走"。〔低，待核实〕
**注意**：多维不等于界面复杂——展示可按角色裁剪，数据层不要压扁成单状态列。

### 3.4 变更管理

| 机制 | 作用 | 依据 |
|---|---|---|
| **Change Controller** | 单据变更后决定"哪些后续动作要重跑"（重算费用、重排计划、重发输出） | 〔低〕待核实（Q3） |
| **Process Controller（流程控制策略）** | 决定单据生成时的策略，例如按 shipper + ship-to 或按目的地生成 HBL | 〔中〕[12] |
| **PPF（Post Processing Framework）** | 输出与动作框架：打印、邮件、EDI、触发 BAdI；LE-TRA 的 condition 输出被它取代 | 〔中〕[17] |
| **BRFplus（Business Rules Framework plus）** | 条件/规则框架，用于计算与决策的可配置逻辑 | 〔中〕[10] |

### 3.5 端到端时序（发货人视角）

| 步 | 触发 | 产出 | 关键校验 |
|---|---|---|---|
| 1 | 销售订单或采购订单创建 | TRQ（order-based） | 客户/供应商地点、交期 |
| 2 | 交货单创建并分配 | FU（由 FUBR 生成） | 数量、包装、重量体积 |
| 3 | 计划（手工或 VSR） | FO + 停靠点 + 承运商 | 容量、时间窗、危险品不相容 |
| 4 | 招标或确认 | 承运商接受/拒绝 | 运价有效性、配额 |
| 5 | 打印/传输单证 | 运单、B/L、HAWB | 编号段、合规单证 |
| 6 | 仓库准备完成 | Shipping Readiness = Ready | 拣配/包装/装车就绪 |
| 7 | 到场与装车 | Check-In、门分配、Loading 状态 | 车牌/司机/门时段 |
| 8 | 发运与在途 | Execution 状态、事件（EM/GTT） | 计划 vs 实际时间 |
| 9 | 到达与收货 | Goods Movement 状态、差异记录 | 实际数量与差异计费 |
| 10 | 计费与结算 | FSD → 发票校验 → FI；卖付侧 SD 开票 | 合同判定、争议处理 |

〔中〕[17][12][14]

---

## 4. 关键机制

| 机制 | 要点 | 依据 |
|---|---|---|
| **手工计划（Transportation Cockpit）** | 统一工作台：层次视图/双视图、地图、甘特图、装载计划、选择与布局 profile；Basic Shipping **不含**此组件 | 〔中〕[19][17] |
| **自动计划（VSR 优化器）** | 成本函数 = 固定车辆 + 距离 + 时间 + 惩罚；硬约束（载重、危险品、时间窗）与软约束（惩罚系数）分离；可按 Standard/Fast/Explorative 策略与最大运行时长调参 | 〔中〕[19][10] |
| **计划参数** | Planning Profile 定计划视野与容量软硬；选择 profile 分"需求侧"（FU/交货单/订单）与"容量侧"（车辆/被动资源/班期/运费协议） | 〔中〕[19] |
| **Carrier Selection** | 独立优化器：在规则（成本、服务水平、配额）下选承运商，可为多段/多候选 | 〔中〕[10] |
| **运力与配额** | Capacity Management：按班期自动生成运输单据、班期变更管理、Allocation（配额）、Business Share（业务份额） | 〔中〕[10] |
| **Subcontracting / Tendering** | 转包给承运商；招标可走网络（Freight Collaboration），支持询价与竞标 | 〔中〕[10][7] |
| **运费计算** | 合同判定（多条协议按优先级/主导费用裁决）→ 取计算表 → 逐 Charge Type 算 → 取费率表与阶梯 → 记录计算日志 → 汇总回单据 | 〔中〕[18] |
| **结算** | 生成 FSD（可含多 FO）→ 交 MM 发票校验 → FI/CO；支持争议处理、贷项凭证、成本分摊；门户供承运商查看 | 〔中〕[17][11] |
| **事件管理** | FO 状态可由 EM 事件自动驱动（装货、离场、到达、卸货）；EM 管事件处理器与消息 | 〔中〕[12] |
| **追踪** | GTT 云侧追踪，固定事件集（Freight Collaboration 版）或自定义（独立许可） | 〔中〕[12] |
| **危险品与合规** | 计划与执行时做危险品校验与单证校验（ADR/IATA/IMDG 口径） | 〔中〕[9] |

---

## 5. 与 WMS / 仓储的边界与交接

### 5.1 归属判定（同一事实只存一份）

| 事实 | 权威归属 | 另一侧的角色 | 依据 |
|---|---|---|---|
| 承运商档案（角色、合同、结算规则） | **TM（BP 主数据）** | WMS 只存发运用的承运商代码 | 〔中〕[17] |
| 运输方式、运输工具类别、设备类型、容量 | **TM** | WMS 只见"车型/柜型"文本，用于月台与装载核对 | 〔中〕[10] |
| 线路、班期、运价、附加费 | **TM** | WMS 不感知价格 | 〔中〕[10][18] |
| 运输需求 / FU / FO / 停靠点时间 | **TM** | EWM 把 FO 当作作业依据（ASR 下是唯一文档） | 〔中〕[14][11] |
| 门（Door）/ 装卸点 / 时段资源 | **EWM（Dock Appointment Scheduling）** | TM 只读取月台预约窗作为计划约束，并保留计划/实际取送时间窗；不持有门主数据 | 〔中〕[13][24] |
| 承运商自助预约、闸口签到 | **Business Network Freight Collaboration / Yard Logistics** | TM 收事件与状态 | 〔高〕[7][6] |
| 场院作业、场内移动、司机管理 | **SAP Yard Logistics** | TM/EWM 只消费结果 | 〔高〕[6] |
| 库位、HU、库存、仓内任务、装车作业 | **EWM** | TM 不感知箱内与库内 | 〔中〕[13][14] |
| 装车实况（实际数量、差异） | **EWM/执行侧** | TM 记录差异并可参与计费 | 〔中〕[12] |
| 应付发票与总账 | **FI/MM** | TM 只产出 FSD | 〔中〕[17] |

### 5.2 交接单据与关键动作

| 交接 | 载体 | 关键点 | 依据 |
|---|---|---|---|
| 需求进入 TM | 交货单 / 销售订单 / 采购订单（delivery-based 或 order-based） | FU 由 FUBR 生成；TOR 作为追踪号贯穿 | 〔中〕[17] |
| TM → EWM（旧） | Freight Order + Transportation Unit | 双文档，需同步，易不一致 | 〔中〕[14] |
| TM → EWM（ASR） | **Freight Order（唯一文档）** | EWM 直接由 FO 生成 Warehouse Request 与 HU | 〔中〕[14][11] |
| EWM → TM（状态回写） | 状态/事件 | Ready for Shipping、Check-In、门分配、Loading、Ready for Warehouse、Unload、收货 | 〔中〕[14] |
| 仓储主导模式的门槛 | Shipping Readiness = Ready | 未 Ready 时 TM 不能定稿计划（FU 被锁） | 〔中〕[14] |
| 运输主导模式的起点 | FO 创建即启动 | 仓库作业在运输条件满足后放行 | 〔中〕[14] |
| 承运商协同 | 网络侧 RFQ / 招标 / 单证 / 预约 | 与 TM 经标准/开放 API 集成 | 〔高〕[7] |
| 场院 | 预约与 check-in / gate-in / gate-out | 按 TU 计费 | 〔高〕[6] |
| 结算 | FSD → MM → FI | FSD 与 FO 为 n:m | 〔中〕[17][11] |

### 5.3 三条边界结论

1. **门资源与排程不在 TM，但 TM 会"读"它**。SAP 把门与时段放在 EWM 的 DAS，场院与闸口在 Yard Logistics，网络侧预约在 Freight Collaboration；TM 只在计划时把月台预约窗当约束、在执行时存计划/实际时间。OTM 26C 则把 Dock Manager 收进 TMS。这是**产品分工差异**，不是实现深度差异。〔中/高〕[13][6][7][24]
2. **ASR 是一次"去中间文档"的架构简化**：TU 不再是独立对象，FO 成为运输与仓储共用的执行单据；随之而来的是"谁主导"的显式选择（运输主导 / 仓储主导）。这对本平台的直接含义是：**不要为交接再造一张中间单**。〔中〕[14][11]
3. **装车实况只有一份**：EWM 产事实（实际数量、HU、门、时间），TM 收状态并用于计费差异；反向记录会造成双写。〔推断，基于 [12][14]〕

### 5.4 三种集成模式对比（选型用）

| 模式 | 触发 | 文档 | 主导方 | 典型问题 |
|---|---|---|---|---|
| **旧版 TU 集成** | 交货单 → FU → FO；EWM 建 TU | FO 与 TU 双文档 | 两侧各自维护 | 状态不同步、TU 与 FO 数量/时间漂移 |
| **ASR：仓储主导** | 仓库先就绪（Shipping Readiness = Ready）才允许定稿 | FO 单一文档 | EWM | 仓库慢则运输计划被卡；需明确"未 Ready 的 FU 不算数" |
| **ASR：运输主导** | FO 创建即启动，仓库按 FO 放行 | FO 单一文档 | TM | 运输计划变化会频繁回写仓库，需抑制抖动 |

〔中〕[14][11]
**落地建议**：先选主导方，再谈接口字段。选"两边都主导"必然退化成旧的 TU 双文档模式。〔推断〕

---

## 6. 对本平台的启示（AS-S01…AS-S12）

> 现状基线（与 OTM 篇一致）：`shipment`（交货单，物理表 `deliveries`）承载 `carrier_name` / `tracking_no` / `waybill_no` 快照，状态为 `draft→released→staged→shipped→delivered→closed` 单轴；无承运商主数据、无运价、无停靠点。

| # | 结论 | SAP 做法依据 | 对现有 WMS 主数据的影响 | 阶段 |
|---|---|---|---|---|
| **AS-S01** | 运输域独立成链：`transport_requirement` → `freight_unit` → `freight_order` → `freight_stop`，不寄生在交货单上 | 需求→计划单元→执行单据四段；FU 可拆可并 | 新增 4 表 + 弱引用；交货单保持"物权交付事实" | P1（决策） |
| **AS-S02** | 承运商建独立 `carrier`，但按"伙伴 + 角色 + 多地址"建模，不要一地址一表 | BP 可多角色多地址，且与 ERP 共享 | 新增 `carrier` + `carrier_address`；`shipment.carrier_name` 降为快照 | P1 |
| **AS-S03** | 线路两端允许是 `location` 或 `zone`，另建 `transport_zone` 做聚合 | Lane 支持 Location/Zone 两端；Zone 是独立主数据 | 新增 `transport_zone`、`transport_lane`（含距离、模式、班期） | P2 |
| **AS-S04** | 运价分五层落库：`freight_agreement` / `calculation_sheet` / `charge_type` / `rate_table` / `rate_scale`，**保留行序** | 五层主数据，计算表行序即计算顺序 | 新增 5 表；第一期可只做 `rate_table` 简版 | P2 |
| **AS-S05** | 时效不写进承运商或线路快照，由 `lane.duration` + `schedule` + 计划参数推导 | 时效来自线路/班期/计划视野，而非承运商属性 | `transport_stop` 时间改为推导值，不手工填 | P2 |
| **AS-S06** | 需求来源要能区分"订单驱动"与"交货单驱动"，并保留需求对象状态 | OTR vs delivery-based；Basic 只支持后置 | 新增 `source_type` 字段 + 需求状态轴 | P1 |
| **AS-S07** | FO 与交货单是 **n:m**，不要做成 1:1 | FO↔FSD 为 n:m；FU 可拆并 | 新增 `order_delivery_link` 关联表 | P1 |
| **AS-S08** | 状态改多维：`lifecycle / planning / execution / goods_movement / invoicing / settlement`，并加 block 与 exception | 执行单据状态分维度 + 控制层 | `shipment.status` 保留为汇总态；新增 `doc_status` 明细表 | P1（结构） |
| **AS-S09** | 月台/门/时段留在 WMS 域，TM 只读取预约窗作为计划约束并存取送时间；预约拆成 `transport_appointment` 与 `dock_appointment` | 门与时段归 EWM DAS；TM/场院/网络各管一段 | 复用现有月台资源表；**门只能存一份** | P1（规范） |
| **AS-S10** | 交接走"FO 单一文档 + 状态回写"，不自造中间运输单（TU） | ASR 以 FO 取代 TU，并显式区分主导方 | 交接接口只传 FO 与状态事件；不建 TU 表 | P2 |
| **AS-S11** | 运费结算复用财务应付：`freight_settlement_doc` → 应付发票，不自建 Voucher 链 | FSD 落 MM 发票校验；与 FO 为 n:m | 新增 1–2 表 + 应付对接 | P3 |
| **AS-S12** | **不跟进**：VSR 类优化器、3D 装载、运力采购/RFQ、TRP 运力协同、Joule/生成式 AI 单据处理 | 依赖运价密度、历史数据与网络侧承运商；投入产出比低 | 无 | — |

**一条反直觉提醒**：AS-S03（线路含 Zone）应早于 AS-S04（五层运价）。因为费率表一旦按"Location 对 Location"落库，后面想支持区域级价格就要重刷全部运价数据。

---

## 7. SAP TM 与 Oracle Fusion TMS（OTM）对照

| 维度 | SAP TM | Oracle OTM | 判断 |
|---|---|---|---|
| **对象链** | 需求（TRQ）→ FU → FO / Freight Booking / Forwarding Order → FSD | Order Base → Order Release → Shipment → Stop | 异：SAP 多一层"需求单据"，OTM 的 Release 直接承担可计划单元 |
| **可计划单元** | FU，由 FUBR 从源单据生成，可拆可并 | Order Release，可部分释放、可独立创建 | 同：都是"需求切片"；SAP 的生成规则更显式 |
| **承运商主数据** | Business Partner + 角色（Carrier/Forwarding Agent），多地址、与 ERP 共享 | Service Provider 是"带地址的 Location"，一 SP 一地址一 Corporation，SCAC 仅属性 | 各有取舍：SAP 主数据更规范，OTM 的地理计算语义更直接 |
| **运价层次** | 五层：Agreement → Calculation Sheet → Charge Type → Rate Table → Scale | 两层：Rate Offering → Rate Record（+ Offering Type 元数据） | 异：SAP 层多但顺序可配；OTM 层少但 Record 可覆盖 Offering |
| **线路表达** | Transportation Lane（Location/Zone 两端）+ Zone + Trade Lane + Default Route | Rate Record 的 Lane 为地理层级对，取最具体层级计分 | 同：都支持"区域级"线路；SAP 把 Lane 做成独立主数据 |
| **时效** | 无独立"时效服务"对象，来自 Lane duration、Schedule 与计划参数 | Rate Service 是独立对象（算法 + 日历 + 等待惩罚） | 各有取舍：OTM 显式可配，SAP 更依赖线路与班期数据质量 |
| **状态模型** | 多维（lifecycle/planning/execution/goods movement/invoicing/settlement）+ block + exception | 30+ Status Type × Status Value | 同：都是多轴；OTM 轴更细，SAP 更收敛 |
| **月台 / 预约** | 门与时段在 EWM DAS；场院在 Yard Logistics；网络预约在 Freight Collaboration；TM 只把预约窗当计划约束并存时间窗 | 26C 已把 Dock Manager（Location Resource / 预约规则集）做进 TMS | **异（关键）**：SAP 把门资源排除在 TMS 之外，只让它影响计划 |
| **结算链** | FSD（买付）→ MM 发票校验 → FI；Forwarding Settlement → SD | Invoice → Match → Auto-Approve → Allocate → Voucher | 异：SAP 复用 ERP 财务，OTM 自带完整结算单据链与规则档 |
| **拼载 / 优化** | VSR：固定+距离+时间+惩罚，硬/软约束 | Bulk Plan：容器优化 + Order Bundle + 多线程/分区 | 同：都是元启发式；OTM 的"合并建议"表达更产品化 |
| **部署形态** | embedded / decentralized / 旧版 9.x | 纯云 SaaS（与 Fusion SCM 集成） | 异：SAP 保留三种形态，迁移负担更重 |
| **承运商协同** | Tendering + Business Network Freight Collaboration（RFQ、单证、预约、争议） | Tender / Broadcast / Spot Bid + 数字运价 | 各有取舍：SAP 网络侧更"平台化"，OTM 更"单系统内闭环" |
| **AI 能力** | Joule 进入 TM 运费单据处理（2025 FPS01） | 26C 已产品化 6 个 AI Agent（含 Dock Scheduling） | 各有取舍：OTM 当前更靠前，SAP 刚起步 |
| **集成方式** | IDoc / Web Service / OData；9.x 时代有 CIF 复制主数据 | OIC 预置流程 + XML（PlannedShipment/ActualShipment） | 异：SAP 主数据可"同库共享"，OTM 必须走接口 |

**三条判断**：
1. **不要用"谁的对象多"论优劣**。SAP 五层运价、OTM 两层运价，本质是"配置复杂度放在主数据还是放在 Record 覆盖"的取舍；对本平台而言，层的数量应服从"谁能维护"。〔推断〕
2. **月台归属是真正的架构分水岭**。OTM 把"门归谁"做成了部署选择（启用 Dock Manager 则 TMS 管门，否则门留在 WMS），SAP 则把门从 TMS 产品范围里直接排除、交给 EWM/场院/网络侧。因此 SAP 的 TMS↔WMS 耦合点落在"时间窗 + 状态事件"，OTM 可落在"共享资源日历"。本平台只有一套 WMS，SAP 的分工更省事。〔推断，交叉 [23]〕
3. **结算链的差异来自财务底座**。SAP 的 FSD 是"给 MM 吃的单据"，OTM 的 Invoice/Voucher 是"自带总账语义的单据链"；有成熟 ERP 财务时，前者更轻。〔推断〕

---

## 8. 待核实清单

| # | 待核实项 | 现状 | 建议核实路径 |
|---|---|---|---|
| Q1 | 执行单据（FO/FB/FWO）的**完整状态轴与值域** | 只确认"多维 + block + exception"的存在与维度名；值域未取到 | help.sap.com 的 TM「Statuses of Execution Documents」章；或在系统查 /SCMTMS 单据的状态 profile 配置 |
| Q2 | Transportation Lane 的字段级定义（距离、时长、MTr、班期、成本、配额） | 对象存在已确认，字段名未取到 | SAP Help「Transportation Lanes」；或查 TM 的 Lane 配置视图 |
| Q3 | Change Controller 的触发动作清单 | 概念存在，动作列表未核实 | SAP Help「Change Controller」；或 BAdI 文档 |
| Q4 | Location Type 全量清单与 Zone/地理层级的层级规则 | 只知道有 Location Type 与 Zone | SAP Help「Locations」「Transportation Zones」 |
| Q5 | Basic 与 Advanced 的功能差异全表 | 已确认 5 条 Basic 边界（无 Cockpit、无自动建 FO 等），全表未取到 | SAP 官方「Basic vs Advanced TM」对比页或 PCE 说明 |
| Q6 | 2025 FPS01 的 Joule for TM 具体范围 | 只知"处理运费单据" | SAP What's New / release highlights 页 |
| Q7 | EWM DAS 与 Yard Logistics 预约的功能重叠与推荐分工 | 两者都能"预约"，边界未核实 | SAP Help 的 EWM DAS 章 + Yard Logistics 集成章 |
| Q8 | **是否存在 S/4HANA 2026/2027 发布** | 官方材料只写到 2025（Q4-2025）；"2027"是推断 | SAP 官方 release strategy 页 / SAP Community 发布说明 |

---

## 9. 参考来源

> 类型标注：【SAP 官方】产品页/官方 PDF；【SAP PRESS】SAP 官方合作出版方（作者含 SAP TM 产品专家）；【合作方】SAP 合作伙伴或咨询方公开文章。**help.sap.com 正文本次抓取失败，未列为已核实来源。**

[1] 【SAP 官方】SAP Transportation Management 产品页 — https://www.sap.com/products/scm/transportation-logistics.html
[2] 【SAP 官方】SAP Transportation Management 功能页（战略运费管理/订单管理/运输计划） — https://www.sap.com/products/scm/transportation-logistics/features.html
[3] 【SAP 官方】SAP Logistics Management 产品页（含 dock appointment scheduling） — https://www.sap.com/products/scm/logistics-management.html
[4] 【SAP 官方】SAP Logistics Management 功能页（承运商自助预约、实时执行状态） — https://www.sap.com/products/scm/logistics-management/features.html
[5] 【SAP 官方】SAP Logistics Management 技术信息（BTP 全球账号、role collection、booster） — https://www.sap.com/products/scm/logistics-management/technical-information.html
[6] 【SAP 官方】SAP Yard Logistics 产品页（预约与 check-in、gate-in/out、按 TU 单据计费） — https://www.sap.com/products/scm/yard-logistics.html
[7] 【SAP 官方】SAP Business Network Freight Collaboration 产品页（RFQ/FO 协同、dock appointment scheduling、gate check-in/out） — https://www.sap.com/products/business-network/freight-collaboration.html
[8] 【SAP 官方 PDF】Transition Paths to S/4HANA（SAP 用户组材料，2024-03：FPS 每年 3 个、2023 起主流维护 7 年、2025 于 Q4-2025 发布） — https://assets.dm.ux.sap.com/sap-user-groups/pdfs/discover_transition_paths_to_sap_s4hana.pdf
[9] 【SAP PRESS】SAP TM 术语与总览页（FO/FU/Freight Booking 定义、ASR、Basic/Advanced 许可） — https://learning.sap-press.com/sap-transportation-management
[10] 【SAP PRESS】《Transportation Management with SAP S/4HANA》第 4 版（2023，1088 页）目录（主数据/网络/资源/运力/选承运商/招标/状态/计费/结算/EWM/ASR/TRP/Yard） — https://inc.sap-press.com/transportation-management-with-sap-s4hana_5575/toc/4841
[11] 【SAP PRESS】同书正式页（Basic 与 Advanced TM、集成场景含 EWM 与 ASR） — https://www.sap-press.com/transportation-management-with-sap-s4hana_5575/
[12] 【SAP PRESS】同书第 7 章阅读样章 PDF（执行、运单/HBL 策略、EM 与 GTT 许可差异） — https://s3-eu-west-1.amazonaws.com/gxmedia.galileo-press.de/leseproben/5575/reading_sample_sap_press_transportation_management_with_sap_s4hana.pdf
[13] 【SAP PRESS】《Introducing Advanced Shipping and Receiving (ASR) in SAP S/4HANA》E-Bite（2024，ASR 取代 TU 架构） — https://www.sap-press.com/introducing-advanced-shipping-and-receiving-asr-in-sap-s4hana_5836/
[14] 【SAP PRESS Blog】What Can You Do with SAP Yard Logistics?（DAS、司机自助签到、TU 分类、场内作业） — https://blog.sap-press.com/what-can-you-do-with-sap-yard-logistics
[15] 【SAP PRESS】SAP EWM 术语页（含 Dock Appointment Scheduling 与出库 staged/loading 阶段） — https://learning.sap-press.com/sap-ewm
[16] 【合作方】Leogistics：Advanced Shipping and Receiving 与 TM-EWM 集成（TU→FO、运输主导/仓储主导、Cargo Ready for Loading、STO 场景、FPS0 更新） — https://leogistics.com/blog/tm-ewm-integration-advanced-shipping-and-receiving/
[17] 【合作方】Leogistics：LE-TRA vs S/4HANA TM Basic Shipping（Basic 功能边界、无 Cockpit、FO↔FSD n:m、PPF、官方产品名） — https://leogistics.com/en/blog-en/le-tra-vs-s4hana-tm-basic-shipping/
[18] 【合作方】Accely：SAP TM 概览（embedded 自 1709、Basic/Professional 许可、TM 9.6 于 2027 结束、2025 FPS01 Joule） — https://www.accely.com/us-en/blog/understand-the-basics-of-sap-transportation-management/
[19] 【合作方】transportmanagement.org：ECC 生命周期与 TM 9.6 死线（2027-12-31 主流维护结束，2028–2030 延长） — https://www.transportmanagement.org/saps-ecc-end-of-life-forces-a-2027-tms-decision/
[20] 【合作方】ERPVITS：What is SAP TM（FU/FO/FB/FSD/Forwarding Order、OTR 与 delivery-based、TOR 追踪号） — https://www.erpvits.com/blog/what-is-sap-tm-guide-to-sap-transportation-management/
[21] 【合作方】ERPVITS：Charge Calculation in SAP TM（Agreement/Calculation Sheet/Charge Type/Rate Table/Scale 五层与计算步骤） — https://www.erpvits.com/blog/how-to-do-charge-calculation-in-sap-tm/
[22] 【合作方】ERPVITS：Transportation Cockpit & VSR Optimizer（成本函数、硬/软约束、selection profile、优化 profile） — https://www.erpvits.com/blog/mastering-sap-tm-transportation-cockpit-and-vsr-optimizer/
[23] 【内部交叉引用】Oracle Fusion TMS（OTM）研究（本系列第 3 篇，用于 §7 对照） — file:///d:/filework/excel-to-diagram/docs/specs/research-fusion-tms-2026-11-24.md
[24] 【非官方】SAP EWM Help：Common Design Mistakes in SAP TM–EWM Integration（月台排程归 EWM、TM 负责计划层、双头排程会导致重复预订） — https://www.sapewmhelp.com/?question=common-design-mistakes-in-sap-tm-ewm-integration-and-how-to-avoid-them-in-real-projects&show=random
