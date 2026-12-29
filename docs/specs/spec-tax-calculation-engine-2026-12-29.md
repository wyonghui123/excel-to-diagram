# 税务计税引擎细化设计（确定之后：计算、舍入、聚合、试算、路由）

> 版本：v0.1（2026-12-29）
> 状态：**细化设计（待实现，受门禁 G1 制约）**
> 上游基线：[spec-tax-module-detailed-design-2026-12-29.md](spec-tax-module-detailed-design-2026-12-29.md)（v0.2）、[plan-tax-module-implementation-2026-12-29.md](plan-tax-module-implementation-2026-12-29.md)、[plan-tax-module-metadata-driven-2026-12-29.md](plan-tax-module-metadata-driven-2026-12-29.md)、[research-tax-calculation-engines-2026-12-29.md](research-tax-calculation-engines-2026-12-29.md)
> 定位：把「税确定（9 步）产出税行参数」之后的**几何计算**落到可实现粒度——输入输出 DTO、算术口径、舍入/聚合、复合税与含税、配置快照与缓存、trace 契约、模拟器契约、外部引擎路由、性能确定性与任务卡。不推翻上游 RC/MD/DM 裁定。

---

## 0. 契约与门禁

1. **确定与计算分层**：`tax_determination`（选税码/状态/税率/口径）产出 `TaxLineParam[]`；计算层把参数 + 行金额/数量变成 `TaxResultLine[]`（税基、税额、舍入调整）。两层均无 IO（配置/主数据由 service 预先装入上下文）。
2. **算术唯一**：所有 `Decimal` 加减乘除、舍入、最大余数分摊只调用 `meta/core/rounding.py` / `meta/core/amount_kernel.py` / `meta/core/pricing_snapshot.py`；税模块禁止自写 `quantize/round`。
3. **硬依赖 G1（金额层 WP12）**：`compute_document_tax`、`tax_rounding_level`（line/tax_group/document）、`pricing_snapshot` 回放与 `rounding.resolve_rounding_mode(strict=True)` 落地前，本设计中的 E2–E5 任务**仅写代码与单测，不接生产保存路径**（默认 `tax.determination.mode=legacy`）。
4. **不在本设计范围**：税务会计过账、申报取数、电子发票、进项回收（P2）、多币种折算（复用 `currency_convert`）、WHT（P3 独立配置）。

---

## 1. 数据契约（L0，`meta/core/tax_types.py` 新增或在 `tax_determination.py` 内以 dataclass 定义）

### 1.1 输入

```python
@dataclass(frozen=True)
class TaxLineCalcInput:
    line_id: str                         # 调用方行标识（如 customer_invoice_line.id）
    line_seq: int                        # 稳定排序键（缺省用行号）
    line_amount: Decimal                 # 行金额（含义由 price_includes_tax 决定）
    quantity: Decimal | None             # 数量（按数量计税时必填）
    unit_amount: Decimal | None          # 单位金额（按数量口径时使用）
    currency: str
    currency_decimals: int               # currencies.decimal_places（唯一金额精度真源）
    tax_code_id: str | None              # 手工指定税码（可选）
    tax_rate_percent_override: Decimal | None  # 手工税率（可选，记录 trace 标记）
    price_includes_tax: bool             # 行含税标志；单据级标志由调用方折算到行
    manual_override: bool = False        # 手工税行/改码/改率
    source_doc_type: str = ""
    source_doc_id: str = ""
    source_doc_line_id: str = ""
```

```python
@dataclass(frozen=True)
class TaxCalcParams:                    # 确定层输出（每行可展开为多条，P1 一条）
    tax_code_id: str
    tax_status_id: str
    tax_type_id: str
    regime_id: str
    jurisdiction_id: str | None
    registration_id: str | None
    rate_id: str | None
    rate_percent: Decimal                # 取生效税率或 manual override
    basis_mode: str                      # net_amount | gross_amount | quantity（P1 仅前两种+quantity）
    price_includes_tax: bool
    rounding_mode: str                   # 取自 tax_code.rounding，缺省跟随金额层默认
    rounding_level: str                  # line | tax_group | document（tax_code 配置，默认 line）
    line_behavior: str                   # taxable | zero_rate | exempt | reverse_charge | no_tax
    calc_sequence: int = 100             # 预留：复合税/多税行顺序（Workday 组合税码、SAP 条件步骤）
    calc_group_key: str | None = None    # 预留：税 on tax 引用组（P3）
    basis_ref_lines: tuple[str, ...] = ()  # 预留：税基引用其他税行（P3 复合税）
    exemption_id: str | None = None
    manual_override: bool = False
```

### 1.2 输出

```python
@dataclass(frozen=True)
class TaxResultLine:
    line_id: str
    tax_code_id: str
    tax_status_id: str
    rate_percent: Decimal
    basis_amount: Decimal                # 计算所用税基（已按口径取数）
    tax_amount: Decimal                  # 最终落账税额（含聚合分摊后的行级调整）
    tax_amount_pre_round: Decimal        # 舍入前税额（高精度）
    round_adjustment: Decimal            # 落账 - 舍入前（行级调整部分）
    price_includes_tax: bool
    net_amount: Decimal | None           # 含税倒算时的不含税额（不含税时为 None，由调用方保持原值）
    gross_amount: Decimal | None
    rounding_level: str
    rounding_mode: str
    rounding_scale: int                  # = currency_decimals（税额精度）
    trace_ref: str                       # 指向本次判定的 trace 事件 id
```

`TaxCalcOutput = {lines: list[TaxResultLine], totals: dict, adjustments: list[RoundAdjustment]}`；`totals` 含 `basis_total/tax_total`（按 tax_code 与单据两级）。

### 1.3 不变量（单测强制）

- `sum(result.tax_amount) == totals.tax_total`（按单据，所有舍入层级）。
- 不含税：`net_amount + tax_amount == gross_amount`（误差只允许出现在 `round_adjustment` 中且可解释）。
- 含税：`gross = R(gross_base)`，`tax = R(gross × rate / (100+rate))`，`net = gross - tax`；三者和恒等。
- `zero_rate/exempt` → `tax_amount == 0` 且 `basis_amount` 记录原基数（申报需要税基）；`no_tax` → 不产出税行。
- 同输入、同快照、同排序 → 输出逐字节一致（含 `Decimal` scale）。

---

## 2. 计算流程（E 阶段，纯函数 `meta/core/tax_calculation.py`）

```
calculate_taxes(inputs, params_by_line, cfg) -> TaxCalcOutput
```

| 步骤 | 名称 | 行为 | 失败/边界 |
|---|---|---|---|
| E0 | 规范化 | 按 `line_seq, line_id` 稳定排序；`price_includes_tax` 单据标志合并到行；舍入模式 `resolve_rounding_mode(strict=True)`；精度 = `currency_decimals` | 非法舍入模式 → `TAX_ROUNDING_INVALID`；缺币种精度 → `TAX_CURRENCY_META_MISSING` |
| E1 | 参数组装 | 把 `TaxCalcParams` 与对应 `TaxLineCalcInput` 配对；`manual_override` 透传；缺参数的行在严格模式报 `TAX_PARAM_MISSING`，宽松模式产出 `no_tax` 并记 trace | — |
| E2 | 税基取数 | `basis_mode=net_amount`：不含税取 `line_amount`，含税取 `gross/(1+rate)` 对应的净额（由金额层算，不自行除）；`gross_amount`：不含税取 `line_amount`（仅 tax-on-tax P3 使用）；`quantity`：`quantity × unit_amount` | 数量为空 → `TAX_QUANTITY_MISSING` |
| E3 | 行税额预计算 | 不含税：`tax_pre = basis × rate / 100`；含税：`tax_pre = gross × rate / (100 + rate)`；全部高精度 `Decimal`，不舍入 | rate < 0 拒绝（`TAX_RATE_INVALID`）；rate=0 走 zero_rate 语义 |
| E4 | 舍入与聚合 | 按 `rounding_level` 分组：`line` 逐行 `R_tax(tax_pre)`；`tax_group` 按组汇总税基/税额后 `R_tax`，最大余数分摊回行；`document` 按单据+税码汇总后 `R_tax`，最大余数分摊回行；分摊调用 `amount_kernel.allocate`（共享最大余数，权重=行税基或行预税额，按金额层既有契约） | 分组键：`(tax_code_id, normalized_rate, price_includes_tax, currency)` |
| E5 | 合价与守恒校验 | 逐行计算 `net/gross`；校验 §1.3 不变量，不满足 → `TAX_ALLOCATION_INVARIANT_BROKEN`（内部错误，不落单） | — |
| E6 | 组装结果 | 输出 `TaxResultLine` + `adjustments` + `totals` + `engine_version`；每条 line 带 `trace_ref` | — |

### 2.1 聚合舍入细则（E4）

- 分组仅作用于**同一单据**；跨单据不聚合。
- `tax_group` 定义：同 `tax_code_id` + 同有效税率（按 `Decimal.normalize` 口径比较，4 位小数）+ 同含税标志 + 同币种。
- 最大余数：先分配 `floor(share_i)` 分（按税额精度缩放为整数），余数按「小数余数降序，并列按 `line_seq` 升序」逐个加一个最小单位；分摊结果写回 `round_adjustment`。
- `document` 级分摊同理，但以整单各税码汇总税额为被分配总量，按行税基权重分摊到行。
- trace 记录：`group_key`、`group_basis`、`group_tax_pre`、`group_tax_rounded`、每行 `raw_share/final_share`、守恒校验结果。

### 2.2 含税与含税倒算

- 税基为含税额时使用 `gross × rate / (100 + rate)`，**不得**使用 `gross / (1 + rate) × rate`（两式在不同舍入下单列会差一分）。
- `net_amount` 由金额层 `compute_line`/`compute_document_tax` 同源给出；税模块不重复实现。
- `customer_invoice_line` 无 `price_includes_tax` 字段按 RC-11：单据级 `price_includes_tax` 下推行；不可下推时按不含税处理并在 trace 标 `inclusive_source=document_default`。
- 含税单据税额舍入必须走 `R_tax`（R18 修订，金额层 WP4）。

### 2.3 复合税与多税行（P3 预留，本期不启用）

- 数据结构已预留 `calc_sequence`、`basis_ref_lines`、`calc_group_key`；`tax_rules` 与 `tax_codes` 预留 `formula_ref` 空列（仅在 P3 新增，本期不建列，避免无效 schema）。触发条件：首个「税 on 税/组合税码」客户需求或本地化要求。
- P3 实现方向（对齐 Fusion 公式对象 + SAP 条件顺序）：同一行展开多条 `TaxCalcParams`，按 `calc_sequence` 升序执行；`basis_ref_lines` 指向本行此前税行的税额，`basis_amount = 基础税基 + Σ(ref.basis 或 ref.tax)`（由 `calc_group_key` 里的 `basis_include` 决定）；每条仍然逐条调用 E2–E4，最后统一守恒。禁止支持任意表达式/脚本。

---

## 3. 配置快照与缓存（service 层，IO）

`meta/services/tax/tax_config_loader.py`：

```python
@dataclass(frozen=True)
class TaxConfigBundle:
    tenant_id: str
    org_id: str | None
    business_date: date
    regimes: dict[str, ...]; tax_codes: dict[str, ...]; statuses: dict[str, ...]
    rules: dict[tuple[str, str], list[...]]     # 已按 stage 建索引、按优先级排序
    condition_sets: dict[str, ...]; condition_lines: dict[str, list[...]]
    exemptions: list[...]; classifications: dict[...]; rates: dict[...]
    bundle_hash: str
    loaded_at: datetime
```

- **一次加载、整单复用**：单据计算开始时按 `(tenant_id, org_id, business_date)` 加载一次 bundle，所有行共享；禁止逐行查询。
- **快照即冻结**：`pricing-snapshot.v1` 的 tax 段保存 `bundle_hash`、`engine_version`、`rate_id/rate_percent`、`tax_code_id`、`rounding_*` 与结果；重算/回放使用快照内值，不重新取当前配置（G1 `replay_pricing_snapshot`）。
- **缓存策略**：bundle 仅在单次请求内复用；跨请求缓存若启用，key 为 `(tenant_id, org_id, business_date, config_updated_at 最大值)`，不以 `business_date=today` 做永久缓存（跨零点/跨生效日漂移）。配置变更通过既有 audit/updated_at 失效。
- **配置错误**：规则/条件/枚举非法时——严格模式 `TAX_CONFIG_INVALID` 中止；宽松模式跳过该规则并记 `rule_config_error`，不静默猜值。

---

## 4. 执行架构与确定性（`meta/core/tax_determination.py` 编排）

1. **纯函数管线**：`determine(ctx, bundle) -> TaxDeterminationResult`；无 DB、无时钟、无随机；`now`/`business_date` 由调用方传入。
2. **固定排序**：
   - 规则候选取数顺序：`priority ASC, effective_from DESC, id ASC`（`priority` 小者优先；**同优先级重复命中违反 hit_policy**，由 `rule_overlap_check` 静态拦截，运行时遇到即 `TAX_RULE_AMBIGUOUS`）。
   - 条件行：`seq ASC, id ASC`。
   - 税行：`calc_sequence ASC, tax_code_id ASC`。
   - 豁免/税率：按 `effective_from DESC`。
3. **短路规则**：
   - 步骤 1–6：某阶段命中即该阶段结束；全部未命中走默认（若默认缺失：适用性/登记类可空缺，税率缺失必须报 `TAX_RATE_MISSING`）；
   - 步骤 4（豁免）在候选税之后、registration/status/rate 之前（RC-02）；`exempt` 命中后仍记录其他步骤为 `skipped(exemption)`，trace 标记；
   - `no_tax` 在步骤 2 结束后短路，不再走 3–9；
   - 手工税码（`manual_override=True`）：步骤 1–5 标 `manual` 跳过，步骤 6 用行给定税码/手工税率（若有）解析；仍走 7–9；trace 顶层 `manual_override=true` 且列出被跳过的步骤。
4. **未命中不是错误**：trace 明确区分 `matched / defaulted / skipped / not_evaluated / error`，不允许把未评估静默写成 0。

---

## 5. Trace / 可解释（与 `rule_trace` 对齐）

`meta/services/tax/tax_trace.py` + `rule_trace` 信封（`rule_trace` 已存在，使用其 `events` 结构与 `rule_ids` 命名）：

- 顶层：`trace_id`, `tenant_id`, `business_date`, `source_doc_type/id`, `engine_version`, `bundle_hash`, `mode`, `manual_override`, `steps[1..9]`。
- 每个阶段事件字段：`stage`, `status`, `candidates[]`（含 `id`, `priority`, `scope`, `evaluated`, `matched`, `reason`, `condition_results[]`）, `selected`, `default_used`, `facts_used[]`, `inputs_hash`。
- 计算结果事件：`line_id`, `basis_mode`, `basis_amount`, `rate_percent`, `tax_pre`, `rounding_mode/level/scale`, `group_key`, `pre_round`, `round_adjustment`, `final`。
- 大小写控制：`full`（定位问题）vs `summary`（单据长期保存，仅保留 selected/原因/totals + bundle_hash）；落库 `tax_determination_trace`（大字段/附件策略同 spec §5.5）。
- 脱敏：trace 不落敏感主数据（统一社会信用代码、银行账号、姓名）；字段白名单同 `audit`。

---

## 6. 模拟器契约（零写入）

`meta/services/tax/tax_simulator_service.py` → `POST /api/v2/tax/simulate`

请求：
```json
{
  "org_id": "org-1",
  "party_id": "party-1",
  "business_date": "2026-12-29",
  "currency": "CNY",
  "price_includes_tax": false,
  "lines": [{"line_id": "L1", "line_amount": "100.00", "quantity": "1", "tax_code_id": null}],
  "trace_level": "full"
}
```
响应：`{ "lines": [TaxResultLine...], "totals": {...}, "trace": {...}, "engine_version": "...", "bundle_hash": "..." }`。

- **与真实单据共用 `determine` + `calculate_taxes`**（同一代码路径，无独立「模拟算法」）。
- 零写入：不创建 `tax_transaction_lines`/trace 持久化（仅内存返回）；不触发单据状态机；不落审计（可选 `TAX_SIMULATE` 调用的轻量操作日志凭据 `operation_log` 既有机制）。
- 权限：复用 `tax_simulate` 权限码（RC-10；无权限返回既有 403 包装，不新建错误码体系）。
- 明确不模拟（对齐 Fusion Simulator 边界）：取消/红冲类应用动作、进项回收（P2）、审批/权限控制项；请求里不承诺模拟这些，响应 `limitations[]` 显式列出。

---

## 7. 外部引擎路由（P2，预留接口）

`meta/core/tax_provider.py`（协议）+ `meta/services/tax/providers/{internal_provider,external_http_provider}.py`：

```python
class TaxProvider(Protocol):
    code: str
    def determine_and_calculate(self, request: TaxEngineRequest) -> TaxEngineResponse: ...
```

- 路由表 `tax_engine_routes`（P2 schema）：按 `(tenant_id, org_id/party scope, country/regime, tax_type)` 匹配优先级，缺省 `internal`；与 NetSuite nexus / D365 Universal Tax Rate API 同思路。
- 统一合同：请求=行集 + 双方地址/登记号/商品分类（P2 字段）；响应=标准税行（`jurisdiction_code`、`tax_code`、`rate_percent`、`basis`、`tax_amount`、`exemption`、`explanation_code`）+ 内容版本 + 响应摘要。外部响应映射到 `TaxResultLine` 后仍过 E4/E5（或外部已舍入时标记 `external_rounded=true`，跳过 re-round、仅做守恒校验）。
- 留痕：保存请求/响应摘要（json 压缩限制长度、敏感字段脱敏）+ `provider_code` + `content_version`；失败降级策略由 control parameter `tax.external.fail_mode ∈ {fail, fallback_internal}` 控制，默认 `fail`（不静默用本地税率替代外部结果）。
- 税务差异复核（采购场景）：保存 `engine_tax_amount` 与 `doc_tax_amount`，提供差异报告查询（Coupa/Sovos 模式），不在本层自动调账。

---

## 8. 性能与扩展

- 复杂度：`O(L × R + L log L)`，`L` 行数、`R` 命中候选规则数（bundle 按 stage/regime 索引后通常个位数）；无 IO。
- 批量：`calculate_taxes` 一次处理整单；大批量导入按单分批（例如每 500 行一单），配置 bundle 复用。
- 全 `Decimal`，禁止 `float` 参与算术；`Decimal` 上下文精度按 `amount_kernel` 既有常量，不在税模块另设。
- 单测/回归：golden 用例（§10）与属性测试（守恒、行序无关、重复执行一致）。

---

## 9. 错误码补充（并入 spec §5.10）

| 错误码 | 触发 | HTTP/处理 |
|---|---|---|
| `TAX_ROUNDING_INVALID` | 舍入模式非法（strict 解析） | 400/422 |
| `TAX_CURRENCY_META_MISSING` | 币种缺少精度 | 422 |
| `TAX_PARAM_MISSING` | 行缺确定参数（严格模式） | 422 |
| `TAX_QUANTITY_MISSING` | 按数量口径缺数量/单价 | 422 |
| `TAX_RATE_INVALID` | 税率 < 0 或非法精度 | 422 |
| `TAX_RULE_AMBIGUOUS` | 同阶段同优先级重复命中 | 500（配置错误，配置门禁应提前拦截） |
| `TAX_ALLOCATION_INVARIANT_BROKEN` | 分摊后守恒校验失败 | 500（内部错误，不落单） |
| `TAX_CONFIG_INVALID` | bundle 构建失败（严格模式） | 500 |

---

## 10. 测试矩阵（golden cases，E 阶段单测必含）

1. 单行不含税 13% → `100 × 13% = 13.00`，gross 113.00。
2. 单行含税 13% → gross 113.00，tax 13.00，net 100.00（与不含税同结果）。
3. 含税 113.00 于 13% 用 `tax=113×13/113` 与 `net=113/1.13` 两式一致性。
4. 零税率：tax=0，basis 保留，line_behavior=zero_rate。
5. 免税：豁免命中 → tax=0、`exemption_id` 入 trace，`skipped(exemption)` 后续步骤。
6. `no_tax`：不产出税行，不进入 totals。
7. 多行同税率 `line` 级：行税额之和 = totals（不聚合）。
8. 多行同税率 `tax_group` 级：整组先舍入再最大余数分摊；行和 = 组税额；记录 adjustments。
9. 多行 `document` 级跨税码汇总分摊：守恒；并列余数按 `line_seq`。
10. 舍入模式矩阵：`round/ceil/floor/half_even/toward_zero`（沿用金额层规范模式）各取边界值（0.5 分、负数红冲）。
11. 手工税码：跳过 1–5，trace `manual_override=true`，仍走 7–9。
12. 手工税率：`tax_rate_percent_override` 生效且 trace 有别于规则命中。
13. 按数量口径：`quantity × unit_amount` 税基。
14. 缺税率：`TAX_RATE_MISSING`（不产出 0）。
15. 确定性：打乱输入行序 → 输出按 `line_seq` 一致；重复执行同结果。
16. 模拟器与单据同源：同一输入 simulate 结果 == 单据计算路径结果（逐字段）。
17. 快照回放（G1 就绪后）：改配置/税率后，用旧快照回放结果不变。
18. 复合税（P3 占位用例，本期 skip）：税 A 的税基含税 B。

---

## 11. 任务细化（EC 任务卡，细化 M0–M3；依赖 G1）

| 任务 | 文件落点 | 内容 | DoD |
|---|---|---|---|
| EC-01 | `meta/core/tax_types.py`（或 `tax_determination.py` 内附属） | §1 输入输出 DTO、`TaxCalcParams`、不变量断言辅助 | dataclass 冻结、无 IO；单测类型构造 |
| EC-02 | `meta/core/tax_calculation.py` | E0–E6 纯函数 + `tax_group`/`document` 聚合调用金额层 | §10 用例 1–17 通过（G1 前用金额层当前能力的最小封装 + 测试桩，G1 后切换真实 `compute_document_tax`） |
| EC-03 | `meta/core/rounding.py` / `amount_kernel.py`（G1 归属） | 确认并复用 `resolve_rounding_mode(strict)`、`R_tax`、最大余数 `allocate`；若缺能力补金额层（属 WP12 范围，不重复实现） | 金额层单测通过；税模块无自写 quantize（grep 断言） |
| EC-04 | `meta/services/tax/tax_config_loader.py` | `TaxConfigBundle` 批量构建、索引、`bundle_hash`、单请求复用；错误严格/宽松处理 | 无逐行查询（N+1 检测）；bundle 单测 |
| EC-05 | `meta/core/tax_determination.py` | 9 步管线落地，接入 §4 排序/短路/手工覆盖；输出 `TaxDeterminationResult`（含 `params_by_line`） | 单测覆盖每阶段命中/默认/跳过/歧义；纯函数断言（无 db import） |
| EC-06 | `meta/core/tax_condition_eval.py` | 条件集求值（复用 `rule_predicate.OPERATOR_SPECS`），返回逐条件结果供 trace | 算子白名单外拒绝；条件结果顺序稳定 |
| EC-07 | `meta/services/tax/tax_trace.py` | trace 构建（full/summary）、事件结构对齐 `rule_trace`、脱敏白名单、大小写限制 | 序列化结构单测；无敏感字段断言 |
| EC-08 | `meta/services/tax/tax_determination_service.py` | resolve 入口（供 `pricing_determination_service._resolve_tax_for_line` 委托）、单据提交路径、快照税段组装 | 服务层测试；legacy/新路径开关 `tax.determination.mode` |
| EC-09 | `meta/services/tax/tax_simulator_service.py` | 模拟器（零写入）与权限码接线；`limitations[]` | 模拟器与单据同源一致性测试；无副作用断言 |
| EC-10 | `meta/services/tax/tax_settings.py` | 控制参数集中（已由 RC-08 定义，补 `tax.external.fail_mode`、`tax.calculation.strict`） | 参数读取单测；无散落常量 |
| EC-11 | （P2）`meta/core/tax_provider.py` + `meta/services/tax/providers/*` + `tax_engine_routes` schema | 外部引擎路由与统一合同、响应映射、留痕 | P2 阶段另行细化；本期仅保留协议文件占位或待 P2 建 |
| EC-12 | 测试样例数据 | §10 golden cases 固化为 `meta/tests/` 下测试（用现有 pytest 目录结构但按项目约定执行 `python d:\filework\test.py`，不使用裸 `pytest`） | CI/门禁全绿 |

---

## 12. 与上游文档的同步

- 元数据文档 DM-1 已确认选项 A（复用平台规则原语、**不登记 `RULE_TARGETS`、不纳入平台 `rule_dry_run`**）；本设计据此：条件求值复用 `rule_predicate`，不新增平台规则目标，trace 用 `rule_trace` 信封但税规则自身走「规则变更审计 + 生效前新旧规则 diff 试算」轻治理。
- 本设计不新增 schema 表；`tax_code.tax_rounding_level`、`tax_rules.tax_basis` 等仍依赖 G1/金额层与既有 schema 任务（M0–M2）。
- 变更记录：v0.1（2026-12-29）首版细化。
