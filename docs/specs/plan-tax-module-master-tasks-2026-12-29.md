# 税务模块 + 计税引擎统一实施主清单（去重合并版）

> 版本：v1.0（2026-12-29）
> 状态：**方案 / 任务定稿；Wave 0 关闸后按波次进入实施**
> 来源合并（编号映射见 §4）：
> - [spec-tax-module-detailed-design-2026-12-29.md](spec-tax-module-detailed-design-2026-12-29.md)（v0.3，设计基线 + §10 MD-R + §11 决策冻结）
> - [spec-tax-calculation-engine-2026-12-29.md](spec-tax-calculation-engine-2026-12-29.md)（v0.3，引擎细化，EC-01…EC-12）
> - [plan-tax-module-implementation-2026-12-29.md](plan-tax-module-implementation-2026-12-29.md)（W0 / M0–M4，T0/T1/T2 验收）
> - [plan-tax-module-metadata-driven-2026-12-29.md](plan-tax-module-metadata-driven-2026-12-29.md)（v0.3，T-M0…T-M4，DM-1…DM-5 已确认）
> - [research-tax-calculation-engines-2026-12-29.md](research-tax-calculation-engines-2026-12-29.md)（研究输入，无任务）

---

## 0. 主线与并行策略

两条主线在 Wave 2 的 `tax_determination.py` / `tax_calculation.py` / `tax_config_loader.py` 交汇：

- **主线 A（配置与数据底座）**：元数据对象 → 守卫 → 权限/菜单/种子 → 事实行/期间/投影 → 单据接入 → 验收。对应 Wave 1 + Wave 3 的数据侧。
- **主线 B（计税引擎）**：DTO/纯函数 → 确定管线 → 税务计算（舍入/聚合/守恒）→ trace/模拟器/快照/路由。对应 Wave 2 + Wave 3 的引擎侧。

**已关闭的收口项（2026-12-29）**：RC-01…RC-11 冻结 → 详细设计 §11.1；DM-1…DM-5 确认 → §11.2 / 元数据方案 §6；A-1…A-7 裁决 → 详细设计 §11.3 / 引擎 spec §14；MD-R1…MD-R8 合入 → 详细设计 §10；W0-1 文档合并（本文件）。

---

## 1. Wave 0 — 前置门禁（必须先关闸，其余 Wave 才能接生产路径）

| 主编号 | 任务 | 来源 | 落点 / 现状 | 验收 |
|---|---|---|---|---|
| **MT-W0-01** | 方案冻结：RC/DM/A/MD-R 合入三份文档 + 主清单 | W0-1、T-M0-0、v0.3 系列 | 本文件 + 三份 v0.3 文档 | `gen_specs_index.py --check`；文档版本均为 v0.3 / v1.0 |
| **MT-W0-02** | G1-a：金额层 `compute_document_tax`（整单口径） | G1、EC-03、spec amount §4.2.x | **缺失**：`meta/core/amount_kernel.py` 无此函数 | 单测覆盖 line/tax_group/document、含税/不含税、负金额；与引擎 E4 联调用例通过 |
| **MT-W0-03** | G1-b：`meta/core/pricing_snapshot.py`（build / validate / replay / diff，schema `pricing-snapshot.v1`） | G1、EC-03、EC-08、A-3 | **缺失**：文件不存在 | 快照字段/哈希稳定；回放不查主数据；附加键规则按 A-3（只允许 `tax.ext`，不新增顶层键） |
| **MT-W0-04** | G1-c：`tax_codes.tax_rounding_level` additive 列（YAML + 四件套 + DDL/seed/迁移 + 枚举/一致性测试） | G1、M1-2、T-M1-7、A-2 | **缺失**：`meta/schemas/tax_code.yaml` 仅有 `rounding` | `metadata_gate` 18 步通过；`sync_schema` sqlite+pg 一致；控制参数 `AMOUNT_TAX_ROUNDING_LEVEL` 优先级按 §1.4 |
| **MT-W0-05** | G2/G3 核对：业务日期字段（RC-01 链实际列）与 org→party 映射；写回详细设计 §8.3 Q-01 与字段名 | W0-2 | 待核对（`customer_invoice` 已有 `invoice_date/posting_date`；`vendor_invoice` 与 org→party 待查） | 结论写入详细设计并标注字段/表；无则列 G3 缺口任务 |
| **MT-W0-06** | 契约确认：`rounding.none/round→half_up` 语义、`_inclusive_amounts` v1/v2 开关、`allocate` 口径以文档形式与金额层负责人核对签字 | A-1、A-2、EC-03 | 已核实代码；待金额层确认（属沟通项，不改代码） | 核对记录写入引擎 spec §2.6 或变更记录 |

**关闸标准**：MT-W0-02/03/04 合并进 main 且 `python d:\filework\test.py` 相关单测通过；MT-W0-05 结论落档。关闸前 Wave 2/3 允许开发纯函数与单测，**禁止**切 `tax.determination.mode != legacy`。

---

## 2. Wave 1 — 元数据与主数据配置（主线 A）

| 主编号 | 任务 | 来源（去重） | 落点 | 验收 |
|---|---|---|---|---|
| **MT-1-01** | 7 个新主数据 schema：`tax_regime`、`tax_jurisdiction`、`tax_status`、`tax_rule`、`tax_condition_set`、`tax_condition_lines`、`tax_exemption`（含 8 个枚举三处同步、MD-R1/MD-R3/MD-R7） | M1-1、T-M0-1、T-M1-1…T-M1-6、DM-2、DM-4 | `meta/schemas/tax_*.yaml`；`meta/scripts/migrate_enums.py` | `schema_lint`、枚举一致性测试、`metadata_gate` |
| **MT-1-02** | 既有 schema additive：`tax_code`（`regime_id/jurisdiction_id/tax_status_id/reporting_code` + W0-04 的 `rounding_level`）、`tax_classification.default_tax_code_id`（四件套 + `change_fields` 评估） | M1-2、T-M1-7、T-M1-8、T-M0-2、MD-R8 | `meta/schemas/tax_code.yaml`、`tax_classification.yaml` | `validate_ui_view_config`、`schema_lint`、`masterdata_lint` |
| **MT-1-03** | 守卫扩展：`validate_tax_regime/jurisdiction/status/rule/condition_line/exemption/classification_write` + `tax_code_write` 增补；拦截器注册（含 DM-2 `value_json` C4 校验、DM-4 主维度恰好一个） | M1-4、DM-2、DM-4、MD-R2 | `meta/services/tax_guard_service.py`、`tax_guard_interceptor.py` | 每条守卫正反用例单测；`metadata_gate` 守卫声明检查 |
| **MT-1-04** | 权限/菜单/种子：双段式权限（MD-R5）、两组菜单（DM-3）、4 条税状态词表、6 个控制参数（含 `tax.determination.mode`）、菜单迁移可重放 | M1-5、T-M4-1、T-M4-2、T-M4-3、DM-3、MD-R5、RC-10 | 迁移文件、`meta/scripts/init_menu_permissions.py` | 权限三处闭合（MG-04）；种子 `SEED_MANIFEST`（MG-03）；`masterdata_meta_gate --strict` |
| **MT-1-05** | 主数据登记与确认：`masterdata_classification.yaml` 登记新对象（reference/finance/tenant 等）；`masterdata_registry --generate`；`masterdata_confirmations` 逐项登记不逾期 | T-M1-9、DM-5、MD-R7 | `meta/config/masterdata_classification.yaml`、`meta/generated/masterdata_registry.json` | MG-01…MG-08 全通过；`masterdata_confirmations --check --strict-overdue` |
| **MT-1-06** | 生成物与门禁刷新：`sync_schema`（sqlite+pg）、`generated_schema.sql`、`state_codes.py`、`state_field_matrix.yaml`、`capability_matrix`、`rule_catalog`、`rule_execution_matrix`、`tenant_tables_generated.py`、`layering_baseline.json`（layers+domains 两段） | M1-3、T-M2-4、T-M4-4 | 生成物（禁止手改） | `metadata_gate` 18 步全通过；`rule_model_audit --strict` |

---

## 3. Wave 2 / 3 / 4 — 引擎核心、服务集成、验收

### 3.1 Wave 2 — 引擎核心（纯函数，L0；可与 Wave 1 并行）

| 主编号 | 任务 | 来源 | 落点 | 验收 |
|---|---|---|---|---|
| **MT-2-01** | 因子 provider（`extension_provider` 事实 + 命名对齐）与条件集求值（复用 `rule_predicate` 算子，只做 all/any 组合与严格模式） | M0-1、M2-1、T-M3-1、T-M3-2、EC-06、RC-06 | `meta/core/tax_factors.py`、`tax_condition_eval.py` | 运算符/空集/非法值/严格模式单测；fact catalog 检查 |
| **MT-2-02** | 引擎 DTO 与算术编排：`TaxLineCalcInput/TaxCalcParams/TaxResultLine`、E0–E6（委托金额层；含税 v1/v2、8 舍入模式、`line/tax_group/document`、守恒不变量） | EC-01、EC-02、M0-2（计算部分） | `meta/core/tax_types.py`、`tax_calculation.py` | 引擎 spec §11 样例 1–15 + 性质测试；grep 断言无自写 `quantize/round`；依赖 W0-02/03/04 或测试桩 |
| **MT-2-03** | 确定管线：步骤 0–9（业务日期 RC-01、税制/辖区、`applicability → 豁免 → registration → status → rate`、`evaluate_stage`、手工覆盖矩阵、缺省/短路、`no_regime`） | M0-2、M2-2、M2-4、M2-5、M2-6、EC-05、A-7 | `meta/core/tax_determination.py`、`meta/core/tax_registration.py` | 每步骤/边界/tie-break/豁免与应用性同时命中单测；纯函数断言（无 IO、无系统时钟） |
| **MT-2-04** | 配置快照加载器：`TaxConfigBundle`（批量查询、索引、排序、`bundle_hash`、缓存键、租户谓词） | M0-3、M2-3、EC-04 | `meta/services/tax/tax_config_loader.py` | N+1 查询计数断言；bundle 稳定性；缓存不跨生效日 |
| **MT-2-05** | 纯函数测试集：规则/豁免/登记/基数/聚合/golden | M2-7、M0-8（core 部分）、EC-12 | `meta/tests/unit/tax/...` | 按 `python d:\filework\test.py --single <path>` 通过 |

### 3.2 Wave 3 — 服务、集成、治理

| 主编号 | 任务 | 来源 | 落点 | 验收 |
|---|---|---|---|---|
| **MT-3-01** | 轨迹：表 `tax_determination_trace`（`trace_json`/`trace_mode`/`trace_hash`）+ trace 服务（summary/full、1 MiB 降级、脱敏、`rule_trace` 信封 + `steps` 载荷） | M3-1（trace）、T-M2-3、T-M3-4、EC-07、A-6、MD-R6 | schema + `meta/services/tax/trace_service.py` | 序列化/脱敏/只追加/降级 warning 测试；`validate_ui_view_config` |
| **MT-3-02** | 确定服务与快照：装配→确定→计算→`pricing-snapshot.v1.tax`、`tax.determination.mode` 分流、`tax_settings.py` 集中参数、期间归属 RC-09 | M0-4、M0-7、EC-08、RC-07/08/09、A-3 | `meta/services/tax/tax_determination_service.py`、`tax_settings.py` | legacy 零变化；新路径与模拟器同源一致；快照/哈希测试 |
| **MT-3-03** | 旧路径委托：`pricing_determination_service._resolve_tax_for_line` 按 mode 分流 + dual-run 差异告警（不改主结果） | M0-5、EC-08 | `meta/services/pricing_determination_service.py` | 旧路径等价回归；dual-run warning 断言 |
| **MT-3-04** | 模拟器：`POST /api/v1/tax/simulate`（单行 `TaxContext`、零写入、`as_of`、`limitations[]`、权限 `tax_determination:simulate`） | M0-6、EC-09、T-M3-5、A-5、MD-R5 | `meta/api/tax_api.py`、`meta/services/tax/tax_simulator_service.py` | 同源一致性、零写入（各表计数不变）、权限/契约测试 |
| **MT-3-05** | 规则轻治理（DM-1=A 补丁）：变更审计（before/after）+ 生效前新旧规则 diff 试算 + 只读 `tax_rule_projection` 预留；不登记 `RULE_TARGETS`/`rule_change_reports.json` | T-M3-6、EC-10 | `meta/services/tax/tax_rule_change_service.py`、`.rule_ids_snapshot.json` | diff 试算单测；审计只追加；`rule_ids` 快照再生 |
| **MT-3-06** | 事实/期间/投影：`tax_transaction_line`、`tax_reporting_period` schema（状态机/转换/`state_field_policies`）；`resolve_reporting_period`；`source_key`（RC-06）；issue upsert vs final/locked 仅追加（RC-05） | M3-1、M3-2、M3-3、T-M2-1、T-M2-2、T-M2-4、MD-R4 | schema 3 个 + `tax_period_service.py`、`tax_projection_service.py` | 状态转换/权限；幂等投影/红冲/锁期拒写/迟到归期测试 |
| **MT-3-07** | 单据接入：`customer_invoice`/`vendor_invoice` 同事务内「确定→快照→投影→条件 trace」；`mode=rules` 才启用 | M3-4 | `customer_invoice_service.py`、`vendor_invoice_service.py`（mixin） | 集成测试；失败整体回滚；旧模式无副作用 |
| **MT-3-08** | 查询与调整 API：事实行列表/明细/手工调整、期间动作端点、`GET /api/v1/tax/traces`（权限 `tax_determination_trace:read`、`tax_transaction_line:read/adjust`）；`TaxDeterminationDecision` 登记 `rule_type_registry`/`rule_action_matrix` | M3-5、T-M3-3、A-5、MD-R5 | `meta/api/tax_api.py`、`rule_type_registry.py`、`rule_decisions.py` | 权限/租户/分页/只读测试；规则模型检查 |
| **MT-3-09** | P2 预留（不接线、不建表）：provider 协议 `tax_provider.py`（P2 建表 `tax_engine_routes`、6 个 P2 schema 与守卫属 M4） | EC-11、M4-1、M4-2 | `meta/core/tax_provider.py`（占位） | import 通过；不产生未使用 schema；P2 任务保持 Wave 4 之外待排队 |

### 3.3 Wave 4 — 验收与最终门禁

| 主编号 | 任务 | 来源 | 验收 |
|---|---|---|---|
| **MT-4-01** | 集成测试全集：规则/豁免/登记、幂等投影、红冲、锁期、迟到、权限与租户、模拟器零写入、快照回放 | M2-7、M3-6、T1-01…T1-12 | `python d:\filework\test.py --file <spec>` 全绿；`--all` 后再 `--failed` 确认 |
| **MT-4-02** | 最终门禁刷新：`metadata_gate` 18 步、`rule_model_audit --strict`、生成物与 INDEX | T-M4-4、T-M0-0 | 全部退出码 0；生成物无漂移 |
| **MT-4-03** | 验收映射：T0-01…T0-07（core 原语 + 快照回放）、T1-01…T1-12（service/集成）、T2-01/T2-02（P2） | 实施计划 §7 | 逐项证据（测试文件/命令/结果）归档 |
| **MT-4-04** | P2 启动（另排期）：6 个 P2 schema + 守卫（W1–W4）、WHT/回收/外部路由/报表运行 | M4-1、M4-2 | 不在本期 T1 出口条件内 |

---

## 4. 编号映射（旧 → 新，防重复/漏项）

| 旧编号体系 | 新主编号归并位置 |
|---|---|
| W0-1、T-M0-0 | MT-W0-01（已完成的文档冻结） |
| W0-2 | MT-W0-05（待核对） |
| G1（EC-03） | MT-W0-02 / 03 / 04 |
| EC-01、EC-02 | MT-2-02 |
| EC-04 | MT-2-04 |
| EC-05、EC-06 / M2-1…M2-6 | MT-2-03、MT-2-01 |
| EC-07 | MT-3-01 |
| EC-08 | MT-3-02（含 M0-4/M0-7） |
| EC-09 | MT-3-04 |
| EC-10 | MT-3-05 |
| EC-11 | MT-3-09 |
| EC-12 | MT-2-05、MT-4-01 |
| M0-1…M0-8 | MT-2-01（M0-1）、MT-2-02/03（M0-2）、MT-2-04（M0-3）、MT-3-02（M0-4/07）、MT-3-03（M0-5）、MT-3-04（M0-6）、MT-2-05（M0-8 core） |
| M1-1…M1-6 | MT-1-01…MT-1-06 |
| M2-1…M2-7 | MT-2-01（M2-1）、MT-2-03（M2-2/04/05/06）、MT-2-04（M2-3）、MT-2-05/MT-4-01（M2-7） |
| M3-1…M3-6 | MT-3-01/06/02（M3-1 分拆）、MT-3-06（M3-2/03）、MT-3-07（M3-4）、MT-3-08（M3-5）、MT-4-01（M3-6） |
| M4-1、M4-2 | MT-4-04（P2 另排期） |
| T-M0-0…T-M0-2 | MT-W0-01（T-M0-0）、MT-1-01/02 |
| T-M1-1…T-M1-9 | MT-1-01/02/05 |
| T-M2-1…T-M2-4 | MT-3-06（1/2/4）、MT-3-01（3） |
| T-M3-1…T-M3-6 | MT-2-01（1/2）、MT-3-08（3）、MT-3-01（4）、MT-3-04（5）、MT-3-05（6） |
| T-M4-1…T-M4-4 | MT-1-04（1/2/3）、MT-1-06/MT-4-02（4） |

---

## 5. 出口与风险

- **Wave 0 出口**：G1 三项（`compute_document_tax`、`pricing_snapshot.py`、`tax_codes.tax_rounding_level`）+ G2/G3 核对完成 → 解锁 Wave 2/3 接生产路径。
- **Wave 1 出口**：新 schema/守卫/权限菜单/种子/确认项/生成物全部通过 `metadata_gate`。
- **Wave 2 出口**：引擎纯函数与 golden/守恒/确定单测通过（可用测试桩，不依赖 DB）。
- **Wave 3 出口**：单据链路（含税/免税/红冲/锁期/模拟器）集成测试通过且 legacy 行为零变化。
- **已知风险**：① G1 由金额层实现，排期不在本清单控制内（阻塞 Wave 2→3 的接线）；② 平台规则模型审计（`rule_model_audit --strict`）对新 schema `semantics`/`value_help` 强约束，Wave 1 需预留修改轮次；③ 权限双段式（MD-R5）与旧文档名不同，实现时只以详细设计 §10.1 为准。

> 变更记录：v1.0（2026-12-29）首版：合并 W0/M0–M4、T-M0–T-M4、EC-01…EC-12，去重为 MT-W0/1/2/3/4 编号并附映射；记录 4 项收口完成状态与 G1 核实结果。
