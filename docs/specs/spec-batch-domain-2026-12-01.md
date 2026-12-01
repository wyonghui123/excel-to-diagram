# 批次域实现规格（Batch / Lot Domain Spec）

- 日期: 2026-12-01
- 状态: **待批准**（批准后按 §9 里程碑实施）
- 载体: 方案 A（新建批次域 spec；P4c / P5 作为已实现基线引用，不重写）
- 已采纳决策: **M2=C / M3=A / M4=阻断 / M5=A / S1=B / S2=收敛 / C1=backlog**
- 上游依据:
  - `docs/specs/p4c-batch-master-data/spec.md`（批次主数据，迁移 v196，已实现）
  - `docs/specs/p5-routing-branch-parallel-batch-selection/spec.md`（批次等级 / 选择策略，迁移 v199，已实现）
  - `docs/specs/plan-domain-capability-consolidation-2026-11-29.md` §18 CAP-36 / CAP-37
- 迁移号: **本 spec 不新增表结构、不申请迁移号**；索引 / 枚举 / 执行层拆批若需要，另立 spec 申请

---

## 1. 背景与目标

### 1.1 背景

批次主数据（`batches`）与选择策略（`batch_selection_policies` / `select_batches`）已由 P4c / P5 落地，但作业层存在三类问题：

1. **必填字段违约**：生产报工直插 `batches` 时缺 `qty` / `qty_uom_id`，真实 DDL 下必失败。
2. **同一事实多套实现**：候选批次查询有 3 套谓词，同一物料在不同入口可能得到不同候选集。
3. **入口不闭环**：收货只反查不建批、发运解析缺组织且静默降级、`batch_tracked` 仅在部分入口检查。

### 1.2 目标

| # | 目标 | 验收口径 |
|---|---|---|
| G1 | **可追溯**：批次从收货/生产建批到发运解析全程有唯一事实 | 批次创建与解析只有一个写入口/解析入口 |
| G2 | **效期合规**：过期批次默认不可选，剩余保质期可约束 | 过期批次在统一候选查询中默认排除 |
| G3 | **选择可解释**：候选集与排序由单一谓词产生，可回溯策略与排除原因 | 同一参数下三个调用方结果完全一致；trace 含排除计数 |

### 1.3 非目标（本轮不做）

- 跨组织批次谱系 / 组织间批次链接（C1 → P6 backlog）。
- 执行层拆批：预留到批号、拣货多批、发运行拆批（C1 → P6 backlog）。
- 批次成本、复检期 / 成熟期属性、保质期「月/年」单位。
- 修改 `batches.status` 枚举或 `quality_status` 枚举。

---

## 2. 需求类型总览

| 类型 | 编号 | 数量 | 说明 |
|---|---|---|---|
| 功能需求 | FR-01 ~ FR-08 | 8 | 统一查询、建批、收货、效期、强制、解析、回写、语义声明 |
| 非功能需求 | NFR-01 ~ NFR-06 | 6 | 幂等、性能、可观测、可测试、兼容、权限 |
| 接口需求 | IF-01 ~ IF-05 | 5 | 查询签名、建批/解析签名、核心谓词、错误码 |
| 技术需求 | TR-01 ~ TR-05 | 5 | 文件级改动、数据审计、测试矩阵、发布顺序、回滚 |

---

## 3. As-Is 与差距（含单一事实源审视）

### 3.1 事实核对

**P0（必失败）**：生产报工 `_ensure_batch` 直插 `batch_no / item_id / org_id / quality_status / created_at / updated_at`，缺 `qty` 与 `qty_uom_id`（[production_reporting_service.py](file:///d:/filework/excel-to-diagram/meta/services/production_reporting_service.py#L827-L836)）。schema 要求两者必填且 `qty > 0`（[batches.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/batches.yaml#L185-L206)），正常服务路径也强制校验（[batch_service.py](file:///d:/filework/excel-to-diagram/meta/services/batch_service.py#L205-L226)）。测试替身 `batches` 表未建这两列，掩盖了违约。

**P1-1 收货不建批**：收货 `_resolve_batch_id` 已按 `(item_id, org_id, batch_no)` 反查，但无匹配直接返回 `None`，全仓唯一建批代码仍是生产报工（[serial_mixin.py](file:///d:/filework/excel-to-diagram/meta/services/receipt/serial_mixin.py#L30-L39)）。

**P1-2 发运解析缺组织且静默**：`_resolve_batch_id` 仅按 `(item_id, batch_no)` 查询，`lot_no` 为空或异常时返回 `0` 并吞掉异常（[shipment_service.py](file:///d:/filework/excel-to-diagram/meta/services/shipment_service.py#L873-L886)）。

**P1-3 拦截器丢弃归一化结果**：`BatchGuardInterceptor.before_action` 调用 `validate_batch` 但丢弃返回值；`validate_batch` 实际会补默认值并返回 `merged`（[batch_guard_interceptor.py](file:///d:/filework/excel-to-diagram/meta/core/interceptors/batch_guard_interceptor.py#L43-L59)、[batch_service.py](file:///d:/filework/excel-to-diagram/meta/services/batch_service.py#L122-L160)）。

**P1-4 `batch_tracked` 入口不一致**：生产报工、`work_execution`、`wave_allocation` 已检查 `items.batch_tracked`；收货与库存过账不检查。`items.batch_tracked` 有开启守卫（MD-24），但无收货强制。

**P2 效期事实缺失**：`items.shelf_life_days` 存在但全仓无服务读取，`batches.expiry_date` 靠手工录入，导致「过期」无法自动判定。

### 3.2 单一事实源（SSOT）审视

> 原则：每个业务事实只能有一个权威来源和一个写入点；其他出现均为派生/别名/缓存。

| # | 事实 / 语义 | 现状（多源） | 冲突表现 | 单一事实源（目标） | 唯一写入点 |
|---|---|---|---|---|---|
| S1 | 批次是否可用 | `eligible_batches`（仅余额 `stock_status`）/ `select_batches`（`quality_status`）/ wave（自有） | 同物料不同入口候选集不同 | `BatchEligibility` 纯谓词（新增 core） | 无（读模型） |
| S2 | 批次效期 | `batches.expiry_date` 手工；`items.shelf_life_days` 未读；策略 `shelf_life_days` 是阈值 | 过期不可判定；事实与阈值混用 | `batches.expiry_date` 是事实；`items.shelf_life_days` 仅用于派生；策略阈值独立命名 | 建批 / 收货 |
| S3 | 批次生命周期 | `batches.status` 无写入；`quality_status` 有写入 | `status` 恒 `planned`，维度失效 | **声明冻结**：可用性只由 `quality_status` + 余额 `stock_status` + 效期决定 | QM 服务（`quality_status`） |
| S4 | 批次数量 | `batches.qty`（必填）/ `inventory_balances.qty_on_hand` | 易把 `batches.qty` 当库存 | **库存唯一事实 = `inventory_balances`**；`batches.qty` 仅为建批时产出量快照 | 建批一次写入，之后不改 |
| S5 | 批次识别 | `batch_id` / `lot_no` 文本 | 文本反查失败静默降级 | `batch_id` 是事实；`lot_no` 是输入别名 | 建批 / 解析 |
| S6 | `batch_tracked` | `items` 字段 + 三处检查 + 收货不检查 | 入口不一致 | `items.batch_tracked` 是唯一开关；`BatchTrackingGuard` 统一判定 | 主数据 |
| S7 | 建批 | 生产直插 / `BatchService`（仅校验）/ 收货不建 | 字段缺失、来源不一致 | `BatchWriteService.create_or_get()` 唯一建批入口 | 生产报工 / 收货 |
| S8 | 选择策略 | `batch_selection_policies` / FEFO 模板 / wave 阈值 | 策略重复、阈值双层 | `batch_selection_policies` 是策略唯一事实；`select_batches` 唯一解析 | 策略维护 |

**SSOT 结论**：

- `BatchService` 保持「只读校验器」定位，不承担写入；写与解析上移到新的 `BatchWriteService`。
- 候选查询的谓词下沉到 `meta/core/batch_eligibility.py` 纯函数；`StockAvailabilityService.eligible_batches()` 成为唯一公开读 API，`BatchSelectionService` 与 `wave_allocation` 均委托它。
- `batches.status` 从「生命周期事实」降级为「冻结字段」，spec 与代码注释显式声明；不删除列（避免迁移）。

### 3.3 差距清单

| ID | 差距 | 对应 FR |
|---|---|---|
| GAP-01 | 生产建批缺 `qty/qty_uom_id` | FR-02 |
| GAP-02 | 收货不建批，采购批次追溯断裂 | FR-03 |
| GAP-03 | 候选批次三套谓词 | FR-01 |
| GAP-04 | 过期默认不可选未落地 | FR-01 / FR-04 |
| GAP-05 | `batch_tracked` 强制入口不一致 | FR-05 |
| GAP-06 | 发运解析缺组织、静默 0 | FR-06 |
| GAP-07 | 拦截器归一化未回写 | FR-07 |
| GAP-08 | 状态/数量语义不清 | FR-08 |

---

## 4. 目标模型

### 4.1 三层状态模型（互不合并）

| 层 | 字段 | 语义 | 写入点 | 是否参与可用性 |
|---|---|---|---|---|
| 生命周期 | `batches.status` | planned / in_process / closed | **冻结**，仅保留历史值 | 否（仅保留 `closed` 排除，向前兼容） |
| 质量 | `batches.quality_status` | unrestricted / inspection / blocked | QM 服务 | 是 |
| 库存 | `inventory_balances.stock_status` | available / ... | 库存过账 | 是 |

「过期」是**派生判定**：`expiry_date IS NOT NULL AND expiry_date < as_of`，不新增 `quality_status` 枚举（S1=B）。

### 4.2 效期模型

- 事实字段：`batches.expiry_date`。
- 派生规则：建批时若未显式给 `expiry_date`，且 `produced_at` 与 `items.shelf_life_days` 均有值，则 `expiry_date = produced_at + shelf_life_days`。
- 优先级：显式 `expiry_date` > 派生值 > `NULL`。
- `NULL` 表示「不受效期约束」，不视为过期（对齐 SAP 缺 SLED 降级口径）。

### 4.3 候选批次唯一查询

统一谓词（默认）：

```
balance.stock_status = 'available'
AND batch.status != 'closed'                      -- 冻结字段，保留排除
AND batch.quality_status = 'unrestricted'         -- allow_blocked=true 时放开 inspection+blocked
AND (batch.expiry_date IS NULL OR batch.expiry_date >= as_of)   -- include_expired=true 时跳过
AND (min_remaining_shelf_life_days IS NULL
     OR batch.expiry_date IS NULL
     OR batch.expiry_date >= as_of + min_remaining_shelf_life_days)
AND balance.qty_available > 0                     -- include_zero_qty=true 时放开
```

排序：`FEFO = expiry_date ASC NULLS LAST`；`FIFO = created_at ASC`；`LOT = batch_no ASC`；`GRADE_FIRST = grade_code ASC NULLS LAST, expiry_date ASC NULLS LAST`。

### 4.4 数据所有权矩阵

| 数据 | 读 | 写 | 禁止 |
|---|---|---|---|
| `batches` 主数据 | 所有服务 | `BatchWriteService` | 其他服务直插 / 直改 |
| `batches.qty` | 展示 | 建批一次 | 任何后续更新 |
| `batches.quality_status` | 所有服务 | QM 服务 | 库存 / 发运 |
| `inventory_balances` | 所有服务 | 库存过账 | 批次服务 |
| 候选批次集合 | 所有服务 | `eligible_batches` | 各服务自拼 SQL |

---

## 5. 功能需求（FR）

### FR-01 统一候选批次查询（S2 / GAP-03 / GAP-04）

`StockAvailabilityService.eligible_batches()` 扩展为唯一公开 API：

```python
def eligible_batches(self, item_id, org_id, *,
                     as_of=None, uom_id=None,
                     filters=None,                       # {'grade_code': ..., 'batch_no_prefix': ...}
                     sort_spec=None,                     # 'fefo' | 'fifo' | 'lot' | 'grade_first' | list[dict]
                     min_remaining_shelf_life_days=None,
                     allow_blocked=False,
                     include_expired=False,
                     include_zero_qty=False,
                     limit=None) -> list[dict]:
```

返回项固定键：`batch_id / batch_no / grade_code / quality_status / expiry_date / qty_available / remaining_shelf_life_days`。

验收：
- 同一参数下，`eligible_batches`、`select_batches`、`wave_allocation` 返回的 `batch_id` 集合完全一致。
- 过期批次默认排除；`include_expired=True` 时包含。
- `allow_blocked=True` 时包含 `inspection` 与 `blocked`，`closed` 永远排除。
- `limit` 下推到 SQL。

### FR-02 建批唯一入口（GAP-01）

新增 `BatchWriteService`（`meta/services/batch_write_service.py`）：

```python
def create_or_get(self, payload: dict, *, old: dict | None = None) -> dict:
    """按 (item_id, org_id, batch_no) 幂等建批；已存在则返回既有记录。"""
```

规则：
1. 调 `BatchService.validate_batch(payload, old)` 取得归一化结果（复用校验，不复制）。
2. 缺 `qty` / `qty_uom_id` → `BatchError`（不再绕过）。
3. 唯一键冲突 → 重新读取并返回既有记录（幂等），不覆盖既有 `qty`。
4. 生产报工 `_ensure_batch` 改为调用本方法，`qty` 取报工数量、`qty_uom_id` 取物料基本单位。

验收：生产报工在真实 DDL 下建批成功；重复报工不产生重复批次；`batches.qty > 0` 恒成立。

### FR-03 收货自动建批（M3=A / GAP-02）

收货行满足全部条件时自动建批：
- `items.batch_tracked = true`；
- `lot_no` 非空；
- 按 `(item_id, org_id, lot_no)` 无匹配。

建批参数：`source='purchase'`、`qty=收货数量`、`qty_uom_id=物料基本单位`、`produced_at/expiry_date` 取收货单可提供值（无则 `NULL`）。

验收：采购收货后 `batches` 出现对应记录且 `source='purchase'`；再次收货同批号复用既有批次。

### FR-04 效期派生（GAP-04）

`BatchWriteService` 建批时执行 §4.2 派生规则；抽为纯函数 `derive_expiry(produced_at, shelf_life_days)` 供测试。

验收：`produced_at=2026-12-01`、`shelf_life_days=30` → `expiry_date=2026-12-31`；显式 `expiry_date` 不被覆盖；无 `shelf_life_days` 时保持 `NULL`。

### FR-05 `batch_tracked` 强制（M4=阻断 / GAP-05）

新增统一守卫 `BatchTrackingGuard.is_required(item) -> bool`，在以下入口强制：
- 收货：`batch_tracked=true` 且 `lot_no` 为空 → `BatchRequiredError`。
- 库存过账：`batch_tracked=true` 且解析后 `batch_id in (None, 0)` → `BatchRequiredError`。
- 非批次物料：强制 `batch_id=0`，不允许挂批次。

验收：批次物料缺批次无法过账；非批次物料不受影响。

### FR-06 发运批次解析（GAP-06）

`BatchWriteService.resolve(item_id, org_id, batch_no)` 为唯一解析入口。发运侧改为：
- 按 `(item_id, org_id, batch_no)` 查询；
- `batch_tracked=true` 且 `lot_no` 为空 → `BatchRequiredError`；
- `batch_tracked=true` 且查无 → `BatchNotFoundError`（不再静默 0）；
- `batch_tracked=false` → 返回 `0`；
- 不吞异常。

验收：跨组织同批号不串批；查无批次时明确报错；非批次物料行为不变。

### FR-07 拦截器归一化回写（GAP-07）

`BatchGuardInterceptor.before_action` 接收 `validate_batch` 返回值，将归一化字段写回 `context.params`（至少 `status / quality_status / source / qty / qty_uom_id / expiry_date`），确保后续写入使用同一份归一化结果。

验收：缺省字段的创建请求落库后带默认值；`validate_batch` 与最终写入值一致。

### FR-08 状态 / 数量语义声明（GAP-08）

在 spec 与代码注释中声明（不改表、不改枚举）：
- `batches.status` 冻结，不参与可用性判断（仅保留 `closed` 排除）。
- `batches.qty` 是建批产出量快照，不是库存余额；库存以 `inventory_balances` 为唯一事实。

验收：`batches.yaml` 中 `qty` 描述已含「非库存余额」；spec 记录一致。

---

## 6. 非功能需求（NFR）

| ID | 需求 | 验收 |
|---|---|---|
| NFR-01 | **幂等**：`create_or_get` 并发重复调用只产生一条批次 | 并发两请求测试：一条成功、一条复用 |
| NFR-02 | **性能**：候选查询 `limit` 下推，避免全表扫描 | `EXPLAIN` 使用 `idx_batch_quality_status` 或既有索引；无新增索引时不退化 |
| NFR-03 | **可观测**：选择返回排除计数（过期/质量/关闭/零库存）与命中策略 | trace / 结构化日志含 `policy_id`、`rule_hash`、`excluded` |
| NFR-04 | **可测试**：测试替身补齐 `qty/qty_uom_id`，新增 SSOT 用例 | 见 TR-03 |
| NFR-05 | **兼容**：行为变更显式列清单；分批灰度 | §9 发布顺序；变更清单见 TR-04 |
| NFR-06 | **权限**：建批走既有 BO 权限，不新增越权入口 | 复用批次对象写权限 |

**行为变更清单（需回归）**：

1. `eligible_batches` 新增 `quality_status='unrestricted'` 过滤 → `inspection/blocked` 批次不再出现在默认可用量。
2. 过期批次默认排除 → 依赖过期库存的旧场景将返回更少候选。
3. 发运缺批次由静默 0 改为报错。
4. 批次物料缺批次过账由放行改为阻断。

---

## 7. 接口需求（IF）

### IF-01 `eligible_batches` 签名

见 FR-01。兼容策略：新增参数全部有默认值；默认值改变行为（质量/过期过滤）按 §9 灰度。

### IF-02 `BatchWriteService.create_or_get`

```python
create_or_get(payload: dict, *, old: dict | None = None) -> dict
# 返回批次完整字典；异常：BatchError（校验）/ IntegrityError 内部转幂等重读
```

### IF-03 `BatchWriteService.resolve`

```python
resolve(item_id: int, org_id: int, batch_no: str | None) -> dict | None
```

### IF-04 `meta/core/batch_eligibility.py`

```python
build_predicate(*, as_of, allow_blocked=False, include_expired=False,
                include_zero_qty=False, min_remaining_shelf_life_days=None,
                filters=None) -> tuple[str, list]
resolve_sort(sort_spec) -> str            # 返回 ORDER BY 片段
is_expired(expiry_date, as_of) -> bool
derive_expiry(produced_at, shelf_life_days) -> date | None
```

### IF-05 错误码

优先复用 `ValidationFailedError`；新增专用异常并登记错误码：

| 异常 | 错误码 | 触发 |
|---|---|---|
| `BatchRequiredError` | `BATCH_REQUIRED` | 批次物料缺批号/批次 |
| `BatchNotFoundError` | `BATCH_NOT_FOUND` | 指定批号查无批次 |

---

## 8. 技术需求（TR，实现细化）

### TR-01 文件级改动清单

| 任务 | 文件 | 改动 |
|---|---|---|
| T01 | `meta/tests/inventory_test_doubles.py` | `batches` 替身补 `qty / qty_uom_id` 列 |
| T02 | `meta/core/batch_eligibility.py`（新增） | 谓词 / 排序 / 过期 / 派生纯函数 |
| T03 | `meta/services/stock_availability_service.py` | `eligible_batches` 扩展签名，委托 T02 |
| T04 | `meta/services/batch_selection_service.py` | 候选查询改调 `eligible_batches`；保留策略解析与 trace |
| T05 | `meta/services/wave_allocation_service.py` | 自有候选查询改调 `eligible_batches`（传 `min_remaining_shelf_life_days`） |
| T06 | `meta/services/batch_write_service.py`（新增） | `create_or_get` / `resolve` / `derive_expiry` 调用 |
| T07 | `meta/services/production_reporting_service.py` | `_ensure_batch` 改调 `create_or_get`，补 `qty/qty_uom_id` |
| T08 | `meta/services/receipt/serial_mixin.py` | 无匹配时按 FR-03 建批 |
| T09 | `meta/services/shipment_service.py` | `_resolve_batch_id` 带 `org_id`，去静默 0 |
| T10 | `meta/services/inventory_guard_service.py` / `inventory_posting_service.py` | FR-05 强制 |
| T11 | `meta/core/interceptors/batch_guard_interceptor.py` | FR-07 回写归一化 |
| T12 | 测试（见 TR-03） | 新增 / 回归 |

### TR-02 数据审计与迁移

**无表结构变更、无迁移号。** 上线阻断前执行只读审计：

```sql
-- 1) 批次数量异常（应为 0）
SELECT COUNT(*) FROM batches WHERE qty IS NULL OR qty <= 0;

-- 2) 批次物料存在未挂批库存（需修复或宽限）
SELECT COUNT(*) FROM inventory_balances b
JOIN items i ON i.id = b.item_id
WHERE i.batch_tracked = 1 AND (b.batch_id IS NULL OR b.batch_id = 0)
  AND b.qty_on_hand <> 0;

-- 3) 发运行批号在批次表缺失（严格模式会报错）
SELECT COUNT(*) FROM shipment_lines sl
JOIN items i ON i.id = sl.item_id
WHERE i.batch_tracked = 1 AND COALESCE(sl.lot_no,'') <> ''
  AND NOT EXISTS (SELECT 1 FROM batches bt
                  WHERE bt.item_id = sl.item_id AND bt.batch_no = sl.lot_no);
```

处置顺序：审计 → 修复/补批 → 灰度日志模式 → 阻断。存量未修复数据不允直接开阻断。

### TR-03 测试矩阵

| 用例 | 文件（新增/回归） | 覆盖 |
|---|---|---|
| 统一候选集一致 | `meta/tests/service/test_batch_eligibility_ssot.py`（新增） | 三调用方同结果；过期默认排除；`allow_blocked`；`limit` |
| 建批与幂等 | `meta/tests/service/test_batch_write_service.py`（新增） | `qty` 必填；重复建批复用；效期派生 |
| 生产报工建批 | `meta/tests/service/test_work_execution_d_series.py`（扩展） | 真实字段建批 |
| 收货建批 | `meta/tests/service/test_receipt_*.py`（扩展） | `source=purchase`；同批号复用 |
| 发运解析 | `meta/tests/service/test_shipment_service.py`（扩展） | 组织隔离；查无报错；非批次不变 |
| 过账强制 | `meta/tests/service/test_inventory_posting_*.py`（扩展） | 批次物料缺批阻断 |
| 拦截器回写 | `meta/tests/...`（扩展） | 默认值落库 |
| 回归 | `test_shipment_service` / `test_transfer_order_service` / `test_wave_allocation_service` | 行为变更清单 |

测试入口（唯一）：

```
python d:\filework\test.py --file meta/tests/service/test_batch_eligibility_ssot.py
```

### TR-04 发布顺序（灰度）

| 阶段 | 内容 | 开关 / 观测 |
|---|---|---|
| P0 | T01 + T06 + T07（先修复建批违约） | 必发，无开关 |
| P1 | T08 + T09 + FR-04 | 收货建批先日志后生效；发运解析先告警后阻断 |
| P2 | T02 + T03 + T04 + T05（统一候选） | 质量/过期过滤先 `log-only` 对比新旧候选集 |
| P3 | T10（过账强制） | 审计清零后开阻断 |
| P4 | T11（拦截器回写） | 无行为风险 |

### TR-05 回滚

- 纯函数与服务内改动，无 schema 回滚需求。
- 行为开关（`batch_strict_mode` / `batch_expiry_filter`）以配置或常量控制，回滚 = 关闭开关。
- 回滚后 `batches` 新增记录保留（幂等建批不产生脏数据）。

---

## 9. 优先级与里程碑

| 里程碑 | 优先级 | 内容 | 退出条件 |
|---|---|---|---|
| **M0 止血** | P0 | T01 / T06 / T07 | 生产建批通过真实 DDL 测试 |
| **M1 建批闭环** | P1 | T08 / FR-03 / FR-04 | 收货自动建批 + 效期派生用例绿 |
| **M2 候选统一** | P1 | T02–T05 / FR-01 | 三调用方候选集一致用例绿 |
| **M3 强制与解析** | P1 | T09 / T10 / FR-05 / FR-06 | 审计清零 + 阻断用例绿 |
| **M4 归一化** | P2 | T11 / FR-07 | 回写用例绿 |
| **Backlog** | P6 | C1 跨组织谱系 / 执行层拆批 | 另立 spec |

---

## 10. RFC（变更与架构提案）

### 10.1 设计决策

| 决策 | 选择 | 理由 | 备选（放弃） |
|---|---|---|---|
| 候选谓词归属 | 新增 `core/batch_eligibility.py` + 扩展 `eligible_batches` | 纯函数可测；避免第 4 套实现 | 新建独立 `BatchEligibilityService`（又多一层） |
| 写入与校验分离 | `BatchService`（校验）+ `BatchWriteService`（写） | 保持既有只读契约；写入单点 | 把写塞进 `BatchService`（破坏契约） |
| 过期表达 | 派生判定，不加枚举 | 无迁移；与 `expiry_date` 单一事实一致 | 新增 `expired` 枚举（需迁移 + QM 联动） |
| `status` 处置 | 冻结，不删列 | 避免迁移；保留历史值 | 删除列 / 接入生命周期（改动大） |
| 强制位置 | 服务层守卫 | 无 schema 变更；可灰度 | DB 约束（需迁移、难灰度） |

### 10.2 风险与缓解

| 风险 | 影响 | 缓解 |
|---|---|---|
| 默认过滤 `quality_status` 改变可用量 | 旧调用方候选变少 | 先 log-only 对比；变更清单回归 |
| 默认排除过期批 | 过期库存无法出库（预期） | 提供 `include_expired` 管理口；发布说明 |
| 存量未挂批库存 | 阻断上线即报错 | TR-02 审计 + 修复 + 灰度 |
| 发运静默 0 改报错 | 存量脏数据发运失败 | 先告警、审计清零后阻断 |
| 幂等建批并发 | 唯一键冲突 | 捕获冲突后重读 |

### 10.3 影响面

- 服务：生产报工、收货、发运、库存过账、库存可用量、批次选择、波次分配。
- 测试：批次相关全部用例 + 测试替身。
- 文档：P4c / P5 作为基线引用；本 spec 为当前权威。

---

## 11. TBD List（末节）

| ID | 待定项 | 影响 | 建议 |
|---|---|---|---|
| TBD-01 | 保质期单位支持「月/年」 | 食品/医药常见；当前 `shelf_life_days` 仅按日 | P6，另加 `shelf_life_unit` |
| TBD-02 | 复检期 / 成熟期（retest / maturity date） | Oracle 有独立属性 | P6 |
| TBD-03 | 跨组织批次谱系、执行层拆批（C1） | 追溯深度 | P6 backlog |
| TBD-04 | 候选查询索引（`item_id, org_id, quality_status, expiry_date`） | 大数据量性能 | 视 `EXPLAIN` 结果另申请迁移 |
| TBD-05 | 存量未挂批库存修复口径（阻断 vs 宽限） | 上线节奏 | 由 TR-02 审计结果决定 |
| TBD-06 | 显式指定过期批次是否硬拒绝 | 管理场景（报废/返工） | 默认拒绝，管理口放行 |
| TBD-07 | `quality_status` 是否引入 `restricted` | 与 SAP 对齐 | P6 评估 |