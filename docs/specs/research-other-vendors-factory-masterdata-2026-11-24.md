# 其他头部产品的工厂内主数据模型研究（D365 / Infor / 用友金蝶 / MES / WMS）

> 承接：[Fusion 工厂内主数据研究](file:///d:/filework/excel-to-diagram/docs/specs/research-fusion-factory-masterdata-2026-11-24.md) · [SAP 工厂内主数据研究](file:///d:/filework/excel-to-diagram/docs/specs/research-sap-factory-masterdata-2026-11-24.md)
> 横向补充：[其他头部 WMS 库位档案研究](file:///d:/filework/excel-to-diagram/docs/specs/research-wms-other-vendors-2026-11-23.md)（D365 / Manhattan / Blue Yonder / FLUX 的库位档案三件套）
> 本文只回答一件事：**在"工厂 → 存储点 → 作业区 → 产能单元 → 线边"这条轴上，其他头部产品怎么切分**，并给出对本项目 P1/P2 的校准。
>
> 证据等级：〔标〕国际/行业标准原文；〔官〕厂商官方文档，可核到字段/会话；〔中〕厂商页面、培训大纲或行业资料，只到机制层，不臆造字段名。

---

## 0. 一句话结论

**没有一家把"作业区"和"工作中心"合成一个对象；差异只在"存储点"的粒度。**

- D365：Site → **Production unit** → **Resource group**（≈ 工作中心）→ Operations resource；线边靠 **input/output warehouse + location**。
- Infor LN：Site → Warehouse（**Warehouse Type = Shop Floor** 即线边仓）→ Work Center（含 machine/operator、calendar、cost）；线边仓可绑**一个或多个** work center。
- 用友 / 金蝶：**工作中心**是排产基本单位，直接对接 MES 工作站与 ERP 成本中心；金蝶在工艺路线上挂"工具与资源"。
- ISA-95：Enterprise → Site → **Area** → **Work Center** → Work Unit；Area 下可含 **storage zone**，但 storage zone 属于"被调度的设备"。
- MES（Opcenter / Plex）：执行层级严格贴 ISA-95；**三维空间位置是另一套模型**（Intosite 的 zone/layer/X-Y-Z），与执行层级解耦。

对本项目：`work_area`（空间/流动）与 `work_center`（产能/成本）拆两个对象，得到全部样本支持；真实缺口在 **resource 层、替代/共享工作中心、线边补给方向**，均为 P2。

---

## 1. 标准锚点：ISA-95 设备层级

〔标〕IEC 62264 / ISA-95 的角色型设备层级（OPC UA 伴侣规范原文）：

| 值 | 层级 | 原文要点 |
|---|---|---|
| ENTERPRISE_0 | 企业 | 站点与区域的集合 |
| SITE_1 | 站点 | 由企业确定的物理/地理/逻辑分组；可含 areas、production lines、process cells、production units |
| **AREA_2** | 区域 | 由站点确定；可含 **work centres**，如 process cell、production unit、production line、**storage zone** |
| WORKCENTER_10 | 工作中心 | "被 L3/L4 调度的设备分组" |
| WORKUNIT_11 | 工作单元 | 工作中心之下任意设备元素，L3 调度的最低层 |
| STORAGEZONE_8 / STORAGEUNIT_9 | 存储区/存储单元 | 物料移动类设备，同样被 L3/L4 调度 |

ISO/IEC TR 63306-1 对 work center 的定义进一步明确：**"area 之下、执行生产、存储、物料移动或其他 L3/L4 调度活动的设备元素"**。

三条推论：

1. **Area 是空间/逻辑分组**，其下既有产能单元也有存储区；所以"空间"与"产能"在标准里就已经是两类设备，不是一个对象。
2. ISA-95 的 Work Center **同时承担"可调度分组"与"产能锚点"**，这是 MES 视角；WMS 视角更关心"作业动作"（拣/上/盘），因此我们把它拆成 `work_area` + `work_center` 是**有意识的偏离**，需要在文档中写明映射（见 §6）。
3. storage zone 在标准里是"被调度的设备"，不是 location 的父节点；本项目的 `zone` 是结构节点、`work_area` 是行为聚合，两者都不应冒充对方（与既有 §1.3 结论一致）。

---

## 2. ERP 侧

### 2.1 Microsoft Dynamics 365 SCM（〔官〕字段可核）

层级：**Site → Production unit → Resource group → Operations resource**。

| 对象 | 关键事实（原文要点） | 对本项目的含义 |
|---|---|---|
| **Production unit** | 管理单元，是 resource group 的集合；一个组只能属一个生产单元；**必须关联 site**；可指定 **picking warehouse + storage warehouse**；不产生事务影响，只做汇总/过滤 | 相当于"车间/生产单元"层；不改变账务 → 我们无需单独建表，可用 `work_center.parent_work_center_id` 两层表达 |
| **Resource group** | 定义所属资源的 **site、production unit、warehouse 上下文**；通常对应车间地面黄线划出的工作单元；是排产粒度 | ≈ 我们的 `work_center`；**warehouse 上下文挂在产能单元上**，与 MD-29 同 plant 约束一致 |
| **Operations resource** | 机器/工具/人/设施/供应商；有**每小时产能**与产能单位；可挂多个 resource group（时间段不可重叠）；Vendor 类型用于分包 | 我们缺 resource 层；`capacity_per_shift` 是粗粒度，单机/工时需 resource（P2） |
| **Lean work cell** | 被标记为工作单元的资源组；必须指定 **input warehouse+location、output warehouse+location、runtime cost category**；产能直接记在组上 | 线边/下线库位**挂在产能单元**上，不是挂在 location 上 → 补给策略应带"输入/输出"方向（已在规格中合并进 `replenishment_policy`） |
| 生产输入库位 | 生产订单消耗物料的默认库位；发料前先移动到输入库位 | 对应 `area_type=line_side`；输出侧（成品下线）我们尚无对应 `area_type` |

补充约束（官方培训原文）：生产单元的 picking/storage warehouse **只能选同一 site 的仓库** → 直接支持"作业区/线边仓与产能单元必须同工厂"。

### 2.2 Infor LN（〔官〕会话级可核）

| 对象 | 关键事实 | 对本项目的含义 |
|---|---|---|
| **Work Center** | "由一组人或机器组成、能力相同、可作为整体做产能需求计划与详细排程的生产区域"；参与成本估算；有工作日历、Line Station / Buffer 类型、共享工作中心、任务关系、机器/操作员数量计算 | 我们的 `work_center` 字段（category / shift / cost_center / parent）与之高度一致；**缺"替代/共享"关系** |
| **Warehouse** | 属于 Site + Enterprise Unit；`Warehouse Type` 可为 **Shop Floor** | 线边在 Infor 是**仓库级角色** |
| **Shop Floor Warehouse** | 为工作中心供应中间库存；可绑定**单个工作单元、装配线或一个以上工作中心**；可由补货订单或拉动式供货（Order Controlled/Batch、Order Controlled/SILS、Order Controlled/Single、**KANBAN**、Time-Phased Order Point）；物料离开线边仓投入生产时才计入 WIP | 同时印证三件事：① 线边仓 ↔ 工作中心是 **N:M**（=我们的 `work_area_work_centers`）；② 补给方式至少 4 类（=我们的 `supply_type`）；③ 线边库存**不计 WIP**（账务口径要写清） |

### 2.3 用友 / 金蝶（〔官〕帮助中心可核）

| 产品 | 事实 | 对本项目的含义 |
|---|---|---|
| 用友 U9 cloud | 工作中心是**排产基本单位**，是 MES 与 ERP 成本的对接桥梁：**与 MES 工作站对接、与 ERP 成本中心对接**；同组织下编码/名称唯一；被工作站、工艺路线、工序计划引用时不可删；作业子表按作业类型维护 | 我们的 `work_center.category` 偏"设备形态"；用友把**作业类型**挂在工作中心下 → P2 可加 `work_center_operation_type`（或先沿用枚举） |
| 用友 U8 | 建工作中心前须定义**工作中心分类、工作日历、部门档案**，可选计量、仓库档案、客商、工厂级参数；有**替代工作中心**页签 | ① 分类是主数据而非枚举；② 替代关系是真实需求（P2）；③ 仓库档案可作为工作中心默认仓 |
| 金蝶云 | 工艺路线包含**工作中心、标准工时定额、工具和资源**；用于工序排程、工序汇报、车间成本核算 | 资源（工具/设备）挂在工艺/工序上 → 支持我们 P2 引入 resource 层 |

---

## 3. MES 侧

| 产品 | 事实 | 结论 |
|---|---|---|
| Siemens Opcenter | Factory Hierarchy 由 **sites 与 work units** 构成；Intosite 把 sites/work units 映射到 **zones、layers、X/Y/Z 位置** | 执行层级与三维空间是**两套模型**：空间映射不改变执行层级 → 我们 `zone`（结构）与 `work_area`（行为）分离正确，且不必给 zone 加类型 |
| Rockwell Plex / FactoryTalk | 明确按 ANSI/ISA-95 分层，MES 位于 L3 | 与 ISA-95 同构，无新增层级 |
| Opcenter Execution 产品说明 | 管理"工作中心之间及工作中心内部"的物料移动与存储 | 工作中心内部也可有存储点 → 我们的"作业区成员 = bin"不受影响，但说明**线边可以细到工作中心内部**，不应把线边强制提升为仓库级 |

---

## 4. WMS 侧（Manhattan / Blue Yonder / Körber）

〔中〕公开资料只到机制层，无字段手册：

| 产品 | 公开事实 | 结论 |
|---|---|---|
| Manhattan Active WM | 统一 WMS + Labor Management + Slotting；劳动管理做实时任务优先级与资源分配 | 作业区在 WMS 侧主要服务**派工与人力**，不承担产能成本 → 与我们的 `work_area` 定位一致 |
| Blue Yonder WMS | 管理员角色覆盖 **warehouse layout、location type、zone**；储位智能做需求模式/空间利用/行走路径 | 仍是"facility → location type → zone → location"四段，无跨仓作业区 |
| Körber / Infor WMS | 同构（facility/area/zone/location + 策略） | 无新增维度 |

> 与既有研究一致：WMS 侧的 Work Area 是 **facility 级**、只做活动/人力分组；制造的 Work Area/Work Center 才管产能。两者都不能扩到 site 级。

---

## 5. 三轴咬合矩阵（扩展版）

| 轴 | SAP | Oracle Fusion | D365 | Infor LN | ISA-95 | 本项目（P1/P2） |
|---|---|---|---|---|---|---|
| 工厂/站点 | Plant | Inventory Org（plant 类型） | Site | Site | Site | site 节点；`warehouse_role=plant` 的 warehouse |
| 存储点 | Storage Location | Subinventory | Warehouse + Location | Warehouse（Type=Shop Floor 为线边） | Storage zone/unit | `location_class.stocking_role`（过渡） |
| 空间分组 | Storage Section / Activity Area | Work Area（WMS facility 级） | Area / Zone | Zone | Area | `zone`（结构） |
| 作业/流动分组 | Activity Area / PSA | WMS Work Area | 无独立对象（靠 location directive / input-output location） | 无独立对象（线边仓 + work center 绑定） | Work Center 的一部分职责 | `work_area` + `area_type` |
| 产能/成本 | Work Center | Work Center | Resource group（+Production unit） | Work Center | Work Center | `work_center`（P2） |
| 执行单元 | Resource | Resource | Operations resource | Machine / Operator | Work Unit | 缺（P2 评估 resource） |
| 线边补给 | PSA（Storage Bin 类型） | 线边子库存 + Work Area | input/output warehouse+location（挂工作单元/生产单元） | Shop Floor Warehouse（可绑多个 work center，KANBAN/TPOP/Order Controlled） | storage zone | `area_type=line_side` + `replenishment_policy` 扩展（P2） |

**读法**：所有产品的"存储点"都至少有一个**行为维度**（SAP 的 Storage Location、Infor 的 Warehouse Type、D365 的 input location、Fusion 的 Subinventory）；我们把这一维度落在 `location_class.stocking_role`，是粒度最细、能向下兼容三家的方案。

---

## 6. 对本项目的校准（逐条）

| # | 结论 | 依据 | 对规格的影响 |
|---|---|---|---|
| C1 | `work_area` 归属单仓成立，**不做 site 级** | D365 资源组带 warehouse 上下文且仓库必须同 site；Infor 线边仓绑工作中心；ISA-95 Area 下才是 storage zone | 维持 P1 现有定义（MD-27/EX-23），不改 |
| C2 | `work_area` 与 `work_center` 必须两个对象 | 四家 ERP/MES 全部把"作业/空间"与"产能/成本"分开；用友工作中心直接对接成本中心，Manhattan 作业区只做派工 | 维持 P2 草案，不合并 |
| C3 | 线边有三种粒度（仓/库位/作业区），我们选**库位+作业区**最细粒度 | Infor 仓库级、SAP Storage Location 级、D365 location 级 | `stocking_role + area_type=line_side` 可模拟三家；**不扩 `warehouse_role`**（保留 `shop_floor` 作为 P2 逃生口） |
| C4 | 线边补给方向缺失 | D365 明确 input **与 output** 两组库位；Infor 线边仓只覆盖投入侧 | 扩展既有 `replenishment_policy`：`flow_direction` + `target_type/target_work_area_id` + `supply_method`；**不新建 supply_policy 表**（水位/提前期已在其中）；`area_type` 评估 `fg_output`（P2） |
| C5 | resource 层缺失 | D365 Operations resource（capacity/hour、vendor）、Infor machine/operator、用友工作站、ISA-95 work unit | P2 评估 `work_center_resource`（capacity_per_hour、efficiency、vendor_id）；P1/P2 先用"叶子 work_center"表达 |
| C6 | 替代/共享工作中心缺失 | 用友"替代工作中心"、Infor "shared work centers"、D365 资源可挂多组（时段不重叠） | P2 增 `work_center_substitute`（N:M + 有效期），不新建"共享"对象 |
| C7 | 空间与执行分离正确 | Opcenter Intosite 三维映射独立于执行层级；ISA-95 Area 含 storage zone | `zone` / `work_area` 维持现状，不给 zone 加类型 |
| C8 | Production unit 不必建表 | D365 明确其"不产生事务影响，只做汇总/过滤" | 用 `work_center.parent_work_center_id` 表达层级；不新增对象 |
| C9 | 线边库存不计 WIP 的口径要写清 | Infor：物料离开线边仓投入生产才计 WIP | 在 P2 生产/成本口径中注明；不影响 P1 |

---

## 7. 缺口与分期（S1–S8）

| # | 缺口 | 建议 | 依据 | 优先级 |
|---|---|---|---|---|
| S1 | 线边身份 | 沿用 `location_class.stocking_role=line_side`；全仓线边时给所有 bin 统一设置 | SAP / Infor / D365 三种粒度 | **P1（已落）** |
| S2 | 补给方向 | `replenishment_policy` 增 `flow_direction(issue/receipt/both)`、`target_type(work_area)`、`supply_method`；不新建表 | D365 input/output location；Infor 线边仓；V-20 | P2 |
| S3 | 成品下线暂存 | 评估 `area_type` 增 `fg_output`（下线/入库暂存），或复用 `staging` | D365 output location | P2 |
| S4 | 工作中心分类 | 由固定枚举升级为 `work_center_category` 主数据（用友做法） | 用友 U8 工作中心分类 | P2 |
| S5 | 替代/共享工作中心 | `work_center_substitute(work_center_id, substitute_id, valid_from, valid_to)` | 用友替代页签；Infor shared；D365 多组时段不重叠 | P2 |
| S6 | 资源层 | `work_center_resource`：`resource_type(machine/labor/tool/vendor)`、`capacity_per_hour`、`efficiency`、`vendor_id`、`status` | D365 operations resource；Infor 机器/操作员计算；ISA-95 work unit | P2（仅记录） |
| S7 | 作业类型 | `work_center_operation_type`（工作中心下的作业子表） | 用友 U9"作业子表" | P2（或先用枚举） |
| S8 | 生产单元 | 不建对象；用 `work_center.parent_work_center_id` 两层表达 | D365 production unit | 不做 |

**明确不做**：跨仓作业区、site 级 work_area、给 `zone` 加行为类型、把 work_area 与 work_center 合并、用 `warehouse_role` 取代 `stocking_role`。

---

## 8. 验收（AS-01～AS-06，研究级）

| # | 用例 | 通过标准 |
|---|---|---|
| AS-01 | 单仓约束 | 任意作业区成员跨仓写入被拒（对应 AC-12） |
| AS-02 | 线边三种粒度 | 仓级（全 bin 设 line_side）、库位级、作业区级都能筛出"线边库存"，且不改变账务 |
| AS-03 | 产能归属 | `work_center` 可挂 plant、成本中心、班次日历，并与 `work_area` 多对多 |
| AS-04 | 替代排产（P2） | 同 plant 内工作中心可按有效期替代排产，历史排程不被改写 |
| AS-05 | 资源明细（P2） | 若引入 resource，单机/单人产能可由 `capacity_per_hour × 班次` 复算，且与 `work_center` 汇总一致 |
| AS-06 | 补给策略（P2） | 4 类 `supply_type` + 方向可配置，并驱动补货任务；线边库存不计 WIP |

---

## 9. 开放问题

| # | 问题 | 当前建议 |
|---|---|---|
| Q1 | `warehouse_role` 是否增 `shop_floor` / `line_side` | **暂不**；用 `stocking_role` + 全仓设置模拟，保留 P2 逃生口 |
| Q2 | P2 是否引入 resource 层 | 先叶子 `work_center`；有单机产能/工时/分包需求再加 `work_center_resource` |
| Q3 | 是否新增 `area_type=fg_output` | P2 评估；P1 可用 `staging` 过渡 |
| Q4 | 是否建 production unit | 不建；`parent_work_center_id` 表达 |
| Q5 | `work_center.category` 是否主数据化 | P2；P1 枚举够用 |

---

## 10. 与既有结论的关系

- 与 [SAP 研究 §8](file:///d:/filework/excel-to-diagram/docs/specs/research-sap-factory-masterdata-2026-11-24.md) 一致：`work_area.warehouse_id` 必填、线边用 `area_type`、产能另建 `work_center`。
- 与 [Fusion 研究 §5](file:///d:/filework/excel-to-diagram/docs/specs/research-fusion-factory-masterdata-2026-11-24.md) 一致：撤回"site/warehouse 双级"选项。
- 与 [其他头部 WMS 库位档案研究](file:///d:/filework/excel-to-diagram/docs/specs/research-wms-other-vendors-2026-11-23.md) 互补：那份解决"库位档案三件套"，本文解决"工厂 → 作业区 → 产能 → 线边"的层级归属。
- 本文**不修改**实现规格；新增结论（S2–S7）以 P2 缺口形式登记，待拍板后再落 §4.10。

---

## Sources

- [OPC Foundation – ISA-95 Base Information Model（设备层级枚举与定义）](https://reference.opcfoundation.org/ISA-95/v100/docs/7)
- [OPC Foundation – ISA-95 ISA95EquipmentElementLevelEnum](https://reference.opcfoundation.org/ISA-95/docs/7.4.1)
- [ISO/IEC TR 63306-1:2020 – work center 定义](https://www.iso.org/obp/ui/#!iso:std:81277:en)
- [Microsoft Learn – Operations resources（resource group / production unit / lean work cell）](https://learn.microsoft.com/en-us/dynamics365/supply-chain/production-control/operations-resources)
- [Microsoft Learn – Create a production unit（同 site 仓库约束）](https://learn.microsoft.com/en-ie/training/modules/set-up-use-production-control-discrete-manufacturing/create-production-unit)
- [Microsoft Learn – 生产输入库位](https://learn.microsoft.com/zh-cn/training/modules/manufacture-warehouse-mgmt-dyn365-supply-chain-mgmt/01-prod-input-location)
- [Infor LN – Work Centers (tirou0101m000)（含 Shop Floor Warehouse 定义）](https://docs.infor.com/ln/10.5/en-us/lnolh/help/ti/rou/tirou0101m000.html)
- [Infor LN – Warehouses (whwmd2500m000)（Site / Enterprise Unit）](https://docs.infor.com/ln/10.8/en-us/lnolh/wholh/help/wh/wmd/whwmd2500m000.html)
- [Infor LN – Warehousing User Guide（Warehouse Type = Shop Floor）](https://docs.infor.com/ln/10.7/en-us/lnolh/docs/ln_10.7_whwarehousesug__en-us.pdf)
- [用友 U9 cloud – 工作中心帮助（排产基本单位、对接 MES 工作站与成本中心）](https://c2.yonyoucloud.com/iuap-hc-client/ucf-wh/client/index.html#/detail/ed_workcenter_list?nodeId=e4956224-91a3-4481-b190-a5e4f20a03d5&productline=diwork&type=&localeHelp=zh_CN)
- [用友 U8 – 工作中心维护（分类/日历/部门/替代工作中心）](https://u8chelpcenter.yonyoucloud.com/help/simpchn/mm053.html)
- [金蝶云 – 工艺路线（工作中心、标准工时、工具与资源）](https://help.open.kingdee.com/dokuwiki/doku.php?id=%E5%B7%A5%E8%89%BA%E8%B7%AF%E7%BA%BF)
- [Siemens Opcenter X 2601 – Factory Hierarchy 与 Intosite 空间映射](https://blogs.sw.siemens.com/opcenter/whats-new-in-opcenter-x-2601/)
- [Siemens Opcenter Execution – 工作中心间/内物料移动与资源管理](https://plm.sw.siemens.com/ko-KR/opcenter/execution/)
- [Rockwell Plex – What is MES（ISA-95 分层）](https://www.rockwellautomation.com/content/plex/global/apac/en/products/manufacturing-execution-system/what-is-mes.html)
- [Blue Yonder – WMS Administrator Role（warehouse layout / location type / zone）](https://education.blueyonder.com/subscription-courses/5701-wms-adminstrator-role/)
- [Manhattan Active Warehouse Management – 产品页（WMS + Labor + Slotting 统一）](https://www.manhattanassociates.biz/solutions/supply-chain-management-software/warehouse-management)
- [Manhattan Active Labor Management – 任务优先级与资源分配](https://www.manh.com/products/manhattan-active-labor-management)
