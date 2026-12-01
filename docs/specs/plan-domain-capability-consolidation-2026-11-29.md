# 领域层通用能力收敛 — 实施规范

- 依据：2026-11-29 全量调研（`meta/services` 递归 403 个 py / 顶层 337；`meta/core` 全量；`meta/schemas` 327 个 yaml）
- 目标：把「已 ≥2 个模块各自实现、且差异属于无意漂移」的领域逻辑收敛为可复用能力，先消除正确性风险，再减少重复
- 约束：
  - 测试唯一入口 `python d:\filework\test.py --file <path>`（禁 pytest）
  - 批次 A~E 不改表结构（复用已有 `idempotency` 表）；不新增第三方依赖。批次 F（§10）必然引入新表，须单独立项并申请迁移号
  - 主工作树存在其他会话在途文件，只改本规范列出的文件
  - 新 core 模块：纯函数优先、不读全局配置、不 fail-open（例外逐条标注）

## 0. 纳入 / 不纳入

| 判定 | 内容 |
|---|---|
| 纳入 | 同类逻辑 ≥2 个服务各自实现，且分叉属于「漏同步」而非业务差异 |
| 不纳入 | 手写 SQL 规模化改写（1691 处 / 218 文件）；账期日期计算（`payment_term_schedule_service` 已被一致复用）；通知（服务内直插 = 0）；`doc_flow_*` 设施本身 |
| 保留分层 | `transition_engine`（声明查询）/ `TransitionService`（执行）/ `state_action`（编排门面）三层保留，只收口调用方 |

## 0.1 契约摘要

| ID | 能力 | 新增/改动文件 | 影响面 | 批次 |
|---|---|---|---|---|
| CAP-01 | 金额内核 `AmountKernel` | 新增 `core/amount_kernel.py` | SO/PO/VI/CI/供应商授标 | A |
| CAP-02 | 分期计划生成 `ScheduleGenerator` | 新增 `core/schedule_generator.py` | CI 账单计划 / VI 期次 | A |
| CAP-03 | 乐观更新原语 | 新增 `core/optimistic_update.py` | 领料 / 预留 / 库存数量 | A |
| CAP-04 | 预留单写口 | 改 `services/inventory_reservation_service.py` + 2 调用方 | 预留 / 释放 / 占用 | B |
| CAP-05 | 状态迁移收口 | 改 shipment / transfer_order 共 17 处 | 作业层状态回写 | B |
| CAP-06 | 守卫基类 | 新增 `core/service_guard_base.py` | 41 个 `*Guard*` | C |
| CAP-07 | 审批编排 + 撤回注册表 | 新增 `core/approval_flow.py` | 6 类单据审批 | C |
| CAP-08 | 取号门面收口 | 扩展 `services/document_number_service.py` | 4 处自拼号 | A |
| CAP-09 | 定价引擎统一 | `services/pricing_service.py` 等 | 采购 / 分包定价 | D |
| CAP-10 | 单据转换声明式 | `core/doc_flow_*` 扩展 | 报价→订单、申请→PO | D |
| CAP-11 | 类型默认值统一 | `defaults_resolver` 扩展 | 4 个守卫的 line_type 派生 | C |
| CAP-12 | 修订能力复用 | `revision_service` 上提 | 报价 revise / 工程变更 | C |
| CAP-13 | 匹配引擎 | 新增 `core/matching_engine.py` | VI 三单匹配 | D |
| CAP-14 | 可开票判定 | 新增 `core/billing_readiness.py` | CI / VI | D |
| CAP-15 | 冲销注册表 | 改 `core/reversal_primitives.py` | 红字/贷项 | D |
| CAP-16 | 幂等落地 | `core/idempotency.py` 接入 | 3 个写入口 | D |
| CAP-17 | 嵌套事务 savepoint | 改 `core/datasource.py` | 全部服务 | D |
| CAP-18 | 行号 + 汇总 | `LineItems` + `core/rollup.py` | 5 处 MAX+step | B |
| CAP-19 | 汇率换算 | 新增 `core/currency_convert.py` | 定价 / 单据换算 | A |
| CAP-20 | 批量执行器 | 新增 `core/batch_runner.py` | 4 处手写循环 | E |
| CAP-21 | 子表幂等重写 | 新增 `core/upsert_children.py` | 工单组件 / HU 子表 | E |
| CAP-22 | 事件发射器 | 新增 `core/change_event_emitter.py` | 2 份同构 `_append_change_event` | E |
| CAP-23 | 结算/分摊结果装配 | `allocation_service` / 结算服务 | 寄售结算 / 费用分摊 | E |
| CAP-24 | 会计事件与分录层（GL / SLA） | 新增 `core/accounting_event.py` + 新表 | 全部过账类单据 | F |
| CAP-25 | 会计期间与关账门禁 | 新增 `core/fiscal_period.py` + 新表 | 过账 / 冲销 / 结算 | F |
| CAP-26 | 审批委托与超时升级 | 扩展 `services/document_approval_service.py` | 6 类单据审批 | F |
| CAP-27 | 单据留言与活动（chatter） | 新增 `core/activity_log.py` + 新表 | 全 BO 详情页 | F |

批次：A 纯函数（低风险）→ B 作业层收口 → C 商务骨架 → D 流程型 → E 低优先 → F 平台基座（需产品决策 + 新表）。**A~E 每批独立可上线，互不阻塞；F 见 §10，不属于本轮收敛范围。**

---

## 1. 批次 A：纯函数型（无表结构、无流程变更）

### CAP-01 金额内核 `AmountKernel`

现状（三套税额链，`core/rounding.py` 已统一方向与精度）：

- SO 内核：`sales_order_amount_service.py:73 _round_tax`、`:105/165/236/300/381`
- CI 自建：`customer_invoice/amount_mixin.py:48 _tax_rounding_mode`、`:101 _finalize_line`
- VI 继承后再覆写：`vendor_invoice_amount_service.py:55`、`:60 _line_amounts`、`:97`
- 第五处：`supplier_award_service.py:1108`

目标接口：

```python
# core/amount_kernel.py
class AmountError(ValueError):
    def __init__(self, message, *, rule='AMOUNT_INVALID', details=None): ...

def compute_line(qty, price, *, discount_pct=0, tax_rate=0,
                 tax_mode='exclusive',          # exclusive | inclusive
                 decimals=2, rounding='round') -> dict
# 返回键固定：line_amount / discount_amount / net_amount / tax_amount / gross_amount（全部 Decimal）

def rollup(lines, *, decimals=2, rounding='round') -> dict
# 返回键固定：net_amount / tax_amount / gross_amount / line_count
```

硬约束：

1. 只做计算，不读 DB、不写 trace、不抛业务错误（非法入参 → `AmountError`）
2. 舍入一律调 `core/rounding.round_amount` / `normalize_decimals`，不新增舍入实现
3. `tax_mode='inclusive'` 的倒算口径与原 CI 实现逐分一致（以 golden case 锁定）
4. **SSOT 边界**：`AmountError` 继承 `ValueError`，**不得**继承 `core/exceptions.ValidationFailedError`——后者携带 `code/status_code` 属服务/API 层语义，core 纯函数不得反向依赖
5. `rounding` / `decimals` 入参的合法性校验复用 `rounding.resolve_rounding_mode` 与 `is_valid_rounding_mode`，不另写白名单

迁移方式（**禁止直接替换**）：

1. 先从 SO / CI / VI 三处各抽 30 组真实参数（含折扣、含税、多币种精度）做 golden 表，落 `meta/tests/service/test_amount_kernel_golden.py`
2. `AmountKernel` 通过 golden 后，三处只保留 DTO 装配与错误映射，计算改调内核
3. `supplier_award_service.py:1108` 最后迁（它只算单行，收益小）

验收：golden 全等；`python d:\filework\test.py --file meta/tests/service/test_amount_kernel_golden.py`；回归 CI/VI/SO 金额相关测试。

### CAP-02 分期计划生成 `ScheduleGenerator`

现状：整段复制

- `customer_invoice/billing_mixin.py:104 _build_periods`、`:124 _allocate_amounts`
- `vendor_invoice_match_service.py:1137 _build_periods`、`:1158 _allocate_schedule_amounts`

两处算法一致（尾差归末期 + 非正期顺延合并），仅异常类型不同。

目标接口：

```python
# core/schedule_generator.py
def plan_periods(total, ratios, *, decimals=2, rounding='round',
                 skip_non_positive=True, sign=1) -> list[dict]
# 每项：{'seq': int, 'amount': Decimal}；保证 sum(amount) == total * sign
```

实现要求：

1. 分摊算法**必须复用** `allocation_service.plan(total, weights, scale, rounding)`（最大余数法，已有 `sum == total` 保证），不得再写尾差逻辑
2. `skip_non_positive=True` 时，非正期金额并入下一期；末期为兜底
3. `sign=-1` 供红字/镜像期次（`vendor_invoice_match_service.py:1195 _generate_mirror_schedules`）复用

验收：CI / VI 两侧原有用例全绿；新增 `test_schedule_generator.py` 覆盖「3 期 100.00」「含 0 期」「负数镜像」三类。

### CAP-03 乐观更新原语

现状：全库唯一正确实现是领料 CAS（`work_order_service.py:1039`，四字段等值 + rowcount 校验）；其余读改写无保护（`inventory_issue_service.py:614/958`）。

目标接口：

```python
# core/optimistic_update.py
class OptimisticUpdateConflict(ConcurrentModificationError):
    # [SSOT 裁决 2026-11-29] 不新建第二套并发冲突类型：
    # core/exceptions.py 已有 ConcurrentModificationError，此处仅作为语义化子类，
    # 调用方按基类捕获（except ConcurrentModificationError）即可全覆盖。
    def __init__(self, table, row_id, expected, actual=None): ...
    # .details = {'table','row_id','expected','actual'}

def optimistic_update(ds, table, row_id, values, expected) -> int
# UPDATE table SET ... WHERE id=? AND <expected 等值>；
# rowcount != 1 → OptimisticUpdateConflict（不做重试）
```

硬约束：

1. `expected` 只允许「读到的原值」，禁止算术表达式结果
2. `None` 值用 `IS NULL` 分支，不拼 `= NULL`
3. 不吞异常、不自动重试（重试由调用方决定）；SQLite REAL 精度问题由「比较原值」规避

验收：`test_optimistic_update.py` 覆盖「命中 / 冲突 / NULL 等值 / 表不存在」；`MemDataSource.execute` 的 `rowcount` 语义单测固定（`meta/tests/shared/mocks.py:420-424`）。

### CAP-08 取号门面收口

现状（自拼号，秒级时间戳并发必撞）：

| 位置 | 现状 |
|---|---|
| `work_order_service.py:2653 _next_work_order_no` | MAX+1 |
| `shipment_service.py:1361 _next_delivery_no` | MAX+1 |
| `demand_entry_service.py:119` | 时间戳 |
| `wave_template_service.py:125` | `%Y%m%d%H%M%S` |

正例：`inventory_issue_service.py:288`、`subcontract_service.py:1054` 已走 `DocumentNumberService`。

改法：

1. `DocumentNumberService.allocate_for(object_type, payload, *, required=False)` 保持现有签名不变，补充「序列缺失时回落」的显式分支，避免调用方各自兜底
2. 上述 4 处改为先 `resolve_document_numbering(object_type)`，有规则走门面、无规则保留原逻辑并写一条 WARNING（不静默）
3. `get_numbering_map()` 已在 T6 标注为「辅助索引，禁止新增调用方」，本规范延续该约束
4. 新增架构测试 `meta/tests/architecture/test_numbering_boundary.py`：扫描 `meta/services`，禁止出现 `strftime('%Y%m%d%H%M%S')` 拼单号；直连 `number_sequences` 的表名白名单（`document_number_service` / `number_sequence_engine` / `inventory_document_sequence`）

验收：4 处改造后单号格式与存量兼容（前缀 + 日期段不变）；架构测试通过；回归 `test_work_order_service.py` / `test_shipment_service.py`。

### CAP-19 汇率换算

现状：全库无通用能力，仅 `pricing_determination_service.py:259-318` 内联 `/exchange_rate`。

```python
# core/currency_convert.py
class CurrencyRateMissing(LookupError): ...
def convert(amount, *, from_currency, to_currency, rate_date, ds, rounding='round', decimals=2) -> Decimal
# 同币种直接返回原值；缺汇率 → CurrencyRateMissing（fail-closed，不回落 1.0）
```

验收：`test_currency_convert.py`；定价路径改调后金额不变（golden）。

---

## 2. 批次 B：作业层收口

### CAP-04 预留单写口

现状：

- `inventory_reservation_service.py` 9 处事务（268/320/384/456/1136），先查后改无 CAS
- `work_execution_service.py:2131` 直接 `ds.update` reservations，2136 才 `rebuild_reserved_qty`
- `wave_allocation_service.py:354`、`stock_availability_service` 各自读 `qty_on_hand - qty_reserved`

改法：

1. `InventoryReservationService` 增公开方法 `adjust_quantity(reservation_id, *, expected, delta)`，内部用 CAP-03 原语；状态变更走 `apply_state`
2. 外部对 `inventory_reservations` 的数量写一律改为调用该 service；`work_execution_service.py:2131` 优先迁
3. `rebuild_reserved_qty` 保持，但只允许在「对账/修复」路径调用，业务写路径不再调用
4. 新增测试 `test_reservation_single_writer.py`：并发两次 adjust，第二次抛冲突；`qty_reserved` 恒等于分摊来源之和

风险：SQLite 单写者模型下真实并发低，但 `wave_allocation` 与 `work_execution` 同请求链内先后写同一行会触发冲突 → 需在本批内逐链路回归。

### CAP-05 状态迁移收口（作业层）

裸写 `UPDATE ... SET status` 清单（无 from 状态条件）：

- `shipment_service.py` 9 处：373 / 948 / 996 / 1155 / 1533
- `transfer_order_service.py` 8 处：448 / 799 / 843 / 957 / 967

改法：

1. 逐处替换为 `state_action.apply_state(...)`（门面），保留原 `extra_fields` 与副作用
2. 若该对象在 YAML 未声明该迁移，**先补声明再改代码**，不允许 `transitions=` 参数绕过声明
3. 保留 `TransitionService` 直调白名单（现有 82 处 / 34 文件，本批只禁止新增；不强制全量迁移）
4. 架构测试 `meta/tests/architecture/test_status_write_boundary.py`：`meta/services` 内禁止新增 `SET status` 字面 SQL（白名单文件 + 行号注释）

验收：`test_shipment_service.py` / `test_transfer_order_service.py` 全流程；状态变更后 `change_events` 条数不变。

### CAP-18 行号 + 汇总

现状：

- 5 份 `MAX(line_no)+step`：`transfer_order_guard_service.py:760`、`subcontract_service.py:1047`、`sales_order_expand_service.py:443`、`sales_quotation_guard_service.py:603`、`engineering_change_service.py:933`
- 汇总各自 `SUM`：`shipment_service.py:372`、`transfer_order_service.py:797/966`、`handling_unit_service.py:523`、`subcontract_service.py:1963`

改法：

1. 行号统一 `LineItems.next_sequence(parent_id)`（`inventory_adjustment_service.py:810` 已是正例）
2. 汇总新增 `core/rollup.py`：`sum_by_key(rows, key, value_field, *, decimals=2)`，只做 Decimal 求和与空值处理，不猜业务

验收：行号连续性与存量一致；汇总结果与改造前逐单对比一致。

---

## 3. 批次 C：商务骨架

### CAP-06 守卫基类 `ServiceGuard`

现状：41 个 `*Guard*`，同构骨架（Error + `__init__(ds)` + `validate_*_write` + `_one/_query/_execute` + `_load_type`）；`core/guard_support.py` 仅 4 个纯函数，无基类。

```python
# core/service_guard_base.py
class DomainGuardError(Exception):
    rule = 'GUARD_VIOLATION'
    status_code = 422
    def __init__(self, message, *, field_name='', rule=None, status_code=None, details=None): ...

class ServiceGuard:
    object_type = ''
    def __init__(self, ds): ...
    def _one(self, sql, params=()) -> dict | None
    def _all(self, sql, params=()) -> list[dict]
    def _execute(self, sql, params=()) -> int
    def fail(self, message, *, field_name='', rule='') -> NoReturn
```

迁移要求：

1. 既有 `XxxGuardError` **保留类名与导出**，只改为继承 `DomainGuardError`；`message/rule/status_code` 语义不变（前端与测试依赖错误码）
2. 第一批只迁 7 个：`sales_order_guard_service.py:304`、`purchase_order_guard_service.py:73`、`sales_quotation_guard_service.py:71`、`purchase_contract_guard_service.py:134`、`transfer_order_guard_service.py:778`、`tax_guard_service.py:41`、`payment_term_guard_service.py:39`
3. 不动 `guard_registry.py`（声明式守卫是另一条链路，见 O3）

验收：7 个守卫原有用例全绿；错误 `rule` / `status_code` 逐条比对不变。

### CAP-07 审批编排 + 撤回

现状：

- 决策已统一：`document_approval_service.py:80/196/276/307`
- 动作各写：`sales_quotation_actions.py:120/185/199/212`（crud_update + 回读校验）、`transfer_order_service.py:228/287`
- **撤回只支持 purchase_order**：`document_approval_decision.py:55`，其余 fail-closed

```python
# core/approval_flow.py
class ApprovalWithdrawUnsupported(Exception): ...
class ApprovalFlow:
    def __init__(self, ds): ...
    def submit(self, object_type, record_id, *, actor, reason='') -> dict
    def decide(self, approval_task_id, decision, *, actor, reason='') -> dict
    def withdraw(self, object_type, record_id, *, actor, reason='') -> dict

WITHDRAW_HANDLERS: dict[str, Callable]  # 未注册 → ApprovalWithdrawUnsupported（保持 fail-closed）
```

要求：

1. 决策逻辑**只调用** `document_approval_service`，不复制判定
2. 第一批注册撤回：`purchase_order`（存量）、`customer_invoice`、`vendor_invoice`、`sales_order`、`sales_quotation`、`transfer_order`
3. 撤回必须校验「当前状态 ∈ 可撤回集合」并写 `change_events`，与 submit 对称

验收：`test_approval_flow.py`：6 类单据 submit→withdraw 闭环；未注册类型仍抛 `ApprovalWithdrawUnsupported`；撤回后状态与审批任务状态一致。

### CAP-11 类型驱动默认值统一

现状两套：

- 手写派生：`sales_quotation_guard_service.py:228/258/282`、`sales_contract_guard_service.py:223/386`、`purchase_contract_guard_service.py:729/943`、`sales_order_guard_service.py:1167/1200`
- 通用：`core/defaults_resolver.py` + `default_resolvers.py:25`（`manage_service.py:636`、`shipment_service.py:1482` 在用）

改法：先给 `defaults_resolver` 增加 `line_type` 维度解析（现缺），再把手写 4 处改为声明（YAML `defaults` 段），删除 Python 分支。**顺序必须是先补维度再删分支**，否则等价性无法验证。

验收：4 个单据新建时逐字段与改造前一致（用现有 fixture 做字段级 diff）。

### CAP-12 修订能力复用

现状：`revision_service.py:176/206/321/417/592` 已通用；但 `sales_quotation_conversion_service.py:272/591/755` 自建 revise、`engineering_change_service.py:705/719/735` 第二套。

改法：`revision_service` 保持位置（不迁 core，避免循环依赖），两处改为调用；工程变更如确需「变更多行差异」语义，则以参数化扩展而非另建。

验收：报价修订 / 工程变更原用例全绿。

> **实施结论（2026-11-29）**：核实为**无需改造**。`revision_service` 是版本历史引擎（`record/diff/apply/update_with_revision`），模块约束「不写目标对象表」；报价 `revise` 是「复制单据生成新草稿 + 旧单置 revised」的业务动作，语义不同。`engineering_change_service.py:705/719/735` 实为 `submit/approve/reject`，其 `revision` 指 BOM 结构版本（`item_structures.revision`），与文档版本号无关。全仓仅 `sales_quotation_conversion_service._copy_document` 一处单据复制实现，无重复。详见 §12.3 CAP-12 行。

---

## 4. 批次 D：流程型（改动面大，逐条独立评审）

| ID | 关键点 | 前置条件 |
|---|---|---|
| CAP-09 | `purchase_pricing_service.py:162/171/268/291/335/459`、`subcontract_pricing_service.py:88` 与 `pricing_service.py:143/392` 差异对齐；**先出差异表再合并**，不允许直接替换 | 差异表确认无业务差异项 |
| CAP-10 | 报价→订单 `sales_quotation_conversion_service.py:162/478/498/524/544/591`、申请→PO `requisition_po_conversion.py:106/209/267/318/361` 收为 `doc_flow_conversion`（行选 / 类型映射 / 字段拷贝 / 取号 / 写边） | 两条链的映射规则已能被 YAML 表达 |
| CAP-13 | `vendor_invoice_match_service.py:601/639/683/835-852` 抽 `MatchingEngine`（open-qty / tolerance）；`core/doc_flow_reconcile` 只做 schema 一致，不复用 | 容差口径与 CI 侧对齐方案确认 |
| CAP-14 | `customer_invoice/lookup_mixin.py:203`、`schedule_mixin.py:103/191`、`guard_mixin.py:80`、`input_mixin.py:180` + 采购侧 `_open_qty + tolerance` 收为 `billing_readiness.evaluate(anchor, mode)` | CAP-13 先行 |
| CAP-15 | `reversal_primitives.py:679-730` 五个 `*_red_letter` 的 if 分派改注册表（照 `PRIMITIVES` 写法） | 无（可先做） |
| CAP-16 | `core/idempotency.build_key` + `task_idempotency.run_idempotent` 接入：领料、调账、结算生成三个写入口；服务层当前引用 = 0 | 明确业务幂等键组成 |
| CAP-17 | `datasource.py:379-382` 嵌套 `transaction()` 无 savepoint，内层 rollback 静默失效；改为 savepoint 或显式禁止嵌套（抛错） | 先静态排查现有嵌套用例 |

**CAP-17 二选一必须在 spec 评审时定**：加 savepoint（行为更宽容，但需全量回归）或禁止嵌套（改造成本低，但可能触发存量报错）。默认建议「禁止嵌套 + 报错」，因为静默失效本身就是 bug。

---

## 5. 批次 E：低优先（可延后）

| ID | 内容 |
|---|---|
| CAP-20 | `core/batch_runner.py`：分批 + 失败聚合；替换 `sales_order_fulfillment_service.py:141`、`purchase_order_fulfillment_service.py:131`、`sales_quotation_guard_service.py:584`、`owner_transfer_service.py:200` 的手写循环 |
| CAP-21 | `core/upsert_children.py`：`upsert_children(key, rows)` 差异更新；替换 `work_order_service.py:851` 全删重建、`handling_unit_service.py:616/786/1139/1143` |
| CAP-22 | `ChangeEventEmitter`：合并 `work_order_service.py:2707` 与 `fulfillment_order_service.py:194`；`_trace_error` 合并 transport 两处 |
| CAP-23 | 分摊结果装配 `apply_plan()`（`vendor_invoice_charge_allocation_service.py:248`）；结算汇总 `settlement_builder.summarize()`（`consignment_settlement_service.py:207/195`、`consignment_consumption_service.py:344`） |

## 6. 并存治理（与能力开发并行，单独立项）

| 并存项 | 决策 |
|---|---|
| 取号 `number_sequence_engine` / `document_number_service` / 直连 `number_sequences`（8 文件） | 门面唯一；直连表列白名单（见 CAP-08） |
| 审计 `AuditService`(16) / `AuditInterceptor`(3) / `action_audit`(2) / `audit_async_queue`(0 服务) | `AuditService` 为唯一写入口，其余改薄委托；不新增强制链路 |
| 状态 `state_action`(11) / `transition_service`(9) / `transition_engine`(0 服务) | 领域服务只调 `state_action`；`TransitionService` 直调列入白名单（82 处 / 34 文件），只减不增 |
| 幂等 `idempotency.py` / `task_idempotency.py` | 保留分工（键治理 vs 去重账），两者同名 `IdempotencyKeyError` 需改名或明确 re-export，禁止交叉导入 |
| 权限 `require_permission`(5) / `permission_gate`(4) / 手写 `is_admin`(50 处 / 16 文件) | 手写 admin 判定收敛到 `permission_gate`，逐文件替换 |
| 参数中心 `read_parameter`(11) vs 直读 `control_parameter_values`(20/10) | 6 个真绕过改门面：`invoice_pricing_adapter.py:23`、`quality_inspection_service.py:261`、`receipt/common.py`、`sales_config_guard_service`、`document_type_guard_service`、`line_type_service`；`rule_catalog/rule_config_publish/rule_simulate` 属规则中心实现层，保留 |

---

## 7. 验收矩阵

| CAP | 新增/回归测试 | 关键断言 |
|---|---|---|
| 01 | `test_amount_kernel_golden.py`（新） | 90 组 golden 逐分相等 |
| 02 | `test_schedule_generator.py`（新）+ CI/VI 原用例 | `sum == total`；0 期顺延；负数镜像 |
| 03 | `test_optimistic_update.py`（新） | 冲突抛 `OptimisticUpdateConflict`；NULL 等值可用 |
| 04 | `test_reservation_single_writer.py`（新） | 并发第二次冲突；`qty_reserved` 恒等来源和 |
| 05 | `test_shipment_service.py` / `test_transfer_order_service.py` | 状态与事件条数不变；非法迁移被拒 |
| 06 | 7 个守卫原用例 | `rule` / `status_code` 不变 |
| 07 | `test_approval_flow.py`（新） | 6 类撤回闭环；未注册仍 fail-closed |
| 08 | `test_numbering_boundary.py`（新）+ 4 处回归 | 无秒级时间戳拼号；格式兼容 |
| 11 | 4 单据字段级 diff | 默认值逐字段一致 |
| 12 | 报价/工程变更原用例 | 修订结果一致 |
| 18 | 行号连续性 + 汇总对比 | 逐单一致 |
| 19 | `test_currency_convert.py`（新） | 同币种恒等；缺汇率 fail-closed |

执行约定：

- 含 `sqlite3.connect` 的测试文件必须在 `import pytest` 之前 `os.environ.setdefault('ALLOW_RAW_SQL', '1')`，否则会被整文件 SKIP（exit 0 但 P=0）
- 每批结束跑一次 `python d:\filework\test.py --failed` 串行确认（`--all` 存在并发假失败）

## 8. 风险与回滚

| 风险 | 处置 |
|---|---|
| 金额内核切换导致分位差异 | 先 golden 后切换；切换按单据类型逐个上，单类型可独立回滚 |
| 状态收口与前端按钮耦合 | 先确认 YAML 已声明对应迁移；与前端接口清单同批核对；失败回滚点为单文件 |
| 守卫基类改变异常类型 | 保留原类名 + 多继承；错误码逐条比对 |
| 取号改门面导致存量单号格式变化 | 只替换「序列存在」的路径；格式差异在测试中断言前后缀 |
| 预留 CAS 在请求链内自我冲突 | 逐链路回归 `work_execution` / `wave_allocation`；必要时把同链路多次写合并为一次 |
| 嵌套事务策略变更 | CAP-17 先静态排查再定方案；默认「禁止嵌套并报错」 |
| 只改文件列清单 | 本规范不触碰其他会话在途文件；提交时只 stage 本规范涉及路径 |

## 9. 执行顺序

1. 批次 A（CAP-01/02/03/08/19）——纯函数与门面，风险最低，先建立 golden 与架构测试
2. 批次 B（CAP-04/05/18）——作业层正确性
3. 批次 C（CAP-06/07/11/12）——商务骨架
4. 批次 D（CAP-09/10/13/14/15/16/17）——每条独立评审后实施
5. 批次 E（CAP-20/21/22/23）——有需求驱动时再做

每批单独提交，提交信息注明 `[cap-batch-X]`，并在本文件末尾追加执行记录。

---

## 10. 头部产品对照与遗漏判定（2026-11-29 补研）

对照样本与取证来源：Odoo 19（`mail.thread` / `mail.activity.mixin` 官方文档）、Dynamics 365 Finance（number sequence framework、posting profiles + subledger journal）、Oracle Fusion（Subledger Accounting / SLA、document sequencing）、SAP S/4HANA（status profile、document flow、pricing condition technique）、Epicor Kinetic（deferred revenue、Lockbox）。

判定口径——**只把「平台基座」收进本规范**：即「所有过账类单据都依赖、但当前完全不存在」的设施。凡属单个业务域完整功能（收入确认、成本计价、信用催收等），一律移入 §11 另立 spec，避免本规范膨胀成 ERP 功能清单。

### 10.1 对照结论

| 头部机制 | 我们的现状 | 判定 |
|---|---|---|
| Oracle SLA / D365 posting profile：业务单据 → accounting event → 分录 → 总账 | `meta/schemas/` 下**无** `journal_entry` / `gl_account` / `chart_of_accounts` 任何定义；金额只到单据级 `gross_amount`，无借贷分录 | **平台基座缺失** → CAP-24 |
| 会计期间关账（period close）：期间关闭后禁止过账/冲销 | `document_invariants.py:8` 明示「会计期间（period_closed）属 D7 待定项，本轮不做」；仅局部 `CONSIGN_PERIOD_CLOSED`（`consignment_settlement_service.py:38/229`）与 `VI_PERIOD_CLOSED`（`test_vendor_invoice_posting_policy.py:102`） | **平台基座缺失** → CAP-25 |
| D365 workflow / SAP 审批代理：委托、超时升级、转交 | 多级审批**已有**（`approval_policy_steps.stage_no/step_no/min_amount`）；任务委托**已有**（`core/task_delegation.py` + `task_delegation_api.py` + `task_participation.py:26`），但 `document_approval_service.py` 全文无 delegate/escalation 引用 | **接入缺失** → CAP-26 |
| Odoo `mail.thread` + `mail.activity.mixin`：单据下的留言、@提醒、活动计划 | 变更订阅**已有**（`change_subscriptions` + change event worker + `notification_rule_delivery`）；但无「单据维度留言 / 活动（activity）」对象与表 | **能力形态缺失** → CAP-27 |
| SAP status profile：用户状态与系统状态分离，未通过状态不允许后续交货/开票 | 有 `state_action` + `guard_registry`，但状态单一维度 | 不纳入（现有守卫已能表达门控，双维度状态需产品决策） |
| D365 number sequence：scope（shared / legal entity）+ 分段 + cleanup | `number_sequence.yaml:130 scope_fields` **已设计**，注释「波次 0 一律为空；仅在多法人需要独立法定序列时启用」；无 cleanup | 已具备、**未启用**（见 §10.2） |
| SAP pricing condition technique / 条件记录 | CAP-09 已覆盖定价引擎统一 | 已在册，不重复 |
| Epicor deferred revenue（amortization code + 确认计划） | schema 中 `revenue` 仅 `sales_quotation.yaml:2134 total_revenue` 展示字段；`deferred` 仅 `shipment.yaml:507` 的状态取值 | 业务域缺口 → §11 |
| Odoo `tracking=True` 字段级留痕 | `audit_log` + change event 链路已存在，CAP-22 收口发射器 | 已具备，不重复 |

### 10.2 三处「曾判缺失、实为已具备」的纠正

研究初稿曾把下列能力列为缺口，逐文件核对后**撤回**，避免重复立项：

| 能力 | 实际状态 | 证据 |
|---|---|---|
| 取号分段（scope） | 已设计，波次 0 一律为空 | `number_sequence.yaml:127-138`：`scope_fields` + `_sequences` 键 `code:scope:period`；缺的只有「清理/归档策略」 |
| 多级审批 | 已实现 | `approval_policy_steps` 含 `step_no / stage_no / min_amount`，`document_approval_service.py:276-282` 按 `stage_no, step_no` 排序加载 |
| 变更订阅 / 关注 | 已实现 | `change_subscription.yaml` + `change_event_worker` + `notification_rule_delivery` + `message_center_inbox` 全链路测试齐备 |

### 10.3 CAP-24~27 定义（仅登记，不在本轮实施）

| ID | 能力 | 最小契约 | 边界（不做） |
|---|---|---|---|
| CAP-24 | 会计事件与分录层 | `AccountingEventEmitter.emit(source_object, object_id, event_code, payload) -> event_id`；`PostingRuleResolver.resolve(event_code, dims) -> [{account_code, debit, credit, amount}]`；分录落 `journal_entries` / `journal_lines`。fail-closed：无匹配规则即报错，不静默跳过 | 不做总账报表、不做多账簿/次级账簿 |
| CAP-25 | 会计期间与关账门禁 | `FiscalPeriodGuard.assert_open(business_date, org_id)`；过账 / 冲销 / 结算入口统一调用；期间表 `period_close_status(org_id, period, status, closed_by, closed_at)` | 不做期末结转、不做汇兑重估 |
| CAP-26 | 审批委托与超时升级 | `document_approval_service` 解析审批人时叠加 `task_delegation.active_delegators_for(...)`；步骤支持 `escalate_after_hours` + `escalate_to`，超时由已有 worker 触发升级事件 | 不做通用 BPM 引擎、不做图形化流程设计器 |
| CAP-27 | 单据留言与活动 | `activity_log(object_type, object_id, kind, body, author, mentions, due_at, done_at)`；提供 `@` 提及 → 走已有通知链路；活动到期走已有 worker | 不替代现有订阅；不做邮件网关 |

实施前提：CAP-24/25 必须先有「哪些单据算过账类」的清单与业务日期口径（`document_date` vs `posting_date`），否则关账门禁会误伤。该清单属产品决策，故整体归入批次 F，与 A~E 解耦。

> 批次 F 已另立规范：`spec-batch-f-platform-foundation-2026-11-29.md`（草案，待 P1~P7 决策与迁移号批复）。

---

## 11. 业务域缺口（不入本规范，建议另立 spec）

以下均为「单个业务域需要完整功能」，与本规范的「同构逻辑收敛」不是同类问题，列出仅为留痕与排期参考。

| # | 缺口 | 现状证据 | 影响 |
|---|---|---|---|
| G1 | 收入确认 / 递延收入（ASC 606 / IFRS 15） | 无 `revenue_contract` / `performance_obligation` / 摊销计划 schema；`sales_quotation.yaml:2134` 的 `total_revenue` 只是展示字段 | 无法按履约义务分期确认收入 |
| G2 | 存货计价与成本层（标准成本 / 移动平均 / FIFO） | `calc_procedure.yaml:127` 过程类型含 `costing`，注释「本期只实装 pricing」；无成本层表 | 无法出库成本核算与毛利分析 |
| G3 | 信用管理与催收 | `test_customer_account.py` 负向锁定：`credit_limit / credit_rating / dunning_* / collector_id` **不得**出现在客户档案（注释：随 D1 会计处置挂起）；仅 `vendor_invoice_match_service.py:1776` 有退货侧局部额度校验 | 无客户授信、无账龄催收 |
| G4 | 返利协议与结算 | `adjustment.yaml:114 rebate_settlement` 仅作为 `adjustment_type` 枚举值，无返利协议主数据（阶梯 / 期间 / 累计口径） | 返利只能手工录调整单 |
| G5 | Landed Cost（到岸成本分摊） | 无对应 schema；`vendor_invoice_charge_allocation_service` 只分摊费用行，不含「费用 → 库存成本」资本化 | 采购附加费无法进存货成本 |
| G6 | 多币种重估（汇兑损益） | 有 `currency_convert`（CAP-19）与汇率表，无期末重估与已实现/未实现损益分录 | 依赖 G1/G2 的分录层，顺序在 CAP-24 之后 |
| G7 | 收款自动化 / Lockbox | `receipt_service` 已拆 14 个 Mixin 支持人工收款，无银行文件导入与自动匹配 | 大额收款需人工核销 |
| G8 | 单据输出与电子发票本地化 | 无打印模板 / 电子发票 / 税务上报对象 | 合规交付需外挂 |

依赖关系：G1 / G2 / G6 均以 CAP-24（分录层）为前置；G7 以 G3（信用与账龄）为前置。**建议先做 CAP-24/25，再按业务优先级挑 G 项立项。**

### 11.1 明确不做（已评估后否决）

| 项 | 否决理由 |
|---|---|
| SoD（职责分离）规则引擎 | 需先有角色-权限矩阵的完整审计，当前 `permission_gate` 只做单点判定；投入产出低 |
| 通用 BPM / 流程设计器 | CAP-07 的声明式审批已覆盖 6 类单据；引入图形化引擎会与 YAML 元数据模型冲突 |
| 双维度状态（system status + user status） | 现有 17 处状态机改造面过大，收益不明 |
| 总账报表 / 财务报表体系 | 属独立产品面，不在平台基座范围 |

---

## 12. 单一事实规范（SSOT）审视

审视目的：本规范要新增 12 个 core 模块，若同一概念出现「两个可写定义源」，收敛动作本身会制造新的漂移。以下矩阵规定**每个概念的唯一定义源**，其余角色只允许是执行器或兼容壳。

### 12.1 角色三分与判定矩阵

| 概念 | 唯一真源（Owner） | 执行器（可多，只调用） | 兼容壳（保留但只减不增） | 强制手段 |
|---|---|---|---|---|
| 舍入方式与精度 | `core/rounding.py`（`ROUNDING_MODES` / `resolve_rounding_mode` / `round_amount`） | 各业务内核 | 各单据私有 `_round_*`（CAP-01 后删） | golden |
| 金额计算 | `core/amount_kernel.py`（A 批后才成立） | SO / CI / VI / 授标服务 | 同上 | golden 90 组 |
| 分期计划 | `core/schedule_generator.py` → 内部复用 `allocation_service.plan` | CI `billing_mixin`、VI `match_service` | 两份 `_build_periods` | 单元测试 |
| 取号 | `number_sequence` 规则表的 `pattern`（编号唯一真源） | `number_sequence_engine`（分配）、`document_number_service`（**唯一对外门面**） | 直连 `number_sequences` 的 8 文件（白名单冻结） | `test_numbering_boundary.py` |
| 状态迁移 | YAML `transitions` 声明 | `state_action`（门面）→ `TransitionService`（执行） | `transition_engine`（只读查询）、直调白名单 82 处 | `test_status_write_boundary.py` |
| 守卫 | 声明侧 `guard_registry`；编码侧 `core/service_guard_base.py` | 拦截器 / 领域服务 | 41 个 `*Guard*`（保留类名） | 错误码逐条比对 |
| 审批判定 | `document_approval_service` | `core/approval_flow`（仅编排） | 各 `*_actions.py` 回读校验 | `test_approval_flow.py` |
| 控制参数 | `control_parameter_values` 表 + `parameter_reader` | `read_parameter` | 直读 20 处（逐项收敛） | 白名单 |
| 幂等 | `idempotency`（键治理）/ `task_idempotency`（去重账） | 写入口 | 无 | 禁止交叉导入 |
| 审计留痕 | `audit_log` 表 | `AuditService` | `AuditInterceptor` / `action_audit` | 只减不增 |
| 行号 | `LineItems.next_sequence` | 各单据 | 5 处 `MAX+1` | 单元测试 |
| 汇率 | 汇率表（按 `rate_date`） | `core/currency_convert` | `pricing_determination_service.py:259-318` 内联 | golden |
| 并发冲突 | `core/exceptions.ConcurrentModificationError` | `core/optimistic_update` | 各处读改写 | 冲突用例 |
| 预留数量 | `inventory_reservations` 明细行 | `InventoryReservationService.adjust_quantity` | `qty_reserved` 缓存列、`rebuild_reserved_qty` | `test_reservation_single_writer.py` |

判定要点：**派生数据不是第二真源**。`qty_reserved`、单据级 `gross_amount`（若落库）、`_sequences` 当前值都属于缓存/派生，重建必须能从真源完整推导；任何「只改派生不改真源」的写路径都视为缺陷。

### 12.2 六条裁决规则

1. **定义唯一**：一个概念只在一处定义；执行器可多，但不得内置第二套判定。
2. **兼容壳只减不增**：白名单冻结，新增调用方直接拒绝（架构测试拦截）。
3. **错误类型分层**：core 纯函数抛 `ValueError` 族（`AmountError` / `CurrencyRateMissing`）；服务与 API 抛 `exceptions.py` 族（`ValidationFailedError` / `StateMachineViolationError` / `ConcurrentModificationError`）；core 不得抛带 HTTP 语义的错误。
4. **校验函数同属真源**：参数合法性校验（如舍入模式白名单）复用真源提供函数，不得各模块自造。
5. **键名不改写**：返回字典键以本规范定义为准（如 `net_amount/tax_amount/gross_amount`），调用方不得改名后再做本地映射。
6. **差异先归因再合并**：新旧实现不一致时，先 golden/影子对比定位差异，判为「无意漂移」才以多数方为准；判为业务差异则参数化保留，并在本文件记录裁决理由。

### 12.3 本次审视已修正项

| 项 | 原表述 | 修正 |
|---|---|---|
| CAP-03 错误类型 | 新建 `OptimisticUpdateConflict(RuntimeError)` | 改为继承既有 `ConcurrentModificationError`，避免第二套并发冲突类型 |
| CAP-01 错误边界 | `AmountError(ValueError)` 未说明与 `ValidationFailedError` 关系 | 明确不继承服务层错误；舍入参数校验复用 `rounding.resolve_rounding_mode` |
| CAP-02 分摊算法 | 要求复用 `allocation_service.plan`（最大余数法） | **不复用**。最大余数法与存量「前 N-1 期四舍五入、末期吸收尾差」在尾部边界相差 1 分（JPY 113001 按 40/30/30：存量 45200/33900/33901，最大余数法 45201/33900/33900），且已被 `test_customer_invoice_amount_precision.py` 锁定。以「金额零变更」为最高约束，保留存量算法并收敛为唯一实现 `core/schedule_generator.plan_periods`（文件头记录理由） |
| CAP-08 波次单号 | 未提及 `wave` 自动编号 | 原 `wave_template_service._next_wave_no` 用秒级时间戳（并发建波次必撞号），违反新增架构测试；改为 `<模板号>-<yyyyMMdd>-<6 位当日流水>`，时间维度由 `waves.created_at` 承载 |
| CAP-05 行级状态回写 | 「逐处替换为 `apply_state`，YAML 未声明先补声明」 | **降级为边界冻结**。`shipment_line` / `transfer_order_line` 的 YAML 均无 `transitions`，补声明会把「批量级联关闭 / 红冲回退」变成可被 API 调用的正向迁移（语义改变），且批量单语句会拆成 N 次 CAS + 事件投递。改为 `test_status_write_boundary.py` 冻结存量 82 处 / 35 文件（`shipment_service` 9、`transfer_order_service` 8），只减不增；头部状态保持 `apply_state` / `advance_milestone` |
| CAP-18 汇总边界 | 「`rollup.sum_by_key` 接管全部 `SUM`」 | **只接管 Python 侧求和**。`shipment_service._refresh_schedule_delivery` 的 `SUM(qty)` 是附在 `UPDATE` 内的相关子查询，拆成「先读行再 Python 求和」会失去单语句原子性与租户谓词一致性，保留 SQL 并在此记录 |
| CAP-04 状态写入 | 「状态变更走 `apply_state`」 | `inventory_reservation.yaml` 未声明 `transitions`，`apply_state` 无从解析；为它补声明会把「核销 / 关闭 / 过期」暴露为 API 正向迁移（语义改变）。改为：状态仍由本服务专用方法写，`adjust_quantity` 只接受 `open / partially_fulfilled / fulfilled / closed` 四个派生值 |
| CAP-04 已关闭预留 | 未说明红冲场景 | 已关闭预留**允许数量修正**（红冲 / 迟到过账需要回退 `qty_fulfilled`），但状态固定 `closed`；传入其他状态报 `INV_RESERVATION_CLOSED`。依据 `test_reverse_restores_balance_and_keeps_done`（红冲后任务仍 done） |
| CAP-04 投影重建 | 「业务写路径不再调用 `rebuild_reserved_qty`」 | 解释为**外部调用方**不再直接调用；`qty_reserved` 投影仍由预留服务在自身事务内重算（与 `create/fulfill/release/close` 存量口径一致），避免引入第二套增量维护逻辑 |
| CAP-06 错误基类 | `DomainGuardError(Exception)` | 改为继承 `ValueError`：存量 5 个守卫错误本就是 `ValueError` 子类，改为 `Exception` 会让 `except ValueError` 失效（语义回退）。报价守卫原为 `Exception`，收敛后变为 `ValueError` 子类（能力增强，原用例全绿）。`status_code=422` 仅作声明属性——真实 HTTP 状态仍由拦截器转 `ValidationFailedError` 决定，存量响应码不变 |
| CAP-06 `rule` 缺省 | 骨架写 `rule=None`，未说缺省值 | `rule` 未显式传入时保留基类默认 `GUARD_VIOLATION`；显式传入仍覆盖（如 `PT_*` / `C-PC-*` / `SQ_ERR_*`），存量错误码不变 |
| CAP-06 调拨守卫错误类 | 清单列 `transfer_order_guard_service.py` | 该文件无独立 `*GuardError`，统一抛 `TransferOrderError`（定义在 `transfer_order_service.py`）。迁移该错误类而非新造第二套类型，类名与导出不变、仍为 `ValueError` |
| CAP-11 场景隔离 | 「把各守卫的类型默认值统一搬到 YAML `defaults:`」 | **按 `group` 分组**。合同来源默认值（`payment_term_id` 等）若挂到 `sales_order` / `purchase_order` 的通用 `defaults`，会经 `bo_api` 对全部写路径生效并改变既有行为。改为 `defaults[]` 增加可选 `group`：`apply_defaults(..., group=)` 只应用同组声明，空组 = 通用声明（存量 bo_api 调用零影响）；守卫经 `apply_grouped_defaults(object_type, data, ds, group, extra_context)` 取本场景结果，再用 `diff_defaults` 只回填新增/变更字段 |
| CAP-11 静态默认值 | 只支持 `from` 来源解析 | 增加 `value` 静态默认值键（仅 create 期、受 `only_if_empty` 约束；update 期无 `from` 的声明直接跳过）。用于 `status=draft` / `approval_status=not_required` / `revision_no=1` / 金额 `0` 等常量默认值，避免在守卫里手写赋值 |
| CAP-11 报价日期语义 | 与其它字段统一走 `only_if_empty: true` | 报价 `quote_date` 保留「始终归一化到当日」旧语义：声明 `only_if_empty: false`，使 create 期即使前端传了旧日期也被覆写。其余字段坚持「空值才填」，避免覆盖用户输入 |
| CAP-11 报价值推导 | 守卫内保留 `ITEM_TYPE_LINE_CODES` 映射 | 映射表收敛为 `default_resolvers.ITEM_TYPE_LINE_CODES` 单一真源；守卫 `resolve_line_type` 变薄包装（注入 `_quote` 上下文后调 `resolve_quotation_line_type`），删除守卫本地副本 |
| CAP-11 阶梯价边界 | 「采购合同行默认值全部声明化」 | **阶梯价计算保留在守卫**（`tier_unit_price` + 已消耗量累计属定价算法，不是类型默认值）。只把「字段拷贝」部分声明化：声明 `price_source` 等字段，守卫把算好的 `_tier_price` 经 `extra_context` 传入，声明侧在 `unit_price` 为空时写入并标 `price_source='rate_table'`；手工价标记逻辑保持守卫内 |
| CAP-11 控制参数兜底 | 只按 `document_type_id` / `org_id` 匹配 | `_control_defaults` 维度补 `line_type_id`：行级控制参数（如按行类型区分的默认值）需要该维度才能命中，缺省会退化为仅抬头维度匹配 |
| CAP-12 修订能力 | 清单称 `sales_quotation_conversion_service.py:272/591/755` 自建 revise、`engineering_change_service.py:705/719/735` 第二套 | **核实后不实施（不存在第二套实现）**。① `revision_service` 是「版本历史」引擎（`record`/`diff`/`apply`/`update_with_revision`），模块约束明文「不写目标对象表」；报价 `revise` 是「复制单据生成新草稿 + 旧单置 revised」的业务动作，两者语义不同，把复制逻辑搬进 `revision_service` 会破坏其写边界。② `engineering_change_service.py:705/719/735` 实为 `submit`/`approve`/`reject` 状态迁移，其 `revision` 指 `item_structures.revision`（BOM 结构版本），与文档版本号无关。③ 全仓检索 `def revise|_copy_document|revised_from_id`：单据复制仅 `sales_quotation_conversion_service._copy_document` 一处，无重复实现。保留现状，避免为单一调用方制造抽象 |

### 12.4 实施前必须核对（禁止凭印象）

| # | 待核对项 | 为何必须先查 | 归属 |
|---|---|---|---|
| 1 | CAP-02 `seq` 起点（CI `_build_periods` 是 0 还是 1） | 影响 `plan_periods` 返回值契约，改错会破坏账单计划幂等键 | 批次 A |
| 2 | `demand_entry_service.py:119` / `wave_template_service.py:125` 是否**已有** number_sequence 规则 | 有规则 → 直接换门面；无规则 → 只能回落 + WARNING，不能强造序列 | 批次 A |
| 3 | golden 采样是否覆盖「含税倒算」与「多币种精度」两类 | 只采样正向场景会漏掉 CI 的 inclusive 分支 | 批次 A |
| 4 | `transition_engine` 是否真有 0 服务引用（§6 表述） | 若仍有引用，CAP-05 收口范围需扩大 | 批次 B |

**核对结论（2026-11-29，U-A0 完成）**

1. CAP-02 `seq` 起点 = 1（CI / VI 生成期次时 `schedule_no = index + 1`），`plan_periods` 按此契约返回。
2. 取号声明核对：`shipment.yaml` 有 `numbering`（`scope_bo: delivery` + `fallback_sequence_code: DLV`，T7 已走门面）；`work_order` / `service_request` / `requisition` / `wave` / `wave_template` 的 schema **均未声明** `numbering` → U-A4 只能「保留原格式 + WARNING」，不得强造序列。
3. golden 已覆盖含税倒算（VI `price_includes_tax` 用例）与多币种精度（`test_customer_invoice_amount_precision.py` JPY 0 位 / CNY 2 位）。
4. `transition_engine` 在 `meta/services` 下 0 引用（Grep 无匹配），CAP-05 收口范围不变。

---

## 13. 按文件归并的实施单元（多会话安全）

§9 按批次排序，但同一文件常被多个 CAP 触碰，两个会话并行会互相覆盖。实施时**以文件为单位归并提交**，同一文件同一时间只允许一个会话修改。

### 13.1 文件冲突矩阵

| 文件 | 涉及 CAP | 归并单元 | 须在同一提交内完成 |
|---|---|---|---|
| `work_order_service.py` | 03 / 08 / 21 / 22 | U-B1、U-A2、U-E1 | 08 与 03 触及不同方法，可拆两次提交但需同一会话串行 |
| `vendor_invoice_match_service.py` | 02 / 13 / 14 | U-A1、U-D1、U-D2 | 02 先做（纯拆分），13/14 后做 |
| `shipment_service.py` | 05 / 18 | U-B3 | 一次改造，避免两次触碰同一函数 |
| `transfer_order_service.py` | 05 / 18 | U-B4 | 同上 |
| `sales_quotation_conversion_service.py` | 10 / 12 | U-C4 | 12 先做（改动小），10 后做 |
| `document_approval_service.py` | 07 / 26 | U-C2、U-F | 07 属本轮；26 属批次 F，不并行 |
| `customer_invoice/billing_mixin.py` | 02 | U-A1 | 与 VI 侧同批 |

### 13.2 原子单元清单（A~C 批）

每单元独立可提交、独立可回滚，验证命令统一为 `python d:\filework\test.py --file <测试路径>`。

| 单元 | 产出 | 迁移点 | 验证 | 回滚点 |
|---|---|---|---|---|
| U-A1 | `core/amount_kernel.py` + `core/schedule_generator.py` | 无（先建库 + golden） | `test_amount_kernel_golden.py`、`test_schedule_generator.py` | 删新文件 |
| U-A2 | 切 SO / CI / VI 金额与分期调用 | `sales_order_amount_service`、`customer_invoice/amount_mixin`、`vendor_invoice_amount_service`、`customer_invoice/billing_mixin`、`vendor_invoice_match_service:1137-1195` | 三侧原用例 + golden | revert 单文件即回到旧实现 |
| U-A3 | `core/currency_convert.py` + 定价路径 | `pricing_determination_service.py:259-318` | `test_currency_convert.py` + 定价 golden | revert |
| U-A4 | 取号 4 处换门面 | `work_order_service:2653`、`shipment_service:1361`、`demand_entry_service:119`、`wave_template_service:125` | 单号格式断言 + `test_numbering_boundary.py` | 逐处 revert（4 处互不依赖） |
| U-A5 | `test_numbering_boundary.py` 骨架先落 | — | 架构测试 self-test | 删测试 |
| U-B1 | `core/optimistic_update.py` + 领料复用 | `work_order_service:1039` 改调内核（行为不变） | `test_optimistic_update.py` | revert |
| U-B2 | `core/rollup.py` 汇总内核 | 无（先建库 + 单测） | `test_rollup.py` | 删新文件 |
| U-B3 | `shipment_service` 状态 + 行号 + 汇总 | 同文件 5+2 处；汇总改调 `rollup`（发运分组），状态裸写进边界白名单 | `test_shipment_service.py`、`test_status_write_boundary.py` | revert 单文件 |
| U-B4 | `transfer_order_service` 状态 + 行号 + 汇总 | 同文件 5+3 处；汇总改调 `rollup`（`close` / `_header_fulfillment`），状态裸写进边界白名单 | `test_transfer_order_service.py`、`test_status_write_boundary.py` | revert 单文件 |
| U-B5 | `InventoryReservationService.adjust_quantity` + `work_execution_service._refresh_reservation` | 预留数量唯一外部写口（CAP-03 CAS + 投影重建）；`work_execution_service:2131` 改调 service，删本地 `ds.update` + `rebuild_reserved_qty` | `test_reservation_single_writer.py`、预留 / 作业执行 / 波次分配原用例 | revert 两个文件 |
| U-C1 | `core/service_guard_base.py` 基类 + 第一批 7 个守卫迁移 | 6 个具名错误类改继承 `DomainGuardError`；`TransferOrderError` 同步；7 个守卫服务继承 `ServiceGuard`（`object_type` / `error_class`） | `test_service_guard_base.py` + 7 个守卫原用例 | 删新文件、revert 单守卫即回退 |
| U-C2 | `core/approval_flow.py` + 6 类撤回注册 | 5 个 `*_actions.py` / `transfer_order_service:228,287` | `test_approval_flow.py` | 未注册类型仍 fail-closed，可逐类回退 |
| U-C3 | `default_resolvers` 分组默认值 + 6 份 YAML 声明 | `defaults_resolver.py`（`group` / `value` / `line_type_id` 维度）、`declaration_schema.py`（defaults 白名单）、`default_resolvers.py`（`apply_grouped_defaults` / `diff_defaults` + 7 类解析器）、报价/销售合同/采购合同/销售订单 4 个守卫改调；6 份 YAML 增 `defaults:` 声明 | `test_defaults_resolver.py`、4 个守卫用例、`test_sales_order_defaults.py`、`test_declaration_consumers.py`、`test_declaration_gate*.py` → 650 passed | 6358eb3c；不一致项见 §12.3 CAP-11 行 |
| U-C4 | `revision_service` 复用 | `sales_quotation_conversion_service:272/591/755`、`engineering_change_service:705-735` | 报价修订 / ECN / 版本服务用例 → 59 passed；结论：无第二套实现，不改造（§12.3 CAP-12 行） | 未提交（无代码变更） |

### 13.3 顺序约束

1. U-A1 是 U-A2 的硬前置；U-A3/U-A4/U-A5 与 U-A1 无依赖，可并行。
2. U-B1 依赖 U-A1（复用 `optimistic_update` 的舍入无关，但同批建库）→ 实际只需 U-B1 自身完成即可。
3. U-C2 依赖 U-B3/U-B4 的状态收口完成，否则撤回后的状态回写仍走裸写。
4. 每个单元提交信息带 `[cap-batch-X][unit-U-XX]`，并在 §15 追加记录。

---

## 14. 过渡期策略与完成判定

### 14.1 影子模式（仅用于有存量金额/单号风险的单元）

适用：U-A2（金额/分期）、U-A4（取号）。步骤：

1. 新内核与旧实现**并行计算**，断言结果相等，不相等则写 WARNING 日志（不阻断）
2. 观察期（至少一个完整回归轮次）内差异为 0 → 切主路径，旧实现改为委托或删除
3. 任何非零差异必须归因并记录在 §12.2 规则 6 下，不得直接放宽断言

不适用：U-A3（缺汇率本就应 fail-closed）、U-B1（CAS 行为等价）、U-C2（新增能力无存量）。

### 14.2 门禁

| 时机 | 命令 | 通过标准 |
|---|---|---|
| 单元提交前 | `python d:\filework\test.py --file <本单元测试>` | 全绿 |
| 涉及 schema/元数据 | `sync_schema --generate` → `--check` | 零漂移 |
| 批次结束 | `python d:\filework\test.py --failed` | 串行全绿（`--all` 有并发假失败） |
| 架构测试变更 | 对应 `test_*_boundary.py` | 反例必被拦截 |

### 14.3 完成定义（DoD）

一个 CAP 只有同时满足以下 3 条才算完成，否则只能标「已实现未收口」：

1. **调用方收敛**：旧实现已删除，或已进入白名单且白名单条目数未增加
2. **守卫生效**：对应的架构测试或错误码断言能在 CI 拦截回归
3. **记录留痕**：§15 追加一行（单元 / 提交 hash / 验证命令 / 差异数）

### 14.4 回滚粒度

- 单元级：`git revert <unit-hash>`，不涉及数据迁移
- 批次 F（CAP-24~27）例外：含新表，回滚需同时下线 DDL，另立迁移脚本，不在本规范处理

---

## 15. 执行记录

| 日期 | 单元 | 提交 | 验证 | 差异/备注 |
|---|---|---|---|---|
| 2026-11-29 | U-A0 | 6358eb3c | Grep / schema 核对 | 四项核对结论见 §12.4 |
| 2026-11-29 | U-A1 | 6358eb3c | `test_amount_kernel_golden.py`、`test_schedule_generator.py` → 53 + 19 passed | 0；`plan_periods` 保留存量尾差归末期（§12.3） |
| 2026-11-29 | U-A2 | 6358eb3c | SO/CI/VI 7 个用例文件 → 126 passed | 0；CI `_rebuild_net` 与 SO 内核在半分边界的已知差异仅存于不可精确表示组合，golden 未采样 |
| 2026-11-29 | U-A3 | 6358eb3c | `test_currency_convert.py` + 比价/定价用例 → 56 passed | 0；`supplier_compare._fx_rate` 委托 `resolve_rate`，缺汇率仍返回 None |
| 2026-11-29 | U-A4 | 6358eb3c | `test_numbering_boundary.py` + work_order / shipment / demand / wave 用例 → 138 passed | 0；门面新增 `allocate_or_fallback`（未声明 numbering → 旧格式 + WARNING 一次）；wave 秒级时间戳改当日流水 |
| 2026-11-29 | U-A5 | 6358eb3c | `test_numbering_boundary.py` → 3 passed | 0；`number_sequences` 直连白名单 3 真源 + 6 存量豁免（只减不增） |
| 2026-11-29 | U-B1 | 6358eb3c | `test_optimistic_update.py` + work_order 用例 → 64 passed | 0；领料改调内核，异常类型 / trace / 错误码不变 |
| 2026-11-29 | U-B2 | 6358eb3c | `test_rollup.py` → 8 passed | 0；`sum_by_key` / `sum_values`，空值与空串按 0，非法字面量抛 `ValueError` |
| 2026-11-29 | U-B3 | 6358eb3c | `test_shipment_service.py` + `test_status_write_boundary.py` → 全绿 | 0；发运分组改调 `rollup`，SQL 子查询汇总保留（§12.3）；9 处状态裸写进白名单 |
| 2026-11-29 | U-B4 | 6358eb3c | `test_transfer_order_service.py` + `test_status_write_boundary.py` → 全绿 | 0；`close` / `_header_fulfillment` 改调 `rollup`；8 处状态裸写进白名单 |
| 2026-11-29 | U-B5 | 6358eb3c | `test_reservation_single_writer.py` + 预留 / 作业执行 / 波次分配用例 → 175 passed | 0；`adjust_quantity` 为唯一外部数量写口（CAS，冲突抛 `OptimisticUpdateConflict`）；已关闭预留允许数量修正但状态固定 closed（§12.3） |
| 2026-11-29 | U-C1 | 6358eb3c | `test_service_guard_base.py`（18 passed）+ 7 个守卫 / 调拨 / 客发票用例 → 352 passed | 0；新增 `DomainGuardError(ValueError)` + `ServiceGuard`（`_one/_all/_execute/_load_type/fail`）；6 个具名错误类去重 `__init__`，7 个守卫服务继承基类；`TransferOrderError` 一并收敛（§12.3） |
| 2026-11-29 | U-C2 | 6358eb3c | `test_approval_flow.py` + `test_document_approval.py` → 47 passed | 0；新增 `core/approval_flow.py`（注册表 + 6 类单据撤回），未注册类型 fail-closed |
| 2026-11-29 | U-C3 | 6358eb3c | `test_defaults_resolver.py` + 报价/销售合同/采购合同/销售订单守卫 + `test_sales_order_defaults.py` + `test_declaration_consumers.py` → 261 passed；声明门禁 + 报价/采购 schema + 报价转换/定价 → 389 passed | 0；`defaults[]` 新增 `group` / `value`，`_control_defaults` 补 `line_type_id` 维度；4 个守卫改调 `apply_grouped_defaults` + `diff_defaults`；6 份 YAML 增分组声明（§12.3 CAP-11 行） |
| 2026-11-29 | U-C4 | 6358eb3c | `test_engineering_change.py` + `test_sales_quotation_conversion.py` + `test_revision_service.py` → 59 passed | 0；核实结论：`revision_service` 为版本历史引擎、报价 revise 为单据复制、ECN revision 为 BOM 结构版本，三者语义不同且无重复实现，不做为单一调用方制造抽象（§12.3 CAP-12 行） |
| 2026-11-29 | U-D2 | 6358eb3c | 无需跑测试（纯 docstring） | 0；`DataSource.transaction()` 补 `[CAP-17]` 段：嵌套=加入外层、不自动建 savepoint、局部回滚须显式 `set_savepoint/rollback_to`、禁止吞异常后继续写库（方案 A，§17.1） |
| 2026-11-29 | U-D1 | 6358eb3c | 185 passed（原语/`lookup_resolver`/采购/委外/定价服务）+ 116 passed（定价链/客户组/条件守卫/报价/订单/发票/API）；2 项失败为既有 `generated_schema.sql` CHECK 约束拦截「非法 element_type」用例，与本次改动无关 | `meta/core/rate_record_match.py`：`in_window`（上界开/闭切换）/ `keys_match`（命中维度数，支持空值跳过与自定义比较器）/ `order_key`（score→priority→-valid_from→id，`valid_from` 仅作 tie-break）/ `select_band`（区间开闭可选）/ `is_blank`；改调 `lookup_resolver`（`_matches`/`_sort_key`/`scale` 档位）、`purchase_pricing_service`（有效期 + 档位过滤，删除 `_band_covers`）、`subcontract_pricing_service`（`_in_window` 含上界 / `_match` / 排序）；三套编排与阶梯口径**原样保留** |
| 2026-11-29 | U-D3 | 6358eb3c | 三个服务文件 → 57 passed（领料 / 结算匹配 / 盘点） | 领料 `create_from_allocation`、结算 `generate`、盘点 `post` 三个写入口接入 `build_key` + `run_idempotent`；**取号必须在事务外**（`NumberSequenceEngine` 硬约束）故拆「准备（校验+取号）→ 写入（幂等事务）」两段式；串行重放仍由业务检查兜底（分配已建单 / 同期间已存在含红冲拒绝 / 盘点状态闸门 FR-007），幂等键只兜并发双建。**偏差**：原计划「库存调整 create」在服务层无入口（手工调账单走通用 `ManageService.create`），改取系统内唯一生成调账单的 `InventoryCountService.post`，键 `inventory_adjustment:<count_id>`。`MemDataSource` 补 `table_exists`（对齐真实 `DataSource` 契约，供幂等表惰性创建） |
| 2026-11-29 | U-D4 | 6358eb3c | 8 文件 → 215 passed（含 10 条新原语单测） | 抽 `meta/core/billing_readiness.py`：`check / state_check / positive_check / quantity_check / evaluate / first` 纯函数，统一输出「可开票 + 不满足原因列表」。改调点：`guard_mixin`（行数量、期次金额、来源余量、发货状态、开票路径）、`lookup_mixin`（计划期次/订单状态）、`input_mixin`（订单行数量）、`schedule_mixin`（期次累计金额 ×2）、采购 `_check_open_qty`（容差上界）。错误码/消息/字段原样保留；`quantity_check` 内部统一 Decimal，避免浮点边界误判 |
| 2026-11-29 | U-D5 | 6358eb3c | 15 文件 → 296 passed（含 9 条新原语单测） | 先出 §16.6 锚点差异表：**锚点不合并**，只抽 `meta/core/line_matcher.py` 的 `available / distribute`。改调点：采购 `_open_qty_from_view`（负值归零）、`_red_ink_against_original`（FIFO 分摊）；销售 `_available_shipment_qty` / `_available_order_qty` / `_received_qty_available`（余量）、退货贷项 `distribute`（FIFO + 缺口）。容差键与超量错误码留在编排层 |
| 2026-11-29 | U-D6 | 6358eb3c | 逆向平台 5 文件 → 75 passed | CAP-15 代码已存在（`PRIMITIVES` 27 项 / `DOC_CREATORS` 5 项），**只补测试**：新增注册表完整性 3 条用例（5 个红字创建器在册且可调用、`get_doc_creator` / `get_primitive` 未注册返回 None、注册项均可解析）。YAML 声明→注册表解析已由 `test_doc_effect_declarations.py` 覆盖，未重复造测试。CAP-10 只出清单（§16.7），不动代码 |
| 2026-11-29 | U-E1 | bc0387bc | `test_batch_runner.py`（10 passed）+ 采购履约 → 34 passed；销售履约 / Owner 转移 / 工单 → 219 passed | 新增 `meta/core/batch_runner.py`：`iter_batches`（稳定顺序分页，空页止）/ `run_batched`（逐项成败聚合）/ `normalize_batch_size` / `BatchItemError`。改调：销售履约 `recompute_all` + `check_drift`、采购履约 `recompute_all`、Owner `bulk_transfer`。**偏差**：规范列的 `sales_quotation_guard_service.py:584` 实为行过滤条件（非批量循环），未改；`check_drift` 为同文件同构循环，一并收口 |
| 2026-11-29 | U-E2 | bc0387bc | `test_upsert_children.py`（9 passed）+ 工单 5 文件 → 107 passed；风格/状态边界 → 9 passed | 新增 `meta/core/upsert_children.py`：按 `(parent, key)` 差异更新（insert/update/unchanged/delete，`immutable_fields` 默认 `created_at`）。改调工单 `expand_components`：不再 `DELETE` 全表重建，保留组件主键与已累积 `qty_issued` / 领料成本（**原实现会冲掉执行数据，属真实缺陷**）。**偏差**：规范列的 `handling_unit_service.py:616/786/1139/1143` 均为按 id 的单行删除，不是全删重建，未改 |
| 2026-11-29 | U-E3 | bc0387bc | `test_change_event_emitter.py`（2 passed）+ 工单 / 履约 / 运输 → 全绿 | 新增 `meta/core/change_event_emitter.py`（请求装配 + fail-open，日志标签沿用 `[object_type]`）；工单 / 履约单 `_append_change_event` 两份同构实现改调。`_trace_error` 合并进 `meta/core/rule_trace.py::trace_error`（`object_id_key` 支持预约单从 details 取 id），运输预约 / 执行两处改调。**偏差**：`_trace_error` 归入既有 trace 模块而非事件发射器（职责不同，避免 core 内混层） |
| 2026-11-29 | U-E4 | bc0387bc | `test_settlement_summary.py`（4 passed）+ 寄售结算 / 耗用 / 客户寄售 → 112 passed | 新增 `meta/core/settlement_summary.py::build_summary`（固定键序 id/单号/status/数值字段/idempotent[/line_count/lines]）。改调寄售结算、寄售耗用、**客户寄售耗用（规范未列的第 3 处同构实现）** 的 `_summary`。**偏差**：`vendor_invoice_charge_allocation_service._plan` 为单一调用方，按 U-C4 结论不抽公共抽象；数值转换器由调用方注入以保留各服务 `None` / `0.0` 语义 |

---

## 16. 批次 D 评审材料（2026-11-29，确认后实施）

> 目的：批次 D 规范要求「逐条独立评审后实施」。本节只做事实核查、差异表与方案建议，**不含代码改动**。
> 已核对文件与行号截至 2026-11-29 当前工作区。

### 16.1 事实核查（与规范描述的偏差）

| CAP | 规范描述 | 当前代码事实 | 评审结论 |
|---|---|---|---|
| CAP-09 | 三套取价（sales / purchase / subcontract）差异对齐 | 与描述一致：`pricing_service.PricingService.price_line`（:392）、`purchase_pricing_service.PurchasePricingService`（:171/268/291/335/459）、`subcontract_pricing_service.SubcontractPricingService.resolve`（:94） | 差异表见 §16.2；建议**只抽共享匹配原语**，不做三合一 |
| CAP-10 | 报价→订单、申请→PO 两套转换收为 `doc_flow_conversion` | 两条链路**已各自独立成模块**：`sales_quotation_conversion_service.py`、`requisition_po_conversion.py`（`RequisitionToPoService.convert`）。二者共用单号引擎与 doc_flow 边，但业务骨架不同（前者含改价/修订刷新，后者含分配量与余量） | 不建议物理合并；仅做重复小助手清单（P2，最后做） |
| CAP-13 | `vendor_invoice_match_service.py` 自建 `MatchingEngine` | 无独立 `MatchingEngine` 类；匹配在 `VendorInvoiceMatchService.match`（:859）+ `_open_qty`/`_anchor_targets`/`_allowed_bounds`；销售侧在 `customer_invoice/{lookup,consumption}_mixin` | 可抽 `line_matcher`，但两侧锚点语义差异大，须先出锚点差异表 |
| CAP-14 | `billing_readiness.evaluate` 独立函数 | 不存在；销售侧在 `customer_invoice/billing_mixin`（`recompute_order_billing` :207 等），采购侧混在 `VendorInvoiceMatchService` 参数解析 | 可抽纯函数，改调点明确，风险低 |
| CAP-15 | 五个 `*_red_letter` 的 `if` 分派改注册表 | **已完成**：`meta/core/reversal_primitives.py` 已有 `PRIMITIVES`（:656-667）与 `DOC_CREATORS`（:738-744），五个红字创建器均为注册项，无 `if` 分派 | **无需改造**（只补测试覆盖即可） |
| CAP-16 | 幂等接入 3 个服务写入口 | `meta/core/idempotency.build_key` 与 `task_idempotency.run_idempotent` 已存在，当前仅 core 层（`bo_action_executor` / `decision_effect` / `task_withdraw`）使用，服务层引用为 0 | 需接入：领料 `create`、库存调整 `create`、结算生成 |
| CAP-17 | 嵌套事务 savepoint vs 禁止嵌套，须评审时定 | `DataSource.transaction()` 嵌套时**直接加入外层**（深度计数，无自动 savepoint）；`set_savepoint`/`rollback_to` 三适配器已实现且有测试，生产无调用；全仓 `with *.transaction()` 调用点 **199 处** | 建议方案 A（保持现状 + 显式 savepoint），见 §16.3 |

### 16.2 CAP-09 三套取价差异表

| 维度 | 销售 `PricingService.price_line` | 采购 `PurchasePricingService.price_line` | 委外 `SubcontractPricingService.resolve` |
|---|---|---|---|
| 定位 | 通用定价内核（过程 + 算子 + 可选落库） | 采购来源优先链编排 | 委外加工费单值匹配 |
| 数据源 | `calc_procedures` / `rate_tables` / `rate_records`（经 `lookup_resolver`） | `purchase_price_agreements`（本地/全局）→ 报价单 → 价目表 → 最近 PO | `rate_records` join `rate_types`（code=`processing` / `rework`） |
| 匹配语义 | 查找序列槽位 + 消解范式 `precedence` / `best`（权重不归一则报错） | 维度等值 + `priority` + 来源优先级 | `keys` 等值，命中维度数打分 → `priority` → `id` 倒序 |
| 有效期 | `valid_on`，含下不含上 | `valid_from` / `valid_to` 过滤 | `_in_window(row, day)` |
| 阶梯 | `scale` 带，按 `base` 定档（`resolve_scale`） | `qty_from` / `qty_to` + 控制参数 `price_break_cumulative`（本次 vs 累计）；多档同时命中且参数缺失 → 报错 | **无阶梯** |
| 币种 | 价目表币种 + 换算 | 来源单据币种参与 | **只返回 `currency`，不换算** |
| 输出 | `net_amount` / `subtotals` / `step_results` / `traces` / `result_id` | `unit_price` / `price_source` / `matched_source` / trace | `unit_price` / `rate_record_id` / `currency` / `matched` |
| 未命中 | 抛 `PricingError` / `ResolutionError` | 逐源回落，最终返回 `None` | 返回 `matched=False`（返工价回落 0） |
| 落库 | `persist=True` 写 `calc_results` | 不落库（守卫写订单行字段） | 不落库 |

**重复点**（可抽共享原语的只有这些）：
1. `rate_records` 等值与有效期过滤：`lookup_resolver`、`purchase_pricing_service._filter_by_band` + `_pick_from_table`、`subcontract_pricing_service._match` + `_in_window` 各写一遍。
2. 排序口径（`priority` 升序 / `id` 倒序）在三处重复。
3. 阶梯定档仅采购有独立实现（`_filter_by_band`），销售走另一套 `scale` 语义，**不能合并**。

**建议方案（U-D1）**：新增 `meta/core/rate_record_match.py`，只提供纯函数：
`in_window(record, on_date)` / `keys_match(keys, dims) -> Optional[int]` / `order_key(score, priority, id)` / `select_band(records, qty, cumulative=False, trace=None)`。
三处改为调用；**编排层（来源优先级、维度、落库、报错语义）保持各自实现**。新增 `meta/tests/unit/test_rate_record_match.py`，三套原用例零回归。
预期收益：消除 3 份匹配/排序实现，且不改任何对外语义。风险：中低（纯函数替换，可用现有用例兜底）。

### 16.3 CAP-17 决策建议

**现状**：`DataSource.transaction()` 在 `self._in_transaction` 为真时直接返回（加入外层），不创建 savepoint；`set_savepoint` / `rollback_to` 在 SQLite / MySQL / PG 适配器均已实现并有测试，但生产代码 0 调用。全仓 `with *.transaction()` 共 199 处。

| 方案 | 内容 | 风险 | 结论 |
|---|---|---|---|
| **A（推荐）** | 保持「嵌套加入外层」；需要局部回滚时**显式** `set_savepoint / rollback_to`；补一条风格约束：`with transaction()` 内禁止 `try/except` 吞异常后继续写 | 低：语义不变，仅文档化 | 推荐 |
| B | 嵌套自动建 `SAVEPOINT` | 高：① 199 个调用点回滚语义从「整单回滚」变「局部回滚」；② MySQL DDL 隐式提交会使 savepoint 失效；③ 部分失败可能留下半成品 | 不推荐 |

**A 的落地（U-D2，仅文档/注释，不改行为）**：

> 已确认采用方案 A（2026-11-29）。`DataSource.transaction()` docstring 已补充「嵌套加入外层、不自动建 savepoint、局部回滚用显式 savepoint」与 code review 约束。
1. `DataSource.transaction()` docstring 写明「嵌套加入外层；局部回滚请显式 savepoint」。
2. `set_savepoint` / `rollback_to` 补一句使用示例（现有实现已带说明，只补指路）。
3. 不做 lint 规则（`try/except` 形态无法静态准确判定），改为 code review checklist。

### 16.4 批次 D 拆分与顺序建议

| 单元 | 内容 | 依赖 | 验收 | 风险 |
|---|---|---|---|---|
| U-D1 | CAP-09 抽 `rate_record_match` + 三处改调 | 无 | 采购/委外/定价三组用例 + 新原语单测 | 中低 |
| U-D2 | CAP-17 决策 A 落地（注释/文档） | 无 | 文档审阅；`test_transaction_basic.py` 全绿 | 极低 |
| U-D3 | CAP-16 幂等接入 3 个写入口 | U-D2（避免嵌套事务歧义） | 领料/调账/结算生成幂等用例（同键重放返回首次结果） | 中 |
| U-D4 | CAP-14 `billing_readiness.evaluate` 纯函数 | 无 | 客户发票 billing 用例 + 采购发票参数用例 | 中低 |
| U-D5 | CAP-13 抽 `line_matcher` | U-D4（共用金额/容差口径） | 锚点差异表 + 采购/销售匹配用例 | 中高 |
| U-D6 | CAP-15 注册表测试补齐 + CAP-10 重复助手清单 | 无 | CAP-15 逆向平台用例全绿；CAP-10 只出清单不动代码 | 低 |

建议顺序：U-D2 → U-D1 → U-D3 → U-D4 → U-D5 → U-D6。

### 16.5 待确认决策

> 决策状态（2026-11-29 更新，依据 §17 头部产品对标）：
> - ✅ CAP-17：采用方案 A（嵌套加入外层 + 显式 savepoint），已落地 docstring（U-D2）。
> - ✅ 批次 D 顺序：按 §16.4 推进（U-D2 → U-D1 → U-D3 → U-D4 → U-D5）。
> - ✅ CAP-09：采用「只抽匹配原语、保留三套编排」，已落地 U-D1（`meta/core/rate_record_match.py`）。
> - ✅ CAP-16：三入口（领料 / 结算生成 / 盘点过账）已接入 U-D3，键 = `build_key(服务名, 服务端派生主体)`，串行重放交业务检查、账本只兜并发；偏差与两段式说明见 §15 U-D3 行。
> - ✅ CAP-14：已落地 U-D4（`meta/core/billing_readiness.py`），销售/采购两侧共 9 个判定点改调同一原语。
> - ✅ CAP-13：已落地 U-D5（`meta/core/line_matcher.py`），锚点差异见 §16.6，只统一余量/分摊/缺口，不合并两套编排。
> - ✅ CAP-15：注册表代码已存在（`PRIMITIVES` 27 项 / `DOC_CREATORS` 5 项 / 两个 `get_*` 未注册返回 None），U-D6 只补测试，不改实现。
> - ✅ CAP-10：**不做物理合并**（两个转换服务同构助手差异属编排差异），只出清单，见 §16.7；第二阶段再评估声明式字段映射。
>
> 批次 E 决策（2026-11-29 实施，U-E1~U-E4）：
> - ✅ CAP-20：只收口真实的批量语义（分页扫描 / 逐项成败聚合），不为行过滤等非批量循环套壳；运维巡检入口与业务批量入口共用同一原语。
> - ✅ CAP-21：只对真正的「全删重建」做差异更新（工单组件）；按 id 的单行删除不属于该模式，不改造。差异更新以稳定业务键 `structure_line_id` 匹配，保留子行主键与执行数据。
> - ✅ CAP-22：`_append_change_event` 归 `core/change_event_emitter.py`；`_trace_error` 归既有 `core/rule_trace.py`（轨迹与事件是两类设施，不混层）。
> - ✅ CAP-23：只合并 3 处逐字同构的 `_summary` 装配；`_plan` 为单一调用方，不做公共抽象（与 U-C4 口径一致）。
> - ✅ 批次 E 门禁（2026-11-29）：`test.py --failed` 串行重跑上一轮遗留 1 个用例（P=1 / F=0 / E=0，exit 0），状态机回到 passed；单元回归合计 262 passed 见 §15 U-E1~U-E4。DoD 第 2 条（守卫生效）**未新增架构测试**：CAP-20/21/23 属调用方收敛、无「旧写法必须消失」的稳定扫描特征，暂以单测锁定语义；是否补「批量循环 / 全删重建」边界扫描待 PM 决定。

1. CAP-09：是否按 §16.2「只抽匹配原语、保留三套编排」实施？
2. CAP-17：是否采用方案 A（保持嵌套加入外层 + 显式 savepoint）？
3. 批次 D 是否按 §16.4 顺序推进（U-D2 → U-D1 → U-D3 → U-D4 → U-D5）？

### 16.6 CAP-13 锚点差异表（U-D5 先行产物）

> 结论：**锚点不合并**（采购三单匹配与销售开票的锚点/容差语义不同），
> 只合并三者中的纯算术：余量、FIFO 分摊、缺口归零（`meta/core/line_matcher.py`）。
> 容差键（basis / direction / percent）继续留在各服务编排层。

| 维度 | 采购三单匹配（`vendor_invoice_match_service`） | 销售开票（`customer_invoice`） | 原语处理 |
|---|---|---|---|
| 锚点 | PO 行 / PO 期次 / 收货行 / 期次（`ANCHOR_SPECS` 4 类） | 发货行 / 订单行 / 开票计划期次 / 内部 SO 收货量 | 不统一锚点类型，只统一余量与分摊算法 |
| 余量来源 | v405 台账视图 `open_qty`（视图缺失硬错，不回落旧公式） | 行上 `qty - billed_qty`；内部 SO arrival 用 posted 收货量 − 已开票量 | `available(open, consumed, floor_zero)` |
| 累计已用 | 视图内已扣匹配边 | `billed_qty` / `billed_amount` / `_invoiced_qty_for_order_line` | 同上，consumed 由调用方提供 |
| 容差 | `_allowed_bounds`：basis（percent/abs）× direction（up/down）× 数量/金额双键 | 固定 `EPSILON=0.0001` 尾差；期次金额另有 `PERCENT_TAIL_TOLERANCE` | 容差键留在编排层，原语只收 `tolerance` / `epsilon` 数值 |
| 超量处理 | 容差内 → exception；超容差 → `VI_QTY_EXCEEDED`；override 显式放行 | 直接拒绝（`INVOICE_QTY_EXCEEDED` / `INVOICE_PLAN_EXCEEDED`） | `billing_readiness.quantity_check`（U-D4）/ `distribute` 的 shortage |
| 分摊写边 | 红字冲减按 `EDGE_RULE_IDS` + FIFO，缺口显式拒绝 | 退货贷项按原票行 FIFO 生成贷项行，缺口 `INVOICE_CREDIT_EXCEEDED` | `distribute(required, anchors, epsilon)` |

### 16.7 CAP-10 重复助手清单（U-D6 产物，只登记不合并）

> 范围：`sales_quotation_conversion_service.py`（报价→SO）与 `requisition_po_conversion.py`（申请→PO）。
> 结论：**本阶段不合并**。前两项结构同构（可低风险抽纯函数），后两项差异属业务编排（保留）。
> 原调研假设的「doc_flow 边写入重复」经核查**不成立**：报价侧只回填 `quote_line_id` 外键，
> 仅申请侧调用 `attach_edge` 写边，属不对称实现而非重复。

| # | 助手 | 报价→SO | 申请→PO | 差异 | 处置 |
|---|---|---|---|---|---|
| 1 | 取号包装 | `_allocate_no`（L702-708） | `_allocate_order_no`（L289-301） | 仅 BO 名 / 日期字段名不同；同一条「必须在事务外取号」约束 | 可抽 `core` 纯包装（传 bo + 日期字段），后续随 CAP-08 一并收敛 |
| 2 | 新建结果 id 提取 | `_created_id`（L710-717） | `_created_id`（L421-427） | 仅异常类 / 错误码不同 | 可抽纯函数返回 `Optional[id]`，异常映射留调用方 |
| 3 | 源行累计已用量 | `_assert_qty_control`（L395-422，容差% 上限，超限抛错） | `_remaining_qty`（L259-265，剩余可分配量，返回值） | 语义不同：上限校验 vs 余量查询 | 保留；若后续收敛也只共享「按源行 SUM 消费台账」查询，阈值/错误口径不外移 |
| 4 | 行类型 code→id 解析 | `_order_line_type_map`（L498-509） | `_line_type_ids`（L267-278） | 来源 BO 与映射键不同（line_category vs line_type） | 保留，避免为 2 处调用制造抽象 |
| 5 | `_today()` | L67-68 | L430-432 | 完全相同 | 可并入既有时间工具模块，收益极小，暂不动 |

---

## 17. 头部产品对标（2026-11-29 二次研究）

> 目的：用 SAP / Oracle / 金蝶 / 用友 / Salesforce / Stripe 的公开设计，校验 §16 的收敛结论。
> 本节只做对标与修正建议，不产生代码改动。

### 17.1 对标结论总表

| CAP | 头部产品做法 | 与 §16 结论的关系 |
|---|---|---|
| CAP-09 定价 | SAP「条件技术」分三层：访问序列（搜索策略）+ 条件记录 + 定价过程（计算公式）；Oracle Advanced Pricing 用 qualifiers + modifiers + price break（point / range / recurring）；金蝶用「价目表 + 价格类型优先顺序」；用友用「取价策略 + 价格目录 + 有效期优先」；Salesforce CPQ 用分层定价（List → Contracted → Discount Schedule → Manual → Partner） | **支持「保留多套编排、只抽匹配原语」**。头部产品均是「一个匹配/取价内核 + 多套来源编排」，没有把不同业务的取价合成单一函数 |
| CAP-17 事务 | SQLAlchemy：嵌套 transaction block 只保留最外层 begin/commit，**只有最外层生效**；需要保存点必须显式 `begin_nested()`（SAVEPOINT） | **直接验证方案 A**：默认嵌套加入外层、savepoint 仅显式使用，与 SQLAlchemy 一致 |
| CAP-10 单据转换 | SAP 用**单一 copy control 框架**（VTAA/VTAF）+ 每对单据配置「数据传递例程 / 复制前提 / 项目号传递 / document flow 数量值回写」 | 长期方向支持「收为 doc_flow_conversion」；但 SAP 也是「框架统一 + 逐对配置」，**不支持大爆炸式物理合并**，建议分阶段 |
| CAP-13 发票匹配 | SAP 三单匹配（PO/GR/Invoice）+ **容差键**（PP 价格、DQ 数量等），按公司代码设上下限；超容差→**挂起付款**而非拒绝；Dynamics/NetSuite 容差可按物料/供应商/法人配置，支持百分比或金额 | 支持抽 `line_matcher`；同时提示：我们的 `_allowed_bounds` + `_param_basis/_param_direction` 已是「容差键」形态，应保留在编排层，只有「锚点/累计已用/打分」进原语 |
| CAP-14 开票就绪 | SAP 用 **billing due list**（交货已过账 PGI、定价已确定、客户主数据完整等前提）批量筛「可开票」；本质是只读查询 + 原因列表 | 支持抽纯函数 `billing_readiness.evaluate`，返回「可开票 + 不满足原因」，而非在单据上存布尔位 |
| CAP-15 红字 / 反冲 | SAP 用**反冲单据类型**（reversal document type）配置化，而非 `if` 分派 | 与现状 `PRIMITIVES` + `DOC_CREATORS` 注册表一致，确认无需改造 |
| CAP-16 幂等 | Stripe：客户端生成幂等键（≤255 字符），服务端存首次响应，重放返回存储结果；同键不同参数→报错；键可过期清理 | 与 `idempotency.build_key`（≤255、`KEY_REUSED`）+ `run_idempotent`（领取键、重放首次结果）一致；接入时需保证「同一次业务尝试同键、重试同键、不同业务不同键」 |

### 17.2 对 §16 方案的修正建议

1. **CAP-09（U-D1）增加一个细节**：用友在「多行价格同时有效」时，按业务日期**距离起始日期最近**者优先；我们委外 `resolve` 目前是 `priority` → `id` 倒序兜底。建议 `rate_record_match.order_key` 预留 `valid_from` 维度（`-valid_from` 作为 id 之前的 tie-break），但仅在新原语内部提供、暂不改各编排的排序字段，避免行为漂移。
2. **CAP-09 明确「不合并阶梯」**：Oracle 的 point / range / recurring 与 GAAP「累计量 vs 本次量」证明阶梯口径是业务配置，不是算法差异；销售 `scale` 与采购 `qty_from/qty_to` 保持两套实现，仅共享「按区间过滤」的小函数。
3. **CAP-13（U-D5）命名对齐**：抽取时用 `tolerance` / `anchor` 术语（对应 SAP 容差键与锚点），便于后续把 `purchase_*` / `sales_*` 参数统一成「容差键 + 锚点类型」二维配置。
4. **CAP-10 分阶段**：第一阶段只抽「单号分配 + doc_flow 边写入 + 引用行余量扣减」三个共用助手；第二阶段再评估是否把字段映射改为声明式（对应 SAP copy control 的「数据传递例程」）。**不建议本轮做第二阶段**。
5. **CAP-16 键设计**：Stripe 支持「UUID」与「从业务对象派生」两种键。我们已有 `build_key(scope, subject_id, attempt, stage_no)`，接入时直接用 `scope=服务名, subject_id=单据号/批次号, attempt=N`；不要用用户可编辑字段拼键（避免同键不同语义）。

### 17.3 修正后的批次 D 顺序（不变）

U-D2（已按方案 A 落地注释）→ U-D1（匹配原语 + 有效期 tie-break 预留）→ U-D3（幂等 3 入口）→ U-D4（开票就绪纯函数）→ U-D5（容差/锚点匹配原语）→ CAP-10 助手去重（P2）。

### 17.4 参考来源

- SAP 条件技术（访问序列 / 条件记录 / 定价过程）：SAP PRESS *Pricing and the Condition Technique with SAP S/4HANA*；SAP MM Price Condition 文档。
- Oracle Advanced Pricing：Price Break（point / range / recurring）、Modifiers。
- 金蝶云：销售价格管理「优先级取价」、采购价格管理「取价规则」。
- 用友：取价策略 / 价格目录 / 有效期优先（开发者客开资产包说明）。
- SQLAlchemy 2.0：Transactions and Connection Management（Nested Transaction / begin_nested）。
- SAP SD：Copy Control（VTAA / VTAF）。
- SAP MM：Invoice Verification（MIRO、容差键 PP/DQ、三单匹配）。
- SAP SD：Billing Due List 与开票前提。
- Salesforce CPQ：分层定价与 Discount Schedules。
- Stripe：Idempotent requests（幂等键、响应重放、键过期）。

---

## 18. 领域层二次收敛（2026-11-30）

> 依据：2026-11-30 四路只读调研（销售到收款 / 采购到付款 / 仓储运输 / 作业与平台对照），核对 `meta/services` 30+ 服务。本节只**新增登记** CAP-28~CAP-40，不改动 CAP-01~27 已定义内容；行号以 2026-11-30 工作树为准，实施前按 §12.4 复核。

### 18.0 纳入判定与去重边界

纳入：① 同一逻辑 ≥2 个服务各自实现，且分叉属「漏同步」；② 分叉已产生正确性风险（口径不一致），即使只有 2 处也优先。
不纳入：域内状态机与状态词表、定价业务链（阶梯/来源链/加工费）、调拨/寄售/委外特有分录、需产品决策的新表（CAP-38/40 例外，单列并标注迁移前置）。

与既有能力的边界（避免一个能力两次立项）：

| 已有 | 本批 | 边界 |
|---|---|---|
| CAP-03 乐观更新 | CAP-28 数量 CAS | CAP-03 是「id/version 等值 + rowcount=1」；CAP-28 是「delta 增量 + 上限表达式 + 超量业务错误」，两者错误类型与 SQL 形态不同，不复用 |
| CAP-18 `rollup` | CAP-29 派生回写 | CAP-18 纯函数求和（无 DB）；CAP-29 负责读行、算头、写回、`derived_at`、漂移巡检 |
| CAP-23 结算摘要 | CAP-29 | CAP-23 装配返回体；CAP-29 落库回写，二者不交叉 |
| CAP-05 状态迁移收口 | CAP-36 状态投影扩面 | CAP-05 管单据自身状态；CAP-36 管父级派生状态（批次质检 / 资产） |
| CAP-15 冲销注册表 | CAP-31 过账段编排 | CAP-15 决定「用哪个红字创建器」；CAP-31 管 entry→post→txn 映射→doc_flow 边 |
| CAP-10 声明式转换 | CAP-39 字段搬运 | CAP-10 建目标单 + 边；CAP-39 只产出目标 payload，由 CAP-10 消费 |
| CAP-16 幂等键 | 18.4 小项 `run_once` | CAP-16 管键生成与重放；小项只封装 5 行 ensure/run 样板 |

### 18.1 契约摘要

| ID | 能力 | 新增/改动文件 | 影响面 | 批次 |
|---|---|---|---|---|
| CAP-28 | 数量配额 CAS 内核 | 新增 `core/qty_counter.py` | CI 开票 / 收货计划行 / 调拨 / 销售可开票余量 | G1 |
| CAP-29 | 派生汇总回写 | 新增 `core/derived_rollup.py` | 销售履约 / 采购履约 / CI 计划期次 / SO 金额头 | G2 |
| CAP-30 | 容差内核 | 升级 `core/receipt_tolerance.py` → `core/tolerance.py` | 收货超收 / VI 三单匹配 / PO 计划超量 | G1 |
| CAP-31 | 过账段编排 + 在途双段 | 新增 `core/posting_stage.py` | 领料 / 调拨 / 发运 / 收货在途 | G2 |
| CAP-32 | 状态×字段冻结 | 新增 `core/field_freeze.py`（复用 `field_policy_engine`） | 报价 / 销售合同 / 销售订单 / CI 输入 | H |
| CAP-33 | 业务日历与产能 | 新增 `core/work_calendar.py` | 资源匹配 / 员工排班 / 工单业务时间推进 | H |
| CAP-34 | 合同守卫基类 | 新增 `core/contract_guard.py` | 采购合同 / 销售合同守卫 | H |
| CAP-35 | 子任务派生幂等 | 新增 `core/child_task.py` | 工单执行 / 审批任务 / 整改任务 / 报工去重 | H |
| CAP-36 | 状态投影扩面 | 扩展 `core/status_projection.py` + `services/status_reducers.py` | 批次/序列号质检状态 / 资产状态 | H |
| CAP-37 | 批次可用量统一 | 扩展 `services/stock_availability_service.py` | 批次选择 / 波次分配 / 可用量查询 | H |
| CAP-38 | 出站事件单管道 | 新增 `core/outbound_pipeline.py`（需迁移评审） | 变更通知 / 事件投递 | I |
| CAP-39 | 单据字段搬运 | 新增 `core/doc_transform.py` | 报价→订单 / 订单→发票 / 发货→发票行 | H |
| CAP-40 | 销售可开票余量视图 | 新增迁移 `v_sales_uninvoiced_line`（需迁移号） | CI 开票余量 | I |
| CAP-41 | 跨单据可用量承诺（ATP） | 新增 `services/availability_service.py`（只读，详见 §19） | 销售/发货/调拨承诺判定 | I |

批次：**G（正确性，先做）→ H（骨架与口径）→ I（低优先/需迁移）**。G 批只改「算法落点」，不改 YAML 与 API；H 批可能触及 YAML 声明（CAP-32）；I 批必须单独申请迁移号。

### 18.2 CAP-28 数量配额 CAS 内核

现状（4 处条件更新 + 1 处口径分裂）：

- `customer_invoice/billing_mixin.py:142-202 _apply_billed`：`UPDATE ... SET billed_qty=ROUND(COALESCE(billed_qty,0)+?,4) WHERE id=? AND ROUND(COALESCE(billed_qty,0)+?,4)<=ROUND(qty,4)`，`rowcount!=1` → `INVOICE_QTY_EXCEEDED`
- `receipt/inventory_posting_mixin.py:273-283`：上限带容差 `promised_qty*(1+tolerance)`，错误 `RC_OVER_RECEIPT`
- `transfer_order_service.py:503-505`、`:934-936`：同构，无容差
- **口径分裂**：`customer_invoice/credit_mixin.py:34 _invoiced_qty_for_order_line` 只统计 `posted`，同文件 `:180` 又统计 `draft/submitted/posted`，后者覆盖前者 → 草稿发票是否占量取决于调用点

目标接口：

```python
# core/qty_counter.py
class QtyCounterError(ValueError):
    def __init__(self, message, *, rule='QTY_EXCEEDED', table='', row_id=None,
                 requested=None, limit=None): ...

def increment(ds, *, table, row_id, column, delta,
              limit_expr='qty',            # 上限列或表达式（可为 'qty' / 'promised_qty*(1+?)'）
              tolerance=0, decimals=4,     # limit_expr 中的 '?' 由 tolerance 绑定
              allow_negative=True,          # 红冲方向
              rule='QTY_EXCEEDED',
              extra=None) -> float:         # 同一 UPDATE 内一起累加的伴随列 {列: 增量}
    """单条 SQL 条件更新；返回新余额。rowcount != 1 → QtyCounterError。"""
```

实施注记（U-G1a，`def727b3`）：CI 开票需同语句回写 `billed_qty` 与 `billed_amount`，
因此 `increment` 增加 `extra` 参数；伴随列与主列同一条 UPDATE，超限时一并未命中。
上限表达式用 `?` 占位（`'promised_qty*(1+?)'`），由 `tolerance` 绑定，不拼接字面量。

实施注记（U-G1b，`e88ed8c4`）：内核继续补齐调用方所需能力——`set_values`（同语句字面量赋值，
如 `updated_at`）、`where` / `where_params`（行级附加过滤，如 `transfer_order_id = ? AND status = ?`、
`COALESCE(completion_source, '') <> ?`）、`limit_nullable`（上限为 NULL 时不设限，等价原
`promised_qty IS NULL OR ...`）。同时修正 `limit_nullable` 下占位符绑定顺序：SQL 文本为
「IS NULL 处的容差 → 增量 → 比较式容差」，参数必须同序追加；此前按「增量 → 容差 → 容差」绑定，
增量会错绑到 `limit_expr` 的 `?` 上，使比较式增量恒为 0、条件恒真（收货超收未被拒绝）。

硬约束：

1. **禁止先查后写**：唯一实现是一次 `UPDATE ... WHERE id=? AND <column>+? <= <limit_expr>`，靠 `rowcount` 判定
2. 表名/列名必须经 `meta/core/table_name_validator.py` 白名单；`limit_expr` 只允许 `[A-Za-z0-9_()+*./ -]` 且必须包含白名单列
3. 不回滚、不 commit：事务边界由调用方持有（与 CAP-03 一致）
4. 精度由调用方传 `decimals`（开票 4 / 收货 6），内部统一 `Decimal`，禁止 float 直算
5. `delta < 0` 时跳过上限条件（红冲不设限），但仍校验 rowcount=1

迁移方式（逐调用点替换，保留错误码映射）：

1. CI `_apply_billed` → `increment(..., limit_expr='qty', decimals=4, rule='INVOICE_QTY_EXCEEDED')`
2. 收货 `_apply_schedule_receipt` → `limit_expr='promised_qty*(1+?)'`，`rule='RC_OVER_RECEIPT'`
3. 调拨 `:503` / `:934` → 保留超发/超收容差：`limit_expr='qty*(1+?)'` / `'qty_shipped*(1+?)'`，
   `tolerance=resolve_tolerance_ratio(...)`（原文以 Python 侧算好的字面量拼进 SQL，并非「无容差」）
4. 口径分裂实为同一类内同名方法重复定义：`credit_mixin.py:34`（posted-only）被 `:180`（含
   `draft/submitted/posted`）覆盖，运行时恒走后者；删除 `:34` 死代码即可，**无业务口径变更**，
   故无需存量影响取证

验收：`test_qty_counter.py`（新，含并发双写只一成功、负数红冲、容差边界、`rowcount=0` 抛错）；CI / 收货 / 调拨原用例全绿；错误码逐条不变。

### 18.3 CAP-29 派生汇总回写

现状（三套同构 + 能力不均）：

- `sales_order_fulfillment_service.py:120 recompute_order`（`check_drift:166`、`recompute_all:142`）
- `purchase_order_fulfillment_service.py:95 recompute_line` / `:159 _line_status`（文件头 L26 自述「与 SalesOrderFulfillmentService 同构」，但**无 drift 巡检**）
- `customer_invoice/schedule_mixin.py:493 _apply_schedule_billed`（只回写数值，无状态派生）
- `sales_order_amount_service.py:228 recompute_order`（金额头回写）

目标接口：

```python
# core/derived_rollup.py
@dataclass(frozen=True)
class RollupSpec:
    header_table: str
    line_table: str
    parent_field: str = 'order_id'
    header_fields: tuple = ()                    # 需回写的数值列
    derive_header: Callable[[dict], dict] = ...  # lines 汇总 → header 值
    status_field: str | None = None
    derive_status: Callable[[dict], str] | None = None
    status_map: Mapping[str, str] = field(default_factory=dict)  # 词表适配
    derived_at_field: str | None = 'derived_at'
    line_filter: str = ''                        # 例 "status <> 'cancelled'"

def recompute(ds, spec, header_id) -> dict          # 返回 {field: new_value}
def recompute_all(ds, spec, *, batch_size=200) -> dict   # 复用 core/batch_runner
def check_drift(ds, spec, *, limit=100) -> list[dict]    # 只读，返回 [{id, stored, expected}]
```

硬约束：

1. 状态词表通过 `status_map` 注入，**不统一枚举**（`open/received` 与 `not_started/fulfilled` 保留）
2. 只写 `header_fields` 声明的列 + `derived_at`，禁止全字段 UPDATE
3. `recompute` 不 commit；`check_drift` 只读
4. 取消联动（`cascade_cancel`）保留域内，不进本模块（避免把单据级联语义塞进通用回写）
5. 与 CAP-18 分工：数值累计可先调 `core/rollup.sum_by_key`，本模块只做 DB 编排

迁移方式：

1. 采购履约先行（无 drift，行为面小）：`recompute_line/_line_status/_fetch_line_stats` 改为 spec + `recompute`
2. 销售履约随后迁移，`check_drift` 保留为对 `check_drift(spec)` 的薄封装
3. CI 计划期次只迁数值回写，状态派生不引入
4. SO 金额头最后迁（与 CAP-01 `rollup` 联动）

实施注记（U-G2a，2026-11-30，`6a10ceb4`）：

- 与上稿草案的差异：`RollupSpec` 增加 `header_id_field/line_id_field/line_status_field/line_derived_at_field/updated_at_field` 与 4 个钩子（`load_header/fetch_lines/derive_line/derive_header`）。原因：行级聚合 SQL（采购履约依赖 `type_definitions.delivery_relevant`、销售履约依赖计划行状态）必须留在域内，内核只做「求值 → 行先写 → 抬头后写」的编排。
- 公开 API 实际形态：`recompute(ds, spec, header_id) -> Optional[dict]`（抬头不存在返回 `None`）；`recompute_all(...) -> {'headers','lines_written','headers_written'}`；`check_drift(...) -> [{level,id,header_id,field,stored,expected}]`；另导出 `apply_line`（只写行、不写抬头，供 `recompute_line` 复用）。
- 写入语义与旧实现逐字一致：派生值变化才写状态/声明字段并刷新 `derived_at` + `updated_at`；无变化仅刷 `derived_at`，不动 `updated_at`。
- 采购履约的 `_write_if_changed_* / _write_line / _write_order / _touch_derived_at` 已删除（写入收敛到内核），保留 `_load_order / _fetch_line_stats / _line_status / _order_status` 作为可覆写钩子。

验收：`test_derived_rollup.py`（新）+ 销售/采购履约原用例；逐单据 `recompute` 前后字段全等；人为改脏后 `check_drift` 能定位。

### 18.4 CAP-30 容差内核

现状（三种语义并存）：

- `core/receipt_tolerance.py:27 resolve_receipt_tolerance_ratio`：只有 percent
- `services/vendor_invoice_match_service.py:938-947 _param_basis/_allowed_bounds`：percent | absolute、upper/lower/both、供应商覆盖列（`:748`）
- `services/purchase_order_guard_service.py:636 _validate_schedule_qty_cap`：裸量比较，无容差

目标接口：

```python
# core/tolerance.py（receipt_tolerance 保留薄封装转调，不删旧名）
@dataclass(frozen=True)
class Bounds:
    lower: Decimal | None
    upper: Decimal | None

class ToleranceResolver:
    def __init__(self, ds, *, dims=None): ...
    def ratio(self, code, *, dims=None) -> Decimal
    def bounds(self, code, base, *, basis=None, direction=None,
               dims=None, overrides=None) -> Bounds
```

硬约束：

1. 缺参数默认 0，**不得放宽**（与现行为一致）
2. `percent` 与 `absolute` 互斥；`basis` 未声明时按参数定义表推断，不允许静默回落 percent
3. 维度读取走 `core/parameter_reader.py`，不新增读取路径
4. 覆盖列（供应商级）缺失时 fail-soft 回默认值并记一次 WARNING（兼容旧库）
5. `bounds` 输出统一 `Decimal`，调用方不得再自行换算

迁移：收货超收 → VI 三单匹配 `_allowed_bounds` → PO 计划超量。验收：三处同参数同 base 得同 `Bounds`；`test_tolerance.py`（新）；`RC_OVER_RECEIPT` / 匹配差异错误码不变。

实施注记（U-G1c，`c1d2bf3e`）：`definition()` 读 `tolerance_basis/tolerance_direction` 时对缺表 / 旧库 fail-soft 返回空；
`ratio()` 契约即百分数（`5 → 0.05`），仅当显式声明 `absolute` 时告警并返回 0（不放宽）。
非零容差但无基准声明 → `ToleranceError`（不静默回落 percent）；容差为 0 时无需基准，直接 `base±0`，
因此缺参数场景与 PO 计划超量（无容差参数，`code=None` + `overrides=0`）均不改变原校验语义。

### 18.5 CAP-31 过账段编排 + 在途双段

现状（三段样板 + 三套在途）：

- 过账样板：`inventory_issue_service.py:590-625`、`transfer_order_service.py:569-626`、`shipment_service.py:669-708`
  结构一致：生成 `event_seq` → 拼 `event_key` → `InventoryPostingService.post` → 回查 `inventory_transactions` 建 `line_id→txn_id` → `attach_edge`
- 在途双段：`shipment_service.py:650-708`、`transfer_order_service.py:650-700`、`receipt/inventory_posting_mixin.py:56-78`
  一致：读 `delivery_facts.transit_mode/location` → 缺库位抛 `DLV_TRANSIT_CONFIG_INVALID` → `event_key` 与 `event_key+'_in'` 两次 post；**仅 shipment 做过账后回查 txn**

目标接口：

```python
# core/posting_stage.py
class StageResult(NamedTuple):
    txns: dict[str, int]     # source_line_id -> txn_id
    skipped: bool
    event_key: str

def next_event_key(ds, *, doc_type, doc_id, stage) -> str
def post_stage(ds, *, doc_type, doc_id, stage, entries,
               edge_rule=None, line_key='source_line_id',
               on_edge_error='warn') -> StageResult
def post_transit(ds, *, doc_type, doc_id, leg, facts,
                 out_entries, in_entries) -> tuple[StageResult, StageResult]
```

硬约束：

1. `event_key` 格式必须与现有完全一致（历史红冲按段键定位）；seq 改为事务内 `MAX(seq)+1` 或沿用现有计数，**不得引入秒级时间戳**
2. 缺在途库位 → `DLV_TRANSIT_CONFIG_INVALID`（错误码不变）
3. `attach_edge` 失败策略由 `on_edge_error` 显式声明（`warn` / `fail`），不隐式吞掉
4. 不 commit；`InventoryPostingService.post` 仍为唯一过账入口（CAP-15 红字创建器不变）
5. `skipped` 语义：无 entry 或无需过账（如零数量）时返回 True，由调用方决定是否改状态

迁移：领料（单事务最简单）→ 调拨 → 发运 → 收货在途。验收：`test_posting_stage.py`（新）+ 三服务原用例；过账条数、`event_key`、`txns` 映射与改前逐条一致；红冲用例全绿。

### 18.6 CAP-32 状态×字段冻结

现状（4 套手写 + 已有声明式雏形）：

- `sales_quotation_guard_service.py:331-337`（常量 `IMMUTABLE_AFTER_DRAFT:52`，黑名单）
- `sales_contract_guard_service.py:419-428`
- `sales_order_guard_service.py:1860-1880`、`:1902-1924`（白名单写法）
- `customer_invoice/input_mixin.py:262-292`
- 已存在声明式：`purchase_order.yaml` 的 `field_policies` + `guards.state_field_immutability`；`core/field_policy_engine.py` 目前只做 `locked/fullEditable`

目标接口：

```python
# core/field_freeze.py
def assert_unlocked(data, old, *, is_create=False, policies,
                    context=None, error_factory=None) -> None
# policies: [{id, fields, when: {state|role}, effect: readonly|hidden|locked, rule}]
```

硬约束：

1. 统一为「声明列表 + effect」，黑名单/白名单两种写法归一；比较必须用 `field in data`（区分缺键与显式 None）
2. 错误类与错误码由调用方注入（`error_factory(field, rule)`），**不改各单据现有 code**
3. 创建态不校验；`when` 未命中的字段完全不触碰
4. 扩展 `field_policy_engine` 而不是另起一套求值器；YAML 是策略唯一真源（对应 §12 SSOT）

迁移：报价（规则最多）→ 销售合同 → 销售订单（把白名单转成声明）→ CI 输入。验收：`test_field_freeze.py`（新）+ 4 单据字段级 diff；错误码逐条不变。

### 18.7 CAP-33 业务日历与产能

现状（三套窗口算法）：

- `resource_matching_service.py:178-280`、`:472-509`：班次→净工时→`×capacity_factor×units`
- `employee_service.py:222-300`：复制同口径窗口字典（注释自陈「与 shift_windows_for_date 一致」）
- `work_order_service.py:1621-1656`：第三套 9:00–17:00 业务分钟推进循环

目标接口：

```python
# core/work_calendar.py
@dataclass(frozen=True)
class Window:
    start: datetime
    end: datetime
    break_minutes: int = 0
    capacity_factor: Decimal = Decimal('1')

def windows_for_day(ds, *, subject_type, subject_id, day) -> list[Window]
def net_minutes(windows) -> int
def advance_business_minutes(start, minutes, windows_by_day) -> datetime
```

硬约束：

1. 纯计算部分不读 DB；`windows_for_day` 是唯一读取口
2. 优先级链（员工排班 > 资源日历 > 默认 9:00–18:00）保留在调用方 resolver，不写死进 core（FR-015 是刻意规则）
3. 时间统一 naive local datetime（与现有数据一致），不做时区转换
4. `capacity_factor` 默认 1，非正数抛 `ValueError`

迁移：`employee_service` 先改调（行为最接近）→ `resource_matching` → `work_order` 推进。验收：`test_work_calendar.py`（新，覆盖午休、跨天、零产能）；派工可用量与改前逐日相等。

### 18.8 CAP-34 合同守卫基类

现状：`purchase_contract_guard_service.py`（约 1400 行）与 `sales_contract_guard_service.py`（约 1400 行）有 18 个同名方法，其中 `_consumed_qty`（`:1173` / `:852`）、`_edge_qty`（`:1245` / `:866`）、`_preview_net_amount`（`:1281` / `:918`）、`_approval_threshold`（`:1346` / `:1007`）为确定性同构。

目标接口：

```python
# core/contract_guard.py
class ContractGuardBase:
    POOL = ''                 # 子类覆盖
    LINE_OBJECT = ''
    RULE_PREFIX = ''
    def _consumed_qty(self, line_id) -> Decimal: ...
    def _edge_qty(self, edges) -> Decimal: ...
    def _preview_net_amount(self, lines) -> Decimal: ...
    def _approval_threshold(self, context) -> Decimal: ...
```

硬约束：

1. 只上移**确定同构**的 6 个方法；语义有差异的（金额型 measure 折算 `:1216 _remaining_total`、退货引用）保留子类，用模板方法 + `NotImplementedError` 强制覆盖
2. 错误类保持子类（`SalesContractGuardError` / `PurchaseContractGuardError` 不变），基类不定义业务错误
3. 事务边界不进入基类（BO 写流程仍持有）

迁移：一次只移一个方法并跑两套原用例；6 个方法分 3 次提交。验收：两个合同守卫原用例全绿；错误码/消息不变。

### 18.9 CAP-35 子任务派生幂等

现状（4 套键口径，语义不同）：

- `work_order_execution_service.py:59-75`、`:148-184`：`_existing_refs` 按 `doc_ref + line_refs` 复用/重建
- `work_order_service.py:1181-1191`、`:1378-1388`：`doc_ref_type + doc_ref_id` 取**最新**审批任务
- `case_remediation_task.py:71-97 _find_open_task`：只取**非终态**
- `production_reporting_service.py:1172-1179`：用 `task_events.doc_ref = client_token` 去重

目标接口：

```python
# core/child_task.py
def ensure_task(ds, *, key: dict, factory: Callable[[], dict],
                state_filter=('done', 'cancelled'),
                reuse='latest',            # latest | non_terminal
                line_key=None) -> tuple[str, bool]
# 返回 (task_id, created)
```

硬约束：

1. 键语义必须显式：`latest`（审批重提）与 `non_terminal`（整改单）不可混用
2. 不 commit；不做状态推进（CAP-05 职责）
3. `state_filter` 为空时等价于「任意状态复用」，须在调用方注释说明
4. 与 `task_events` 去重路径（报工）不合并：那是事件去重，不是任务复用

迁移：工单执行 → 审批 → 整改 → 报工（报工只登记不迁移，保持现状）。验收：`test_child_task.py`（新）；执行链重放不新增任务；审批重提仍取最新。

### 18.10 CAP-36 状态投影扩面

现状：`core/status_projection.py` 已是唯一框架（AGENTS.md §7 硬约束），但仍有绕过：

- `quality_inspection_service.py:338-355`：7 处直写 `UPDATE batches/serial_numbers SET quality_status`
- `quality_rollup.py:49-64`：先 reduce 再手写 UPDATE
- `asset_lifecycle_service.py:208-211`：自建 `_transition` 绕过 `state_action`
- 白名单：`test_status_write_boundary.py` 现有 9+8 条状态裸写

目标：质量与资产归约注册到 `services/status_reducers.py`，直写改调 `apply_projection`。

硬约束：

1. 白名单**只减不增**（与 CAP-05 的既有约束一致）
2. 归约函数必须是纯函数（`lines -> status`），不读 DB
3. 现有 `quality_status` 取值与触发时点不变（先补测试再改调用）

验收：`test_status_write_boundary.py` 基线下降；质检/资产原用例全绿。

### 18.11 CAP-37 批次可用量统一

现状：3 份同构 SQL（`stock_availability_service.py:174-219`、`batch_selection_service.py:196-265`、`wave_allocation_service.py:338-386`），过滤条件与可用量公式一致，排序口径三套。

目标：扩展 `StockAvailabilityService.eligible_batches()` 增加 `filters / sort_spec / min_shelf_life_days / limit / allow_blocked`，另两处改调。

硬约束：

1. 可用量公式仍以 `StockAvailabilityService` 为唯一真源（现已如此，不得在调用方二次计算）
2. FEFO/FIFO/自定义排序经既有 `resolve_sort`，不新增排序实现
3. `allow_blocked` 语义参数化（wave 需要，batch_selection 不需要）
4. 大表下保持 `LIMIT` 下推，避免全量 GROUP BY 后再过滤

验收：同参数下三处候选集完全一致；`test_batch_selection.py` / `test_wave_allocation.py` 全绿；`EXPLAIN` 无新增全表扫描。

### 18.12 CAP-38 出站事件单管道（P1，前置：迁移评审）

现状：`change_notification_service.py:109-135`（幂等键去重 + `retry_count` + worker）与 `change_event_dispatcher.py:215/388/476-521`（`deliveries` + `attempts` + 1m/5m/15m/1h 退避 + 渠道限流）各一套投递语义。

目标：`core/outbound_pipeline.py` 提供 `enqueue / dispatch / retry_policy`；notification 退化为 renderer（只负责模板与订阅匹配）。

硬约束：存量表迁移必须先评审（`deliveries`/`attempts` 是否复用）；并行期双写对账；未迁移前不改 notification 的对外行为。

验收：订阅匹配、去重、重试、限流行为对等；对账脚本零差异后才下线旧路径。

**单一事实源约束（2026-12-01 审视落地）**

1. 投递台账唯一真源：`notification_deliveries` 一张表承载「投递 + 尝试次数」，不新增第二张投递表。
2. 事件状态是派生投影：`change_events.status/status_reason` 只能由 `aggregate_event_status(deliveries 状态集合)` 生成、由 dispatcher 统一写；`change_notification_service.update_event_status`、`webhook_service._update_event_status` 为遗留入口（无生产调用），禁止接入。
3. 重试真源：`deliveries.attempts` + `RETRY_BACKOFF_SECONDS`/`MAX_DELIVERY_ATTEMPTS`/`RETRY_MAX_AGE_HOURS`，唯一实源为 `meta/core/outbound_pipeline.py`（`retry_policy` 段）；dispatcher 单向 import，禁止复制常量。`change_events.retry_count` 退役只读。
4. `delivered_at` 派生：事件侧取 `MAX(deliveries.delivered_at)`，不独立记录。
5. 影子对账口径：`notification_reconcile.reconcile` 校验「事件投影 vs 投递集合」的内部一致性；新旧路径等价性需在影子模式产出可逐条 diff 的幂等记录（复用同表 + run 维度或旁路重算），不新增业务表。
6. 下线门禁：连续 N 次 `reconcile.ok` 且影子 diff 为空，方可下线旧路径。

**影子产物可比记录（2026-12-01 口径落地）**

影子期不落库、不新增表：由 `core/outbound_pipeline.build_plan(event, targets)` 旁路只读重算「应有投递记录」，再与 `notification_deliveries` 实际行逐条 diff（`diff_plan`）。

| 字段 | 取值 | 用途 |
|---|---|---|
| `key` | `event:<event_id>\|recipient:<recipient_key>\|channel:<channel>` | 行键（对应 UNIQUE(source_type, source_id, recipient_key, channel)） |
| `source_type` / `source_id` | `event` / `event_id` | 来源 |
| `recipient_key` | `sub:<id>` / `user:<id>` / `rule:<key>` | 幂等键（唯一派生：`recipient_key_for`） |
| `channel` | `normalize_channel(target.channel)` | 渠道 |
| `subscription_id` / `rule_id` | 目标来源 | 归因 |
| `target_type` | `human`（in_app/email/sms/im）/ `system` | 投递类型 |

不参与等价比较：`status / attempts / next_retry_at / delivered_at / last_error`（影子期由旧路径独占写入）。实际行缺失的列（未迁移旧库）跳过该字段比较。

差异类型：`plan_missing_delivery`（漏建行）/ `unexpected_delivery`（多投或幽灵行）/ `duplicate_delivery`（同键多行）/ `delivery_field_mismatch`（`channel|subscription_id|rule_id|target_type` 不一致）。diff 为空即视为新旧路径等价。

门禁：连续 10 次「`reconcile.ok` 且 `diff_plan` 为空」方可进入下线评审；任一次非空即计数清零。跑批入口 `python -m meta.services.notification_reconcile --shadow`（只读，退出码 0=无差异 / 1=有差异）。

跑批取证：`MaintenanceScheduler` 每小时 `30 * * * *` 执行 `notification_shadow_reconcile`（只读，扫描最新 200 个事件）；每次运行把 `{ok, events, deliveries, skipped, issue_counts}` 追加到 `.runtime/notification_shadow/runs.jsonl`（保留最近 50 次），`gate_status()` 从最新一次倒序累计连续 `ok`，任一次非空即清零，满 10 次 `passed=True`。`enqueue` / `dispatch` 在评审通过前调用即抛 `PipelineNotMigrated`（显式拒绝，避免影子期误切流）。

**迁移评审材料（待 PM 批准，2026-12-01）**

- 结论建议：复用 `notification_deliveries` 单表，不双写；`enqueue`/`dispatch` 切流为一次代码切换，旧路径代码保留一个版本用于回滚。
- 回滚：影子期只读、不写新表，回滚只需回退代码版本；无数据迁移与数据回滚。
- 切流前置（全部满足）：① `gate_status().passed=True`（连续 10 次跑批无差异）；② 至少一个具备订阅的真实租户/库产生过投递行且影子 diff 为零（正样本等价，而非空集等价）；③ 全量回归通过。
- 当前证据缺口：开发库全量 9731 个事件、默认租户可见投递行 0、`skipped=0`、diff 为空（21.5s）。空集等价不构成正样本证明，需在带订阅的数据环境补证。
- 切流后观察 24h：`reconcile` 零差异、`dead` 投递率、平均尝试次数、webhook 限速等待时长；任一异常回退代码版本。

### 18.13 CAP-39 单据字段搬运

现状：`sales_quotation_conversion_service.py:38-58`（`HEADER_FIELD_MAP`/`LINE_FIELD_MAP`）+ `:524-542`、`:591-620`；`customer_invoice/lookup_mixin.py:339-355 _header_snapshot_from_order`；`customer_invoice/line_build_mixin.py:35-98 _build_line_from_shipment_line`。两套手写映射，派生字段（置零、`price_source` 标记）各自处理。

目标接口：

```python
# core/doc_transform.py
def transform(src: dict, mapping: dict, *, defaults=None, overrides=None,
              derived=None) -> dict
# mapping: {target_field: source_field | callable | constant}
```

硬约束：

1. 只做字段搬运与常量/派生，不取号（CAP-08）、不建单（CAP-10）、不算价（CAP-01）
2. 映射声明优先放 YAML（`source_mapping`），Python dict 仅作过渡；YAML 未声明时行为与现实现逐字段一致
3. 派生字段必须显式列出（`derived`），禁止「复制整行再删键」
4. CAP-10 的 `attach_edge` 与业务同事务的约束不变

验收：报价→订单、订单→发票、发货行→发票行三条链路逐字段 diff 相等；转换原用例全绿。

### 18.14 P2 登记（不在 G/H 批实施）

| ID/项 | 内容 | 前置 |
|---|---|---|
| CAP-40 | 销售可开票余量视图 `v_sales_uninvoiced_line`（对齐已有 `v_supplier_uninvoiced_line`），消除 `credit_mixin.py:34` 与 `:180` 两套口径 | 迁移号；与 CAP-28 同步上线 |
| 小项-1 | `item_base_uom(item_id)` 上提 `UomQuantityService`（4 处私有查询：盘点/调整/预留/客户寄售） | 无 |
| 小项-2 | `task_idempotency.run_once(ds, scope, subject, fn)` 封装 ensure+run 样板（3 处） | 无 |
| 小项-3 | `project_task_guard.resolve_line_scope()` 收敛采购/收货/委外/调拨的项目归属校验 | 无 |
| 小项-4 | `purchase_pricing_service` 改调 `core/rate_record_match`（`_record_matches:421`、`_filter_by_band:446` 与 core 重复） | U-D1 已统一 `subcontract_pricing`，此处为残余；需兼容「未知维度键静默忽略」现行为 |

### 18.15 验收矩阵

| CAP | 新增/回归测试 | 关键断言 |
|---|---|---|
| 28 | `test_qty_counter.py`（新）+ CI/收货/调拨原用例 | 并发双写仅一成功；负数红冲不受上限；超量错误码不变；`credit_mixin` 两口径合并后重复开票用例通过 |
| 29 | `test_derived_rollup.py`（新）+ 销售/采购履约原用例 | recompute 前后字段全等；drift 能定位人为改脏；状态词表不变 |
| 30 | `test_tolerance.py`（新）+ VI 匹配/收货原用例 | 三处同参数同 `Bounds`；默认 0 不放宽；错误码不变 |
| 31 | `test_posting_stage.py`（新）+ 领料/调拨/发运原用例 | `event_key` 与 txn 映射逐条一致；缺在途库位错误码不变；红冲全绿 |
| 32 | `test_field_freeze.py`（新）+ 4 单据字段 diff | 创建态不校验；缺键/None 区分；错误码不变 |
| 33 | `test_work_calendar.py`（新） | 午休/跨天/零产能；派工可用量逐日相等 |
| 34 | 两合同守卫原用例 | 6 个方法行为一致；错误类不变 |
| 35 | `test_child_task.py`（新） | 重放不新增；latest/non_terminal 语义分离 |
| 36 | `test_status_write_boundary.py` + 质检/资产用例 | 白名单只减不增；结果不变 |
| 37 | `test_batch_selection.py` / `test_wave_allocation.py` | 同参数候选集一致；无新增全表扫描 |
| 38 | 通知/投递原用例 + 对账脚本 | 去重/重试/限流对等 |
| 39 | `test_doc_transform.py`（新）+ 报价转换/CI 建行原用例 | 三条链路逐字段 diff 相等 |
| 40 | 开票余量原用例 | 草稿是否占量口径与 CAP-28 一致 |

执行约定同 §7：含 `sqlite3.connect` 的测试须先 `ALLOW_RAW_SQL=1`；每批结束跑 `test.py --failed` 串行确认。

### 18.16 风险与回滚

| 风险 | 处置 |
|---|---|
| CAP-28 合并开票口径导致业务数量变化 | 单独提交并在 message 标注「业务口径变更」；先用视图（CAP-40 的查询版）比对存量差异，差异清单留档 |
| CAP-29 状态词表映射错位 | 先写「旧状态 → 新状态」对照 golden，逐单据切换；单文件可回滚 |
| CAP-31 `event_key` 格式偏差导致红冲找不到交易 | 切换前后各跑一次红冲用例；`event_key` 断言加入测试 |
| CAP-32 把 YAML 声明当唯一真源后守卫漏项 | 字段级 diff 覆盖 4 单据全部字段；先补测试再删手写清单 |
| CAP-33 日历口径不一致导致交期变化 | 逐日对比新旧可用量；差异 >0 即阻断 |
| CAP-34 基类上移过多导致差异逻辑丢失 | 每次只移 1 个方法；差异方法保留 `NotImplementedError` |
| CAP-38 存量投递表迁移 | 单独迁移号 + 双写对账；未对账前不删旧路径 |
| 多会话文件冲突 | 按 §18.17 原子单元串行；只 stage 本规范涉及文件 |

回滚粒度：单元级 `git revert <unit-hash>`；CAP-40 含 DDL，回滚须同时下线视图。

### 18.17 原子单元与多会话安全

| 单元 | 内容 | 涉及文件（只 stage 这些） | 先序 |
|---|---|---|---|
| U-G1a | CAP-28 内核 + CI 开票接入 | `core/qty_counter.py`、`customer_invoice/billing_mixin.py` | — |
| U-G1b | CAP-28 收货/调拨接入 + 口径合并 | `receipt/inventory_posting_mixin.py`、`transfer_order_service.py`、`customer_invoice/credit_mixin.py` | U-G1a |
| U-G1c | CAP-30 容差内核 | `core/tolerance.py`、`core/receipt_tolerance.py`、`vendor_invoice_match_service.py`、`purchase_order_guard_service.py` | — |
| U-G2a | CAP-29 采购履约迁移 | `core/derived_rollup.py`、`purchase_order_fulfillment_service.py`、`tests/core/test_derived_rollup.py` | — |
| U-G2b | CAP-29 销售履约迁移（CI 期次经评估不迁，见 §20.5） | `sales_order_fulfillment_service.py`、`tests/service/test_sales_order_fulfillment_status.py` | U-G2a |
| U-G2c | CAP-31 过账段编排 | `core/posting_stage.py`、`inventory_issue_service.py`、`transfer_order_service.py`、`shipment_service.py`、`tests/core/test_posting_stage.py` | — |
| U-H1 | CAP-32 字段冻结 | `core/field_freeze.py`、4 个守卫/输入文件 | — |
| U-H2 | CAP-33 业务日历 | `core/work_calendar.py`、`employee_service.py`、`resource_matching_service.py`、`work_order_service.py` | — |
| U-H3 | CAP-34 合同守卫基类 | `core/contract_guard.py`、两合同守卫 | — |
| U-H4 | CAP-35 子任务幂等 | `core/child_task.py`、工单执行/审批/整改 | — |
| U-H5 | CAP-36 状态投影扩面 | `status_projection.py`、`status_reducers.py`、质检/资产 | U-H4 可选并行 |
| U-H6 | CAP-37 批次可用量 | `stock_availability_service.py`、批选/波次 | — |
| U-H7 | CAP-39 字段搬运 | `core/doc_transform.py`、报价转换/CI lookup+line_build | — |
| U-I1 | CAP-38 出站管道 | 需迁移评审后定 | U-I0 评审 |
| U-I2 | CAP-40 视图 | 新迁移 + `credit_mixin.py` | U-G1b |

顺序约束：U-G1a → U-G1b → U-I2；U-G2a → U-G2b；其余可并行但同文件不可并行（`transfer_order_service.py` 同时属 U-G1b 与 U-G2c，`customer_invoice/*` 属 U-G1b/U-G2b，须串行）。

### 18.18 执行记录（本节新增，实施后填写）

| 日期 | 单元 | 提交 | 验证 | 差异/备注 |
|---|---|---|---|---|
| 2026-11-30 | U-G1a CAP-28 内核 + CI | `def727b3` | test_qty_counter 6 passed；CI 主套 87 / debit_memo 11 / reversal_platform 8 全绿 | `increment` 增 `extra`（billed_amount 同语句回写）；错误码与消息逐字保持 |
| 2026-11-30 | U-G1b 收货/调拨接入 | `e88ed8c4` | test_qty_counter 7 passed；receipt 35 / transfer 28 / CI 87 / debit_memo 11 / reversal_platform 8 全绿 | 内核补 `set_values`/`where`/`where_params`/`limit_nullable`，并修正 NULL 上限下占位符绑定顺序；调拨原已带容差（spec 原记「无容差」有误）；credit 双口径为同方法覆盖，删死代码，无口径变更 |
| 2026-11-30 | U-G1c 容差内核 | `c1d2bf3e` | test_tolerance 10 passed；receipt 35 / VI 34 / VI gaps 全绿 / PO guard 全绿 | PO 计划超量无容差参数，以 `code=None` + `overrides=0` 接入求值器，校验语义不变；`_param_def/_param_basis/_param_direction` 因迁移后无引用一并删除 |
| 2026-11-30 | U-G2a CAP-29 内核 + 采购履约 | `6a10ceb4` | test_derived_rollup 5 passed；PO 履约 9 / PO guard 37 / receipt 35 / style guard 6 全绿 | 行级聚合 SQL 与派生规则以钩子留在域内，内核只做编排；`recompute_all` 键名映射 `headers→orders`；二次重算 `lines_written/headers_written = 0`（状态/数值零变更） |
| 2026-11-30 | U-G2b 销售履约迁移 | `648dbea4` | 销售履约 35 / 状态写入边界 3 / style guard 6 全绿 | `check_drift` 改为 `scan(limit=None)` 全量扫描 + 同结构薄封装；INV-1 静态扫描期望收敛为仅 `transfer_order_service.py`；CI 期次不迁、不设全局状态映射（见 §20.5 两项决策） |
| 2026-11-30 | U-G2c 过账段编排 | `f41d631d` | posting_stage 9；领料 25 / 调拨桥接 9 / 调拨 28 / 发运 34 / 调拨在途红冲 3 / 在途 26 / 发运单一事实 6 / 发运 DOC_FLOW 6 / 发运红冲 6 / style guard 6 全绿 | `StageResult` 三字段；事件键格式逐字保留（顺序键排除 `:in`）；收货不在途路径不改；`test_shipment_return_doc_flow` 的 reconcile 用例在 HEAD 即失败（v214 DDL 缺 `tenant_id`，见 §20.6 遗留） |
| 2026-12-01 | U-H1 CAP-32 字段冻结 | `9f2db6f1`→`4e2950c4` | test_field_freeze 16；报价守卫 / 合同守卫 / 订单计划行守卫与计费口径 / CI 守卫 / 行来源 / 计划行 / 贷项全绿 | 新增 `field_freezes` 声明（与 `field_policies` 语义分离，理由见 §20.8）；`when` 增 `always`；R-SCH-15 有意不迁移；CI 反向单号用例为日期依赖历史问题 |
| 2026-12-01 | U-H2 CAP-33 业务日历 | `212636e6`→`6f0fda95` | test_work_calendar 16；员工 17 / 工单 43 / 排班查询全绿；资源匹配 22/24（2 例既有 fixture 缺列） | 三套窗口算法收敛为 `Window` + `advance_business_minutes`；`windows_for_day` 留在域内 resolver（§18.7 约束 2）；错误码经 `WorkCalendarError.code` 映射不变 |
| 2026-12-01 | U-H3 CAP-34 合同守卫基类 | `341fcb7c`→`0d864ab3` | 销售合同守卫 39 / 采购合同守卫 54 全绿（3 步每步复跑） | 仅上移 6 个确定同构方法；金额型 measure 折算等非同构部分留子类；错误类 / 错误码 / 消息逐字不变 |
| 2026-12-01 | U-H4 CAP-35 子任务派生幂等 | `79272101`→`f58b1bd2` | test_child_task 15；工单执行桥接 16 / 工单服务 43 / 整改任务 6 全绿 | `latest`（审批含终态）与 `non_terminal`（整改五态排除）显式分离；报工 `task_events` 去重只加边界注释不迁移 |
| 2026-12-01 | U-H5 CAP-36 状态投影扩面 | `0ccc5b2f`→`4f92225c` | test_quality_inspection_service 21；状态写入边界 3 / style guard 6 / 质量决策 / schema 契约 / 质检 API / 资产生命周期 / 工序状态投影全绿 | 批次质量投影内置 guard（只算不写）；计划状态改走 `apply_state`；`quality_status` 源写入与资产 `_transition` 属非投影写入，记录 deviation 不迁移 |
| 2026-12-01 | U-H5 后续守卫（防漂移） | `1059ac37` | 状态写入边界 3 / style guard 9 / 任务派生守卫 2 全绿 | 状态写扫描 AST 化（补跨行盲区，补录 5 处存量）；父状态表清单化并与投影注册对齐；`apply_projection` 字面量名与 reducer 注册校验；新增派生任务入口守卫（4 文件存量只减不增） |
| 2026-12-01 | U-H6 CAP-37 批次可用量 | 无生产代码改动（基线 `8e4ab247`） | test_batch_eligibility_ssot 8 / batch_selection 23 / wave_allocation 23 / stock_availability 5 全绿 | 三入口候选集一致性已由 S1/T02–T04 先行落地：`eligible_batches` 已具备 `filters/sort_spec/min_remaining_shelf_life_days/allow_blocked/limit/include_expired/include_zero_qty`；`batch_selection._candidate_rows` 已委托；wave 为「库位×批次」粒度（需 `location_id`、`first_received_date`、库位 class 可拣过滤与策略排序），在保持语义前提下无法改调批次级 API，其过滤已全部复用 `pickable_balance_predicate` + `quality_clause` + `expiry_clause` 共享纯函数，并由 SSOT 用例锁定；T05 的字面委托归 `spec-batch-domain-2026-12-01.md`（待批准）跟踪，不在本单元重复改造以避免与在途批次域会话冲突 |
| 2026-12-01 | U-H7 CAP-39 字段搬运 | 新增 `meta/core/doc_transform.py`；改 `sales_quotation_conversion_service`（头/行/复制 3 处）、`customer_invoice/lookup_mixin._header_snapshot_from_order` | doc_transform 11 / quotation_conversion 14 / CI lineage 9 / schedule 7 / actions 25 / quotation_flow 4 全绿；`test_customer_invoice_service` 2 例失败系测试硬编码 `202611`（今日 2026-12），与本次改动无关 | `transform(src, mapping, *, defaults, derived, overrides, drop_none, required, error_factory)`：白名单 + 默认值 + 派生 + 覆盖单点；`mapping` 支持同名字段序列与 `{目标: 来源|callable}`；必填缺失经 `error_factory` 映射回调用方错误（报价侧 `SQ_ERR_MAPPING_INCOMPLETE`）。**偏差**：`customer_invoice/line_build_mixin` 的 `_build_line_from_shipment_line` / `_build_line_from_order_line` 未迁移——二者是金额基数拆分 + 常量置零的算术装配而非白名单搬运，套用内核反而降低可读性，保留原实现 |
| 2026-12-01 | U-I2 CAP-40 销售待开票视图 | `19c4033e` | v420 迁移 3 passed；CI actions 25 / reversal_platform 8 / amount_precision 7 / debit_memo 11 / schedule 7 / service_confirmation 12 / lineage 9 / line_source_policy 9 / document_role 13 全绿；`test_customer_invoice_service` 85 passed / 2 failed、`test_customer_invoice_guard` 40 passed / 1 failed，3 例失败均系测试硬编码 `202611`（今日 2026-12）既有基线，与本次改动无关 | `v_sales_uninvoiced_line` 四锚点（S1 order/S2 schedule/S3 shipment/S4 consignment）按行归因只计一次；`consumed_qty` 仅 posted、`draft_qty` 取 draft+submitted、`returned_qty` 取 return_shipment 且非 cancelled 的 ABS 之和。**口径差异**：S2 计划行合法携带 `s.line_id`（对齐供应商 B1），靠 `credit_mixin` 的 `basis IN ('order','shipment')` 过滤保证计划/服务/寄售行不改变订单行数量；S3 用 `COALESCE(sl.order_line_id, schedule.line_id)` 解析 order_line_id 才与旧 SQL 等价。视图缺失时 `credit_mixin` 探测后回退旧 SQL（未跑迁移/最小 schema 测试库仍可开票）。含 DDL，回滚须同时 DROP VIEW |

---

## 19. 补充能力 CAP-41 跨单据可用量承诺（ATP）

> 2026-11-30 头部产品对标后补登记。SAP 将 Availability Check 与 Overdelivery Tolerance 列为两个独立功能；我们此前只有后者（CAP-28），缺前者。

现状：`StockAvailabilityService` 只回答「此刻有多少可用」（`qty_on_hand - qty_reserved`），不回答「承诺给这张单、这个交期后还剩多少」。销售订单/发货/调拨各自在服务里做「够不够」判断，没有统一的时相视图；采购在途、生产入库计划不参与承诺。

目标接口（只读，不落表）：

```python
# services/availability_service.py
@dataclass(frozen=True)
class PromiseLine:
    date: str            # YYYY-MM-DD
    supply: Decimal      # 库存 + 在途 + 计划入库
    demand: Decimal      # 已承诺（doc_flow 未清量）
    available: Decimal   # supply - demand

def promise(ds, *, item_id, uom, date_from, date_to,
            dims=None, exclude_doc=None) -> list[PromiseLine]
```

硬约束：

1. **只读**：不写库存、不建预留、不写 `activity_log`；如需硬预留走已有 `InventoryReservationService`
2. 供应口径：`StockAvailabilityService`（库存）+ 采购在途（收货计划）+ 生产计划入库；需求口径：`v_doc_flow_consumed_qty` 的未清量，**不含**当前单据自身（`exclude_doc`）
3. 时相按日滚动，汇总到天，不做小时级
4. 与 CAP-28 分工：CAP-41 回答「能不能承诺」，CAP-28 回答「已承诺的别超量」；CAP-41 不替代任一单据守卫里的余量校验
5. 无数据时返回空列表而非抛错（fail-soft），由调用方决定是否阻断

验收：`test_availability_promise.py`（新）；同一 item 在三张单据上连续承诺，可用量单调递减且与视图余量对账一致；`promise` 不产生任何写操作（用只读连接断言）。

批次：I（依赖 CAP-40 视图与在途数据完整性）。

---

## 20. G 批实施细化（可执行单元）

> 每个单元 = 一个提交 + 一次 `test.py` 验证 + 一条回滚点。禁止跨单元混提交；只 stage 本节列出的文件。

### 20.1 U-G1a CAP-28 内核 + CI 开票接入

改动：

1. 新增 `meta/core/qty_counter.py`（约 160 行）：`QtyCounterError`、`increment`（含 `extra` 伴随列）、`_assert_ident` / `_assert_limit_expr`（表名复用 `table_name_validator`，列名与表达式走安全白名单）
2. `customer_invoice/billing_mixin.py::_apply_billed`：把内联 SQL 替换为 `increment(...)`，捕获 `QtyCounterError` 后**原样重抛** `CustomerInvoiceError(INVOICE_QTY_EXCEEDED)`（原代码无 `InvalidInvoiceError`），保证消息与错误码不变
3. 新增 `meta/tests/core/test_qty_counter.py`：内存 SQLite 建 `t_qty(...)`，覆盖 6 条（正常累加 / 超限 / 两次调用仅一次成功 / 负数红冲 / 非法表名 / 伴随列同语句回写）

DoD：`test_qty_counter.py` 全绿；CI 开票 3 个原用例全绿；接口返回的错误码、消息、HTTP 状态逐字节对比一致。

验证：`python d:\filework\test.py --file "meta/tests/core/test_qty_counter.py"` + `--file "meta/tests/service/test_customer_invoice_service.py"`。

回滚：revert 本单元 2 个文件；CI 内联 SQL 自动恢复。

### 20.2 U-G1b 收货/调拨接入 + 开票口径合并

改动：

1. `receipt/inventory_posting_mixin.py::_apply_schedule_receipt` → `increment(limit_expr='promised_qty*(1+?)', limit_nullable=True)`，`rejected_qty` 同语句累加、`updated_at` 同语句赋值，错误码保留 `RC_OVER_RECEIPT` / `RC_SCHEDULE_CLOSED`
2. `transfer_order_service.py:503`、`:934` 两处 → 保留容差 `limit_expr='qty*(1+?)'` / `'qty_shipped*(1+?)'`，附 `where`（`transfer_order_id` / `status`）与 `updated_at`
3. `customer_invoice/credit_mixin.py`：`_invoiced_qty_for_order_line` 为同一类内同名重复定义，`:34`（posted-only）被 `:180`（含 `draft/submitted/posted`）覆盖 → 删除 `:34` 死代码，运行时行为不变
4. **口径变更前置取证**：不适用（上条已确认无口径变更）

实施结果（`e88ed8c4`）：`test_qty_counter` 7 passed、receipt 35、transfer 28、CI 87、debit_memo 11、reversal_platform 8 全绿。
过程中定位并修复内核缺陷：`limit_nullable` 下 SQL 文本的 `?` 顺序为「容差 → 增量 → 容差」，参数须同序追加。

DoD：三服务原用例全绿；`INVOICE_QTY_EXCEEDED` / `RC_OVER_RECEIPT` 不变。

验证：`--file "meta/tests/core/test_qty_counter.py"`、`--file "meta/tests/service/test_receipt_service.py"`、`--file "meta/tests/service/test_transfer_order_service.py"`、`--file "meta/tests/service/test_customer_invoice_service.py"`。

回滚：revert 5 文件（内核 + 收货 + 调拨 + credit + 内核测试）。

### 20.3 U-G1c CAP-30 容差内核

改动：

1. 新增 `meta/core/tolerance.py`：`Bounds`、`ToleranceResolver.ratio/bounds`
2. `core/receipt_tolerance.py::resolve_receipt_tolerance_ratio` 改为薄封装转调（保留函数名，避免 6 处调用点同时改）
3. `vendor_invoice_match_service.py::_allowed_bounds` 改调 `ToleranceResolver`（供应商覆盖解析为 `overrides` 传入）；`_param_basis/_param_direction` 及随之失效的 `_param_def` 删除
4. `purchase_order_guard_service.py::_validate_schedule_qty_cap` 改调 `bounds`（无容差参数：`code=None` + `overrides=0`）
5. 新增 `test_tolerance.py`：percent/absolute、upper/lower/both、维度取值、供应商覆盖（overrides）、缺参数默认 0、无基准报错

实施结果（`c1d2bf3e`）：`test_tolerance` 10 passed；receipt 35、VI 34、VI gaps、PO guard 全绿。

DoD：`test_tolerance.py` 全绿；收货/VI/PO 三个原用例全绿；同一 code+base 在三处得同 `Bounds`。

验证：`--file "meta/tests/core/test_tolerance.py"`、`--file "meta/tests/services/test_vendor_invoice_match.py"`、`--file "meta/tests/service/test_purchase_order_guard.py"`。

回滚：revert 本单元 5 文件。

### 20.4 U-G2a CAP-29 采购履约迁移

实施结果（`6a10ceb4`）：

1. 新增 `meta/core/derived_rollup.py`：`RollupSpec`（含 `status_field/status_map/header_fields/line_filter` + 取数/派生钩子）、`recompute`、`recompute_all`、`check_drift`、`apply_line`
2. `purchase_order_fulfillment_service.py`：`recompute_line` 走 `apply_line`；`recompute_order/recompute_all` 走内核；`_line_status/_order_status` 作为 spec 钩子保留；旧写入辅助方法删除
3. 新增 `test_derived_rollup.py`（5 例）：三行不同类型（全收/部分/未开始 + 取消行不参与）→ 抬头数值与状态断言；二次重算零写入；改脏后 `check_drift` 定位抬头 + 行两条；`status_map` 词表适配

DoD：采购履约原用例 9 全绿；二次 `recompute_all` 的 `lines_written/headers_written = 0`（状态与数值零变更，`derived_at` 按设计刷新），即字段 diff 为空。

验证：`--file "meta/tests/core/test_derived_rollup.py"`（5 passed）、`--file "meta/tests/service/test_purchase_order_fulfillment_service.py"`（9 passed）；关联回归 `test_purchase_order_guard`（37）、`test_receipt_service`（35）、`test_service_style_guard`（6）全绿。

回滚：revert 3 文件。

### 20.5 U-G2b 销售履约 + CI 期次

实施结果（`648dbea4`）：

1. `sales_order_fulfillment_service.py`：新增 `_spec()`（`derive_header` 只产出 `fulfillment_status`，`line_filter` 空——销售行由 `_fetch_line_stats` 自带聚合口径）；`recompute_line` 走 `apply_line`；`recompute_order/recompute_all` 走 `rollup_recompute/rollup_recompute_all`；`check_drift` 改用 `scan(header_id, limit=None)` 全量扫描，再把行/抬头 drift 映射回原 `{'lines','orders','stale','scanned'}` 结构（对外行为不变）；删除 4 个 `_write_*` 与 `_touch_derived_at`
2. `test_sales_order_fulfillment_status.py::test_inv1_single_writer`：字面 `SET fulfillment_status` 已只存在于 `transfer_order_service.py`，期望集合随之收敛，docstring 说明销售/采购写入统一由 `meta/core/derived_rollup.py`（列名参数化）承担

两项单源决策（原计划条目 2/3 未按原样执行）：

- **CI 期次 `_apply_schedule_billed` 不迁 CAP-29**：它是「增量 CAS」而非「子行→抬头」汇总重算——单条 `UPDATE ... SET billed_amount = billed_amount + ?` 带 `billed_amount + delta <= period + 0.0001`（正向）/ `- delta >= -0.0001`（红冲）条件，`rowcount != 1` 即抛 `INVOICE_PLAN_EXCEEDED/INVOICE_SERVICE_EXCEEDED`；迁入需伪装成增量汇总并会改变红冲容差语义，且 `qty_counter.increment` 的 `limit_expr` 要求列名标识符（`'?'` 单独不合法）、负向分支固定 `>= 0`，无法无损承载。保留原实现。
- **不设全局 `FULFILL_STATUS_MAP`**：采购 `closed` 与销售 `voided` 非双射（采购无 voided、销售无 `partially_received` 的等价项），统一枚举会造出两域都错的词表。按 §18.3 硬约束，词表由各服务的 `RollupSpec.status_map` 注入（本两服务均为恒等映射，故不传），内核不内置任何业务枚举。

DoD：销售履约 35 passed；`test_status_write_boundary.py` 3 passed；`test_service_style_guard.py` 6 passed；`check_drift` 输出结构与原实现一致（行/抬头条目字段不变）。

验证：`--file "meta/tests/service/test_sales_order_fulfillment_status.py"`（35 passed）、`--file "meta/tests/service/test_status_write_boundary.py"`（3 passed）、`--file "meta/tests/service/test_service_style_guard.py"`（6 passed）。

回滚：revert 2 文件。

### 20.6 U-G2c CAP-31 过账段编排

实施结果（`f41d631d`）：

1. `meta/core/posting_stage.py`：`StageResult(txns, skipped, event_key)`；`next_event_key(doc_type, doc_id, stage, sequential)`（顺序键沿用「同单据同阶段去重计数 + 1」，排除 `:in` 子键）；`post_stage(...)` 做「过账 → 按 `source_event_key` 回查 `line_id→txn_id`（`ORDER BY id`）→ 可选挂边」；`post_transit(...)` 拆 `out`/`in` 两键（`in_suffix` 可配 `:in` / `_in`），事务映射只取 `out` 侧
2. 领料 `issue`：`doc_type='inventory_issue'`、固定键、`edge_target='item'`（边目标仍是物料）；`InventoryPostingService` / `_txn_by_line` 直连删除，跳过语义仍转 `ISSUE_STATE_INVALID`
3. 调拨 `_post_ship_inventory`（`stage='ship'`，顺序键）与 `_post_transit_ship`（`stage='transit_ship'`，`:in` 后缀）均改走内核，边只挂 `out` 侧（目标仍是调拨行）
4. 发运 `_post_transit`：`stage='transit:<leg>'`、固定键（`_in` 后缀），按方向各自过账；`skipped` 仍转 `DN_ISSUE_NOT_POSTED`
5. `meta/tests/core/test_posting_stage.py`（9 例）：键格式 golden（含 `:in` 不计序号）、txn 映射、`edge_target` 两种口径、空行跳过、挂边 warn/fail、在途拆键、发运 `_in` 后缀、`_transit_ship_facts` 缺库位错误码

DoD：`test_posting_stage` 9 passed；领料 25 / 调拨桥接 9 / 调拨服务 28 / 发运 34 / 调拨在途红冲 3 / 在途 26 / 发运单一事实 6 / 发运 DOC_FLOW 6 / 发运红冲 6 / style guard 6 全绿；`event_key` 与 `inventory_transactions` 条数逐条一致（旧键格式用例同过）。

验证：上述 `--file` 逐项通过。

回滚：revert 5 文件；`posting_stage` 新文件可保留（无调用即无副作用）。

已知遗留（非本单元）：`test_shipment_return_doc_flow.py::test_reconcile_detects_orphan_return_txn_and_dangling_edge` 在 HEAD 即失败——测试用 `v214.EDGE_TABLE_DDL` 建边表，缺 `doc_flow_schema` 规范列 `tenant_id`，`scan` 命中 `EDGE_TABLE_COLUMNS_MISSING` 后提前返回，故不产出 `ORPHAN_TXN`。与本单元改动无关（reconcile / v214 / schema 均非本次修改文件），需另立单元对齐 DDL。

### 20.7 执行顺序与并行度

U-G1a → U-G1b（同 `customer_invoice/*`）→ U-G1c（独立可并行）→ U-G2a → U-G2b（同 `customer_invoice/*`，须在 U-G1b 之后）→ U-G2c（与 U-G1b 共用 `transfer_order_service.py`，须串行）。

### 20.8 U-H1 CAP-32 字段冻结（H 批）

实施结果（`9f2db6f1` / `50260f53` / `62e4fc6b` / `4e2950c4`）：

1. **声明位置**：新增 YAML 顶层键 `field_freezes`（挂 `MetaObject.field_freezes`），**不进入 `field_policies`**。理由有两点：① `field_policies` 语义是「存在即违规」的可编辑性，更新 payload 携带未变字段会被误判 `FIELD_POLICY_VIOLATION`；② `sales_order_schedule` 的冻结依据是**父订单状态**，而 `field_policies.when.state` 被 lint 限定为本对象状态，无法表达。`field_freezes` 只由 `field_freeze` 消费，`FieldPolicyEngine` 不读，语义边界写进两侧注释。
2. **求值复用**：`FieldPolicyEngine.matches(entry, ctx)` 公开单条 `when` 判定，`field_freeze` 复用同一实现，不另起状态/角色匹配口径。
3. **判定接口**：`assert_unlocked(data, old, *, is_create=False, policies, context=None, error_factory=None, comparator=None)`。创建态或无旧值直接返回；比较前先判 `field in data`（区分缺键与显式 None）；`comparator(field, old, new)` 由各单据注入原生比较口径：
   - 报价：原值 `==`（默认）
   - 合同：旧值空则跳过，否则 `str(old) == str(new or '')`
   - 订单计划行：`str(old) == str(new)`
   - CI 贷项行：双空视为未变，否则两侧非空且 `strip()` 相等
   - CI 计划行：`billing_base_amount` 走 `EPSILON` 容差，其余同贷项行
4. **`when` 新增 `always: true` 维度**（与 `state`/`role` 互斥），用于 CI 行级身份字段——与状态无关、生成即锁。
5. **effect**：只接受 `hidden/readonly/locked`。声明统一用 `readonly`（inline 解析白名单不含 `locked`）；`locked` 语义仍支持（测试直接构造条目验证）。
6. **迁移**：报价 `SQ_ERR_FIELD_LOCKED`、合同 `C-R3`、销售订单计划行 `SCHEDULE_LOCKED`（原手写白名单常量删除）、CI `INVOICE_CREDIT_LINE_LOCKED` / `INVOICE_LINE_SOURCE_LOCKED`。错误类 / 错误码 / 消息逐字保持。
7. **有意不迁移**：`sales_order_guard_service` 的 R-SCH-15（`BILLING_AMOUNT_LOCKED`）含「比例 ↔ 固定金额」口径切换判断与金额数值容差，属计费业务规则而非纯字段冻结，保留手写——避免把业务判定塞进通用内核、也避免改动错误码。
8. **测试**：`meta/tests/core/test_field_freeze.py`（16 例：内核行为 10 + 4 单据声明 6）。

DoD：`test_field_freeze` 16 passed；报价守卫、合同守卫、订单计划行守卫 / 计费口径、CI 守卫 / 行来源 / 计划行 / 贷项全绿；lint 无 `field_freezes` 相关违规（`state_field_matrix` 过期属他人未提交变更遗留）。

已知遗留（非本单元）：`test_customer_invoice_guard.py::test_posted_to_reversed_delegates_reverse` 硬编码 `SRV-202611`，而红票取号按当天生成，今日为 `SRV-202612`，属日期依赖的历史用例。

### 20.9 U-H2 CAP-33 业务日历（H 批）

实施结果（`212636e6` / `bd8cfe60` / `6f0fda95`）：

1. **内核**：新增 `meta/core/work_calendar.py`——`Window(start, end, break_minutes, capacity_factor)`、`window_from_shift(day, start_time, end_time, *, break_minutes, capacity_factor)`、`net_minutes(windows)`、`advance_business_minutes(start, minutes, windows_by_day)`。纯计算，不读 DB。
2. **错误映射**：内核抛 `WorkCalendarError(message, code)`（`INVALID_TIME` / `INVALID_WINDOW` / `CALENDAR_LOOP`），各调用方映射为原错误码——员工 / 资源仍为 `ResourceMatchingError`，工单仍为 `ST_CALENDAR_LOOP`。
3. **口径保持**：`end_time <= start_time` 视为跨天（等值按 24 小时）；`crosses_midnight` 由 `window.end.date() > window.start.date()` 判定，与原 `end_minutes <= start_minutes` 逐值等价；`effective_minutes = net × factor`。
4. **`windows_for_day` 的实现位置**：**未**移入内核。两个域内 resolver（`employee_shift_windows` / `shift_windows_for_date` + 工单的 `windows_for_day` 闭包）继续作为唯一读取口——这是 §18.7 约束 2「优先级链（员工排班 > 资源日历 > 默认）保留在调用方」的直接结果；内核只接收窗口序列。
5. **推进语义**：`break_minutes` 无具体时点，按「窗口末段扣除」处理（可用区间 `[start, end - break]`）；工单窗口 break=0，行为与改前逐分钟一致（周末掩码 + 日历例外日仍由 `_is_workday` 判定后以空窗口表达）。
6. **测试**：`meta/tests/core/test_work_calendar.py`（16 例：时间解析、跨天、全天、零/负产能、午休扣除、多窗口同日、周末跳过、推进上限）。

DoD：`test_work_calendar` 16 passed；`test_employee_service` 17 passed；`test_work_order_service` 43 passed；`test_labor_queries` 全绿。`test_resource_matching_service` 24 例中 22 通过，2 例（`test_employee_shift_overrides_resource_calendar` / `test_employee_without_shift_falls_back_to_resource_calendar`）因测试自建表 `employee_shift_assignments` 缺 `resource_group_id` 列而失败——SQL 与 fixture 均非本次改动，属既有 fixture 漂移。

### 20.10 U-H3 CAP-34 合同守卫基类（H 批）

实施结果（`341fcb7c` / `c8541c18` / `0d864ab3`）：

1. **基类**：新增 `meta/core/contract_guard.py::ContractGuardBase`——只读、不写库、不定义业务错误、不进事务边界。类属性：`POOL` / `CONTRACT_LINE_BO` / `ORDER_LINE_BO` / `EDGE_RULE_ID` / `LOG_TAG` / `APPROVAL_THRESHOLD_PARAM`。
2. **直接上移（4 个，逐字同构）**：`_consumed_qty`、`_consumed_amount`、`_edge_qty`、`_edge_amount`。视图 / 边表缺失仍 fail-open（`None` / `0.0`），日志文本由 `LOG_TAG` 还原。
3. **模板方法（2 个）**：`_preview_net_amount` 在基类负责 old/data 合并、单价空判 0、异常兜底，具体内核由子类 `_preview_line_net(line)` 提供——销售走订单头 `SalesOrderAmountService.preview_line_values`（含抬头分摊），采购走 `compute_line_amounts`；`_approval_threshold(org_id=None)` 在基类读控制参数，维度由子类 `_approval_dims(org_id)` 提供——销售沿用基类默认 `{}`，采购按 `org_id`。
4. **差异保留子类**：金额型 measure 折算 `_remaining_total`（采购独有）、退货引用等保持原状；`ControlParameterResolver` 在基类方法内延迟导入，避免 core 顶层反向依赖 services。
5. **错误语义**：`SalesContractGuardError` / `PurchaseContractGuardError` 均未改动，错误码 / 消息逐字不变；基类不新增任何错误类。
6. **迁移节奏**：按 §18.8 要求「一次只移一组并跑两套原用例」，分 3 次提交（已释放量/金额 → 净边量/金额 → 金额预演/审批阈值），每步后复跑两套原用例。
7. **继承顺序**：采购守卫为 `(ContractGuardBase, ServiceGuard)`，基类不定义 `__init__`，故 `super().__init__(data_source)` 仍解析到 `ServiceGuard.__init__`。

DoD：`test_sales_contract_guard` 39 passed；`test_purchase_contract_guard` 54 passed；3 步提交前均复跑，结果一致。

### 20.11 U-H4 CAP-35 子任务派生幂等（H 批）

依据 §18.9。目标接口：

```python
# core/child_task.py
def ensure_task(ds, *, key, factory=None,
                state_filter=('done', 'cancelled'),
                reuse='latest',        # latest | non_terminal
                line_key=None) -> tuple[str, bool]
```

实施结果：

1. **内核**：新增 `meta/core/child_task.py`，只做查询 + 插入，不 commit、不写状态；`factory` 缺省时补齐 `key` 等值列与 `id`（uuid4 hex）；`line_key` 列（JSON 数组）按集合相交匹配，不做 SQL 等值。
2. **口径分离**：`reuse='latest'` 在 `state_filter` 允许状态内按 `created_at DESC, id DESC` 取最新（审批重提含已终态）；`reuse='non_terminal'` 在 `state_filter` 之外再排除 `failed/skipped/dead`，与默认 `('done','cancelled')` 合并恰为原整改单五态排除。
3. **迁移三处**：
   - 工单执行桥接 `work_order_execution_service.create_operation_tasks`：`doc_ref` + 工序 `line_refs` 为键，`state_filter=()`（任意状态，与原 `_existing_refs` 一致）；复用命中时仍回写 `deps`。
   - 审批重提 `work_order_service._latest_over_issue_task_id` / `_latest_budget_task_id`：`factory=None` 只复用（任务创建含策略快照/候选池/SLA，仍由 `ApprovalTaskService` 负责），`state_filter=()`。
   - 整改单 `case_remediation_task.create_for_action`：`reuse='non_terminal'`，工厂内保留 `_scoped_task_row` 与 `updated_at` 列探测。
4. **边界**：报工 `production_reporting_service._event_posted`（`task_events.doc_ref = client_token`）是事件去重，与建任务复用语义不同，只加注释不迁移。
5. **删除**：`_existing_refs` / `_insert_task` / `_find_open_task` 与整改模块 `TASK_TERMINAL_STATUSES`（迁移后无引用）。

DoD：`test_child_task` 15 passed；`test_work_order_execution_bridge` 16 / `test_work_order_service` 43 / `test_case_remediation_task` 6 全绿；执行链重放不新增任务、审批重提仍取最新（由内核用例锁定，原服务用例回归确认）。

---

### 20.12 U-H5 CAP-36 状态投影扩面（H 批）

依据 §18.10。实施结果：

1. **内核**：`core/status_projection.recompute` 增 `guard(conn, parent_id) -> bool`；为真时只归约、不写回，仍返回状态（调用方可取「应得状态」）。取行统一为 `_query`（优先适配器 `query`，回落 DB-API `execute`），使裸 sqlite3 连接（单测）也能跑投影。
2. **批次质量**：`services/status_reducers.py` 为 `batch_quality_status` 注册 guard（`inspections.batch_id=? AND serial_id IS NULL AND status IN ('pending','in_progress')`）；`quality_rollup.recompute_batch_quality` 改调 `apply_projection`，保留「无可汇总序列 → None（不写）」与「批次自身有未完结批次级检验 → 不覆盖父状态」两条口径；仅内部使用的 `batch_has_open_inspection` 删除（guard 收敛到投影）。
3. **计划状态**：`quality_inspection_service` 的 `approve_plan` / `hold_plan` / `obsolete_plan` 三处裸写改走 `apply_state('inspection_plan', ...)`（批准与挂起都用声明动作 `approve`——覆盖 draft→approved / approved→on_hold，作废用 `manage`）；`updated_at_column=None`，`version` 仍按原口径在挂起恢复时 +1；`approved_scope_key` 唯一约束仍映射 `QUALITY_PLAN_SCOPE_CONFLICT`。
4. **白名单**：`test_status_write_boundary` 删除 `quality_inspection_service.py: 3`；`test_service_style_guard._PARENT_STATUS_ALLOW` 移除 `quality_rollup.py`。
5. **不迁移（deviation）**：`quality_inspection_service.freeze_material / set_material_status` 是物料可用性的**源写入**而非投影副本，按「真源不动」保留；`asset_lifecycle_service._transition` 实为枚举校验、无裸 SQL，设备 `operational_status` 由停机事实经 `EquipmentStatusService` 守卫写入、不在父状态白名单内，故资产侧无投影可迁，不新增声明。

DoD：`test_quality_inspection_service` 21 passed（新增 guard 与计划生命周期用例）；`test_status_write_boundary` 3 / `test_service_style_guard` 6 / `test_quality_decision` / `test_quality_schema_contract` / `test_quality_inspection_api` / `test_asset_lifecycle_service` / 工序状态投影用例全绿。

提交：`0ccc5b2f`（内核）→ `4f92225c`（调用点迁移 + 白名单收紧）。

---

### 20.13 U-H5 后续守卫：泛化能力的防漂移机械化

U-H5 分析结论是「两次通用化可采纳，但『后续 Agent 不漂移』此前不是系统保证」。本节把三个缺口固化为测试守卫（无生产代码改动）：

1. **跨行裸写**：`test_status_write_boundary._scan` 从逐行正则改为 AST 字符串常量扫描（单条 SQL 内允许跨行，`;` 截止）。AST 化后暴露 5 处此前因隐式字符串拼接换行而漏检的存量，已按原值补录基线并注明（非新增写入口）；存量计数只减不增。
2. **父状态表清单化**：`test_service_style_guard._PARENT_STATUS_TABLES = ('work_order_operations', 'batches')` 替代正则内硬编码，新增 `test_parent_status_tables_cover_all_projections` 断言「所有已注册投影的 `parent_table` 都在清单内」——新增父表未登记即失败。
3. **投影注册自洽**：新增 `test_projection_reducers_are_registered`（投影引用的 reducer 必须已注册）与 `test_apply_projection_literal_names_are_registered`（服务层字面量投影名必须已注册，封堵拼错后静默返回 `{}` 的假成功）。
4. **派生任务入口**：新增 `meta/tests/architecture/test_task_derivation_guard.py`，AST 扫描 `meta/services` 三类违规——字面量 `INSERT INTO tasks`、`ds.insert('tasks', ...)`、字面量 SQL 同时含 `origin_key` 与 `FROM/INSERT`（自行按业务键判重）；存量豁免 `approval_task_service` / `wave_allocation_service` / `work_execution_service` / `transport_execution_service`，按「文件 → 违规类别」只减不增，新增文件默认 0。附检测器自检用例。

DoD：`test_status_write_boundary` 3 passed；`test_service_style_guard` 9 passed；`test_task_derivation_guard` 2 passed。

提交：`1059ac37`（三个守卫文件）。

---

## 21. 单一事实（SSOT）审视

> 判据：每个业务事实只能有一个**可写真源**；其余角色只能是「派生副本」或「只读投影」。派生副本必须可重建，且不得被业务判定直接读取。

### 21.1 真源归属表

| 事实 | 唯一可写真源 | 只读/派生 | 本批约束 |
|---|---|---|---|
| 行金额 | 行（CAP-01 内核计算） | 头金额 = 派生副本 | 任何服务不得直写头金额，只能经 CAP-29 `recompute` |
| 头履约状态 | 行事实（收货/发货/开票） | 头 `fulfillment_status` = 派生 | 派生状态**不得**反向驱动状态机；守卫不得读它做业务判定 |
| 已用量（开票/收货/发运） | 目标单据行上的累计列（原子写） | 余量 = `qty - 累计` | CAP-28 只管写，不定义余量口径；口径唯一在 CAP-40 视图 |
| 可用量 | `inventory_balances` | `StockAvailabilityService` 计算 | 任何调用方不得自行 `SUM(qty_on_hand - qty_reserved)` |
| 承诺量（跨单据） | `doc_flow` 边 + 未清量视图 | CAP-41 `promise` 只读结果 | 不落表、不缓存 |
| 容差 | `control_parameter_defs` + 覆盖列 | CAP-30 `Bounds` | 代码中不得再出现容差常量（现有常量全部转调） |
| 过账事实 | `inventory_transactions`（`source_event_key` 唯一） | 单据状态 = 派生 | `event_key` 是过账幂等键，与 CAP-16 请求幂等键**语义不同、不得混用** |
| 字段冻结策略 | YAML `field_freezes`（变更感知冻结）/ `field_policies`（可编辑性） | 守卫经 `field_freeze` / `FieldPolicyEngine` 执行 | 守卫代码不得再维护字段清单 |
| 工作日历 | 班次/日历主数据 | CAP-33 `core/work_calendar` 计算窗口 | 员工/资源/工单不得各存一份窗口字典 |
| 合同消耗 | `v_doc_flow_consumed_qty` | 合同守卫读取 | 基类只读视图，不缓存余量 |
| 派生任务 | `tasks` 表 | 键语义 = 业务事实 | 不得按「最新」与「非终态」两种口径各判一次 |
| 父级状态（批次/资产） | 子行/检验结果 | `status_projection` 唯一写口 | 白名单只减不增 |
| 单据转换结果 | 源单快照 + YAML mapping | 目标单字段 | 目标单不回查源单（审计除外） |

### 21.2 现存双真源清单与裁决

| # | 双真源 | 证据 | 裁决 |
|---|---|---|---|
| 1 | 字段冻结两套声明 | `purchase_order.yaml` 同时有 `field_policies` 与 `guards.state_field_immutability` | **合并**：`field_policies` 为唯一声明，guard 改为引用 policy id；迁移期允许 guard 保底但打 WARNING，一个迭代后删除 |
| 2 | 销售开票余量两套口径 | `credit_mixin.py:34`（posted）vs `:180`（含 draft） | **保留含 draft**（与采购视图一致），删除另一份；CAP-40 视图上线后统一走视图 |
| 3 | 容差两套实现 | `core/receipt_tolerance` vs `vendor_invoice_match` 参数解析 | **CAP-30 为唯一求值器**，前者转薄封装，一个迭代后删旧实现 |
| 4 | 价格键匹配两套 | `purchase_pricing_service._record_matches` vs `core/rate_record_match` | **core 为唯一**；采购差异（静默忽略未知维度键）作为参数保留，不复制算法 |
| 5 | 状态词表两套 | `open/received` vs `not_started/fulfilled` | **不合并枚举，也不设全局映射表**：两域词表非双射（采购 `closed` ↔ 销售 `voided`，销售 `partially_received` 在采购无对应）；映射经各服务 `RollupSpec.status_map` 注入，内核不内置业务枚举（§20.5） |
| 6 | 幂等键两套语义 | `idempotency`（请求重放） vs `source_event_key`（过账去重） | **保留两套但改名加前缀**（`req:` / `post:`），文档与注释写明边界；禁止互相复用 |
| 7 | 项目归属校验三处 | 销售订单守卫已调 `project_task_guard`；采购手写；收货从分配派生 | 统一到 `project_task_guard.resolve_line_scope()`（§18.14 小项-3） |
| 8 | 头金额三处写口 | 销售金额服务、CI 期次、履约回写 | CAP-29 为唯一写口；期次金额属行级事实，保留在行侧，但头汇总只经 CAP-29 |

### 21.3 SSOT 审视结论

1. **CAP-28 不制造新真源**：它只提供原子写口，余量口径仍在视图（CAP-40）。若把余量公式写进 CAP-28，就是第二个真源——本批明确禁止。
2. **CAP-29 有「回写」与「巡检」两种角色，必须分开**：`recompute` 可写，`check_drift` 只读；巡检发现漂移只报警，不自动修（自动修会让漂移静默消失，掩盖上游 bug）。
3. **CAP-31 的 `event_key` 与 CAP-16 幂等键必须命名区分**：前者是业务过账去重（同一次过账重放不产生第二条 transactions），后者是 HTTP 请求重放；混用会导致「红冲找不到原交易」或「重复请求被误判为已过账」。
4. **CAP-33 的优先级链留在调用方**：日历数据是主数据真源，但「员工排班优先于资源日历」是业务规则，不是数据事实，放 core 会变成隐式规则。
5. **CAP-34 基类不得缓存余量**：合同消耗只能实时读视图；缓存会与 `doc_flow` 边形成第二真源。
6. **CAP-41 只读是硬约束**：一旦 ATP 写快照表，就会与库存/在途形成三份数据，必须靠对账维持一致——头部产品也是每次实时计算（ATP 结果不持久化）。
7. **派生副本的可用性规则**：前端展示、报表、巡检可读派生列；守卫、校验、审批**只能读真源或视图**。这条规则建议在 §12 SSOT 章节同步补一句，作为代码评审检查项。

### 21.4 与 §12 的关系

§12 审视的是「已有能力是否重复实现」；本节审视的是「本批新增能力是否会制造第二个真源」。结论：12 个能力中 11 个只提供计算/编排/写口，不新增事实存储；CAP-40 新增的是视图（派生，可重建），CAP-38 复用既有投递表（不新增事实）。因此本批不引入新的 SSOT 冲突。