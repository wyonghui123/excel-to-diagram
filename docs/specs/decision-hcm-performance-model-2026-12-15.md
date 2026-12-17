# HCM B3 绩效与目标：单一事实 + 元数据模型驱动审视

> v1.0 · 2026-12-15 · 性质：**决策建议（B3 落码前的 SSOT / 元数据审视 D1–D16；不改 13 表骨架与 M1 范围）**
> 状态：待评审（结论可直接落码，落点见 [实现规格](spec-hcm-performance-b3-2026-12-15.md) §17）
> 上游：
> - [B3 实现规格](spec-hcm-performance-b3-2026-12-15.md)（v1.1，13 表 / 6 服务 / D01–D38 / §13–§16）
> - [B3 对标研究](research-hcm-performance-b3-2026-12-15.md)、[头部产品扩展研究](research-hcm-performance-leaders-2026-12-15.md)、[AI 原生组织趋势研究](research-hcm-ai-native-performance-2026-12-15.md)
> - 方法论模板：[B5 福利 SSOT 审视](decision-hcm-benefits-model-2026-12-12.md)、[B1 薪酬规则模型边界](decision-hcm-payroll-rule-model-2026-12-12.md)
> 边界：只审视 B3 自身建模与落码口径；不重开 D01–D38 已拍板范围，不改供应商绩效边界。
> 结论：**13 表骨架与列集合不改**；落码前必须修 **8 处单一事实冲突（S1–S8）**、补 **10 处元数据缺口（M1–M10）**、并修正 **1 处迁移编号冲突（v577 已被占用 → 改 v578/v579）**。全部是声明位置、单写入口与元数据补齐，**不新增表、不改列语义**。

---

## §0 决策总表

| # | 议题 | 裁定 | 影响面 | 可逆性 |
|---|---|---|---|---|
| D1 | 迁移编号 | `v577` 已被 `v577__retail_member_index.py` 占用 ⇒ 结构+元数据迁移改为 **`v578__hcm_performance_metadata.py`**；可选种子拆 **`v579__hcm_performance_seed.py`** | 迁移 | 高 |
| D2 | 表结构与范围 | **不改**：13 表、列、唯一约束、索引、D01–D38 全部沿用 v1.1；本审视只改「声明位置 / 单写入口 / 元数据」 | 无 | — |
| D3 | 枚举组 | 全部使用 `perf_` 前缀登记 **23 组**（见 §3.1）；**不新建**裸名 `calc_method`（B1/B5 已占用该命名空间）；`rating_scales.status` 复用既有 `active_status`（ACTIVE/INACTIVE，v490 已种子） | 迁移/字典 | 高 |
| D4 | 状态列单写入口 | `goals.status` 只经 `goal_service._transition_goal()`；`reviews.status` 只经 `performance_service._transition_review()`；`participants.status` 只经 `_set_participant()`；模板/周期/场次/反馈各自 `_transition_*`；YAML 把 `status` 声明为 `readonly_always` 并写 `transitions`，通用 CRUD/导入不得直写 | 服务/YAML | 高 |
| D5 | `tasks` 是投影不是事实源 | 唯一写者 `performance_task_sync.sync_review_tasks(review)`；评审状态只由 `performance_service` 写，`tasks` 状态变化**不反写评审**（唯一例外：审批回调 `approve/reject` 经 `handle_approval`） | 服务 | 高 |
| D6 | `goals.is_locked` 是派生投影 | 唯一写者 `performance_admin_service._lock_goals_for_items()`（生成/加 GOAL item 同事务置 1）；API 不接受该字段；一致性由不变量 I5 + 测试保证；**不提供手动解锁接口** | 服务/YAML | 高 |
| D7 | `effective_level_id` 不落库 | 纯函数 `effective_level(review) = COALESCE(calibrated_level_id, rating_level_id)`；只在序列化与结果契约中计算，不建列、不进 WHERE | 服务/接口 | 高 |
| D8 | `calculated_score` 语义固定 | 仅 `WEIGHTED_AVERAGE` 写入；只由 `submit_manager_eval`（首次/重提）写；`MANUAL` 恒为 NULL；`override_score`、校准、`transfer_manager` 一律不改它 | 服务 | 高 |
| D9 | `reviews.calibrated_level_id` 是投影缓存 | 校准事实源是 `calibration_placements`（仅 `SUBMITTED` 场次有效）；唯一写者 `calibration_service.submit_session()`；可由「最近一次 SUBMITTED 场次」重算校验 | 服务 | 中 |
| D10 | 编号/序列单一源 | `number_sequences` 行是唯一源；唯一取号函数 `allocate_business_no(conn, key)`；禁止代码内计数器、`MAX(no)+1` 或日期拼号 | 服务 | 高 |
| D11 | 评分计算单入口 | 纯函数 `performance_score.compute_scores()` + 服务侧唯一写分函数 `finalize_review_scores()`；其他模块禁止算分/直接写 `overall_score/rating_level_id/calculated_score` | 服务 | 高 |
| D12 | 可见性单入口 | `serialize_goal_for(actor, goal)` / `serialize_review_for(actor, review)` 是唯一读裁剪出口；评审/反馈/校准**不走通用 CRUD 直出**，统一走 §8.2 自定义路由并调用 serializer | 接口 | 高 |
| D13 | `display_name_field` 逐对象 | 只能用本表字段，禁止写关系投影（见 §3.2）；评审 `review_no`、目标 `goal_no`、场次 `session_no`、量表 `name`、级别 `label`、模板/周期 `name`、分区 `section_type`、反馈 `id`、其余 `id` | YAML | 高 |
| D14 | UI 三态与菜单形态 | 13 个 BO 全部写 `ui_view_config` 三态；**独立菜单 6 个**（目标管理 / 我的目标 / 绩效管理·周期与模板 / 绩效管理·评审 / 绩效管理·校准 / 我的绩效-自助）；`rating_scale*`、`performance_template_sections` 等配置/明细对象 `skip_auto_menu: true`；**反馈不设独立菜单**（收进评审详情与我的绩效页签） | YAML/菜单 | 中 |
| D15 | 权限码 | 单段 `{bo}:{action}`；基础 CRUD 由 BO 自动派生；自定义动作权限唯一声明位置是 YAML `seeds.permissions`，迁移只做**镜像**并加一致性断言；子表（sections/items/ratings/participants/placements）不另设权限码，走父对象权限 | 迁移/权限 | 高 |
| D16 | 分层/域登记 | `meta/tests/layering_baseline.json` 的 `prefix_registry` 新增 `goal` / `performance` / `rating_scale` / `calibration`（均 `{domain: D10, layer: L1, owner: hcm}`），并在 `D10.module_patterns` / `D10.schema_patterns` 加对应 `^…_` 模式；漏登记会导致 `test_layering_contract.py` G1/G3 失败（命名口径落码前以测试实际解析规则核对） | 分层测试 | 高 |

---

## §1 审视方法

**三档判定**（同 B5 模板）：

| 档 | 含义 | 处理 |
|---|---|---|
| **不改** | 设计已符合 SSOT / 元数据驱动，或过度设计成本更高 | 只写理由（§4） |
| **需改（P0/P1）** | 同一事实存在两个可写源、派生值被当事实存、枚举/元数据缺声明 | 落码前必须按 §2/§3 修 |
| **待拍板** | 属范围决策（表数/字段位） | 本次无——D01–D38 已拍板，审视不改范围 |

**检查清单**：
1. 同一事实是否只有一个可写源、一个写入口函数？（§2 S1–S8）
2. 派生值是否被误当事实存储或对外当字段名？（§2 S3/S4/S6）
3. 状态列是否只经统一状态函数，且 YAML 声明 `transitions` + `readonly_always`？（§3 M3）
4. 每个 BO 是否 `display_name_field` 真实存在、`list/form/detail` 三态齐备、菜单形态明确？（§3 M2/M4/M6）
5. 枚举组是否全部 `perf_` 前缀、无裸名冲突、都在 YAML + 迁移 `NEW_ENUMS` 登记？（§3 M1/§3.1）
6. 权限码是否单段、自定义动作是否 YAML 声明 + 迁移镜像、是否三处一致？（§3 M7）
7. 分层前缀与域 pattern 是否登记？（§3 M10）
8. 审批元数据、编号序列、迁移编号是否与既有库不冲突？（§3 M8/M9、§0 D1）

**证据口径**：以 `meta/schemas/*.yaml`、`meta/migrations/`、`meta/tests/layering_baseline.json` 为准，不以 spec 自述为准。本次核查发现的 spec 与仓不符/未定项即 S1、S5、M1、M3、M9。

---

## §2 单一事实（SSOT）审视

| # | 级别 | 事实 | 现状（证据） | 裁定 |
|---|---|---|---|---|
| S1 | **P0** | 迁移编号 | spec §10.1 写 `v577__hcm_performance_metadata.py` / `v578__hcm_performance_seed.py`；仓库已有 `meta/migrations/v577__retail_member_index.py` | 改 **v578（结构+元数据）+ v579（可选种子）**（D1）；落码前 `ls meta/migrations/v5*` 复核一次 |
| S2 | **P0** | 评审/目标状态 | spec §4.2 写「状态……进度更新不改变状态由调用方显式传状态」、§4.5/§4.6 均把 `status` 列为普通 string 字段；§5 又用 `_transition` 语义；同时 `tasks` 也有状态，存在「评审状态 ↔ 任务状态」双写 | 状态列 YAML `readonly_always` + `transitions`；业务写只走 `_transition_*`（CAS）；`tasks` 由 `performance_task_sync` 唯一同步，任务状态不反写评审（D4/D5） |
| S3 | **P0** | 目标锁定标记 | `goals.is_locked` 是列，与「存在 `performance_review_items(item_type=GOAL, ref_id=goal_id)`」两个事实源 | 声明 `is_locked` 为**派生投影**：唯一写者 `_lock_goals_for_items()`；API/CRUD 不接受；不变量 I5 + 契约测试断言「有 item ⇒ is_locked=1，无 item 且未取消 ⇒ 0」；不提供解锁接口（D6） |
| S4 | **P0** | 有效评级 | spec §7.2 / §8.2（结果契约）/ §9.1（事件载荷）多处出现 `effective_level_id`，容易被实现成 `reviews.effective_level_id` 列 | **不落列**；纯函数 `effective_level(review)`（D7）；事件/结果契约/序列化现算；单测断言 `COALESCE` 口径 |
| S5 | **P1** | 分数三角 | `calculated_score`（系统算）/ `overall_score`（最终，含 MANUAL/override）/ `rating_level_id`（最终档）三者关系只在 §6/§15 分散描述；§L462 对 `MANUAL` 还留有「仍可填写？M1 简化」问号 | 固定语义（D8/D11）：① `WEIGHTED_AVERAGE` 经理提交：写 `calculated_score` + `overall_score` + `rating_level_id = map(overall_score)`；② `MANUAL`：必须给 `overall_score` 或 `rating_level_id`，`calculated_score=NULL`；③ `override_score`：只改 `overall_score/rating_level_id` + `override_*`，不改 `calculated_score`；④ 无 override 且非 MANUAL 时恒有 `rating_level_id = map(overall_score)`（不变量）；spec L462 同步去问号 |
| S6 | **P1** | 校准结果 | `calibration_placements.calibrated_level_id` 与 `reviews.calibrated_level_id` 都可能被写成「校准值」；多场次时谁生效未单点 | `placements` 是校准事实（场次 `SUBMITTED` 后只读）；`reviews.calibrated_level_id` 是**投影缓存**，唯一写者 `submit_session()`，取值 = 最近一次 `SUBMITTED` 场次对应 placement 的 `COALESCE(calibrated_level_id, original_level_id)`；可重算校验（D9） |
| S7 | **P1** | 目标进度与状态 | §5.1 已否定「进度=100 ⇒ ACHIEVED」（D31），但未规定「谁能改状态」 | 唯一入口：`update_progress()` 仅改 `progress_pct/current_value`（显式附带 `status` 时转交 `_transition_goal()`）；`_transition_goal()` 是唯一改 `status` 的函数；两者都不接受 `is_locked` 定义字段 |
| S8 | **P1** | 枚举/权限命名空间 | ① `calc_method` 是裸名（B5 决策 S6 已证明 `calc_method` / `coverage_basis` 等裸名已被占用，必须加前缀）；② `performance_review:submit_self` 等 9 个自定义动作权限只有 spec 表格，未声明唯一位置 | ① 枚举一律 `perf_*`（§3.1）；② 自定义权限写进各 BO YAML `seeds.permissions`，迁移 `PERMISSIONS` 仅镜像，`test_performance_metadata_contract.py` 断言 YAML ↔ 迁移 ↔ `permissions` 表三处集合相等（D3/D15） |

---

## §3 元数据驱动审视

| # | 级别 | 缺口 | 现状（证据） | 裁定 |
|---|---|---|---|---|
| M1 | **P0** | 枚举组清单未登记 | spec §10.1 只写「字典 value_help（目标类型/状态/可见性、评审状态……）」，无枚举组 id、无值域、无归属对象 | 按 §3.1 的 **23 组** 登记（`perf_` 前缀，`rating_scales.status` 复用 `active_status`）；迁移 `NEW_ENUMS` 与 YAML `enums` 同源，一致性测试断言 |
| M2 | **P0** | 13 个 BO YAML 缺失 | 目前只有 spec 的 Markdown 字段表；无 `meta/schemas/{goal,performance_*,rating_scale*,calibration_*}.yaml` | 补 13 个 YAML：字段（type/required/default/description）、`display_name_field`、`ui_view_config` 三态、`transitions`、`seeds.permissions`、`deletion_policy` / 只读字段标记；口径见 spec §17.2 |
| M3 | **P0** | 状态机 `transitions` 未声明 | spec §5 有表，但 YAML 无 `transitions`；实现时容易散落 `UPDATE ... SET status=` | 8 个状态对象全部声明 `transitions` 并统一走平台 `apply_state` / 服务 `_transition_*`（CAS）：`goal`、`performance_template`、`performance_cycle`、`performance_review`、`performance_review_participants`、`performance_feedbacks`、`calibration_session`、`rating_scale`（ACTIVE↔INACTIVE 走 `active_status`） |
| M4 | **P0** | 菜单与入口未落库 | spec §10.2 只列 7 个视图，无菜单迁移、`skip_auto_menu`、`is_active=0` 退役口径；按仓库规则，init 脚本 UPSERT 不删行 + 清理 commit 假成功，必须由迁移兜底 | 菜单按 D14 收敛为 **6 个入口**；配置/明细对象 `skip_auto_menu: true`（仍在 `category_config` 写 `auto_menu: false`）；菜单迁移只播菜单 + 权限码绑定，**不写 `tenant_menu`**（与 B5 D6 同口径）；下架只 `is_active=0` |
| M5 | **P0** | 多态 `value_help` 不可配置 | `goals.owner_id` 指向 ORG/POSITION/EMPLOYEE 三类；`performance_review_items.ref_id` 指向 GOAL/COMPETENCY 两类；YAML `value_help.source` 只能配单一 `target_bo` | 落码口径：`owner_id`/`ref_id` 在 YAML 不声明单一 `value_help`（避免点开选错对象）；写入走服务端校验函数 `resolve_owner(owner_type, owner_id)` / 生成时写快照 `title_snapshot`；界面按 `owner_type` 切换选择器或在 `ui_view_config.list` 指定 `columns` 展示 `owner_label`（服务层派生展示，不落列） |
| M6 | **P1** | `display_name_field` 逐对象缺失 | spec 未逐对象指定；按 B5 教训，写关系投影（如员工姓名）会被 discoverer 判 `not defined in fields` | 按 D13 逐对象写死；契约测试断言 `display_name_field ∈ fields` |
| M7 | **P1** | 三处一致性测试缺 | 无 `test_performance_metadata_contract.py`；B6 有同类 `test_helpdesk_metadata_contract.py` 范式 | 新增：① YAML 字段 ↔ 迁移 DDL ↔ `generated_schema.sql` 一致；② `enums` 集合 ↔ 迁移 `NEW_ENUMS` ↔ `enum_values` 一致；③ 自定义权限 ↔ 迁移 `PERMISSIONS` ↔ `permissions` 表一致；④ `transitions` 状态集合 = 枚举值集合；⑤ `display_name_field` 存在；⑥ 13 对象 `ui_view_config` 三态非空 |
| M8 | **P1** | `number_sequences` 与种子清单 | spec 只提「三个序列」；`rating_scales` 无种子清单落点；`v578/v579` 分工未定 | `v578` 建 13 表 + 索引 + 23 枚举组 + 权限镜像 + **3 条 `number_sequences`（`GOAL`/`PR`/`CAL`）+ 5 条 `rating_scales`/`rating_scale_levels` 参考种子（`SCALE_1_5`）**；`v579` 仅放演示用模板/周期（可跳过）；均按 code 判重幂等 |
| M9 | **P1** | 审批元数据未注册 | 评审审批走 `ApprovalTaskService.create_task(object_type='performance_review', ...)`；未注册审批元数据会直接失败 | `v578` 注册 `performance_review` 审批元数据（决策动作 `approve/reject`、取人器 M1 默认「经理的上级→回落 `performance_review:approve` 持有者」、驳回退回 `MANAGER_EVAL`）；契约测试断言注册存在 |
| M10 | **P1** | 分层/域登记 | `layering_baseline.json` 的 `prefix_registry` 目前无 goal/performance/rating_scale/calibration（已核对：现有 HCM 前缀到 `benefit`/`payroll_*`/`payslip`/`attendance`/`absence`/`piece_rate`/`view_meta`） | 按 D16 在 `prefix_registry`、`D10.module_patterns`、`D10.schema_patterns` 加 4 个前缀/模式；`test_layering_contract.py` 通过后才算落码完成 |

### 3.1 枚举组清单（23 组 + 1 复用）

| # | `enum_type_id` | 值 | 归属对象.字段 |
|---|---|---|---|
| 1 | `perf_goal_type` | STRATEGIC / OPERATIONAL / PERFORMANCE / DEVELOPMENT | `goals.goal_type` |
| 2 | `perf_goal_owner_type` | ORG / POSITION / EMPLOYEE | `goals.owner_type` |
| 3 | `perf_goal_status` | DRAFT / ACTIVE / AT_RISK / ACHIEVED / CANCELLED | `goals.status` |
| 4 | `perf_goal_visibility` | PRIVATE / ORG_TREE / COMPANY | `goals.visibility` |
| 5 | `perf_goal_source_type` | SELF / MANAGER / ORG / CASCADE | `goals.source_type` |
| 6 | `perf_progress_direction` | INCREASE / DECREASE | `goals.progress_direction` |
| 7 | `perf_scale_band_code` | LOW / MID / HIGH | `rating_scale_levels.band_code` |
| 8 | `perf_template_status` | DRAFT / ACTIVE / ARCHIVED | `performance_templates.status` |
| 9 | `perf_template_type` | ANNUAL / SEMI_ANNUAL / QUARTERLY / PROBATION / PROJECT / CUSTOM | `performance_templates.template_type` |
| 10 | `perf_section_type` | GOAL / COMPETENCY / SUMMARY | `performance_template_sections.section_type` |
| 11 | `perf_calc_method` | WEIGHTED_AVERAGE / MANUAL | `performance_templates.calc_method` |
| 12 | `perf_cycle_status` | DRAFT / ACTIVE / CLOSED / CANCELLED | `performance_cycles.status` |
| 13 | `perf_review_status` | DRAFT / SELF_EVAL / MANAGER_EVAL / PARTICIPANT_FEEDBACK / PENDING_APPROVAL / SHARED / COMPLETED / CANCELLED | `performance_reviews.status` |
| 14 | `perf_participant_status` | REQUESTED / IN_PROGRESS / SUBMITTED / DECLINED / CANCELLED | `performance_review_participants.status` |
| 15 | `perf_participant_role` | PEER / MENTOR / CUSTOMER / MATRIX_MANAGER | `performance_review_participants.role_code` |
| 16 | `perf_item_type` | GOAL / COMPETENCY | `performance_review_items.item_type` |
| 17 | `perf_rater_role` | SELF / MANAGER / PARTICIPANT | `performance_review_ratings.rater_role` |
| 18 | `perf_feedback_type` | ANYTIME / REQUESTED / REVIEW | `performance_feedbacks.feedback_type` |
| 19 | `perf_feedback_status` | REQUESTED / SUBMITTED / DECLINED | `performance_feedbacks.status` |
| 20 | `perf_feedback_visibility` | PUBLIC / MANAGER_ONLY / CONFIDENTIAL | `performance_feedbacks.visibility` |
| 21 | `perf_calibration_status` | DRAFT / OPEN / SUBMITTED / CANCELLED | `calibration_sessions.status` |
| 22 | `perf_calibration_axis_mode` | PERFORMANCE / PERFORMANCE_POTENTIAL | `calibration_sessions.axis_mode` |
| 23 | `perf_overall_rating_source` | CALCULATED / MANUAL / OVERRIDE | `performance_reviews` 评审级「最终评级来源」（服务派生展示用，不落列时可悬空） |

> 说明：#23 若落码时确认不需要字典项（来源可由 `override_reason IS NOT NULL` + `calc_method` 派生），可删；**不悬空**：要么登记、要么从清单移除，以契约测试为准。
> **复用（不新建）**：`active_status`（`rating_scales.status`：ACTIVE / INACTIVE，v490 已种子）；`rating_scales`/`rating_scale_levels` 的 `code/name/label/score/sort_order` 不需枚举。

### 3.2 13 BO 元数据声明清单（`meta/schemas/*.yaml`）

| BO（表） | `display_name_field` | 独立菜单（D14） | 状态机 `transitions` | 自定义权限（`seeds.permissions`） |
|---|---|---|---|---|
| `rating_scale`（`rating_scales`） | `name` | 否（`skip_auto_menu`） | `activate` / `deactivate`（active_status） | — |
| `rating_scale_level`（`rating_scale_levels`） | `label` | 否（随量表表单） | — | — |
| `goal`（`goals`） | `goal_no` | 是：目标管理、我的目标 | `publish` `flag_at_risk` `clear_at_risk` `achieve` `cancel` | `goal:cascade`、`goal:manage_org` |
| `performance_cycle`（`performance_cycles`） | `name` | 是：绩效管理·周期与模板 | `start` `close` `cancel` | `performance_cycle:start`、`:close` |
| `performance_template`（`performance_templates`） | `name` | 是：同上 | `activate` `archive` | `performance_template:create`/`update`（CRUD 派生即可，无额外动作） |
| `performance_template_section`（`performance_template_sections`） | `section_type` | 否（模板详情内） | — | — |
| `performance_review`（`performance_reviews`） | `review_no` | 是：绩效管理·评审、我的绩效 | `start` `submit_self_eval` `submit_manager_eval` `submit_participant` `approve` `reject` `share` `acknowledge` `complete` `cancel` `reopen` `transfer_manager` `override_score` | `performance_review:start`、`:submit_self`、`:submit_manager`、`:acknowledge`、`:request_participant`、`:approve`、`:cancel`、`:reopen`、`:transfer_manager`、`:override_score` |
| `performance_review_participant`（`performance_review_participants`） | `id` | 否（评审详情内） | `start` `submit` `decline` `cancel` | — |
| `performance_review_item`（`performance_review_items`） | `id` | 否 | — | — |
| `performance_review_rating`（`performance_review_ratings`） | `id` | 否 | — | — |
| `performance_feedback`（`performance_feedbacks`） | `id` | 否（评审/我的绩效页签） | `submit` `decline` | `performance_feedback:read_confidential` |
| `calibration_session`（`calibration_sessions`） | `session_no` | 是：绩效管理·校准 | `open` `submit` `cancel` | `calibration_session:manage` |
| `calibration_placement`（`calibration_placements`） | `id` | 否（场次详情内） | — | — |

> `performance_result:read` 不是 BO 权限，是结果契约路由的校验权限，登记在路由权限表/种子（与 D15 一致：唯一声明放 YAML 或路由元数据，迁移镜像）。
> 子表不设独立权限码：读写一律走父对象权限 + 服务函数校验（例如 items 增删要 `performance_review:update` 且状态在早期阶段）。

---

## §4 判定「不改」（避免过度设计）

| 项 | 理由 |
|---|---|
| 不新增 `performance_tasks` 之类的任务表 | 仓库已有任务纪律「禁止新增任务类表」；`tasks` 是通用投影，复用即可（D5） |
| 不把 `effective_level_id` 落列或做生成列 | 纯函数已足够；落列就是第二事实源（S4/D7） |
| 不建 `participant_item` 分配表 | M1 参与者对全部 item 评分（D28）；按项分配是二期需求，现在建表=无消费方 |
| 不做任意状态机/流程设计器 | 8 态固定流 + 模板开关已覆盖 M1；流程引擎属二期（D14 已定） |
| 不做通用规则引擎 / Fast Formula | 计分只有 `WEIGHTED_AVERAGE` / `MANUAL` 两种，纯函数分支足够（D09） |
| 不把 `rating_scales` 做成绩效私有表 | 供应商绩效共用同一量表（已由 cross-domain 决策确认），保留「平台共享」定位与 `rating_scale` 前缀 |
| 不改 13 表列集合、不增/删列 | 本次审视结论是「声明位置与写入口」，结构可复用 v1.1 全部 DDL；避免返工重建 |
| 不在一期引入 AI 证据链/来源标记字段 | 见 AI 趋势研究 §5.2：B3.5 再做，届时走新迁移，不污染一期 |

---

## §5 落码顺序与任务映射（T0–T9）

| 任务 | 内容 | 依赖 | 出口判据 |
|---|---|---|---|
| T0 | 编号复核：`ls meta/migrations/v5*` 确认 v578 空位；确认 `active_status` 值域；确认 `ApprovalTaskService` 审批元数据注册格式 | — | 记录结果到 spec §17.4 |
| T1 | 13 个 BO YAML（字段、`display_name_field`、`ui_view_config` 三态、`transitions`、`seeds.permissions`）+ 枚举登记 | T0 | `meta/schemas/*.yaml` 落盘；`generated_schema.sql` 可重生成 |
| T2 | 分层登记：`prefix_registry` + `D10`/`L1` patterns（D16） | T1 | `test_layering_contract.py` 通过 |
| T3 | 迁移 `v578__hcm_performance_metadata.py`：13 表 + 索引 + 23 枚举组 + 权限镜像 + 3 序列 + `SCALE_1_5` 种子 + 菜单 + 审批元数据 | T1/T2 | 幂等重放通过；`test_performance_metadata_contract.py` 通过；`test_schema_migration_drift.py` 通过 |
| T4 | 纯函数 `performance_score.py`（算分/映射/有效评级 `effective_level`）+ 单测 | T0 | 单测覆盖 §15.4 全部边界 |
| T5 | `goal_service.py`（`_transition_goal`、`update_progress`、锁定投影、成环、可见性/序列化） | T3/T4 | `test_goal_service.py` 通过 |
| T6 | `performance_admin_service.py`（模板/周期/生成、`_lock_goals_for_items`、任务同步） | T5 | 生成幂等/锁定断言通过 |
| T7 | `performance_service.py`（`_transition_review`、`_set_participant`、`finalize_review_scores`、审批/确认/取消/重开/转移/覆盖）+ `performance_feedback_service.py` + `calibration_service.py` | T6 | 状态机全流程 + 校准回写测试通过 |
| T8 | API 路由 + `serialize_*` 接入 + 自助接口 + 注册 `performance_result` 路由权限 | T7 | `test_performance_api.py` 越权/裁剪用例通过 |
| T9 | 可选 `v579__hcm_performance_seed.py`（演示模板/周期） | T3 | 存在即可跳过；幂等 |

**审视项 → 任务映射**：S1/D1→T0/T3｜S2/S7/D4→T5–T7｜S3/D6→T6｜S4/D7→T4/T8｜S5/D8/D11→T4/T7｜S6/D9→T7｜S8/D3/D15→T1/T3｜M1–M3/M6→T1｜M4/M9/M10→T2/T3｜M5→T1/T8｜M7→T3/T8｜M8→T3/T9。

---

## §6 风险

| # | 风险 | 处置 |
|---|---|---|
| R1 | `v578` 在落码前又被其他分支占用 | T0 先复核并锁定编号；迁移文件合并前再核对一次 |
| R2 | 13 个 YAML 的 `generated_schema.sql` 与手写 DDL 漂移 | 迁移 DDL 必须从 `schema_generator` 产物逐字复制；`drift` 测试 + `test_performance_metadata_contract.py` 双重断言 |
| R3 | `perf_*` 枚举与既有枚举撞名/漏登记 | 契约测试断言「新枚举全部以 `perf_` 开头且不在既有 enum_types 中」；`active_status` 显式走复用白名单 |
| R4 | 通用 CRUD 接口绕过 `serialize_*` 造成越权泄露 | D12：评审/反馈/校准不暴露通用 CRUD 直出；越权用例（§16 E18/E19/E42）作为出口门禁 |
| R5 | 菜单迁移用 `init_menu_permissions` 兜底清理（UPSERT 不删行 + commit 假成功） | 下架/调整一律用迁移 `is_active=0` + 清 `menu_permissions` 孤儿行 + 断言；不在 init 脚本里指望 DELETE 生效（见仓库 `meta-menu-retirement` 规则） |
