# 平台分层与业务域轴细化 Spec（域清单补全 + 前端分层）

> 状态：**部分已落地**（域轴注册表 + 守卫测试已实施，`domain_violations` 清零；三轴重排未实施，仍待评审）
> 状态更新：2026-12-05（实测 `layering_baseline.json` 已含 `domains` 段，`test_layering_contract.py` 已有 7 项域轴测试）
> 日期：2026-12-04
> 性质：架构口径细化，不新增业务功能、不搬目录、不改表结构
>
> 关联：
> - **分层真源**：[layering_baseline.json](file:///d:/filework/excel-to-diagram/meta/tests/layering_baseline.json) 的 `layers` 段（L0–L5，管依赖方向）
> - **域轴真源**：同文件 `domains` 段（D01–D10 / X1–X3 / P01–P06，管业务归属；`unclassified_policy: fail`）
> - **已实施基线**：[spec-platform-layering-execution-kernel-2026-12-01.md](file:///d:/filework/excel-to-diagram/docs/specs/spec-platform-layering-execution-kernel-2026-12-01.md)（FR-001 六层契约、FR-003 定价、FR-004 项目轴、FR-015 前端分层）
> - **旧提案**：[16-platform-layering-and-domain-partition.md](file:///d:/filework/excel-to-diagram/docs/architecture/16-platform-layering-and-domain-partition.md)（v1.0 提案，L0–L4 + D0–D5，数字已过期）
> - **域专规**：资产 [spec-asset-management-domain-model-2026-11-22.md](file:///d:/filework/excel-to-diagram/docs/specs/spec-asset-management-domain-model-2026-11-22.md)、合同 [spec-strategic-contract-2026-12-03.md](file:///d:/filework/excel-to-diagram/docs/specs/spec-strategic-contract-2026-12-03.md)、质量 [spec-quality-inspection-p0-2026-11-21.md](file:///d:/filework/excel-to-diagram/docs/specs/spec-quality-inspection-p0-2026-11-21.md)、集成 [spec-integration-module-2026-11-15.md](file:///d:/filework/excel-to-diagram/docs/specs/spec-integration-module-2026-11-15.md)、编排 [spec-platform-orchestration-integration-2026-11-22.md](file:///d:/filework/excel-to-diagram/docs/specs/spec-platform-orchestration-integration-2026-11-22.md)

---

## 0. 一句话结论

现存 L0–L5 六层是「层 + 域」被折叠成一根总序的结果，本身可用；真正缺的是**域轴没有枚举、没有机器可读定义**，导致合同、返利、资产、项目、集成这些域**要么没有名字，要么不在守卫视野内**。

本 Spec 只做三件事：把域轴补全成一份可机检的注册表；把 20 个未归层的服务归位；把前端对齐成 FE-L0/L1/L2 三层 + 域平级。

---

## 1. 本次补全的漏项（实测）

上一版只列了「销售 / 采购 / 履约 / 作业 / 财务」，实测 `meta/schemas` 373 个、`meta/services` 429 个（不含 `__init__.py`），实际域与能力如下。

| 漏项 | 实际存在 | 当前落点 | 应归属 | 说明 |
|---|---|---|---|---|
| **资产（EAM）** | schema 10 / service 12 | L3（`asset_lifecycle_*`、`equipment_*`） | **域 D05**，L3 内平级 | `asset_card_handlers.py` 未归层；已有专门域模型 Spec |
| **项目** | schema 4 / service 3 | L1（`project_*`） | **L1 计划轴，不是域** | FR-004 已裁决「项目与任务是同一根轴」；前端无项目页，仅 `GenericObjectList` 动态承载 |
| **集成** | schema 1 / service 2（`integration_*`） | L0 | **L0 平台能力，不是域** | 前端有真实页面：`IntegrationResourceView.vue`、`IntegrationImports.vue`，路由 `/system/integration-*` 4 条 |
| **合同与变更** | schema 29 / service 28 | 部分 L4，**10 个文件未归层** | **域 D07（L4 内共享域）** | `strategic_contract_*` 9 个 + `contract_clause_rule_service` 全部不在守卫视野 |
| **返利** | service 8（`rebate_*`） | **全部未归层** | **销售域 D01** | 合同/结算/计提/履约/报表/批量结算一整条线不可见 |
| **质量** | schema 5 / service 5（`inspection_*` / `quality_*`） | L5 | **L5 共享能力** | schema 用 `inspection*`、service 用 `quality_*`，命名不对称；FR-001 已定为 L5 |
| **制造（MES）** | schema 38 / service 23 | L3 为主 | **域 D04**，L3 内平级 | `work_definition / work_order / work_plan / item_structure`，与仓储不切域（FR-008） |
| **服务与售后** | schema 13 / service 6 | `case_*` 在 L1 | **域 D08**，L1 协同 | `service_request` / `service_catalog_item` / `sla_coverage`；无同名 service 文件，走 case 执行器 |
| **财务结算** | schema 11 / service 12 | 分裂在 L4（发票）与 L5（汇率/税/账期） | **拆策略 + 交易** | 见 §3.3 裁决 4 |
| **组织与主数据** | schema 36 / service 28 | L1 + L2 | **域 D09 主数据 / L1 组织** | `party*`、`items`、`uom`、`org_legal_entity`、`employee` |
| **权限安全** | schema 15 / service 35 | L0 | L0 平台能力 | 含 `field_policy_engine`、`data_permission_*` |
| **审计** | schema 2 / service 9 | L0 | L0 平台能力 | `audit_hash_chain`、`write_scope_auditor` |
| **消息/通知** | schema 5 / service 12 | L1（`notification*`）+ L0（`integration*`） | 编排横切 | 见 §3.2 |
| **导入导出** | schema 1 / service 4 | L0 | L0 平台能力 | `async_import_service`、`import_staging_service` |
| **协作流程** | schema 32 / service 15 | L1（审批/消息/事件）+ L3（`task_group` 等 4 个） | 编排横切 | 同一类协同原语被拆两层（见 §1.2） |
| **元模型与规则** | schema 38 / service 66 | L0 | L0 平台能力 | 最大的一坨，66 个 service |
| **平台基础设施** | service 21 | L0 | L0 平台能力 | 附件/打印/预览/i18n/WS |

> `maintenance* / portal* / report* / bi* / hr*` 五个前缀实测**不存在**（各 0 个文件），不要按行业惯例臆造。

---

## 2. 三条硬证据（现状与口径的差距）

### 2.1 20 个服务文件不在任何层的断言范围内

按 `layers.order` + `module_patterns` 逐文件实测（脚本口径与 `test_layering_contract.py:_match_layer` 一致，匹配模块名不带 `.py`）：

| 层 | 命中文件数 |
|---|---|
| L0 技术平台 | 134 |
| L1 业务平台 | 57 |
| L2 主数据 | 63 |
| L3 作业执行 | 24 |
| L4 商务履约 | 115 |
| L5 横切 | 16 |
| **未命中（不参与方向断言）** | **20（4.7%）** |

未命中清单里 **18 个是合同/返利**（合同 10 + 返利 8），另 2 个是 `master_data_change_interceptor.py`、`rf_telemetry_service.py`。也就是说：**合同与返利这两个域，今天完全没有分层约束**——可以任意 import 任何层，守卫不会报错。

### 2.2 层名与实际内容错位

| 层名 | 实际装的东西 | 错位 |
|---|---|---|
| L1「业务平台」 | `org_*`、`approval_*`、`notification*`、`case_*`、`event_*`、`rule_*` | 是「组织 + 协同」，属于横切，不是平台层 |
| L5「横切」 | `pricing*`、`currency_rate*`、`payment_term*`、`quality_*` | 是「共享业务能力」，不是横切；且 L3 作业层可以依赖它（[L3 may_import](file:///d:/filework/excel-to-diagram/meta/tests/layering_baseline.json#L254-L260)） |
| L3「作业执行」 | 制造 + 设备资产 + 4 个 `task_*` | 任务本质是协同原语，与 L1 审批同族，却被拆到 L3 |

结论：**"横切是不是最上层"之所以难回答，是因为现在有两个横切概念混用**。横切应垂直注入、不占层；定价/汇率/质量是共享能力，应收敛为「被多域复用的业务内核」，放在 L1 之上、域之下，而不是和编排混为一谈。

### 2.3 前端域覆盖极不均衡

前端生产代码：views 86 个文件（15 个一级目录 + 12 个顶层散页）、services 92、stores 14、components 221。

| 后端域 | 前端落点 | 状态 |
|---|---|---|
| 集成 | `SystemManagement/IntegrationResourceView.vue`、`IntegrationImports.vue` + `integrationService.js` | 有真实页面 |
| 设备资产 | `views/Equipment/EquipmentRuntimeBoard.vue` + `equipmentRuntimeService.js` | 只有一张看板 |
| 签署 | `views/signature/` 9 个文件 + `signatureService.js` | 有 |
| 采购 | `views/Purchase/` 2 个文件 | 只有台账页 |
| 项目 / 资产 / 合同 | **0 命中** | 只能靠动态菜单 + `GenericObjectList / ObjectDetailPage / MetaListPage` 承载 |
| 质量 / 维保 | **0 命中** | 前端无入口 |

`src/router/dynamicRoutes.js` 证实：项目、资产、合同等**没有静态路由**，全靠菜单驱动。这意味着前端"域"的物理边界目前主要落在 **通用页组件 + 动态配置** 上，而不是 `views/<domain>` 目录里——这会直接影响前端怎么分层（见 §5）。

---

## 3. 目标模型

### 3.1 三轴

```
纵轴（只向下，3 层）
  L2 域层      10 个业务域（平级，互不 import）
  L1 业务平台  BO 框架 / 元数据运行时 / 查询 / 规则执行 / doc_flow 引擎 / 计划轴（项目+任务）
  L0 技术平台  数据源 / 事务 / 租户 / 日志 / 安全 / 集成 / 元模型 / 权限 / 审计 / 基础设施

横切轴（垂直注入，不占层）
  X1 编排协同  workflow / approval / notification / case / event / task
  X2 治理交付  权限策略 / 租户 / 审计 / 迁移 / 部署
  X3 共享能力  定价 / 汇率 / 税 / 账期 / 金额重算 / 质量判定

域轴（平级，同一 L2 内）
  D01 销售（含返利）  D02 采购与寻源  D03 库存与履约  D04 制造
  D05 设备资产        D06 合同与变更  D07 服务与售后  D08 财务交易
  D09 主数据          D10 组织与权限域（业务侧）
```

### 3.2 域注册表（核心交付物）

在 `layering_baseline.json` 增加 `domains` 段，与 `layers` 并列，机器可读：

```json
{
  "domains": {
    "version": 1,
    "definitions": {
      "D05": {
        "name": "设备资产",
        "layer": "L3",
        "module_patterns": ["^asset_", "^equipment_", "^device_"],
        "schema_patterns": ["^asset_", "^equipment_", "^device_"],
        "frontend_paths": ["src/views/Equipment", "src/services/equipmentRuntimeService.js"],
        "may_depend_on": ["D09", "D03"],
        "ports": ["inventory_posting_service"],
        "spec": "docs/specs/spec-asset-management-domain-model-2026-11-22.md"
      }
    },
    "platform_modules": ["^auth_", "^permission_", "^audit_", "^integration_"],
    "unclassified_policy": "fail"
  }
}
```

三条硬约束：

1. **每个 `meta/services/*.py` 必须恰好命中一个域或 `platform_modules`**，否则 CI 失败（`unclassified_policy: fail`）。这一条直接消灭 §2.1 的 20 个盲区。
2. **域间 import 只能在 `may_depend_on` 声明的方向内**，其余一律违例；跨域写表另由 `test_layer_write_boundaries.py` 守。
3. **`schema` 与 `service` 双侧都要有域归属**，避免"schema 有域、service 无域"的合同式盲区（合同域现状）。

### 3.3 六条归属裁决

| # | 争议 | 裁决 | 理由 |
|---|---|---|---|
| 1 | 项目算不算域 | **不算**，归 L1 计划轴（`project_*` 并列任务） | FR-004 已裁决；前端不建专用页，由动态菜单（`/projects`、`/project-tasks`，GenericObjectList）承载 |
| 2 | 集成算不算域 | **不算**，归 L0 平台能力 | 连接器/凭证/webhook 无业务语义；前端页面属系统管理，不代表它是业务域 |
| 3 | 资产算不算域 | **算**，D05，L3 内与制造平级 | 有独立生命周期（卡片/折旧/停机/点检），已有域模型 Spec |
| 4 | 财务要不要单独一层 | **不要**；拆成「财务策略」与「财务交易」 | 策略（汇率/税/账期/信用）被商务依赖，交易（应收/应付/发票匹配/结算）依赖履约事实。做成层会与"下单查信用额度"成环；只能做平级域 + 单向事件 |
| 5 | 质量放哪 | **X3 共享能力**（L5） | 收货检、生产检、资产检、退货检共用同一判定；放任一业务域都会被迫被其他域 import |
| 6 | 合同放哪 | **D06 独立共享域**，销售/采购单向依赖它 | 合同同时服务销售、采购、返利、签署；放销售域会让采购反向 import 销售 |

### 3.4 财务的拆分口径（最易做错）

| 部分 | 内容 | 归属 | 依赖 |
|---|---|---|---|
| 财务策略 | `payment_term`、`currency_rate`、`tax_code`、信用额度 | X3 共享能力 | 无业务依赖 |
| 财务交易 | `customer_invoice`、`vendor_invoice`、`grir_*`、`billing_plan`、结算 | D08 域（L4 内平级） | 消费 D03 履约事实、D06 合同条款 |
| 过账 | 库存过账 | 唯一端口 `inventory_posting_service` | D03 → D08，禁止反向 |

---

## 4. 依赖规则（可机检）

| # | 规则 | 检查方式 |
|---|---|---|
| R1 | L2 域不得 import 其他域（除 `may_depend_on`） | 扫描 `meta/services` 跨域 import |
| R2 | 域不得 import L1 以上（api / view_config / 前端） | 扫描 `from meta.api` |
| R3 | 平台能力不得 import 任何域 | `platform_modules` 反向扫描 |
| R4 | 共享能力（X3）不得 import 域 | 扫描 `pricing* / currency_rate* / quality_*` 的 import |
| R5 | 编排（X1）只依赖 L1 契约 + 注册的 handler | 扫描 `approval_* / notification* / case_* / task_*` |
| R6 | 域间只允许三条通道：声明（doc_flow 池）/ 事件 / 端口 | 静态扫描 + 端口注册表 |
| R7 | 任何服务文件必须命中域或 platform | `domains.unclassified_policy = fail` |
| R8 | 前端：域不得 import 其他域；平台层不得含业务字面量 | `test_frontend_layering_guard.py` 扩展 |
| R9 | 前端：横切只能经 `platform/contracts` 注入，不得被 store 双向引用 | 扫描 store ↔ service 环 |

---

## 5. 前端分层（FE 侧）

前端不照抄后端 6 层，用 3 层 + 组装根 + 注入。

```
┌ App Shell（唯一允许跨层）  main.js / App.vue / router/index.js / layouts
├ L2 域层    src/views/<domain>/**  + src/views/<domain>/composables
├ L1 业务平台 src/services  src/stores  src/components/business  src/router  src/composables/useMeta*
├ L0 技术平台 src/platform  src/utils  src/components/ui  src/styles  src/composables（通用）
└ 横切（注入） auth / permission / i18n / notification / audit
```

### 5.1 前端域清单（按实测目录）

| 域 | 目录 / 文件 | 规模 | 备注 |
|---|---|---|---|
| 系统管理 | `views/SystemManagement` | 33 | 含权限、集成、导入、迁移 |
| 图表工具 | `views/AADiagramApp` | 13 | **工具域，不是业务域**；内核已归 `platform/diagram` |
| 签署 | `views/signature` | 9 | 合同 D06 的界面 |
| 任务中心 | `views/TaskCenter` + `views/TaskBoard` | 5 | X1 编排协同 |
| 采购 | `views/Purchase` | 2 | 台账页 |
| 设备资产 | `views/Equipment` | 1 | 运行时看板 |
| 主数据 | `views/MasterData` | 1 | 通用页入口 |
| 通知 | `views/NotificationCenter` | 1 | X1 |
| 账户/设置 | `views/AccountSettings`、`views/Settings` | 2 | L1 |
| 系统管理（旧） | `views/SystemAdmin` | 1 | 与 SystemManagement 需合并 |
| 移动端 | `views/mobile` | 2 | 壳 |
| 调试 | `views/dev` | 2 | 不参与分层 |
| 项目 / 资产 / 合同 / 财务 / 质量 | **无目录** | 0 | 由动态菜单 + 通用页承载 |

### 5.2 目录归位

| 现状 | 问题 | 处理 |
|---|---|---|
| `constants/pageTypes.js` | 装 5 个 views 的懒加载注册表，是路由配置却在 L0 | 迁 `router/pageRegistry.js` |
| `components/common/**`（167 个） | `App*` 基础组件与 `Meta*` 业务组件混装 | 拆 `components/ui` 与 `components/business` |
| `composables/useMermaid/**` | 图表内核 | 迁 `platform/diagram`（P0 已开） |
| `views/AADiagramApp/composables/useDiagramData.js` | 被 `EmbeddedChartView` 跨域引用 | 上提 `platform/diagram/data` |
| `stores ↔ services` | `authStore↔authService`、`tenantStore↔permissionService` 成环 | services 不 import stores，参数由调用方传入 |
| `views/*` 直连 `router/detailPathResolver` | 业务直接用路由解析 | 下沉 L1 能力 |

### 5.3 前端现状阈值（冻结，只减不增）

上轮实测 596 个生产文件：T 161 / B 305 / X 27 / D 103。

| 违规类型 | 现状 | 目标 |
|---|---|---|
| T→B（技术平台被业务污染） | 52 | 逐季下降 |
| B→D（业务平台反向依赖域） | 8 | 0 |
| X↔B（横切成环） | B→X 35 / X→B 25 | 0 |
| D→D（域间耦合） | 63 | 0 |
| T→D（平台依赖域） | 6（`pageTypes` 5 + `AppRootLayout` 1） | 0 |

---

## 6. 落地任务

| # | 优先级 | 任务 | 改动范围 | 验收 |
|---|---|---|---|---|
| T1 | P0 | `layering_baseline.json` 增加 `domains` 段；`unclassified_policy: fail` | 1 个 JSON + 1 个守卫 | 未归层 = 0；负向用例可判红 |
| T2 | P0 | 合同/返利 18 个 + 2 个杂项归位（D06 合同、D01 销售、D09 主数据、P04 集成） | 1 个 JSON | 上述 20 个文件全部命中 |
| T3 | P0 | 前端守卫扩 B→D、B→X、T→D 三条规则，冻结存量 | `test_frontend_layering_guard.py` | 负向用例可判红 |
| T4 | P1 | `constants/pageTypes.js` → `router/pageRegistry.js` | 5 处 import | T→D 存量清零 |
| T5 | P1 | `components/common` 拆 `ui/` 与 `business/`，拆 barrel | 167 个文件（分批） | 第一批 21 个纯 UI 原语已迁 `components/ui`（2026-12-04）；第二批业务组件待授权 |
| T6 | P1 | 财务拆分：策略 → X3，交易 → D08；登记单向端口 | 约 12 个服务 | 2026-12-04 注册与守卫完成：`D08` 前置于 `D02`（`supplier_uninvoiced_*` → D08）；登记 `inventory_posting` 单向端口（D03→D08）；域间违例存量冻结 23 条（X3→D01/D02/D08 共 9、D08→D03 1、D03→D08 直连 13），只减不增 |
| T7 | P2 | 项目轴口径落地：`project_*` 固定 L1；前端明确「动态菜单 or 专用页」 | 文档 + 菜单 | 2026-12-04 完成：`project_*` 层轴 L1 与域轴 X1 均入守卫断言；前端沿用动态菜单承载（`/projects`、`/project-tasks`），不建专用页 |
| T8 | P2 | 质量/定价共享能力收口到 `platform/contracts`（后端为端口注册表） | 5 + 2 个服务 | 2026-12-04 完成：新增 `meta/core/contracts`（`finance` / `quality`）运行时契约；`amount_recalc_service`、`amount_trace_service`、`quality_inspection_service` 的 9 条域 import 全部移除，X3→业务域违例清零；财务金额 5 个入口 + 质检 1 个入口经契约解析 |

> 所有任务遵循「**先注册、后搬迁**」：T1/T2/T3 只改守卫与注册表，不动物理路径；T4–T8 才动文件。

---

## 7. 验收

1. `python d:\filework\test.py --file meta/tests/test_layering_contract.py` 全绿，且新增跨域 import 能被负向用例抓到。
2. `meta/services` 未归层文件数 = 0；`core → services` 引用行数 ≤ 100（当前基线 100，只降不升）。
3. 域间违例边 = 0，或全部登记在 `cross_layer_exceptions` 且带 owner + 到期日。
4. 前端：B→D = 0、T→D = 0；B→X / X→B / D→D 不高于上表阈值。
5. 文档 16 不再手写「256 行」等数字，统一改为引用 baseline（避免再次漂移）。

---

## 8. 待确认

1. `D10 组织与权限域（业务侧）` 与 L0 的 `permission_*` 边界：组织架构（`org_*`）算业务域还是平台？建议业务域，权限引擎留 L0。
2. 服务售后（D07）是否与任务中心合并：`case_*` 在 L1、`service_request` 无 service 文件，实际由 case 执行器承载。
3. 制造与设备资产是否拆成两个域：当前 L3 只有 24 个命中文件，拆分前需先补齐 `production_*` 的归属。
4. 合同是否要独立 schema 命名空间：现在 `contract*.yaml` 与 `sales_contract*/purchase_contract*` 并存，容易重复建模。

---

## 附录 A：未归层 20 个文件

合同/签署（10）：`contract_clause_rule_service`、`strategic_contract_actions`、`strategic_contract_clause_insight`、`strategic_contract_clause_triggers`、`strategic_contract_link`、`strategic_contract_obligation`、`strategic_contract_publish`、`strategic_contract_redline`、`strategic_contract_revision`、`strategic_contract_signature`

返利（8）：`rebate_accrual_service`、`rebate_actions`、`rebate_contract_service`、`rebate_fulfillment`、`rebate_report_service`、`rebate_settlement_run_service`、`rebate_settlement_service`、`rebate_volume_service`

其他（2）：`master_data_change_interceptor`、`rf_telemetry_service`

## 附录 B：域专规索引

资产 / 合同 / 质量 / 集成 / 编排各自的字段与流程以现有 Spec 为准，本文只定归属与依赖方向，不重复定义对象模型。