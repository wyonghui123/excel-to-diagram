# P2 立项：动作注册声明化（Action Registration as Declaration）

> 版本：v1.1（2026-11-22，M1 实施后修订）｜状态：M1 已实施
> 关联：`docs/architecture/16-platform-layering-and-domain-partition.md`（阶段 2 触发式清单）、
> `docs/specs/spec-platform-orchestration-integration-2026-11-22.md`（平台层 SSOT 原则）

---

## 0. 实现契约摘要（≤50 行，实现期只读本段）

1. **单一事实**：动作的运行期元数据（description / object_type / category /
   permission / governance / org_scope / preconditions / input_schema /
   output_schema / requires_auth / requires_admin / idempotent /
   operation_type / visibility / async_supported）以 BO YAML 顶层
   `action_runtime:` 为准。
   **与 `actions[]` 分离**：`actions[]` 驱动前端按钮，`action_runtime` 只服务后端
   注册表；把运行期字段塞进 `actions[]` 会凭空生成按钮，故禁止。
2. **代码只留逻辑**：`handler` 用 `module:function` 点号引用，加载期懒导入；
   业务逻辑不进 YAML。
3. **入口不变**：`register_all_bo_actions()` 保留为唯一入口，内部先
   `_register_declared()`，再由存量 Python 注册块补齐。
4. **可回滚**：不做 env 开关；回滚 = `git revert`（声明与 Python 块同一提交迁移）。
5. **等价性硬约束**：迁移前后注册表字段（action_id → 关键字段）必须逐字相同；
   声明测试 + 行数棘轮（3,271 行 / 113 个 register 只减不增）。
6. **门禁**：`platform_check --actions`（YAML→registry 双向一致、
   handler 可导入、无重复 id），新键在 `declaration_consumers` 登记为已消费。
7. **非目标**：不改 handler 业务逻辑、不改 HTTP 路由、不迁平台级动作、
   不做前端按钮生成。

---

## 1. 现状（实测）

| 指标 | 迁移前 | M1 后 |
|---|---|---|
| `meta/services/bo_action_registrations.py` 行数 | 3,515 | **3,271** |
| `registry.register(` 调用数 | 122（≈28 行/动作） | **113** |
| 业务 BO 动作 | ≈106 | ≈106（9 个改由 YAML 声明） |
| 平台级动作（user 6 / enum_type 3 / audit_log 2 / aggregate 2 / change_subscription 2 / version 1 等） | ≈16 | ≈16（保持 Python） |
| 已有 `actions:` 声明的 BO YAML | 12 个 | 12 个（receipt / purchase_order 另加 `action_runtime:`） |

**重复事实**：YAML `actions[]` 已有 `id / name / method / path / description /
action_ref / authorization.permission`；Python 注册块又写一遍 `description /
object_type / category / permission_required / input_schema / output_schema /
requires_auth / idempotent / governance / org_scope / preconditions`。
`metadata_contract` 目前只在两者之间做「存在性 + object_type + permission」弱校验。

**动作最多的对象**：case 15、customer_invoice 11、transfer_order 11、
sales_quotation 10、vendor_invoice 8。

---

## 2. 目标声明结构

在 BO YAML **顶层新增 `action_runtime:`**（不放进 `actions[]`——后者驱动前端按钮，
补全未声明的动作会凭空生成按钮）：

```yaml
actions:                          # 前端按钮（既有，不变）
  - id: receipt_create_vendor_return
    ...
    action_ref: receipt.create_vendor_return

action_runtime:                   # 后端注册表（新增）
  - action_ref: receipt.create_vendor_return
    handler: meta.services.receipt_actions:create_vendor_return_handler
    description: "按已过账收货行生成退货采购订单与退货出库收货草稿"
    permission: receipt:create_vendor_return
    governance: audit              # none / audit / audit_scope
    org_scope: {param_field: org_id}   # 仅 audit_scope
    idempotent: false
    input_schema: {...}            # 内联
    output_schema_ref: action_schemas/receipt_action_output.json   # 或外置引用
```

约定：
- `object_type` 缺省取所在 YAML 的 `id`（receipt / purchase_order），显式覆盖时以声明为准。
- `permission` 在加载期映射为 `permission_required`；`audit_scope` 必须同时给 `org_scope`。
- `input_schema` / `output_schema` 支持内联与 `*_ref`（`meta/schemas/action_schemas/*.json`）；
  同一 schema 在单文件出现 >40 行时强制外置。
- 未知键在加载期直接报错（不静默忽略）。


---

## 3. 加载器设计

`meta/services/bo_action_registrations.py` 只新增一个薄入口：

```
register_all_bo_actions(registry=None)
  ├─ 1. _register_declared(registry)   # → action_runtime_loader.register_declared_actions
  └─ 2. 存量 Python 注册块             # 尚未迁移的动作（每批迁移后删除对应块）
```

`meta/core/action_runtime_loader.py`：

```
load_declarations(schema_dir)   # 文件名升序 + 文件内原序；重复/未知键/缺键即报错
resolve_handler("module:function")
register_declared_actions(registry)
```

规则：
- 声明优先：同 `action_ref` 若仍存在 Python 注册块，后注册会覆盖声明；
  因此迁移完成必须删除 Python 块，由 `platform_check --actions` 反向检查守住。
- 顺序确定：按 schema 文件名字典序 + `action_runtime[]` 原序，避免隐式顺序依赖。
- 懒导入：`handler` 在注册时才 `importlib.import_module`，保留现有懒加载语义，
  不引入顶层循环依赖。
- 不做 env 开关：回滚通过 `git revert`（YAML 声明与 Python 块删除在同一提交内）。


---

## 4. 迁移策略（Strangler，四步）

**M1 试点（9 个动作）— 已实施**：`receipt`（5）+ `purchase_order`（4）。
产出：`action_runtime_loader`、`platform_check --actions` 门禁、`action_runtime` 声明、
声明字段测试、行数棘轮。实测：3,515 → 3,271 行，122 → 113 个 register。

**M2 按域批量 — 已实施**（每批一个 commit，禁止跨域混提交）：

| 批次 | 对象（动作数） | 结果 |
|---|---|---|
| B1 商务 | sales_quotation 13（含行对象 reject）、sales_contract 2、purchase_contract 4、supplier_negotiation 2 = 22 | 已迁 `4e04d74f` |
| B2 履约 | transfer_order 11、transfer_shipment 3、sales_order 4 = 18 | 已迁 `3eb4ba63` |
| B3 财务 | customer_invoice 11、vendor_invoice 8、consignment_consumption 3、consignment_settlement 5 = 27 | 已迁 `eba676f1` / `57bb0c36` / `c92c28d8` |
| B4 执行/治理 | case 15 | 已迁 `3e64ccde` |
| B5 收尾 | change_request 3、service_request 2、requisition 2、inventory_count 1、master_data.merge 2 = 10 | 已迁 `2a9f4c0b` |

M1 + M2 合计 101 个动作声明化。`bo_action_registrations.py` 实测
3,515 → 834 行、122 → 26 个 register。

**M3 平台动作决策 — 已决策**：user / enum_type / audit / aggregate / version /
subscription / batch_save / batch_delete / allocation / amount.recalc /
project_structure_baseline / doc_flow 共 26 个，**保持 Python**（显式注册块）。
理由是它们不挂在业务 BO YAML 上，声明化收益低、破坏面大（详见 §9 的分析）。

**M4 收口 — 已完成**：`bo_action_registrations.py` 中已迁移的注册块全部删除；
棘轮基线收敛至 834 行 / 26 个 register；`metadata_contract` 的修复提示已改为
「在对应 BO YAML 的 action_runtime 声明该动作」。

---

## 5. 风险与对策

| # | 风险 | 对策 |
|---|---|---|
| R1 | 注册顺序变化导致 last-wins 覆盖 | 显式顺序 + 重复 id 门禁 ERROR + 快照对比 |
| R2 | 懒导入改名 / 循环依赖 | 导入失败在启动即报错；门禁做「可导入」检查；保留函数内导入 |
| R3 | JSON Schema 内联导致 YAML 膨胀 | 公共 schema 走 `*_ref`；单文件 >40 行必须外置 |
| R4 | 字段迁移遗漏（如 `preconditions`） | 快照比对字段清单固定为 13 项，逐字相等 |
| R5 | 其他 Agent 正在改同一批 YAML | 按域分批 + 每批只 add 自己的文件；冲突即停 |
| R6 | 回滚成本 | 声明与 Python 块同一提交迁移，回滚 = `git revert`；不引入 env 开关 |

---

## 6. 测试与门禁

新增：
- `meta/tests/test_action_declaration.py`
  - YAML 声明 → 临时 registry，逐字段断言；
  - 重复 `action_ref` 检测；
  - handler 点号引用可导入；
  - 顺序确定性（两次构建结果一致）。
- `meta/tests/test_action_registration_ratchet.py`
  - `bo_action_registrations.py` 行数 ≤ 3,271、`registry.register(` ≤ 113，只减不增。
- `platform_check --actions`：YAML↔registry 双向一致 + handler 可导入 + 无重复。

复用且必须保持通过：`test_bo_action_contract.py`、`test_bo_action_governance.py`、
`test_metadata_contract.py`、`test_declarative_write_paths.py`。

新增 YAML 键需在 `meta/core/declaration_consumers.py` 登记为「已消费」，
否则 `declaration_gate` 报未消费键。

---

## 7. 验收标准

1. M1 后：`receipt` / `purchase_order` 的全部动作由 YAML 声明注册，注册表快照与迁移前完全一致。
2. 每批迁移后：`python d:\filework\test.py --file`（动作相关测试）全绿，`platform_check --all` ERROR 不增加。
3. 行数棘轮：`bo_action_registrations.py` 从 3,515 行单调下降到 ≈300 行（仅剩平台动作表 + 加载器）。
4. 回滚可用：`git revert` 迁移提交后，declaration 与 Python 块同时回退。

---

## 8. 待拍板

1. 平台动作是否最终迁到 `meta/schemas/platform_actions.yaml`（笔者的建议：不迁）。
2. M2 批次顺序是否按「商务 → 履约 → 财务 → 执行」推进（也可先做动作最多的 case 以验证加载器规模）。

---

## 9. 为什么平台动作仍需保留在 Python

「声明化」解决的是**对象生命周期的元数据重复**：同一动作的权限 / 治理 / schema
同时写在 BO YAML 与 Python 两处。平台动作不具备这个前提，硬迁反而制造新问题。

1. **没有对象归属**。`user.authenticate`、`enum_type.create`、`function.aggregate.*`
   不挂在任何 BO YAML 上，`object_type` 为 `*` 或基础设施实体。若为它们新建
   `platform_actions.yaml`，YAML 就从「对象定义」变成「无对象声明中心」，
   与「`meta/schemas/*.yaml` = BO 对象」的约定冲突。
2. **契约来源不同**。平台动作的契约是 HTTP 路由 + 鉴权码 + 审计，
   不是字段 / 状态机 / 单据流；这些信息在 YAML 里没有对应块可承载，
   只能另造一套键，等于自建第三份事实。
3. **迁移收益低、破坏面大**。平台动作数量少（≈16）且稳定，不随业务迭代变化；
   迁移动机（消除双写）几乎为零，却要改鉴权、登录、枚举 CRUD 等启动关键路径，
   失败面覆盖整个应用。
4. **跨对象 / 基础设施动作同理**。`master_data.merge.*`、`function.*` 这类
   跨对象或平台能力动作，即使有 `object_type`，也不属于单一对象的生命周期，
   建议继续留在 Python（与本条同口径）。

**边界准则**（后续评审按此判定）：
- 有 BO YAML、且属于该对象生命周期 → 写入该 YAML 的 `action_runtime`；
- 跨对象转化 / 联动（如 `purchase_order.create_internal_so`）→ 仍可声明在
  发起方对象 YAML（通过 `object_type` 显式覆盖），因为它有明确归属对象；
- 无 BO YAML 的基础设施动作（user / enum_type / audit / aggregate / version /
  change_subscription）→ 保持 Python 显式注册。

