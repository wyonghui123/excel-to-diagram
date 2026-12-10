# Spec：配置与 effectivity 深度（D5）及 EBOM↔MBOM 双结构对账（D2）细化

- 版本：v0.1（2026-12-06）
- 状态：待确认
- 性质：能力差距分析 + 分阶段实施 spec（研究结论已落到现有代码事实）
- 关联文档：
  - `docs/specs/research-plm-leaders-capabilities-2026-12-06.md`
  - `docs/specs/research-teamcenter-plm-object-model-2026-12-06.md`
  - `docs/specs/research-sap-plm-object-model-2026-12-06.md`
  - `docs/specs/spec-project-g4-engineering-bom-2026-11-03.md`（EC-1 / §9.1）
  - `meta/schemas/item_structure.yaml`、`item_structure_line.yaml`、`configuration.yaml`、`config_rule.yaml`
  - `meta/services/item_structure_explode_service.py`、`item_structure_config_service.py`、`engineering_change_service.py`

## 1. 背景与目标

### 1.1 背景

上一轮研究列出了头部 PLM 的 6 项差距，其中第 1 项「配置与 effectivity 深度」和第 2 项「EBOM↔MBOM 双结构对账」最容易产生误判：两项在本项目都已有可运行实现，但能力边界与头部产品并不在同一层。

本 spec 基于代码事实做两件事：

1. 把「已有能力 / 真正缺口 / 不建议追」三层拆开，避免重复建设；
2. 给出可独立排期的 P2 / P3 / P4 方案，并明确数据模型、接口、迁移与测试。

**需要更正的一条此前结论**：此前回答称「与第 2 项 EBOM↔MBOM 双结构对账不重叠」并不准确。`engineering_change_service.diff_structures()` 已经实现同层 EBOM↔MBOM 对账，且支持从差异创建变更单并应用到生产 BOM。准确表述应为：**同层、同匹配键的对账已有；缺的是多层/路径级对账、派生与血缘、工厂级 MBOM 与 BOP。**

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
- **验收标准**：
  - 输入 `as_of` 时，行为与现有展开结果一致（回归不变）。
  - 输出每行至少包含 `line_id`、`included`、`reason_code`、`matched_window`。
  - 原因码至少覆盖：`IN_DATE_WINDOW`、`OUT_DATE_WINDOW`、`CONTEXT_MISSING`、`NO_MATCHING_WINDOW`、`DATE_GATE_FAILED`。
- **优先级**：Must（P2）
- **类型映射**：解决方案 / 功能
- **来源**：用户要求；现有 `_covers` / `_explode` 已具备判定能力，但无解释出口。

#### FR-D5-02：序列号 / MSN / 批次 / 块 effectivity

- **描述**：系统 MUST 支持在结构行上声明非日期型 effectivity（serial / msn / block / lot），并支持同一行多个区间。
- **验收标准**：
  - 同一行同一类型多个区间时，区间不得重叠；重叠时拒绝保存并报 `EFF_RANGE_OVERLAP`。
  - 区间边界为闭区间；`range_to` 为空表示无上限。
  - 同一组件在多行出现且同一序列号同时命中多行时，解析报 `EFF_AMBIGUOUS`（或按显式优先级消解，见 TBD-1）。
- **优先级**：Must（P3）
- **类型映射**：解决方案 / 功能
- **来源**：Windchill `Serial / MSN / Block / Lot / Date`；Teamcenter units/date/market 上下文。

#### FR-D5-03：上下文感知的解析链路

- **描述**：展开、选配校验、规则引擎、配置求解、结构对账 MUST 接受统一 `effectivity_context`；未提供时退化为仅日期。
- **验收标准**：
  - `effectivity_context = {as_of, serial_no, msn_no, block_no, lot_no, variant_values}`。
  - 只传 `as_of` 时，所有现有接口输出与改造前完全一致。
  - 某个类型有行数据但上下文缺失时，该行判定为不生效并给 `CONTEXT_MISSING` 警告，不报错。
- **优先级**：Must（P3）
- **类型映射**：功能 / 系统集成
- **来源**：现有 `as_of` 已在 explode / select / rule engine / config solve / diff 贯通。

#### FR-D5-04：effectivity 冲突与歧义守卫

- **描述**：系统 MUST 在结构保存与解析两个时点检测三类冲突：同区间重叠、同一组件多版本同时生效、修订窗口重叠。
- **验收标准**：
  - 保存时冲突 → 422/409 + `EFF_RANGE_OVERLAP`。
  - 解析时多版本同时生效 → `EFF_AMBIGUOUS`，返回命中的行/版本清单。
  - 与现有 `item_structure_version_ambiguous` 保持不同错误码，避免前端混淆。
- **优先级**：Must（P3）
- **类型映射**：功能 / 质量
- **来源**：现有 `_find_active_structure` 已有版本歧义检测，但仅限结构头。

#### FR-D5-05：变型 effectivity（可选）

- **描述**：系统 MAY 支持按特征值表达式过滤结构行；该能力只做「结构过滤」，不替代现有配置求解。
- **验收标准**：
  - 表达式支持 `{attribute_code: [value...]}` 的 AND 语义；多值特征按「任一命中」。
  - 表达式引用不存在的特征时保存报 `EFF_CONTEXT_INVALID`。
  - 无变型上下文时，带变型 effectivity 的行判定为不生效并给警告。
- **优先级**：Could（P3，排在 FR-D5-02 之后）
- **类型映射**：功能
- **来源**：ENOVIA 的 variant/options effectivity；本项目已有 `config_rule` 与特征值域，可复用元数据。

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

- **描述**：系统 MUST 在现有同层对账基础上，支持递归到子装配层级，按「发生路径」匹配两套结构。
- **验收标准**：
  - 支持 `max_depth`（默认 5，上限 10）与 `limit`（默认 5000，上限 20000）。
  - 超过上限时返回 `truncated=true`，不报错。
  - 同一路径出现多行时报 `EC_DIFF_PATH_AMBIGUOUS`，并返回候选行。
  - 默认 `mode=single` 时，输出与现有 `diff_structures` 完全一致。
- **优先级**：Must（P2）
- **类型映射**：功能 / 系统集成
- **来源**：Windchill BOM Transformer、Teamcenter BOM 管理的多层结构比较；现有 EC-1 仅单层。

#### FR-D2-02：对账比较维度扩展

- **描述**：系统 MUST 在现有 `qty_per / fixed_qty / valid_to / optional_flag` 之外，比较单位、组件修订、生效窗口、虚拟件、工序号与替代组。
- **验收标准**：
  - 输出 `changed_fields` 列表，至少覆盖：`qty_per`、`fixed_qty`、`optional_flag`、`valid_from`、`valid_to`、`uom_code`、`component_revision`、`phantom_flag`、`operation_seq`、`substitute_group_code`。
  - 字段不可解析时（如组件无修订）标记 `not_applicable`，不误报差异。
- **优先级**：Should（P2）
- **类型映射**：功能
- **来源**：头部 BOM 比较工具的字段覆盖；现有 `DIFF_COMPARE_FIELDS` 可扩展。

#### FR-D2-03：差异分类与汇总

- **描述**：系统 MUST 输出 `added / removed / modified / moved / ambiguous` 五类汇总，并保留行级明细。
- **验收标准**：
  - `moved` 表示同一组件在层级中位置变化但父路径不同；与 `added + removed` 不重复计数。
  - 汇总数与明细数一致；`ambiguous` 单列，不计入前三类。
- **优先级**：Must（P2）
- **类型映射**：功能
- **来源**：Windchill「Detect and Resolve Discrepancies」、Teamcenter BOM 对账口径。

#### FR-D2-04：对账接口与界面

- **描述**：系统 MUST 扩展现有 diff 接口，并在前端提供多层差异树；不新建对账对象表。
- **验收标准**：
  - `POST /api/v1/engineering-changes/diff` 增加 `mode`、`max_depth`、`limit`、`effectivity_context`，默认值保持兼容。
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
- **来源**：Windchill eBOM→mBOM transformation、Teamcenter EBOM/MBOM 统一 BOM 管理。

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
- **优先级**：Should

### NFR-002：向后兼容

- **描述**：不传新参数时，所有现有接口输出与改造前一致；`config_hash` 计算不变。
- **测量**：现有 diff / explode / config 契约测试全绿；新增参数默认值回归。
- **优先级**：Must

### NFR-003：可解释性

- **描述**：每个「不生效/差异」判定必须给出机器可读原因码与人类可读消息。
- **测量**：原因码枚举在 YAML/常量中集中定义；前端不硬编码文案。
- **优先级**：Must

### NFR-004：审计与只读安全

- **描述**：解析与对账均为只读；不写业务表；权限沿用现有只读权限键。
- **测量**：接口层无 INSERT/UPDATE；审计日志记录查询上下文。
- **优先级**：Must

### NFR-005：可测试性

- **描述**：effectivity 解析与对账匹配算法必须可注入数据源、可单测。
- **测量**：新增算法均有纯函数/可覆写查询方法的单测；不依赖真实 DB。
- **优先级**：Must

## 5. 外部接口需求

### IF-001：effectivity 解析接口

- **类型**：API
- **入口**：`POST /api/v1/item-structures/<structure_id>/effectivity/resolve`
- **请求**：

```json
{
  "as_of": "2026-12-06",
  "serial_no": "1001",
  "msn_no": null,
  "block_no": null,
  "lot_no": null,
  "variant_values": {"voltage": "220V"}
}
```

- **响应**：结构头摘要 + 行数组（`line_id`、`component_item_id`、`included`、`reason_code`、`matched_window`、`warnings`）。
- **错误处理**：`EFF_CONTEXT_INVALID`（400）、`EFF_AMBIGUOUS`（409）、`EFF_RANGE_OVERLAP`（422，保存时）。
- **来源**：FR-D5-01/03/04。

### IF-002：多层对账接口（扩展现有）

- **类型**：API
- **入口**：`POST /api/v1/engineering-changes/diff`（保持原路径）
- **新增请求字段**：`mode`（`single` 默认 / `multi`）、`max_depth`、`limit`、`effectivity_context`。
- **响应新增字段**：`mode`、`truncated`、`rows[].path`、`rows[].depth`、`rows[].change_kind`、`summary.moved`、`summary.ambiguous`。
- **兼容性**：`mode=single` 时响应不新增必填字段，旧前端不受影响。
- **错误处理**：`EC_DIFF_PATH_AMBIGUOUS`（409）、`EC_DIFF_DEPTH_EXCEEDED`（400，超过硬上限时）。
- **来源**：FR-D2-01/03/04。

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
- **策略**：迁移号从 `v464` 起（当前最新为 `v463`）；只建表 + 索引，无存量回填；YAML 同步。
- **回滚**：`DROP TABLE`（SQLite 下不重建主表）；已有行无影响。

### TR-003：P4 派生血缘列（可选）

- **描述**：如实施 FR-D2-05，在 `item_structure_line` 增加 `source_line_id`、`derived_from_structure_id` 两个可空列。
- **策略**：`v465` 起；存量 NULL；`verify` 只校验列存在。
- **回滚**：沿用现有口径（SQLite 保留列、不改存量值）。

## 7. 约束与假设

### 7.1 技术约束

- 现有 `_covers(as_of, from, to)` 为闭区间；新 effectivity 必须保持同一口径。
- 现有结构解析入口是 `_find_active_structure` + `_explode`，新上下文必须从这两个入口贯通，避免旁路。
- 迁移必须走 `sync_schema --generate` 快照与现有迁移脚本规范；不得手写与快照不一致的 DDL。
- 测试唯一入口 `python d:\filework\test.py ...`，禁止 pytest。

### 7.2 业务约束

- 一期只有 `usage=production` 参与展开；D2 对账显式使用 `engineering` 与 `production` 两套结构。
- 变更生效继续以工程变更单为准；effectivity 不替代变更审批。
- 组件修订本项目的粒度有限（不建独立 Item Revision 表），D2 的 `component_revision` 比较需按实际可解析字段降级。

### 7.3 假设

- `effectivity_context` 的序列号/批次由上游（订单、工单、库存）提供，本项目只消费，不负责生成。来源：假设。
- 头部产品能力表述以官方帮助为准，具体版本差异按 TBD-5 复核。来源：研究文档 + 官方链接。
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
- 里程碑 2（P3，v464）：FR-D5-02~04，FR-D5-05 可选。
- 里程碑 3（P4）：FR-D5-06、FR-D2-05/06，按业务触发。

## 9. 变更 / 设计方案（RFC）

### 9.1 现状分析（As-Is）

#### D5 现状

| 能力 | 代码落点 | 事实 |
|---|---|---|
| 结构头日期窗口 | `item_structure.yaml` L303/L318（`valid_from` / `valid_to`） | 版本级生效窗口 |
| 结构行日期窗口 | `item_structure_line.yaml` L295/L310 | 发生级日期窗口，单区间 |
| 日期判定 | `item_structure_explode_service.py` `_covers`（L59-66） | 闭区间 |
| 版本解析 | 同文件 `_find_active_structure`（L342-361） | `status=active` + 覆盖 `as_of`，`valid_from` 倒序；多命中报 `item_structure_version_ambiguous` |
| 多层展开 | 同文件 `_explode`（L157-168 附近） | 每层按 `as_of` 过滤行 |
| 选配求解 | `item_structure_config_service.py` `describe/validate/solve` | 接受 `as_of`；配置实例锚 `structure_id`；`config_hash` 不包含上下文 |
| 规则引擎 | `config_rule.yaml` | 六类规则；规则随结构版本冻结 |

结论：**日期 effectivity 已端到端实现**，不是「只有字段没有解析」。缺口是序列号/MSN/批次/块/变型，以及显式修订规则与解释出口。

#### D2 现状

| 能力 | 代码落点 | 事实 |
|---|---|---|
| 同层对账 | `engineering_change_service.py` `diff_structures`（L460-549） | 源 `usage=engineering`、目标 `usage=production`，只比较直接行 |
| 匹配键 | 同文件 `_key_of` | `component_item_id + substitute_group_code + operation_seq` |
| 比较字段 | 同文件 `DIFF_COMPARE_FIELDS`（L115） | `qty_per / fixed_qty / valid_to / optional_flag` |
| 歧义检测 | 同文件 | 同键多行标记 `ambiguous` |
| 接口 | `engineering_change_api.py` L132-150 | `POST /api/v1/engineering-changes/diff`，只读 |
| 差异转变更 | `create_change` + `apply` | 勾选差异创建变更单并应用到生产 BOM |

结论：**同层对账已实现且已闭环到变更单**。缺口是多层/路径级、比较维度、派生血缘、工厂/BOP。

### 9.2 目标状态

- D5：在现有日期闸门之上增加「非日期 effectivity 子表 + 统一上下文」，解析链路全部走同一入口；默认行为不变。
- D2：在现有单层对账之上增加「多层路径匹配 + 扩展比较维度」，保持只读与现有接口兼容；派生作为独立可选项。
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
| `id` | integer | 主键 |
| `line_id` | integer | 外键 → `item_structure_lines.id`，级联删除 |
| `effectivity_type` | string | `serial` / `msn` / `block` / `lot` / `variant` |
| `range_from` | string | 区间起点（serial/msn/block/lot） |
| `range_to` | string | 区间终点；空 = 无上限 |
| `variant_expr` | json | 变型表达式，仅 `variant` 使用 |
| `seq` | integer | 同类型多区间排序 |
| `note` | string | 备注 |

索引：`(line_id, effectivity_type, range_from)`。

**解析优先级（单行）**：

1. 日期字段作为粗粒度闸门：若 `valid_from/valid_to` 存在且 `as_of` 不覆盖 → 直接不生效（`DATE_GATE_FAILED`）。
2. 对每种非日期类型：
   - 若该行有该类型区间，且上下文提供了对应值 → 命中任一区间则通过，否则不生效（`NO_MATCHING_WINDOW`）。
   - 若该行有该类型区间，但上下文缺失 → 不生效 + `CONTEXT_MISSING` 警告。
   - 若该行没有该类型区间 → 该类型不限制。
3. 多类型之间为 AND；同类型多区间为 OR。
4. 变型：无变型上下文时，带 `variant` 区间的行不生效 + 警告；无 `variant` 区间的行不受影响。

**守卫**：

- R17：同一 `line_id + effectivity_type` 的区间不得重叠（闭区间）。
- R18：同一组件在相同父级/相同匹配键下，同一序列号不得命中多行；否则 `EFF_AMBIGUOUS`。
- 保存与解析两处都校验；解析侧只报错不写库。

**修订规则**：不建表。默认口径写入文档：`latest_active` = `status=active` + 覆盖日期 + `valid_from` 倒序取首个。查询参数可扩展，但一期不实现 `as_released`。

#### 9.3.2 D2 多层对账

**输入**：`source_structure_id`（engineering）、`target_structure_id`（production）、`as_of`、`effectivity_context`、`max_depth`、`limit`。

**步骤**：

1. 分别递归展开两侧结构，得到 occurrence 列表：
   - `path`：从根到当前行的 `component_item_id` 链 + 同级序号；
   - `depth`；
   - `key`：沿用 `component_item_id + substitute_group_code + operation_seq`。
2. 一级匹配：`path` 完全相同 → 配对。
3. 二级匹配：未配对的同父级行按 `key` 配对 → `change_kind=moved`。
4. 剩余：源侧有 → `removed`，目标侧有 → `added`。
5. 配对行逐字段比较 → `modified` + `changed_fields`。
6. 同一步骤内同一 `path` 多行 → `ambiguous`，返回候选，不强行配对。

**差异类型**：`added / removed / modified / moved / ambiguous`。为兼容现有前端，`moved` 仍放在 `line_type=modify` 下，通过 `change_kind` 区分。

**比较字段**：在现有四项基础上增加 `valid_from`、`valid_to`、`uom_code`、`component_revision`、`phantom_flag`、`operation_seq`、`substitute_group_code`。其中 `component_revision` 在本项目无独立 Item Revision 表时输出 `not_applicable`。

**截断**：`max_depth` 硬上限 10、`limit` 硬上限 20000；超限返回 `truncated=true` 与 `limit_hit`，不报错。

**派生（P4，可选）**：`derive_mbom(source_structure_id, target_structure_id, mode)` 复制行并写入 `source_line_id / derived_from_structure_id`；幂等键 `(source_structure_id, source_line_id, target_structure_id)`；不自动发布、不双向同步。

#### 9.3.3 接口兼容策略

- 现有 `POST /diff` 默认 `mode=single`，响应结构不删字段、不改字段含义；仅新增可选字段。
- 新 effectivity 解析接口独立，不改现有 explode / config 接口路径；内部共用同一解析器。
- 前端旧页面不传新参数时行为不变；新页面按需开启 `mode=multi` 与解释面板。

### 9.4 备选方案

| 方案 | 优点 | 缺点 | 结论 |
|---|---|---|---|
| D5 全部字段塞进 `item_structure_line` | 改动小 | 稀疏列多、无法多区间、类型扩展差 | 拒绝 |
| D5 子表（推荐） | 1:N、类型可扩展、主表稳定 | 多一次 join | 采用 |
| D5 JSON 单列 | 灵活 | 无法索引区间、校验弱 | 拒绝 |
| D2 只做单层增强 | 成本最低 | 无法发现子装配差异 | 拒绝 |
| D2 多层只读对账（推荐） | 复用展开与 diff、零 schema | 需处理路径匹配 | 采用 |
| D2 直接做 EBOM→MBOM 派生 | 一步到位 | 过早固化、易产生双写 | 延后到 P4 |
| D2 双向同步 | 表面自动 | 冲突不可控、审计差 | 拒绝 |

### 9.5 实施与迁移计划

**实施顺序**：

1. P2：抽取统一 `effectivity_resolver`（纯函数 + 可注入数据源）；接 `describe` 解释接口；扩展 `diff_structures` 为多层模式。
2. P3：`v464` 建子表 + YAML；保存/解析守卫；上下文贯通 explode / select / rule engine / config solve / diff。
3. P3 可选：变型 effectivity。
4. P4 可选：命名修订规则、派生、对账快照。

**测试策略**：

- 单元：`_covers` 边界（含空/闭区间）；单行多类型 AND/OR；区间重叠守卫；上下文缺失；多层路径匹配（移动/新增/删除/修改/歧义）；截断。
- 集成：`POST /diff` 兼容性（single 输出逐字节/逐字段一致）；explode / config 默认行为回归；权限与错误码。
- 前端：解释面板上下文切换；多层差异树筛选与勾选建单。
- 回归：`python d:\filework\test.py --file <相关测试>`；`--all` 后按规则再跑 `--failed` 确认。

**风险与缓解**：

| 风险 | 缓解 |
|---|---|
| 上下文缺失导致行被误判不生效 | 默认只日期；缺失只警告；提供解释视图 |
| 路径匹配不稳定（行号变化） | 路径用组件链 + 同级序号；key 二级兜底；歧义显式返回 |
| 多层对账性能 | 硬上限 + 截断 + 索引；先只读缓存请求级 |
| 子表引入后旧数据行为变化 | 旧行无子表记录 → 不受非日期类型限制；日期闸门保持 |

**回滚**：

- P2：回退代码。
- P3：`DROP TABLE item_structure_line_effectivity`；主表不改。
- P4：SQLite 保留列、不改存量值。

### 9.6 头部实践对照与来源

| 产品 | effectivity | EBOM↔MBOM | 对本 spec 的启示 |
|---|---|---|---|
| Windchill | Serial / MSN / Block / Lot / Date；支持按序列号/日期过滤结构 | BOM Transformer 管理 eBOM→mBOM 的关联结构，检测并解决差异；支持复用、分支、等效发生链接 | 非日期 effectivity 是行级 1:N；对账是「关联结构 + 差异闭环」 |
| Teamcenter | 生效上下文覆盖 units / date / market；2512 引入 BOM usage，按 usage 独立修订与发布 | 统一 BOM 管理，EBOM/MBOM 同源治理 | 我们的 `usage` 方向正确；但缺 usage 级独立修订与生效上下文 |
| ENOVIA | variant/options effectivity + evolution effectivity（模型版本） | 配置结构与过滤、比较 | 变型 effectivity 是「过滤表达式」，不是 CPQ 求解 |
| SAP | BOM usage + 变更号日期生效 | BOM comparison 分 primary/secondary | 对账是两套 BOM 的字段级比较，不自动派生 |

来源：

- PTC Windchill Help：`Setting Effectivity`（Serial / MSN / Block / Lot / Date）
  http://support.ptc.com/help/windchill/r12.1.2.0/en/Windchill_Help_Center/changemanagement/ChgMgmtEffectivitySet.html
- PTC Windchill Help：`Using the BOM Transformer`
  http://support.ptc.com/help/windchill/r13.0.0.0/en/Windchill_Help_Center/mpmlink/ExpMPM_MPSBUsing.html
- PTC Windchill Help：`Transforming an eBOM into an mBOM`
  http://support.ptc.com/help/windchill/cloud/r12.0.2.0/en/Windchill_Help_Center/ExpMPM_EbomMbom.html
- Siemens Teamcenter：`BOM usage for managing product definition`
  https://blogs.sw.siemens.com/teamcenter/usage-bom-downstream-collaboration/
- Siemens Teamcenter：`Bill of materials (BOM) management`
  https://plm.sw.siemens.com/en-US/teamcenter/solutions/bom-bill-of-materials-management/
- Dassault 3DEXPERIENCE：`Filter and Compare Configured Structure`
  https://3dswym.3dexperience.3ds.com/post/enovia-user-community/filter-and-compare-configured-structure_oVZKRPHFRfaX7xVOoatUlA
- Dassault 3DEXPERIENCE：`Edit Variants and Options Effectivity` / `Edit Evolution Effectivity`
  https://help-3dexperience.aesvietnam.com/English/FmeUserMap/fme-r-ui-ActBar-Configuration.htm
- SAP Help：`BOMs for a BOM Comparison`
  https://help.freedsap.com/ENHELPhtml/PPBDBOM/BOMsforaBOMComparison.html

## 10. TBD 清单

| ID | 事项 | 缺失信息 | 下一步 |
|---|---|---|---|
| TBD-1 | 同一组件多版本同时命中时如何消解 | 业务希望报错还是按优先级取一版 | 与研发/工艺确认；默认报 `EFF_AMBIGUOUS` |
| TBD-2 | 多层对账的路径口径 | 用组件链还是行号链作为主键 | 以组件链为主、行号为辅；需用真实 BOM 验证 |
| TBD-3 | 是否需要 EBOM→MBOM 派生 | 是否存在「先有 EBOM、再生成 MBOM」的实际流程 | 先上线只读对账，收集需求后再定 P4 |
| TBD-4 | effectivity 限定词 | 是否需要 `Exact` / `No later than` 等限定词 | 一期只做闭区间；有需求再加 |
| TBD-5 | 头部产品版本差异 | Teamcenter/Windchill 不同版本的字段差异 | 实施前按目标版本复核官方文档 |
| TBD-6 | 权限键 | effectivity 解析用哪个只读权限键 | 以权限 YAML 为准，默认沿用结构只读权限 |

---

### 完整性检查

- 本文含 10 个一级章节，最后章节为「TBD 清单」，内容完整。
- 代码引用均指向现有文件与函数；未修改任何业务代码。