# ADR-0001：前端分层收敛（在既有 FE-L0/L1/L2 上补边界）

| 项 | 内容 |
|---|---|
| 状态 | Accepted（2026-12-06；WP1–WP4 已全部落地，守卫 11/11、体量棘轮 2/2） |
| 日期 | 2026-12-05（初版同日撤回重写） |
| 决策范围 | `src/` 前端分层的口径统一、层内子边界、体量治理 |
| 不在范围 | 后端 `meta/` 分层、组件视觉规范、TypeScript 化、微前端 |
| 前序文档 | [execution-kernel spec TR-006](file:///d:/filework/excel-to-diagram/docs/specs/spec-platform-layering-execution-kernel-2026-12-01.md#L595-L650)、[domain-axis spec §5 T4/T5/T7](file:///d:/filework/excel-to-diagram/docs/specs/spec-platform-layering-domain-axis-refinement-2026-12-04.md#L190-L242)、[code-slimming spec T9](file:///d:/filework/excel-to-diagram/docs/specs/spec-platform-layering-code-slimming-2026-12-04.md) |

> **修订说明**：本 ADR 初版曾提出 F0–F5 六层模型，与仓库中**已实施**的 FE-L0/L1/L2 + App Shell 口径冲突，会形成第四套层名。本版撤回 F0–F5，改为对既有口径做补充决策，不新增层名、不新增顶层目录。

---

## 1. 背景

### 1.1 已落地的事实（本 ADR 的前提，不再重复建设）

| 事实 | 位置 |
|---|---|
| 分层口径：FE-L0 技术平台 / FE-L1 业务平台 / FE-L2 领域页面；App Shell 为唯一跨层例外 | domain-axis spec §5 |
| 前端分层守卫已运行，11 条规则 + 存量冻结名单（components 反向依赖 7 文件、B→X 20 文件等） | [test_frontend_layering_guard.py](file:///d:/filework/excel-to-diagram/meta/tests/architecture/test_frontend_layering_guard.py#L1-L127) |
| `components/common` 第一批 21 个纯 UI 已迁 `components/ui`；`constants/pageTypes.js` 已迁 router（T4/T5） | domain-axis spec §5 |
| 图表内核已归 `src/platform/diagram`，业务侧深层引用被冻结，统一走 `@/platform/diagram` | 守卫规则 5 |
| 前端域承载方式已定：动态菜单 + 通用页（T7），**不建按域专用页面目录** | domain-axis spec T7 |
| 体量棘轮已由并行工作流实现：存量只减不增、新文件默认 ≤800 行 | `meta/tests/test_code_size_ratchet.py` + 基线 `meta/tests/code_size_baseline.json`（已入库） |

### 1.2 初版记录的执行前缺口（历史背景；现状以 D1–D6 与守卫为准）

1. `components/common` 第二批业务组件未拆分（T5 待授权）；`MetaForm.vue` 564 行仍位于 `common`，未拆分。
2. `MermaidComponent.vue` 6,308 行仍物理位于 `components/`，只是在守卫里被冻结，尚未迁入 `platform/diagram`。
3. `src/services` 根目录平铺 61 个文件 / 14,814 行，未做归属划分，守卫也未约束“services 不得引 components”。
4. 前端体量现状：630 文件 / 193,021 行；>800 行文件 48 个 / 72,832 行（37.7%），两个巨型文件（`ComponentComparison.vue` 9,147 行、`MermaidComponent.vue` 6,308 行）约占 8%。

### 1.3 真正缺的不是“再分一层”

前端已有层名、守卫和冻结机制；缺的是**层内子边界**、**services 归属**和**体量阈值统一**。因此本 ADR 只做这三件事。

---

## 2. 决策

### D1：层名与依赖方向以既有 FE-L0/L1/L2 + App Shell 为唯一口径

不新增 F0–F5，不新增顶层 `meta/`、`features/`、`capability/` 目录。

```
App Shell   router / layouts / 应用根组件（唯一允许跨层）
   │
FE-L2 领域页面        src/views
   │
FE-L1 业务平台        services / stores / composables / components/business|common(过渡)
   │
FE-L0 技术平台        platform / utils / constants / styles / components/ui
```

| 层 | 内容 | 允许依赖 |
|---|---|---|
| FE-L0 | `platform/`、`utils/`、`constants/`、`styles/`、`components/ui/` | FE-L0 内部 |
| FE-L1 | `services/`、`stores/`、`composables/`、`components/business/`、`components/common/`（过渡期） | FE-L0、FE-L1 |
| FE-L2 | `views/` | FE-L0、FE-L1 |
| App Shell | `router/`、`layouts/`、应用根组件 | 全部，且不可被任何层 import |

### D2：FE-L1 内部拆三个子边界（不新增目录，靠文件归属 + import 规则）

| 子边界 | 内容 | 约束 |
|---|---|---|
| L1 / primitive 业务原语 | MetaTable、MetaForm、MetaDialog、StateTransitionButtons、ImportDialog、ExportDialog | 可依赖 capability；**不得 import 页面级组件** |
| L1 / engine 元模型页面引擎 | MetaListPage、DetailPage、ObjectPage、AssociationSection、MultiObjectHubPage、PageShell | 可依赖 primitive 与 capability |
| L1 / capability 通用能力 | `services/`、`stores/`、`composables/`（不含 diagram） | **不得 import `components/**` 或 `views/**`** |

物理位置遵既有 T5 决策（`components/ui` + `components/business`，`common` 为过渡名），本 ADR 不引入第二套目录。

### D3：域码只做“归属标签”，不做目录层

- 域码（D01–D10 / P01–P06 / X1 / X3）仅用于 WP3 的 `services` 归属清单与二级目录命名。
- 不在 `views/` 下建域目录（T7 已决定动态菜单承载）。
- 无实际代码的域不建空目录；通用服务（baseService、graphqlClient 等）不强行挂域。

### D4：体量阈值统一到既有 T9 棘轮

- 新文件 ≤800 行；存量文件只减不增，基线冲突取较小值。
- 页面文件（`views/**` 与页面级组件）目标 ≤400 行，先作为评审口径，不设硬门槛。
- **不新建第二份基线**；T9 的 `code_size_baseline.json` 合并入库后作为唯一真源。
- **搬迁必须同步重映射基线**：基线按相对路径记账，`git mv` / 改路径后须把旧路径条目改为新路径（限值不变），否则大文件会被 `test_new_files_under_limit` 判为“新增超限”。

### D5：图表能力按既有方向收尾，不另起切片

- 内核留在 `src/platform/diagram`。
- `MermaidComponent.vue` 迁入 `platform/diagram` 后从冻结名单删除；`AADiagramApp.vue` 是已注册路由的在用页面，保持不动。
- 不再提议 `features/diagram`。

### D6：图表能力在 `platform/diagram` 内的子目录归属

| 子目录 | 内容 | 约束 |
|---|---|---|
| `platform/diagram/mermaid/` | Mermaid 渲染内核（renderer / layout / annotation / style / tooltip / syntax） | 仅经 `@/platform/diagram` 门面对外，业务侧禁止深层 import（守卫规则 5） |
| `platform/diagram/ui/` | 图专用 UI（`LayoutControlPanel`、`LayoutGroupNode`） | 只依赖 FE-L0/FE-L1 能力，不得向上 import views/stores/services |
| `platform/diagram/data/` | 纯数据转换（`hierarchyTree/**`、`diagramDataBuilder`、`serviceModuleDiagramBuilder`） | 只做纯函数转换，**不得发起 HTTP** |
| 留在 `services/meta/` | `archDataConverter.js` | 内含 `apiV2.get('/bo/architecture/preview')` 取数，属 FE-L1 服务层，不下沉 |

新增图表代码的落位判据：发请求 → `services/`；纯转换 → `platform/diagram/data`；图专用组件 → `platform/diagram/ui`；渲染内核 → `platform/diagram/mermaid`。
注意：守卫只校验 **import 方向**，不校验文件落位；落位正确性靠本 D6 + 代码评审保证。

---

## 3. 需要新增的守卫规则（在初版 9 条之上，现共 11 条）

| 编号 | 规则 | 说明 |
|---|---|---|
| R10 | primitive 文件（MetaTable/MetaForm/MetaDialog/StateTransitionButtons/ImportDialog/ExportDialog）不得 import engine 文件（MetaListPage/DetailPage/ObjectPage/AssociationSection/MultiObjectHubPage/PageShell） | 防原语反向依赖页面编排 |
| R11 | `services/**`、`stores/**`、`composables/**` 不得 import `components/**` 或 `views/**` | 现有守卫只覆盖 services→views、B→X |
| R12 | 单文件行数接入 T9 棘轮（含 `src/` 的 `.js/.vue`） | 不新增第二套阈值 |

存量违规仍用冻结名单承接，只减不增；新增违规直接红。

---

## 4. 与后端分层的对应（仅沟通用）

| 后端 | 前端 | 说明 |
|---|---|---|
| L0 技术平台 | FE-L0 | 同为无业务基座 |
| L1 业务平台（组织协同） | FE-L1 capability + App Shell | 组织/权限上下文 |
| L2 主数据/规则 | FE-L1 engine + capability（字段策略消费） | 前端是规则消费者 |
| L3 作业执行 | FE-L2 作业型页面（任务中心/导入/审批） | 页面形态 |
| L4 商务履约 | FE-L1 engine 的 List Report / Object Page | 单据由渲染器承载 |
| L5 横切 | FE-L1 capability（权限/审计/打印/导出） | 同类横切 |

不建立 `L0`–`L5` 式前端目录，映射只用于跨团队沟通与跨栈检索。

---

## 5. 后续工作包（执行 spec 另立，不在本 ADR 展开）

| 工作包 | 内容 | 验收 |
|---|---|---|
| WP1 | `components/common` 第二批业务组件拆分；两份 `MetaForm` 合并 | 守卫中 7 个 components 反向依赖文件归零 |
| WP2 | `MermaidComponent` 迁入 `platform/diagram`；`AADiagramApp` 保持路由不变 | diagram 相关冻结项清空，业务侧只经 `@/platform/diagram` |
| WP3 | `services` 61 个根文件归属清单与分包（通用 / 元模型 / 域码） | 根目录无业务服务；R11 零违规 |
| WP4 | 前端体量棘轮并入 T9 基线（含页面 ≤400 行评审口径） | CI 同时校验前端与后端 |

每个工作包的门槛：`python d:\filework\test.py --file "meta/tests/architecture/test_frontend_layering_guard.py"` 全绿 + E2E 冒烟 + 不夹带功能改动。

---

## 6. 备选方案

| 方案 | 结论 | 理由 |
|---|---|---|
| A. F0–F5 六层（本 ADR 初版） | **撤回** | 与已实施的 FE-L0/L1/L2 冲突，造成四套口径 |
| B. 新增 `meta/`、`features/`、`capability/` 顶层目录 | 否决 | 与 T5 的 `ui/business` 二分、T7 的“不建域目录”冲突 |
| C. 只加 lint，不动 `common` | 否决 | 7 个冻结文件永远清不掉，口径继续漂移 |
| D. 全面 FSD / DDD 四层 | 否决 | 元模型引擎与动态菜单的现实无法套用 |
| E. 本版：既有层名 + 层内三子边界 + 域码标签 + 统一棘轮 | 采纳 | 与已落地实现一致，增量最小 |

---

## 7. 后果

正面：

- 不产生新层名，现有守卫、冻结名单、T4/T5/T7/T9 决策全部可复用。
- primitive / engine / capability 的边界可直接用 import 规则校验，不依赖目录大迁移。
- `services` 有明确归属路径，前后端域码可互相检索。

负面 / 风险：

- 子边界靠“文件名单”维护，新增 Meta* 组件时需同步登记，否则规则失效；WP1 需同时产出登记清单。
- `components/common` 过渡期会同时存在 primitive 与 engine，评审需按文件判定，不能只看目录。
- WP1–WP4 任一动作都可能触及路由懒加载路径，必须单独立项并用 E2E 护航。

---

## 8. 待决事项

1. WP3 的 services 三级划分（`platform` / `meta` / `domain/<码>`）是否作为最终形态，还是仅 `domain/<码>` 一层。
2. `MetaForm.vue`（564 行）归 primitive 还是 engine，以及是否纳入 T14 同类拆分。
3. 页面文件 ≤400 行是否升级为硬门槛及生效时间。
4. TypeScript 化另立 ADR，本 ADR 不涉及。

---

## 9. 参考

- [test_frontend_layering_guard.py](file:///d:/filework/excel-to-diagram/meta/tests/architecture/test_frontend_layering_guard.py) — 既有守卫（11 条）与冻结名单
- [spec-platform-layering-execution-kernel-2026-12-01.md](file:///d:/filework/excel-to-diagram/docs/specs/spec-platform-layering-execution-kernel-2026-12-01.md) — TR-006 前端分层
- [spec-platform-layering-domain-axis-refinement-2026-12-04.md](file:///d:/filework/excel-to-diagram/docs/specs/spec-platform-layering-domain-axis-refinement-2026-12-04.md) — §5 前端分层、T4/T5/T7
- [spec-platform-layering-code-slimming-2026-12-04.md](file:///d:/filework/excel-to-diagram/docs/specs/spec-platform-layering-code-slimming-2026-12-04.md) — T9 体量棘轮
- [component-layers.md](file:///d:/filework/excel-to-diagram/.trae/rules/core/component-layers.md)、[COMPONENT_LAYER_GUIDE.md](file:///d:/filework/excel-to-diagram/src/styles/COMPONENT_LAYER_GUIDE.md)