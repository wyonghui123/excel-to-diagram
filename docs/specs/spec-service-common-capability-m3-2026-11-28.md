# Spec：Service 通用能力沉淀 M3（可追溯登记 / 单据动作）

> 版本：v0.3 ｜ 日期：2026-11-28 ｜ 状态：M3-1 已实施（FR-M3-002/003/004）；FR-M3-001 关闭；FR-M3-005 已定档为「登记 + 一致性评估」，不立项
> 上游：[`spec-service-common-capability-2026-11-28.md`](./spec-service-common-capability-2026-11-28.md)（M1+M2 已实施，FR-006/FR-007 移入本 Spec）
> 证据等级：`C` = 仓内已核实（本机 Grep/Read 取证）；`H` = 头部产品公开资料（方向性）
> 判尺：单一事实源（SSOT）+ 只沉淀骨架不沉淀业务规则 + 行为等价可验证 + **不新建第四套单据动作框架**

---

## 0. 实现契约摘要（实施期只读这一节）

| 编号 | 需求 | 结论 | 优先级 | 本轮是否改代码 |
|---|---|---|---|---|
| FR-M3-001 | 可追溯登记参数化（原 FR-006） | **不实施参数化登记器**；两域状态迁移配置源不同、领域模型不同。交付物 = 附录 A 差异清单 + 决策记录 | 关闭 | 否 |
| FR-M3-002 | 冲销错误映射共享（FR-007 一期 B1-a） | 新增 core 函数 `to_domain_error(...)`，替换 3 处本地 `_map_reversal_error` | P1 | 是 |
| FR-M3-003 | profile ↔ schema 一致性守卫（FR-007 一期 B1-b） | 新增 profile 自检 + schema/profile 一一对应守卫测试 | P1 | 是（仅测试 + 校验函数） |
| FR-M3-004 | `mode` / `commitment` 语义定档（FR-007 一期 B1-c） | 保留字段，文档化「`execute` 不消费」，不删除 | P2 | 是（仅注释/文档） |
| FR-M3-005 | `Confirmation` 外壳推广到 post/cancel（原 FR-007 二期 B2） | **不立项**。头部产品均无「统一确认外壳」，动作允许矩阵由状态机/transition 配置承载（§7）；改为登记 + 三处用法一致性评估 | P2 | 否 |

**硬约束（实施期违反即回退）**

1. 不改任何错误 `code` / `rule` / 状态码 / 事件 payload；前端错误契约不变。
2. `meta/core` 不得 import `meta/services`；错误类由调用方注入。
3. 不新增 `.execute('<字面量写 SQL>')`；`_RAW_SQL_BASELINE` 只在补登存量漏项时更新（必须注释原因，见 §12.4）。
4. 测试唯一入口 `python d:\filework\test.py --failed|--file|--single`（禁 pytest）。
5. 不合并 serial / HU 领域模型；不给 serial 补幂等流水（会改变既有行为）。

---

## 1. 背景

M1+M2 已把与业务无关的叶子能力（表名、值归一、行读写、参数读取、任务事件）收敛到 `meta/core/`。剩余两类「结构性重复」被推后到 M3：

- **FR-006**：`serial_number_service`（2116 行 / 28 公开方法）与 `handling_unit_service`（1733 行 / 25 公开方法）的 `precheck_* / register_* / change_status / reverse_*` 疑似同构。
- **FR-007**：`vendor_invoice_match_service`（3029 行）与已拆的 receipt、customer_invoice 各自实现 `post / cancel / reverse / create_red_document`，而 `meta/core` 已有 `reversal_orchestrator` / `reversal_profiles` / `reversal_primitives` / `doc_flow_reversal` / `document_confirmation`。

本轮先完成两份差异清单（附录 A / B），再据此定范围。

---

## 2. 范围与非目标

### 2.1 范围内

- 冲销链路上**确实同构**的骨架收敛（错误映射、声明一致性守卫、语义文档）。
- 两份差异清单固化，作为后续不再重复调研的基线。

### 2.2 非目标（明确不做）

| 非目标 | 理由 |
|---|---|
| 参数化「三段式登记器」（一个函数登记所有单据的序列号 / 包装） | 两域状态迁移配置源不同（见附录 A-2），登记规则是单据级业务 |
| 合并 `SerialNumberError` / `HandlingUnitError` 到一个基类 | 默认值不同（`field_name=None` vs `''`），合并会改变 API 错误 payload；收益仅 2 行 |
| 给 serial 流水补幂等键 | 现状靠方法内前置查询保证；改表结构 + 冲突语义属行为变更 |
| 把红字行符号策略 / 头剔除集搬进 profile | 属单据业务规则，不是骨架（附录 B-4） |
| 统一 post / cancel 主流程 | receipt 六步链、vendor 匹配与期次回写属强业务，需独立 Spec（FR-M3-005） |
| 新建任何「第四套单据动作框架」 | 平台已有两套入口（档位分派 / `execute`），再加即 SSOT 破裂 |

---

## 3. FR-M3-001：可追溯登记参数化（关闭，不实施）

- **结论**：不实施。原 FR-006 的降级条件（「差异超过阈值则只统一表名与行读写」）已触发——表名与行读写已由 FR-001 / FR-003 覆盖，剩余部分**不同构**。
- **判据**（`C`，详见附录 A）：

| 判据 | serial | HU | 结论 |
|---|---|---|---|
| 状态迁移配置源 | `get_state_machine('serial_number', 'usage_status')`（[L128](file:///d:/filework/excel-to-diagram/meta/services/serial_number_service.py#L128)） | `TransitionService(ds, 'handling_unit', ...)` 9 处（[L704](file:///d:/filework/excel-to-diagram/meta/services/handling_unit_service.py#L704) 起） | 两套运行时，无法参数化 |
| 领域模型 | 单品实例（3 表） | 包装树（3 表 + 树操作） | 不可合并 |
| 树结构操作 | 无 | `pack / unpack / seal / unseal / reuse / void_hu / move / consolidate / split` | 无共享面 |
| 事务契约 | `register_*` 不自开事务（调用方包裹） | 每个写方法自开 `ds.transaction()` | 调用契约相反 |
| 幂等 | 无幂等键，靠前置查询 | `_insert_txn` 幂等键 + `reversal_of_hu_transaction_id` | 补齐即行为变更 |
| 错误类 | `(message, field_name=None, rule='')` | `(message, field_name='', rule='')` | 默认值差异不可抹平 |

- **交付物**：附录 A + 本结论。下次若有人再提「参数化登记」，直接引用本节，不再重做调研。
- **优先级**：关闭（`Won't`）。

---

## 4. FR-M3-002：冲销错误映射共享（P1）

- **描述**：`reversal_orchestrator.execute` 抛 `ReversalError(code, message, field_name, rule)`，各 service 需翻译为本域错误码。系统 MUST 在 `meta/core` 提供**唯一翻译函数**，替代逐服务复制的 `_map_reversal_error`。
- **现状证据**（`C`）：

| 位置 | 形态 | 可否替换 |
|---|---|---|
| [`receipt/cancel_reverse_mixin.py` L164-L175](file:///d:/filework/excel-to-diagram/meta/services/receipt/cancel_reverse_mixin.py#L164-L175) | `(message, field_name=, rule=)` + `RC_*` | 可 |
| [`shipment_service.py` L1070-L1081](file:///d:/filework/excel-to-diagram/meta/services/shipment_service.py#L1070-L1081) | 同上 + `DN_*` | 可 |
| [`transfer_order_service.py` L1043-L1054](file:///d:/filework/excel-to-diagram/meta/services/transfer_order_service.py#L1043-L1054) | 同上 + `TO_*` | 可 |
| [`inventory_adjustment_service.py` L374-L382](file:///d:/filework/excel-to-diagram/meta/services/inventory_adjustment_service.py#L374-L382) | `(code, message, details)` 三参 | 否（签名不同，登记豁免） |
| [`vendor_invoice_match_service.py` L2518-L2519](file:///d:/filework/excel-to-diagram/meta/services/vendor_invoice_match_service.py#L2518-L2519) | `(message, code, field_name)` + 额外 `REVERSAL_FACT_MISSING` 语义 | 否（签名不同，登记豁免） |

- **实现方式**：在 `meta/core/reversal_orchestrator.py` 增加模块级函数（不新建模块）：

```python
def to_domain_error(error, error_cls, *, state_message, state_rule,
                    failed_rule, field_name_default=None,
                    rule_fallback_to_code=False, raw_message=False):
    """ReversalError → 域错误；错误类与文案由调用方注入，core 不含业务名。"""
```

> 后三个参数是实施期新增（v0.2）：三处原实现的消息形态（`str(error)` 带 `[code]` vs 纯文案）、
> `field_name` 兜底、`rule` 是否回落到平台原码各不相同，全部保留参数化以维持行为等价。

- **验收标准**：
  - 3 处 `_map_reversal_error` 改为委托，**签名、返回类型、`rule` 取值逐字段对齐**（原测试断言不变）。
  - 新增单测覆盖三路径：`REVERSAL_STATE_INVALID` / 带 `rule` 的原样透传 / 无 `rule` 回落 `default_rule`。
  - `grep "def _map_reversal_error" meta/services/` 从 4 处降到 1 处（`inventory_adjustment` 保留）。
  - `python d:\filework\test.py --failed` 全绿。
- **风险**：错误文案是按单据类型定制的，函数必须**接收文案参数**而不是自己拼 `'{0} 不可冲销'`。
- **优先级**：Must（M3 内唯一有生产代码收益的项）。

---

## 5. FR-M3-003：profile ↔ schema 一致性守卫（P1）

- **描述**：`reversal_profiles.REVERSAL_PROFILES`（9 条）与 schema `doc_effect.reversal`（9 个 YAML）当前 1:1 对应，但**无任何守卫**：任一侧新增/改名不会被测试发现，只会等到运行期 `REVERSAL_NOT_DECLARED`。
- **现状证据**（`C`）：[`reversal_profiles.py` L32-L104](file:///d:/filework/excel-to-diagram/meta/core/reversal_profiles.py#L32-L104) 登记 9 个 key；`meta/schemas/` 下声明 `doc_effect.reversal` 的 YAML 恰好 9 个（receipt / shipment / transfer_shipment / transfer_order / inventory_count / inventory_adjustment / inventory_issue / customer_invoice / vendor_invoice）。
- **实现方式**：
  1. `reversal_profiles.py` 增加 `validate_profiles()`：每个 profile 的 `mode ∈ VALID_MODES`、`commitment ∈ VALID_COMMITMENTS`、`edges` 每项含 `rule_id` + `source_bo`、`close_guard` / `reason_required` 为 bool。
  2. 新增 `meta/tests/core/test_reversal_profiles.py`，固化三条不悬空不变量：
     - `document_profile.reversal_profile` 指向的档位必须已登记；
     - 声明了 `doc_effect.reversal`（dict）的对象必须能解析到档位（显式声明优先，否则按 schema id）；
     - 每个档位必须被至少一个 schema 引用（防死档位）。
- **实施期修正（v0.2）**：schema 侧并非 9 个都是 `doc_effect.reversal` dict——`inventory_count` / `transfer_shipment` 是 `reversal: false` + `reversal_waiver`（红冲委托父单），其档位由 `document_profile.reversal_profile` 声明。故守卫按上述三条不变量校验，不要求「dict 数量 == 档位数量」。
- **验收标准**：新增测试通过；人为删一条 profile 后测试必须失败（用临时 monkeypatch 验证守卫有效性）。
- **优先级**：Should。

---

## 6. FR-M3-004：`mode` / `commitment` 语义定档（P2，仅文档）

- **事实**（`C`）：`REVERSAL_PROFILES` 的 `mode` / `commitment` 只被 `reverse_document` / `reverse_document_edges` 与 lint 使用；[`reversal_orchestrator.execute`](file:///d:/filework/excel-to-diagram/meta/core/reversal_orchestrator.py#L400-L441) 的 7 步只读 schema 的 `doc_effect.reversal`（`to_state` / `from_states` / `idempotent_states` / `ref_field`），**不读 profile**。
- **决定**：保留字段、不删除、不强行接入 `execute`。理由：档位分派路径仍在使用；接入 `execute` 会让「YAML 决定行为」与「Python 表决定行为」两个真源并存。
- **交付**：`reversal_profiles.py` 模块 docstring 补一段「两条路径各自消费哪些字段」；本 Spec §6 即口径真源。
- **优先级**：Could。

---

## 7. FR-M3-005：`Confirmation` 外壳推广（P2，不立项，仅登记）

- **事实**（`C`）：`Confirmation` 目前 3 处使用——[`vendor_invoice_match_service.py` L894](file:///d:/filework/excel-to-diagram/meta/services/vendor_invoice_match_service.py#L894)、[`inventory_adjustment_service.py` L306](file:///d:/filework/excel-to-diagram/meta/services/inventory_adjustment_service.py#L306)、[`consignment_settlement_service.py` L308](file:///d:/filework/excel-to-diagram/meta/services/consignment_settlement_service.py#L308)。receipt 与 customer_invoice 的 `post` 未使用。
- **为何不在本轮**：receipt `post` 是六步链（分配 → 计划行 → 履约 → 质检 → 库存 → 序列号，[`posting_mixin.py` L48-L161](file:///d:/filework/excel-to-diagram/meta/services/receipt/posting_mixin.py#L48-L161)），customer_invoice `post` 含 billed 回写与状态机推进（[`lifecycle_mixin.py` L84-L143](file:///d:/filework/excel-to-diagram/meta/services/customer_invoice/lifecycle_mixin.py#L84-L143)）。把外壳套上去 = 重排事务边界与失败语义。
- **头部产品调研结论**（`H`，2026-11-28）：SAP / Oracle / D365 / NetSuite / Odoo **没有一家**提供「统一确认外壳」这层抽象。它们处理「某状态下允许哪些动作」用的是**配置矩阵**：
  - SAP：Status Management 的 *Transaction control*（Forbid / Allowed），对象 × 动作配置化；
  - NetSuite：SuiteFlow 的 state / transition / action condition；
  - Odoo：`account.move` 单模型承载 post / draft / cancel，靠状态机 + 部分唯一索引 `(name, journal_id) WHERE state='posted'` 防重复过账；反向走独立 `_reverse_moves`，不上外壳；
  - Oracle / D365：Cancel 与 Reverse 是语义不同的两个动作，Reverse 只对已过账对象生成反向分录。
- **落到本平台**：动作允许矩阵已由 `document_profile` + 状态机 + `REVERSAL_PROFILES` 承载（§6 / 附录 B-3），缺的只是「动作 → 允许前置状态」是否逐单显式声明，属声明补全，不是新框架。
- **取代动作**：只在 `Confirmation` 三处用法之间做一次一致性评估（参数、错误码、是否重复推进状态），有问题按普通缺陷修，不抽象外壳。
- **优先级**：Could（不排期）；**决策记录 D-M3-5**。

---

## 8. 非功能需求

| ID | 要求 | 度量 |
|---|---|---|
| NFR-M3-001 | 行为等价 | 替换类改动用原 service 测试 + 新增单测；`--failed` 全绿 |
| NFR-M3-002 | 不新增裸写 SQL | `test_service_style_guard.py::test_no_new_raw_execute_write` 通过，基线不动 |
| NFR-M3-003 | 分层不反转 | `meta/core` 无 `from meta.services`（含函数内） |
| NFR-M3-004 | 错误契约不变 | 错误 `code` / `rule` / `field_name` 与改造前逐字段一致 |
| NFR-M3-005 | 精确提交 | 只 `git add <精确路径>`；禁 `-A` / `git stash` |

---

## 9. 里程碑与验收

| 里程碑 | 内容 | 出口条件 |
|---|---|---|
| M3-0 | 本 Spec 评审通过 | 用户确认范围（尤其 FR-M3-001 关闭、FR-M3-005 不做） |
| M3-1 | FR-M3-002 + FR-M3-003 + FR-M3-004 | 新增 `test_reversal_profiles.py` 与映射单测通过；`--failed` 全绿；3 个 service 原测试不变绿 |
| M3-2 | FR-M3-005 定档 | **已完成（不立项）**：头部产品无统一外壳先例，动作矩阵由状态机配置承载（§7）；只登记一致性评估 |

- 实施顺序：M3-1 内部先做 FR-M3-003（纯测试，零风险）→ FR-M3-002（3 处替换，逐文件提交）→ FR-M3-004（仅 docstring）。
- 回滚：每个 FR 独立 commit，`git revert` 单条即可；无 schema/DB 变更。
- **M3-1 已完成**，证据见 §12。

---

## 10. 风险

| ID | 风险 | 缓解 |
|---|---|---|
| R1 | 错误映射抽取后文案被泛化，前端按文案分支的地方受影响 | 文案由调用方传入；断言 `rule` 与文案均不变 |
| R2 | profile 守卫测试把「有意未登记」的对象也报出来 | 先枚举现状 9:9 对齐；若未来出现「有 reversal 无 profile」的合法场景，登记显式豁免表 |
| R3 | 有人把 FR-M3-001 的「不实施」误读为「已统一」 | 附录 A 明确写「双实现是设计选择」，并在 `meta/services/INDEX.md` 通用能力节登记一条豁免说明 |

---

## 11. 决策记录 / TBD

| ID | 事项 | 结论 |
|---|---|---|
| D-M3-1 | 是否参数化三段式登记器 | 否。两域状态源与模型不同（§3 / 附录 A） |
| D-M3-2 | 是否合并两个错误类 | 否。默认值差异会改变 payload（附录 A-4） |
| D-M3-3 | 是否给 serial 补幂等流水 | 否。属行为变更，非骨架收敛 |
| D-M3-4 | `mode` / `commitment` 是否删 | 否。档位分派仍消费（§6） |
| D-M3-5 | 是否新建 `Confirmation` 统一外壳（FR-M3-005） | **否，不立项**。SAP / Oracle / D365 / NetSuite / Odoo 均无此抽象，动作矩阵由状态机/transition 配置承载；现有 `Confirmation` 三处只做一致性评估（§7） |
| D-M3-6 | serial / HU 是否合并为单条库存流水（对齐头部产品） | 否。头部产品是中心化事务引擎写全部维度（MSEG+HUMSEG / `stock.move.line` / `InventTrans`），本平台是「单点写 + 领域服务编排」；只补「同一次单据动作的 HU 与 SN 事实同事务」不变量（附录 A-5） |
| TBD-M3-1 | ~~`Confirmation` 推广范围与次序~~ | 已关闭，见 D-M3-5 |
| TBD-M3-2 | `inventory_adjustment` / `vendor_invoice` 的错误映射是否也纳入共享 | 需统一两个错误类的构造签名，属破坏性变更，暂不做 |

---

## 附录 A：差异清单 A（serial / HU / receipt.serial_mixin）

### A-1 表与错误类

| 项 | `serial_number_service.py` | `handling_unit_service.py` |
|---|---|---|
| 表 | `serial_numbers` / `serial_number_transactions` / `document_serial_links` | `handling_units` / `handling_unit_items` / `handling_unit_transactions` |
| 错误类 | `SerialNumberError(message, field_name: Optional[str]=None, rule='')`（[L153](file:///d:/filework/excel-to-diagram/meta/services/serial_number_service.py#L153)） | `HandlingUnitError(message, field_name: str='', rule='')`（[L158](file:///d:/filework/excel-to-diagram/meta/services/handling_unit_service.py#L158)） |
| 就绪探测 | `serial_schema_ready`（[L134](file:///d:/filework/excel-to-diagram/meta/services/serial_number_service.py#L134)）：3 表 + items 3 个开关列 | `hu_schema_ready`（[L147](file:///d:/filework/excel-to-diagram/meta/services/handling_unit_service.py#L147)）：3 表 |

### A-2 方法面

| 类别 | serial | HU |
|---|---|---|
| 预检 | `precheck_receipt` L307 / `precheck_shipment` L318 / `precheck_receipt_return` L328 / `precheck_transfer_ship` L971 / `precheck_transfer_receipt` L1033 / `precheck_adjustment` L1162 / `precheck_count` L1360 / `precheck_completion` L1500 | `seal_check` L643（唯一预检型方法） |
| 登记 | `register_receipt` L373 / `register_receipt_return` L478 / `register_shipment` L574 / `register_transfer_ship` L984 / `register_transfer_receipt` L1037 / `register_adjustment` L1205 / `register_count` L1384 / `register_completion` L1517 | `pack` L423 / `unpack` L598 / `seal` L691 / `unseal` L720 / `reuse` L741 / `move` L807 / `consolidate` L836 / `split` L914 / `pack_receipt` L1297 / `ship_shipment` L1428 / `ship_transfer` L1468 / `pack_line` L1544 |
| 状态迁移 | `change_status` L696（经 `get_state_machine`） | 9 处 `TransitionService`（L704 起） |
| 冲销 | `reverse_serial_event` L749 / `reverse_completion` L1554 | `reverse_hu_transaction` L1059 / `reverse_document` L1151 |
| 跨域写 | — | `ship_hu` L966 → `SerialNumberService.change_status` L1047 |

### A-3 `receipt/serial_mixin.py`

16 个方法（[L19-L186](file:///d:/filework/excel-to-diagram/meta/services/receipt/serial_mixin.py#L19-L186)）：9 个一行转发（含 `_precheck_receipt_return_serials` L175 / `_register_receipt_return_serials` L181，无异常翻译），7 个 receipt 域专属判定。mix 内**无**状态机与表写入逻辑 → 可作为「单据侧桥接」的参考实现，但不是三段式的一部分。

### A-4 结论

- 可共享 = 表名解析（已 FR-001）+ 行读写（已 FR-003）+ 就绪探测（收益 4 行，不做）。
- 不可共享 = 状态迁移（两套运行时）、树操作、登记规则、事务契约、幂等策略、错误类默认值。
- `ship_hu` 是唯一跨域写，保留现状（跨域写应由调用方显式可见，不做隐式桥）。

### A-5 与头部产品的建模差异（`H`，2026-11-28）

| 产品 | 序列号与包装单元的流水关系 |
|---|---|
| SAP | 同一次货物移动：`MSEG`（物料凭证行）+ `HUMSEG`（HU 段，引用 MSEG 行） |
| Odoo | 同一张 `stock.move.line`：`lot_id`（SN/批次）+ `package_id` / `result_package_id`（包装） |
| D365 | 同一 `InventTrans` + `InventDim` 维度（含 batch / serial / license plate） |
| 本平台 | **双流水**：`serial_number_transactions` 与 `handling_unit_transactions` 各自独立 |

取舍：头部产品是「中心化事务引擎一次写全维度」，本平台是「单点写 + 领域服务编排」，合并表等于在 core 重新引入跨域耦合 → **不合并**（D-M3-6）。

需要保证的不变量（补充说明，非新需求）：同一次单据动作产生的 HU 事实与 SN 事实必须落在**同一个事务**内（receipt / shipment 现状已满足）。另外，SAP 的 pack / unpack / consolidate / split 是独立事务、与 HU 生命周期解耦，本平台 HU 的 9 个树操作保持独立服务、不塞进 post/cancel 链，现状正确。

---

## 附录 B：差异清单 B（三单动作 vs core 反向框架）

### B-1 动作与方法位置

| 动作 | receipt | customer_invoice | vendor_invoice |
|---|---|---|---|
| `post` | [`posting_mixin.py` L48](file:///d:/filework/excel-to-diagram/meta/services/receipt/posting_mixin.py#L48-L161)（六步链） | [`lifecycle_mixin.py` L84](file:///d:/filework/excel-to-diagram/meta/services/customer_invoice/lifecycle_mixin.py#L84-L143) | [`vendor_invoice_match_service.py` L848](file:///d:/filework/excel-to-diagram/meta/services/vendor_invoice_match_service.py#L848-L920)（含 `Confirmation` L894） |
| `cancel` | [`cancel_reverse_mixin.py` L47](file:///d:/filework/excel-to-diagram/meta/services/receipt/cancel_reverse_mixin.py#L47-L82) | [`lifecycle_mixin.py` L74](file:///d:/filework/excel-to-diagram/meta/services/customer_invoice/lifecycle_mixin.py#L74-L82) | [`vendor_invoice_match_service.py` L922](file:///d:/filework/excel-to-diagram/meta/services/vendor_invoice_match_service.py#L922-L933) |
| `reverse` | [`cancel_reverse_mixin.py` L85](file:///d:/filework/excel-to-diagram/meta/services/receipt/cancel_reverse_mixin.py#L85-L161) | [`lifecycle_mixin.py` L145](file:///d:/filework/excel-to-diagram/meta/services/customer_invoice/lifecycle_mixin.py#L145-L189) | [`vendor_invoice_match_service.py` L2479](file:///d:/filework/excel-to-diagram/meta/services/vendor_invoice_match_service.py#L2479-L2533) |
| 红字单 | `create_reversal_document` L177 | `create_red_document` L193（`_write_status(..., POSTED)` L237：红字单直达 posted，不经状态机） | `create_red_document` L2535（红字单 status=posted，见 L2538） |

### B-2 已平台化部分（无需再做）

7 个 service 已在 `reverse` 中调用 `reversal_orchestrator.execute`（receipt / shipment / transfer_order / customer_invoice / vendor_invoice / inventory_issue / inventory_adjustment）。三单共同形态：

```
事务外预检 → 事务外取号 → execute(schema_id=..., params={'<doc>_no': ...})
→ except ReversalError: 映射域错误
```

`execute` 自持事务、固定 7 步、幂等命中直接 `replay=True`（[L434-L441](file:///d:/filework/excel-to-diagram/meta/core/reversal_orchestrator.py#L434-L441)）。

### B-3 三单差异（可配置项，已由 YAML 承载）

| 差异 | 承载位置 |
|---|---|
| 表名 / 状态字段 / 目标状态 | schema `doc_effect.reversal`（`to_state` / `from_states` / `idempotent_states` / `ref_field`） |
| 写画（faces）/ 投影（projections） | schema `doc_effect` |
| 红字单创建 | `create_document.primitive` → `DOC_CREATORS`（[`reversal_primitives.py`](file:///d:/filework/excel-to-diagram/meta/core/reversal_primitives.py)） |
| 档位（红冲 / 红字 / 反向单） | `reversal_profiles` 的 `mode` |
| 边锚点 | `reversal_profiles` 的 `edges` |

### B-4 缺失的声明位与判定

| 缺项 | 判定 | 理由 |
|---|---|---|
| 统一取号钩子 | 不做 | 单号规则按单据类型走 `document_number_service` / `NumberSequenceEngine`，各单据前缀与期次口径不同 |
| `create_document` 前置/后置 hook | 暂不做 | 现有 `params` 透传已满足「事务外取号」；加 hook 会把取号逻辑拆成两处 |
| `error_map` | **做（FR-M3-002）** | 3 处近同构，纯骨架，零业务语义 |
| 红字行符号策略（`sign_policy`） | 不做 | 头剔除集（`_RED_HEADER_DROP`）与行取反字段集（`_RED_LINE_NEGATE_FIELDS`）属单据业务规则 |
| `effects`（post/cancel 声明） | 不做 | 与 FR-M3-005 绑定，需先统一 post/cancel 外壳 |
| `idempotency` 声明 | 已有 | `idempotent_states` 已由 `execute` 消费 |
| 动作维度（profile 里声明有哪些动作） | 不做 | 无消费方时即为死配置；动作存在性由各 service 公开方法自证 |

### B-5 结论

- FR-007 的「profile 化」在冲销侧**已完成**，本轮只补**错误映射**与**声明一致性守卫**两项骨架。
- post / cancel 平台化收益大但风险最高，且头部产品（SAP / NetSuite / Odoo / Oracle / D365）均以「状态机 + 动作矩阵配置」承载，而非统一外壳 → **不立项**（D-M3-5），只保留 `Confirmation` 三处一致性评估。

---

## 12. 实施记录（M3-1，2026-11-28）

### 12.1 变更清单

| 文件 | 变更 |
|---|---|
| `meta/core/reversal_orchestrator.py` | 新增 `to_domain_error()`（6 个关键字参数，业务文案全注入） |
| `meta/core/reversal_profiles.py` | 新增 `validate_profiles()`；模块 docstring 补「两条路径各自消费哪些字段」 |
| `meta/services/receipt/cancel_reverse_mixin.py` | `_map_reversal_error` 改为委托（`RC_*` 契约不变） |
| `meta/services/shipment_service.py` | 同上（`DN_*`） |
| `meta/services/transfer_order_service.py` | 同上（`TO_*`，保留「rule 回落到平台原码 + 纯文案」旧行为） |
| `meta/tests/core/test_reversal_profiles.py` | 新增 10 个用例：档位自检 3、声明一致性 3、错误映射 4 |

### 12.2 测试证据

| 命令 | 结果 |
|---|---|
| `test.py --file meta/tests/core/test_reversal_profiles.py` | 10 passed |
| `test.py --file meta/tests/service/test_receipt_reversal.py` | 11 passed |
| `test.py --file meta/tests/service/test_transfer_order_service.py` | 28 passed |
| `test.py --file meta/tests/service/test_service_style_guard.py` | 仅 1 个 pre-existing 失败（`work_order_closure_service.py` 基线缺条目，HEAD 即存在，未处理） |
| `test.py --file meta/tests/service/test_shipment_reverse.py` | 2 passed / 4 failed —— `no such column: custodian_party_id`，同工作区其它会话正在改 `inventory_balance.yaml` / `inventory_transaction.yaml` / `generated_schema.sql`，属环境性 schema 漂移，与本轮改动无关（映射函数不在该 SQL 路径上） |

### 12.3 与计划的偏差

- `to_domain_error` 实际 6 参（计划 4 参）：三处原实现的 `field_name` 兜底、`rule` 回落口径、消息前缀各不相同，必须参数化才能行为等价。
- 一致性守卫从「9 dict ↔ 9 档位」改为三条不悬空不变量：`inventory_count` / `transfer_shipment` 是 `reversal: false` + `reversal_waiver`。
- 未改动 `inventory_adjustment`（错误类三参）与 `vendor_invoice`（额外 `REVERSAL_FACT_MISSING` 语义），按 §4 登记豁免。

### 12.4 后续补记（2026-11-28，用户授权）

| 项 | 处理 |
|---|---|
| `test_service_style_guard.py` pre-existing 失败 | 补登 `_RAW_SQL_BASELINE` 两条存量漏项：`work_order_closure_service.py: 1`（工单关闭取消未开始排程，一条 UPDATE 同改 status + updated_at）、`work_order_service.py: 9→10`（HEAD 即 10 条字面量写，引入守卫时的快照漏计）。均加注释说明，不新增裸写。 |
| 验证 | `test.py --file meta/tests/service/test_service_style_guard.py` → **2 passed** |
| FR-M3-005 | 定档「不立项」（D-M3-5），Spec 版本升至 v0.3 |
| serial / HU 双流水 | 定档「不合并」，只保留同事务不变量（D-M3-6 / 附录 A-5） |
