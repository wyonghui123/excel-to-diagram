# Oracle Fusion 税务模块研究（ERP Tax / Financials）

> 研究日期：2026-12-19
> 研究对象：Oracle Fusion Cloud ERP / Financials 中的 **Oracle Fusion Tax**（交易税 + 预扣税），并在文末辨析同名易混产品 **Oracle Fusion Cloud EPM Tax Reporting**（企业所得税计提/CbCR/Pillar Two）。
> 资料基础：Oracle 官方 25B–26C 文档、Oracle 产品页及公开合作伙伴资料，以 Oracle 官方文档为主。

---

## 0. 结论先行

1. **Oracle Fusion Tax 不是一个独立“报税产品”，而是 Oracle Fusion Cloud Financials/ERP 的统一税务引擎与税务数据中枢**：官方定义是“管理交易税与预扣税要求的单点方案”，通过一个应用接口为所有 Fusion 业务流提供税务服务，并作为第三方税务产品/服务的单一集成点 [cite:1][cite:2][cite:16]。
2. **配置模型分层清晰**：基础配置 = 税制（Regime）→ 税（Tax）→ 税收辖区（Jurisdiction）→ 税状态（Status）→ 税率（Rate）；高级配置 = 税收地理/税区、财政分类、税收规则（Rule）、确定因子集/条件集、税基/计算/回收公式、报表类型与代码（Reporting Types & Codes）[cite:1][cite:2][cite:4][cite:8]。
3. **税确定（Tax Determination）是 9 步流水线 + “规则优先、默认兜底”**：识别税制与候选税 → 供应地/辖区 → 适用性 → 税务登记 → 税状态 → 税率 → 税基 → 税额计算 → 进项税回收；支持简单默认配置到复杂规则配置，支持复合税、按数量/金额区间税率、产品/客户例外与豁免、自评税等 [cite:3][cite:7][cite:9]。
4. **多法人/多业务单元共享与覆盖机制成熟**：配置所有者可为全局、法人、业务单元或“父法人”，通过 4 种内容订阅模式（全局共享、完全自有、全局+当事方覆盖、父法人+覆盖）实现“一套主数据、按主体差异覆盖、按生效日期切换”；业务单元可继承关联法人的税务配置 [cite:4][cite:5]。
5. **交易税与预扣税共用同一套税制框架**：复杂预扣税用 Oracle Fusion Tax 建模；Payables 侧提供预扣税计算点（发票验证/付款）、WHT 分类、税局供应商、WHT 证书/例外、自动生成负税额 WHT 发票行、WHT 报表；国家本地化还提供如泰国 WHT Certificate 报表（按 PND 类型/收入类型）[cite:1][cite:11][cite:19]。
6. **进项税回收（Tax Recovery）支持全额/部分/不可回收**：按 primary/secondary recovery types、回收率（规则→税率关联回收率→默认回收率）在行/分配层拆分可回收与不可回收税额，并影响税额、分配与含税性；可回收税率可按“预期用途”等因子用规则确定 [cite:6]。
7. **税务报表与申报数据（Tax Reporting）是强项，但“最终申报/电子发票”更多依赖本地化或伙伴**：Tax Reporting Ledger 从 AP、AR、Tax Repository 抽取数据，支持 Ledger/法人/税务登记号三级、多币种、税点日/会计日/交易日期、税登记簿、Reporting Types/Codes；选择→预报表→最终报表→锁期，期后调整在下期作更正 [cite:9][cite:10][cite:12][cite:13]。核心引擎本身不包办全球各国电子发票/CTC 申报，需本地化或合作方（如 Vertex、Thomson Reuters ONESOURCE 等）[cite:14][cite:15][cite:19][cite:20]。
8. **最强的工程亮点是 Tax Simulator**：可对采购/销售/应收交易做不影响生产数据的模拟计算，并展示税确定每一步、规则求值顺序、成功/失败/未求值规则、确定因子集/条件集、舍入规则等，用于配置验证和线上问题定位；限制是 Payables 回收不可模拟、不测试取消/删除/冲销等应用动作和用户控制项 [cite:14][cite:15]。
9. **不要混淆 Oracle Fusion Cloud EPM Tax Reporting**：EPM Tax Reporting 面向企业所得税计提/递延税/有效税率/CbCR/OECD Pillar Two，属于 EPM 而不是 ERP 交易税引擎 [cite:21][cite:22][cite:23]。
10. **对自研/集成平台的启示**：Fusion 的“多主体配置所有权 + 生效日期覆盖 + 规则可解释性 + 模拟器 + 税务数据仓/锁期更正”值得直接借鉴；税务引擎应与单据流（PO/GR/AP/AR）深度集成，但保留完整计算快照和审计追踪。

---

## 1. 定位、边界与产品辨析

### 1.1 Oracle Fusion Tax（ERP/Financials）的官方定位

Oracle 文档对 Oracle Fusion Tax 的定义要点 [cite:1][cite:2][cite:16]：

- 提供管理 **交易税（transaction tax）与预扣税（withholding tax）** 的统一单点方案；
- 通过 **一个应用接口** 为所有 Oracle Fusion 应用业务流提供统一税务服务；
- 提供 **单一集成点** 对接第三方税务产品/服务；
- 支持配置并扩展 **国家/地区特定税务内容**；
- 对人工干预与更新提供控制（control over manual intervention and update）；
- 建模简单或复杂的国家/地区税法，覆盖 AP/AR/PO/Intercompany/Expenses 等业务流。

> 命名提示：Oracle 官方文档通常使用 **Oracle Fusion Tax**；在 ERP 功能域中常被市场/实施方称为 **Tax Management**；在 Oracle Financials 文档体系中直接归入 **Tax** 章节。它属于 Oracle Fusion Cloud Financials/ERP 能力域，不是单独与 ERP 松耦合的外挂税务软件 [cite:1][cite:2]。

### 1.2 能力边界

| 能力 | 属于 Fusion Tax 核心？ | 说明 |
|---|---|---|
| 交易税配置、税确定、计算 | 是 | 税制/税/辖区/状态/税率/规则/公式/例外/豁免等 [cite:1][cite:2] |
| 预扣税配置与计算 | 是（复杂场景用 Fusion Tax；基础场景 Payables 也可） | Payables 提供 WHT 选项/分类/证书/税局供应商等 [cite:11] |
| 进项税回收与税务分配 | 是 | 回收率、回收类型、可回收/不可回收分配 [cite:6] |
| 交易税数据仓与税务报表数据 | 是 | Tax Repository、Tax Reporting Ledger、预报表/最终报表 [cite:12][cite:13] |
| 全球各国税务申报/签名级税表 | 否（通常需伙伴/本地化） | 伙伴可提供 signature-ready returns、代报/代缴 [cite:18] |
| 全球电子发票/CTC 实时报送 | 否（通常需本地化/伙伴） | 依国家法规与本地化/伙伴能力而定 [cite:18][cite:20][cite:25] |
| 企业税计提/递延税/CbCR/Pillar Two | 否 | 属于 **Oracle Fusion Cloud EPM Tax Reporting** [cite:21][cite:22] |

### 1.3 与 Oracle Fusion Cloud EPM Tax Reporting 的辨析

| 维度 | Oracle Fusion Tax（ERP/Financials） | Oracle Fusion Cloud EPM Tax Reporting |
|---|---|---|
| 面向税种 | 间接税为主：VAT/GST/Sales & Use Tax/预扣税等交易税 | 企业所得税：税计提、递延税、有效税率、CbCR、Pillar Two |
| 典型用户 | 财务/税务运营、AP/AR/采购/税务共享中心 | 集团税务/税务会计/合并报表团队 |
| 输出 | 交易税行、税基/税额、回收分配、税务登记簿、税表数据 | 税计提、会计税务分录、披露、CbCR 模板、Pillar Two 计算 |
| 与业务单据关系 | 实时嵌入交易流程（订单、发票、付款等） | 从总账/合并/ERP/HR 等抽取财务与税务数据，按税期/年计算 [cite:21] |
| 产品归属 | Oracle Fusion Cloud ERP / Financials | Oracle Fusion Cloud EPM [cite:22] |

---

## 2. 能力地图总览

| 能力域 | 核心能力 | 关键对象/机制 | 参考 |
|---|---|---|---|
| 基础税配置 | 税制、税、辖区、税状态、税率 | Tax Regime / Tax / Tax Jurisdiction / Tax Status / Tax Rate | [cite:1][cite:2] |
| 高级配置 | 税区、财政分类、税率表、规则、公式、报表类型与代码 | Tax Zone、Fiscal Classification、VeT/Determining Factor Set、Condition Set、Tax Rule、Tax Formula、Reporting Type & Code | [cite:4][cite:8][cite:9] |
| 主体与配置共享 | 全局/法人/业务单元/父法人配置所有权；4 种订阅模式；覆盖与生效日期 | Configuration Owner、Tax Content Subscription、Configuration Owner Tax Options、Party Tax Profile | [cite:4][cite:5] |
| 交易税确定 | 9 步确定流程；规则优先/默认兜底；直接税率规则；来源/目的地/登记/商品/客户等驱动 | Tax Determination、Tax Rules、Place of Supply、Tax Applicability | [cite:3][cite:7][cite:9] |
| 客户/供应商税属性 | 税登记、豁免、财政分类、报表代码、配置选项 | Party Tax Profile、Tax Registration、Tax Exemption | [cite:5][cite:1] |
| 预扣税 | 计算点、WHT 分类/代码、税局供应商、WHT 证书/例外、WHT 发票、报表 | Withholding Tax Options/Code/Classification/Certificate | [cite:11][cite:19] |
| 进项税回收 | 全额/部分/不可回收；主/次回收类型；按分配层拆分 | Tax Recovery Rate、Recovery Type、Recoverable/Nonrecoverable Distribution | [cite:6] |
| 税务会计 | 税负债科目、税务分配、子分类账税行 | Tax Accounts、Tax Lines、Subledger Accounting | [cite:1][cite:2] |
| 报表与合规数据 | 税务数据仓、报表分类账、三级报表、锁期与更正、税登记簿 | Tax Repository、Tax Reporting Ledger、Tax Reporting Entity/Calendar | [cite:10][cite:12][cite:13] |
| 测试与诊断 | 无生产数据模拟、规则求值追踪、问题定位 | Tax Simulator | [cite:14][cite:15] |
| 生态集成 | 伙伴内容、伙伴计算、伙伴申报；本地化/电子发票 | Tax Partner Content/Calculation/Reporting、Import Tax Configuration Content | [cite:18][cite:17][cite:20] |

---

## 3. 核心配置对象详解

### 3.1 基础税配置（Foundation Tax Configuration）

官方将基础配置的核心组件列为：**Tax Regimes、Taxes、Tax Jurisdictions、Tax Statuses、Tax Rates** [cite:1]。

| 对象 | 作用 | 关键点 |
|---|---|---|
| **Tax Regime（税制）** | 税制顶层容器，通常按国家/地区/税区组织；承载同一税制下的配置共享 | 可在法人/业务单元间共享内容；启用伙伴集成；关联财政分类；定义报表类型与代码；通过功能/特性影响设置任务清单 [cite:1][cite:4] |
| **Tax（税）** | 具体税种（如 VAT、GST、销售税、预扣税等） | 隶属税制；承载控制项与默认值、适用性规则、客户豁免、税务科目、伙伴集成；可复制已有税来共享登记与辖区 [cite:1][cite:4] |
| **Tax Jurisdiction（税收辖区）** | 按地理位置确定的征税区域 | 与供应地（Place of Supply）结果关联；无对应辖区则候选税不适用 [cite:3]；与税率关联 [cite:3][cite:10] |
| **Tax Status（税状态）** | 每个适用税的税务状态（如应税/免税/零税率/不征税等，具体由配置决定） | 税状态决定默认税率/规则；无法确定税状态时 Tax 报错 [cite:3] |
| **Tax Rate（税率）** | 税状态下的具体税率/税额规则 | 支持比例税率、按数量单位税额；可按辖区/无辖区匹配；可关联回收率；受例外/豁免调整；有生效日期与控制项 [cite:3][cite:6][cite:9] |
| **Tax Recovery Rate（回收率）** | 进项税可回收比例 | 可按主/次回收类型定义；可关联税率或作为税的默认；可用规则按预期用途等确定 [cite:6] |

### 3.2 高级配置对象

| 对象 | 作用 | 与计算/报表的关系 |
|---|---|---|
| **Tax Geography / Tax Zone** | 管理税务地理与税区；税区可把共享同一税务要求的地区分组 | 用于税制/规则匹配，也支持跨国经济区等特殊区域建模；税区可选 [cite:1][cite:7] |
| **Fiscal Classification（财政分类）** | 对商品/服务/单据/交易/用户自定义分类（如产品类别、文档类型、预期用途等） | 作为税规则确定因子、例外/豁免/回收率判定依据，也可承担报表代码用途 [cite:5][cite:8] |
| **Tax Determining Factor Set** | 一组用于税务判定的因子（驱动因子） | 因子大致分为 party、product、process、place 四类；是条件集和规则的基础 [cite:8][cite:9] |
| **Tax Condition Set** | 对确定因子的条件组合（值/范围） | 被税规则引用，决定规则是否命中 [cite:8][cite:9] |
| **Tax Rule（税务规则）** | 按规则类型定义的判定逻辑，如确定供应地、适用性、登记、状态、税率、税基、计算、回收率等 | 按优先级依次求值，命中即停；全部不命中用默认值；支持直接税率规则（Direct Tax Rate Determination） [cite:3][cite:7][cite:9] |
| **Tax Formula（税务公式）** | 定义税基/计算逻辑 | 支持复合税：税基可含另一税，税额可加减另一税；支持数量/金额等 [cite:3][cite:9] |
| **Reporting Type & Code** | 为交易税行打附加报表标签（日期、数值、文本、布尔等） | **不影响税额计算**；供税表分组/筛选（如自开票、免税等）；可关联到税、辖区、税率、税状态、党方档案、财政分类、规则结果等 [cite:8] |
| **Tax Accounts / Tax Liability Accounts** | 税负债/税务会计科目配置 | 在税层配置后可向子辖区/税率继承；进入子分类账与总账 [cite:1] |

### 3.3 Party Tax Profile（当事方税档案）

税档案是“某当事方交易税活动的信息体”，可包含：主信息与默认信息、税务登记、税务豁免、当事方财政分类、税务报表代码、配置选项、服务订阅 [cite:5]。

| 当事方类型 | 说明 |
|---|---|
| **First Parties（第一方）** | 法人（Legal Entity）、法律报告单位（Legal Reporting Unit）、业务单元（Business Unit）。法人税档案通常随法人创建自动建立；LRU 可维护税登记与 VAT/全球税务报告信息；BU 可继承法人配置或维护自己的配置 [cite:5] |
| **Third Parties（第三方）** | 客户、供应商及其站点；维护默认信息、税务登记、财政分类、报表代码；客户/客户站点可设税务豁免；银行作为第三方仅只读（维护银行记录即可）；第三方没有税档案仍可计算税（用默认规则/配置） [cite:5] |
| **Tax Authorities（税务机关）** | 通过 Legal Authorities 设置；标识为 collecting authority（征管/缴款）和/或 reporting authority（接收申报），也可作为 issuing authority 出现在 LOV [cite:5] |

---

## 4. 配置所有权、内容订阅与共享机制

### 4.1 配置所有者（Tax Configuration Owner）

配置所有者是拥有税务配置数据的业务单元、法人或 **全局配置所有者**；全局配置所有者是抽象所有者，用于定义可被任何业务单元/第一方法人共享的内容。还可将某个第一方法人标识为 **Parent First-Party Organization（父法人）**，由该法人拥有配置并共享给其他法人/业务单元 [cite:4]。

### 4.2 内容订阅（Tax Content Subscription）四种模式

| 订阅模式 | 交易时使用的配置 | 说明 |
|---|---|---|
| **Common configuration（全局共享）** | 全局配置所有者拥有的内容 | 适合集团统一税制、集中维护 |
| **Party-specific configuration（主体自有）** | 该法人/业务单元自己拥有的内容 | 完全独立维护 |
| **Common configuration with party overrides（全局+主体覆盖）** | 优先用主体自有内容，缺省用全局内容 | 允许在税、税状态、税率、回收率、税规则上覆盖；规则通过更高优先级的主体特定规则间接覆盖 [cite:4] |
| **Parent first-party organization with party overrides（父法人+主体覆盖）** | 优先用主体自有内容，缺省用父法人内容 | 与上一种类似，只是共享源从全局所有者变为指定父法人 [cite:4] |

补充机制 [cite:4]：

- 配置选项在创建税制或第一方税档案时设置；可按生效起止日期决定交易日期适用哪套配置；
- 业务单元可启用“使用关联法人的订阅/配置”，启用日期成为比较交易日期用的起点；
- 可通过“从现有税复制税”共享税务登记与税收辖区；
- 产品例外（Product Exceptions）可用的订阅选项受主内容订阅模式约束（如全局共享则例外也只能用全局定义）。

### 4.3 Configuration Owner Tax Options / Application Tax Options

官方文档在配置层还提供面向应用事件类的默认税务设置，例如 [cite:7]：

- **Allow tax applicability**：控制某事件类是否允许计算税，可在第三方/供应商站点税档案或同时作为供应商的客户上设置；
- **Perform additional applicability for imported documents**：对 Payables 导入单据是否补跑适用性判断以识别缺失税，缺失税在适用自评时标记为 Self-Assessed；
- 其他事件类默认税设置/应用税选项由 Configuration Owner Tax Options / Application Tax Options 管理。

---

## 5. 交易税确定与计算流程（Tax Determination）

### 5.1 九步确定流水线

Oracle 官方将税确定拆为以下步骤 [cite:3]：

| 步骤 | 处理内容 | 关键规则/配置 |
|---|---|---|
| 1. **Determine Applicable Tax Regimes and Candidate Taxes** | 识别交易第一方（BU/法人及配置所有者），按地理/税区与配置订阅确定候选税制与候选税 | TAXREGIME / STCC / 用户自定义税制确定集 / 第三方集成；候选税受 4 种订阅模式约束 [cite:3] |
| 2. **Determine Place of Supply and Tax Jurisdiction** | 确定供应地和对应税收辖区 | 默认供应地或 Place of Supply 规则；找不到辖区则候选税不适用被移除 [cite:3][cite:7] |
| 3. **Determine Tax Applicability** | 判断候选税是否适用 | Direct Rate Rules 优先；否则 Tax Applicability 规则/默认；不适用不生成税行；免税/特殊税率仍生成税行供报表 [cite:3][cite:7] |
| 4. **Determine Tax Registration** | 确定交易用哪一方的税务登记及登记号 | 可用 Determine Tax Registration 规则或默认；例如采购供应商未登记时可能取 bill-to 方登记 [cite:3] |
| 5. **Determine Tax Status** | 确定适用税的税状态 | 规则或默认；找不到税状态报错 [cite:3] |
| 6. **Determine Tax Rate** | 确定税率代码与税率 | 先按 rate code + 辖区找，再按无辖区找；可被例外税率/豁免调整；支持按金额/数量 [cite:3] |
| 7. **Determine Taxable Basis** | 计算税基 | 金额或数量基础；可用 Taxable Basis Formula 处理“税基含另一税/基于另一税税额”等复合税/复合计税 [cite:3][cite:9] |
| 8. **Determine Tax Calculation** | 计算税额 | 税率 × 税基；可用 Tax Calculation Formula 做加减其他税；模拟器展示舍入规则/舍入层级/最小记账单位/税额精度 [cite:3][cite:15] |
| 9. **Determine Tax Recovery** | 采购到应付交易的可回收/不可回收税拆分 | 主/次回收类型；回收率规则/税率关联/默认；按项目分配层拆分；差额为不可回收 [cite:6] |

### 5.2 简单税制 vs 复杂税制

官方将配置复杂度分为三类 [cite:3]：

- **无需税规则**：默认税状态/税率/回收率即可；税率差异可通过产品例外（商品类）、所属辖区（地点）、客户/供应商豁免（当事方）实现；
- **简单税规则税制**：税率基本统一，但有少量可识别例外（如仅针对某些当事方或简单组合），用少量规则（如供应地、税务登记）配合默认值；
- **复杂税制**：适用性和税率取决于来源地/目的地、登记状态、服务、多因子组合，甚至一税税基/税额依赖另一税，需要为各步骤配置规则。

### 5.3 规则优先级与直接税率规则

- 税规则按规则类型组织，每个规则类型对应确定流程的一步；税确定按优先级求值，命中第一条即采用其结果，否则继续下一条，全部不命中使用默认值 [cite:3][cite:6][cite:9]。
- **Direct Tax Rate Determination**：如果不需要分别配置适用性、税状态、税率规则，可用直接税率规则/基于科目的直接税率规则一次确定适用性、状态和税率；命中后不再走普通适用性规则，不命中则继续普通流程 [cite:7]。
- **Tax Applicability vs Exempt**：判定“不适用”时不生成税行；判定“免税/特殊税率”时仍生成税行用于申报报表 [cite:7]。

### 5.4 支持复杂场景的典型能力

- 复合税（Compounded Tax）、基于产品的税率、基于数量的税率、按金额区间/税率表（Rate Schedules）、当事方豁免 [cite:1][cite:9]；
- 税务例外（Tax Exceptions）与税收豁免（Tax Exemptions）：例外可按税/税状态/税率/辖区/库存组织/库存项目等粒度配置，税确定时按最具体层级生效 [cite:2][cite:9]；豁免在客户或客户站点层维护，可减少或增加适用税率 [cite:1][cite:5]；
- 税务模拟器（Tax Simulator）：在不创建生产数据的前提下模拟 AP/PO/AR 交易，查看每行税行、税规则是否命中、由规则还是默认决定、规则求值顺序与成功/失败/未求值信息、确定因子集/条件集、舍入信息；也可用于排查“为什么某税没算/某例外没生效” [cite:14][cite:15]。
- 模拟器限制：Payables 税回收不可模拟；取消/删除/冲销等应用动作不测试；用户控制设置（税档案选项、手工税行、豁免覆盖控制）不测试/不验证 [cite:14]。

---

## 6. 预扣税（Withholding Tax）能力

### 6.1 与 Oracle Fusion Tax 的关系

- Oracle Fusion Tax 的定位同时覆盖 **transaction tax 与 withholding tax** [cite:1][cite:2]；
- 官方文档说明：基础/多数国家预扣税可用 **Payables withholding tax setup** 满足；更复杂预扣税要求使用 **Oracle Fusion Tax**（共享公司/法人/业务单元税配置、多级税、规则默认等）[cite:1]。

### 6.2 Payables 侧标准预扣税设置

官方步骤要点 [cite:11]：

1. 在 **Manage Tax Reporting and Withholding Tax Options** 启用 Apply Withholding 并设置其他 WHT 选项；
2. 为每个税务机关（Tax Authority）创建供应商，供应商类型为 **Tax Authority**；
3. 创建 **Withholding Tax Codes**；
4. 创建 **Withholding Tax Classifications**；
5. 在供应商上维护预扣税明细；
6. 定义 **Withholding Tax Certificates** 处理税率例外。

### 6.3 自动预扣税与计算点

- **计算点（Calculation Point）**：
  - 发票验证（invoice validation）时预扣 → 按发票金额计算；
  - 付款（payment）时预扣 → 按付款金额计算 [cite:11]。
- **自动预扣**：在发票行上分配预扣税分类（可接受默认或改选分类）；Oracle Fusion Tax 会创建一条或多条 **WHT 类型发票行**（例如 100 USD 发票预扣 20 USD → 生成 -20 USD 的 WHT 发票行），更新发票已预扣金额与分期未付金额 [cite:11]。
- 注意限制：自动预扣税只计算一次；对某税已手工录入 WHT 行后不再自动计算该税；若在付款时预扣但采用手工付款/退款，也不会自动计算 [cite:11]。
- **预扣税发票（Withholding Invoices）**：可自动或手工创建，用于向税局缴纳代扣税；可设置 Tax Invoice Creation Point（发票验证时或付款时）自动创建 [cite:11]。
- **报表**：按发票/付款/供应商的 WHT 报表、按税务机关的 Payables WHT 报表、Payables Withholding Tax Letter [cite:11]。
- **国家本地化**：如泰国提供 Withholding Tax Certificate Report，需启用 Thailand Regional Localization 功能、配置 PND Type（P.N.D.1/2 等）和 Revenue Type，并设置 WHT Regime/Jurisdiction/Status/Rate 等 [cite:19]。

---

## 7. 进项税回收（Tax Recovery）与税务分配

- **适用场景**：登记企业对采购支付税额的全部/部分回收，用于抵销销项税；如英国制造企业 normal VAT 100% 可回收，而仅做免税供应的金融机构采购 VAT 回收率为 0% [cite:6]。
- **回收类型**：税定义中可设 1 个或 2 个回收类型（primary / secondary，如加拿大某些情形可有多种回收）[cite:6]。
- **确定顺序**：
  1. 按 `Determine Recovery Rate` 规则（如按预期用途/用途分类）求回收率；
  2. 规则无法确定 → 使用与税行税率关联的回收率；
  3. 仍无 → 使用回收类型+税的默认回收率，再退回税的默认回收率 [cite:6]。
- **计算与分配**：
  - 税先在交易行层确定，但回收在 **项目分配层** 计算；
  - 先按项目分配税额，再按回收类型/回收率生成可回收税分配；
  - 可回收金额与分摊税额的差额生成 **不可回收税分配**；若未定义 primary 回收类型，则全部分配额为不可回收 [cite:6]。
- **影响**：回收过程影响分配层金额、税额与含税性（inclusiveness），可回收/不可回收信息可在发票分配层查看；采购税分配可审查/按权限更新回收率 [cite:2][cite:6]。
- 与会计关系：税回收结果与税科目/税务分配共同进入子分类账会计并影响后续报表（Tax Register / Nonrecoverable Tax Register）[cite:1][cite:6][cite:13]。

---

## 8. 税务报表、锁期与合规数据链

### 8.1 Tax Repository 与 Tax Reporting Ledger

- **Tax Repository（税务数据仓）**：税配置与交易税信息在报表中的数据基础；导入的税务交易也进入 Tax Repository 参与报表 [cite:8][cite:12]。
- **Tax Reporting Ledger**：单一解决方案，用于从以下来源抽取交易税与会计明细 [cite:12]：
  - **Oracle Fusion Receivables**（销项税：发票/贷项/借项、行/税/发票调整、付款应用递延税、已赚/未赚折扣、财务费用、杂项收款/付款等）；
  - **Oracle Fusion Payables**（进项税：发票/贷项、预付款等）；
  - **Oracle Fusion Tax Repository**（导入的税务交易等）。
- 报表提交流程：业务报表调用 Tax Reporting Ledger → 数据准备（生成 XML 提取与数据模型）→ 数据展现（BI Publisher/Analytics Publisher 模板）[cite:12]。

### 8.2 三级报表与维度

官方 Transaction Tax Report Features [cite:13]：

| 能力 | 说明 |
|---|---|
| **报表层级** | Ledger / Legal Entity / Tax Registration Number 三级；对外申报通常按法人或税务登记号，按 TRN 可跨业务单元看同法人所有可申报活动 |
| **报表币种** | 支持 reporting currency，满足主账套、次级账套、报告账套多币种 |
| **报表日期范围** | 按 Tax Point Date（税负发生日，用于申报）、Accounting Date（会计分录日，与总账对账）、Transaction Date（交易日期，与子分类账对账） |
| **Reporting Types & Codes** | 给交易税行打标签，支持按子集出表（如只列自开票）；不影响税额计算 [cite:8] |
| **Tax Registers** | 支持 Tax Register（税务登记簿）与 Nonrecoverable Tax Register（不可回收税登记簿）；另有 Interim Tax Register 等 [cite:13] |
| **国别模板** | 如意大利 VAT registers、西班牙 VAT journals 有预置报表；其他国家可用 global tax report processing + 税务数据模型/报表模板构建 [cite:13][cite:24] |

### 8.3 税务报告实体、选择与最终申报流程

- **Tax Reporting Entity**：由 tax registration number + tax regime + tax calendar 唯一确定；按 TRN 设置税日历、阈值、VAT registers 等 [cite:10]。
- **Tax Reporting Selection Process**：按 reporting level（ledger/legal entity/TRN）、TRN、source（input/output/both）选择并标记可申报交易；只有已入账（accounted）交易可被标记；生成 tax reporting identifier；更正/倒冲交易只有在所属前一期最终申报后，才会被后续期间选择流程纳入（在下期作为更正）[cite:10][cite:13]。
- **预报表（Preliminary）**：税期未最终申报前可多次运行，用于核对/更正数据；
- **最终报表流程（Tax Final Reporting Process）**：标记交易为 finally reported，防止重复申报并关闭税务报告期；最终申报期关闭后不能再跑该期选择流程；之后发生的交易税变更在下期作为 corrections 报告；最终报表可多次重印（按 reporting identifier、税日历期间、报表名检索）[cite:10]。
- 另外 Using Tax 文档还包含 **External Taxable Transactions** 与 **Transaction Tax Reports / Prepare Transaction Tax Reports** 操作章节，覆盖外部/导入应税交易与报表准备流程 [cite:2]。

---

## 9. 外部税务合作伙伴与生态集成

### 9.1 三类合作能力（可独立或组合）

Oracle 官方将外部税务伙伴能力分为 [cite:18]：

| 合作类型 | 能力 | 说明 |
|---|---|---|
| **Tax Partner Content（内容）** | 地理、税收辖区、税率、商品/服务可税性规则 | 法规变化时周期性更新 |
| **Tax Partner Calculation（计算）** | Oracle ERP 与伙伴税务云 Cloud-to-Cloud 集成计算交易税 | ERP 侧无需安装税务软件/集成组件；数据流简化 |
| **Tax Partner Reporting（申报）** | 签名级税表（signature-ready returns）、自动申报/缴款管理 | 伙伴可管理从税表生成到缴款的全流程 |

官方列出的三种落地组合 [cite:18]：

1. 伙伴内容 + Oracle Fusion Tax 计算；
2. 伙伴内容 + 伙伴报表（BI Publisher 提取）+ Oracle Fusion Tax 计算；
3. 伙伴内容 + 伙伴报表（伙伴 Tax Repository）+ 伙伴计算应用。

### 9.2 内容上传与全球扩展

- **Import Tax Configuration Content / Tax Configuration Content Upload Program**：用税务伙伴数据文件批量填充美国销售与使用税（州/县/市税率 + 州/县/市/邮编地理组合），支持增量更新；创建税、税状态、辖区、税率并加载 TCA 地理层级 [cite:17]。
- 该上传程序地理范围**仅限美国**；若要上传全球税务内容，可使用 **Tax Rapid Implementation spreadsheets**（更灵活，支持全球内容）[cite:17]。
- 其他伙伴（如 Thomson Reuters ONESOURCE Integration for Oracle Fusion Tax、Vertex）提供全球间接税确定/内容/申报集成，ONESOURCE 公开资料称覆盖 190+ 国家/地区月度税率与规则更新、实时调用与报表合规 [cite:26][cite:27]。
- 具体可用伙伴、国家覆盖、是否嵌入/云间集成、额外许可与实施前提需按项目向 Oracle/伙伴确认 [cite:18][cite:17]。

### 9.3 本地化与电子发票/税务合规

- Fusion ERP 在部分国家有本地化报表与功能：如巴西 26B 提供 **Fiscal Document Generation Update for Brazilian VAT Reform**，按 2026 巴西 VAT 改革生成附加 XML 属性，并可由税局/伙伴计算引擎校验后送审 [cite:20]；
- 中国 **Golden Tax Adaptor** 提供 Receivables 与 Aisino 金税 VAT 打印系统集成，管理应收交易到 VAT 发票的转换 [cite:25]；
- 总体判断：Fusion Tax 核心擅长“算税、记账、报表数据与锁期”，但**全球电子发票/CTC/实时税务报告**通常依赖国家级本地化包、伙伴或扩展集成，不能默认开箱即用覆盖所有国家。

---

## 10. Oracle Fusion Cloud EPM Tax Reporting（易混产品）

### 10.1 定位与核心能力

Oracle Fusion Cloud EPM Tax Reporting 是 EPM 平台上的企业税解决方案，用于跨国公司按 US GAAP / IFRS / 法定口径进行税务报告与税计提 [cite:21][cite:22]。官方能力包括：

- **Tax Provision（税计提）**：直接从总账/财务合并系统取数；从最低法人层级到合并税务披露计算税计提，自动生成税务日记账分录；支持 US GAAP 与 IFRS；可与税务合规软件互相导入退税明细/导出税计提与试算平衡 [cite:21]。
- **Country-by-Country Reporting（CbCR）**：从 ERP/合并系统自动填充 CbCR 模板，追溯到源财务数据；预置 KPI（如人均收入、ROE 等审计红旗）；通过 Narrative Reporting 支持全球协作 [cite:21]。
- **税务流程自动化**：税 schedule 自动化数据收集/计算/分析（税计提、合规、R&D 抵免、不确定税务头寸等）；税务日历、任务/工作流、仪表盘跟踪 [cite:21]。
- **OECD Pillar Two（全球最低税）**：GloBE 规则、covered tax、有效税率（ETR）调节、补足税（top-up tax）计算与税负确定；从 ERP、子分类账、合并、HR、税计提、CbCR 等多源自动收集数据；跨企业协作（Task Manager）；支持复制数据做预测/情景建模 [cite:21]。
- **数据与集成**：与 ERP/合并/税务合规软件集成；可作为税务部门的 single book of record，同时连接财务与税务流程 [cite:21][cite:22]。

### 10.2 与 ERP Fusion Tax 的协同关系

| 场景 | 使用产品 |
|---|---|
| 计算每笔采购/销售/预扣税、生成税行、税务分配、税登记簿/税表数据 | ERP Oracle Fusion Tax |
| 期末/年度企业所得税计提、递延税、有效税率、CbCR、Pillar Two | EPM Tax Reporting |
| 间接税合规申报 | Fusion Tax 报表 + 本地化/伙伴 |
| 企业税合规软件数据交换 | EPM Tax Reporting 与合规软件导入导出 [cite:21] |

> 注意：两者属于不同产品域（ERP vs EPM），许可、实施与数据集成需单独评估；本报告不假设购买 ERP 即包含 EPM Tax Reporting。

---

## 11. 优势、局限与实施注意

### 11.1 优势

1. **统一引擎，减少多系统口径不一致**：同一套税配置服务 AP/AR/PO/Intercompany/Expenses 等，交易税数据集中进入 Tax Repository 与 Tax Reporting Ledger [cite:1][cite:2][cite:12]。
2. **配置模型表达力强**：从“零规则默认”到“确定因子集 + 条件集 + 多规则类型”的渐进复杂度；可处理复合税、数量税、税率表、回收率、多税种叠加 [cite:3][cite:7][cite:9]。
3. **多法人/多业务单元治理完善**：全局/法人/BU/父法人所有权 + 4 种订阅 + 生效日期 + 覆盖；适合集团共享中心与本地差异并存 [cite:4][cite:5]。
4. **可解释性与可测试性强**：Tax Simulator 能展示税确定分解、每条规则的命中/未命中/未求值、确定因子/条件集与舍入规则，且不影响生产数据，排障价值高 [cite:14][cite:15]。
5. **完整“确定→计算→回收→会计→报表→锁期”闭环**：尤其预报表/最终报表/期后更正机制，适合税务合规审计与跨期管理 [cite:10][cite:13]。
6. **生态开放**：伙伴内容/计算/报表三类可独立组合；美国销售税内容可批量上传，全球内容可用 rapid implementation spreadsheets 或伙伴集成 [cite:18][cite:17]。

### 11.2 局限与实施风险

1. **配置学习曲线陡**：税制/税/辖区/状态/税率/配置所有者/订阅/税档案/规则/确定因子/条件集/公式之间耦合多，前期设计与治理成本高；规则优先级和覆盖关系需文档化与回归测试（建议用 Simulator 建用例集）。
2. **不是全球申报/电子发票全家桶**：核心提供税务数据与报表，签名级税表/申报/缴款通常依赖伙伴；电子发票/CTC 依赖国家本地化或伙伴扩展，各国覆盖差异大 [cite:18][cite:20][cite:25]。
3. **内容覆盖与更新责任需明确**：美国销售税内容可通过 Import Tax Configuration Content 批量导入；全球内容依赖 rapid implementation 或伙伴内容；需确认每个国家的税率/规则/申报模板由谁维护、更新频率与责任边界 [cite:18][cite:17]。
4. **Tax Simulator 有验证盲区**：不能模拟 Payables 税回收；不测试取消/删除/冲销等应用动作与用户控制项（税档案选项、手工税行、豁免覆盖控制）[cite:14]；这些需在测试环境用真实交易验证。
5. **预扣税自动计算的限制**：自动 WHT 只计算一次；已有手工 WHT 行后不再自动算对应税；付款时预扣遇手工付款/退款不自动计算；需流程控制与对账 [cite:11]。
6. **最终申报锁期与更正**：最终申报后该税期不能再做选择流程，后续变更只能下期更正；需与结账/税务日历协同，避免跨期错报 [cite:10]。
7. **许可与版本差异未在本研究核实**：不同版本（25B/25C/25D/26A/26B/26C/26D）、不同国家本地化、不同伙伴能力的可用性需以实际 Oracle 合同/环境/支持矩阵为准。

---

## 12. 对自研/集成平台的借鉴（建模与工程建议）

| Fusion 概念/机制 | 可借鉴设计建议 |
|---|---|
| Tax Regime → Tax → Jurisdiction → Status → Rate | 建立分层、带生效日期的税务配置主数据；所有配置版本化，交易行保存计算时配置快照 |
| Configuration Owner + 4 种 Subscription + Party Override | 支持集团/法人/业务单元多级所有权；提供“共享/自有/共享+覆盖/父级+覆盖”模式，覆盖仅限税、状态、税率、回收率、规则等明确白名单 |
| Rule Types + Priority + Default | 规则引擎按阶段（适用性/登记/状态/税率/税基/计算/回收）独立建模；每条规则有优先级、条件集、结果、启用状态与生效日期；全不命中走默认并记录原因 |
| Tax Determining Factors / Condition Sets | 将 party/product/process/place 因子标准化为可配置字段；条件集支持枚举/范围/日期/金额；避免硬编码国家逻辑 |
| Tax Simulator + Determination Trace | 提供 dry-run 接口返回完整 trace：每步入选/淘汰税、命中规则或默认、规则求值顺序、因子值、舍入与税额；作为配置回归与线上排障能力 |
| Party Tax Profile / Registration / Exemption / Exception | 客户/供应商主数据扩展税档案（TRN、分类、豁免、报表代码、配置选项），按生效日期管理；例外按最具体层级解析并记录 |
| Tax Recovery 主/次类型与分配层拆分 | 进项税回收在行/分配层实现；支持主/次回收类型与规则优先顺序；显式生成可回收/不可回收分配，供成本/税额/报表使用 |
| Withholding Tax（计算点/分类/证书/负行/发票） | 支持发票验证/付款两种计算点；以分类驱动；WHT 证书/例外；生成负税额行并更新未付/已预扣；避免重复自动计算，手工行冲突时显式提示 |
| Tax Repository + Tax Reporting Ledger + 锁期更正 | 建立税务数据仓/宽表与报表模型；支持 Ledger/法人/TRN 三级、报表币种、税点日/记账日/交易日；选择→预报表→最终报表→锁期；期后变更按更正期处理 |
| Partner Content/Calc/Reporting 三类接口 | 抽象三类适配器：内容导入、外部计算（保存外部请求/响应与外部税行快照）、报表/申报导出；明确失败重试、幂等与审计留痕 |
| 配置复杂度渐进 | 提供“默认值可算税”的轻量路径，再逐步加规则/因子；避免所有场景都强制配置复杂规则 |

---

## 13. 资料缺口与后续待核实

1. 本报告主要基于 Oracle 公开文档与产品页，未逐页精读 26C Implementing Tax PDF（约 200+ 页）的全部字段、页面与校验细节；
2. 未核实各国税务内容/本地化的逐国覆盖清单、税率更新 SLA、合作伙伴商业条款与许可（哪些功能含在标准订阅、哪些需额外购买）；
3. 未研究具体 API/OpenAPI/事件（如税计算服务、Tax Repository 表结构、导入接口字段、扩展点）；
4. 未系统研究电子发票/CTC 各国本地化（如法国 PDP、沙特 ZATCA、中国金税、巴西 NF-e）与 Fusion Tax 的完整边界，仅举例说明依赖本地化/伙伴；
5. EPM Tax Reporting 的 Pillar Two/CbCR 细节、许可与实施复杂度仅基于 Oracle 产品页/概述，未做深度实施级研究；
6. “Oracle Fusion Cloud Tax”是否为独立 SKU/市场命名未确认；Oracle 文档体系主要使用 Oracle Fusion Tax / Tax Management，采购前需与 Oracle 确认产品名与授权范围。

---

## 14. 参考来源

1. [Oracle Fusion Cloud Financials — Implementing Tax 26C (PDF)](https://docs.oracle.com/en/cloud/saas/financials/26c/faitx/implementing-tax.pdf)
2. [Oracle Fusion Cloud Financials — Using Tax 26B (PDF)](https://docs.oracle.com/en/cloud/saas/financials/26b/fautx/using-tax.pdf)
3. [Oracle Fusion Cloud Financials 25C — Tax Determination](http://docs.oracle.com/en/cloud/saas/financials/25c/fautx/tax-determination.html)
4. [Oracle Fusion Cloud Financials 24C — Tax Configuration Options](http://docs.oracle.com/en/cloud/saas/financials/24c/faitx/tax-configuration-options.html)
5. [Oracle Fusion Cloud Financials 24B — Party Tax Profiles](https://docs.oracle.com/en/cloud/saas/financials/24b/faigl/party-tax-profiles.html)
6. [Oracle Fusion Cloud Financials 25C — Tax Recovery](http://docs.oracle.com/en/cloud/saas/financials/25c/faitx/tax-recovery.html)
7. [Oracle Fusion Cloud Financials 25B — Tax Applicability Options](http://docs.oracle.com/en/cloud/saas/financials/25b/faitx/tax-applicability-options.html)
8. [Oracle Fusion Cloud Financials 25B — Tax Reporting Types and Codes](https://docs.oracle.com/en/cloud/saas/financials/25b/faitx/tax-reporting-types-and-codes.html)
9. [Oracle Fusion Applications Financials Implementation Guide — Tax Rules: Explained（规则类型、确定因子与条件集、优先级）](http://docs.oracle.com/cd/E29597_01/fusionapps.1111/e20375/F569957AN3968B.htm)
10. [Oracle Fusion Cloud Financials 25C — How Tax Reporting is Processed](http://docs.oracle.com/en/cloud/saas/financials/25c/faugf/how-tax-reporting-is-processed.html)
11. [Oracle Fusion Cloud Financials 25D — Define Payables Setup for Withholding Tax](http://docs.oracle.com/en/cloud/saas/financials/25d/fappp/define-payables-setup-for-withholding-tax.html)
12. [Oracle Fusion Cloud Financials 26C — Tax Reporting Ledger](https://docs.oracle.com/en/cloud/saas/financials/26c/faugf/tax-reporting-ledger.html)
13. [Oracle Fusion Cloud Financials 26C — Transaction Tax Report Features](https://docs.oracle.com/en/cloud/saas/financials/26c/faugf/transaction-tax-report-features.html)
14. [Oracle Fusion Cloud Financials 25D — Tax Simulator](http://docs.oracle.com/en/cloud/saas/financials/25d/faitx/tax-simulator.html)
15. [Oracle Fusion Cloud Financials 26C — Tax Determination in Tax Simulator](http://docs.oracle.com/en/cloud/saas/financials/26c/fautx/tax-determination-in-tax-simulator.html)
16. [Oracle Fusion Cloud Financials 25B — Overview of Define Tax Configuration](http://docs.oracle.com/en/cloud/saas/financials/25b/faitx/overview-of-define-tax-configuration.html)
17. [Oracle Fusion Cloud Financials 26B — Tax Configuration Content Upload Program](http://docs.oracle.com/en/cloud/saas/financials/26b/faitx/tax-configuration-content-upload-program.html)
18. [Oracle Fusion Cloud Financials 26C — Overview of External Tax Partner Integrations](http://docs.oracle.com/en/cloud/saas/financials/26c/faitx/overview-of-external-tax-partner-integrations.html)
19. [Oracle Fusion Cloud Financials 25C — Implementing Financials for Asia/Pacific (PDF，含泰国 WHT Certificate)](https://docs.oracle.com/en/cloud/saas/financials/25c/faiap/implementing-financials-for-asia-pacific.pdf)
20. [Oracle Fusion Cloud Financials 26B — Fiscal Document Generation Update for Brazilian VAT Reform](http://docs.oracle.com/en/cloud/saas/financials/26b/faufa/fiscal-document-generation-update-for-brazilian-vat-reform.html)
21. [Oracle Cloud EPM Tax Reporting 产品页](https://www.oracle.com/performance-management/tax-reporting/)
22. [Oracle Fusion Cloud EPM — Tax Reporting 概述（中文文档）](https://docs.oracle.com/cloud/help/zh_CN/tax-reporting-cloud/AGTRC/admin_overview_100x4ce19de4.htm)
23. [Tax Reporting in Oracle Cloud EPM 数据表/手册（PDF）](https://www.oracle.com/middleeast-ar/a/ocom/docs/tax-reporting-in-oracle-cloud-epm.pdf)
24. [Oracle Fusion Cloud Financials 26A — Implementing Financials for EMEA (PDF，Global Tax Reporting)](https://docs.oracle.com/en/cloud/saas/financials/26a/faigf/implementing-financials-for-emea.pdf)
25. [Oracle Fusion Cloud Financials 25D — Using Financials for Asia/Pacific (PDF，China Golden Tax Adaptor)](https://docs.oracle.com/en/cloud/saas/financials/25d/fauap/using-financials-for-asia-pacific.pdf)
26. [Thomson Reuters ONESOURCE Integration for Oracle Fusion Tax — Configuration and User Guide (PDF)](https://www.thomsonreuters.com/content/dam/helpandsupp/en-us/Topics/os-determination/files/integrations/idt-integration-oracle-fusion-tax-2500.pdf)
27. [Vertex — Accelerate tax in Oracle Cloud ERP (PDF)](https://www.vertexinc.com/sites/default/files/2025-05/202505-Data-Sheet-Oracle-Cloud-ERP_1.pdf)

