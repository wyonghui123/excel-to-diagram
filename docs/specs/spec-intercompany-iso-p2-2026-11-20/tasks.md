# 内部购销 SO-PO — 任务清单（P2-2 ~ P2-5）

> 版本 v0.1 · 2026-11-20 · 状态：**待实施**
> 方案：[`spec.md`](spec.md) · 设计：[`../spec-intercompany-iso-so-po-2026-11-20.md`](../spec-intercompany-iso-so-po-2026-11-20.md)
> 执行规则：任务按编号顺序；每个任务单独跑测试；不改无关文件；不 commit（等授权）。

---

## P2-2 配对服务与动作

### T-2-1 动作契约与注册
- [x] 新建 `meta/services/internal_iso_actions.py`：`create_internal_so_handler(payload, context)`
- [x] 在 `meta/services/bo_action_registrations.py` 注册：
  `action_id='purchase_order.create_internal_so'`、`object_type='purchase_order'`、`permission_required`、`idempotent=True`、`preconditions`（状态 confirmed / 类型 INTERNAL_PO）
- [x] 不新增路由，不修改 `server.py`
- **复用**：`bo_action_registry.register()`（`meta/core/bo_action_registry.py` L143-L207）
- **验收**：动作出现在注册表；无权限调用返回 403；重复调用走幂等

### T-2-2 配对服务核心
- [x] 新建 `meta/services/internal_iso_pairing_service.py`
  - `create_internal_so(po_id)`：校验状态 confirmed / 类型 INTERNAL_PO / 卖方为本系统组织 / 双方不同法人（`PAIR_SAME_LEGAL_ENTITY`）/ 无既有 SO
  - `framework.transaction()` 包住「查重 + 建头 + 建行」（显式 `BEGIN IMMEDIATE` 留待 T-2-4 补）
  - 逐行复制 `qty / uom_id / unit_price / tax_code_id`，写 `price_source='internal_po'`、`price_trace={po_id, po_line_id, po_unit_price, snapshot_at}`、`source_purchase_order_line_id`
- [x] 不写 DDL、不拼接列名；字段全部来自 YAML
- **复用**：`vendor_invoice_match_service.py` L774 的 `BEGIN IMMEDIATE` 写法
- **测试**：`meta/tests/test_internal_iso_pairing.py` T1 / T3 / T16
- **验收**：行价与 PO 一致、`price_trace` 完整、重复派单被唯一约束拒绝
- **现状**：单元级完成（12 passed）；真实 BO 框架集成留待 T-2-4 一并验证

### T-2-3 价格只读守卫
- [x] 在现有 `sales_order_guard_interceptor.py` 增加守卫分支（未新建文件，避免双挂载）
- [x] `before_action`：`price_source='internal_po'` 且 `unit_price` 变化 → `SO_INTERNAL_PRICE_READONLY`
- [x] 在 `meta/services/sales_order_guard_service.py` 追加错误码常量
- [x] 不改 `sales_order_pricing_service` 的取价算法，只在拦截器阻止写回
- **测试**：T2
- **验收**：改价被拒；改数量 / 备注不受影响
- **现状**：守卫逻辑已接入现有 `SalesOrderGuardInterceptor`（未新建文件），4 条单测覆盖

### T-2-4 变更传播
- [x] `internal_iso_pairing_service.propagate_po_change(po_id, change_type)`
  - 减量：未履约部分同步 SO；已履约部分拒绝，提示红字
  - 取消：未履约联动取消 SO；已履约拒绝
  - 关闭：SO 关闭未履约余量；reopen 不自动恢复已关闭 SO
- [x] SO 单方取消 / 加行 / 加量 → `SO_INTERNAL_PAIR_LOCKED`
- **复用**：`sales_order_fulfillment_service` / `purchase_order_fulfillment_service` 重算
- **测试**：T4
- **验收**：四种传播路径与 spec §6.2 矩阵一致
- **现状**：系统传播走 `ds.execute`（沿用 `customer_invoice_service._write_status`），不触发用户侧守卫；已履约探测按非草稿交货计数

### T-2-5 并发与幂等
- [x] 依赖 T-2-2 的唯一索引；冲突捕获后返回既有 SO
- [x] 事务内完成「查重 + 写入」，禁止先查后写跨事务
- **测试**：T18（并发两次派单只生成一张）

### T-2-6 单据类型、编号与参数
- [x] 数据迁移 `meta/migrations/v319__internal_iso_document_types.py`：
  - `type_definitions` 增 `INTERNAL_PO`（scope_bo=purchase_order）/ `INTERNAL_SO`（scope_bo=sales_order）
  - 编号序列 `PO_INT`（IPO-年月-6 位）/ `SO_INT`（ISO-年月-6 位），回填 `number_sequence_id`
  - 系统参数 `iso_title_transfer_point`，默认 `departure`，仅允许 `departure / arrival`
- [x] 不改 `type_definition` 表结构（不加 attributes 字段）
- [x] 行类型对齐平台既有种子：`STD` / `SVC`（原 `SO_GOODS` / `SO_SERVICE` 不存在于类型字典）
- **验收**：新建内部 PO 取号成功；建交货时 `title_transfer_point` 落默认值（真实 BO 集成验证据 T-2-4 后补）

---

## P2-3 AR / AP 锚点与直发

### T-3-1 `shipment_based` 匹配分支
- [x] `meta/services/vendor_invoice_match_service.py`
  - `_resolve_match_mode`：放行 `shipment_based`（三模式白名单）
  - `_match_line`：新增分支，数量取 `vendor_invoice_line.qty` vs `shipment_line.qty`
  - `_open_qty`：`shipment_based` 分支（发运量 − ap_match 已消耗），校验发运行 / 发运单状态
  - 写边 / 红字 / 调整 / 反查：`RULE_SHIPMENT_AP` 全链路接入
- [x] 不改 `gr_based` / `po_based` 现有分支
- [x] 池登记 `meta/core/doc_flow_schema.py`（shipment_line 增 POOL_AP_MATCH）+ 规则种子 v320
- **测试**：T10 / T11（直发余量与跨 pair 由 T-3-2/T-3-3 覆盖；真实 BO 集成待补）
- **验收**：直发 AP 可匹配；跨 pair 发货行被拒

### T-3-2 pair 解析函数
- [x] `internal_iso_pairing_service.parse_pair(invoice_line, side)`：AR 走 `order_line_id → SO 行`；AP 走 `order_line_id / schedule_id → PO 行`；直发走 `shipment_line_id → delivery_line → SO 行`
- [x] 只此一份解析逻辑；失败返回 `None`，调用方进 exception
- [x] 不在发票行冗余 `pair_id`
- **测试**：三条路径 + 失败路径（新增 4 条单测）

### T-3-3 锚点守卫
- [x] 新建 `meta/core/interceptors/internal_iso_guard_interceptor.py`（P50，早于 VI 守卫）
- [x] 锚点所属 pair 与预期不一致 → `PAIR_ANCHOR_MISMATCH`
- [x] 批次不一致 → exception（不阻断；发票行无批次列，量价差异由匹配转 exception）
- [x] 两条启动路径均登记（`app_builder.py` / `server.py`）
- **测试**：T6 / T7 / T17（守卫单测待随集成补）
- **验收**：跨 pair 引用被拒；同 pair 正常过账

### T-3-4 `arrival` 模式
- [x] AR 数量取收货量，`customer_invoice_line.shipment_line_id` 留空
- [x] 时点从系统参数 `iso_title_transfer_point` 读取（`internal_trade_policy.resolve_title_transfer_point_from_param`），不在单据上手工改
- **测试**：T9（真实收货/开票链路集成待补）

---

## P2-4 匹配重算与清单

### T-4-1 重算服务
- [x] 新建 `meta/services/internal_iso_match_service.py`
  - `recompute(po_id)`：收集 pair 下有效采购发票 → 逐张调 `vendor_invoice_match_service.match()`
  - 单张失败进 `failed`，不阻断其余；不复制匹配算法
- **测试**：T5（新增 3 条单测；真实库重算待集成）
- **验收**：任意时刻重算结果与现库一致

### T-4-2 三类清单
- [x] `list_exceptions(pair)`：在途（发货 > 收货）、短收（已完结且收货 < 发货）、超开（开票 > 履约）
- [x] 履约基准随时点切换（departure=发货量 / arrival=收货量）
- [x] 清单只读派生，不建表
- **测试**：T5 扩展（新增 3 条单测）

### T-4-3 存量数据兼容
- [x] 所有 pair 查询以 `source_purchase_order_id = ?` 为前提，天然排除 `source_* IS NULL`
- [x] 不回填历史数据
- **测试**：T19（存量无 pair 行返回空清单，已覆盖）
- **验收**：存量单据匹配结果与当前库一致

---

## P2-0 尾项

### T-5-1 退货成对编排
- [x] 新增 `meta/services/internal_iso_return_service.py`
- [x] 复用 `customer_invoice_service.reverse` / `vendor_invoice_match_service.reverse` 与 `internal_trade_policy.plan_return`（数量 / 金额守卫唯一实现）
- [x] 下游退货 → 卖方红字 AR → 买方红字 AP；单边缺失或失败进 `exception`，不自动平账
- **测试**：T12（新增 4 条单测：双腿 / 缺对家 / 单腿失败 / 超量守卫）
- **验收**：成对红字金额一致；单边不默认平账

---

## P2.5 链式直发（草案，可延后）

### T-6-1 桥接字段
- [ ] `purchase_order_line.demand_sales_order_line_id`（YAML + 迁移 + 索引）
- **测试**：T13

### T-6-2 两端锚点与数量阶梯
- [ ] AP 锚上游发货行、AR 锚下游收货行
- [ ] 守卫：上游发货 ≥ 下游收货 ≥ 下游开票
- **测试**：T14 / T15

---

## 完成定义（DoD）

- [ ] 受影响测试全绿：`python d:\filework\test.py --root d:\filework\excel-to-diagram --file <paths>`
- [ ] `python -m meta.tools.sync_schema --check --against snapshot` 零差异
- [ ] 迁移漂移测试通过
- [ ] Ruff `E9,F821,F401` 通过
- [ ] 未新增表 / 未新增内部标志字段 / 未新增路由
- [ ] 不 commit（等 PM 授权）
