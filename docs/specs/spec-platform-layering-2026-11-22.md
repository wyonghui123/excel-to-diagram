# 平台分层落地 Spec（P0 止损 + 触发式重构）

> 版本：v2.0（2026-11-22，按价值分析裁剪）
> 状态：已定稿（执行范围：P0）
> 关联：
> - `docs/architecture/16-platform-layering-and-domain-partition.md`（分层模型与行业对标）
> - `docs/architecture/17-platform-orchestration-integration-declaration.md`（平台层声明化分析）
> - `docs/ARCHITECTURE_PRINCIPLES.md`（旧 4 层定义，本文取代其中「core+services 合称服务层」）
> - `docs/specs/spec-domain-platformization-2026-11-22.md`（声明式能力）
>
> 读者：平台内核维护者、各域负责人、多 Agent 任务派发者

---

## 0. v2 变更说明

v1 按「完整分层」排了 6 个任务。实测依赖面后，v2 只保留**高价值、低风险**的部分：

| 事实（2026-11-22 实测） | 对方案的影响 |
|---|---|
| `meta/core → meta/services` **105 行**，涉及约 60 个模块 | v1 的「25+ 处」低估；逐条白名单（上限 40）不可行 |
| 其中 **92 行（88%）是函数内延迟 import** | 说明循环依赖已存在，不是「新增违规」问题，而是存量结构问题 |
| 分布集中：`reversal_primitives` 26、`action_executor` 12、`app_builder` 11、`app_registry` 5 | 54/105 集中在 4 个文件，专项重构应等到业务触发点 |
| `meta/api → meta/services`：77/98 文件、约 110 个服务 | 其中约半数是平台能力（审计/权限/鉴权/i18n/导入导出），不适用领域 facade |
| 回调式延迟 import 需要「内核知道领域」才能成立 | 真正该修的是 `reversal_primitives` 的归属，而不是全量反转 |

因此：**P0 只做守卫（不改运行时）**；重构全部改为「触发式」，不排期、不设专项。

---

## 1. 目标

用最小成本阻止依赖继续腐化。

| # | 目标 | 现状 | P0 目标 |
|---|---|---|---|
| G1 | 内核依赖领域不再增长 | 105 行 | **≤105，只减不增（棘轮）** |
| G2 | 内核不新增业务对象特化 | `bo_api` 曾混入 322 行（已删） | core 代码中业务对象名 = 0 |
| G3 | 内核不新增业务域服务依赖 | 已含 6 个业务域服务 | 黑名单命中即红 |
| G4 | 新增违规立即失败 | 无检查 | 新增 1 条即 CI 红 |

**非目标（明确不做）**：
- 不搬迁目录、不建 `meta/domains/*`；
- 不做五域 facade、不做编排目录收口；
- 不把内核 import 清到个位数（v1 的「≤5」目标删除）；
- 不拆微服务、不引入消息中间件、不做 DDD 全套；
- 不改任何 schema 与运行时行为。

---

## 2. 分层粒度：最小充分原则

完整模型见架构文档 §4（L0–L4 + C1/C2）。执行时**只对三条边界强约束**：

| 约束 | 检查 | 强度 |
|---|---|---|
| 内核不新增领域依赖 | T1 棘轮 + 黑名单 | 测试强制 |
| 内核不出现业务对象特化 | T1 对象名扫描 | 测试强制 |
| 域间不新增直接依赖 | T1 跨域前缀扫描（仅新增） | 测试强制 |
| 域内部模块划分 | 不检查 | 文档约定 |
| `api` 的 service 引用 | 不检查（存量 77 文件，无收益） | 不约束 |

三条 YAGNI 门槛（保留）：
1. facade 懒创建：跨域 + ≥2 消费者才建；当前**不建**。
2. 层数封顶：5 层 + 2 横切 + 5 域。
3. 物理不动：分层只约束 import 方向。

---

## 3. 执行任务（P0）

> 独立提交；只 `git add` 本任务文件；测试入口 `python d:\filework\test.py --file ...`。

### T1 依赖棘轮守卫（约 0.5 小时）

**改动（只新增，不碰存量代码）**
- 新增 `meta/tests/test_layering_contract.py`，三条断言：
  1. **棘轮**：`meta/core/**/*.py` 中 `from meta.services` 行数 ≤ 105（常量写死；减少后同步下调）；
  2. **域黑名单**：core 不得 import 以下模块（新增即红）：
     `receipt_service`、`shipment_service`、`transfer_order_service`、
     `inventory_posting_service`、`customer_invoice_service`、`vendor_invoice_match_service`；
  3. **对象名守卫**：`meta/core/**/*.py` 中不得出现
     `sales_order` / `purchase_order` / `receipt` / `shipment` / `vendor_invoice` / `customer_invoice`
     一类业务对象字面量（注释与 docstring 不计）。
- 新增 `meta/tests/layering_baseline.json`：记录当前基线
  ```json
  {"core_services_import_lines": 105,
   "cross_domain_imports": [],
   "updated_at": "2026-11-22",
   "note": "只降不升；实测值小于基线时由测试自动写回，不手工同步"}
  ```
  不采用 v1 的「逐条白名单」：105 条豁免没有治理意义。基线采用**只降不升的自动收缩**（与 ArchUnit FreezingArchRule 同构）：测试发现实测值小于基线时自动写回，绝不自动放宽。

**验收**
- 新测试通过；在 `meta/core` 临时加一行 `from meta.services.shipment_service import ShipmentService` → 测试红；
- 临时新建 `meta/core/_x.py` 写 `sales_order` → 测试红；
- 现有测试不受影响（未改运行时）。

**回滚**：删除测试与基线文件。

---

## 4. 触发式重构（不排期，不设专项）

| 触发条件 | 动作 | 价值 |
|---|---|---|
| 下次改动冲销/逆向逻辑 | 把 [reversal_primitives.py](file:///d:/filework/excel-to-diagram/meta/core/reversal_primitives.py)（26 个领域 import）下沉到 C1 编排层，内核只留接口 | 一次性削掉 25% 的内核依赖，且修掉「编排逻辑在内核」 |
| 下次修改内核启动流程 | `app_builder` 的 11 处 import 改为 `register_runtime_pack()` | 中：启动期解耦 |
| 某个域首次出现第 2 个跨域消费者 | 才建该域 `facade.py` | 中：避免转发层 |
| 编排入口新增第 3 个调用方 | 收口到统一发布入口 | 中：避免事件多处触发 |
| `action_executor` 因需求必须改 | 顺路把该处的延迟 import 改为钩子（一次只改一处） | 低中，零专项成本 |

**明确不做**：五域 facade、编排目录搬迁、跨域 DML 检查、`≤5` 目标。

---

## 5. 度量

| 指标 | 采集 | 基线 | 约束 |
|---|---|---|---|
| core→services import 行数 | T1 测试 | 105 | 只减不增 |
| core 中业务对象字面量 | T1 测试 | 0 | 保持 0 |
| core 黑名单命中 | T1 测试 | 4（存量白名单内） | 不新增 |
| 域间直接 import | T1 测试 | 存量 | 不新增 |
| 白名单文件条数 | 读 JSON | 1 条基线计数 | 不增长 |

> 存量 6 个黑名单模块中，`CustomerInvoiceService` / `VendorInvoiceMatchService` 属财务侧、冲销原语可能有意调用：先纳入观察，若确属设计意图，再改成 WARNING（见 §7 待确认）。

---

## 6. 与其它工作的关系

- **不依赖**平台声明化（defaults/validations/guards）的后续工作；
- **不阻塞**新业务对象开发：新增 BO 只写 YAML + 领域服务，不需要先改内核；
- 与 `docs/architecture/17-...` 的「平台层声明化」是两条线：17 解决「新 BO/流程少写代码」，本 Spec 解决「内核不再变脏」。

---

## 7. 决策记录

| ADR | 决策 | 理由 |
|---|---|---|
| ADR-1 | 只做逻辑分层，不搬目录 | 324 个文件搬迁的冲突成本 > 收益 |
| ADR-2 | 用「计数棘轮」替代逐条白名单 | 105 条豁免等于没有约束；计数只降不升已足够止损 |
| ADR-3 | 不做全量 facade | api 的 110 个引用约半数是平台能力，facade 只会制造转发层（§4 R1） |
| ADR-4 | 重构等触发点，不立专项 | 88% 是延迟 import，属结构问题；专项改造风险高、短期收益低 |
| ADR-5 | 以测试为契约，文档只解释 | 防文档漂移（§4 R10） |

---

## 8. 待确认

1. `CustomerInvoiceService` / `VendorInvoiceMatchService` 是否允许内核调用：默认为「观察项」，命中时 WARNING 不阻断；确认后决定是否升级为 ERROR。
2. `reversal_primitives` 下沉 C1 的时机：等下一次冲销需求，不单独排期。
