# 头部 ERP 推拉生单 / 追加来源 / 拆单分组交互研究（2026-12-22）

> 目的：为 `spec-doc-flow-reversal-return-2026-12-22.md` §11.6（S9-5 通用推拉生单/编辑调整工作台 UI）提供外部产品对照与设计校准。
> 方法：公开产品手册/官方帮助/社区资料（2026-12-22 检索），只采信可交叉验证的机制描述；不以 UI 截图或版本细节作为契约依据。

## 1. 结论摘要

| # | 行业共性做法 | 代表产品 | 对 §11.6 的结论 |
|---|---|---|---|
| 1 | 生单规则由元数据声明（源/目标单据类型、分单/汇总字段、过滤、字段映射、回写） | 金蝶 BOTP、用友 YonBIP 单据转换规则、SAP Copying Control | 与现有 `doc_flow_rule` + S9-5 元数据驱动一致，**保持** |
| 2 | 入口分推式（源→目标）+ 拉式/选单（目标→选源）+ 回写（目标→源回写数量/状态） | 金蝶下推/选单、用友推单/拉单/回写 | 推/拉/append 已覆盖；**回写只以边事实+只读投影表达**，不新增第二写路径（符合单一事实模型） |
| 3 | **覆盖式 vs 追加式选单显式区分**，且已保存单据不允许覆盖式选单 | 金蝶「选单前强制清除单据体（覆盖式）」；保存后提示不允许覆盖式选单 | §11.6.5.1 append 方向正确；补充「新建未保存态才允许覆盖重选」 |
| 4 | **再次选单受已选行/目标上下文影响**（追加过滤） | 金蝶「追加过滤」第二次选单生效，普通过滤每次生效 | 对应 §11.6.5.1 的 `already_linked` + `head_context` 服务端过滤，**强化为必选契约** |
| 5 | 分单/合并策略是规则声明：1:1、N:1、按规则分组合并，另有单据体合并策略 | 金蝶 BOTP 分单策略；用友分单字段/汇总字段 | 与 `split_key` / `merge_key` / `aggregation` 一致；前端不得自行分组 |
| 6 | 生成前统一「参数选择」（规则、单据类型、组织），批量下推按首行类型决定可选单据类型 | 金蝶业务流程运行时参数选择 | §11.6.5 第 1 步 RulePicker 承载；多规则多选按规则分批比「首行决定」更安全 |
| 7 | 部分生成/剩余量显式列示并让用户确认（backorder / 剩余数量） | NetSuite Quantity vs Remaining；Odoo 验证弹出 Create Backorder / No Backorder / Discard；D365 picking Reduce quantity + backorder 策略 | §11.6.5.2 增加「部分派生显式确认 + 剩余留未结」；「关闭剩余」归调整/关闭命令，不混入派生 |
| 8 | 单据流完成度只读回写/状态更新用于追溯，不允许手改历史流转 | SAP Document Flow update + completion rules；用友回写数量超量控制 | 由 `doc_flow_edges` + `doc_flow_metrics` 只读投影承担；UI 只展示完成度/剩余量，改量走调整 |

## 2. 产品逐项观察

### 2.1 金蝶云星空（BOTP 单据转换）

- 转换规则声明源单/目标单、单据类型映射、字段映射、**分组策略**、选单条件策略、插件策略、表单服务策略；分组策略含一对一、多对一、按规则分组合并（按分单字段值分组，每组生成一张目标单），另有单据体合并策略。
- 下推/选单运行时有「参数选择」，读取对应转换规则与目标单据类型，允许用户改选规则/类型；批量下推按第一行所属单据类型及类型映射决定可选单据类型。
- 选单可配置「选单前强制清除单据体（覆盖式）」：覆盖式选单会清空已有分录；单据已保存后不允许覆盖式选单并提示。再次选单可通过「追加过滤」基于已选行上下文过滤（普通过滤每次生效）。

**启示**：追加/覆盖是两种明确模式，不是隐式行为；保存后锁定不覆盖；追加候选条件要感知当前已选行/目标头。

### 2.2 用友 YonBIP（单据转换规则 + 业务流）

- 业务流建模支持**推单、拉单、回写**三类规则：推单从上游按规则生成下游；拉单从下游按过滤条件与转换规则选上游；回写把下游数量等回写上游用于超量控制。
- 转换规则含字段映射、数据合并、**分单规则（分单字段、汇总字段）**、过滤设置、转单画面（生成前补齐业务字段）等。

**启示**：生成前一个「转单画面」集中补齐目标字段与分单分组参数；回写数量的本质是累计量控制（对应我们的 consumed/remaining metrics），不应让目标单反向改原边。

### 2.3 SAP S/4HANA SD（Copying Control + Document Flow）

- Copying Control（VTAA/VTLA/VTFA/VTFL 等）按**抬头/行/计划行**三级分别配置数据传递例程、复制需求（copying requirement，如排除拒绝行）与开关。
- 行级 Document flow update 记录被参照数量/价值，Completion rules 据此更新前置单据完成状态（如交货完成、开票完成）。
- 参照关系是强约束：后序单据通过 reference 携带源单/源行，参考量受源单剩余量约束。

**启示**：规则需要按行/头粒度声明映射与可编辑/锁定字段（已对齐）；完成状态由累计参照量计算而非人工写字段（对应 metrics 唯一真源）。

### 2.4 Oracle NetSuite（销售订单→履约）

- 履约界面逐行显示本次 `Quantity` 与 `Remaining`，整单履约让 Quantity=Remaining，部分履约输入实发量；同一订单可拆成多张履约单（如按仓库/库位限制）。
- 剩余量保留在订单上可继续履约，多张履约单通过原订单关联追溯。

**启示**：数量列必须同时呈现「本次数量 / 未结量」，部分派生后未结量自然留在源行；拆分单之间以源行追溯关联。

### 2.5 Odoo（发货/收货 Backorder）

- 验证时若实际数量 < 需求，弹窗让用户明确选择：**Create Backorder**（剩余创建后续单）、**No Backorder**（取消剩余需求）、**Discard**（放弃本次）。
- 创建 backorder 后原单 Done、新单等待剩余量并与原单关联，讨论记录可见链接。

**启示**：用户必须显式处理「部分数量」后果，不允许静默丢弃或静默保留；关闭剩余需求是独立决策（我们归调整/关闭命令）。

### 2.6 Microsoft Dynamics 365 SCM

- 拣货清单生成可启用 `Reduce quantity`，仅为可用库存生成拣货行；不可用部分可移出订单或留待后续出库。
- 订单级 Backorder strategy 声明：允许 backorder / 最多一张 / 不允许 / 必须整单发（不完全预留不释放仓库）；减少拣货量时剩余数量可回到销售订单。

**启示**：部分生成/剩余处理是**规则级策略**而非临时 UI 行为；前端应展示规则策略并遵守后端判定。

## 3. 对 §11.6 的具体校准（建议落入 S9-5）

| 编号 | 校准点 | 落点 |
|---|---|---|
| C1 | **覆盖式仅限未保存新建态**：工作台/DetailPage 对已保存目标单只提供 append（只增不改）；新建未保存态可选「重新选单清空草稿」并二次确认 | §11.6.5.1 已保存判定；U2 |
| C2 | **append 候选强制感知上下文**：`already_linked`、`head_context`、`append` 选单条件必须服务端计算并返回 `blocked_reason`，不允许只在前端过滤 | §11.6.5.1 / §11.6.6 `sources/query` |
| C3 | **规则/单据类型选择前置**：同入口多规则在步骤 1 选择；多选跨规则按规则分批，不采用「首行决定类型」的隐式行为 | §11.6.5 第 1 步 / §11.6.5.2 |
| C4 | **部分派生显式确认**：本次数量 < 未结量时，提交摘要明确「剩余 X 留作未结（可后续再派生）」，不静默丢弃；「关闭剩余」不是派生动作，走调整/关闭命令 | §11.6.5.2 / §11.6.7 |
| C5 | **数量列固定双列**：源行表格/组卡片统一展示 `本次数量 / 未结量`，合并后目标行展示聚合数量与来源行数 | §11.6.4 SourceTable、QtyPlan |
| C6 | **完成度只读**：单据流完成度/剩余量只读展示，来自 metrics/追溯接口；不在目标单上提供“回写源单状态”按钮 | §11.6.7、U4 |
| C7 | **分组策略完全声明式**：首版沿用 `split_key/merge_key/aggregation`，不引入「首行决定/隐式按组织」类隐式分组 | 与现状一致，不改引擎 |

## 4. 参考来源

- 金蝶云产品手册：单据转换规则 https://help.open.kingdee.com/dokuwiki_std/doku.php?id=%E5%8D%95%E6%8D%AE%E8%BD%AC%E6%8D%A2%E8%A7%84%E5%88%99
- 金蝶云产品手册：业务流程运行时（选单/下推/参数选择） https://help.open.kingdee.com/dokuwiki/doku.php?do=edit&id=%E4%B8%9A%E5%8A%A1%E6%B5%81%E7%A8%8B%E8%BF%90%E8%A1%8C%E6%97%B6
- 金蝶云社区：BOTP 单据转换规则（分单策略/合并策略） https://club.kdcloud.com/knowledge/239044760198463488
- 金蝶云社区：下推的分组逻辑 https://vip.kingdee.com/article/415816218440970240
- 金蝶开发者社区：字段取值、过滤、追加过滤选项使用说明 https://developer.kingdee.com/knowledge/413347879781174784
- 金蝶云社区问答：覆盖式选单与已保存限制 https://vip.kingdee.com/topics?domainId=272103812079405056&moduleId=832318883133602304&productId=93&productLineId=40
- 用友 YonBIP 社区文档：单据转换规则档案 / 自定义流程（推单/拉单/回写） https://yonbip.diwork.com/iuap-hc-client/ucf-wh/client/index.html#/detail/XTLCZX0031?nodeId=c7c3b0c6-5bb5-4a13-ac78-2d0a2de5b82a&productline=diwork&type=&localeHelp=zh_CN
- 用友 YonBIP 社区文档：推单介绍 https://c2.yonyoucloud.com/iuap-hc-client/ucf-wh/client/index.html#/detail/YWL12?nodeId=9fbc9591-5ec3-4a78-9a66-7c2b5bdda802&productline=CommunityDoc&type=enableDoc&localeHelp=zh_CN
- 用友 YonBIP 社区：业务流常见配置（转单画面、分单规则、回写数量超量控制） https://c2.yonyoucloud.com/yonbip-ec-link/rest/pub_article/yonbip/upesn/esn/8119003/20240812/0921/f87ee33d-6146-4dae-8429-83d8abf1f818.html?language=zh_CN&tenantId=qyic8c7o
- SAP Copying Control and Document Flow https://open-exam-prep.com/study-guides/sap-s4hana-sd/sales-documents-orders/copying-control-document-flow
- SAPinsider: Copy Control Gives You Flexibility to Manage Your SD Document Flow https://sapinsider.org/copy-control-gives-you-flexibility-to-manage-your-sd-document-flow/
- Oracle NetSuite: Fulfilling Orders Individually https://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/section_4576030995.html
- Odoo 19 Docs: 多包裹发货（创建延期订单/backorder 弹窗） https://chinaodoo.com/en/documentation/zh_CN/applications/inventory_and_mrp/inventory/shipping_receiving/setup_configuration/multipack.html
- Microsoft Learn: Outbound process overview（Reduce quantity/backorder） https://learn.microsoft.com/en-nz/dynamics365/supply-chain/inventory/outbound-process
- Backorder Strategies（允许/最多一张/不允许/整单发） https://innovation-product-documentation.azurewebsites.net/BOS.html
