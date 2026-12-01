# HU 作业层加固与单一事实源收敛 — Spec + RFC v2

| 项 | 内容 |
|---|---|
| 文档版本 | v2.0 |
| 状态 | 待用户确认（确认后进入 Phase 0） |
| 主题 | Handling Unit（容器/箱）在收货、发运、调拨、生产、盘点、冲销中的一致性与单一事实源治理 |
| 关联代码 | `meta/services/handling_unit_service.py`、`transfer_order_service.py`、`shipment_service.py`、`receipt/*`、`work_execution_service.py`、`meta/core/reversal_primitives.py` |
| 关联 Schema | `meta/schemas/handling_unit.yaml`、`location.yaml`、`receipt.yaml`、`shipment.yaml`、`transfer_order.yaml` |
| 本版变更 | 新增 FR-023/024、NFR-007/008；修订 FR-007/012/020/022；新增 §9.5 细化实现方案；TBD 收敛为 4 项 |

---

## 1. 背景与目标

### 1.1 背景

HU 定位为“库存之上的物流层”：`inventory_balances` 不增加 `hu_id`，余额仍按 (item, org, location, batch) 记账。HU 只表达“包装关系 + 物流状态”，并用 `handling_unit_items` 做内容投影、`hu_transactions` 做事件留痕、`document_hu_links` 做单据桥接。

系统化审计（含运行时探针）确认：三套“事实”各自可写、彼此不校验，导致红冲后陈旧、跨组织污染、同一子箱双父、壳箱无法密封等问题。7 个 P1 的共同根因是 **同一事实存在多份可写副本，且没有唯一写入口**。

### 1.2 探针证据（临时库，非工作区）

| 场景 | 观测结果 | 等级 |
|---|---|---|
| 纯数量收货红冲 | `reverse_document(receipt)` 返回 reversed=2，但 contents 仍 qty=10、HU 仍 sealed；重过账 packed=1 内容不变 | P1 |
| 序列收货红冲 | 内容删空但 HU 仍 sealed；重过账后箱内序列丢失，序列仍 in_stores@7 | P1 |
| 跨组织调拨 ship | HU 变 in_transit、location=None；冲销只写 reverse 事件，状态仍 in_transit；schema 无 in_transit 反冲出口、void 又要求空箱 → 卡死 | P1 |
| 跨组织调拨含序列 | ship 后序列 shipped、HU in_transit；红冲后序列仍 shipped、location=None → 幻影在途库存 | P1 |
| 目标组织收货红冲 | 源组织 HU 由 shipped 变回 sealed 且 location=None（跨组织污染） | P1 |
| 同父同单据两子箱 | 只记 1 条 pack 事件；红冲只移除 1 个子链接 | P2 |
| 带 parent 建箱（壳箱） | 父 `_children=[]`、`_descendant_ids=[1]`；子箱 seal 报 `HU_CONTENT_EMPTY`、pack 报 `HU_CHILD_STATUS_INVALID` | P1 |
| 同一 sealed 子箱装两个父 | items 出现 (1,3) 与 (2,3)，`parent_hu_id` 后写覆盖为 2 | P1 |

### 1.3 产品对标结论（SAP EWM / D365 SCM / Manhattan / Odoo）

1. “在途”是库存位置/在途仓，不是容器状态；容器状态只表达包装生命周期。
2. 跨组织/跨法人 = 出库方发运 + 收货方新建 HU（新组织内新号），源端不“改籍”。
3. 单父是硬约束；装箱动作必须先于容器封箱，封箱是内容不可变边界。
4. 冲销以物料凭证/库存事务为单位，有明确可逆边界；不可逆的场景走异常队列 + 盘点对账，不静默补写。

### 1.4 目标

| 编号 | 目标 | 可度量结果 |
|---|---|---|
| G1 | 消除“状态优先 + 事件旁记” | 所有 HU 状态变更必须先写事件再投影；投影可由事件全量重建且差异为 0 |
| G2 | 消除 7 个 P1 的陈旧/污染/卡死 | 探针 8 个场景全部转为期望结果，纳入回归 |
| G3 | 单父与建箱原子性 | 壳箱不可产生；双父被服务层 + DB 唯一索引双重拒绝 |
| G4 | 冲销可逆边界清晰 | 一次冲销成功、二次冲销拒绝并给出原因；不可逆进入异常队列 |
| G5 | 跨组织事实唯一 | 目标组织 HU 新建，源端只标记 shipped；序列归属随目标组织重建 |

### 1.5 非目标

- 不引入 SSCC 生成、不自动汇总重量体积（沿用 H6/H7）。
- 不把 `hu_id` 加入 `inventory_balances`。
- 不重构整个库存事务模型；只收敛 HU 域写入口与跨域调用边界。

---

## 2. 需求类型与范围

| 类型 | 范围 |
|---|---|
| 功能 | 建箱/装箱/封箱/拆箱/作废/移库/合并/拆分/发运/收货/调拨/盘点/冲销 |
| 数据 | `handling_units`、`handling_unit_items`、`hu_transactions`、`document_hu_links`、`serial_numbers`、`inventory_balances`、新增 `hu_exceptions` |
| 接口 | 内部服务 API、doctor 只读扫描、重建 CLI；无新增对外 HTTP 契约 |
| 非功能 | 幂等、可重放、可观测、可回滚、灰度开关、性能 |

影响的单据面：`receipt`（标准/调拨/工单/退货）、`shipment`、`transfer_order`、`warehouse_task`（作业执行）、盘点/调整。

---

## 3. 功能需求（FR）

> 优先级：P1 = 必须（数据错误/卡死/污染），P2 = 应做（一致性/可运维），P3 = 可延后。

### 3.1 建箱与嵌套

| 编号 | 需求 | 验收标准 | 优先级 |
|---|---|---|---|
| FR-001 | 建箱原子性：`create_hu` 带 `parent_hu_id` 时必须同时写入父箱 `content_type='hu'` 行（qty=0）并写 `create`（子箱）+ `pack`（父箱）事件，三者同事务 | 探针 `[shell]` 场景：父 `_children` 含子箱、`_descendant_ids` 正确；子箱 `seal_check` 不再报 `HU_CONTENT_EMPTY` | P1 |
| FR-002 | 单父硬约束：`pack`/`_pack_child` 必须校验子箱 `parent_hu_id` 为空或等于当前父箱；DB 增加唯一索引兜底 | 探针 `[dualparent]` 场景第二次 pack 报 `HU_CHILD_HAS_PARENT`；索引存在且插入冲突被拒 | P1 |
| FR-003 | 封箱前置强化：`seal_check` 对“无任何 material/packaging/hu 行”的容器直接报 `HU_CONTENT_EMPTY`；子箱必须 sealed；序列库位一致校验保留 | 空箱、壳箱、含 open 子箱三种输入均被拒且错误码稳定 | P1 |

### 3.2 生命周期与移库

| 编号 | 需求 | 验收标准 | 优先级 |
|---|---|---|---|
| FR-004 | 拆箱/作废一致性：`void_hu` 与拆链必须写 `unpack` 事件、回填子箱 `parent_hu_id=NULL`、清理 `document_hu_links` 中 planned/packed 行；已 shipped 关系拒绝而不是静默删除 | 作废后事件账有 unpack、子箱可再次装箱、links 无残留 | P1 |
| FR-007（修订） | 在途与状态机治理：HU 状态收敛为 `open / sealed / shipped / void`；`in_transit` 迁移为“在途库位 + 库存余额”，HU 不再因调拨进入 in_transit；schema `transitions` 删除/停用 in_transit 写入路径并补齐 `unship`、`void` 合法出口 | 跨组织调拨后源 HU=`shipped`（不是 in_transit）；在途数量可在在途库位余额查到；`[trans]` 红冲后状态为 sealed 或按规则可作废，不再卡死 | P1 |
| FR-008 | 移库边界与序列同步：`move` 禁止 sealed（需先 unseal）与 in_transit；移动整棵树后必须同步叶子序列的 `current_location_id`；事件带 doc 上下文与真实 `line_id` | sealed 源 move 被拒；移库后序列库位 = 目标库位 | P1 |
| FR-009 | 合并/拆分边界：`consolidate`/`split` 禁止 sealed/in_transit 源；拆分后为空的目标箱不得保持 sealed（置 open 或 void）；拆分写事件且内容投影与事件一致 | sealed 源被拒；拆空箱状态不合法时被纠正；重复拆分幂等 | P2 |

### 3.3 发运、收货与调拨

| 编号 | 需求 | 验收标准 | 优先级 |
|---|---|---|---|
| FR-005 | 单据↔容器关系唯一推进：`document_hu_links` 只允许 planned→packed→shipped 单向升级；回滚按 `(doc_type, doc_id)` 整单回滚，不得误删他单关系；同一 `(doc,line,hu)` 重复写为幂等 | 重复 pack/ship 不新增行；红冲后该单 links 清空、他单不受影响 | P1 |
| FR-006 | 收货装箱幂等与作用域：`pack_receipt` 必须以 `org_id` 作用域查找 HU；跨组织 fallback 仅在唯一命中时允许并记日志；已 sealed 的源箱不得被“克隆复用”，跨组织改为目标组织新建（见 FR-012） | 同单重复收货只产生一次 pack 事件；跨组织收货不修改源箱状态 | P1 |
| FR-010 | 发运校验统一：`ship_hu` 的序列校验接受 `in_stores`（同组织直发）或 `in_transit`（跨组织在途收货），但禁止对已 shipped 序列重复置位；校验失败不产生任何事件 | 跨组织调拨不再因“序列已 in_transit”必然失败 | P1 |
| FR-011 | 发运/过账原子性：单据层“库存过账 → 序列登记 → HU 发运”顺序保持，但 HU 校验前置（预检）后置于同一事务；任一步失败整单回滚 | 注入 HU 失败时库存与序列均无残留 | P2 |
| FR-012（修订） | 跨组织调拨：源组织 HU 只标记 `shipped` 并写入源组织在途库位库存；目标组织收货时**新建**目标组织 HU 树（新 `hu_no` 或按 TBD-2 复用策略），序列经 `SerialNumberService` 变更归属与状态；禁止修改源 HU 的 `org_id` 或跨组织复用 | `[xorg]`/`[xorgs]` 探针：源 HU 保持 shipped、源序列 shipped@在途；目标组织存在新 HU 且序列 in_stores@目标库位 | P1 |

### 3.4 冲销

| 编号 | 需求 | 验收标准 | 优先级 |
|---|---|---|---|
| FR-014 | 冲销原语覆盖：`reverse_document` 覆盖 `create / pack / seal / unseal / move / ship`，按事件逆序执行；`consolidate/split/unpack/reuse/void` 明确为“不可自动冲销”，进入异常队列 | 收货红冲后 HU 回到 open 且内容为空/原状；seal 有对应 unseal 反向事件 | P1 |
| FR-015 | 冲销配对与 CAS：冲销前先对源事件做 CAS 占位（`reversal_of_hu_transaction_id` 唯一索引），占位成功才执行副作用；失败回滚占位 | 并发两次冲销只有一次成功；唯一索引阻止重复配对 | P1 |
| FR-016 | 冲销幂等：`reverse_document` 只处理 `reversal_of IS NULL` 的源事件；二次调用返回 `already_reversed`，不重复产生副作用 | 连续两次红冲：第二次 reversed=0 且无新事件 | P1 |
| FR-017 | 冲销异常不吞：`_reverse_hu_events` 等批处理不得 `except: continue`；失败写入 `hu_exceptions` 并汇总返回 | 注入单行失败：其余行成功、失败入队、返回 summary 含 exception_ids | P1 |
| FR-019 | 物料行可逆：`_undo_pack` 必须处理 qty 型 material/packaging 行（按 hu_id+item+batch+qty 反向扣减/删除），不仅按 serial_id/child_hu_id | `[qty]` 探针：红冲后 contents 为空或回原值，HU 变 open；重过账内容与第一次一致 | P1 |
| FR-020（修订） | 冲销后状态与序列回退：pack 冲销 → 容器 open；ship 冲销 → sealed 且序列回 `in_stores` 并恢复库位；跨组织 ship 冲销 → 源 HU sealed、源序列 in_stores@源库位、删除目标组织新建 HU 及其 links | `[serial]`/`[serialtrans]` 探针：红冲后无幻影序列、库位正确 | P1 |
| FR-021 | 作业执行侧一致：`_build_nested_hus` 复用原子建箱；`_move_hu` 传真实 doc/line；`_reverse_hu_events` 委托事件服务并按 FR-017 入队 | 作业确认产生的嵌套箱可密封；冲销后无残留事件 | P2 |
| FR-022（修订） | 冲销作用域：`reverse_document` 必须带 `org_id`（或由单据推导）过滤，禁止跨组织扫描；`reversal_of` 过滤与唯一索引共同保证一次性 | 跨组织单据红冲只影响本组织（源/目标各自独立） | P1 |
| FR-018 | 五方对账：新增只读一致性检查，比较 `handling_unit_items` ↔ `inventory_balances` ↔ `serial_numbers` ↔ `document_hu_links` ↔ `handling_units.status`；不一致输出结构化报告（可入异常队列） | doctor 可一键输出差异清单；探针 8 场景修复后扫描为 0 | P2 |

### 3.5 单一事实源（本版新增）

| 编号 | 需求 | 验收标准 | 优先级 |
|---|---|---|---|
| FR-023 | 事实分层与唯一写入口：建立 Fact Ownership Matrix（§9.3.1），界定“容器结构/物流状态/序列生命周期/库存数量/单据关系”各自唯一 owner；所有 HU 事件只能经 `HuEventService.append_event()` 写入；旧写点改为 shim（打点 + 委托），禁止直接 INSERT `hu_transactions` | 全仓 `INSERT INTO hu_transactions` 仅存在于事件服务；CI 静态检查（grep 守卫）通过；shim 命中计数可观测 | P1 |
| FR-024 | 投影可重建：新增 `rebuild_hu_projection(hu_id=None, org_id=None, dry_run=False)`，按事件账重放生成 `handling_unit_items`、`parent_hu_id/root_hu_id`、`status`；支持单箱/组织/全量；`dry_run` 输出差异不落库 | 对任意历史 HU 执行 dry_run 差异为 0（或以报告列出历史缺口）；重建后五方扫描通过 | P2 |

---

## 4. 非功能需求（NFR）

| 编号 | 需求 | 验收标准 | 优先级 |
|---|---|---|---|
| NFR-001 | 可观测：每次 HU 事件带 `doc_type/doc_id/line_id`、`event_key`、`reversal_of`；异常带错误码与上下文 | 任一红冲可按 `doc_id` 还原完整事件链 | P1 |
| NFR-002 | 幂等与可重放：事件写入幂等；重放（rebuild）不改变事件账 | 重复调用 append_event 返回同一 id；rebuild 两次结果一致 | P1 |
| NFR-003 | 灰度与兼容：行为修复由 `ENABLE_HU_SSOT_HARDENING`（默认关）控制；单据面可单独开关 | 关闭开关时旧行为与旧测试全绿 | P1 |
| NFR-004 | 性能：单箱投影重建 P95 < 20ms；组织级全量 10 万事件 < 5min；`rebuild` 分批提交 | 基准脚本给出数据 | P2 |
| NFR-005 | 可测试：`hu_test_doubles` 补齐 v371 及本次新列；新增 8 个探针场景的正式回归用例 | `python d:\filework\test.py --file meta/tests/service/test_hu_reversal.py` 全绿 | P1 |
| NFR-006 | 数据安全：事件账只追加不物理删除；冲销用反向事件表达 | 无 DELETE FROM hu_transactions（迁移修复除外且需审计） | P1 |
| NFR-007（新增） | 异常队列：`hu_exceptions` 记录所有无法自动处理的失败（跨组织、不可逆冲销、投影冲突），提供 pending→retrying→resolved/abandoned 状态；支持按 org/doc 重试 | 注入失败可见、可重试、可人工关闭；不阻断主流程事务提交 | P1 |
| NFR-008（新增） | 投影最终一致：写路径失败时以“事件已提交、投影待修复”为合法中间态；后台/运维可触发 rebuild 收敛；对账扫描可发现未收敛项 | 人为中断投影后，扫描能定位且 rebuild 能修复 | P2 |

---

## 5. 接口需求（IF）

| 编号 | 接口 | 说明 |
|---|---|---|
| IF-001 | `HuEventService.append_event(...) -> {txn_id, created}` | HU 域唯一事件写入口（内部） |
| IF-002 | `HuProjectionService.rebuild_hu_projection(hu_id=None, org_id=None, dry_run=False)` | 投影重建（内部/CLI） |
| IF-003 | `HuConsistencyService.scan(org_id=None) -> {findings[], summary}` | 五方对账（doctor 调用） |
| IF-004 | `HuExceptionService.enqueue/list/retry/resolve` | 异常队列（内部 + 运维 CLI） |
| IF-005 | `serial_number_service`：`mark_shipped/mark_in_stores/relocate(serial_ids, doc, location)` | 序列生命周期唯一 owner；HU 不直接 UPDATE 序列 |

不为本次新增对外 HTTP 契约；如后续需要，另立 spec。

---

## 6. 技术需求与约束（TR）

| 编号 | 内容 |
|---|---|
| TR-001 | 迁移编号：当前最大为 `v420`，本主题使用 `v421__hu_ssot_hardening.py`（列/表/索引为纯增量）；若需拆分为数据修复与约束启用两步，用 `v421` + `v423`（v422 预留给并行主题） |
| TR-002 | 迁移必须幂等（`column_exists` / `index_exists` 守卫），且先“清障”后建唯一索引：双父、重复事件、重复 reversal 先落 `hu_exceptions`，再建索引 |
| TR-003 | 不得在事务内调用 `CaseService` 取号（既有约束）；异常队列取号在事务外 |
| TR-004 | 测试唯一入口 `python d:\filework\test.py --file <path>`；禁 pytest；并发假失败需 `--failed` 复核 |
| TR-005 | 端口唯一真源 `scripts/ports.json`；本主题不改服务启停方式 |
| TR-006 | 事件账主键单调递增（`id`），冲销与重建一律按 `id` 排序，禁止依赖时间戳 |
| TR-007 | `in_transit` 保留枚举值以兼容历史数据，但 v421 之后不再产生新写入；读取侧映射为“在途”展示（过渡期） |

---

## 7. 假设与依赖

1. `inventory_balances` 不发生结构变化；在途数量通过新增在途库位承载（TBD-1）。
2. 序列号服务可提供“按 HU 上下文变更状态/库位”的原子 API（需小幅扩展，见 §9.5）。
3. 历史脏数据规模未知；Phase 0 先量化，迁移清障策略按实际规模选择（自动修复 vs 入队人工）。
4. 红冲入口（`receipt.yaml:803`、`shipment.yaml:692`、`transfer_order.yaml:930`）继续走 `hu_reverse_document`，签名扩展但保持向后兼容。
5. 本主题不改变 UI 主流程，仅新增异常列表/重建入口（如需要）。

---

## 8. 优先级与里程碑

| 里程碑 | 内容 | 退出条件 |
|---|---|---|
| Phase 0 只读基线 | 五方扫描 + 历史差异报告 + 探针固化为测试；无任何写行为 | 报告落盘；8 场景基线复现；无生产写操作 |
| Phase 1 写入口收敛 | v421 增量迁移（列/表/索引前清障）+ `HuEventService` + 异常队列 + 旧写点 shim 打点 | 事件写入 100% 经事件服务；shim 命中可观测；旧测试全绿 |
| Phase 2 行为修复 | FR-001~FR-022 按开关灰度；跨组织重建；冲销补齐；序列归属 owner 化 | 8 个探针场景全部符合期望；五方扫描为 0；新增回归全绿 |
| Phase 3 约束与清理 | 启用唯一索引（单父/事件/冲销配对）、停写 in_transit、移除 shim、全量 rebuild 校验 | 索引生效；rebuild dry_run 差异 0；开关默认打开 |

优先级排序：P1 全部落在 Phase 1–2；P2 可在 Phase 2 后段或 Phase 3 完成。

---

## 9. RFC（技术设计）

### 9.1 As-Is（证据）

| 位置 | 现状 | 风险 |
|---|---|---|
| `handling_unit_service.py:341` `create_hu` | 带 parent 只写 parent/root，不写 items、不写事件 | 壳箱（P1） |
| `:489` `_pack_child` | 只查 `(hu_id, child_hu_id)` 是否已存在，不查子箱是否已有父 | 双父（P1） |
| `:773` `void_hu` | 删父链接行，不写 UNPACK、不清 links | 影子关系（P2） |
| `:807` `move` | 仅禁 shipped/void；不更新序列库位 | 序列库位漂移（P1） |
| `:836` `consolidate` / `:914` `split` | 允许 sealed/in_transit 源；可拆空仍 sealed | 内容不可变边界被破（P2） |
| `:966` `ship_hu` | 要求序列 in_stores；in_transit 跨组织也置 shipped | 调拨必失败/幻影（P1） |
| `:1059` `reverse_hu_transaction` | 副作用先执行、UPDATE 占位在后 | 并发重复冲销（P1） |
| `:1123` `_undo_pack` | 只删 serial/child 行，qty 行永不删除 | 红冲不生效（P1） |
| `:1139` `reverse_document` | 只反 pack/ship/move/create；无 org 作用域；不过滤已冲销 | 重复冲销/跨组织污染（P1） |
| `:1285` `pack_receipt` | 非 open 静默 skip；数量不等静默 skip；无 org fallback | 静默丢箱（P1） |
| `:1640` `_clone_tree` | 复制为 sealed、丢弃 serial_id、不复制 container_type | 跨组织语义错误（P1） |
| `transfer_order_service.py:527` | 先序列登记（置 in_transit）再 HU 发运 | HU 校验必失败（P1） |
| `work_execution_service.py:2536` | `except Exception: continue` | 静默丢事件（P1） |
| `handling_unit.yaml:547` | in_transit 只有 receive 出口；void 需空箱 | 结构性卡死（P1） |

### 9.2 目标模型：事件优先，状态为投影

```
单据/作业动作
   │  ① 预检（只读）
   ▼
HuEventService.append_event()  ← 唯一写入口（幂等 event_key，含 child_hu_id）
   │  ② 事件落库（同事务）
   ▼
HuProjectionService.apply(events)  → handling_unit_items / parent / root / status
   │  ③ 投影（可重建、可差异对比）
   ▼
跨域事实（唯一 owner）：
   序列生命周期 → SerialNumberService
   库存数量     → InventoryPostingService / inventory_balances
   单据关系     → DocumentHuLinkService（planned/packed/shipped 单向）
```

约束：
- 任何业务代码不得直接 INSERT `hu_transactions`、不得直接 UPDATE `handling_units.status`。
- 事件账是 append-only；冲销写反向事件（`reversal_of_hu_transaction_id`）。
- 投影失败不回滚已提交事件，而是标记“待重建”并入队（NFR-008）。

### 9.3 详细设计

#### 9.3.1 Fact Ownership Matrix（FR-023）

| 事实 | 唯一 owner（写） | 允许的读者 | 禁止 |
|---|---|---|---|
| 容器结构（父子/内容） | `HuEventService` → `HuProjectionService` | 所有查询 | 业务代码直接写 items |
| 容器物流状态 | 同上（事件驱动状态机） | 所有查询 | 直接 UPDATE status |
| 序列生命周期/库位 | `SerialNumberService` | HU/单据只读 | HU 调 `change_status` |
| 库存数量 | `InventoryPostingService` | HU 只读 | HU 写余额 |
| 单据↔容器关系 | `DocumentHuLinkService`（从 `_write_link` 抽出） | 查询/红冲 | 业务方直接 INSERT links |
| 在途库存位置 | 库存域（在途库位） | HU 只读 | HU 状态表达在途 |
| 异常处置 | `HuExceptionService` | 运维/UI | 各服务各自吞异常 |

#### 9.3.2 数据模型变更（`v421__hu_ssot_hardening.py`）

1. `hu_transactions`
   - 新增 `event_key TEXT`（规范键：`hu_id|txn_type|doc_type|doc_id|line_id|serial_id|child_hu_id`，SHA1 前 40 位）。
   - 回填：对历史行按同规则生成；重复行保留最早 id，其余写 `hu_exceptions`（`DUPLICATE_EVENT`）。
   - 唯一索引 `uq_hu_txn_event_key ON hu_transactions(event_key) WHERE event_key IS NOT NULL`。
   - 唯一索引 `uq_hu_txn_reversal_of ON hu_transactions(reversal_of_hu_transaction_id) WHERE reversal_of_hu_transaction_id IS NOT NULL`（冲突行先入队）。
2. `handling_unit_items`
   - 唯一索引 `uq_hu_child_single_parent ON handling_unit_items(child_hu_id) WHERE child_hu_id IS NOT NULL AND content_type='hu'`。
   - 建索引前：按最早父保留，其余写 `hu_exceptions`（`DUAL_PARENT`）。
3. `locations`
   - 新增 `is_virtual INTEGER NOT NULL DEFAULT 0`；新增 `location_type='transit'` 枚举值（`location.yaml`）。
   - 每组织种子一条 `code='IN-TRANSIT'` 的在途库位（幂等；父级为空）。
4. 新表 `hu_exceptions`
   ```sql
   CREATE TABLE hu_exceptions (
     id INTEGER PRIMARY KEY AUTOINCREMENT,
     org_id INTEGER,
     doc_type TEXT, doc_id INTEGER, line_id INTEGER,
     hu_id INTEGER, hu_txn_id INTEGER,
     stage TEXT NOT NULL,            -- validate/apply/reverse/rebuild/link
     error_code TEXT NOT NULL, error_message TEXT,
     payload_json TEXT,
     status TEXT NOT NULL DEFAULT 'pending',  -- pending/retrying/resolved/abandoned
     attempts INTEGER NOT NULL DEFAULT 0,
     next_retry_at TEXT, created_at TEXT NOT NULL,
     resolved_at TEXT, resolved_by TEXT, remark TEXT
   );
   CREATE INDEX idx_hu_exc_status ON hu_exceptions(status, next_retry_at);
   CREATE INDEX idx_hu_exc_doc ON hu_exceptions(doc_type, doc_id);
   ```
5. `handling_units`
   - 新增 `last_event_id INTEGER`（投影水位，供增量重建与对账）。
6. `handling_unit.yaml` transitions 修订
   - `ship: sealed→shipped`（停用 in_transit 目标）；保留 `from: [in_transit]` 的历史只读兼容。
   - 补 `unship: shipped→sealed`；`void: open|sealed|shipped→void`（shipped 作废需先 unship 的策略二选一，见 TBD-4）。
   - 移除 `merge`（合并改由 consolidate 事件表达）。

迁移原则：先清障 → 再回填 → 最后建唯一索引；整个过程可重入。

#### 9.3.3 新服务

`meta/services/hu_event_service.py`
```python
class HuEventService:
    def append_event(self, conn, *, hu_id, txn_type, doc_type=None, doc_id=None,
                     line_id=None, serial_id=None, child_hu_id=None,
                     reversal_of=None, payload=None) -> dict
        # 1) 计算 event_key（含 child_hu_id）
        # 2) INSERT OR IGNORE；冲突返回已有 id 且 created=False
        # 3) 调 HuProjectionService.apply_event(conn, txn_id)
```

`meta/services/hu_projection_service.py`
```python
class HuProjectionService:
    def apply_event(self, conn, txn: dict) -> None        # 单事件投影
    def rebuild(self, conn, hu_id=None, org_id=None, dry_run=False) -> dict
    def diff(self, conn, hu_id) -> list[dict]             # 事件重放 vs 当前投影
```

`meta/services/hu_exception_service.py`
```python
class HuExceptionService:
    def enqueue(self, conn, *, stage, code, message, org_id=None, doc=None,
                hu_id=None, hu_txn_id=None, payload=None) -> int
    def retry(self, exception_id) -> dict   # 重试仍失败则 attempts+1
    def resolve(self, exception_id, by, remark) -> None
```

`meta/services/hu_consistency_service.py`
```python
class HuConsistencyService:
    def scan(self, org_id=None) -> dict     # 五方比对，返回 findings
```

`meta/services/document_hu_link_service.py`（可先放在 handling_unit_service 内，Phase 3 抽出）
- `link(doc_type, doc_id, line_id, hu_id, link_type)`：单向升级、幂等。
- `rollback(doc_type, doc_id)`：整单回滚，仅删本单。

#### 9.3.4 冲销设计（FR-014~FR-017/019/020/022）

时序：
1. 校验单据可冲销（组织、状态、`reversal_of IS NULL`）。
2. 按事件 `id DESC` 逐条 `INSERT` 反向事件占位（`reversal_of=src.id`）；唯一索引冲突 → 跳过并汇总 `already_reversed`。
3. 占位成功后执行副作用（状态回退、投影、序列经 SerialNumberService 回退、links 回滚）。
4. 任一条副作用失败：写 `hu_exceptions`，继续处理其余事件（可配置为快速失败）。
5. 汇总 `{reversed, skipped, exceptions[]}`，不再静默。

不可逆事件（`consolidate/split/unpack/reuse/void`）：直接入队 `HU_REVERSAL_UNSUPPORTED`，提示走盘点/调整。

#### 9.3.5 在途与跨组织（FR-007/012）

- 调拨发运：源组织
  - HU：`sealed → shipped`（同组织直发时 `sealed → shipped`，目标库位由库存事务表达）。
  - 库存：`InventoryPostingService` 把数量转入 `IN-TRANSIT` 在途库位（跨组织场景）。
  - 序列：`SerialNumberService.mark_shipped(serial_ids, doc, transit_location)`。
- 目标组织收货：
  - 新建目标组织 HU 树（`receive_transferred_hu`）：以源 HU 内容为模板，material 行按 qty/serial 重建到目标库位；新 `hu_no`（TBD-2）。
  - 序列：`SerialNumberService.relocate(serial_ids, org_id=target, location=target_bin, status='in_stores')`。
  - 源 HU 保持 shipped，不回写。
- 红冲：
  - 源组织发运红冲：删除在途库位余额、HU `shipped→sealed`、序列 `shipped→in_stores@源库位`。
  - 目标组织收货红冲：删除目标 HU、序列回在途/源组织由源端单据处理；两侧各自独立作用域。

#### 9.3.6 文件级 / 函数级改动清单

| 文件 | 函数 | 改动 | Phase |
|---|---|---|---|
| `meta/migrations/v421__hu_ssot_hardening.py` | `migrate` | 新增列/表/索引；清障入队；种子在途库位 | 1 |
| `meta/services/hu_event_service.py` | 新建 | 唯一事件写入口 | 1 |
| `meta/services/hu_projection_service.py` | 新建 | 投影应用/重建/差异 | 1–3 |
| `meta/services/hu_exception_service.py` | 新建 | 异常队列 | 1 |
| `meta/services/hu_consistency_service.py` | 新建 | 五方扫描 | 0 |
| `meta/services/document_hu_link_service.py` | 新建 | links 唯一推进/回滚 | 2–3 |
| `handling_unit_service.py` | `create_hu` | 带 parent 时原子写 items + create/pack 事件 | 2 |
| 同上 | `pack` / `_pack_child` | 单父校验；事件走事件服务 | 2 |
| 同上 | `seal_check` / `seal` | 壳箱检测；状态经事件 | 2 |
| 同上 | `void_hu` | 写 unpack、回填子箱 parent、清 links | 2 |
| 同上 | `move` | 禁 sealed/in_transit；同步序列库位；真实 line_id | 2 |
| 同上 | `consolidate` / `split` | 禁 sealed/in_transit 源；空箱状态纠正 | 2 |
| 同上 | `ship_hu` / `_ship_serial` | 去 in_transit 写入；序列委托 `SerialNumberService` | 2 |
| 同上 | `reverse_hu_transaction` | CAS 占位先行；qty 行回退；状态/序列回退 | 2 |
| 同上 | `_undo_pack` | 处理 qty 型 material/packaging | 2 |
| 同上 | `reverse_document` | 补 seal/unseal；org 作用域；`reversal_of` 过滤 | 2 |
| 同上 | `pack_receipt` | org 作用域；去静默 skip（失败入队）；跨组织走新建 | 2 |
| 同上 | `receive_transferred_hu` | 新建：目标组织重建 HU | 2 |
| 同上 | `ship_transfer` | 跨组织不再 in_transit 改籍 | 2 |
| 同上 | `_write_link` / `_rollback_links` | 抽到 link 服务；只回滚本单 | 2–3 |
| 同上 | `_clone_tree` | 仅同组织复用；复制 container_type/serial 映射 | 2 |
| `transfer_order_service.py` | `_ship_transfer_hus` / `_register_transfer_serials`（527-533、696、709） | 顺序调整：HU 预检 → 序列 → 库存；失败整单回滚 | 2 |
| `shipment_service.py` | `_ship_hus`（1351-1364） | 传 doc 上下文；异常入队 | 2 |
| `receipt/serial_mixin.py` | `_register_receipt_hus`（142-155） | 保留错误包装；补 org 校验 | 2 |
| `receipt/posting_mixin.py` | 153-155 / 304-308 / 347-351 / 389 | 顺序统一为“序列 in_stores → HU pack”；事务同界 | 2 |
| `work_execution_service.py` | `_move_hu`（1391） | 传真实 doc/line | 2 |
| 同上 | `_build_nested_hus`（1858） | 复用原子建箱 | 2 |
| 同上 | `_reverse_hu_events`（2536） | 委托事件服务；失败入队 | 2 |
| 同上 | `_confirm_count`（1398） | 盘点后触发 HU 差异检查（写异常，不改账） | 3 |
| `serial_number_service.py` | 新增 `mark_shipped/mark_in_stores/relocate` | 序列生命周期唯一 owner | 2 |
| `meta/core/reversal_primitives.py` | `hu_reverse_document`（175） | 透传 org/doc 上下文；返回异常汇总 | 2 |
| `meta/schemas/handling_unit.yaml` | transitions | 停用 in_transit 写入；补 unship/void | 1 |
| `meta/schemas/location.yaml` | `location_type` | 新增 `transit` 枚举 | 1 |
| `meta/tests/hu_test_doubles.py` | `install` | 补 v371 + v421 列/表/索引 | 1 |
| `scripts/service_manager.py` | `doctor` | 增加 HU 五方扫描（只读） | 0 |

#### 9.3.7 测试方案

新增/扩展用例（均走 `test.py --file`）：

| 文件 | 覆盖 |
|---|---|
| `meta/tests/service/test_hu_service.py` | 壳箱、单父、seal 前置、move 边界、void 事件 |
| `meta/tests/service/test_hu_posting.py` | 收货红冲（qty/serial）、重过账幂等 |
| `meta/tests/service/test_hu_transfer.py` | 跨组织重建、序列顺序、在途库位 |
| `meta/tests/service/test_hu_reversal.py`（新） | 占位 CAS、二次冲销、qty 回退、异常入队 |
| `meta/tests/service/test_hu_projection.py`（新） | rebuild 等价性、dry_run 差异 |
| `meta/tests/service/test_hu_consistency.py`（新） | 五方扫描 8 场景 |
| `meta/tests/service/test_hu_document_links.py` | 单向升级、整单回滚、幂等 |
| `meta/tests/service/test_hu_work_execution.py`（新） | 嵌套箱、冲销不吞异常 |

验证命令示例：
```
python d:\filework\test.py --file meta/tests/service/test_hu_reversal.py
python d:\filework\test.py --file meta/tests/service/test_hu_posting.py
```
（禁止 pytest；失败后按 `--failed` 复核。）

#### 9.3.8 灰度、回滚与运维

- 开关：`ENABLE_HU_SSOT_HARDENING`（全局）+ `wms_hu_ssot_orgs`（组织白名单，可选）。
- 回滚：
  - 行为回滚：关开关即回旧路径（v421 为纯增量，旧代码可运行）。
  - 约束回滚：`DROP INDEX` 可在迁移中提供 down 段（SQLite 支持），数据不删。
  - 事件账不可删除；如需纠错追加反向事件。
- 运维入口：
  - `doctor` 输出扫描摘要；
  - `python -m meta.tools.hu_rebuild --org 1 --dry-run`（Phase 3 提供，或复用脚本目录约定）；
  - 异常队列查询/重试 CLI（Phase 1 提供，位置按 `scripts/` 约定）。

### 9.4 风险与缓解

| 风险 | 影响 | 缓解 |
|---|---|---|
| 历史脏数据导致唯一索引建失败 | 迁移中断 | 先清障入队，索引建在清障之后；失败可重入 |
| 行为变更影响既有单据流程 | 回归面大 | 开关灰度 + 8 场景回归 + 单据面单独开关 |
| 在途库位改动涉及库存余额 | 数量口径变化 | Phase 0 只读评估；先双轨记录再切换 |
| 序列 owner 化触及多服务 | 调用链长 | 先加委托 API，保留旧调用 shim 打点 |
| 投影重建性能 | 大批量耗时 | 分批 + 水位 `last_event_id` 增量重建 |

### 9.5 分阶段落地清单（可执行）

**Phase 0（只读，1 个交付物）**
1. 新增 `hu_consistency_service.scan`，只读 SQL。
2. `doctor` 挂接输出（不 fix、不写库）。
3. 把探针 8 场景转成 `test_hu_consistency.py`（先 skip 或标记 expected-fail）。
4. 产出差异报告：双父数、重复事件数、投影缺失数、跨组织异常数。

退出：报告落盘，基线可复现。

**Phase 1（写入口收敛，不改业务行为）**
1. `v421`：加 `event_key`、`last_event_id`、`hu_exceptions`、`locations.is_virtual`；清障 + 回填；唯一索引先不建（Phase 3）。
2. `HuEventService.append_event`：接管 `_event` 写点；旧路径 shim 打点计数。
3. `HuExceptionService.enqueue` 接入 `_reverse_hu_events` 与 `reverse_document` 的异常分支。
4. `hu_test_doubles` 补齐新结构。

退出：全仓无直接 INSERT 事件；旧测试全绿；事件键唯一性抽样验证。

**Phase 2（行为修复，开关控制）**
1. FR-001/002/003：建箱原子、单父、seal 前置。
2. FR-004/008/009：void、move、consolidate/split。
3. FR-007/012/013：在途库位、跨组织重建、调拨顺序。
4. FR-010/011：发运校验与事务边界。
5. FR-014~FR-022：冲销补齐、CAS、qty 回退、作用域。
6. `SerialNumberService` 新增 owner API 并接管 HU 内序列写。

退出：8 场景全绿；五方扫描 0；单据回归通过。

**Phase 3（约束与收敛）**
1. 建三个唯一索引（单父/事件/冲销配对）。
2. 执行 `rebuild` dry_run，处理历史缺口后正式重建。
3. 停写 in_transit、移除 shim、默认打开开关。
4. 盘点接入差异检查（仅告警/入队，不改账）。

退出：索引生效；rebuild 差异 0；开关默认开。

---

## 10. 待决项（TBD）

| 编号 | 问题 | 备选 | 建议 |
|---|---|---|---|
| TBD-1 | 在途库位如何建模 | A. `locations.location_type='transit'` + `is_virtual`；B. 复用现有虚拟仓/区域；C. 独立在途表 | 推荐 A：口径清晰、可被库存余额直接引用 |
| TBD-2 | 跨组织收货 HU 编号 | A. 目标组织按规则重新生成；B. 沿用源 `hu_no`（同号不同组织） | 推荐 A，避免人工扫码歧义 |
| TBD-3 | 冲销后序列目标状态 | A. 一律回 `in_stores` + 原库位；B. 回冲销前快照状态 | 推荐 B（事件含 `payload_json` 快照），无快照时回 A |
| TBD-4 | 已发运 HU 是否允许直接作废 | A. 必须先 unship；B. 允许 void 并自动生成反冲事件 | 推荐 A（与产品对标一致） |

---

## 11. 评审检查表

- [ ] 每条 FR 有可执行验收标准与对应测试文件
- [ ] Fact Ownership Matrix 与实际写点一一对应（grep 守卫）
- [ ] 迁移可重入，清障先于唯一索引
- [ ] 开关关闭时旧行为完全保留
- [ ] 8 个探针场景全部纳入回归
- [ ] 异常队列不阻断主事务，且可重试
- [ ] 回滚路径明确（行为/约束/数据三层）

---

## 12. Phase 1 执行记录（2026-12-01）

**交付物**

| 项 | 文件 | 说明 |
|---|---|---|
| 迁移 | `meta/migrations/v421__hu_ssot_hardening.py` | `event_key` / `last_event_id` / `reversal_of_hu_transaction_id` 兜底 / `locations.is_virtual` / `location_type` 增 `transit` / `hu_exceptions` + 3 索引；唯一索引留 Phase 3 |
| 清障 | 同上 `backfill_event_keys` / `enqueue_dual_parent` / `enqueue_duplicate_reversals` | 只入队不改数据；重复键保留最早行，其余 `event_key` 留 NULL |
| 事件写入口 | `meta/services/hu_event_service.py` | `append_event` 幂等（SHA1 七字段键）；旧库无列时走五字段键并累加 `legacy_writes` |
| 异常队列 | `meta/services/hu_exception_service.py` | `enqueue / list / retry / resolve`，按 (error_code, stage, hu_id, hu_txn_id) 去重 |
| 接线 | `handling_unit_service._insert_txn` 委托；`work_execution_service._reverse_hu_events` + `reverse_document` 异常分支入队 | 签名不变，行为不变 |
| 测试替身 | `meta/tests/hu_test_doubles.py` 追加 `apply_schema` | 与真实迁移同源 |
| 新增测试 | `meta/tests/service/test_hu_event_service.py`（12 例） | 幂等/键/回填/清障/异常服务 |

**验证证据**

- 真实库副本跑迁移：`event_key filled=0 duplicates=0, dual_parent=0, dup_reversal=0`，`verify ok=True`。
- HU 全量 94 passed（event/service/consistency/schema/nesting/transfer/posting/momp/document_links/seal_api）。
- `sync_schema --check --against snapshot`：表/列/类型/CHECK 漂移均为 0。
- 基线对照（clean HEAD worktree）：`work_execution_service`(25F)、`d_series`+`doc_flow`(31F)、`location_site_wiring`(2F) 失败集合与本分支完全一致 ⇒ 均为既有失败，非本次改动引入。
- `generated_schema.sql` 重新生成，其中 `v_supplier_uninvoiced_open_line` 差异为 HEAD 快照落后于已提交 yaml 的存量漂移。

**退出判定**：写入口已 100% 收敛（`_insert_txn` 唯一路径 + shim 计数可观测），旧行为零变更；唯一索引按计划顺延 Phase 3。Phase 2 未启动。