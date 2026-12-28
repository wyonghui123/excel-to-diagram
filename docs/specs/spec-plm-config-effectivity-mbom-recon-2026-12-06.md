# Spec：配置与 effectivity 深度（D5）及 EBOM↔MBOM 双结构对账（D2）细化

- 版本：v0.3（2026-12-28）
- 状态：待确认
- 性质：能力差距分析 + 分阶段实施 spec（研究结论已落到现有代码事实）
- 真源边界：代码与行号以仓库当前代码为准；schema 字段以 `meta/schemas/*.yaml`（及自动注入约定）为准；元数据门禁与生成约定以 `meta/tools/schema_lint.py`、`meta/core/declaration_schema.py`、`meta/tools/platform_check.py`、`meta/tools/domain_tx_bo_gate.py`、`meta/tools/metadata_gate.py` 及 CI（`.github/workflows/schema-check.yml`）为准；权限键以 `meta/config/seed_closure_baseline_20261216.json` 为准；头部产品事实、证据级别与来源以研究文档为准；本文件修订历史以第 11 节为唯一记录。
- 关联文档：
  - `docs/specs/research-plm-effectivity-mbom-head-products-2026-12-28.md`（头部产品对标，v0.2 新增）
  - `docs/specs/research-plm-leaders-capabilities-2026-12-06.md`
  - `docs/specs/research-teamcenter-plm-object-model-2026-12-06.md`
  - `docs/specs/research-sap-plm-object-model-2026-12-06.md`
  - `docs/specs/spec-project-g4-engineering-bom-2026-11-03.md`（EC-1 / §9.1）
  - `meta/schemas/item_structure.yaml`、`item_structure_line.yaml`、`item_structure_attribute.yaml`、`config_rule.yaml`、`config_rule_term.yaml`、`configuration.yaml`
  - `meta/core/declaration_schema.py`、`meta/core/schema_generator.py`、`meta/core/schema_ddl/__init__.py`、`meta/config/tenancy_policy.yaml`
  - `meta/tools/schema_lint.py`、`meta/tools/schema_lint_baseline.json`、`meta/tools/platform_check.py`、`meta/tools/domain_tx_bo_gate.py`、`meta/tools/metadata_gate.py`、`meta/tools/validate_ui_view_config.py`、`scripts/check_db_ssot.py`
  - `meta/migrations/v697__retire_alert_event_legacy_task_id.py`、`meta/migrations/_seed_helper.py`、`meta/migrations/_pg_migration_shim.py`
  - `meta/services/item_structure_explode_service.py`、`item_structure_select_service.py`、`item_structure_config_service.py`、`item_structure_guard_service.py`、`item_structure_guard_interceptor.py`、`engineering_change_service.py`
  - `meta/services/item_structure_rule_engine.py`、`meta/api/engineering_change_api.py`、`meta/server.py`

## 1. 背景与目标

### 1.1 背景

上一轮研究列出了头部 PLM 的 6 项差距，其中第 1 项「配置与 effectivity 深度」和第 2 项「EBOM↔MBOM 双结构对账」最容易产生误判：两项在本项目都已有可运行实现，但能力边界与头部产品并不在同一层。

本 spec 基于代码事实做两件事：

1. 把「已有能力 / 真正缺口 / 不建议追」三层拆开，避免重复建设；
2. 给出可独立排期的 P2 / P3 / P4 方案，并明确数据模型、接口、迁移与测试。

**需要更正的一条此前结论**：此前回答称「与第 2 项 EBOM↔MBOM 双结构对账不重叠」并不准确。`engineering_change_service.diff_structures()` 已经实现同层 EBOM↔MBOM 对账，且支持从差异创建变更单并应用到生产 BOM。准确表述应为：**同层、同匹配键的对账已有；缺的是多层/路径级对账、派生与血缘、工厂级 MBOM 与 BOP。**

**v0.2 新增的两条前提更正**（来自代码复核）：

- 现有 `item_structure_explode_service.explode_structure()` 是「单层展开 + 虚拟件穿透」，不是无限深递归展开；多层对账必须新增递归 walker，不能改写现有 explode 语义。
- 守卫编号 R17/R18 已被基本单位换算守卫占用；effectivity 守卫使用 R19/R20。当前最新迁移为 `v697`，新增迁移从 `v698` 起。

**v0.3 新增的元数据模型驱动细化**：按仓库「YAML schema 唯一真源 → 声明门禁/schema_lint → 代码生成（DDL/快照/租户表/manifest）→ 迁移 → 运行时守卫 → CI 门禁」链路逐项核对，补全 `item_structure_line_effectivity` 完整声明、迁移契约（v698/v699）、守卫注册与表名解析防漂移、生成物门禁命令链及待确认决策点（详见 §6、§7.1、§9.3.1、§9.3.4、§9.5、§10）。

### 1.2 业务目标

- 对研发/工艺：明确「现在能回答什么、不能回答什么」，避免把 CPQ 选配误当 PLM 配置管理。
- 对变更管理：把对账从「同层行级」提升到「多层路径级」，降低漏改与错改。
- 对实施：给出不破坏现有行为的最小演进路径，P2 零 schema 改动。

### 1.3 涉众目标

| 涉众 | 目标 |
|---|---|
| 研发 / BOM 工程师 | 知道某日期/某序列号下到底用哪一版结构，以及为什么 |
| 工艺 / 制造工程师 | 快速定位 EBOM 与 MBOM 的差异，并能追溯到变更单 |
| 变更管理员 | 差异可解释、可复现、可导出为变更输入 |
| 订单 / 售前 | 继续使用现有选配求解，不受 effectivity 改造影响 |
| 实施 / 运维 | 升级可回滚，默认行为不变 |

### 1.4 术语与边界

| 术语 | 本 spec 口径 |
|---|---|
| 配置（CPQ 选配） | 按特征 + 规则求解出一个 `configuration` 实例，回答「客户选了什么」 |
| 配置管理（PLM CM） | 按 effectivity / revision rule 解析结构，回答「这一台/这一批/这个市场用哪版 BOM」 |
| effectivity | 结构行或结构版本的生效条件；本 spec 只讨论日期、序列号/MSN、批次/块、变型四类 |
| 对账（reconciliation） | 比较两套已存在的结构，输出差异；不自动改写 |
| 派生（derivation） | 从 EBOM 生成/同步 MBOM；本 spec 仅作为 P4 可选项 |
| 发生（occurrence） | 展开后位于某条路径上的具体结构行实例；同一 `component_item_id` 可在不同路径出现多次 |

### 1.5 非目标

- 不建设 CAD 数据管理、数据集/附件红线。
- 不建设工厂级 MBOM、多工厂替代结构。
- 不建设 BOP/工艺路线、工序资源与工时。
- 不建设多学科 BOM（机械/电子/软件统一结构）。
- 不引入独立工作流引擎；变更审批继续走现有工程变更单。
- 不把 `configuration` 改造成 effectivity 解析器；两者保持分层。

## 2. 需求类型概览

| 类型 | 适用 | 证据来源 |
|---|---|---|
| 业务需求 | 是 | 用户要求深化 D5/D2；研究文档第 4/6 节 |
| 涉众需求 | 是 | 研发/工艺/变更/订单四类角色诉求 |
| 解决方案需求 | 是 | 第 9 节 RFC |
| 功能需求 | 是 | 第 3 节 FR-D5 / FR-D2 |
| 非功能需求 | 是 | 第 4 节 NFR |
| 外部接口需求 | 是 | 第 5 节 IF |
| 迁移需求 | 是 | 第 6 节 TR |

## 3. 功能需求

### 3.1 D5：配置与 effectivity 深度

#### FR-D5-01：effectivity 解析视图（只读）

- **描述**：系统 MUST 在给定结构版本或物料 + 生效上下文时，返回每一行的「生效 / 不生效」判定及原因；不写库。
- **选择器口径**：
  - 结构版本：`structure_id`；
  - 或物料 + 用途：`item_id` + `usage`，可选 `alternative_no`；按现有 `_find_active_structure` 规则解析出唯一结构版本。
- **验收标准**：
  - 输入仅 `as_of` 时，行为与现有展开结果一致（回归不变）。
  - 输出每行至少包含 `line_id`、`included`、`reason_code`、`matched_window`。
  - 原因码至少覆盖：`IN_DATE_WINDOW`、`OUT_DATE_WINDOW`、`CONTEXT_MISSING`、`NO_MATCHING_WINDOW`、`DATE_GATE_FAILED`。
  - 解析判定统一走 P2 抽取的 `effectivity_resolver`，不得在 API 层另写一套判定。
- **优先级**：Must（P2）
- **类型映射**：解决方案 / 功能
- **来源**：用户要求；现有 `_covers` / `_explode` 已具备判定能力，但无解释出口。

#### FR-D5-02：序列号 / MSN / 批次 / 块 effectivity

- **描述**：系统 MUST 支持在结构行上声明非日期型 effectivity（serial / msn / block / lot），并支持同一行多个区间。
- **验收标准**：
  - 区间语义：
    - 两端与上下文值先做首尾空白裁剪（trim）。
    - 若两端与上下文值均为纯数字字符串，按数值比较；否则按大小写不敏感字典序比较。
    - 闭区间：`range_from <= value <= range_to`。
    - `range_from` 必填；`range_to` 为空表示无上限。
    - `range_from > range_to` 视为非法，保存时返回 400 `EFF_CONTEXT_INVALID`。
  - 同一行同一类型多个区间不得重叠；重叠时拒绝保存并返回 422 `EFF_RANGE_OVERLAP`。
  - 解析时同一组件在相同父级/相同匹配键下，同一上下文值同时命中多行时返回 409 `EFF_AMBIGUOUS`（或按显式优先级消解，见 TBD-1）。
  - 同一行同一类型多区间为 OR；不同类型之间为 AND。
- **优先级**：Must（P3）
- **类型映射**：解决方案 / 功能
- **来源**：Windchill `Serial / MSN / Block / Lot / Date`；Teamcenter units/date/market 上下文；SAP 时间区间 + `SERNR` 参数 effectivity。

#### FR-D5-03：上下文感知的解析链路

- **描述**：展开、选配校验、规则引擎、配置求解、结构对账 MUST 接受统一 `effectivity_context`；未提供时退化为仅日期。
- **验收标准**：
  - `effectivity_context = {as_of, serial_no, msn_no, block_no, lot_no, variant_values}`。
  - 只传 `as_of` 时，所有现有接口输出与改造前完全一致。
  - 某个类型有行数据但上下文缺失时，该行判定为不生效并给 `CONTEXT_MISSING` 警告，不报错。
  - 配置实例的上下文复用现有 `configuration.context_json`（`configuration.yaml` 中注释为「org_id / currency_code / order_date 等；不参与 hash」），不新建上下文表；`_compute_hash` 继续排除 `context_json`，`config_hash` 计算不变。
- **优先级**：Must（P3）
- **类型映射**：功能 / 系统集成
- **来源**：现有 `as_of` 已在 explode / select / rule engine / config solve / diff 贯通；`configuration.context_json` 已存在。

#### FR-D5-04：effectivity 冲突与歧义守卫

- **描述**：系统 MUST 在结构保存与解析两个时点检测三类冲突：同区间重叠、同一组件多行同时命中、结构头修订窗口重叠。
- **验收标准**：
  - 守卫编号：**R19**（同一 `line_id + effectivity_type` 区间重叠）、**R20**（同一组件在相同父级/匹配键下同一上下文命中多行）。R17/R18 保持现有基本单位换算守卫，不得占用。
  - 保存时区间重叠 → 422 `EFF_RANGE_OVERLAP`；解析时存量数据重叠 → 409 `EFF_RANGE_OVERLAP`。
  - 解析时多版本同时生效 → 409 `EFF_AMBIGUOUS`，返回命中的行/版本清单。
  - 结构头版本守卫沿用现有错误码：保存时 `item_structure_version_overlap`、解析时 `item_structure_version_ambiguous`；不得重命名或与 effectivity 错误码混用。
- **优先级**：Must（P3）
- **类型映射**：功能 / 质量
- **来源**：现有 `_find_active_structure` 已有版本歧义检测，但仅限结构头；SAP 变更号切片说明多版本并存是常态。

#### FR-D5-05：变型 effectivity（可选）

- **描述**：系统 MAY 支持按特征值表达式过滤结构行；该能力只做「结构过滤」，不替代现有配置求解。
- **验收标准**：
  - 表达式支持 `{attribute_code: [value...]}` 的 AND 语义；多值特征按「任一命中」。
  - 表达式引用不存在的特征时保存报 `EFF_CONTEXT_INVALID`。
  - 无变型上下文时，带变型 effectivity 的行判定为不生效并给警告。
- **优先级**：Could（P3，排在 FR-D5-02 之后）
- **类型映射**：功能
- **来源**：ENOVIA 的 variant/options effectivity；Aras Features/Options/Rules；本项目已有 `config_rule` 与特征值域，可复用元数据。

#### FR-D5-06：命名修订规则（可选）

- **描述**：系统 MAY 提供查询参数级修订规则 `latest_active` / `as_released` / `as_of`，不新建规则引擎。
- **验收标准**：
  - 默认 `latest_active` = 现有「status=active + 覆盖日期 + valid_from 倒序」行为。
  - `as_released` 仅选择 status=active 且已发布日期（现有 status 语义内）版本。
  - 不新增 `revision_rule` 表；不改变 `config_hash` 计算。
- **优先级**：Could（P4）
- **类型映射**：解决方案
- **来源**：Windchill/Teamcenter 的 Revision Rule 能力；本项目当前用隐式规则。

#### FR-D5-07：前端 effectivity 解释面板

- **描述**：结构详情/展开结果 MUST 提供「为什么这行生效/不生效」的可视化说明。
- **验收标准**：
  - 展示 effectivity 类型、区间、命中值、原因码。
  - 支持切换 `as_of` / 序列号 / 批次上下文并即时重算。
  - 不新增独立菜单；挂在现有结构详情页。
- **优先级**：Should（P2/P3）
- **类型映射**：功能 / 外部接口
- **来源**：现有结构详情页与展开视图。

### 3.2 D2：EBOM↔MBOM 双结构对账

#### FR-D2-01：多层结构对账

- **描述**：系统 MUST 在现有同层对账基础上，新增递归 walker 支持子装配层级，按「发生路径」匹配两套结构；不得改变现有 `explode_structure` / `explode_item` 的单层 + 虚拟件穿透语义。
- **前提事实**：现有 `explode_structure` 仅单层展开并只对 `is_phantom` 递归穿透；`select` 仅对 `option_class` 递归。多层对账需要独立 walker，源侧解析 `usage=engineering`、目标侧解析 `usage=production`。
- **验收标准**：
  - 支持 `max_depth`（默认 5，硬上限 10）与 `limit`（默认 5000，硬上限 20000）。
  - 请求超过硬上限 → 400 `EC_DIFF_DEPTH_EXCEEDED` / `EC_DIFF_LIMIT_EXCEEDED`；遍历达到 `limit` 时停止并返回 `truncated=true` + `limit_hit`，不报错。
  - 虚拟件（`phantom_flag`）无生效子结构时作为叶子节点，并给警告 `item_structure_phantom_without_structure`。
  - 非虚拟件子装配在任一侧无生效子结构时作为叶子节点，并给警告 `EC_DIFF_CHILD_STRUCTURE_MISSING`。
  - 两侧层级深度不一致时，较深侧未配对的行按新增/删除处理，不强行跨层配对。
  - 同一路径出现多行时报 409 `EC_DIFF_PATH_AMBIGUOUS`，并返回候选行；二级匹配出现多候选时进入顶层 `ambiguous` 列表。
  - 默认 `mode=single`（或省略 `mode`）时，输出与现有 `diff_structures` 完全一致。
- **优先级**：Must（P2）
- **类型映射**：功能 / 系统集成
- **来源**：Windchill BOM Transformer、Teamcenter BOM 管理的多层结构比较、Aras EBOM/MBOM reconciliation；现有 EC-1 仅单层。

#### FR-D2-02：对账比较维度扩展

- **描述**：系统 MUST 在现有 `qty_per / fixed_qty / valid_to / optional_flag` 之外，比较单位、组件修订、生效窗口、虚拟件、工序号与替代组。
- **验收标准**：
  - 输出 `changed_fields` 列表，至少覆盖：`qty_per`、`fixed_qty`、`optional_flag`、`valid_from`、`valid_to`、`uom_code`、`component_revision`、`phantom_flag`、`operation_seq`、`substitute_group_code`。
  - 字段可解析口径：
    - `uom_code`：结构行没有 `uom_code` 列；取组件物料 `items.base_uom`。结构头 `base_uom_id` 是结构自身基本单位，不是行单位，不得混用。
    - `component_revision`：本项目无独立 Item Revision 表，恒为不可解析。
    - `operation_seq` / `substitute_group_code`：仅在多层路径配对时比较。
  - 不可解析字段写入 `not_applicable_fields`，不误报差异。
  - 新增字段仅在 `mode=multi` 输出；`mode=single` 仍只比较现有 `DIFF_COMPARE_FIELDS`。
- **优先级**：Should（P2）
- **类型映射**：功能
- **来源**：头部 BOM 比较工具的字段覆盖；现有 `DIFF_COMPARE_FIELDS` 可扩展。

#### FR-D2-03：差异分类与汇总

- **描述**：系统 MUST 输出 `added / removed / modified / moved / ambiguous` 五类汇总，并保留行级明细。
- **验收标准**：
  - 现有方向保持不变：源 `usage=engineering`、目标 `usage=production`；源独有 → `line_type='add'`（需补到生产 BOM），目标独有 → `line_type='remove'`。
  - `line_type` 取值固定为 `{add, modify, remove}`；`change_kind` 取值固定为 `{added, removed, modified, moved}`。
  - `moved` 表示同一组件在层级中位置变化但父路径不同；仍放在 `line_type=modify` 下，通过 `change_kind=moved` 区分。
  - `summary.add / summary.modify / summary.remove` 按 `line_type` 计数；`summary.moved` 是 `modify` 的子集，不额外累加；`summary.ambiguous` 单列。
  - `moved` 不重复计入 `add/remove`；`moved` 且伴随字段变化时，`change_kind=moved` 且 `changed_fields` 照常填充。
  - `mode=single` 时 `summary` 严格保持 `{'add', 'modify', 'remove'}` 三个键；顶层 `ambiguous` 列表字段结构保持 `match_key`、`component_item_id`、`source_line_ids`、`target_line_ids`、`message`；`rows` 按 `line_no` 排序。
  - 汇总数与明细数一致；`ambiguous` 不计入前三类。
- **优先级**：Must（P2）
- **类型映射**：功能
- **来源**：Windchill「Detect and Resolve Discrepancies」、Teamcenter BOM 对账口径、SAP primary/secondary BOM comparison。

#### FR-D2-04：对账接口与界面

- **描述**：系统 MUST 扩展现有 diff 接口，并在前端提供多层差异树；不新建对账对象表。
- **验收标准**：
  - `POST /api/v1/engineering-changes/diff` 增加 `mode`、`max_depth`、`limit`、`effectivity_context`，默认值保持兼容。
  - 权限沿用 `engineering_change:read`。
  - 前端差异预览支持展开/折叠层级、按差异类型筛选、勾选行创建变更单。
  - 只读接口不落库、不触发变更单。
- **优先级**：Must（P2）
- **类型映射**：外部接口 / 功能
- **来源**：现有 `POST /diff` 与差异预览页。

#### FR-D2-05：EBOM→MBOM 派生（可选）

- **描述**：系统 MAY 提供显式「从 EBOM 派生 MBOM」动作，复制/转换结构行并保留来源血缘；不做自动双向同步。
- **验收标准**：
  - 幂等键：`(source_structure_id, source_line_id, target_structure_id)`。
  - 派生行带 `source_line_id` 与 `derived_from_structure_id`。
  - 派生不自动发布；目标结构仍需走现有变更/发布流程。
- **优先级**：Could（P4）
- **类型映射**：解决方案
- **来源**：Windchill eBOM→mBOM transformation、Aras MBOM derived from EBOM、Teamcenter EBOM/MBOM 统一 BOM 管理。

#### FR-D2-06：对账快照 / 基线（可选）

- **描述**：系统 MAY 保存对账结果快照，用于审计与「差异是否已闭环」追踪。
- **验收标准**：
  - 快照只读；可按时间与结构版本查询。
  - 与变更单关联时，记录 `change_id` 与关闭时间。
- **优先级**：Could（P4）
- **类型映射**：功能 / 质量
- **来源**：头部产品的差异审计与变更闭环；本项目现有基线快照仅覆盖变更单。

#### FR-D2-07：明确不做项

- **描述**：以下能力 MUST NOT 在本期实现：
  - 工厂级/多工厂 MBOM；
  - BOP/工艺路线与工序资源；
  - 多学科 BOM；
  - 自动双向同步（EBOM↔MBOM）。
- **优先级**：Won't（记录边界）
- **来源**：G4 §14.6 与本研究结论。

## 4. 非功能需求

### NFR-001：性能与规模

- **描述**：多层对账在 5,000 行、深度 5 的输入下应可交互使用。
- **测量**：p95 响应时间 ≤ 1.5s（本地 SQLite 基准）；超过 `limit` 截断并标记。
- **实现约束**：批量预取物料与结构数据，使用请求级缓存；避免逐行调用 `_component_warning` 形成 N+1 查询。
- **优先级**：Should

### NFR-002：向后兼容

- **描述**：不传新参数时，所有现有接口输出与改造前一致；`config_hash` 计算不变。
- **测量**：现有 diff / explode / config 契约测试全绿；新增参数默认值回归；`meta/tests/unit/test_engineering_change.py` 中既有精确断言（L493 与 L1063）不得修改。
- **优先级**：Must

### NFR-003：可解释性

- **描述**：每个「不生效/差异」判定必须给出机器可读原因码与人类可读消息。
- **测量**：原因码枚举在 YAML/常量中集中定义；前端不硬编码文案。
- **优先级**：Must

### NFR-004：审计与只读安全

- **描述**：解析与对账均为只读；不写业务表；权限沿用现有只读权限键。
- **测量**：接口层无 INSERT/UPDATE；审计日志记录查询上下文；effectivity resolve 使用 `item_structure:read`，diff 使用 `engineering_change:read`。
- **优先级**：Must

### NFR-005：可测试性

- **描述**：effectivity 解析与对账匹配算法必须可注入数据源、可单测。
- **测量**：新增算法均有纯函数/可覆写查询方法的单测；不依赖真实 DB。
- **优先级**：Must

## 5. 外部接口需求

### IF-001：effectivity 解析接口

- **类型**：API
- **入口**：`POST /api/v1/item-structures/effectivity/resolve`（新增路由；当前 `meta/api/` 无 `item_structure` 路由）
- **权限**：`item_structure:read`
- **请求**（选择器二选一：`structure_id`，或 `item_id` + `usage` + 可选 `alternative_no`）：

```json
{
  "structure_id": 123,
  "item_id": null,
  "usage": null,
  "alternative_no": null,
  "effectivity_context": {
    "as_of": "2026-12-06",
    "serial_no": "1001",
    "msn_no": null,
    "block_no": null,
    "lot_no": null,
    "variant_values": {"voltage": "220V"}
  }
}
```

- **响应**：结构头摘要 + 行数组（`line_id`、`component_item_id`、`included`、`reason_code`、`matched_window`、`warnings`）。
- **错误处理**：
  - `EFF_CONTEXT_INVALID`（400）：上下文格式非法、区间起止非法等。
  - `EFF_AMBIGUOUS`（409）：解析时同一组件多行同时命中。
  - `EFF_RANGE_OVERLAP`（422 保存时；409 解析时遇到存量重叠）。
  - 结构头多版本同时命中沿用 `item_structure_version_ambiguous`。
- **来源**：FR-D5-01/03/04。

### IF-002：多层对账接口（扩展现有）

- **类型**：API
- **入口**：`POST /api/v1/engineering-changes/diff`（保持原路径；现有 `meta/api/engineering_change_api.py` L132-151）
- **权限**：`engineering_change:read`
- **新增请求字段**：`mode`（`single` 默认 / `multi`）、`max_depth`、`limit`、`effectivity_context`。
- **响应新增字段**（仅 `mode=multi`）：
  - 顶层：`mode`、`truncated`；
  - 行级：`rows[].path`、`rows[].depth`、`rows[].change_kind`、`rows[].changed_fields`、`rows[].not_applicable_fields`；
  - 汇总：`summary.moved`、`summary.ambiguous`。
- **兼容性**：`mode=single`（或省略）时响应与现有 `diff_structures` 完全一致：不新增字段、不改字段含义、`summary` 仅含 `add/modify/remove`。
- **错误处理**：
  - `EC_DIFF_DEPTH_EXCEEDED`（400）：`max_depth` 超过硬上限 10。
  - `EC_DIFF_LIMIT_EXCEEDED`（400）：`limit` 超过硬上限 20000。
  - `EC_DIFF_PATH_AMBIGUOUS`（409）：同一路径出现多行。
  - 二级匹配多候选不报错，进入顶层 `ambiguous` 列表并计入 `summary.ambiguous`。
- **来源**：FR-D2-01/02/03/04。

### IF-003：前端入口

- **类型**：UI
- **入口**：结构详情页「生效性解释」抽屉；变更单差异预览页「多层」开关。
- **交互**：上下文切换即时重算；差异树可按类型筛选；勾选行沿用现有创建变更单流程。
- **来源**：FR-D5-07 / FR-D2-04。

## 6. 迁移需求

### TR-001：P2 零 schema 迁移

- **描述**：effectivity 解释视图与多层对账均为只读计算，不新增表/列。
- **策略**：直接发布；旧数据无需回填。
- **回滚**：回退代码即可。

### TR-002：P3 非日期 effectivity 子表

- **描述**：新增 `item_structure_line_effectivity` 子表；现有 `item_structure_line.valid_from/valid_to` 保留为日期闸门。
- **策略**：
  - 迁移号 `v698`（当前最新为 `v697__retire_alert_event_legacy_task_id.py`）；只建表 + 索引，无存量回填；同步新增 `meta/schemas/item_structure_line_effectivity.yaml`（声明见 §9.3.4）。
  - 表含 `tenant_id` 列由 `meta/core/schema_generator.py` 按 schema `tenancy: tenant` 自动注入（YAML 不写该字段）；复合索引 `(tenant_id, line_id, effectivity_type, range_from)`。索引在 YAML `indexes` 只写业务列 `[line_id, effectivity_type, range_from]`，由 `meta/core/schema_ddl/__init__.py` 为 tenant 表补 `tenant_id` 前导列并自动追加 `idx_<table>_tenant`；PG dialect 下 tenant 表所有索引以 `tenant_id` 为前导。
  - 查询必须走 `meta.core.tenant_sql_guard` 的 `apply_tenant_scope` / `tenant_condition`；新增 raw SQL 文件受 `meta/tests/service/tenant/test_tenant_paths_all.py`（`-k raw_sql`）零容忍约束。
  - DDL 以 `python -m meta.tools.sync_schema --generate` / `--generate --source postgresql` 重生成的 `meta/schemas/generated_schema.sql` 与 `generated_schema_pg.sql` 快照为准；禁止手改快照；不使用 `AUTOINCREMENT`。
  - 枚举与权限种子：在 v698 模块顶层导出 `ENUM_TYPES`（名称含 `ENUM`，被 `schema_lint` LINT-11 采集为 UD 真源）并通过 `_seed_helper.ensure_enum_types(conn, ENUM_TYPES)` 幂等播种 `effectivity_type` 枚举（`serial` / `msn` / `block` / `lot` / `variant`）；若 effectivity 子表开放通用 CRUD（`enableAutoCrud: true`），同时用 `ensure_permissions(conn, [...])` 播种 `item_structure_line_effectivity:{create,read,update,delete}` 4 条权限（`meta/config/seed_closure_baseline_20261216.json` 不覆盖新权限，v584 只播基线内权限）；若选择 `skip_generic_api: true` 仅走专用解析/维护端点，则无需新增权限键（见 TBD-7）。
  - 收益/回滚：`rollback()` 执行 `DROP TABLE`；按项目迁移规范在模块 docstring 标明 `[ALLOW_DESTRUCTIVE]`，并保留 `downgrade = rollback`。
- **迁移契约（v698 必须满足）**：
  - 沿用 `v697__retire_alert_event_legacy_task_id.py` 形态：模块 docstring（依据 / 内容 / 幂等 / 回滚 / `[ALLOW_DESTRUCTIVE]` 说明）、`MIGRATION_NAME`、`requires_tables()`（返回 `['item_structure_lines']`）、`prerequisites()`（返回空列表）、`migrate_conn(conn)`、`migrate(db_path, skip_backup=False)`、`rollback(db_path)`（并设 `downgrade = rollback`）、`verify_conn(conn)` / `verify(db_path)`、`migrate_pg(data_source)` 委托 `meta.migrations._pg_migration_shim.run_pg_migration_conn(data_source, migrate_conn)`。
  - 幂等：建表使用 `CREATE TABLE IF NOT EXISTS`、索引 `CREATE INDEX IF NOT EXISTS`、枚举/权限经 `ensure_*` 幂等写入；重复执行不报错且结果一致。
  - PG 限制：`_pg_migration_shim` 拒绝 `DROP TABLE` / `ALTER TABLE ... RENAME` 类重建语句；`migrate_conn` 本体只做 `CREATE ... IF NOT EXISTS`，不得包含重建逻辑；`migration_policy` / `migration_lint`（L1–L8）要求 `.py` 具备 `migrate(db_path, skip_backup=False)`、docstring、幂等、无 DROP 除非 `[ALLOW_DESTRUCTIVE]`、版本号唯一、`prerequisites` 存在、推荐 `verify`。
  - `verify_conn` 校验表、索引、`tenant_id` 列存在及枚举/权限已播种。
- **回滚**：`DROP TABLE item_structure_line_effectivity`（SQLite 下不重建主表）；已有结构行无影响。

### TR-003：P4 派生血缘列（可选）

- **描述**：如实施 FR-D2-05，在 `item_structure_line` 增加 `source_line_id`、`derived_from_structure_id` 两个可空列，并在 YAML 增加对应字段与 `relations` 真外键。
- **策略**：迁移号 `v699`；存量 NULL；`prerequisites()` 返回 `['v698__...']`；`requires_tables()` 返回 `['item_structure_lines']`；`migrate_conn` 用 `PRAGMA table_info` / `add_column` 幂等加列（列已存在即 skip），不手写与快照不一致的 DDL；`verify` 只校验列存在。
- **回滚**：沿用现有口径（SQLite 保留列、不改存量值）；迁移 docstring 中写明回滚口径。

## 7. 约束与假设

### 7.1 技术约束

- 现有 `_covers(as_of, from, to)` 为闭区间；新 effectivity 必须保持同一口径。
- **统一解析器（P2 第一步）**：当前日期判定与结构解析在多个服务重复实现，必须先抽取 `effectivity_resolver` 收敛，不得继续复制：
  - `item_structure_explode_service.py`：`_covers`（L62-69）+ `_find_active_structure`（L362-381）；
  - `item_structure_select_service.py`：`_covers`（L57-64）+ `_find_active_structure`（L445-467）；
  - `item_structure_rule_engine.py`：从 select 导入 `_covers`（L41）+ 自有 `_find_active_structure`（L696-716）；
  - `engineering_change_service.py`：从 explode 导入 `_covers`（L35），在 L453/L458 使用；
  - `item_structure_baseline_service.py`：`_find_active_structure`（L356-365）已委托 select，保留委托。
  - `equipment_bom_service.py` 的 `_covers` 属设备 BOM 域，语义不同，不纳入本次合并。
- 现有结构解析入口是 `_find_active_structure` + `_explode`，新上下文必须从这两个入口贯通，避免旁路。
- 迁移必须走 `sync_schema --generate` 快照与现有迁移脚本规范；不得手写与快照不一致的 DDL。
- 元数据模型约束（v0.3 核对）：
  - YAML 是唯一真源；`generated_schema.sql`、`generated_schema_pg.sql`、`meta/core/tenant_tables_generated.py`、`meta/core/backend_manifests/*.json`、`meta/generated/rule_catalog.json` 均为生成物，禁止手改，需按 §9.5 命令链重建。
  - 枚举字段必须通过 `schema_lint` LINT-2（`enum_values` 配 `value_help.source.type: enum` + `enum_type_id`）与 LINT-11（`enum_values` 代码集合与迁移模块顶层 `ENUM*` 导出真源一致，或显式 `allow_subset: true` 且为子集）；不得通过 `schema_lint_baseline.json` 豁免新字段。
  - 租户分类以 `meta/config/tenancy_policy.yaml` 为准：新表显式 `tenancy: tenant`（或按 policy 缺省 tenant），须通过 `masterdata_lint --rule MDL-05,MDL-06,MDL-07` 与 `gen_tenant_tables.py --check`；`metadata_gate` 与 CI `schema-check.yml` 均含相应门禁。
  - `meta/services/*.py` 不得新增 `*_TABLE = '字面量'` 表名常量（`platform_check.collect_table_const` ERROR 阻断，`meta/config/platform_baseline.json` 只降不升）；新守卫代码引用 effectivity 表必须用 `MetadataResolver.table_name('item_structure_line_effectivity', 'item_structure_line_effectivities')`（先例 `asset_task_service.py`）。
  - `validation_guards` 的 handler 必须可解析（`module:callable`）并与 `meta/generated/rule_catalog.json` 同步（`rule_model_audit --strict` / DTBO-09）；`meta/services` 下守卫模块必须出现在某 YAML `validation_guards` 或 `meta/config/domain_tx_bo_governance.yaml` 的 `guards.modules_baseline`（当前为空，不得新增基线）。守卫服务内新增匹配 `*_RULE*` 的模块级常量须能映射到已声明 `validation_guards` slug。
  - 新增 raw SQL 必须带租户谓词或走 `tenant_sql_guard`；`scripts/check_db_ssot.py --check`（R1–R7）与 `db_ssot_baseline.json` 只降不升。
  - 测试唯一入口 `python d:\filework\test.py ...`（Linux 环境等价 `python3 scripts/test_entry.py ...`），禁止直接 `pytest` 或 `python -m pytest`。

### 7.2 业务约束

- 现有 `explode_item` 只解析 `usage=production`；D2 多层对账按侧分别解析：源 `usage=engineering`、目标 `usage=production`。
- 变更生效继续以工程变更单为准；effectivity 不替代变更审批。
- 组件修订本项目的粒度有限（不建独立 Item Revision 表），D2 的 `component_revision` 比较恒降级为 `not_applicable`。
- 非日期 effectivity 区间比较口径：trim 后纯数字按数值、其余按大小写不敏感字典序；闭区间；`range_from` 必填。

### 7.3 假设

- `effectivity_context` 的序列号/批次由上游（订单、工单、库存）提供，本项目只消费，不负责生成。来源：假设。
- 头部产品能力表述以官方帮助为准，具体版本差异按 TBD-5 复核；研究证据级别与检索限制见 `research-plm-effectivity-mbom-head-products-2026-12-28.md`。来源：研究文档 + 官方链接。
- 现有 `diff_structures` 的匹配键（`component_item_id + substitute_group_code + operation_seq`）是业务认可口径。来源：G4 §9.1。

## 8. 优先级与里程碑

| ID | 需求 | 优先级 | 理由 |
|---|---|---|---|
| FR-D5-01 | effectivity 解释视图 | Must / P2 | 零 schema，最快提升可解释性 |
| FR-D5-02 | 序列号/批次 effectivity | Must / P3 | 真正的头部差距，需子表 |
| FR-D5-03 | 上下文贯通 | Must / P3 | 与 FR-D5-02 同批 |
| FR-D5-04 | 冲突守卫 | Must / P3 | 数据正确性前置 |
| FR-D5-05 | 变型 effectivity | Could / P3 | 复用特征元数据，价值待验证 |
| FR-D5-06 | 命名修订规则 | Could / P4 | 现有隐式规则已够用 |
| FR-D2-01 | 多层对账 | Must / P2 | 当前单层对账最大短板 |
| FR-D2-02 | 比较维度扩展 | Should / P2 | 与多层同批 |
| FR-D2-03 | 差异分类汇总 | Must / P2 | 前端与变更单依赖 |
| FR-D2-04 | 接口与界面 | Must / P2 | 复用现有入口 |
| FR-D2-05 | EBOM→MBOM 派生 | Could / P4 | 先对账后派生，避免过早固化 |
| FR-D2-06 | 对账快照 | Could / P4 | 审计需求明确后再做 |

- 里程碑 1（P2，零 schema）：FR-D5-01、FR-D5-07、FR-D2-01~04。
- 里程碑 2（P3，v698）：FR-D5-02~04，FR-D5-05 可选。
- 里程碑 3（P4，v699 起）：FR-D5-06、FR-D2-05/06，按业务触发。

## 9. 变更 / 设计方案（RFC）

### 9.1 现状分析（As-Is）

#### D5 现状

| 能力 | 代码落点 | 事实 |
|---|---|---|
| 结构头字段 | `item_structure.yaml`：`usage` L123、`base_uom_id` L205、`status` L341、`valid_from` L367、`valid_to` L382、`sharing: tenant` L539（`tenant_id` 列由 `meta/core/schema_generator.py` L166-175 自动注入，YAML 无独立字段） | 版本级生效窗口；`base_uom_id` 是结构自身基本单位 |
| 结构行字段 | `item_structure_line.yaml`：`valid_from` L296、`valid_to` L311、`operation_seq` L326、`phantom_flag` L342、`substitute_group_code` L358 | 发生级日期窗口，单区间；无 `uom_code` / `component_revision` 列 |
| 日期判定 | `item_structure_explode_service.py` `_covers`（L62-69） | 闭区间 |
| 版本解析 | 同文件 `_find_active_structure`（L362-381） | `status=active` + 覆盖 `as_of`，`valid_from` 倒序；多命中报 `item_structure_version_ambiguous` |
| 单层展开 | 同文件 `explode_structure`（L80）、`explode_item`（L125）、`_explode`（L167-272） | 单层展开；仅对 `is_phantom` 递归穿透（L206-227）；`_component_warning`（L290）存在逐行 N+1 |
| 选配求解 | `item_structure_select_service.py` `select`（L101）、`_covers`（L57-64）、`_find_active_structure`（L445-467） | 仅对 `option_class` 递归（L219-237）；路径格式 `L{line_no:04d}` |
| 配置服务 | `item_structure_config_service.py` `describe` L194、`validate` L267、`solve` L566、`_compute_hash` L764 | 接受 `as_of`；上下文存 `configuration.context_json`（`configuration.yaml` L289-294，写入 L611/L670）；`_compute_hash` 排除上下文 |
| 规则引擎 | `meta/services/item_structure_rule_engine.py` `evaluate` L102、`_find_active_structure` L696-716 | 从 select 导入 `_covers`（L41） |
| 结构头守卫 | `item_structure_guard_service.py`：R17 L28/L452、R18 L30/L474、`item_structure_version_overlap` L204-219 | R17/R18 已被基本单位换算守卫占用 |

结论：**日期 effectivity 已端到端实现**，不是「只有字段没有解析」。缺口是序列号/MSN/批次/块/变型、显式修订规则与解释出口；同时存在多处重复的 effectivity 判定逻辑需要收敛。

#### D2 现状

| 能力 | 代码落点 | 事实 |
|---|---|---|
| 同层对账 | `engineering_change_service.py` `diff_structures`（L427-512）、`_diff_row`（L522） | 源 `usage=engineering`、目标 `usage=production`，只比较直接行 |
| 匹配键 | 同文件 `_match_key` L174、`_key_of` L180、`_normalize` L186 | `component_item_id + substitute_group_code + operation_seq` |
| 比较字段 | 同文件 `DIFF_COMPARE_FIELDS`（L119） | `('qty_per', 'fixed_qty', 'valid_to', 'optional_flag')` |
| 方向与汇总 | 同文件 `diff_structures` | 源独有 → `line_type='add'`（需补到生产），目标独有 → `remove`；`summary` 严格 `{'add','modify','remove'}`；顶层 `ambiguous` 含 `match_key`、`component_item_id`、`source_line_ids`、`target_line_ids`、`message`；`rows` 按 `line_no` 排序 |
| 歧义检测 | 同文件 | 同键多行标记 `ambiguous` |
| 接口 | `meta/api/engineering_change_api.py` L132-151 | `POST /api/v1/engineering-changes/diff`，`@require_permission('engineering_change:read')`，只传 source/target/as_of |
| 差异转变更 | `create_change` L557、`apply` L1196、`apply_due` L1292、`where_used` L1480 | 勾选差异创建变更单并应用到生产 BOM |
| 既有契约断言 | `meta/tests/unit/test_engineering_change.py` L493、L1063 | 对 `summary` / 行结构做精确断言，改造必须保持 |

结论：**同层对账已实现且已闭环到变更单**。缺口是多层/路径级、比较维度、派生血缘、工厂/BOP。

### 9.2 目标状态

- D5：在现有日期闸门之上增加「非日期 effectivity 子表 + 统一上下文」，解析链路全部走同一入口；默认行为不变。
- D2：在现有单层对账之上新增递归 walker 实现「多层路径匹配 + 扩展比较维度」，保持只读与现有接口兼容；派生作为独立可选项。
- 两者都不新增独立领域对象（不建 MBOM 对象域、不建 Revision Rule 引擎）。

### 9.3 详细设计

#### 9.3.1 D5 effectivity 模型

**方案选择**：日期窗口继续放在 `item_structure_line`；非日期 effectivity 放子表 `item_structure_line_effectivity`。理由：

- 日期语义已有且被多处消费，迁移风险最低；
- 序列号/批次天然是 1:N（一行多区间），子表更合适；
- 避免把结构行表变成稀疏宽表。

子表建议字段：

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | integer | 主键（不使用 AUTOINCREMENT） |
| `tenant_id` | integer | 由 `schema_generator` 按 `tenancy: tenant` 自动注入（YAML 不声明）；NOT NULL DEFAULT 1；租户隔离 |
| `line_id` | integer | 外键 → `item_structure_lines.id`，级联删除 |
| `effectivity_type` | string | `serial` / `msn` / `block` / `lot` / `variant` |
| `range_from` | string | 区间起点（serial/msn/block/lot），必填 |
| `range_to` | string | 区间终点；空 = 无上限 |
| `variant_expr` | json | 变型表达式，仅 `variant` 使用 |
| `seq` | integer | 同类型多区间排序 |
| `note` | string | 备注 |

索引：复合索引 `(tenant_id, line_id, effectivity_type, range_from)`。

**区间比较口径**：

1. 两端与上下文值先 trim；
2. 若两端与上下文值均为纯数字字符串，按数值比较；否则按大小写不敏感字典序比较；
3. 闭区间；`range_from` 必填；`range_to` 为空表示无上限；
4. `range_from > range_to` 保存时返回 400 `EFF_CONTEXT_INVALID`。

**解析优先级（单行）**：

1. 日期字段作为粗粒度闸门：若 `valid_from/valid_to` 存在且 `as_of` 不覆盖 → 直接不生效（`DATE_GATE_FAILED`）。
2. 对每种非日期类型：
   - 若该行有该类型区间，且上下文提供了对应值 → 命中任一区间则通过，否则不生效（`NO_MATCHING_WINDOW`）。
   - 若该行有该类型区间，但上下文缺失 → 不生效 + `CONTEXT_MISSING` 警告。
   - 若该行没有该类型区间 → 该类型不限制。
3. 多类型之间为 AND；同类型多区间为 OR。
4. 变型：无变型上下文时，带 `variant` 区间的行不生效 + 警告；无 `variant` 区间的行不受影响。

**守卫**：

- R19：同一 `line_id + effectivity_type` 的区间不得重叠（闭区间）；保存时 422 `EFF_RANGE_OVERLAP`，解析时存量重叠 409 `EFF_RANGE_OVERLAP`。
- R20：同一组件在相同父级/相同匹配键下，同一上下文值不得命中多行；否则解析返回 409 `EFF_AMBIGUOUS`。
- 保存与解析两处都校验；解析侧只报错不写库。
- 结构头多版本并存沿用现有 `item_structure_version_overlap`（保存）与 `item_structure_version_ambiguous`（解析），不重命名。

**上下文复用**：配置实例的上下文继续存 `configuration.context_json`；`_compute_hash` 已排除上下文，`config_hash` 计算不变；不新建上下文表。

**修订规则**：不建表。默认口径写入文档：`latest_active` = `status=active` + 覆盖日期 + `valid_from` 倒序取首个。查询参数可扩展，但一期不实现 `as_released`。

#### 9.3.2 D2 多层对账

**前提**：现有 `explode_structure` / `explode_item` 是单层展开 + 虚拟件穿透，不承担多层对账；新增递归 walker 不改变现有展开语义。

**输入**：`source_structure_id`（engineering）、`target_structure_id`（production）、`as_of`、`effectivity_context`、`max_depth`、`limit`、`mode`。

**walker 规则**：

1. 源侧按 `usage=engineering`、目标侧按 `usage=production` 分别解析结构版本；逐层按 `effectivity_context`（默认仅日期）过滤生效行。
2. 虚拟件（`phantom_flag`）无生效子结构时作为叶子节点，并给警告 `item_structure_phantom_without_structure`。
3. 非虚拟件子装配在任一侧无生效子结构时作为叶子节点，并给警告 `EC_DIFF_CHILD_STRUCTURE_MISSING`。
4. 两侧层级深度不一致时，较深侧未配对的行按新增/删除处理，不强行跨层配对。
5. 请求超过硬上限（`max_depth > 10`、`limit > 20000`）→ 400 `EC_DIFF_DEPTH_EXCEEDED` / `EC_DIFF_LIMIT_EXCEEDED`；遍历达到 `limit` 时停止并返回 `truncated=true` + `limit_hit`，不报错。
6. 批量预取物料与结构数据，使用请求级缓存，避免逐行 N+1（`_component_warning` 同理）。

**发生列表字段**：

- `path`：以「组件链 + 同级同父出现序号」为主键，例如 `ITEM_A[0]/ITEM_B[1]`；`line_no` 仅用于展示与兜底，不单独作为主键。真实 BOM 上的稳定性列入 TBD-2。
- `depth`；
- `key`：沿用 `component_item_id + substitute_group_code + operation_seq`。

**匹配步骤**：

1. 一级匹配：`path` 完全相同 → 配对。
2. 二级匹配：未配对的同父级行按 `key` 配对 → `change_kind=moved`。
3. 剩余：源侧有 → `line_type='add'`（`change_kind=added`），目标侧有 → `line_type='remove'`（`change_kind=removed`）。
4. 配对行逐字段比较 → 字段有变化时 `line_type='modify'`、`change_kind=modified` + `changed_fields`；若同时为移动行则 `change_kind=moved` 且保留 `changed_fields`。
5. 同一步骤内同一 `path` 多行 → 409 `EC_DIFF_PATH_AMBIGUOUS`，返回候选，不强行配对。
6. 二级匹配出现多候选 → 进入顶层 `ambiguous` 列表并计入 `summary.ambiguous`，不强行配对。

**差异类型与汇总**：

- `line_type ∈ {add, modify, remove}`；`change_kind ∈ {added, removed, modified, moved}`。
- `moved` 仍放在 `line_type=modify` 下，通过 `change_kind` 区分。
- `summary.add / summary.modify / summary.remove` 按 `line_type` 计数；`summary.moved` 是 `modify` 的子集，不额外累加；`summary.ambiguous` 单列。
- `moved` 不重复计入 `add/remove`。

**比较字段**：在现有 `qty_per / fixed_qty / valid_to / optional_flag` 基础上，`mode=multi` 增加 `valid_from`、`uom_code`、`component_revision`、`phantom_flag`、`operation_seq`、`substitute_group_code`。

- `uom_code` 取组件物料 `items.base_uom`；结构头 `base_uom_id` 是结构自身基本单位，不是行单位；无法解析时写入 `not_applicable_fields`。
- `component_revision` 在本项目无独立 Item Revision 表，恒为 `not_applicable`。
- `operation_seq` / `substitute_group_code` 仅在多层路径配对时比较。

**兼容性**：

- `mode=single`（或省略）时，响应与现有 `diff_structures` 完全一致：`summary` 严格 `{'add','modify','remove'}`，不输出 `mode` / `truncated` / `path` / `depth` / `change_kind` / `changed_fields` / `not_applicable_fields` / `summary.moved` / `summary.ambiguous`；顶层 `ambiguous` 字段结构不变；`rows` 按 `line_no` 排序；既有精确断言（`meta/tests/unit/test_engineering_change.py` L493、L1063）不得修改。
- 所有新增字段仅在 `mode=multi` 输出。

**派生（P4，可选）**：`derive_mbom(source_structure_id, target_structure_id, mode)` 复制行并写入 `source_line_id / derived_from_structure_id`；幂等键 `(source_structure_id, source_line_id, target_structure_id)`；不自动发布、不双向同步。

#### 9.3.3 统一 effectivity 解析器与接口兼容

**effectivity_resolver 抽取（P2 第一步）**：

- 统一承载：日期闸门、非日期区间判定、上下文缺失处理、原因码输出、结构版本解析（`_find_active_structure`）。
- 迁移现有重复实现：explode、select、`item_structure_rule_engine`、engineering_change 改为调用同一解析器；baseline 保留对 select 的委托；`equipment_bom_service.py` 不合并。
- 解析器提供可注入数据源接口，便于单测；不改变现有只读语义。

**接口与权限**：

- 现有 `POST /api/v1/engineering-changes/diff` 默认 `mode=single`，响应结构不删字段、不改字段含义；仅新增可选字段，权限沿用 `engineering_change:read`。
- 新增 `POST /api/v1/item-structures/effectivity/resolve`（当前 `meta/api/` 无 `item_structure` 路由），权限 `item_structure:read`；两个权限键均已存在于 `meta/config/seed_closure_baseline_20261216.json`。
- 新 effectivity 解析接口独立，不改现有 explode / config 接口路径；内部共用同一解析器。
- 前端旧页面不传新参数时行为不变；新页面按需开启 `mode=multi` 与解释面板。
- **Blueprint 注册（v0.3 补充）**：新增 resolve 路由需新建 blueprint（建议 `meta/api/item_structure_effectivity_api.py`），并在 `meta/server.py` 的 waitress 入口与 `app_builder` 两处同址注册（先例 `configuration_bp` / `engineering_change_bp`）。权限拦截器 `permission_interceptor.py` 只拦截 `crud_*` 动作（按 `{object_type}:{suffix}` 校验），自定义 POST resolve 必须在路由上显式 `@require_permission('item_structure:read')`（先例 `engineering_change_api.py` L132-151）。
- **守卫注册（v0.3 补充）**：
  - R19/R20 同时落在 `item_structure_guard_service.py`（新增校验方法，如 `validate_effectivity_write`）与 `item_structure_guard_interceptor.py`（新增 `EFFECTIVITY_OBJECT = 'item_structure_line_effectivity'` 常量、纳入 `should_execute`、`before_action` 分派、`_effective_data` 合并旧行）。
  - 写入 effectivity 子表时经 `EFFECTIVITY_OBJECT` 分派执行 R19 区间重叠校验；保存结构行时的多行命中歧义由解析/保存侧执行 R20。
  - 守卫服务引用 effectivity 表名必须用 `MetadataResolver.table_name(...)`，不得新增 `*_TABLE = '字面量'` 常量（见 §7.1）。
  - 若在新 YAML 声明 `validation_guards`，按 `config_rule.yaml` 形态书写 `{id, type: guard_rule, handler: "meta.services.item_structure_guard_interceptor:ItemStructureGuardInterceptor.before_action", trigger: [before_create, before_update], severity: "error", message: "..."}`（以及 service 侧 handler），保证 `module:callable` 可解析、slug 与 DTBO-09 扫描一致，并重建 `meta/generated/rule_catalog.json`（`rule_model_audit --strict` / `domain_tx_bo_gate` 会校验）。
  - 已知边界：interceptor 只覆盖 `bo_api` 写路径，`manage_api` 与 Excel 导入绕过守卫，与现有 R17/R18 守卫边界一致；解析侧 R20 兜底不依赖写入路径。

#### 9.3.4 元数据模型变更清单（v0.3 新增）

**A. 新增 `meta/schemas/item_structure_line_effectivity.yaml`**

顶层声明（与前序配置子表 `item_structure_attribute.yaml` / `config_rule_term.yaml` 保持同一写法）：

- 标识：`id: item_structure_line_effectivity`、`name`、`table_name: item_structure_line_effectivities`（单复数命名见 TBD-8）、`description`、`parent_object: item_structure_line`、`aspects: [audit_aspect]`。
- 层级与删除：`hierarchy: {enabled: true, parent_field: line_id}`；`deletion_policy: {id: cascade, mode: cascade, restrict_on: [], cascade_delete: []}`。
- 审计：标准 `audit` 全块（create / update / delete / associate / dissociate，参照 `item_structure_attribute.yaml` / `config_rule_term.yaml`）。
- 语义与租户：`semantics: {category: core_entity}`；显式 `tenancy: tenant`（符合 `meta/config/tenancy_policy.yaml`，与 `master_data_profile.sharing` 若声明时一致，MDL-05）。**不声明** `master_data_profile`（非主数据 BO，按现有配置子表先例）、**不声明** `temporal_semantics`（字段为 `range_from/range_to` 而非 `valid_from`，声明会触发声明一致性错误，日期/区间语义由本 spec 口径承载）。
- 字段（YAML 不写 `tenant_id`，由 `schema_generator` 自动注入）：

| 字段 | 类型 | 约束与元数据 |
|---|---|---|
| `id` | integer | 主键；不使用 AUTOINCREMENT |
| `line_id` | integer | required；`semantics.display.type: association`，`target_type: item_structure_line`；`ui.relation: item_structure_line` |
| `effectivity_type` | string | required；`enum_values: [serial, msn, block, lot, variant]`；`value_help.source: {type: enum, enum_type_id: effectivity_type, sort_by: sort_order}`；`behavior: {validation: true, binding_strength: strict}`；`ui.widget: select`（通过 LINT-2） |
| `range_from` | string | required；trim 后非空 |
| `range_to` | string | nullable；空 = 无上限 |
| `variant_expr` | json | nullable；仅 `variant` 使用 |
| `seq` | integer | required；default 1；`numeric_range` 约束（最小 1） |
| `note` | string | nullable；max_length 255 |

- 索引：`idx_item_structure_line_effectivity_range`，`fields: [line_id, effectivity_type, range_from]`（tenant 前导列与 `idx_<table>_tenant` 由 `schema_ddl` 自动补齐，YAML 不写 `tenant_id`）。
- 关系：`relations` 声明真外键 `line_id → item_structure_lines.id`（`type: reference` + 显式 `source_field: line_id`，参照 `item_structure_line.yaml` / `config_rule_term.yaml` 写法）。
- `ui_view_config`：`skip_auto_menu: true`；`list`（列引用本对象字段 + 系统字段）与 `form`（字段分组）仅引用本 YAML 已声明字段与系统字段（受 `validate_ui_view_config.py` 字段引用校验）；是否挂父对象 `child_sections` 与通用 CRUD 开关见 TBD-7。
- 可选 `validation_guards`：如需登记 R19 handler，按 `config_rule.yaml` 形态声明并同步 `rule_catalog.json`（见 §9.3.3）。

**B. 修改 `meta/schemas/item_structure_line.yaml`**

- `ui_view_config.child_sections` 增加挂载 `item_structure_line_effectivity`：`display: tab`、`pageSize: 10`、`useMetaList: true`、`enableDetail: true`、`enableAutoCrud: true`、`rowMutability: fullEditable`（与 `item_structure.yaml` 挂 `item_structure_line` / `item_structure_attribute` / `config_rule` 写法一致；父字段由子对象 `ui.relation=item_structure_line` 推断）。若 TBD-7 选择 `skip_generic_api: true`，则相应调整挂载配置。
- P4（TR-003 / FR-D2-05）新增字段 `source_line_id`（integer nullable）与 `derived_from_structure_id`（integer nullable），并新增 `relations` 真外键（`source_line_id → item_structure_line`、`derived_from_structure_id → item_structure`）；字段经 `ui_view_config` 引用时须先落入 YAML 字段清单。
- 本需求无新布尔字段，不触发 LINT-6（新增布尔字段必须 `is_` 前缀）。
- 现有 `item_structure_line.yaml` 无 `tenancy` / `master_data_profile` / `validation_guards`（其守卫登记在 `item_structure.yaml`），本次改动不新增 `validation_guards` 到 line YAML；如需补充 schema 元数据，保持与 `item_structure.yaml` 既有登记一致。

**C. 枚举与权限种子**

- 枚举 `effectivity_type`：v698 迁移模块顶层导出 `ENUM_TYPES = [('effectivity_type', 'Effectivity Type', (('serial', '序列号', 'Serial'), ('msn', '制造商序列号', 'MSN'), ('block', '块', 'Block'), ('lot', '批次', 'Lot'), ('variant', '变型', 'Variant')))]` 并 `ensure_enum_types(conn, ENUM_TYPES)`；字段 `enum_values` 代码集合必须与 UD `enum_values` 代码集合相等（否则使用 `value_help.source.allow_subset: true` 声明子集，见 TBD-9）；`ensure_enum_types` 以 `enum_types(id, name, category='business', mutability='extensible', ...)` + `enum_values(enum_type_id, code, name, name_en, sort_order, is_active, is_system)` 写入，幂等可重跑。
- 权限：若 `child_sections` 启用通用 CRUD（`enableAutoCrud: true`），v698 通过 `ensure_permissions` 播种 `item_structure_line_effectivity:{read,create,update,delete}`；`item_structure:read` / `engineering_change:read` 已在 `seed_closure_baseline_20261216.json`，不得改动基线；角色授权沿用现有权限分配机制（见 TBD-7）。
- 数据种子完备性：`meta/config/bo_seed_requirements.yaml` 未登记 `item_structure` / `item_structure_line`，新子表未登记默认 WARN（`META_COMPLETENESS_UNREGISTERED=error` 时才 ERROR）；按现有配置子表先例默认不登记（见 TBD-10）。

### 9.4 备选方案

| 方案 | 优点 | 缺点 | 结论 |
|---|---|---|---|
| D5 全部字段塞进 `item_structure_line` | 改动小 | 稀疏列多、无法多区间、类型扩展差 | 拒绝 |
| D5 子表（推荐） | 1:N、类型可扩展、主表稳定 | 多一次 join | 采用 |
| D5 JSON 单列 | 灵活 | 无法索引区间、校验弱 | 拒绝 |
| D2 只做单层增强 | 成本最低 | 无法发现子装配差异 | 拒绝 |
| D2 新增递归 walker（不改变现有 explode 语义），复用 diff 比较/汇总与接口；零 schema | 复用现有 diff、路径可解释、兼容单层 | 需处理路径匹配与歧义 | 采用 |
| D2 直接做 EBOM→MBOM 派生 | 一步到位 | 过早固化、易产生双写 | 延后到 P4 |
| D2 双向同步 | 表面自动 | 冲突不可控、审计差 | 拒绝 |

### 9.5 实施与迁移计划

**实施顺序**：

1. P2：抽取统一 `effectivity_resolver`（纯函数 + 可注入数据源）；接 `describe` 解释接口；新增 effectivity resolve 路由与权限（蓝图双址注册，见 §9.3.3）；扩展 `diff_structures` 为多层模式（新增递归 walker，默认 `mode=single` 完全兼容）。
2. P3：新增 `item_structure_line_effectivity.yaml` 并修改 `item_structure_line.yaml`（§9.3.4）；按下方命令链生成快照/租户清单/manifest；`v698` 建子表 + 枚举/权限种子；保存/解析守卫（R19/R20）与拦截器/服务注册；上下文贯通 explode / select / rule engine / config solve / diff。
3. P3 可选：变型 effectivity。
4. P4 可选：命名修订规则、派生（`v699` 血缘列 + YAML relations）、对账快照。

**元数据生成物与门禁命令链（v0.3 新增，实施时按序执行）**：

1. `python -m meta.tools.schema_lint`（LEX/声明/UD 枚举一致性；不得抬高 `schema_lint_baseline.json`）。
2. `python -m meta.tools.sync_schema --diff` 检查差异，`python -m meta.tools.sync_schema --execute` 应用，再 `python -m meta.tools.sync_schema --generate` 与 `python -m meta.tools.sync_schema --generate --source postgresql` 重建双源快照（禁止手改 `generated_schema.sql` / `generated_schema_pg.sql`）。
3. `python -m meta.tools.sync_schema --check --against snapshot` 与 `... --check --against snapshot --source postgresql`（CI `schema-check.yml` 同款双源检查）。
4. `python tools/gen_tenant_tables.py` 重生成 `meta/core/tenant_tables_generated.py`（将含 `item_structure_line_effectivities`），随后 `python tools/gen_tenant_tables.py --check`。
5. 如新增/调整测试注册或后端清单，`python scripts/gen_backend_manifests.py --write` 后 `... --check`（`meta/core/backend_manifests/*.json` 为生成物）。
6. `python meta/tools/validate_ui_view_config.py` 校验新 YAML 的 `ui_view_config`（字段引用、widget 词表、`child_object` 存在性）。
7. `python -m meta.tools.declaration_gate` 与 `python -m meta.tools.metadata_gate`（全量步骤顺序：`declaration_gate`、`schema_lint`、`masterdata_declaration_lint`、`identity_contract`、`sync_schema_sqlite`、`sync_schema_pg`、`drift_check`、`capability_matrix`、`migration_equivalence`、`rule_model_audit`、`gate_readiness`、`migration_policy`、`migration_lint`、`masterdata_meta_gate`、`masterdata_lint`、`masterdata_confirmations`、`transaction_meta_gate`、`domain_tx_bo_gate`、`ptom_gate`；至少执行 `--steps declaration_gate,schema_lint,masterdata_declaration_lint,sync_schema_sqlite,sync_schema_pg,migration_policy,migration_lint,domain_tx_bo_gate`）。迁移期可用 `python -m meta.tools.metadata_gate --steps migration_policy,migration_lint` 先验。
8. 若新增 `validation_guards` 条目，重建 `meta/generated/rule_catalog.json` 并跑 `python -m meta.tools.rule_model_audit --strict`；如修改数据库/租户清单相关文件，跑 `python scripts/check_db_ssot.py --check`（R1–R7 后端泄漏/硬编码，`docs/specs/spec-tenant-pg-rls-2026-12-16/db_ssot_baseline.json` 只降不升）。
9. 相关测试：租户分类/单源 `meta/tests/service/tenant/test_tenant_classification_single_source.py`、`meta/tests/service/tenant/test_tenant_core_all.py::test_every_table_is_classified`、`meta/tests/service/tenant/test_tenant_paths_all.py`（`-k raw_sql`）、`meta/tests/service/sql/test_backend_manifests.py`、`meta/tests/service/sql/test_db_ssot_guard.py`、`meta/tests/service/bo/test_bo_completeness.py`、`meta/tests/declaration/test_b5_seed_closure.py`、`meta/tests/architecture/test_domain_rule_id_guards.py`。
10. 说明：`meta/tools/gen_rls_policies.py` 当前不存在（tenant-pg-rls 为计划中）；本次只保证新表显式 `tenancy: tenant` 并进入 `tenant_tables_generated.py`，未来 RLS 生成器自动覆盖，实施时不得写成现有工具。

**测试策略**：

- 单元：`_covers` 边界（含空/闭区间）；非日期区间 trim / 纯数字数值比较 / 字典序比较；单行多类型 AND/OR；区间重叠守卫 R19 与歧义 R20；上下文缺失；多层路径匹配（移动/新增/删除/修改/歧义/深度不对称）；虚拟件与非虚拟件子结构缺失警告；截断。
- 集成：`POST /diff` 兼容性（`mode=single` 输出与改造前逐字段一致，覆盖 L493 / L1063 精确断言）；explode / config 默认行为回归；权限与错误码。
- 前端：解释面板上下文切换；多层差异树筛选与勾选建单。
- 回归：`python d:\filework\test.py --file <相关测试>`；`--all` 后按规则再跑 `--failed` 确认。

**风险与缓解**：

| 风险 | 缓解 |
|---|---|
| 上下文缺失导致行被误判不生效 | 默认只日期；缺失只警告；提供解释视图 |
| 路径匹配不稳定（行号变化） | 路径用组件链 + 同级序号；key 二级兜底；歧义显式返回 |
| 多层对账性能 | 硬上限 + 截断 + 索引；批量预取与请求级缓存，避免 N+1 |
| 子表引入后旧数据行为变化 | 旧行无子表记录 → 不受非日期类型限制；日期闸门保持 |
| 抽取统一解析器引入回归 | 先补齐现有行为契约测试，再替换调用点；逐服务灰度切换 |

**回滚**：

- P2：回退代码。
- P3：`DROP TABLE item_structure_line_effectivity`；主表不改。
- P4：SQLite 保留列、不改存量值。

### 9.6 头部实践对照（结论）

分产品事实、证据级别、检索限制、跨产品对标矩阵与来源清单统一以 `docs/specs/research-plm-effectivity-mbom-head-products-2026-12-28.md` 为单一真源，本节不重复抄录。

对本 spec 的直接结论：

- 日期 effectivity 是行业基线，非日期 effectivity（序列号/批次/单元/变型）是分水岭；采用「主表日期闸门 + 子表非日期区间」分层。
- 变型 effectivity 只做结构过滤表达式，不替代现有 CPQ 配置求解；复用 `configuration.context_json`，`config_hash` 计算不变。
- EBOM↔MBOM 的头部能力是「转换/派生 + 对账 + 闭环」；先 P2 只读多层对账，P4 再做派生血缘，工厂级 MBOM/BOP/多学科/双向同步仍为非目标。
- 单层比较是明确的历史基线（如 Agile Legacy 报告标注 Single Level Only），升级多层是必要演进而非重复建设。
- 未验证项不写成结论，统一见研究文档第 4 节待验证清单与本文件 TBD-5。

## 10. TBD 清单

| ID | 事项 | 缺失信息 | 下一步 |
|---|---|---|---|
| TBD-1 | 同一组件多版本同时命中时如何消解 | 业务希望报错还是按优先级取一版 | 与研发/工艺确认；默认报 `EFF_AMBIGUOUS` |
| TBD-2 | 多层对账的路径口径 | 用组件链还是行号链作为主键 | 以组件链 + 同级序号为主、行号展示/兜底；需用真实 BOM 验证 |
| TBD-3 | 是否需要 EBOM→MBOM 派生 | 是否存在「先有 EBOM、再生成 MBOM」的实际流程 | 先上线只读对账，收集需求后再定 P4 |
| TBD-4 | effectivity 限定词 | 是否需要 `Exact` / `No later than` 等限定词 | 一期只做闭区间；有需求再加 |
| TBD-5 | 头部产品版本差异 | Teamcenter/Windchill 等不同版本的字段差异 | 实施前按目标版本复核官方文档；研究文档待验证清单 V-1~V-9 |
| TBD-6 | 权限键 | effectivity 解析用哪个只读权限键 | **已解决（v0.2）**：effectivity resolve 用 `item_structure:read`，diff 沿用 `engineering_change:read` |
| TBD-7 | effectivity 子表是否开放通用 CRUD | 用 `child_sections` + `enableAutoCrud: true`（需 v698 播种 `item_structure_line_effectivity:{create,read,update,delete}` 并授权角色），还是 `skip_generic_api: true` 走专用端点 | 与现有配置子表（`item_structure_attribute`）体验对齐，默认启用通用 CRUD 并播种权限；若仅需解析则改专用端点 |
| TBD-8 | 子表命名 | `table_name` 用 `item_structure_line_effectivities` 还是单数 `item_structure_line_effectivity` | 按 `schema_lint` LINT-9 全库唯一与现有表命名惯例确认后固化到 YAML |
| TBD-9 | `effectivity_type` 枚举一致性 | 字段 `enum_values` 与 UD 真源完全相等，还是用 `value_help.source.allow_subset: true` 声明子集 | 默认完全相等（5 个代码）；若后续允许租户扩展枚举再评估子集模式 |
| TBD-10 | `bo_seed_requirements.yaml` 是否登记新子表 | 是否纳入 BO 种子完备性清单 | 默认不登记（与 `item_structure` / `item_structure_line` 先例一致，未登记仅 WARN）；如要求零 WARN 再登记 |
| TBD-11 | 是否在 YAML 声明 `validation_guards` 条目 | R19 是否登记到新 YAML 并在 `rule_catalog.json` 生成对应条目 | 与既有 `item_structure.yaml` 的 `ItemStructureGuardInterceptor` / `ItemStructureGuardService` 登记方式对齐；新增条目需同步 `rule_catalog.json` 并过 DTBO-09 |

## 11. 修订记录

| 版本 | 日期 | 修订内容 |
|---|---|---|
| v0.1 | 2026-12-06 | 初版：D5/D2 现状分析、FR/NFR/IF/TR 与 P2/P3/P4 分期 |
| v0.2 | 2026-12-28 | 1. 更正多层对账前提：现有 `explode_structure` 是单层 + 虚拟件穿透，不是无限深展开；多层对账新增递归 walker，不改变现有展开语义，并补充虚拟件/非虚拟件子结构缺失与深度不对称处理。2. 修正守卫编号：effectivity 使用 R19（区间重叠）与 R20（同组件多行命中歧义）；R17/R18 保持基本单位守卫；结构头版本重叠/歧义沿用现有错误码。3. 修正迁移编号：当前最新 v697；TR-002 用 v698，TR-003 用 v699；补充 tenant_id/RLS 复合索引约定。4. 修正兼容口径：`mode=single`（或省略）与现有 `diff_structures` 完全一致，`summary` 仅含 `add/modify/remove`；新字段仅在 `mode=multi` 出现。5. 补充字段可解析性：`uom_code` 取 `items.base_uom`，结构头 `base_uom_id` 不是行单位；`component_revision` 恒为 `not_applicable`。6. 补充统一解析器（effectivity_resolver）与权限：新增 resolve 路由用 `item_structure:read`，diff 用 `engineering_change:read`。7. 补充非日期区间比较语义、上下文复用 `configuration.context_json`、路径口径与性能约束（避免 N+1）。8. 新增头部产品研究文档链接与本节对照表，更新行号引用并补充修订记录。 |
| v0.2.1 | 2026-12-28 | 单一事实源审视修订：1. 修正规则引擎路径为 `meta/services/item_structure_rule_engine.py`（原误写为 core 目录下同名模块），同步修正 3 处引用。2. 修正 schema 引述：`item_structure.yaml` L539 为 `sharing: tenant`，`tenant_id` 列由 `meta/core/schema_generator.py` L166-175 自动注入，YAML 无独立字段。3. 校正行号范围：`configuration.context_json` L289-294、select `_find_active_structure` L445-467、rule engine `_find_active_structure` L696-716。4. 新增「真源边界」：代码/schema/权限/头部产品事实/修订历史各自单一真源。5. §9.6 去重：删除与研究文档重复的分产品表与来源清单，只保留结论并指向研究文档；研究文档 §3.2 同步改为指向本节修订记录。 |
| v0.3 | 2026-12-28 | 元数据模型驱动审视修订：1. 新增 §9.3.4「元数据模型变更清单」：给出 `item_structure_line_effectivity.yaml` 完整声明（parent_object/hierarchy/deletion_policy/audit/tenancy: tenant/字段含合规 value_help/索引/relations 真外键/ui_view_config；明确不写 tenant_id、不声明 master_data_profile 与 temporal_semantics）、`item_structure_line.yaml` 的 `ui_view_config.child_sections` 挂载与 P4 血缘字段/relations、枚举与权限种子。2. 细化 §6 TR-002/TR-003 迁移契约：v698/v699 模块形态（docstring/MIGRATION_NAME/requires_tables/prerequisites/migrate_conn/migrate/migrate_pg + `_pg_migration_shim`/rollback+downgrade/verify）、顶层 `ENUM_TYPES` + `ensure_enum_types`、`ensure_permissions` 播种 4 条权限或 `skip_generic_api` 二选、幂等与 PG 限制、DROP 回滚 `[ALLOW_DESTRUCTIVE]`。3. 细化 §7.1 元数据约束：YAML 唯一真源、生成物禁手改、LINT-2/LINT-11 枚举一致性、tenancy 门禁、禁止新增 `*_TABLE` 字面量常量（改用 `MetadataResolver.table_name`）、`validation_guards` 与 `rule_catalog` 同步、raw SQL 租户谓词与基线只降不升。4. 细化 §9.3.3 守卫注册（interceptor 新对象常量/分派/`_effective_data` 合并、已知绕行边界）与 resolve blueprint 双址注册/显式权限。5. 新增 §9.5 元数据生成物与门禁命令链（schema_lint → sync_schema diff/execute/generate 双源/check 双源 → gen_tenant_tables → gen_backend_manifests → validate_ui_view_config → metadata_gate → rule_model_audit/check_db_ssot → 相关测试），并注明 RLS 生成器尚未落地。6. 补充真源边界与关联文档（schema_lint/declaration_schema/platform_check/domain_tx_bo_gate/metadata_gate/迁移模板等）。7. §10 新增 TBD-7~TBD-11（通用 CRUD 与权限种子、表名单复数、枚举子集策略、bo_seed_requirements 登记、validation_guards 声明）。 |

---

### 完整性检查

- 本文含 11 个一级章节，最后章节为「修订记录」，内容完整。
- 代码引用均指向现有文件与函数（v0.2.1 已按当前代码行号核对）；v0.3 已按元数据门禁（`schema_lint` / `declaration_schema` / `schema_generator` / `schema_ddl` / `platform_check` / `domain_tx_bo_gate` / `metadata_gate` / `validate_ui_view_config`）核对新增声明与迁移/守卫约束；未修改任何业务代码。
- 头部产品事实以研究文档为单一真源，本文仅保留影响结论；未验证项列入研究文档待验证清单与本文件 TBD-5 及新增 TBD-7~TBD-11。
