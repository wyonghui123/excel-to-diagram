# Spec：大 Service 文件的业务通用能力沉淀

> 版本：v0.5 ｜ 日期：2026-11-28 ｜ 状态：M1+M2 已实施（FR-001~FR-005）；M3（FR-006/007）已拆分到 [`spec-service-common-capability-m3-2026-11-28.md`](./spec-service-common-capability-m3-2026-11-28.md)（M3-1 已实施；FR-006 关闭、FR-007 二期不立项）
> 证据等级：`C` = 仓内已核实（本机 Grep/Read 取证）
> 前序：[`spec-platform-common-capabilities-2026-11-16.md`](./spec-platform-common-capabilities-2026-11-16.md)（D-PC-03 事件单出口）｜`meta/services/INDEX.md`（import_export / customer_invoice / receipt 三次拆分索引）
> 判尺：单一事实源（SSOT）+ 只沉淀「骨架」不沉淀「业务规则」+ 每批次行为等价可验证 + 不新增第二套真源。

---

## 1. 背景与目标

### 1.1 背景

`import_export_service.py`（→ 87 行门面 + 22 Mixin）、`customer_invoice_service.py`（→ 250 行门面 + 12 Mixin）、`receipt_service.py`（→ 190 行门面 + 14 Mixin）三次拆分解决了「单文件过大不可维护」，但也把同一个事实暴露出来：**同一批叶子工具函数在多个 service 里各写一份**。拆得越细，重复份数越多。

当前 8 个候选大文件（行数，`C`）：

| 文件 | 行数 | 公开方法数 | 已 import 的 `meta.core` 能力 |
|---|---|---|---|
| `vendor_invoice_match_service.py` | 3029 | 12 | doc_flow_attach / doc_flow_reversal / doc_flow_schema / document_confirmation / rounding / tenant_sql_guard / transition_service |
| `work_order_service.py` | 2578 | 15 | asset_rule_codes / asset_rule_params / state_action / rule_keys / rule_trace |
| `query_service.py` | 2351 | 5 | query_builder / models / datasource / table_name_validator / sql_utils / db_path |
| `sales_order_guard_service.py` | 2234 | 16 | line_items / message_registry / state_machine_loader |
| `work_execution_service.py` | 2212 | 9 | feature_flags / status_projection |
| `serial_number_service.py` | 2116 | 28 | state_machine_loader（仅 1 个） |
| `case_service.py` | 1931 | 21 | case_kernel.* / event_names / event_outbox / line_items / meta_repository / number_sequence_engine / rule_keys / rule_trace / tenant_context |
| `handling_unit_service.py` | 1733 | 25 | transition_service（仅 1 个） |

### 1.2 业务目标

- 把「表名解析 / 值归一 / 行读写骨架 / 参数读取 / 事件追加」这 5 类**与业务语义无关**的重复实现，收敛到 `meta/core/` 单点。
- 收敛后：新增单据服务不再复制这些 helper；改动表名解析或参数回退策略只需改一处。
- **不**收敛：状态码语义、字段级规则、容差口径、SLA 计算、Case 阶段-动作矩阵。

### 1.3 涉众目标

- 后端维护者：改一个 helper 不用改 5 个文件。
- 拆分工作的后续执行者：拿到可复用的叶子模块，而不是再复制一份 `_now()`。
- 评审者：每批次能靠「AST 逐方法比对 + 单测」证明行为等价。

---

## 2. 需求类型概览

| 类型 | 适用 | 证据来源 |
|---|---|---|
| 业务需求 | 是 | 三次拆分后的维护成本实测（§1.1） |
| 涉众需求 | 是 | 拆分执行者 / 维护者 / 评审者 |
| 解决方案需求 | 是 | 本 Spec §9 RFC |
| 功能需求 | 是 | §3 FR-001 ~ FR-007 |
| 非功能需求 | 是 | §4 NFR-001 ~ NFR-006 |
| 外部接口需求 | 是（内部模块契约） | §5 IF-001 ~ IF-005 |
| 过渡需求 | 是 | §6 TR-001 ~ TR-003 |

---

## 3. 功能需求

### FR-001：表名解析统一（P0）

- **描述**：系统 MUST 提供单一函数把「实体名 + 兜底表名」解析为实际表名；MUST NOT 在各 service 内重复实现 `MetadataResolver.get_table_name(...) or fallback`。
- **现状证据**（`C`）：
  - [`vendor_invoice_match_service.py` L60-L100](file:///d:/filework/excel-to-diagram/meta/services/vendor_invoice_match_service.py#L60-L100)（`_table_name` / `_receipt_table` / `_receipt_line_table` / `_shipment_line_table`）
  - [`serial_number_service.py` L23-L70](file:///d:/filework/excel-to-diagram/meta/services/serial_number_service.py#L23-L70)
  - [`handling_unit_service.py` L26-L80](file:///d:/filework/excel-to-diagram/meta/services/handling_unit_service.py#L26-L80)
  - 已拆的 [`receipt/common.py`](file:///d:/filework/excel-to-diagram/meta/services/receipt/common.py)
  - 上述实现**方法体字节级相同**：`from meta.core.metadata_resolver import MetadataResolver; return MetadataResolver.get_table_name(entity) or fallback`
- **实现方式**：给 [`metadata_resolver.py`](file:///d:/filework/excel-to-diagram/meta/core/metadata_resolver.py#L225-L241) 增加便捷类方法 `table_name(entity_name, fallback)`；**不新建模块**（`get_table_name` 已有类级缓存）。
- **验收标准**：
  - 新增 `MetadataResolver.table_name('receipt', 'receipts')` 单测（有声明 / 无声明 / 空实体名 三例）。
  - 4 处 service 本地 helper 改为委托，签名与默认值不变。
  - `python d:\filework\test.py --failed` 通过；`meta/tests/service/` 下 vendor_invoice_match / serial / handling_unit 相关测试全绿。
- **优先级**：Must
- **来源**：§1.1 代码分析

### FR-002：值归一统一（P0 + P1 分三小步）

- **描述**：系统 MUST 提供 `meta/core/coercion.py`，收敛时间字符串、空值判定、数值转换三类纯函数；**只收敛字节级相同或语义已确认一致的实现**，语义有分歧的先审计调用点再改。
- **现状证据**（`C`）：
  - `_now()` 至少 5 处字节级相同：[`work_order_service.py` L236](file:///d:/filework/excel-to-diagram/meta/services/work_order_service.py#L236-L237)、[`work_execution_service.py` L113](file:///d:/filework/excel-to-diagram/meta/services/work_execution_service.py#L113-L114)、`vendor_invoice_match_service`、`serial_number_service`、`handling_unit_service`。
  - `_blank()` **至少 2 种语义**：`work_order` 为 `value is None or value == ''`（[L240](file:///d:/filework/excel-to-diagram/meta/services/work_order_service.py#L240-L241)）；`work_execution` 为 `value is None or (isinstance(value, str) and not value.strip())`（[L122](file:///d:/filework/excel-to-diagram/meta/services/work_execution_service.py#L122-L123)）。差异点：纯空格是否算空。
  - `_num()` 两份语义相同但依赖不同 blank 函数（[work_order L273](file:///d:/filework/excel-to-diagram/meta/services/work_order_service.py#L273-L279)、[sales_order_guard L320](file:///d:/filework/excel-to-diagram/meta/services/sales_order_guard_service.py#L320-L326)）。
- **分步要求**：
  - **FR-002a（P0，Must）**：`_now()` / `_today()` / 时间格式化收敛；纯字符串输出，无副作用，可直接替换。
  - **FR-002b（P1，Must）**：`is_blank()` 统一为 `value is None or (isinstance(value, str) and not value.strip())`。**前置条件**：逐文件审计 `_blank` 调用点，确认无依赖「纯空格视为非空」的分支；若有，该文件保留本地实现并在 Spec 附录登记豁免。
  - **FR-002c（P1，Should）**：`as_float()` / `to_decimal()` 收敛；`_dec/_to_decimal/_q4` 先盘点全部实现再决定合并范围。
- **验收标准**：
  - `meta/tests/core/test_core_utilities.py` 增加 `is_blank`（None / '' / ' ' / 0 / '0'）、`as_float`、`now_str` 用例。
  - FR-002b 的豁免清单在实施 MR 描述中逐条列出，且豁免文件数 ≤ 2。
  - 相关 service 测试全绿。
- **优先级**：Must（a/b）/ Should（c）
- **来源**：代码分析

### FR-003：单据行读写骨架统一（P0）

- **描述**：系统 MUST 提供 `meta/core/repository_support.py`，收敛「按 id 取行、取不到抛领域错误」「按外键取行列表」「列是否存在」三类骨架；错误类型与错误文案由调用方传入，**core 不定义业务错误码**。
- **现状证据**（`C`）：`_require_row` 在 [`serial_number_service.py` L1895](file:///d:/filework/excel-to-diagram/meta/services/serial_number_service.py#L1895)、[`handling_unit_service.py` L213](file:///d:/filework/excel-to-diagram/meta/services/handling_unit_service.py#L213)；`_load_line` 在 [`vendor_invoice_match_service.py` L470](file:///d:/filework/excel-to-diagram/meta/services/vendor_invoice_match_service.py#L470)、[`sales_order_guard_service.py` L1467](file:///d:/filework/excel-to-diagram/meta/services/sales_order_guard_service.py#L1467)、[`case_service.py` L257](file:///d:/filework/excel-to-diagram/meta/services/case_service.py#L257)。
- **验收标准**：
  - 新模块单测覆盖：命中 / 未命中 / 空 id 三路径，错误实例与文案由调用方断言。
  - 已替换的 service 方法签名不变，异常类型与 `rule` 值不变（用原有测试断言）。
  - **不新增** `.execute(<字面量 SQL 写>)`（style guard 基线不动）。
- **优先级**：Must
- **来源**：代码分析

### FR-004：控制参数读取统一（P1）

- **描述**：系统 MUST 提供 `meta/core/parameter_reader.py`，把「按 code 取控制参数、无值或异常回退默认值」的重复逻辑收敛为一次实现，并显式支持作用域（org / document_type）。
- **现状证据**（`C`）：
  - [`case_service._rule_parameter` L275](file:///d:/filework/excel-to-diagram/meta/services/case_service.py#L275-L290)：懒加载 `ControlParameterResolver(self._ds).resolve(code, {})` + 异常回退。
  - [`work_order_service._rule_parameter` L1526](file:///d:/filework/excel-to-diagram/meta/services/work_order_service.py#L1526)。
  - [`vendor_invoice_match_service.resolve_param` L629](file:///d:/filework/excel-to-diagram/meta/services/vendor_invoice_match_service.py#L629)。
- **验收标准**：
  - 三处读取路径统一后，参数缺失 / 解析异常 / 正常取值 三路径行为与原实现逐一对齐（单测 + 原 service 测试）。
  - 保留「懒加载」特性，避免模块导入期触发 YAML 加载。
  - 不改变任何控制参数的默认值。
- **优先级**：Should
- **来源**：代码分析

### FR-005：业务事件/时间线追加统一（P1，范围已收窄）

- **描述**：系统 MUST 消除「service 内直接 `insert` 域内事件表」的旁路，统一经 `meta/core` 已有写入口。**不迁 outbox**（结论见下）。
- **TBD-1 核实结论**（`C`）：
  - 工单侧事件表实为 `service_events`，不是 `work_order_events`：[`work_order_service.py` L94](file:///d:/filework/excel-to-diagram/meta/services/work_order_service.py#L94)，由 [`meta/schemas/service_event.yaml`](file:///d:/filework/excel-to-diagram/meta/schemas/service_event.yaml) 定义，语义是工单 SLA / 服务事件账（R-ST-2 / R-ST-5：里程碑只由 `service_events` 推进）。读写方只有工单域自身与测试，**无跨应用订阅方**。
  - `task_events` 已由 [`meta/core/task_event_schema.py`](file:///d:/filework/excel-to-diagram/meta/core/task_event_schema.py#L125-L168) 提供唯一写入口 `record_task_event(data_source, *, task_id, event_type, ...)`：校验 `EVENT_TYPES`、不自行提交。读方为 [`activity_timeline_service`](file:///d:/filework/excel-to-diagram/meta/services/activity_timeline_service.py#L9-L17) 的 UI 时间线与 `task_inbox_api` / `task_hold` / `task_assignment` / `task_state_machine`，全部是域内读模型。
  - 因此两张表都是**域内时间线**；D-PC-03（事件单出口）只约束跨应用事件，不适用于此处。`case_service` 走 outbox 是跨应用场景，不构成对这两张表的要求。
- **收窄后的要求**：
  1. `work_order_service._append_event` 已是 `service_events` 的唯一写点（[L2550-L2560](file:///d:/filework/excel-to-diagram/meta/services/work_order_service.py#L2550-L2560)）→ **无需改造**，登记为「合规单口」。
  2. `work_execution_service` 的事件写入（[L478-L489](file:///d:/filework/excel-to-diagram/meta/services/work_execution_service.py#L478-L489)，`_table_exists` 后直接 `ds.insert('task_events', ...)`，缺表静默跳过）MUST 改调 `record_task_event(...)`，删除旁路与静默跳过。
  3. 为 `work_execution` 使用的事件类型补登记 `EVENT_TYPES`，否则 `record_task_event` 会抛 `ValueError`。
- **验收标准**：
  - `grep "INSERT INTO task_events|insert('task_events'" meta/services/` 结果为空（唯一写在 `meta/core`）。
  - 写入字段集合覆盖改造前 payload（逐字段比对）；`exception_report` 的 `doc_ref` 幂等锚行为不变。
  - 缺表场景行为与现状一致（启动期 `ensure_task_event_tables` 保证存在）。
- **优先级**：Should
- **来源**：代码分析 + TBD-1 核实 + D-PC-03

### FR-006：可追溯登记参数化（P2，已移入 M3 Spec）

> **已移入** [`spec-service-common-capability-m3-2026-11-28.md`](./spec-service-common-capability-m3-2026-11-28.md) §3 / 附录 A。
> M3 结论：**不实施参数化登记器**（两域状态迁移配置源不同、领域模型不同），差异清单已固化。

- **描述**：序列号（`serial_number_service`，28 个公开方法）与包装单元（`handling_unit_service`，25 个公开方法）的 `precheck_* / register_* / change_status / reverse_*` 结构同构，且与已拆的 `receipt/serial_mixin.py` 三处重叠。系统 SHOULD 抽出「按单据类型 + 目标表参数化的三段式（校验 → 登记 → 冲销）」。
- **前置条件**：必须先产出「三处方法签名 / 表 / 错误码」差异清单；差异超过阈值则降级为「只统一表名解析与行读写（已由 FR-001/FR-003 覆盖）」，不强行合并。
- **头部产品对标**（`C`，公开资料）：SAP 把 Handling Unit（包装层级 + 唯一标识）与 Serial Number（单个物料实例，长度上限 30）作为**两个独立对象**维护，各有生命周期，仅共享「唯一标识 + 移动追溯」模式。→ 结论：**不合并两者模型**；三段式骨架亦不参数化（M3 §3）。
- **优先级**：Could（独立 Spec）

### FR-007：单据动作 profile 化（P2，已移入 M3 Spec）

> **已移入** [`spec-service-common-capability-m3-2026-11-28.md`](./spec-service-common-capability-m3-2026-11-28.md) §4~§7 / 附录 B。
> M3 结论：冲销侧已平台化（7 个 service 走 `reversal_orchestrator.execute`），一期只补「错误映射共享 + `profile ↔ schema` 一致性守卫」；post/cancel 外壳**定档不立项**（M3 D-M3-5：头部产品均以状态机 + 动作矩阵配置承载，无统一外壳先例）。

- **描述**：`vendor_invoice_match_service` 的 `post / cancel / reverse / create_red_document` 与已拆的 receipt、customer_invoice 各写一遍；`meta/core` 已有 `reversal_orchestrator.py` / `reversal_profiles.py` / `reversal_primitives.py` / `doc_flow_reversal.py` / `document_confirmation.py`。系统 SHOULD 把三类单据的差异注册为 reversal profile，复用现有编排器，**不新建第四套单据动作框架**。
- **前置条件**：先产出「三单动作差异清单（状态机、边、红字规则、幂等键）」；本 Spec 不承诺合并范围。
- **头部产品对标**（`C`，公开资料）：SAP 冲销 = 生成**引用原单的冲销凭证**（SD 开票取消走 VF11，冲销凭证自身不可再被冲销）。→ profile 至少固化三条硬规则：① 冲销单必须携带原单引用；② 冲销单不可再冲销（二阶拒绝）；③ 幂等键 = 原单 + 动作类型。
- **优先级**：Could（独立 Spec）

---

## 4. 非功能需求

### NFR-001：行为等价可验证（Must）

- **描述**：每个 FR 的实施 MUST 提供「改造前 vs 改造后」等价证据。
- **度量**：搬迁类改动用 AST `ast.dump(include_attributes=False)` 逐方法比对（missing / extra / differ / dup 必须为空）；替换类改动用原 service 测试 + 新增 core 单测；最终 `python d:\filework\test.py --failed` 全绿。

### NFR-002：不新增裸写 SQL（Must）

- **描述**：改造 MUST NOT 增加 `meta/services` 与 `meta/core` 下 `.execute('<字面量 INSERT/UPDATE/DELETE>')` 的数量。
- **度量**：`meta/tests/service/test_service_style_guard.py::test_no_new_raw_execute_write` 通过；`_RAW_SQL_BASELINE` 不新增条目、不开高任何已有基线。

### NFR-003：分层不反转（Must）

- **描述**：`meta/core/*` MUST NOT import `meta.services.*`；新增 core 模块只依赖 `meta.core` 内部与传入的 `data_source`。
- **度量**：`python -m ruff check --select F401,F811,F821 meta/core/<新文件>.py`；人工确认 import 段无 `meta.services`。

### NFR-004：可回滚（Must）

- **描述**：每个 FR 独立提交，单次提交只动一个能力簇；回滚单个 commit 不得引起其它能力簇失效。
- **度量**：提交按 FR 拆分，commit message 带 `FR-00X`；每个 commit 可独立 revert。

### NFR-005：性能不劣化（Should）

- **描述**：新增 helper MUST NOT 引入额外数据库往返或重复 YAML 解析。
- **度量**：`MetadataResolver.table_name` 复用类级缓存；`coercion` 全为纯函数；`repository_support` 每次调用只发 1 条 SELECT。

### NFR-006：可测试性（Must）

- **描述**：新增 core 能力 MUST 有单测，优先放入既有 [`meta/tests/core/test_core_utilities.py`](file:///d:/filework/excel-to-diagram/meta/tests/core/test_core_utilities.py)，不新开同类测试文件。

---

## 5. 外部接口需求（内部模块契约）

### IF-001：`MetadataResolver.table_name`

- **类型**：Python 类方法（模块 `meta/core/metadata_resolver.py`）
- **签名**：`table_name(entity_name: str, fallback: str) -> str`
- **行为**：`entity_name` 空 → 返回 `fallback`；YAML 声明 `table_name` → 返回声明值；未声明或解析异常 → 返回 `fallback`。
- **约束**：内部委托既有 `get_table_name`，不额外缓存，不落日志（沿用 `get_table_name` 的 debug 日志）。

### IF-002：`meta/core/coercion.py`

- **类型**：模块级纯函数
- **契约**：
  - `now_str() -> str`：`'%Y-%m-%d %H:%M:%S'`
  - `today_str() -> str`：`'%Y-%m-%d'`
  - `is_blank(value: Any) -> bool`：`None` 或「str 且 `strip()` 后为空」
  - `as_float(value: Any) -> Optional[float]`：空值 → `None`；不可转换 → `None`
  - `to_decimal(value: Any, default: Decimal = Decimal('0')) -> Decimal`：按 FR-002c 盘点结果确定最终签名
- **错误处理**：不抛异常（`to_decimal` 除零/非法输入返回 default）。

### IF-003：`meta/core/repository_support.py`

- **类型**：模块级函数（显式接收 `data_source`）
- **契约**：
  - `require_row(ds, table: str, row_id: Any, *, error: Type[Exception], field: str, message: str) -> Dict[str, Any]`
  - `load_children(ds, table: str, fk_column: str, fk_value: Any, *, order_by: str = 'id') -> List[Dict[str, Any]]`
  - `column_exists(ds, table: str, column: str) -> bool`
- **错误处理**：`require_row` 在 id 为空或查无时 `raise error(message, field_name=field)`；异常类型由调用方注入。

### IF-004：`meta/core/parameter_reader.py`

- **类型**：模块级函数
- **契约**：`read_parameter(ds, code: str, default: Any, *, org_id: Any = None, document_type_id: Any = None) -> Any`
- **行为**：懒加载 `ControlParameterResolver`；解析异常或无值 → 返回 `default`；不缓存跨请求结果。

### IF-005：事件统一入口

- **类型**：模块级函数
- **契约（跨应用）**：复用 `meta/core/event_outbox.enqueue_event(data_source, contract, entity_id, payload, transaction_id='', dedupe_key=None)`；`contract` 由 `PublisherContract` 构造；**不自行提交**。
- **契约（域内时间线）**：若 TBD-1 判定为域内，则新增一个域内入口函数（位置见 TBD-1 决策），签名固定为 `append(domain, event_type, entity_id, payload)`，且只允许该入口写 `*_events` 表。

---

## 6. 过渡需求

### TR-001：分批提交与灰度顺序

- **描述**：按 FR 分 3 个里程碑落地，每个里程碑独立可发布。
- **策略**：M1（FR-001/002a/003）→ M2（FR-002b/002c/004/005）→ M3（FR-006/007，已独立成 Spec）。M1 纯函数与委托替换，可随时 revert。

### TR-002：外部符号面不变

- **描述**：`from meta.services.<x>_service import <name>` 的所有既有导入名 MUST 继续可用。
- **策略**：不删除模块级 helper/常量的再导出；如移除本地 helper，同步在 `__all__` 保留兼容名（参考 receipt / customer_invoice 门面做法）。

### TR-003：多会话工作区下的提交纪律

- **描述**：工作区存在其它会话未提交改动（70+ 脏文件）。
- **策略**：只 `git add <精确路径>` + `git commit -- <精确路径>`；提交后 `git log --oneline -1` 校验；不 `git stash`、不 `git add -A`。

---

## 7. 约束与假设

### 7.1 技术约束

- 测试唯一入口：`python d:\filework\test.py --failed|--all|--single|--file`（禁 pytest，铁律 L1）。
- `meta/services` 的裸写 SQL 受 `test_service_style_guard.py` 与 `_RAW_SQL_BASELINE` 双重约束。
- `meta/core` 不得反向依赖 `meta/services`。
- 现有 `meta/core` 已有能力必须优先复用：`event_outbox` / `reversal_*` / `guard_support` / `record_validations` / `metadata_resolver` / `line_items` / `number_sequence_engine`。

### 7.2 业务约束

- 不改变任何单据的状态码、错误码 `rule` 值、事件 payload 字段集合。
- 不改变任何控制参数默认值与容差口径。
- 不合并各单据的业务规则（三单匹配容差、超收容差、SLA 日历、Case 阶段矩阵）。

### 7.3 假设

- **A-1**（Verified）：`MetadataResolver.get_table_name` 返回 `None` 时调用方需自行兜底，且已有类级缓存 → 见 §5 IF-001。
- **A-2**（Verified）：`event_outbox.enqueue_event` 要求调用方处于业务事务中且不自行提交 → 见源码 docstring。
- **A-3**（Verified，2026-11-28）：`service_events` 与 `task_events` 均为域内时间线，读写方均为本域 + UI 时间线，**无跨应用订阅方** → 见 FR-005 与 §9.6。
- **A-4**（Assumed）：`_blank` 的两种语义在实际调用点上不会产生行为差异，需 FR-002b 审计验证。

---

## 8. 优先级与里程碑

| ID | 需求 | 优先级 | 理由 |
|---|---|---|---|
| FR-001 | 表名解析统一 | Must | 字节级相同、4+ 份、零业务语义 |
| FR-002a | 时间函数统一 | Must | 字节级相同、5+ 份、纯函数 |
| FR-003 | 行读写骨架统一 | Must | 3 份以上重复，替换后减少分支不一致 |
| FR-002b | `is_blank` 统一 | Must（P1） | 需调用点审计，风险可控但非零 |
| FR-002c | 数值转换统一 | Should | 依赖 blank 语义，需排在其后 |
| FR-004 | 参数读取统一 | Should | 三套回退策略，收益中等 |
| FR-005 | 事件追加统一 | Should | 有既有决策 D-PC-03，但需先分类 |
| FR-006 | 可追溯登记参数化 | Could | 结构同构但差异未盘清 |
| FR-007 | 单据动作 profile 化 | Could | 收益最大、风险最高，需独立 Spec |

- 里程碑 1（M1）：FR-001 + FR-002a + FR-003 —— 纯工具层，行为等价可静态证明。
- 里程碑 2（M2）：FR-002b + FR-002c + FR-004 + FR-005 —— 需调用点审计；FR-005 已收窄为「`work_execution` 单点改调 `record_task_event` + 事件类型注册」。
- 里程碑 3（M3）：FR-006 + FR-007 —— 两份差异清单已出；范围与结论见 [`spec-service-common-capability-m3-2026-11-28.md`](./spec-service-common-capability-m3-2026-11-28.md)（FR-006 关闭不实施；FR-007 一期只补错误映射与声明守卫）。

---

## 9. 变更 / 设计提案（RFC）

### 9.1 现状分析

- **现有架构**：`meta/core/` 是引擎层，`meta/services/` 是业务层。三次拆分后，业务的「门面 + Mixin + 叶子 common/constants」模式已稳定；但叶子 `common.py` 只服务单包，跨包复用的工具仍各写一份。
- **现有问题**：
  1. 同一 helper 多份实现，改动易遗漏（例如 `_now` 至少 5 份）。
  2. 同名不同义（`_blank` 两种语义）导致「看起来一样、实际不同」的隐性缺陷。
  3. 事件写入存在旁路（work_order / work_execution 直插，case 走 outbox），下游消费者无法统一假设。
- **相关代码路径**：见 §3 各 FR 的证据列表。

### 9.2 目标态

- `meta/core/` 增加 3 个薄模块：`coercion.py`、`repository_support.py`、`parameter_reader.py`；`metadata_resolver.py` 增加 1 个类方法。
- `meta/services/` 各文件删除本地重复实现，改为委托调用；对外符号面不变。
- 事件写入收敛为「跨应用 → outbox；域内 → 单一入口」。

### 9.3 详细设计

**模块布局**

```
meta/core/
  metadata_resolver.py      # + table_name(entity, fallback)      [FR-001]
  coercion.py               # now_str/today_str/is_blank/as_float/to_decimal  [FR-002]
  repository_support.py     # require_row/load_children/column_exists          [FR-003]
  parameter_reader.py       # read_parameter(...)                              [FR-004]
  event_outbox.py           # 复用 enqueue_event（不改）                        [FR-005]

meta/tests/core/
  test_core_utilities.py    # 追加以上单测
```

**逐文件改动清单（M1）**

| 文件 | 改动 | 保留兼容 |
|---|---|---|
| `meta/core/metadata_resolver.py` | 新增 `table_name` 类方法 | — |
| `meta/core/coercion.py` | 新建（5 个纯函数） | — |
| `meta/core/repository_support.py` | 新建（3 个函数） | — |
| `meta/services/vendor_invoice_match_service.py` | `_table_name/_receipt_table/_receipt_line_table/_shipment_line_table` → 委托；模块级 `_now` → import | 保留模块级别名 |
| `meta/services/serial_number_service.py` | `_table_name` 等表名 helper → 委托；`_now/_today` → import；`_require_row` → `require_row` | 保留别名 |
| `meta/services/handling_unit_service.py` | 同上 + `_require_row` | 保留别名 |
| `meta/services/work_order_service.py` | `_now` → import（`_blank/_num` 留到 M2） | 保留别名 |
| `meta/services/work_execution_service.py` | `_now` → import（`_blank` 留到 M2） | 保留别名 |
| `meta/services/case_service.py` | `_now` → import；`_load_line` → `load_children` | 保留别名 |
| `meta/services/sales_order_guard_service.py` | `_load_line` → `load_children`（`_num` 留到 M2） | 保留别名 |

**关键实现约束**

- 所有新 core 函数**不做模块级 `MetadataResolver` import**，改为函数内局部 import，避免导入期触发 YAML 解析（沿用现有 service 的懒加载写法）。
- `require_row` 用参数注入异常类型与字段名，core 内不得出现 `VendorInvoiceError` / `SerialError` 等业务异常名。
- 表名 helper 保留「实体名 → 表名」的元数据驱动语义，**不许**在 core 内硬编码业务表名。

### 9.4 备选方案

| 方案 | 优点 | 缺点 | 决策 |
|---|---|---|---|
| A. 维持现状，各文件自带 helper | 零改动、零风险 | 重复继续增长；同名不同义缺陷持续 | 否决 |
| B. 把 helper 复制到 `meta/services/common.py` 供各 service import | 改动小、无需动 core | 业务层又多一处「公共大杂烩」；仍与 core 职责重叠 | 否决 |
| C. 收敛到 `meta/core/` 薄模块（本方案） | 分层正确、SSOT、可单测、复用既有 `metadata_resolver` | 需逐文件替换并验证行为等价 | **采纳** |
| D. 一次性做 FR-001~007（含 profile 化） | 一次收敛到位 | 单据动作差异未盘清，风险不可控 | 否决，拆 M1/M2/M3 |

### 9.5 实施与迁移计划

- **实施顺序**：
  1. 新建 core 模块 + 单测（不改 service）→ 提交。
  2. 逐文件替换 M1 项 → 每文件一次提交。
  3. 每批后跑 `python d:\filework\test.py --failed`；通过后进入下一批。
  4. M2 先出 `_blank` 调用点审计表，再替换。
- **风险与缓解**：
  - R1：`_blank` 语义变化改变分支 → 缓解：只替换审计通过的文件，其余登记豁免；单测覆盖 `' '` 与 `0`。
  - R2：事件 payload 字段变化破坏下游 → 缓解：字段集合逐字段比对；先分类再迁移。
  - R3：新 core 模块引入 `meta.services` 依赖造成循环 import → 缓解：NFR-003 + ruff F401/F811/F821 + 人工 import 检查。
  - R4：工作区其它会话脏文件被误提交 → 缓解：TR-003 精确路径提交 + 提交后 `git log` 校验。
- **测试策略**：
  - 单元：`meta/tests/core/test_core_utilities.py`（新增函数全覆盖）。
  - 集成：`meta/tests/service/` 下涉及的 8 个 service 相关测试文件。
  - E2E：M1/M2 不涉及接口契约变化，不新增 E2E；`--all` 后必须再跑 `--failed` 串行确认。
- **回滚方案**：按 FR 独立 commit，单条 `git revert`；core 新模块为纯新增，revert service 侧提交即恢复。

#### 9.5.1 实施记录（2026-11-28，M1+M2）

| 提交 | 内容 |
|---|---|
| `c6c8d1b8` | 新增 `meta/core/coercion.py` / `repository_support.py` / `parameter_reader.py` + `MetadataResolver.table_name` + 单测 |
| `72cafeb4` | `task_events` 登记 `measurement_reversed` 事件类型（FR-005 前置） |
| `8791049b` | 7 个 service 复用 core 通用能力（FR-001~FR-005） |
| `0a94eba5` | `INDEX.md` / `AGENTS.md` 登记通用能力 SSOT（TBD-5） |

- 测试证据：`meta/tests/core/test_core_utilities.py` 22 项；`test_work_order_service.py` 41 / `test_case_service_grc.py` 22 / `test_vendor_invoice_match.py` 33 / `test_hu_service.py` 16 / `test_measurement_reverse.py` 6 / `test_serial_number_service.py` / `test_work_execution_service.py` / `test_sales_order_guard.py` 全绿。
- FR-003 范围修正：vendor / case 的 `_load_line` 返回 Optional、非抛错语义，未替换为 `require_row`，避免行为变化。
- FR-002c：仅完成 `as_float` 收敛；`to_decimal` / `_dec` / `_q4` 按 TBD 保留，待各实现盘点后再合并。
- 已知外部阻塞：`test_service_style_guard.py` 报 `work_order_closure_service.py: 1 > 0`，该裸写在 HEAD 已存在且基线表缺该文件条目，与本轮改动无关（Spec 约束「基线不动」）。

---

### 9.6 头部产品对标（方向性结论）

> 证据等级：公开资料二手核对（非官方文档逐条引证），仅用于方向性决策，不作为实现细节依据。

| 决策点 | 头部产品做法 | 对本案的结论 |
|---|---|---|
| 空值语义（FR-002b） | SAP ABAP `IS INITIAL` 对空格填充的字符字段判真；Oracle 中 `''` 即 NULL | 统一为「`strip()` 后为空即空」，与主流 ERP/DB 一致 |
| 审计时间线 vs 集成事件（FR-005） | SAP 用变更凭证（CDHDR/CDPOS）承载审计追溯，用 Business Events / Event Mesh 承载跨应用集成，两者分治 | 域内时间线保留专表（`service_events` / `task_events`），跨应用事件才走 `event_outbox`；不强行统一 |
| HU 与序列号（FR-006） | HU = 包装层级 + 唯一标识；Serial Number = 单个物料实例，各自独立对象 | 不合并模型，只共享骨架 |
| 冲销（FR-007） | 冲销生成引用原单的冲销凭证，冲销凭证不可再冲销 | profile 固化「引用原单 / 二阶拒绝 / 幂等键 = 原单 + 动作」 |
| 兼容性（TR-002） | SAP 以 released API / compatibility view 保外部符号面 | 保留模块级别名与 `__all__` 兼容名，符合既有拆分做法 |

## 10. TBD 清单

| ID | 事项 | 缺失信息 | 下一步 |
|---|---|---|---|
| TBD-1 | FR-005 事件归属 | **已关闭**：工单侧为 `service_events`（非 `work_order_events`），与 `task_events` 同为域内时间线，无跨应用订阅方 | 结论已写入 FR-005 / §9.6 |
| TBD-2 | FR-002b `_blank` 统一 | **已关闭**：审计 8 个候选文件后，vendor / serial / handling_unit / work_execution / sales_order_guard 原本即 `strip()` 语义，已收敛；仅 `work_order_service` 保留本地实现（纯空格视为非空，改变会动建单/SLA 报错路径），豁免 1/2 | 结论已写入代码注释与 §9.5.1 |
| TBD-3 | FR-006/007 是否本轮实施 | **已关闭**：M3 Spec 已产出并定档——FR-006 关闭（两域状态迁移配置源不同，不参数化）；FR-007 一期只补「错误映射共享 + `profile ↔ schema` 守卫」，post/cancel 外壳（`Confirmation`）另立 Spec | 见 [`m3 Spec`](./spec-service-common-capability-m3-2026-11-28.md) §3~§7 |
| TBD-4 | 新模块命名 | **已关闭**：按建议命名实施（`coercion` / `repository_support` / `parameter_reader`） | 无 |
| TBD-5 | 文档同步 | **已完成**：`INDEX.md`「通用能力 SSOT」+ `AGENTS.md` 新增约束条目 | 提交 `0a94eba5` |
| TBD-6 | FR-002c `to_decimal` 是否合并 | **已关闭（不合并）**：仓内 23 处实现（`_dec` / `_to_decimal` / `_q4`），返回类型（`Decimal` vs `Optional[Decimal]`）、`field_name` 参数、错误类型三类均不一致，强行合并需改调用方语义 | 仅保留 `as_float`；`to_decimal` 待统一口径后另立 Spec |
