# HCM B5 福利：单一事实 + 元数据驱动审视

> v1.0 · 2026-12-12 · 性质：**决策建议（B5 落码前的 SSOT / 元数据审视 D1–D15；不改 B5 P0 范围）**
> 状态：待评审（结论已可直接落码，见 [任务分解](tasks-hcm-benefits-b5-2026-12-12.md)）
> 上游：
> - [B5 福利实现规格](spec-hcm-benefits-b5-2026-12-12.md)（v0.1，13 表 / 5 服务 / C1–C16）
> - [其他头部福利产品深研](research-other-benefits-vendors-2026-12-12.md)（I1–I8 增量）
> - [B1 薪酬决策记录](decision-hcm-payroll-rule-model-2026-12-12.md)（方法论模板 D1–D9）
> - [Workday Benefits 深研](research-workday-benefits-2026-12-12.md) §10.4（D1–D8 定案）
> 边界：只审视 B5 自身建模与落码口径；不重新讨论「福利 vs 薪资」边界（B1 已定），不改 B1 报文契约。
> 结论：**13 表骨架不改 + Q1/Q2 各增 1 处（14 表）**。落码前必须修 **6 处单一事实冲突（S1–S6）** 与 **7 处元数据缺口（M1–M7）**；**5 项范围决策（Q1–Q5）已拍板 2026-12-12：A/A/A/B/A**（详见 §5）。

---

## 0. 决策总表

| # | 议题 | 裁定 | 影响面 | 可逆性 |
|---|---|---|---|---|
| D1 | 工资项引用是否双轨（枚举 + FK 双列） | **单轨**：只留 `benefit_plan.contribution_item_code`；删 `employee_payroll_item_id` / `employer_payroll_item_id` | 表结构 | 高 |
| D2 | 金额四层是否收敛 | 结构不改，**声明单向派生**（规则 → 快照 → 实缴 → 薪资镜像），计算只允许 `compute_amounts` | 契约 | 高 |
| D3 | 取整枚举是否新建 | **复用既有 `rounding_mode`**，不新增 `benefit_rounding_mode` | 枚举 | 高 |
| D4 | `source_type` 是否要重建表 | **不要**。该列无 CHECK，只需改 YAML 描述 + 代码常量 | 迁移工作量 | 高 |
| D5 | `item_code` 列级 CHECK 是否要重建表 | **要**。13 值 CHECK 必须整表重建为 17 值（照 v542 范式） | 迁移风险 | 中 |
| D6 | 新枚举组命名 | 一律 `benefit_` 前缀；`calc_method` / `coverage_basis` / `coverage_target` 三个裸名**必须改名** | 枚举 | 高 |
| D7 | 薪资关系是否双键 | 保留 `payroll_profile_id` FK（冻结口径），但解析只经单点函数 | 服务 | 高 |
| D8 | 等待期与司龄是否重复 | 分工固定：等待期只算「起保日」，`SERVICE_YEARS` 只做资格判据 | 语义 | 高 |
| D9 | 一人一组是否落 DB 约束 | **不落**（SQLite 跨行区间约束不可声明）；唯一判定入口 `resolve_group()` | 服务 | 高 |
| D10 | 税前判定源 | `payroll_items.is_pre_tax` 为唯一判定；`BENEFIT_EE_PRE_TAX` 只是标签，二者必须一致（断言） | 契约 | 高 |
| D11 | 枚举组数量口径 | spec §11.2「5 类」**错**；实为 **16 组**，逐组登记 | 文档 | 高 |
| D12 | `display_name_field: code` 统一约定 | 对参保/缴费/家属三对象**不成立**（无 `code` 列），须逐对象指定 | 元数据 | 高 |
| D13 | 贡献状态是否走状态机 | **走**：`PENDING → POSTED`、`PENDING/POSTED → VOID` 落 `transitions` | 元数据 | 高 |
| D14 | 菜单形态 | 6 个配置对象 `skip_auto_menu`；参保 / 缴费独立菜单；工作台入口由迁移落库 | 前端入口 | 高 |
| D15 | plan year / coverage tier / 扣款起止期 / `legal_entity_id` | **已拍板 Q1=A / Q2=A / Q3=A / Q4=B**：建 `benefit_plan_years`（表数 13→14）；`enrollments` 增 `coverage_tier` 与两个扣款期字段；**不加** `enrollments.legal_entity_id` | 范围 | 中 |

---

## 1. 审视方法

**三档判定**：

| 档 | 含义 | 处理 |
|---|---|---|
| **不改** | 现有设计已符合 SSOT / 元数据驱动，或过度设计成本更高 | 只写理由，不动 |
| **需改（P0）** | 同一事实存在两个可写源、枚举重复、元数据缺三态、守卫必失败 | **落码前必须修**，否则返工代价高 |
| **待拍板** | 属范围决策（表数/字段位），不是对错问题 | 一次问清，避免边写边改 |

**检查清单**（每条都已在 B5 上跑过）：

1. 同一事实是否只有一个可写源？（§2 S1–S10）
2. 枚举组是否与既有枚举撞名 / 重复？是否都在 YAML 声明并被迁移登记？（§2 S3/S6、§3 M1）
3. 状态是否只经 `transitions` + `apply_state`，无服务直写？（§3 M4）
4. 每个 BO 是否 `list` / `form` / `detail` 三态齐备，`display_name_field` 是否真实存在？（§3 M2/M3）
5. 权限码是否单段 `{bo}:{action}`，PII 是否复用既有 reveal 权限？（§3 M6）
6. 分层 `prefix_registry` + 域 `D10` 的 `module_patterns` / `schema_patterns` 是否覆盖新前缀？（§3 M7）

**证据口径**：以 `meta/schemas/*.yaml` + `meta/schemas/generated_schema.sql` + `meta/services/*.py` 为准，**不以 spec 自述为准**。本次已发现 spec 与代码不符 2 处（S4 / S5），均属"规格写了、代码没有"或"规格低估了迁移代价"。

---

## 2. 单一事实（SSOT）审视

| # | 级别 | 事实 | 现状（证据） | 裁定 |
|---|---|---|---|---|
| S1 | **P0** | 计划用哪个工资项 | spec §2.3 同时给 `contribution_item_code`（内部项枚举）与 `employee_payroll_item_id` / `employer_payroll_item_id`（FK `payroll_items`）；C9 又规定「计划用 `contribution_item_code` 选用其一」 | **删两个 FK 列**。外码是 `payroll_items` 的职责（B1 S7），福利侧只声明内部项；P2 若需「按计划级外码映射」再加 FK，届时也必须是唯一源 |
| S2 | P0 | 金额 | 四层：`benefit_rates`（规则）→ `benefit_enrollments.employee_contribution`（标准期金额）→ `benefit_contributions.employee_amount`（实缴）→ `attendance_payroll_input_lines.amount`（镜像） | 结构**不改**；在 YAML `description` + spec §11.1 固定「单向派生」：唯一计算入口 `compute_amounts()`，参保上的是**冻结快照**（只读），缴费是**本期实缴**，输入行**只镜像不改写** |
| S3 | **P0** | 取整 | 既有 `rounding_mode` 枚举已被 5 个对象引用（`allocation_result.yaml:368`、`allocation_rule.yaml:207`、`pricing_period.yaml:228`、`rate_type.yaml:249`、`tax_code.yaml:326`）；B5 spec §2.8/§2.9 却新建 `benefit_rounding_mode` | **复用 `rounding_mode`**。取整是平台算子（NONE/HALF_UP/FLOOR/CEIL），不是福利私有概念；单点函数 `round_amount()` 也放平台可复用位置 |
| S4 | **P0** | 缴费来源标记 | spec L1 写「`source_type` CHECK 扩 `BENEFIT`」；实际 `generated_schema.sql:683` 是裸 `source_type VARCHAR(32)`，**没有 CHECK**；`attendance_payroll_input_line.yaml:300-306` 也只是 description 里列代码串 | 修正 spec 表述：**无需重建表**，只改 YAML description（补 `BENEFIT`）+ 服务侧常量（`SOURCE_BENEFIT = 'BENEFIT'`），并在 `add_payroll_line` 的 `source_type` 校验白名单里登记 |
| S5 | **P0** | 可写入的项编码集合 | `generated_schema.sql:679` 的 `item_code` 有 13 值列级 CHECK；B5 C9 要加 4 个 `BENEFIT_*` 值 | 必须**整表重建**（SQLite 改 CHECK 唯一路径），照 [v542](../migrations/v542__hcm_piece_retro_item_code.py) 的 `_rebuild_check(conn, table, column, values)` 范式（改写 `CREATE TABLE` → `INSERT SELECT` → `DROP` → `RENAME`，见该文件 :64-105）；同时改 `payroll_item.yaml` 枚举、`generated_schema.sql:679`、4 值入 `payroll_item_code` 枚举字典，**四处集合相等测试**（B1 D4 范式） |
| S6 | **P0** | 枚举命名空间 | spec §2.8 `calc_method`、§2.9 `coverage_basis`、§2.4 `coverage_target` 三个**裸名**；`enum_type_id` 是全局命名空间，裸名会被其他域抢占或反之 | 一律加前缀：`benefit_calc_method` / `benefit_coverage_basis` / `benefit_coverage_target`；16 组全量清单见 §3 M1 |
| S7 | P1 | 薪资关系 | `benefit_enrollments` 同时存 `employment_id` 与 `payroll_profile_id`（`employee_payroll_profile.employment_id` 可派生，见 `employee_payroll_profile.yaml:111`） | 保留 FK（冻结"当时用的哪份薪资关系"），但**只允许** `resolve_payroll_profile(conn, tenant_id, employment_id, as_of)` 解析（取 ACTIVE 且区间覆盖 as_of）；禁止在别处 join 猜 |
| S8 | P1 | 等待期 vs 司龄 | `benefit_groups.waiting_period_*`（等待期）与 `benefit_eligibility_criteria.field_code='SERVICE_YEARS'`（司龄）语义相邻 | 分工固定并写进 YAML description：等待期只决定**起保日**；司龄只做**资格判据**；不得用司龄条件模拟等待期（否则同一事实两处表达，调参必漂移） |
| S9 | P1 | 一人一组 | spec C3 只有服务校验，无 DB 约束 | **保持不落 DB**（跨行区间互斥 SQLite 无法声明）；补强：`resolve_group()` 是唯一判定入口，冲突一律 `BENEFIT_GROUP_AMBIGUOUS`，禁止调用方用「取第一条」兜底 |
| S10 | P1 | 税前/税后 | `payroll_items.is_pre_tax`（C10，需新增）与 `contribution_item_code=BENEFIT_EE_PRE_TAX`（C9）都表达"税前" | `is_pre_tax` 为**唯一判定源**；`BENEFIT_EE_PRE_TAX` 只是分类标签；迁移种子必须 `BENEFIT_EE_PRE_TAX → is_pre_tax=1`，并在测试里断言二者一致（防配错导致税额错，R3 的落码防线） |

---

## 3. 元数据驱动审视

| # | 级别 | 缺口 | 现状（证据） | 裁定 |
|---|---|---|---|---|
| M1 | **P0** | 枚举组数量与清单错 | spec §11.2 M1 写「5 类枚举组」，实际 §2 里出现 16 组（下表） | 迁移 `NEW_ENUMS` 按 16 组登记；`test_schema_single_source.py` 断言 YAML ↔ 迁移 ↔ 生成 DDL 三处一致 |
| M2 | **P0** | `ui_view_config` 三态 | spec M4 只有一句「list/form/detail 三态」；13 个对象都要写（含 `skip_auto_menu: true` 的配置对象） | 每个 YAML 必须 `list`（columns 指定，杜绝裸 ID）+ `form.sections` + `detail.facets`；`skip_auto_menu: true` 同时写 `category_config.auto_menu: false` 与理由注释 |
| M3 | **P0** | `display_name_field: code` 不成立 | spec §2 统一约定「`display_name_field: code`」，但 `benefit_enrollment` / `benefit_enrollment_dependent` / `benefit_contribution`（§2.11–2.13 字段表）**没有 `code` 列** | 改为逐对象：配置对象 `code`；`benefit_enrollment` 用 `employee_name`（若为投影字段则改 `change_reason`/派生展示名并在 YAML 注明）；dependents 用 `dependent_id` 派生；contributions 用 `payroll_period_id + enrollment_id` 派生。**不写会导致列表整列空白** |
| M4 | **P0** | 状态机声明 | spec M2/M3 只声明 enrollment 与 window；C7 + §2.13 里 contribution 有 `PENDING/POSTED/VOID` 却无 `transitions` | 三处 `transitions`：enrollment（`submit/approve/reject/activate/terminate/cancel/waive`）、window（`open/close`，`PLANNED` 为创建态）、contribution（`post/void`）。服务统一走 `meta.core.state_action.apply_state`（照 `payroll_period_service._apply`） |
| M5 | **P0** | 菜单入口缺落库路径 | spec M5/C16 只说「6 个配置对象 skip，参保/缴费独立菜单」，没有迁移去建「福利工作台」父菜单与按钮权限 | 新增菜单迁移（照 v501/v502 HCM 菜单结构）：父菜单 `benefit-workbench` + 参保 / 缴费两个独立菜单 + 6 对象无菜单；`menu_permissions` 绑 `benefit_*:*`，**断言无孤儿行** |
| M6 | P1 | 权限码与 PII | C15 已写 `benefit_plan:*` / `benefit_enrollment:*` / `benefit_contribution:*`，家属沿用 `dependent:decrypt`（`dependent.yaml:20-21` 确实是 `reveal_permission: dependent:decrypt`） | 保持；补两条落码约束：权限码**单段**（`benefit_enrollment:activate`，不得写 `benefit_enrollment:benefit_enrollment_activate`）；`benefit_enrollment_dependent` 不得复制家属 PII 字段（只存 FK） |
| M7 | **P0** | 分层 / 域前缀登记 | `meta/tests/layering_baseline.json` 的 `prefix_registry` 无 `benefit`；域 `D10`（:53 定义）的 `module_patterns` / `schema_patterns` 也无 `^benefit_` | 三处都要加：`prefix_registry.benefit = {domain: D10, layer: L1, owner: hcm}`、`D10.module_patterns += ^benefit_`、`D10.schema_patterns += ^benefit_`；漏登记 ⇒ `test_layering_contract.py` 的 G1/G3 直接失败 |

### 3.1 16 组枚举清单（M1 落码依据）

| # | `enum_type_id` | 值 | 归属对象 |
|---|---|---|---|
| 1 | `benefit_waiting_unit` | DAY / WEEK / MONTH / YEAR | group |
| 2 | `benefit_waiting_start` | HIRE_DATE / PERIOD_START / FIRST_OF_MONTH | group |
| 3 | `benefit_pay_basis` | BASE_SALARY / FIXED_AMOUNT / CUSTOM | group |
| 4 | `benefit_type` | INSURANCE / ALLOWANCE / REIMBURSEMENT / PENSION / SAVINGS / OTHER | plan |
| 5 | `benefit_coverage_target` | EMPLOYEE / EMPLOYEE_SPOUSE / EMPLOYEE_CHILD / FAMILY / CUSTOM | option |
| 6 | `benefit_combine_logic` | ALL / ANY | eligibility_profile |
| 7 | `benefit_eligibility_field` | EMPLOYMENT_TYPE / JOB_GRADE / LEGAL_ENTITY / SERVICE_YEARS / AGE / BASE_AMOUNT / SOCIAL_INSURANCE_CITY / PAY_FREQUENCY | criterion |
| 8 | `benefit_operator` | EQ / NE / GT / GE / LT / LE / IN / BETWEEN | criterion |
| 9 | `benefit_calc_method` | FLAT / PERCENT_OF_SALARY / COMPOSITE / MANUAL | rate |
| 10 | `benefit_coverage_basis` | FLAT / MULTIPLE_OF_SALARY / MANUAL | coverage_rule |
| 11 | `benefit_window_type` | NEW_HIRE / OPEN_ENROLLMENT / EVENT | enrollment_window |
| 12 | `benefit_window_status` | PLANNED / OPEN / CLOSED | enrollment_window |
| 13 | `benefit_enrollment_status` | DRAFT / SUBMITTED / APPROVED / ACTIVE / ENDED / REJECTED / CANCELLED / WAIVED | enrollment |
| 14 | `benefit_enrollment_source` | SELF_SERVICE / ADMIN / AUTO_ENROLL | enrollment |
| 15 | `benefit_eoi_status` | NOT_REQUIRED / PENDING / APPROVED / REJECTED | enrollment |
| 16 | `benefit_contribution_status` | PENDING / POSTED / VOID | contribution |

**复用（不新建）**：`active_status`（配置对象 `status`，`payroll_item.yaml:308-319` 同款）、`payroll_item_code`（扩 4 值）、`rounding_mode`（S3）。

---

## 4. 判定「不改」（避免过度设计）

| 项 | 理由 |
|---|---|
| 不做 `benefit_rate_tier` 新表 | 分档是 P1；届时复用 `rate_record`（keys + scale + hit_policy），见 B1 D2 |
| 不做 `benefit_relationship` 独立表 | `employment_id` 已足够定位任职；多任职是 P2 |
| 不做组叠加（一人多组） | 组互斥是刻意约束，叠加会让「谁适用哪套口径」变成第二真源 |
| 不做 `coverage_target` 独立枚举表 | 5 值码表即可，建表只增加 join |
| 不做福利侧部分期折算 / 欠缴 / 追溯 | 折算属薪资侧（B1 已有周期门禁），福利侧只出整期金额（A12） |
| 不把 `is_pre_tax` 复制到 `benefit_plans` | 税前是工资项属性，复制即第二真源（S10） |
| 不在 enrollment 上存外码 | 外码唯一源是 `payroll_items`（S1/S7） |
| 不做 EOI 外链审批 / billing / 弹性积分 | P2 / 非目标（I7 / I8） |

---

## 5. 范围决策（Q1–Q5，已拍板 2026-12-12：A / A / A / B / A）

> 这 5 项改变表数或列集合，**已于 2026-12-12 一次性拍板**，后续落码不得再改结构；T1 迁移按此执行。

| # | 问题 | 选项 | 拍板结果 |
|---|---|---|---|
| Q1 | 是否 P0 增 `benefit_plan_years`（14 表） | A 增（保障年度锚点，跨年调价同一事实一源） / B 不增（用费率 `effective_from/to` 表达） | **A**：11 个竞品全部有年度锚点，B5 缺它会让「跨年调价 / 年度开放期」靠日期拼装，是隐性第二真源 |
| Q2 | 是否 P0 增 `enrollments.coverage_tier` | A 增（家庭档定价：EE / EE+SP / EE+CH / FAMILY） / B 不增（用 dependents 行 + `coverage_target` 推导） | **A**：`coverage_target` 在 option 上，参保人实际选的档位无处落；缺它则家庭档费率无法回放 |
| Q3 | 是否 P0 增扣款起止期字段位（`deduction_start_period_id` / `deduction_end_period_id`） | A 增字段位（默认空＝当期满起扣） / B 不加 | **A**：ADP `start/change/stop` 与薪人薪事"补差进下月"都要求「生效 ≠ 起扣」，字段位成本低 |
| Q4 | 是否 P0 加 `enrollments.legal_entity_id` | A 加（多法人 / PEO 场景，组已可空限定法人） / B 不加（从 employment 读） | **B**：可从 `employment.legal_entity_id` 单点读，加了就是第二源；P2 多法人再议 |
| Q5 | 菜单形态 | A 一个「福利工作台」+ 参保/缴费两独立菜单（spec 现状） / B 参保也收进工作台页签 | **A**：参保是高频事务，独立菜单可配列表动作；缴费是运行结果，建议**收进薪资批次页**（`skip_auto_menu: true`），与 `payroll_period` 同层 |

拍板影响（已定）：Q1=A ⇒ 迁移建 **14 表**；Q2=A ⇒ `enrollments` 增 `coverage_tier` 列 + 第 **17** 组枚举 `benefit_coverage_tier`；Q3=A ⇒ `enrollments` 增 `deduction_start_period_id` / `deduction_end_period_id` 两列；Q4=B ⇒ 不增 `legal_entity_id`（从 `employment` 单点读）；Q5=A ⇒ 一个「福利工作台」+ 参保独立菜单，缴费 `skip_auto_menu: true` 收进薪资批次页。

### 5.1 实施偏差与实裁定（2026-12-12 落码回填，T1–T12 已提交）

| # | 项 | 原口径 | 实际落码 | 理由 |
|---|---|---|---|---|
| D1 | T1.4 `item_code` CHECK 重建 | 复用 v542 的 `_rebuild_check` | 改调平台 [`rebuild_table_with_checks`](../core/schema_generator.py) | 该助手自管 `PRAGMA foreign_keys=OFF` + 事务；避免迁移内嵌套事务。因自管事务，`migrate(db_path)` 先独立重建 CHECK，再 `BEGIN IMMEDIATE` 做 14 表 + 枚举 + `is_pre_tax` |
| D2 | T2.4 参保对象 `display_name_field` | `employee_name` | **`employee_id`** | `employee_name` 是关系投影，不在 YAML `fields` 中会被 discoverer 判 `not defined in fields`；与既有 `attendance_punch_record` / `attendance_schedule` 同口径 |
| D3 | T2.7 `prefix_registry` 登记 | T2 即登记 `benefit` | 延后到 **T3** | `test_layering_contract` 把「已登记但无顶层模块」判为陈旧登记；T2 时尚无 `benefit_*_service`。`D10.module_patterns` / `D10.schema_patterns` / `L1.module_patterns` 已按 T2.7 补齐 |
| D4 | T7 缴费金额计算 | spec C5 允许 4 种 `calc_method` / 3 种 `coverage_basis` | `compute_amounts` 按 `calc_method` 分支计算，**COMPOSITE 按 AMOUNT（不分 EE/ER 双值）**，`quantity` 固定 1，明细状态直接 `POSTED` | P0 只出整期金额；EE/ER 拆分由 `employer_share_percent` 在金额上体现，不做双金额行 |
| D5 | 多计划同员工同归属 | 未明确 | 撞 `ux_benefit_contribution_enrollment_period` 等服务级唯一约束时**显式报错**，不静默择一 | 与 S9「组唯一入口」同原则：歧义必须可见 |
| D6 | T9 菜单迁移 | 计划含 `tenant_menu` 行 | **不写 `tenant_menu`**，只播菜单 + 权限码 | 平台菜单表由 init 脚本按 YAML `auto_menu` 生成；迁移只补动作权限码，避免双源 |
| D7 | T9 / T10 动作权限码 | spec C15 列对象级码 | 追加迁移 **v547** 登记 `benefit_enrollment:terminate`、`benefit_contribution:generate` | 状态机终止与缴费生成是 detail 动作，需独立码；缺 `permissions` 表时 SKIP |
| D8 | T10 参保菜单形态 | Q5=A「参保独立菜单可配列表动作」 | 参保菜单保持 **object_list 只读 + detail 动作** | 避免绕过 `benefit_enrollment_service.create_draft` 直写状态；新参保统一走自助页 |
| D9 | T10 员工自助入口 | spec 仅给管理端工作台 | 新增前端自定义页 `/self-service/benefits`（`self-service-benefits`）+ 档案页「我的福利」按钮，走 `/api/v1/self/benefits/*` 9 条接口 | 参保是员工自助场景，管理端代录不属于 P0 演示路径 |
| D10 | **自助门户 410 缺陷（既有，非本任务引入）** | — | `/api/v1/self/*` 未在 `meta/server.py` 的 `V1_SPECIAL_PREFIXES` 白名单内 → 整门户（目录/档案/申请/资质/福利）被 v1 日落中间件判 **410**，报文指向并不存在的 `/api/v2/bo/self/...`；已补 `'self'` 白名单 | 实测 `GET /api/v1/self/profile → 410`；修复后 `admin` 得 403 `SELF_NO_PARTY`、员工账号正常 |
| D11 | 无生效福利组时的自助响应 | 计划抛 `BENEFIT_GROUP_NOT_FOUND`（400） | 改 **200 空清单** + `benefit_group: null` + `notice='BENEFIT_GROUP_NOT_FOUND'` | 「今年没配组」是常态而非错误；前端据 `notice` 显示空状态而非报错 |

> 影响面：D4/D5 只改服务实现，不改表结构；D6/D7 只补权限码；D8–D11 限于前端路由与自助接口，均不动 `LINE_DTO_KEYS` 17 键与 `external_code_source` 语义。

---

## 6. 整改与任务映射

审视结论已并入 [tasks-hcm-benefits-b5-2026-12-12.md](tasks-hcm-benefits-b5-2026-12-12.md)：

| 审视项 | 落点任务 |
|---|---|
| S3 / S6 / M1（枚举复用与 16 组登记） | T1 迁移 + T2 YAML |
| S5（`item_code` CHECK 重建） | T1.4 |
| S4 / S10（`source_type`、`is_pre_tax`） | T1.5 / T8 |
| S1 / M3（删双 FK、`display_name_field`） | T2 YAML |
| M2 / M4（三态 + 三处 `transitions`） | T2 YAML |
| M5 / D14（菜单迁移） | T9 |
| M7（分层与域登记） | T2.5 |
| S2 / S7 / S8 / S9（服务单点） | T3–T7 |
| Q1–Q5（已拍板 A/A/A/B/A） | T0 已关闭 → T1 按 **14 表** 执行 |

---

## 7. 风险

| # | 风险 | 处置 |
|---|---|---|
| R1 | `item_code` CHECK 重建期间并发写输入行 → 锁表或丢行 | 迁移单事务 + `_rewrite_create_table` 照 v542；迁移测试用 `INSERT SELECT` 前后行数断言 |
| R2 | 16 组枚举与既有裸名枚举（`calc_method` 等）撞名 | S6 已强制前缀；`test_schema_single_source.py` 增「枚举组前缀 = 对象前缀」断言 |
| R3 | `payroll_items.is_pre_tax` 与 `BENEFIT_EE_PRE_TAX` 配错 → 税额错 | S10 一致性单测 + 配置页提示；导出用例断言税前后分行 |
| R4 | 拍板拖后再改表数 → 已建迁移需二次重建 | **已关闭**：Q1–Q5 已于 2026-12-12 拍板（A/A/A/B/A），T1 一次建 14 表 |
| R5 | 参保对象 `display_name_field` 缺失 → 列表空白，被误判为权限问题 | M3 逐对象写死；T2 出口加「列表首列非空」的元数据断言 |