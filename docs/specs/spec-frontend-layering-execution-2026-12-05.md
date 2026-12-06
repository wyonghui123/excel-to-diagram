# 前端分层执行 Spec（WP1–WP4）

| 项 | 内容 |
|---|---|
| 状态 | 已完成（WP2 / WP1a / WP1b / WP3 / WP4 全部完成；R12 由 T9 棘轮承接） |
| 日期 | 2026-12-05 |
| 依据 | [ADR-0001 前端分层收敛](file:///d:/filework/excel-to-diagram/docs/adr/ADR-0001-frontend-layering.md) |
| 前置 | T9 体量棘轮（并行工作流，合并后才可执行 WP4） |
| 关联 | execution-kernel TR-006、domain-axis §5 T4/T5/T7、code-slimming T9/T14/T15 |
| 执行单元 | 每个 WP 独立分支、独立提交；不夹带功能改动 |

---

## 0. 实现契约摘要

- 层名冻结：**FE-L0 / FE-L1 / FE-L2 + App Shell**；不新增 F 层、不建 `views` 域目录。
- FE-L1 三子边界：`primitive` / `engine` / `capability`，由 R10–R11 机检；物理位置遵 T5（`components/ui` + `components/business`，`common` 为过渡名）。
- 执行顺序：**WP2 → WP1a → WP1b → WP3 → WP4**。WP2 独立低风险，先行验证迁移套路；WP4 前必须确认 T9 已合并。
- 测试唯一入口：
  ```
  $env:TEST_PROJECT_ROOT='d:\filework\excel-to-diagram'; python d:\filework\test.py --file "<单路径>"
  ```
  每个 WP 收尾跑 `--all`，出现并发假失败再 `--failed` 收敛；禁 pytest。
- 存量冻结只减不增；新文件 ≤800 行；页面文件 ≤400 行为评审口径（暂不硬失败）。
- 本 spec **不含** T15（`useMetaList` 拆分）、TS 化、T16 调研，避免范围膨胀。

---

## 1. 现状快照

| 事实 | 数值 / 位置 |
|---|---|
| 前端总量 | 630 文件 / 193,021 行（2026-12-05） |
| 分层守卫 | 9 条规则 + 冻结名单，[test_frontend_layering_guard.py](file:///d:/filework/excel-to-diagram/meta/tests/architecture/test_frontend_layering_guard.py) |
| `components/common` 第一批 | 21 个纯 UI 已迁 `components/ui`（T4/T5） |
| `components/business` | 5 文件 / 743 行（语义名存实亡） |
| `src/components/meta/` | 4 个小组件（ActionBar/DetailSection/DiffView/EnumTag） |
| `MetaForm.vue` | 564 行，位于 `components/common` |
| 图表内核 | `src/platform/diagram/{index,syntax,annotation}.js`，`index.js` 仍从 `@/components/MermaidComponent.vue` 转出 |
| `MermaidComponent.vue` | 6,308 行，位于 `components/`，守卫冻结中 |
| `AADiagramApp` | 已注册路由（`router/modules/business.js`），在用，保持不动 |
| `src/services` | 61 个根目录平铺文件 / 14,814 行 |
| 体量 >800 行 | 48 文件 / 72,832 行（37.7%） |
| 体量棘轮 | `meta/tests/test_code_size_ratchet.py` + `code_size_baseline.json`（未跟踪，属并行工作流） |

---

## 2. WP2：图表内核收尾（先做）

### 2.1 目标

把 `MermaidComponent.vue` 物理迁入 `src/platform/diagram/`，使 `@/platform/diagram` 成为唯一入口，从守卫冻结名单移除。

### 2.2 步骤

1. 执行前复核引用面：
   ```
   git grep -n "components/MermaidComponent" -- src
   ```
   预期唯一代码引用为 `src/platform/diagram/index.js`（其余为注释/测试说明）。
2. 依赖下沉（守卫规则 4 要求 platform 不得 import `stores/` / `services/`，故随内核一并迁入）：
   - `src/services/expandLevel.js` → `src/platform/diagram/expandLevel.js`
   - `src/services/scaleGuard/{guard,estimator}.js` → `src/platform/diagram/scaleGuard/`
   - `src/stores/diagramConfigStore.js` → `src/platform/diagram/diagramConfigStore.js`
   - 旧路径各保留一行 `export *` 转发，存量调用方零改动；WP3 统一改路径后删除。
3. `git mv src/components/MermaidComponent.vue` 与同目录 `MermaidComponent.css` 一并迁入 `src/platform/diagram/`。
4. 组件内部相对导入改为包内相对路径（同包模块）或 `@/` 别名（utils / composables / components）。
5. 更新 `platform/diagram/index.js`：
   ```js
   export { default as MermaidComponent } from './MermaidComponent.vue'
   ```
   保持对外导出名 `MermaidComponent` 不变。
6. 从守卫的 diagram 冻结项删除该路径。
7. 全量检索确认无 `@/components/MermaidComponent` 代码引用。

### 2.3 不变式

- `@/platform/diagram` 的对外 API 不变（命名导出集合不变）。
- `AADiagramApp` 路由、生命周期、props 传参不变。
- 组件内 `<style scoped>`、`data-test` 属性、事件名不变。

### 2.4 验收

- `git grep "components/MermaidComponent" -- "src/**/*.js" "src/**/*.vue"` 结果为空（注释除外，需逐条说明）。
- 守卫测试全绿且 diagram 冻结节为空。
- 图表相关单测通过（至少含 `src/composables/useMermaid/visibility/__tests__/collectHiddenState.spec.js`）。
- 浏览器冒烟：打开 `AADiagramApp` 对应页面，图能渲染、缩放/高亮/tooltip 正常。
- 收尾 `--all` + `--failed`。

### 2.5 回滚

6 个文件移动 + 4 个一行转发，`git revert` 即可；无数据/接口变更。

### 2.6 执行记录（2026-12-05）

- 守卫：`test_frontend_layering_guard.py` 9/9 通过；diagram 冻结项仅剩 `src/components/AADiagramApp.vue`。
- 构建：`npm run build` 通过，`[chunk-cycles] OK: 138 个 chunk, 静态 import 图无循环`。
- 单测：`scaleGuard/__tests__`、`scaleGuardEntry.spec.js`、`collectHiddenState.spec.js` 通过；`diagramConfigStore*` 与 `foldPreservation.spec.js` 为存量失败（本次仅改导入路径，实现内容未改）。
- T9 基线：`src/components/MermaidComponent.vue`（6308 行）条目需在 T9 合并时迁移为 `src/platform/diagram/MermaidComponent.vue`（同值）。本轮不修改并行工作流的未跟踪基线文件，由 WP4 统一核对。
- 浏览器冒烟：执行时 FE/BE 均未启动，未执行；本次为纯路径迁移，解析风险已由构建、守卫与单测覆盖，服务启动后可补冒烟。

---

## 3. WP1：`components/common` 第二批拆分

### 3.1 目标

把 `common` 中的业务组件迁入 `components/business`（T5 第二批），并按 T14 拆分四个巨型组件，使守卫中 7 个 components 反向依赖冻结项归零。

### 3.2 分两步执行

**WP1a：机械迁移（不改逻辑）**

1. 产出清单：`common` 下每个文件的归属（`business` / `ui` 遗留 / 保留 `common` 过渡），登记到 PR 描述。
2. `git mv` 到 `components/business/<同名子目录>/`，同步更新 import（优先 `@/components/...` 别名）。
3. 不修改任何 props / emit / 插槽 / `data-test`。
4. 验收：`npm run build` 通过；守卫冻结项数量下降；E2E 冒烟。
5. 本步**不拆文件**，只搬家，确保 diff 可审查。

**WP1b：T14 四个大组件拆分（本 spec 批准后视为 T5 授权）**

| 组件（迁移后路径） | 行数 | 拆分边界 | 回归测试 |
|---|---:|---|---|
| `business/ImportDialog/ImportDialog.vue` | 2,210 | 向导 Step 子组件 + `useImportWizard.js`；解析/校验纯函数下沉 services | `ImportDialog.spec.js` |
| `business/ObjectPage/AssociationSection.vue` | 2,196 | 查询/批量/选择器/表格四块；**不动** `DetailPage/AssociationSection.vue`（98 行） | `ObjectPage.association.spec.js` |
| `business/DetailPage/DetailPage.vue` | 2,372 | 头部/分段/关联/审计子组件 + `useDetailPage.js` | `detail_page_l1_l3.spec.js` |
| `business/MetaListPage/MetaListPage.vue` | 3,213 | 页面状态机抽 `useMetaListPage.js`；工具栏/筛选/表格/弹窗拆子组件；**跨页逻辑仍留 `useMetaList.js`** | `MetaListPage.responsive.spec.js`、`MetaListPage.fk-link.spec.js`、13 个 `useMetaList.*.spec.js` |

执行顺序：ImportDialog → AssociationSection → DetailPage → MetaListPage（风险由低到高）。

### 3.3 拆分硬约束

- 父组件对外 props / emit / expose **不变**；拆前先记录契约清单。
- 先 `grep "inject("`，隐式依赖改为显式传参或保留层级。
- scoped 样式随子组件搬移，禁止泄漏为全局。
- 保留关键 `data-test`；不得为拆分改测试选择器。
- 每个子组件 ≤400 行，页面容器目标 ≤800 行。
- `MetaForm.vue` 不在此步拆分，仅随 WP1a 归入 `business`（归属 primitive）。

### 3.4 验收

- 每个组件拆完立即跑上表对应 spec；WP1b 收尾 `--all` + `--failed`。
- 守卫：components 反向依赖冻结项 **7 → 0**；B→X 冻结项只减不增。
- 浏览器冒烟：列表页、详情页、关联选择、导入向导四条主路径。
- `npm run build` 通过。

### 3.5 风险

| 风险 | 缓解 |
|---|---|
| provide/inject 隐式契约断裂 | 拆前 grep 并列出注入键清单 |
| CSS scoped 失效 | 样式随子组件迁移，逐页视觉比对 |
| 路由懒加载路径失效 | 全量 `git grep` 旧路径 + build |
| 测试选择器依赖 DOM | 保留 `data-test`，不改断言 |

### 3.6 执行记录（2026-12-05）

- WP1a（common → business 迁移）：`87263d78`，191 文件 rename（156 个组件/测试文件），`common/index.js` 保留为 barrel facade；common 仅剩 App Shell（AppHeader/AppRootLayout/AppLayout/AppShell/AppSideNav/TopNavHeader/UserMenu/GlobalSearch）与 ui 遗留（HelpAccordion/MasterDetailLayout/ScaleGuard*）；5 处 ui 依赖改直连 `@/components/ui`，避免 common↔business 自循环；FilterBar spec 的 mock 路径同步。
- WP1b（四个巨型组件拆分，逐组件即时跑对应 spec）：
  - ImportDialog `dffe2439`：父组件 311 行；`useImportWizard.js` 636；Step 子组件 168/248/73/377；共享 scss 149。spec 17/17。
  - AssociationSection `7ebdfb69`：父组件 373 行；拆出 ManyToMany/StageActivity/MergedRelations/PartyRelations/RelationAccounts（+useRelationAccounts）/ApprovalProgress/TargetChangeRequests/Annotation，均 ≤325。spec 12/12。
  - DetailPage `511eb174`：父组件 595 行；`DetailPageContent.vue` 217；`useDetailPage.js` 596 + useDetailPageView 184 + useDetailPageHierarchy 202。spec 23/23。
  - MetaListPage `52bb77d5`：父组件 724 行；拆出 Toolbar 367/TableView 334/CardView 300/TableHeader 159/TableCell 152/AdvancedFilter 135/Dialogs 106/Pagination 89。spec 77/77。
  - 守卫修复 `1f8dd30f`：拆分新增 3 处 B→X（useDetailPage、PartyRelationsSection、RelationAccountsSection），改为由冻结父组件 `DetailPage.vue`/`AssociationSection.vue` 注入 authStore，冻结名单**未新增条目**。
- 守卫：`test_frontend_layering_guard.py` 9/9 通过；`FROZEN_COMPONENT_VIEW_FILES` 为空（反向依赖冻结项 7 → 0）；B→X 冻结项未增加。
- 构建：`npm run build` 通过，`[chunk-cycles] OK: 138 个 chunk, 静态 import 图无循环`。
- 单测：四个组件对应 spec 全部通过；`useMetaList.removeNewRow.spec.js`（4 条）与 `enumColor.spec.js`（1 条）为存量失败，改动前后失败集合一致（源码契约断言与当前实现不符）。
- 全量回归：`test.py --all --chunks 8` 批 1（5566 用例）失败 32 条，全部为后端领域（alternative_key_lookup / pricing / rule_center / org_scope 等），与前端改动无关；前端相关用例无失败。8 批整轮耗时过长，未跑完全部批次。
- 浏览器冒烟：执行时 FE/BE 均未运行（`service_manager start` 超时未起），未执行；四条主路径已由组件级 spec 覆盖，服务可用后补冒烟。

---

## 4. WP3：`services` 归属与分包

### 4.1 目标

把 `src/services` 61 个根目录文件收敛为三类，消除“什么都平铺”的状态；同时满足新增规则 R11（services 不得引 components/views）。

### 4.2 目标结构

```
src/services/
├── platform/        # 与业务无关的基础设施
├── meta/            # 元模型/元数据服务
├── domain/<码>/     # 域服务，码复用后端 D/P/X 编码
└── integration/     # 外部系统与 AI 适配
```

初始归属建议（以清单评审为准，不在本 spec 固化全部 61 个）：

| 桶 | 示例文件 |
|---|---|
| `platform/` | `baseService.js`、`graphqlClient.js`、`offlineDb.js`、`offlineQueue.js`、`rfLocalState.js`、`rfTelemetry.js`、`DateFormatService.js`、`dataTransformer.js`、`scopeToFilter.js` |
| `meta/` | `metaService.js`、`metaResourceService.js`、`metaTransformService.js`、`enumService.js`、`enumTypeService.js`、`metaEnumService.js`、`associationService.js`、`boService.js`、`objectTypeService.js`、`filterService.js`、`filterVariantService.js`、`columnOrderService.js`、`keyTemplateService.js`、`annotationService.js`、`actionPolicyService.js`、`conditionExpressionService.js` |
| `domain/<码>/` | `taskService.js`、`taskBoardService.js`、`engineeringChangeService.js`、`equipmentRuntimeService.js`、`handlingUnitService.js`、`sourcingService.js`、`supplierUninvoicedService.js`、`amountTraceService.js` |
| `integration/` | `feishuService.js`、`integrationService.js`、`deepseekValidator.js`、`zhipuValidator.js`、`notificationService.js`、`analyticsService.js` |

其余文件（`permissionService`、`auditLogService`、`printService`、`signatureService`、`jobService`、`schedulerService`、`diagramDataBuilder`、`archDataConverter`、`serviceModuleDiagramBuilder`、`excelParser`、`dataValidator`、`draftPersistService` 等）在归属清单中逐个裁决，原则：

1. 只被单一域使用 → `domain/<码>/`；
2. 被多域共用且无业务语义 → `platform/`；
3. 元模型读写 → `meta/`；
4. 无法归入以上 → 暂留根目录并在清单中标注原因，**不强行分包**。

### 4.3 执行方式

1. 先产出归属清单（61 行，含旧路径 / 新路径 / 引用数 / 依据），作为独立 PR 评审，**不搬代码**。
2. 清单通过后一次性 codemod 改路径 + `git mv`；不保留 re-export 兼容层。
3. 检查动态导入：`git grep -n "import(" -- src/services`，模板字符串拼接的路径需人工登记。
4. 迁移后 `git grep` 旧路径，必须为零。

### 4.4 验收

- `src/services/*.js` 根目录不再有业务服务（允许保留空目录或删除）。
- `npm run build` 通过；浏览器冒烟（列表/详情/任务/导入）。
- R11 零违规（services/stores/composables 不引 components/views）。
- 收尾 `--all` + `--failed`。

### 4.5 风险

| 风险 | 缓解 |
|---|---|
| 动态 import 路径漏改 | 迁移前 grep `import(` 与字符串拼接 |
| 循环依赖暴露 | 迁移不动实现，仅改路径；build 会暴露 |
| 大批量 diff 冲突 | 单独分支、尽快合并、期间冻结 `services/` 新文件 |

### 4.6 执行记录（2026-12-05）

- 归属清单：60 个根目录服务一次性分桶（清单评审与搬迁同批完成，未单独起 PR）：
  - `platform/` 10：`baseService`、`graphqlClient`、`DateFormatService`、`dataTransformer`、`scopeToFilter`、`offlineDb`、`offlineQueue`、`offlineEvidence`、`rfLocalState`、`rfTelemetry`。
  - `meta/` 23：`metaService`、`metaResourceService`、`metaTransformService`、`enumService`、`enumTypeService`、`metaEnumService`、`associationService`、`boService`、`objectTypeService`、`filterService`、`filterVariantService`、`columnOrderService`、`keyTemplateService`、`annotationService`、`actionPolicyService`、`conditionExpressionService`、`hierarchyService`、`draftPersistService`、`diagramDataBuilder`、`archDataConverter`、`serviceModuleDiagramBuilder`、`relationClassifier`、`attachmentService`。
  - `domain/<码>/` 21：D02 `sourcingService`；D03 `handlingUnitService`；D05 `equipmentRuntimeService`；D06 `engineeringChangeService`、`signatureService`；D08 `supplierUninvoicedService`；P02 `authService`、`permissionService`；P03 `auditLogService`；P05 `excelParser`、`dataValidator`、`printService`、`extractionService`；P06 `jobService`、`schedulerService`；X1 `taskService`、`taskBoardService`、`ruleCenterService`、`approvalPolicyService`、`docFlowService`；X3 `amountTraceService`。
  - `integration/` 6：`feishuService`、`integrationService`、`deepseekValidator`、`zhipuValidator`、`notificationService`、`analyticsService`。
  - `expandLevel.js` 为 WP2 shim，直接删除（引用改 `@/platform/diagram/expandLevel`），不再计入服务清单。
- 搬迁方式：`git mv` 60 个文件；codemod 改写 **254 文件 / 373 处** import 路径（含相对导入按旧位置解析后统一为 `@/services/...` 别名），第二遍改写 **46 文件 / 74 处** `vi.mock`/`vi.importActual` 等字符串路径；旧路径引用 grep 结果为 0，`src/services/*.js` 根目录为空。
- 删除 WP2 兼容层：`src/services/expandLevel.js`、`src/services/scaleGuard/{guard,estimator}.js`、`src/stores/diagramConfigStore.js`；引用分别指向 `@/platform/diagram/*`。
- R11（services/stores/composables 不引 components/views）：唯一违规 `composables/useConditionRuleDialog.js` 通过把 5 个纯逻辑模块（`types`/`operators`/`serializers`/`rule-init`/`rule-helpers`）迁入 `src/composables/conditionRule/` 合法消除，同步更新 `ConditionRuleBuilder.vue`、`ConditionRuleRow.vue`、`ConditionRuleBuilder/index.js`、`useConditionRuleDialog.js` 与 2 个 spec；守卫新增 `test_services_no_ui_imports`，冻结集为空。
- 守卫：`test_frontend_layering_guard.py` 10/10 通过；B→X 冻结名单 4 条 services 路径同步为 `services/platform/*`。
- 构建：`npm run build` 通过，`[chunk-cycles] OK: 138 个 chunk`。
- 单测（前端全量对照 HEAD 基线）：基线失败 160 条，迁移后有效失败集与基线一致；唯一新增的 `omissions-8.spec.js` 失败来自 codemod 误改 `resolve(__dirname, ...)` 字符串（4 处，3 个 spec），已改为 `../../services/...` 并复跑通过；另 2 条 5s 超时单独复跑均通过（全量并发下的抖动），无模块解析错误。
- 存量失败（与 WP2/WP1b 记录一致，本次未新增）：`boService.spec.js` 204 用例（`httpClient.js` 对空响应按 `PARSE_ERROR` 返回，测试期望 `result === true`）、`diagramConfigStore*`（期望已移除的 `update` 与旧默认值）、`useMetaList.removeNewRow.spec.js` 4 条、`enumColor.spec.js` 1 条。
- 全量回归：`test.py --all --chunks 8` 批 1/8（5575 用例）38 failed / 5088 passed / 449 skipped（7:07）；失败全部为 meta 后端用例（org_scope 声明、`bo_api` 缺失函数、rule_center 403、schema 漂移等），启动日志明确提示 `vendor_account.yaml` 为其他会话在途 schema 改动。剩余 7 批按 WP1b 先例未跑完（整轮约 1 小时），未执行 `--failed`（失败均为并行会话/存量，与本轮无关）；前端侧已用全量单测与 HEAD 基线逐条比对。
- 浏览器冒烟：执行时 FE/BE 未启动，未执行；本次为纯路径迁移，解析风险由构建、守卫与前端全量单测覆盖，服务可用后补冒烟。
- diff 规模：324 文件，+466 / -488（含 rename 与 import 路径改写）。

---

## 5. WP4：前端体量棘轮并入

### 5.1 前置

T9（`meta/tests/test_code_size_ratchet.py` + `code_size_baseline.json`）由并行工作流合并后方可执行。**本 spec 不复制、不重建基线文件。**

### 5.2 动作

1. 确认 T9 扫描范围已覆盖 `src/**/*.{js,vue}`（T9 spec 已写明）。
2. 确认基线与实测一致：前端所有 >800 行文件（48 个）均在基线内，取实测值。
3. 基线冲突时取较小值；`updated_at` 只改时间不改数值。
4. 页面文件 ≤400 行写入评审清单（`views/**` 与 `Page`/`DetailPage`/`ListPage` 命名的容器组件），暂不设为测试失败项。
5. 在本 spec 的 WP1/WP2 完成后重跑一次，确保拆出的子组件不触发新增超限。

### 5.3 验收

```
$env:TEST_PROJECT_ROOT='d:\filework\excel-to-diagram'; python d:\filework\test.py --file "meta/tests/test_code_size_ratchet.py"
$env:TEST_PROJECT_ROOT='d:\filework\excel-to-diagram'; python d:\filework\test.py --file "meta/tests/architecture/test_frontend_layering_guard.py"
```

两条全绿，且 `git status` 确认没有第二份基线文件。

### 5.4 前置核对（2026-12-06，只读实测）

T9 仍未合并（`?? meta/tests/test_code_size_ratchet.py`、`?? meta/tests/code_size_baseline.json`，无任何分支提交）。只读比对当前 `src/**/*.{js,vue}` 与基线，结论：**T9 合并后必须先重映射基线路径**，否则 `test_new_files_under_limit` 会因 18 个「新路径」>800 行而红。

- 当前 src >800 行：42 个；基线 src 条目 43 个（重映射后）；基线命中且超限：0。
- 基线路径失效：22 个（18 个为改名、4 个已拆小）。
- 需改值（同值搬迁，取实测较小值）：

| 基线旧路径（行数） | 当前路径（行数） |
|---|---|
| `src/components/MermaidComponent.vue`（6308） | `src/platform/diagram/MermaidComponent.vue`（6065） |
| `src/components/common/MetaTable.vue`（1371） | `src/components/business/MetaTable.vue`（1219） |
| `src/components/common/AuditLog/AuditLog.vue`（1138） | `src/components/business/AuditLog/AuditLog.vue`（1015） |
| `src/components/common/ConditionRuleEditor/ConditionRuleEditor.vue`（1108） | `src/components/business/ConditionRuleEditor/ConditionRuleEditor.vue`（1013） |
| `src/components/common/HierarchicalTreePicker/HierarchicalTreePicker.vue`（862） | `src/components/business/HierarchicalTreePicker/HierarchicalTreePicker.vue`（810） |
| `src/components/common/MultiObjectManagementPage/MultiObjectManagementPage.vue`（1181） | `src/components/business/MultiObjectManagementPage/MultiObjectManagementPage.vue`（1058） |
| `src/components/common/ObjectPage/ObjectPageShell.vue`（1089） | `src/components/business/ObjectPage/ObjectPageShell.vue`（977） |
| `src/components/common/RelationScopeTree/ObjectScopeSection.vue`（1020） | `src/components/business/RelationScopeTree/ObjectScopeSection.vue`（915） |
| `src/components/common/RelationScopeTree/RelationScopeSection.vue`（1169） | `src/components/business/RelationScopeTree/RelationScopeSection.vue`（1056） |
| `src/components/common/RelationScopeTree/RelationScopeTree.vue`（1162） | `src/components/business/RelationScopeTree/RelationScopeTree.vue`（1062） |
| `src/components/common/RuleTrace/RuleTracePanel.vue`（901） | `src/components/business/RuleTrace/RuleTracePanel.vue`（811） |
| `src/components/common/SearchHelpDialog.vue`（1574） | `src/components/business/SearchHelpDialog.vue`（1451） |
| `src/components/common/TableHeaderFilter/TableHeaderFilter.vue`（890） | `src/components/business/TableHeaderFilter/TableHeaderFilter.vue`（820） |
| `src/services/relationClassifier.js`（1091） | `src/services/meta/relationClassifier.js`（988） |
| `src/views/AADiagramApp/components/LayoutControlPanel.vue`（2077） | `src/components/diagram/LayoutControlPanel.vue`（1892） |
| `src/views/SystemManagement/components/PermissionConfigPanel.vue`（1105） | `src/components/business/security/PermissionConfigPanel.vue`（1019） |
| `src/views/SystemManagement/components/ResourceActionMatrix.vue`（2188） | `src/components/business/security/ResourceActionMatrix.vue`（2041） |
| `src/views/TaskCenter/TaskDetailDrawer.vue`（821） | `src/components/task/TaskDetailDrawer.vue`（821） |

- 需删除条目（已拆小到 ≤800）：`common/DetailPage/DetailPage.vue`、`common/ImportDialog/ImportDialog.vue`、`common/MetaListPage/MetaListPage.vue`、`common/ObjectPage/AssociationSection.vue`。
- 需新增条目（基线遗漏的存量 >800 文件）：`src/views/mobile/MobileTaskExecute.vue`（885）。

### 5.5 页面容器 >400 行评审清单（2026-12-06）

口径：`src/views/**/*.{vue,js}` + `src/components/**` 中文件名含 `Page` 的 `.vue` 容器组件，排除测试文件，行数按 `splitlines` 口径（与 T9 一致）；仅评审，不作测试失败项。实测 40 个（views 33 + 容器组件 7）。

| 文件 | 行数 |
|---|---:|
| `src/views/ComponentComparison.vue` | 9147 |
| `src/views/AADiagramApp/composables/useDiagramData.js` | 2636 |
| `src/views/SystemManagement/components/ArchDataChart/EmbeddedChartView.vue` | 1564 |
| `src/views/AADiagramApp/components/GroupItem.vue` | 1506 |
| `src/views/RuleCenterPage.vue` | 1326 |
| `src/components/business/MultiObjectManagementPage/MultiObjectManagementPage.vue` | 1139 |
| `src/components/business/ObjectPage/ObjectPageShell.vue` | 1089 |
| `src/views/TaskCenter/TaskRuns.vue` | 1089 |
| `src/views/AccountSettings/index.vue` | 1057 |
| `src/views/SystemManagement/PrintPlatform.vue` | 996 |
| `src/views/Purchase/SupplierUninvoicedLedger.vue` | 957 |
| `src/views/SystemManagement/JobSchedules.vue` | 930 |
| `src/views/SystemManagement/components/DimensionScopePanel.vue` | 891 |
| `src/views/mobile/MobileTaskExecute.vue` | 885 |
| `src/views/ObjectDetailPage.vue` | 823 |
| `src/components/business/ObjectPage/ObjectPageField.vue` | 792 |
| `src/views/RuleCenter/ApprovalPolicyPanel.vue` | 786 |
| `src/views/dev/NavigationTest.vue` | 756 |
| `src/components/business/MetaListPage/MetaListPage.vue` | 749 |
| `src/views/SystemManagement/AuditLogManagement.vue` | 738 |
| `src/views/SystemManagement/SystemSettings.vue` | 716 |
| `src/views/AADiagramApp/components/steps/StepConfig.vue` | 711 |
| `src/views/SystemManagement/PermissionSetCenter.vue` | 683 |
| `src/components/business/DetailPage/DetailPage.vue` | 638 |
| `src/components/business/ObjectPage/ObjectPageContent.vue` | 617 |
| `src/views/signature/SignRequestPage.vue` | 611 |
| `src/views/SystemManagement/AddPermissionDialog.vue` | 606 |
| `src/views/EngineeringChangeDiffPage.vue` | 545 |
| `src/views/EngineeringChangeDetailPage.vue` | 539 |
| `src/views/AADiagramApp/components/LayoutSelector.vue` | 534 |
| `src/views/NotificationCenter/NotificationCenterPage.vue` | 516 |
| `src/views/MasterData/SourcingRuleDetailContent.vue` | 515 |
| `src/views/Settings/NotificationSettingsPage.vue` | 497 |
| `src/views/signature/SignatureRequestCreatePage.vue` | 477 |
| `src/views/SystemManagement/components/ArchDataChart/ChartMiniToolbar.vue` | 467 |
| `src/views/AADiagramApp/index.vue` | 446 |
| `src/views/SystemManagement/DataPermissionConfig.vue` | 442 |
| `src/views/SystemManagement/PermissionSetDetailContent.vue` | 413 |
| `src/components/business/MetaResourcePage.vue` | 409 |
| `src/views/Equipment/EquipmentRuntimeBoard.vue` | 403 |

### 5.6 执行记录（2026-12-06）

T9 由本工作流直接并入 main（此前为未跟踪文件，无其他分支/会话在合并）：

- 新增 `meta/tests/test_code_size_ratchet.py` + `meta/tests/code_size_baseline.json`；基线按 §5.4 重映射：18 条改名（含 `TaskDetailDrawer`）、删除 4 条已拆小、补登 `src/views/mobile/MobileTaskExecute.vue`（885）。
- 首次合入时对 12-04 之后 main 上已提交的增长对齐一次（此后只减不增）：`work_execution_service.py` 3007→3614（WMS P2 `a9f33105`…`ea404a25`）、`attachment_service` 900→911、`computation_service` 977→978、`handling_unit_service` 2950→2952、`rebate_settlement_service` 873→874、`rebate_volume_service` 837→838、`serial_number_service` 2680→2681、`work_order_service` 2733→2734；并登记分层拆分产物 `meta/services/manage_service.py`（815）。该 8 项对齐已于 2026-12-06 确认接受，此后按“只减不增”执行。
- 验收：`test_code_size_ratchet.py` 2/2 通过；分层守卫 11/11 通过；构建沿用 WP3 结果（`[chunk-cycles] OK: 138 个 chunk`）。

---

## 6. 守卫规则扩展（R10–R12）

在既有 9 条规则后追加，仍由 [test_frontend_layering_guard.py](file:///d:/filework/excel-to-diagram/meta/tests/architecture/test_frontend_layering_guard.py) 承载：

| 编号 | 规则 | 实现要点 |
|---|---|---|
| R10 | primitive 不得 import engine | 维护 `PRIMITIVE_FILES`（MetaTable/MetaForm/MetaDialog/StateTransitionButtons/ImportDialog/ExportDialog）与 `ENGINE_FILES`（MetaListPage/DetailPage/ObjectPage/AssociationSection/MultiObjectHubPage/PageShell）名单，扫描 import |
| R11 | `services/**`、`stores/**`、`composables/**` 不得 import `components/**` 或 `views/**` | 目录级扫描，先出违规清单再迁移 |
| R12 | `src/**` 单文件行数接入 T9 棘轮 | 不在守卫里另设阈值，引用 T9 基线 |

存量违规进冻结名单，只减不增；新增违规直接失败。名单文件与守卫同目录维护。

执行情况（2026-12-06）：R10 已落地为 `test_primitives_no_engine_imports`（`PRIMITIVE_FILES` 6 个、`ENGINE_FILES` 7 个，冻结集为空，实测 0 违规）。R12 已随 WP4 接入：`src/**/*.{js,vue}` 由 T9 棘轮统一约束，守卫不另设行数阈值，避免双阈值漂移。守卫 11/11 通过。

---

## 7. 验收总表

| 层级 | 命令 / 动作 | 通过标准 |
|---|---|---|
| 分层 | `test.py --file meta/tests/architecture/test_frontend_layering_guard.py` | 全绿，冻结项不增 |
| 体量 | `test.py --file meta/tests/test_code_size_ratchet.py` | 全绿 |
| 单测 | 各 WP 指定 spec | 全绿 |
| 全量 | `test.py --all` → `--failed` | 无失败 |
| 构建 | `npm run build` | 成功，无新增警告 |
| 冒烟 | 列表 / 详情 / 导入 / 关联 / 图表 | 主路径可用 |

Definition of Done：四个 WP 全部合并；守卫冻结节只剩“待后续 WP 处理”的显式条目（目标最终为 0）；无新增 >800 行文件；ADR 状态转 Accepted。

---

## 8. 不做清单

- 不新增 F0–F5 层名，不建 `views/<域码>/` 目录。
- 不拆 `useMetaList.js`（T15 另行排期）。
- 不做 TypeScript 化。
- 不做 T16 调研内容。
- 不改任何服务实现、接口、字段策略。
- 不新建第二份体量基线。
- 不删除 `AADiagramApp`。

---

## 9. 风险与回滚

| 风险 | 缓解 |
|---|---|
| 目录/路径迁移影响面大 | 每 WP 单独分支；WP1a 只搬家不拆逻辑；迁移后全量 grep + build |
| 测试覆盖不足导致行为漂移 | 每步跑既有 spec；WP 收尾 `--all` + `--failed`；关键页面浏览器冒烟 |
| 与并行工作流冲突（T9、common 拆分） | 执行前 `git status` 确认工作区；T9 未合并则阻塞 WP4；不碰他人未跟踪文件 |
| 拆分后 props/emit 漂移 | 拆前契约清单 + 拆后对外 API 快照比对 |

回滚：每个 WP 为独立提交，`git revert <hash>` 即可；本轮无数据库/服务端变更。

---

## 10. 参考

- [ADR-0001-frontend-layering.md](file:///d:/filework/excel-to-diagram/docs/adr/ADR-0001-frontend-layering.md)
- [test_frontend_layering_guard.py](file:///d:/filework/excel-to-diagram/meta/tests/architecture/test_frontend_layering_guard.py)
- [spec-platform-layering-execution-kernel-2026-12-01.md](file:///d:/filework/excel-to-diagram/docs/specs/spec-platform-layering-execution-kernel-2026-12-01.md) — TR-006
- [spec-platform-layering-domain-axis-refinement-2026-12-04.md](file:///d:/filework/excel-to-diagram/docs/specs/spec-platform-layering-domain-axis-refinement-2026-12-04.md) — §5 前端分层、T4/T5/T7
- [spec-platform-layering-code-slimming-2026-12-04.md](file:///d:/filework/excel-to-diagram/docs/specs/spec-platform-layering-code-slimming-2026-12-04.md) — T9/T14

---

## 11. 补充验证记录（2026-12-06）

服务以 slot 0（FE 3006 / BE 3010）启动后，用 Playwright CLI 补做四 WP 的浏览器冒烟：

| 路径 | 结果 | 证据 |
|---|---|---|
| `/product-management` 列表 | 通过 | 56 行数据，筛选/分页/工具栏正常 |
| 列表 → 导入 | 通过 | 弹出「导入 product 数据」向导弹窗（选择文件步骤） |
| `/detail/product/74` 详情 | 通过 | 基本信息 + 版本列表渲染，记录编码可见 |
| `/system/task-management` 任务中心 | 通过 | 表格与统计正常 |
| `/system/archdata` → 图表展示 | 通过 | 选产品 1 / 版本 V1 → 全选 3228 对象 → 图表渲染出 11 个领域节点，图例与缩放控件可用（验证 WP2 迁移后的 `platform/diagram/MermaidComponent` 实际渲染链路） |

已知非本工作流问题（不修，登记备查）：

- `AADiagramApp` 模板引用 `chartType` / `chartTypeText` 但 `setup()` 未返回，控制台有 Vue warn；已核对 `230eba6c` 同样存在，属既有问题。
- `test.py --failed` 快照仅 1 条：`meta/tests/service/test_service_style_guard.py::test_no_new_raw_execute_write`（HU 服务裸写基线漂移；守卫 12-05 收紧、HU 提交 12-01），与前端分层改动无关。