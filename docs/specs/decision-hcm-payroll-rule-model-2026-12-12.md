# HCM 薪酬规则模型边界 + 单一事实/元数据驱动审视

> v1.0 · 2026-12-12 · 性质：**决策建议（规则模型边界 D1–D3；SSOT/元数据整改 D4–D9；不改 B1 范围）**
> 输入：
> - [B1 薪酬输入与导出规格](file:///d:/filework/excel-to-diagram/docs/specs/spec-hcm-payroll-b1-2026-12-12.md)（v1.4，已落码 T1–T7 + v542）
> - [HCM roadmap](file:///d:/filework/excel-to-diagram/docs/specs/roadmap-hcm-2026-12-10.md)（Phase B / B1）
> - 定价元模型：[rate_type.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/rate_type.yaml) · [rate_record.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/rate_record.yaml) · [calc_procedure.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/calc_procedure.yaml) · [pricing_service.py](file:///d:/filework/excel-to-diagram/meta/services/pricing_service.py)
> 边界：本文只给模型边界与整改清单，不新增薪酬对象、不改 B1 已冻结的报文契约。
> 结论：**薪酬计算不做通用条件规则引擎**；但「费率/资格/阶梯/取值」这层应复用定价条件元模型。B1 阶段先做 SSOT 与元数据整改（P0 两项），规则模型收敛放到计薪引擎立项时（B2）。

---

## 0. 决策总表

| # | 议题 | 裁定 | 影响面 | 可逆性 |
|---|---|---|---|---|
| D1 | 薪酬计算是否整体做成通用规则模型 | **不做**。保留「专用计薪引擎 + 可配置要素/参数」；条件技术只承载无状态求解 | 架构 | 高 |
| D2 | 费率/资格/阶梯/取值怎么建 | 收敛到既有定价元模型（`rate_record` + `scale` + `hit_policy` + `pricing_determination`）；**禁止**再新增第三套 HCM 规则表 | 后续 B2 | 中 |
| D3 | 状态层（期间/批次/重算/舍入/税基/多币种） | 一律专用服务 + 状态机，**不进条件模型** | 后续 B2 | 高 |
| D4 | `item_code` 五套定义 | 只保留「`payroll_items` 字典（运行期真源）+ YAML 枚举声明（生成 CHECK）」；`ITEM_CODES`/`_LEGACY_*` 降级为迁移期回退并加守卫 | P0，B1 收尾 | 高 |
| D5 | 计量单位三套定义 | 与 D4 同法：枚举 `payroll_line_unit` 为唯一真源，回退表删除或加「仅旧库」守卫 | P0 | 高 |
| D6 | 币种三源 + 静默降级 | 币种一律走 `currencies` 主数据；缺失/停用**显式失败**（`PAYROLL_CURRENCY_NOT_FOUND`），删除 `'CNY'` 兜底 | P1 | 中 |
| D7 | 导出对账口径 | `EXPORTED` 与 `exported_at` 只由周期回调唯一写；批次与周期复用同一个 `now`；快照 join 过滤方案 `status='ACTIVE'` | P1 | 中 |
| D8 | 状态机元数据化 | 批次状态、`payroll_item` / `payroll_export_profile` 补 `transitions` 或显式声明「无状态机」；`ensure_period` 落 `OPEN` 走 `apply_state` | P1 | 高 |
| D9 | 前端入口/租户声明缺口 | 6 个新 BO 均 `skip_auto_menu` 且无 `category_config`；3 个对象无 `tenancy:` 声明 —— 需显式补声明或写明理由 | P2 | 高 |

---

## 1. 竞品事实：条件技术只做「资格 + 取值」，计算仍是专用引擎

| 产品 | 规则抽象 | 条件表达 | 业务可配 | 关键限制 |
|---|---|---|---|---|
| Oracle Fusion Payroll | element + eligibility + calculation rule（Flat/Factor）+ calculation factor + value definition + Fast Formula | 资格=条件记录式；Values Defined by Criteria=条件树+优先级+默认值 | 是 | 公式是过程式 DSL；retro 仅对启用 element 生效 |
| Workday Payroll | pay component + Calculation（arithmetic/lookup/conditional）+ 计算因子（限额、proration、retro 开关） | 资格行内 AND、跨行 OR；Conditional Calculation 原生 IF…THEN | 是 | 无通用事件-动作编排；retro 用「当前资格套历史生效日」 |
| SAP HCM / EC Payroll | wage type + processing class + PCR（PE02）+ schema + 常量表 T511K | PCR 按「工资项 × 员工子组」分支；常量带生效日 | 顾问级 | 执行顺序由 schema 硬定；**条件技术只用于 SD 定价** |
| Dayforce | earning code + Payroll Policies（有序规则序列） | 规则按固定顺序执行 | 实施配置 | 顺序耦合强，不可任意组合 |
| ADP / Paylocity / Gusto | earning code + processing/detType | 低（Gusto 无条件表达式） | 部分 | 规则多在工时侧；税由引擎内建 |

两个反证：SAP 自有 BRFplus 决策表却不用于薪酬；Oracle 的条件表达式只用于资格/取值，金额生成仍走 Fast Formula。**「条件-动作」是跨域通用抽象，但薪酬的价值不在条件组合，而在状态层。**

来源：
- Oracle：[Calculation Value Definitions](https://docs.oracle.com/en/cloud/saas/human-resources/fapuk/calculation-value-definitions.html) · [Fast Formulas](https://docs.oracle.com/en/cloud/saas/human-resources/fapuk/overview-of-using-fast-formulas.html) · [Retroactive Pay](https://docs.oracle.com/en/cloud/saas/human-resources/fapid/how-retroactive-pay-is-calculated.html)
- Workday：[Create Earnings and Deductions](https://doc.workday.com/admin-guide/en-us/payroll/earnings-deductions-and-other-calculations/create-earnings-and-deductions/dan1370797367682.html) · [Pay Component Eligibility](https://doc.workday.com/admin-guide/en-us/payroll/earnings-deductions-and-other-calculations/concepts-earnings-and-deductions/concept--pay-component-eligibility.html)
- SAP：[Payroll Schema / Rule Basics](https://sapinsider.org/understand-payroll-wage-type-processing-payroll-schema-and-rule-basics/) · [Pricing and the Condition Technique](https://www.sap-press.com/pricing-and-the-condition-technique-with-sap-s4hana_6121/) · [Retrocalculations](https://sapinsider.org/understanding-and-managing-payroll-retrocalculations/)
- 通用抽象：[Stripe 阶梯定价](https://docs.stripe.com/subscriptions/pricing-models/tiered-pricing) · [Kill Bill catalog](https://killbill.io/platform/catalog-pricing)

---

## 2. 为什么不能整体通用化：状态层不可条件化

1. **期间与追溯**：retro 重算历史只出差额、不覆盖原结果，条件求解器无「期间」概念。
2. **累计/限额/欠款**：pay accumulation、arrears、抵扣优先级跨期间，天然有状态。
3. **舍入与截断顺序**：舍入是独立算子且必须在计算步骤之后按序执行；`{条件 → 动作}` 无序。
4. **税基/社保/多司法区/多币种**：规则随司法区变更，且与外部引擎（BSI/本地税局）耦合。
5. **成本分摊与过账**：与总账、组织维度联动，不属于「金额生成」。

→ 条件技术只能做**无状态求解器**：资格判定、费率取值、阶梯分解、列映射。

---

## 3. 平台现状：三套半规则表达 vs 定价四层

| 侧 | 表达力 | 证据 |
|---|---|---|
| 薪资项口径 | 仅三分类声明（FIXED/INPUT/COMPUTED），无条件/阶梯/优先级/生效期 | [payroll_item.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/payroll_item.yaml) |
| 计件规则 | 有 `tier_mode`（单维累进）、`priority`、`effective_from/to`、`org_id`；匹配维度固定「工序/物料 + 组织」 | [piece_rate_rule.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/piece_rate_rule.yaml) |
| 加班倍率 | 三档 JSON 常量 + `calendar_day.ot_rate` 可覆盖一层 | `attendance_work_time_systems.ot_rates` |
| 计件参数 | 全局标量（5 个 `attendance_piece_*`），无生效期/组织维度 | [piece_rate_service.py](file:///d:/filework/excel-to-diagram/meta/services/piece_rate_service.py) |
| 定价侧 | 四层：条件类型 → 条件记录（keys/hit_policy/scale）→ 访问序列 → 计算过程（算子注册表）+ 判定 seq/优先级/生效期 | [rate_record.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/rate_record.yaml) · [pricing_service.py#L393](file:///d:/filework/excel-to-diagram/meta/services/pricing_service.py#L393) |

返利已直接复用 `rate_type/rate_record`，说明该元模型具备跨域复用能力。

---

## 4. 复用边界（D2 / D3 的判定依据）

**可复用**：条件类型 ≈ 费率项/工资项口径；条件记录 ≈ eligibility / T511K 常量 / lookup table；访问序列 ≈ 取值检索；计算过程 ≈ 要素处理顺序；阶梯 + 优先级 + 生效期已是成熟范式。

**不可复用**：期间、余额/累计、retro、舍入顺序、税基/多币种、成本分摊（§2 五条）。

**复用前三项缺口（B2 前置）**：
1. `key_schema` 只表达主数据键组合 → 需扩到员工属性 / 组织 / 工时制度维度；
2. 判定语义不统一：定价侧「含下不含上」+ `pricing_determination` 用 score→seq，HCM 侧按 priority 分层 → 需先定一种；
3. 缺谓词层：`ConditionEvaluator` 白名单不含 HCM 字段，扩表而非复写。

---

## 5. 单一事实（SSOT）审视

**已合规（可作为范本）**：`LINE_DTO_KEYS` 唯一派生白名单（`payroll_export_profile_service.allowed_source_fields()`）；`payroll_period` 状态常量由 YAML `transitions` 派生（6 对象里唯一）。

| 级别 | 缺口 | 证据 | 裁定 |
|---|---|---|---|
| P0 | `item_code` 五套定义：YAML 枚举声明 / `ITEM_CODES` / `_LEGACY_CALC_TYPES` / v537 SEEDS / 列级 CHECK | `attendance_payroll_export_service.py:55`、`payroll_item_service.py:31`、`v537:110`、`generated_schema.sql:679` | 只留「字典 + YAML 枚举」，其余降级为回退并加「仅旧库」守卫 + 集合相等测试 |
| P0 | 单位三套：`payroll_line_unit` 枚举 / `_LEGACY_UNITS`（5 值）/ 两处 CHECK | `payroll_item_service.py:47`、`v490:194`、`v520:54` | 同 D4；`PIECE` 等不得靠回退静默合法 |
| P1 | 币种三源且可静默降级：`'CNY'` 常量 / 员工关系 / 方案；`currencies` 缺失返回空集、方案币种不校验 `status` | `attendance_payroll_export_service.py:72`、`:143`、`:159` | 缺失即失败，删除 CNY 兜底 |
| P1 | `EXPORTED` 三处写（批次/汇总/周期），两个时间戳各自取 `now` | `attendance_payroll_export_service.py:593`、`:599`、`:602`、`payroll_period_service.py:168` | 周期 `exported_at` 由回调唯一写，复用同一 `now` |
| P1 | 快照 join 不过滤方案 `status` → 停用方案可被冻结进明细 | `attendance_payroll_export_service.py:349` | join 增 `status='ACTIVE'` |
| P1 | 外码缺失静默回落内部码（仅告警） | `attendance_payroll_export_service.py:687` | 可接受（旧库等价），但需在 header 标注 `external_code_source` |
| P2 | `city` 双标识：明细快照存 `code`，`payroll_profile_service` 用 `social_insurance_city_id` | `attendance_payroll_export_service.py:345`、`payroll_profile_service.py:101` | 快照侧统一存 code 并在注释固定「导出用 code、计算用 id」 |
| P2 | 计件 `ITEM_PIECE_*` 常量两处同值 | `piece_rate_service.py:35`、`attendance_payroll_export_service.py:49` | 单一常量模块 |

**未发现**：按 `item_code` 写死金额数值规则的分支（金额只由 `calc_type` + 入参决定）；`LINE_DTO_KEYS` 之外的报文白名单。

---

## 6. 元数据驱动审视

| 级别 | 缺口 | 证据 | 裁定 |
|---|---|---|---|
| P0 | 6 个新 BO 全 `skip_auto_menu` 且无 `category_config`（前端无入口、无菜单登记理由） | `payroll_item.yaml:358`、`payroll_period.yaml:358`、`payroll_export_profile.yaml:356`、`employee_payroll_profile.yaml:583`、`social_insurance_city.yaml:247`、`attendance_payroll_input_line.yaml:461` | Phase A 无页面需求则显式写「skip 理由」，有需求则补 `category_config` |
| P1 | 3 个对象缺 `tenancy:` 声明（`attendance_payroll_input_line` / `employee_payroll_profile` / `social_insurance_city`） | 三份 YAML 头部 | 补声明，避免租户过滤靠服务自觉 |
| P1 | `payroll_period` 无 `org_scope` 却写 `org_id`；`employee_payroll_profile` 无 `org_scope` | `payroll_period_service.py:117` | 二选一：补 `org_scope.mode: direct` 或删列 |
| P1 | 批次状态无 `transitions`；`payroll_item` / `payroll_export_profile` 状态只有枚举无迁移；`ensure_period` 直插 `'OPEN'` | `attendance_payroll_input.yaml:445/453`、`payroll_item.yaml:296`、`payroll_export_profile.yaml:280`、`payroll_period_service.py:118` | 补 `transitions` 或显式「无状态机」；落 `OPEN` 走 `apply_state` |
| P1 | `payroll_items.source_item_code` 是内码/外码契约，却为自由字符串无 `value_help` | `payroll_item.yaml:140` | 绑定 `payroll_item_code` 枚举（与 D4 同源） |
| P2 | `pay_frequency` 有枚举但服务默认值写死 `'MONTHLY'`（3 处） | `payroll_period_service.py:95/120`、`payroll_profile_service.py:273` | 默认值改读枚举 `default_value` |
| P2 | `column_mapping_json` 的 `json_contract` 不含允许源字段枚举，白名单只在代码 | `payroll_export_profile.yaml:233` | 契约里引用 `LINE_DTO_KEYS` 生成，或契约注明「白名单以服务为准」 |
| P2 | `social_insurance_city` / `attendance_payroll_input_line` 未登记 layering `prefix_registry` | `meta/tests/layering_baseline.json` | 补登记或确认无需登记 |
| 合规 | `calc_type` / `tier_mode` / `attendance_piece_*` / `target_system` / `file_format` / `pay_frequency` 均已元数据化或参数化 | 见 §5 证据列 | — |
| 待收敛 | 代码分支：`_OT_TYPE_ITEM` 按加班类型映射项编码、按有无薪选假别编码、`tier_mode` 三处分支 | `attendance_payroll_export_service.py:95/260/490`、`piece_rate_service.py:382/441/684` | 属 D2 范围（B2 随规则收敛） |

---

## 7. 整改路线

**阶段 1（B1 收尾，P0，可独立提交）— 已落地（T9）**
1. `item_code`/单位收敛：字典 + YAML 枚举唯一；`ITEM_CODES`/`_LEGACY_*` 标「仅旧库回退」并加集合相等守卫（spec §9 S1 的落码版）。
   → [payroll_item_service.py](file:///d:/filework/excel-to-diagram/meta/services/payroll_item_service.py) 区分「旧库整体未播种」（回退）与「本租户缺项 / 枚举已声明无值」（`PAYROLL_ITEM_DICTIONARY_EMPTY` / `PAYROLL_UNIT_ENUM_EMPTY`，一律失败）；导出服务删除 `rules['source_codes'] or ITEM_CODES` 兜底；`test_payroll_item_service.py` 增四源集合相等（YAML 枚举 / `ITEM_CODES` / v537 SEEDS / 列级 CHECK）+ 回退守卫用例。
2. 6 个 BO 的 `skip_auto_menu` 理由与 `tenancy:` 声明补齐（纯元数据，无行为变更）。
   → 6 个 YAML 补 skip 理由注释；`employee_payroll_profile` / `social_insurance_city` / `attendance_payroll_input_line` 补 `tenancy: tenant`；`tenant_tables_generated.py` 重生成（+12 张表分类，含他域 freight 两表）。

**阶段 2（B1 后补，P1）— 已落地（T10）**
3. 币种显式失败（删 CNY 兜底）；4. 导出时间戳单一写入 + 快照过滤 `ACTIVE`；5. 状态机 `transitions` 补齐；6. `source_item_code` 绑枚举；7. `org_scope` 二选一。
   → [attendance_payroll_export_service.py](file:///d:/filework/excel-to-diagram/meta/services/attendance_payroll_export_service.py) 新增 `resolve_export_currency`：员工薪资关系声明 > 方案币种，同批多币种 `PAYROLL_BATCH_MULTI_CURRENCY`，缺失 / 停用一律 `PAYROLL_CURRENCY_NOT_FOUND`；`CNY` 降级为 `_LEGACY_EXPORT_CURRENCY`，仅 `currencies` 主数据表整体不存在（旧库 / 最小夹具）时回退。导出回调 `_mark_period_exported(..., exported_at=now)` 与 [payroll_period_service.mark_exported](file:///d:/filework/excel-to-diagram/meta/services/payroll_period_service.py) 复用批次同一 `now`；快照 join 增 `c.status='ACTIVE'` / `ep.status='ACTIVE'`。`attendance_payroll_input.yaml` 补 `transitions`（build / rebuild / export，DRAFT 为创建初始态）；`payroll_item` / `payroll_export_profile` 的 `status` 显式声明「无状态机」（主数据开关）；`payroll_item.source_item_code` 绑 `payroll_item_code` 枚举 value_help；`payroll_period.yaml` 补 `org_scope`（mode: direct / field: org_id）。`test_attendance_payroll_export_service.py` 增 5 条守卫用例（币种缺失 / 停用 / 方案币种非法 / 时间戳一致 / 停用快照不冻结），51 绿。
   说明：`ensure_period` 落 `OPEN` 无法走 `apply_state`（平台 `transitions` 无空 `from`，迁移只作用于已存在行），已在 YAML 注明「OPEN = 创建态」，其余迁移一律走 `apply_state`。

**阶段 2.5（B1 收尾，P2）— 已落地（T11）**
- 默认值单一来源：`pay_frequency` 三处写死 `'MONTHLY'` 改为读 YAML `Field.default`（[payroll_item_service.declared_default](file:///d:/filework/excel-to-diagram/meta/services/payroll_item_service.py)，registry 懒加载；`PAY_FREQUENCY_FALLBACK` 仅元数据不可用回退），[payroll_period_service.ensure_period](file:///d:/filework/excel-to-diagram/meta/services/payroll_period_service.py) 与 [payroll_profile_service.create_profile](file:///d:/filework/excel-to-diagram/meta/services/payroll_profile_service.py) 共用。
- 计件三常量单一来源：`ITEM_PIECE_RATE_AMOUNT` / `ITEM_PIECE_RATE_RETRO` / `ITEM_PIECE_OT_PREMIUM` 只在 [piece_rate_service.py](file:///d:/filework/excel-to-diagram/meta/services/piece_rate_service.py) 定义，导出服务改 import（不重复定义）。
- `city` 双标识固定：`_profile_snapshots` 注释明确「导出用 code、计算用 id（`social_insurance_city_id`）」。
- 外码回落可观测：报文 header 增 `external_code_source`（`DICTIONARY` / `INTERNAL_FALLBACK`），外码缺失仍以 warnings 列明。
- `column_mapping_json` 契约注明：源字段白名单唯一真源 = `allowed_source_fields()`（由 `LINE_DTO_KEYS` 派生），契约不重复声明。
- layering `prefix_registry`：`social_insurance_city` / `attendance_payroll_input_line` 无独立服务模块（分别由 `payroll_profile_service` / `attendance_payroll_export_service` 承载），**确认无需登记**（`test_layering_contract` 绿）。

**阶段 3（B2 计薪引擎立项时）**
8. 按 D2 把费率/资格/阶梯收敛到定价元模型，先补 §4 三项缺口；9. 状态层（期间/retro/累计/舍入/税基）单独立服务，不进条件模型。

---

## 8. 对 B1 规格的影响

- B1 范围不变（只做薪资输入与导出）；D1–D3 属架构裁定，不新增迁移。
- 新增待办：T9 = 阶段 1（P0 收敛 + 元数据声明）；T10 = 阶段 2（P1 对账与状态机）。两项都不改报文契约，向后兼容。

## 9. 风险与反证

- 若客户要求「自定义工资项公式」，D1 的「不做通用引擎」需要局部让路：届时按 Workday 式「计算规则对象」立项，仍限定为无状态金额生成 + 强制顺序 + 舍入算子。
- 若强行把状态层塞进条件模型，会重演 SAP「有 BRFplus 却仍靠 schema」的局面：可配性提升有限，对账歧义反而增加。
- P0 收敛的风险点：旧库（未跑 v537/v490 种子）依赖回退才能跑 → 守卫必须区分「旧库」与「字典缺项」，后者一律失败。