# 执行方案：返利域落地（合同 / 业务量 / 应计 / 结算）

> 依据：[返利域 Spec v0.7](../specs/2026-12-02-rebate-domain-spec.md)、[头部产品研究稿 §12–§13](../../specs/research-rebate-landscape-2026-12-02.md)
> 约束：本文件只做实现方案与任务分解，**不改业务代码**；测试只走 `python d:\filework\test.py --file <path>`，禁止 pytest；金额舍入复用 `meta/core/rounding.py`，不新增第三套算术。
> 元数据优先：对象/字段/状态/动作/权限/视图一律声明在 `meta/schemas/*.yaml`，服务层只做计算与编排（规范见 `docs/architecture/02-yaml-conventions-v2.md`）。

---

## 1. 范围与目标

### 1.1 本期范围

| 里程碑 | 范围 | 交付判据 |
|---|---|---|
| M1 应计闭环 | 合同、类型、资格、条件、日历、快照、应计台账 | 按周/月计提、退货负数冲减、取整配置生效、重跑幂等 |
| M2 结算闭环 | 结算运行、结算单/行、部分/最终/差额、审批、贷项兑现 | 累计式/单独式、clawback、`backdate`、`credit_note` 全通 |
| M3 采购侧与报表 | 采购两段口径、三张报表 | 应计取收货、结算取发票，差额可回放 |

### 1.2 明确不做

- 不做扣款/争议、返利预算/费用上限、渠道库存、促销优化、CSV 自由导入。
- 不做 `STACK / BEST_DEAL` 多返利叠加（TBD-1 P2）。
- 不做 `AP_OFFSET / CASH / FREE_GOODS` 兑现（TBD-13 P2）。
- 不做独立应计日历（TBD-11 P2）、总账过账（TBD-12 首期不过账）。
- 不新建凭证表、不新建 tier 表、不新建第二套贷项。

---

## 2. 决策落地映射

| TBD | 决策 | 落点 | 验证 |
|---|---|---|---|
| 2 | 事实行日期汇率；贷项不二次换算，跨币种用结算日汇率 | 快照 `exchange_rate / rate_date`；结算 `settlement_rate / rate_date` | 外币合同 + 本币贷项用例 |
| 3 | 退货默认负数冲减 | 类型 `allow_negative_rebate=true` | 退货行冲减后 V 下降 |
| 4 | 受控追溯 | 合同 `backdate` 动作，仅未结期间 | 已结期间调用被拒 |
| 5 | 单级审批阈值 | 类型 `approval_required / approval_threshold`；结算 `approval_required` 快照 | 超阈值未审批不能 post |
| 6 | 性能目标 | 聚合索引 + 异步运行 | 10 万行 P95 ≤ 5s；1,000 合同/小时 |
| 7 | 配置化内置公式 | `rate_type + tier_mode + rounding_*`，不新增 `calc_method` | 改配置不改代码切换算法 |
| 8 | 允许 clawback | 类型 `allow_clawback=true`；负数生成借项 | 负 delta 生成借项并需审批 |
| 9 | 不含税净额 | 条件 `tax_inclusive=false`；税继承 `customer_invoice` | 贷项税额由开票域产生 |
| 10 | 应计收货 / 结算发票 | 合同 `accrual_basis / settlement_basis`；快照双 basis | 收货未开票仍计提 |
| 11 | 应计频率解耦 | 合同 `accrual_frequency`，复用日历 | 按周计提、按月结算 |
| 12 | 应计不过总账 | `gl_batch_id` 预留；`posted` 仅台账 | 无凭证表 |
| 13 | 首期仅贷项 | 合同/结算 `settlement_method=credit_note` | 非贷项不可选 |

---

## 3. 实现方案

### 3.1 分层

```
meta/schemas/*.yaml          声明对象、字段、状态、动作、权限、视图、编号
meta/core/models_enums.py    新增枚举（只登记一次，YAML 引用枚举名）
meta/services/rebate_*.py    业务计算与编排（无状态、可单测）
meta/api/rebate_*.py         动作入口与查询（薄层）
meta/migrations/v432+        schema 由 YAML 生成；补枚举种子、菜单、权限、索引
cron/job                    应计计提、结算运行、到期作业
```

### 3.2 核心计算

```
V(period)  = Σ 合格事实行（按 accrual_basis / settlement_basis 取日期）
earned(V)  = tier_mode(V) × rate(rate_type, scale)
accrual    = earned(V[contract_start..t]) − Σ 已计提（按 accrual_frequency 切片）
settle     = earned(V[scope]) − Σ 已结算
delta      = settled_target − current_settled
round(x)   = ROUND(x, rounding_scale, rounding_mode)   # 复用 meta/core/rounding.py
```

- 业务量只读，不落流水；结算时冻结快照。
- 应计按 `accrual_frequency` 生成 `period` 编码；结算节奏由日历行决定。
- 行金额与单头差额用最大余数法分摊；派生金额不落列。

### 3.3 动作与副作用

| 对象 | 动作 | 类型 | 说明 |
|---|---|---|---|
| `rebate_contract` | `approve / release / lock / unlock / close / cancel / backdate` | business | `backdate` 仅未结算期间，需审批+审计 |
| `rebate_settlement` | `calculate / approve / post / reverse` | business | `post` 走 `doc_effect`，参照 `grir_accrual_run`；分录原语不落表 |
| `rebate_settlement_run` | `check / post / retry` | batch | 异步 `action_runtime`；检查运行不写业务表 |
| `rebate_accrual` | `post / reverse / cancel` | business | `posted` 仅计入余额台账 |

### 3.4 与既有资产接入

| 资产 | 接入方式 |
|---|---|
| `rate_type / rate_record / key_schema` | 只存 id；条件行不复制率与阶梯 |
| `customer_invoice` | 结算 → 贷项以 `fulfillment_doc_type/id` + `credit_invoice_id` 引用；税规则完全继承 |
| `doc_flow` | 不承载财务引用（数量流边界不变）；结算→贷项引用见上 |
| `adjustment` | 不参与主链路，仅历史/手工会计入口 |
| `grir_accrual_run` | 复用 `doc_effect` 与次期负数冲回模式，不新建凭证表 |
| 平台审批 | 首期字段级开关+阈值；P2 接审批矩阵 |

---

## 4. 文件级改动清单

| 类别 | 文件 | 内容 |
|---|---|---|
| 枚举 | `meta/core/models_enums.py` | 新增 `RebateDirection / AccrualFrequency / SettlementMethod / TierMode / AchievementMode / PartialMode / RebateSettlementType / RebateAccrualType / RebateContractStatus / RebateAccrualStatus / RebateSettlementStatus` |
| Schema | `meta/schemas/rebate_contract_type.yaml` | 配置对象、`default_*`、`allow_*`、审批阈值 |
| Schema | `meta/schemas/rebate_contract.yaml` | 主数据、状态机、`backdate`、编号、字段权限 |
| Schema | `meta/schemas/rebate_eligibility.yaml` | 资格、`key_schema` 引用、索引 |
| Schema | `meta/schemas/rebate_condition.yaml` | `role`、`rate_*` 引用、`tax_inclusive` |
| Schema | `meta/schemas/rebate_settlement_calendar.yaml` | 日历行、唯一约束、回填只读 |
| Schema | `meta/schemas/rebate_volume_snapshot.yaml` | 只读、汇率/双 basis、`detail_json` 审计 |
| Schema | `meta/schemas/rebate_accrual.yaml` | 台账、幂等键、`gl_batch_id`、状态 |
| Schema | `meta/schemas/rebate_settlement_run.yaml` | 过程对象、异步动作 |
| Schema | `meta/schemas/rebate_settlement.yaml` | 单据、审批、结算汇率、`doc_effect` |
| Schema | `meta/schemas/rebate_settlement_line.yaml` | 单据行、composition |
| 服务 | `meta/services/rebate_contract_service.py` | 合同版本、默认值下沉、`backdate` 校验 |
| 服务 | `meta/services/rebate_volume_service.py` | 事实聚合、退货符号、汇率、快照 |
| 服务 | `meta/services/rebate_accrual_service.py` | 周期/差额计提、冲回、幂等 |
| 服务 | `meta/services/rebate_settlement_service.py` | 部分/最终/差额计算、取整分摊、clawback |
| 服务 | `meta/services/rebate_settlement_run_service.py` | 挑单、锁、检查/正式运行、重试 |
| 动作 | `meta/services/rebate_actions.py` | 合同与结算动作处理器 |
| API | `meta/api/rebate_api.py` | 合同/日历/应计/结算/运行入口 |
| 迁移 | `meta/migrations/v432__rebate_domain.py` | 枚举种子、菜单、权限资源、必要索引 |
| 任务 | `meta/handlers/rebate_handlers.py` | 三个 `TaskHandler`：`rebate_accrual`（按 `accrual_frequency` 计提）、`rebate_settlement`（按 `execution_date` 挑日历行）、`rebate_expiry`（合同到期置 `expired`） |
| 任务 | `meta/server.py` | 在维护调度 handler 映射（`maintenance_scheduler.register_handler`）注册上述三个 handler 名 |
| 测试 | `meta/tests/service/test_rebate_*.py` | 见 §6 |

> 仓库不存在 `meta/jobs/` 目录；定时任务统一走 `meta/core/task_scheduler.py` + `meta/handlers/*_handlers.py`（样板见 `system_handlers.py` / `audit_handlers.py`），由 `meta/server.py` 注册。
> 迁移版本号以执行时最新版本为准（当前最新 `v431`），只新增不修改历史迁移。

---

## 5. 任务分解

> 优先级：P0 = M1 阻塞；P1 = M2 阻塞；P2 = M3 / 增强。依赖列只写强依赖。
> 验收一律给可执行判据，不以“代码已写”作为完成标准。

### W0 元数据与骨架

| ID | 任务 | 产物 | 依赖 | 验收 |
|---|---|---|---|---|
| RB-01 | 登记返利枚举 | `models_enums.py` | — | 枚举可被 YAML 加载器识别；无裸字符串 |
| RB-02 | 建 10 个 schema 骨架 | `meta/schemas/rebate_*.yaml` | RB-01 | schema lint 通过；中英文标签齐全 |
| RB-03 | 状态机与动作声明 | 合同/应计/日历/运行/结算 YAML | RB-02 | 动作可由元数据发现；状态迁移无代码 UPDATE |
| RB-04 | 菜单/权限/编号种子 | `v432__rebate_domain.py` | RB-02 | 菜单可见；编号取号成功；金额字段受权限 |

#### W0 任务卡（可直接执行）

**RB-01 枚举清单**（全部登记 `meta/core/models_enums.py`；YAML 只引用枚举名，不写裸字符串）

| 枚举 | 成员 |
|---|---|
| `RebateDirection` | customer / supplier |
| `SettlementBasis` | invoice_date / actual_ship_date / order_date / requested_ship_date |
| `AccrualBasis` | invoice_date / receipt_date / actual_ship_date / order_date |
| `AccrualFrequency` | day / week / month / quarter / year |
| `TierMode` | whole_band / progressive |
| `AchievementMode` | retrospective / incremental |
| `PartialMode` | cumulative / separate |
| `SettlementMethod` | credit_note |
| `RoundingMode` | half_up / half_even / down |
| `RebateContractStatus` | draft / approved / released / locked / closed / expired / cancelled |
| `RebateCalendarSettlementType` | delta_accrual / partial / final / delta |
| `RebateCalendarStatus` | open / settled / skipped / error |
| `RebateAccrualType` | periodic / delta / manual / initial |
| `RebateAccrualStatus` | pending / posted / reversed / cancelled |
| `RebateSettlementType` | partial / final / delta |
| `RebateSettlementStatus` | draft / calculated / approved / posted / closed / reversed / cancelled |
| `RebateRunStatus` | created / posted / failed |

> 已有通用枚举（`draft/active/inactive`、`include/exclude` 等）直接复用，不重复造名。

**RB-02 schema 顶层键契约**（样板：`grir_accrual_run.yaml`、`customer_invoice.yaml`）

| 键 | 用途 | 必填对象 |
|---|---|---|
| `id / name / table_name / description / display_name_field` | 基础标识 | 全部 10 个 |
| `semantics`（`category` + `bo_category`） | 对象分类，按 spec §2.1 逐行对齐 | 全部 |
| `deletion_policy` | 主数据 restrict、过账单据禁删 | 合同、结算单 |
| `audit` | 审计开关与字段 | 全部 |
| `numbering` | 编号规则 | 合同、结算单 |
| `fields` | 字段定义（枚举值引用枚举名） | 全部 |
| `field_policies` | 金额/费率/审批字段级权限 | 合同、结算单 |
| `states` + `transitions` + `rules` | 状态机与迁移，禁止代码直接 UPDATE | 合同、应计、日历、运行、结算 |
| `indexes` | 聚合与幂等索引 | 快照、应计、日历 |
| `relations` | composition（合同→资格/条件/日历、结算→行/快照）与 id 引用 | 合同、结算 |
| `ui_view_config` | list / form / detail 三态 | 全部 |
| `doc_effect` | 过账/冲回（分录原语，不落凭证表） | 结算 |
| `action_runtime` | 动作同步/异步声明 | 合同、结算、运行 |

**RB-03 状态机与动作**

- 合同：`draft → approved → released → locked → closed`，旁路 `expired / cancelled`；动作 `approve / release / lock / unlock / close / cancel / backdate`。
- 应计：`pending → posted → reversed`，旁路 `cancelled`；动作 `post / reverse / cancel`。
- 运行：`created → posted / failed`；动作 `check / post / retry`。
- 结算：`draft → calculated → approved → posted → closed`，旁路 `reversed / cancelled`；动作 `calculate / approve / post / reverse`。
- 日历：`open → settled`，旁路 `skipped / error`。

**RB-04 `v432__rebate_domain.py` 内容**

1. 表结构由 schema 生成器同步（`python -m meta.tools.sync_schema --generate`），迁移**不手写 DDL 字段**。
2. 菜单与 `permission_resource`：合同、日历、应计、结算、运行五个入口。
3. `number_range` 种子：合同、结算单各一条。
4. 幂等 + verify + rollback（只清种子，不动表结构）。

### W1 合同与配置（M1）

| ID | 任务 | 产物 | 依赖 | 验收 |
|---|---|---|---|---|
| RB-05 | 类型默认值下沉 | `rebate_contract_service.py` | RB-03 | 创建后改类型不影响已建合同 |
| RB-06 | 合同版本与状态流转 | 同上 | RB-05 | 变更生成新版本；旧版本只读；`released` 才可聚合；到期由 `rebate_expiry` handler 置 `expired` |
| RB-07 | `backdate` 动作 | `rebate_actions.py` | RB-06 | 仅未结期间可重算；已结期间返回业务错误 |
| RB-08 | 资格与条件维护 | 资格/条件服务或通用 CRUD | RB-06 | `key_schema` 引用校验；档位连续校验生效 |

### W2 业务量与应计（M1）

| ID | 任务 | 产物 | 依赖 | 验收 |
|---|---|---|---|---|
| RB-09 | 事实聚合（销售侧） | `rebate_volume_service.py` | RB-08 | 与手算一致；同一事实行只计一次 |
| RB-10 | 退货/贷项符号规则 | 同上 | RB-09 | `allow_negative_rebate=true` 时 V 下降；返利自身贷项被排除 |
| RB-11 | 多币种折算与留痕 | 同上 | RB-09 | 外币事实折合同币种；快照含 `exchange_rate / rate_date` |
| RB-12 | 快照冻结 | 同上 | RB-09 | 无快照不能结算；后续事实变化不影响快照 |
| RB-13 | 应计计提（周期/差额） | `rebate_accrual_service.py` | RB-12 | 按 `accrual_frequency` 切片；重跑不重复；差额正确 |
| RB-14 | 应计冲回与手工调整 | 同上 | RB-13 | 期末冲回余额归零；手工调整需原因与权限 |
| RB-15 | 计提任务 | `meta/handlers/rebate_handlers.py`（`rebate_accrual`） | RB-13 | 定时按合同频率生成，失败可重试；handler 在 `server.py` 已注册 |

### W3 结算与兑现（M2）

| ID | 任务 | 产物 | 依赖 | 验收 |
|---|---|---|---|---|
| RB-16 | 日历行生成与维护 | 日历服务/通用 CRUD | RB-06 | `(contract_id, seq)` 唯一；已结行不可改 |
| RB-17 | 结算运行（检查/正式） | `rebate_settlement_run_service.py` | RB-16 | 检查不写业务表；并发锁生效；逐行返回结果 |
| RB-18 | 部分结算两口径 | `rebate_settlement_service.py` | RB-17 | `cumulative / separate` 与 spec 用例一致 |
| RB-19 | 最终与差额结算 | 同上 | RB-18 | 最终先冲回应计；delta 引 final；负差额生成借项 |
| RB-20 | 取整与行分摊 | 同上 | RB-18 | 行合计=单头；复用 `rounding.py`；无尾差 |
| RB-21 | 审批阈值 | 结算动作 + YAML | RB-19 | 超阈值未审批不能 `post`；借项强制审批 |
| RB-22 | 过账/冲回 `doc_effect` | `rebate_actions.py` | RB-19 | 无凭证表；冲回走次期负数批次 |
| RB-23 | 贷项兑现与引用字段 | 结算服务 + 开票域 | RB-22 | 净额=贷项金额；`closed` 正确；`fulfillment_doc_type/id` + `credit_invoice_id` 非空（on-account 允许无来源单据）；失败可重试 |
| RB-24 | 结算任务与重试 | `meta/handlers/rebate_handlers.py`（`rebate_settlement`） | RB-17 | 按 `execution_date` 挑单；已结不重复；handler 在 `server.py` 已注册 |

### W4 采购侧与报表（M3）

| ID | 任务 | 产物 | 依赖 | 验收 |
|---|---|---|---|---|
| RB-25 | 采购两段口径 | `rebate_volume_service.py` | RB-11 | 收货计提、发票结算；双 basis 入快照 |
| RB-26 | 三张报表 | 视图/查询 | RB-19、RB-25 | 业务量/应计/结算可下钻；回放一致 |
| RB-27 | 性能压测与索引 | 索引 + 压测脚本 | RB-15、RB-24 | ✅ `meta/tests/performance/test_rebate_performance.py`：10 万行 P95 ≤ 5s；≥1,000 合同/小时 |

---

## 6. 测试矩阵

| 编号 | 场景 | 覆盖任务 |
|---|---|---|
| T-01 | 整单取档 + 全量回算：V=600 应得 12 | RB-09、RB-18 |
| T-02 | 逐档累进断点与末档开口 | RB-09、RB-18 |
| T-03 | 累计式/单独式部分结算 | RB-18 |
| T-04 | 最终结算冲回应计，余额归零 | RB-14、RB-19 |
| T-05 | 差额结算正/负，负值生成借项 | RB-19 |
| T-06 | 重跑幂等（应计/结算/运行） | RB-13、RB-17、RB-24 |
| T-07 | 退货负数冲减与关闭开关 | RB-10 |
| T-08 | 外币合同汇率留痕与跨币种贷项 | RB-11、RB-23 |
| T-09 | 按周计提、按月结算 | RB-13、RB-16 |
| T-10 | 审批阈值拦截、借项强制审批 | RB-21 |
| T-11 | `backdate` 仅未结期间 | RB-07 |
| T-12 | 采购收货计提、发票结算差异冲回 | RB-25 |
| T-13 | 聚合性能 10 万行 | RB-27 |
| T-14 | 税由贷项产生，返利域无税额列 | RB-23 |

运行：`python d:\filework\test.py --file meta/tests/service/test_rebate_settlement_service.py`

---

## 7. 执行顺序与检查点

```
W0(RB-01~04) → W1(RB-05~08) → W2(RB-09~15) → CP1 应计验收
→ W3(RB-16~24) → CP2 结算验收 → W4(RB-25~27) → CP3 采购与性能验收
```

- **CP1**：M1 用例全绿，快照/应计可回放，退货与取整生效。
- **CP2**：M2 用例全绿，审批/clawback/backdate/贷项全通。
- **CP3**：采购两段口径与三张报表通过，性能达标。
- 每个检查点输出：用例清单、失败项、口径偏差（若有）与回退点。

---

## 8. 风险与回退

| 风险 | 影响 | 缓解 |
|---|---|---|
| 平台 `doc_effect` 与 `grir_accrual_run` 细节不一致 | 过账/冲回实现返工 | RB-22 前先对齐 `grir_accrual_run` 契约；以契约为准 |
| 事实表索引不足导致性能不达标 | M1 验收失败 | RB-09 先落 `(partner_id, fact_date, status)`、`(contract_id, period)` 索引 |
| 审批阈值与平台权限模型冲突 | M2 延期 | 首期只用字段级开关+阈值，P2 再接矩阵 |
| 采购侧事实源口径反复 | M3 延期 | 字段与快照先预留，默认客户侧；M3 只切开关 |
| 返利贷项逆流业务量 | 金额虚高 | 聚合强制排除返利生成单据（红 line 7），T-07 覆盖 |

回退策略：按里程碑开关（`rebate_enabled` 配置）整体停用；已生成结算单不回滚，走 `reverse` + delta。

---

## 9. W5 实现方案（P2：审批矩阵 / 多币种折算 / 含税口径 / 兑现形态 / 应计过账 / 独立应计日历）

> 依据：头部产品对标默认值（D365 / Salesforce / NetSuite / PeopleSoft / 金蝶）+ spec §10 已确认口径。
> 执行顺序：**F-3 审批 → F-4 折算 → F-5 含税 → F-2 兑现**（后两项复用结算单字段与分摊逻辑，先稳定审批与金额口径）。

### 9.1 F-3 多级审批矩阵（TBD-5）

| 项 | 实现 |
|---|---|
| 唯一规则源 | `approval_policies / approval_policy_conditions / approval_policy_steps`；`rebate_settlement.yaml` 增 `approval:` 顶层声明（table=`rebate_settlements`、amount_fields=`[gross_amount, net_amount]`、decision_actions=`rebate_settlement.approve/reject`） |
| 迁移种子 | `v433`：`RB_SETTLEMENT_APPROVAL` 策略（scope_bo=`rebate_settlement`，trigger=`submit`），两步：`role:sales_manager`（any）→ `role:finance_manager`（any）；金额分三档（≥0 / ≥50,000 / ≥500,000）；审批权限码 `rebate_settlement:approve/reject` |
| 结算单字段 | 新增 `approval_status`（not_required/pending/approved/rejected）、`approval_policy_code`、`approval_snapshot`（JSON 文本） |
| 计算时 | `calculate()` 调 `DocumentApprovalResolver.resolve('rebate_settlement', id)`；命中策略 → `approval_status='pending'`；未命中 → `not_required`；写入策略码与快照 |
| 过账守卫 | `post()` 校验：`approval_status in (approved, not_required)`；旧数据沿用 `approval_required` 兜底 |
| 直通 | 提交人具备策略首步审批角色时（`approval_policies` 命中角色），计算即置 `approved`（沿用平台 `resolve` 结果，不新增引擎） |
| 驳回 | 新增 `rebate_settlement.reject` 动作：置 `rejected`，允许修改后重新 `calculate`（保留任务审计） |
| 类型字段 | `rebate_contract_type.approval_required/approval_threshold` 降级为**未配置策略时**的兼容兜底，不再作为首选真源 |

验收：配置策略后超 5 万触发两级；审批通过前 post 被拒；驳回后可重提；未配置策略时行为与现状一致。

### 9.2 F-4 多币种折算时点（TBD-2）

| 项 | 实现 |
|---|---|
| 枚举 | `RebateConversionDateType`：`document_date`（默认）/`posting_date`/`settlement_date`/`fixed` |
| 字段 | `rebate_contract` / `rebate_contract_type` 增 `conversion_date_type`、`fixed_rate`；合同创建时从类型下沉 |
| 取数 | 聚合时按合同时点取事实行 `exchange_rate`（document/posting），`settlement_date` 取结算日 `currency_rate`（corporate→spot→最近前一日），`fixed` 用 `fixed_rate`；全部缺失 → `MISSING_EXCHANGE_RATE` |
| 落库 | 快照写 `exchange_rate / rate_date / rate_source`；结算单写 `settlement_rate / rate_date`（结算币种≠合同币种时必填） |
| 不变量 | 绝不默认 1；贷项金额用结算币种，GL 口径用合同币种；汇率+日期+来源进快照 |

验收：外币合同按三种时点分别取到不同汇率；缺汇率报错不静默按 1；跨币种结算单落 `settlement_rate`。

### 9.3 F-5 含税口径（TBD-9）

| 项 | 实现 |
|---|---|
| 事实查询 | 聚合 SQL 增 `tax_amount`、`tax_rate_percent`、`tax_code_id`（行级），快照 `detail_json` 保留税信息 |
| 基数 | `is_tax_inclusive=true` 用 `gross_amount`，否则 `net_amount`（现状）；逐行判定，不跨行混用 |
| 结算单 | 恒输出 `net_amount / tax_amount / gross_amount` 三元组；新增 `tax_amount` 列；行级 `half_up` 拆分，尾差落最后一行 |
| 税码 | 优先级：原发票行 `tax_code_id` → 合同默认 → 手工；结算行写 `tax_code_id/tax_rate_percent/tax_source` |
| 红冲 | 按原分摊负数对称，税额随行取负 |

验收：含税合同结算出 net=100/tax=13/gross=113；尾差归零；贷项沿用原发票税率。

### 9.4 F-2 兑现形态扩展（TBD-13）

| 项 | 实现 |
|---|---|
| 枚举 | `SettlementMethod` 扩为 `credit_note / ap_offset / cash`；`free_goods` 不进 P2 |
| 方向约束 | 客户：credit_note / ap_offset / cash；供应商：credit_note / ap_offset / cash（冲应付/收款），校验 `direction` |
| 适配器 | `meta/services/rebate_fulfillment.py`：按 method 注册 `issue(settlement_row) -> {doc_type, doc_id}`；credit_note 复用开票域，ap_offset 生成冲应付引用，cash 生成付款引用（引用即可，不重复造单据） |
| 字段 | 结算单增 `fulfillment_doc_type / fulfillment_doc_id`；保留 `credit_invoice_id` 兼容 |
| 接线 | `rebate_actions._settlement_service()` 注入真实 credit issuer；生产默认 credit_note，其余按结算方式选择适配器；失败可重试、不回滚已过账分录 |

验收：三种方式各生成正确引用；供应商方向不允许退款类组合；credit issuer 在生产构造中真正注入（`credit_invoice_id` 非空）。

### 9.5 F-1 应计过账总账（TBD-12）

| 项 | 实现 |
|---|---|
| 口径 | 应计 `post` 生成总账批次（沿用 GR/IR 暂估原语：分录原语不落凭证表），次期自动负数冲回；`rebate_accrual.gl_batch_id` 回写批次号 |
| 科目映射 | `control_parameter`：`rebate_accrual_expense_account_id`（借：返利费用/收入抵减）、`rebate_accrual_payable_account_id`（贷：预提返利）；可按 org / 合同类型覆盖 |
| 开关 | `finance_rebate_posting_enabled`（默认 false）；未配置科目时 `post` 仍只落台账并告警，不阻断 |
| 分录 | 借 `gross_amount`（或 `net_amount`，按含税口径）→ 贷同额；币种取合同币种，跨币种用快照汇率 |
| 冲回 | 次期首个应计批次自动生成 `accrual_type=reversal` 负数分录，`reversal_of_accrual_id` 指向原批次，借贷同时取负 |
| 幂等 | `gl_batch_id` 非空不重复生成；重跑复用批次 |
| 依赖 | 财务定科目与凭证规则；财务 Phase 0 事件契约落地后可改为登记 `accounting_event`，本期按 GR/IR 原语 |

验收：配置科目后应计批次借贷平衡；次期冲回净额为零；缺科目时报 `REBATE_GL_ACCOUNT_MISSING` 且不阻断台账；重跑不重复批次。

### 9.6 F-6 独立应计日历（TBD-11）

| 项 | 实现 |
|---|---|
| 新对象 | `rebate_accrual_calendar`（表 `rebate_accrual_calendars`）：`contract_id / period_code / period_start / period_end / execution_date / status(open/accrued/skipped/error) / accrual_id / contract_version`；唯一 `(contract_id, period_code)` |
| 频率 | 合同 `accrual_frequency`（day/week/month/quarter/year）；`period_code` 编码 `2026-M01 / 2026-W05 / 2026-Q1 / 2026`；月频 `period_start/end` 为自然月 |
| 生成 | 合同 `release` 时按有效期生成；`backdate` 只重算未结（open）期间；手工补行动作 `rebate_accrual_calendar.regenerate` |
| 挑单 | `rebate_accrual` 任务改为按日历行 `execution_date` 挑单，应计期间取行 `period_start/end`；结算日历 `rebate_settlement_calendar` 不受影响 |
| 解耦 | 应计与结算各自独立日历；合同 `accrual_frequency` 与结算日历频率可不同 |
| 状态 | 应计成功后行置 `accrued` 并回写 `accrual_id`；无业务量置 `skipped`；失败 `error` 可重试 |
| 兼容 | 存量合同无日历行 → 首跑按频率补生成；`accrual_frequency` 缺省 `month` 维持现状 |

验收：周频合同一个月生成 4–5 行且按月结算不受影响；`(contract_id, period_code)` 唯一；backdate 不重算已结期间；任务按 `execution_date` 只跑当日行。

### 9.7 迁移与测试

| 迁移 | 内容 |
|---|---|
| `v435` | 结算单审批字段 + `approval` 元数据种子 + 审批策略/步骤/权限码 |
| `v436` | 合同/类型 `conversion_date_type`、`fixed_rate`、`tax_code_id`；业务量快照 `rate_source`；结算单 `tax_amount/fulfillment_*`；结算行 `tax_amount/tax_code_id/tax_rate_percent/tax_source`；枚举种子 |
| `v437+` | 应计日历表、`reversal_of_accrual_id`、科目参数种子、`(contract_id, period_code)` 唯一索引（版本号以执行时最新为准，当前最新 `v436`） |

测试（新增/扩展）：
- `test_rebate_settlement_service.py`：审批命中/直通/驳回重提、含税三元组、跨币种 settlement_rate、三种兑现方式。
- `test_rebate_volume_service.py`：三种折算时点、缺汇率报错、含税基数。
- `test_rebate_accrual_service.py`：应计日历周/月频、批次借贷平衡、次期冲回、科目缺失降级、唯一约束、backdate 只重算 open。
- 运行：`python d:\filework\test.py --file meta/tests/service/test_rebate_settlement_service.py`（其余同法）。