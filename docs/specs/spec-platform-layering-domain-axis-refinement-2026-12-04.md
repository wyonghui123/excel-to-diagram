# 平台分层与业务域轴细化 Spec（域清单补全 + 前端分层）

> 状态：**P1 已落地**（域轴注册表 + 守卫测试已实施；P1.0–P1.3 已完成；§11 SSOT 任务 T0/T9–T16 全部落地，`test_layering_contract.py` 33 passed；535 个服务模块层/域命中率 100%；三轴重排未实施，仍待评审）
> 状态更新：2026-12-05（P1.2 已提交 `d66c2770`；T13–T16 已合并 `a89689f9`；新增 §9 新对象自动归属与守卫、§10 头部产品对标与补充项、§11 单一事实（SSOT）审视与实现任务、§12 元数据模型驱动下的 SSOT 实现细化）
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
| **合同与变更** | schema 29 / service 28 | 部分 L4，**10 个文件未归层** | **域 D06（L4 内共享域）** | `strategic_contract_*` 9 个 + `contract_clause_rule_service` 全部不在守卫视野 |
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

> **2026-12-05 实测更新**：上述 20 个盲区已全部归位；`meta/services` 535 个模块（429 顶层 + 106 子包）层命中率 100%，`domain_layer_alignment` 已固化 50 个越界组合。但"命中"目前仍是历史整理结果、不是机制保证——新增未命中前缀会被静默跳过，见 §9。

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
  X2 治理交付  权限策略 / 租户 / 审计 / 迁移 / 部署（当前未在 baseline 注册，实际落 P02 / P03，暂不作为独立域）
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
| T9 | P0 | G1：新增 `test_every_service_module_has_layer`，未命中层即失败（含子包） | `meta/tests/test_layering_contract.py` | 现存量 0；新增未登记前缀的负向用例可判红 |
| T10 | P0 | G2：`_scan_layer_domain_pairs` 扩到全部模块（含子包） | 同上 | 子包域-层组合纳入断言 |
| T11 | P1 | G3：`domains.schema_patterns` + schema 域归属棘轮（文件级，不改 YAML/DB） | baseline + 守卫 | 新增 schema 未登记域即失败；存量豁免冻结 |
| T12 | P1 | S1：`prefix_registry`（`domain / layer / owner / since`） | baseline + 守卫 | 新顶层前缀未登记即失败 |

> 所有任务遵循「**先注册、后搬迁**」：T1/T2/T3 只改守卫与注册表，不动物理路径；T4–T8 才动文件。
> T9–T12 的 SSOT 细化为 T13–T16（共享逻辑抽取、常量迁基线、prefix_registry 派生校验、元一致性测试），见 §11.4。

---

## 7. 验收

1. `python d:\filework\test.py --file meta/tests/test_layering_contract.py` 全绿，且新增跨域 import 能被负向用例抓到。
2. `meta/services` 未归层文件数 = 0；`core → services` 引用行数 ≤ 100（当前基线 100，只降不升）。
3. 域间违例边 = 0，或全部登记在 `cross_layer_exceptions` 且带 owner + 到期日。
4. 前端：B→D = 0、T→D = 0；B→X / X→B / D→D 不高于上表阈值。
5. 文档 16 不再手写「256 行」等数字，统一改为引用 baseline（避免再次漂移）。
6. 新增未登记前缀 / 未登记 schema：G1 / G3 的负向用例必须判红（不能静默跳过）。
7. G1–G3 落地后 `python d:\filework\test.py --file meta/tests/test_layering_contract.py` 全绿，且断言数不少于当前 23 项。

---

## 8. 待确认

1. `D10 组织与权限域（业务侧）` 与 L0 的 `permission_*` 边界：组织架构（`org_*`）算业务域还是平台？建议业务域，权限引擎留 L0。
2. 服务售后（D07）是否与任务中心合并：`case_*` 在 L1、`service_request` 无 service 文件，实际由 case 执行器承载。
3. 制造与设备资产是否拆成两个域：当前 L3 只有 24 个命中文件，拆分前需先补齐 `production_*` 的归属。
4. 合同是否要独立 schema 命名空间：现在 `contract*.yaml` 与 `sales_contract*/purchase_contract*` 并存，容易重复建模。

---

## 9. 新对象 / 新模块的自动归属与守卫（2026-12-05 细化）

> 目标：让"后来新增的代码/对象"不是靠自觉，而是靠守卫自然归属。原则：**只做静态文件扫描，不连 DB、不写运行时元数据**。

### 9.1 现状缺口（实测）

| 缺口 | 现状 | 后果 |
|---|---|---|
| 层归属不强制 | `_match_layer` 未命中返回 `None`，方向扫描直接 `continue`（[test_layering_contract.py](file:///d:/filework/excel-to-diagram/meta/tests/test_layering_contract.py#L184-L190)、[L259-L261](file:///d:/filework/excel-to-diagram/meta/tests/test_layering_contract.py#L259-L261)） | 新前缀模块静默逃逸，不报错 |
| 子包只查域不查层-域 | `_scan_layer_domain_pairs` 仍用顶层迭代器 | 子包域-层错配不可见 |
| schema 无域归属 | `domains` 段没有 `schema_patterns`；`meta/schemas` 无对象级 `domain` 字段 | 新对象（YAML）完全不受守卫 |
| 域间依赖是固定清单 | `DOMAIN_FORBIDDEN_EDGES` 为枚举 | 新域 / 新方向不会自动禁止 |
| 顶层前缀无注册表 | `module_patterns` 是正则清单 | 新前缀归属无人回答、无人负责 |

### 9.2 G1：层归属必填（P0）

- 新增 `test_every_service_module_has_layer`，扫描 `_iter_all_service_modules()`（含子包）。
- 规则：`_match_layer(rel) is None` → **直接失败**，报相对路径并给出"登记 pattern / 新增前缀"的修复提示。
- 存量：2026-12-05 实测 535 个模块（429 顶层 + 106 子包）层命中率 100%，启用成本为 0。
- 例外：只允许 `layer_exceptions` 登记（`owner` + `expires_at`），沿用 `cross_layer_exceptions` 口径，不允许"未命中即跳过"。

### 9.3 G2：子包纳入域-层对齐（P0）

- `_scan_layer_domain_pairs` 改用全量迭代器，`test_domain_layer_alignment` 覆盖子包模块。
- 子包域由 `subpackage_domains` 提供，层由父路径前缀命中；未命中交由 G1 拦截。

### 9.4 G3：schema 侧域归属棘轮（P1）

- `domains` 段增加 `schema_patterns`（如 `"^asset_"`），只做"**文件 → 域**"的静态映射。
- 新增 `test_every_schema_has_domain`：未命中者记入 `schema_domain_exceptions`（冻结存量、只减不增），**新增未命中直接失败**。
- 不改 YAML、不新增 `domain:` 字段、不读 DB。
- 说明：`resource_types.yaml` 中的 `domain / sub_domain` 是权限资源类型（层级资源），不是业务域，G3 不把它当作域声明。

### 9.5 新对象开发 DoD（六条）

1. schema 文件命中 `schema_patterns`，或在 `domains` 中新登记域。
2. service 模块同时命中 layer + domain（G1 强制）。
3. 子包目录登记 `subpackage_domains`。
4. 跨域依赖只允许 `may_depend_on` / 端口 / 事件三条通道。
5. 新顶层前缀登记 `prefix_registry`（`domain / layer / owner / since`，见 §10）。
6. schema 变更必须带 migration + 版本兼容说明（复用现有 `versions` 概念，不新增表）。

### 9.6 与运行时元数据对象的边界

- 运行时 `domains / sub_domains / business_objects / service_modules / versions` 表保持**独立**；G1–G3 是静态文件扫描，不连 DB、不读写这些对象。
- 未来统一时只增加 `runtime_domain_code` 映射（如 `D08` ↔ 元数据 domain code），不改表、不迁移数据；本 Spec 不引入 YAML `domain:` 必填字段。
- 术语三分，禁止混用：本文 `domains`（代码归属）/ 元数据 `Domain·SubDomain`（运行时对象）/ 租户隔离 domain separation（ServiceNow 语义）。

---

## 10. 头部产品对标与补充项（2026-12-05）

### 10.1 对标结论

| 产品 / 机制 | 关键做法 | 对我们的补充 | 优先级 |
|---|---|---|---|
| **SAP ABAP Repository** | 命名空间（`Z/Y` 或 `/NS/`）+ 包层级 + software component + transport | `prefix_registry`；变更携带发布单元 | P0 / P1 |
| **SAP Clean Core** | 扩展 side-by-side；只依赖 released API，不污染核心 | 模块公开面：`public / internal / contracts`，跨域仅走契约 | P1 |
| **Oracle Fusion Taxonomy** | Product Line → Product Family → Application → Module / logical business area | 域层级 taxonomy（可选 `parent` / `capability`），当前 D01–D10 平级 | P2 |
| **Salesforce Metadata** | metadata 类型/组件；namespace；2GP 版本 `major.minor.patch`，一个 namespace 多包共享 | schema 版本 + 域级 namespace + 版本兼容策略 | P2 |
| **Dynamics 365 Solutions** | 系统层 / 托管层 / 单一非托管层；publisher 与归属 | 归属人（owner）进入 domains 与豁免；自定义层概念 | P1 / P2 |
| **ServiceNow** | scoped application 的 private/global scope；平台级 domain separation（`sys_domain`） | 默认 private，global 需例外登记；租户隔离**不并入**域轴 | P1 |
| **ArchUnit FreezingArchRule** | ViolationStore 冻结存量，只报新增；修复后自动收缩 | 现有棘轮已等价；补 owner + 到期 + 重生成命令 | P0（部分已有） |

### 10.2 补充清单

| # | 补充项 | 现状 | 优先级 |
|---|---|---|---|
| S1 | `prefix_registry`：新顶层前缀必须登记 domain/layer/owner | 无 | P0 |
| S2 | 严格层命中（G1），未命中即失败 | 静默跳过 | P0 |
| S3 | 模块公开面：跨域只允许 `contracts` / 端口 | 仅 X3 有 `meta/core/contracts` | P1 |
| S4 | 归属人 + 豁免到期，从 `cross_layer_exceptions` 扩到 `domains` / 前缀 | 豁免已有 owner/到期 | P1 |
| S5 | CI 快车道：按改动文件触发分层 + schema 检查，而非只靠全量 | 仅 `--all` 触发 | P1 |
| S6 | 域层级 taxonomy，未来映射元数据 `SubDomain` | 平级 | P2 |
| S7 | 版本 / 发布单元：schema version + migration；代码域版本后置 | 无代码层版本 | P2 |
| S8 | 自定义 BO 创建时校验域归属（运行时） | 无 | P2（静态守卫不覆盖） |

> 明确不做：ServiceNow 式租户 `domain separation` 与本文业务域轴合并——两者是不同问题，混用会让域轴失去"代码归属"的可判定性。

---

## 11. 单一事实（SSOT）审视与实现任务（2026-12-05）

> 目标：同一事实只允许一个可机读定义；其余（测试、脚本、文档、工具）都是**派生视图或冻结快照**，且必须与真源双向一致。
> 判定标准：改一个域/层的归属，只应改 1 处；改错会红，不会静默分叉。

### 11.1 真源盘点

| 类别 | 位置 | 应扮演角色 |
|---|---|---|
| 唯一真源 | `meta/tests/layering_baseline.json`（`layers` / `domains` / `domain_layer_alignment` / `domain_violations` / `baseline_meta`） | 唯一可写归属事实 |
| 逻辑实现 | `meta/tests/test_layering_contract.py` 的 `_match_layer` / `_match_domain` / `_resolve_domain` | 只做读取与判定，不藏事实 |
| 文档 | `AGENTS.md` §8、本 Spec、`docs/architecture/16-*` | 只引用真源，不复制清单 |
| 运行态 | DB `domains / sub_domains / business_objects / service_modules / versions` | 独立对象，不由静态守卫写入 |
| 工具 | `scripts/debug/inspect/layer_domain_matrix.py` | 诊断视图；当前自实现匹配且被 gitignore |

### 11.2 冲突清单（实测）

| # | 冲突 | 证据 | 后果 |
|---|---|---|---|
| C1 | 匹配逻辑 2 份实现 | 守卫 [L184-L190](file:///d:/filework/excel-to-diagram/meta/tests/test_layering_contract.py#L184-L190) vs 矩阵脚本自实现 | 守卫与诊断结论可能不一致 |
| C2 | 下游层归属硬编码在测试 | `_target_layer` 把 `meta.core/api/tools` 写死为 L0 | 新增外部根需改代码，不是改基线 |
| C3 | 业务期望清单在测试代码 | `FINANCE_STRATEGY_MODULES` / `FINANCE_TRANSACTION_MODULES` / `DOMAIN_FORBIDDEN_EDGES`（[L587-L622](file:///d:/filework/excel-to-diagram/meta/tests/test_layering_contract.py#L587-L622)） | 同一归属事实写两份，改一处漏一处 |
| C4 | 文档与守卫行为相反 | [AGENTS.md](file:///d:/filework/excel-to-diagram/AGENTS.md) §8「未命中不参与方向断言」 | 新人按文档写出逃逸模块 |
| C5 | Spec 编号与 baseline 冲突 | 本文件 §1 原写合同 `D07`（baseline `D06`）；§3.1 列 `X2` 但 baseline 无 X2 | 读者按错编号找域 |
| C6 | 豁免机制 4 套口径 | `cross_layer_exceptions` / `domain_violations` / `domain_layer_alignment.exceptions` / 拟议 `schema|layer_exceptions` | 到期与 owner 校验覆盖不全 |
| C7 | 拟议 `prefix_registry` 与 `module_patterns` 重复表达同一事实 | §10 S1 + §9.1 末行 | 典型的「第二真源」引入风险 |
| C8 | 空域无解释 | `D07.module_patterns = []`（[baseline L175-L179](file:///d:/filework/excel-to-diagram/meta/tests/layering_baseline.json#L175-L179)） | 被误读为漏登记 |
| C9 | 诊断产物不可复现 | `scripts/debug/` 被 gitignore | 结论无法在 CI / 他人机器重放 |

### 11.3 目标结构（仍只有 1 个 JSON）

```jsonc
{
  "layers": {
    "definitions": { "L0": { "module_patterns": [], "may_import": [], "owner": "..." } },
    "external_roots": { "meta.core": "L0", "meta.api": "L0", "meta.tools": "L0" },  // 新增：替代 C2
    "layer_exceptions": [ { "module": "...", "owner": "...", "expires_at": "...", "reason": "..." } ]
  },
  "domains": {
    "definitions": {
      "D05": {
        "name": "设备资产", "kind": "business", "owner": "...",
        "module_patterns": ["^asset_"],
        "schema_patterns": ["^asset_", "^equipment_", "^device_"]   // 新增：G3，与 module_patterns 互不推导
      },
      "D07": { "module_patterns": [], "placeholder_reason": "由 case_* 执行器承载" }  // 新增：C8
    },
    "golden_modules": { "rebate_actions": "D01" },                  // 新增：从测试常量迁入（C3）
    "forbidden_edges": ["X3->D01", "D08->D03"],                     // 新增：从测试常量迁入（C3）
    "prefix_registry": { "rebate": { "domain": "D01", "layer": "L4", "owner": "...", "since": "2026-12-05" } },
    "schema_domain_exceptions": [ { "schema": "...", "owner": "...", "expires_at": "...", "reason": "..." } ],
    "runtime_mapping": {}                                            // 预留：Dxx ↔ 元数据 domain code，唯一映射点
  }
}
```

三条 SSOT 约束：

1. `schema_patterns` **不得**由 `module_patterns` 推导（`quality_*` service 对 `inspection*.yaml` schema，命名本就不对称）。
2. `prefix_registry` 是**派生冻结视图**：`domain/layer` 必须等于 `_match_domain` / `_match_layer` 实算结果，冲突即测试失败，禁止成为第二份归属表。
3. `golden_modules` / `forbidden_edges` 迁入后，守卫代码里**不得**再出现业务模块名常量。

### 11.4 任务分解（按依赖顺序，T0 已完成）

| # | 优先级 | 任务 | 改动文件 | 验收（含负向） |
|---|---|---|---|---|
| T0 | P0 | 修 Spec 编号与未注册轴（C5） | 本文件 §1 / §3.1 | 本轮已完成：合同 `D07→D06`；`X2` 标注「未注册，落 P02/P03」 |
| T13 | P0 | 抽 `meta/tests/shared/layering.py`：`load_baseline` / `match_layer` / `match_domain` / `resolve_domain` / `iter_all_service_modules` / `scan_pairs`；守卫与矩阵工具共用；`_target_layer` 改读 `layers.external_roots` | 新增 1 个共享模块；改守卫与 `scripts/debug/inspect/layer_domain_matrix.py` | 重构前后矩阵输出逐字节一致；现有 23 项测试全绿且断言不变 |
| T9 | P0 | G1 `test_every_service_module_has_layer`（含子包）；未命中→失败，仅 `layers.layer_exceptions`（owner + 到期）可豁免 | 守卫 | 现存量 0；**负向**：注入 `zz_unregistered` 前缀断言失败，报错含「登记 pattern / 新增 prefix_registry」 |
| T10 | P0 | G2 `scan_pairs` 改用全量迭代器；子包域**按父目录**取（`subpackage_domains` 优先于文件名正则） | 守卫 | 子包 `(domain, layer)` 进入 `test_domain_layer_alignment`；`subpackage_domains` 键必须真实存在（防幽灵条目） |
| T14 | P1 | 测试常量迁 baseline（C3）：`FINANCE_*` → `domains.golden_modules`；`DOMAIN_FORBIDDEN_EDGES` → `domains.forbidden_edges` | baseline + 守卫 | 守卫文件内 `grep` 不到 `rebate_` / `customer_invoice_service` 等业务常量；`test_domain_negative_cases` 改读 `golden_modules` |
| T12 | P1 | `prefix_registry` 重构（C7）：键=顶层模块名首 token；只做「已登记 + 与实算一致」双校验 | baseline + 守卫 | **负向**：registry 写 `rebate: D02` 与实算 `D01` 冲突 → 判红；新增未登记前缀 → 判红 |
| T11a | P1 | schema 只读盘点（不改基线）：输出 373 个 schema 的 `命中域 / 未命中 / 多域冲突` 三张清单 | 一次性脚本（非 gitignore 目录）或测试内打印 | 产出 gap 数；gap > 30 时按「P01–P06 平台域优先」分批冻结 |
| T11 | P1 | G3 `test_every_schema_has_domain`：范围 `meta/schemas/*.yaml`（排除 `examples/`）；未命中进 `schema_domain_exceptions`，**新增未命中直接失败** | baseline + 守卫 | **负向**：新增 `zz_new_object.yaml` 判红；豁免条目缺 owner/到期 → 元测试判红 |
| T15 | P1 | SSOT 元一致性测试组（C6/C8）：① `order` 键集 == `definitions` 键集（layers/domains）；② `allowed_layers` 键集 == `domains.definitions` 键集；③ `allowed_layers[d]` 每层必须是合法 layer code 且该组合在 `layers.may_import` 中可落地；④ 空 `module_patterns` 必须带 `placeholder_reason`；⑤ 所有豁免块纳入 `validate_meta`（owner/expires_at/reason） | 守卫 + `meta/tests/shared/baseline_meta.py` | 5 条各配负向样例（临时构造 dict 断言失败） |
| T16 | P2 | 文档同步（C4）：`AGENTS.md` §8 改为「未命中即失败（G1）」；`meta/services/INDEX.md` 若含域清单改为引用 baseline | 2 个文档 | `grep "未命中不参与"` 为空；文档不再出现手写计数 |

### 11.5 明确不做

- 不新建平行真源（禁止 `domains.yaml` / 第二份 JSON）。
- 不在 schema YAML 加 `domain:` 必填字段（G3 只做文件级静态映射）。
- 不读写 DB、不连运行态元数据表。
- 不让 `prefix_registry` 与 `module_patterns` 双写同一归属。
- 不合并 ServiceNow 式租户 `domain separation`。
- 不放宽未命中为「跳过」（G1 引入后，AGENTS.md 旧口径同步作废）。

### 11.6 风险与回滚

| 风险 | 触发条件 | 回滚方式 |
|---|---|---|
| G1 立刻红 | 存在未命中模块 | 已实测 535/535 命中；若出现，登记 `layer_exceptions`（owner + 到期），不得退回「跳过」 |
| T11 存量缺口过大 | T11a 盘点 gap > 30 | 只冻结存量（`schema_domain_exceptions`），按平台域 → 业务域两批推进 |
| T13 重构改变判定 | 共享模块抽取引入行为差异 | 重构前后各生成一次 `layer_domain_matrix.json` 做逐字节 diff，不一致即回滚 |
| registry 与 patterns 分叉 | 手工改 registry 不改正则 | T12 的双向一致性测试直接判红，冲突以 `module_patterns` 为真源 |

### 11.7 验收补充（并入 §7）

8. `python d:\filework\test.py --file meta/tests/test_layering_contract.py` 全绿，断言数 ≥ 23 + T9–T15 新增项。
9. 三类负向必须判红：未登记前缀、未登记 schema、registry 与实算冲突。
10. `grep "未命中不参与"` 在 `AGENTS.md` 中为空。

---

## 12. 元数据模型驱动下的 SSOT 实现细化（2026-12-05）

> §11 只回答「代码归属」一条事实。本节把同一方法推广到元数据驱动链路，回答四个问题：每条事实的**可写源**是哪个文件、谁是**派生视图**、由哪条**命令重生**、由哪条**守卫拦截**。
>
> 三条总原则：
> 1. **一条事实只有一个可写源**，其余都是派生视图；
> 2. **派生视图只允许命令重生**，不得手改（文件头标注 + 守卫）；
> 3. **静态守卫不读 DB**，运行时建模实例不反向进入代码归属。

### 12.1 事实域清单（F1–F10）

| # | 事实 | 唯一可写源 | 派生 / 运行态 | 现有守卫或重生命令 | 状态 |
|---|---|---|---|---|---|
| F1 | 对象形态（字段/类型/关系/索引） | `meta/schemas/*.yaml`（373 个） | `meta/schemas/generated_schema.sql`（提交物）+ 运行库 DDL | `python -m meta.tools.sync_schema --check --against snapshot --tracked-only`（pre-commit Schema drift） | 已守住 |
| F2 | 租户范围 | F1 同一 YAML 的 `tenant` 声明 | `meta/core/tenant_tables_generated.py` | `python tools/gen_tenant_tables.py --check --tracked-only`（pre-commit） | 已守住 |
| F3 | 声明键（defaults / validations / guards / doc_flow / ui_view_config） | F1 同一 YAML 的声明块 | `declaration_schema.KNOWN_KEYS` + 各消费端 | `python -m meta.tools.declaration_gate`（pre-commit） | 已守住 |
| F3b | 能力 / 效果 / 种子声明 | `meta/config/bo_capabilities.yaml`、`effects.yaml`、`bo_seed_requirements.yaml` | `meta/core/bo_capabilities.py`、`effects_loader.py`、`bo_completeness.py` | `meta/tests/service/test_bo_capabilities.py`、`test_effects_loader.py`、`test_bo_completeness.py` | 已守住 |
| F4 | UI 视图 | F1 同一 YAML 的 `ui_view_config` / `ui_view_configs` | 运行时 `get_ui_config` 返回体 | `python -m meta.tools.validate_ui_view_config`（已存在，**未进 pre-commit**） | **缺口** |
| F5 | 页面类型 | `meta/schemas/menu.yaml::page_type.enum_values` | `src/router/pageRegistry.js`（PAGE_TYPE / 渲染器 / 路由模板） | 无跨端契约测试 | **缺口** |
| F6 | 消息与错误码 | `meta/messages/message_catalog.yaml` | `meta/core/error_codes.py` + 前端提示 | `python -m meta.core.message_catalog --check`（pre-commit） | 已守住 |
| F7 | 代码归属（层 / 域） | `meta/tests/layering_baseline.json` | `prefix_registry`（派生冻结）、矩阵工具、INDEX | `test_layering_contract.py`（33 passed） | 已守住 |
| F8 | 运行时建模元数据 | 六张 P01–P06 元模型**实例**：`domain` / `sub_domain` / `business_object` / `service_module` / `version` / `product`（DB 行） | 建模工作区页面 | 刻意无守卫；**不得参与 F7** | 需术语隔离 |
| F9 | 平台完备性 | `meta/config/platform_baseline.json` | `platform_check --all` 报告 | `python -m meta.tools.platform_check --all` | 已存在，豁免格式待统一 |
| F10 | 文档索引 | `docs/specs/*.md` | `docs/specs/INDEX.md` | `python scripts/gen_specs_index.py`（pre-commit） | 已守住 |

**F8 关键澄清**：

- `domain` / `sub_domain` / `business_object` 等表不是「代码域轴」的第二份定义，而是元模型 YAML 的**实例数据**；它们在代码侧的归属是 `P01–P06`。
- F7 的 `D01–D10` 是**代码归属码**，与运行时 `domain.code` 不是同一概念；二者只在 `layering_baseline.json::domains.runtime_mapping` 做一对一映射（可选填写，仅静态校验）。

### 12.2 四条不变量

| # | 不变量 | 判定方式 |
|---|---|---|
| I1 | YAML 是形态唯一可写源；`generated_schema.sql`、`tenant_tables_generated.py`、`INDEX.md` 只允许命令重生 | 派生文件头 `AUTO-GENERATED` + 守卫；手改即红 |
| I2 | 新增 BO 必须一次满足**六件套**：schema 域命中、层命中、`ui_view_config` 三态、migration、声明键合法、租户注册 | 由 `meta/tools/new_bo.py` 脚手架一次产出，六条守卫各拦一类 |
| I3 | 静态守卫不读 DB | 守卫只读仓库文件；F8 不进 G1 / G3 |
| I4 | 同一事实不得有两份可写清单 | 跨语言用契约测试锁一致性（如 F5），不复制枚举 |

### 12.3 任务分解

| # | 优先级 | 任务 | 改动 | 验收（含负向） |
|---|---|---|---|---|
| M1 | P0 | 派生文件只读化 | `sync_schema.py` 写 F1 时注入 `-- AUTO-GENERATED ...` 头；`gen_tenant_tables.py` 注入 `# AUTO-GENERATED`；新增 `test_generated_artifacts_are_readonly` | 手改任一派生文件 → 红；重生命令后无 diff；先确认无消费方按首行解析 |
| M2 | P0 | F4 纳入提交门槛 | pre-commit 增加 `ui-view-config` 钩子（files: `^meta/schemas/.*\.ya?ml$`），入口 `python -m meta.tools.validate_ui_view_config` | 现网全绿；负向：删除 list / form / detail 任一态、引用不存在字段 → 红 |
| M3 | P1 | F5 跨端契约 | 新增 `meta/tests/test_page_type_contract.py`：解析 `menu.yaml` 的 `page_type.enum_values` 与 `pageRegistry.js` 的 `PAGE_TYPE` 键集，要求「每个枚举值有渲染器」，反向白名单仅限内部页 | 负向：菜单新增未实现类型 → 红；不引入代码生成 |
| M4 | P1 | 豁免体系统一 | `drift_allowlist.json` / `layer_exceptions` / `schema_domain_exceptions` / `platform_baseline` 统一字段 `{key, owner, expires_at, reason, issue}`，复用 `meta/tests/shared/baseline_meta.py` | 缺 owner / 过期 → 元测试红；分两次提交：先加校验、后补字段 |
| M5 | P1 | 脚手架补六件套 | `meta/tools/new_bo.py` 增 `--domain`，生成 `ui_view_config` 三态骨架、migration、测试、DoD 六行清单 | 用 `zz_demo` 建 → 删，G1 / G3 / declaration / ui-view 全绿且无残留 |
| M6 | P2 | F8 术语隔离与映射 | baseline 增 `domains.runtime_mapping`（可选、只读）；文档标注「代码域轴 ≠ 建模域」 | 填写则键集必须 ⊆ `domains.definitions`；不填不红 |
| M7 | P2 | 体检入口收敛 | 不新增脚本；本 spec 固定元数据体检命令，供 CI 快车道引用 | 命令本地全绿；CI 串同一清单 |

M7 命令清单：

```powershell
python -m meta.tools.sync_schema --check --against snapshot --tracked-only
python tools/gen_tenant_tables.py --check --tracked-only
python -m meta.tools.validate_ui_view_config
python -m meta.tools.platform_check --all
python d:\filework\test.py --file meta/tests/test_layering_contract.py
```

### 12.4 执行顺序

| 阶段 | 任务 | 合并方式 |
|---|---|---|
| Phase A（P0） | M1 → M2 | 先合；完成前不动 `layering_baseline.json` 结构，避免与 §9 / §11 并发 |
| Phase B（P1） | M3 → M4 → M5 | 每个任务独立提交 |
| Phase C（P2） | M6 → M7 | 收尾提交 |

### 12.5 明确不做

- 不做 YAML ↔ DB 双向同步；
- 不把运行时建模实例（F8）当代码归属；
- 不为 UI 视图新建独立 YAML 目录（继续内嵌 schema）；
- 不把前端构建链引入代码生成（M3 用契约测试）；
- 不合并 `layering_baseline.json` 与 `platform_baseline.json`（职责不同，只统一豁免字段）。

### 12.6 验收补充（并入 §7）

11. M1 / M2 的三条负向必须判红：手改派生文件、UI 视图缺态、菜单枚举无渲染器。
12. `python -m meta.tools.platform_check --all` 与 §12.3 五条命令在本机全绿。
13. 新增对象六件套由 `new_bo.py` 一次产出，不再依赖人工补漏。

---

## 附录 A：未归层 20 个文件

合同/签署（10）：`contract_clause_rule_service`、`strategic_contract_actions`、`strategic_contract_clause_insight`、`strategic_contract_clause_triggers`、`strategic_contract_link`、`strategic_contract_obligation`、`strategic_contract_publish`、`strategic_contract_redline`、`strategic_contract_revision`、`strategic_contract_signature`

返利（8）：`rebate_accrual_service`、`rebate_actions`、`rebate_contract_service`、`rebate_fulfillment`、`rebate_report_service`、`rebate_settlement_run_service`、`rebate_settlement_service`、`rebate_volume_service`

其他（2）：`master_data_change_interceptor`、`rf_telemetry_service`

## 附录 B：域专规索引

资产 / 合同 / 质量 / 集成 / 编排各自的字段与流程以现有 Spec 为准，本文只定归属与依赖方向，不重复定义对象模型。