# CPQ 参考规范（Oracle Fusion CPQ · Salesforce CPQ / Revenue Cloud Advanced · SAP CPQ）

> **状态**: DRAFT-参考规范（研究对象，非我方实施方案）
> **日期**: 2026-12-01
> **范围**: 仅描述 CPQ 自身的对象、关系、规则、流程、业务逻辑、上下游与商务口径；覆盖 Oracle Fusion CPQ、Salesforce CPQ / Revenue Cloud Advanced、SAP CPQ（CallidusCloud）三条产品线，另含其他头部产品补充（§16）。
> **明确不涉及**: 我方元模型对象（product / version / domain / sub_domain / service_module / business_object / relationship）——这 7 个对象是**禁区**，本文不做任何映射、设计、改造或任务建议。涉及我方的部分一律只落商品域（`item` / `item_structure(_line)` / `configuration*` / `config_rule*` / `rate_*` / `sales_quotation(_line)` / `sales_order(_line)` / `fulfillment_order` / `equipment`），实施任务见 §17。
> **时效**: 价格、销售状态、迁移周期为 2025–2026 调研口径，采购前须以厂商当期报价与合同为准。

---

## 实现契约摘要

1. CPQ 的能力内核只有三件事：**可配置**（Configure）、**可定价**（Price）、**可报价**（Quote）——三者以「配置驱动定价、定价驱动报价」单向串联。
2. 对象模型分六层：产品层级 → 价格对象 → 配置对象 → 报价对象 → 订单对象 → 资产/订阅对象，最后接计费。
3. 关系分三种：**结构归属**（1:N，级联）、**带属性关系**（Price Book Entry = 产品 × 价目表 × 价格 × 生效期）、**事务 lineage**（Quote → Order → Asset → Invoice）。
4. 规则演化主线：**硬编码脚本 → 规则表 → 约束式声明 + 可解释**。RCA 已完成最后一步，CPQ 停在这一步之前。
5. 履约的关键原语是「**Pending Fulfillment + 订单分解 + 分步资产化**」，而不是「订单直接生成资产」。
6. 订阅收入的关键原语是「**服务期（Service Period）**」——暂停/恢复/续约/终止都只是服务期的切分动作。
7. 商务侧：Oracle 按命名用户月费计价、有最低席位数；Salesforce 已停止 CPQ 新售，迁移到 RCA 属于**重实施**而非升级。
8. **命名冲突警示**：CPQ 的 Product / Bundle 对应我方 `item` / `item_structure(_line)`；我方 `product`（产品线）/ `version` 属于元模型建模层，与 CPQ 商品层级**同名不同物**，不可互相映射。
9. **SAP CPQ 定位**：SAP CPQ（CallidusCloud，2018 年被 SAP 收购）是**销售侧报价层**，制造配置真相在 SAP Variant Configuration and Pricing（AVC）；其「Custom Table 一等数据表 + Quote 1.0/2.0 双报价引擎」是区别于 Oracle / Salesforce 的两处特有形制（详见 §15）。
10. **市场分层**：头部产品分五层（企业 QTC 套件 / 制造配置器 / AI 定价 / 平台原生 / 订阅计费）；配置引擎有三种形态——规则式、约束式、**工程 / BOM 驱动**（详见 §16）。

---

## 1. 目的与范围

### 1.1 目的

把 Oracle Fusion CPQ、Salesforce（CPQ → Revenue Cloud Advanced）、SAP CPQ（CallidusCloud）三条产品线拆成一套可对照的规范：对象是什么、关系怎么连、规则怎么挂、流程怎么走、业务逻辑的边界在哪。用于内部方案评审与选型，不用于直接实施。

### 1.2 范围

| 纳入 | 不纳入 |
|---|---|
| 产品目录、配置、定价、报价、订单、资产、订阅、计费的对象与关系 | 具体字段长度、UI 布局、报表设计 |
| 规则分类、规则元数据要素、规则演进路径 | 具体 BML/BMQL 脚本语法 |
| Quote-to-Cash 主链、履约编排、ABO 生命周期、审批 | 我方元模型 7 对象（product / version / domain / sub_domain / service_module / business_object / relationship） |
| 集成形态与商务口径 | 我方平台实现方案 |
| **SAP CPQ（CallidusCloud）：沿革、对象、规则、定价、集成（§15）** | SAP 租户内部配置与实现细节 |
| **其他头部产品：Conga / PROS / Tacton / Epicor / ServiceNow / Zuora / D365 等（§16）** | 各产品私有实现与定价黑箱细节 |
| **与我方商品域（item / BOM）的对象对应（§4.7）** | 我方非商品域对象的改造建议 |

### 1.3 术语基线

| 缩写 | 全称 | 说明 |
|---|---|---|
| CPQ | Configure, Price, Quote | 配置-定价-报价 |
| ABO | Asset-Based Ordering | 资产式订单：基于已有资产做变更 |
| RCA | Revenue Cloud Advanced | Salesforce 继任产品，原生平台、API-first |
| DRO | Dynamic Revenue Orchestrator | 订单分解与分步资产化编排器 |
| CML | Constraint Modeling Language | RCA 的约束建模语言 |
| BML / BMQL | BigMachines Modeling / Query Language | Oracle CPQ 的脚本与查询语言 |
| AVC | Advanced Variant Configuration | SAP S/4HANA 先进变式配置；SAP CPQ 的上游配置真相 |
| CPI | SAP Cloud Integration | SAP 集成中间件（旧称 HCI / CPI），承载 iFlow |

### 1.4 事实唯一真源（SSOT）索引

> 本节是全文的**单一口径约束**：同一事实只允许有一个「真源章节」，其它章节只能引用（写 `见 §x`），不得改写数字、结论或命名。

| 事实类别 | 唯一真源 | 其它章节的写法 |
|---|---|---|
| 能力内核、对象六层、能力域 | §3 / §4 | 只引用，不重复定义 |
| 关系三型与关系四要素 | §5 | 只引用 |
| 规则三分、演进路径、元数据六要素 | §6 | §13 / §16 只引用 |
| Quote-to-Cash 主链、履约、ABO、审批 | §7 | §15.5 只写 SAP 差异 |
| 功能逻辑 10 条 | §8 | — |
| 集成形态（通用） | §9 | §15.6 只写 SAP 差异 |
| 商务与实施口径（通用） | §10 | §15.7 / §16.2 补产品级数字 |
| 四个产品线对比 | §11 | §15.9 只列 SAP 独有维度 |
| 我方 item / BOM 对应 | §4.7 | §15.8 只列 SAP 增量行 |
| 命名冲突（product / version / relationship） | §4.7 | 其它章节只引用 |
| 产品生命周期 / 停售 | §2（Oracle / SF）、§15.1（SAP） | §11 / §16.4 只引用结论 |
| 我方商品域实施任务与缺口判定 | §17 | 其它章节不写实施任务；元模型 7 对象不参与 |

---

## 2. 两代产品（Oracle / Salesforce）的时点与定位

| 维度 | Oracle Fusion CPQ | Salesforce CPQ | Salesforce RCA |
|---|---|---|---|
| 形态 | 独立 SaaS，与 Fusion ERP/CRM 集成 | `SBQQ__` 托管包，装在 Sales Cloud 上 | 原生平台对象，API-first / composable |
| 当前状态 | 在售 | **2025 年停止新售（End of Sale），存量继续服务** | 继任产品，主力销售 |
| 配置能力 | 属性 + 规则 + BML 脚本 | Product Rules（校验/选择/提示/过滤） | 属性驱动目录 + CML 约束 |
| 定价能力 | Price Model / Pricing Matrix / Charge / Rate Plan | Price Rule / Discount Schedule / Price Book | 声明式 Pricing Procedure + 决策表 |
| 扩展方式 | 脚本 + REST v19 | 托管包内 Apex / 自定义 | 平台原生对象 + Flow + API |
| 迁移成本 | — | — | CPQ → RCA 属**重实施**，周期 12–18 个月量级 |

**判断**：CPQ 的历史价值在于把「配置」和「定价」从代码里抽出来变成声明；RCA 的价值在于把「声明」变成**可解释、可编排、可 API 组合**。

---

## 3. 能力域全景

```
① 产品目录  → ② 配置  → ③ 定价  → ④ 报价  → ⑤ 订单  → ⑥ 履约/资产  → ⑦ 计费  → ⑧ 收入
     ↑______________________________________________|
                    （变更/续约回流）
```

| 域 | 回答的问题 | 关键对象 |
|---|---|---|
| ① 产品目录 | 卖什么、怎么分组、哪些可组合 | Product Family / Product Line / Model / Bundle / Option Class / Feature |
| ② 配置 | 客户选了什么、哪些组合合法 | Configuration / Component / Attribute / Constraint |
| ③ 定价 | 这个组合卖多少钱 | Price Book / Price Model / Pricing Matrix / Charge / Rate Plan / Rate Card |
| ④ 报价 | 客户看到的价格与条款 | Quote / Quote Line / Quote Line Group / Discount |
| ⑤ 订单 | 承诺了什么 | Order / Order Line / Contract |
| ⑥ 履约/资产 | 交付了什么、客户持有什么 | Fulfillment Order / Asset / Subscription / Service Period |
| ⑦ 计费 | 什么时候收多少钱 | Billing Schedule / Invoice / Usage |
| ⑧ 收入 | 何时确认多少收入 | Revenue Category / Revenue Arrangement |

---

## 4. 对象模型

### 4.1 产品与目录（六层对象的第一层）

| 对象 | 职责 | 关键属性 | 备注 |
|---|---|---|---|
| All Product Families | 目录根 | — | 单一根，通常不可见 |
| Product Family | 一级分类 | 名称、可见性 | 对应「产品线」概念 |
| Product Line | 二级分类 | 名称、排序 | 可多层 |
| Model / Product | 可售单元（四级） | 编码、名称、类型（简单/可配置）、状态 | CPQ 的「叶子」 |
| Bundle | 可组合的 Model | 子件、可选/必选、默认数量 | 对应 BOM 概念 |
| Option Class | Bundle 内的分组容器 | 分组、最小/最大选择数 | 让配置界面有结构 |
| Feature | 可配置特征 | 类型（单选/多选/数值/文本） | 配置问题的载体 |
| Attribute | Feature 的取值 | 编码、单位、影响规则 | 驱动约束与定价 |

**层级规则**：四层分类（All → Family → Line → Model）是**结构归属**，删除父级需先处理子级；Model 之下不再分层，组合关系由 Bundle / Option Class 表达。

### 4.2 价格对象

| 对象 | 职责 | 关键属性 | 设计要点 |
|---|---|---|---|
| Price Book | 价目表容器 | 名称、币种、生效期、状态、是否标准 | **同一产品可进多张价目表** |
| Price Book Entry | 产品在某价目表下的价格 | 产品、价目表、单价、生效期、是否可覆盖 | **带属性关系的典型** |
| Price Model | 定价模型 | 匹配条件、计算方式 | Oracle 侧的核心 |
| Pricing Matrix | 多维价格矩阵 | 维度（数量/地区/客户等级）、单元格价格 | 批量定价 |
| Charge | 收费项 | 类型（一次性/周期/用量）、计费方式 | 决定后续计费行为 |
| Rate Plan / Rate Card | 费率计划 / 费率卡 | 阶梯、单位、区间 | 用量与订阅计费的基础 |
| Price Agreement | 客户级价格协议 | 客户、有效期、覆盖范围 | 与标准价目表并存 |
| Discount Schedule | 折扣表 | 阶梯、适用产品、优先级 | 折扣叠加顺序是定价难点 |

### 4.3 配置对象

| 对象 | 职责 | 关键属性 |
|---|---|---|
| Configuration | 一次配置实例 | 所属报价行、产品、状态 |
| Configuration Component | 配置中的组件 | 组件产品、数量、父组件 |
| Configuration Value | 属性取值 | 属性、值、来源（用户/默认/规则推导） |
| Constraint（RCA）/ Product Rule（CPQ） | 合法性约束 | 类型、条件、动作、严重级别 |

### 4.4 交易对象

| 对象 | 职责 | 关键属性 | 备注 |
|---|---|---|---|
| Quote | 报价单 | 客户、币种、有效期、状态、价目表 | 必须绑定价目表版本 |
| Quote Line | 报价行 | 产品、数量、单价、折扣、净价 | **必须快照价格与配置** |
| Quote Line Group | 报价行分组 | 分组名、汇总 | 便于按方案/阶段分组 |
| Order | 订单 | 来源报价、状态、履约状态 | 由 Quote 转换 |
| Order Line | 订单行 | 产品、数量、价格快照、履约状态 | 与 Quote Line 一一对应 |
| Contract | 合同 | 期限、计费计划、续约条款 | 订阅场景必备 |

### 4.5 资产与订阅

| 对象 | 职责 | 关键属性 |
|---|---|---|
| Asset | 客户持有的已交付物 | 产品、数量、状态、服务起止、来源订单行 |
| Subscription | 订阅 | 服务期、计费周期、数量、状态 |
| Service Period | 服务期 | 起止、已计费区间、暂停区间 |

### 4.6 计费与收入

| 对象 | 职责 | 关键属性 |
|---|---|---|
| Billing Schedule | 计费计划 | 周期、金额、起止、状态 |
| Invoice | 发票 | 客户、金额、税、状态 |
| Usage Record | 用量记录 | 计量维度、数量、时间窗 |
| Revenue Category / Arrangement | 收入分类与安排 | 履约义务、确认方式 |

### 4.7 与我方商品域对象的对应（item / BOM）

> 本节只做**概念位对应**，不是改造建议；我方元模型 7 对象不在对照范围内。

| CPQ 概念 | 我方对象 | 对齐机制（可核对证据） | 对齐度 |
|---|---|---|---|
| Product Family / Product Line | `item_group`（`items.item_group_id`） | 单层分组 | **部分**：CPQ 四级、我方单层 |
| Product / Model（可售单元） | `item`（表 `items`） | `code` 唯一、`item_type`（goods/service）、`status`、`org_scope: global` | 对齐 |
| Product Version / Model Revision | `item_structure.revision` + `valid_from` / `valid_to` | 结构头设计口径①「revision 就是模型版本，不另建模型对象」、⑤「发布日期区间用 valid_from/valid_to」 | 对齐（位置不同，见下方差异） |
| Bundle | `item_structure`（一头多行） | 业务键 `(item_id, usage, alternative_no, revision)` | 对齐 |
| Option Class | `item_structure_line.structure_role = option_class` + `min_select` / `max_select` | 口径④「min_select / max_select 只对 option_class 有效」 | 对齐 |
| Bundle Component | `item_structure_line` | `qty_per` / `fixed_qty` 互斥、`optional_flag`、`default_qty`、`substitute_group_code`、行级不变量 R1–R16 | **对齐且更细** |
| Feature / Attribute | `attribute_definition` + `attribute_scope` + `item_attribute_values` | 分层值表 | 对齐 |
| Configuration | `configuration` / `configuration_component` / `configuration_value` | 三表同构 | 对齐 |
| Constraint / Product Rule | `config_rule` / `config_rule_term` | 六类关系 + `severity` + `priority` + `status` | 对齐（约束式，同 RCA 方向） |
| Price Book / Price Book Entry | `rate_table`（表头）/ `rate_record`（条目）/ `rate_type` + `lookup_sequence` | 条目带 `valid_from` / `valid_to` / `priority` / `hit_policy`；查找顺序由 `rate_type.lookup_sequence_id → lookup_sequence.steps` 承载 | **部分**：条目级生效期与命中顺序齐备；表头 `rate_table` 无生效期、币种在条目级（`rate_record.currency`） |
| Quote / Quote Line | `sales_quotation` / `sales_quotation_line`（+ `sales_quotation_conversion`） | 转换对象独立 | 对齐 |
| Order / Order Line | `sales_order` / `sales_order_line` | 头行 + 多状态（pricing / fulfillment / billing） | 对齐 |
| Asset / Subscription | `equipment` / `serial_number` | 资产与序列号 | **部分**：缺服务期（Service Period）原语 |
| Invoice / Billing | `customer_invoice` / `customer_invoice_line` | 头行结构 | 对齐 |

**两处结构性差异（不是缺陷，是取舍）**：

1. **模型版本的位置**：CPQ 把「Product Version」建成独立对象；我方把 `revision` 放在 `item_structure` 头上，并明确「不另建模型对象」。好处是少一层对象；代价是「同一物料的多套并行结构」只能靠 `alternative_no`（试产 / 量产）表达，不能像 CPQ 那样并行多版本各自独立生效。
2. **可售物与元模型分离**：CPQ 没有元模型层；我方 `item`（可售物）与 `business_object`（业务实体定义）是两条正交的线——前者进报价，后者进系统建模。二者不可混用。

**同名不同物警示**：

| 名称 | CPQ 含义 | 我方含义 | 结论 |
|---|---|---|---|
| `product` | 可售 Product / Model | 产品线（元模型顶层分类） | **不同物** |
| `version` | Product Version / 价目版本 | 产品线的软件版本（元模型域） | **不同物** |
| `configuration` | 一次配置实例 | 同名 | 同物 |
| `relationship` | 商品间兼容/关联关系 | 业务对象间有向边（元模型） | **不同物** |

**结论**：讨论 CPQ 时，凡涉及「产品 / BOM / 配置 / 定价」一律落到 `item` / `item_structure` / `item_structure_line` / `configuration*` / `config_rule*` / `rate_*`；元模型 7 对象不参与 CPQ 对照。

### 4.7.1 属性与规则的字段级对照

对象位对应之外的逐字段口径，取证自 `meta/schemas/attribute_definition.yaml`、`attribute_scope.yaml`、`config_rule.yaml`、`config_rule_term.yaml`。

**（1）`attribute_definition` ← CPQ Feature / Attribute**

| CPQ 概念 | 我方字段 | 我方语义与约束 |
|---|---|---|
| Attribute Code | `code` | 最长 60，`^[a-z][a-z0-9_]*$`，不可变；与 `tenant_id` 组成业务键（0 = 平台层，>0 = 租户私有） |
| Attribute Type | `data_type` | string / number / integer / boolean / date / datetime 六种，**一经写入不可变更**（改类型视为新属性，须换 code 重开） |
| Display Name | `name` | 最长 100 |
| Picklist / Value Set | `value_domain_type` + `value_domain_ref` | none / list（枚举码）/ table（目标对象编码）/ range（区间表达式，如 `[0, 99999]`） |
| Multi-select | `multi_value_flag` | 多值由值表 `seq` 区分 |
| Unit of Measure | `uom_code` | 仅 `data_type ∈ number/integer` 时有意义 |
| **Feature（可配特征）** | `is_configurable` | 为真时必须覆盖物料对象，且 `data_type` 禁日期类型 |
| Attribute Category | `usage_class` | descriptive / analytic / indexed / computed / referential / stateful / secured；**只有前两档允许 active**，后五档必须走 `attribute_promotion` 提为物理字段 |
| Active / Inactive | `status` | active / inactive（等同删除）/ deprecated（可读历史值、禁新增写入） |
| 建模版本 | `revision` | 属性字典自身的版本号 |

**差距**：CPQ 的 Feature 与 Attribute 是两层（Feature 承载约束与显示，Attribute 挂在 Feature 下）；我方只有一层属性，用 `is_configurable` 做标记，Feature 的层级结构靠 `item_structure` 的 `option_class` 结构行表达。`usage_class` 七档护栏是我方独有，CPQ 无对应物。

**（2）`attribute_scope` ← CPQ 特征适用范围**

| CPQ 概念 | 我方字段 | 我方语义与约束 |
|---|---|---|
| 属性 | `attribute_id` | 引用 `attribute_definition` |
| 作用对象 | `scope_type` + `scope_ref` | object（填对象编码，如 `item` / `party`）/ item_group（填物料分类编码）；多态引用，存在性由应用层 lint 校验 |
| 是否必填 | `required_flag` | 必填性是「属性 × 对象 × 租户」的属性，不是属性自身的属性，故独立成表 |
| 生效范围解析 | （服务层规则） | 四档就近覆盖、**不累加**：(租户, 分类) > (租户, 对象) > (平台, 分类) > (平台, 对象) |
| 启用 | `status` + `seq` | inactive 的范围行不参与解析 |

**差距**：CPQ 的 Feature 适用范围挂在 Product / Model 上；我方挂在任意对象编码或物料分类上，粒度更宽，但没有「产品家族级继承」这一层。

**（3）`config_rule` ← CPQ Constraint / Product Rule**

| CPQ 概念 | 我方字段 | 我方语义与约束 |
|---|---|---|
| 挂载点 | `structure_id` | 规则挂结构版本 → **规则随结构版本冻结，改规则 = 出新版本** |
| 规则类型 | `rule_type` | require（单向必需）/ bind（双向绑定）/ exclude（互斥）/ negate（取反）/ default（默认值）/ condition（可选集收缩）；default 为默认类，其余为约束类 |
| 严重度 | `severity` | blocking（冲突即阻断求解）/ warning（只告警，保留先生效结果并写告警集） |
| 优先级 | `priority` | 数值小者先应用；同优先级内 default 类最后应用 |
| 解释文案 | `message` | 最长 255，冲突回显直接使用——**可解释性的一等字段** |
| 状态 | `status` | draft / active / inactive；只有 active 参与求解 |
| 业务编码 | `code` | 可空；析取场景允许多条规则共用同一编码 |

**服务层守卫**：R9 只有 `structure_role = model` 的结构可以声明规则；R16 条件项只能引用同一结构版本（含其选项类子结构）内的行 / 选项类 / 特征。

**差距**：CPQ 分 product rule / price rule / system rule 三类；我方只有配置规则一类，定价规则落在 `rate_*`（见 §4.7 第 10 行）。

**（4）`config_rule_term` ← CPQ 约束条件项**

| CPQ 概念 | 我方字段 | 我方语义与约束 |
|---|---|---|
| 所属规则 | `rule_id` | 引用 `config_rule` |
| 条件 / 结论 | `clause` + `seq` | if = 条件，then = 结论；`(rule_id, seq)` 唯一 |
| 目标类型 | `target_type` | structure_line / option_class / characteristic |
| 目标引用 | `target_line_id` / `target_class_item_id` / `attribute_code` | **三列恰一列非空（R8）** |
| 算子 | `operator` | selected / not_selected / equals / not_equals / in / qty_ge / qty_le / qty_between / enabled / disabled；须与 target_type、rule_type 相容 |
| 取值 | `value_text` / `value_number` / `value_number_to` / `value_list` | 按目标的数据类型承载，互斥填充 |

**差距**：CPQ 的约束表达式可引用其他配置的值、支持函数与算术；我方是「目标 + 算子 + 取值」三元组，表达力止于比较与集合，无算术与函数。

**小结**：这四张表正好落在我方五条结论中的两条上——规则可解释（`message` / `severity` / `priority` 是一等字段，不埋在脚本里）、带属性关系必须升格为独立对象（`attribute_scope` 独立成表而不是在定义表上塞两列）。

---

## 5. 关系模型

### 5.1 结构归属关系（强引用、级联）

| 关系 | 基数 | 级联语义 |
|---|---|---|
| All Product Families → Product Family | 1:N | 级联 |
| Product Family → Product Line | 1:N | 级联 |
| Product Line → Model | 1:N | 级联 |
| Model → Bundle 子件 | 1:N | 级联（结构变更需版本化） |
| Quote → Quote Line | 1:N | 级联删除 |
| Order → Order Line | 1:N | 级联删除（仅草稿态） |
| Contract → Subscription | 1:N | restrict（合同不可随意删除） |

### 5.2 带属性关系（CPQ 最关键的设计模式）

**判据**：一条关系如果带「价格 / 生效期 / 数量 / 损耗」等属性，就必须升格为独立对象，不能塞进关系表。

| 关系 | 升格后的对象 | 属性 |
|---|---|---|
| 产品 × 价目表 | Price Book Entry | 价格、生效期、可覆盖标记 |
| 父件 × 子件 | Bundle Component | 数量、可选性、默认值、最小/最大 |
| 客户 × 产品 | Price Agreement / Customer Price | 协议价、有效期、数量承诺 |

### 5.3 事务 lineage（弱引用、不可级联）

```
Quote ──转换──▶ Order ──履约──▶ Fulfillment ──交付──▶ Asset ──计费──▶ Invoice ──确认──▶ Revenue
  │                                                                     ▲
  └──────────── 变更/续约（ABO 六动作）─────────────────────────────────┘
```

- lineage 是**弱引用**：上游删除不能级联删下游（历史凭证不可丢）。
- 每条下游记录必须带**上游行级快照**（价格、配置、条款），否则历史不可解释。

### 5.4 关系四要素（任何 CPQ 关系都必须声明）

| 要素 | 取值 | 缺失的后果 |
|---|---|---|
| 基数 | 1:1 / 1:N / N:1 / N:N | 无法判断聚合口径 |
| 方向 | 单向 / 双向 | 影响图与影响面分析失效 |
| 级联 | cascade / restrict / orphan | 删除行为不可预测 |
| 边界 | 版本 / 组织 / 租户 / 币种 | 跨域脏引用 |

---

## 6. 规则体系

### 6.1 三类规则（CPQ 规则的全集）

| 类别 | 回答的问题 | Oracle | Salesforce CPQ | RCA |
|---|---|---|---|---|
| 资格规则 | 谁能买、在哪个地区/渠道买 | Eligibility + Process Rules | Price Rule 条件 / Product Filter | 决策表 + Eligibility |
| 配置约束 | 哪些组合合法 | Constraint Rules + BML | Product Rules（校验/选择/提示/过滤） | **CML 约束** |
| 定价规则 | 卖多少钱、怎么打折 | Price Model + Pricing Matrix + Charge | Price Rule + Discount Schedule | **Pricing Procedure + 决策表** |

### 6.2 Oracle 侧的规则承载

- **Standard Process Rules**：挂在流程节点上的动作集合。
- **Linked Actions**：`Approve` / `Request Approval` / `Save` / `Submit` 四类标准动作，可与规则挂接。
- **BML / BMQL**：脚本化扩展，表达力最强、**可治理性最差**（不可静态校验、不可解释、升级易碎）。

### 6.3 Salesforce 两代的规则演进（最重要的行业教训）

| 阶段 | 形态 | 优点 | 缺点 |
|---|---|---|---|
| CPQ（`SBQQ__`） | Product Rule 四类（Validation / Selection / Alert / Filter）+ Price Rule | 声明式、开箱可用 | 每条规则独立求值，**冲突不可解释**；规则数量上升后维护失控 |
| RCA | **CML 约束**（声明「什么是合法解」而非「遇到 X 就做 Y」）+ 决策表 | 可求解、可解释、可给冲突最小集 | 学习成本高，需要建模能力 |

**结论**：配置约束的正解是「约束 + 求解 + 解释」，不是「规则表 + 逐条判断」。定价不能走约束路线——价格必须**可复现、可追溯**，所以定价用受控的**过程编排**（Pricing Procedure），而不是约束求解。

### 6.4 规则元数据六要素（两代产品都隐含，但都没显式统一）

| 要素 | 说明 |
|---|---|
| `rule_kind` | 资格 / 配置 / 定价 / 校验 / 审批 / 路由 |
| `scope` | 全局 / 租户 / 组织 / 产品线 / 单据类型 / 渠道 |
| `effective_from/to` | 生效期（价格与资格规则必备） |
| `priority` + 冲突消解 | 数值小优先 / 后应用覆盖 / 显式互斥 |
| `hit_action` | block / warn / default / inject / route |
| `explain` | 命中后能否输出「因为哪条规则」 |

### 6.5 规则放置原则

- 配置约束 → 约束式（可求解、可解释）
- 定价 → 过程式编排（可复现）
- 资格 → 决策表（可枚举）
- 校验 → 字段级 + 对象级双层（前置拦截 + 提交拦截）

---

## 7. 流程

### 7.1 Quote-to-Cash 主链（8 段）

```
① 选产品  → ② 配置  → ③ 定价  → ④ 报价  → ⑤ 审批  → ⑥ 订单  → ⑦ 履约/资产化  → ⑧ 计费/收入
      ↑                                                    │
      └────────────── 变更 / 续约 / 终止（回流）──────────────┘
```

### 7.2 配置-定价-报价循环

1. 选择 Model → 展开 Bundle / Option Class；
2. 逐 Feature 取值 → 每步触发约束求解 → 立即反馈非法组合；
3. 配置确定后进入定价 → 按 Pricing Procedure 逐步计算；
4. 生成 Quote Line → **快照价格与配置**；
5. 客户改配置 → 回到 ①，旧快照保留（形成版本）。

### 7.3 订单履约（CPQ 的核心复杂度所在）

| 机制 | 含义 | 为什么重要 |
|---|---|---|
| Pending Fulfillment | 订单确认后行处于「待履约」，不立即生成资产 | 允许交付与订单解耦 |
| 部分履约 | 一次订单拆成多次交付（Oracle 25D 能力） | 分批交付、分批开票是常态 |
| 订单分解 | 一张订单按履约单元拆成多个履约单 | 不同产品交付周期差异大 |
| 分步资产化（DRO） | 每个履约单元交付后独立生成资产 | 资产可独立计费、独立变更 |
| Revenue Category 自动推导 | 依据产品与履约行为自动定收入分类 | 财务合规要求 |

### 7.4 ABO 六动作（资产式订单）

| 动作 | 语义 | 对服务期的影响 |
|---|---|---|
| Create | 新建资产/订阅 | 开启服务期 |
| Change | 改配置/数量 | 服务期不变，金额按比例调整 |
| Suspend | 暂停 | 服务期切出暂停区间，停止计费 |
| Resume | 恢复 | 续接服务期，可能补收 |
| Renew | 续约 | 新服务期开始，可与原价或新价 |
| Terminate | 终止 | 服务期提前结束，按比例结算 |

**关键判断**：六动作不是六个独立功能，而是**同一条服务期记录上的六种切分方式**。任何自建 CPQ 若没有「服务期」这个原语，六动作必然退化成六套定制代码。

### 7.5 审批流程

- 触发点：折扣超限、非标条款、大额订单、新客户；
- 形态：规则命中 → 生成审批请求 → 阻塞提交 → 通过后继续；
- 关键要求：审批必须能回答「因为哪条规则触发」，否则审批人无法判断。

---

## 8. 功能逻辑（10 条必须写清的规则）

| # | 逻辑 | 说明 |
|---|---|---|
| 1 | 定价瀑布顺序 | 标准价 → 价目表覆盖 → 客户协议价 → 促销 → 数量折扣 → 手工折扣，顺序固定且可审计 |
| 2 | 折扣叠加 | 必须先定义「叠加 or 择优」，否则同一订单两次计算得两个价 |
| 3 | 多币种 | 价目表按币种隔离，折算汇率取「报价日」而非「签约日」 |
| 4 | 多组织 | 销售组织决定可见产品与取价范围；财务组织决定入账主体，二者不可合并 |
| 5 | 用量计费 | 计量维度 × 阶梯 × 结算周期，须保留原始用量记录 |
| 6 | 服务期切分 | 中途变更按天/按月比例，切分口径必须单一 |
| 7 | 部分履约 | 拆单后各履约单元独立完结，不影响同订单其他行 |
| 8 | 续约价格 | 续约可绑定原价（价格保护）或新价，必须在合同层声明 |
| 9 | 变更价格 | 升级/降级分别定价，降级通常需审批 |
| 10 | 收入分类 | 由产品类型 + 履约行为共同决定，不能只按产品静态映射 |

---

## 9. 上下游与集成

| 环节 | 上游输入 | 下游输出 | 集成形态 |
|---|---|---|---|
| CRM | 客户、商机、联系人 | 报价请求 | 原生 / REST |
| CPQ | 产品目录、价目表、规则 | 报价单、订单 | REST v19（Oracle）/ 平台 API（SF） |
| 订单管理 | 订单 | 履约单 | 事件 / 批量 |
| 履约 | 履约单 | 交付、资产 | 事件 |
| 计费 | 合同、用量、履约 | 发票 | 批量 / 定时 |
| 收入确认 | 发票、履约义务 | 收入凭证 | 批量 |
| ERP | 总账、库存、采购 | 财务凭证 | 标准连接器 |
| 数据仓库 | 全链路事件 | 分析口径 | CDC / ETL |

**集成判断**：CPQ 的集成难点不在「接口通不通」，而在**口径是否单一**——同一笔订单在 CPQ、订单、计费三处的金额必须能对齐到分，否则对账永远做不完。

---

## 10. 商务与实施口径

| 项目 | Oracle Fusion CPQ | Salesforce |
|---|---|---|
| 计价方式 | 按命名用户 / 月 | 按用户 / 月 |
| 参考价 | 约 $240 / 命名用户 / 月，最少 10 席 | RCA 约 $200 / 用户 / 月；Growth 版约 $150；Agentforce for Sales 约 $125 |
| 渠道版 | 约 $35（渠道报价场景） | — |
| 生态连接器 | 与 Sales Cloud 连接器约 $5 | 原生同平台，无连接器费用 |
| 实施周期 | 4–6 个月起 | 新实施 3–6 个月；CPQ → RCA 迁移 12–18 个月量级 |
| 迁移性质 | — | **重实施**，不是升级；约 15% 的 RCA 客户来自 CPQ 迁移 |

> 价格为调研口径，实际以厂商报价为准；席位数与模块组合对总价影响极大。

---

## 11. 四个产品线的四方对比（唯一真源）

> 本表是「Oracle Fusion CPQ / Salesforce CPQ / Salesforce RCA / SAP CPQ」四产品线对比的**唯一真源**；§15.9 只列 SAP 独有维度，不重复本表。

| 维度 | Oracle Fusion CPQ | Salesforce CPQ | Salesforce RCA | SAP CPQ |
|---|---|---|---|---|
| 配置表达力 | 高（规则 + 脚本） | 中（四类 Product Rule） | 高（CML 约束） | 中（IF-THEN 依赖 + 脚本） |
| 配置可解释性 | 低（脚本不可解释） | 中（逐条规则，冲突难定位） | 高（可给冲突最小集） | 低—中（依赖式规则，脚本外挂） |
| 定价可复现性 | 中（脚本风险） | 中 | 高（声明式过程） | 高（价目查找 + 有序计算链） |
| 履约编排 | 强（ABO / 部分履约成熟） | 弱（需自建） | 强（DRO） | 中（依赖 S/4HANA 订单与计费） |
| 计费 | 需接 Fusion 计费 | 需接 Billing | 独立产品，需另购 | 接 SAP Subscription Billing / BRIM |
| 扩展成本 | 中（脚本技能稀缺） | 高（托管包不可改） | 低（原生对象 + API） | 中（IronPython + CPI） |
| 生命周期风险 | 低（在售，见 §2） | **高（已停售，终将迁移；见 §2）** | 低（主力方向，见 §2） | 低（在售；见 §15.1） |

---

## 12. 风险与反模式

| 反模式 | 后果 | 正确做法 |
|---|---|---|
| 把配置规则写成脚本 | 不可静态校验、升级即碎、无法解释 | 约束式声明 + 求解器 |
| 用价格规则做「任意逻辑」 | 同一订单两次计算价格不同 | 定价走受控过程，逻辑外置到价目表维度 |
| 订单直接生成资产 | 无法部分履约、无法分批开票 | Pending Fulfillment + 分步资产化 |
| 单据行不存快照 | 产品改版后历史报价无法解释 | 行级快照 + 快照 schema 版本号 |
| 多套价目表无生效期 | 同期并行价无法表达 | 价目表带生效区间 |
| 组织口径合并 | 多组织/多币种下金额对不平 | 销售组织与财务组织分离 |
| 用「状态」表达服务期 | 暂停/恢复/续约逻辑爆炸 | 服务期独立原语 + 区间运算 |

---

## 13. 结论：自建 CPQ 必须原生支持的六件事

1. **配置与定价解耦**：配置产出「结构 + 属性值」，定价只消费这两者，不反向依赖配置实现。
2. **带属性关系升格**：价目表条目、BOM 行、协议价必须是独立对象，不能塞进关系表。
3. **行级快照**：报价行、订单行必须冻结价格与配置，并带快照 schema 版本。
4. **服务期原语**：订阅的一切动作（暂停/恢复/续约/终止）都是服务期切分，不是状态迁移。
5. **规则可解释**：任何拦截都必须能回答「因为哪条规则」，否则规则数量一多就不可维护。
6. **配置真相可插拔 + 定价层可独立演化**：配置既要支持约束式（§6.3），也要能接工程 / BOM 驱动（Tacton / Epicor / SAP AVC，§16）；定价层要能被外部 AI 推荐（PROS SPO）单独消费，而不是焊死在 CPQ 里。

---

## 14. 来源与时效

> 标注「调研」或「未见官方公告」的条目为二手页面口径，非厂商正式承诺；采购与选型前须复核当期官方页面。

| 来源 | 用途 |
|---|---|
| Oracle Fusion CPQ 官方产品文档（产品层级、Price Model、Charge、Rate Plan、ABO、REST v19） | 对象与流程事实 |
| Oracle Fusion CPQ 定价与版本说明（Enterprise / Channel 报价） | 商务口径 |
| Salesforce「CPQ End of Sale」官方公告（2025） | 停售事实、CPQ 与 RCA 能力对比 |
| Salesforce Revenue Cloud Advanced 产品与开发者文档（属性驱动目录、CML、Pricing Procedure、DRO、Billing） | 对象与规则事实 |
| SAP 官网 CallidusCloud 页（2018 年收购、归属 SAP Sales Cloud） | 沿革与归属 |
| SAP CPQ 官方管理指南 / What's New Viewer（Product Catalog、Attribute、Custom Table、Pricebook、Calculations、Workflow、2511/2605/2608 发布） | 对象、规则、发布节奏 |
| SAP Variant Configuration and Pricing（AVC）与 SAP Cloud Integration（CPI）文档 | 集成事实 |
| Conga（Apttus）/ PROS / Tacton / Epicor（KBMax）/ ServiceNow / Zuora / DealHub / Microsoft Dynamics 365 官方产品页与发布说明 | 其他头部产品事实（§16） |
| Gartner CPQ 重印资料与厂商公开价目（PROS Smart CPQ 列表价） | 市场分层与商务口径 |

> 具体链接见调研记录；引用任何价格或销售状态前请复核当期官方页面。

---

## 15. SAP CPQ（CallidusCloud）

> 本章为 SAP CPQ 专章，口径独立于前文 Oracle / Salesforce 章节；与我方对象的对应沿用 §4.7「商品域（item / BOM）」口径，**不涉及元模型 7 对象**。

### 15.1 定位与沿革

| 维度 | 事实 | 核对口径 |
|---|---|---|
| 来源 | CallidusCloud，**2018 年被 SAP 收购** | SAP 官网 CallidusCloud 页 |
| 归属 | 并入 SAP Customer Experience 组合，现为 **SAP Sales Cloud** 家族成员 | 同上 |
| 形态 | 多租户 SaaS（原 CallidusCloud CPQ），独立租户部署 | SAP CPQ 管理指南 |
| 报价引擎 | **Quote 1.0（旧）/ Quote 2.0（2018-06 起）**；2.0 为 API 驱动、无状态；同一租户**不能并行**两套引擎；无开箱迁移工具，切换属项目 | SAP Help / 官方社区口径 |
| 发布节奏 | 四位版本号 YYMM：2505=2025-05、2511=2025-11、2605=2026-05、2608=2026-08 | What's New Viewer |
| 生命周期 | 2026 年仍在正常发布新特性，**未见官方 End of Sale / End of Life 公告** | 2026-12 调研 |
| 战略定位 | **销售侧报价层**，不是变式配置引擎；制造侧配置真相在 SAP Variant Configuration and Pricing（S/4HANA AVC） | SAP AVC 对比资料 |

**与 Oracle / Salesforce 的根本差别**：Oracle、Salesforce 把配置引擎放在 CPQ 内部；SAP 把「可造性」的真相放在 ERP 的 AVC，CPQ 只负责「怎么卖、怎么定价、怎么出报价」。因此 SAP CPQ 的配置能力强弱，取决于是否接 AVC——纯 CPQ 内建只是 IF-THEN 依赖规则。

### 15.2 对象模型

| 层 | 对象 | 关键属性 / 机制 | 与前文平台的差异 |
|---|---|---|---|
| 目录 | Product Catalog / Category | 多级分类；分类权限可 `Apply Category Permissions` 下推到产品 | 分类带**权限继承**语义 |
| 产品 | Product | Name、System ID（自动 `<name>_cpq`）、Active、Display Type、Product Type、Part Number（可为表达式）、UoM、Category（必填）、Effectivity Dates、Visibility、**Product Version（仅一个 active，不可删）**、External ID、Family Code | 版本在 CPQ 内不可增删，随知识库同步生成 |
| 显示类型 | Display Type（五类） | 简单产品 / 可配置产品 / 可配置产品集合 / 可配置产品系统（列表）/ 父子系统 | **SAP 特有**：用显示类型决定子件如何进报价（独立行 vs 缩进子行） |
| 特征 | Attribute | 十种类型（User Selection、Autocomplete、Container、Measurement、External Value 等）；名称 / 类型 / 值 | 类型比 Oracle/SF 更多 |
| 配置 | Product Configurator | 属性取值 + 规则求值 | — |
| 规则 | Configuration Rule | **IF-THEN**；disallow dependency（禁选）/ mandatory dependency（必选） | 以「依赖」为中心，非约束求解 |
| 公式 | Formula Builder | 标签 + 运算符 + 参数；**配置与定价共用** | 复杂逻辑外挂 IronPython |
| 数据表 | **Custom Table** | 可配置数据表；既是价目查找源，又是 Quote Table 的数据源 | **SAP 特有的一等对象** |
| 价目 | Pricebook | 按市场组织、共享币种；按 part number（+ 可选 price code）查找 | 价格 = 表 + 查找，不是「价格矩阵对象」 |
| 报价 | Quote / Quote Item | Quote 2.0：**Involved Parties**（替代已废弃的 Customers）、quote / quote-item custom field、有序计算步骤、Quote Layout、Solution Design（sections） | 计算 = 有序单步，可插入自定义步骤 |
| 单据产出 | Document Template | Word 模板 + 标签（Q / C / ST） | 文档标签体系是 SAP 特色 |
| 审批 | Approval Rule + Workflow | 规则只定义触发条件，**工作流需另配**；标准动作 25 提交 / 26 通过 / 27 拒绝 / 28 历史 / 53 撤回 / 58 撤销改动 | 规则与流程**分离** |
| 扩展 | Global Script（IronPython） | 事件驱动，`context.Quote`；单行 ≤50 算子、运行 ≤20 分钟、脚本 ≤40,000 字符 | 与 Oracle BML 同类的脚本治理债 |

### 15.3 关系与规则

**结构归属**：Category → Product（N:1，带 effectivity dates 与 visibility）；Product → Attribute（配置产品上的属性清单）；Product → Product Version（CPQ 内只读）。

**带属性关系**：Pricebook Entry（part number × market × price code × 价格）、Custom Table 行、Product Version——三者都带「上下文属性」，必须独立存储。

**事务 lineage**：Quote → S/4HANA Sales Order → Billing（订阅/用量走 Subscription Billing / BRIM）。lineage 为弱引用，报价需保留快照。

**规则四类**（SAP 未统一元数据，四类分散在不同配置点）：

| 类别 | 承载 | 说明 |
|---|---|---|
| 配置规则 | Configuration Rule（IF-THEN 依赖） | disallow / mandatory |
| 定价规则 | Global Pricing Rules + Calculations | markup / discount / price source / 条件 |
| 审批规则 | Approval Rule + Workflow | 触发条件与流程分离，靠工作流落地 |
| 扩展脚本 | IronPython Global Script | 事件驱动，治理最弱 |

### 15.4 定价机制

| 定价方式 | 机制 | 适用 |
|---|---|---|
| Custom Pricing | 基础价 + 属性价之和；可加 Pricing Formula | 商品化标准产品 |
| Variant Pricing | 集成 AVC，按变式配置定价 | 制造变式产品 |
| Pricebook Lookup | 按市场 / part number / price code 查表取价 | 多渠道多市场 |
| Calculations（Quote 2.0） | 有序单步计算，管理员控序，可插入自定义计算 | 定价过程编排 |
| Global Pricing Rules | markup / discount + price source + 条件 | 折扣与加价护栏 |
| Usage-Based Pricing（2511 起） | 纯用量 / 用量 + 订阅 / 混合周期 | 订阅与用量计费 |

**判断**：SAP CPQ 的定价是「价目表查找 + 有序计算链」，本质是**过程式**。可复现性强（顺序固定、可审计），但可解释性弱于 RCA 的声明式决策表——与 Oracle 的 Price Model 匹配、SF 的 Price Rule + Procedure 属同一路线，只是载体换成「表 + 计算步骤」。

### 15.5 流程（Quote-to-Cash）

```
目录 / 报价优先 → 配置（属性 + 规则） → 定价（价目查找 + 计算链）
   → 报价（Involved Parties / Layout / 文档） → 审批（规则触发 → 工作流）
   → 订单（S/4HANA Sales Order） → 计费（Subscription Billing / BRIM） → 开票 / 收入
```

- **quote-first approach**：接入 AVC 时用户落在新报价而非目录，须先选 market（参考特性）再配置。
- **文档**：Word 模板 + Q / C / ST 标签，`Generate Documents` 产出，挂在 Documents 页签。
- **审批闭环**：Approval Rule 判触发 → Workflow 执行标准动作（提交 25 / 通过 26 / 拒绝 27 / 历史 28 / 撤回 53 / 撤销改动 58），三类预置通知（请求 / 通过 / 拒绝）。

### 15.6 上下游集成

| 环节 | 形态与要点 |
|---|---|
| 配置真相 | SAP Variant Configuration and Pricing（AVC，S/4HANA）；synchronized products 的产品规则**主要在 AVC 定义**；CPQ 侧 IronPython 只能经 `OnProductReady` 事件介入 |
| 产品同步 | Knowledge base synchronization：从 ERP 导入 simple products，每日运行，转成 configurable / parent-child；后端出新知识库版本 → CPQ 生成新 product version（CPQ 内不可增删） |
| 中间件 | SAP Cloud Integration（CPI）iFlow，由 IronPython action 脚本调用 |
| CPQ API | Quote 2.0 用 REST `/api/v1/quotes`；旧 SOAP（`NewQuote`、`SearchQuotes`）在 2.0 不支持 |
| 订单 | 转 S/4HANA Sales Order |
| 计费 | SAP Subscription Billing / BRIM（订阅与用量） |
| 其它 CRM | 经 CPI / 连接器对接（含 Salesforce） |

**集成判断**：SAP CPQ 的集成主线是「CPQ ↔ AVC ↔ S/4HANA ↔ Billing」，四个系统各管一段真相；口径不对齐时，同一笔订单在 CPQ 报价、S/4HANA 订单、Billing 账单三处金额会打架——与前文 §9「口径单一」结论一致。

### 15.7 商务与实施口径

| 项目 | 口径 |
|---|---|
| 计价方式 | 随 SAP Sales Cloud / SAP Customer Experience 订阅协议，**无公开标准单价**；以 SAP 商务报价为准 |
| 版本迁移 | Quote 1.0 → 2.0 属项目级迁移（无开箱工具，同租户不可并行），不是版本升级 |
| 实施周期 | 3–6 个月起；含 AVC 集成与知识库同步则更长 |
| 选型提示 | 已重投 S/4HANA + AVC 的制造企业适配度最高；纯电商/轻配置场景成本偏高 |

> 商务为调研口径，SAP 不公开 list price，采购须走 SAP 商务流程。

### 15.8 SAP 增量对照（共享行见 §4.7）

> §4.7 已是「CPQ ↔ item / BOM」的唯一对照真源。下表**只列 §4.7 未覆盖的 SAP 特有概念**；共享概念（Product、Bundle、Configuration、Constraint、Pricebook、Quote、Order、Asset / Subscription）一律以 §4.7 为准。

| SAP CPQ 特有概念 | 我方对象 | 差异 / 对齐度 |
|---|---|---|
| Category（多级 + 权限继承） | `item_group`（单层，`items.item_group_id`） | **部分**：SAP 多级 + 权限下推，我方单层 |
| Display Type（五类） | `item_structure` + `item_structure_line`（`structure_role` / `optional_flag` / `min_select` / `max_select`） | **部分**：SAP 用「显示类型」决定子件入行方式，我方用结构角色表达 |
| Attribute 十类（含 Container / Measurement / External Value） | `attribute_definition`（六种 `data_type` + `value_domain_*`） | 对齐；SAP 类型更多，我方用 value domain 收窄 |
| Formula Builder / IronPython | （无对应） | **差距**：我方无脚本层，表达力弱但不留治理债 |
| **Custom Table** | `rate_table` 或普通业务表 | **部分**：SAP 作一等对象，我方用普通业务表承载 |
| Involved Parties | 单据上的客户 / 联系人引用（`party`） | 对齐 |
| Approval Rule + Workflow | 审批流（如已部署） | **部分**：规则与流程分离，需核对 |

**两处 SAP 特有形制**（Custom Table 一等对象、Quote 1.0/2.0 双引擎）已在 §15.2 定义、§15.9 评估，此处不重复。

**同名不同物**：以 §4.7 为准，本章不重复。

### 15.9 相对 §11 的 SAP 独有维度（增量，不重复）

> 四产品线完整对比见 §11（唯一真源）。此处只补 §11 未覆盖、SAP 特有的三个维度。

| 维度 | SAP CPQ 的取值 | 说明 |
|---|---|---|
| 配置真相位置 | **偏 AVC / ERP**（制造侧） | 其余三家配置真相都在 CPQ 内；SAP 把「可造性」放在 S/4HANA AVC |
| 引擎形态 | **Quote 1.0 / 2.0 双引擎** | 其余三家单引擎；双引擎带来项目级迁移成本 |
| 扩展方式 | IronPython + CPI | 与 Oracle BML 同类；Salesforce 为 Apex / 原生 API |

**结论**：SAP 的独有价值在「销售层与制造层分离」，独有风险在「引擎分叉」。对我方的启示已并入 §13 第 6 条，此处不再重复。

---

## 16. 其他头部产品补充

> 前 15 章以三家「企业级平台」为主。本章补查其余头部与专类产品，回答「是否有结构性遗漏」。口径仍为调研，商务数字以厂商当期页面为准。

### 16.1 市场分层

| 层 | 代表产品 | 定位 |
|---|---|---|
| 企业 Quote-to-Cash 套件 | Conga CPQ（原 Apttus）、DealHub | CPQ 只是套件一环（+ CLM、电子签、计费、订阅） |
| 制造 / 工程配置器 | Tacton CPQ、Epicor CPQ（原 KBMax） | 以「可造性 / BOM」为配置真相，约束驱动 |
| AI 定价 / 收益优化 | PROS Smart CPQ + Smart Price Optimization | 配置 + 动态定价 + 成交分析 |
| 平台原生（ITSM / CRM / ERP） | ServiceNow CPQ、Microsoft Dynamics 365 | 目录 / 定价 / 报价作为平台模块 |
| 订阅计费驱动 | Zuora CPQ | 面向订阅经济的报价与计费一体 |

### 16.2 代表性产品要点

| 产品 | 对象 / 机制要点 | 差异点 | 生命周期 / 商务 |
|---|---|---|---|
| **Conga CPQ（Apttus）** | Salesforce 托管包：`Apttus_Config2`（配置）、`Apttus_Proposal`（报价）；企业级 QTC 含 CLM、计费 | 老牌配置引擎，约束 + 规则混合；**套件广度**最大 | 在售；定制报价 |
| **PROS Smart CPQ** | 配置 + 定价 + 报价；Smart Price Optimization（AI 价格推荐，Pricing Evaluation API） | **AI 动态定价**是核心差异 | 在售；公开价 Essentials $60 / Advantage $75 每用户每月 |
| **Tacton CPQ** | 约束驱动配置 + 引导销售 + 可视化配置；面向制造，300+ 客户 | 纯**制造配置器**，配置真相在工程模型 | 在售 |
| **Epicor CPQ（KBMax）** | **可视化 / 3D 配置**；可嵌入第三方门户（punch-out）；与 ERP、Salesforce 集成 | 视觉配置 + 可嵌入 | 在售 |
| **ServiceNow CPQ** | Product Catalog Management + **Pricing Management 独立** + CPQ Configurator + Order Management；可配置定价计划、派生定价、价格 / 数量斜坡、属性定价 | 目录与定价**分产品**，印证「配置与定价解耦」 | 在售；随 Now Platform |
| **Microsoft Dynamics 365** | 产品信息管理内建产品配置；Commerce / Sales 报价；多维属性定价 | ERP / CRM 原生，非独立 CPQ | 在售；随 D365 许可 |
| **Zuora CPQ** | 订阅报价 + 计费一体 | 订阅计费驱动 | 在售 |
| **DealHub** | 低代码 commerce 引擎；CPQ + CLM + Billing + 订阅；Sales Playbook | 低代码 + 全流程 playbook | 在售 |

> 其余可提及：Experlogix、Cincom、Infor CPQ、NetSuite CPQ、Logik.io、Zoovu（偏引导销售 / 视觉选择），均属长尾，不再逐一展开。

### 16.3 对前文的补充结论（确认存在的遗漏）

对照前 15 章，确有 **4 处结构性遗漏**，已在此补齐：

1. **配置引擎的第三种形态：工程 / BOM 驱动**（Tacton、Epicor、SAP AVC）。前文只分了「规则式（Oracle）」与「约束式（RCA CML）」，实际还存在「以可造性 / BOM 为真相」的制造配置器——它与 §4.7 的 BOM 口径最贴近。
2. **AI 定价维度缺失**（PROS SPO）。前文 §8 只到「定价瀑布 / 折扣叠加」，没有「AI 价格推荐 + 成交分析」这一层。
3. **定价管理正在独立成产品**（ServiceNow Pricing Management、可配置定价计划）。这是对本文「配置与定价解耦」结论的行业印证，且更进一步：定价可以脱离 CPQ 单独售卖。
4. **视觉配置 / 引导销售 / 3D**（Epicor KBMax、Tacton）。属于配置体验层能力，前文未覆盖。

### 16.4 判断

- 三家厂商、四个产品线（Oracle / Salesforce CPQ / Salesforce RCA / SAP CPQ）覆盖「企业级主线」；专类产品补齐了「制造工程配置」「AI 定价」「视觉配置」「订阅计费」四个侧面。
- 对自建的启示已并入 §13 第 6 条（配置真相可插拔 + 定价层可独立演化），本章不重复。
- 生命周期：Tacton、Epicor、ServiceNow、Dynamics 365、Zuora、PROS、Conga 在 2026 调研时均在售；EOL 口径以 §15.1（SAP）与 §2（Oracle / SF）为准，本章只引用结论。

---

## 17. 元数据模型驱动审视与实施任务（仅商品域）

> 本章回答两件事：① §13 的六条结论在我方商品域**真实落地到什么程度**；② 差的部分用**最小改动**补在哪。
> 判定只依据 YAML 声明 + 引擎消费路径的实测，不依据注释与设计意图。
> **边界**：元模型 7 对象（product / version / domain / sub_domain / service_module / business_object / relationship）不出现在本章任何一行——不映射、不设计、不出任务。

### 17.1 判定口径与引擎能力边界

**四判据**：① 声明存在（YAML 有字段）② 引擎消费（有代码真实读取并产生副作用）③ 单一真相（同一事实只有一个落点）④ 存量可迁移（老数据能补齐且可回滚）。只满足 ① = **死元数据**。

**引擎能力边界（实测，决定任务是否可行）**

| 机制 | 实测结论 | 对任务的含义 |
|---|---|---|
| `cascade_delete: true` | 生效（`meta/core/action_executor.py:1275`） | 删除类需求无需另写清理逻辑 |
| `on_delete: CASCADE/RESTRICT` | **不生效**：DDL 无 `ON DELETE`，`models_annotations.py:53` 定义后无人读取 | 不能靠它做约束；也不要把它当缺口去"补" |
| `sync_schema_from_meta` | 只补列 / 索引；`ADD COLUMN` 失败仅 warning（`schema_generator.py:1033`）；不做 NOT NULL 与类型变更 | 加字段可走 sync；**约束类变更必须写显式迁移** |
| `semantics.context_field` | 有效；`context.field` 是错误键名 | 上下文键只认前者 |
| `conflict_key` / `key_template` / `immutable` | 均被消费 | 编码唯一 / 生成 / 不可变已可用 |
| `lookup_sequence.steps` | 被 rate 查找消费，但 `steps` 是自由 JSON，无 schema | 顺序存在，**结构无约束** |

> 迁移基线：当前最大版本 `v426__fk_view_reference_cleanup.py`，本章任务的新迁移一律 **v427 起**。

### 17.2 六条结论的落点与判定

| §13 结论 | 我方落点 | 实测现状 | 判定 |
|---|---|---|---|
| 1 配置与定价解耦 | `configuration*` / `config_rule*` 产出结构与属性值；`rate_type` / `rate_record` 只消费 keys | 定价查找入参不含配置实现细节 | **已有** |
| 2 带属性关系升格 | `item_structure_line`（BOM 行）、`rate_record`（价目条目） | 均为独立对象 + 行级不变量，未塞进关系表 | **已有** |
| 3 行级快照（含快照 schema 版本） | `sales_quotation_line` / `sales_order_line` | 只有 `configuration_id`（指向**活的**配置）与价格字段；**无配置快照、无快照 schema 版本** | **缺失** |
| 4 服务期原语 | `equipment` | 只有 `warranty_start` / `warranty_end` / `commission_date`；**无服务期起止、无暂停区间** | **缺失** |
| 5 规则可解释 | `config_rule`（`severity` / `priority` / `status`）+ `config_rule_term`（`seq` / `clause` / `operator` / `target_type`） | 数据齐备；但 `config_rule_term.yaml:7` 注释承诺「按 `source_rule_id` 反查」，**该字段并不存在**（实际靠 `rule_id` join，效果等价） | **部分**：数据够，回执链路未核实 |
| 6 配置真相可插拔 + 定价层可独立演化 | `configuration_id` + `lookup_sequence` + `rate_record.hit_policy` / `priority` | 定价层已可独立查找；配置只有**单一活引用**，无「真相来源」标记 | **部分** |

### 17.3 两处口径更正（推翻前文判断）

1. **「定价瀑布无显式序号」不成立**。链路是 `rate_type.lookup_sequence_id → lookup_sequence.steps[]`，条目命中策略由 `rate_record.hit_policy`（`exclusive` 等）与 `rate_record.priority`（升序 tie-break）承担。真正的问题是 `steps` 为自由 JSON，**无 schema、无迁移校验**，写错不报错。
2. **`pricing_period` / `pricing_determination` 在 `rate_table` / `rate_record` 中均不存在**（0 匹配）。生效期在条目级（`rate_record.valid_from` / `valid_to`），币种也在条目级（`rate_record.currency`）；`rate_table` 表头既无生效期也无币种。§4.7 已按此更正。

### 17.4 实施任务（按优先级，仅落商品域）

| # | 任务 | 变更对象 / 文件 | 动作 | 验证 | 依赖 | 优先级 |
|---|---|---|---|---|---|---|
| T1 | 行级快照 + 快照 schema 版本 | `sales_quotation_line.yaml`、`sales_order_line.yaml`、`sales_quotation_conversion` | 增 `config_snapshot`(json) / `config_snapshot_version`(string) / `price_snapshot`(json)；报价转订单时**复制**而非重新解析 | 改版 `item_structure` 后回读历史报价行，快照不变 | 无 | **P0** |
| T2 | 配置真相来源标记 | 并入 T1 的 `config_snapshot` | `source` ∈ `constraint` / `bom` / `external`，附 `model_ref` | BOM 驱动配置可写入，且不影响约束式路径 | T1 | P0 |
| T3 | 服务期起止 | `equipment.yaml` | 增 `service_start` / `service_end`（对齐已有 `warranty_*` 风格）；暂停/续约区间暂不建表 | 字段落库 + `service_end > service_start`；与保修期不重叠 | 无 | **P1** |
| T4 | 定价步骤结构约束 | `lookup_sequence.steps` 校验器（`meta/core/lookup_sequence_validator.py`）+ 迁移 `verify` 存量校验 | 按真实契约固定 `steps[].{seq, key_schema_id}`（正整数、seq 唯一、按 seq 升序；未知键仅告警）；运行时坏步骤丢弃并告警，存量体检严格报错 | 存档量序列全部可解析；构造缺 `seq` / `key_schema_id` 样例必须报错 | 无 | **P1** |
| T5 | 规则拦截回执核实 | 配置求解服务（非 YAML） | 核对拦截响应是否带 `rule_code` / `rule_id` / `term.seq`；不新增 YAML 字段 | blocking 规则命中后，回执能指出「哪条规则第几个条件」 | 无 | P2 |
| T6 | 行级折扣与改价留痕 | `sales_quotation_line.yaml` + 审批触发 | 增 `discount_percent` / `discount_amount` / `is_price_override`（布尔字段按 LINT-6 以 `is_` 开头）；超阈值把头 `approval_status` 置 `pending` | 头折扣 + 行折扣可叠加且金额对平；越权改价必进审批 | T1 | **P1** |
| T7 | ABO 来源线索 | `sales_quotation_line.yaml` | 增 `source_equipment_id`（reference `equipment`，可空）；续约 / 变更类报价行必须带 | 变更报价可回溯到资产；新购报价该字段为空 | T3 | P2 |

**任务边界（明确不做）**

- 不为「产品版本 / BOM 版本」另建对象：`item_structure.revision` 是既定取舍（§4.7）。
- 不给 `rate_table` 加头级生效期：条目级已覆盖，头级会形成双重真相。
- 不引入脚本层（Oracle BML / SAP IronPython 式扩展）：表达力换治理债。
- 不新建履约 / 分解对象：`fulfillment_order` / `work_order*` / `sales_order_schedule` 已承载。
- **不触碰元模型 7 对象**：任何「顺手补必填 / 补关系」类改动都不在本章范围。

### 17.5 落地顺序与验证口径

1. **T1 + T2 同批做**（同一组字段、同一次迁移 v427）——这是 §13 中唯一「完全缺失且会持续写坏历史」的项。
2. **T3 独立迁移 v428**，纯加列可借 `sync_schema_from_meta`，但校验必须显式写。
3. **T4 先报警后收紧**：先 warning 观察存量，再切 error。
4. **T5 先取证再改**：现有回执够用就不改代码。
5. **T6 紧随 T1**（行折扣与快照同批迁移，避免两次改同一张表）；**T7 紧随 T3**（服务期落地后再打通资产来源）。

验证统一走 `python d:\filework\test.py --file <path>`（禁 pytest）；涉及迁移的任务须附 `verify` / `rollback`，并断言「迁移后行数不变、快照字段非空率符合预期」。

### 17.6 覆盖度自检（按 §3 的八个能力域逐项过，不只盯 §13 六条）

> 前文的缺口判定只针对 §13 的六条结论，容易漏掉「结论没提、但域里存在」的能力项。本节是补漏清单。

| 能力域 | 是否审视 | 我方落点 | 结论 |
|---|---|---|---|
| ① 产品目录 / BOM | 是 | `item` / `item_group` / `item_structure(_line)` | 已对齐（§4.7） |
| ② 配置 | 是 | `configuration*` / `config_rule*` | 已有（约束式） |
| ③ 定价：价目与查找顺序 | 是 | `rate_table` / `rate_record` / `rate_type` / `lookup_sequence` | 部分（T4 补结构约束） |
| ③ 定价：折扣与改价 | **本轮补** | 头 `header_discount_percent`；**行级无任何折扣字段** | **缺口 → T6** |
| ④ 报价：多币种 / 汇率 / 审批 | 是 | `currency_id` + `exchange_rate` 快照（`sales_quotation.yaml:746`）+ `approval_status`（正交于 `status`，事实源 `tasks(type=approval)`） | **已有**，无需改 |
| ④ 报价：行级快照 | 是 | `sales_quotation_line` | **缺失 → T1 / T2** |
| ⑤ 订单 | 是 | `sales_order(_line)` | 已有（快照随 T1 复制） |
| ⑥ 履约 / 订单分解 | 是 | `fulfillment_order` / `work_order*` / `sales_order_schedule` / `fulfillment_routing_rule` | **已承载**，不新建（§7.2 的 Pending Fulfillment 对应 `fulfillment_status=not_started/partial`） |
| ⑥ 资产 / 服务期 | 是 | `equipment` / `serial_number` | **缺失 → T3** |
| ⑥ ABO（资产式变更） | **本轮补** | 报价行**无**资产来源字段（`change_subscription` 存在但未与报价打通） | **缺口 → T7** |
| ⑦ 计费 | 是 | `customer_invoice` / `customer_invoice_line` / `customer_invoice_schedule` | 已有 |
| ⑧ 收入确认 | 否 | 无 `revenue_*` 对象（无履约义务 / 收入安排） | **超出本期范围**，明确不做 |
| 集成（§9） | 否 | — | 不属于元数据落地方案，不在本章 |

**自检结论**：原有 5 个任务只覆盖了 §13 的六条结论；按八域补漏后新增 2 项真实缺口——**行级折扣/改价留痕**（CPQ 的 Discount Schedule 在行级，我方只有头级）与 **ABO 资产来源线索**。其余域或已承载、或明确超出范围，无遗漏。

**本轮审视未纳入的部分（避免下次重复找）**：收入确认（§4.6 的 Revenue Category / Arrangement）、用量计费（Usage Record 无对应对象）、脚本扩展层——三者均为「不在本期」，非「没看」。

### 17.7 执行记录（2026-12-02）

**迁移**

- `meta/migrations/v427__cpq_line_snapshot_discount.py`
  - `sales_quotation_lines`：`config_snapshot` / `config_snapshot_version` / `price_snapshot` / `discount_percent` / `discount_amount` / `is_price_override`。
  - `sales_order_lines`：前 5 列（无改价标记，订单侧只承接报价结果）。
  - 种子参数 `sq_line_discount_threshold`（decimal，默认 `0` = 有折扣即需审批）。
  - `verify`：列存在 + 参数维度/状态 + `lookup_sequences.steps` 严格存量校验（T4）。
- `meta/migrations/v428__equipment_service_period_and_line_source.py`
  - `equipment`：`service_start` / `service_end`（DATE）。
  - `sales_quotation_lines`：`source_equipment_id`（INTEGER）+ 索引 `idx_sales_quotation_line_source_equipment`。
  - `verify`：列/索引存在 + `service_end <= service_start` 存量行数为 0。

**Schema / 生成物**

- `sales_quotation_line.yaml`：折扣三件套、行级快照三件套、`source_equipment_id` 与关系/索引；行折扣阈值参数种子。
- `sales_order_line.yaml`：随报价行复制的 5 个只读字段（`discount_percent` / `discount_amount` / 三个快照字段）。
- `equipment.yaml`：服务期起止。
- 只读字段统一采用 `semantics.import_visible: false` + `ui.readonly: true`（**不用 `semantics.readonly_always`**——后者会在 create/update 时剥离字段，阻断转换复制与服务回写）。
- `meta/schemas/generated_schema.sql` 已重新生成；`python -m meta.tools.sync_schema --check --against snapshot` 结果：表/列/类型/CHECK 差异 0，Schema Lint LINT-1–LINT-7 全绿。

**服务 / 拦截器**

- `sales_quotation_pricing_service`：`price_line` 后冻结 `config_snapshot`（`source` ∈ constraint / bom / external + `model_ref`）与 `price_snapshot`，版本 `v1`。
- `sales_order_pricing_service`：取价时同时产出 `price_snapshot`。
- `sales_quotation_conversion_service`：转订单**原样复制**快照与行折扣（不重新解析配置）。
- `sales_order_amount_service` / `sales_quotation_amount_service`：`discount_amount = qty × unit_price × discount_percent / 100`，订单侧计入净额调整。
- `sales_quotation_guard_interceptor`：显式改价置 `is_price_override`；提交时行折扣超阈值或存在改价行 → 合成 `SQ_LINE_DISCOUNT` 策略快照并把头 `approval_status` 置 `pending`。
- `equipment_guard_interceptor`（新）：`equipment` 创建/更新要求 `service_end > service_start`，已注册到 `meta/server.py` 与 `meta/core/app_builder.py`。
- T4 消费点：`pricing_service` / `pricing_determination_service` 使用 `normalize_steps`，坏步骤丢弃并 `logger.warning`，空结果保持原报错/回退。
- T5 结论：原回执缺少 `rule_code` 与条件序号，已在 `item_structure_rule_engine` 的规则证据补 `rule_code`、条件证据补 `seq`（不新增 YAML 字段）。

**验证**

- `python d:\filework\test.py --file` 通过：`test_sales_quotation_pricing.py`(10)、`test_sales_quotation_guard.py`(27)、`test_sales_quotation_conversion.py`(14)、`test_sales_order_amount.py`(19)、`test_lookup_sequence_validator.py`(11)、`test_cpq_guards.py`(9)。
- 迁移未在任何本地/共享 DB 实际执行；本轮不提交，等待确认后再以显式 pathspec 提交。

### 17.8 订单侧审批闭环（2026-12-02 追加）

**动机**：报价行走「折扣/改价 → 提交 → 审批」闸门，订单行同样允许折扣与改价（T6 已复制折扣字段），但订单缺少审批模型，导致报价侧闸门在转单后被绕过。

**迁移**

- `meta/migrations/v429__sales_order_approval.py`
  - `sales_orders`：`approval_status`（VARCHAR(20)，默认 `not_required`，CHECK 五态含 `withdrawn`）、`reject_reason`（TEXT）。
  - 种子参数 `so_line_discount_threshold`（decimal，默认 `0` = 有折扣即需审批），与 `sq_line_discount_threshold` 同维度模型、按单据类型分开。
  - `verify`：列存在 + 参数 `domain=sales` / `target_bo=sales_order` / `status=active`。
  - 迁移链与 YAML 零漂移由 `test_schema_migration_drift.py` 验证通过。

**Schema**

- `sales_order.yaml`
  - `approval:` 块（表名、金额字段、标题、`id_key`、审批权限、`decision_actions`）。
  - `approval_status` / `reject_reason`：只读缓存，`semantics.import_visible: false` + `ui.readonly: true`；枚举五态（含 `withdrawn`，撤回后可回到 `draft`）。
  - `so_line_discount_threshold` 参数种子；列表加审批状态列，表单加「审批信息（只读）」分区。
  - `action_runtime` 新增 `sales_order.approve` / `sales_order.approval_reject`（`approval_only: true`，保持 `submitted`，只推进审批投影；驳回经 `copy_fields` 写入 `reject_reason`）。
- `sales_quotation.yaml`：`approval:` 块显式声明 `decision_actions.reject = sales_quotation.approval_reject`，修正审批任务驳回被派生到业务动作 `sales_quotation.reject`（要求客户拒绝原因）的缺陷。

**服务 / 拦截器**

- 新增 `meta/services/document_approval_gate.py`：报价与订单共用的审批闸门（提交解析策略、行折扣闸门、审批任务创建），消除两处重复实现。
- `sales_quotation_guard_interceptor` / `sales_order_guard_interceptor`：统一委托公共闸门；订单在 `draft → submitted` 时解析策略与行折扣，提交后创建审批任务。
- `sales_order_guard_service.validate_order_write`：`submitted → confirmed` 要求 `approval_status ∈ {not_required, approved}`，否则 `ORDER_APPROVAL_REQUIRED`。
- `meta/core/approval_flow.py`：`sales_order` 撤回转 `has_approval_status=True`，撤回后 `approval_status` 复位为 `withdrawn`，与 `purchase_order` 一致。

**验证**

- `test.py --file` 通过：`test_cpq_guards.py`(13)、`test_sales_order_guard.py`(全部通过)、`test_approval_flow.py`、`test_document_approval.py`(30)、`test_sales_quotation_actions.py`(13)、`test_sales_quotation_guard.py`(27)、`test_migrations_contracts.py`(24)、`test_schema_single_source.py`(26)、`test_schema_migration_drift.py`(4)。
- `sync_schema --check --against snapshot`：`sales_orders` 新增列/枚举与快照一致；当前仅剩另一并行会话未完成的 `attachment_extraction` schema 差异（非本轮引入）。

### 17.9 单一事实收尾（2026-12-02 追加）

**动机**：① 撤回门面按 D-SU-18 写 `withdrawn`，但报价 `approval_status` 只有四态，撤回会被 CHECK 拒绝；② 审批状态字面量在 10+ 模块各自定义，口径可漂移；③ 订单「确认需审批通过」闸门只在 bo_api 拦截器链，manage / Excel 导入路径可绕过。

**迁移**

- `v431__quotation_approval_withdrawn.py`：重建 `sales_quotations`，`approval_status` CHECK 四态 → 五态（含 `withdrawn`），保留数据 / 索引 / 触发器；已含 `withdrawn` 时幂等跳过。回滚仅在无 `withdrawn` 数据时回退四态，避免历史数据反噬。

**单一来源**

- 新增 `meta/core/approval_status.py`：`APPROVAL_*` 五态 + `STATUS_SUBMITTED` + `APPROVAL_ACTIVE_ALLOWED`，仅字面量与放行集合。
- 报价 / 采购 / 合同的拦截器与守卫、`approval_flow`、`document_approval_gate`、`transfer_order_service` 改为从该模块导入（变量名不变），私有常量定义清零。

**跨通道闸门**

- `domain_rules.sales_order_approval_errors`：`非 confirmed → confirmed` 要求 `approval_status ∈ APPROVAL_ACTIVE_ALLOWED`，`rule=ORDER_APPROVAL_REQUIRED`；创建即 `confirmed` 与「已是 confirmed 的更新」不拦。由 `manage_service` 的 create/update 调用，覆盖 Excel / 批量写入。
- `sales_order_guard_service` 同一判据改用 `APPROVAL_ACTIVE_ALLOWED`，两条路径共享一个集合。

**验证**

- `test.py --file` 通过：`test_cpq_guards.py`(16，新增订单确认闸门 3 例)、`test_sales_order_guard.py`(116)、`test_approval_flow.py`、`test_document_approval.py`、`test_sales_quotation_actions.py`、`test_sales_quotation_guard.py`(27)、`test_migrations_contracts.py`(26，新增 v431 迁移/回滚 2 例)、`test_schema_single_source.py`(26)、`test_schema_migration_drift.py`(4)、`test_sales_contract_guard.py`(39)、`test_purchase_contract_guard.py`(54)、`test_purchase_order_guard.py`(37)、`test_transfer_order_service.py`。
- v427 / v428 / v429 / v431 仍未在任何本地 / 共享 DB 实际执行；待确认后按迁移 CLI 执行，远端推送另行确认。