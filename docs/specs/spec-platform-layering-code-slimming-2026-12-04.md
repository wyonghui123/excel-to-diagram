# 平台分层治理：代码瘦身与解耦实施方案（防回归版）

> 状态：**待评审，不实施**
> 日期：2026-12-04
> 性质：纯结构化改造（搬代码 / 改导入 / 加守卫），不改业务行为、不改表结构、不改路由语义
>
> 关联：
> - 域轴 Spec：[spec-platform-layering-domain-axis-refinement-2026-12-04.md](file:///d:/filework/excel-to-diagram/docs/specs/spec-platform-layering-domain-axis-refinement-2026-12-04.md)（T1–T8 已落地）
> - 分层真源：[layering_baseline.json](file:///d:/filework/excel-to-diagram/meta/tests/layering_baseline.json)
> - 契约层：[meta/core/contracts/](file:///d:/filework/excel-to-diagram/meta/core/contracts)
> - 守卫：[test_layering_contract.py](file:///d:/filework/excel-to-diagram/meta/tests/test_layering_contract.py)、[test_frontend_layering_guard.py](file:///d:/filework/excel-to-diagram/meta/tests/test_frontend_layering_guard.py)

---

## 0. 一句话结论与实施顺序

代码量不是问题，**集中度和隐式跨域调用**才是。本方案先加「行数棘轮」把现状钉死，再按「先零风险、后结构拆分」的顺序推进：

```
T9  行数棘轮（只减不增）              ← 必须先做，否则后面边拆边涨
T10 D08→D03 清零（改域归属，零代码）   ← 1 条
T11 D03→D08 清零（契约端口化）         ← 13 条，全部是函数内延迟导入
T12 vendor_invoice_match_service 拆分  ← 3,201 行 / 116 方法
T13 bo_api 拆分                        ← 4,818 行 / 5 个 Blueprint
T14 前端 common 四个大组件拆分          ← 需先获 T5 第二批授权
T15 useMetaList.js 拆分                ← 2,456 行 / 13 个 spec 已覆盖
T16 ComponentComparison / AADiagram 调研 ← 只调研，不排期
```

**硬规则**：每个任务独立 commit；拆分必须保持「对外符号、导入路径、域归属、路由表」四项不变；守卫基线只允许下降。

---

## 1. 本轮实测快照（方案依据）

### 1.1 域间违例：14 条（全部实测，非估计）

口径：复用 `test_layering_contract._iter_top_level_services / _import_targets / _match_domain`，「文件」指 `meta/services/*.py` 顶层模块。

**D03 → D08（13 条，全部是函数内延迟导入，运行时无环）**

| # | 源文件（D03） | 行号 | 目标符号（D08） | 调用形态 |
|---|---|---|---|---|
| 1 | `customer_consignment_actions.py` | 54 | `CustomerInvoiceService` | 函数内导入 |
| 2 | `customer_consignment_actions.py` | 122 | `CustomerInvoiceError` | 函数内导入（异常捕获） |
| 3 | `internal_iso_match_service.py` | 40 | `VendorInvoiceMatchService` | property 内导入 |
| 4 | `internal_iso_return_service.py` | 32 | `CustomerInvoiceService` | property 内导入 |
| 5 | `internal_iso_return_service.py` | 41 | `VendorInvoiceMatchService` | property 内导入 |
| 6 | `reversal_primitives.py` | 544 | `CustomerInvoiceService.release_billed_for_invoice` | 函数内导入 |
| 7 | `reversal_primitives.py` | 554 | `CustomerInvoiceService.cancel_schedules_for_invoice` | 函数内导入 |
| 8 | `reversal_primitives.py` | 562 | `CustomerInvoiceService.write_doc_flow_for_invoice` | 函数内导入 |
| 9 | `reversal_primitives.py` | 570 | `CustomerInvoiceService.recompute_billing_for_invoice` | 函数内导入 |
| 10 | `reversal_primitives.py` | 582 | `VendorInvoiceMatchService.write_red_edges_for_red_doc` | 函数内导入 |
| 11 | `reversal_primitives.py` | 719 | `CustomerInvoiceService.create_red_document` | 函数内导入 |
| 12 | `reversal_primitives.py` | 731 | `VendorInvoiceMatchService.create_red_document` | 函数内导入 |
| 13 | `reversal_primitives.py` | 754 | `GrirAccrualService.create_reversal_run` | 函数内导入 |

**D08 → D03（1 条，顶层导入）**

| 源文件（D08） | 行号 | 目标（D03） | 形态 |
|---|---|---|---|
| `vendor_invoice_charge_allocation_service.py` | 37 | `allocation_service`（`AllocationError/AllocationService/plan_floor`） | **模块顶层导入** |

> 关键结论：13 条 D03→D08 全是运行期延迟导入，说明作者已在规避环；**改成契约解析不改变导入时序语义**，回归面可控。

### 1.2 大文件结构（拆分依据，均为实测行数）

| 文件 | 行数 | 结构要点 |
|---|---|---|
| `meta/services/vendor_invoice_match_service.py` | 3,201 | 模块级工具 L1–450；`VendorInvoiceMatchService` L450–3194，**116 个方法**；单类聚合加载/校验/匹配/排程/红字/调整/落库 |
| `meta/api/bo_api.py` | 4,818 | 5 个 Blueprint：`bo_bp`(L35)、`meta_v2_bp`(L36)、`role_v2_bp`(L3894)、`permission_rule_v2_bp`(L4216)、`permission_set_v2_bp`(L4223)；约 80 条路由 |
| `meta/services/query_service.py` | 见基线 | 查询编排（P1，本方案只登记不拆） |
| `src/components/common/MetaListPage/MetaListPage.vue` | 3,213 | 列表页壳 + 工具栏 + 表格 + 弹窗装配 |
| `src/components/common/DetailPage/DetailPage.vue` | 2,372 | 详情页壳 + 分段渲染 |
| `src/components/common/ImportDialog/ImportDialog.vue` | 2,210 | 导入向导全流程 |
| `src/components/common/ObjectPage/AssociationSection.vue` | 2,196 | 关联区块（另有 `DetailPage/AssociationSection.vue` 仅 98 行，勿混） |
| `src/composables/useMetaList.js` | 2,456 | 列表状态机（13 个 spec 覆盖） |
| `src/views/ComponentComparison.vue` | 9,147 | 图表对比工具（P2，不排期） |

`vendor_invoice_match_service` 方法分组（行区间已实测，可直接作为拆包边界）：

| 组 | 行区间 | 方法数（约） | 建议落点 |
|---|---|---|---|
| 加载/读模型 | 453–718 | 27 | `base.py` |
| 匹配参数/容差/模式 | 729–928 | 10 | `policies.py` |
| 主流程 match/submit/post/cancel | 931–1114 | 8 | `lifecycle.py` |
| 排程生成 | 1116–1327 | 8 | `schedules.py` |
| override/重复/异常 | 1336–1467 | 4 | `adjustments.py` |
| 校验（税/费用/锚点/来源/方向/币种/汇率/信用/供应商/金额/UOM） | 1470–1974 | 24 | `validation.py` |
| 行匹配核心 + 边写入 | 1976–2649 | 18 | `matching.py` |
| 红字/调整/冲销 | 2652–3059 | 15 | `adjustments.py` |
| 落库/编号/审计 | 3061–3194 | 7 | `persistence.py` |

### 1.3 现有守卫覆盖（回归验证清单）

| 改造对象 | 已有测试 |
|---|---|
| 域注册/违例棘轮 | `meta/tests/test_layering_contract.py`（21 passed） |
| vendor invoice | `meta/tests/services/test_vendor_invoice_match.py`、`meta/tests/service/test_vendor_invoice_match_gaps.py`、`.../test_consignment_settlement_match.py`、`.../test_customer_consignment_invoice_flow.py` |
| bo_api | `meta/tests/api/test_bo_api.py`、`test_bo_api_granular.py`、`test_bo_api_openapi.py`、`test_bo_api_value_help_guard.py` |
| useMetaList | `src/composables/__tests__/useMetaList.*.spec.js`（13 个） |
| MetaListPage | `src/components/common/MetaListPage/__tests__/*.spec.js`（2 个） |
| ImportDialog | `src/components/common/ImportDialog/__tests__/ImportDialog.spec.js` |
| DetailPage | `src/components/common/DetailPage/__tests__/detail_page_l1_l3.spec.js` |
| AssociationSection | `src/components/common/ObjectPage/__tests__/ObjectPage.association.spec.js` |

---

## 2. 不变式（每个任务都必须满足）

1. **域归属不变**：拆分后每个模块仍命中同一 domain；`domains.order` 与 `module_patterns` 不因拆分而新增宽前缀。
2. **对外符号不变**：原模块导出的类/函数/常量/异常名全部保持可导入（façade re-export）。
3. **导入路径不变**：外部代码 `from meta.services.vendor_invoice_match_service import X` 不改；`bo_api` 的 Blueprint 名不改。
4. **路由表不变**：拆分前后 `url_map` 的 `rule + methods + endpoint` 集合完全一致。
5. **单任务可回滚**：一个任务一个 commit，revert 即恢复。
6. **不为行数机械拆**：没有明确职责边界的文件不拆（如 `query_service`），只登记。
7. **守卫只降不升**：`domain_violations`、前端 frozen 集合、行数基线均只允许下降。

---

## 3. 任务拆解

### T9 行数棘轮（前置，必须先做）

**目标**：把 429 个 service + api/core + 前端 src 的现有行数冻结，新增文件设上限，任何增长立即失败。

**交付**：
- 新增 `meta/tests/code_size_baseline.json`：`{"updated_at": "...", "limits": {"new_file": 800, "growth": 0}, "files": {"meta/services/vendor_invoice_match_service.py": 3201, ...}}`。
- 新增 `meta/tests/test_code_size_ratchet.py`：
  - 扫描范围：`meta/services/**/*.py`、`meta/api/**/*.py`、`meta/core/**/*.py`、`src/**/*.{js,vue}`。
  - 排除：`meta/tests/**`、`**/__tests__/**`、`dist/**`、生成物目录。
  - 断言 A：基线内文件 `当前行数 <= 基线值`；
  - 断言 B：基线外新文件 `行数 <= 800`；
  - 失败消息输出 `path / actual / limit / 建议`。
- 基线一次性生成（离线脚本，不入库）。基线必须包含**所有当前 >800 行的文件精确值**，否则首跑即红。

**风险**：
- 既有 48 个 >800 行 service、40 个 >500 行 common 组件会立刻进入「不可增长」状态 → 这是预期，但会让并行开发分支 rebase 时容易冲突。缓解：`updated_at` 只改时间不改数值；冲突时以「取较小值」为解。
- 误伤迁移/生成脚本。缓解：排除列表显式白名单，不按目录模糊排除。

**验证**：
```
python d:\filework\test.py --file meta/tests/test_code_size_ratchet.py
python d:\filework\test.py --file meta/tests/test_layering_contract.py
```

---

### T10 D08→D03 清零：`allocation_*` 归 X3（零代码改动）

**依据**：`allocation_service.py` 只 import `meta.core`，是纯分配内核；被 D01（`sales_order_header_discount_service`）、D08（`vendor_invoice_charge_allocation_service`）共用。放在 D03 是历史误分类。

**改动**：
1. `layering_baseline.json`：把 `"^allocation_"` 从 `D03.module_patterns` 移到 `X3.module_patterns`。
2. `domains.ports` 增加端口说明（可选）：
   ```json
   {"id": "allocation_kernel", "from": "*", "to": "X3",
    "modules": ["allocation_service", "allocation_apply"],
    "direction": "one_way", "note": "分配内核，无域依赖"}
   ```
3. `domain_violations["D08->D03"]` 由 1 改为 0；删除该 key。
4. `baseline_meta.domain_violations.reason` 同步为「D08→D03 已清零」。

**影响面核查（已实测）**：
- `allocation_apply.py` 仅在函数内 import `allocation_service`（L39），二者同归 X3 后不产生边。
- `X3` 的既有守卫 `test_x3_has_no_domain_imports` 会扫描 `allocation_*`，实测其无 `meta.services` 依赖，安全。
- D03 内部若无其他文件 import `allocation_*`，`D03→X3` 边不会新增；即使新增也不在禁止集合内。

**回归风险**：低。唯一风险是 `test_finance_domain_split` 或 `FINANCE_*_MODULES` 常量是否断言 `allocation_` 属于 D03——需跑测试确认。

**验证**：
```
python d:\filework\test.py --file meta/tests/test_layering_contract.py
python d:\filework\test.py --file meta/tests/services/test_vendor_invoice_match.py
python d:\filework\test.py --file meta/tests/service/test_consignment_settlement_match.py
```

---

### T11 D03→D08 清零：财务交易契约端口化（13 条）

**设计**：沿用 T8 已落地的 `meta/core/contracts` 运行时解析模式，新增 3 个解析器 + 1 个异常判定，**不新增 import 图边**（契约在 `meta.core`，不在域扫描范围）。

**契约新增（`meta/core/contracts/finance.py`）**：
```python
def vendor_invoice_match_service(ds):
    return _resolve('meta.services.vendor_invoice_match_service',
                    'VendorInvoiceMatchService')(ds)

def grir_accrual_service(ds):
    return _resolve('meta.services.grir_accrual_service',
                    'GrirAccrualService')(ds)

def is_customer_invoice_error(exc):
    return _resolve('meta.services.customer_invoice_service',
                    'CustomerInvoiceError') and isinstance(exc, ...)

def customer_invoice_error_types():
    return (_resolve(..., 'CustomerInvoiceError'),)
```
> `customer_invoice_service(ds)` 已存在，直接复用。

**逐文件改造（13 处）**：

| 文件 | 改法 | 注意 |
|---|---|---|
| `customer_consignment_actions.py` L54 | `finance_contracts.customer_invoice_service(ds)` | 保留局部变量名与调用参数 |
| 同上 L122 | `except finance_contracts.customer_invoice_error_types()` | 原为 `except CustomerInvoiceError`；元组形式可 `except` |
| `internal_iso_match_service.py` L40 | property 改为 `finance_contracts.vendor_invoice_match_service(self.ds)` | 缓存语义不变（`_match_service` 仍只建一次） |
| `internal_iso_return_service.py` L32/L41 | 两个 property 改契约 | 保持 `_customer_invoice_service` / `_vendor_invoice_service` 缓存字段 |
| `reversal_primitives.py` L544/554/562/570/719 | `finance_contracts.customer_invoice_service(ds).<method>(...)` | 只替换构造，方法名/参数不动 |
| `reversal_primitives.py` L582/731 | `finance_contracts.vendor_invoice_match_service(ds).<method>(...)` | 同上 |
| `reversal_primitives.py` L754 | `finance_contracts.grir_accrual_service(ds).create_reversal_run(...)` | 同上 |

**基线**：`domain_violations["D03->D08"]` 13 → 0，删除该 key；`baseline_meta` reason 更新。

**回归风险与缓解**：

| 风险 | 说明 | 缓解 |
|---|---|---|
| 异常捕获失效 | 契约返回动态类，`except` 必须用元组或 `is_customer_invoice_error()` | 统一提供 `customer_invoice_error_types()`；补一条单测断言捕获生效 |
| 循环导入时序 | 契约在函数内 `importlib.import_module`，与现有延迟导入一致 | 不在模块顶层解析；保持 property/函数内调用 |
| 接口漂移 | 契约按类名解析，改名会运行时才炸 | 契约内断言类存在并抛 `ImportError` 语义错误；加契约冒烟测试 |
| 测试 monkeypatch | 现有测试可能 patch `meta.services.customer_invoice_service.CustomerInvoiceService` | 契约每次调用重新解析模块对象，patch 仍生效；跑全部相关测试确认 |

**验证**：
```
python d:\filework\test.py --file meta/tests/test_layering_contract.py
python d:\filework\test.py --file meta/tests/service/test_customer_consignment_invoice_flow.py
python d:\filework\test.py --file meta/tests/service/test_consignment_settlement_match.py
python d:\filework\test.py --file meta/tests/services/test_vendor_invoice_match.py
python d:\filework\test.py --file meta/tests/service/test_reversal_primitives.py   # 若存在则必跑
```
> 实施前先 `Glob` 确认 `reversal_primitives` 的测试文件名，避免漏跑。

---

### T12 `vendor_invoice_match_service` 拆分（3,201 → 包 + 9 模块）

**目标形态**（复用仓库既有 `receipt_service.py` + `meta/services/receipt/` 的 façade 模式）：

```
meta/services/vendor_invoice_match/
  __init__.py      # 组合类 + 导出 CHARGE_LINE_TYPE_CODES / VendorInvoiceError
  helpers.py       # L1–450 模块级工具（_table_name/_now/_today/_f/_opt_float/_s/_blank/_date_text/_dec/_db_value/format_reasons/parse_reasons/qty_invoiceable）
  base.py          # 加载/读模型
  policies.py      # 匹配参数/容差/模式
  lifecycle.py     # match/submit/post/cancel/_apply_header_transition
  schedules.py     # 排程生成
  validation.py    # 全部校验
  matching.py      # 行匹配 + 边写入
  adjustments.py   # override/重复/红字/调整/冲销
  persistence.py   # 落库/编号/审计
meta/services/vendor_invoice_match_service.py   # 保留为 façade，re-export 全部旧符号
```

**拆分步骤（严格按序）**：
1. **符号盘点**：`Grep "from meta.services.vendor_invoice_match_service import"` 全仓，记录所有被导入的符号；façade 必须 1:1 覆盖。
2. **AST 校验**：确认 116 个方法名无重复、无同名覆盖；列出每个方法引用的 `self.*`，确保跨 mixin 的引用都有归属。
3. **建包 + 搬模块级工具**：先搬 `helpers.py`，原文件改为从 helpers 导入；跑测试（此步不改类）。
4. **按组抽 mixin**：每组一个 `class XxxMixin:`，方法体原样搬移，不顺手重构。
5. **组合类**：`class VendorInvoiceMatchService(LoadMixin, PolicyMixin, LifecycleMixin, ScheduleMixin, ValidationMixin, MatchingMixin, AdjustmentMixin, PersistenceMixin):`，`__init__` 留在组合类。
6. **façade**：原 `vendor_invoice_match_service.py` 只保留 re-export，确保 `import` 路径不变。
7. **每搬一组跑一次对应测试**，不要攒到最后。

**高风险点**：

| 风险 | 表现 | 缓解 |
|---|---|---|
| mixin 方法解析 | `self._xxx` 找不到 → `AttributeError` | 组合类继承全部 mixin；AST 交叉引用检查 |
| 模块级常量 | `CHARGE_LINE_TYPE_CODES` 被外部导入 | 放 `__init__.py` 并由 façade re-export |
| 异常类 | `VendorInvoiceError` 被外部捕获 | 同上 |
| 属性初始化 | `__init__` 设置的字段被多组使用 | 字段清单在步骤 2 列出，`__init__` 不分散 |
| `super()` 调用 | mixin 中若用 `super()`，MRO 会变 | 拆分前 grep `super(`；有则改为显式方法 |
| 行号漂移 | 后续任务引用行号失效 | 本任务完成后更新本方案 §1.2 的行号（或只引用符号名） |

**验证**（每步都跑，最后全量）：
```
python d:\filework\test.py --file meta/tests/services/test_vendor_invoice_match.py
python d:\filework\test.py --file meta/tests/service/test_vendor_invoice_match_gaps.py
python d:\filework\test.py --file meta/tests/service/test_consignment_settlement_match.py
python d:\filework\test.py --file meta/tests/service/test_customer_consignment_invoice_flow.py
python d:\filework\test.py --file meta/tests/test_layering_contract.py
python d:\filework\test.py --file meta/tests/test_code_size_ratchet.py
```
同时确认 `test_code_size_ratchet` 基线里 `vendor_invoice_match_service.py` 的值需下调（棘轮只降）。

---

### T13 `bo_api` 拆分（4,818 → 包 + 5 路由模块）

**目标形态**：

```
meta/api/bo/
  __init__.py       # re-export 5 个 Blueprint
  common.py         # _get_bo/_get_data_source/_set_user_context/_messages_from_errors/_validate_value_helps 等共享助手
  crud.py           # create/read/update/delete/list/batch/recover/deleted/deep
  relations.py      # relations/related-tasks/associations/batch-query/hierarchy
  activity.py       # activities/notes/activity-log/milestones/state_history
  actions.py        # state-transition-actions/actions/validate/conditions/duplicate-check/lookup/rules/explain
  meta_v2.py        # schema-version/instance/schema/ui-config/view-config/field-policies/openapi/number-sequences/impact/architecture-preview
  permissions.py    # role_v2 / permission_rule_v2 / permission_set_v2 三个 Blueprint
meta/api/bo_api.py  # 保留为 façade，re-export bo_bp / meta_v2_bp / role_v2_bp / permission_rule_v2_bp / permission_set_v2_bp
```

**拆分步骤**：
1. 盘点：`Grep "from meta.api.bo_api import"` 全仓，记录外部依赖的 handler/Blueprint 名。
2. 先抽 `common.py`（纯助手，无路由），原文件改为 `from .bo.common import *` 所需符号；跑 API 测试。
3. 按 Blueprint 拆文件：**同一个 Blueprint 的装饰器必须与 Blueprint 对象同文件**，避免循环导入。
4. `bo_api.py` façade 只做 re-export。
5. 对比 `url_map`：拆分前后各导出一次 `{rule, methods, endpoint}` 排序集合做 diff（可写成临时脚本，不入库）。

**高风险点**：

| 风险 | 说明 | 缓解 |
|---|---|---|
| 路由顺序/冲突 | 同一 `bo_bp` 上 `<int:obj_id>` 与 `<path:obj_id>` 存在先后匹配 | 保持同一 Blueprint 内路由注册顺序与拆分前一致 |
| 循环导入 | 路由模块相互引用 handler | 共享函数下沉 `common.py`；路由模块之间不互相 import |
| endpoint 名冲突 | Flask endpoint = `blueprint.name.function_name` | 函数名全局唯一（AST 校验） |
| OpenAPI 快照 | `_openapi.json` 输出顺序可能变 | `test_bo_api_openapi.py` 必须逐字通过；若断言顺序，改为集合比较需单独评审 |
| 测试直接 patch | 测试可能 patch `meta.api.bo_api.xxx` | façade re-export 后 patch 仍指向同一对象；若 patch 的是原模块属性需同步改测试（列入影响面） |

**验证**：
```
python d:\filework\test.py --file meta/tests/api/test_bo_api.py
python d:\filework\test.py --file meta/tests/api/test_bo_api_granular.py
python d:\filework\test.py --file meta/tests/api/test_bo_api_openapi.py
python d:\filework\test.py --file meta/tests/api/test_bo_api_value_help_guard.py
python d:\filework\test.py --file meta/tests/test_layering_contract.py
```
> 前置：确认应用工厂从哪里导入 Blueprint（`Grep "register_blueprint\\(bo_bp"`），确保路径不变。

---

### T14 前端 common 四个大组件拆分（需 T5 第二批授权）

> 当前 T5 第二批（业务组件 → `components/business`）未获授权，本任务**只做前置方案，不执行**。授权后按下列边界执行。

| 组件 | 行数 | 拆分边界 | 回归测试 |
|---|---|---|---|
| `MetaListPage/MetaListPage.vue` | 3,213 | `<script setup>` 中的页面级状态机抽 `useMetaListPage.js`；工具栏/筛选/表格/弹窗各拆子组件；**跨页逻辑仍留 `useMetaList.js`** | 2 个 `MetaListPage.*.spec.js` + 13 个 `useMetaList.*.spec.js` |
| `DetailPage/DetailPage.vue` | 2,372 | 按「头部 / 分段 / 关联 / 审计」拆子组件；数据加载抽 `useDetailPage.js` | `detail_page_l1_l3.spec.js` |
| `ImportDialog/ImportDialog.vue` | 2,210 | 按向导步骤拆 Step 组件 + `useImportWizard.js`；解析/校验纯函数下沉 `services` | `ImportDialog.spec.js` |
| `ObjectPage/AssociationSection.vue` | 2,196 | 按「查询 / 批量 / 选择器 / 表格」拆；**勿动 98 行的 `DetailPage/AssociationSection.vue`** | `ObjectPage.association.spec.js` |

**共同风险**：
- props/emit 契约漂移 → 拆分前先记录每个子块的 props/emit 清单，拆后保持父组件对外 props/emit 不变。
- provide/inject 隐式依赖 → 先 grep `inject(`，子组件若依赖注入需显式传参或保留层级。
- CSS scoped 失效 → 拆出的子组件样式需搬入对应 scoped 块，避免全局泄漏。
- 测试选择器依赖 DOM 结构 → 保留关键 `data-test` 属性。

**验证（每拆一个跑一次）**：
```
python d:\filework\test.py --file src/components/common/MetaListPage/__tests__/MetaListPage.responsive.spec.js
python d:\filework\test.py --file src/components/common/MetaListPage/__tests__/MetaListPage.fk-link.spec.js
python d:\filework\test.py --file src/components/common/DetailPage/__tests__/detail_page_l1_l3.spec.js
python d:\filework\test.py --file src/components/common/ImportDialog/__tests__/ImportDialog.spec.js
python d:\filework\test.py --file src/components/common/ObjectPage/__tests__/ObjectPage.association.spec.js
```

---

### T15 `useMetaList.js` 拆分（2,456 → 组合式函数族）

**边界**（依据 13 个 spec 的关注点划分）：
- `useMetaList/index.js`：对外聚合，保持原导出签名。
- `useMetaList/useListQuery.js`：查询/分页/排序。
- `useMetaList/useListSelection.js`：选择/批量（对应 `useMetaList.batch/selection_limit`）。
- `useMetaList/useListActions.js`：行内动作/动作可用性（对应 `action_availability/inlineActions`）。
- `useMetaList/useListDisplay.js`：显示模式/列（对应 `displaymode`）。
- `useMetaList/useListPreferences.js`：偏好持久化。

**风险**：`useMetaList` 是前端最大公共契约，13 个 spec 覆盖但多为行为级；拆分若改变 ref 的 `===` 身份或 watch 触发次数，可能出现测试通过但运行期抖动。缓解：
- 只搬函数，不改响应式写法；
- 保持返回对象键顺序无关但键集合一致；
- 拆前先加一条「返回键集合快照」测试（对象键排序后断言），作为额外护栏。

**验证**：`python d:\filework\test.py --file src/composables/__tests__/useMetaList.integration.spec.js`，再按 `--failed` 收敛全部 13 个 spec。

---

### T16 P2 只调研（不排期）

- `ComponentComparison.vue`（9,147）：按「数据构建 / 布局 / 渲染 / 交互」四块调研，确认是否可复用 `services/hierarchyTree` 与 `useMermaid` 分层；本轮只出结论，不拆。
- `AADiagramApp`：确认内核已归 `platform/diagram` 后，剩余页面壳是否还有下沉空间。

---

## 4. 防复发守卫（与任务同步落地）

| 守卫 | 落点 | 说明 |
|---|---|---|
| 行数棘轮 | `test_code_size_ratchet.py` + `code_size_baseline.json` | T9，所有任务共用 |
| 宽前缀冲突检测 | `test_layering_contract.py` 新增 `test_domain_prefix_conflicts` | 找出被 ≥2 个域 patterns 命中的模块，要求显式裁决（如 `consignment_settlement_` 同时命中 D08/D03）。防止再次因 `order` 调整误分类 |
| 端口白名单 | `domains.ports` | 新增端口必须有 `from/to/modules/direction/note` 五字段；`test_inventory_posting_port_registered` 扩展为通用 `test_ports_registered` |
| 契约纯净性 | 新增 `test_contracts_no_service_import` | `meta/core/contracts/*.py` 顶层不得出现 `import meta.services`，只允许函数内 `importlib` |
| common 冻结 | `test_frontend_layering_guard.py` | 已有 frozen 集合；补充「`src/components/common` 新增文件必须进白名单」 |
| 行数基线只降 | `test_code_size_ratchet.py` | 拆完一个文件后，基线值必须同步下调，否则视为未完成 |

---

## 5. 验收标准

1. `domain_violations` 为空（D03↔D08 双向清零），`test_layering_contract.py` 全绿。
2. `test_code_size_ratchet.py` 全绿，且 `vendor_invoice_match_service.py`、`bo_api.py` 的基线值已下调到拆分后的壳文件行数。
3. 下列测试全部通过：
   - vendor invoice 4 个 + bo_api 4 个 + 前端对应 spec；
   - `test_layering_contract.py`、`test_code_size_ratchet.py`、`test_frontend_layering_guard.py`。
4. 拆分前后 `url_map` 集合 diff 为空（T13 专项）。
5. 任意任务回滚只需 revert 单个 commit，测试恢复全绿。

**执行注意**：
- 全部测试走唯一入口 `python d:\filework\test.py --file <path>`；
- `--all` 有并发假失败，收尾必须再跑 `--failed` 串行确认；
- 每任务提交前 `git status` 确认只含本任务文件，不触碰工作区他人未提交改动。

---

## 6. 不做清单（本轮明确排除）

- 不新增业务功能、不改表结构、不改 API 语义。
- 不搬 `meta/services` 物理目录（域归属只在 baseline 注册表表达）。
- 不拆 `query_service.py`（无清晰职责割裂点，仅登记行数）。
- 不做事件驱动改造（D03→D08 用契约端口，事件化留作后续独立 Spec）。
- 不拆 `ComponentComparison.vue` / `AADiagramApp`（P2，仅调研）。
- 不动 `meta/tests/service/test_service_style_guard.py` 涉及的 8 个他人改动文件。

---

## 7. 任务依赖图

```
T9 ──┬──> T10 ──> T11 ──> T12 ──> T13
     │
     ├──> T15（可与 T10-T13 并行，前端独立）
     └──> T14（需 T5 第二批授权）
T16：独立调研，不阻塞
```

**推荐批次**：
- 批次 A（零风险）：T9 + T10
- 批次 B（后端解耦）：T11
- 批次 C（后端瘦身）：T12 → T13
- 批次 D（前端）：T14（待授权）/ T15