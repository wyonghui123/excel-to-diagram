# Spec：定价与金额计算层统一收口（Decimal 真源 / 舍入 / 币种 / 税额 / 分摊）

> 状态：v1.2（2026-12-29，WP0–WP5 已落地并回归全绿；WP6+ 草案待评审；含 §12 头部产品对标研究与 §4.2.13 元数据模型驱动审视）
> 范围：统一 `meta/core` 与 `meta/services` 中定价、取价、金额计算、舍入、币种折算、税额计算、金额分摊、单据回写与留痕的口径；覆盖销售、采购、零售、促销、返利、费用、发票/收款/福利等消费金额的链路。
> 真源：本 spec 是「定价与金额计算层」改造的唯一决策记录。表结构以 `meta/schemas/*.yaml` 为准，舍入方向以平台字典 `rounding_mode` 为动态真源，币种精度以 `currencies.decimal_places` 为真源；历史定价设计参见 `docs/superpowers/specs/2026-10-05-pricing-engine-spec.md`、`docs/specs/sales-invoice-pricing-spec-2026-11-10.md`、`docs/specs/spec-retail-module-scope-2026-12-13.md`、`docs/specs/spec-finance-expense-control-2026-12-18.md`、`docs/specs/plan-domain-capability-consolidation-2026-11-29.md`，与本文冲突处以本文目标契约为准，迁移期间以 §8 兼容开关为准。

---

## 0. 实现契约摘要（执行期只读本节即可）

| 项 | 决策 |
|---|---|
| 核心原则 | 内部计算一律 `Decimal`；舍入、换算、税额、分摊各有唯一入口；精度/方向由配置显式给出；失败显式、可回放；兼容集中在边界与开关，不扩散到新代码；**已有 SSOT 直接复用/原地扩展，不复制 helper、不抬升守卫基线**（§4.2.0） |
| 计算真源 | `meta/core/amount_kernel.py` 负责行金额与抬头汇总；`meta/core/rounding.py` 负责方向；`meta/core/currency_convert.py` 负责汇率与币种元数据；`meta/core/tax_rate_resolver.py` 负责税率；`meta/core/lookup_resolver.py` + `meta/core/rate_record_match.py` + `meta/core/calc_procedure_executor.py` 负责取价、匹配与过程计算；严格解析 SSOT 为 `meta/core/guard_support.as_decimal_or_raise`；v1.1 新增 `price_uom.py`/`pricing_snapshot.py`/`pricing_diagnostics.py` 均为 L0 纯原语 |
| 数值类型 | 计算、聚合、比较、分摊、税额、折算全部 `Decimal`；严格解析委托 `guard_support.as_decimal_or_raise(..., error_cls=AmountError)`，宽容解析保留在业务无关的 `coercion.as_decimal`（不新增严格层）；`float` 只允许在两个边界出现：旧 SQLite `REAL` 列落库适配、既有 API/UI JSON 兼容输出；边界转换必须走统一 helper，禁止在业务中间步骤转 `float` |
| 舍入方向 | 规范模式：`half_up`、`half_even`、`toward_zero`、`away_from_zero`、`ceil`、`floor`；旧别名：`round` -> `half_up`、`none` -> `half_up`（弃用）、返利旧 `down` -> `floor`（兼容期）；新配置禁止使用歧义别名；保留 `ROUNDING_MODES`/`ROUNDING_TO_DECIMAL` 静态镜像与 `round_amount`/`normalize_decimals` 旧签名行为，并同步 `amount_kernel._checked_rounding`、`pricing_seed.ROUNDINGS`、`migrate_enums.py`；`rounding_mode` 为 locked 系统枚举，扩值必须走 YAML 五字段 + seed + 一致性测试三处同步（§4.2.13） |
| 舍入精度 | 单据金额 = `currencies.decimal_places`；单据行单价 = 显式 `price_scale`（默认币种精度，上限按既有 schema，销售订单行 6 位）；返利 = 合同 `rounding_scale`；费用 = 显式 4 位政策；分摊 = 目标金额精度；定价过程中间值保留高精度，最终落单按金额精度收口 |
| 币种折算 | 跨币种只能走 `currency_convert.resolve_rate_detail` / `convert`；保留 `direct` / `inverse` 语义与现有默认参数（`resolve_rate` `allow_inverse=False`、`resolve_rate_detail` `allow_inverse=True`、`convert` 默认 `rounding='round', decimals=2`）；目标精度与方向显式传参；币种元数据统一走新增租户作用域 `resolve_currency_meta`；导出 `INVERSE_RATE_SCALE=10`；缺失汇率抛 `CurrencyRateMissing`，服务层映射为既有 `CURRENCY_MISMATCH`，禁止 1:1 或今日汇率静默兜底 |
| 税率与税额 | 按单据业务日期通过 `tax_rate_resolver.resolve_tax_rate` 取生效税率，租户作用域必带；缺生效税率显式失败（`TaxRateMissingError` 定义在 `tax_rate_resolver.py`）；税额方向按 `tax_code.rounding`（缺省跟随金额方向）；`tax_code.tax_rounding_level` 经确认 schema 缺失，按 additive 字段 + locked 枚举 `tax_rounding_level`（YAML 双轨/`value_help`/seed/DDL CHECK/一致性测试）新增（§4.2.13） |
| 金额公式 | 不含税：`line=R(q×p×sign)`，`discount=R(line×pct/100)`，`net=R(line-discount+net_adjustment)`，`tax=R_tax(net×rate/100)`，`gross=net+tax`；含税（v2 目标）：`gross_base=R(line-discount+net_adjustment)`，`tax=R_tax(gross_base×rate/(100+rate))`，`net=gross_base-tax`，`gross=gross_base` |
| 定价查表 | `precedence` 默认；`exclusive` 按 `exclusion_group.members` + `resolution`（`first_in_sequence` / `keep_highest`）真正收窄组内候选；`best` 必须显式 `measure` 且拒绝分档记录；`weighted` 要求全部候选有权重且 `Σweight=1`，不静默归一 |
| 一次计算 | `PricingDeterminationService` 纯计算与持久化分离：`determine_line` 只算一次，`persist` 只写一次，禁止 dry-run 后重复 `price_line`；返回金额/单价为 `Decimal`，返回到现有 API 时由适配层显式转换 |
| 分摊 | 统一使用共享最大余数分摊（支持负数、确定性 tie-break、总和守恒）；零售/POS/返利/费用不再各自实现最大余数 |
| 单据回写 | `AmountWriter` 只做流程编排与边界转换；行折扣传 `discount_pct`，`net_adjustment` 只承载抬头折扣/附加费；`SalesOrderHeaderDiscountService.compute` 预览无副作用、`apply` 单事务写入 |
| 留痕 | Trace/审计 JSON 中金额、汇率、税率、权重一律存 `Decimal` 字符串并附 `scale`、`rounding`、来源/版本；步骤 trace 包含输入、输出、命中候选、跳过原因、舍入调整 |
| 错误策略 | 核心严格抛错（`AmountError` 留在 `amount_kernel.py` / `ResolutionError` / `CalculationError` / `CurrencyRateMissing` 留在 `currency_convert.py` / `TaxRateMissingError` 定义在 `tax_rate_resolver.py`）；`SalesOrderAmountError` 留在 `amount_errors.py`，不搬迁既有异常类；只有明确标记的旧适配层允许「非法旧配置 -> 默认值 + WARNING」；服务层既有失败原因码与异常类型保持外部兼容 |
| 兼容开关 | `AMOUNT_ROUNDING_STRICT`、`AMOUNT_INCLUSIVE_TAX_FIRST`、`AMOUNT_DUAL_RUN`、`PRICE_SCALE_DEFAULT`（可选）、`AMOUNT_TAX_ROUNDING_LEVEL`、`AMOUNT_RATE_DATE_POLICY`；集中由 `resolve_amount_flags` 解析（布尔用 `coercion.as_bool`、枚举显式校验、DB 覆盖走 `parameter_reader.read_parameter`，禁止各模块自行 `os.getenv`）；业务可配默认值优先由 `control_parameter_def/value` 承载（按 `specificity_rank`），环境变量仅作未配置时的灰度/应急缺省；优先级见 §4.2.13 C；默认值、切换时点与删除期限见 §8 |
| 税额聚合（v1.1） | 支持 `tax_rounding_level = line（默认兼容）/ tax_group / document`；`tax_group`/`document` 按税码+税率+含税模式聚合税基后计算税额，再以共享最大余数分摊回行；trace 记录聚合组、行级调整与总额守恒（ADR-14） |
| 三层币种与汇率日期（v1.1） | 单据币种 / 本位币（公司记账币种）/ 可选报表币种；`rate_type` 与 `rate_date_policy` 显式；单据确认冻结汇率快照；汇率尾差单列为 `fx` 类调整，不静默并入金额（ADR-15）；`currency_rate.rate_type` 与 `sales_order.exchange_rate_type` 重复内联枚举统一为共享 `currency_rate_type` 枚举类型（§4.2.13） |
| 价格单位与 UOM（v1.1） | `rate_qty` 表示「每 N 个计量单位」的价格单位；`rate_unit` 为 UOM 编码字符串（经 `uoms` 解析）与行 `uom` 不一致时经复数表 `item_uom_conversions` / `uom_conversions` 归一到共同基本单位，换算因子入 trace；核心原语 `meta/core/price_uom.py`，`UomQuantityService` 改为薄兼容包装并补租户作用域；`rate_type.display_scale` 为字符串（max 10，展示量级）独立于 `rate_qty`；仅在最终金额/单价边界舍入（ADR-16） |
| 优惠并发与组合（v1.1） | 促销/费率并发支持 `exclusive`、`best_single`、`best_combination`、`sequential`、`parallel`；在既有 `meta/services/promotion_evaluator.py`（L4 `^promotion`）additive 扩展，不新增 `^pricing_` service 模块；`promotion_rules.yaml` 现仅 `exclusive`/预留 `best_price` 且拟新增规则字段均缺失，走 §6 评审；`concurrency_mode` 枚举扩展须新建迁移 seed + DDL CHECK 重建并同步 `test_retail_enum_consistency.py`（不得改历史 v566）；确定性最优组合与 tie-break；分摊顺序 `product -> order -> shipping`；折扣先于税，禁负金额需显式政策（ADR-17） |
| 定价快照与重算（v1.1） | 新增独立 `meta/core/pricing_snapshot.py`：`pricing-snapshot.v1` 冻结规则/价目表/记录/过程/税码税率/汇率/币种精度/UOM 因子/引擎与公式版本；API 带 `pricing_` 前缀（`build_pricing_snapshot`/`validate_pricing_snapshot`/`replay_pricing_snapshot`/`pricing_snapshot_diff`/`build_refund_allocation`）避免与 `policy_snapshot.py` 冲突（后者保持不动）；复用既有快照字段不新增列，`config_snapshot_version` 固定写入 `pricing-snapshot.v1`（≤32 字符）；重算必须由显式触发原因发起；历史回放与退款/红冲使用原单快照，不重新取价（ADR-18、ADR-20） |
| 尾差分类与现金舍入（v1.1） | 舍入调整按 `price/line/tax/allocation/document/cash/fx` 分类并进 trace；现金舍入（如 0.05 元）独立于金额精度与税额舍入；每类尾差须满足对账恒等式（ADR-19） |
| 诊断与批量（v1.1） | trace 增加步骤命中/跳过原因、配置快照哈希、`engine_version`、税额聚合与优惠决策；新建纯函数 `meta/core/pricing_diagnostics.py`（`diagnostics.py`/`rule_trace.py` 保持不动）；`amount_trace_service` 保持只读查询/持久化归属并消费核心诊断/快照；回放位于 `pricing_snapshot.py`、`scripts/` 只放运维包装；提供单据级批量计算（共享 `MoneyContext`/税/汇率/UOM 上下文，避免逐行 N+1）（ADR-21） |
| 元数据模型与配置真源（v1.2） | 所有新增/修改字段、枚举、配置参数、种子只经 `meta/schemas/*.yaml` + 生成器/种子/迁移流程；业务可配默认值登记 `control_parameter_def`/`control_parameter_value`（`control_parameter_service`），环境变量仅应急/灰度缺省；新表/字段显式 `tenancy: tenant` 与 `master_data_profile`（或带 owner/到期日豁免）；禁止 `decimal` + `precision`/`scale` 未建模字段键；门禁：`sync_schema --generate`/`--check --against snapshot`、`declaration_gate`、`validate_ui_view_config`、`metadata_model_lint`、`lint_metamodel --all`、`pricing_seed --check`（§4.2.13、FR-049） |
| 验证入口 | 唯一测试入口：Windows `python d:\filework\test.py --file ...`；Linux/worktree `.venv/bin/python scripts/test_entry.py --file ...`；禁止直接运行 `pytest` / `python -m pytest`；SSOT/分层/租户守卫（`test_ssot_adoption_ratchet.py`、`test_ssot_convention_ratchet.py`、`test_service_style_guard.py`、`test_layering_contract.py`、tenant 基线）只降不升；元数据门禁命令见 §7.3 |

---

## 1. 背景与现状基线（2026-12-28 主仓快照）

### 1.1 现状模块地图

| 层 | 现状文件 | 现有职责 | 主要缺口 |
|---|---|---|---|
| 金额内核 | `meta/core/amount_kernel.py` | `compute_line` / `rollup` / `allocate` 返回 `Decimal`，已是最接近目标的算术内核 | 含税分支忽略 `net_adjustment` 与 `tax_rounding`；`discount_pct` 在单据路径未被传入；舍入模式仅 4 值；分摊算法未成为全仓统一入口 |
| 单据回写 | `meta/core/amount_writer.py` | SO/PO/报价/VI 行重算与抬头汇总；调用 `compute_line`；查币种精度、税码、税率 | 将行折扣折进 `net_adjustment`；非法舍入回落 WARNING；落库 `_as_float`；税率缺失虽抛 `SalesOrderAmountError`，但含税路径与 v2 口径不一致 |
| 舍入 | `meta/core/rounding.py` | `ROUNDING_MODES={none,round,ceil,floor}`；`none` 与 `round` 都映射 `ROUND_HALF_UP` | 无法表达 `half_even` / `toward_zero` / `away_from_zero`；`resolve_rounding_mode` 静默回落；精度只做 clamp |
| 查表与消解 | `meta/core/lookup_resolver.py` | 槽位查找、候选消解、阶梯定档、加权；`Candidate`/`LookupResult` 使用 `float` | `exclusive` 与 `precedence` 等价；阶梯区间校验用 `float`；权重和用浮点容差；`best` 度量有限且拒绝分档 |
| 计算过程 | `meta/core/calc_procedure_executor.py` | 步骤算子注册与顺序执行；`_op_tier` / `_op_round` / `_safe_eval`；全部 `float` | 与 `lookup_resolver` 重复实现阶梯语义；公式求值转 float；缺失舍入模式时保持原值；异常类型与金额层不统一 |
| 汇率 | `meta/core/currency_convert.py` | `resolve_rate_detail` 返回方向/日期/行号；`convert` 按目标精度折算；缺失抛 `CurrencyRateMissing` | 定价确定服务没有调用它，而是手工除以传入的 `exchange_rate`；`expense_common.fx_rate` 返回 float；反向汇率固定 10 位 `HALF_UP` 未在 trace 中显式说明 |
| 税率 | `meta/core/tax_rate_resolver.py` | 半开区间 `[effective_from, effective_to)`、按日期倒序、租户作用域 | 个别调用方仍绕过 resolver 或在日期缺失时回落今日；缺失税率处理不统一 |
| 定价编排 | `meta/services/pricing_service.py` | 加载候选、执行过程、落 `calc_result`；`_to_num`/`_clamp_condition_value` 等大量 float；`price_line` 支持 dry-run/persist | 候选值、条件上下限、步骤结果、持久化金额均 float；`exclusive` 无组边界；多费率类型查找与主查表口径复杂 |
| 定价确定 | `meta/services/pricing_determination_service.py` | 规则解析、取价、跨币种手工折算、返回 `pricing_status/reason/trace`；dry-run 后再持久化 | 跨币种 `amount / rate` 手工算且硬编码 2 位；单价固定 2 位；缺失汇率只判 `exchange_rate`；`persist=True` 时重复执行 `price_line`；`_adjustment_amounts` 用 Python `round` |
| 零售报价 | `meta/services/retail_price_quote.py` | 零售价、行净额、折扣；混用 Python `round`、Decimal HALF_UP、默认 `quantize` | 默认 `quantize` 是银行家舍入；`_base_price` 用 float；`_line_net` 低于 0 直接清零但无显式政策/trace |
| 促销 | `meta/services/promotion_evaluator.py` | 促销规则评估、折扣计算；`PriceQuote`/`_num`/`rule_discount` 使用 float | Python 舍入与金额层口径不一致；折扣叠加顺序和税基关系缺少统一 trace |
| 零售交易/POS | `meta/services/retail_transaction_service.py` | 交易金额、折扣、整单舍入、分摊、支付；`_trunc2` 用 `ROUND_DOWN`、`_f` 4 位 `ROUND_DOWN`、自定义 `allocate` | 独立截断与分摊实现；`AMOUNT_EPS=0.005` 作为比较；声明税额与计算税额关系分散；落库 float |
| 返利 | `meta/services/rebate_accrual_service.py`、`meta/services/rebate_settlement_service.py` | 返利计提/结算，合同 `rounding_mode`/`rounding_scale`；结算有自定义最大余数和税额拆分 | `half_even` 被映射为 `round`（实际执行 HALF_UP）；`half_up`/`half_even`/`down` 三值与平台四值域割裂；自定义分摊；`_settlement_rate` 绕过 `currency_convert` |
| 费用 | `meta/services/expense_service.py`、`meta/services/expense_common.py`、`meta/core/domain_repo.py` | 报销单金额/分摊/汇率；`round_money` 转 float；`fx_rate` 返回 float；4 位中间精度 | `TOLERANCE=0.01`、`round(float, ...)`、汇率 `round(...,12)` 散落；`currency_places` 不做租户作用域查询；与 `currencies.decimal_places` 关系未声明 |
| 采购定价 | `meta/services/purchase_pricing_service.py` | 采购价、阶梯价、来源选择；`round(...,6)`、`round(unit_price,6)` | float 舍入；`SOURCE_STANDARD_COST` / `SOURCE_ORDER` 常量未接线；与主定价引擎重复实现阶梯取价 |
| 抬头折扣 | `meta/services/sales_order_header_discount_service.py` | `compute` 预览计算并 upsert `calc_results`；`apply` 写订单快照与行分摊；同号/异号分摊分支不同 | compute/apply 的副作用边界需测试锁定；异号分摊使用自定义 HALF_UP 尾差；与 `AmountWriter` 的符号约定分散 |
| Schema/字典 | `meta/schemas/*.yaml`、`meta/scripts/migrate_enums.py` | `rounding_mode` 字典 4 值；5 处核心舍入字段 + 返利/福利字段 | 各域精度声明不一致（如 `sales_order_line.amount` 声明 4 位、`unit_price` 6 位，注释又说币种精度为准）；`rounding_mode` 缺 `half_even`/`toward_zero`/`away_from_zero` |

### 1.2 关键事实与问题定义

1. **算术内核已有，但消费层不统一**：`amount_kernel.py` 已是 `Decimal` 且 golden 向量锁定，但 `pricing_service.py`、`retail_price_quote.py`、`promotion_evaluator.py`、`retail_transaction_service.py`、`purchase_pricing_service.py`、`expense_service.py` 仍在上游用 float 或 Python `round()` 计算，导致同一个业务金额在不同入口可能出现 0.01 差异，且无法从 trace 解释差异来源。
2. **舍入语义有歧义**：`none` 与 `round` 都执行 HALF_UP，配置层看似有区别、算法层无区别；返利侧又出现 `half_even` 与 `down`，但 `half_even` 实际被错误映射到 HALF_UP。非法舍入在金额路径回落 WARNING，在 `calc_procedure_executor` 抛 `CalculationError`，形成「同类配置、两种失败方式」。
3. **含税公式存在口径缺口**：`compute_line` 的 inclusive 分支当前是 `base=line-discount`，不叠加 `net_adjustment`，且 `tax_amount = R(base - net)` 忽略 `tax_rounding`；而 `AmountWriter` 又把行折扣折进 `net_adjustment`，导致含税场景的抬头调整/行折扣行为难以统一解释。
4. **跨币种折算绕开唯一实现**：`pricing_determination_service` 用调用方传入的 `exchange_rate` 手工 `amount / rate` 并按 2 位 `round`，没有复用 `currency_convert` 的方向、日期、行号、租户作用域与缺失异常；`expense_common.fx_rate` 返回 float，丢失 `direction`/`valid_from` 等可审计信息。
5. **候选消解不完整**：`exclusive` 目前等于 `precedence`，`exclusion_group.members` / `resolution` 未参与；`best` 只能比较 `value` 占位，遇到分档记录显式拒绝；`weighted` 在权重和校验上用浮点容差，且「有权重优先于 resolution」的旧行为与新语义需要明确迁移策略。
6. **分摊与精度政策分散**：零售交易、返利结算、费用、抬头折扣都各自实现「先截断/四舍五入再分尾差」，没有统一的负数支持与 tie-break；费用 4 位、返利合同位数、零售币种位数、单据币种位数之间没有一张权威矩阵。
7. **定价确定服务重复计算**：`determine_line(persist=True)` 先 `price_line(persist=False)` 检查命中与负金额，再调用 `price_line(persist=True)` 重算并落库；两次执行理论上结果一致，但任何非确定性（候选排序依赖隐式顺序、外部上下文变化）都会造成展示值与落库值分叉，也浪费一次完整计算。
8. **留痕不足以支撑回放**：现有 trace 以浮点 JSON 为主，记录命中的 `hit_ids`、`scales`、`discount_amount/surcharge_amount`，但缺少每次舍入的输入/输出/方向/位数、跨币种方向、税率有效期行、分摊余数分配、公式版本与配置版本；无法满足「展示口径 = 落库口径 = 可复算」。
9. **错误与兼容策略不统一**：核心层有 `AmountError`/`ResolutionError`/`CalculationError`/`CurrencyRateMissing`，服务层有 `PricingError`/`SalesOrderAmountError`/`HeaderDiscountError`/`PurchasePricingError`/`RebateAccrualError`/`RebateSettlementError`；部分旧路径选择静默回落，部分严格抛错，缺少「核心严格 + 适配层兼容」的统一规则。
10. **Schema 与注释不一致**：`sales_order_line` 金额字段声明 4 位、单价 6 位，但注释与 `currency.yaml` 又把 `currencies.decimal_places` 描述为金额精度 SSOT；`rounding_mode` 字典为 locked 4 值，新增规范模式必须同步字典、5 处核心 YAML 字段、返利/福利字段与测试，不能用代码单方面扩值。

### 1.3 风险登记册

| ID | 风险 | 现状证据 | 影响 | 处置（WP） |
|---|---|---|---|---|
| R1 | float/Decimal 边界失控 | `AmountWriter._as_float`、`pricing_service._to_num`、`domain_repo.round_money` 返回 float；SQLite `REAL` | 0.01 漂移、回放不一致、舍入前已丢精度 | WP0/WP1/WP3/WP4：统一边界转换与 Decimal 内部计算 |
| R2 | 跨币种绕过 `currency_convert` | `pricing_determination_service` 手工 `amount/rate`；`expense_common.fx_rate` 返回 float | 方向错误、逆汇率舍入错误、缺汇率/租户作用域缺口 | WP3/WP8：只允许 `resolve_rate_detail`/`convert` |
| R3 | 零售参考价默认 HALF_EVEN | `retail_price_quote` 使用 `.quantize(_CENT)` 无显式 rounding | 与单据 HALF_UP 口径不一致，尾差不可解释 | WP5：显式模式 + trace |
| R4 | 促销使用 float + Python `round()` | `promotion_evaluator` `PriceQuote`/`_num`/`rule_discount` | 折扣叠加后金额与单据回写不一致 | WP5：Decimal 化 + 统一舍入/分摊 |
| R5 | `none` 与 `round` 语义重合 | `rounding.py` 两者均映射 `ROUND_HALF_UP` | 配置歧义、审计无法区分明确舍入与不处理 | WP0：规范模式 + 弃用别名 + 严格解析 |
| R6 | 返利 `half_even` 实为 HALF_UP | `rebate_accrual_service.ROUNDING_MODE_MAP` 将 `half_even` 映到 `round` | 合同约定银行家舍入时金额错误 | WP7：按合同模式真实执行 |
| R7 | 含税公式忽略 `net_adjustment` | `amount_kernel.compute_line` inclusive 分支只算 `line-discount` | 含税单据抬头折扣/附加费不生效或与不含税不一致 | WP4：v2 公式 + 兼容开关 |
| R8 | 非法舍入处理分裂 | `AmountWriter`/`_round_tax` WARNING 回落；`_op_round` 抛 `CalculationError` | 同类脏配置行为不可预测 | WP0/WP2/WP4：核心严格，旧适配器显式兼容 |
| R9 | 采购定价死常量 | `purchase_pricing_service` 的 `SOURCE_STANDARD_COST` / `SOURCE_ORDER` 未接线 | 来源选择不可解释、测试覆盖虚高 | WP8：接线或删除并补行为测试 |
| R10 | 阶梯/档位逻辑重复且类型不同 | `lookup_resolver.resolve_scale` 与 `calc_procedure_executor._op_tier` 两套 float 实现 | `total`/`incremental` 语义漂移、边界差异 | WP1/WP2：共享 Decimal 阶梯原语 + parity 测试 |
| R11 | POS 独立截断/分摊/声明税额 | `retail_transaction_service` `_trunc2`/`_f`/自定义 `allocate`/`AMOUNT_EPS` | 整单尾差、支付与税额关系难回放 | WP6：共享分摊 + 显式截断政策 + trace |
| R12 | 费用/福利/收款/服务发票精度各自为政 | `expense_common.round_money`、费用 4 位、相关服务内嵌舍入 | 多域口径漂移、回归风险扩散 | WP8：精度矩阵审计与集中收口 |
| R13 | 抬头折扣 compute/apply 边界未被锁定 | `sales_order_header_discount_service.compute` upsert `calc_results`，`apply` 写快照/行 | 预览可能污染计算表；重试/并发可能重复写入 | WP9：预览无业务副作用，apply 单事务幂等 |
| R14 | `exclusive` 等价 `precedence` | `lookup_resolver.resolve_candidates` 注释明确 `live[:1]` | 排斥组配置无效，价格/折扣可能叠加错误 | WP1：接入 `exclusion_group` 真正消解 |
| R15 | `best`/`weighted` 语义与配置不完整 | `best` 拒绝分档；`weighted` 浮点和容差；权重优先 resolution | 配置看似生效实际被忽略或静默归一 | WP1：显式度量/权重校验/兼容迁移 |
| R16 | 定价确定重复计算 | `determine_line` dry-run 后再次 `price_line(persist=True)` | 双重开销、展示与落库可能分叉 | WP3：纯计算与持久化分离 |
| R17 | 单据含税口径与其他路径不同 | `AmountWriter` inclusive 走 `compute_line` 旧分支，直录税额扩展在 VI 子类 | 同一税率/折扣在 SO/PO/VI 结果不同 | WP4/WP10：公式版本统一 + 双跑验证 |
| R18 | 含税税额舍入被忽略 | inclusive 分支 `tax_amount = round_amount(base - net, ..., rounding)`，未用 `tax_rounding` | 税码配置的 tax rounding 在含税单据失效 | WP4：`R_tax` 统一 |
| R19 | 税率/汇率日期回落今日 | `pricing_determination` `_date_key(price_date) or date.today()`；`currency_convert.resolve_rate_detail` 缺省今日 | 历史单据重算随日期漂移，回放不稳定 | WP3/WP8：业务日期必填/显式记录回落 |
| R20 | 税额仅行级舍入，缺聚合口径 | `compute_line` 逐行 `R_tax`；`tax_code` 只有 `rounding` 无聚合层级；Stripe/Odoo 均支持按税率聚合后舍入/全局舍入 | 多行同税率时整单税额与行税额之和出现分位差，无法满足税局/客户对账 | WP12/FR-038：`tax_rounding_level` + 聚合分摊 + trace |
| R21 | 价格单位与 UOM 换算未进入契约 | `rate_record.rate_qty`/`rate_unit` 已存在，但 spec 未定义 `qty × rate / rate_qty` 与跨 UOM 换算、舍入时点 | 跨计量单位/每箱每打价格算错，单价与金额尾差不可解释 | WP12/FR-040：共享 UOM/价格单位原语 + 快照 |
| R22 | 促销并发仅 `exclusive`/预留 `best_price` | `promotion_rules.concurrency_mode` 只有 exclusive，best_price 未启用；无叠加/最优组合/分摊顺序契约 | 多渠道促销只能单条生效，或自定义实现破坏确定性与税基 | WP12/FR-041/FR-042：并发模式 + 最优组合 + 分摊顺序 |
| R23 | 三层币种与汇率类型/日期策略缺失 | `sales_order` 有 `exchange_rate/type/date` 快照，但 `currency_convert` 仅做单次折算；无本位币/报表币种与汇率尾差分类 | 多币种报表、汇兑尾差与历史重算口径不一致 | WP12/FR-039：三层币种、rate type/date 策略、FX 尾差 |
| R24 | 无统一快照与重算失效契约 | 仅报价行有 `config_snapshot`/`price_snapshot` 字段；`calc_result` 与 trace 未定义快照内容/哈希/重算触发 | 配置或税率/汇率变化后历史单据重算漂移，退款/红冲无法按原价回放 | WP12/FR-043：`pricing-snapshot.v1` + 显式重算触发 |
| R25 | 退款/红冲与现金舍入缺统一政策 | 零售/POS 有整单舍入与退货字段，但无按原单折扣/税比例分摊与尾差分类；现金舍入与金额精度混用风险 | 部分退货/红冲金额与税不对账，现金收款尾差无解释 | WP12/FR-044/FR-045：尾差分类、现金舍入、原单比例分摊 |
| R26 | 诊断与批量性能无基线 | trace 缺步骤跳过原因/配置哈希/引擎版本；逐行查询币种/税率/汇率存在 N+1 风险 | 大单据定价慢、问题定位依赖人工，无法自动回放 | WP12/FR-046：诊断/回放 helper、批量上下文、性能基线 |

---

## 2. 目标、非目标与成功指标

### 2.1 目标

- **G1 数值唯一**：所有定价与金额计算在内部使用 `Decimal`；同一输入在任意入口得到逐位一致结果，且结果可按 trace 复算。
- **G2 舍入唯一**：`rounding.py` 是唯一方向映射；`currencies.decimal_places` 是金额精度唯一真源；各域特殊位数必须显式登记在精度矩阵中。
- **G3 汇率唯一**：所有跨币种金额必须经 `currency_convert`，保留 `direct`/`inverse` 语义、日期、类型、行号与租户作用域；缺失汇率显式失败。
- **G4 税额唯一**：所有税率查询经 `tax_rate_resolver`，按业务日期与租户取数；含税/不含税公式统一，`tax_rounding` 在两条路径都生效。
- **G5 取价可解释**：`lookup_resolver` 完整实现 `precedence` / `exclusive` / `best` / `weighted`，所有候选排序、组内获胜、权重与阶梯定档都进入 trace；`calc_procedure_executor` 与查表共用阶梯语义。
- **G6 一次计算**：`PricingDeterminationService` 纯计算与落库分离；预览、报价、落单使用同一计算结果，不重复执行。
- **G7 分摊守恒**：统一最大余数分摊，支持正负总额、确定性 tie-break、总额守恒与余数可追溯；零售/POS/返利/费用/抬头折扣全部复用。
- **G8 边界清晰**：核心严格失败；旧适配层兼容有开关、有 WARNING、有 trace、有删除期限；API 既有错误码/原因码不回退。
- **G9 税额聚合可配置**：支持行级/税组级/单据级税额舍入；聚合组内先聚合税基再计税，再按最大余数分摊回行，整单税额与行税额可对账。
- **G10 价格与币种上下文完整**：价格单位 `rate_qty` 与 UOM 换算显式；单据币种/本位币/可选报表币种三层口径与汇率类型/日期策略可审计；汇率尾差单列。
- **G11 优惠组合可解释**：促销/费率支持排他、择优、最优组合、顺序/并行叠加；分摊顺序与税基固定；最优组合确定、可复现、有 trace。
- **G12 快照可回放**：定价结果冻结为 `pricing-snapshot.v1`；重算由显式触发；历史回放、退款/红冲按原单快照与比例分摊，不重新取价。

### 2.2 非目标

- 不重写业务单据流程、状态机、审批流、权限模型或 UI 交互。
- 不改变既有主数据对象关系、表名、列名与已有数据库迁移历史；需要新增/调整的字段与字典按 `meta/schemas/*.yaml` SSOT 流程处理，不手写迁移。
- 不引入新的外部依赖（如 QuantLib、pricing library）；使用标准库 `decimal` 与现有模块。
- 不在本轮统一 PostgreSQL/SQLite 物理列类型（SQLite 仍可能存 `REAL`），但必须把所有转换收口到显式边界；物理类型升级另立 spec。
- 不修改与本主题无关的租户 PG/RLS、后端清单、前端样式或 worktree 规则。
- 不要求一次性删除所有历史别名；兼容开关必须保留到 §8 规定的退出阶段，且不允许新代码继续使用。

### 2.3 成功指标

| 指标 | 目标 |
|---|---|
| M1 计算路径 Decimal 化 | `meta/core/{amount_kernel,amount_writer,rounding,lookup_resolver,calc_procedure_executor,currency_convert,tax_rate_resolver}.py` 业务计算中无隐式 float 运算；上游 `pricing_service` / `pricing_determination_service` 无 float 算术 |
| M2 舍入入口收敛 | `meta/services/` 中金额相关路径直接调用 `round(...)`、`.quantize(...)`、`round_money(...)` 的地方全部迁移或登记；新增代码静态守卫零违规 |
| M3 定价确定性 | 同一输入/配置重复执行 100 次，trace 中金额、命中 ID、排序、分摊余数逐位一致；随机打乱候选输入顺序结果一致 |
| M4 跨币种可审计 | 每条跨币种 trace 必含 `from_currency`/`to_currency`/`rate`（字符串）/`direction`/`rate_type`/`valid_from`/`row_id`/`target_scale`/`mode` |
| M5 公式可回归 | 旧/新含税公式在双跑期差异全部可枚举；切换 v2 后 golden 与业务样本通过；`AMOUNT_INCLUSIVE_TAX_FIRST` 可回退 |
| M6 分摊守恒 | 任意正负总额、任意权重，分摊结果 `Σ result == total`（目标精度）恒成立；尾差分配顺序可由测试复现 |
| M7 留痕完整 | trace 中的每个金额都能从输入、配置、汇率、税率、舍入步骤复算；无浮点 JSON 数值损失 |
| M8 旧契约不回归 | 现有金额/定价/返利/费用/发票/零售测试全绿；既有 `pricing_status`/`reason`、异常类规则码与 API 字段保持兼容（除非在 §8 明确退出） |
| M9 税额聚合对账 | `tax_group`/`document` 模式下聚合税额与逐行分摊之和逐位相等；`line` 模式保持既有结果；Stripe 式含税样本（如 79.20 EUR / 19% -> net 66.55、tax 12.65）与多行同税率样本通过 |
| M10 价格单位/UOM 可复算 | 跨 UOM、`rate_qty`（每 10 个/每箱等）与 0/2/3 位币种样本结果与手工推导逐位一致；换算因子与归一数量在 trace 中可复算 |
| M11 优惠组合确定性 | 同一促销集合重复执行与乱序输入得到相同最优组合与分摊；trace 记录每个规则的选中/跳过原因与 tie-break |
| M12 快照回放一致 | 配置/税率/汇率变更后，用原单 `pricing-snapshot.v1` 回放仍得到原结果；退款/红冲按原单快照比例分摊且总额/税额守恒 |

---

## 3. 关键架构决策（ADR）

### ADR-01 内部 `Decimal` 真源与显式边界

**决策**：计算层内部统一 `Decimal`；建立 `meta/core/amount_types.py` 作为金额相关类型/边界转换的唯一入口（严格解析委托既有 SSOT `meta/core/guard_support.as_decimal_or_raise`，**不**在 `coercion.py` 新增严格层，禁止复制 helper）：

- `parse_decimal(value, *, field, allow_none=False)`：严格解析薄包装，委托 `guard_support.as_decimal_or_raise(..., error_cls=AmountError)`；支持 `int`/`Decimal`/`str`；对 `float` 输入通过 `Decimal(str(value))` 并记录 `source_type=float`；非法值抛 `AmountError`，错误码 `AMOUNT_NOT_NUMERIC`，错误带 `rule`/`field`。新路径禁止静默 `None -> 0`，仅旧适配层可显式调用宽容包装（`coercion.as_decimal`）。
- `to_storage_number(value: Decimal, *, backend='sqlite')`：唯一允许的存储边界转换。SQLite `REAL` 返回 `float`，并在 trace/调试日志标记 `storage_lossy=true`；PG/NUMERIC 目标后续直接传 Decimal 字符串或适配器支持的类型。禁止在 service 内自行 `float()`。
- `to_api_number(value: Decimal)`：既有 API 数值字段兼容适配（保持现有 JSON 类型约定）；计算内部与 trace 不使用该函数。
- `to_trace_string(value: Decimal)`：trace/审计 JSON 统一输出十进制字符串（不使用科学计数法，保留实际 scale），配合 `scale` 和 `rounding` 字段。
- 运算前使用局部 `decimal.localcontext()` 设置足够精度（建议至少 `prec=28`，除法中间结果保留至少 12 位或按显式 scale 截取），不修改全局 decimal context。
- 禁止在计算路径中使用 `float()`、`round(x, n)`、`numpy` 浮点或未显式指定 `ROUNDING` 的 `.quantize()`。

**规则**：
1. 内核/服务签名中的金额、数量、费率、税率、汇率、权重、基数以 `Decimal` 为计算类型；旧调用方传 `float` 时在入口适配层一次性转换。
2. 返回给旧 API 的 `unit_price`/`amount` 等字段如既有测试要求 `float`，只在最外层转换，且不得再次舍入；返回值同时可附 `*_decimal`/trace 供新调用方使用（新增键不破坏旧消费方）。
3. 所有比较（如负金额、总额守恒、权重和、容差）使用 `Decimal` 与显式阈值；不得使用浮点 epsilon 近似替代金额相等判断。

### ADR-02 舍入 SSOT 与规范模式

**决策**：`meta/core/rounding.py` 扩展为规范模式 + 兼容别名：

```python
CANONICAL_ROUNDING_MODES = (
    'half_up', 'half_even', 'toward_zero', 'away_from_zero', 'ceil', 'floor',
)
LEGACY_ROUNDING_ALIASES = {
    'round': 'half_up',
    'none': 'half_up',      # 兼容旧配置；新配置禁止使用
    'down': 'floor',        # 仅返利旧配置兼容；新配置使用 toward_zero/floor
}
```

映射到 `decimal` 常量：

| 规范模式 | decimal 常量 | 语义 |
|---|---|---|
| `half_up` | `ROUND_HALF_UP` | 四舍五入（现有金额主口径，负数对称：-2.5 -> -3） |
| `half_even` | `ROUND_HALF_EVEN` | 银行家舍入 |
| `toward_zero` | `ROUND_DOWN` | 向零截断 |
| `away_from_zero` | `ROUND_UP` | 远离零进位 |
| `ceil` | `ROUND_CEILING` | 向正无穷 |
| `floor` | `ROUND_FLOOR` | 向负无穷 |

接口约定：
- `resolve_rounding_mode(value, *, strict=False, default=None)`：`strict=True` 时未知/别名直接抛 `AmountError(rule='AMOUNT_ROUNDING_INVALID')`（非金额场景由调用方映射为 `CalculationError`/`ResolutionError`）；`strict=False` 仅用于旧适配层，非法值回落 `default` 并由调用方记 `WARNING` + trace `rounding_fallback=true`。
- `is_valid_rounding_mode(value, *, allow_legacy=True)`：旧调用默认允许别名；新定价/新单据路径传 `allow_legacy=False`。
- `round_by_mode(value, decimals, mode)`：内部对非 Decimal 输入先经统一解析；精度经 `normalize_decimals`；**不吞非法数值**（由调用方决定旧兼容）。`round_amount` 保留作为金额入口，行为委托 `round_by_mode`，不再接受非法模式静默回落（除非调用方明确 `legacy=True`）。
- `none` 的历史歧义：旧配置继续执行 HALF_UP 以满足零回归；新增/修改配置校验拒绝 `none`，读取旧值时 trace 标记 `legacy_alias='none'`，并在 P2 给出配置迁移提示。

**平台字典协调**：`rounding_mode` 是动态真源。扩值必须同步：
1. `meta/scripts/migrate_enums.py` 的 `ROUNDING_MODE_VALUES`（新增 `half_up`/`half_even`/`toward_zero`/`away_from_zero`，保留旧值用于旧数据读取；`none`/`round` 标为 deprecated 或仅兼容读取）；
2. 五处核心舍入字段的内联枚举/校验：`allocation_rule.rounding`、`allocation_result.rounding`、`rate_type.rounding`、`pricing_period.rounding`、`tax_code.rounding`；
3. 返利/福利等使用 `rounding_mode` 的 schema（如 `benefit_rate.rounding_mode`、`benefit_coverage_rule.rounding_mode`、`rebate_contract.rounding_mode`、`rebate_contract_type.default_rounding_mode`）评估是否统一到规范模式；返利保留独立 `rebate_rounding_mode` 但在服务层修复映射；
4. `meta/tests/unit/test_rounding_unification.py` 更新为「6 规范模式 + 旧别名映射」断言，保留 `none/round -> HALF_UP` 与非法路径行为测试的兼容版本；
5. schema/字典生成与校验测试（如有）同步通过，禁止只改代码不改字典；
6. 同步既有代码侧枚举镜像：`meta/core/amount_kernel.py::_checked_rounding` 与 `meta/core/pricing_seed.py::ROUNDINGS`（当前均为 `none/round/ceil/floor`），并保持 `rounding.py::round_amount`/`normalize_decimals` 的旧签名与旧行为（兼容期 `legacy=True` 或默认兼容，新路径严格），避免破坏既有调用方与 `test_rounding_unification.py` 的静态镜像断言。

### ADR-03 精度矩阵（Precision Matrix）

所有金额计算必须从下表中找到自己的 `scale` 与默认方向；表外场景不得自行发明精度。`decimals` 均按 `normalize_decimals` 规则限制在 `0..8`（`MAX_AMOUNT_DECIMALS=8`）。

| 域/对象 | 精度真源 | 默认方向 | 规则与说明 |
|---|---|---|---|
| 单据行/抬头金额（SO、PO、报价、供应商发票、收款、服务发票等） | `currencies.decimal_places` | `half_up` | 通过 `AmountWriter` / `amount_kernel`；税额方向按 `tax_code.rounding`；禁止在服务里写死 2 位 |
| 单据行单价 | 显式 `price_scale`；默认 = 币种精度；销售订单行 schema 允许至 6 位 | `half_up` | 金额是权威值；单价舍入产生的差额记 `price_rounding_adjustment`（见 ADR-04/§4.4），不得静默用 `qty*unit_price` 覆盖金额 |
| 定价过程中间值/费率 | 步骤 `round` 显式 `params.mode`，否则 `rate_type.rounding`，再否则 `pricing_period.rounding`；未配置时按 §8 严格开关 | 由配置决定 | 过程内部不强制币种 2 位；最终写入单据前按金额精度收口；trace 保留高精度字符串 |
| 定价阶梯档位边界/费率 | 配置数值解析为 `Decimal`，不预先舍入 | 不适用 | 半开区间 `[from, to)`；`rate_qty` 折算每单位费率时保留高精度，最终按过程/单据精度收口 |
| 零售报价/促销折扣 | `currencies.decimal_places` | `half_up` | 禁止 Python `round()` 和默认 `.quantize`（HALF_EVEN）；折扣叠加每步以显式模式舍入并记录；行净额不得直接 `max(0, ...)` 隐藏负值，负值按政策返回/拒绝并记 trace |
| POS 零售交易 | `currencies.decimal_places`；中间计算最多 8 位 | 资金/税额默认 `half_up`；历史 `_trunc2` 的截断作为**显式兼容政策** | 保留截断必须在政策中声明为 `toward_zero` 并记录 `policy='pos_legacy_trunc'`，P2 由业务确认是否切到 `half_up`；整单分摊统一走共享算法 |
| 返利计提/结算 | 合同 `rebate_contract.rounding_scale`（默认 2，校验 0..8） | 合同 `rounding_mode`：`half_up`/`half_even`/`down`（旧） | `half_even` 必须执行 `ROUND_HALF_EVEN`；`down` 兼容映射 `floor`，新配置建议 `toward_zero` 或 `floor` 明示；用共享分摊替代自定义最大余数 |
| 费用报销 | 现有 4 位中间金额政策显式登记为 `expense_amount_scale=4`；入账/支付边界按目标币种精度 | `half_up` | 4 位仅作为费用域登记政策，不再散落 `round(float,4)`；汇率保留 Decimal 与方向，金额折算走 `currency_convert`；分摊统一共享实现 |
| 福利/保险等精算金额 | 现有 schema 的 `rounding_mode` + `rounding_unit`/用途字段 | 配置值；缺省 `half_up` | 纳入审计清单，转换为规范模式；明确是保额、缴费额还是给付额；不得复用模糊的默认量化 |
| 通用分摊结果 | 目标金额精度（通常 = 币种精度或合同/费用登记精度） | 由调用方显式传入；默认 `half_up` | 统一最大余数算法；返回每项 `Decimal`，总和与目标总额逐位相等 |

### ADR-04 币种折算唯一入口

**决策**：`meta/core/currency_convert.py` 是唯一汇率查询与折算实现。

1. **查询**：使用 `resolve_rate_detail(ds, from_currency_id, to_currency_id, rate_date, rate_types=..., tenant_id=...)`：
   - `from/to` 是币种 ID（按 `currency.yaml` 主键），定价表/单据使用币种编码时，先通过租户作用域查询解析到币种行，同时取得 `decimal_places` 与编码；
   - 返回 `{rate: Decimal, rate_type, valid_from, row_id, direction}`，`direction` 为 `same|direct|inverse`；
   - `inverse` 汇率按现有规则 `1/raw` 量化到 10 位 `HALF_UP`；trace 记录 `raw_rate`、`direction=inverse`、`quantized_scale=10`，避免回放时误以为是直接汇率；
   - `rate_date` 业务日期必填（单据日期/定价基准日）；缺日期时旧路径允许今日回落但必须记 `date_fallback=true` + WARNING，新路径列为配置错误；
   - 查无记录返回 `None` 或 `resolve_rate` 抛 `CurrencyRateMissing`；数据库/租户异常不得吞成「无汇率」以外的成功路径。
2. **折算**：跨币种金额使用 `convert(amount, from_currency=..., to_currency=..., rate_date=..., ds=..., rounding=..., decimals=..., rate_type=...)`；同币种直接返回原值（不舍入）。
3. **定价确定的特殊约束**：
   - 删除 `amount / exchange_rate` 手工计算；统一以价目表币种为 `from`、订单币种为 `to` 调 `currency_convert`（注意 `currency_rates.rate` 语义为 `1 from = rate to`，当前确定服务文档中的 `exchange_rate` 定义与 `currency_convert` 方向可能相反，实现前必须用方向测试锁定并写迁移说明，禁止沿用「调用方传入的汇率方向猜谜」）。
   - 兼容参数 `exchange_rate`：仅作为旧调用方 override 适配，转 `Decimal` 后构造显式 `RateResolution`，trace 标记 `rate_source='caller_override'`；内部不得绕过精度/方向记录。P2 在调用方全部迁移后弃用。
   - 缺少汇率时 `determine_line` 保持外部返回 `pricing_status='failed'`, `reason='CURRENCY_MISMATCH'`，并在 `trace.currency` 记录 `from/to/rate_date/rate_type/error_code=CurrencyRateMissing`，不抛异常穿透到 API（保持既有降级保存契约）。
4. **金额与单价的关系**：折算后订单币种金额按订单币种精度收口为权威 `amount`；`unit_price` 按 §3 ADR-03 的 `price_scale` 计算。若 `round(qty * unit_price, amount_scale) != amount`，必须在 trace 记录 `price_rounding_adjustment`，并由调用方明确以 `amount` 为准（明细金额/税额/总额使用 `amount`，单价仅作展示/重算参考），不得悄悄覆盖 `amount`。

### ADR-05 税率与税额

**决策**：

1. 税率只通过 `tax_rate_resolver.resolve_tax_rate(ds, tax_code_id, on_date, tenant_id=...)` 获取（现有实现已用 `apply_tenant_scope`，新函数复用同一租户作用域）；区间为 `[effective_from, effective_to)`，同日期按 `effective_from DESC, id DESC`；`on_date` 使用单据/行所属业务日期（订单日期、发票日期、定价基准日），不使用系统今日。新路径必须传业务日期；现有 `on_date=None` 回落今日的行为仅保留在旧兼容调用并 trace `date_fallback=true`。
2. 无生效税率：
   - `AmountWriter` 路径保留既有外部失败语义（`SalesOrderAmountError`，`rule='tax_rate_missing'`），内部统一包装为 `TaxRateMissingError`（**定义在 `tax_rate_resolver.py`**，镜像 `currency_convert.CurrencyRateMissing`；带 `tax_code_id`、`on_date`、`tenant_id`、`details`；可选在 `amount_errors.py` re-export），避免调用方捕获错类型；
   - 新定价/费用/零售路径缺税率时显式失败，不得按 0% 继续；若业务确需免税，必须显式使用税率 0 的税码或 `tax_rate=0` 配置并留痕。
3. 税额舍入使用 `tax_code.rounding`（规范模式/旧别名兼容）；`tax_rounding` 优先于金额 `rounding`。`AmountWriter._round_tax` 的非法值 WARNING 回落只保留为旧适配行为，并在 trace 标记；新路径由严格解析抛错。
4. `compute_line` 的 `tax_rate=None` 语义保持「不计税」（`tax_amount=0`）；inclusive 模式明确要求非 `None` 税率且 `1 + rate/100 > 0`，否则抛 `AmountError`。

### ADR-06 行金额与含税/不含税公式

**决策**：`amount_kernel.compute_line` 保持返回键 `line_amount / discount_amount / net_amount / tax_amount / gross_amount`（全部 `Decimal`），目标公式如下（`R` = 按金额精度与方向，`R_tax` = 按金额精度与税码方向）：

不含税（exclusive，默认）：

```text
line     = R(qty × price × sign)
discount = R(line × discount_pct / 100)
net      = R(line − discount + net_adjustment)
tax      = R_tax(net × tax_rate / 100)        # tax_rate is None -> 0
gross    = net + tax
```

含税（inclusive，v2 目标）：

```text
line       = R(qty × price × sign)
discount   = R(line × discount_pct / 100)
gross_base = R(line − discount + net_adjustment)
tax        = R_tax(gross_base × tax_rate / (100 + tax_rate))
net        = gross_base − tax
gross      = gross_base
```

要求：
1. `discount_pct` 由单据行作为独立入参传入；`AmountWriter` 不再把行折扣预计算后塞入 `net_adjustment`。`net_adjustment` 只表示抬头折扣/附加费分摊额（signed），避免折扣被重复扣减。
2. 含税 v2 必须应用 `net_adjustment`，并使用 `tax_rounding`；`tax = gross_base - net` 仅在 v2 作为兼容展示/校验关系时保留，核心税额由 `R_tax` 决定，确保税码舍入生效。
3. 退货/红字：`sign=-1` 作用于 `line`；`discount` 基于带符号的 `line` 计算，保持与现行符号语义一致；`net_adjustment` 由调用方按单据方向传 signed 值。所有符号约定用 golden 锁定（至少正单、退货、行折扣、抬头折扣、附加费、含税混合六类）。
4. 精度校验：`decimals` 必须为 0..8 整数；`rounding`/`tax_rounding` 用严格模式校验；非法输入抛 `AmountError`。`discount_pct` 限制在 `0..100`（或按业务扩展显式校验），负折扣由 `net_adjustment`/附加费表达。
5. **兼容切换**：旧含税公式（不叠加 `net_adjustment`、税额用 `base-net`）由 `AMOUNT_INCLUSIVE_TAX_FIRST=0` 保留；开启后执行 v2。双跑期由 `AMOUNT_DUAL_RUN` 记录旧/新差异及输入摘要，不静默选值。切换 v2 前必须完成 §7 的回归矩阵与业务抽样确认。
6. 直录税额（供应商发票 `tax_mode='line_direct'` 等）继续作为服务层扩展点保留：校验容差、采用直录税额时必须在该单 trace 中标记 `tax_source='declared'`，不得被通用内核覆盖；其逻辑集中到单一 helper，不再在多个子类复制。

### ADR-07 定价查表与候选消解

**决策**：在 `lookup_resolver` 的纯函数边界内完成全部候选语义；DB 加载由 `PricingService` 负责，把 `rate_type.exclusion_group_id` 与 `exclusion_group` 配置（`members`、`resolution`）随候选传入，内核不查库。

1. **排序与命中**：所有候选按 `priority asc, id asc` 确定性排序；槽位按 `lookup_sequence.steps` 的 `seq` 升序；`hit_policy=exclusive` 命中即止，`additive` 累加后续槽位；跳过原因保留现有枚举并补充 `excluded_by_group`。
2. **`precedence`（默认）**：返回排序后第一条有效候选；行为保持不变。
3. **`exclusive`**：
   - 按候选的 `exclusion_group_id` 分组；无组候选不参与排斥；
   - 对每个组读取 `exclusion_group.members`（有序费率类型编码数组）与 `resolution`：
     - `first_in_sequence`：按 `members` 中成员顺序选最早出现的组内候选；同成员多记录按 `priority asc, id asc`；组内不存在于 `members` 的费率类型视为配置错误，抛 `ResolutionError`（配置校验期也应拦截）；
     - `keep_highest`：按候选 `value` 取最大（`Decimal` 比较）；同值按 `priority asc, id asc`；若组内存在带 `scale`/`scale_semantic` 的分档记录，因 `value` 为占位值而拒绝该组（抛 `ResolutionError`，提示改用 `first_in_sequence` 或去分档），不得静默选错价；
     - 组内仅 1 条候选时直接保留；
   - 每组收窄为 1 条胜者后，若配置为 `exclusive`，在剩余候选（组胜者 + 无组候选）上再按 `precedence` 取最终结果；调用方需要累加时由 `hit_policy`/多槽位语义处理，trace 必须记录每组 `group_id/members/resolution/winner/loser`。
   - 兼容期：无 `exclusion_group` 配置时保持与 `precedence` 相同行为，并在 trace 标记 `group_filter='none'`，避免旧数据突变。
4. **`best`**：
   - 必须显式提供 `measure`，当前支持 `min_amount` / `max_amount`，未提供或未知值抛 `ResolutionError`；
   - 比较对象为候选 `value`；带 `scale`/`scale_semantic` 的候选继续拒绝（直到实现按数量定档后费率比较的状态，届时另立扩展）；
   - 同值 tie-break `priority asc, id asc`；返回 1 条候选。
5. **`weighted`**：
   - 仅当 `resolution='weighted'` 时允许无权重错误路径？目标契约：所有参与候选必须带 `allocation_weight`，权重为 `Decimal` 且 `>0`，权重和必须**精确等于 1**（`Decimal` 精确比较，不接受浮点 epsilon 静默通过；配置来自 JSON 浮点时在加载层先按字符串转 Decimal，发现精度伪影应在校验期报错并提示重配）；
   - 不满足全部有权重、权重非正、权重和 != 1、存在分档记录（加权 `value` 占位无法解释？若分档记录先按 `scale_qty` 定档后加权是后续能力，本期显式拒绝并给错误）均抛 `ResolutionError`；
   - 加权结果：`weighted_rate = Σ(per_unit_rate_i × weight_i)`，`amount = weighted_rate × base`；返回全部候选并置 `weighted=true`，trace 记录每个 `candidate_id/rate/weight/contribution`；
   - 旧兼容：历史上「任意候选带权重即自动加权、`measure` 被忽略」的行为在 P0/P1 保留但标记 `resolution='weighted_legacy'` + WARNING；P2 在配置迁移完成后改为仅接受明确 `resolution='weighted'`，混合/隐式权重报配置错误。
6. **分档/阶梯**：
   - 档位边界与 `rate` 一律 `Decimal`；区间 `[from, to)`，`to` 空 = `+inf`；
   - `total`：按 qty 命中首个覆盖档取该档费率；未命中任何档抛 `ResolutionError`（空档允许配置但运行期显式失败）；
   - `incremental`：分段 `seg = max(0, min(qty, hi) - lo)`，`total += seg × tier_rate`，返回等效每单位费率 `total / qty`（qty<=0 返回 rate 0，保持现有语义）；`rate_qty` 折算只做一次；
   - 所有区间校验（`from < to`、不重叠）使用 Decimal；非法配置抛 `ResolutionError`；`rate_qty <= 0` 目标为配置错误（旧兼容期允许回落 1 + WARNING + trace，P2 移除）。
7. **Trace 重要性**：每次查表/消解输出 `LookupTrace`：槽位、key_schema、hit_ids、按候选排序的跳过原因（含 `not_in_slot_key`、`record_inactive`、`excluded_by_group`）、`weighted`、`scales`（命中档位、输入 qty、分段明细、折算前/后费率）。所有数值存字符串，配置版本/组 ID 也入 trace。

### ADR-08 计算过程执行器

**决策**：

1. `StepContext.state`、`base`、`running_net_amount`、`StepResult.amount`、`subtotals` 全部 `Decimal`；`execute` 返回金额为 `Decimal`；`StepResult.to_dict()` 用于持久化/API 时由统一适配输出（内部可保留 Decimal，trace 用字符串）。
2. 算子签名统一返回 `Decimal`；`float` 只允许出现在极旧的配置文档解析 adapter 中并立即转 Decimal。公式算子 `_safe_eval` 使用 `Decimal`：AST 数值常量转 `Decimal(str(node.value))`，变量从 `state` 读取 `Decimal`；拒绝非数值/除零/非法节点；仍不使用 `eval`。
3. 阶梯算子 `_op_tier` 与 `lookup_resolver.resolve_scale` 共享同一纯函数原语：**原地扩展**既有 `meta/core/rate_record_match.py`（已有 `in_window`/`keys_match`/`order_key`/`select_band` 且被 `lookup_resolver` 使用；不新建 `pricing_scale.py`，不合并销售/采购/分包三套取价编排）：统一 Decimal 转换、半开区间、`total`/`incremental`、`qty<=0`、`to=None` 语义，保留既有 `is_blank`（视 `None/''/0/'0'` 为空白）、`end_inclusive=False`、`upper_inclusive=True` 语义；两处只做状态读写/返回形式转换，不再各写一套。
4. `_op_round`：
   - 模式优先级目标：`params.mode` > `rate_type_rounding` > `pricing_period_rounding` > 严格模式默认 `half_up`；
   - 非法模式在定价路径抛 `CalculationError`（带 `seq`/`element_type`/`mode` 细节）；
   - 兼容期（`AMOUNT_ROUNDING_STRICT=0`）：`params.mode` 与 `rate_type_rounding` 都缺失时保持现有行为（数值不变），现有测试 `10.005` 不变；严格模式（`AMOUNT_ROUNDING_STRICT=1`）要求显式模式或按优先级取默认/配置，不得静默不处理。切换严格模式时必须同步更新该测试并保留兼容测试分支。
   - 每次 round 步骤 trace 记录 `input`、`output`、`scale`、`mode`、`source`（params/rate_type/pricing_period/default/legacy-none）。
5. 过程执行结果落 `calc_result` 时，金额/步骤结果使用统一 Decimal 持久化边界；JSON 字段中的 step trace 用字符串，避免 `calc_result` 读回后再次经 float 丢精度。读取旧库中的 calc_result（历史 float/数字）由读取适配层显式 `Decimal(str(...))` 并标 `legacy_numeric=true`。

### ADR-09 定价确定：一次计算 + 持久化分离

**决策**：重构 `PricingDeterminationService`：

1. **纯计算**：`determine_line(...)` 默认 `persist=False` 时只执行一次完整流程：
   - 解析规则/价目表/过程/序列；
   - 加载候选并执行 `PricingService.calculate_line(...)` 一次（新增纯计算入口，不复用 `price_line(persist=False)` 后再调用 `price_line(persist=True)`）；
   - 返回 `pricing_status='determined'`/失败原因、`unit_price`/`amount`（Decimal 内部值 + 兼容 float 输出）、完整 trace。
2. **持久化**：`persist=True` 或新 `persist_outcome(outcome)` 使用同一次计算结果写 `calc_result`/`calc_detail`/`price_trace`，不再重新计算；写入必须幂等（使用确定性 `result_code`/业务键），失败返回/抛出规则与现有一致。若调用方需要在事务中重算，必须显式调用新方法并在同一事务内完成。
3. **一次计算接口**：`PricingService` 提供纯计算与落库分离的接口（如 `calculate_line(...) -> PricingCalculation` 与 `persist_calculation(calculation, ...) -> result_id`）；`price_line(...)` 保留旧签名作为兼容包装，内部调用二者但不得在 `persist=True` 时重复计算。
4. **跨币种**：按 ADR-04 执行；`exchange_rate` 兼容参数作为旧 override 适配并记录来源；删除手工 `/rate` 和硬编码 2 位舍入。`unit_price` 精度按 `price_scale` 并记录 `price_rounding_adjustment`。
5. **负数与失败**：`net_amount < 0` 仍触发 `NEGATIVE_AMOUNT` 并降级保存（既有 W2-C 契约）；折扣/附加费汇总改用 Decimal 与统一舍入，不再 Python `round`。`ZERO_QTY`、`NO_CANDIDATE`、`NO_DETERMINATION`、`NO_RATE_TABLE`、`CURRENCY_MISMATCH` 原因码保持不变，新增细节进 `trace.error_code`/`trace.details`。
6. **日期**：`price_date` 用于规则有效期与税率/汇率；旧调用不传时保留今日回落但 trace 记 `date_fallback=true`，新单据接线必须传业务日期。

### ADR-10 单据回写与抬头折扣原子性

**决策**：

1. `AmountWriter`：
   - `preview_line_values` 通过 `compute_line` 一次得到 `line_amount/discount_amount/net_amount/tax_amount/gross_amount`；将 `line.discount_percent` 作为 `discount_pct` 传入，`net_adjustment` 仅含 `header_discount_amount + header_surcharge_amount`（signed），删除 `line_discount` 预计算与二次扣减；
   - 税率/税码通过 `tax_rate_resolver.resolve_tax_rate`（业务日期、租户）获取；税码 round 通过 `tax_codes.rounding` 严格/兼容策略；
   - 币种精度查询集中到租户作用域 helper，返回 `int` + 币种编码；精度非法按旧兼容/严格策略明确处理；
   - `_as_float` 收敛到 `amount_types.to_storage_number`，trace/调试保留 Decimal 字符串；所有写回字段的来源可追溯；
   - 抬头汇总直接对行金额（已量化到金额精度）求和，不在汇总时二次舍入；如需调整精度必须显式记录 `rollup_adjustment`。
2. `SalesOrderHeaderDiscountService`：
   - `compute` 是预览/试算：不修改订单、订单行、库存或后续业务状态；允许 upsert 确定性 `calc_results` 记录（`CR_HD_{order_id}_{seq}`），但必须保证幂等、可重复调用不产生多条不同结果；输入变化会产生同键覆盖/新 seq 由明确规则定义；
   - `apply` 在**一个事务**内重新计算（或使用已验证 outcome）并写入订单抬头快照（`-D`/`+S` signed 存储）、行分摊字段、分摊 trace/`calc_results`；任何一步失败整体回滚；重试幂等；
   - 同号与异号分摊统一走共享最大余数算法（提供正负总额与权重符号约束），不再单独实现 HALF_UP 尾差；行的 `header_discount_amount`/`header_surcharge_amount` 与 `AmountWriter` 的 `net_adjustment` 符号契约用测试锁定，禁止双重取反；
   - `calc_results` 预览与 apply 写入需要区分 `status`/版本或使用确定性 `result_code`，避免预览结果被误当作已应用结果；具体字段以现有 `calc_result.yaml` 约束为准，不新增未声明列。

### ADR-11 分摊算法统一

**决策**：`amount_kernel.allocate(total, weights, *, decimals=2, rounding='half_up') -> List[Decimal]` 成为唯一分摊算法，支持：

1. 输入：`total` 可为正、负或 0；`weights` 为非负 `Decimal` 序列（允许 0 权重），权重和必须 `>0`；`decimals` 0..8；`rounding` 规范/旧兼容模式。
2. 计算：
   - 将 `total` 按 `decimals`/`rounding` 规整为 `T_q`（若调用方保证已量化则无变化，否则记录 `allocation_input_rounded=true`）；
   - 精确份额 `share_i = T_q × w_i / Σw`；
   - 以 sign-aware 截断求初始分配：正总额用 `floor`、负总额用 `ceil`（等价于向零截断），确保初始分配绝对值不超过精确份额；
   - 余数 `rem = T_q - Σbase_i` 以一个最小货币单位 `unit=10^-decimals` 为单位按顺序分配：按各份额小数部分绝对值降序；小数部分相同按原始索引升序；负总额分配负单位；循环直至余数为 0；
   - 返回结果与 `T_q` 总和逐位相等；零权重结果为目标精度 `0`。
3. 校验：权重为负/非数值/总和为 0/存在 NaN/Infinity 抛 `AmountError`；`total=0` 时返回全 0（权重仍需合法非负且总和>0，若全 0 权重直接返回全 0 或按调用方错误策略，默认抛 `AMOUNT_ALLOCATION_WEIGHT_ZERO` 除非显式允许）。
4. 所有现有自定义分摊（零售交易、返利结算、费用、抬头折扣、`allocation_service.plan` 如适用）改为委托该函数并保留外部返回结构；返回 trace 记录 `decimals`、`rounding`、原始份额、余数单位分配明细。
5. `rollup` 只做行金额求和（各金额已同精度），空行跳过、缺值按 0 的既有容错保留；若输入精度不一致，先明确按目标精度规整并记录 `rollup_adjustment`，不得静默按混合精度相加。

### ADR-12 各卫星域收口原则

1. **零售报价 `retail_price_quote.py`**：所有价格/折扣/净额 `Decimal`；移除 Python `round`、float `_base_price` 与默认 `HALF_EVEN quantize`；币种精度 + `half_up`（或配置明确模式）；`_line_net` 负值处理成为显式政策（例如返回负净额交给调用方拒绝，或按配置夹 0 并记录 `negative_net_clamped=true`），不得静默 clamp；输出结构保持兼容。
2. **促销 `promotion_evaluator.py`**：`PriceQuote` 金额字段 `Decimal`；规则评估使用统一舍入与分摊；折扣叠加/优先级/适用行轨迹进 `trace`；与零售报价共享折扣计算 helper，不重复实现金额舍入。
3. **零售交易 `retail_transaction_service.py`**：保留 POS 截断仅作为显式政策（策略键 + trace），删除 `AMOUNT_EPS` 魔法容差比较，改为目标精度相等/显式阈值；共享分摊；整单舍入（`rounding_amount`）、税额、实收金额关系用恒等式测试锁定；声明税额（若有）与计算税额差异按现有容差政策显式记录。
4. **返利 `rebate_accrual_service.py` / `rebate_settlement_service.py`**：删除错误的 `ROUNDING_MODE_MAP`，按合同 `rounding_mode` 真实映射（`half_even -> ROUND_HALF_EVEN`）；`rounding_scale` 校验 0..8；结算汇率走 `currency_convert`（含方向/日期）；自定义最大余数替换为共享 `allocate`；税费拆分与 target tax 计算使用同一金额内核/显式舍入；`settlement` 的负值/冲销场景纳入测试。
5. **费用 `expense_service.py` / `expense_common.py` / `domain_repo.py`**：`fx_rate` 保留 Decimal rate + detail（不再仅返回 float）；`currency_places` 查询租户作用域并返回精度 + 编码；4 位中间金额政策登记为域政策；所有 `round(float, ...)`、`TOLERANCE=0.01` 魔法数替换为 Decimal 显式阈值与共享舍入；分摊走共享算法；`domain_repo.round_money` 若保留请作为旧适配委托 `rounding.round_amount` + `to_storage_number`，禁止内部自算 HALF_UP。
6. **采购定价 `purchase_pricing_service.py`**：单价/阶梯价 `Decimal`；复用共享阶梯原语与舍入；`SOURCE_STANDARD_COST`/`SOURCE_ORDER` 要么接线到实际来源选择并测试，要么删除死常量并在枚举/文档同步；`round(...,6)` 改为显式 scale + 模式并进 trace。
7. **其他金额服务审计范围**：`amount_recalc_service.py`、`amount_trace_service.py`、`uom_quantity_service.py`、`allocation_service.py`、`sales_order_pricing_service.py`、`sales_quotation_pricing_service.py`、`sales_order_amount_service.py`、`sales_quotation_amount_service.py`、`vendor_invoice_amount_service.py`、`vendor_invoice_charge_allocation_service.py`、`customer_invoice_service.py`（含 `customer_invoice/amount_mixin.py`）、`receipt_service.py`（含 `receipt/` 14 个 mixin）、`store_receipt_service.py`、`service_invoice_service.py`、`channel_invoice_service.py`、`invoice_pricing_adapter.py`、`configuration_price_service.py`、`subcontract_pricing_service.py`、`transport_pricing_service.py`、`benefit_rate_service.py`、`benefit_contribution_service.py`、`benefit_eligibility_service.py` 等（拆分服务按 `meta/services/INDEX.md` mixin 映射定位具体文件；`import_export/` 22 个 mixin 如涉及金额一并核查）。先审计登记（每个入口的 scale/rounding/currency/tax 来源），再按 P1/P2 迁移；本 spec 要求它们最终命中 §3 ADR-03 精度矩阵，不允许存在未登记的舍入点。`allocation_service.py` 已委托 `amount_kernel.allocate` 并映射 `AmountError -> AllocationError`，只需补充验证/tenant/测试，不重写。

### ADR-13 错误、兼容与开关

1. **错误分层**：
   - 核心纯函数：`AmountError`（继承 `BoDomainError, ValueError`）、`ResolutionError`、`CalculationError`、`CurrencyRateMissing`、新增 `TaxRateMissingError(AmountError)`；错误含 `rule`/`details`/字段名，便于 trace 和 API 映射。
   - 领域服务：保留现有领域异常类及 `rule` 码（如 `SalesOrderAmountError(rule='tax_rate_missing')`、`HeaderDiscountError`、`PurchasePricingError`、`RebateAccrualError`、`RebateSettlementError`）；内部捕获核心异常时保留 cause 与 details，不丢失原因。
   - 定价确定：保持「不抛异常穿透、返回 `pricing_status='failed'` + `reason`」的外部契约；trace 增加 `error_code`、`error_message`、`details`（脱敏后）。
2. **严格与宽容**：
   - 新代码/新路径一律严格：非法数值、非法舍入、缺汇率、缺税率、权重不合法、分档配置错误均显式失败。
   - 旧适配层允许宽容仅限：旧配置中 `none`/`round` 别名、旧非法 `tax_code.rounding` WARNING 回落、旧 `rate_qty<=0` 回落 1、旧缺省日期回落今日；每次宽容必须标记 trace 字段并打 WARNING，且不得扩展新场景。
   - `AMOUNT_ROUNDING_STRICT` 控制舍入/模式严格化（默认值按 §8 阶段切换）；`AMOUNT_DUAL_RUN` 控制 v1/v2 双跑日志；`AMOUNT_INCLUSIVE_TAX_FIRST` 控制含税 v2 公式；开关解析集中在 `meta/core/amount_types.py::resolve_amount_flags`（布尔用 `coercion.as_bool`，枚举显式校验），服务层 DB 覆盖经 `parameter_reader.read_parameter`，禁止各模块自行读环境变量或新增本地 `_truthy`/`_as_bool`（`amount_writer._truthy` 为既有 core helper，迁移边界时一并收敛）。
3. **兼容表单**：既有 API 返回的 `unit_price`/`amount` 若为 float，保持数值范围和键名；新增 `*_decimal`/trace 字段为 additive。数据库写入旧列类型继续走存储边界；不得通过修改 JSON schema 或前端协议破坏旧客户端。

### ADR-14 税额聚合与舍入层级（v1.1）

**背景**：Stripe Tax 在计算时保留精度，对相同税率的行先聚合再按最小货币单位 half-up 舍入，然后把舍入后的税额分摊回行（允许某行调整 1 个最小单位）；Odoo 提供「按行舍入 / 全局舍入」；SAP/Oracle 的税码与税过程也区分行级/单据级税额。仅逐行 `R_tax` 会在多行同税率时产生整单与行合计的 1 分差。

**决策**：

1. 新增税额舍入层级 `tax_rounding_level`，取值：`line`（默认，保持现有逐行 `compute_line` 行为）、`tax_group`、`document`。优先级：显式调用参数 > 单据类型政策 > `tax_code.tax_rounding_level`（schema additive 字段，默认 `line`）> `AMOUNT_TAX_ROUNDING_LEVEL` 全局开关（默认 `line`）。
2. `tax_group` 分组键：`(tax_code_id, tax_rate_percent, tax_mode, tax_treatment, sign, currency)`；`sign` 取税基符号，正负行分开聚合，确保分摊权重非负且总额符号正确。`document` 级按单据内全部税组聚合（仍按税码/税率分税组计算，只是最终尾差在单据级统一分配）。
3. 计算顺序：
   - 行税基沿用 ADR-06 已量化的 `net`（exclusive）或 `gross_base`（inclusive）；
   - 组税基 `base_g = Σ base_i`（同组同币种，已量化）；
   - 组税额：exclusive `R_tax(base_g × rate/100)`；inclusive `R_tax(base_g × rate/(100+rate))`；
   - 将组税额按行税基绝对值 `abs(base_i)` 为权重，用 `amount_kernel.allocate` 分摊回行，目标精度 = 币种精度，方向 = `tax_code.rounding`；组内 `Σ allocated_i == group_tax`；
   - inclusive 行净额 = 行 `gross_base_i - allocated_tax_i`（不再独立舍入净额），并校验 `net_i + tax_i == gross_i`；exclusive 行 `gross_i = net_i + allocated_tax_i`。
4. 接口：`amount_kernel` 新增 `compute_document_tax(lines, *, level='line', ...)`（或 `rollup_tax`），返回 `tax_groups`、逐行 `tax_amount`、`rounding_adjustments`；`compute_line` 保持行级签名，不承担跨行聚合。`AmountWriter` 抬头汇总走该入口；`tax_base_amount` 行字段保持原义，行 `tax_amount` 写入分摊后结果。
5. Trace：`tax` 段新增 `rounding_level`、`groups[]`（`tax_code_id/rate_percent/mode/base/tax/line_ids/allocations[]`）、`tax_rounding_adjustment`；每个行级分摊记录 `exact_share/base/unit_awarded`。
6. 兼容与阶段：`line` 默认保证旧测试零变化；`tax_group`/`document` 在 P1 以开关/配置启用并双跑；P2 由业务按税 jurisdiction 决定默认层级。含税与不含税均支持；直录税额（`tax_source='declared'`）不参与重算，只在 trace 标记差异。

### ADR-15 三层币种、汇率类型与日期策略（v1.1）

**背景**：SAP（单据币种/公司代码币种/集团币种）、NetSuite（交易币种/本位币/报表币种）、Dynamics 365（交易币种/记账币种/报表币种）均把「单据金额」与「本位币/报表金额」分层；`sales_order` 已有 `exchange_rate`（1 订单币种 = exchange_rate 本位币）、`exchange_rate_type`、`exchange_rate_date` 且确认时冻结（W0-R9/R13），但本 spec 尚未把三层口径与汇率尾差写清。

**决策**：

1. **三层口径**：
   - 单据币种（document/transaction currency）：行/抬头金额、定价与税额的权威币种；
   - 本位币（functional/company currency）：公司记账币种，默认由租户/公司配置确定（若当前 schema 无公司本位币字段，先以租户默认币种配置表达并在评审确认归属，不新增表字段）；
   - 报表币种（reporting/group currency，可选）：仅派生/展示/合并报表使用，不作为单据落库权威值。
2. **汇率方向**：统一遵循 `currency_rates` 语义 `1 from = rate to`；单据 `exchange_rate` 的既有定义（1 单据币种 = exchange_rate 本位币）与 `currency_convert` 的 from/to 参数必须在调用处显式对应，禁止用「乘/除」猜方向；方向测试锁定 order->functional 与 pricing currency->order 两条链路。
3. **汇率类型与日期**：
   - `rate_type` 显式传参或由单据类型/公司配置给出，支持 `spot`/`corporate`/`user`/`fixed`（对齐 `currency_rate.rate_type`）；禁止在无记录时静默切换到另一类型；`user`/`fixed` 作为显式 override 时 trace 标 `rate_source='caller_override'`；
   - `rate_date_policy`：`document_date`（默认，订单/发票日期）、`posting_date`、`fixed_date`（显式覆盖）；`rate_date` 必须可由策略解析，旧路径回落今日仅兼容并 trace `date_fallback=true`；确认时冻结 `exchange_rate/exchange_rate_type/exchange_rate_date`。
4. **折算与尾差**：
   - 定价币种 -> 单据币种走 ADR-04；单据币种 -> 本位币在抬头汇总后执行（或逐行折算再汇总，二者差额即 `fx` 尾差）；折算结果按本位币精度舍入；
   - 新增 `rounding_adjustments` 类别 `fx`，记录 `from/to/rate/direction/rate_type/rate_date/raw_amount/converted_amount/difference`；不得把 FX 尾差静默并入行金额或税额；
   - 交叉汇率（无直接币对）以本位币为中转，trace `triangulated=true` 与两段汇率；缺任一段显式 `CurrencyRateMissing`，禁止 1:1 兜底。
5. **报表币种**：按需派生，不改变单据权威金额；API 返回时标明 `currency_role='reporting'`；若后续需持久化，另行走 schema 评审。

### ADR-16 价格单位（`rate_qty`）与 UOM 换算（v1.1）

**背景**：SAP 条件类型支持价格单位（如每 100 KG）、Oracle/NetSuite/Dynamics 均支持 UOM 与数量阶梯；`rate_record` 已有 `rate_unit`、`rate_qty`（「每 10 个填 10」）、`rate_type.display_scale`，当前 `lookup_resolver` 只把 `rate / rate_qty` 折成每 1 个，未处理 `rate_unit` 与行 `uom` 不一致。

**决策**：

1. **语义锁定**：
   - `rate_qty` 仅表示「费率对应的计量单位数量」，默认 1，必须 `> 0`；`rate_unit` 为 UOM **编码**字符串（`rate_record.yaml` 定义 `master_data_ref uom`，max 20，如 `PC`/`KG`），经 `uoms` 按编码解析，空表示不限定（按行 UOM 解释）；
   - `rate_type.display_scale` 是展示量级字符串（`rate_type.yaml` 定义 max 10，如 `1`/`1000`/`1000000`），与 `rate_qty` 独立，不得互相替代；Candidate 中保持 `Optional[str]`；
   - 单价类费率：先把数量从行 `uom` 归一到 `rate_unit` 得到 `qty_norm`，再按 `amount = qty_norm × (rate / rate_qty)` 计算；`rate / rate_qty` 保留高精度 Decimal，不在中间步骤按金额精度舍入；
   - 百分比/固定金额类费率：`rate_qty` 不改变百分比基数；`fixed` 若需「每 N 单位固定金额」，必须显式配置 `rate_qty`/`rate_unit` 并按上式处理，否则视为整行固定额；具体分派以 `rate_type.calc_type` 与 `rate_record` 字段为准，禁止隐式猜测。
2. **UOM 归一**：
   - 解析顺序：物料级 `item_uom_conversions`（允许跨组）优先，其次 `uom_conversions`（组内标准，经 `base_uom` 中转）；表列为 `items(id, base_uom)`、`uoms(id, uom_group_id)`、`uom_groups(id, base_uom_id)`、`item_uom_conversions(item_id, uom_id, factor)`、`uom_conversions(uom_group_id, uom_id, factor)`（注意为复数表名，修正早期草稿单数写法）；换算因子读为 `Decimal(str(...))`，记录 `source` 与 `row_id`；
   - 现有 `meta/services/uom_quantity_service.py` 已实现两级换算但直接 `ds.query` 无租户作用域（tenant 基线 dynamic=5）；本次将 `meta/core/price_uom.py` 作为核心纯原语，`UomQuantityService` 改为薄兼容包装委托核心（保留 `convert/is_compatible/resolve` 签名），并补 `apply_tenant_scope`/`data_access.scoped_query`，tenant 基线不得上升；
   - 无可用换算且 `rate_unit != line.uom` 时抛 `ResolutionError`/`AmountError(rule='AMOUNT_UOM_CONVERSION_MISSING')`，禁止按 1:1 静默计算；旧兼容仅在显式旧适配层允许并 WARNING + trace；
   - 换算因子快照进 `pricing-snapshot`/trace；多级换算只允许经 base 中转（禁止自造环）。
3. **舍入与回写**：
   - 计算过程内部保留高精度；行金额按币种精度与模式收口；回写 `unit_price` 时按 `price_scale` 从「行 UOM 单价」收口，记录 `price_rounding_adjustment`；
   - 数量本身不做金额舍入；若行 `qty` 本身是小数且 UOM 精度有限，按 `uom` 配置校验，不因金额精度改变数量。
4. **Trace**：`amounts`/`lookup.scales` 增加 `qty_uom`、`rate_uom`、`rate_qty`、`uom_factor`、`uom_factor_source`、`qty_norm`、`rate_normalized`；`display_scale` 单独记录（字符串）。
5. **共享原语**：新增 `meta/core/price_uom.py` 提供 `normalize_pricing_qty(...)`/`convert_uom(...)`/`normalize_unit_rate(...)`/`apply_price_unit(...)`，供定价、采购、返利、零售复用；`UomQuantityService` 委托该原语；不在各服务重复写换算，也不另起第二套 UOM 换算实现。

### ADR-17 优惠并发、叠加与最优组合（v1.1）

**背景**：Shopify 将折扣分为 product/order/shipping 并按顺序分摊、支持组合规则；Dynamics 365 定价引擎有 exclusive/compound/inclusive 并发模式与 best price；Oracle modifier 有 precedence/incompatibility；国内电商普遍支持互斥、叠加、最优组合与按比例分摊。当前 `promotion_rules.concurrency_mode` 仅实现 `exclusive`，`best_price` 仅预留字段。

**决策**：

1. **并发模式**：目标支持 `exclusive`（同范围只取一条）、`best_single`（择优单条，兼容别名 `best_price`）、`best_combination`（在约束下选总优惠最大的组合）、`sequential`（按顺序依次作用于当前净额）、`parallel`（全部合格规则基于同一基数并行计算）。旧 `best_price` 读取映射为 `best_single` 并在 trace 标 `legacy_alias`；schema 枚举扩展走 §6 流程。
2. **组合约束**：
   - 每条规则声明 `scope`（line/order/shipping）、`combination_group`、`exclusivity_group`、`stackable_with`/`exclude_with`、`max_applications`、`basis`（`gross`/`net`/`tax_inclusive`/`tax_exclusive`）、`cap`（是否允许净额为负）；
   - 规则可叠加性按组与显式列表判定；同组互斥；不同组默认按 `stacking_policy`（`allow`/`deny`）处理，缺省拒绝并提示配置；
   - 同范围同优先级排序：`priority asc, version desc, benefit desc, id asc`（与 `promotion_rules` 注释口径一致）；`best_combination` 必须确定性 tie-break。
3. **最优组合算法**：
   - 对候选规则数 `<= exact_search_limit`（默认 16，可配置）使用精确搜索（按 scope 分组 + 剪枝/DP），返回最大总优惠且满足约束的组合；超过上限时按优先级贪心并在 trace 标 `search_mode='greedy'` + WARNING（或配置为直接拒绝，禁止静默）；
   - trace 记录 `evaluated_combinations`、选中/跳过规则、跳过原因（不满足门槛/互斥/被更优组合覆盖/超出上限）、`uncapped_benefit`、`capped`。
4. **分摊顺序与税基**：
   - 应用顺序固定：行/商品级折扣 -> 订单级折扣 -> 运费折扣；订单级折扣按符合条件行的净额（或显式 `distribution_basis`：数量/重量/体积/金额）用 `amount_kernel.allocate` 分摊到行；
   - 折扣默认在税前扣减（`tax_effect='reduce_base'`）；仅显式 `tax_effect='none'` 的规则不改变税基（如统计性/非应税调整）；含税场景按 ADR-06/ADR-14 处理；
   - 折扣不得使行净额/整单净额低于 0，除非规则/单据政策显式 `allow_negative=true`；被 cap 的差额记 `capped_amount`，不得静默丢弃。
5. **与费率查表的关系**：`lookup_resolver` 的 `exclusive`/`best`/`weighted` 负责「取价/费率候选」；本 ADR 负责「促销规则组合」。两者共享排序、tie-break、分摊与 trace 约定，但配置模型不混用；`promotion_evaluator` 与 `retail_price_quote` 统一调用共享 helper。

### ADR-18 定价快照与重算失效（v1.1）

**背景**：SAP 定价分析、Oracle Pricing Document、Salesforce CPQ Quote/Contract、NetSuite 订单转发票均强调冻结取价结果；本仓 `sales_order_line` 已有 `config_snapshot`/`price_snapshot`、`sales_order` 有确认冻结规则，但缺统一的快照结构与重算触发契约。

**决策**：

1. **快照结构 `pricing-snapshot.v1`**（存于既有 `price_snapshot`/`config_snapshot` JSON 或 trace，不新增业务列；如字段容量/结构不足走 schema 评审；模块独立 `meta/core/pricing_snapshot.py`，API 统一 `pricing_` 前缀，`meta/core/policy_snapshot.py` 为审批策略快照、保持不动）：
   - 标识：`snapshot_id`、`snapshot_hash`（规范化 JSON 的 SHA-256，输入/配置/引擎版本全含）、`created_at`、`actor`、`document_type/id/line_id`、`business_date`、`price_date`；
   - 配置：价目表/费率表/命中记录 ID 与版本、`calc_procedure` ID + 步骤哈希、`rate_type`/`exclusion_group` 版本、促销规则 ID/version、`params_schema_version`；
   - 金额上下文：币种 ID/编码/精度、`rate_type`/`rate_date_policy`、汇率行 ID/方向/值、税码/税率行 ID/有效期/舍入、UOM 换算因子来源与值；
   - 结果：`unit_price`/`amount`/税额/舍入调整/`trace_id`、`engine_version`、`formula_version`、flags。
2. **冻结与继承**：报价行冻结快照；报价转订单原样复制（不重新解析）；订单确认时冻结汇率/税率/单价（与 W0-R9/R13 一致）；发票/发货引用原单快照；退款/红冲引用原行快照（ADR-20）。
3. **重算触发**：只允许显式原因：`qty_change`、`price_change`、`discount_change`、`date_change`、`address_change`、`currency_change`、`tax_change`、`price_list_change`、`manual`、`approval_repricing`。每次重算写 `recalc_reason`、`recalc_from_snapshot_id`、`recalc_actor`、时间；禁止后台静默按最新配置重算历史单据。
4. **历史回放**：提供 `replay_pricing_snapshot(snapshot, inputs=None)` 纯函数（位于 `meta/core/pricing_snapshot.py`；与审批策略快照 `meta/core/policy_snapshot.py` 无重叠且不改动后者），从快照恢复配置与上下文复算并比对 `snapshot_hash`/金额；缺失快照的旧数据标 `legacy_snapshot_missing=true`，按旧逻辑 + WARNING + trace 处理，作为迁移债务登记。
5. **诊断**：trace/API 能按 `snapshot_id` 查询快照与差异；快照只读不可改，重算生成新快照并保留链路。

### ADR-19 舍入调整分类与现金舍入（v1.1）

**背景**：Odoo 将「现金舍入」与税额舍入、币种精度分开；NetSuite/Stripe 的尾差需要能解释到行/税/汇率；本仓已有 `rounding_amount`、`price_rounding_adjustment`、`AMOUNT_EPS` 等分散表达。

**决策**：

1. 统一 `RoundingAdjustment` 结构：`category`、`amount`、`scale`、`rounding`、`source`、`line_id`、`group_id`、`reason`、`metadata`；类别固定：
   - `price`：单价收口与 `qty×price` 的差；
   - `line`：行金额/净额公式舍入差；
   - `tax`：税额行/组/单据舍入分摊差；
   - `allocation`：最大余数分摊尾差；
   - `document`：单据级显式舍入（如整单到 0.05）；
   - `cash`：现金收付舍入（如 CHF 0.05、部分币种分位）；
   - `fx`：币种折算/本位币汇总舍入差。
2. 现金舍入是独立政策：按币种/支付方式配置 `increment`、`mode`、`scope='cash_payment'`；只影响实收/找零与 `cash` 调整，不改变发票/应收权威金额；无配置则不做现金舍入。
3. 对账恒等式（测试锁定）：
   - 行：`gross = net + tax`（含税/不含税均成立，税为分摊后值）；
   - 抬头：`Σ line.net = header.net`、`Σ line.tax = header.tax`、`header.gross = header.net + header.tax + document_adjustments`（无 document 调整时为 0）；
   - 分摊：`Σ allocation = total`；
   - 现金：`cash_received = header.gross + cash_adjustment`（按支付方式分别校验）。
4. 任何尾差必须落入上述类别并在 trace `rounding_adjustments[]` 可查；禁止用 `AMOUNT_EPS` 或容差比较掩盖差额；财务总账的尾差科目过账不在本 spec 范围，但输出字段/事件需可供下游消费。

### ADR-20 退款、红冲与退货按原单快照比例分摊（v1.1）

**背景**：Stripe 的 credit note / 退款按原发票行与折扣/税分摊；Shopify 退款按原折扣比例分摊；Zuora 的 credit/debit memo 引用原发票；若退货重新取价或重新按当前税率计算，会导致原单折扣/税与退款不对账。

**决策**：

1. **不重新取价**：退货/红冲/退款必须引用原单行 `pricing-snapshot` 与原金额/税额/折扣分摊；禁止用当前价目表、税率或汇率重算原金额（除非业务显式发起重定价并走审批/新快照）。
2. **部分数量/金额**：
   - 按 `returned_qty / original_qty` 对原行净额、原行折扣、原行税额、原行抬头分摊做比例分摊；使用 `amount_kernel.allocate` 最大余数，目标精度与方向取原单快照；
   - 记录已退累计；最后一次退货取 `original - Σ previous` 作为残值，确保多次部分退货合计严格等于原单（不产生 0.01 漂移）；
   - 若按金额部分退款（无数量），以退款金额为权重分摊原行折扣/税，仍保持守恒。
3. **税与折扣**：默认按原行税额比例冲回（`tax_reversal_policy='proportional'`）；如税局要求按退货日期重算，必须显式配置 `tax_reversal_policy='recalculate'` 并保留原税对比 trace，不得静默切换。原抬头折扣/附加费按原行分摊额比例冲回。
4. **跨币种**：使用原单汇率快照（原 `rate_type/rate_date/rate`）冲回；因结算日汇率不同产生的差额单独记 `fx` 类调整，不改变原单退款本币/外币金额关系。
5. **Trace/关联**：记录 `original_document_id`、`original_line_id`、`original_snapshot_id`、`returned_qty`、`ratio`、`allocated_net/discount/tax`、`residual`、`tax_reversal_policy`；多次退货链路可追溯。

### ADR-21 诊断、回放与批量计算（v1.1）

**背景**：SAP Pricing Analysis、Dynamics 365 Pricing Diagnostics、Salesforce Pricing Waterfall 都把「为什么得到这个价格」作为产品能力；大单据（多行订单/发票）需要共享上下文避免 N+1 查询。

**决策**：

1. **诊断信息**：每个过程步骤记录 `active`、`skip_reason`（条件不满足/被排斥/缺候选/被上限截断等）、条件求值结果、候选/命中记录 ID、舍入调整、来源记录；顶层增加 `config_snapshot_hash`、`engine_version`、`formula_version`、`trace_id`；诊断级别 `minimal/standard/full`（默认 `standard`，`full` 用于审计/调试，不记录敏感信息）。核心纯函数放新建 `meta/core/pricing_diagnostics.py`；`meta/core/diagnostics.py`（进程级诊断）与 `meta/core/rule_trace.py`（`rule_traces`）与定价无关，**保持不动**；`amount_trace_service.py` 保持只读查询/持久化归属，消费核心诊断/快照。
2. **回放**：`replay_pricing_snapshot(snapshot_or_trace)`（核心在 `meta/core/pricing_snapshot.py`）返回复算结果与差异（金额/步骤/舍入）；运维包装放 `scripts/`，不污染 `meta/` 包根；测试用同一 helper 做 golden 回放。
3. **批量计算**：新增 `compute_lines(lines, context)` / 单据级上下文 `DocumentPricingContext`，共享 `MoneyContext`、税率、汇率、UOM 换算、价目表快照缓存；缓存查询使用 `apply_tenant_scope`/`data_access`，不新增本地 `_scoped_query`/`_atomic`；同一单据内同币种/税码/汇率不逐行重复查库；结果按输入顺序确定性返回；异常行按单据策略聚合报告（不因一行失败丢失其他行诊断）。
4. **性能基线**：在现有定价/金额基准上记录批量与逐行差异；以 100/1000 行订单建立基准测试并固化阈值（先测量后定阈值，禁止拍脑袋）；确保 Decimal + trace 带来的开销可接受；热点循环避免重复 JSON 序列化/配置解析。

---

## 4. 目标架构与统一契约

### 4.1 数据流

```text
主数据/配置（schema YAML -> 生成/字典）
  ├─ currencies(decimal_places), currency_rates
  ├─ tax_codes / tax_rates
  ├─ rate_tables / rate_records / rate_types / exclusion_groups
  └─ calc_procedures / lookup_sequences / key_schemas
          │
          ▼
PricingEngine（纯 Decimal）
  lookup_resolver（槽位 + 消解 + 阶梯）
          │  LookupResult(rate/amount/trace)
          ▼
calc_procedure_executor（算子 + 步骤状态）
          │  PricingCalculation(amount, steps, trace)
          ▼
PricingDeterminationService（规则解析 + 可选 currency_convert + 一次计算）
          │  outcome（不写业务表；persist 时写 calc_result/trace 一次）
          ▼
单据域（SO/PO/报价/发票/零售/费用/返利）
  AmountWriter / amount_kernel.compute_line / allocate
          │  行金额、税额、抬头汇总、分摊
          ▼
持久化边界（to_storage_number）与 API/UI 适配（to_api_number）
```

### 4.2 统一契约与接口

#### 4.2.0 单一事实源（SSOT）审视与模块归属（2026-12-28）

> 本节基于主仓现状逐项核对「已有 SSOT 能力」与「本 spec 拟新增模块」的边界，避免重复造轮子或另起同名 API。原则：**已有 SSOT 直接复用/原地扩展；新模块只承载现状确实缺失的能力；不得复制既有 helper、不得抬升守卫基线。**

| 关注点 | 现有 SSOT / 现状 | 本 spec 动作 | 守卫 / 约束 |
|---|---|---|---|
| 严格 Decimal 解析 | `meta/core/guard_support.py::as_decimal_or_raise(value, *, default, error_cls, message, field_name, rule, code, details)`；宽容解析在 `meta/core/coercion.py::as_decimal` | `amount_types.parse_decimal` 仅做薄包装，委托 `as_decimal_or_raise(..., error_cls=AmountError)` 并映射 `field`/`rule`；**不**在 `coercion.py` 新增严格层，也**不**复制解析逻辑 | 新增 `test_amount_types.py` 断言委托行为；`coercion.py` 保持业务无关 |
| 布尔/时间/JSON 转换 | `coercion.as_bool`（`1/true/yes/y`）、`now_str`/`now_iso`/`as_json` | `resolve_amount_flags` 用 `as_bool` 解析布尔开关；枚举开关（`AMOUNT_TAX_ROUNDING_LEVEL`/`AMOUNT_RATE_DATE_POLICY`）显式校验；DB 覆盖走 `parameter_reader.read_parameter` | `test_ssot_convention_ratchet.py` 禁止 `meta/services` 新增本地 `_as_bool`/`_truthy`/`_loads`；`meta/core` 不新增同类 helper |
| 舍入 | `meta/core/rounding.py`（`ROUNDING_MODES` 4 值、`round_by_mode`、`round_amount`、`normalize_decimals`、`DEFAULT_AMOUNT_DECIMALS=2`、`MAX_AMOUNT_DECIMALS=8`）；`test_rounding_unification.py` 断言静态镜像 | 原地扩展规范 6 模式 + 旧别名；保留 `round_amount`/`normalize_decimals` 旧签名与旧行为（`legacy=True` 或默认兼容），新路径严格；同步 `amount_kernel._checked_rounding`、`pricing_seed.ROUNDINGS`、`migrate_enums.py` | `test_rounding_unification.py` 必须保留 `none/round -> HALF_UP` 兼容断言 |
| 金额算术 | `meta/core/amount_kernel.py`（`compute_line`/`rollup`/`allocate`、`AmountError`）；`amount_writer.py` 已委托 `compute_line` | 内核是唯一算术入口；`amount_writer` 只做编排与边界转换；`allocation_service.py` 已委托 `amount_kernel.allocate` 并把 `AmountError -> AllocationError`，无需重写 | 禁止 service 重写公式/分摊；`test_layering_contract.py` 限制 L0 不依赖 `meta.services` |
| 异常归属 | `AmountError` 定义在 `amount_kernel.py`（默认 `rule='AMOUNT_INVALID'`）；`SalesOrderAmountError(ValueError)` 在 `amount_errors.py`；`CurrencyRateMissing(LookupError)` 在 `currency_convert.py` | `AmountError` 留在 `amount_kernel.py`，`SalesOrderAmountError` 留在 `amount_errors.py`；`TaxRateMissingError` 定义在 `tax_rate_resolver.py`（镜像 `CurrencyRateMissing`），可选在 `amount_errors.py` re-export | 不搬迁既有异常类，避免破坏既有 import/捕获 |
| 查表匹配原语 | `meta/core/rate_record_match.py`（`in_window`/`keys_match`/`order_key`/`select_band`，被 `lookup_resolver` 使用；自定义 `is_blank` 视 `None/''/0/'0'` 为空白，`end_inclusive=False`、`upper_inclusive=True`） | 原地扩展 Decimal 化与共享阶梯/量级原语；不新建 `pricing_scale.py`；保留既有空白/区间语义；不合并销售/采购/分包三套取价编排 | `lookup_resolver` 保持纯内核；`rate_record_match` 被 lookup/executor/采购/返利共用 |
| 汇率/币种 | `meta/core/currency_convert.py`（`resolve_rate_detail` 默认 `allow_inverse=True`、`resolve_rate` 默认 `allow_inverse=False`、`DEFAULT_RATE_TYPES` schema 派生、`convert` 默认 `rounding='round', decimals=2`、反向汇率内联 10 位 `HALF_UP`） | 导出 `INVERSE_RATE_SCALE=10`；新增租户作用域 `resolve_currency_meta(ds, code_or_id, tenant_id)` 作为币种元数据 SSOT，迁移 `amount_writer`/`amount_trace_service`/`expense_common.currency_places`/`sales_order_guard_service`/`customer_invoice/amount_mixin._currency_decimals` 的直查 `currencies`；保持现有默认参数与方向语义 | 不改变 `resolve_rate`/`resolve_rate_detail` 默认参数；新增 `resolve_rate_typed`/`convert_layers` 不得绕过租户谓词 |
| 税率 | `meta/core/tax_rate_resolver.py`（`resolve_tax_rate(data_source, tax_code_id, on_date=None, *, tenant_id=None)`，半开区间、`effective_from DESC, id DESC`、已用 `apply_tenant_scope`） | 新增 `resolve_required_tax_rate`/`resolve_tax_context` 复用 `apply_tenant_scope`；新路径要求业务日期，旧 `on_date=None` 今日回落仅兼容并 trace `date_fallback=true`；`tax_code.tax_rounding_level` 经确认 schema 缺失，按 additive 字段评审 | 不新增租户 helper；不绕过 resolver 直查 `tax_rates` |
| UOM 换算 | `meta/services/uom_quantity_service.py` 已有两级换算（物料级 `item_uom_conversions` 优先，其次 `uom_conversions` 经 base 中转），但直接 `ds.query` 无租户作用域（tenant 基线 dynamic=5）；`uom_conversion_guard_service.py` 共用表 | 核心纯原语 `meta/core/price_uom.py` 承载换算/价格单位；`UomQuantityService` 改为薄兼容包装委托核心（保留 `convert/is_compatible/resolve`），并补 `apply_tenant_scope`/`data_access.scoped_query`；**修正表名为复数** `item_uom_conversions`/`uom_conversions`，列为 `items(id, base_uom)`、`uoms(id, uom_group_id)`、`uom_groups(id, base_uom_id)`、`item_uom_conversions(item_id, uom_id, factor)`、`uom_conversions(uom_group_id, uom_id, factor)`；`rate_record.rate_unit` 为 UOM 编码字符串（max 20，`master_data_ref uom`）经 `uoms` 解析，`rate_type.display_scale` 为字符串（max 10，展示量级），独立于 `rate_qty` | 不抬升 tenant 基线（literal 0/dynamic 5）；L2 `^uom_` 归属不变 |
| 促销评估 | `meta/services/promotion_evaluator.py` 已有纯函数评估器、`PriceQuote(unit_price, price_source, discount_amount, promotion_hits)`（float）、`EFFECTIVE_STATUSES={'approved','active'}`、`DEFAULT_PRIORITY=100`、scope 常量与 `scope_ref` 维度；`promotion_rules.yaml` 仅有 `id/type/concurrency_mode/priority/condition/benefit/params_schema_version/version`，`concurrency_mode` 枚举仅 `exclusive`/`best_price`（默认 exclusive，best_price 预留） | 在既有文件扩展（L4 `^promotion`），不新增 `^pricing_` service 模块；新增 `PromotionRule`/`evaluate_promotions` additive 并提供 `PriceQuote` 兼容适配；新 `PromotionRule.scope`（line/order/shipping）与既有 `scope_ref`（适用维度）语义区分；所有拟新增规则字段先确认 schema 缺失并走评审，不假设字段已存在 | 不修改 `org_scope: global` 假设；`test_layering_contract.py` 域名归属保持 |
| 快照 | 既有业务快照字段：`sales_order_line`/`sales_quotation_line` 的 `config_snapshot`/`config_snapshot_version`/`price_snapshot`、`calc_result.fact_snapshot`、`calc_detail.factor_snapshot`、`benefit_enrollment.calc_snapshot_json`、`grir_accrual_line.price_snapshot`；`meta/core/policy_snapshot.py` 是审批策略快照（`SNAPSHOT_SCHEMA_VERSION=1`、`validate_snapshot`、`snapshot_problems_for_log`、`build_snapshot_header`），与定价无关 | 新建独立 `meta/core/pricing_snapshot.py`，**不改动** `policy_snapshot.py`；API 命名带 `pricing_` 前缀：`build_pricing_snapshot`/`validate_pricing_snapshot`/`replay_pricing_snapshot`/`pricing_snapshot_diff`/`build_refund_allocation`，避免与审批快照 API 冲突；复用上述既有快照字段，不新增列 | 不重名；如字段容量不足走 schema 评审，不截断/不转 float |
| 诊断/批量/回放 | `meta/core/diagnostics.py` 为进程级诊断；`meta/core/rule_trace.py` 写 `rule_traces`（fail-open），均与定价 trace 无关；`amount_trace_service.py` 是只读金额追溯视图（`_round` 硬编码 `'round'`、直查 `currencies`、本地 `_loads`、tenant 基线 literal 7/dynamic 0/blindspot pct_dynamic 3） | 新建纯函数 `meta/core/pricing_diagnostics.py` 承载诊断/批量上下文；`diagnostics.py`/`rule_trace.py` 不改；`amount_trace_service` 保持只读查询/持久化归属并消费核心诊断/快照，迁移 `_currency -> resolve_currency_meta`、`_round -> round_by_mode` 配置策略、`_loads -> coercion.as_json`；回放逻辑在核心 `pricing_snapshot.py`，`scripts/` 只放运维包装；`DocumentPricingContext` 缓存使用 `apply_tenant_scope`/`data_access` | `amount_trace_service` 不新增本地 `_scoped_query`/`_atomic`/`_loads`/`_truthy`；tenant 基线不升 |
| 分层/域归属 | `meta/tests/layering_baseline.json`：L0–L5、`layer_exceptions=[]`、`cross_layer_exceptions=1`（仅 `inventory_posting`）；`domains.unclassified_policy=fail`；L0 不得 import `meta.services`、不得含 BO 字面量表名 | 新增 `meta/core/*` 全部为 L0，只接受上下文 dict/ID，不出现 `sales_order`/`purchase_order`/`receipt`/`shipment`/`vendor_invoice`/`customer_invoice` 等 BO 字面量（非 docstring 字符串）；v1.1 原语不新增 `meta/services` 模块；若未来新增须命中 `module_patterns`（G1）且恰好命中一个域/桶 | `test_layering_contract.py`（G1、BO 字面量、裸组织谓词、层方向）不得放宽基线 |
| 服务通用能力 | `meta/services/INDEX.md`「通用能力 SSOT」：`coercion`/`repository_support`/`parameter_reader`/`metadata_resolver`/`task_event_schema`/`data_access`/`sql_paging`/`sql_predicates`/`query_spec`/`action_kernel`/`exceptions`；拆分子包 `customer_invoice/`(12 mixin)、`receipt/`(14)、`import_export/`(22) | 新 service 代码必须用 `data_access.scoped_query`/`atomic`、`parameter_reader.read_parameter`、`MetadataResolver.table_name`、`sql_paging.page_query`、`sql_predicates.in_clause`、`query_spec.parse_query_spec`、`action_kernel.created_id`/`inject_user_context`、`exceptions.raise_validation`、`coercion.as_bool`/`now_str`/`now_iso`/`as_json`；不得新增本地 `_scoped_query`/`_atomic`/`_created_id`/`_raise_validation`/`_as_bool`/`_truthy`/`_loads`；迁移点指向具体 mixin 路径（如 `customer_invoice/amount_mixin.py`） | `test_ssot_adoption_ratchet.py`、`test_ssot_convention_ratchet.py`、`test_service_style_guard.py`、tenant 基线只降不升 |
| 租户作用域 | `pricing_service.py`/`pricing_determination_service.py` 现有本地 `_scoped_query`（已登记基线）；`uom_quantity_service`、`amount_trace_service` 存在直查 | 迁移到 `data_access.scoped_query`/`apply_tenant_scope`，不得新增绕过；`promotion_rules` 与 `item_uom_conversions` 当前 `org_scope: global`，`uom_conversions` 落地前核对 `org_scope` | `test_service_style_guard.py` 与 tenant raw SQL 守卫按文件快照零容忍新增 |
| 元数据模型/枚举/种子/配置参数 | `meta/schemas/*.yaml`、`generated_schema.sql`/`generated_schema_pg.sql`、`meta/seeds/pricing.yaml` + `pricing_seed.py`、`migrate_enums.py`/零售迁移 seed、`control_parameter_def/value`、`metadata_model_lint.py`/`declaration_gate`/`validate_ui_view_config.py` | 变更只经 YAML/生成器/新迁移；枚举三处一致（YAML/seed/DDL CHECK）；业务默认走 `control_parameter`；新表/字段显式 `tenancy` 与 `master_data_profile`；见 §4.2.13 | `sync_schema --check --against snapshot`、`declaration_gate`、`validate_ui_view_config.py`、`metadata_model_lint.py`、`lint_metamodel.py --all`、`pricing_seed --check`、枚举一致性测试；豁免不上升 |

#### 4.2.1 `meta/core/amount_types.py`（新增；严格解析委托 `guard_support`，不扩展 `coercion.py`）

| API | 作用 |
|---|---|
| `MoneyContext(currency_id, currency_code, decimals, rounding, source)` | 传递金额上下文，避免函数间散传裸精度 |
| `parse_decimal(value, *, field, allow_none=False)` | 严格 Decimal 解析薄包装：委托 `guard_support.as_decimal_or_raise(..., error_cls=AmountError)`，错误含 `rule`/`field`；**不复制**解析逻辑 |
| `to_storage_number(value, *, backend='sqlite')` | 唯一存储边界转换；SQLite 输出 float 并标记 lossy |
| `to_api_number(value)` | 既有 API 兼容输出，不再舍入 |
| `to_trace_string(value)` | trace/审计十进制字符串（不用科学计数法） |
| `resolve_amount_flags()` | 集中读取 §8 开关，返回不可变配置对象；布尔项用 `coercion.as_bool`，枚举项（`AMOUNT_TAX_ROUNDING_LEVEL`/`AMOUNT_RATE_DATE_POLICY`）显式校验；DB 覆盖经服务层 `parameter_reader.read_parameter` 读取 |

约束：本模块为 L0 纯原语，不 import `meta.services`、不出现 BO 字面量；`coercion.py` 保持业务无关的宽容转换层，不新增严格接口；`guard_support.as_decimal_or_raise` 是严格解析 SSOT。开关解析集中在 `resolve_amount_flags`，禁止各模块自行 `os.getenv` 或新增本地 `_truthy`/`_as_bool`（`amount_writer._truthy` 为既有 core helper，迁移边界时一并收敛）。

#### 4.2.2 `rounding.py` 目标接口

```python
CANONICAL_ROUNDING_MODES = ('half_up', 'half_even', 'toward_zero',
                            'away_from_zero', 'ceil', 'floor')
ROUNDING_TO_DECIMAL = {...}  # 6 规范模式 + 兼容别名解析后映射

def canonical_mode(value, *, strict=False, default=None) -> str: ...
def is_valid_rounding_mode(value, *, allow_legacy=True) -> bool: ...
def resolve_rounding_mode(value, *, strict=False, default=None): ...
def round_by_mode(value, decimals, mode) -> Decimal: ...
def round_amount(value, decimals=2, mode='half_up', *, legacy=False) -> Decimal: ...
def quantize_scale(scale, *, default=2, max_scale=8) -> int: ...
```

#### 4.2.3 `amount_kernel` 目标接口

```python
def compute_line(
    qty, price, *,
    discount_pct=0,
    tax_rate=None,
    tax_mode='exclusive',
    decimals=2,
    rounding='half_up',
    tax_rounding=None,
    sign=1,
    net_adjustment=0,
    formula_version=None,   # None 时按 AMOUNT_INCLUSIVE_TAX_FIRST 解析
) -> dict[str, Decimal]: ...

def rollup(lines, *, decimals=2, rounding='half_up') -> dict: ...
def allocate(total, weights, *, decimals=2, rounding='half_up') -> list[Decimal]: ...

# v1.1（ADR-14 / ADR-19）
def compute_document_tax(
    lines, *,
    level='line',              # line | tax_group | document
    decimals=2,
    rounding='half_up',
    currency='CNY',
    tax_rounding_by_code=None,
) -> dict: ...                 # {tax_groups, line_tax_amounts, rounding_adjustments, totals}

@dataclass(frozen=True)
class RoundingAdjustment:
    category: str              # price|line|tax|allocation|document|cash|fx
    amount: Decimal
    scale: int
    rounding: str
    source: str
    line_id: Optional[int] = None
    group_id: Optional[str] = None
    reason: Optional[str] = None
    metadata: dict = field(default_factory=dict)
```

不变量：
- 返回键固定不增删（旧调用方依赖）；
- 输出每个值均为 `Decimal` 且已按 `decimals` 量化；`gross = net + tax`（exclusive）或 `gross = net + tax` 在两者同精度下成立；
- `decimals` 超界、舍入非法、含税税率非法、负/零权重分摊等抛 `AmountError`；
- `formula_version` 与开关解析结果写入 `compute_line` 的调试/调用方 trace（内核本身不写库；由调用层记录 `formula_version`）；
- v1.1：`compute_document_tax` 在 `line` 模式下逐行调用同一行级税额公式（结果与旧路径一致）；`tax_group`/`document` 模式按 ADR-14 聚合后分摊，必须满足 `Σ line_tax == Σ group_tax`（含尾差守恒）；直录税额行（`tax_source='declared'`）原样保留并只在 trace 记录差异，不参与重算；
- v1.1：任何舍入差都必须显式产出 `RoundingAdjustment`（类别固定，见 ADR-19），不得用容差比较吞掉尾差。

#### 4.2.4 `lookup_resolver` 目标接口

```python
@dataclass
class Candidate:
    id: int
    priority: int = 100
    hit_policy: str = 'exclusive'
    allocation_weight: Optional[Decimal] = None
    value: Decimal = Decimal('0')
    inactive: bool = False
    key_schema_id: Optional[int] = None
    keys: dict = field(default_factory=dict)
    scale: list = field(default_factory=list)
    scale_semantic: Optional[str] = None
    rate_qty: Decimal = Decimal('1')
    rate_unit: Optional[str] = None          # v1.1：费率计量单位 UOM 编码（rate_record.rate_unit，max 20），空=按行 UOM
    display_scale: Optional[str] = None      # v1.1：展示量级字符串（rate_type.display_scale，max 10，如 '1'/'1000'），与 rate_qty 独立（ADR-16）
    rate_type_id: Optional[int] = None
    exclusion_group_id: Optional[int] = None
    exclusion_group: Optional[dict] = None   # {members:[...], resolution:'...'}
    raw: dict = field(default_factory=dict)

def resolve_candidates(candidates, resolution='precedence', measure=None) -> list[Candidate]: ...
def resolve_scale(cand, qty) -> dict: ...
```

`LookupTrace.to_dict()` 所有数值用 `to_trace_string`；新增字段 `resolution`、`group_decisions`、`weighted_details`、`scale_details`（包含分段明细与折算前后费率）。`rate_unit` 为 UOM 编码字符串，经 `uoms` 解析（`rate_record.yaml` 定义 `master_data_ref uom`），`rate_qty` 为数量数值；`display_scale` 保持字符串，仅用于展示/量级解释。区间/窗口/排序/选档统一复用 `rate_record_match.py`（原地扩展 Decimal 与共享阶梯原语），不另建匹配模块。

#### 4.2.5 `calc_procedure_executor` 目标接口

- `StepContext.base`、`running_net_amount`、`state` 金额均为 `Decimal`；
- `execute(steps, base, initial_state)` 返回 `amount`/`running_net_amount` 为 `Decimal`，`step_results` 中金额为 `Decimal` 或 trace 适配后字符串；
- 算子注册表保持不变；新增/修改算子必须返回 `Decimal` 并接受统一上下文；
- `tier` 算子调用共享阶梯原语；`round` 算子 trace 记录舍入来源/输入输出。

#### 4.2.6 `currency_convert` 目标接口（增量）

- `resolve_rate_detail` 保持返回结构与方向（默认 `allow_inverse=True`）；`resolve_rate` 保持默认 `allow_inverse=False`；`DEFAULT_RATE_TYPES` 维持 schema 派生；`convert` 保持默认 `rounding='round', decimals=2`，不因本次改造改变旧调用默认行为；补充可选的 `tenant_id` 传递与 trace helper `rate_detail_to_trace(detail)`；
- `convert` 调用方必须传目标精度 `decimals` 与 `rounding`（不默认猜测业务币种）；**新增** `resolve_currency_meta(ds, code_or_id, tenant_id)` 作为币种元数据唯一入口（租户作用域），返回 `{id, code, decimal_places}`，并迁移现有直查 `currencies` 的调用方：`amount_writer.py`、`amount_trace_service._currency`、`expense_common.currency_places`、`sales_order_guard_service.py`、`customer_invoice/amount_mixin._currency_decimals`；
- 反向汇率量化位数常量 `INVERSE_RATE_SCALE=10` 显式导出并进 trace（替换内联 `Decimal('0.0000000001')`，保持 10 位 `HALF_UP` 语义不变）；
- v1.1（ADR-15）：新增 `resolve_rate_typed(ds, from_currency_id, to_currency_id, *, rate_date, rate_type, tenant_id, rate_date_policy='document_date', allow_triangulate=True)`：显式 `rate_type` 不回退其他类型；无直接币对时经本位币中转并返回 `triangulated=true` 与两段明细；`rate_date_policy` 支持 `document_date`/`posting_date`/`fixed_date`（`fixed_date` 必须显式给日期）；
- v1.1：新增 `convert_layers(amount, *, document_currency, functional_currency, reporting_currency=None, ...)` 返回 `{document, functional, reporting?, fx_adjustments[]}`；`fx` 尾差以 `RoundingAdjustment(category='fx')` 输出，不并入行金额/税额；三层币种配置缺省时本位币=单据币种（同币种不折算）。

#### 4.2.7 `tax_rate_resolver` 目标接口（增量）

- 保持 `resolve_tax_rate(data_source, tax_code_id, on_date=None, *, tenant_id=None)` 语义与半开区间 `[effective_from, effective_to)`、`effective_from DESC, id DESC`；现有实现已用 `apply_tenant_scope`，新函数复用同一租户作用域，不新增租户 helper；
- 新增 `resolve_required_tax_rate(...)`：无结果抛 `TaxRateMissingError`（**定义在 `tax_rate_resolver.py`**，镜像 `CurrencyRateMissing`，可带 `tax_code_id/on_date/tenant_id`；可选在 `amount_errors.py` re-export）；
- 所有调用方从 `order_date`/`invoice_date`/`price_date` 取业务日期；新路径必须传日期（缺日期报错），旧路径保留 `on_date=None` 今日回落仅兼容并 WARNING + trace `date_fallback=true`；
- v1.1（ADR-14）：返回/查询 `tax_code.tax_rounding_level`（`line`/`tax_group`/`document`，缺省 `line`；经确认现有 `tax_code.yaml` 无该字段，按 schema additive 字段评审新增）与 `tax_code.rounding`，供 `compute_document_tax` 使用；`resolve_tax_context(ds, tax_code_ids, *, on_date, tenant_id)` 支持单据级批量取税率，避免逐行 N+1（同输入缓存、结果按税码/行号可追溯）。

#### 4.2.8 `meta/core/price_uom.py`（v1.1 新增，ADR-16）

> 现状核对：UOM 表为**复数** `item_uom_conversions`/`uom_conversions`；`meta/services/uom_quantity_service.py` 已实现物料级优先、其次经 `base_uom` 中转的两级换算，但直接 `ds.query` 无租户作用域（tenant 基线 dynamic=5）。本模块承载核心纯原语，`UomQuantityService` 改为薄兼容包装委托核心并补租户作用域，不复制第二套换算逻辑。

| API | 作用 |
|---|---|
| `convert_uom(qty, from_uom, to_uom, *, ds=None, item_id=None, tenant_id=None) -> UomConversion` | 物料级 `item_uom_conversions` 优先，其次 `uom_conversions` 经 `base_uom` 中转；表列为 `items(id, base_uom)`、`uoms(id, uom_group_id)`、`uom_groups(id, base_uom_id)`、`item_uom_conversions(item_id, uom_id, factor)`、`uom_conversions(uom_group_id, uom_id, factor)`；返回 `{qty, factor, source, row_id, base_uom}`；缺失抛 `AmountError(AMOUNT_UOM_CONVERSION_MISSING)` |
| `normalize_pricing_qty(qty, line_uom, rate_unit, *, ds=None, item_id=None, tenant_id=None) -> PricingQty` | 返回 `{qty_uom, rate_uom, rate_qty, qty_norm, uom_factor, source}`；`rate_unit` 为 UOM 编码（空时 `qty_norm = qty`）；`rate_unit` 经 `uoms` 按编码解析 |
| `normalize_unit_rate(rate, rate_qty, *, scale=None) -> Decimal` | `rate / rate_qty` 高精度保留，不在中间步骤按金额精度舍入；`rate_qty <= 0` 抛配置错误（旧兼容仅适配层） |
| `apply_price_unit(qty, rate, *, rate_qty=1, qty_uom=None, rate_uom=None, ...) -> Decimal` | 单价类费率的统一计算入口：`qty_norm × (rate / rate_qty)`，供定价/采购/零售/返利复用 |

不变量：数量不因金额精度被舍入；`rate_type.display_scale` 为字符串（max 10）仅用于展示/量级解释，不参与除法，也不得替代 `rate_qty`；换算因子、来源行号与归一数量必须进 trace 与快照。`UomQuantityService` 保持 `convert/is_compatible/resolve` 对外签名，内部委托 `price_uom` 并使用 `apply_tenant_scope`/`data_access.scoped_query`，tenant 基线不得上升。

#### 4.2.9 促销组合接口（v1.1 扩展既有 `meta/services/promotion_evaluator.py`，ADR-17）

> 现状核对：`promotion_evaluator.py` 已是纯函数评估器（`PriceQuote(unit_price, price_source, discount_amount, promotion_hits)`，float；`EFFECTIVE_STATUSES={'approved','active'}`；`DEFAULT_PRIORITY=100`；scope 常量与 `scope_ref` 适用维度；规则类型 `amount_off`/`percent_off`/`buy_x_get_y`/`nth_discount`/`bundle_price`/`time_window_discount`/`member_price`）。`promotion_rules.yaml` 当前仅含 `id/type/concurrency_mode/priority/condition/benefit/params_schema_version/version`，`concurrency_mode` 枚举仅 `exclusive`/`best_price`（默认 exclusive，best_price 预留）。本接口在原文件 additive 扩展（L4 `^promotion`），不新增 `^pricing_` service 模块；新 `PromotionRule.scope`（line/order/shipping）与既有 `scope_ref`（适用维度）语义不同，不得混用。

```python
@dataclass
class PromotionRule:
    id: int
    code: str
    version: int
    priority: int
    scope: str                    # line | order | shipping（与既有 scope_ref 维度不同）
    concurrency_mode: str         # exclusive | best_single | best_combination | sequential | parallel
    combination_group: Optional[str] = None
    exclusivity_group: Optional[str] = None
    stackable_with: list[str] = field(default_factory=list)
    exclude_with: list[str] = field(default_factory=list)
    max_applications: Optional[int] = None
    basis: str = 'net'            # gross | net | tax_inclusive | tax_exclusive
    tax_effect: str = 'reduce_base'   # reduce_base | none
    allow_negative: bool = False
    cap: Optional[Decimal] = None
    distribution_basis: Optional[str] = None   # amount | qty | weight | volume

def evaluate_promotions(
    rules, lines, *, context, exact_search_limit=16,
) -> PromotionOutcome: ...        # {applied[], skipped[], combinations_evaluated, search_mode, adjustments[]}
```

规则：确定性排序 `priority asc, version desc, benefit desc, id asc`；`best_combination` 精确搜索超限时按优先级贪心并在 trace 标 `search_mode='greedy'` + WARNING；分摊顺序固定 `product -> order -> shipping`；折扣默认先于税（`reduce_base`）；超出 `cap`/禁负政策的差额记 `capped_amount`，不得静默丢弃；输出必须可被 `amount_kernel` 与 `pricing-snapshot` 直接消费。`PriceQuote` 字段 Decimal 化并提供旧 float 输出兼容适配；上述拟新增规则字段先确认 schema 缺失（当前均不在 `promotion_rules.yaml`），按 §6 评审 additive 新增，不得假设已存在；`best_price` 读取映射为 `best_single` 并标 `legacy_alias`。

#### 4.2.10 定价快照与回放接口（v1.1 新增 `meta/core/pricing_snapshot.py`，ADR-18/ADR-20）

> 命名隔离：`meta/core/policy_snapshot.py` 是审批策略快照（`SNAPSHOT_SCHEMA_VERSION=1`/`validate_snapshot`/`snapshot_problems_for_log`/`build_snapshot_header`），与本模块无重叠且**保持不动**；本模块 API 统一带 `pricing_` 前缀避免命名冲突。复用既有快照字段：`sales_order_line`/`sales_quotation_line` 的 `config_snapshot`/`config_snapshot_version`/`price_snapshot`、`calc_result.fact_snapshot`、`calc_detail.factor_snapshot`、`benefit_enrollment.calc_snapshot_json`、`grir_accrual_line.price_snapshot`。

| API | 作用 |
|---|---|
| `build_pricing_snapshot(context, calculation, trace) -> dict` | 生成 `pricing-snapshot.v1`，含配置版本/命中记录/过程哈希/币种汇率税率/UOM 因子/结果/引擎与公式版本；`snapshot_hash` 为规范化 JSON 的 SHA-256 |
| `validate_pricing_snapshot(snapshot) -> None` | 校验 `schema_version`、必填键、哈希格式；非法抛 `AmountError(SNAPSHOT_INVALID)` |
| `replay_pricing_snapshot(snapshot, inputs=None) -> ReplayResult` | 纯函数回放，返回复算金额/步骤/舍入与 `differences[]`；缺失快照标 `legacy_snapshot_missing=true` |
| `build_refund_allocation(snapshot, *, returned_qty=None, refund_amount=None, previous_returns=None, tax_reversal_policy='proportional')` | 按原单快照比例分摊净额/折扣/税额/抬头分摊；末次退货取残值；返回分摊明细、残值与 trace |
| `pricing_snapshot_diff(old, new) -> dict` | 比较两个快照的配置/上下文/结果差异，供重算审批与诊断使用 |

快照存储优先复用既有 `sales_order_line.price_snapshot`/`config_snapshot` 或 trace JSON；不新增业务列；如容量/结构不足走 schema 评审，禁止截断或转 float。

#### 4.2.11 诊断与批量上下文接口（v1.1，ADR-21）

- 新建纯函数 `meta/core/pricing_diagnostics.py` 承载 `PricingDiagnostics(level='standard')`：步骤 `active/skip_reason`、条件求值、候选/命中 ID、舍入调整、`config_snapshot_hash`、`engine_version`、`formula_version`、`trace_id`；`minimal/standard/full` 三档，`full` 不得含敏感信息。`meta/core/diagnostics.py`（进程级诊断）与 `meta/core/rule_trace.py`（`rule_traces`）与定价 trace 无关，**保持不动**；`meta/services/amount_trace_service.py` 保持只读查询/持久化归属，消费核心诊断/快照输出（迁移 `_currency -> resolve_currency_meta`、`_round` 硬编码 `'round'` 改为配置策略/`round_by_mode`、`_loads -> coercion.as_json`，tenant 基线 literal 7/dynamic 0/blindspot pct_dynamic 3 不得上升）。
- `DocumentPricingContext`：单据级共享 `MoneyContext`、税码税率缓存、汇率缓存（按 `(from,to,rate_type,rate_date)`）、UOM 换算缓存、价目表/快照缓存；缓存查询使用 `apply_tenant_scope`/`data_access`，不新增本地 `_scoped_query`/`_atomic`；提供 `compute_lines(lines, context)`，按输入顺序返回，单行失败按单据策略聚合报告（保留其他行诊断）。
- 回放逻辑位于核心 `pricing_snapshot.replay_pricing_snapshot`；`scripts/` 只放运维包装入口，不在 `meta/` 包根新增脚本。

#### 4.2.12 现金舍入接口（v1.1，ADR-19）

`meta/core/rounding.py` 增加 `apply_cash_rounding(amount, *, increment, mode='half_up', currency=None) -> (Decimal, RoundingAdjustment)`：按币种/支付方式配置的 `increment` 对现金实收/找零舍入，返回舍入后金额与 `category='cash'` 调整；不改变发票/应收权威金额；无配置时原值返回且不产出调整。配置来源优先单据/支付方式，其次币种现金舍入政策；未配置视为不做现金舍入。

#### 4.2.13 元数据模型驱动审视（YAML / 枚举 / 种子 / DDL / 门禁，v1.2）

> 目的：本 spec 的字段、枚举、配置参数与业务默认值不得停留在「代码常量/文字约定」，必须以 `meta/schemas/*.yaml` 为唯一真源，经 schema 生成器、枚举 seed、一致性测试与元数据门禁闭环。以下为 2026-12-28 对现状的核对结论与落地约束。

**A. 现状核对（2026-12-28 实测）**

| 主题 | 现状事实 | 对本 spec 的约束 |
|---|---|---|
| 字段模型键 | `meta/tools/metadata_model_lint.py` 的 `FIELD_MODEL_KEYS` 无 `precision`/`scale`，L-M1 对未知字段键 fail-closed；当前 17 个对象 0 违规（豁免 L-M5=3 / L-M4=9 / L-M8=10） | 新增字段只用已建模键（`type`/`constraints.numeric_range.decimal_places`/`value_help`/`master_data_ref` 等）；禁止新增 `decimal` + `precision`/`scale` 未建模写法；`rebate_contract.fixed_rate` 的 `decimal`+`precision: 18`+`scale: 8` 为历史遗留（`yaml_loader` 中 `decimal` 别名到 `FLOAT` 且不解析 `precision`/`scale`），不得扩散，P1 评估改为 `number` + `numeric_range` 或登记豁免（owner/到期日） |
| 租户字段 | 定价相关表已在 `tenant_tables_generated.py` 租户表内，缺省 `tenancy:` 由 `tenancy.py` 推断，不是缺陷 | 新表/新字段显式写 `tenancy: tenant`；不得依赖推断；tenant raw SQL 基线只降不升 |
| `master_data_profile` | `tax_code`/`rate_type`/`currency`/`uom` 为 reference/finance/tenant，`rate_record` 为 configuration/finance/tenant，`promotion_rules` 为 business/retail/tenant，`rebate_contract` 为 business/contract/tenant；`uom_conversion.yaml` 既无 `org_scope` 也无 `master_data_profile`（`item_uom_conversion.yaml` 有 `org_scope: global` + `master_data_profile`） | 新增/修改主数据对象必须声明 `master_data_profile`；`uom_conversion` 补齐或登记带 owner/到期日的豁免；L-M4 豁免数不得上升 |
| 枚举 seed 与 DDL | `rounding_mode` 为 locked 系统枚举，`meta/scripts/migrate_enums.py` 播种（hash 守卫）；`promotion_concurrency_mode`（exclusive/best_price）与 `promotion_rule_type` 在 `meta/migrations/v566__retail_pricing_promotion.py` 播种并带 DDL CHECK；`rebate_rounding_mode`（half_up/half_even/down）在 v432 播种；`meta/tests/service/retail/test_retail_enum_consistency.py` 的 R3 targets 断言 YAML `enum_values` == v566 seed == DDL CHECK | 扩枚举必须新建迁移（不改历史 v566）：新 seed + DDL CHECK 重建（SQLite 不能原地改 CHECK，用 `sync_schema.rebuild_table_with_checks`）+ YAML 内联枚举/`value_help` 同步 + 更新一致性测试 target；`rounding_mode` 扩值走 `migrate_enums.py` + 五处字段 YAML + `pricing_seed.ROUNDINGS` + 测试 |
| 定价种子 SSOT | `meta/seeds/pricing.yaml` 声明 13 个配置对象（`rate_record` 与结果对象不在内）；`meta/core/pricing_seed.py` 维护 `CONFIG_OBJECTS`/`BUSINESS_OBJECTS`/`RESULT_OBJECTS`/`RATE_CLASSES`/`CALC_TYPES`/`RATE_SOURCES`/`SIGNS`/`ROUNDINGS` 镜像；`python -m meta.core.pricing_seed --check` 校验 | 新增定价配置对象/枚举值必须同步 `meta/seeds/pricing.yaml` 与 `pricing_seed.py` 并通过 `--check`；不得只改代码常量 |
| 行为参数机制 | `control_parameter_def`（`code` 匹配 `^[a-z][a-z0-9_]*$`，含 domain/默认值）与 `control_parameter_value`（维度 org_id/document_type_id/line_type_id/item_group_id + `specificity_rank` + 文本值 + status）已存在，服务 `meta/services/control_parameter_service.py`；`tax_rounding_level`/`rate_date_policy`/`exact_search_limit`/`cash_rounding`/`price_scale` 当前在 schema/core/services/seeds 均无定义 | 业务可配默认值走 `control_parameter_def/value`（新增 seed 迁移），环境变量只作未配置时的灰度/应急缺省；`tax_code.tax_rounding_level` 为税码级元数据覆盖 |
| 精度声明 | `currency.decimal_places` 为 integer 必填默认 2 但无约束（`rounding.py` 实际 clamp 0..8，`MAX_AMOUNT_DECIMALS=8`）；`uom.decimal_places` 有 `gte:0/lte:10`；`rate_record.rate_qty` 为 nullable number 且无 `gt` 约束；`rate_type.display_scale` 为 string max 10 | `currency.decimal_places` 补 `numeric_range gte:0 lte:8`；`rate_record.rate_qty` 补 `gt:0`（或校验规则）；`uom.decimal_places` 保持 0..10；`display_scale` 维持字符串；均走 schema 评审 + 生成物同步 |
| 重复内联枚举 | `currency_rate.rate_type` 与 `sales_order.exchange_rate_type` 均为内联 `spot/corporate/user/fixed`，无共享 `enum_type` | 统一为共享 `currency_rate_type` 枚举类型（两字段 `value_help.source.enum_type_id` + seed + 一致性测试），或至少在测试中锁定两处取值相等；推荐共享 |
| 返利舍入词表 | 平台 `rounding_mode`=none/round/ceil/floor（目标 6 规范值）；返利 `rebate_rounding_mode`=half_up/half_even/down（v432 独立词表） | 定价层统一用 `rounding_mode`；返利旧词表兼容读取并映射（`down -> floor`、`half_even` 真实 HALF_EVEN）；是否统一词表在评审确认，未统一前不得混写 |
| 快照版本列 | `sales_order_line.config_snapshot_version` 为 string max_length 32 nullable（注释「当前 v1」）；`price_snapshot`/`calc_result.fact_snapshot`/`calc_detail.factor_snapshot` 为 json | 固定写入 `pricing-snapshot.v1`（18 字符，满足 ≤32）；不新增列；容量不足走 schema 评审 |
| 门禁命令 | `sync_schema --generate/--diff/--check --against snapshot`（CI `schema-check.yml` 跑 sqlite+postgresql drift）；`declaration_gate`（仅 `--schema-dir/--json`）；`validate_ui_view_config.py`；`metadata_model_lint.py`；`lint_metamodel.py --all`（CI `lint.yml` 至少跑 `--doc-flow`/`--numbering`）；`pricing_seed --check` | 每次 schema/枚举/种子变更必须跑全套门禁；生成物 `meta/schemas/generated_schema.sql` 与 `generated_schema_pg.sql` 随 YAML 同步提交；`models_annotations.py` 按 `.trae/rules/meta-model-schema-sync.md` 同步 |

**B. Schema 变更标准流程（所有 WP 共用）**

1. 先改 `meta/schemas/<object>.yaml`（字段类型/约束/`value_help`/`tenancy`/`org_scope`/`master_data_profile`；禁止未建模键）。
2. 枚举扩值：`meta/scripts/migrate_enums.py`（系统字典）或新建迁移 seed（业务枚举，禁止改历史 v566/v432）；同步 YAML 内联枚举或 `value_help.source.enum_type_id`、DDL CHECK（重建表）、一致性测试 target。
3. 运行 `python -m meta.tools.sync_schema --generate` 重新生成 `generated_schema.sql`/`generated_schema_pg.sql` 并提交；`--diff` 确认仅预期变化。
4. 同步种子：`meta/seeds/pricing.yaml` + `meta/core/pricing_seed.py`（如涉及）并 `python -m meta.core.pricing_seed --check`；业务默认值 seed 到 `control_parameter_def/value`。
5. 运行门禁：`declaration_gate`、`validate_ui_view_config.py`、`metadata_model_lint.py`、`lint_metamodel.py --all`、`sync_schema --check --against snapshot`；更新 `meta/core/models_annotations.py`（如涉及）。
6. 补测试：元数据 lint/声明门禁/UI 配置/枚举一致性/种子校验；再跑 §7.3 测试入口。

**C. 配置优先级（业务默认值 vs 环境变量）**

| 层级 | 载体 | 示例 | 说明 |
|---|---|---|---|
| 1（最高） | 显式调用参数 / 单据字段 / 税码元数据 | `tax_code.tax_rounding_level`、调用方 `rate_date_policy`、单据冻结字段 | 上下文最具体，优先 |
| 2 | `control_parameter_value`（按 `specificity_rank` 与维度匹配） | 按 org/document_type/line_type/item_group 覆盖 | 业务可配默认值，种子进迁移 |
| 3 | 环境变量 `AMOUNT_*`（`resolve_amount_flags` 集中读取） | `AMOUNT_TAX_ROUNDING_LEVEL`、`AMOUNT_RATE_DATE_POLICY` | 仅灰度/应急缺省，禁止各模块自行 `os.getenv` |
| 4 | `control_parameter_def.default_value` | `tax_rounding_level=line`、`rate_date_policy=document_date`、`exact_search_limit=16` | 参数定义默认 |
| 5（最低） | 代码常量默认 | 与 §8 开关表默认一致 | 兜底，必须与参数默认一致 |

约束：`resolve_amount_flags` 是唯一环境变量读取点（满足 `scripts/check_db_ssot.py` 对 env 字面量的约束）；新增 `control_parameter_def.code` 使用 snake_case 且不与既有冲突；非法值在新路径报错（`AMOUNT_TAX_ROUNDING_LEVEL_INVALID`/`AMOUNT_RATE_DATE_POLICY_INVALID`），旧适配层 WARNING + trace 回落默认。促销 `exact_search_limit` 走参数而非 `promotion_rules` 新列；`promotion_rules.condition`/`benefit` JSON 契约由 `params_schema_version`（默认 `v1`）标识，扩展走新版本 `v2` 与 schema 评审，不静默改变旧数据解释。

**D. 元数据产物清单与命令**

- 修改/新增 YAML：`meta/schemas/*.yaml`（含 `tax_code.yaml`、`promotion_rules.yaml`、`currency.yaml`、`currency_rate.yaml`、`rate_record.yaml`、`rate_type.yaml`、`uom.yaml`、`uom_conversion.yaml`、`rebate_contract.yaml`、`sales_order.yaml`、`sales_order_line.yaml` 等）。
- 生成物：`meta/schemas/generated_schema.sql`、`meta/schemas/generated_schema_pg.sql`（`sync_schema --generate` 产出并提交；CI `schema-check.yml` 校验 drift）。
- 字典/种子：`meta/scripts/migrate_enums.py`、`meta/seeds/pricing.yaml`、`meta/core/pricing_seed.py`、新迁移（仅新增编号文件，不改历史）。
- 元数据代码：`meta/core/models_annotations.py`（按同步规范）、`meta/core/declaration_schema.py`（如新增字段键需注册）、`meta/core/tenant_tables_generated.py`（租户表重新生成）。
- 门禁命令：
  - `python -m meta.tools.sync_schema --generate` / `--diff` / `--check --against snapshot`
  - `python -m meta.tools.declaration_gate`
  - `python meta/tools/validate_ui_view_config.py`
  - `python meta/tools/metadata_model_lint.py`
  - `python meta/tools/lint_metamodel.py --all`
  - `python -m meta.core.pricing_seed --check`
- 测试：`meta/tests/declaration/test_declaration_gate_full.py`、`meta/tests/declaration/test_metadata_model_lint.py`、`meta/tests/architecture/test_ui_view_config_schema.py`、`meta/tests/service/pricing/test_pricing_seed.py`、`meta/tests/service/retail/test_retail_enum_consistency.py`、`meta/tests/unit/test_rounding_unification.py`；经唯一测试入口执行（§7.3）。

### 4.3 统一 Trace 结构（`amount-trace.v1`）

Trace 可以挂在 `calc_result.trace`/`price_trace`/`amount_trace` 或 API trace 字段中；结构必须 additive、可回放。建议统一 envelope：

```json
{
  "schema_version": "amount-trace.v1",
  "formula_version": "v2",
  "flags": {
    "rounding_strict": true,
    "inclusive_tax_first": true,
    "dual_run": false
  },
  "document": {
    "type": "sales_order",
    "id": 123,
    "line_id": 456,
    "business_date": "2026-12-28"
  },
  "currency": {
    "id": 1,
    "code": "CNY",
    "decimals": 2,
    "rounding": "half_up",
    "role": "document",
    "functional": {"code": "CNY", "decimals": 2},
    "reporting": {"code": "USD", "decimals": 2, "rate": "0.1403000000", "role": "reporting"}
  },
  "fx": {
    "from_currency": "USD",
    "to_currency": "CNY",
    "rate": "7.1234000000",
    "direction": "direct",
    "rate_type": "SPOT",
    "rate_date": "2026-12-28",
    "rate_date_policy": "document_date",
    "valid_from": "2026-12-01",
    "row_id": 88,
    "target_scale": 2,
    "rounding": "half_up",
    "source": "resolver",
    "triangulated": false,
    "legs": []
  },
  "tax": {
    "tax_code_id": 7,
    "rate_percent": "13",
    "effective_from": "2026-01-01",
    "effective_to": null,
    "rate_row_id": 31,
    "mode": "exclusive",
    "rounding": "floor",
    "rounding_level": "line",
    "groups": []
  },
  "lookup": {
    "rule_code": "R01",
    "rate_table_code": "RT01",
    "procedure_code": "P01",
    "sequence_code": "S01",
    "candidates": 12,
    "resolution": "exclusive",
    "group_decisions": [
      {
        "group_id": 5,
        "resolution": "first_in_sequence",
        "members": ["RT_CONTRACT", "RT_PROMO"],
        "winner_id": 101,
        "losers": [102]
      }
    ],
    "hit_ids": [101],
    "weighted": false,
    "scales": [
      {
        "candidate_id": 101,
        "semantic": "incremental",
        "qty": "10",
        "tiers": [
          {"from": "0", "to": "5", "rate": "10", "segment": "5"},
          {"from": "5", "to": "10", "rate": "8", "segment": "5"}
        ],
        "rate_before_qty": "9",
        "rate_after_rate_qty": "9"
      }
    ]
  },
  "calc": {
    "base": "10",
    "steps": [
      {
        "seq": 10,
        "element_type": "list_price",
        "rate_type": "PRICE",
        "amount": "100.00",
        "running_net_amount": "100.00",
        "skipped": false,
        "skip_reason": null
      },
      {
        "seq": 20,
        "element_type": "round",
        "input": "100.005",
        "output": "100.01",
        "scale": 2,
        "rounding": "half_up",
        "source": "rate_type"
      }
    ],
    "subtotals": {}
  },
  "amounts": {
    "unit_price": "12.3400",
    "price_scale": 4,
    "price_rounding_adjustment": "0.00",
    "line_amount": "123.40",
    "discount_amount": "10.00",
    "net_amount": "113.40",
    "tax_amount": "14.74",
    "gross_amount": "128.14",
    "discount_pct": "8.10",
    "net_adjustment": "0.00",
    "scale": 2,
    "rounding": "half_up",
    "tax_rounding": "half_up"
  },
  "allocation": {
    "total": "128.14",
    "decimals": 2,
    "rounding": "half_up",
    "weights": ["0.333", "0.667"],
    "remainders": [
      {"index": 0, "exact": "42.71262", "base": "42.71", "unit_awarded": 0},
      {"index": 1, "exact": "85.42738", "base": "85.42", "unit_awarded": 0}
    ]
  },
  "promotion": {
    "concurrency_modes": ["exclusive", "best_combination"],
    "search_mode": "exact",
    "combinations_evaluated": 6,
    "applied": [
      {"rule_id": 12, "code": "P12", "version": 3, "scope": "order", "benefit": "10.00", "basis": "net", "tax_effect": "reduce_base"}
    ],
    "skipped": [
      {"rule_id": 13, "code": "P13", "reason": "exclusivity_group_conflict"}
    ],
    "tie_break": "priority asc, version desc, benefit desc, id asc",
    "capped_amount": "0.00"
  },
  "uom": {
    "qty_uom": "BOX",
    "rate_uom": "EA",
    "rate_qty": "10",
    "uom_factor": "12",
    "uom_factor_source": "item_uom_conversions:45",
    "qty_norm": "120",
    "display_scale": 1
  },
  "rounding_adjustments": [
    {"category": "tax", "amount": "0.01", "scale": 2, "rounding": "half_up", "source": "tax_group:7:13", "group_id": "7:13", "reason": "aggregate_allocation"}
  ],
  "snapshot": {
    "schema_version": "pricing-snapshot.v1",
    "snapshot_id": "snap_20261228_0001",
    "snapshot_hash": "sha256:...",
    "engine_version": "pricing-engine/1.1",
    "recalc_reason": null,
    "recalc_from_snapshot_id": null
  },
  "diagnostics": {
    "level": "standard",
    "config_snapshot_hash": "sha256:...",
    "trace_id": "trc_...",
    "warnings": []
  },
  "error": null
}
```

要求：
- 所有金额/汇率/税率/权重字符串不带千分位、不使用科学计数法；`scale` 与 `rounding` 必须能和金额一起复算；
- 旧 trace 键（`hit_ids`、`scales`、`discount_amount`、`surcharge_amount`、`exchange_rate` 等）保留到消费方迁移完成，新键 additive；
- trace 写入不得回写/污染业务表；预览 trace 与落库 trace 区分 `persisted` 标志或由宿主决定；
- v1.1 additive 字段：
  - `tax.groups[]` 记录聚合组（`tax_code_id/rate_percent/mode/base/tax/line_ids/allocations[]`）与 `tax_rounding_adjustment`；行级 `tax` 仍保留，`line` 模式下 `groups` 为空或单行；
  - `currency` 的三层口径与 `fx` 的 `rate_type/rate_date_policy/triangulated/legs[]` 必须可复算；`fx` 尾差出现在 `rounding_adjustments`；
  - `promotion` 记录选中/跳过规则、跳过原因、组合搜索模式、tie-break 与 cap；
  - `uom` 记录数量/费率单位、`rate_qty`、换算因子及来源、归一数量；`display_scale` 单独记录；
  - `rounding_adjustments[]` 覆盖 `price/line/tax/allocation/document/cash/fx` 全部类别；
  - `snapshot` 记录 `pricing-snapshot.v1` 标识/哈希/引擎版本与重算链路；`diagnostics` 记录级别、配置哈希与告警；
  - 旧 trace 读取方必须忽略未知新键（additive），不得因新增字段破坏既有 API/页面。

### 4.4 错误分类与外部原因码映射

| 核心错误 | 触发示例 | 外部映射/兼容 |
|---|---|---|
| `AmountError(AMOUNT_NOT_NUMERIC)` | 金额/数量/价格不可解析（`amount_types.parse_decimal` 委托 `guard_support.as_decimal_or_raise`，`AmountError` 定义在 `amount_kernel.py`） | API 400/校验错误；旧适配器可保留宽容 `None->0` 仅限旧调用并 WARNING |
| `AmountError(AMOUNT_DECIMALS_INVALID)` | decimals 越界/非整数 | 配置校验失败；不得 clamp 后继续（旧路径保留 normalize + WARNING） |
| `AmountError(AMOUNT_ROUNDING_INVALID)` | 非法舍入模式/严格模式用 `none` | 新路径失败；旧路径 `AmountWriter._round_tax` WARNING 回落保留并 trace |
| `AmountError(AMOUNT_TAX_RATE_REQUIRED/INVALID)` | 含税税率缺失/除数为 0 | 单据校验错误 |
| `AmountError(AMOUNT_ALLOCATION_*)` | 负权重、权重和 0、total/权重非法 | 分摊调用方错误；不得静默平均 |
| `TaxRateMissingError`（定义在 `tax_rate_resolver.py`，可选在 `amount_errors.py` re-export） | 指定税码在业务日期无生效税率 | `SalesOrderAmountError(rule='tax_rate_missing')` 或服务对应错误码 |
| `CurrencyRateMissing`（定义在 `currency_convert.py`） | 跨币种缺汇率/非法汇率/币种缺失 | `determine_line` -> `pricing_status='failed'` + `reason='CURRENCY_MISMATCH'` + trace.currency.error_code；币种元数据查询走 `resolve_currency_meta` |
| `ResolutionError` | 未知范式/度量、`best` 无 measure、分档用于 best、权重缺失/和不为 1、档位重叠/未命中、排斥组配置矛盾 | `determine_line` -> `reason='NO_CANDIDATE'`（既有契约）并保留 trace `error_code='ResolutionError'`；配置校验接口直接报错 |
| `CalculationError` | 未知算子、rolling/base_step 互斥、公式非法/除零、非法舍入 | `determine_line` -> `reason='NO_CANDIDATE'` 或服务 Error；配置校验直接报错 |
| `PricingError` | 过程/价目表/序列不存在/未发布 | 既有 `pricing_determination` 原因码保持（`NO_DETERMINATION`/`NO_RATE_TABLE`/`NO_CANDIDATE`） |
| `AmountError(AMOUNT_UOM_CONVERSION_MISSING)` | `rate_unit != line.uom` 且无可用换算（物料级/组内均缺） | 新路径失败并进 trace；旧适配层仅显式兼容（WARNING）；API 400/校验错误 |
| `AmountError(AMOUNT_TAX_ROUNDING_LEVEL_INVALID)` | 税额聚合层级不在 `line/tax_group/document` 或配置冲突 | 配置校验失败；不得静默回落 `line`（旧配置缺省视为 `line`） |
| `AmountError(AMOUNT_RATE_DATE_POLICY_INVALID)` | 汇率日期策略非法或 `fixed_date` 未提供日期 | 配置/调用错误；不得回落今日（旧路径显式 WARNING+trace） |
| `AmountError(SNAPSHOT_INVALID)` | 快照结构/哈希/版本非法，回放输入与快照不符 | 回放/重算失败并输出差异；不覆盖原单 |
| `ResolutionError(PROMOTION_CONSTRAINT_*)` | 促销组合约束矛盾/搜索超限且禁止贪心/非法 `concurrency_mode` | 配置校验或评估失败；`best_combination` 超限默认贪心 + WARNING + trace（可配置拒绝） |
| `AmountError(AMOUNT_NEGATIVE_NOT_ALLOWED)` | 折扣/调整使净额低于 0 且政策未允许 | 校验错误并记 `capped_amount`/trace；不得静默清零 |
| 领域异常 | 负净额、抬头折扣失败、返利/费用校验 | 保持类与规则码；内部 details 可增补；`SalesOrderAmountError` 留在 `amount_errors.py`，不搬迁/合并既有异常 |

---

## 5. 工作包（WP）与 FR

> 阶段：P0 = 建立真源与高风险核心修复；P1 = 卫星域收口与双跑；P2 = 移除兼容/收紧守卫。每个 WP 的验收均通过唯一测试入口执行，禁止 `pytest`。

### WP0 基础类型/边界/舍入 SSOT（P0）

**FR-001 Decimal 边界模块**：新增 `meta/core/amount_types.py`（严格解析委托 `guard_support.as_decimal_or_raise`，不扩展 `coercion.py` 严格层），实现 §4.2.1；`AmountWriter._as_float`、`pricing_service._to_num`、`domain_repo.round_money`、`expense_common.round_money` 等改为显式边界调用；新增 trace 字符串格式 helper。

**FR-002 舍入模式扩展**：
- 修改 `meta/core/rounding.py`：规范模式 + 别名、严格/宽容解析、`round_amount` 目标签名、非法数值不一概吞 0（旧兼容参数保留行为）；保持 `ROUNDING_MODES`/`ROUNDING_TO_DECIMAL` 静态镜像与既有调用签名兼容；
- 修改 `meta/scripts/migrate_enums.py` 与 5 处核心 YAML 舍入字段（`allocation_rule.rounding`、`allocation_result.rounding`、`rate_type.rounding`、`pricing_period.rounding`、`tax_code.rounding`），同步回退枚举值/描述；同步 `meta/core/amount_kernel.py::_checked_rounding` 与 `meta/core/pricing_seed.py::ROUNDINGS` 的枚举镜像；更新 `meta/tests/unit/test_rounding_unification.py`（保留 `none/round -> HALF_UP` 兼容断言）；
- 返利/福利 schema 的 `rounding_mode` 字段评估并登记迁移策略（见 WP7/WP8）。

**FR-003 开关集中化**：在 `meta/core/amount_types.py::resolve_amount_flags` 集中解析 `AMOUNT_ROUNDING_STRICT`、`AMOUNT_INCLUSIVE_TAX_FIRST`、`AMOUNT_DUAL_RUN`、可选 `PRICE_SCALE_DEFAULT`、`AMOUNT_TAX_ROUNDING_LEVEL`、`AMOUNT_RATE_DATE_POLICY`；布尔用 `coercion.as_bool`，枚举显式校验；DB 覆盖经 `parameter_reader.read_parameter`；默认值见 §8；测试覆盖非法开关值显式报错/回落策略。

**验收**：
- `test_rounding_unification.py` 断言 6 规范模式、别名映射、`none/round -> HALF_UP`、严格非法抛错、旧宽容回落行为；字典 seed 与五处 YAML 一致；
- 新增 `meta/tests/unit/test_amount_types.py`：Decimal/字符串/float 边界、SQLite 存储转换、trace 字符串、非法输入规则码；
- 既有金额 golden 测试全绿（未切 v2 前行为不变）。

### WP1 查表/消解器 Decimal 化与 `exclusive` 落地（P0）

**现状文件**：`meta/core/lookup_resolver.py`、`meta/core/rate_record_match.py`、`meta/services/pricing_service.py`、`meta/schemas/exclusion_group.yaml`、`meta/schemas/rate_type.yaml`、`meta/schemas/rate_record.yaml`。

**FR-004 候选/结果 Decimal 化**：`Candidate.value`/`allocation_weight`/`rate_qty`、`LookupResult.amount`/`rates`、阶梯边界与费率全部 Decimal；数据库读取适配按字符串/Decimal 解析，非法数值报 `ResolutionError`（不再默认 0/1 吞掉，兼容旧配置经显式适配标记）。
**FR-005 `exclusive` 真消解**：`PricingService` 加载候选时按 `rate_type.exclusion_group_id` 关联 `exclusion_group`（租户作用域），把 `members`/`resolution`  enrich 到候选；`resolve_candidates` 按 ADR-07 分组、组内 `first_in_sequence`/`keep_highest`、组外 precedence；trace 输出组决策；无组兼容 `precedence`。
**FR-006 `best`/`weighted` 收紧**：`best` 显式 measure/拒分档/确定 tie-break；`weighted` 严格权重校验、精确 sum=1、禁止隐式混用；旧权重自动分支 P0/P1 仅兼容并打 trace/WARNING。
**FR-007 阶梯共享**：`resolve_scale` 与 `_op_tier` 统一 Decimal 原语；`rate_qty` 只折算一次；非正 qty 语义、空档、重叠、`to=None` 全部测试；`LookupTrace` 补充分段明细。

**验收**：
- 扩展 `meta/tests/core/test_lookup_resolver*.py`（若路径不存在按实际测试位置补）：`exclusive` 两个 resolution 分支、无组兼容、冲突配置失败、加权精确 1、partial weight 失败、best 拒绝分档、候选乱序确定性；
- `meta/tests/test_pricing_kernel_contract.py`、`meta/tests/service/pricing/test_pricing_service.py`、`meta/tests/service/pricing/test_pricing_chain_contracts.py` 全绿；
- 现有 `TestScaleParity` 等价矩阵在 Decimal 下通过并新增 `None`/边界/负 qty/rate_qty 用例。

### WP2 计算过程执行器 Decimal 化（P0）

**现状文件**：`meta/core/calc_procedure_executor.py`、`meta/services/pricing_service.py`、`meta/core/lookup_resolver.py`（共享阶梯原语）。

**FR-008 全算子 Decimal**：`StepContext`/`StepResult`/`execute`/全部算子返回 Decimal；`_safe_eval` Decimal AST 求值；`_op_tier` 委托共享原语；`_clamp_condition_value`、初始 state 费率、条件上下限均 Decimal；禁止在步骤间 `float()`。
**FR-009 `_op_round` 严格化与兼容**：实现优先级与 trace；非法模式抛 `CalculationError`；兼容模式保持缺失模式不改变值（含 `10.005` 旧测试），严格模式按配置/默认执行并记录来源；阈值/模式开关覆盖测试。
**FR-010 持久化 trace**：`price_line`/计算过程将 step_results 持久化前转为 trace 字符串 + scale/mode；读取历史 float/数字结果适配为 Decimal 并标 legacy。

**验收**：
- `meta/tests/service/pricing/test_pricing_service.py`、`meta/tests/test_pricing_kernel_contract.py` 与过程执行器相关测试全绿；
- 新增 Decimal 公式 AST 测试（小数常量如 `0.1+0.2`、除零、非法字符/节点、变量白名单）；
- 舍入测试覆盖四种来源（params/rate_type/严格默认/legacy unchanged）与 trace 字段。

### WP3 定价确定服务：一次计算 + 币种/税率统一（P0）

**现状文件**：`meta/services/pricing_determination_service.py`、`meta/services/pricing_service.py`、`meta/core/currency_convert.py`、`meta/core/tax_rate_resolver.py`。

**FR-011 一次计算/分离持久化**：按 ADR-09 新增纯计算接口与 `persist_calculation`；`determine_line(persist=True)` 只计算一次并落库一次；`persist=False` 不写 `calc_result`/trace 表；负净额、无候选、零数量等失败路径不落计算行，保持既有 reason 码。
**FR-012 跨币种走 `currency_convert`**：解析币种 ID/精度（租户作用域）；按方向调用 `resolve_rate_detail`/`convert`；删除手工 `/rate` 与 2 位硬编码；缺汇率 `CURRENCY_MISMATCH` + trace；兼容 `exchange_rate` override 显式标记；`price_scale`/`price_rounding_adjustment` 契约落地。
**FR-013 税率/税额统一**：定价/单据/费用所需税率统一 `resolve_tax_rate`，业务日期必填/显式回落；缺税率错误映射；trace 记录税率行号/有效期/rounding。
**FR-014 trace 完整化**：`determine_line` 返回 trace 增加 resolution/group/weights/scales/currency/tax/rounding/formula_version；`_adjustment_amounts` 改 Decimal 与统一舍入。

**验收**：
- 扩展 `meta/tests/service/pricing/test_pricing_determination_service.py`：断言 `price_line` 仅被调用一次（或 spy 计数）；persist/非 persist 行为；跨币种 direct/inverse/缺汇率/租户引用；单价调整 trace；负金额/零数量；
- `meta/tests/service/currency/test_currency_convert.py`、`meta/tests/core/test_tax_rate_resolver_ssot.py` 全绿并新增方向/日期/trace 用例；
- API 兼容回归：返回键名、reason 码、JSON 数值类型不放宽/不破坏。

### WP4 金额内核/单据回写：含税 v2 与折扣/税舍入统一（P0/P1）

**现状文件**：`meta/core/amount_kernel.py`、`meta/core/amount_writer.py`、`meta/core/amount_errors.py`、单据金额子类（SO/PO/报价/VI）。

**FR-015 内核 v2 公式**：实现 ADR-06 含税目标公式（`net_adjustment`、`tax_rounding`、精确校验）；保留 v1 行为由开关控制；`discount_pct` 独立处理；`rollup`/`allocate` 目标接口与不变量；golden 覆盖。
**FR-016 `AmountWriter` 收口**：行折扣改传 `discount_pct`，`net_adjustment` 只含抬头；税率缺失映射 `TaxRateMissingError -> SalesOrderAmountError`；币种精度查询租户作用域 + `MoneyContext`；非法舍入按开关严格/旧兼容；`_as_float` 改边界 helper；抬头汇总不二次舍入。
**FR-017 双跑与兼容**：`AMOUNT_DUAL_RUN` 在关键路径比较 v1/v2（或旧 float 结果与新 Decimal 结果）并输出结构化差异（金额键、输入摘要、差异、trace id），不因差异改变返回值；`AMOUNT_INCLUSIVE_TAX_FIRST` 控制实际公式；提供回退路径。

**验收**：
- `meta/tests/service/amount/test_amount_kernel_golden.py` 保留旧向量并新增 v2 含税/折扣/抬头/税舍入/退货/分配向量；`test_amount_trace.py` 校验 trace 可复算；
- `meta/tests/service/sales/test_sales_order_amount.py`、`meta/tests/service/vendor/test_vendor_invoice_amount.py`、`meta/tests/service/customer/test_customer_invoice_amount_schedule_all.py`、`meta/tests/service/invoice/test_invoice_pricing_adapter.py` 全绿；
- 双跑差异报告在测试夹具中可断言；非法模式/缺税率/非法 decimals 行为按严格/兼容矩阵覆盖。

### WP5 零售报价与促销收口（P1）

**现状文件**：`meta/services/retail_price_quote.py`、`meta/services/promotion_evaluator.py`、相关零售测试。

**FR-018 零售报价 Decimal**：全部金额/价格/折扣 Decimal；删除 Python `round` 与默认 `HALF_EVEN quantize`；币种精度/模式显式（默认 `half_up`）；负净额政策显式并 trace；输出键兼容。
**FR-019 促销评估 Decimal**：`PriceQuote`/规则折扣/叠加顺序用 Decimal + 共享舍入/分摊；与报价共享折扣计算 helper；新增 trace 记录规则 ID、命中条件、折扣值、舍入；
**FR-020 回归矩阵**：覆盖多折扣叠加、整单/行级、币种 0/2/4 位、负数/退货、折扣后为 0/负、舍入模式切换（half_up/half_even/toward_zero）。

**验收**：零售/促销相关测试全部通过并新增 golden 向量；与 WP4 的金额口径交叉测试（同一折扣在报价/订单/促销入口结果一致）。

### WP6 零售交易/POS 收口（P1）

**现状文件**：`meta/services/retail_transaction_service.py`、`meta/core/amount_kernel.py`（共享 allocate）、相关测试。

**FR-021 共享分摊/舍入**：删除自定义 `allocate`，改 `amount_kernel.allocate`；`_trunc2`/`_f` 替换为显式政策（模式/位数/调用原因写入 trace）；消除 `AMOUNT_EPS=0.005` 魔法比较，改目标精度相等或显式阈值；金额字段内部 Decimal，落库走边界 helper。
**FR-022 金额恒等式与声明税额**：锁定 `paid_amount = net_amount + tax_amount + rounding_amount` 等关系；声明税额/计算税额差异按现有容差策略显式记录，不得静默覆盖；退货/退款/混合支付场景纳入测试。
**FR-023 追溯**：交易 trace 包含整单舍入额来源、分摊余数、税率/税码、政策开关。

**验收**：零售交易测试全绿；新增金额恒等式与分摊守恒属性测试；兼容模式下历史截断样本保持一致，严格模式样本按新政策通过。

### WP7 返利计提/结算收口（P1）

**现状文件**：`meta/services/rebate_accrual_service.py`、`meta/services/rebate_settlement_service.py`、返利 schema/测试。

**FR-024 返利舍入修复**：删除错误 map，按合同 `rounding_mode` 执行 `half_up`/`half_even`/`down`（兼容映射 `floor`）；`rounding_scale` 校验 0..8；缺省/非法配置按合同默认或显式错误；trace 记录 `rounding_mode/scale`。
**FR-025 结算汇率与分摊**：`_settlement_rate` 改走 `currency_convert`（方向、日期、租户、缺失失败）；自定义最大余数改共享 `allocate`；税额拆分与 `target_tax` 使用统一金额精度/舍入，保持结算恒等式。
**FR-026 负值/冲销**：覆盖负返利、冲销、部分结算、舍入尾差；与合同精度/币种精度边界一致。

**验收**：`meta/tests/service/rebate/test_rebate_accrual_service.py`、`test_rebate_settlement_service.py` 全绿；新增 `half_even`（如 2.5/3.5 边界）、负数、汇率方向、分摊守恒测试。

### WP8 费用/采购/其他卫星域收口与审计（P1/P2）

**现状文件**：`meta/services/expense_service.py`、`meta/services/expense_common.py`、`meta/core/domain_repo.py`、`meta/services/purchase_pricing_service.py`；§3 ADR-12 第 7 条列出的金额服务审计清单。

**FR-027 费用**：`fx_rate` 返回 Decimal rate + detail（保留兼容包装）；`currency_places` 租户作用域；4 位政策登记并集中；`TOLERANCE`/`round()`/float 去处；分摊/报销行金额/审批金额走共享内核；测试覆盖多币种、分摊、4 位边界。
**FR-028 采购定价**：float 清除，复用共享阶梯/舍入；`SOURCE_STANDARD_COST`/`SOURCE_ORDER` 接线或删除并补来源选择测试；`round(...,6)` 变显式 `price_scale` + mode + trace。
**FR-029 其他金额服务审计**：对清单内每个服务建立「金额入口清单」：使用的精度来源、舍入方向、币种入口、税率入口、分摊实现；能迁移的按 P1 迁移，暂不能迁移的登记带 owner/到期日的豁免（禁止无期限），P2 清空。至少完成 `amount_recalc_service`、`amount_trace_service`、`sales_order/sales_quotation_*`、`vendor_invoice_amount_service`、`customer_invoice/amount_mixin`、`receipt_service`、`service_invoice_service`、`invoice_pricing_adapter`、`benefit_rate_service` 的核查。

**验收**：费用、采购及清单相关测试全绿；新增审计台账（可放本 spec 附录或 `docs/specs/INDEX` 关联文档）列出所有豁免；静态守卫 baseline 不上升；新增金额代码零违规。

### WP9 抬头折扣原子性与幂等（P1）

**现状文件**：`meta/services/sales_order_header_discount_service.py`、`meta/services/allocation_service.py`（如复用）、`meta/core/amount_kernel.py`、相关测试。

**FR-030 预览/应用边界**：`compute` 不写订单/行/状态，`calc_results` 写入确定性幂等并标记 preview；`apply` 单事务写订单快照、行分摊、trace/结果，失败回滚、重试幂等；并发/重复调用测试。
**FR-031 分摊与符号**：同号/异号分摊统一 `allocate`；给出正/负总额与 D/S 符号测试矩阵；行 `header_discount_amount`/`header_surcharge_amount` 与 `AmountWriter.net_adjustment` 符号一致，禁止双重取反；`net_amount` 不得因抬头折扣出现未解释的负值（按业务规则拒绝/记录）。

**验收**：新增 `test_sales_order_header_discount_service.py`（或现有测试扩展）：compute 前后订单/行快照不变、calc_results 幂等；apply 事务失败回滚；重复 apply 幂等；混合正负分摊守恒且符号正确；与 `AmountWriter` 联合重算金额一致。

### WP10 Trace/错误/API 兼容层（P1）

**现状文件**：`meta/services/amount_trace_service.py`、`meta/core/amount_errors.py`、`meta/services/pricing_determination_service.py`、API 适配层。

**FR-032 统一 trace 输出**：实现 §4.3 envelope 与旧键兼容；预览/落库/API 查询同一 trace 可复算；trace 写入不污染业务字段；数值字符串化。
**FR-033 错误映射**：按 §4.4 映射核心错误到既有服务异常/原因码；`TaxRateMissingError` 定义在 `tax_rate_resolver.py`（可选在 `amount_errors.py` re-export），`AmountError` 留在 `amount_kernel.py`，`SalesOrderAmountError` 留在 `amount_errors.py`；所有 `details` 脱敏；API 测试锁定既有响应码与字段。
**FR-034 兼容开关指标**：记录每个开关启用后的调用量与双跑差异计数（日志/测试可断言），为 P2 退出提供依据。

**验收**：`test_amount_trace.py` 及 API 相关测试全绿；新增错误映射矩阵测试；双跑差异可输出且不改变旧路径响应。

### WP11 测试、静态守卫与文档（P0/P1/P2）

**FR-035 测试矩阵**：
- 单元：Decimal golden、舍入六模式/别名、分摊属性测试（正负/随机权重/守恒）、查表四范式、阶梯 parity、汇率方向/缺失、税率有效期/租户、含税 v1/v2、`_op_round` 兼容/严格；
- 服务：`pricing_determination` 一次计算、零售/促销/POS/返利/费用/采购/发票/抬头折扣；
- 回归：现有测试全绿，特别是 `meta/tests/service/amount/`、`pricing/`、`purchase/`、`currency/`、`rebate/`、`sales/`、`vendor/`、`customer/`、`invoice/`、`core/test_tax_rate_resolver_ssot.py`、`tests/service/sql/...` 中金额相关用例（以实际文件为准）。

**FR-036 静态守卫**：
- 新增守卫脚本/测试（建议 `meta/tests/service/amount/test_amount_rounding_guard.py` 或 `meta/tests/test_amount_ssot_guard.py`）：扫描 `meta/core/`、`meta/services/` 金额相关模块，禁止新增 `float(` 参与金额运算、`round(`、无 `rounding=` 的 `.quantize(`、直接 `request/` 读汇率、裸 `ROUND_HALF_UP` 等，baseline 按文件只降不升；新增文件零违规；
- 禁止修改基线抬高债务；确需例外走带 owner/到期日的豁免登记；
- 与既有 SSOT/test style 守卫（`test_service_style_guard.py`、`test_ssot_adoption_ratchet.py` 等）兼容，不新增绕过。

**FR-037 文档与索引**：本 spec 需被 git 跟踪后运行 `python scripts/gen_specs_index.py --check`（或项目标准生成命令）确认 `docs/specs/INDEX.md` 一致；更新相关 runbook/注释中的舍入模式说明，不保留过时 `none/round` 解释。

**验收**：§7 命令全绿；守卫反向自测能拦住新增 `round(float, 2)` / 手工汇率除法；SSOT 守卫确认无新增重复 helper/直查 `currencies`/无租户 `scoped_query` 且基线未抬高；CI/pre-commit 配置更新（若项目已有门禁接入约定）。

### WP12 v1.1 扩展：税额聚合 / 三层币种 / UOM / 优惠组合 / 快照 / 退款 / 诊断（P1/P2）

> 目标：把 §12 头部产品对标得出的高价值能力落入统一契约，仍遵循「核心严格 + 边界兼容 + 开关灰度」原则。P1 完成实现与双跑/灰度，P2 收紧默认与清理兼容分支。现状文件以 §4.2/§10 为准，新增共享原语集中在 `meta/core/`，不得在业务服务重复实现。

**FR-038 税额聚合与舍入层级（ADR-14）**：
- `amount_kernel` 实现 `compute_document_tax`：支持 `line`（默认，兼容旧结果）/`tax_group`/`document`；分组键 `(tax_code_id, tax_rate_percent, tax_mode, tax_treatment, sign, currency)`；
- 组内先聚合已量化税基再计税，按 `abs(base_i)` 权重用共享 `allocate` 分摊回行，目标精度=币种精度、方向=`tax_code.rounding`；含税行 `net_i = gross_base_i - allocated_tax_i` 并校验 `net_i + tax_i == gross_i`；
- 直录税额（`tax_source='declared'`）不参与重算，仅 trace 记录差异；`AmountWriter` 抬头汇总改走该入口；
- `tax_code` schema additive 字段 `tax_rounding_level`（默认 `line`）；`tax_rate_resolver` 批量上下文支持单据级取税率；
- trace `tax` 段输出 `rounding_level`、`groups[]`、`tax_rounding_adjustment` 与每行分摊明细。

**FR-039 三层币种、汇率类型与日期策略（ADR-15）**：
- `currency_convert` 实现 `resolve_rate_typed`/`convert_layers`：单据币种/本位币/可选报表币种；显式 `rate_type` 不回退其他类型；`rate_date_policy` 支持 `document_date`/`posting_date`/`fixed_date`；交叉汇率经本位币中转并记录 `triangulated/legs`；
- 确认时冻结 `exchange_rate/exchange_rate_type/exchange_rate_date` 与快照一致；`fx` 尾差以 `RoundingAdjustment(category='fx')` 输出；
- 报表币种仅派生/展示，API 标 `currency_role='reporting'`，不改权威金额；本位币配置归属在评审确认（缺省=单据币种，不新增表字段）。

**FR-040 价格单位与 UOM 换算（ADR-16）**：
- 新增 `meta/core/price_uom.py`：`convert_uom`（物料级 `item_uom_conversions` 优先、其次经 base 中转 `uom_conversions`）、`normalize_pricing_qty`、`normalize_unit_rate`、`apply_price_unit`；`UomQuantityService` 改为薄兼容包装委托核心并补 `apply_tenant_scope`/`data_access.scoped_query`，保留 `convert/is_compatible/resolve` 签名，tenant 基线不得上升；
- `lookup_resolver`/`pricing_service`/`purchase_pricing_service`/零售/返利接入共享原语：`rate_qty` 仅表示每 N 单位，`rate_unit`（UOM 编码，经 `uoms` 解析）与行 UOM 不一致必须换算；缺换算抛 `AMOUNT_UOM_CONVERSION_MISSING`（旧适配层显式兼容 + WARNING + trace）；
- 中间值保留高精度，仅最终金额/单价边界舍入；trace/快照记录 `qty_uom/rate_uom/rate_qty/uom_factor/source/qty_norm/display_scale`（`display_scale` 为字符串，独立于 `rate_qty`）。

**FR-041 促销并发模式与确定性（ADR-17）**：
- 在既有 `meta/services/promotion_evaluator.py`（L4 `^promotion`，不新增 `^pricing_` service 模块）additive 扩展 `PromotionRule`/`evaluate_promotions` 与 `PriceQuote` 兼容适配：支持 `exclusive`、`best_single`（兼容别名 `best_price`）、`best_combination`、`sequential`、`parallel`；schema `promotion_rules.concurrency_mode` 当前仅 `exclusive`/`best_price`（默认 exclusive，best_price 预留），枚举扩展走 §6 流程并保留旧值兼容读取；
- 规则字段 `scope/combination_group/exclusivity_group/stackable_with/exclude_with/max_applications/basis/tax_effect/allow_negative/cap/distribution_basis` 当前均不在 `promotion_rules.yaml`，需确认后按 §6 评审 additive 新增；新 `PromotionRule.scope`（line/order/shipping）与既有 `scope_ref`（适用维度）语义区分；
- 确定性排序 `priority asc, version desc, benefit desc, id asc`；候选乱序输入结果一致；旧 `best_price` 映射 `best_single` 并标 `legacy_alias`。

**FR-042 最优组合、分摊顺序与税基（ADR-17）**：
- `best_combination` 在规则数 `<= exact_search_limit`（默认 16，可配置）时精确搜索并确定性 tie-break；超限按优先级贪心 + `search_mode='greedy'` + WARNING（或配置拒绝）；
- 固定应用顺序 `product -> order -> shipping`；订单级折扣按 `distribution_basis`（默认净额）经共享 `allocate` 分摊到行；折扣默认 `tax_effect='reduce_base'`，先于税；禁负由 `allow_negative` 控制，超 `cap` 记 `capped_amount`；
- trace `promotion` 段输出选中/跳过原因、组合评估数、tie-break、cap 与分摊明细；与 `amount_kernel` 结果一致。

**FR-043 定价快照与重算失效（ADR-18）**：
- 新增 `meta/core/pricing_snapshot.py`：`build_pricing_snapshot`/`validate_pricing_snapshot`/`replay_pricing_snapshot`/`pricing_snapshot_diff`/`build_refund_allocation`（API 带 `pricing_` 前缀以隔离既有审批策略快照 `meta/core/policy_snapshot.py`，后者保持不动）；结构 `pricing-snapshot.v1`，含配置版本/命中记录/过程哈希/币种汇率税率/UOM 因子/结果/引擎与公式版本；`snapshot_hash` 为规范化 JSON SHA-256；
- 复用既有快照字段：`sales_order_line`/`sales_quotation_line` 的 `config_snapshot`/`config_snapshot_version`/`price_snapshot`、`calc_result.fact_snapshot`、`calc_detail.factor_snapshot`、`benefit_enrollment.calc_snapshot_json`、`grir_accrual_line.price_snapshot`；
- 报价行冻结快照、报价转订单原样复制、订单确认冻结汇率/税率/单价、发票/发货引用原单、退款/红冲引用原行快照；
- 重算仅允许显式原因枚举（`qty_change/price_change/discount_change/date_change/address_change/currency_change/tax_change/price_list_change/manual/approval_repricing`），记录 `recalc_reason/recalc_from_snapshot_id/recalc_actor`；禁止后台静默按最新配置重算历史单据；
- 快照复用既有 `price_snapshot`/`config_snapshot`/trace JSON，不新增业务列；容量/结构不足走 schema 评审；旧数据缺快照标 `legacy_snapshot_missing=true` 并登记迁移债务。

**FR-044 舍入调整分类与现金舍入（ADR-19）**：
- 统一 `RoundingAdjustment` 结构与类别 `price/line/tax/allocation/document/cash/fx`；所有尾差进入 trace `rounding_adjustments[]`，禁止用 `AMOUNT_EPS`/容差掩盖；
- `rounding.py` 增加 `apply_cash_rounding`：按币种/支付方式配置 `increment/mode`，仅影响实收/找零与 `cash` 调整，不改变发票/应收权威金额；无配置不做现金舍入；
- 锁定对账恒等式：行 `gross=net+tax`；抬头 `Σline.net=header.net`、`Σline.tax=header.tax`、`header.gross=header.net+header.tax+document_adjustments`；分摊 `Σallocation=total`；现金 `cash_received=header.gross+cash_adjustment`。

**FR-045 退款、红冲与退货按原单快照比例分摊（ADR-20）**：
- 退货/红冲/退款引用原单行快照与原金额/税额/折扣分摊，不重新取价/取税率/取汇率（显式重定价需审批 + 新快照）；
- 按 `returned_qty/original_qty`（或退款金额权重）对净额/折扣/税额/抬头分摊做最大余数分摊；记录累计已退，末次退货取残值，保证多次部分退货合计严格等于原单；
- 默认 `tax_reversal_policy='proportional'`；显式 `recalculate` 需保留原税对比 trace；跨币种使用原单汇率快照，结算日汇率差单列 `fx` 调整；
- trace 记录 `original_document_id/original_line_id/original_snapshot_id/returned_qty/ratio/allocated_*/residual/tax_reversal_policy`。

**FR-046 诊断、回放、批量与性能（ADR-21）**：
- trace/诊断记录步骤 `active/skip_reason`、条件求值、候选/命中 ID、舍入调整、`config_snapshot_hash`、`engine_version`、`formula_version`、`trace_id`；诊断级别 `minimal/standard/full`（默认 `standard`，`full` 脱敏）；核心纯函数放新建 `meta/core/pricing_diagnostics.py`，`meta/core/diagnostics.py`/`meta/core/rule_trace.py` 保持不动；
- `replay_pricing_snapshot` 位于 `meta/core/pricing_snapshot.py`；运维包装放 `scripts/`；`amount_trace_service.py` 保持只读查询/持久化归属并消费核心诊断/快照（迁移 `_currency -> resolve_currency_meta`、`_round -> round_by_mode` 配置策略、`_loads -> coercion.as_json`，tenant 基线不升）；
- 新增 `DocumentPricingContext` 与 `compute_lines(lines, context)`：单据级共享币种/税率/汇率/UOM/价目表缓存，缓存查询使用 `apply_tenant_scope`/`data_access`（不新增本地 `_scoped_query`/`_atomic`），消除逐行 N+1；单行失败按单据策略聚合报告；
- 建立 100/1000 行基准测试，先测量后固化阈值；记录 Decimal + trace 开销与缓存命中率；不得在循环内重复 JSON 序列化/配置解析。

**FR-047 v1.1 Schema / 字典 / 开关 / 文档同步**：
- `tax_code.tax_rounding_level` additive 字段与默认值；`promotion_rules.concurrency_mode` 枚举扩展（保留旧值兼容读取）；现金舍入政策配置归属评审（币种/支付方式/参数，必要时 schema 评审）；三层币种/本位币配置归属评审；
- 新增开关 `AMOUNT_TAX_ROUNDING_LEVEL`、`AMOUNT_RATE_DATE_POLICY` 进入 §8 开关表与集中解析（`resolve_amount_flags`），默认保持旧行为；
- 更新 §4.3 trace、§6 字典协调清单、§7 测试矩阵、§10 checklist；相关 runbook/注释同步；不直接改 `meta/migrations/` 历史文件；
- 所有新增能力默认关闭或保持 `line`/旧公式行为，双跑观察后再在 P2 切换默认。

**验收**：
- 单元/golden：`compute_document_tax` 三档层级（含 Stripe 式含税样本 79.20 EUR @19% -> net 66.55 / tax 12.65 与多行同税率聚合样本）；`price_uom` 跨 UOM、`rate_qty=10`、0/2/3 位币种逐位一致；`resolve_rate_typed` direct/inverse/typed/triangulated/日期策略与 `fx` 尾差；`RoundingAdjustment` 全类别与对账恒等式；快照构建/哈希/回放/差异；退款多次部分退货残值守恒；
- 服务/集成：促销五种并发模式与 `best_combination` 确定性（乱序输入一致）、分摊顺序与税基、禁负/cap；SO/PO/报价/发票/零售/POS/返利/费用既有测试全绿；`DocumentPricingContext` 批量结果与逐行一致且无 N+1；
- 守卫：新增代码不得绕过 `price_uom`/`currency_convert`/`compute_document_tax`/`pricing_snapshot` 重复实现；旧测试/旧 trace 消费方不回归；100/1000 行基准结果留档；
- 文档：§12 对标结论与 ADR-14–ADR-21/FR-038–FR-047 的映射一致；开关默认、退出标准与 P2 清理项可审计。

### WP13 元数据模型与 SSOT 守卫收口（P0/P1/P2）

**FR-048 SSOT 归属与守卫对齐（§4.2.0）**：
- 严格 Decimal 解析统一委托 `guard_support.as_decimal_or_raise(..., error_cls=AmountError)`，`amount_types.parse_decimal` 只做薄包装；**不**在 `coercion.py` 增加严格层，也**不**复制解析逻辑；
- 查表/匹配原语原地扩展 `rate_record_match.py`（Decimal 化、共享阶梯/选档、保留 `is_blank` 与 `end_inclusive=False`/`upper_inclusive=True` 语义），不新建 `pricing_scale.py`，不合并销售/采购/分包三套取价编排；
- 异常归属不变：`AmountError` 留在 `amount_kernel.py`，`SalesOrderAmountError` 留在 `amount_errors.py`，`CurrencyRateMissing` 留在 `currency_convert.py`，`TaxRateMissingError` 定义在 `tax_rate_resolver.py`（可选 re-export）；
- 币种元数据统一走 `currency_convert.resolve_currency_meta(ds, code_or_id, tenant_id)` 并迁移 `amount_writer`/`amount_trace_service`/`expense_common.currency_places`/`sales_order_guard_service`/`customer_invoice/amount_mixin._currency_decimals`；`INVERSE_RATE_SCALE=10` 显式导出；
- 开关集中 `resolve_amount_flags`（`coercion.as_bool`/`parameter_reader.read_parameter`），禁止新增本地 `_truthy`/`_as_bool`/`_loads`；`amount_writer._truthy` 仅作为既有 core helper 在迁移边界时收敛；
- 快照/诊断模块隔离：`policy_snapshot.py`/`diagnostics.py`/`rule_trace.py` 保持不动；新建 `pricing_snapshot.py`/`pricing_diagnostics.py` 为 L0 纯原语，不 import `meta.services`、不出现 BO 字面量表名；v1.1 原语不新增 `meta/services` 模块；`UomQuantityService` 改为委托 `price_uom` 的薄包装并补租户作用域；促销在既有 `promotion_evaluator.py`（L4 `^promotion`）additive 扩展；
- 新 service 代码遵循 `meta/services/INDEX.md`「通用能力 SSOT」（`data_access.scoped_query`/`atomic`、`parameter_reader.read_parameter`、`MetadataResolver.table_name`、`sql_paging.page_query`、`sql_predicates.in_clause`、`query_spec.parse_query_spec`、`action_kernel.created_id`/`inject_user_context`、`exceptions.raise_validation`、`coercion.as_bool`/`now_str`/`now_iso`/`as_json`），迁移点指向具体 mixin 路径（如 `customer_invoice/amount_mixin.py`）；
- 守卫对齐：`test_ssot_adoption_ratchet.py`、`test_ssot_convention_ratchet.py`、`test_service_style_guard.py`、`test_layering_contract.py`（L0–L5/域归属 G1/BO 字面量/层方向）与 tenant raw SQL 基线**只降不升**；`layer_exceptions=[]`、`cross_layer_exceptions=1`（仅 `inventory_posting`）不得放宽；`pricing_service`/`pricing_determination_service` 本地 `_scoped_query` 基线不得上升；`uom_quantity_service`（literal 0/dynamic 5）、`amount_trace_service`（literal 7/dynamic 0/blindspot pct_dynamic 3）基线不得上升。

**FR-049 元数据模型与门禁收口（§4.2.13）**：
- 所有新增/修改字段、枚举、种子、配置参数只经 `meta/schemas/*.yaml` + `python -m meta.tools.sync_schema --generate` 生成物 + 种子/迁移流程；不直接改 `meta/migrations/` 历史文件（仅允许新增编号迁移）；新字段只用已建模键（`metadata_model_lint` L-M1 fail-closed），禁止 `decimal` + `precision`/`scale` 未建模字段键（`rebate_contract.fixed_rate` 历史遗留登记清理或带 owner/到期日豁免）；
- 新表/新字段显式声明 `tenancy: tenant`、`org_scope`（如需）与 `master_data_profile`（或带 owner/到期日豁免）；补齐 `uom_conversion.yaml` 的 `org_scope`/`master_data_profile` 缺口；`L-M4=9`/`L-M5=3`/`L-M8=10` 豁免数不得上升；
- 枚举扩展：`rounding_mode` 扩为 6 规范值走 `migrate_enums.py` + 五处字段 YAML + `pricing_seed.ROUNDINGS` + `meta/tests/unit/test_rounding_unification.py`；新增 locked 枚举 `tax_rounding_level`（`line/tax_group/document`）走 YAML 双轨（字段内联枚举 + `value_help.source.enum_type_id`）+ seed + DDL CHECK + 一致性测试；`promotion_concurrency_mode` 扩值新建迁移 seed + DDL CHECK 重建（`sync_schema.rebuild_table_with_checks`）+ 更新 `meta/tests/service/retail/test_retail_enum_consistency.py` R3 target（不改历史 v566，保留 `best_price` 兼容读取至 P2）；`currency_rate.rate_type` 与 `sales_order.exchange_rate_type` 统一为共享 `currency_rate_type` 枚举类型（或测试锁定两处取值相等）；
- 精度/约束字段：`currency.decimal_places` 补 `numeric_range gte:0 lte:8`；`rate_record.rate_qty` 补 `>0` 校验；`uom.decimal_places` 保持 `0..10`；`rate_type.display_scale` 保持字符串；`rebate_rounding_mode` 旧词表只兼容读取并映射到 `rounding_mode`；
- 业务可配默认值登记 `control_parameter_def/value`（`tax_rounding_level`/`rate_date_policy`/`exact_search_limit`/`price_scale`/`cash_rounding` 等，seed 迁移）；`resolve_amount_flags` 为唯一 env 读取点，优先级按 §4.2.13 C；`tax_code.tax_rounding_level` 为税码级覆盖；`promotion_rules.condition`/`benefit` 扩展走 `params_schema_version v2`；
- 门禁：每次 schema/枚举/种子变更跑 §4.2.13 D 全套命令并同步 `meta/core/models_annotations.py`/`meta/core/tenant_tables_generated.py`/`meta/seeds/pricing.yaml`/`meta/core/pricing_seed.py`；CI/pre-commit 接入 `schema-check.yml` 与元数据测试；`pricing-snapshot.v1` 固定写入 `config_snapshot_version`（≤32 字符）；
- 守卫：上述门禁与 `test_metadata_model_lint`/`test_declaration_gate_full`/`test_ui_view_config_schema`/`test_pricing_seed`/`test_retail_enum_consistency`/`test_rounding_unification` 全绿；元数据基线（L-M4=9/L-M5=3/L-M8=10）不上升。

**验收**：§7.3 命令与 §4.2.13 D 门禁全绿；新增字段无未建模键、无隐式 tenancy、无历史迁移改动；枚举一致性/种子校验通过；SSOT 守卫确认无新增重复 helper/直查 `currencies`/无租户 `scoped_query` 且基线未抬高；CI/pre-commit 配置更新（若项目已有门禁接入约定）。

---

## 6. 数据模型 / 配置 / 字典影响

1. **不直接写迁移 / 元数据标准流程**：表结构变更只通过 `meta/schemas/*.yaml` + `python -m meta.tools.sync_schema --generate`（提交 `generated_schema.sql`/`generated_schema_pg.sql`）与 enum seed 流程；本 spec 不直接创建/修改 `meta/migrations/` 历史文件（仅允许新增编号迁移文件）；新字段只用已建模键（禁止 `decimal`+`precision`/`scale`，`metadata_model_lint` L-M1 fail-closed）；新表/字段显式 `tenancy: tenant` 与 `master_data_profile`（或带 owner/到期日豁免）；完整流程与门禁见 §4.2.13 B/D。
2. **`rounding_mode` 字典**：
   - `meta/scripts/migrate_enums.py` 的 `ROUNDING_MODE_VALUES` 扩展为规范 6 值（保留旧值 `none`/`round` 兼容读取；`mutability=locked` 保持，动态真源与代码静态镜像一致）；
   - 5 处核心字段 `allocation_rule.rounding`、`allocation_result.rounding`、`rate_type.rounding`、`pricing_period.rounding`、`tax_code.rounding` 的内联枚举与描述同步（新增规范值，旧值标记 deprecated；表单/列表配色静态回退保持一致）；
   - 同步 `meta/core/amount_kernel.py::_checked_rounding`、`meta/core/pricing_seed.py::ROUNDINGS` 枚举镜像、`meta/seeds/pricing.yaml` 并跑 `python -m meta.core.pricing_seed --check`；同步种子脚本与 `meta/tests/unit/test_rounding_unification.py`（保留 `none/round -> HALF_UP` 兼容断言）；旧字典数据 seed 幂等新增不删旧值，迁移后配置审计提示替换 `none/round`；扩值后跑 `metadata_model_lint` 与 `sync_schema --check --against snapshot`。
3. **返利枚举**：`rebate_contract.rounding_mode` / `rebate_contract_type.default_rounding_mode` 当前值 `half_up/half_even/down`，由 `rebate_rounding_mode`（v432 播种）独立词表承载，与平台 `rounding_mode`（none/round/ceil/floor 及 6 规范值）割裂。P1 在服务层修映射（`down -> floor`、`half_even` 真实 HALF_EVEN，不改存量数据即可正确执行）；如需统一词表或新增规范模式，新建迁移 seed + DDL CHECK 重建 + 同步 `rebate_contract*.yaml` 与测试，不改历史 v432；`rounding_scale` 校验 0..8（`numeric_range` 或校验规则）。
4. **精度字段**：`currency.decimal_places` 继续是金额精度 SSOT，现 schema 为 integer 必填默认 2 但无约束，补 `constraints.numeric_range gte:0 lte:8`（与 `rounding.py` clamp 0..8/`MAX_AMOUNT_DECIMALS=8` 一致）；`uom.decimal_places` 保持 `0..10`；`rate_type.display_scale` 保持字符串 max 10；`rate_record.rate_qty` 补 `>0` 校验（现 nullable number 无 `gt`）；`sales_order_line` 等 schema 金额字段的 `precision` 注释与元数据统一表述为「存储/展示建议，计算精度以 `currency.decimal_places` 为准」，单价字段保留 6 位上限并定义 `price_scale` 配置来源（`control_parameter_def/value`，默认=币种精度）；`rebate_contract.fixed_rate` 的 `decimal`+`precision: 18`+`scale: 8` 为历史未建模写法，不得扩散，P1 评估改为 `type: number` + `constraints.numeric_range.decimal_places` 或登记带 owner/到期日豁免；不得只改注释不改生成物/测试。
5. **税率/汇率 schema**：`tax_code.rounding` 使用规范模式；`tax_rates`/`currency_rates` 的业务日期与租户作用域查询由 `tax_rate_resolver` / `currency_convert` 统一，schema 注释/枚举同步更新；`currency_rates` 反向汇率 10 位量化通过导出常量 `currency_convert.INVERSE_RATE_SCALE=10` 在代码与文档一致（替换内联 `Decimal('0.0000000001')`，保持 10 位 `HALF_UP` 语义）；币种元数据（`id/code/decimal_places`）查询统一走租户作用域 `resolve_currency_meta`，迁移直查 `currencies` 的调用方（`amount_writer`/`amount_trace_service`/`expense_common.currency_places`/`sales_order_guard_service`/`customer_invoice/amount_mixin._currency_decimals`）；`currency_rate.rate_type` 与 `sales_order.exchange_rate_type` 当前为重复内联枚举 `spot/corporate/user/fixed`（无共享 `enum_type`），统一为共享 `currency_rate_type` 枚举类型（两字段 `value_help.source.enum_type_id` + seed + 一致性测试），至少测试锁定两处取值相等（推荐共享）。
6. **排除组**：`exclusion_group.yaml` 的 `members`/`resolution`、`rate_type.exclusion_group_id` 已有结构；需补/使用校验：`members` 非空、成员编码存在且属于互斥组、同一 rate_type 归属唯一 group；配置校验不得依赖运行时猜测；`rate_record` 无需新增列（组归属来自 rate_type）。
7. **`calc_result`/trace 相关**：不要求新增业务列；trace 以现有 JSON 字段扩展，`calc_result` 的 `result_code` 幂等键/水平不变量保持；若现有字段容量/类型限制导致无法存字符串 trace，走 schema 变更评审，不在代码里截断或转 float。
8. **费用 4 位政策**：若当前无配置字段，先以显式常量/政策注册表（代码常量 + 文档/测试）表达，不新增表字段；未来如业务可配再走 schema。
9. **字典/元数据变更协调清单**：`meta/scripts/migrate_enums.py`、`meta/seeds/pricing.yaml`、`meta/core/pricing_seed.py`、`meta/tests/unit/test_rounding_unification.py`、`meta/tests/service/pricing/test_pricing_seed.py`、`meta/tests/service/retail/test_retail_enum_consistency.py`、`meta/tests/declaration/test_metadata_model_lint.py`、`meta/tests/declaration/test_declaration_gate_full.py`、`meta/tests/architecture/test_ui_view_config_schema.py`、`meta/core/models_annotations.py`、`meta/schemas/generated_schema*.sql`、前端/后端下拉枚举测试（如受影响）必须在同一变更中通过；门禁命令见 §4.2.13 D。
10. **税额聚合层级（v1.1）**：`tax_code` 新增 additive 字段 `tax_rounding_level`（默认 `line`），配套 locked 枚举 `tax_rounding_level`（`line/tax_group/document`）走 YAML 双轨（字段内联枚举 + `value_help.source.enum_type_id: tax_rounding_level`）+ seed（`migrate_enums.py` 或新迁移）+ DDL CHECK + 一致性测试；旧值/缺省按 `line` 读取。不新增税额明细表；聚合组/分摊明细进 trace 与快照。`tax_rates` 不变。
11. **促销并发与规则字段（v1.1）**：`promotion_rules.concurrency_mode` 当前仅 `exclusive`/预留 `best_price`（默认 `exclusive`，locked 枚举在 `v566` 播种并带 DDL CHECK `CHECK (concurrency_mode IN ('exclusive','best_price'))`），目标扩展为 `exclusive/best_single/best_combination/sequential/parallel`；扩值必须新建迁移 seed + DDL CHECK 重建（SQLite 不能原地改 CHECK，用 `sync_schema.rebuild_table_with_checks`）+ 更新 `test_retail_enum_consistency.py` R3 target（不得改历史 v566），`best_price` 保留在 locked 枚举内 deprecated 兼容读取并映射 `best_single`（trace 标 `legacy_alias`），P2 数据迁移后再删除；规则所需 `scope/combination_group/exclusivity_group/stackable_with/exclude_with/max_applications/basis/tax_effect/allow_negative/cap/distribution_basis` 经核对当前均不在 `promotion_rules.yaml`，走 §4.2.13 B 流程 additive 新增（`tenancy: tenant`/`org_scope: global`/`master_data_profile` 已具备，不改 `org_scope`），不建新表、不手写迁移；`condition`/`benefit` JSON 契约由 `params_schema_version`（默认 `v1`）标识，扩展走新版本 `v2` 与 schema 评审；`exact_search_limit` 登记 `control_parameter_def/value`（默认 16），不新增表字段。
12. **现金舍入政策（v1.1）**：优先复用币种/支付方式现有配置或 `control_parameter_def/value`（如 `cash_rounding_increment`/`cash_rounding_mode` 按 org/币种维度，seed 迁移）；若 schema 无承载字段，先以参数默认 + 文档/测试表达，待业务确认后再走 schema 评审；不得与 `currencies.decimal_places` 混用。`increment` 必须为正的十进制增量（如 `0.05`）；`apply_cash_rounding` 的 `mode` 走 `rounding_mode` 枚举。
13. **三层币种与汇率类型/日期策略（v1.1）**：`currency_rate.rate_type` 现有 `spot/corporate/user/fixed` 统一为共享 `currency_rate_type` 枚举（见 §6.5），作为显式类型不回退；`rate_date_policy`（`document_date/posting_date/fixed_date`）登记 `control_parameter_def/value`（默认 `document_date`，可被调用参数/单据类型配置覆盖，优先级见 §4.2.13 C）；公司本位币归属（租户/公司配置/默认币种）在评审确认，未定前缺省=单据币种，不新增表字段；报表币种仅派生不落库。`sales_order` 既有 `exchange_rate/exchange_rate_type/exchange_rate_date` 冻结字段保持，不新增列。
14. **UOM 与价格单位（v1.1）**：`rate_record.rate_unit`（UOM 编码字符串，max 20，`master_data_ref uom`，经 `uoms` 解析）/`rate_qty`（数量，默认 1，需补 `>0` 约束/校验）、`rate_type.display_scale`（字符串，max 10，展示量级，独立于 `rate_qty`）、复数表 `item_uom_conversions`（`item_id, uom_id, factor`；已有 `org_scope: global` + `master_data_profile`）/`uom_conversions`（`uom_group_id, uom_id, factor`；**当前缺 `org_scope` 与 `master_data_profile`**，须补齐或登记带 owner/到期日豁免）与 `items(id, base_uom)`/`uoms(id, uom_group_id)`/`uom_groups(id, base_uom_id)` 已有结构直接使用；`uoms` 被 `item_uom_conversions.uom_id`/`uom_conversions.uom_id`/`items.base_uom`/`uom_groups.base_uom_id`/`sales_order_lines.uom_id` 引用（`restrict_on` 已声明），删除保护依赖该约束；核心换算原语落 `meta/core/price_uom.py`，`UomQuantityService` 改为薄兼容包装委托核心并补 `apply_tenant_scope`/`data_access.scoped_query`（保留 `convert/is_compatible/resolve` 签名，tenant 基线 literal 0/dynamic 5 不得上升）；需补配置校验：`rate_qty > 0`、`rate_unit` 存在且可解析、换算因子为正、同一物料换算无环/冲突；不新增 UOM 表；换算因子来源行号/值进 trace 与快照。
15. **快照存储（v1.1）**：优先复用既有快照字段 `sales_order_line`/`sales_quotation_line` 的 `config_snapshot`/`config_snapshot_version`/`price_snapshot`、`calc_result.fact_snapshot`、`calc_detail.factor_snapshot`、`benefit_enrollment.calc_snapshot_json`、`grir_accrual_line.price_snapshot` 与 trace JSON；`sales_order_line.config_snapshot_version` 为 string max_length 32 nullable，固定写入 `pricing-snapshot.v1`（18 字符，≤32）；独立新建 `meta/core/pricing_snapshot.py`（`policy_snapshot.py` 是审批策略快照，保持不动），`pricing-snapshot.v1` 为 JSON 结构，不新增业务列。落地前评估现有列容量/字段长度（SQLite/PG），若不足走 schema 评审（例如文本长度/JSON 类型），不得在代码里截断或把 Decimal 转 float。快照只读、重算生成新快照并保留链路。
16. **v1.1 开关与业务默认值集中化**：`resolve_amount_flags()` 扩展解析 `AMOUNT_TAX_ROUNDING_LEVEL`（默认 `line`）与 `AMOUNT_RATE_DATE_POLICY`（默认 `document_date`）；布尔项用 `coercion.as_bool`，枚举项显式校验，DB 覆盖经服务层 `parameter_reader.read_parameter`；业务可配默认值优先由 `control_parameter_def/value` 承载（按 `specificity_rank`），环境变量仅作未配置时的灰度/应急缺省，完整优先级见 §4.2.13 C；禁止各模块自行 `os.getenv` 或新增本地 `_truthy`/`_as_bool`（`resolve_amount_flags` 为唯一 env 读取点，满足 `scripts/check_db_ssot.py` env 字面量约束）；非法值按严格/兼容策略处理（新路径报错，旧路径 WARNING + trace 回落默认）；开关取值与生效时点见 §8。

---

## 7. 测试、守卫与验证命令

### 7.1 测试组织（按实际目录调整）

- 核心：`meta/tests/unit/test_rounding_unification.py`、新增 `meta/tests/unit/test_amount_types.py`、`meta/tests/core/` 下 lookup/calc/currency/tax 测试；
- 金额服务：`meta/tests/service/amount/test_amount_kernel_golden.py`、`test_amount_trace.py`；
- 定价：`meta/tests/test_pricing_kernel_contract.py`、`meta/tests/service/pricing/test_pricing_service.py`、`test_pricing_determination_service.py`、`test_pricing_chain_contracts.py`；
- 采购/币种：`meta/tests/service/purchase/test_purchase_pricing_service.py`、`meta/tests/service/currency/test_currency_convert.py`、`meta/tests/core/test_tax_rate_resolver_ssot.py`；
- 域名：`meta/tests/service/rebate/test_rebate_accrual_service.py`、`test_rebate_settlement_service.py`、`meta/tests/service/sales/test_sales_order_amount.py`、`meta/tests/service/vendor/test_vendor_invoice_amount.py`、`meta/tests/service/customer/test_customer_invoice_amount_schedule_all.py`、`meta/tests/service/invoice/test_invoice_pricing_adapter.py`、零售/促销/POS/费用相关目录；
- 新增：`test_exclusion_group_resolution.py`（或并入 lookup 测试）、`test_amount_allocation_property.py`、`test_sales_order_header_discount_service.py`、`test_pricing_single_calculation.py`、`test_amount_rounding_guard.py`；
- v1.1 新增：`meta/tests/unit/test_amount_tax_aggregation.py`（或并入 `amount` 目录）、`test_price_uom.py`、`test_currency_layers.py`、`test_promotion_combination.py`、`test_pricing_snapshot.py`、`test_refund_proration.py`、`test_rounding_adjustments.py`、`test_pricing_diagnostics.py`、`test_document_pricing_batch.py`；既有 `currency/test_currency_convert.py`、`pricing/test_pricing_determination_service.py`、零售/促销/POS 测试扩展 v1.1 用例；
- SSOT/守卫：既有 `meta/tests/test_ssot_adoption_ratchet.py`、`meta/tests/test_ssot_convention_ratchet.py`、`meta/tests/test_layering_contract.py`、`meta/tests/service/service/test_service_style_guard.py` 与 tenant raw SQL 守卫（`meta/tests/service/tenant/test_tenant_paths_all.py`）保持全绿且基线不升；新增 `test_amount_types.py` 断言 `parse_decimal` 委托 `guard_support.as_decimal_or_raise`；`test_price_uom.py` 断言 `UomQuantityService` 薄包装委托与租户作用域；`test_pricing_snapshot.py` 断言与 `policy_snapshot.py` API 无重名冲突。
- 元数据/门禁（v1.2）：既有 `meta/tests/declaration/test_declaration_gate_full.py`、`meta/tests/declaration/test_metadata_model_lint.py`、`meta/tests/architecture/test_ui_view_config_schema.py`、`meta/tests/service/pricing/test_pricing_seed.py`、`meta/tests/service/retail/test_retail_enum_consistency.py`；新增/扩展断言：新字段仅用已建模键（L-M1 无未建模键）、`tax_rounding_level` 枚举 YAML/seed/DDL CHECK 一致、`promotion_concurrency_mode` R3 一致性、共享 `currency_rate_type` 枚举或取值相等锁定、`currency.decimal_places` 0..8 与 `rate_record.rate_qty` >0 约束、`uom_conversion` profile/豁免登记、`pricing-snapshot.v1` 写入 `config_snapshot_version`、`control_parameter_def/value` 种子与优先级解析。

### 7.2 测试矩阵最小覆盖

| 维度 | 必测用例 |
|---|---|
| 数值 | Decimal 精确值、`0.1+0.2`、大数/高精度、负值、零、非法/空/字符串/float 输入 |
| 舍入 | 6 规范模式各边界（2.5/3.5/-2.5/-3.5、1.005 类十进制边界），旧别名 `round/none/down`，非法模式严格/兼容分支 |
| 舍入 scale | 0/2/4/6/8 位、超界拒绝/旧兼容 clamp、单价 `price_scale` 与金额调整 |
| 币种 | 同币种、direct、inverse（含反向 10 位量化）、缺汇率、非法汇率<=0、租户隔离、业务日期边界、旧 `exchange_rate` override |
| 税率 | 生效起止边界 `[from,to)`、同日多行 id DESC、租户隔离、缺税率、税率 0、含税/不含税、`tax_code.rounding` |
| 金额公式 | 正单/退货/行折扣/抬头折扣/附加费/含税/不含税/零税率/直录税额/税码舍入/混合符号；v1/v2 双跑 |
| 查表 | 四范式、槽位命中/跳过、priority/id 排序、乱序候选、`exclusive` 两组 resolution、无组兼容、冲突配置、权重缺失/和!=1、best 无 measure/分档、阶梯 total/incremental 边界与 parity |
| 过程 | 全算子 Decimal、条件跳过、rolling/base_step 互斥、公式除零/非法字符、round 模式来源与严格切换 |
| 分摊 | 正总额/负总额/0、权重含 0、tie-break 索引顺序、余数正负分配、总和逐位守恒、非法权重 |
| 服务 | 定价确定一次计算/persist 幂等、跨币种金额/单价/trace、负净额/零数量、抬头折扣 compute/apply、零售/POS/返利/费用/采购/发票回归 |
| 税额聚合（v1.1） | `line`/`tax_group`/`document` 三档；多行同税率聚合与 1 分尾差分摊；含税聚合（79.20 EUR @19% -> 66.55/12.65）；正负行分组；直录税额不重算；`Σline_tax == Σgroup_tax`；`tax_code.rounding` 与 `tax_rounding_level` 组合 |
| 三层币种（v1.1） | 单据/本位币/报表币种；`spot/corporate/user/fixed` 显式不回退；`document_date/posting_date/fixed_date`；交叉汇率 triangulated；`fx` 尾差单列；确认冻结与重算快照一致；0/2/3 位币种折算 |
| 价格单位/UOM（v1.1） | `rate_qty=1/10/100`；`rate_unit` 与行 UOM 同/异；物料级优先于组内换算；经 base 多级换算；缺换算失败/旧兼容；`display_scale` 独立；`qty_norm × (rate/rate_qty)` 高精度与最终舍入；采购/零售/返利复用 |
| 促销组合（v1.1） | 五种 `concurrency_mode`；`best_price` 兼容别名；`best_combination` 精确搜索/超限贪心；约束组互斥/叠加；tie-break 确定性；乱序输入一致；`product -> order -> shipping` 分摊；`tax_effect` 与税基；`cap`/禁负/`capped_amount` |
| 快照/回放（v1.1） | `pricing-snapshot.v1` 构建/校验/哈希；配置/税率/汇率变更后回放原结果；缺失快照 legacy 标记；重算原因枚举与链路；报价转订单/确认/发票引用继承；快照只读；`pricing_snapshot_diff`；`policy_snapshot.py` 不受影响 |
| 退款/红冲（v1.1） | 按原单快照与数量/金额比例分摊净额/折扣/税/抬头分摊；多次部分退货末次取残值合计等于原单；`proportional`/`recalculate` 税冲回；跨币种原汇率与 `fx` 差；trace 关联原单/原行/原快照 |
| 舍入调整/现金（v1.1） | 七类 `RoundingAdjustment` 全类别；对账恒等式；`apply_cash_rounding` 增量/模式/无配置不调整；现金调整不影响权威应收；禁止容差掩盖尾差 |
| 诊断/批量（v1.1） | 步骤 `active/skip_reason`、配置哈希、引擎/公式版本、诊断级别脱敏；`replay_pricing_snapshot`；`DocumentPricingContext` 批量与逐行结果一致；缓存命中无 N+1；100/1000 行基准留档 |
| 守卫（v1.1） | 新增代码绕过 `price_uom`/`currency_convert`/`compute_document_tax`/`pricing_snapshot` 重复实现被拦；旧 trace 消费方忽略未知新键不回归；新增违规为零、基线只降不升；`test_ssot_adoption_ratchet`/`test_ssot_convention_ratchet`/`test_layering_contract`/`test_service_style_guard` 与 tenant 基线（`uom_quantity_service` literal 0/dynamic 5、`amount_trace_service` literal 7/dynamic 0/blindspot pct_dynamic 3、`pricing_service`/`pricing_determination_service` 本地 `_scoped_query`）均不上升 |
| 元数据模型（v1.2） | 新字段仅用已建模键（`metadata_model_lint` 0 违规、L-M4/L-M5/L-M8 豁免数不升）；显式 `tenancy: tenant`/`master_data_profile`；枚举 YAML/seed/DDL CHECK/一致性测试三处一致；`pricing_seed --check`；`declaration_gate`/`validate_ui_view_config`/`lint_metamodel --all` 通过；`sync_schema --check --against snapshot` 无漂移；历史迁移零改动；`control_parameter_def/value` 种子与优先级解析 |

### 7.3 唯一合法测试入口

```bash
# Windows 主工作区（项目标准入口）
python d:\filework\test.py --file meta/tests/unit/test_rounding_unification.py
python d:\filework\test.py --file meta/tests/service/pricing/test_pricing_determination_service.py
python d:\filework\test.py --failed

# Linux / worktree（本环境使用 .venv 解释器）
.venv/bin/python scripts/test_entry.py --file meta/tests/unit/test_rounding_unification.py
.venv/bin/python scripts/test_entry.py --file meta/tests/service/amount/test_amount_kernel_golden.py,meta/tests/service/amount/test_amount_trace.py
.venv/bin/python scripts/test_entry.py --file meta/tests/declaration/test_metadata_model_lint.py,meta/tests/service/pricing/test_pricing_seed.py,meta/tests/service/retail/test_retail_enum_consistency.py
.venv/bin/python scripts/test_entry.py --single <test-id>
.venv/bin/python scripts/test_entry.py --failed
```

禁止直接使用 `pytest`、`python -m pytest`；`--all` 并行若出现假失败必须按项目规则用 `--failed` 串行确认。测试数据库默认 SQLite；需要 PG 时使用项目标准 `--db pg`/测试提供器，不在本 spec 扩大后端范围。

元数据门禁（schema/枚举/种子变更必跑，§4.2.13 D）：

```bash
python -m meta.tools.sync_schema --generate
python -m meta.tools.sync_schema --diff
python -m meta.tools.sync_schema --check --against snapshot
python -m meta.tools.declaration_gate
python meta/tools/validate_ui_view_config.py
python meta/tools/metadata_model_lint.py
python meta/tools/lint_metamodel.py --all
python -m meta.core.pricing_seed --check
```

---

## 8. 分阶段落地、开关与退出标准

### 8.1 开关表

| 开关 | 阶段与默认值 | 作用 | 退出标准 |
|---|---|---|---|
| `AMOUNT_ROUNDING_STRICT` | P0 默认 `0`；P1 新路径 `1`（旧适配器保留兼容）；P2 默认 `1` 并移除 `0` 旧行为 | 控制舍入/模式解析严格度与 `_op_round` 缺省处理 | 所有调用方显式设置合法模式；旧非法配置清零；`test_rounding_unification.py` 更新完成 |
| `AMOUNT_INCLUSIVE_TAX_FIRST` | P0/P1 默认 `0` 或按租户灰度，双跑；P2 默认 `1` | 控制含税 v2 公式（叠加 `net_adjustment` 与 `tax_rounding`） | 双跑差异审阅完成、业务抽样确认、golden 更新、旧公式无人依赖 |
| `AMOUNT_DUAL_RUN` | P1 默认 `1`（日志/测试可断言）；P2 默认 `0` | 比较旧/新公式或 float/Decimal 路径，输出差异，不改变返回值 | 连续观察期差异为零或全部解释；P2 删除旧路径 |
| `PRICE_SCALE_DEFAULT`（可选） | P1 引入，默认 = 币种精度；上限按 schema（销售行 6） | 显式配置单价舍入位数，防止硬编码 2 位 | 所有写入单价路径使用 `price_scale` 并 trace；配置校验覆盖 |
| `AMOUNT_TAX_ROUNDING_LEVEL`（v1.1） | P1 引入，默认 `line`；P2 由业务按 jurisdiction 决定是否改为 `tax_group`/`document` | 全局缺省税额聚合层级；优先级低于显式调用参数/单据政策/`tax_code.tax_rounding_level` | 业务确认默认层级、双跑差异审阅完成、旧 `line` 结果回归通过 |
| `AMOUNT_RATE_DATE_POLICY`（v1.1） | P1 引入，默认 `document_date` | 缺省汇率日期策略（`document_date/posting_date/fixed_date`）；显式调用参数优先 | 所有调用方显式传日期或策略；旧今日回落清理；方向/日期测试全绿 |
| 兼容读取参数（如 `legacy=True`） | 仅旧适配层内部使用 | 保留 `none/round`、非法 tax rounding WARNING、`rate_qty<=0` 回落、日期今日回落、UOM 缺换算旧兼容 | P2 删除旧兼容分支或仅保留读取旧数据的必要映射；新增代码不得调用 |

### 8.2 里程碑与退出标准

| 阶段 | 工作包 | 退出标准（DoD） |
|---|---|---|
| P0 | WP0 → WP1 → WP2 → WP3 → WP4 基础/内核部分 + WP13 元数据/SSOT 守卫基线 | Decimal 边界/舍入 SSOT 落地；`exclusive`/权重/阶梯/过程执行器 Decimal 化通过；定价确定一次计算并走 `currency_convert`/`tax_rate_resolver`；金额内核 v2 与双跑可启用；现有核心/定价/金额测试全绿；无新债务 |
| P1 | WP4 单据接线 → WP5 → WP6 → WP7 → WP8 → WP9 → WP10 → WP12（v1.1 能力实现/灰度）+ WP13 元数据门禁与种子 | 零售/促销/POS/返利/费用/采购/抬头折扣/其他金额服务迁移或登记豁免；trace envelope 上线；守卫接入 CI/pre-commit；域测试全绿；双跑差异报告可审计；v1.1 税额聚合/UOM/三层币种/优惠组合/快照/退款/诊断能力落地并默认关闭或保持旧行为 |
| P2 | WP11 + WP12 收紧 + WP13 元数据门禁收口 + 开关清理 | `AMOUNT_ROUNDING_STRICT=1`、`AMOUNT_INCLUSIVE_TAX_FIRST=1` 默认；v1.1 能力按业务签收切换默认（税额聚合层级/汇率日期策略/快照强制）；删除旧公式/旧兼容分支/无主豁免；文档与 INDEX 同步；全量回归通过；守卫 baseline 零新增且存量按计划下降 |

### 8.3 发布与回滚

- P0/P1 变更按域灰度：先核心与测试，再单据/零售/返利/费用；每域保持旧路径可回退（开关/代码分支）且数据库保持向后兼容（只 additive trace/无破坏列）。
- 双跑差异按 `document_type`/`route` 汇总；出现差异先定位输入/配置/公式版本，禁止直接把差异阈值调大掩盖。
- 回滚：关闭对应开关即可回到旧公式/旧宽容路径；已写入的新 trace 字符串可被旧代码忽略（或通过兼容读取适配）；不回滚已落库的业务金额字段，除非业务发起冲销/重算流程。
- 不使用 `float` 落库的“保精度”理由新增不可逆依赖；P2 后新代码不得再引入兼容分支。
- v1.1 能力默认保持旧行为（`tax_rounding_level=line`、`rate_date_policy=document_date`、旧优惠并发、快照先写不强制读）；按域灰度启用并双跑，快照只读不可改，重算生成新快照保留链路；回滚关闭对应开关/配置即可，不删除已写快照与 trace。

---

## 9. 风险、开放问题与范围外

### 9.1 剩余风险

- **SQLite 物理精度**：即使内部 Decimal，SQLite `REAL` 列仍可能丢十进制精确度；本 spec 以边界转换 + trace 复算缓解，物理列迁 PG/`NUMERIC` 需后续 spec。
- **业务符号约定**：抬头折扣/附加费在退货、红冲、混合符号分摊下与行折扣/行调整的符号交互需要业务确认样本；spec 给出契约与测试矩阵，落地前应收集销售/财务真实样本做双跑。
- **存量脏配置**：非法舍入、缺税率/汇率、`rate_qty<=0`、空档阶梯等旧数据可能依赖宽容行为；需先盘点影响面，再按域切严格，避免上线阻断存量单据。
- **字典锁定策略**：`rounding_mode` 当前 `mutability=locked` 且测试锁 4 值，扩为 6 规范值需要发版协同；若前端/导入校验仍使用旧枚举，需同步发版。
- **性能**：Decimal 与更完整 trace 会略增开销；热点定价/行重算路径需基准测试，避免在循环中反复查询币种/税率（同单据缓存 `MoneyContext`/税率行）。
- **税额聚合与税局口径（v1.1）**：`tax_group`/`document` 聚合结果可能与现有逐行结果出现 1 分差；不同税 jurisdiction 对折扣税基、含税税额舍入、多税种顺序要求不同；本 spec 提供可配置层级与 trace，但默认值切换前需税务/财务按地区签收样本。
- **UOM 主数据质量（v1.1）**：历史物料可能缺少 `item_uom_conversions`/`uom_conversions` 或存在冲突换算；严格失败可能阻断旧单据，需先盘点并保留显式兼容适配与迁移清单。
- **促销组合复杂度（v1.1）**：`best_combination` 精确搜索随规则数增长；超限贪心可能非全局最优，需业务确认可接受性并保留 `search_mode` trace；规则字段扩展涉及 schema 评审与前端配置，存在发版协同风险。
- **快照存储与体积（v1.1）**：完整 `pricing-snapshot.v1` 可能增大 JSON 字段/日志体积；需评估现有列容量与查询性能，必要时裁剪非必要配置明细但保留哈希与可回放最小集。
- **退款历史数据（v1.1）**：旧单据缺快照时只能按旧逻辑 + WARNING 处理，跨币种/多折扣历史退款可能无法完全还原；需登记迁移债务并限制自动重算。
- **三层币种配置归属（v1.1）**：本位币/报表币种与现金舍入政策可能暂无 schema 承载字段；在评审确认前以缺省策略（本位币=单据币种、无现金舍入）运行，避免隐式猜测。
- **SSOT 重复实现与基线抬升风险**：本 spec 跨 core/services 多文件，落地时易出现「新 helper 复制既有能力」（如另建严格解析/阶梯/分摊/币种元数据查询）或为通过守卫抬升 `test_ssot_adoption_ratchet`/`test_ssot_convention_ratchet`/`test_layering_contract`/tenant 基线；§4.2.0 与 FR-048 已明确归属与禁止项，评审/CI 需逐项核对「原地扩展 vs 新建」与基线 diff 为空；`policy_snapshot.py`/`diagnostics.py`/`rule_trace.py` 必须保持零改动。
- **元数据门禁与枚举锁定耦合（v1.2）**：`rounding_mode`/`promotion_concurrency_mode` 等 locked 枚举与 `migrate_enums.py`、v566 seed、DDL CHECK、`test_retail_enum_consistency.py` 强耦合，扩值需新迁移 + CHECK 重建 + 测试 target 更新，漏改任一处会导致元数据门禁或一致性测试失败；`metadata_model_lint` L-M1 对未建模字段键 fail-closed，`decimal`+`precision`/`scale` 历史写法不得扩散（`rebate_contract.fixed_rate` 需清理或豁免）。
- **配置默认值双源（v1.2）**：`control_parameter_def/value` 与环境变量 `AMOUNT_*` 并存时优先级必须按 §4.2.13 C 固定，否则同一配置在不同入口可能解析出不同默认值；`resolve_amount_flags` 是唯一 env 读取点，新参数 seed 缺失会退回代码默认，需在测试中显式断言默认值与覆盖行为。
- **UOM 主数据 profile 缺口（v1.2）**：`uom_conversion` 缺 `org_scope`/`master_data_profile`，`rebate_contract.fixed_rate` 使用未建模 `precision`/`scale`；补齐需 schema 评审与生成物同步，未补齐前登记带 owner/到期日豁免，不得抬升 L-M4 基线。

### 9.2 开放问题（落地前需确认）

1. 含税 v2 公式的切换策略：按租户灰度还是全局一次性切换？双跑观察期多长？由哪个业务角色签收样本？
2. 单据行单价 `price_scale` 的配置归属：建议登记 `control_parameter_def/value`（默认=币种精度，可按 org/单据类型覆盖，`specificity_rank`），环境变量 `PRICE_SCALE_DEFAULT` 仅作缺省；上限 6 与是否需要 schema 新字段在评审中定稿，未定前以默认=币种精度、上限 6 实现并显式 trace。
3. 费用 4 位精度是否继续保留为域政策，还是统一到币种精度后只展示 4 位？需财务确认并更新测试/报表。
4. POS 历史 `ROUND_DOWN` 截断是否属于必须保留的业务规则？若保留，政策名称与配置归属需固化；若切换 `half_up`，需业务确认尾差处理。
5. `weighted` 对分档记录的未来支持是否需要（按数量定档后再加权），以及 `best` 度量是否需要扩展到折扣/净价金额；本轮先显式拒绝。
6. `exemption_group`（排除组）在折扣/附加费多费率类型混合时的跨组优先级是否仍按 precedence；现有 schema 只描述组内，需业务确认跨组规则。
7. 历史 trace 消费方（前端金额追溯页/测试）对新增字符串数值的兼容方式；若必须保持 JSON number，需明确哪些字段可接受精度损失。
8. 旧 `exchange_rate` 调用方清单与迁移责任方；P2 删除 override 参数前需全量调用方迁移。
9. 税额聚合默认层级按地区/税码如何配置？哪些地区要求 `document`/`tax_group`？多税种顺序（Odoo 式后续税基于前税基）是否纳入本轮还是另立 spec？
10. 公司本位币/报表币种配置归属（租户、公司、单据类型）：建议本位币登记 `control_parameter_def/value`（按 org/公司维度），报表币种仅派生；`posting_date` 在本仓对应哪个业务日期字段？是否需要新增配置字段在评审确认。
11. 现金舍入增量与支付方式映射由谁维护？建议 `control_parameter_def/value`（org/币种/支付方式维度）承载 `increment`/`mode`；是否只影响零售/POS 现金支付，还是扩展到所有收款场景？是否需要支付方式 schema 字段在评审确认。
12. `best_combination` 规则数上限默认 16 登记 `control_parameter_def/value`（`exact_search_limit`），是否合适？超限时业务更接受贪心 + WARNING 还是直接拒绝？促销规则扩展字段按 §4.2.13 B additive 新增、`condition`/`benefit` 扩展走 `params_schema_version v2`；`best_price` 在 P2 数据迁移后是否从 locked 枚举删除（需新迁移 + CHECK 重建 + 一致性测试更新）？
13. 历史单据快照回填策略：是否只对新单强制快照，旧单按 `legacy_snapshot_missing` 逐步迁移？退款/红冲对旧单的默认处理需财务确认。
14. `tax_reversal_policy='recalculate'` 的适用场景（如税局要求按退货日税率）由谁审批？是否允许对已冻结原单金额产生差异并单独过账？
15. `currency_rate.rate_type` 与 `sales_order.exchange_rate_type` 是否统一为共享 `currency_rate_type` 枚举（推荐）？统一需 seed + 两处 YAML `value_help` + 一致性测试；若不统一需测试锁定两处取值相等。
16. `rebate_rounding_mode`（half_up/half_even/down）是否与平台 `rounding_mode` 统一词表？未统一前服务层映射（`down -> floor`、`half_even` 真实 HALF_EVEN）与旧数据兼容策略确认。
17. `uom_conversion` 是否补 `org_scope`/`master_data_profile`（与 `item_uom_conversion` 对齐）？`rebate_contract.fixed_rate` 是否改为 `type: number` + `constraints.numeric_range` 清理未建模 `precision`/`scale`？

### 9.3 范围外

- 本 spec 不实现 PG RLS/租户隔离基础设施、后端清单/注册机制、新表结构或金融总账过账规则。
- 不定义新的定价业务规则（例如折扣适用条件、促销叠加优先级策略本身）；只统一其计算/舍入/留痕方式。
- 不修改前端展示格式、打印模板、Excel 导入导出格式（除非金额数值字段的序列化边界需适配，另行评审）。
- 不做金额/税率/汇率历史数据回填或数据修复脚本；如需要，另立数据迁移 spec。
- 不实现税局申报/电子发票/税务引擎对接、汇兑损益总账过账、促销活动审批流与营销投放；不实现公司间转移定价/合并报表抵销。
- 不实现多税种顺序计算引擎（如 Odoo 税组顺序影响后续税基）的完整配置模型；本轮仅支持同税基独立税组的聚合与分摊，若需顺序税基另立 spec。

---

## 10. 文件级迁移清单（执行 checklist）

### 核心（`meta/core/`）

- [ ] `amount_kernel.py`：v2 含税公式/`discount_pct`/`tax_rounding`、`allocate` 目标实现、`rollup` 精度契约、严格错误/校验；保留旧键与兼容测试。
- [ ] `amount_writer.py`：传 `discount_pct`、`net_adjustment` 仅含抬头、税率 resolver、`MoneyContext`、`to_storage_number`、严格/兼容舍入、trace 接入。
- [ ] `rounding.py`：6 规范模式 + 别名、严格/宽容解析、`round_amount` 边界、精度工具。
- [ ] 新增 `amount_types.py`（严格解析委托 `guard_support.as_decimal_or_raise(..., error_cls=AmountError)` 薄包装；**不**在 `coercion.py` 增加严格层）：边界转换、flags（`coercion.as_bool`/`parameter_reader.read_parameter`）、MoneyContext。
- [ ] `lookup_resolver.py`：Decimal 化、`exclusive` 组消解、`best`/`weighted` 校验、阶梯 Decimal、trace 完整。
- [ ] `calc_procedure_executor.py`：Decimal 算子/state/结果、`_safe_eval` Decimal、`_op_tier` 共享原语、`_op_round` 严格/兼容与 trace。
- [ ] `rate_record_match.py`：原地扩展 Decimal 阶梯/选档原语（保留 `is_blank` 与 `end_inclusive=False`/`upper_inclusive=True` 语义），供 lookup/executor/采购/返利复用；**不**新建 `pricing_scale.py`，不合并三套取价编排。
- [ ] `currency_convert.py`：租户作用域/常量（导出 `INVERSE_RATE_SCALE=10` 替换内联 `Decimal('0.0000000001')`）/trace helper、与确定服务方向契约对齐；保持 `resolve_rate`/`resolve_rate_detail`/`convert` 现有默认参数与 `CurrencyRateMissing`；新增租户作用域 `resolve_currency_meta(ds, code_or_id, tenant_id)` 并迁移 `amount_writer`/`amount_trace_service`/`expense_common.currency_places`/`sales_order_guard_service`/`customer_invoice/amount_mixin._currency_decimals`。
- [ ] `tax_rate_resolver.py`：`resolve_required_tax_rate`、`TaxRateMissingError` 定义在此处（可选在 `amount_errors.py` re-export）、日期/租户参数强化、trace 字段；新路径业务日期必填，旧 `on_date=None` 今日回落仅兼容 + trace `date_fallback=true`。
- [ ] `amount_errors.py`：保留 `SalesOrderAmountError` 原地；新增/统一规则码 `AMOUNT_UOM_CONVERSION_MISSING`/`AMOUNT_TAX_ROUNDING_LEVEL_INVALID`/`AMOUNT_RATE_DATE_POLICY_INVALID`/`SNAPSHOT_INVALID`/`AMOUNT_NEGATIVE_NOT_ALLOWED` 等（`AmountError` 留在 `amount_kernel.py`，不搬迁既有异常类）。
- [ ] `domain_repo.py`：`round_money` 委托统一舍入/边界或标记旧兼容，禁止新代码使用其 float 返回参与计算。
- [ ] v1.1：`amount_kernel.py` 新增 `compute_document_tax`（三档层级/聚合/分摊/守恒）与 `RoundingAdjustment` 产出；`amount_types.py` 增加三层币种上下文（`RoundingAdjustment` 落 `amount_kernel`）；`rounding.py` 增加 `apply_cash_rounding`。
- [ ] v1.1：新增 `price_uom.py`（UOM 换算/价格单位共享原语，表名 `item_uom_conversions`/`uom_conversions`，`rate_unit` 为 UOM 编码、`display_scale` 为字符串）；`lookup_resolver.py`/`calc_procedure_executor.py` 接入 `rate_qty/rate_unit/display_scale`；`purchase_pricing_service`/零售/返利复用；`UomQuantityService` 改为薄包装委托核心并补租户作用域。
- [ ] v1.1：`currency_convert.py` 增加 `resolve_rate_typed`/`convert_layers`（三层币种/rate_type/rate_date_policy/交叉汇率/`fx` 尾差）；`tax_rate_resolver.py` 增加批量 `resolve_tax_context` 与 `tax_rounding_level`。
- [ ] v1.1：新增独立 `pricing_snapshot.py`（`build_pricing_snapshot`/`validate_pricing_snapshot`/`replay_pricing_snapshot`/`pricing_snapshot_diff`/`build_refund_allocation`；`policy_snapshot.py` 保持不动，API 不重名）；新增纯函数 `pricing_diagnostics.py`（诊断级别/批量 `DocumentPricingContext`/`compute_lines`）；`diagnostics.py`/`rule_trace.py` 保持不动；运维脚本放 `scripts/`。

### 服务（`meta/services/`）

- [ ] `pricing_service.py`：Decimal 化、候选加载 enrich 排除组、纯计算/落库分离、`price_line` 兼容包装、trace/持久化边界、单次计算。
- [ ] `pricing_determination_service.py`：一次计算/persist、`currency_convert`、tax resolver、`price_scale`、adjustment Decimal、trace envelope、兼容参数标记。
- [ ] `sales_order_amount_service.py` / `sales_quotation_amount_service.py` / `vendor_invoice_amount_service.py` 及 AmountWriter 子类：调用新内核参数、金额 trace、回归。
- [ ] `sales_order_header_discount_service.py`：compute/apply 边界、事务/幂等、共享分摊/符号、trace/result 标记。
- [ ] `retail_price_quote.py`、`promotion_evaluator.py`、`retail_transaction_service.py`：Decimal、共享舍入/分摊、显式 POS 政策、trace。
- [ ] `rebate_accrual_service.py`、`rebate_settlement_service.py`：修复 `half_even`、scale 校验、汇率、共享分摊、税费/trace。
- [ ] `expense_service.py`、`expense_common.py`：Decimal/4 位政策登记、租户精度查询、tax/currency/trace。
- [ ] `purchase_pricing_service.py`、`subcontract_pricing_service.py`、`transport_pricing_service.py`：共享阶梯/舍入/来源常量处理。
- [ ] `amount_recalc_service.py`、`amount_trace_service.py`、`configuration_price_service.py`：接入统一计算/trace，清理局部舍入；`amount_trace_service.py` 保持只读查询/持久化归属，消费核心诊断/快照，迁移 `_currency -> resolve_currency_meta`、`_round -> round_by_mode` 配置策略、`_loads -> coercion.as_json`，tenant 基线 literal 7/dynamic 0/blindspot pct_dynamic 3 不升。
- [ ] `invoice_pricing_adapter.py`、`customer_invoice_service.py` + `customer_invoice/amount_mixin.py`（`_currency_decimals -> resolve_currency_meta`）、`vendor_invoice_charge_allocation_service.py`、`receipt_service.py` + `receipt/` mixin、`store_receipt_service.py`、`service_invoice_service.py`、`channel_invoice_service.py`、`benefit_rate_service.py`、`benefit_contribution_service.py`、`benefit_eligibility_service.py`：按审计清单核查并迁移/登记。
- [ ] `allocation_service.py`：已委托 `amount_kernel.allocate` 并把 `AmountError -> AllocationError`，无需重写；仅补验证/ trace/租户测试。
- [ ] `uom_quantity_service.py`：改为薄兼容包装委托 `meta/core/price_uom.py`，保留 `convert/is_compatible/resolve` 签名，改用 `apply_tenant_scope`/`data_access.scoped_query`，tenant 基线 literal 0/dynamic 5 不升；与 `uom_conversion_guard_service.py` 共用复数表校验。
- [ ] v1.1：`promotion_evaluator.py`/`retail_price_quote.py`：五种 `concurrency_mode`、规则约束字段、`best_combination` 确定性搜索/贪心、`product -> order -> shipping` 分摊、税基/禁负/cap、trace；共享 helper 不重复实现；`promotion_evaluator.py` 保持在原文件 additive 扩展（L4 `^promotion`），不新增 `^pricing_` service 模块。
- [ ] v1.1：`amount_writer.py` 及单据金额服务：抬头税额走 `compute_document_tax`；写快照 `pricing-snapshot.v1`；确认冻结汇率/税率/单价；显式重算原因与链路；引用原单快照。
- [ ] v1.1：零售/POS/发票/收款/退款/红冲服务：`apply_cash_rounding`、退款按原单快照比例分摊（末次残值/跨币种 `fx`）、`rounding_adjustments` 七类与对账恒等式；`pricing_determination_service` 支持三层币种/rate type/date policy/快照。
- [ ] v1.1：`pricing_service.py`/`purchase_pricing_service.py`/`rebate_*`/零售：接入 `price_uom` 共享原语；单据级批量计算使用 `DocumentPricingContext` 消除 N+1。

### Schema / 种子 / 文档

- [ ] `meta/scripts/migrate_enums.py`：`rounding_mode` 规范值扩展 + seed 兼容；新增 `tax_rounding_level`（如走系统字典）；`rebate_rounding_mode` 评估（旧词表兼容映射，统一词表需新迁移）。
- [ ] `meta/seeds/pricing.yaml` + `meta/core/pricing_seed.py`：同步新增配置对象/枚举值并跑 `python -m meta.core.pricing_seed --check`；新增 `control_parameter_def/value` 种子迁移（`tax_rounding_level`/`rate_date_policy`/`exact_search_limit`/`price_scale`/`cash_rounding` 等，`code` 符合 `^[a-z][a-z0-9_]*$`）。
- [ ] 新迁移（仅新增编号文件，不改历史 v566/v432）：`promotion_concurrency_mode` 扩值 + `tax_rounding_level` 枚举 seed + DDL CHECK 重建（`sync_schema.rebuild_table_with_checks`），并更新 `meta/tests/service/retail/test_retail_enum_consistency.py` R3 target。
- [ ] `meta/schemas/currency.yaml` 补 `decimal_places` `numeric_range gte:0 lte:8`；`meta/schemas/rate_record.yaml` 补 `rate_qty > 0` 校验；`currency_rate.rate_type`/`sales_order.exchange_rate_type` 统一共享 `currency_rate_type` 枚举或测试锁定相等；`uom_conversion.yaml` 补 `org_scope`/`master_data_profile` 或登记带 owner/到期日豁免；`rebate_contract.fixed_rate` 清理未建模 `precision`/`scale` 或登记豁免；新字段显式 `tenancy: tenant`。
- [ ] `meta/schemas/allocation_rule.yaml`、`allocation_result.yaml`、`rate_type.yaml`、`pricing_period.yaml`、`tax_code.yaml`：舍入枚举/说明同步。
- [ ] `meta/schemas/currency.yaml`、`currency_rate.yaml`、`tax_code.yaml`、`sales_order_line.yaml`：精度/日期/舍入说明一致化（必要时走 schema 变更评审）。
- [ ] `meta/schemas/benefit_*.yaml`、`rebate_contract*.yaml`、`retail_transactions.yaml`：金额精度/舍入字段核对与注释同步。
- [ ] `docs/specs/INDEX.md`：本 spec 被 git 跟踪后运行 `python scripts/gen_specs_index.py` 生成并校验；关联历史 spec 加互链（如需要）。
- [ ] v1.1：`meta/schemas/tax_code.yaml` 新增 `tax_rounding_level`（additive，默认 `line`，locked 枚举 YAML 双轨/seed/DDL CHECK/一致性测试）；`meta/schemas/promotion_rules.yaml` 扩展 `concurrency_mode` 枚举与规则字段（按 §4.2.13 B 流程与 §6 评审，`condition`/`benefit` 扩展走 `params_schema_version v2`）；字典/枚举 seed 同步。
- [ ] v1.1：评估 `currency`/支付方式/租户参数是否承载本位币、报表币种、现金舍入政策；不足则登记 schema 评审项；评估既有快照字段（`sales_order_line`/`sales_quotation_line` `config_snapshot`/`config_snapshot_version`/`price_snapshot`、`calc_result.fact_snapshot`、`calc_detail.factor_snapshot`、`benefit_enrollment.calc_snapshot_json`、`grir_accrual_line.price_snapshot`）容量与 JSON 结构，不新增列。
- [ ] v1.1：`rate_record.yaml`/`rate_type.yaml`/复数表 `item_uom_conversions`/`uom_conversions`（及 `items`/`uoms`/`uom_groups` 关联列）配置校验（`rate_qty>0`、`rate_unit` 为可解析 UOM 编码、`display_scale` 为字符串展示量级、换算因子为正无冲突）与注释同步；`sales_order*`/`retail_transactions`/退款相关 schema 注释与快照字段说明同步；`config_snapshot_version` 固定 `pricing-snapshot.v1`（≤32）。
- [ ] 元数据门禁收口（§4.2.13 D）：`python -m meta.tools.sync_schema --generate` 生成并提交 `meta/schemas/generated_schema.sql`/`generated_schema_pg.sql`；跑 `sync_schema --diff`/`--check --against snapshot`、`declaration_gate`、`validate_ui_view_config.py`、`metadata_model_lint.py`（0 违规、L-M4=9/L-M5=3/L-M8=10 不升）、`lint_metamodel.py --all`、`pricing_seed --check`；同步 `meta/core/models_annotations.py`、`meta/core/tenant_tables_generated.py`、`meta/core/declaration_schema.py`（如新增字段键）。

### 测试 / 守卫

- [ ] 扩展/新增 §7 列出的单元、服务、回归、性质测试与守卫；确认 `scripts/test_entry.py` 可发现全部新增测试。
- [ ] CI/pre-commit 接入静态守卫与舍入字典一致性校验；债务 baseline 不上升。
- [ ] 记录 P1 双跑差异报告与业务签收记录（文档或测试输出附件），作为 P2 开关默认切换依据。
- [ ] v1.1：按 §7.1 新增 `test_amount_tax_aggregation.py`、`test_price_uom.py`、`test_currency_layers.py`、`test_promotion_combination.py`、`test_pricing_snapshot.py`、`test_refund_proration.py`、`test_rounding_adjustments.py`、`test_pricing_diagnostics.py`、`test_document_pricing_batch.py`；扩展既有币种/定价/零售/促销/POS/返利测试。
- [ ] v1.1：新增/扩展守卫：禁止绕过 `price_uom`/`currency_convert`/`compute_document_tax`/`pricing_snapshot` 重复实现；旧 trace 消费方忽略未知键回归；100/1000 行基准与阈值留档。
- [ ] SSOT/守卫对齐：`test_ssot_adoption_ratchet.py`、`test_ssot_convention_ratchet.py`、`test_service_style_guard.py`、`test_layering_contract.py` 全绿且基线零上升；新增 `meta/core/*` 均为 L0、不 import `meta.services`、无 BO 字面量表名；`layer_exceptions=[]`、`cross_layer_exceptions=1` 不放宽；tenant 基线（`uom_quantity_service`/`amount_trace_service`/`pricing_service`/`pricing_determination_service`）不上升；`policy_snapshot.py`/`diagnostics.py`/`rule_trace.py` 零改动。
- [ ] 元数据测试：`test_metadata_model_lint.py`、`test_declaration_gate_full.py`、`test_ui_view_config_schema.py`、`test_pricing_seed.py`、`test_retail_enum_consistency.py` 全绿；新增断言覆盖 §7.1 元数据/门禁清单；CI/pre-commit 接入元数据门禁命令（§4.2.13 D）。

---

## 11. 完成定义（Definition of Done）

1. 所有 P0/P1/P2 阶段 DoD 达成，§7 测试入口全绿，无新增失败/跳过掩盖。
2. `meta/core` 金额相关模块内部计算无 float 算术；`meta/services` 金额路径无未登记的 `round()`/裸 `quantize()`/手工汇率除法；守卫验证新增违规为零。
3. 舍入字典、五处核心字段、返利/福利字段与测试一致；`half_even`/`toward_zero`/`away_from_zero` 语义真实可验证。
4. 定价确定服务只计算一次，跨币种全部走 `currency_convert`，缺汇率/缺税率/非法配置显式失败并可从 trace 复算。
5. 含税 v2、排除组、加权、分摊、抬头折扣、零售/POS/返利/费用/采购均有 golden 或性质测试锁定，旧测试不回归。
6. 旧兼容分支、开关与豁免有 owner/到期日并完成清理；文档、INDEX、runbook 与本 spec 一致。
7. v1.1 能力（ADR-14–ADR-21 / FR-038–FR-047）全部落地并有 golden/性质/集成测试：税额聚合三档守恒、三层币种与 `fx` 尾差、UOM/价格单位、促销五种并发与最优组合、`pricing-snapshot.v1` 回放、退款比例分摊残值守恒、七类舍入调整与现金舍入、诊断/回放/批量。
8. 所有新增字段/枚举/配置均走 `meta/schemas/*.yaml` 与字典流程；未直接修改历史迁移；`tax_rounding_level`、`concurrency_mode` 等旧值兼容读取且 P2 清理项有清单；新字段仅用已建模键（无 `decimal`+`precision`/`scale`），显式 `tenancy: tenant` 与 `master_data_profile`（或带 owner/到期日豁免），`sync_schema --generate` 生成物与 `--check --against snapshot` 无漂移。
9. 新开关 `AMOUNT_TAX_ROUNDING_LEVEL`、`AMOUNT_RATE_DATE_POLICY` 默认保持旧行为，双跑差异与业务签收留档；旧 trace 消费方忽略未知新键不回归。
10. 100/1000 行批量基准、配置缓存命中与无 N+1 验证留档；守卫基线零新增，绕过共享原语的新代码被拦截。
11. SSOT 归属与守卫对齐（§4.2.0 / FR-048 / WP13）：严格解析委托 `guard_support.as_decimal_or_raise`（`coercion.py` 无严格层）、匹配原语原地扩展 `rate_record_match.py`（无 `pricing_scale.py`）、异常归属不变、币种元数据走 `resolve_currency_meta`、`pricing_snapshot.py`/`pricing_diagnostics.py` 与 `policy_snapshot.py`/`diagnostics.py`/`rule_trace.py` 隔离、促销在既有 `promotion_evaluator.py` 扩展、`UomQuantityService` 薄包装委托 `price_uom`；`test_ssot_adoption_ratchet`/`test_ssot_convention_ratchet`/`test_layering_contract`/`test_service_style_guard` 与 tenant 基线均未抬升。
12. 元数据模型与门禁收口（§4.2.13 / FR-049 / WP13）：`pricing_seed --check`、`declaration_gate`、`validate_ui_view_config`、`metadata_model_lint`（0 违规、L-M4=9/L-M5=3/L-M8=10 不升）、`lint_metamodel --all` 全绿；枚举 YAML/seed/DDL CHECK/一致性测试三处一致；业务默认值登记 `control_parameter_def/value` 且 `resolve_amount_flags` 为唯一 env 读取点；`pricing-snapshot.v1` 固定写入 `config_snapshot_version`；`models_annotations.py`/`tenant_tables_generated.py`/`meta/seeds/pricing.yaml` 同步。

---

## 12. 头部产品对标研究（2026-12-28）

> 目的：用成熟商业产品的公开能力校准本 spec 的边界与优先级，避免「自洽但偏离行业」的设计；同时明确哪些能力本轮纳入、哪些明确不做。对标只借鉴**能力与口径**，不复制其数据模型或实现细节。

### 12.1 研究范围与方法

- **研究范围**：SAP S/4HANA（Condition Technique / Pricing Procedure / Pricing Analysis、多币种与税过程）、Oracle（EBS/Cloud Pricing：价目表、Modifier、Qualifier、Incompatibility、Precedence、UOM）、Salesforce CPQ / Revenue Cloud（Price Book、Discount Schedule、Product Rule、Quote/Contract 冻结、Proration）、Stripe（Tax / Invoicing / Credit Note 舍入与折扣税基）、NetSuite（定价、UOM、多币种 base/reporting、税）、Zuora（Rate Plan、Charge、Discount、Taxation、Credit/Debit Memo）、Microsoft Dynamics 365（Price List、Discount 并发模式、Pricing Diagnostics、多币种）、Odoo（含税/不含税、税组、税顺序、现金舍入、Pricelist、UoM、币种舍入）、Shopify（Product/Order/Shipping Discount、组合与分摊、退款比例）、国内 ERP/CRM/电商实践（金蝶/用友式价税分离与含税口径、满减/优惠券互斥叠加/最优组合、按金额比例分摊）。
- **方法**：优先查阅可公开访问的官方产品文档/帮助中心；无法稳定访问的来源按「公开产品文档/行业通用能力观察」标注，不引用未经核实的精确数字或私有实现。对每条能力按「行业常见做法 -> 本仓现状 -> 本 spec 决策 -> 是否纳入」四步记录。
- **来源分级**：
  - **A 级（已核对官方文档）**：Stripe Tax 计算规则、Odoo 税与税组/现金舍入说明（URL 见 §12.6）；
  - **B 级（公开产品文档/行业通用能力观察）**：SAP/Oracle/Salesforce/NetSuite/Zuora/Dynamics/Shopify/国内产品的能力轮廓，用于方向性对标，不作为逐字引用；
  - **C 级（本 spec 推断）**：结合本仓 schema/服务现状给出的落地建议，已在 ADR/FR 中显式标注决策与兼容开关。

### 12.2 产品速览表

| 产品 | 定价/取价核心模型 | 金额/税额/币种能力要点 | 对本 spec 的可借鉴点 |
|---|---|---|---|
| SAP S/4HANA | 条件技术：条件类型（价格/折扣/附加费/税）+ 定价过程步骤 + 条件基值 + 阶梯/条件记录；Pricing Analysis 解释每一步 | 条件类型支持价格单位（如每 100 KG）、阶梯、条件排除组、舍入；单据币种/公司代码币种/集团币种分层；税过程按国家配置；定价分析展示步骤与来源 | 定价过程可解释（trace/诊断）、价格单位与 UOM、三层币种、税额/舍入步骤化、配置版本冻结 |
| Oracle Pricing | 价目表 + Modifier（折扣/附加费）+ Qualifier（适用条件）+ Precedence + Incompatibility 组 + UOM | Modifier 有优先级与不兼容约束；价格按 UOM/数量阶梯；多币种价目表；订单/发票引用定价结果 | 排斥组/优先级/不兼容约束、UOM 与价格单位、取价与优惠模型分离、结果冻结 |
| Salesforce CPQ / Revenue Cloud | Price Book、Discount Schedule、Product Rule、Bundle、Quote/Contract/Order 生命周期；订阅按期间 Proration | 报价/合同冻结价格与折扣；续约/修订引用原合同；按期间/数量比例分摊（proration）；多币种与汇率快照 | 报价->合同->订单快照继承、显式重算/重定价、按原单比例分摊（退款/红冲/期间） |
| Stripe（Tax/Invoicing/Credit Note） | 行项目 + 折扣 + 税（自动/手动税率）；Credit Note 引用原发票行 | A 级已核对：计算保留精度，税额按最小货币单位 half-up 舍入；同税率行先聚合再舍入并分摊回行（允许 1 个最小单位调整）；折扣在税前扣减；含税 79.20 EUR @19% -> net 66.55 / tax 12.65（表面税率 19.01%）；Credit Note 按原发票行/折扣/税比例 | 税额聚合与尾差分摊、折扣先于税、含税反算与对账、退款/红冲引用原单、尾差显式可解释 |
| NetSuite | 价目表/定价层级/折扣/促销；UOM 与换算；多币种交易币/本位币/报表币 | 交易币金额权威、本位币记账、报表币派生；税码/税组；UOM 换算与价格单位；汇率按日期/类型 | 三层币种、汇率日期/类型显式、UOM 换算、价格单位与展示量级 |
| Zuora | Rate Plan/Charge/Discount/Invoice/Credit & Debit Memo；订阅计费与 proration | 多币种、税引擎集成、按原发票生成红字/贷记单、按期间比例分摊、尾差处理 | 红冲/贷记单引用原单与比例分摊、多币种快照、舍入尾差分类 |
| Dynamics 365 | Price List、Discount（exclusive/compound/inclusive/best price 并发模式）、Pricing Diagnostics、多币种 | 折扣并发与最优价；定价诊断解释为何取该价；交易币/记账币/报表币；价目表/折扣版本与生效期 | 促销并发模式与 best price、定价诊断、三层币种、版本/有效期冻结 |
| Odoo | Pricelist（固定价/折扣/公式/阶梯）、税（含税/不含税/税组/顺序税）、现金舍入、UoM、币种舍入 | A 级已核对：税可含在价格内或外加；税组可组合；多税可按顺序计算（前税影响后续税基）；现金舍入独立于金额精度；币种精度与舍入 | 含税/不含税与税组/聚合层级、现金舍入独立、UOM/价格单位、税基顺序（本轮仅记录范围外） |
| Shopify | Discount 分 Product/Order/Shipping；折扣组合/门槛/分摊；退款按原折扣比例 | 商品/订单/运费折扣按范围与顺序分摊；组合规则与门槛；退款按原折扣/税比例分摊；多币种展示 | 促销 scope 与分摊顺序（product->order->shipping）、最优组合、退款比例分摊、折扣税基 |
| 国内 ERP/CRM/电商 | 价税分离/含税价、税率变更、整单满减/优惠券/互斥叠加/最优组合、按金额比例分摊、分币/角舍入 | 含税与不含税切换、价税合计校验、优惠券互斥与叠加、整单最优优惠、尾差按金额比例分摊、现金/分币舍入 | 含税公式与对账、优惠组合确定性与最优解、分摊守恒、尾差分类、地区税口径可配置 |

### 12.3 能力维度对标矩阵

| 维度 | 头部实践（代表产品） | 本仓现状（v1.0 基线） | 本 spec v1.1 决策 | 差距/结论 |
|---|---|---|---|---|
| 内部数值与舍入 | 计算保留高精度，最终按币种精度/税局规则显式舍入（Stripe、SAP、Odoo） | `amount_kernel` Decimal 已成型，但上游多服务 float/`round()`，舍入模式 4 值且 `none/round` 重合 | ADR-01/02/03：Decimal 真源、6 规范模式、精度矩阵、边界转换 | 已纳入 WP0–WP4；v1.1 继续以共享 `RoundingAdjustment` 收口尾差 |
| 含税/不含税与折扣税基 | 含税价反算、折扣税前扣减、行/整单调整（Stripe、Odoo、国内价税分离） | inclusive 分支忽略 `net_adjustment`/`tax_rounding`；行折扣折进 `net_adjustment` | ADR-06：v2 公式、`discount_pct` 独立、折扣先于税、开关灰度 | 已纳入 WP4；v1.1 与税额聚合联动 |
| 税额聚合与舍入层级 | Stripe 同税率聚合后舍入再分摊（1 分调整）；Odoo 行/全局舍入与税组；SAP/Oracle 税过程 | 仅逐行 `R_tax`；`tax_code` 无聚合层级 | ADR-14：`line/tax_group/document` 三档、分组键、聚合分摊、守恒与 trace | **v1.1 新增**（FR-038）；默认 `line` 零回归 |
| 多税种顺序/税组 | Odoo 多税顺序可影响后续税基；税组组合；SAP 税过程 | 无顺序税基模型；税码独立 | 本轮仅同税基税组聚合；顺序税基列入 §9.3 范围外 | 明确不做完整顺序税引擎，避免范围膨胀 |
| 价格单位与 UOM | SAP 条件类型价格单位（每 100 KG）、Oracle/NetSuite/Dynamics UOM 与阶梯 | `rate_record.rate_unit/rate_qty` 已存在但 `rate_unit` 未用；仅 `rate/rate_qty`；`uom_quantity_service.py` 已两级换算但直查无租户作用域（tenant 基线 dynamic=5） | ADR-16：`qty_norm × (rate/rate_qty)`、物料级优先/经 base 换算（复数表 `item_uom_conversions`/`uom_conversions`）、缺换算显式失败、trace/快照；核心 `price_uom.py` + `UomQuantityService` 薄包装补租户作用域 | **v1.1 新增**（FR-040）；复用既有 UOM 表不新增，基线不升 |
| 优惠并发/叠加/最优组合 | Dynamics exclusive/compound/inclusive/best price；Oracle precedence/incompatibility；Shopify 折扣范围与组合；国内满减/券互斥叠加最优 | `concurrency_mode` 仅 `exclusive`，`best_price` 预留；无组合/分摊顺序契约；`promotion_evaluator.py` 为纯函数 float 实现 | ADR-17：五种模式、约束组、确定性排序、精确搜索/贪心、分摊顺序、税基/禁负/cap；在既有 `promotion_evaluator.py`（L4 `^promotion`）additive 扩展，拟新增规则字段均缺失走 schema 评审 | **v1.1 新增**（FR-041/042）；不新增 service 模块 |
| 分摊与尾差 | Shopify/Stripe 按金额比例分摊并解释 1 分差；国内按金额比例；Odoo 现金舍入独立 | 零售/返利/费用/抬头折扣各自实现，尾差表达分散，`AMOUNT_EPS` 比较 | ADR-11/19：统一最大余数、七类 `RoundingAdjustment`、现金舍入独立、对账恒等式 | **v1.1 补强**（FR-044）；禁止容差掩盖 |
| 多层币种/汇率 | SAP 单据/公司/集团币种；NetSuite 交易/本位/报表币种；Dynamics 交易/记账/报表币种 | 仅单次折算；`sales_order` 有汇率快照；无本位/报表层与 FX 尾差分类 | ADR-15：三层币种、显式 `rate_type`/`rate_date_policy`、交叉汇率、FX 尾差单列、冻结快照 | **v1.1 新增**（FR-039）；本位币配置归属待评审 |
| 快照/重算失效 | SAP 定价分析、Oracle Pricing Document、Salesforce CPQ Quote/Contract、NetSuite 订单转发票冻结 | 仅报价行有 `price_snapshot`/`config_snapshot` 等既有字段；无统一结构/哈希/重算触发；`policy_snapshot.py` 为审批策略快照与定价无关 | ADR-18：独立 `pricing_snapshot.py`（API 带 `pricing_` 前缀）与 `pricing-snapshot.v1`、哈希、冻结/继承、显式重算原因、回放/差异；`policy_snapshot.py` 保持不动 | **v1.1 新增**（FR-043）；复用既有 JSON 字段不新增列 |
| 退款/红冲/退货 | Stripe Credit Note 引用原发票行与比例；Zuora Credit/Debit Memo；Shopify 按原折扣比例；Salesforce 按期间 proration | 零售/POS 有退货字段但无统一原单比例分摊；跨币种/税冲回政策分散 | ADR-20：引用原单快照、数量/金额比例最大余数、末次残值、税冲回政策、原汇率与 FX 差 | **v1.1 新增**（FR-045） |
| 诊断/回放/批量 | SAP Pricing Analysis、Dynamics Pricing Diagnostics、Salesforce Pricing Waterfall | trace 缺跳过原因/配置哈希/引擎版本；逐行查询有 N+1 风险；`diagnostics.py`/`rule_trace.py` 为进程/规则诊断；`amount_trace_service.py` 只读视图有局部 `_round`/直查 `currencies`/本地 `_loads` | ADR-21：纯函数 `pricing_diagnostics.py`（`diagnostics.py`/`rule_trace.py` 不动）、诊断级别、配置哈希、引擎/公式版本、回放位于 `pricing_snapshot.py`、`DocumentPricingContext`、性能基线；`amount_trace_service` 保持只读归属并迁移 helper | **v1.1 新增**（FR-046）；tenant 基线不升 |
| 现金舍入 | Odoo cash rounding 独立于金额精度/税额；部分币种最小现金单位 | POS 有整单舍入但无独立现金政策与类别 | ADR-19：`cash` 类别、独立 `increment/mode`、仅影响实收/找零 | **v1.1 新增**（FR-044） |
| 税务引擎/申报/顺序税 | Avalara/Vertex 等专业税务引擎、Odoo 顺序税、各国税局规则 | 本仓仅税码/税率表 + 内部计算 | 范围外（§9.3）：不接税务引擎/申报；仅提供可配置聚合层级与 trace | 明确边界，避免把定价层做成税务引擎 |

### 12.4 关键结论

1. **精度与尾差必须「先聚合/后舍入/再分摊」且全程可解释**：Stripe 的聚合+1 分调整与 Odoo 的行/全局舍入证明，逐行独立舍入无法同时满足行合计与整单对账；本 spec 以 `tax_rounding_level` + 共享 `allocate` + `RoundingAdjustment` 收口，默认 `line` 保证零回归。
2. **折扣先于税、含税反算要区分「表面税率」**：含税 79.20 EUR @19% 得到 net 66.55 / tax 12.65，表面税率 19.01%，说明含税展示/对账不能简单用 `gross × rate/(100+rate)` 后再四舍五入反推净额；必须保留 `gross_base`、`tax`、`net` 三者恒等式与逐位 trace。
3. **价格单位与 UOM 是取价契约的一部分，不是展示细节**：SAP/Oracle/NetSuite/Dynamics 都把价格单位、阶梯与 UOM 换算纳入定价；本仓 `rate_qty/rate_unit` 已有字段但未闭环、`uom_quantity_service.py` 已有两级换算但缺租户作用域，v1.1 以核心 `price_uom.py` 补上并让 `UomQuantityService` 薄包装委托，避免「每箱/每打」算错且无法回放。
4. **优惠并发需要「模式 + 约束 + 确定性最优 + 固定分摊顺序」四件套**：仅 `exclusive` 无法支撑多渠道促销；Dynamics/Shopify/国内电商实践表明需要 `best_single/best_combination/sequential/parallel`、互斥/叠加组、确定性 tie-break、`product -> order -> shipping` 分摊与税基政策；超限贪心必须显式标记而非静默。
5. **三层币种与显式汇率类型/日期是审计刚需**：SAP/NetSuite/Dynamics 均区分单据币种/本位币/报表币种；本仓已有 `sales_order` 汇率快照字段，v1.1 补齐本位/报表口径、`rate_type`/`rate_date_policy`、交叉汇率与 `fx` 尾差单列，避免历史重算漂移。
6. **快照不是可选优化，而是重算/退款/红冲的正确性基础**：Salesforce CPQ/NetSuite/Zuora/Stripe 都通过引用原单/原发票冻结结果；本 spec 以独立 `pricing_snapshot.py`（`pricing-snapshot.v1`）统一承载配置/上下文/结果/版本/哈希，复用既有快照字段、不改动审批用 `policy_snapshot.py`，退款/红冲按原单快照比例分摊并保留末次残值，禁止静默重取价。
7. **诊断与回放是定价引擎的一等能力**：SAP Pricing Analysis、Dynamics Diagnostics、Salesforce Waterfall 把「为什么是这个价」产品化；本仓需把步骤跳过原因、配置哈希、引擎/公式版本、舍入调整、组合搜索模式进入 trace，并以纯函数 `pricing_diagnostics.py` 承载、以 `pricing_snapshot.py` 承载回放，`amount_trace_service.py` 保持只读归属并消费核心输出，避免与进程级 `diagnostics.py`/`rule_trace.py` 混用。
8. **现金舍入与金额精度/税额舍入必须解耦**：Odoo 将现金舍入独立配置；本仓零售/POS 已有整单舍入但类别混用，v1.1 单列 `cash` 类别与 `apply_cash_rounding`，不影响发票/应收权威金额。
9. **明确不做税务引擎与顺序税基**：头部产品的税务能力往往由专业引擎（Avalara/Vertex）或国家级税过程承担；本仓定位是金额计算层，提供可配置税额聚合层级与 trace 即可，完整顺序税/申报/总账过账列入范围外，防止范围失控。
10. **兼容策略必须「默认旧行为 + 开关灰度 + 双跑签收」**：上述能力涉及税/币种/优惠等高风险口径，v1.1 全部以 additive 字段/开关/默认旧值引入，P2 依据双跑差异与业务签收切换，避免一次性行为突变。
11. **元数据模型是配置能力的落地载体，不是事后文档**：字段/枚举/默认值必须经 YAML 生成物、枚举 seed 与一致性测试闭环，业务可配默认值进 `control_parameter_def/value`，否则「可配置」只是代码常量，无法审计与灰度。

### 12.5 对 spec 的增量修订映射

| 对标结论 | ADR | FR / WP | 主要落点 |
|---|---|---|---|
| 税额聚合/尾差分摊/含税对账 | ADR-14 | FR-038 / WP12 | `amount_kernel.compute_document_tax`、`tax_code.tax_rounding_level`、trace `tax.groups`、M9 |
| 三层币种/汇率类型与日期/FX 尾差 | ADR-15 | FR-039 / WP12 | `currency_convert.resolve_rate_typed/convert_layers`、`RoundingAdjustment(fx)`、M10 |
| 价格单位与 UOM | ADR-16 | FR-040 / WP12 | 核心 `meta/core/price_uom.py`、`UomQuantityService` 薄包装补租户作用域、`rate_qty/rate_unit/display_scale`、复数表 `item_uom_conversions`/`uom_conversions`、M10 |
| 优惠并发/最优组合/分摊顺序/税基 | ADR-17 | FR-041/042 / WP12 | 既有 `promotion_evaluator.py`（L4 `^promotion`）additive 五模式、约束字段、`best_combination`、trace `promotion`、M11 |
| 快照/重算/回放 | ADR-18 | FR-043 / WP12 | 独立 `meta/core/pricing_snapshot.py`（API 带 `pricing_` 前缀，`policy_snapshot.py` 不动）、`pricing-snapshot.v1`、显式 `recalc_reason`、M12 |
| 舍入调整分类与现金舍入 | ADR-19 | FR-044 / WP12 | `RoundingAdjustment` 七类、`apply_cash_rounding`、对账恒等式 |
| 退款/红冲/退货比例分摊 | ADR-20 | FR-045 / WP12 | `build_refund_allocation`、末次残值、税冲回政策、原汇率 FX 差 |
| 诊断/回放/批量/性能 | ADR-21 | FR-046 / WP12 | 纯函数 `meta/core/pricing_diagnostics.py`（`diagnostics.py`/`rule_trace.py` 不动）、`PricingDiagnostics`、`DocumentPricingContext`、`compute_lines`、回放位于 `pricing_snapshot.py`、基准 |
| Schema/开关/文档同步 | ADR-14–21 | FR-047 / WP12 | §6 字段/字典评审、§8 `AMOUNT_TAX_ROUNDING_LEVEL`/`AMOUNT_RATE_DATE_POLICY`、§7/§10/§11 |
| SSOT 归属与守卫对齐 | 全部 ADR 落地约束 | FR-048 / WP13（§4.2.0） | 复用 `guard_support`/`rate_record_match`/`coercion`/`parameter_reader`/`data_access`；异常与模块归属不变；`policy_snapshot.py`/`diagnostics.py`/`rule_trace.py` 不动；SSOT/分层/租户基线只降不升 |
| 元数据模型驱动审视（YAML/枚举/种子/参数/门禁） | 全部 ADR 落地约束 | FR-049 / WP13（§4.2.13） | `meta/schemas/*.yaml` + `sync_schema --generate`/`--check`、enum seed/DDL CHECK/一致性测试、`control_parameter_def/value` + `resolve_amount_flags`、`pricing_seed --check`、`declaration_gate`/`validate_ui_view_config`/`metadata_model_lint`/`lint_metamodel --all`、`pricing-snapshot.v1` |

### 12.6 参考来源与可信度说明

- **A 级（已核对官方文档）**：
  - Stripe Tax — Calculating tax：`https://docs.stripe.com/tax/calculating`（税额保留精度并按最小货币单位 half-up 舍入；同税率行先聚合再分摊并允许 1 个最小单位调整；折扣税前扣减；含税 79.20 EUR @19% -> 66.55 / 12.65 示例）。
  - Odoo 18 Accounting — Taxes：`https://www.odoo.com/documentation/18.0/applications/finance/accounting/taxes.html`（含税/不含税、税组、多税顺序影响后续税基）。
- **B 级（公开产品文档/行业通用能力观察，未逐条引用 URL）**：SAP S/4HANA Pricing/Condition Technique 与多币种；Oracle Pricing Modifier/Qualifier/Precedence/Incompatibility；Salesforce CPQ/Revenue Cloud 报价合同冻结与 proration；NetSuite 多币种/UOM/税务；Zuora Rate Plan/Credit & Debit Memo；Microsoft Dynamics 365 折扣并发模式与 Pricing Diagnostics；Shopify 折扣类别/组合/分摊与退款；国内 ERP/CRM/电商价税分离、优惠组合与按金额比例分摊实践。上述内容用于方向性对标，具体字段/默认值以本仓 schema 与评审为准。
- **C 级（本 spec 推断/决策）**：各 ADR 中的默认值、兼容开关、优先级与验收标准，均基于本仓代码/Schema 现状与 A/B 级能力观察形成，落地前按 §9.2 开放问题确认。
