# 资产采购 → 验收 → 建卡 → 安装 → 投运 → 资本化（含逆向）Spec v1.0

> 日期：2026-11-22 · 性质：实现级 spec（字段/规则/事件/验收），不含代码
> 上游：[资产域统一模型 v0.2](file:///d:/filework/excel-to-diagram/docs/specs/spec-asset-management-domain-model-2026-11-22.md)、[P0 实现方案](file:///d:/filework/excel-to-diagram/docs/specs/plan-asset-management-p0-implementation-2026-11-22.md)、[P0 字段清单](file:///d:/filework/excel-to-diagram/docs/specs/spec-asset-p0-schema-2026-11-22.md)
> 目标：补齐 P0-1～P0-7 未覆盖的「采购到资产」主干与逆向，形成可落库的 P0-8 切片。

---

## 1. 范围

覆盖：采购申请 → 采购订单 → 收货 → 来料验收(IQC) → 建资产卡 → 安装 → 调试/验收 → 投运 → 资本化；以及拒收、退货(RTV)、换货、已资本化退役等逆向与异常。

不覆盖（P1/P2）：折旧与总账凭证、在建工程(CIP)完整核算、项目转固、租赁/捐赠资产、盘盈盘亏、资产拆分合并、FA 外部系统实时同步。

---

## 2. Oracle 基准研究

### 2.1 Oracle Fusion 的做法（2024–2026 文档）

| 能力 | Oracle Fusion 做法 | 启示 |
|---|---|---|
| 资产标识 | 采购行本身没有 Asset 区；**AP 发票行/分配**上勾 `Track as Asset`，资产科目会自动触发该标记；资产类别可由 item（Purchasing/Inventory）默认 | 资产判定可与采购解耦，落在「成本入账」环节；本系统无完整 AP，应在 PO/收货行提前落标记 |
| 收货即建资产 | 23B 起支持 **Create Fixed Asset = At Receipt**（收货目的地=Expense、序列全程跟踪、应计在收货）；可选自动创建维护资产并自动关联固定资产 | 「入库后建资产」是 Oracle 官方主路径之一，验证本方案 D3 |
| 资产入账队列 | 收货后跑 **Transfer Receipts to Mass Additions**；发票走 **Create Mass Additions for Assets**；资产侧复核后转正式资产 | 建卡与资本化可分离：先入待处理队列，复核后转固 |
| 金额阈值 | **Prepare Asset Transaction Data** 按配置阈值自动判定费用化/资本化 | 阈值是正式产品能力，需参数化而非写死 |
| 序列件 | 收货建维护资产时，**每个序列各建一个资产** | 与「一序列一卡」一致 |
| 安装/投运 | 固定资产有 Date in Service；维护资产(installed base) 与固定资产**多对多、带有效期**关联 | 设备台账 ≠ 财务资产；关系需带有效期 |
| 资本化 CIP | 项目成本归集 CIP → Transfer Assets to Assets → 复核 → Capitalize CIP Assets | CIP 属 P1，本 spec 只预留状态 |
| 退役/处置 | FA 有 Retire、Reclassify、Adjust Units；权限分离 | 已资本化资产必须先退役，不能直接退货 |
| 退货(RTV) | 收货事务支持 Return to Vendor；EBS 已知缺陷：RTV 早于资产接口运行时仍会生成资产 | 逆向必须有「建卡/RTV 先后」门禁 |

### 2.2 Oracle EBS 的做法

- Item 上维护 Asset 属性（资产类别、Asset Unit），收货后经 `Create Assets: Interface Inventory transactions to Fixed Assets` 进入 FA；AP 侧经 Mass Additions 进入 FA。
- eAM 维护资产通过 `Asset Number` 关联 FA 资产；工单区分资本化/费用化。
- 同样存在「RTV 后资产仍被创建」的时序缺陷，需要在接口前拦截。

### 2.3 对本系统的结论

1. **资产/物料判定必须前置到 PR**（Oracle 靠 AP 兜底，本系统没有完整 AP，晚判定会返工）。
2. **建卡（维护台账）与资本化（财务资产）分离**，对齐 Oracle「维护资产 ↔ 固定资产」。
3. **RTV、建卡、资本化三者要有明确时序门禁**，否则复现 Oracle 的 RTV 脏数据缺陷。
4. 阈值、资本化时点、拆卡策略全部参数化。

### 2.3 其他头部产品对照（二次研究）

| 产品 | 资产判定时点 | 阈值维度 | 低值/建卡策略 | 退货与资产 |
|---|---|---|---|---|
| SAP S/4HANA (MM + FI-AA + PM) | PO 行科目分配类别 **A**，收货前必须维护资产号；收货即资本化（收货月计提） | 资产类别 / 折旧范围；低值资产(LVA)在资产类别或折旧码上标识 | 低值资产仍资本化但立即/加速折旧；PM 设备主数据通过 Asset Number 关联 FI-AA | 退货走采购退货/冲销；AuC 用 WBS/PM 订单归集后结算 |
| Oracle Fusion | AP 发票分配 `Track as Asset`；**23B 支持收货即建固定资产**（Create Fixed Asset = At Receipt） | Capitalization threshold + **Low Value threshold**（双阈值，按账簿/类别配置） | 低于资本化阈值自动费用化；低值资产可资本化但当期全额折旧 | RTV 是收货事务；已资本化需先 FA 退役 |
| IBM Maximo | **收货含 rotating item 时自动建资产**；资产有 Purchase Price/Installation Date | 资产类型/科目 | 资产与旋转件（可修复件）区分；资产台账独立于财务 | 退货走收货退回；资产状态需先停用/处置 |
| Dynamics 365 (SCM + Finance) | PO 行标记固定资产 + 资产组；发票过账生成购置交易 | **固定资产组(Fixed asset group)** 上配置资本化阈值 | **低于阈值仍创建资产，仅取消“折旧”勾选** | 采购退货需先冲减购置/处置，资产状态联动 |
| IFS Cloud | 采购/项目/调试全生命周期；项目成本资本化(WIP) | 项目/资产类别 | 采购→调试→运营→退役一条链 | 退役/处置有独立状态流转 |

共同规律：
1. **阈值按“资产类别/资产组”配置，不按组织**；币种随类别或账簿。
2. **低于阈值不等于不建资产**：D365 仍建资产只是不折旧；Oracle 低值资产仍资本化后立即折旧。台账与财务处理是两件事。
3. **资产判定时点分两派**：SAP 在 PO（财务预建资产号），Oracle/D365/Maximo 在收货/发票；本系统无完整 AP，PR 判定 + 收货建卡是折中。
4. **已资本化资产的退货必须先财务退役**，没有产品允许直接退货。

---

## 3. 现状与差距

| # | 现状 | 差距 |
|---|---|---|
| G1 | PO 行有 `PO_ASSET` + `asset_category_code` / `capitalization_flag` / `capitalization_date` | PR 行无资产字段；item/item_group 无资产默认；无金额阈值 |
| G2 | 收货过账建库存、序列、IQC 检验单 | 收货行不携带资产字段；无「收货→建卡」事件/服务 |
| G3 | `equipment` 有 serial/item/commission_date/warranty | 无采购来源、供应商、取得成本、资本化状态/日期 |
| G4 | 安装记录有 installed_at/dismantled_at/location/work_order | 无调试/安装验收字段 |
| G5 | IQC 处置含 accept/use_as_is/rework/scrap/return | `return` 不自动生成 RTV；未过账拒收无法 RTV |
| G6 | RTV 完整，但只接受已过账收货、只看库存 | 不校验安装/工单/case/资本化状态；不结束财务关联 |
| G7 | `asset_financial_link` 只有外部映射 | 无资本化状态与成本；退役不自动结束关联 |
| G8 | `EQUIPMENT_NO` 序列未 seed | 自动建卡无法编号 |
| G9 | 无供应商发货/在途(ASN)对象；入站 delivery 在收货时才创建 | 无法提前登记在途、无法按发货批次预约收货 |
| G10 | 开箱检验只有 `inspections(receiving)`；HU 无拆箱状态，检验单无包装状态/拆箱人 | 破损、短装、错发的包装证据缺失 |
| G11 | 上架只有 `putaway_location_id` 校验，无上架任务/执行确认 | 收货过账即视为入库，货未上架也可能被领用 |
| G12 | `work_order` 无库存余额/批次/序列的 subject 关联（只有 equipment_id），增值 WO 无法直接指向在库物料 | 需通过“组件投入 + 产出物料 + 库存事务”间接表达；P1 再评估轻量关联 |
| G13 | `work_order_execution_service` 不产生库存事务，完工入库需显式调用库存服务 | 增值 WO 完工后库存未变，需集成编排 |
| G14 | `work_order` 无 delivery 直连 FK；入库前增值缺 link 载体 | P0 新增 `work_order_delivery_links`（唯一新增表）；库内仍靠事务来源反查 |
| G15 | 多 WO 串行时，增值产出新序列后原 delivery_line 不再是身份锚点；无 `parent_link_id` 字段 | P1 增加身份交接链；P0 通过“产出后改用 serial link”规避 |
| G16 | 路由规则无入站匹配维度；动作注册无 asset/receipt/inventory 动作 | P0 按声明加 3 列 + 注册入站动作；不得在节点内直写表 |

---

## 4. 决策（编码前锁定）

| # | 决策 | 理由 |
|---|---|---|
| D1 | 资产判定在 **PR 提交时**完成，PO/收货继承 | 避免到 PO 才改；Oracle 的 AP 兜底本系统不具备 |
| D2 | 判定采用三层：item 默认 → 金额阈值 → 人工覆盖（必填原因） | 与 Oracle 的 item 默认 + 阈值 + 人工复核一致 |
| D3 | **台账建卡**与**财务资本化**分两个轴：台账 `asset.ledger.creation_timing=receipt/inventory_issue/installation`；资本化 `asset.capitalization.date_basis=commissioning/acceptance/receipt/issue` | 安装验收记录强依赖 equipment_id，台账卡必须先于安装存在；“不建卡”只能指不资本化 |
| D4 | **一序列一卡**；非序列按数量拆卡，上限参数化 | 对齐 Fusion 序列件策略 |
| D5 | **设备台账与财务资产分离**：`equipment` 是维护台账；资本化用 `capitalization_status` + `asset_financial_link` | 对齐 Oracle 维护资产 ↔ 固定资产 |
| D6 | 资本化时点默认 **投运日**，可配置为验收日/收货日/领用日；只记状态与成本，不做折旧凭证 | 财务凭证属 P1 |
| D7 | 成本来源优先级：已匹配发票行 > PO 单价×净收 > 收货成本；差异超容差挂「待复核」；**不从库存余额取成本**（本系统无库存估价层） | 对齐 Oracle 收货/发票两种 Mass Additions 来源 |
| D8 | 来料验收沿用 `inspections`；安装调试验收落 `equipment_installations.commission_*`，不新建验收单据 | 避免新表；P1 再评估 commissioning 单据 |
| D9 | **RTV 门禁**：未资本化的已安装资产先拆卸、校验无 open 工单/case 才可退；已资本化必须先退役/冲销 | 防止 Oracle 式 RTV 脏数据 |
| D10 | `use_as_is` 可建卡但标记 `CONDITIONAL` 并自动开 case 跟踪；`rework` 不建卡；`scrap` 不建卡、走损失 | 例外可审计 |
| D11 | 直发现场、CIP、租赁/捐赠、盘盈盘亏、拆分合并 → P1/P2 | 控制 P0 范围 |
| D12 | 「库存转资产」= 出库事务 `ISSUE_TO_ASSET` + 建卡（或状态转正），**必须扣减库存**，禁止台账与库存双计 | EBS「Interface Inventory transactions to FA」、SAP 241 出库转资产、D365 库存转固定资产日记账 |
| D13 | 支持**直入资产、不入库存**：PO 行 `receipt_destination=ASSET_DIRECT` 时跳过库存过账，直接建卡；**该模式强制台账建卡时点=receipt**（否则货权无载体） | SAP 科目分配 A（非库存收货）、Oracle 收货目的地 Asset |
| D14 | **四轴状态不混用**：库存可用性（unrestricted/inspection/blocked）≠ 序列用途（在库/在途/耗用）≠ 设备生命周期（DRAFT/IN_STOCK/INSTALLED/IN_SERVICE）≠ 安装工序状态（`work_order_operations.status`）。**建卡条件是“需安装/需维护/按资产管理”任一成立，不要求资本化**；普通可维护库存也建台账卡并走安装工序，`NOT_CAPITALIZED` | 状态语义单一事实；序列状态机全物料共用，不能塞资产语义 |
| D15 | **delivery_line 的 step 只覆盖物流段**：复用现有 `status`（行级最远里程碑）+ `planned/shipped/arrived/posted_qty`；不把安装/调试/验收写进 delivery_line。全链看板如需单一 step，只做**只读派生投影**，不作为门禁真源 | delivery_line 是数量行且被销售/调拨/退货共用；安装验收是台/序列级、属另一域 |
| D16 | **安装/调试/验收的过程用「工序」表达**：安装工单 `work_order` + `work_order_operation`（开箱就位→安装→接线→单机调试→联调→验收），`count_point` 作验收关卡；安装记录不再新增独立 `stage`（如需展示只做派生），只保留 `commission_result/commissioned_at` 结论 | 工序本就是工单作业步骤载体（含服务步骤），已有 `count_point/control_key/qty_confirmed`，避免与 stage 双真源 |
| D17 | **入库增值服务（贴标/分装/套件/组装/校准/返工）用 WO 表达**：改变形态用 `order_type=production`（`item_id` 产出 + `work_order_component` 投入），不改变形态用 `service`；WO 只记作业/工时/成本，**库存增减仍由 `inventory_transaction` 承担**；增值不自动资本化 | WO 已有 production/service 类型、产出物料、组件与工序；库存与作业必须分域 |
| D18 | **WO 不直接挂 delivery**：作业与库存的执行关联走 `inventory_transaction.source_doc_type/source_doc_id/source_line_id`（source=work_order）；追溯来源走“WO→库存事务→入库事务(source=delivery_line)→delivery”。只有**收货现场/越库增值（尚未形成库存余额）**才允许 WO 直挂 `delivery_line` | 入库后增值与库存余额/批次/序列关联才准确；直挂 delivery 行在一对多、部分收货时会失真 |
| D19 | **身份用链接、数量用余额**：WO↔序列/HU 复用 `document_serial_link` / `document_hu_link`（doc_type 已含 work_order）；WO↔delivery_line 新增轻量 `work_order_delivery_links`；WO 不再新增 serial/batch/HU 可空外键 | 避免 WO 上多列可空 FK 与双真源；复用现有通用链接 |
| D20 | **一条 delivery_line 可关联多个 WO，但必须按 qty 切片 + 状态机**：P0 仅采购入站行；序列件强制同时有 serial link；并发用条件更新；不做任意单据行↔WO 的多态表 | 多 WO 是真实场景（增值→检验→安装、并行、返工）；无约束的通用 join 会超分配、断链、双计 |
| D21 | **编排复用 fulfillment 四层配置**：L1 参数产事实 → L2 路由选 `workflow_key` → L3 模板只声明 action → L4 运行实例幂等且固定版本；路由只做等值匹配 | 避免再造规则引擎；单一 owner 防止配置双真源 |

---

## 5. 目标流程

### 5.0 物流段与资产段的载体分工

`delivery` 是**货物流锚点**（收货单已是 delivery 的写锚视图），不是安装/调试/验收载体；资产段另有两个锚点：`equipment_installations`（装）与 `equipment`（资产）。

| 业务步骤 | 当前载体 | 结论 |
|---|---|---|
| 供应商发货 / 在途 | **无 ASN/在途单**；delivery 只有 `carrier_name/tracking_no/shipped_at`，且入站 delivery 由收货创建 | **缺**（P1） |
| 到货签收 | `delivery.received_by` + 收货单 `draft → posted` + `receipt_date` | 有（弱：无独立到货时刻） |
| 开箱检验 | `inspections(inspection_type=receiving)` + 序列；HU 仅 `open/sealed/shipped`，无拆箱事件 | 有（弱：无包装状态/拆箱见证） |
| 入库 / 上架 | `delivery_line.putaway_location_id` + `document_type.putaway_required` + 过账生成库存事务/余额 | 有（无上架执行确认） |
| 安装 | `equipment_installations`（installed_at/dismantled_at/location/work_order） | 有 |
| 调试 | `work_orders` + `work_order_operations`（工序）+ `measurement_records`（读数）；安装记录只存结论 | 组合，过程由工序承载 |
| 安装/调试验收 | 验收工序 `count_point` 确认 + 安装记录 `commission_result`；缺陷走 case/工单 | 有（无独立 SAT 单据） |
| 财务验收/转固 | `equipment.capitalization_*` + `asset_financial_link` | P0-8 落地 |

> **delivery_line 现成的“step”**：`status`（行级最远里程碑）+ `planned_qty/shipped_qty/arrived_qty/posted_qty/rejected_qty` + `putaway_location_id`，已能表达发货→到货→签收→入库；缺 `unpacked_*`。这些只用于物流段；安装/调试/验收由安装工单工序承载，结论落 `equipment_installations.commission_result`。

### 5.1 正向

```
PR(判定 charge_basis) → PO(PO_ASSET + 资产类别)
  → [供应商发货/在途: P1]
  → 到货签收(delivery.received_by + receipt draft)
  → 开箱检验(inspections=receiving) → 上架库位(putaway_location_id) → 入库过账
  ├─ receipt_destination=ASSET_DIRECT：跳过库存过账 → 验收通过/免检 → 建卡(IN_STOCK/待安装) → 安装 → 调试/验收 → 投运 → 资本化
  ├─ timing=receipt：验收通过/免检 → [事件] 建 equipment(IN_STOCK) → 安装 → 调试/验收 → 投运 → 资本化
  ├─ timing=installation：仅入库存 → 安装开工建台账卡 → 安装 → 调试/验收 → 投运 → 资本化
  └─ timing=inventory_issue：仅入库存 → 领用/转资产(ISSUE_TO_ASSET 出库) → 建 equipment → 安装 → 调试/验收 → 投运 → 资本化
```

要点：
- 建卡不替代库存事务；`ASSET_DIRECT` 例外，跳过库存且强制建卡。
- 草稿卡即可参与安装；`IN_SERVICE` 前不得计维保计划（预测只取 IN_SERVICE）。
- 资本化与投运解耦：低值资产可建台账但 `NOT_CAPITALIZED`，不建 `asset_financial_link`。

### 5.2 逆向

| 场景 | 时序 | 处理 |
|---|---|---|
| 未过账拒收 | 收货未 post，IQC=`return` | 生成 RTV 草稿（P0-8b：扩展为不经库存的收货退回） |
| 已入库未安装退货 | receipt posted，资产 DRAFT | RTV（现有）→ 草稿卡置 `SCRAPPED`（作废），释放序列 |
| 已安装未资本化退货 | INSTALLED | 拆卸 → 校验无 open 工单/case → RTV → 卡作废 → 结束 financial link（若有） |
| 已资本化退货 | CAPITALIZED | **阻断**；先 FA 退役/冲销（P1 接口），本系统 `capitalization_status=REVERSED` 后再拆卸退货 |
| 换货/补发 | 任意 | 旧卡按上述路径作废/退役；新收货新序列建新卡；不做「一张卡换序列」 |
| 红冲收货 | posted | 现有红字反冲；若已建卡则同步作废草稿卡，已资本化则阻断 |

### 5.3 异常

- 让步接收 `use_as_is`：建卡，安装记录 `commission_result=CONDITIONAL`，自动建 case（MAINT_NOTIFICATION，major）。
- 免检资产（`inspection_required=0`）：收货 post 即建卡。
- 超收/短收：按收货净收建卡；短收不建差额卡。
- 无 PO 收货：P1；P0 要求资产卡必须有来源收货行。
- 金额跨阈值：实际成本低于阈值 → `NOT_CAPITALIZED`（保留台账）；高于阈值但 PR 未标资产 → 挂「待复核」并告警。
- 序列缺失：序列件未登记序列 → 禁止建卡。

### 5.4 建卡时点模式（库存 / 直入资产 / 转资产）

| 模式 | 流程 | 适用 | 代价 |
|---|---|---|---|
| `asset_direct`（直入资产） | 收货跳过库存，验收通过即建卡；货权/位置由 equipment 承载 | 直发现场、大型设备、无仓储条件的项目 | 无库存账，领用/退库不能走库存事务；必须强制建卡 |
| `receipt`（卡随货） | 验收通过即建卡，`lifecycle=IN_STOCK`；库存与台账同时存在，用收货行/序列关联 | 直用设备、项目专用、需要全程保修/保养跟踪 | 台账与库存双账，需要对账 |
| `inventory_issue`（卡随领用） | 先正常入库；领用/安装时做 `ISSUE_TO_ASSET` 出库并建卡 | 集中仓储、设备池、备用机、后续分配 | 在库期间无资产台账（保修/盘点盲区） |
| `installation`（卡随安装） | 库存在账；安装开工时建台账卡（不资本化），验收/投运后再资本化 | 需安装调试后才确认资产，但安装过程必须留痕 | 建卡晚于收货，收货到安装之间无台账 |

实现要点：
- **两个轴独立**：台账建卡（`asset.ledger.creation_timing`）决定什么时候有 `equipment` 记录；资本化（`asset.capitalization.date_basis`）决定什么时候转固。安装/验收单据只依赖前者。
- 两模式共用同一套 `equipment` 字段与资本化规则，仅触发点不同；`source_type=INVENTORY_ISSUE`。
- `asset_direct` 约束：`receipt_destination=ASSET_DIRECT` 时强制 `ledger.creation_timing=receipt`，且不写库存事务/余额；成本仍取 D7 来源。
- `ISSUE_TO_ASSET` 必须写 `inventory_transactions`（direction=out、affects_on_hand=1）+ 扣减 `inventory_balances` + 序列 `in_stores → issued` + `serial_transactions`，与建卡同一事务。
- 幂等键：`(inventory_transaction_id)` 唯一；同一序列不可二次转资产。
- 反冲：资产退回库存用 `RETURN_FROM_ASSET`（P1），不得直接改库存余额。
- 成本不从库存余额取（本系统无估价层），仍按 D7 从发票/PO/收货快照取值。

### 5.5 入库增值服务（普通库存）

| 场景 | 载体 | 库存动作 |
|---|---|---|
| 贴标/重新包装/分装 | WO `order_type=service` + 工序 | 形态不变：无须出入库；若换包装 HU，做 HU 转移 |
| 套件装配 / 简单组装 | WO `production` + 组件投入 + `item_id` 产出 | 组件 issue + 产出 receipt（新物料/批次/序列） |
| 校准/检测/返工 | WO `service`/`repair` + 测量记录 + case | 可用性变化用库存状态（inspection/unrestricted）或调整事务 |
| 增值后成为可维护设备 | WO + 工序 → 转资产/建卡 | 组件 issue，产出转 `equipment`（不重复入库） |

约束：
- WO 完成 ≠ 入库完成；完工入库必须显式写库存事务。
- WO 不作为资产判定依据；是否建卡/资本化仍走 `asset_lifecycle_service`。

关联链（现有字段即可，已核实）：
```
delivery → delivery_line（数量/批次/序列/HU/上架库位）
  ↑ receipt_line 是 delivery_line 的视图（delivery_id AS receipt_id）
  └─ inventory_transaction(source_doc_type=delivery, source_line_id=delivery_line.id)
        └─ inventory_balance → batches / serial_numbers → equipment

work_order ──(equipment_id)──→ equipment
work_order ──(item_id + planned_qty)──→ 产出物料
work_order ──(work_order_component.item_id)──→ 投入物料（不按批次/库存行）
work_order ──(inventory_transaction.source_doc_type=work_order, source_doc_id=wo.id)──→ 库存变动
```

| 场景 | 关联方式 |
|---|---|
| 入库后增值（已有库存余额） | WO 组件 issue / 产出 receipt 时写 `source=work_order` 的事务；来源经余额/批次/序列反查 delivery_line |
| 收货现场/越库增值（未入库） | WO 直接挂 `delivery_line`：新增 `work_order_delivery_links`（P0，见 §5.6） |
| 需要“这一单作业吃了哪几批” | P1 加 `work_order_inventory_links(wo, balance/serial, delivery_line, qty, role)`；P0 靠事务反查 |

### 5.6 Delivery / Work Order / 库存三方关系（细化）

#### 5.6.1 身份载体分工

| 载体 | 身份 | 关键字段 | 说明 |
|---|---|---|---|
| `delivery_line` | 单据行数量 | `planned/shipped/arrived/posted/rejected_qty`、`lot_no/serial_no/hu_no` | 入库前唯一货物锚点；行上的 lot/serial/hu 是**单值简写**，不是权威身份 |
| `handling_unit` | 包装身份 | `hu_no/status/location/parent_hu_id` | 可含多物料、多序列（`handling_unit_item` + `document_serial_link`） |
| `batches` | 批次身份 | `batch_no/item_id/expiry/quality_status` | 不可变；一个批次一个物料 |
| `serial_numbers` | 单台身份 | `serial_no/item_id/batch_id/current_location_id/usage_status` | 有独立状态机；一序列一台 |
| `inventory_balance` | 库存数量 | `item+location+batch+stock_status` → `qty_on_hand/qty_reserved` | **没有 serial/HU 维度**，只是数量事实 |

结论：HU / 批次 / 序列是“身份”，`inventory_balance` 是“数量”。WO 不能只挂余额，否则丢失身份；也不该在 WO 上同时加 delivery/serial/batch/HU 四个可空外键。

#### 5.6.2 关联矩阵（已核实）

| 关系 | 载体 | 现状 |
|---|---|---|
| WO ↔ 序列 | `document_serial_link(doc_type='work_order', doc_id=wo.id, line_id, direction)` | **已有**，`doc_type` 说明已列 work_order |
| WO ↔ HU | `document_hu_link(doc_type='work_order', doc_id, line_id, hu_id, direction, tentative, qty)` | **已有**，支持计划(tentative=1)/确认(tentative=0) |
| WO ↔ 批次 | 经 `serial_numbers.batch_id` 或 `inventory_transaction.batch_id` | 已有（间接） |
| WO ↔ 库存余额 | `inventory_transaction.source_doc_type='work_order'` + `source_line_id` | 已有（通用来源字段） |
| WO ↔ delivery_line | **无** | 唯一缺口，需新增轻量 link |

因此只缺一张表：`work_order_delivery_links(work_order_id, delivery_line_id, qty, role, status)`，其余全部复用。

#### 5.6.3 入库前（越库 / 收货现场增值）

1. WO 建单，挂 `work_order_delivery_links`；可分配量 = `arrived_qty − posted_qty − rejected_qty − 已链接未关闭 qty`。
2. 序列/HU 从收货侧链到 WO：`document_serial_link`、`document_hu_link(direction=INPUT, tentative=1)`。
3. 按工序执行（开箱、分装、贴标、组装、调试），**不产生库存事务**。
4. 完工时一个事务内完成：写收货/上架 `inventory_transaction(source=work_order, source_line_id=link.id)` → 关闭 delivery link → 更新序列 `usage_status` / HU `status`。
5. 若 `ASSET_DIRECT`：第 4 步不生成 `inventory_balance`，直接建卡。
6. 守卫：同一数量不允许既挂 delivery link 又已 posted；链接关闭与收货过账必须同事务。

#### 5.6.4 库内

- WO 通过 `document_serial_link` / `document_hu_link` 指向在库序列/HU；批次经序列或事务带出。
- 领用：`inventory_transaction(source=work_order, source_line_id=link.id, batch_id/serial)` → 余额减、序列 `issued/consumed`、HU 移位。
- 产出：production 完工写入库事务，生成新 `batch/serial/HU`，再用输出 link 挂回 WO。
- 不变量：
  1. 一个序列同一时刻只能有一个未关闭的 INPUT link；
  2. `Σ link.qty ≤ 可用量`（入库前按第 3 步公式，库内按 `qty_on_hand − qty_reserved`）；
  3. 序列的批次必须与链接批次一致；
  4. 工序 `count_point` 未确认前，不允许关闭输出 link；
  5. link 与库存事务必须一对一可追溯（事务 `source_line_id = link.id`）。

#### 5.6.5 与生产工序的对应

| 生产概念 | 本模型 |
|---|---|
| 工单组件需求 | `work_order_component`（物料+数量，不含批次/序列） |
| 实际领料（批次/序列/HU） | `document_serial_link` / `document_hu_link` + `inventory_transaction` |
| 工序 | `work_order_operation` |
| 完工入库 | `inventory_transaction(source=work_order)` + 新批次/序列 |
| 工单产出 | `work_order.item_id + planned_qty` |

这正是 SAP PP/PM 的“组件需求 / 货物移动”分层：需求按物料，执行按身份，台账按事务。

#### 5.6.6 分期

- **P0**：复用两张 document link；新增 `work_order_delivery_links`（只服务入库前增值）；完工入库显式写库存事务。
- **P1**：批次级计划分配（若业务需要预占批次）、HU 拆分、link 只读视图、跨单合并追溯。

### 5.7 多 WO 与阶段链接：通用性边界与风险

#### 5.7.1 能力确认

- **支持**：一条 `delivery_line` 在不同阶段挂多个 WO，按 `qty` 切片；串行、并行、返工都能表达（多行 link）。
- **不是**：任意单据行 ↔ 任意 WO 的通用 join。P0 只开放**采购入站行**（`delivery.direction=in` + 采购单据类型）。
- **通用的位置在服务层**（统一的货物分配服务），不是一张多态表；表仍分机制：数量分配用 delivery link，身份用 serial/HU link。

#### 5.7.2 三种多 WO 模式

| 模式 | 例子 | 关键要求 |
|---|---|---|
| 串行 | 增值 WO → 检验 WO → 安装 WO | 增值若产出新序列/批次，后续 WO 必须挂**新身份**，并记 `parent_link_id` 保持链路 |
| 并行 | 同一批货分给两个 WO（分装 + 贴标） | 按 qty 预占；互斥作业需 `allocation_mode=EXCLUSIVE` |
| 返工 | WO 完成后退回再开新 WO | link 需支持 `RETURNED` 与再分配，不能重复计消耗 |

#### 5.7.3 风险清单

| # | 风险 | 缓解 |
|---|---|---|
| R-1 | 并发分配导致超量 | `BEGIN IMMEDIATE` + 可用量条件更新；唯一键防重复行，数量另校验 |
| R-2 | 阶段双计：delivery link 与已过账数量并存 | 建链时校验 `arrived − posted − rejected − linked`；关链与过账同事务 |
| R-3 | 身份断链：增值后生成新序列，后续仍挂旧 line | 产出即切换锚点；`parent_link_id` 串链；序列件禁止只挂行 |
| R-4 | 两个 WO 对同一数量互斥作业 | WO 或 link `allocation_mode`（SHARED/EXCLUSIVE），EXCLUSIVE 时同数量只能一个活动 link |
| R-5 | delivery 取消/红冲后 link 悬挂 | 取消级联关闭 link；已 `CONSUMED` 必须先反向事务 |
| R-6 | 跨方向/跨组织误用（销售、调拨、退货行） | P0 限定采购入站；校验 header `org_id` 与 WO 一致 |
| R-7 | 返工循环重复消耗 | link 记 `qty_consumed/qty_returned`，状态机约束 |
| R-8 | 报表双口径（delivery 完成 vs WO 覆盖） | 明确 owner：物流完成看 delivery，作业完成看 WO，另一侧只读派生 |
| R-9 | 序列化货物只挂行级 qty，追溯不到台 | 序列件必须同时有 `document_serial_link`；行级 qty 只做总量控制 |
| R-10 | 为“通用”建单张多态表，约束变弱 | 不做多态 join；delivery link + serial/HU link 两机制并存 |

#### 5.7.4 link 状态机

```
PLANNED → RESERVED → IN_PROGRESS → CONSUMED → CLOSED
   └──────────┴──────────┴────────────→ CANCELLED
CONSUMED → RETURNED → (重新分配)
```

- 取消只释放未消耗量；已消耗必须反向事务后才能关闭。
- `CLOSED` 后不可改，只能新建 link。

#### 5.7.5 分期

- **P0**：一 line 多 WO、qty 切片、状态 `PLANNED/RESERVED/CONSUMED/CANCELLED`；仅采购入站；序列件强制 serial link；并发用条件更新。
- **P1**：`parent_link_id` 身份交接链、返工回流、`EXCLUSIVE` 并发、跨单追溯视图。

### 5.8 履约编排配置（复用现有 fulfillment）

结论：delivery→WO 属于**既有履约编排能力**，不新建编排引擎；按四层配置，每层单一 owner。

#### 5.8.1 四层配置

| 层 | 载体 | 职责 | 禁止 |
|---|---|---|---|
| L1 决策参数 | `control_parameter_defs/values` | 阈值、建卡时点、低值线 → 产出事实（`charge_basis`、`asset_managed`、`card_timing`） | 在路由里算金额/阈值 |
| L2 路由规则 | `fulfillment_routing_rules` | 事实 → `workflow_key`；只做等值匹配 | 写表达式、调用服务 |
| L3 编排模板 | `workflow` 定义（`publish_workflow` 幂等发布） | 节点、边、`action_id`、SLA | 新增编排表、节点内直写业务表 |
| L4 运行实例 | `workflow_runs` / `workflow_tasks` | 幂等键、固定版本、输入快照 | 回写配置层 |

#### 5.8.2 现有能力（已核实）

- 路由：[fulfillment_routing_service.py](file:///d:/filework/excel-to-diagram/meta/services/fulfillment_routing_service.py#L29-L31) 匹配键 `item_type/procurement_type/delivery_mode/site_id`，`priority ASC`，NULL=通配，默认规则兜底，明确“不做通用规则引擎”。
- 模板：[fulfillment_templates.py](file:///d:/filework/excel-to-diagram/meta/services/fulfillment_templates.py#L114-L121) 现有 4 个出站 `workflow_key`，系统节点走 `executor_config.action_id`。
- 引擎：`start_run` 支持 `version` 与 `idempotency_key`，`workflow_runs.uq_run_idempotency` 兜底。

#### 5.8.3 需补的配置（P0）

| 对象 | 变更 |
|---|---|
| `fulfillment_routing_rule.yaml` | 增 `direction`（in/out/both）、`document_type_id`、`charge_basis`；每方向各一条 `is_default` |
| 模板 | 新增 `wf-inbound-asset`、`wf-inbound-value-add`（不复制出站 4 个） |
| 动作注册 | `asset.create/commission/capitalize`、`receipt.post/putaway`、`inventory.issue_to_wo/receive_from_wo`、`quality.inspect` |
| 幂等键 | `inbound:{delivery_id}:{line_id}:{workflow_key}` |
| 干跑 | 暴露 `resolve_workflow_key` 只读预览，供规则中心 simulate |

模板草案（只列节点）：

```
wf-inbound-asset:        receive.verify → asset.create → commission → capitalize
wf-inbound-value-add:    link.value_add → work_order.value_add(dispatch/produce)
                         → quality.inspect → receipt.post → putaway → asset.create(可选)
```

#### 5.8.4 单一事实 / 元数据审视

| # | 问题 | 结论与处理 |
|---|---|---|
| F1 | 现有匹配键全是出站语义，入站无法路由 | 按声明层加列（`direction/document_type/charge_basis`），禁止运行期 ad-hoc ALTER |
| F2 | 全局 `is_default` 可能把入站/出站互相兜底 | 默认规则按 `direction` 隔离；无命中即 fail-closed |
| F3 | 动作注册只有 shipment/work_order | 先注册入站动作，节点只能走 `action_id`，不得直写表 |
| F4 | 模板是 Python 静态定义（设计允许） | 改模板必须升 `version`，不得原地改已发布版本；spec/种子不复制节点清单 |
| F5 | 路由服务不强制幂等键 | 入站调用必须传幂等键；否则事件重试会重复建 WO/资产 |
| F6 | 路由只存 `workflow_key`，不存版本 | 运行实例固定 `workflow_version` + 输入快照（引擎已支持），重放不受新版本影响 |
| F7 | 规则只有 `site_id`，无组织维度 | 确认租户隔离足够；跨法人场景再声明 `org_id`，不在 seed 里硬编码 |
| F8 | 无路由预览 | 提供 dry-run，返回命中规则/键/输入，避免配错只能靠线上试 |
| F9 | `delivery_line.status` 与流程节点双写 | 流程为执行真源；delivery_line 只做只读里程碑投影 |
| F10 | `charge_basis` 在路由时重算会漂移 | 在 PR/PO 行快照，收货行继承，路由只读快照 |

#### 5.8.5 分期

- **P0**：路由加 3 列 + 2 个入站模板 + 入站动作 + 幂等键 + dry-run；覆盖“收货→建卡/增值→入库”。
- **P1**：按 `asset_category_code` 细分模板、SLA/异常节点、规则变更审计与灰度。

---

## 6. 数据模型变更（字段级）

### 6.1 主数据

| 对象 | 字段 | 类型 | 说明 |
|---|---|---|---|
| `items` | `asset_managed` | boolean, 默认 false | 物料默认按资产管理 |
| `items` | `asset_category_code` | varchar(20), 可空 | 默认资产类别 |
| `purchase_order_lines` | `receipt_destination` | varchar(20), 默认 INVENTORY | INVENTORY/ASSET_DIRECT；仅 asset 行可设 ASSET_DIRECT |
| `items` | `asset_creation_timing` | varchar(20), 可空 | receipt/inventory_issue/installation；空则取 item_group 默认 |
| `item_groups` | `default_charge_basis` | varchar(20), 默认 inventory | inventory/expense/asset |
| `item_groups` | `default_asset_category_code` | varchar(20), 可空 | 类别默认 |
| `item_groups` | `default_asset_creation_timing` | varchar(20), 可空 | 建卡时点默认 |

### 6.2 采购

| 对象 | 字段 | 类型 | 说明 |
|---|---|---|---|
| `requisition_lines` | `expected_charge_basis` | varchar(20), 默认 inventory | PR 判定结果 |
| `requisition_lines` | `estimated_amount` | decimal(18,4), 可空 | 阈值判定输入 |
| `requisition_lines` | `asset_category_code` | varchar(20), 可空 | charge_basis=asset 必填 |
| `purchase_order_lines` | `capitalization_timing` | varchar(20), 可空 | 覆盖全局建卡时点：receipt/invoice/commissioning |

> PO 行已有 `line_type_id=PO_ASSET`、`asset_category_code`、`capitalization_flag`、`capitalization_date`，不重复建字段。

### 6.3 收货

| 对象 | 字段 | 类型 | 说明 |
|---|---|---|---|
| `receipt_lines` | `purchase_order_line_id` | integer, 可空 | 资产建卡反查（schedule 之外的第二锚点） |
| `receipt_lines` | `charge_basis` | varchar(20), 可空 | 收货时快照 |
| `receipt_lines` | `asset_category_code` | varchar(20), 可空 | 快照，避免 PO 后续变更影响 |
| `receipt_lines` | `capitalization_flag` | boolean, 可空 | 快照 |
| `receipt_lines` | `asset_card_status` | varchar(20), 默认 NOT_CREATED | NOT_CREATED/CREATED/SKIPPED/FAILED，幂等与重试用 |

### 6.4 资产台账

| 对象 | 字段 | 类型 | 说明 |
|---|---|---|---|
| `equipment` | `source_type` | varchar(20), 默认 MANUAL | PURCHASE/MANUAL/INVENTORY_ISSUE/TRANSFER/PROJECT |
| `equipment` | `source_receipt_line_id` | integer, 可空 | 来源收货行 |
| `equipment` | `source_inventory_transaction_id` | integer, 可空 | 库存转资产出库事务（timing=inventory_issue 时必填） |
| `equipment` | `purchase_order_line_id` | integer, 可空 | 来源采购行 |
| `equipment` | `supplier_id` | integer, 可空 | 供应商 |
| `equipment` | `acquisition_cost` | decimal(18,4), 可空 | 取得成本（整行/整卡） |
| `equipment` | `quantity` | decimal(18,4), 默认 1 | 非序列资产的卡内数量 |
| `equipment` | `unit_cost` | decimal(18,4), 可空 | 非序列资产的单件成本 |
| `equipment` | `low_value_flag` | boolean, 默认 false | 命中低值阈值（资本化但立即全额折旧口径） |
| `equipment` | `retirement_ref` | varchar(40), 可空 | 外部 FA 退役单号/凭证号 |
| `equipment` | `retired_at` | datetime, 可空 | 财务退役完成时刻 |
| `equipment` | `currency` | varchar(10), 默认 CNY | 币种 |
| `equipment` | `capitalization_status` | varchar(20), 默认 NOT_REQUIRED | NOT_REQUIRED/PENDING/CAPITALIZED/NOT_CAPITALIZED/REVERSED |
| `equipment` | `capitalized_cost` | decimal(18,4), 可空 | 资本化金额 |
| `equipment` | `capitalization_date` | date, 可空 | 资本化日期 |
| `equipment` | `card_seq` | integer, 默认 0 | 同一收货行的拆卡序号（0/1..n，幂等键组成） |
| `equipment_installations` | `commissioned_at` | datetime, 可空 | 调试完成时刻（**验收/投运时点唯一真源**） |
| `equipment_installations` | `commission_result` | varchar(20), 可空 | PASS/CONDITIONAL/FAIL；验收工序 `count_point` 确认后才可写（**验收结果唯一真源**） |
| `equipment_installations` | `commission_note` | varchar(500), 可空 | 调试/验收说明 |

> 单一事实约束：
> - 投运日统一使用 `equipment.commission_date`（已存在），**不新增 `in_service_date`**。
> - `equipment.lifecycle_status` 建议补 `IN_STOCK`（到货建卡后、安装前），粗粒度表达“是否有卡、是否在用”；细粒度过程只放 `equipment_installations.stage`。
> - 禁止把安装/验收写进 `inventory_balances.status` 或 `serial_numbers.usage_status`；前者是库存可用性，后者是全物料共用的物流状态机。
> - 安装验收结果只存 `equipment_installations`，equipment 不再冗余 `acceptance_result/acceptance_date`；页面按“当前有效安装记录”派生展示。
> - `equipment.quantity × unit_cost` 与 `acquisition_cost` 的关系由服务计算后写入，二者不独立可编辑；容器/安装等附加成本计入 `capitalized_cost`。

唯一/幂等：
- `equipment` 唯一 `(source_receipt_line_id, serial_number_id)`；非序列 `(source_receipt_line_id, card_seq)`（`card_seq` 为新列，整数）。SQLite 中 NULL 互不冲突，手工建卡（来源为空）不受影响。
- `asset_financial_link` 不变；`equipment_id` 仍可一对多外部系统。

### 6.5 参数（control_parameter_defs）

> 默认数值的唯一真源是 v356 种子（`control_parameter_defs`），本表只做展示；代码不得再写死默认值，解析缺失时 fail-closed（建卡置 `PENDING_REVIEW` 并告警）。

| code | 默认 | 说明 |
|---|---|---|
| `asset.capitalization.threshold` | 5000 | 资本化金额阈值；按物料组（映射资产类别）覆盖，组织/法人仅作二级覆盖 |
| `asset.low_value.threshold` | 20000 | 低值上限；≥资本化阈值且 < 本值 → 建台账、`NOT_CAPITALIZED`、`low_value_flag=1` |
| `asset.capitalization.currency` | CNY | 阈值币种 |
| `asset.ledger.creation_timing` | receipt | receipt/inventory_issue/installation（台账建卡时点，唯一建卡参数） |
| `asset.receipt.destination` | INVENTORY | INVENTORY/ASSET_DIRECT（直入资产默认值，PO 行可覆盖） |
| `asset.cost.tolerance_pct` | 5 | 发票与 PO 成本差异容差（%） |
| `asset.cost.variance.approval_pct` | 10 | 超此比例需审批 |
| `asset.cost.variance.approval_amount` | 50000 | 超此金额需审批 |
| `asset.nonserial.unit_card` | false | 非序列是否逐件拆卡；false=一行一卡 |
| `asset.nonserial.max_cards` | 50 | 逐件拆卡上限 |
| `asset.capitalization.date_basis` | commissioning | commissioning/acceptance/receipt |

### 6.6 阈值维度（决议：P0 不改平台表）

结论：**不新增 `control_parameter_values.asset_category_code`**。理由：

- 该表维度由 `rule_scenarios.DIMENSION_FIELDS` 统一投影（当前 4 维）；加列会改变 `control_parameter_value_key` 的发布审计键格式，影响所有参数的历史版本对比与规则中心。
- `asset_category_code` 目前是自由字符串（`purchase_order_line.asset_category_code`），无主数据表，直接做维度缺乏引用完整性。
- `item_group_id` 已在维度内，`item_groups.default_asset_category_code` 提供映射，P0 按物料组建模阈值即可等价覆盖类别。

| 步骤 | P0 落地 |
|---|---|
| 映射 | `item_groups.default_asset_category_code`；同一 item 不得出现两个类别（保存校验） |
| 解析 | `resolve_many(codes, {'org_id': org_id, 'item_group_id': item_group_id})` |
| 优先级 | 行级覆盖 > 物料组 > 组织+单据类型 > 全局（`specificity_rank`） |
| 种子 | 全局默认 + 按物料组覆盖；组织覆盖仅用于例外 |

P1 升级：若必须“类别级独立配置”，再新增专用 `asset_policy` 对象或给参数表加第 5 维并做审计键迁移；不在 P0 做。

### 6.7 开箱检验补充（P0-8 可选）

| 对象 | 字段 | 类型 | 说明 |
|---|---|---|---|
| `inspections` | `packaging_condition` | varchar(16), 可空 | GOOD/DAMAGED/PARTIAL/MISSING，开箱包装状态 |
| `inspections` | `unpacked_at` | datetime, 可空 | 拆箱时刻 |
| `inspections` | `unpacked_by` | varchar(64), 可空 | 拆箱见证人 |

> HU（`handling_units`）仅用于包装追溯，状态机 open/sealed/shipped 不含“拆箱”，P0 不扩展；开箱证据统一落检验单。供应商发货/在途（ASN）为 P1，不新建对象，先允许采购 delivery 预创建（direction=in）。

---

## 7. 规则

| # | 规则 | 执行层 |
|---|---|---|
| R1 | PR 行 `charge_basis=asset` 必须有 `asset_category_code`；否则阻断提交 | 服务守卫 |
| R2 | PR 提交时按 item 默认 → 阈值 → 人工覆盖顺序计算，覆盖必填原因 | 服务 |
| R3 | PO 行 `line_type=PO_ASSET` 必须有 `asset_category_code` | 现有守卫（已实现） |
| R4 | 收货过账快照资产字段；不得回读 PO 现值 | 服务 |
| R5 | 仅 `receipt_lines.asset_card_status=NOT_CREATED` 且验收通过/免检才建卡 | 事件消费者 |
| R6 | 资本化条件：`acceptance_result in (PASS, CONDITIONAL)` + `acquisition_cost ≥ threshold` + 已投运；`threshold ≤ cost < low_value_threshold` 时置 `low_value_flag=1` | 服务 |
| R7 | 已资本化资产禁止直接 RTV/报废；必须先 `capitalization_status=REVERSED` 且写 `retirement_ref` | 守卫 |
| R8 | 已安装资产 RTV 前必须无 open 工单/case，且先写拆卸记录 | 守卫 |
| R9 | 阈值以下资产保留台账、`NOT_CAPITALIZED`、不建财务关联 | 服务 |
| R10 | 序列件无序列号禁止建卡 | 守卫 |
| R11 | `scrap` 处置不建卡；`rework` 不建卡；`use_as_is` 建卡并开 case | 服务 |
| R12 | 阈值优先级：行级人工覆盖 > 资产类别参数 > 组织参数 > 全局默认；覆盖必填原因 | 服务 |
| R13 | 发票匹配发现资产科目但 PR/PO 未标 → 建卡置 `PENDING_REVIEW`，阻断资本化，转资产管理员复核 | 服务 |
| R14 | `inventory_issue` 模式：`ISSUE_TO_ASSET` 出库、库存扣减、序列 `in_stores→issued`、建卡必须在同一事务；禁止只建卡不扣库存 | 服务 |
| R15 | 同一 `inventory_transaction_id` / 同一序列只能转资产一次；唯一约束 + 先查后插 | 守卫 |
| R16 | 安装记录 `equipment_id` 必填：**没有台账卡就没有安装/验收载体**；“不建卡”只能解释为不资本化，不能解释为无台账 | 守卫 |
| R17 | `ASSET_DIRECT`：跳过库存事务/余额与上架校验，但必须同事务建卡；禁止“无库存又无卡”的收货 | 服务 |
| R18 | 安装/调试/验收过程只落 `work_order_operations.status`，禁止写入库存状态或序列 `usage_status` | 守卫 |
| R19 | 验收结果只能在验收工序（`count_point=true`）确认后写 `commission_result`；工序状态由工单状态机推进，禁止页面直改 | 守卫 |

---

## 8. 服务与事件

| 事件 | 触发 | 消费者 | 幂等键 |
|---|---|---|---|
| `ReceiptPosted` | 收货过账 | 现有库存/序列/OQC | `receipt:{id}:post` |
| `InspectionAccepted` | IQC 判定 accept/use_as_is 或免检 | 建卡服务 | `inspection:{id}:accepted` |
| `AssetDraftCreated` | 建卡成功 | 财务挂起、维保 | `receipt_line:{id}:card` |
| `EquipmentInstalled` | 安装 | 状态投影 | `installation:{id}` |
| `EquipmentCommissioned` | 调试/验收完成 | 投运、资本化 | `equipment:{id}:commission` |
| `AssetCapitalized` | 资本化完成 | 财务关联、报表 | `equipment:{id}:capitalize` |
| `VendorReturnPosted` | RTV 过账 | 资产作废/退役门禁 | `receipt:{id}:post` |
| `InventoryIssuedToAsset` | 库存转资产出库 | 建卡、资本化挂起 | `inventory_txn:{id}` |

事务边界：
- T-CARD：插入 equipment + 回写 `receipt_lines.asset_card_status` + outbox，同一事务；重复事件按唯一键返回既有卡。
- T-COMMISSION：写安装调试字段 + equipment 状态/投运/资本化字段 + outbox，同一事务。
- T-RTV：校验 → 拆卸（若已安装）→ 卡作废/阻断 → 复用现有 RTV 过账，同一事务。

---

## 9. 验收用例

1. PO_ASSET 行收货 → IQC pass → 自动建 1 卡/序列；重复事件不重复建卡。
2. 免检资产收货 post → 直接建卡。
3. 验收 `use_as_is` → 建卡 + `CONDITIONAL` + 自动 case。
4. 验收 `rework` / `scrap` → 不建卡。
5. 安装 → 投运 → 成本 ≥ 阈值 → `CAPITALIZED`，写资本化日期与金额。
6. 成本 < 阈值 → 保留台账 `NOT_CAPITALIZED`，无 financial link。
7. 已安装未资本化 RTV → 先拆卸、无 open 工单/case → 卡作废、RTV 成功。
8. 已资本化 RTV → 阻断并提示先退役。
9. 换货 → 旧卡作废 + 新序列新卡。
10. IQC `return`（未过账）→ P0-8b 下生成 RTV 草稿且不建卡。
11. 发票成本与 PO 差异 > 容差 → `capitalization_status=PENDING` 待复核。
12. `inventory_issue` 模式：入库不建卡 → 转资产出库 → 建卡 + 库存减少 + 序列 `issued`；库存与台账数量一致。
13. 同一序列/同一出库事务二次转资产 → 拒绝。
14. `installation` 模式：收货/在库不建卡，安装开工建台账卡，验收后在用并资本化。
15. `ASSET_DIRECT`：收货不产生库存事务/余额，同事务建卡；库存查询无该批，资产台账有卡。
16. 无台账卡尝试写安装记录 → 被拒（equipment_id 必填）。
17. 普通库存（`asset_managed=false`，如工装/量具）：建台账卡 → 安装工单工序全部确认 → 写 `commission_result=PASS` → `NOT_CAPITALIZED`，全程无财务关联。
18. 增值 WO（贴标/组装）：WO 工序完成不改变库存；显式库存事务后库存数量/批次才变化；未资本化。
19. 入库前越库：WO 挂 delivery_line，可分配量 = 到货 − 已过账 − 拒收 − 已链接；超量建链被拒。
20. 防重复：同一数量已 posted 后再建 delivery link 被拒；链接关闭与收货过账同事务。
21. 序列/HU：一个序列同时只能有一个未关闭 INPUT link；WO 完工后 `source_line_id` 可反查到 link 与事务。
22. 路由：入站采购退货行不命中入站默认规则（`direction` 隔离）；无命中 fail-closed。
23. 幂等：同一 `inbound:{delivery_id}:{line_id}:{workflow_key}` 重复触发只返回同一 run，不重复建 WO。
24. 版本：模板升级后，旧 run 仍按 `workflow_version` 重放，不串到新节点。

---

## 10. 分期

| 阶段 | 内容 |
|---|---|
| P0-8a | items/item_group/PR/收货行字段；阈值参数；收货验收通过建卡（含免检）；安装投运；资本化状态/日期；已安装未资本化 RTV 门禁；`EQUIPMENT_NO` 序列 |
| P0-8b | 未过账拒收 RTV；换货；发票成本与容差复核；已资本化退役状态联动；非序列拆卡；`inventory_issue` 建卡模式 + `ISSUE_TO_ASSET`；`ASSET_DIRECT` 直入资产 |
| P0-8c | `work_order_delivery_links` 货物分配；复用 serial/HU link；入站路由维度；`wf-inbound-*` 模板与动作；幂等编排；dry-run |
| P1 | CIP/项目转固、直发现场、租赁/捐赠、盘盈盘亏、拆分合并、commissioning 单据、FA 凭证/asset_handoff |

---

## 11. 待确认项的建议决议

| # | 问题 | 建议决议 | 依据 |
|---|---|---|---|
| Q1 | 阈值维度与优先级 | **业务维度按资产类别；P0 用物料组映射实现**：行级覆盖 > 物料组（映射类别）> 组织/单据类型 > 全局；不改参数表维度，避免发布审计键迁移；P1 再评估类别独立配置 | `item_group_id` 已是参数维度；`asset_category_code` 无主数据且加列会改全平台审计键 |
| Q2 | 低值资产是否建维护台账 | **建台账、不资本化**（`NOT_CAPITALIZED`，保留 `acquisition_cost`）；命中低值区间时 `low_value_flag=1` 供未来对接 FA 低值规则；纯耗材（`asset_managed=false`）不建 | D365 低于阈值仍建资产只是不折旧；Oracle 低值资产仍资本化后立即折旧；台账与财务是两件事 |
| Q3 | 非序列拆卡与命名 | 默认**一行一卡**（卡上 `quantity` + `unit_cost`）；仅当 `asset.nonserial.unit_card=true` 才逐件拆卡，上限 50，超过需审批；编号 `{asset_category_code}-{equipment_no}`，拆卡追加 `-01..-nn` | 避免非序列件资产爆炸；Maximo 只对 rotating item 建资产，不逐件拆普通物料 |
| Q4 | 成本差异复核责任人 | **资产管理员主责、财务会签**；差异 ≤ 容差自动通过；> 容差置 `PENDING_REVIEW`；> `asset.cost.variance.approval_pct`（10%）或 > `asset.cost.variance.approval_amount`（50000）触发审批。复核权限码 `asset.capitalization.review` | SAP/D365 均把购置成本校验放在财务侧；单一责任人会造成账实与预算脱节 |
| Q5 | 已资本化退货的退役发起方 | **外部 FA 主导，本系统只读同步 + 门禁**：FA 完成退役后回写 `capitalization_status=REVERSED` + `retirement_ref`；FA 不可用时允许资产管理员凭退役凭证手工登记后放行；本系统不反向驱动 FA 过账 | 所有主流产品都要求先财务退役再退货；本系统无总账，反向驱动会产生账实不一致 |
| Q6 | 资产判定时点是否学 SAP 预建资产号 | **不学**：保持 PR 判定 + 收货建卡；仅对单台 ≥ 50 万的大型资本支出（P1）支持 PO 阶段预建资产号 | SAP 靠 FI-AA 预建资产号；本系统无 AP/总账，预建会打断收货；Oracle/D365/Maximo 均支持收货建资产 |
| Q7 | 发票晚标资产如何处理 | 允许「迟到标记」：`vendor_invoice_line` 增 `asset_category_code/capitalization_flag`；匹配到资产科目但 PR/PO 未标 → 建卡置 `PENDING_REVIEW`，不阻断收货，阻断资本化 | Oracle 在发票分配才勾 Track as Asset；完全阻断会卡住已收货业务 |
| Q8 | 普通库存何时建台账卡 | **`asset_managed OR requires_installation OR maintainable` 任一成立即建**；`items` 增两个布尔字段；纯耗材不建。建卡≠资本化 | 工装/量具/备机需安装维保但不资本化；避免每件库存都生成卡 |
| Q9 | `ASSET_DIRECT` 放在哪期 | **P0-8b**：依赖路由/动作与“收货跳过库存”改造，不挤进 8a | 8a 先把建卡主链跑通，8b 再加直入与库存转资产 |
| Q10 | 入站路由维度 | **`direction + document_type_id + charge_basis`**；资产类别细分留 P1 | 三项即可区分采购入站、资产/物料/费用；类别细分可后加 |
| Q11 | 多 WO 并发策略 | **P0 支持串行 + qty 切片，默认 SHARED**；`EXCLUSIVE` 与身份交接链留 P1 | 先覆盖“增值→检验→安装”主链，避免过早做并发锁 |
| Q12 | `asset_financial_link` 组织范围 | **P0 补 `org_id` + `org_scope`** | 现只有 `legal_entity_org_id`，数据权限会越界 |
| Q13 | 发票晚标的字段落点 | `vendor_invoice_line` 增 `asset_category_code`、`capitalization_flag`；无匹配则建卡 `PENDING_REVIEW` | 现有行只有 `receipt_line_id/item_id`，无法表达资产标记 |

---

## 12. 参考

### Oracle

- [Track as Asset（Fusion Payables）](http://docs.oracle.com/en/cloud/saas/financials/25c/fappp/track-as-asset.html)
- [How Oracle Receiving Source Lines Are Imported（At Receipt）](http://docs.oracle.com/en/cloud/saas/financials/25d/faalm/how-oracle-receiving-source-lines-are-imported.html)
- [Mass Additions（含 Transfer Receipts to Mass Additions）](http://docs.oracle.com/en/cloud/saas/financials/26a/faalm/mass-additions.html)
- [Validate Capitalization Threshold Results](http://docs.oracle.com/en/cloud/saas/financials/23b/faias/validate-capitalization-threshold-results.html)
- [Overview of Assets Added Upon Receipt](http://docs.oracle.com/en/cloud/saas/financials/23c/faalm/overview-of-assets-added-upon-receipt.html)
- [Fusion Maintenance 23B: Capitalize Fixed Assets Upon Purchase Receipt](https://www.oracle.com/webfolder/technetwork/tutorials/tutorial/cloud/r13/wn/maint/releases/23B/23B-maintenance-wn.htm)
- [Fusion Maintenance 21D: Installed Base ↔ Fixed Asset 多对多关系](https://www.oracle.com/webfolder/technetwork/tutorials/tutorial/cloud/r13/wn/maint/releases/21D/21D-maintenance-wn.htm)
- [EBS: RTV 早于资产接口导致脏资产（已知缺陷）](https://support.oracle.com/knowledge/Oracle%20E-Business%20Suite/1129003_1.html)
- [Overview of Capitalization Threshold Amounts（双阈值）](https://docs.oracle.com/en/cloud/saas/financials/25c/faias/overview-of-capitalization-threshold-amounts.html)

### 其他产品

- [Dynamics 365: Acquire assets through procurement（阈值在固定资产组）](https://learn.microsoft.com/en-us/dynamics365/finance/fixed-assets/acquire-assets-procurement)
- [IBM Maximo: Rotating assets（收货可建资产）](https://www.ibm.com/docs/en/maximo-manage/cd?topic=inventory-rotating-assets)
- [SAP: MM 固定资产采购（科目分配类别 A）](https://blog.csdn.net/weixin_39636718/article/details/112438673)
- [SAP: 资产类别与低值资产(LVA)](https://sap.gugulii.com/docs/s4-fi/fi-a07-03/)
- [IFS Cloud: Asset Management（采购到退役全生命周期）](https://www.ifs.com/pt/assets/enterprise-asset-management/asset-management-in-ifs-cloud)

---

## 13. 实现方案（P0-8a / 8b / 8c）

### 13.1 变更文件清单

| 层 | 文件 | 变更 |
|---|---|---|
| 声明 | `meta/schemas/items.yaml` | `asset_managed`、`asset_category_code`、`requires_installation`、`maintainable` |
| 声明 | `meta/schemas/item_group.yaml` | `default_charge_basis`、`default_asset_category_code` |
| 声明 | `meta/schemas/requisition_line.yaml` | `expected_charge_basis`、`estimated_amount`、`asset_category_code` |
| 声明 | `meta/schemas/purchase_order_line.yaml` | `receipt_destination`、`capitalization_timing` |
| 声明 | `meta/schemas/delivery_line.yaml` + `receipt_line.yaml` | **物理列落 delivery_line**（receipt_line 是只读视图）：`charge_basis/asset_category_code/capitalization_flag/asset_card_status`；复用 `order_line_id`，视图补列 |
| 声明 | `meta/schemas/inspection.yaml` | 开箱字段（§6.7，可选） |
| 声明 | `meta/schemas/equipment.yaml` | 来源/成本/资本化/拆卡字段（§6.4），`ui_view_config` 同步 |
| 声明 | `meta/schemas/equipment_installation.yaml` | `commissioned_at`、`commission_result`、`commission_note`（过程状态复用工序，不新增 stage） |
| 声明 | `meta/schemas/work_definition.yaml` | `definition_kind` 增 `installation`（安装调试模板，可选） |
| 声明 | `meta/schemas/work_order_delivery_link.yaml` | 新增：`work_order_id/delivery_line_id/qty/role/status`，唯一 `(work_order_id, delivery_line_id, role)`；复用现有 hu/serial link |
| 声明 | `meta/schemas/fulfillment_routing_rule.yaml` | 增 `direction/document_type_id/charge_basis`；按方向种默认规则 |
| 配置 | `meta/services/fulfillment_templates.py` | 新增 `wf-inbound-asset`、`wf-inbound-value-add`（升 version 发布） |
| 配置 | `meta/services/fulfillment_action_registrations.py` | 注册 `asset.*`、`receipt.*`、`inventory.*`、`quality.inspect` 动作 |
| 快照 | `meta/schemas/generated_schema.sql` | `sync_schema --generate` 重生成 |
| 种子 | `meta/migrations/v357__asset_p0_parameters_seed.py` | 11 个参数 + `EQUIPMENT_NO` 序列 + `ISSUE_TO_ASSET` 库存事务类型 + 阈值覆盖模板（已完成，2026-11-23） |
| 服务 | `meta/services/asset_lifecycle_service.py`（新） | 建卡/投运/资本化/退货门禁/退役同步 |
| 接线 | `meta/services/receipt_service.py` | 过账事务内 enqueue 收货事件，不直接建卡 |
| 接线 | `meta/services/quality_inspection_service.py` | 放行时 enqueue 验收事件 |
| 接线 | 采购退货动作 | RTV 前调用 `guard_vendor_return()` |
| 权限 | `resource_types` / 权限种子 | `asset.capitalization.review`、`equipment.capitalize`、`equipment.retire_sync` |
| 测试 | `meta/tests/test_asset_lifecycle_service.py` | 单测 + 集成（§9 用例） |

> 版本号在开工前重新确认（当前最高 v355；v355 已补偿 RTV 类型/序列种子，P0-8 只加门禁，不重复种子）。

### 13.2 P0-8a/b 任务序列

| # | 任务 | 依赖 | 验证 |
|---|---|---|---|
| T0 | 确认“物料组映射资产类别”方案（无平台表变更）；items/item_group 字段可解析 | Q1 决议 | yaml_loader + resolver 单测（`item_group_id` 维度） |
| T1 | 声明层字段 + UI 配置 + 索引 | T0 | `audit_declaration` 无新增告警 |
| T2 | `sync_schema --generate` → 快照 | T1 | diff 仅含预期字段/索引 |
| T3 | DB rollout：备份 → `--check --against db` → `--apply` | T2 | 列/索引存在性查询 |
| T4 | v356 种子（参数/序列） | T3 | migrate → verify → 幂等复跑 |
| T5 | `asset_lifecycle_service` 核心方法 + 单测 | T4 | 幂等、门禁、阈值分支 |
| T6 | 收货/IQC 事件接线（outbox） | T5 | 过账不建卡；消费后建卡 |
| T7 | RTV/退役门禁接线 | T6 | §9 用例 7/8 |
| T8 | 权限/菜单/动作声明 | T5 | 无权限调用失败 |
| T9 | 契约测试：spec 字段清单 ↔ YAML | T1 | 字段集合断言通过 |
| T10 | 全量验证 | T1–T9 | `test.py --file ...`；audit；回滚演练 |
| T11 | 库存转资产：`ISSUE_TO_ASSET` 类型种子 + 出库/扣减/序列/建卡同事务 + 门禁 | T5 | 序列二次转资产被拒；库存与台账对账一致 |

### 13.3 契约便签（编码前锁定）

```text
# 参数解析（复用现有解析器，不新建查询）
get_control_parameter_resolver().resolve_many(
    ['asset.capitalization.threshold', 'asset.low_value.threshold',
     'asset.ledger.creation_timing', 'asset.capitalization.date_basis',
     'asset.cost.tolerance_pct'],
    {'org_id': org_id, 'item_group_id': item_group_id})

# 服务方法（返回受影响 id，重复调用幂等）
create_equipment_from_receipt(receipt_line_id: int) -> list[int]
create_equipment_direct(receipt_line_id: int) -> list[int]   # ASSET_DIRECT，不写库存
transfer_inventory_to_asset(inventory_balance_id: int, qty, payload: dict) -> list[int]
commission_installation(installation_id: int, payload: dict) -> None
capitalize_equipment(equipment_id: int) -> None
guard_vendor_return(receipt_id: int) -> None          # 不通过抛 GuardError
sync_retirement(equipment_id: int, retirement_ref: str, retired_at: str) -> None

# 事件（复用 meta/core/event_outbox.py）
# 前置：先在 app registry 注册 asset.* 发布/订阅契约（PublisherContract）
enqueue_event(ds, contract, entity_id, payload,
              transaction_id=tx_id,
              dedupe_key=f'receipt_line:{id}:equipment')
# 建议事件名：asset.equipment_created / asset.equipment_commissioned /
#             asset.capitalization_completed
```

### 13.4 接线点

1. **收货过账**：库存/序列/IQC 建单保持现状；事务内只 enqueue `receipt posted`，**不建卡**，避免长事务。
2. **IQC 放行**：`accept/use_as_is` 放行时 enqueue `inspection released`；免检行由收货事件直接触发。
3. **建卡消费者**：按 `(source_receipt_line_id, serial_number_id/card_seq)` 唯一键先查后插；回写 `asset_card_status`（仅水位）。
4. **投运**：安装记录写 `commissioned_at/result`，同事务更新 equipment 状态与 `commission_date`。
5. **资本化**：独立动作/服务，校验验收 PASS/CONDITIONAL、成本阈值、投运；写 `capitalization_*`，可选创建 `asset_financial_link`（外部 FA 映射）。
6. **RTV**：现有 RTV 动作入口前置 `guard_vendor_return()`；已资本化直接拒绝。
7. **退役同步**：外部 FA 回调或手工登记 → `capitalization_status=REVERSED` + `retirement_ref/retired_at`。

### 13.5 验证与回滚

- 单测：阈值优先级、幂等键、RTV 门禁、低值分支、迟到标记。
- 集成：收货 post → IQC pass → 建卡 → 安装 → 投运 → 资本化（一条链）。
- 命令：`python d:\filework\test.py --file meta/tests/test_asset_lifecycle_service.py`；回归 `test_receipt_*`、`test_inspection_*`。
- 回滚：v356 `--rollback` 删参数/序列种子；DB 列回滚按 sync_schema 反向脚本（不手写 DROP，先备份）。

### 13.6 风险

| 风险 | 缓解 |
|---|---|
| 物料组映射与资产类别不一致 | T0 校验 item→item_group→category 唯一映射；保存/种子时拒绝冲突 |
| 收货事件重复/丢失 | outbox 重试 + 唯一键幂等；`asset_card_status` 仅水位 |
| 阈值在 PR 与资本化时不一致 | 两次解析同一参数；差异超容差转 `PENDING_REVIEW` |
| 外部 FA 退役不同步 | 门禁默认拒绝；手工凭证登记为逃生口 |
| 非序列拆卡爆炸 | 默认一行一卡；逐件模式上限 50 + 审批 |

### 13.7 P0-8c：交付 / 作业 / 库存链路实现

范围：`work_order_delivery_links` + 复用 serial/HU link + 入站履约编排。**不含** P1 的身份交接链与返工回流。

#### 13.7.1 文件清单

| 层 | 文件 | 变更 |
|---|---|---|
| 声明 | `meta/schemas/work_order_delivery_link.yaml`（新） | 见 13.7.2 字段与约束 |
| 声明 | `meta/schemas/fulfillment_routing_rule.yaml` | `direction`、`document_type_id`、`charge_basis` |
| 服务 | `meta/services/work_order_goods_allocation_service.py`（新） | 分配/释放/消耗/退回、可用量、门禁 |
| 服务 | `meta/services/fulfillment_inbound_service.py`（新） | 事件→路由→`start_run`；dry-run；幂等键 |
| 服务 | `meta/services/fulfillment_action_handlers_inbound.py`（新） | `asset.*/receipt.*/inventory.*/quality.inspect` 薄封装 |
| 配置 | `meta/services/fulfillment_templates.py` | `wf-inbound-asset`、`wf-inbound-value-add`（升 version） |
| 配置 | `meta/services/fulfillment_action_registrations.py` | 注册上述动作 |
| 种子 | `meta/migrations/v357__asset_p0_8c_inbound_routing.py` | 按方向种默认路由 + 权限码；不种模板 |
| 接线 | `meta/services/receipt_service.py` | 过账/到货事务内仅 enqueue 入站事件 |
| 接线 | `meta/services/fulfillment_routing_service.py` | 匹配键支持入站；保持“无命中 fail-closed” |
| 测试 | `meta/tests/test_work_order_goods_allocation_service.py`（新） | 可用量、状态机、并发、幂等 |
| 测试 | `meta/tests/test_fulfillment_inbound.py`（新） | 路由隔离、模板动作、run 幂等、dry-run |

#### 13.7.2 link 字段与状态机

```text
work_order_delivery_links
  work_order_id, delivery_line_id, role(INPUT/SUBJECT/OUTPUT),
  qty(18,4), uom, allocation_mode(SHARED/EXCLUSIVE),
  status(PLANNED/RESERVED/IN_PROGRESS/CONSUMED/RETURNED/CLOSED/CANCELLED),
  qty_consumed(18,4)=0, qty_returned(18,4)=0,
  parent_link_id, idempotency_key, note, created/updated audit
  UNIQUE (work_order_id, delivery_line_id, role)
  INDEX (delivery_line_id, status), (work_order_id, role)
  CHECK qty > 0, qty_consumed <= qty, qty_returned <= qty_consumed
```

- 状态：`PLANNED→RESERVED→IN_PROGRESS→CONSUMED→CLOSED`；`CONSUMED→RETURNED→(重新分配)`；任一未消耗态可 `CANCELLED`。
- 分配合法性：`qty ≤ arrived − posted − rejected − 已链接未关闭`；库内场景改用余额 `on_hand − reserved`。
- 序列件：link 之外必须有 `document_serial_link(doc_type='work_order', direction='INPUT')`；HU 同理。
- 行级 qty 只做总量控制，**不作为资产追溯依据**。

#### 13.7.3 任务序列

| # | 任务 | 依赖 | 验证 |
|---|---|---|---|
| T12 | 声明 link + routing 新列；UI/索引 | T11 | `audit_declaration` 无新增告警 |
| T13 | 重生成快照 + DB rollout | T12 | 列/索引存在；diff 仅预期 |
| T14 | v357 种子（路由默认/权限码） | T13 | migrate → verify → 幂等复跑 |
| T15 | 分配服务：可用量、allocate/release/consume/return | T14 | 超量/重复/并发全部被拒 |
| T16 | 入站模板 + 动作注册 | T15 | 模板完整性校验；未知 action 启动失败 |
| T17 | 编排服务：事件→路由→run；dry-run | T16 | 同一幂等键只建一个 run |
| T18 | 收货接线：事务内 enqueue，不建卡 | T17 | 过账不建卡；消费后建卡 |
| T19 | 动作实现：asset/receipt/inventory/quality | T18 | 动作失败可重试且不产生半成品 |
| T20 | 契约测试 + 全量回归 | T12–T19 | spec↔YAML 字段一致；链路用例 19–24 |

#### 13.7.4 契约便签

```text
# 分配服务（全部使用 BEGIN IMMEDIATE）
allocate_delivery_line(work_order_id, delivery_line_id, qty, role,
                       allocation_mode='SHARED', idempotency_key) -> int
reserve_link(link_id) -> None
consume_link(link_id, qty, transaction_id: int | None = None) -> int
return_link(link_id, qty) -> None
release_link(link_id) -> None                      # 仅未消耗量
available_delivery_qty(delivery_line_id) -> Decimal

# 编排
start_inbound_fulfillment(delivery_id, line_ids, trigger='posted') -> list[run_id]
resolve_inbound_workflow(delivery_id, line_id) -> dict   # dry-run，不落库

# 幂等键
run:     inbound:{delivery_id}:{line_id}:{workflow_key}
link:    wo:{wo_id}:dl:{line_id}:{role}
asset:   receipt_line:{line_id}:equipment:{card_seq}
txn:     wo:{wo_id}:link:{link_id}:{action}:{seq}
```

#### 13.7.5 接线点

1. **到货/过账**：`receipt_service` 仅在事务内 enqueue 入站事件，携带 `charge_basis/asset_category_code` 快照；不直接建 WO/卡。
2. **路由**：`fulfillment_inbound_service` 读取快照字段匹配；无命中 fail-closed，不落默认兜底到出站规则。
3. **节点动作**：只调用已注册 `action_id`；动作内部调用 BO 服务，禁止节点直写表。
4. **序列/HU**：动作完成时写 `document_serial_link`/`document_hu_link`，与 link 状态同事务。
5. **失败**：动作异常 → run 暂停 + 异常节点 + 死信；不得静默关闭或重复建单。
6. **投影**：`delivery_line.status` 只由物流动作更新；流程节点不得双写。

#### 13.7.6 验证与回滚

- 单测：可用量公式、超分配、状态机、幂等键、序列唯一链接、路由方向隔离。
- 集成：`delivery_line → link → WO(增值) → 收货过账 → 上架 → 建卡`；再跑一条 `ASSET_DIRECT` 不生成余额。
- 命令：
  - `python d:\filework\test.py --file meta/tests/test_work_order_goods_allocation_service.py`
  - `python d:\filework\test.py --file meta/tests/test_fulfillment_inbound.py`
- 回滚：v357 删除路由/权限种子；被引用的路由改为 `enabled=0`，不删除；模板用新版本覆盖，旧 run 保留。

#### 13.7.7 风险

| 风险 | 缓解 |
|---|---|
| 并发分配超量 | `BEGIN IMMEDIATE` + 条件更新；唯一键只防重复行 |
| link 与过账双计 | 建链校验可用量；关链与过账同事务；状态机禁止回退 |
| 路由误命中出站规则 | `direction/document_type_id` 必填；无命中 fail-closed |
| 动作绕过服务直写表 | 注册表白名单 + 代码评审；未知 action 启动失败 |
| 模板/路由版本漂移 | 模板升 version；run 固定版本 + 输入快照 |

### 13.8 执行进度

| 任务 | 状态 | 结果 |
|---|---|---|
| T0 物料组映射阈值 | 完成 | 不改平台表；`item_group` 增加默认费用性质/资产类别 |
| T1 P0-8a 声明 | 完成 | items/item_group/requisition_line/delivery_line/equipment/equipment_installation/asset_financial_link 已落字段 |
| 快照 | 完成 | `generated_schema.sql` 重生成；display 视图 `receipt_lines` 已补 4 列 |
| 校验 | 完成 | `test_yaml_loader.py` 53 passed；`audit_declaration` parse_errors 为空 |
| T2 DB rollout | 待执行 | 需在主库补列/重建视图；未执行 |
| T3 v356 种子 | 待执行 | 11 参数 + 序列 + 事务类型 |

实施注意（已核实）：
- `receipt_line` 是 `delivery_lines` 的只读视图，字段必须加在 `delivery_line.yaml` 并同步 `view_definition`，否则只改视图对象不生效。
- `charge_basis` 统一为 `INVENTORY/ASSET/EXPENSE`，与 `demand_allocations.charge_basis` 口径对齐，避免同名字段两套枚举。

---

## 14. 单一事实 / 元数据模型驱动规范审视

### 14.1 已符合项

- 复用既有对象（equipment / asset_financial_link / PO 行 / receipt_line），未新建重复资产表。
- 阈值、建卡时点、日期基准全部走 `control_parameter_defs/values`，不在服务写死。
- 新字段走 YAML → `generated_schema.sql` 快照 → DB rollout，声明层是期望状态真源。
- 索引命名沿用 `uk_` / `ix_`；金额/数量沿用 `decimal(18,4)` 口径。
- 设备台账（维护）与财务资产（FA 映射）分表，符合“一概念一真源”。

### 14.2 发现的问题与修正

| # | 级别 | 问题 | 修正 |
|---|---|---|---|
| S1 | 高 | `equipment.in_service_date` 与 `commission_date` 双真源；`acceptance_result/date` 与安装记录重复 | 已删除 equipment 侧三字段，投运取 `commission_date`，验收取安装记录 |
| S2 | 高 | 现有 `control_parameter_values` 无资产类别维度，Q1 建议无法表达 | 新增 `asset_category_code` 列（§6.6 / T0），空值通配 |
| S3 | 高 | 阈值默认值同时出现在 spec、服务常量、种子 | 唯一真源=种子；代码不写默认，缺失 fail-closed |
| S4 | 中 | `receipt_lines.asset_card_status` 是派生状态，易被当业务真源 | 明确为“集成水位”，仅用于幂等/重试；资产是否存在只查 equipment |
| S5 | 中 | `ACCEPTANCE_RESULT` 跨 equipment/installation 可能重复声明 | 只保留 installation 一处；未来第二处使用时提升为 `enum_types` |
| S6 | 中 | `acquisition_cost / quantity / unit_cost / capitalized_cost` 口径可能互相矛盾 | 服务计算：`acquisition_cost = quantity × unit_cost`，附加成本只进 `capitalized_cost` |
| S7 | 中 | 收货行与 PO 行都可能被当资产字段真源 | 收货行只存**快照**，建卡只读快照，禁止回读 PO 现值 |
| S8 | 中 | 新动作缺少权限/菜单声明会导致“接口可用、页面不可见” | T8 必须同时声明 resource_types + 权限 + menu + ui_view_config |
| S9 | 低 | spec 字段清单与 YAML 可能漂移 | T9 增加字段集合契约测试（YAML 加载结果 vs 清单） |
| S10 | 低 | 可空唯一索引是否可用 partial index | 项目声明层不支持 `where`；利用 SQLite NULL 不冲突特性，普通复合唯一即可 |
| S11 | 中 | `asset_financial_link` 只有 `legal_entity_org_id`，无 `org_scope`，数据权限可能越界 | P0-8 前补 `org_id` + `org_scope` aspect（或明确按 equipment 权限派生） |
| S12 | 低 | 新增状态字段未纳入 audit/UI 守恒 | 统一加 `audit_aspect`（equipment 已有）并在 `ui_view_config` 显式列出 |
| S13 | 中 | 库存无估价层（items 仅有 `valuation_relevant`，无标准成本/移动平均），若从库存余额取成本会取到空值 | 明确成本只取 D7 三来源；单测覆盖“库存转资产成本来源”，禁止读余额 |
| S14 | 高 | `equipment_installations.equipment_id` 必填：若台账卡晚于安装，安装/验收无载体；“不建卡”表述有歧义 | 已拆成两个轴（D3）；台账卡必须先于安装；不资本化≠不建台账 |
| S15 | 中 | 用库存/序列状态表达安装验收会污染库存语义（序列 `usage_status` 全物料共用） | D14 四轴分离；过程落工序；R18/R19 守卫 |
| S16 | 中 | `delivery_line.status` 无 `enum_values`（自由字符串），若当 step 使用会漂移；header `status` 语义是“最远里程碑” | 启用为 step 前声明枚举（planned/shipped/arrived/posted）+ 服务端只允许前向迁移；全链 step 仅只读派生 |
| S17 | 中 | 若同时保留 installation.stage 与工序状态，会出现双真源 | 已取消新增 stage（D16）；展示需要时只派生，不落库 |
| S18 | 高 | 在 WO 上新增 `delivery_line_id/serial_id/batch_id/hu_id` 多个可空 FK 会导致部分关联与双真源 | 统一用 `document_serial_link`/`document_hu_link` + `work_order_delivery_links`；WO 主表不加身份 FK |
| S19 | 高 | 路由规则只有出站匹配键，入站配置只能改代码或 ad-hoc SQL | 按声明层加 `direction/document_type_id/charge_basis`；默认规则按方向隔离 |
| S20 | 中 | 编排动作缺失时，容易在节点里直写业务表，绕过服务与审计 | 先注册 BO Action；节点只允许 `action_id`；新增动作纳入权限码 |

### 14.3 开工前检查清单

- [ ] T0 “物料组映射资产类别”已确认，无平台表变更；resolver 测试全绿
- [ ] spec §6 字段清单与 YAML 一一对应（T9 契约测试）
- [ ] 所有枚举只在一处声明；跨对象枚举已提升或收敛
- [ ] 所有阈值/时点/容差只存在于种子，无代码常量
- [ ] 新动作权限、菜单、UI 三件套齐全
- [ ] 收货/IQC/RTV 接线不新增长事务，事件走 outbox 幂等
- [ ] 入站路由 `direction/document_type_id/charge_basis` 已声明，且每方向有默认规则（T12–T14）
- [ ] 入站动作全部注册，模板无未知 `action_id`（T16）
- [ ] 分配/编排/建卡三处幂等键已固定并有唯一约束（T15/T17/T5）
- [ ] 链路集成用例 19–24 可重复执行且不产生重复 WO/资产（T20）
