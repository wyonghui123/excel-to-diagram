# 质量检验 P0 实施任务（2026-11-22）

> 唯一设计依据：`docs/specs/spec-quality-inspection-p0-2026-11-21.md` v3.3（§17.13 落地级、§17.15 字段级）。
> 本文件只做**任务拆分与验收口径**，字段细节一律回查 spec，不在此复述。
> 执行规则：文件写入用 Write/Edit；测试唯一入口 `python d:\filework\test.py`（禁 pytest）；不自动 git commit。

---

## 0. 执行契约（动手前只读本段）

1. **5 个新对象**：`inspection_characteristic` / `inspection_plan` / `inspection_plan_line` / `inspection` / `inspection_line`。
2. **表名**：`inspection_characteristics` / `inspection_plans` / `inspection_plan_lines` / `inspections` / `inspection_lines`（spec §3.1 为唯一真源；早期 `quality_inspection_*` 命名已废弃）。
3. **字段口径**：严格按 spec §17.15.3–.8；枚举一律 `type: string + enum_values`；数量一律 `type: number`；派生数量用 `computed: true + computation.type: formula`。
4. **种子改走 migration**：`meta/seeds/` 只放平台级特殊种子（pricing/reverse_policy），本模块用 `v344__quality_inspection_seed.py`（参照 `v337__transfer_order_seed.py`）。spec §17.13.1 的 `meta/seeds/quality.yaml` 不建。
5. **事务归属**：领域服务不自开事务，`conn` 由调用方（API / ReceiptService）传入。
6. **禁止**：新建通用规则引擎、`inspection_sample` 表、独立序列关联表、`inspection.case_id`、`posting_state`、`inspected_qty`、`scope_key`。
7. **服务物料**：`item_type='service'` 不建检验单（spec §17.15.16，D11）。

---

## 1. 任务表

| # | 波次 | 任务 | 文件 | 内容要点 | 验收 |
|---|---|---|---|---|---|
| T1 | W1 | 检验项对象 | 新建 `meta/schemas/inspection_characteristic.yaml` | §17.15.3 全部字段；`org_scope: {mode: global}`；`uq: code`；list/form/detail + 权限 | 加载无 `UnknownFieldTypeError`；插入重复 code 失败 |
| T2 | W1 | 计划头 + 行 | 新建 `meta/schemas/inspection_plan.yaml`、`inspection_plan_line.yaml` | §17.15.4–.5；`document` 六字段；`numbering`（`type_table`）；`states`（draft/approved/on_hold/obsolete）；`approved_scope_key` 可空唯一；`child_sections` | 同范围仅一个 approved；两行 NULL 允许 |
| T3 | W1 | 检验单 + 行 | 新建 `meta/schemas/inspection.yaml`、`inspection_line.yaml` | §17.15.6–.7；5 个派生/快照字段；3 个 virtual；`states` + `rules.state_transition` + `ui_actions`；索引总表 | 枚举 CHECK 生效；`source_key` 重复插入失败 |
| T4 | W2 | 物料开关 | 改 `meta/schemas/items.yaml`；新建 `meta/migrations/v344a__items_inspection_required.py` | 声明 `inspection_required`（boolean，默认 false）；`ALTER TABLE items ADD COLUMN inspection_required INTEGER NOT NULL DEFAULT 0` + 索引；幂等 | 列存在且默认 0；重复跑不报错 |
| T5 | W2 | 种子 | 新建 `meta/migrations/v344__quality_inspection_seed.py` | ① 头类型 `QPL_STD`/`QIN_STD` + numbering 模式；② 枚举类型 `quality_inspection_mode`/`quality_no_plan_policy`；③ 控制参数 def+value（默认 inherit/block）；④ `case_type=quality`；⑤ 权限 9 条（单段 `inspection:*`）；⑥ 菜单（可 `skip_auto_menu`，仅声明） | 连跑两次终态一致；控制参数可被解析器读到 |
| T6 | W3 | 判定纯函数 | 新建 `meta/services/quality_decision.py` | `evaluate_line`（数值/文本/布尔/日期）、`aggregate_result`、`map_disposition`（fail→合法处置校验）、`validate_complete` | 单测覆盖 4 种 data_type 与 6 种处置 |
| T7 | W3 | 检验服务 | 新建 `meta/services/quality_inspection_service.py` | §17.13.4 六个契约：`resolve_plan` / `create_from_receipt` / `create_manual` / `save_results` / `complete` / `cancel` / `void_for_source`；`QualityError`；幂等与锁顺序 `inspection→batch→serial` | 幂等命中返回原单；终态清 `active_scope_key` |
| T8 | W3 | 闸门服务 | 新建 `meta/services/quality_gate_service.py` | `assert_quality_releasable(batch/serial, action)`；`assert_status_transfer_allowed(from,to,reason,user)`；`RELEASABLE_ONLY={issue,consume,ship}`、`FREE_PASS={transfer_out,transfer_in,count,scrap}` | 未授权转可用抛 `QUALITY_OVERRIDE_FORBIDDEN`；缺理由抛 400 |
| T9 | W4 | API | 新建 `meta/api/quality_inspection_api.py` | 8 个端点（list/get/create-from-receipt/create-manual/save-results/start/complete/cancel），权限与异常映射 | 端点注册成功；错误码映射与 §17.13.4 一致 |
| T10 | W4 | 收货接线 | 改 `meta/services/receipt_service.py` | `post` 同事务、库存分录之前建检；**服务行过滤之后**（T0-25）；`item_type='goods'` + 有库存落点；`no_plan_policy=block` 时回滚 | 收货失败回滚无孤儿检验；重复过账幂等 |
| T11 | W5 | 库存/关批闸门 | 改 `meta/services/inventory_guard_service.py`、`meta/services/inventory_adjustment_service.py`、`meta/services/batch_service.py` | `resolve_*` 增 `movement_type` 并只对 `RELEASABLE_ONLY` 断言；`status_transfer` 前置授权断言；`inspection` 批次禁止关闭 | 投料/发货/关批拦 `inspection`；调拨/盘点/报废放行 |
| T12 | W6 | 测试 | 新建 `meta/tests/test_quality_decision.py`、`test_quality_inspection_service.py`、`test_quality_gate.py`、`test_quality_inspection_api.py`、`test_receipt_quality_hook.py`、`test_quality_schema_contract.py`、`meta/tests/e2e/test_quality_inspection_e2e.py` | spec §17.7 + §17.15.14 用例；E2E 主链 + 负例 | 见 §3 验收命令 |
| T13 | W7 | 回归与 T0 回填 | 改 spec §17.10/§17.15.13 结论列 | 跑完 T0-17..25，结论回填 | 无未关闭 T0（允许带明确 fallback） |
| T14 | W7 | 拒收议题接线 | 改 `meta/services/quality_inspection_service.py`、`meta/api/quality_inspection_api.py` | `complete` fail 时自动建 `case_type=QUALITY` 议题（one-per-inspection 幂等）；API 注入 `CaseService(ds)`；下游失败仅告警不回滚判定 | 单测断言来源与类型；`--failed` 零失败 |

---

## 2. 波次出口（不跨波次攒问题）

| 波次 | 出口 |
|---|---|
| W1 | `python d:\filework\test.py --file meta/tests/test_meta_loader.py`（或等价加载用例）通过；5 个 YAML 可加载 |
| W2 | `v344a`/`v344` 连跑两次幂等；`items.inspection_required` 可读；控制参数可解析 |
| W3 | `test.py --file meta/tests/test_quality_decision.py` + `test_quality_inspection_service.py` 通过 |
| W4 | API 路由可访问；`create_manual` → `complete` 全链通过 |
| W5 | `test_quality_gate.py` + 收货集成用例通过 |
| W6 | `test.py --file meta/tests/e2e/test_quality_inspection_e2e.py` 通过 |
| W7 | `test.py --failed` 串行确认零失败 |

---

## 3. 验收命令（唯一入口）

```powershell
python d:\filework\test.py --file meta/tests/test_quality_decision.py
python d:\filework\test.py --file meta/tests/test_quality_inspection_service.py
python d:\filework\test.py --file meta/tests/test_quality_gate.py
python d:\filework\test.py --file meta/tests/test_quality_inspection_api.py
python d:\filework\test.py --file meta/tests/test_quality_schema_contract.py
python d:\filework\test.py --file meta/tests/e2e/test_quality_inspection_e2e.py
python d:\filework\test.py --failed
```

---

## 4. 已知风险与处置

| 风险 | 处置 |
|---|---|
| T0-22：formula 是否支持头对象未验 | 若不支持，`accepted_qty/rejected_qty` 降级为服务写物理列（spec §17.1.2 fallback），不改字段名 |
| T0-19：`numbering.type_table` 取号未验 | 失败则改 `fallback_sequence_code` + 迁移插 `number_sequences` |
| 收货建检位置错误（先建后过滤） | 建检严格放在服务行过滤之后，并加断言（T0-25） |
| `quality_status` 被跨组织调拨洗白 | 批次重建路径复制 `quality_status`（T0-16） |
| 枚举 CHECK 事后加值需重建表 | 已按 D3 一次写全（含 `production`） |

---

## 5. 明确不做

1. 抽样/AQL/跳批（P1，仅字段预留）。
2. 工序检/首件检（P1，前置缺 `work_order_operation_report`）。
3. 服务验收 `acceptance`（P1）。
4. 自动退货/报废/返工过账、CAPA/8D、电子签名、文档培训审计。
5. 通用规则引擎、`inspection_skip` 表、独立序列关联表。

---

## 6. 追加任务（PM 已确认，2026-11-22 执行）

> 依据 spec §18 的研究结论；按 A1/B1/C1 采纳，纳入 P0。

| # | 前置 | 交付 | 关键点 | 验收 | 状态 |
|---|---|---|---|---|---|
| T15 | spec §18.1 | 序列质量状态释放闸门 | `SerialNumberService.change_quality_status` 内接 `assert_status_transfer_allowed`；拦截器传 `override`（`quality_inspection:override_release`）与理由 | inspection/blocked→unrestricted 无授权 403；有授权无理由 400；内部库存移动不受影响 | 已完成 |
| T16 | spec §18.2（T6 属 P0） | `quality_rollup.py` + 序列冻结/释放联动 | `recompute_batch_quality(batch_id)`；lot 模式 batch→serial 复制；序列判定后 rollup | 测试矩阵 #7 通过；序列化批次无「批次已拦、单件可发」路径 | 已完成 |
| T17 | spec §18.3 | E2E fail→case 覆盖 | `seed_e2e_quality` 补 `case_types('QUALITY')`；断言 fail 判定 200 + rejected + `case_id` | 下游失败不阻断判定；单测契约保持 | 已完成 |

> §18.4（快照前向引用）结论为「无需动作」，不列任务。
> 实现补充：`CaseService.next_case_no` 预取编号（事务外），`quality_case_executors` 注册 QUALITY 处置动作执行器（no-op，满足 case_kernel L12）。
