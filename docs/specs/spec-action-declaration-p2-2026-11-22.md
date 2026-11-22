# P2 立项：动作注册声明化（Action Registration as Declaration）

> 版本：v1（2026-11-22）｜状态：待评审
> 关联：`docs/architecture/16-platform-layering-and-domain-partition.md`（阶段 2 触发式清单）、
> `docs/specs/spec-platform-orchestration-integration-2026-11-22.md`（平台层 SSOT 原则）

---

## 0. 实现契约摘要（≤50 行，实现期只读本段）

1. **单一事实**：动作的运行期元数据（description / object_type / category /
   permission / governance / org_scope / preconditions / input_schema /
   output_schema / requires_auth / requires_admin / idempotent /
   operation_type / visibility / async_supported）以 BO YAML 的 `actions[]` 为准。
2. **代码只留逻辑**：`handler` 用 `module:function` 点号引用，加载期懒导入；
   业务逻辑不进 YAML。
3. **入口不变**：`register_all_bo_actions()` 保留为唯一入口，内部改为
   「YAML 声明优先 → 平台动作覆盖表兜底」。
4. **可回滚**：`ACTION_DECL_LOADER`（env_flags，默认开）关闭后回到纯 Python 注册。
5. **等价性硬约束**：迁移前后注册表快照（action_id → 关键字段）必须逐字相同；
   快照测试 + 行数棘轮（3,415 行 / 122 个 register 只减不增）。
6. **门禁**：新增 `platform_check --actions`（YAML↔registry 双向一致、
   handler 可导入、无重复 id），接入 `declaration_consumers` 消费登记。
7. **非目标**：不改 handler 业务逻辑、不改 HTTP 路由、不迁平台级动作、
   不做前端按钮生成。

---

## 1. 现状（实测）

| 指标 | 数值 |
|---|---|
| `meta/services/bo_action_registrations.py` 行数 | **3,415** |
| `registry.register(` 调用数 | **122**（≈28 行/动作） |
| 业务 BO 动作 | ≈106 |
| 平台级动作（user 6 / enum_type 3 / audit_log 2 / aggregate 2 / change_subscription 2 / version 1 等） | ≈16 |
| 已有 `actions:` 声明的 BO YAML | 12 个（inventory_count / inventory_adjustment / receipt / change_event / demand_trace_graph / delivery_ledger / party_archive / party_internal / org_sales_org / org_legal_entity / line_type / document_type） |

**重复事实**：YAML `actions[]` 已有 `id / name / method / path / description /
action_ref / authorization.permission`；Python 注册块又写一遍 `description /
object_type / category / permission_required / input_schema / output_schema /
requires_auth / idempotent / governance / org_scope / preconditions`。
`metadata_contract` 目前只在两者之间做「存在性 + object_type + permission」弱校验。

**动作最多的对象**：case 15、customer_invoice 11、transfer_order 11、
sales_quotation 10、vendor_invoice 8。

---

## 2. 目标声明结构

在既有 `actions[]` 条目上**扩展**运行期字段（不新建平行文件，避免第三份事实）：

```yaml
actions:
  - id: receipt_create_vendor_return
    name: 生成采购退货
    type: action
    method: POST
    path: "/api/v1/receipts/{id}/create-vendor-return"
    description: "按已过账收货行生成退货采购订单与退货出库收货草稿"
    action_ref: receipt.create_vendor_return
    authorization:
      permission: receipt:create_vendor_return
    runtime:                      # ← 新增：运行期元数据
      handler: meta.services.receipt_actions:receipt_create_vendor_return_handler
      object_type: receipt        # 缺省取所在 YAML 对象的 id
      category: business
      governance: audit           # none / audit / ...
      operation_type: action      # action / function
      requires_auth: true
      requires_admin: false
      idempotent: true
      visibility: normal
      async_supported: false
      org_scope: {mode: direct, field: inventory_org_id, function: inventory, write_check: true}
      preconditions: []
      input_schema_ref: action_schemas/receipt_create_vendor_return.in.json
      output_schema_ref: action_schemas/demand_output.json
```

约定：
- `runtime` 子块集中放运行期字段，既有消费方（前端、路由生成）不受影响。
- `input_schema` / `output_schema` 支持内联（小 schema）与 `*_ref`
  （`meta/schemas/action_schemas/*.json`，复用 `_demand_output_schema` 等公共 schema）。
- `permission` 缺省时按 v249 规则由 `action_ref` 推导（`{bo}:{action}`，
  `list/query/view → read`），不再允许双段码。

---

## 3. 加载器设计

`meta/services/bo_action_registrations.py` 收缩为三个部分：

```
register_all_bo_actions(registry=None)
  ├─ 1. _register_declared(registry)      # 遍历 schema，按 actions[].runtime 注册
  ├─ 2. _register_platform(registry)      # 平台动作覆盖表（本期保留，显式枚举）
  └─ 3. _apply_legacy_overrides(registry) # 兜底：YAML 尚无 runtime 的存量动作
```

规则：
- 声明优先：同一 `action_ref` 同时出现在 YAML 与兜底表时，YAML 生效并记 WARNING；
  两者字段不一致视为门禁 ERROR。
- 顺序确定：按 schema 文件名字典序 + `actions[]` 原序注册；平台动作最后注册。
  避免「后注册覆盖前注册」带来的隐式顺序依赖。
- 懒导入：`handler` 在注册函数内部 `importlib.import_module`，保留现有懒加载语义，
  不引入顶层循环依赖。
- 关闭开关：`ACTION_DECL_LOADER=0` 时跳过第 1 步，行为等于迁移前。

---

## 4. 迁移策略（Strangler，四步）

**M1 试点（9 个动作）**：`receipt`（5）+ `purchase_order`（4）。
产出：加载器、`--actions` 门禁、`runtime` 声明、注册表快照测试、行数棘轮。
验收：注册表快照与迁移前逐字相同；相关动作测试全绿。

**M2 按域批量**（每批一个 commit，禁止跨域混提交）：

| 批次 | 对象（动作数） | 备注 |
|---|---|---|
| B1 商务 | sales_quotation 10、sales_contract 2、purchase_contract 4、supplier_negotiation 2 | 审批决策动作先迁 |
| B2 履约 | transfer_order 11、transfer_shipment 3、sales_order 4、receipt 已迁 | 跨对象动作（如 create_from_schedule）单独标注 |
| B3 财务 | customer_invoice 11、vendor_invoice 8、consignment_settlement 5、consignment_consumption 3 | 金额动作带 `idempotent` + `preconditions` |
| B4 执行/治理 | case 15、change_request 3、project_structure_baseline 2、inventory_count 1 | case 动作最多，最后做 |

**M3 平台动作决策**：user / enum_type / audit_log / aggregate / version /
change_subscription 共 ≈16 个，推荐**保持 Python**（`_register_platform` 显式表），
理由是它们不挂在业务 BO YAML 上，声明化收益低、破坏面大。

**M4 收口**：删除 `bo_action_registrations.py` 中已迁移的 106 个注册块；
棘轮基线下调；`metadata_contract` 的修复提示改为「在 BO YAML 的 actions[].runtime 声明」。

---

## 5. 风险与对策

| # | 风险 | 对策 |
|---|---|---|
| R1 | 注册顺序变化导致 last-wins 覆盖 | 显式顺序 + 重复 id 门禁 ERROR + 快照对比 |
| R2 | 懒导入改名 / 循环依赖 | 导入失败在启动即报错；门禁做「可导入」检查；保留函数内导入 |
| R3 | JSON Schema 内联导致 YAML 膨胀 | 公共 schema 走 `*_ref`；单文件 >40 行必须外置 |
| R4 | 字段迁移遗漏（如 `preconditions`） | 快照比对字段清单固定为 13 项，逐字相等 |
| R5 | 其他 Agent 正在改同一批 YAML | 按域分批 + 每批只 add 自己的文件；冲突即停 |
| R6 | 回滚成本 | `ACTION_DECL_LOADER=0` 一个开关回到现状；M4 前不删兜底表 |

---

## 6. 测试与门禁

新增：
- `meta/tests/test_action_declaration.py`
  - YAML 声明 → 临时 registry，逐字段断言；
  - 重复 `action_ref` 检测；
  - handler 点号引用可导入；
  - 顺序确定性（两次构建结果一致）。
- `meta/tests/test_action_registration_ratchet.py`
  - `bo_action_registrations.py` 行数 ≤ 3,415、`registry.register(` ≤ 122，只减不增。
- `platform_check --actions`：YAML↔registry 双向一致 + handler 可导入 + 无重复。

复用且必须保持通过：`test_bo_action_contract.py`、`test_bo_action_governance.py`、
`test_metadata_contract.py`、`test_declarative_write_paths.py`。

新增 YAML 键需在 `meta/core/declaration_consumers.py` 登记为「已消费」，
否则 `declaration_gate` 报未消费键。

---

## 7. 验收标准

1. M1 后：`receipt` / `purchase_order` 的全部动作由 YAML 声明注册，注册表快照与迁移前完全一致。
2. 每批迁移后：`python d:\filework\test.py --file`（动作相关测试）全绿，`platform_check --all` ERROR 不增加。
3. 行数棘轮：`bo_action_registrations.py` 从 3,415 行单调下降到 ≈300 行（仅剩平台动作表 + 加载器）。
4. `ACTION_DECL_LOADER=0` 时测试同样通过（证明回滚可用）。

---

## 8. 待拍板

1. `runtime` 子块命名（备选：`impl:` / `execution:`）——影响 YAML 可读性，不影响加载器。
2. 平台动作是否最终迁到 `meta/schemas/platform_actions.yaml`（笔者的建议：不迁）。
3. M2 批次顺序是否按「商务 → 履约 → 财务 → 执行」推进（也可先做动作最多的 case 以验证加载器规模）。
