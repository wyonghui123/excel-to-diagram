# 税务计税引擎细化设计（确定与计算、舍入聚合、快照、试算、路由）

> 版本：v0.3（2026-12-29）
> 状态：**细化设计（方案定稿；实现受门禁 G1 制约）**
> 上游基线：[spec-tax-module-detailed-design-2026-12-29.md](spec-tax-module-detailed-design-2026-12-29.md)（v0.2，**步骤编号/字段/错误码/控制参数以该文为准**）、[plan-tax-module-implementation-2026-12-29.md](plan-tax-module-implementation-2026-12-29.md)、[plan-tax-module-metadata-driven-2026-12-29.md](plan-tax-module-metadata-driven-2026-12-29.md)（DM-1=A）、[research-tax-calculation-engines-2026-12-29.md](research-tax-calculation-engines-2026-12-29.md)
> 定位：把详细设计 §5.1（步骤 0–11）、§5.4（税基/舍入/快照）、§5.5（规则求值）、§5.6（登记/豁免）、§6.1（模拟器）落到**可直接编码的接口与算法**：模块职责、函数签名、伪代码、字段口径、边界用例、错误映射、任务卡。
> v0.3 说明：A-1…A-7 全部裁决（详见 §14，代码证据见详细设计 §11.3）；权限改双段式（`tax_determination:simulate`）；豁免/applicability 顺序冻结为 `applicability → 豁免 → registration → status → rate`；trace 存储与快照扩展键定案；G1 已核实为「缺 `compute_document_tax`、`pricing_snapshot.py`、`tax_codes.tax_rounding_level` 列」；`rounding.none` 为 `half_up` 旧别名（非不舍入）。
> v0.2 相对 v0.1 的修正：① 删除 v0.1 自拟的 Fusion 式「9 步」编号，全部对齐详细设计步骤 0–11（豁免在步骤 3、规则在步骤 4、税基/计算在步骤 8/9）；② P1 税基只保留详细设计 §5.4.1 的「不含税 / 含税倒算」两种口径，删除 `quantity/gross_amount` 口径与 `TAX_QUANTITY_MISSING`（按数量/复合税移入 P3 预留）；③ 模拟器请求体对齐详细设计 §6.1 单行 `TaxContext`（非批量行数组），端点 `/api/v1/tax/simulate`（平台若统一 `/api/v2` 则平移）；④ 控制参数只用详细设计 §5.11 已定义项（删除 v0.1 自拟的 `tax.external.fail_mode`、`tax.calculation.strict`）；⑤ 规则重复命中不抛 `TAX_RULE_AMBIGUOUS`，按详细设计 §5.5.1 的确定性排序 `priority ASC, effective_from DESC, id ASC` 取第一条，后续记 `lower_priority_shadowed`；⑥ 舍入模式枚举对齐详细设计 §5.4.2 的 8 值。

---

## 0. 契约与门禁

1. **分层职责**：
   - `meta/core/tax_determination.py`（L0 纯函数）：执行详细设计 §5.1 步骤 0–9，产出 `TaxDeterminationResult`（税行参数 + `tax-trace.v1` 步骤载荷）。
   - `meta/core/tax_calculation.py`（L0 纯函数）：执行详细设计 §5.1 步骤 8–9 中的算术/聚合部分（输入 `TaxCalcParams` + 行金额/数量；输出 `TaxResultLine[]`），即本文件 §2 的 E0–E6。
   - service 层（IO）：`tax_config_loader.py` 装 `TaxConfigBundle`；`tax_determination_service.py` 负责解析、写回、快照、投影编排（详细设计 §5.1 步骤 10）；`tax_simulator_service.py`（§6.1）；`tax_trace_service.py`。
2. **算术唯一**：`Decimal` 运算、舍入函数 `round_by_mode`、最大余数 `allocate`、含税倒算 `_inclusive_amounts`、`compute_document_tax`、`pricing-snapshot.v1` 均由金额层（`meta/core/amount_kernel.py` / `rounding.py` / `pricing_snapshot.py`）提供；税模块**禁止**自写 `quantize/round/sorted-by-remainder` 等算术实现，只传参、校验、记录 trace。
3. **硬依赖 G1（金额层 WP12，2026-12-29 核实）**：**已有** `rounding.resolve_rounding_mode/round_by_mode`（8 值；`none/round→half_up`、`down→floor` 为旧别名）、`amount_kernel._inclusive_amounts`（v1/v2）、`compute_line_dual_run`、`compute_line`、`allocate`、`amount_types.TaxContext.tax_rounding_level` 与 `AMOUNT_TAX_ROUNDING_LEVEL` 映射；**缺失** `amount_kernel.compute_document_tax`、`meta/core/pricing_snapshot.py`（build/validate/replay/diff）、`tax_codes.tax_rounding_level`（YAML+DDL+seed+枚举一致性）。缺失项关闸前，E0–E6 与步骤 8/9 **只写代码与单测，不接生产保存路径**；默认 `tax.determination.mode=legacy`（详细设计 §5.1 兼容口径）。关闸任务见主清单 `MT-W0-01…MT-W0-03`。
4. **不在本设计范围**：步骤 10 的过账/事实投影（详细设计 §5.7.3）、步骤 11 进项回收（P2）、申报取数/电子发票、多币种折算（走 `currency_convert`）、WHT（P3）、收付款/审批控制项。
5. **上游冲突处理原则**：本文件与详细设计 v0.2 冲突时以详细设计为准；本文件只补充接口/算法/伪代码/测试细节。金额层接口名以 `spec-pricing-amount-layer-2026-12-28.md` 落地签名为准（不匹配时适配器隔离，不改税模块语义）。

---

## 1. 数据契约（L0，`meta/core/tax_types.py`）

### 1.1 输入（每单据行一条，字段与详细设计 §5.3 的 `context` 对齐）

```python
@dataclass(frozen=True)
class TaxLineCalcInput:
    line_id: int | str                  # = source_line_id（单据行主键）
    line_seq: int                       # 稳定排序键（行号；缺省由 service 用行顺序填写）
    net_amount: Decimal                 # 行不含税净额（已扣行折扣；折扣行为负）
    gross_amount: Decimal | None        # 含税口径时由金额层给出；不含税口径为 None
    quantity: Decimal | None            # P1 仅入快照/trace；不参与税基（P3 按数量计税再启用）
    currency_id: int
    currency_decimals: int              # currencies.decimal_places（唯一金额精度真源）
    price_includes_tax: bool            # 行/单据含税标志（客户发票行无列时按 RC-11 下推，来源入 trace）
    inclusive_source: str = "line"      # line | document | default_false
    manual_tax_code_id: int | None = None
    manual_rate_percent: Decimal | None = None  # 手工税率覆盖（可选；写 trace manual_rate_override）
    manual_override: bool = False       # 行被手工改码/改率/加手工税行
    direction: str = "sales"            # sales | purchase
    source_doc_type: str = ""
    source_doc_id: int | str = ""
```

### 1.2 参数（步骤 0–7 的产物，由确定层输出；详细设计 §5.1 步骤 8/9 的输入）

```python
@dataclass(frozen=True)
class TaxCalcParams:
    source_line_id: int | str
    tax_code_id: int
    tax_status_id: int
    line_behavior: str                  # taxable | zero_line | no_line（详细设计 §3.3，P1 三值）
    tax_treatment: str                  # standard | zero_rated | exempt | out_of_scope
    regime_id: int | None
    jurisdiction_id: int | None
    rate_id: int | None
    rate_percent: Decimal               # 4 位小数口径（tax_rates.rate_percent）；zero_line 缺省 0
    price_includes_tax: bool
    rounding: str                       # tax_codes.rounding（8 模式；详细设计 §5.4.2）
    rounding_level: str                 # line | tax_group | document（优先级见 §1.4）
    exemption_id: int | None = None
    manual_override: bool = False
    reporting_code: str | None = None
    calc_sequence: int = 100            # P3 多税行预留；P1 恒 100
```

`no_line` 的候选在步骤 6 结束即终止、不进入 §2；进入 §2 的只有 `taxable` 与 `zero_line`。

### 1.3 输出

```python
@dataclass(frozen=True)
class TaxResultLine:
    source_line_id: int | str
    tax_code_id: int
    tax_status_id: int
    line_behavior: str                  # taxable | zero_line
    rate_id: int | None
    rate_percent: Decimal
    tax_base_amount: Decimal            # 税基（口径见 §2.2；4 位小数存储口径）
    tax_amount: Decimal                 # 最终落账税额（= 聚合分摊后的值）
    tax_amount_pre_round: Decimal       # 舍入前高精度税额（审计/trace 用）
    round_adjustment: Decimal           # 最终 tax_amount - tax_amount_pre_round
    net_amount: Decimal                 # 含税倒算时由金额层给出；不含税时 = 输入 net_amount
    gross_amount: Decimal               # 不含税时 = net_amount + tax_amount（行级）
    price_includes_tax: bool
    rounding: str
    rounding_level: str
    rounding_scale: int                 # = currency_decimals
    exemption_id: int | None
    manual_override: bool
    reporting_code: str | None
    trace_ref: str
```

`TaxCalcOutput = {lines, totals, adjustments, rounding_level}`：`totals = {tax_base_amount, tax_amount}`（单据级，= 行求和）；`adjustments` 为聚合分摊明细（见 §2.3）。

### 1.4 舍入层级与精度优先级（与详细设计 §5.11 一致）

1. `tax_rounding_level` 取值优先级：显式参数 > 单据策略 > `tax_codes.tax_rounding_level`（G1 新增列）> 控制参数 `AMOUNT_TAX_ROUNDING_LEVEL` > `line`。
2. 舍入模式：`tax_codes.rounding`，缺省跟随金额层默认；8 值取详细设计 §5.4.2，但**已核实 `rounding.py` 中 `none/round` 是 `half_up` 的旧别名、`down` 是 `floor` 别名——`none` 不代表“不舍入”**。落账税额一律舍入到 `currency_decimals`；需要“不舍入”的高精度只用于审计字段（`tax_amount_pre_round`/`tax_base_amount` 4 位口径），不得作为落账值。
3. 舍入精度：`currency_decimals`（税额落账精度）；`tax_base_amount` 4 位小数存储与比较（详细设计 §5.4.1/§5.4.2）。二者不是同一概念，不得混用。

---

## 2. 计算流程（E 阶段，纯函数 `meta/core/tax_calculation.py`）

```python
def calculate_taxes(
    inputs: Sequence[TaxLineCalcInput],
    params: Sequence[TaxCalcParams],     # 与 inputs 按 source_line_id 一一对应（含税行 + zero_line；no_line 不在内）
    *,
    tax_rounding_level: str | None = None,  # 显式覆盖（最高优先级），None 则逐税码取
    strict: bool = True,
) -> TaxCalcOutput: ...
```

### 2.1 E0–E6 步骤定义

| 步骤 | 名称 | 行为 | 失败/边界 |
|---|---|---|---|
| E0 | 规范化 | 校验 `source_line_id` 唯一且 `inputs`/`params` 集合一致（`params` 多于 `inputs` 属配置错误）；按 `(line_seq, source_line_id)` 稳定排序；逐行 `round_by_mode` 严格解析 `rounding`；按 §1.4 定 `rounding_level`；组内若有混合 `price_includes_tax` 标记，拆分为两个子组（防止含税/不含税税基混算，trace 记 `inclusive_split`） | 缺失/重复行 → `TAX_CONFIG_INVALID`；非法 `rounding`/`rounding_level` → `TAX_ROUNDING_INVALID`；缺 `currency_decimals` → `TAX_CURRENCY_META_MISSING` |
| E1 | 参数配对 | 按 `source_line_id` 配对；`manual_override`/`exemption_id`/`reporting_code` 透传；`zero_line` 强制 `rate_percent=0`（若配置了税率行也以 0 计算但保留 `rate_id` 以便申报）、`line_behavior` 保持 | 找不到参数：`strict=True` → `TAX_PARAM_MISSING`；`strict=False` → 跳过该行并在结果 `warnings` 记 `param_missing`（不产出 0 税行） |
| E2 | 税基取数 | `line_behavior=zero_line`：`tax_base_amount = 输入 net_amount`（含税行为 `_inclusive_amounts` 的 net；无净额列时为 `gross` 倒算净额），`rate_percent=0`，`tax_pre=0`；`taxable` 且 `price_includes_tax=False`：`tax_base_amount = net_amount`（4 位口径），`tax_pre = base × rate / 100`；`taxable` 且 `price_includes_tax=True`：调金额层 `_inclusive_amounts(gross_amount, rate_percent, rounding, scale)` 得 `net_amount` 与 `tax_pre_base`，`tax_base_amount = net_amount`（详细设计 §5.4.1） | 含税行 `gross_amount is None` → `TAX_CONFIG_INVALID`（调用方必须先由金额层算 gross）；`rate_percent < 0` 或精度 > 4 位 → `TAX_RATE_INVALID`（税率合法性也由 §7 解析器前置保证） |
| E3 | 含税税额语义 | 含税：`tax_amount_pre_round = gross_amount - net_amount`（使用 `_inclusive_amounts` 高精度返回值；等价公式 `gross × rate / (100 + rate)`，不自行实现）；不含税：`tax_amount_pre_round = net_amount × rate / 100` | `zero_line`：`tax_amount_pre_round = 0` |
| E4 | 舍入与聚合 | `line`：逐行 `tax_amount = round_by_mode(tax_pre, rounding, scale)`；`tax_group`：同单据内按组键 `(tax_code_id, rate_percent.normalize 到 4 位, price_includes_tax)` 汇总 `tax_pre`（含税组先汇总 `gross` 与 `net` 得组税基，见 §2.4）→ 组税额 `round_by_mode(组税基×税率 或 组 tax_pre)` → 调金额层 `allocate(组税额, 行权重)` 分摊回行；`document`：同单据全部税行汇总 → 舍入 → `allocate` 分摊回行 | 分摊权重随金额层冻结口径（默认按行 `tax_base_amount`；零/负基数行仍参与，权重取绝对值，符号随行方向由金额层处理）；分摊总额不守恒 → `TAX_ALLOCATION_INVARIANT_BROKEN` |
| E5 | 净额/含税额回填与守恒校验 | `price_includes_tax=False`：`net_amount = 输入 net_amount`，`gross_amount = net_amount + tax_amount`；`price_includes_tax=True`：`net_amount = gross_amount - tax_amount`（**net 吸收舍入尾差**，保证 `net + tax = gross` 恒等；若金额层 `_inclusive_amounts` 已返回 net，则以金额层返回值为准并校验恒等式）；校验 §2.5 不变量 | 任一不变量破坏 → `TAX_ALLOCATION_INVARIANT_BROKEN`（500，整体不落单） |
| E6 | 组装 | 输出 `TaxResultLine`（`round_adjustment = tax_amount - tax_pre`）、`totals`（行求和）、`adjustments`（每个聚合组的 `group_key/group_base/group_tax_rounded/rows[{line_id, raw_share, final_amount, delta}]`）、`rounding_level` | — |

### 2.2 税基口径表（P1 只有三种路径，对齐详细设计 §5.4.1）

| 输入条件 | 税基 `tax_base_amount` | 税额推导 | 关键约束 |
|---|---|---|---|
| `price_includes_tax=False`（默认） | `net_amount`（已扣折扣的净额；折扣行负值） | `round_by_mode(net × rate/100)` | 统一经金额层 `compute_line` 给出的 `net_amount` |
| `price_includes_tax=True` | 金额层 `_inclusive_amounts` 的 `net_amount` | 金额层 `_inclusive_amounts` 的 `tax`（= `gross - net`） | 必须满足 `net + tax = gross`（4 位小数、容差 0）；禁止税模块自写除法 |
| `line_behavior=zero_line` | `net_amount`（含税则 `_inclusive_amounts` 的 net；rate 强制 0） | `0` | 生成税行并进事实表（申报需要税基）；`tax_status_id` 标记零税率/免税 |
| `line_behavior=no_line` | 不进入 §2；单据行 `tax_amount=0` | — | trace 记 `not_applicable` |

> P1 明确**不支持**按数量计税、`gross_amount` 税基、税 on 税复合税、组合税码（Workday 式多税行）——详细设计 §5.4.1 口径；这些进 P3 预留（§2.6），不得在 P1 代码里留隐式分支。

### 2.3 聚合舍入与分摊（E4 细则）

1. **分组键**：`(tax_code_id, Decimal(rate_percent).quantize(0.0001), price_includes_tax)`；仅在**同一单据**内分组；`zero_line` 也按组参与（其 tax_pre=0，分摊恒为 0）。
2. **组税额计算**：
   - 不含税组：`group_base = Σ tax_base_amount`，`group_tax_rounded = round_by_mode(group_base × rate / 100, rounding, scale)`；
   - 含税组：`group_gross = Σ gross_amount`，先按未舍入 rate 汇总反算（详细设计 §5.4.2：先按未舍入税率汇总 `gross` 反算 `net_total`），`group_tax_rounded = round_by_mode(group_gross - net_total, ...)` 或等价 `round_by_mode(group_gross × rate / (100+rate), ...)`，具体以金额层 `_inclusive_amounts(gross=group_gross)` 为准；
   - 分摊：调用金额层 `allocate(total=group_tax_rounded, weights=[行税基或行预税额，按金额层冻结权重], scale=currency_decimals)`，返回每行 `final_amount`；引擎不自行实现余数排序（若金额层采用最大余数，其并列规则以金额层规格为准；trace 原样记录）。
3. **document 级**：被分配总量 = `round_by_mode(全部应税税行汇总口径, rounding, scale)`（含税行按 §2.3.2 的组总额汇总；不含税行汇总税基后按金额层 `compute_document_tax` 的整单口径，G1 接口定义），权重/分摊由金额层给出；如单据含多个不同舍入模式/精度的税码，禁止跨模式合并（按 `(rounding, scale)` 再拆子组），trace 记 `mixed_rounding_split`。
4. **守恒强制**：分摊后每行 `Σ final_amount == group_tax_rounded`（严格 Decimal 相等）；单据总和 = `Σ group_tax_rounded` = `totals.tax_amount`。任何不等即抛 `TAX_ALLOCATION_INVARIANT_BROKEN`。
5. **双轨试算**：迁移期按详细设计 §5.4.2 保留 `compute_line_dual_run`：新引擎结果为主结果，旧算法结果写入 trace `dual_run{legacy_tax_amount, delta, within_tolerance}`；`delta != 0` 记 WARNING 但不改主结果。

### 2.4 含税倒算边界

- 含税计算必须由 `gross` 出发（不允许把含税金额当 `net_amount` 传入）；`customer_invoice_line` 无 `price_includes_tax` 列，按 RC-11：由单据头标志下推（`inclusive_source=document`），单据头也无则按不含税（`default_false`），均写 trace。
- `gross = 113.00, rate = 13%`：`net = 100.00`，`tax = 13.00`；`gross = 100.00, rate = 13%`：`net_total = 88.4956…`（高精度）、`tax_pre = 11.5044…`，按 `half_up`/2 位落账 `tax = 11.50`、`net = 88.50`（net 吸收尾差，恒等）。
- 含税聚合：先汇总 `gross` 再倒算，不得先逐行舍入再求和（否则整单与行和差一分，详细设计 §5.4.2）。

### 2.5 不变量（单测强制，全部 Decimal 严格相等）

1. `sum(lines.tax_amount) == totals.tax_amount`（所有舍入层级、所有舍入模式）。
2. 每行：不含税 `net_amount + tax_amount == gross_amount`；含税 `net_amount + tax_amount == gross_amount`（输入 gross 原值）。
3. `sum(net_amount) + sum(tax_amount) == sum(gross_amount)`（同单据、同舍入层级；含混合含税/不含税时按各口径定义仍成立）。
4. `tax_amount == tax_amount_pre_round + round_adjustment`。
5. `zero_line`：`tax_amount == 0`、`tax_base_amount` 保留；`no_line`：不产出 `TaxResultLine`。
6. 确定性：输入顺序打乱 → 输出序列按 `(line_seq, source_line_id)` 完全一致；同输入重复执行逐字段一致（Decimal scale 一致）。

### 2.6 已裁决口径（A-1/A-2 覆盖前文概括表述）

1. **`allocate` 精确口径**（已核实 `amount_kernel.allocate`）：总额先按 `decimals/rounding` 规整；份额向零截断；余数按「份额小数绝对值降序 + 原始索引升序」逐最小单位补足；**权重必须非负**、允许 0（零权重行恒得 0）、权重和须 >0（否则抛 `AMOUNT_ALLOCATION_WEIGHT_ZERO`）。
   - 税引擎权重统一传 `abs(tax_base_amount)`；行税额符号由组税额符号决定（红字/折扣行组税为负时，`allocate` 自身按符号对称处理，不得把负权重传入）。
   - 组内全零权重（全为 0 金额行使然）且组税为 0 → 直接全部置 0，**不调用 `allocate`**；全零权重而组税 ≠0 → 抛 `TAX_ALLOCATION_INVARIANT_BROKEN`（属参数/配置错误，EC-02 必须有单测）。
2. **含税倒算双版本**：`_inclusive_amounts` 已存在 v1/v2，由金额层控制参数（如 `inclusive_tax_first`/公式版本）决定，税引擎**不自行选择**，但必须把 `inclusive_formula_version` 写入 trace `ext` 与快照（若快照不允许扩展则仅 trace）。v2：`gross` 先按 `rounding` 舍入到 `currency_decimals`，`tax = round(gross × rate/(100+rate), rounding, tax_mode)`，`net = gross - tax`（net 吸收尾差）；v1（兼容）：`net = round(base/(1+rate), rounding)`，`tax = base - net`。两版均满足 `net + tax = gross`。
3. **`line_behavior=zero_line` 且含税价**：同样经 `_inclusive_amounts` 取 `net`，但税率按 0 处理（税额 0，`net = gross` 舍入）；若含税行为发生，由 E2 明确处理并记 trace。

### 2.7 P3 预留（本期不建列、不写分支）

- 多税行/组合税码/税 on 税：数据结构预留 `TaxCalcParams.calc_sequence`；P3 在同一 `source_line_id` 展开多条参数，按 `calc_sequence ASC, tax_code_id ASC` 执行；税基引用 `basis_ref_lines`（Fusion 公式对象 / SAP 条件步骤思路），但仅支持「引用前序税行税额相加」这一受限形态，不做通用表达式 DSL。
- 按数量计税：`basis_mode=quantity`（`quantity × unit_amount`）与 `gross_amount` 税基均留待 P3 需求触发，不在 P1 schema/error 中出现。

---

## 3. 确定流水线（步骤 0–11 引擎落地口径，编号对齐详细设计 §5.1）

`determine(ctx: TaxContext, bundle: TaxConfigBundle, *, as_of: str = "business_date") -> TaxDeterminationResult`

### 3.1 步骤与职责表（编号 **不新增、不改名**，只补引擎层细节）

| 步骤 | 代码块 | 引擎职责 | 关键输出（进 trace） | 相关详细设计 |
|---|---|---|---|---|
| 0 | 预检 | 校验必填上下文（`org_id`、`direction`、`currency_id`、`business_date` 可推导）；构造 `TaxContext`；解析业务日期 `RC-01`（行 `tax_date` → 单据 `tax_date` → `posting_date` → `invoice_date` → 抛 `TAX_BUSINESS_DATE_MISSING`）；确定业务日历与 `as_of` | `context_snapshot`（脱敏后）、`business_date`、`business_date_source` | §5.1、RC-01 |
| 1 | 税制与候选 | 手工税码则校验 active/方向（`TAX_CODE_INVALID`）并作为固定候选；否则按上下文匹配税制（`regimes` 按 country/direction/effective date），产出候选税种/税码集（P1 单候选路径 + `tax_code` 推导） | `regime_id`、`candidate_codes[]`、`manual_tax_code=true/false`、`suggested_tax_code_id`（手工时规则建议值，不生效） | §5.1 步骤 1 |
| 2 | 供应地与辖区 | 若步骤 4 的 `place_of_supply` 规则尚未执行（详细设计说明其最先执行），先跑 `place_of_supply` 规则集取 `place_basis / jurisdiction`；否则按默认 basis（销售 `ship_to`、采购 `ship_from`）解析辖区 | `place_basis`、`jurisdiction_id`、`rule_hits[place_of_supply]` | §5.1 步骤 2、§5.5 |
| 3 | 候选税码解析 | 按 RC-02 / A-7 冻结顺序：`applicability` 规则（在步骤 4 求值，逻辑上先于豁免）产出/确认候选税码；**无手工税码时**再按 §5.6.2 匹配豁免，命中即用 `override_tax_code_id` 替换候选并**不再复核 applicability**；手工税码跳过豁免（记 `exemption_skipped_manual`） | `suggested_tax_code_id`、`exemption_id`、`suppressed_tax_code_ids`、`skipped_by_rule` | §5.6.2、§5.5.3、RC-02 |
| 4 | 阶段规则求值 | 按详细设计 §5.5.1：阶段顺序 `place_of_supply → applicability → registration → status → rate`（`recovery` 仅在 P2；`place_of_supply` 在步骤 2 前预求值并复用）；每次取 `status=active` ∧ 生效期 ∧ 作用域匹配规则，排序 `priority ASC, effective_from DESC, id ASC`，逐条条件集求值，**命中第一条即停**，后续记 `lower_priority_shadowed`；结果引用对象运行时失效记 `result_invalid` 并继续下一条。**豁免命中后仅继续 `registration/status/rate`，不再执行 `applicability` 复核** | 每阶段 `{candidates[], matched_rule_id, result_type, result_ref_id, skipped_reasons[]}` | §5.5.1–5.5.4、A-7 |
| 5 | 税务登记号 | 第一方（`org_id`→法人 party 映射，缺失记 `first_party_not_mapped`）与对手方（`party_id`）按 `country_id + tax_type + active + 有效期` 查，排序 `is_primary DESC, valid_from DESC, id DESC`；多非主号记 `multiple_registrations` 警告 | `first_party_registration_id`、`counterparty_registration_id`、`effective_registration_role` | §5.6.1 |
| 6 | 税状态与行行为 | 解析 `tax_status`（`tax_codes.tax_status_id` 默认，可被 `applicability/status` 规则覆盖）；派生 `line_behavior/tax_treatment/default_rate_required`；`no_line` 在此短路（不生成税行，trace 记 `not_applicable`） | `tax_status_id`、`line_behavior`、`tax_treatment` | §3.3、§5.1 步骤 6 |
| 7 | 税率解析 | 若 `rate` 规则命中 `rate_row` 则校验其生效期与所属税码一致后直取；否则 `resolve_required_tax_rate(tax_code_id, business_date)`（现有 resolver，`rate_source=external` 未接引擎时抛 `TAX_EXTERNAL_RATE_UNSUPPORTED`）；`zero_line` 可无税率（按 0）；手工税率覆盖优先并标 `manual_rate_override`；`default_rate_required=false` 且无税率 → `rate_percent=0` | `rate_id`、`rate_percent`、`rate_source`、`rule_hits[rate]` | §5.1 步骤 7 |
| 8 | 税基 | 交给 §2 E2/E3（构造 `TaxLineCalcInput` / `TaxCalcParams` 后调用 `calculate_taxes`）；本步骤只决定口径（含税/不含税/zero_line） | `basis_mode`、`tax_base_amount` | §5.4.1 |
| 9 | 计算与舍入 | 交给 §2 E4/E5/E6；装配 `TaxResultLine` | `rounding`、`rounding_level`、`tax_pre`、`tax_amount`、`adjustments` | §5.4.2 |
| 10 | 写回/快照/投影 | **service 层**：写单据行税额、事实行、`tax-trace.v1`、`pricing-snapshot.v1.tax`；期间归属 `resolve_reporting_period`（RC-09）；状态机/锁校验（详细设计 §5.8） | `snapshot_hash`、`trace_id`、`reporting_period_id` | §5.7、§5.8 |
| 11 | 回收 | P2；P1 不执行，trace 记 `recovery_skipped(P2)` | — | §5.1 步骤 11 |

> 说明：引擎实现以**单一 `run_pipeline()`** 顺序编排步骤 0–9；步骤 2 的 `place_of_supply` 规则在步骤 4 统一求值但需在步骤 2 使用其结果——实现上 `place_of_supply` 规则集在步骤 2 前先求值一次并缓存，步骤 4 复用（不重复求值）；若规则结果 `place_basis` 依赖登记/其他阶段（详细设计不允许），不做多轮迭代。

### 3.2 规则求值与条件集（对齐详细设计 §5.5，补充确定性约束）

- 规则取数：`active ∧ effective_from ≤ business_date ∧ (effective_to IS NULL ∨ business_date < effective_to) ∧ (regime_id IS NULL ∨ = 当前 regime) ∧ (tax_code_id IS NULL ∨ = 当前候选)`。
- 排序与短路：`priority ASC, effective_from DESC, id ASC`；首条命中即停，其后候选逐条标 `lower_priority_shadowed`（不参与结果，但 trace 保留以解释覆盖关系）。
- 同优先级重复命中不报错（确定性取 `id ASC` 第一条）；配置期由 `rule_overlap_check`/静态检查给 WARNING，不阻断运行时。
- 条件集求值由 `meta/core/tax_condition_eval.py` 实现，**复用** `rule_predicate.OPERATOR_SPECS`；支持运算符以详细设计 §5.5.2 为准（含 `in/not_in/eq/ne/gte/lte/between/is_null/is_not_null` 与布尔 `eq/ne`），P1 不新增运算符；`value_text` 解析失败按 `false` 并记 trace warning；`tax.rule.strict=true` 时抛 `TAX_RULE_EVAL_ERROR`。
- 条件求值结果结构：`{line_seq, operator, fact_key, fact_value, expected, matched, error?}`，作为阶段事件 `candidates[].condition_results[]` 落 trace。

### 3.3 手工覆盖行为（对齐详细设计 §5.1 步骤 1 L1 与 §5.6.2 第 4 点）

| 场景 | 步骤 1–2 | 步骤 3 | 步骤 4 | 步骤 5–7 | 步骤 8–9 | trace 标记 |
|---|---|---|---|---|---|---|
| 手工税码（`manual_tax_code_id` 有效） | 校验税码 active/方向；固定候选；仍解析辖区（豁免/申报需要） | 跳过豁免匹配；仍计算 `suggested_tax_code_id` 供解释 | `applicability` 规则不得替换手工税码（仅记录建议/跳过原因）；`status`/`rate` 规则在限定该税码时可覆盖状态/税率 | 正常执行（登记号/状态/税率；`manual_rate_percent` 优先于规则/税率行） | 正常执行 | `manual_override=true`、`manual_tax_code_id`、`suggested_tax_code_id`、`exemption_skipped_manual` |
| 手工税率（`manual_rate_percent`） | — | — | — | 步骤 7 直接使用（校验 0–100 且 ≤4 位小数，否则 `TAX_RATE_INVALID`） | 正常执行 | `manual_rate_override=true` |
| 手工新增税行 | — | — | 跳过确定，直接按给定税码/税率/金额进入 §2（金额总量守恒仍受 E5 校验） | — | 正常执行 | `manual_line=true` |

### 3.4 缺省与失败路径（禁止静默 0）

| 场景 | 行为 | 错误/标记 |
|---|---|---|
| 无税制（`no_regime`） | 跳过 `place_of_supply/registration/status/rate` 规则；税状态按 `tax_codes` 派生；税率仍走 `resolve_required_tax_rate` | trace `no_regime=true` |
| 无候选税码且 `applicability` 未产出 | 抛 `TaxCodeNotDeterminedError` | `TAX_CODE_NOT_DETERMINED`（错误详情含 trace 摘要） |
| 阶段规则全未命中 | 按详细设计 §5.5.4 缺省（默认 basis/双方登记/税码默认状态/解析器税率） | 阶段事件 `matched_rule_id=null, default_used=true` |
| `taxable` 且无有效税率 | 抛 `TaxRateMissingError`（现有） | `TAX_RATE_MISSING` |
| 规则结果引用对象运行时失效 | 不应用该结果，标 `result_invalid` 继续下一条；若阶段 required 且最终无结果 → 缺省路径 | trace warning |
| 规则配置非法（条件集缺/停用/空集语义） | 不匹配并记 `condition_set_inactive/empty_condition_set`；严格模式 `tax.rule.strict=true` 对求值异常抛错 | `TAX_RULE_EVAL_ERROR` |
| 外部税率未接引擎 | 抛 `TaxExternalRateUnsupportedError` | `TAX_EXTERNAL_RATE_UNSUPPORTED` |

### 3.5 上下文与因子

- `TaxContext` 字段集合以详细设计 §5.3 为准；条件因子通过 `meta/core/tax_factors.py` 注册至 `rule_fact_catalog` 的 `extension_provider`（DM-1=A：不登记 `RULE_TARGETS`），因子键与详细设计条件行 `fact_key` 一致（`direction/country_id/regime_id/tax_type/party_is_registered/counterparty_country_id/category_id/item_id/amount/quantity/currency_id/...`；以详细设计 §5.3 因子表为唯一清单，不在本文件另造键名）。
- `TaxContext` 快照脱敏：统一社会信用代码/税号仅保留后 4 位或 hash；敏感字段白名单同 `audit`（§5 trace 脱敏）。
- 事实来源说明：因子值只来自调用方传入的 `TaxContext` 与 bundle 内的注册号/分类解析结果；引擎内**不查库、不取系统时间**（`as_of` 由 service 计算后传入）。

---

## 4. 配置快照与缓存（service 层，`meta/services/tax/tax_config_loader.py`）

```python
@dataclass(frozen=True)
class TaxConfigBundle:
    tenant_id: str
    business_date: date
    # 全量按需批量查询后构建的只读视图（dict 以 id 为键）
    tax_codes: Mapping[int, TaxCodeCfg]
    tax_statuses: Mapping[int, TaxStatusCfg]
    tax_regimes: Mapping[int, TaxRegimeCfg]
    jurisdictions: Mapping[int, TaxJurisdictionCfg]
    rules_by_stage: Mapping[str, tuple[TaxRuleCfg, ...]]   # 已按 priority/effective_from/id 排序，stage 内按 regime/tax_code 预分桶
    condition_sets: Mapping[int, ConditionSetCfg]
    condition_lines: Mapping[int, tuple[ConditionLineCfg, ...]]
    exemptions: tuple[ExemptionCfg, ...]                   # 已按特异性/生效期排序（详细设计 §5.6.2）
    tax_classifications: Mapping[int, TaxClassificationCfg]
    rates_by_code: Mapping[int, tuple[TaxRateCfg, ...]]    # 供步骤 7 运行时校验/默认解析
    tax_rounding_level: str | None                        # 控制参数 AMOUNT_TAX_ROUNDING_LEVEL
    bundle_hash: str                                      # sha256(canonical_json(有序摘要))
```

- **一次加载、整单复用**：一个单据的确定/计算在开始处加载一次 bundle，所有行共享；禁止逐行查库（代码评审 N+1 检查项）。登记号与部分主数据（party 级）允许按单据涉及的 party 集合批量预取后并入 bundle（只读）。
- **缓存**：bundle 默认仅单次请求生命周期内复用；跨请求缓存若启用，key 必须含 `(tenant_id, business_date, max(updated_at) 或配置版本)` 且 TTL ≤ 60s，禁止跨零点/跨生效日复用（生效日切换会改变规则命中）。
- **构建失败**：单条配置解析失败（枚举非法、引用缺失）→ `strict` 时 `TAX_CONFIG_INVALID`；非严格时跳过该条并记 `config_warning`，不静默生成错误结果。
- **不缓存计算结果**：计算结果只走快照落库（§7），同一单据重算必须重跑引擎（除非走快照回放）。
- **bundle_hash 语义**：只用于 trace/快照关联与诊断（"结果是否在相同配置下产生"），不参与算术；hash 计算不得包含非确定字段（时间戳、查询顺序）。

---

## 5. Trace 契约（`tax-trace.v1`）

### 5.1 信封与存储

- 信封字段以详细设计 §5.3/§5.5 为准：`trace_version="tax-trace.v1"`、`trace_id`（UUID）、`tenant_id`、`source_doc_type/source_doc_id/source_line_id`、`mode ∈ {legacy, default, rules}`、`engine_version`、`bundle_hash`、`business_date`、`context_snapshot`（脱敏）、`steps[]`、`dual_run`、`warnings[]`。
- 落库策略（A-6 已裁决）：`tax.trace.persist` 控制 `summary`（正式单据默认：`steps` 摘要 + 结果 + `snapshot_hash` + `bundle_hash`）/ `full`（试算/诊断：完整条件求值与候选淘汰）。轨迹表为 `tax_determination_trace`（单数，以详细设计 §3 为准，只追加）：JSON 存 TEXT 列 `trace_json` + `trace_mode(summary|full)` + `trace_hash`；`full` 序列化 > 1 MiB 时**降级 summary 落库**并记 warning `trace_fallback_summary`，**禁止截断 JSON**。服务 `meta/services/tax/trace_service.py`，查询接口 `GET /api/v1/tax/traces`（权限 `tax_determination_trace:read`）。
- 脱敏：不落完整税号、银行账号、姓名、地址明细；统一社会信用代码/税号只用 `mask_tax_id()`（保留后 4 位）或 sha256 前 12 位；因子值中的敏感键走白名单过滤，被过滤记 `redacted=true` 不落原值。

### 5.2 步骤事件结构（示例：命中 applicability 规则后进入计算）

```json
{
  "trace_version": "tax-trace.v1",
  "trace_id": "9f1c…",
  "mode": "rules",
  "engine_version": "tax-engine-1.0.0",
  "bundle_hash": "sha256:…",
  "business_date": "2026-12-29",
  "steps": [
    {"step": 0, "name": "precheck", "status": "ok", "business_date_source": "invoice_date"},
    {"step": 1, "name": "regime_candidate", "status": "ok", "regime_id": 1, "candidates": [12], "manual_tax_code": false},
    {"step": 2, "name": "place_jurisdiction", "status": "ok", "place_basis": "ship_to", "jurisdiction_id": 10},
    {"step": 3, "name": "tax_code_resolution", "status": "ok", "selected_tax_code_id": 12, "exemption_id": null, "suppressed": []},
    {"step": 4, "name": "stage_rules", "status": "ok", "stages": [
      {"stage": "place_of_supply", "matched_rule_id": null, "default_used": true},
      {"stage": "applicability", "matched_rule_id": 31, "result_type": "tax_code", "result_ref_id": 12,
       "candidates": [{"rule_id": 31, "priority": 10, "evaluated": true, "matched": true,
         "condition_results": [{"line_seq": 0, "fact_key": "direction", "fact_value": "sales", "operator": "eq", "expected": "sales", "matched": true}]},
        {"rule_id": 33, "priority": 20, "evaluated": false, "matched": false, "reason": "lower_priority_shadowed"}]},
      {"stage": "registration", "matched_rule_id": null, "default_used": true},
      {"stage": "status", "matched_rule_id": null, "default_used": true, "tax_status_id": 2},
      {"stage": "rate", "matched_rule_id": null, "default_used": true, "rate_id": 44, "rate_percent": "13.0000"}
    , "status": "ok"}
  ],
  "result": {
    "lines": [{"source_line_id": 88, "tax_code_id": 12, "tax_status_id": 2, "line_behavior": "taxable",
      "rate_id": 44, "rate_percent": "13.0000", "tax_base_amount": "1000.0000", "tax_amount": "130.0000",
      "tax_amount_pre_round": "130.0000", "round_adjustment": "0.0000", "rounding": "half_up", "rounding_level": "line"}],
    "totals": {"tax_base_amount": "1000.0000", "tax_amount": "130.0000"}
  },
  "snapshot_hash": "sha256:…",
  "warnings": []
}
```

> 注：上面示例中 `steps` 与 `result` 字段名以详细设计 §5.3 的 `trace` 约定为最终依据；新增字段（如 `round_adjustment`、`bundle_hash`、`dual_run`）若与已冻结 schema 冲突，以详细设计为准并把这些值放 `tax-trace.v1` 的扩展段 `ext`（扩展段 schema 在 Task EC-06 冻结时登记）。

### 5.3 阶段事件字段约束

- 每个阶段必须包含：`stage`、`matched_rule_id`（null 表示缺省或未命中）、`default_used`、`candidates[]`（每条：`rule_id`、`priority`、`evaluated`、`matched`、`reason`、`condition_results[]`），缺一不可；被短路/不适用/未评估必须显式给 `reason`（`lower_priority_shadowed` / `skipped_manual` / `not_evaluated_after_shortcircuit` / `result_invalid` / `condition_not_matched` / `exemption_skipped_manual` 等，取值表在 EC-06 定稿，禁止空字符串）。
- `steps[]` 为空/缺步骤视为 trace 不完整，在 `tax.trace.persist=full` 下视为测试失败项；`summary` 下允许裁剪 `candidates[]`，但 `matched_rule_id/default_used/reason` 必须保留。

---

## 6. 模拟器契约（对齐详细设计 §6.1，零写入）

- 端点：`POST /api/v1/tax/simulate`（A-5 冻结前缀 `/api/v1/tax`）；权限 `tax_determination:simulate`（MD-R5 双段式，旧名 `tax_simulate` 废止）；轨迹查询 `GET /api/v1/tax/traces`，权限 `tax_determination_trace:read`。
- 请求体：**单行 `TaxContext`**（字段见详细设计 §6.1：`direction`、`business_date`、`org_id`、`country_id`、`party_id`、`item_id`、`item_tax_classification_id`、`party_tax_classification_id`、`ship_from_country/region`、`ship_to_country/region`、`currency_id`、`document_type`、`business_process`、`net_amount`、`quantity`、`price_includes_tax`、可选 `manual_tax_code_id`、可选 `as_of ∈ {business_date(默认), system}`），不得自定义批量行数组（批量试算属未来扩展，需另行评审）。
- 行为：执行详细设计 §5.1 全流程（同一 `determine` + `calculate_taxes`，禁止独立「模拟算法」）；**零写入**：不写单据/快照/事实/轨迹表/期间；`as_of=system` 时忽略传入 `business_date`（按系统日）仅用于演示，响应带 `as_of=system` 标记；试算不执行步骤 10 写回、步骤 11 回收（P2）、取消/红冲类应用动作与用户控制项，响应 `limitations[]` 显式列出：`["no_writeback", "no_recovery_P2", "no_approval_controls", "no_reversal_actions"]`。
- 响应：`{result, trace, snapshot}`（结构同详细设计 §5.3/§5.4.3）；`result` 为 `TaxResultLine[]`（单行时数组长度 0 或 1）；错误按详细设计 §5.10 返回（`ok(data)` / `error_response` 包装）。
- 与真实单据一致性测试：同一 `TaxContext` 经 `simulate` 与经单据保存路径（mode=rules）产出的 `TaxResultLine` 关键字段（tax_base/tax_amount/rate/tax_code/status/rounding）逐字段相等（单测强制）。

---

## 7. 快照与回放（`pricing-snapshot.v1.tax`）

- **快照结构以详细设计 §5.4.3 为准**（`version=tax-snapshot.v1`、`trace_version=tax-trace.v1`、`business_date`、`rounding_level`、`regime_id/jurisdiction_id/first_party_registration_id/counterparty_registration_id`、`lines[{source_line_id, tax_code_id, tax_status_id, line_behavior, tax_rate_id, rate_percent, tax_base_amount, tax_amount, rounding, exemption_id, manual_override, reporting_code}]`、`totals`）。
- 引擎必须完整填充上述字段；如需附加诊断字段（如 `round_adjustment`、聚合 adjustments），仅允许以扩展段形式加入（不修改既有键语义）；若快照 JSON schema `additionalProperties: false`，则附加信息改存 trace 扩展段，快照只保冻结字段（实现前检查金额层 schema，以 `spec-pricing-amount-layer` 落地的 `pricing_snapshot.py` 为准）。
- `snapshot_hash = sha256(canonical_json(tax 段))`（规范化 JSON：键排序、无多余空白、Decimal 字符串固定 4 位小数）；事实行、trace 与快照引用同一 hash。
- 回放：`replay_pricing_snapshot(snapshot)`（G1）必须还原与快照一致的税行，不查当前主数据/税率；快照缺少必要字段或 hash 不匹配时拒绝回放（不得"尽量回放"）。
- 冻结口径：已落库单据重算时——若期间/单据状态允许重算且配置变更，按详细设计 §5.7 重算策略处理（新事实行追加，不改历史）；快照与事实行不一致属数据事故，由对账脚本/测试暴露，不在引擎内自动修复。

---

## 8. 外部引擎路由（P2 预留，不在 P1 实现）

- 协议（`meta/core/tax_provider.py`，P2 创建；P1 仅文档占位）：
  ```python
  class TaxProvider(Protocol):
      code: str
      def determine_and_calculate(self, req: TaxEngineRequest) -> TaxEngineResponse: ...
  ```
- 路由表 `tax_engine_routes`（P2 schema，按详细设计对象清单 P2）：匹配维度 `(tenant_id, org_id/party scope, country_id, tax_type)`，`priority ASC, id ASC` 取第一条，缺省 `internal`；`rate_source=external` 且未配置路由/未接通 → `TAX_EXTERNAL_RATE_UNSUPPORTED`（详细设计 §5.10）。
- 失败回退：仅由控制参数 `tax.engine.fallback_to_internal=true` 允许回退（详细设计 §5.11，默认 `false`）；回退时 trace 标 `provider_fallback=true` + 原错误码，主结果用内部引擎但必须在单据/响应中显式标记（不得伪装成外部结果）；`false` 时抛 `TAX_EXTERNAL_ENGINE_ERROR`（502，可重试）。
- 统一合同：请求含行集、双方国家/地址/登记号、商品分类、方向、业务日期、币种；响应映射为 `TaxResultLine`（`jurisdiction_code/explanation_code` 等外部字段进 trace `ext.external`）；外部已含舍入时标 `external_rounded=true` 跳过 E4 重舍入但**仍执行 E5 守恒校验**；保存请求/响应摘要（压缩、限长、脱敏）+ `provider_code` + `content_version`。
- 采购差异复核：保存 `engine_tax_amount` 与 `doc_tax_amount`，差异只报告不改单（依据 [其他头部产品研究](research-other-head-products-tax-module-2026-12-29.md) Coupa/Sovos 模式）。

---

## 9. 性能、确定性与并发

- 复杂度：确定 `O(R_stage)` 每行（bundle 预分桶后通常个位数候选）+ 计算 `O(L log L)`；整体每单 `O(L × R + L log L)`，纯内存无 IO（bundle 加载除外）。
- 批量：整单一次 `calculate_taxes`；大批量导入（>500 行）按单据分批调用，复用同一 bundle（bundle 与单据无状态耦合）；禁止跨单据合并聚合舍入。
- 确定性：所有集合在进入算法前显式排序（规则：`priority ASC, effective_from DESC, id ASC`；条件行：`seq ASC, id ASC`；税行：`(line_seq, source_line_id)`；税行参数：`calc_sequence ASC, tax_code_id ASC`）；禁止依赖 `dict` 插入序以外的无序遍历、禁止 `set` 迭代直接产出结果；`Decimal` 上下文按金额层常量，不在税模块改全局 context；禁止 `float`。
- 并发：纯函数无共享可变状态；bundle 只读；trace/snapshot 写入由 service 事务串行化，遵守详细设计 §5.11 并发/锁口径（单据锁 + 期间状态二次校验）。
- 性能验收（T2 阶段，具体阈值以平台基准为准，仅列契约）：1,000 行单据计算耗时在 bundle 已加载前提下应显著低于 1s（不含 DB 写回）；单行确定不产生额外 SQL（只用 bundle/预取映射）。
- 兼容开关：`tax.determination.mode ∈ {legacy, default, rules}`（RC-07）；`legacy` 走旧 `_resolve_tax_for_line`（不改行为），`default` 走新确定层默认路径，`rules` 启用规则集；新引擎结果仅在新路径写入；切换需回归 + 双轨试算（§2.3.5）。

---

## 10. 错误码（与详细设计 §5.10 对齐；新增项标「提议」）

| 错误码 | 来源 | 触发 | HTTP |
|---|---|---|---|
| `TAX_CONTEXT_INCOMPLETE` | 详细设计 §5.10 | `org_id/direction/currency/business_date` 缺失 | 400 |
| `TAX_BUSINESS_DATE_MISSING` | 详细设计 §5.10 / RC-01 | 业务日期全空 | 400 |
| `TAX_CODE_INVALID` | 详细设计 §5.10 | 手工税码不存在/停用/方向不符 | 422 |
| `TAX_CODE_NOT_DETERMINED` | 详细设计 §5.10 | 候选推导与规则均无税码 | 422 |
| `TAX_RATE_MISSING` | 详细设计 §5.10 | 有效期内无税率 | 422 |
| `TAX_RULE_EVAL_ERROR` | 详细设计 §5.10 | 规则求值异常且 `tax.rule.strict=true` | 500 |
| `TAX_EXTERNAL_RATE_UNSUPPORTED` | 详细设计 §5.10 | `rate_source=external` 未接引擎 | 422 |
| `TAX_EXTERNAL_ENGINE_ERROR` | 详细设计 §5.10 | 外部引擎失败且未允许回退 | 502 |
| `TAX_ROUNDING_INVALID` | 提议（需入 `error_codes.py`） | `rounding`/`rounding_level` 非法（严格解析） | 422 |
| `TAX_RATE_INVALID` | 提议 | 手工税率 <0 / >100 / 超过 4 位小数 | 422 |
| `TAX_CURRENCY_META_MISSING` | 提议 | 币种缺 `decimal_places` | 422 |
| `TAX_PARAM_MISSING` | 提议 | 行参数缺失（严格模式内部/编排错误） | 500 |
| `TAX_CONFIG_INVALID` | 提议 | bundle 构建失败或 E0/E2 输入契约破坏 | 500 |
| `TAX_ALLOCATION_INVARIANT_BROKEN` | 提议 | E4/E5 守恒校验失败（内部错误，不落单） | 500 |

- **不新增** `TAX_QUANTITY_MISSING`（按数量口径进 P3 再议）与 `TAX_RULE_AMBIGUOUS`（同优先级重复按确定性排序处理）；`TAX_PARAM_MISSING`/`TAX_CONFIG_INVALID`/`TAX_ALLOCATION_INVARIANT_BROKEN` 属内部防御，前端提示走统一错误包装（`error_response`），提议错误码登记在 `meta/core/error_codes.py` + `error_mapping.py`（详细设计 §5.10 约定）。
- 错误详情带 `details={trace_id?, line_id?, field?, rule?}`；涉及 trace 的错误必须给 `trace_id`（若已生成）与 `bundle_hash` 便于复现。

---

## 11. 数值样例（golden 预期，手工验证基准）

以下为 `CNY, scale=2 落账 / 4 位中间，half_up` 的预期；落地时以金额层 `round_by_mode`/`allocate` 实现为准，若舍入函数口径不同（例如 `round` 定义）以金额层规格修正样例。

| # | 场景 | 输入 | 预期 |
|---|---|---|---|
| 1 | 不含税单行 | net=1000.00, rate=13% | base=1000.00, pre=130.0000, tax=130.00, gross=1130.00 |
| 2 | 含税单行 | gross=113.00, rate=13% | net=100.00, base=100.00, tax=13.00 |
| 3 | 含税尾差 | gross=100.00, rate=13% | net=88.50, tax=11.50（net 吸收尾差；`net+tax=100.00`） |
| 4 | `line` 级 3 行 | net=33.33×3, rate=13% | 每行 pre=4.3329 → 4.33×3 = 12.99（totals=12.99） |
| 5 | `tax_group` 级同 3 行 | 上例 | 组 base=99.99，组税 12.9987 → 13.00；分摊尾差 +0.01 到某一行（按金额层 `allocate` 冻结规则，trace 记录），行和=13.00 |
| 6 | `document` 级跨税码 | 13% 组 12.9987 + 6% 组 5.9994，整单合计 18.9981 → 19.00 | 行和=19.00，adjustments 记录两个组被分配量 |
| 7 | 零税率 | net=500, line_behavior=zero_line | tax=0.00，base=500.00，生成税行 |
| 8 | 不征税 | line_behavior=no_line | 不产出税行；trace `not_applicable`；单据行 tax=0 |
| 9 | 折扣行 | net=-50, rate=13% | base=-50.00，tax=-6.50（符号沿用金额层行符号），与主行汇总守恒 |
| 10 | 手工税率 | net=100, manual_rate_percent=9% | tax=9.00，trace `manual_rate_override=true` |
| 11 | 手工税码 | manual_tax_code_id=valid | 跳过豁免/suggested 不生效，`suggested_tax_code_id` 保留；其余步骤正常 |
| 12 | 无税率可解析 | taxable 且无有效税率行 | `TAX_RATE_MISSING`（不产出 0 税行） |
| 13 | 规则短路 | 规则 A priority=10 命中，规则 B priority=20 | B 标 `lower_priority_shadowed`，不参与结果 |
| 14 | 同优先级规则 | 两条 priority=10 均命中 | 取 `id ASC` 第一条，另一条记 `lower_priority_shadowed`（不抛错）；配置期 `rule_overlap_check` 告警 |
| 15 | 含税零税组混合 | 含税行 + 不含税行同税码同税率 | E0 拆两个子组（`inclusive_split`），分别聚合，互不混算 |

---

## 12. 测试矩阵（EC 阶段单测必含；运行入口 `python d:\filework\test.py --file <path>`，禁裸 pytest）

- **算术与守恒**：§11 全部样例（1–15）+ 8 种舍入模式边界值（0.5 分、负值、`none` 高精度）+ 属性测试（行序打乱结果不变、重复执行一致、`sum(line.tax)==totals.tax` 对随机行集恒成立）。
- **聚合**：`line/tax_group/document` × 含税/不含税 × 多税码 × 零税行/负数行；守恒与 adjustments 字段完整性；混合 `rounding/scale` 拆分。
- **确定流水线**：每步骤命中/缺省/短路/失效引用各 1 例；步骤 0 业务日期回退链（RC-01）4 分支；手工税码/手工税率矩阵（§3.3）；无税制 `no_regime`；`no_line` 短路；`TAX_CODE_NOT_DETERMINED`；`tax.rule.strict` 开关；规则排序确定性（同优先级 tie-break）。
- **条件求值**：详细设计 §5.5.2 全部运算符（`eq/ne/in/not_in/gte/lte/between/is_null/is_not_null`、布尔）；空条件集 `all/any` 语义；`value_text` 非法解析记 warning；未知因子/类型不符 → `false` 或严格模式抛错。
- **豁免与登记**：豁免特异性排序（限定维度多者优先）、过期过滤、手工税码跳豁免；登记号多号警告/缺失不阻断；辖区默认 basis（销售/采购）。
- **trace**：full/summary 序列化；每阶段字段齐全；脱敏断言（无完整税号/姓名）；扩展段 `ext` schema 校验；`trace_ref` 与 `result` 关联。
- **模拟器**：与真实路径同源一致（§6）；零写入断言（前后各表计数不变）；`as_of=system` 标记；`limitations[]` 存在；`tax_determination:simulate` 权限校验。
- **快照**：字段齐全；`snapshot_hash` 稳定（同输入一致）；G1 就绪后 `replay_pricing_snapshot` 还原一致；改配置后旧快照回放不变。
- **配置与一致性**：bundle 构建与索引；N+1 检测（查询计数断言）；非法配置严格/非严格路径；`dual_run` 差异仅告警不改主结果。
- **回归门禁**：`metadata_gate` 全部 18 步通过；`rule_model_audit --strict` 通过（DM-1=A 下不新增规则目标声明）；`gen_specs_index.py --check` 通过。

---

## 13. 任务卡（细化上游 M0–M3；编号 EC-xx，供实现期拆 PR）

| 任务 | 文件落点 | 内容 | DoD |
|---|---|---|---|
| EC-01 | `meta/core/tax_types.py` | §1 DTO（`TaxLineCalcInput/TaxCalcParams/TaxResultLine/TaxCalcOutput`）与不变量断言辅助；枚举/常量（`line_behavior` 3 值、`rounding` 8 值、`rounding_level` 3 值） | 冻结 dataclass、无 IO；单测构造；mypy/lint 通过 |
| EC-02 | `meta/core/tax_calculation.py` | E0–E6 纯函数实现（委托金额层）；含税/不含税/zero_line；聚合调用金额层 `allocate`/`compute_document_tax` | §11 样例 + §12 算术/聚合测试通过；无自写 `quantize/round`（grep 断言） |
| EC-03 | `meta/core/rounding.py`、`amount_kernel.py`（G1 归属，金额层团队实现，本任务只提需求与联调） | `round_by_mode` 8 模式、`allocate`、`_inclusive_amounts`、`compute_document_tax`、`tax_rounding_level` 列与解析优先级 | 金额层 WP12 验收通过；税模块联调测试通过（G1 未过前用测试桩） |
| EC-04 | `meta/services/tax/tax_config_loader.py` | §4 `TaxConfigBundle` 批量加载、索引、排序、`bundle_hash`、缓存键与错误策略 | 无逐行查询；bundle 单测；`bundle_hash` 稳定性 |
| EC-05 | `meta/core/tax_determination.py` | 步骤 0–9 管线（§3）：`run_pipeline()`；步骤 2/4 的 `place_of_supply` 预处理复用；手工覆盖；缺省/短路；输出 `TaxDeterminationResult` | 每步骤/边界单测；纯函数断言（无 db/无时钟处理，日期仅来自参数） |
| EC-06 | `meta/core/tax_condition_eval.py` | 条件集求值（复用 `rule_predicate.OPERATOR_SPECS`）、条件结果结构、`tax.rule.strict` 行为；冻结 §5 trace 阶段 `reason` 枚举表与 trace 扩展段 schema | §12 条件求值测试通过；`reason` 枚举文档冻结（本文件 §5 附录或代码常量） |
| EC-07 | `meta/services/tax/trace_service.py` | trace 构建/持久化（`summary/full`）、脱敏、查询服务（详细设计 §6.2） | 序列化/脱敏/查询测试；只追加断言 |
| EC-08 | `meta/services/tax/tax_determination_service.py` | resolve 入口（供 `pricing_determination_service._resolve_tax_for_line` 委托，按 `tax.determination.mode` 分流）；步骤 10 编排（写回/事实/快照/期间/锁）；`legacy/default/rules` 开关 | 服务测试；legacy 回归零变化；新路径与模拟器一致 |
| EC-09 | `meta/services/tax/tax_simulator_service.py` + api handler | §6 模拟器（单行 `TaxContext`、零写入、`as_of`、`limitations`、`tax_determination:simulate` 权限、`/api/v1/tax/simulate`） | 同源一致性/零写入/权限测试；接口契约测试 |
| EC-10 | `meta/services/tax/tax_rule_change_service.py`（轻治理，DM-1=A 补丁） | 规则增改审计（before/after 快照）+ 生效前新旧规则 diff 试算（复用同源纯函数）+ 只读 `tax_rule_projection` 预留；不登记 `rule_change_reports.json` | diff 试算单测；审计只追加；`rule_ids` 命名对齐快照再生 |
| EC-11 | `meta/core/tax_provider.py` + P2 providers/routes | P2 预留（§8）：本期仅建协议文件与 TODO 注明 P2，不建表不接线 | 协议单测（import 即可）；不产生未使用 schema |
| EC-12 | 测试与 golden 数据 | 固化 §11 样例与 §12 矩阵；`dual_run` 对比工具（若金额层提供 `compute_line_dual_run` 则接入） | `python d:\filework\test.py` 相关用例全绿；G1 前后各跑一次记录差异 |

**依赖顺序**：EC-01 → EC-03 联调准备 / EC-02 → EC-05 → EC-06 → EC-07 → EC-08 → EC-09；EC-04 可与 EC-01 并行；EC-10 在 EC-05/06 后；EC-11 P2；EC-12 贯穿。**G1 门禁**：EC-02/EC-08 接入生产保存路径前必须确认 `compute_document_tax`、`tax_rounding_level`、`pricing_snapshot` 回放与 `round_by_mode` 严格解析已落地（`spec-pricing-amount-layer-2026-12-28.md` 的 WP0–WP5 已落地，WP12 未落地前不得切换 `tax.determination.mode != legacy`）。

---

## 14. 已裁决事项（A-1…A-7，2026-12-29 冻结；证据见详细设计 §11.3）

| # | 裁决结果 | 对实现的约束 |
|---|---|---|
| A-1 | 已核实 `amount_kernel.allocate`：最大余数分摊，余数按「份额小数绝对值降序 + 原始索引升序」补足；权重非负、零权重行恒 0、权重和须 >0（否则 `AMOUNT_ALLOCATION_WEIGHT_ZERO`）。税引擎权重 = `abs(tax_base_amount)`；全零权重且组税=0 直接全 0；全零权重而组税≠0 → `TAX_ALLOCATION_INVARIANT_BROKEN` | §2.3、§2.6.1；EC-02 必须覆盖零权重/负金额/并列余数 |
| A-2 | `_inclusive_amounts`（v1/v2）、`compute_line_dual_run`、`rounding.round_by_mode` 已存在；`none/round→half_up`、`down→floor` 为旧别名，**`none` 非“不舍入”**；`amount_types` 已有 `tax_rounding_level` 字段与 `AMOUNT_TAX_ROUNDING_LEVEL` 映射；**缺失** `amount_kernel.compute_document_tax`、`meta/core/pricing_snapshot.py`、`tax_codes.tax_rounding_level` 列（G1 关闸项） | §1.4、§0.3、§2.6.2；G1 未过默认 `line` 且不接保存路径 |
| A-3 | 快照只写 `pricing-snapshot.v1` 冻结字段；附加诊断（`round_adjustment`/聚合 `adjustments`/`bundle_hash`/`dual_run`/`inclusive_formula_version`）进 trace `ext`；若金额层 schema 允许扩展固定放 `snapshot.tax.ext`，不新增顶层键 | §5.1、§7；实现前核对 `pricing_snapshot.py` schema |
| A-4 | P1 `line_behavior` 三值：`taxable/zero_line/no_line`；免税用 `tax_treatment=exempt + zero_line`，不新增行为值 | §1、EC-01 枚举常量 |
| A-5 | API 前缀冻结 `/api/v1/tax`：`POST /api/v1/tax/simulate`、`GET /api/v1/tax/traces`；权限双段式 `tax_determination:simulate`、`tax_determination_trace:read`（旧名废止） | §5.1、§6、EC-07/EC-09 |
| A-6 | 轨迹表 `tax_determination_trace`（单数）：`trace_json` TEXT + `trace_mode` + `trace_hash`；正式单据默认 summary、试算/诊断 full；full > 1 MiB 降级 summary 并记 warning `trace_fallback_summary`，禁止截断 JSON | §5.1、EC-07 |
| A-7 | 冻结顺序 `applicability → 豁免 → registration → status → rate`；豁免替换候选后不再复核 applicability，继续 registration/status/rate；手工税码跳过豁免；trace 记 `suppressed_tax_code_ids/matched_candidates/exemption_override` | §3.1 步骤 3/4、§3.3；EC-05/EC-06 覆盖两者同时命中 |

> 变更记录：
> - v0.1（2026-12-29）首版。
> - v0.2（2026-12-29）对齐详细设计 v0.2：步骤编号/字段/枚举/错误码/控制参数/模拟器/快照全面修正（见文首 v0.2 修正说明）；新增 §1 完整 DTO 与优先级、§2 伪代码化 E0–E6 与守恒断言、§3 步骤 0–11 引擎职责表与手工覆盖矩阵、§4 bundle 契约、§5 trace 示例与约束、§7 快照回放规则、§9 性能确定性、§11 数值样例、§13 EC 任务卡更新、§14 待确认假设。
> - v0.3（2026-12-29）A-1…A-7 全部裁决并核实代码证据；新增 §2.6 已裁决口径（allocate/inclusive 双版本、zero_line 含税）；权限/端点双段式与 `/api/v1/tax` 前缀冻结；trace 存储与上限定案；豁免与 applicability 顺序冻结；G1 现状与缺失项清单化（§0）；EC-09/EC-10 文件与权限修正。
