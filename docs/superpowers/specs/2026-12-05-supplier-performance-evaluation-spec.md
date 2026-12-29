# 通用绩效评估引擎规格草案（供应商 / 客户 / 物料）

> **版本**：v0.6 | **日期**：2026-12-06 | **状态**：草案（设计未实现；v0.6 补充阶段 1 落地评估结论）
>
> **上游研究**：本会话「供应商绩效评估模板与评分」头部产品研究（SAP Ariba / Coupa / Oracle EBS SPM / Oracle Retail / SAP S/4HANA / SAP Credit Management / Ivalua / GEP / 甄云 / 企企通 / 金蝶 / 用友 / Dynamics 365；公开资料 2026-12）
>
> **关联规格**：
> - [供应商生命周期管理规格](2026-12-05-supplier-lifecycle-spec.md)（FR-P2-01：绩效模板与评分，结果可建议 `suspend`/降级）
> - [供应商分类与品类管理规格](2026-12-05-supplier-category-spec.md)（SEG-R01~R05：分级只读投影，绩效等级只消费绩效对象结果）
> - 平台分层执行内核、规则模型（`transitions` 为状态迁移唯一真源）
>
> **范围**：通用评估机制（模板、指标、计划、取数、评分、分类、确认调整、动作适配）。
> **非目标**：指标内容本身（由各域指标库定义）、外部征信/风险雷达接入、BI 报表与 SPEND 立方体、寻源算法、评分模型自动调参。

---

## 0. 实现契约摘要（实现期只读本节）

1. **通用的是机制，不是指标内容**：一套评估内核 + 三套对象适配（供应商 / 客户 / 物料）；指标库按对象类型分开维护，不共用一张指标表的内容。
2. **九个对象**：`evaluation_template`、`evaluation_indicator`、`evaluation_plan`、`evaluation_plan_subject`、`evaluation_score`、`evaluation_result`、`evaluation_adjustment`、`evaluation_action`、`classification_scheme`。
3. **三种执行模式**：`scorecard`（供应商/客户，人工+自动混合）、`batch`（物料，全自动批算）、`hybrid`（供应商绩效：自动取数 + 人工定性）。
4. **三个适配器**：
   - `MetricProvider`：只负责取数，统一返回 `{value, as_of, source_doc, quality_flag}`；
   - `ClassificationStrategy`：`score_band` / `cumulative_share` / `matrix`，不在一张表上硬套；
   - `SubjectActionAdapter`：把评估结论落地为目标对象的业务状态/配置变更。
5. **动作适配器的边界**：可以更新目标对象的**业务状态与业务配置数据**（供应商生命周期/ASL/配额、客户信用/分层、物料 ABC/MRP 参数）；**不得**修改评估自身的规则与模板配置（指标权重、等级阈值、评分公式、模板定义）。
6. **派生值不覆盖**：评估结果、分级、建议全部是派生输出，不写回业务主表；人工调整另存 `evaluation_adjustment`（原值/调整值/原因/审批/审计/有效期）。
7. **动作必须经领域服务**：`SubjectActionAdapter` 只做编排与契约转换，实际写入调用域服务（如 `SupplierLifecycleService.suspend`），禁止裸写 SQL、禁止绕过状态机。
8. **阻断型动作与建议型动作分离**：`mode=blocking`（如信用冻结、暂停供应商）必须审批；`mode=recommend`（如降级建议、整改任务）可先建议后确认。默认不允许评分直接无审批改状态。
9. **无数据不造数**：缺失值按指标级 `missing_policy` 处理（剔除并重归一 / 记 0 / 失败 / 转人工），禁止默认填充。
10. **可复现**：每次结果保存取数快照、`as_of`、`calc_version`、模板版本；重算生成新版本，不覆盖历史。
11. **元数据驱动**：对象/字段/状态/迁移/权限/枚举在 YAML；`transitions` 是状态迁移唯一真源；动作动词登记 `_transition_actions.yaml`。
12. **与现有分级契约对齐**：绩效等级只经 `SupplierSegmentationService` 读取 `evaluation_result`，不落 `vendor_account` 列；输出带 `as_of` 与计算版本（SEG-R04 / SEG-R05）。

---

## 1. 先回答：动作适配器是否包含目标对象的规则/配置更新？

**结论：包含「业务状态 + 业务配置数据」的更新，不包含「评估规则/模板配置」的更新。**

判断口径用三问：

1. 这个数据是不是**评估自身的定义**（指标、权重、阈值、公式、模板版本）？是 → 不属于动作适配器，走配置治理。
2. 这个数据是不是**目标对象对外生效的业务事实**（生命周期、授权、额度、配额、ABC、MRP 参数）？是 → 属于动作适配器。
3. 这个变更是否需要**审批、审计、可回滚**？需要 → 必须经动作适配器 + 领域服务。

| 类别 | 示例 | 动作适配器可否写入 | 说明 |
|---|---|---|---|
| 目标对象业务状态 | 供应商 `lifecycle_stage` / ASL `status`；客户信用冻结；物料启用状态 | **可以** | 经域服务 + 状态机，写审计 |
| 目标对象业务配置 | 供应商配额/分配比例、寻源限制；客户信用额度、账期；物料 ABC、MRP 策略、安全库存 | **可以** | 属主数据/业务参数，需审批与版本留痕 |
| 目标对象分类分级 | 客户分层、供应商分级建议 | **只写建议或派生结果** | 分级本身是派生值，不落主表列 |
| 评估规则配置 | 指标权重、等级阈值、评分公式、模板结构 | **不可以** | 走独立版本化配置治理，动作只引用模板版本 |
| 平台硬红线 | 黑名单、临时供应商禁合同 | **不可以放开** | 只能收紧，不能通过动作绕过 |

> 关键区别：**「改供应商的配额」是业务动作；「改供应商评分的权重」是治理动作。** 两者都需要审计，但前者可由绩效结论触发，后者不能。

---

## 2. 头部产品分析（绩效结果 → 对象状态/配置）

### 2.1 动作路径对比

| 产品 | 评估产物 | 落地动作 | 是否直接改对象配置 | 关键约束 |
|---|---|---|---|---|
| **SAP Ariba SPM** | scorecard（按供应商/品类）、KPI/section 库、survey + 交易数据 | 超阈值触发 action item / 告警；供应商 360 报表 | 不直接改；动作走工作流 | 模板版本化；KPI 库复用；结果只做建议/任务 |
| **SAP Ariba 生命周期** | 资格/绩效结论 | Disqualification 独立流程；停用供应商 | 是（经工作流状态） | 停用/取消资格有独立审批流；状态可追溯 |
| **Coupa** | KPI 带 `weight`、`scoreType`、`scoreMin/Target`、`isCriticalGate` | prescriptive recommendation；高风险供应商 on hold；评估替代供应商 | 是（hold / 寻源动作） | 区分 evaluator / approver；critical gate 可一票否决 |
| **Oracle EBS SPM** | 内部 RFI 评估：多部门评委、section 分（价格/交付/质量/技术/管理/响应）+ 总分 | `Lock Scoring` 计算总分；结果同步供应商档案 UDA | 是（同步档案属性） | 评委隔离；锁定后不可改；总分由分区汇总 |
| **Oracle Retail Supplier Performance** | 6 个自动指标（准时交付、数量合规、发票合规、退货率、缺陷率、总体合规）+ 问卷 | 阈值/数据窗口可配，结果用于供应商管理 | 间接 | 自动指标 + 人工问卷混合；窗口可配 |
| **Oracle Inventory ABC** | ABC 分类 | `Update ABC Assignments` 人工改类 | 是（直接改物料 ABC） | **重新编译 ABC 会丢失人工调整**；必须独立存储 override |
| **SAP S/4HANA 物料主数据** | ABC 指示符（MARC-MAABC）、循环盘点 ABC（MARC-ABCIN） | 物料主数据维护 | 是 | 两种 ABC 语义不同；指示符影响物料重要性/可用性优先级 |
| **SAP Credit Management** | 信用额度/风险类别 | 超限自动触发销售订单信用冻结（credit block） | 是（阻断型） | 按客户风险类别与配置触发；冻结是硬阻断 |
| **Ivalua** | Scorecard + KPI 阈值 | 低于阈值触发 corrective action plan | 是（整改计划） | 动作计划与 KPI/风险因子可追溯 |
| **GEP** | Scorecard：OTD、质量、发票准确率、价格竞争力、响应、合规，按 KPI 设权重 | 用于 onboarding、绩效评审、合同续签、重复问题处置 | 间接 | 指标权重可配；结果进入评审流程 |
| **甄云** | 按品类统一模板、30+ 指标、手动/自动打分、季度/年度评比 | 整改、淘汰、配额调整、寻源限制 | 是 | 品类模板；结果动态调整供应商策略 |
| **企企通** | 可配置考核方案（品类、周期、评分标准）、一个或多个供应商 | 自动/半自动计算，动态调整供应商策略 | 是 | 方案可按品类配置 |
| **金蝶** | 定量/定性/符合项；手工/自动评分；扣分；一票否决 | 等级方案自动匹配 | 间接 | 否决可分三级（指标/维度/总体）；权重得分公式明确 |
| **用友 BIP** | QCDS（质量/成本/交付/服务）；定量自动 + 定性人工 | 分类分级、整改、合作范围调整 | 是 | 评价任务/分组打分/汇总；结果衔接分级与整改 |
| **Dynamics 365 BC** | 客户 profile questionnaire | 按金额区间自动分类 | 是（客户分类） | 规则驱动自动归类 |

### 2.2 六条设计启示

1. **评估与动作分离是主流**：Ariba 用 action item / disqualification 工作流，Coupa 用 recommendation + hold + remediation，Ivalua 用 corrective action plan。评分引擎本身不直接改状态，动作是独立可审计对象。
2. **动作确实会改对象配置，但要分「建议型」和「阻断型」**：Coupa 的 hold、SAP 的信用冻结是阻断型；降级建议、整改任务是建议型。二者审批强度不同。
3. **人工调整必须独立存储**：Oracle ABC 重新编译会覆盖人工调整，这是反面教材。通用模型必须把 override 放独立表，并定义「重算时保留 / 重置」策略。
4. **一票否决要分级**：金蝶支持一级指标 0 分 / 二级指标 0 分 / 本次绩效 0 分三级否决；模型应支持 `veto_scope`，而不是只有一个总体否决。
5. **定量 + 定性混合是常态**：Oracle Retail、用友、金蝶、甄云都是自动指标 + 人工评分；不能假设所有指标都能自动取数。
6. **动作要可追溯**：Ivalua 的 corrective action 与 KPI/风险因子可追溯，Ariba/Coupa 的动作都有工作流状态。动作对象必须能反查触发它的结果、指标与证据。

---

## 3. 术语

| 术语 | 定义 |
|---|---|
| **评估对象（subject）** | 被评估的业务对象实例：供应商关系（`party_relation` + `vendor_account`）、客户关系、物料。 |
| **模板（template）** | 某对象类型在某品类/场景下的一组指标与评分策略，带版本与生效期。 |
| **指标（indicator）** | 模板中的一个评分项，含权重、取数方式、方向、阈值、缺失策略、否决级别。 |
| **计划（plan）** | 一次评估活动的范围与周期：评谁、用什么模板、什么时间段、谁负责。 |
| **评分（score）** | 计划对象 × 指标的一条评分记录（原始值、归一化分、加权分）。 |
| **结果（result）** | 计划对象的总分、等级、分类、计算版本与时间点。 |
| **调整（adjustment）** | 对派生结果的人工修改，独立存储，带原因、审批、有效期。 |
| **动作（action）** | 由结果触发、落到目标对象上的业务操作，独立对象、可审批、可审计。 |
| **取数器（provider）** | 按指标编码从域数据中取值的适配器。 |
| **分类策略（classification strategy）** | 把分数/事实映射为等级或分档的算法。 |

---

## 4. 对象模型

```mermaid
erDiagram
    evaluation_template ||--o{ evaluation_indicator : "包含"
    evaluation_template ||--o{ evaluation_plan : "被引用"
    evaluation_plan ||--o{ evaluation_plan_subject : "范围"
    evaluation_plan_subject ||--o{ evaluation_score : "逐指标评分"
    evaluation_plan_subject ||--|| evaluation_result : "汇总结果"
    evaluation_result ||--o{ evaluation_adjustment : "人工调整"
    evaluation_result ||--o{ evaluation_action : "触发动作"
    classification_scheme ||--o{ evaluation_result : "分类依据"
```

### 4.1 `evaluation_template`

| 字段 | 类型 | 说明 |
|---|---|---|
| `code` / `name` | string | 模板编码/名称，租户内唯一 |
| `object_type` | enum | `supplier` / `customer` / `item` |
| `category_id` | int? | 可选，绑定采购品类/客户分层/物料组，空=通用 |
| `version` | int | 模板版本；已发布模板不可原地改，只能升版 |
| `status` | enum | `draft` / `active` / `retired` |
| `effective_from` / `effective_to` | datetime? | 生效区间；同一 `object_type + category_id` 同时只能一个 `active` |
| `scoring_policy` | json | 缺失策略、舍入、总分上限、是否允许调整等 |
| `grade_scheme_id` | int? | 等级方案引用 |
| `owner_employee_id` | int? | 模板责任人 |

### 4.2 `evaluation_indicator`

| 字段 | 类型 | 说明 |
|---|---|---|
| `template_id` | int | 所属模板 |
| `code` / `name` | string | 指标编码/名称 |
| `dimension` | string | 维度：质量/交付/成本/服务/合规/风险等 |
| `weight` | decimal | 权重（模板内合计=100 或 1.0，由 `scoring_policy` 约定） |
| `direction` | enum | `higher_better` / `lower_better` |
| `metric_type` | enum | `quantitative` / `qualitative` / `gate`（门槛项，不计权重） |
| `provider_code` | string? | 自动取数器编码；空=人工评分 |
| `source_params` | json | 取数参数（时间窗口、数据源、过滤） |
| `score_min` / `score_target` | decimal? | 归一化区间端点 |
| `score_max` | decimal? | 原始分上限（定性评分用） |
| `missing_policy` | enum | `exclude_renormalize` / `zero` / `fail` / `manual` |
| `veto_scope` | enum | `none` / `indicator` / `dimension` / `overall` |
| `veto_threshold` | decimal? | 触发否决的分数阈值 |
| `sort_order` | int | 展示与计算顺序 |

### 4.3 `evaluation_plan`

| 字段 | 类型 | 说明 |
|---|---|---|
| `code` / `name` | string | 计划编码/名称 |
| `template_id` | int | 使用模板（固化版本） |
| `object_type` | enum | 与模板一致 |
| `scope_type` | enum | `all` / `category` / `segment` / `selected` |
| `scope_filter` | json | 范围条件（品类、分级、供应商集合等） |
| `period_type` | enum | `month` / `quarter` / `year` / `custom` |
| `period_start` / `period_end` | date | 评估数据窗口 |
| `status` | enum | `draft` / `running` / `scoring` / `reviewing` / `approved` / `closed` / `cancelled` |
| `owner_employee_id` / `reviewer_employee_id` | int? | 负责人/复核人 |
| `run_at` / `closed_at` | datetime? | 执行/关闭时间 |

### 4.4 `evaluation_plan_subject`

| 字段 | 类型 | 说明 |
|---|---|---|
| `plan_id` | int | 所属计划 |
| `subject_type` / `subject_id` | string/int | 对象类型与实例 |
| `subject_snapshot` | json | 评估时点快照（名称、品类、分级、关键属性） |
| `status` | enum | `pending` / `scoring` / `reviewing` / `done` / `skipped` |
| `skip_reason` | string? | 跳过原因 |

> **规范修订（v0.2）**：`subject_type + subject_id` 多态引用改为三个可空强类型外键 `supplier_relation_id` / `customer_relation_id` / `item_id`，以 CHECK 约束“恰好一个非空”；`object_type` 保留为判别列，由服务写入并校验。理由见 §18.2。

### 4.5 `evaluation_score`

| 字段 | 类型 | 说明 |
|---|---|---|
| `plan_subject_id` | int | 计划对象 |
| `indicator_id` | int | 指标 |
| `raw_value` | decimal? | 原始值 |
| `normalized_score` | decimal? | 归一化分（0–100） |
| `weight_snapshot` | decimal | 评分时点的指标权重快照（模板版本固定） |
| `weighted_score` | decimal? | 加权分（写入时快照 = normalized × weight_snapshot；读取以此为准） |
| `value_source` | enum | `auto` / `manual` / `adjusted` |
| `as_of` | datetime | 数据时点 |
| `quality_flag` | enum | `ok` / `estimated` / `missing` / `out_of_range` |
| `source_doc_type` / `source_doc_id` / `source_doc_no` | string/int? | 取数来源单据（可追溯） |
| `evaluator_id` / `evaluated_at` | int?/datetime? | 人工评分人与时间 |
| `comment` | string? | 评分说明 |

### 4.6 `evaluation_result`

| 字段 | 类型 | 说明 |
|---|---|---|
| `plan_subject_id` | int | 计划对象（唯一） |
| `total_score` | decimal | 总分 |
| `grade` | string? | 等级（来自等级方案） |
| `classification` | json | 分类结果（Kraljic 象限、ABC、客户层级等） |
| `as_of` | datetime | 结果时点 |
| `calc_version` | string | 计算版本（模板版本 + 引擎版本 + 参数哈希） |
| `status` | enum | `draft` / `confirmed` / `superseded` |
| `confirmed_by` / `confirmed_at` | int?/datetime? | 确认人与时间 |

### 4.7 `evaluation_adjustment`

| 字段 | 类型 | 说明 |
|---|---|---|
| `result_id` | int | 被调整结果 |
| `target_field` | enum | `total_score` / `grade` / `classification` / `indicator_score` |
| `indicator_id` | int? | 调整指标时必填 |
| `original_value` / `adjusted_value` | string | 原值/调整值 |
| `reason_code` / `reason` | string | 原因码与说明 |
| `expires_at` | datetime? | 调整有效期；到期自动失效（或不失效，按配置） |
| `approved_by` / `approved_at` | int?/datetime? | 审批 |
| `status` | enum | `pending` / `approved` / `rejected` / `expired` |

### 4.8 `evaluation_action`

| 字段 | 类型 | 说明 |
|---|---|---|
| `result_id` | int | 触发结果 |
| `action_code` | string | 动作编码（见 §10.2） |
| `target_type` / `target_id` | string/int | 动作落点（供应商/客户/物料/ASL） |
| `payload` | json | 动作参数（配额、额度、ABC 等） |
| `mode` | enum | `recommend` / `blocking` |
| `status` | enum | `suggested` / `approved` / `executed` / `rejected` / `failed` / `expired` |
| `idempotency_key` | string | 幂等键（结果 + 动作 + 目标 + 版本） |
| `executed_by` / `executed_at` | int?/datetime? | 执行人与时间 |
| `before_snapshot` / `after_snapshot` | json? | 执行前后目标对象关键字段快照（回滚与审计依据） |
| `rollback_ref` | string? | 回滚凭据（原值快照/事务引用） |
| `error_message` | string? | 失败原因 |

> **规范修订（v0.2）**：动作落点同样改为强类型可空列：`supplier_relation_id` / `vendor_category_id` / `customer_relation_id` / `item_id`，CHECK 恰好一个非空；`target_type` 仅作判别与展示。`payload` 只是动作请求，目标对象字段才是最终事实。

### 4.9 `classification_scheme`

| 字段 | 类型 | 说明 |
|---|---|---|
| `code` / `name` | string | 方案编码/名称 |
| `object_type` | enum | 适用对象类型 |
| `strategy` | enum | `score_band` / `cumulative_share` / `matrix` |
| `rules` | json | 分档/累计/矩阵规则 |
| `version` / `status` | int / enum | 版本与状态 |

---

## 5. 执行模式

| 模式 | 适用 | 流程 |
|---|---|---|
| **scorecard** | 供应商、客户（周期评审） | 建计划 → 选对象 → 自动取数预填 → 人工评分/复核 → 汇总 → 确认 → 生成建议/动作 |
| **batch** | 物料（ABC、慢动、价值分级） | 建计划或定时任务 → 全量取数 → 批算 → 结果落库 → 可选人工 override → 动作 |
| **hybrid** | 供应商绩效 | 自动指标先算 → 定性指标分配评委 → 多评委汇总 → 调整/审批 → 动作 |

多评委汇总策略（`scoring_policy`）：`average` / `median` / `trimmed_mean` / `weighted_by_role` / `max` / `min`。

---

## 6. `MetricProvider` 取数契约

```python
class MetricProvider(Protocol):
    code: str
    object_type: str

    def fetch(self, ctx: MetricContext, params: dict) -> MetricValue: ...

# MetricValue
{
    "value": Decimal | None,
    "as_of": datetime,
    "quality_flag": "ok" | "estimated" | "missing" | "out_of_range",
    "source_doc_type": str | None,
    "source_doc_id": int | None,
    "source_doc_no": str | None,
    "unit": str | None,
}
```

规则：

1. 取数器**只读**，不得写任何业务表。
2. `as_of` 不得晚于计划 `period_end`；跨期数据必须显式标注。
3. 缺失返回 `value=None + quality_flag='missing'`，由指标 `missing_policy` 决定后续，禁止取数器自行填 0。
4. `source_doc_*` 用于审计回溯；无法定位来源时 `quality_flag` 至少为 `estimated`。
5. 同一指标同一对象同一时点必须幂等（可重跑）。

---

## 7. 评分算法

### 7.1 归一化

- 正向指标（`higher_better`）：`score = clamp((raw - min) / (target - min), 0, 1) × 100`
- 反向指标（`lower_better`）：`score = clamp((target - raw) / (target - min), 0, 1) × 100`
- 定性指标：人工输入原始分，按 `score_max` 线性映射到 0–100。
- 区间类指标可用 `threshold_bands`（如 OTD ≥98%=100，95–98%=80，…）。

### 7.2 加权汇总

```
weighted_score = normalized_score × weight
total_score    = Σ(weighted_score) / Σ(weight of valid indicators) × 100
```

- `missing_policy=exclude_renormalize`：缺失指标从分母剔除；
- `missing_policy=zero`：缺失按 0 分计入；
- `missing_policy=fail`：整体结果标记 `failed`，不产出等级；
- `missing_policy=manual`：进入人工待办，未处理前结果为 `draft`。

### 7.3 否决

- `veto_scope=indicator`：该指标低于阈值 → 该指标 0 分；
- `veto_scope=dimension`：维度内任一门槛项触发 → 该维度总分 0；
- `veto_scope=overall`：触发 → 总分 0，并强制最低等级；
- 否决必须记录 `triggered_by_indicator_id`，供审计与申诉。

### 7.4 舍入与版本

- 统一 `ROUND_HALF_UP`，展示 2 位小数，存储保留 4 位。
- `calc_version = template.version + engine_version + hash(scoring_policy + params)`。
- 重算生成新 `evaluation_result`，旧结果置 `superseded`，不物理删除。

---

## 8. `ClassificationStrategy` 分类策略

| 策略 | 用途 | 规则要点 |
|---|---|---|
| `score_band` | 等级（A/B/C、优秀/合格/待改进） | 按总分区间映射；边界值归属需配置（`lower_inclusive`） |
| `cumulative_share` | 物料 ABC、供应商支出 ABC | 按金额/用量降序累计，前 80% = A，80–95% = B，其余 = C；同值并列处理规则需固定 |
| `matrix` | Kraljic（支出 × 风险/供应复杂度） | 两维各自分档后映射四象限；缺失维度输出 `unknown`，不猜测 |

规则：

1. 分类结果只写 `evaluation_result.classification`，不写业务主表。
2. 人工 override 写 `evaluation_adjustment`，重算默认**保留** override；需要重置时显式执行 `reset_override` 并审计（对应 Oracle ABC 反面案例）。
3. `cumulative_share` 必须记录排序依据、总额、时点，保证可复现。

---

## 9. 确认、调整与 override

- 结果状态：`draft → confirmed`；重算产生新结果，旧结果 `superseded`。
- 人工调整必须满足：原值/调整值/原因码/说明/审批人/时间；高风险字段（等级、总分）需二次审批。
- 调整可选有效期 `expires_at`，到期后结果回落到派生值（或按配置保留）。
- 调整不修改 `evaluation_score` 原始记录，只在读取时叠加；导出与看板必须标注「含人工调整」。
- 所有调整写审计日志，并可从 `evaluation_action` 反查。

---

## 10. `SubjectActionAdapter` 动作适配器

### 10.1 契约

```python
class SubjectActionAdapter(Protocol):
    object_type: str
    supported_actions: set[str]

    def preview(self, ctx: ActionContext) -> ActionPreview: ...
    def validate(self, ctx: ActionContext) -> list[ActionIssue]: ...
    def execute(self, ctx: ActionContext) -> ActionResult: ...

# ActionContext: result_id, action_code, target_type, target_id, payload,
#                actor, idempotency_key, approval_ref
```

规则：

1. **只编排，不裸写**：实际写入调用域服务；无对应域服务时先补域服务，不在适配器里写 SQL。
2. **幂等**：同一 `idempotency_key` 重复执行返回首次结果。
3. **审批**：`blocking` 动作必须携带 `approval_ref`；`recommend` 动作可先 `suggested`，确认后执行。
4. **回滚**：执行前保存目标对象原值快照；可逆动作提供 `rollback`，不可逆动作在 `preview` 中明确标注。
5. **审计**：动作执行写 `evaluation_action` + 平台审计日志 + 域对象自身审计。
6. **不越权**：适配器不得修改模板/指标/阈值/公式；不得放开平台硬红线。
7. **级联遵循域规则**：如供应商 `suspend` 触发 ASL 级联，必须复用 `SupplierLifecycleService` 既有级联，不在适配器重复实现。

### 10.2 动作目录（P0 建议）

**供应商（supplier）**

| `action_code` | 落点 | 效果 | 模式 | 可逆 | 前置约束 |
|---|---|---|---|---|---|
| `suspend` | `party_relation.lifecycle_stage` | 暂停新承诺 | blocking | 是（`resume`） | 需原因码；有未结清承诺时按生命周期规则处理 |
| `downgrade` | 供应商分级建议 | 降级建议/确认 | recommend | 是 | 分级是派生值，确认后仍以投影输出 |
| `restrict_sourcing` | 寻源准入 | 限制参与新寻源 | blocking | 是 | 需品类范围 |
| `set_allocation` | 配额/分配比例 | 调整份额 | blocking | 是 | 比例合计校验；需采购负责人审批 |
| `revoke_asl` | `vendor_categories.status` | 撤销某品类授权 | blocking | 可重新申请 | 经 `VendorCategoryService`，不直改状态 |
| `create_corrective_task` | 待办/整改 | 生成整改任务 | recommend | 否（关闭即可） | 关联指标与证据 |

**客户（customer）**

| `action_code` | 落点 | 效果 | 模式 | 可逆 | 前置约束 |
|---|---|---|---|---|---|
| `credit_hold` | 信用冻结 | 阻断新销售订单 | blocking | 是（`release_credit_hold`） | 参照 SAP Credit Management；需财务审批 |
| `release_credit_hold` | 信用冻结 | 解除冻结 | blocking | 是 | 需结清/审批 |
| `adjust_credit_limit` | 信用额度 | 调整额度 | blocking | 是 | 双人复核；留版本 |
| `downgrade_tier` | 客户分层 | 降层建议/确认 | recommend | 是 | 分层为派生值，落建议 |
| `restrict_terms` | 账期/交易条款 | 收紧账期 | blocking | 是 | 需商务审批 |

**物料（item）**

| `action_code` | 落点 | 效果 | 模式 | 可逆 | 前置约束 |
|---|---|---|---|---|---|
| `set_abc` | `items.abc_class` | 更新 ABC 分类 | recommend（可配置自动） | 是 | 人工 override 独立存储；重算默认保留 |
| `set_planning_strategy` | 供应计划策略对象（规划中） | 调整计划策略 | blocking | 是 | 策略对象落库后才启用；item 只保留引用 |
| `adjust_safety_stock` | `item_attribute_values`（L0/L2） | 调整安全库存 | blocking | 是 | 经属性值服务写入；记录来源规则 |
| `deactivate` | `items.status` | 停用物料 | blocking | 是（重新启用） | 检查在途/库存 |

> 注：`items.abc_class` 已存在，动作直接写该列。MRP/供应计划策略规划为独立对象（尚未落库），安全库存属 `item_attribute_values` 分层参数；两者均**不**新增 item 物理列，动作适配器需调用对应域服务/属性值服务（见 §18.5）。

### 10.3 不允许的动作

- 修改 `evaluation_template` / `evaluation_indicator` 的权重、阈值、公式、版本；
- 修改 `classification_scheme` 的分档规则；
- 直接 `UPDATE` 业务表状态（绕开域服务与状态机）；
- 通过动作把临时供应商/黑名单等平台红线放开；
- 无审批执行 `blocking` 动作；
- 用评分结果自动删除/物理清理任何对象。

---

## 11. 状态机

| 对象 | 状态与迁移 |
|---|---|
| 模板 | `draft → active → retired`；`active` 不可原地改，只能升版 |
| 计划 | `draft → running → scoring → reviewing → approved → closed`；任意 → `cancelled` |
| 计划对象 | `pending → scoring → reviewing → done`；任意 → `skipped` |
| 结果 | `draft → confirmed → superseded` |
| 调整 | `pending → approved / rejected`；`approved → expired` |
| 动作 | `suggested → approved → executed / failed`；任意 → `rejected / expired` |

所有迁移登记到 YAML `transitions`，服务只做前置校验与编排。

---

## 12. 权限与可见性

- 权限码建议：`evaluation.template.manage`、`evaluation.plan.manage`、`evaluation.score.submit`、`evaluation.result.confirm`、`evaluation.adjustment.approve`、`evaluation.action.approve`、`evaluation.action.execute`。
- 评分人与复核人分离；`blocking` 动作审批人与执行人分离（可配置为同一人时告警）。
- 供应商可见性：供应商侧只读自己的结果摘要（若开放），不暴露其他供应商与内部评语。
- 物料批量结果按物料组/品类授权过滤。

---

## 13. 审计与可复现

1. 每个结果保存：模板版本、指标快照、取数 `as_of`、来源单据、`calc_version`、参数哈希。
2. 结果确认、调整、动作执行全部写平台审计日志（谁、何时、原值、新值、原因）。
3. 重跑生成新结果版本；历史结果保留，可对比。
4. 动作可反查：`evaluation_action.result_id → result → plan_subject → plan`。
5. 导出报表必须标注数据时点与是否含人工调整。

---

## 14. 非目标

- 不定义具体行业指标库内容（由域专家在模板中配置）。
- 不实现外部征信/风险雷达数据接入（P2 单独规格）。
- 不实现评分模型自动调参、机器学习预测。
- 不替代 BI/数据仓库的 SPEND 分析。
- 不做跨租户指标共享。

---

## 15. 验收用例（摘要）

| ID | 场景 | 期望 |
|---|---|---|
| AC-01 | 同对象类型同品类存在两个 active 模板 | 第二个发布被拒 |
| AC-02 | 指标缺失且 `missing_policy=exclude_renormalize` | 分母剔除该指标，总分可算 |
| AC-03 | 指标缺失且 `missing_policy=fail` | 结果为 `draft/failed`，不产生等级 |
| AC-04 | `veto_scope=overall` 触发 | 总分 0，最低等级，记录触发指标 |
| AC-05 | 物料 ABC 批算后人工改 A→B | override 独立存储；重算默认保留 B |
| AC-06 | 显式 `reset_override` | 恢复派生值，写审计 |
| AC-07 | 供应商绩效触发 `suspend` 但未审批 | 动作停留 `suggested`，状态不变 |
| AC-08 | 审批后执行 `suspend` | 经生命周期服务执行，ASL 按规则级联，动作 `executed` |
| AC-09 | 重复提交同一 `idempotency_key` | 返回首次结果，不重复执行 |
| AC-10 | 动作适配器尝试改指标权重 | 被拒绝（不在 `supported_actions`） |
| AC-11 | 重算同一计划同一参数 | 结果可复现（同 `calc_version` 同分） |
| AC-12 | 客户信用超限触发 `credit_hold` | 新销售订单被阻断，解除后恢复 |

---

## 16. 开放问题

1. 模板与品类的绑定粒度：是按品类树节点继承，还是只允许叶子节点绑定？
2. 多评委汇总是否需要按评委角色加权？P0 是否先只做平均/中位数？
3. `evaluation_action` 与现有工作流/待办的关系：动作审批复用平台审批流，还是独立轻量状态？
4. 物料 ABC 的重算频率与 override 保留策略默认值：默认保留还是默认重置？
5. 客户信用额度调整是否必须对接财务应收/信用模块的既有字段，还是先做建议？
6. 供应商分级结果与 `SupplierSegmentationService` 的缓存/刷新策略。

---

## 17. 分期建议

| 阶段 | 内容 |
|---|---|
| **P0** | 模板/指标/计划/评分/结果 + 供应商 scorecard 最小闭环 + `score_band` + 建议型动作 |
| **P1** | 物料 batch ABC + `cumulative_share` + override/重算策略 + `set_abc` 动作 |
| **P2** | 客户信用/分层动作 + `matrix`（Kraljic）+ 多评委加权 + 外部风险数据 |

---

## 18. 单一事实 / 规范 / 元数据模型驱动审视（v0.2）

### 18.1 单一事实（SSOT）判定表

| 关注点 | 唯一真源 | 本规格中的快照/派生 | 约束 |
|---|---|---|---|
| 评估定义（指标、权重、阈值、公式） | `evaluation_template` + `evaluation_indicator`（版本化） | 计划固化 `template_version`；结果记录 `calc_version` | 模板 `active` 后不可原地改，只能升版 |
| 评分原始输入 | 域数据 + 指标 `source_params` | `evaluation_score.raw_value / as_of / source_doc_*` | 只存取数证据，不复制域数据 |
| 归一化与加权 | 评分引擎 + `scoring_policy` | `normalized_score / weight_snapshot / weighted_score` | 计算只发生在引擎，UI 不重算 |
| 等级与分类 | `classification_scheme` + 结果事实 | `evaluation_result.grade / classification` | 版本化快照，不写业务主表 |
| 人工调整 | `evaluation_adjustment` | 读取时叠加 | 不修改原始评分；到期失效 |
| 供应商当前分级 | `SupplierSegmentationService` 投影 | 无 | 不落 `vendor_account` 列（SEG-R04） |
| 物料当前 ABC | `items.abc_class`（生效值） | `evaluation_result.classification`（计算值） | 生效值唯一写入口是 `set_abc` 动作 |
| 动作落点 | 目标对象字段 | `evaluation_action.payload`（请求） | 必须保存 `before/after_snapshot` |
| 取数器映射 | 单一注册表 `code → class` | 指标只存 `provider_code` | 禁止服务内 `if/else` 硬编码 |
| 状态枚举 | YAML `enum_values` + `transitions` | 服务引用元数据常量 | 禁止硬编码状态字符串 |
| 权限码 | 元数据派生，两段式 `{bo}:{action}` | 不手写双段码 | 实施前查 `permissions` 表确认 |
| 菜单 | `ui_view_config.menu` + migration 兜底 | init 脚本只 UPSERT | 按菜单生命周期规范，不用脚本删存量行 |

### 18.2 发现的 SSOT 冲突与处置

1. **`grade` / `classification` 双写风险**：业务主表不再存绩效等级；`evaluation_result` 中的值是带 `calc_version` 的不可变快照，重算产生新结果并把旧结果置 `superseded`。
2. **`weighted_score` 与 `normalized × weight` 重复**：增加 `weight_snapshot`，`weighted_score` 明确为写入时快照；读取以快照为准，避免模板升版后口径漂移。
3. **物料 ABC 的“计算值”与“生效值”**：`evaluation_result.classification` 是计算建议；`items.abc_class` 是业务生效值；两者通过 `evaluation_action` 连接，人工调整写 `evaluation_adjustment`，禁止直接改结果表冒充生效值。
4. **供应商分级的投影关系**：分级不落 `vendor_account`，统一经 `SupplierSegmentationService` 读取绩效结果（SEG-R01 / SEG-R04）。
5. **动作请求与目标字段**：`payload` 只是请求参数，最终事实在目标对象；执行前后快照 + `rollback_ref` 保证可审计、可回滚。
6. **模板内容的双真源风险**：YAML 只定义对象结构；模板/指标行是业务数据（DB），不写进 YAML 种子，否则会出现“YAML 与 DB 两套模板”。

### 18.3 规范审视清单

| 维度 | 规范 | 本规格落实 | 实施待办 |
|---|---|---|---|
| 命名 | BO 单数 snake_case；表名复数；服务 `evaluation_*` 前缀 | 已按此命名 | 实施前确认无同名对象 |
| 字段 | `id / tenant_id / created_at / created_by / updated_by`；枚举用 `enum_values`；分值用 decimal | 已覆盖 | 统一舍入与精度 |
| 多态引用 | 元数据 `value_help` / 外键 / 权限不支持多态 | 已改为强类型可空外键 + CHECK | 生成 DDL 时校验 |
| 状态与迁移 | 所有迁移写 YAML `transitions`；服务不直接 UPDATE 状态 | 已列状态机 | 迁移动词登记 |
| 动作动词 | 新动词必须登记 `_transition_actions.yaml` | 待登记（见 §19.5） | lint `--actions` |
| 权限 | 两段式 `{bo}:{action}`，由元数据派生 | 已列权限码 | 查 `permissions` 表确认 |
| 菜单 | 主体/事务对象可独立菜单；1:1 子表不做菜单 | template/plan/result 有菜单；score/adjustment/action 为 tab | 三态 UI 必须齐全 |
| 删除策略 | 配置类 restrict；事务/审计类禁止物理删除 | 已定义 | 校验引用关系 |
| 审计 | `audit_aspect` + 动作前后快照 | 已定义 | 动作审计双写 |
| 参数 | 控制参数走 migration 播种定义，不播种取值；服务用 `read_parameter` | 已定义 | 参数清单见 §19.5 |
| 幂等 | 计划执行与动作执行均需幂等键 | 已定义 | 唯一索引兜底 |
| 时点/版本 | 所有输出带 `as_of` + `calc_version` | 已定义 | 测试断言可复现 |
| 测试 | 唯一入口 `python d:\filework\test.py`，禁用 pytest | 已定义 | 单测 + E2E |
| 生成链 | YAML → `sync_schema --generate` → `generated_schema.sql`；migration 落存量库 | 已定义 | 校验 schema drift |

### 18.4 元数据模型驱动审视

1. **9 个 BO 全部 YAML 化**：字段、枚举、状态、迁移、UI、权限都在 YAML；migration 只是存量库落地手段，不是定义真源（与 v470 同模式）。
2. **派生字段只读**：`grade`、`classification`、`weighted_score`、`calc_version` 在 YAML 标记只读，不允许表单编辑；人工调整走独立对象。
3. **状态字段单一入口**：`status` 只经 `apply_state` + `transitions` 改变；服务方法不得直接写状态列。
4. **动作定义与动作实例分离**：动作目录是代码注册表 + 权限元数据；`evaluation_action` 只存“动作实例”，不重复建一个“动作定义 BO”。
5. **模板是业务数据**：模板/指标内容由用户配置，YAML 只描述结构；避免把模板写进 YAML 造成双真源。
6. **多态引用改造**：改用强类型可空外键，保证 `value_help`、外键校验、数据权限、审计都能正常工作。
7. **菜单层级**：模板（配置）、计划（事务）、结果（事务）建菜单；评分、调整、动作作为结果详情 tab，不建独立菜单，但仍需 `ui_view_config` 三态。
8. **生成链一致性**：新增 BO 后必须重新生成 `generated_schema.sql` 并跑 schema drift 检查；migration 与生成 SQL 的列/索引必须一致。

### 18.5 属性承载决策（abc_class / 计划策略 / 安全库存）

**原则：规则不是存储载体。** 规则只负责“怎么算、默认取谁、是否允许”，值必须落到四类载体之一：物理列、hybrid 分层参数、独立业务对象、扩展属性；派生值不落列。

| 属性 | 承载 | 理由 | 谁写 | 规则的角色 |
|---|---|---|---|---|
| `abc_class` | `items` 物理列（已存在，A/B/C 枚举，可过滤） | 参与过滤、索引、盘点与 MRP 优先级，必须可 SQL 查询 | 评估引擎计算 → `set_abc` 动作写生效值 | 只定义计算口径与阈值，不承载值 |
| MRP / 供应计划策略 | 独立“供应计划策略”对象（规划中，item 仅引用） | 多字段、有生效期、可复用；flex 属性无法承载生效期与引用完整性 | 策略服务 | 按 item → item_group → 品类 → 控制参数解析默认策略；解析结果落引用/快照 |
| 安全库存 | `item_attribute_values`（L0 全局 / L2 组织，hybrid） | 可按组织分层、可人工覆盖、缺失逐层回退；已有类型化值列与唯一约束 | `AttributeValueService` / 动作适配器 | 静态安全库存由规则给默认；动态安全库存由规则运行时计算，不落“计算值”列 |
| 租户自定义扩展 | `attribute_definitions` + 值表 | 非核心逻辑、租户私有 | 属性值服务 | 进入核心计算/索引前必须走 `attribute_promotion` 提升为物理列 |

补充：

- **flex 不是垃圾桶**：一旦某属性参与核心计算、索引、审计键，就走 promotion 变物理列（`attribute_promotion_service` 已有 pending → active 的 cutover 流程）。
- **规则不是字段**：规则执行结果必须落到上述载体，并记录 `source_rule_id`，才能解释“为什么是这个值”。
- **安全库存不要新增 item 列**：它会按组织分层，物理列无法表达 L0/L2 回退。
- **计划策略不要塞 flex**：它是可复用的业务对象，不是 item 的零散扩展属性。

### 18.6 审视结论

- **已回写正文的 3 处修订**：`weight_snapshot`；`subject/target` 强类型外键；物料 ABC 生效值 vs 计算值口径。
- **无架构级阻塞**；但存在 2 项实施前必须核查的前置条件（物料字段、客户信用字段/域服务是否已存在，见 §19.7）。
- **元数据登记量**：9 个 BO、约 12 个迁移动词、7 个权限前缀、3 个菜单。

---

## 19. 细化实现方案

### 19.1 阶段与交付物

| 阶段 | 交付物 | 关键文件 | 完成标准 |
|---|---|---|---|
| **M0 元数据** | 9 个 schema YAML；迁移动词登记；生成 SQL | `meta/schemas/evaluation_*.yaml`、`classification_scheme.yaml`、`_transition_actions.yaml`、`generated_schema.sql` | `lint_metamodel.py --actions` 通过；无 drift |
| **M1 数据库** | 建表/索引/约束 migration；控制参数 migration | `meta/migrations/v472__evaluation_engine.py`、`v473__evaluation_parameters.py` | 连跑两次幂等；直接查 DB 验证 |
| **M2 内核服务** | 模板、计划、评分、分类、结果、动作服务 | `meta/services/evaluation_*.py`（顶层，避免注册器漏发现） | 单测通过；service style guard / 分层守卫通过 |
| **M3 适配器** | Provider 注册表；三类对象动作适配器 | `meta/services/evaluation_provider_registry.py`、`evaluation_action_adapters.py` | 动作只调域服务；幂等测试通过 |
| **M4 API/UI** | 模板/计划/结果菜单与详情 tab | YAML `ui_view_config` + 现有 API 注册方式 | 三态齐全；权限码正确 |
| **M5 验收** | 12 条 AC + E2E | `meta/tests/test_evaluation_*.py`、`tests/e2e/test_evaluation_flow.py` | `test.py --file` 通过，再跑 `--failed` |

### 19.2 数据库设计要点

- **迁移编号**：当前最新 `v471`；本特性使用 `v472`（结构）、`v473`（参数）。
- **唯一约束**：
  - `evaluation_template`：`(tenant_id, object_type, COALESCE(category_id,0), version)`；
  - `evaluation_plan_subject`：`(tenant_id, plan_id, subject_type, subject_id)`；
  - `evaluation_result`：`(tenant_id, plan_subject_id)`；
  - `evaluation_action`：`(tenant_id, idempotency_key)`；
  - `evaluation_score`：`(tenant_id, plan_subject_id, indicator_id)`。
- **CHECK 约束**：三个 subject 外键恰好一个非空；三个 target 外键恰好一个非空；`mode IN ('recommend','blocking')`；枚举值全部落 CHECK。
- **索引**：`plan(status, period_end)`、`result(as_of, calc_version)`、`action(status, result_id)`、`adjustment(result_id, status)`。
- **回滚顺序**：action → adjustment → result → score → plan_subject → plan → indicator → template → scheme（先子后父）；参数 migration 只删无取值的定义。
- **不播种业务数据**：模板/指标/计划不预置；仅播种控制参数定义。

### 19.3 服务分层与依赖方向

```
API / UI
   ↓
应用服务：evaluation_plan_service / evaluation_result_service / evaluation_action_service
   ↓
领域内核：evaluation_scoring_service / classification_service / evaluation_provider_registry
   ↓
领域对象服务：SupplierLifecycleService / VendorCategoryService / 物料服务 / 客户信用服务
```

- 上层可调下层，禁止反向依赖；适配器只允许调用领域对象服务。
- 评分与分类是纯函数优先，便于单测与复现。
- 所有写操作在服务层完成；API 不直接碰表。

### 19.4 关键算法与幂等

- **计划执行幂等键**：`hash(plan_id, template_version, period_start, period_end, subject_type, engine_version)`；同一键重复执行返回既有结果。
- **动作幂等键**：`hash(result_id, action_code, target_id, calc_version)`；唯一索引兜底。
- **并发控制**：计划状态用 CAS（`UPDATE ... WHERE status = 'draft'`）；同一计划同一周期只允许一个 running。
- **事务边界**：单个 subject 的评分+结果一个事务；动作执行在目标域服务事务内完成，失败回滚并记录 `failed`。
- **重算策略**：新结果版本；旧结果 `superseded`；`evaluation_adjustment` 默认保留，显式 `reset_override` 才清除并审计。
- **舍入**：统一 `ROUND_HALF_UP`，存储 4 位、展示 2 位。

### 19.5 元数据登记清单

**BO 文件（9 个）**：`evaluation_template`、`evaluation_indicator`、`evaluation_plan`、`evaluation_plan_subject`、`evaluation_score`、`evaluation_result`、`evaluation_adjustment`、`evaluation_action`、`classification_scheme`。

**新增迁移动词（登记到 `_transition_actions.yaml`）**：
`publish`、`retire`、`run`、`score`、`confirm`、`supersede`、`execute`、`fail`、`reject`、`expire`、`skip`、`reset_override`。
（`approve`、`submit`、`withdraw`、`cancel`、`close`、`activate`、`deactivate`、`revoke` 已在标准/既有动作中。）

**权限码（两段式）**：
`evaluation_template:manage`、`evaluation_plan:create`、`evaluation_plan:run`、`evaluation_score:submit`、`evaluation_result:confirm`、`evaluation_adjustment:approve`、`evaluation_action:approve`、`evaluation_action:execute`。

**菜单**：`evaluation-templates`、`evaluation-plans`、`evaluation-results`（均挂 master-data 下按现有层级规则）；评分/调整/动作为结果详情 tab。

**控制参数（v473 只播种定义）**：
`evaluation.plan.max_subjects`、`evaluation.missing.default_policy`、`evaluation.override.expiry_days`、`evaluation.action.auto_execute`（默认 `false`）、`evaluation.veto.min_level`。

### 19.6 测试方案

| 层级 | 文件 | 覆盖 |
|---|---|---|
| 单元 | `meta/tests/test_evaluation_scoring.py` | 归一化、加权、否决、缺失、舍入 |
| 单元 | `meta/tests/test_evaluation_classification.py` | `score_band` / `cumulative_share` / `matrix` |
| 服务 | `meta/tests/test_evaluation_template_service.py` | 版本、激活唯一性、只读字段 |
| 服务 | `meta/tests/test_evaluation_plan_service.py` | 范围展开、幂等、CAS |
| 服务 | `meta/tests/test_evaluation_action_service.py` | 审批、执行、幂等、回滚、禁止动作 |
| 回归 | `meta/tests/test_evaluation_ssot.py` | 不写 `vendor_account`；ABC 生效值；override 保留；schema drift |
| 守卫 | `meta/tests/service/test_service_style_guard.py`、`meta/tests/test_layering_contract.py` | 新增 service 无裸 SQL；分层依赖方向正确 |
| E2E | `tests/e2e/test_evaluation_flow.py` | 模板→计划→评分→确认→动作审批→执行 |

执行：`python d:\filework\test.py --single <path>`；E2E 用 `--file`；全量后必须再跑 `--failed` 串行确认。

### 19.7 实施前核查（阻塞项）

1. `items.abc_class` 已存在（A/B/C 枚举），`set_abc` 可直接接；MRP/供应计划策略为规划中的独立对象（尚未落库），安全库存落 `item_attribute_values`（hybrid 分层参数）；**不要**为后两者新增 item 物理列。
2. 客户信用冻结/额度字段与域服务是否已存在；不存在时 P2 只做建议，不直接落阻断动作。
3. 供应商配额/寻源限制是否有既有域服务；没有则先补域服务，适配器不写 SQL。
4. P0 指标所需数据源是否可用（采购订单、收货、退货、发票、寻源事件）；缺数据的 provider 不注册，不用假数据。
5. 项目 API 路由注册位置与现有约定（实施前用 `code_map.py` 定位，不凭猜测新增目录）。
6. `sync_schema` 与 migration runner 的发现规则，确保 `v472/v473` 被自动加载。

### 19.8 评价维度与指标库细化方案（v0.4）

> 依据 2026-12-06 头部产品调研（SAP Ariba SPM、Coupa、Oracle Retail、EcoVadis、Ivalua、Gainsight）。
> 本节只定义**维度框架 + 指标候选 + 取数可得性**，不播种模板/指标行；
> 遵循 §18.1 与 §19.2 的「模板/指标是业务数据，不进 YAML / migration」原则。

#### 19.8.1 设计原则

1. **机制与内容分离**：引擎只认 `dimension / code / direction / provider_code`，维度内容由模板配置。
2. **维度是可扩展字符串**：`evaluation_indicator.dimension` 不设枚举，允许 `质量/交付/成本/服务/技术/合规/风险/信用/关系/交易价值/盈利/战略` 等。
3. **先内后外**：平台内单据（采购、收货、发票、案例）优先；外部 ESG/征信、用户行为埋点后置。
4. **无源不注册**：没有可复现数据源的指标只做人工评分或暂不登记 provider（§19.7-4）。
5. **自动 + 人工混合**：定性指标占比由模板控制，建议单个模板 ≤ 20%。

#### 19.8.2 供应商维度与指标候选

| 维度 | 指标候选（`provider_code`） | 方向 | 取数 | 数据源 / 口径 | 阶段 |
|---|---|---|---|---|---|
| 质量 | 来料批次不合格率 `supplier.quality_reject_rate` | lower_better | auto | `deliveries` / `delivery_lines` 收货批次判定 | 已实现 |
| 质量 | 退货率 `supplier.return_rate` | lower_better | auto | `deliveries.doc_type='purchase_return'` / `purchase_delivery` | P1 |
| 质量 | 缺陷率 `supplier.defect_rate` | lower_better | auto | `inspection` / `inspection_line` 检验结论（口径待核） | P2 |
| 质量 | 审计发现项 `supplier.audit_findings` | lower_better | manual | 审计记录/案例 | P2 |
| 交付 | 准时交付率 `supplier.otd` | higher_better | auto | `purchase_order_schedules` + `deliveries` | 已实现 |
| 交付 | 数量合规 `supplier.quantity_compliance` | higher_better | auto | `delivery_lines` 实收 vs 订单行数量 | P1 |
| 交付 | 提前期偏差 `supplier.lead_time_variance` | lower_better | auto | PO 下单日 → 收货日 | P2 |
| 成本 | 发票异常率 `supplier.invoice_exception_rate` | lower_better | auto | `vendor_invoices` 匹配状态 | 已实现 |
| 成本 | 价格偏差 `supplier.price_variance` | lower_better | auto | PO 行单价 vs 协议价/价目（价格数据源待核） | P1 |
| 成本 | 降本达成 `supplier.cost_reduction` | higher_better | manual | 采购/财务确认 | P2 |
| 服务 | 案例响应时长 `supplier.case_response_hours` | lower_better | auto | `cases`（`party_type='supplier'`，`opened_at → resolved_at`） | P1 |
| 服务 | 案例按期关闭率 `supplier.case_closure_rate` | higher_better | auto | `cases`（`due_at` vs `resolved_at`） | P1 |
| 服务 | 协同配合度 `supplier.collaboration_score` | higher_better | manual | 采购/质量评分 | P2 |
| 技术 | 协同开发/创新 `supplier.innovation_score` | higher_better | manual | 技术/研发评分 | P2 |
| 合规 | 资质/证书有效性 `supplier.certificate_validity` | higher_better | auto/manual | 资质数据源待核 | P2 |
| 合规 | 合规事件数 `supplier.compliance_incidents` | lower_better | manual | 合规记录 | P2 |
| 风险 | 采购集中度 `supplier.spend_concentration` | lower_better | auto | `purchase_order_lines` 按供应商汇总支出占比 | P2 |
| 风险 | 财务稳定性 `supplier.financial_stability` | higher_better | manual/外部 | 财报/外部征信 | P2 |
| 风险 | BCP 准备度 `supplier.bcp_readiness` | higher_better | manual | 问卷/资质 | P2 |

说明：
- **ASN 合规**不建指标——平台当前无 ASN 对象，不伪造口径。
- 价格偏差依赖协议价/价目，若确认存在可用价格表再注册；否则先人工评分。

#### 19.8.3 客户维度与指标候选

| 维度 | 指标候选（`provider_code`） | 方向 | 取数 | 数据源 / 口径 | 阶段 |
|---|---|---|---|---|---|
| 交易价值 | 期间收入 `customer.revenue` | higher_better | auto | `customer_invoices`（已开票口径） | P1 |
| 交易价值 | 订单频次 `customer.order_frequency` | higher_better | auto | `sales_orders` 期间单据数 | P1 |
| 交易价值 | 最近交易间隔 `customer.recency_days` | lower_better | auto | `sales_orders` 最近下单日 | P1 |
| 交易价值 | 收入增长 `customer.revenue_growth` | higher_better | auto | 同比/环比收入 | P2 |
| 信用 | 逾期率 `customer.overdue_rate` | lower_better | auto | `customer_invoice_schedules`（`due_date < as_of` 且 `status in open/partial`，按 `amount - amount_applied` 口径） | **P0**（数据源已具备） |
| 信用 | DSO `customer.dso` | lower_better | auto | `receipts` vs `customer_invoices` | P2 |
| 信用 | 信用额度使用率 `customer.credit_utilization` | lower_better | auto | 依赖客户信用字段/域服务（§19.7-2 未落地） | 阻塞 |
| 服务 | 案例响应时长 `customer.case_response_hours` | lower_better | auto | `cases`（`party_type='customer'`） | P1 |
| 服务 | 案例按期关闭率 `customer.case_closure_rate` | higher_better | auto | `cases`（`due_at` vs `resolved_at`） | P1 |
| 服务 | 投诉率 `customer.complaint_rate` | lower_better | auto | `cases` 中投诉类案例占比 | P2 |
| 关系 | NPS `customer.nps` | higher_better | manual | 问卷 | P1 |
| 关系 | CSAT `customer.csat` | higher_better | manual | 问卷/工单回访 | P2 |
| 关系 | 互动频次 `customer.engagement_frequency` | higher_better | manual/auto | `activity` 互动记录 | P2 |
| 盈利 | 毛利率 `customer.gross_margin` | higher_better | auto | 依赖成本核算数据 | P2 |
| 盈利 | 服务成本 `customer.service_cost` | lower_better | auto/manual | 服务投入分摊 | P2 |
| 战略 | 战略价值 `customer.strategic_value` | higher_better | manual | 销售/管理层评分 | P2 |
| 战略 | 流失风险 `customer.churn_risk` | lower_better | derived | 交易间隔 + 收入下滑派生 | P2 |

#### 19.8.4 物料维度与指标候选

| 维度 | 指标候选 | 方向 | 取数 | 数据源 | 阶段 |
|---|---|---|---|---|---|
| 成本/重要性 | 期间采购支出 `item.spend` | higher_better | auto | `purchase_order_lines` + `purchase_orders` | 已实现 |
| 供应风险 | 库存周转 `item.stock_turnover` | higher_better | auto | 库存/出库流水 | P2 |
| 质量 | 质量事件率 `item.quality_issue_rate` | lower_better | auto | 检验/退货记录 | P2 |
| 供应风险 | 单一来源风险 `item.supply_risk` | lower_better | derived | 供应商数量/集中度派生 | P2 |

#### 19.8.5 权重模板建议（示例，不播种）

> 权重是模板业务数据，代码不得内置；以下仅作为初始模板建议，用户可改。

| 对象类型 | 建议权重 |
|---|---|
| 供应商（通用制造） | 质量 30 / 交付 25 / 成本 20 / 服务 10 / 合规 10 / 风险 5；定性指标 ≤ 20% |
| 客户（通用 B2B） | 信用 25 / 交易价值 25 / 关系与满意 20 / 服务 15 / 战略 15 |
| 物料 | 支出 50 / 供应风险 30 / 质量 20 |

#### 19.8.6 Provider 实施顺序与注册前置

**P0（已完成）**：`supplier.otd`、`supplier.quality_reject_rate`、`supplier.invoice_exception_rate`、`item.spend`。

**P1（下一批，先核源）**
- 供应商：`supplier.return_rate`、`supplier.quantity_compliance`、`supplier.case_response_hours`、`supplier.case_closure_rate`
- 客户：`customer.overdue_rate`、`customer.revenue`、`customer.order_frequency`、`customer.recency_days`
- 共性：案例类指标共用 `cases` 口径，`party_type` 区分供应商/客户。

**P2（外部/埋点/成本核算）**：缺陷率、审计、价格偏差、创新、资质、集中度、财务稳定、BCP、NPS/CSAT、毛利率、服务成本、流失风险、库存周转等。

**注册前置（全部满足才登记）**
1. 表/字段已存在，且用 `table_schema.py` 核实；
2. 口径可复现：同一 `subject + as_of + 参数` 幂等；
3. 能返回 `source_doc_type / source_doc_id / source_doc_no`；
4. 无数据返回 `value=None + quality_flag='missing'`，不默认填充；
5. 单测覆盖有数据、无数据、边界三类场景。

返回契约沿用 §6，不因新增指标改变。

#### 19.8.7 否决与缺失策略候选（模板配置，不硬编码）

- 供应商：来料不合格率超模板阈值 → 候选 `veto_scope=dimension`；
- 客户：逾期率超模板阈值 → 候选 `veto_scope=overall`（需财务确认阈值）；
- 外部/人工指标缺失 → 优先 `exclude_renormalize`，关键指标缺失转人工；
- 否决级别、阈值、缺失策略均落 `evaluation_indicator`，引擎不内置业务阈值。

#### 19.8.8 非目标

- 不新增 BO / 数据表；
- 不在 migration 中播种模板、指标或权重；
- 不接外部 ESG/征信 API，不做用户行为埋点；
- 不把维度、权重、阈值写进服务代码。

#### 19.8.9 验证方式

- 新增 provider 按 §19.6 增加服务测试：有数据 / 无数据 / 边界 / 幂等；
- 涉及金额的指标统一走 `round_amount`；
- 执行 `python d:\filework\test.py --file <测试文件>`，全绿后再进入下一批。

### 19.9 Definition of Done

- 元数据 lint、schema drift 检查均为 0 问题。
- `v472/v473` 连跑两次结果一致，回滚可用；直接查 DB 验证表和索引。
- 12 条验收用例全部通过；E2E 流程可重复执行。
- 无裸 SQL（除显式 `ALLOW_RAW_SQL` 场景）；无硬编码状态；权限码两段式且已查表确认。
- 动作只能经领域服务；`blocking` 动作无审批不可执行。
- 输出均带 `as_of` + `calc_version`；重算不覆盖历史。

---

### 19.10 分析存储架构决策记录（ADR-001：评估分析不单独建数仓/数据湖）

- **状态**：已接受（2026-12-06）
- **决策范围**：绩效评估与记分卡相关的分析存储，不覆盖全平台 BI 规划。

#### 19.10.1 背景与事实

1. 评估负载特征：月/季批处理、低并发、结果集小（每对象每周期一行）、T+1 新鲜度可接受。
2. 平台已具备：`analytical_engine`（OLAP 查询生成/下钻/预聚合/缓存）、`aggregate_manager`（物化聚合/增量刷新/新鲜度）、`evaluation_provider_registry`（指标取数与来源追溯）。
3. 交易库为 SQLite（每租户独立库）；SQLite 适合点查与写入，不适合大表全扫描和高并发 OLAP。
4. 当前数据源以平台内单据为主，历史深度需求为滚动周期，无跨租户基准与 ML 需求。

#### 19.10.2 决策

1. **现阶段不新建独立数仓或数据湖**，采用「同库物化聚合 + 评估快照」的评估数据集市：
   交易表 → `aggregate_manager` 物化聚合 → `evaluation_result` / 指标快照 → API/看板。
2. 指标定义唯一真源保持为 `evaluation_indicators` + provider 契约；存储可替换，引擎不感知物理位置。
3. 采用**触发式演进**：命中阈值后再进入阶段 2/3，不提前建设。
4. 临时分析优先用 DuckDB 直接读 SQLite/Parquet 导出，不引入常驻分析服务。

#### 19.10.3 演进触发阈值（命中任意 2 条启动选型）

1. 单租户单表 > 1000 万行，或单库 > 50 GB；
2. 分析查询导致交易 p95 明显上升，索引/物化视图无法缓解；
3. 评估频率升级为日/实时，或看板并发 > 30；
4. 需要整合 3 个以上系统（ERP/CRM/ESG/征信/IoT）；
5. 需要 5 年以上历史或跨租户行业基准；
6. 出现 ML/特征工程需求；
7. 合规要求原始数据长期归档与独立审计。

#### 19.10.4 阶段路线

| 阶段 | 定位 | 形态 | 服务对象 |
|---|---|---|---|
| 阶段 1（现在） | 评估数据集市 | 同库物化聚合表 + 评估快照 | 评估引擎、管理看板 |
| 阶段 2（中期） | 分析负载分离 | 只读副本 / 分析库 / 租户级 DuckDB 副本 | 低延迟运营报表、租户内看板 |
| 阶段 3（远期） | 历史与多源层 | 湖仓（Iceberg/Delta）或数仓（ClickHouse/BigQuery/Snowflake）或对象存储+元数据索引 | 跨源整合、5 年+历史、ML、跨租户脱敏基准 |

#### 19.10.5 阶段 2 与阶段 3 的关系（重要）

**结论：可以并存，不是二选一。** 两者是不同层，不是替代关系：

- **并存（推荐默认）**：阶段 2 作为**低延迟服务层**，阶段 3 作为**历史/多源/ML 层**；数据单向从交易库/湖仓流向服务层。
- **跳跃**：若一开始就命中多源/ML 需求，可跳过独立分析库，直接建设阶段 3，由湖仓的查询引擎（如 ClickHouse/DuckDB/Trino）兼任服务层。
- **合并**：湖仓 + 服务引擎（湖上建 ClickHouse/DuckDB）可省掉独立分析库，属阶段 2 与阶段 3 的物理合并，逻辑分层不变。

**真正的「二选一」发生在阶段 3 的主形态选型：**

| 主需求 | 选择 |
|---|---|
| 结构化 BI 为主、看板多、并发高 | 数仓（ClickHouse/BigQuery/Snowflake）+ CDC |
| 多源、半结构化、ML 并重 | 湖仓（Iceberg/Delta + Spark/DuckDB） |
| 仅文档类（合同/证书/审计报告） | 对象存储 + 元数据索引（不必上湖） |

**并存约束（防止数字打架与成本失控）**
1. 禁止双写：交易库为唯一写入真相，其余层单向 CDC/批量同步。
2. 指标口径唯一：语义层只保留一份定义，阶段 2/3 的物理表由同一逻辑模型生成。
3. 湖仓不做实时服务层（延迟/成本不匹配）；分析库不做长期归档（容量爆炸）。
4. 每层明确 owner、保留期、刷新 SLA 与数据质量监控。

**阶段 1 与阶段 2/3 的关系（同样可并存）**

- **逻辑角色长期保留**：指标定义、provider 契约、评估快照与服务接口不会因为上了分析库/湖仓而消失；阶段 2/3 只是增加物理承载。
- **物理承载可迁移**：聚合表可从交易库迁至只读副本/分析库，provider 切换数据源即可，引擎与契约不变。
- **权威快照留在交易库**：评估结果要被审批、动作、回滚引用，必须保持事务一致性；阶段 3 只保存历史副本或脱敏聚合，不承载权威评分。
- **典型并存形态**：阶段 1 聚合表继续服务评估与动作；阶段 2 服务租户内低延迟报表；阶段 3 承担跨源历史与 ML。
- **反模式**：上了阶段 2/3 就删除阶段 1 的聚合与快照 → 评估失去事务一致性与可追溯性；或评分强依赖湖仓同步，导致 `as_of` 口径漂移。

#### 19.10.6 阶段 1 落地评估（2026-12-06 取证结论）

**结论：现阶段不需要新建物化聚合；「评估快照」按正确性要求随评分引擎（M3）实现，不作为独立存储阶段。**

取证范围（只读）：`meta/architecture.db`（205 MB / 450 表）、`data/app.db`（10 MB / 382 表）、`data/warehouse.db`（WMS 应用库）。

| 表 | 行数 | 说明 |
|---|---|---|
| `deliveries` / `delivery_lines` | 0 / 0 | 无收货数据 |
| `purchase_orders` / `purchase_order_lines` | 23 / 22 | 采购单据量极小 |
| `vendor_invoices` | 2 | 发票异常率样本不足 |
| `sales_orders` / `customer_invoices` | 19 / 0 | 销售侧同样极小 |
| `cases` | 0 | 无质量/服务事件 |
| `items` / `party_relations` | 43 / 16 | 主数据量级 |

> 205 MB 主要来自审计与元数据表：`audit_logs` 144,011、`import_staging_rows` 35,107、`task_events` 25,650、`relationships` 11,307、`business_objects` 6,456，**不是业务交易数据**。`data/app.db` 业务表全为 0 行；`warehouse.db` 为 WMS 库，无分析表。

耗时与索引事实：
1. `item.spend`（PO 行 + 订单 + 币种 JOIN + 状态过滤）全量窗口 **0.3 ms**；
2. OTD / 拒收率 / 发票异常率因数据为 0 或极少，直接走 `missing` 分支，无可测量负载；
3. provider SQL 所需索引均已存在（`idx_delivery_planned_date`、`idx_vendor_invoice_supplier_status`、`idx_purchase_order_supplier_date` 等）；
4. 线性估算：1000 个对象 × 10 个指标 × ≈1 ms ≈ 10 s，属可接受的批处理量级；仅当要求单次评分秒级交互时才需要预聚合。

评估表状态：`evaluation_template` / `indicator` / `plan` / `plan_subject` / `score` / `result` / `adjustment` / `action` 在本地各库均**不存在**，功能尚未建表，处于设计阶段。

处置结论：
1. **不建**物化聚合表、不注册 aggregate 定义、不做预刷新。
2. **保留** `analytical_engine` / `aggregate_manager` 作为按需启用的底座，命中 §19.10.3 阈值再启用。
3. **快照照做**：`evaluation_score` 存 `raw_value / as_of / quality_flag / source_doc`，`evaluation_result` 存 `as_of / calc_version`（§0-10 可复现要求），随 M3 评分引擎实现。
4. **复审触发**：上线前或接入真实租户数据后，对部署库（`SQLITE_DB_PATH` 指向库）重跑同一探测；命中 §19.10.3 任意 2 条阈值时再启动阶段 1 的物化聚合。
5. **数据边界**：本地数据不代表生产，最终定档前须在部署环境复核行数与耗时。

#### 19.10.7 备选方案与否决理由

| 方案 | 否决/保留理由 |
|---|---|
| 直接上湖仓 | 当前数据量、数据源数量、团队治理能力均不满足；易形成数据沼泽与治理债 |
| 直接上云数仓 | 成本与运维投入与评估负载不匹配；低并发批处理用不上其弹性 |
| 每租户独立分析库 | 运维与迁移成本随租户数线性膨胀，暂不采用 |
| 仅靠交易库不预聚合 | 评估全表扫描会与交易写入争锁，随数据增长不可持续 |

#### 19.10.8 后果

- **正面**：零新增基础设施；指标可追溯；迁移时只换 provider 背后数据源，不动引擎。
- **负面**：同库分析仍受 SQLite 单写者限制；跨租户基准能力缺失；聚合表需要刷新调度与新鲜度监控。
- **中性**：阶段 2/3 的形态选型被推迟到有真实数据支撑时，避免过度设计。

#### 19.10.9 复审触发

命中 §19.10.3 任意 2 条，或出现以下产品路线变化时复审本 ADR：
- 要求跨租户行业基准/排名；
- 接入外部 ESG/征信数据；
- 上线 AI 分析代理或预测式供应商风险；
- 评估频率升级为日/实时。

---

## 20. 修订记录

| 版本 | 日期 | 变更 |
|---|---|---|
| v0.1 | 2026-12-05 | 初版：对象模型、执行模式、三类适配器、动作目录、验收用例 |
| v0.2 | 2026-12-05 | 增加 SSOT / 规范 / 元数据驱动审视；回写 `weight_snapshot`、强类型外键、物料 ABC 口径；补充实现方案、测试方案与 DoD |
| v0.3 | 2026-12-06 | 明确属性承载：`abc_class` 物理列、计划策略独立对象、安全库存 `item_attribute_values`；规则只做解析/计算，不作为存储 |
| v0.4 | 2026-12-06 | 新增 §19.8 评价维度与指标库细化方案：供应商/客户/物料维度候选、provider 实施顺序（P0/P1/P2）、权重模板建议、注册前置与否决/缺失策略 |
| v0.5 | 2026-12-06 | 新增 §19.10 分析存储 ADR：现阶段不单独建数仓/数据湖；触发阈值、阶段 1/2/3 路线；明确阶段 2（分析服务层）与阶段 3（湖仓/数仓）可并存，二选一仅发生在阶段 3 主形态选型 |
| v0.6 | 2026-12-06 | 新增 §19.10.6 阶段 1 落地评估：基于本地库真实行数与 provider 耗时，结论为现阶段不建物化聚合（快照随评分引擎实现）；记录取证数据与部署环境复审触发 |