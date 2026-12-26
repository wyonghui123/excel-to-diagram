# 平台分层与业务域轴细化 Spec（域清单补全 + 前端分层）

> 状态：**P1 已落地；三轴重排已启动（2026-12-25）**（域轴注册表 + 守卫测试已实施；§11 SSOT 任务 T0/T9–T16 全部落地；2026-12-25 完成 41 个未归层 / 32 个未归域模块补登记、新增 P07、跨层 import 清零，`test_layering_contract.py` 36 passed / 2 skipped；`meta/services` 799 个模块层/域命中率 100%；三轴目标模型、现状映射、阶段任务 T17–T24 见 §13）
> 状态更新：2026-12-05（P1.2 已提交 `d66c2770`；T13–T16 已合并 `a89689f9`；新增 §9 新对象自动归属与守卫、§10 头部产品对标与补充项、§11 单一事实（SSOT）审视与实现任务、§12 元数据模型驱动下的 SSOT 实现细化）
> 状态更新：2026-12-25（补登记 41 未归层 / 32 未归域；新增平台治理与变更域 P07；X3 共享能力 allowed_layers 扩为 L1/L5；D10 改名「组织与人力」；质量→设备校准改走 `meta/core/contracts/quality.py`；新增 §13 三轴重排启动与细化；§13.8 完成 T18–T24 实现方案可行性核查与细化；§13.9 守卫自证措施防同类漏洞；**T18/T19/T20/T24 已实施**：守卫全模块化 + canary + 三棘轮 + 方向矩阵 + ssot-facts，X3/X1→业务域与 D08→D03 全部清零，平台桶 22 对/198，45 passed / 2 skipped）；2026-12-26 新增 §13.10（BO 层系统分析残留靶点 → T21/T22/T23 落位，联动 DTBO spec §13 候选规则 DTBO-13/14）
> 日期：2026-12-04（§13 细化于 2026-12-25）
> 性质：架构口径细化，不新增业务功能、不搬目录、不改表结构
>
> 关联：
> - **分层真源**：[layering_baseline.json](file:///d:/filework/excel-to-diagram/meta/tests/layering_baseline.json) 的 `layers` 段（L0–L5，管依赖方向）
> - **域轴真源**：同文件 `domains` 段（D01–D14 / X1–X3 / P01–P07，管业务归属；`unclassified_policy: fail`）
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

> **2026-12-25 实测更新**：上述 20 个盲区已全部归位；`meta/services` 799 个模块（含子包，328,063 行）层/域命中率 100%，`domain_layer_alignment` 已按实测收缩为 21 个越界组合；`prefix_registry` 257 条，跨层违例 `layer_violations = {}`。命中已由 G1/G3 强制（不再是"静默跳过"）；三轴重排登记见 §13。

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
  L2 域层      业务域平级（D01–D14，互不直接 import；跨域经契约/端口）
  L1 业务平台  BO 框架 / 元数据运行时 / 查询 / 规则执行 / doc_flow 引擎 / 计划轴（项目+任务）
  L0 技术平台  数据源 / 事务 / 租户 / 日志 / 安全 / 集成 / 元模型 / 权限 / 审计 / 基础设施 / 平台治理

横切轴（垂直注入，不占层）
  X1 编排协同  workflow / approval / notification / case / event / task / doc_flow
  X2 治理交付  权限策略 / 租户 / 审计 / 变更治理（未在 baseline 注册为独立域，实际落 P02 / P03 / P07）
  X3 共享能力  定价 / 汇率 / 税 / 账期 / 金额重算 / 质量判定 / 共享服务中心（SSC）

域轴（平级，平台桶不占业务域层）
  D01 销售（含返利）  D02 采购与寻源  D03 库存与履约  D04 制造
  D05 设备资产        D06 合同与变更  D07 服务与售后  D08 财务交易
  D09 主数据          D10 组织与人力（业务侧；2026-12-25 由「组织与权限」改名）
  D11 零售            D12 全渠道        D13 电商渠道    D14 财务与费控
  P01 元模型与规则    P02 权限与安全    P03 审计与日志  P04 集成与遥测
  P05 导入导出与输出  P06 运行时与基础设施  P07 平台治理与变更（2026-12-25 新增）
```

> **2026-12-25 细化**：三轴目标模型 v2、现有 23 个域/桶到目标轴的映射、P07 平台治理与变更、X2 治理交付归并建议、D10/D03/X3-SSC 裁决以及阶段任务 T17–T24，统一见 **§13**；本节保留原始模型描述。
> **2026-12-26 增补**：§12.7 事务单据 SSOT 交叉审视——本轮 BO 层分析（DTBO spec §13）的新事实全部归位 F1–F10 无需扩编号；登记 2 处真源边界（B1 DTBO 治理声明与 F7 职责分离、B2 组合根双登记语义区分）；假阳性教训入档为统计口径三纪律。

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

1. `D10 组织与权限域（业务侧）` 与 L0 的 `permission_*` 边界：组织架构（`org_*`）算业务域还是平台？建议业务域，权限引擎留 L0。**2026-12-25 已裁决**：D10 改名「组织与人力」，不拆 HCM；权限引擎/权限表留 P02/L0，详见 §13.2。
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
- 存量：2026-12-25 实测 799 个模块（含子包）层命中率 100%，启用成本为 0。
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
| **Oracle Fusion Taxonomy** | Product Line → Product Family → Application → Module / logical business area | 域层级 taxonomy（可选 `parent` / `capability`），当前 D01–D14 平级 | P2 |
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
| T0 | P0 | 修 Spec 编号与未注册轴（C5） | 本文件 §1 / §3.1 | 本轮已完成：合同 `D07→D06`；`X2` 标注「未注册，落 P02/P03/P07」（P07 于 2026-12-25 新增，见 §13） |
| T13 | P0 | 抽 `meta/tests/shared/layering.py`：`load_baseline` / `match_layer` / `match_domain` / `resolve_domain` / `iter_all_service_modules` / `scan_pairs`；守卫与矩阵工具共用；`_target_layer` 改读 `layers.external_roots` | 新增 1 个共享模块；改守卫与 `scripts/debug/inspect/layer_domain_matrix.py` | 重构前后矩阵输出逐字节一致；现有 23 项测试全绿且断言不变 |
| T9 | P0 | G1 `test_every_service_module_has_layer`（含子包）；未命中→失败，仅 `layers.layer_exceptions`（owner + 到期）可豁免 | 守卫 | 现存量 0；**负向**：注入 `zz_unregistered` 前缀断言失败，报错含「登记 pattern / 新增 prefix_registry」 |
| T10 | P0 | G2 `scan_pairs` 改用全量迭代器；子包域**按父目录**取（`subpackage_domains` 优先于文件名正则） | 守卫 | 子包 `(domain, layer)` 进入 `test_domain_layer_alignment`；`subpackage_domains` 键必须真实存在（防幽灵条目） |
| T14 | P1 | 测试常量迁 baseline（C3）：`FINANCE_*` → `domains.golden_modules`；`DOMAIN_FORBIDDEN_EDGES` → `domains.forbidden_edges` | baseline + 守卫 | 守卫文件内 `grep` 不到 `rebate_` / `customer_invoice_service` 等业务常量；`test_domain_negative_cases` 改读 `golden_modules` |
| T12 | P1 | `prefix_registry` 重构（C7）：键=顶层模块名首 token；只做「已登记 + 与实算一致」双校验 | baseline + 守卫 | **负向**：registry 写 `rebate: D02` 与实算 `D01` 冲突 → 判红；新增未登记前缀 → 判红 |
| T11a | P1 | schema 只读盘点（不改基线）：输出 373 个 schema 的 `命中域 / 未命中 / 多域冲突` 三张清单 | 一次性脚本（非 gitignore 目录）或测试内打印 | 产出 gap 数；gap > 30 时按「P01–P07 平台域优先」分批冻结 |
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
| G1 立刻红 | 存在未命中模块 | 已实测 799/799 命中；若出现，登记 `layer_exceptions`（owner + 到期），不得退回「跳过」 |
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
| F7 | 代码归属（层 / 域） | `meta/tests/layering_baseline.json` | `prefix_registry`（派生冻结）、矩阵工具、INDEX | `test_layering_contract.py`（36 passed / 2 skipped） | 已守住 |
| F8 | 运行时建模元数据 | 六张 P01–P07 元模型**实例**：`domain` / `sub_domain` / `business_object` / `service_module` / `version` / `product`（DB 行） | 建模工作区页面 | 刻意无守卫；**不得参与 F7** | 需术语隔离 |
| F9 | 平台完备性 | `meta/config/platform_baseline.json` | `platform_check --all` 报告 | `python -m meta.tools.platform_check --all` | 已存在，豁免格式待统一 |
| F10 | 文档索引 | `docs/specs/*.md` | `docs/specs/INDEX.md` | `python scripts/gen_specs_index.py`（pre-commit） | 已守住 |

**F8 关键澄清**：

- `domain` / `sub_domain` / `business_object` 等表不是「代码域轴」的第二份定义，而是元模型 YAML 的**实例数据**；它们在代码侧的归属是 `P01–P07`。
- F7 的 `D01–D14` 是**代码归属码**，与运行时 `domain.code` 不是同一概念；二者只在 `layering_baseline.json::domains.runtime_mapping` 做一对一映射（可选填写，仅静态校验）。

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

### 12.7 事务单据 SSOT 交叉审视（2026-12-26，BO 层系统分析第三轮回看）

> 用户要求「继续细化 spec 单一事实与元数据模型驱动审视」——即用 §11/§12 建立的方法论回看本轮 BO 层分析（DTBO spec §13）产出的新事实与新候选，验证「一条事实只有一个可写源」是否仍然成立。结论：**F1–F10 框架依然覆盖全部新事实，无需新增事实域编号；但发现 2 处需要登记确认的边界与 1 处已实际发生的假阳性教训**。

#### 12.7.1 本轮新事实对 F1–F10 的归位核查

| 本轮新事实/候选 | 事实域归位 | 可写源 | 守卫 | 核查结论 |
|---|---|---|---|---|
| DTBO-13 组合根声明化（platform_actions.yaml 提案） | F3（声明键）扩展 | `meta/config/platform_actions.yaml`（若立项） | 沿用 declaration_gate + action 四要件契约 | ✅ 不新增事实域：platform 级 Action 是 F3 声明键在「无归属对象」维度的延伸，真源仍走 config/ 声明文件体系 |
| DTBO-14 守恒链注记（conservation_chain） | F1 同一 YAML 的声明块 | 各对象 YAML `validation_guards[].conservation_chain` 注记 | DTBO-09 既有登记门禁扩展 | ✅ 不新增事实域：守恒三元组是对象声明的一部分，禁止另建 invariant.yaml 第二真源（防 C7 复刻） |
| DTBO-17 DEFAULT 复兴（triggers/pseudo 语义修补 + 迁移声明） | F3 | 各对象 YAML `rules:` 段（已有） | 采用率棘轮入 `domain_tx_bo_baselines.yaml`（只增） | ✅ 不新增事实域；**注意**：采用率基线方向与既有棘轮相反（只增），登记时须显式标注方向防误读 |
| `category: draft` / `is_initial` 草稿语义 | F1（status 枚举声明） | 对象 YAML status enum_values | state guard 既有 is_initial 校验 | ✅ 已有真源，DTBO-15 撤销正确——草稿是 F1 声明的语义注释，不是新机制 |
| 本轮统计数字（373 schema / 363 动作 / 315 setdefault / 1830 default 等） | **派生视图**，不入任何真源 | 扫描脚本临时产出（.tmp，用后即删） | 无（数字会漂移，spec 引用时必须带日期） | ⚠️ 教训：spec 内数字一律标注「实测日期 + 口径」，只作决策依据不作守卫常量 |

#### 12.7.2 发现的 2 处真源边界确认（登记）

| # | 边界 | 确认口径 |
|---|---|---|
| B1 | **`domain_tx_bo_governance.yaml` 与 §12.1 F3 的关系** | DTBO 治理声明（enum_only/no_declaration/pending_services 等 10 个豁免块）的可写源就是该文件（头注已写「唯一真源」），消费端是 `domain_tx_bo_gate.py` 12 项检查（DTBO-01…12 注册表 L2428-2439）。它**不与** `layering_baseline.json`（F7 代码归属）交叉——前者管声明完备性、后者管归属，两套基线文件职责分离，**禁止互相引用对方条目**（防跨真源耦合）。豁免字段格式沿用 M4 统一五字段（owner/expires_on/approved_by/reason/decision_ref），已达标。 |
| B2 | **组合根登记（composition_root_modules）的唯一性** | `bo_action_registrations` 同时出现在 F7（`layering_baseline.json.composition_root_modules`，T20 产物）与 DTBO-13 的迁移对象清单里——但语义不同：前者是「该文件是组合根、平台桶棘轮剔除」的归属声明，后者是「文件内 25 个注册块迁往 YAML」的迁移事实。二者不冲突，DTBO-13 实施时**只动注册块、不改 composition_root_modules 登记**；迁移完成后该文件仍保留（空壳或仅 auth 5 个），归属声明不撤销。 |

#### 12.7.3 三轮复核的假阳性教训入档（F10 文档纪律）

本轮实证：Grep 工具输出被清空（假阴性）+ 全文 grep 撞上 `ui.actions[].type: default`（假阳性），两度导致「采用率 0」的错误结论进入 spec v1.2/v1.3。沉淀为**统计数字入 spec 的三条纪律**（并入 F10 文档索引纪律）：

1. **口径先行**：spec 内任何「XX 处/XX 条」统计必须标注扫描口径（全文 grep / 段内解析 / AST）与日期；段结构统计（rules: 段内）不得用全文 grep 代替；
2. **脚本可重放**：超过 10 行的逻辑判断（如「rules: 段内 type 分布」）必须落成临时脚本执行并保留命令行于会话记录，禁止只信 grep 行数；
3. **结论双验**：颠覆前轮结论（0 → 2）时，必须同时给出两轮的口径差异说明，否则读者无法判断哪轮正确。

#### 12.7.4 验收补充

14. B1/B2 的两条边界口径写进对应 spec 后，`domain_tx_bo_gate.py --strict` 与 `test_layering_contract.py` 全绿不受影响（本轮已验证 45 passed / 2 skipped）。
15. F1–F10 编号不扩充；后续新事实一律先尝试归位 F3（声明键）或 F1（对象形态），归位失败才允许新增 F 编号并修订本表。

---

## 13. 三轴重排启动与细化（2026-12-25）

> 本节是 2026-12-25 会话的落地记录与后续执行契约。原则不变：**先注册、后搬迁；只改静态归属与守卫，不搬物理目录、不改表结构**。
> 当前真源：`meta/tests/layering_baseline.json`（`layers` 六层 + `domains` 域注册表 + `prefix_registry` + `domain_layer_alignment`）。

### 13.1 本轮已完成（T17 前置清零）

| 项 | 结果 |
|---|---|
| 模块规模 | `meta/services` 799 个模块（不含 `__init__.py`），328,063 行 |
| 未归层模块 | 41 → **0**（G1 通过） |
| 未归域模块 | 32 → **0**（`unclassified_policy: fail` 通过） |
| 域-层越界预算 | 实测均 ≤ 基线；已按实测收缩（见下表） |
| 跨层 import 违例 | **0**（`layer_violations = {}`，含 L1→L2/L5 清零） |
| 域禁止边违例 | **0**（X3→D01/D02/D08、D08↔D03 均 0） |
| `prefix_registry` | 257 条；补齐 29 条新前缀，修正 3 条层漂移（`configuration` L5→L2、`line_type_service` L1→L0、`subflow` L0→L1） |
| 守卫结果 | `test_layering_contract.py`：36 passed / 2 skipped（quarantine） |
| 行为回归 | `test_quality_inspection_service.py`：21 passed |

**新增/归位登记（按域）**

| 域/桶 | 模块 | 层 |
|---|---|---|
| **P07 平台治理与变更（新增）** | `change_control_service`、`effect_adapters`、`effect_execution_service`、`fleet_rollout_service`、`governance_authorization`、`package_registry_service`、`master_data_seed_service`、`agent_governance_service`、`automation_governance_service`、`release_flag_service` | L1 |
| P01 元模型与规则 | `policy_decision_service`、`policy_engine_service`、`budget_limit_service`；运行期规则下沉 L0：`line_type_service`、`rule_simulate_service`、`rule_custom_field_service`、`rule_config_semantic_guard`、`sales_config_guard_service`、`sales_config_guard_interceptor`、`attribute_lint_service`、`item_group_attribute_service` | L0 |
| P02 权限与安全 | `data_scope_resolver`、`sod_service` | L0 |
| P03 审计与日志 | `review_finding_service` | L0 |
| P04 集成与遥测 | `verification_adapter`、`external_transaction_service` | L0 |
| P05 导入导出与输出 | `summary_report_service` | L0 |
| P06 运行时与基础设施 | `document_state_service` | L0 |
| D09 主数据 | `masterdata_snapshot_service` | L2 |
| D10 组织与人力 | 8 个 `org_*`（`org_hierarchy_service`、`org_role_service`、`org_classification_service/interceptor`、`org_adjustment_service/interceptor`、`org_masterdata_write_guard_interceptor`、`org_projection_guard_interceptor`）+ `position_hierarchy_service` | L1 |
| X1 计划与编排协同 | `subflow_engine`、`subflow_metrics`、`subflow_template_store` | L1（`doc_flow_*` 4 个留 L0） |
| X3 共享能力 | SSC：9 个 `shared_service_*` + `payment_shared_service_adapter`；质量：`inspection_characteristic_service`、`sampling_policy_service`；定价：`allocation_service` | SSC L1；质量/定价 L5 |

**跨层 import 清零方式**

- 规则运行期（`line_type_service`、`rule_simulate_service`、`rule_custom_field_service`、`rule_config_semantic_guard`、`sales_config_guard_service/interceptor`）与属性校验（`attribute_lint_service`、`item_group_attribute_service`）归 P01/L0：消除 `decision_table_service → rule_custom_field_service`、`manage_service → rule_config_semantic_guard`、`rule_package_delivery_service → attribute_lint_service/item_group_attribute_service` 等跨层边。
- 质量→设备校准（X3/L5 → D05/L3）改走契约：`meta/core/contracts/quality.py` 新增 `enforce_inspection_calibration_gate`、`validate_plan_calibration_gate`（运行期 `import_module` 解析 D05 实现），`quality_inspection_service.py` 改为 `quality_contracts.*` 调用；`domains.contract_exports.quality` 追加两条。
- 域匹配顺序调整为 `X3 → P01 → P07 → D01 → …`：让具体平台前缀（`^sales_config_guard_`、`^item_group_attribute_service$`、`^master_data_seed_service$`）先于宽前缀（`^sales_`、`^item_`、`^master_data_`）命中；X3 原裸 `pricing` 模式拆为 `^pricing_`、`^configuration_price_service$`、`^invoice_pricing_adapter$`、`^transport_pricing_service$`，避免抢占 `sales_*_pricing_service` 等域适配器。

**域-层例外预算（收缩后）**

| 域 | 预算（层: 模块数） |
|---|---|
| D01 | L2: 3 |
| D03 | L0: 1, L1: 4, L2: 4 |
| D06 | L1: 16, L2: 1 |
| D07 | L4: 1 |
| D08 | L5: 2 |
| D09 | L1: 2 |
| P01 | L1: 8, L2: 9 |
| P02 | L1: 4 |
| P04 | L3: 1 |
| P05 | L4: 2 |
| P06 | L1: 1, L2: 2, L4: 1 |
| X1 | L0: 4, L3: 1 |
| X3 | L2: 3, L4: 5 |

> 收缩项：D01.L1 2→0、P01.L5 1→0、P01.L1 9→8、P01.L2 10→9、X1.L0 5→4、D03.L2 5→4；X3.L4 保持 5（`allocation_apply`、`invoice_pricing_adapter`、`amount_recalc_service`、`amount_trace_service`、`transport_pricing_service`）。

### 13.2 三项裁决（2026-12-25 用户确认）

| # | 问题 | 裁决 | 落地与后续 |
|---|---|---|---|
| 1 | `shared_service_*` 归属 | **归 X3 共享能力，层 L1**（SSC 子边界） | 10 个模块（9 个 `shared_service_*` + `payment_shared_service_adapter`）在 L1；X3 `allowed_layers` 扩为 `["L1","L5"]`（L5 `may_import` 含 L1，组合可落地）。原因：`expense_*`（D14/L1）直接 import SSC，放 L5 会产生 11 条 L1→L5 越层。后续若 SSC 独立团队/发布节奏，再评审拆出 X4「共享服务中心」，不在本次范围。 |
| 2 | D10 命名与 HCM | **改名「组织与人力」，不拆 HCM** | 权限引擎/权限表仍在 P02/L0；D10 内部分三个子边界：组织（`org_*`、`position_hierarchy_service`）、人力（`employee_*`、`payroll_*`、`attendance_*` 等）、权限协作（`org_role_service`、`security_*`、`classification_review`）。仅改名与文档登记，不搬文件。 |
| 3 | D03 是否现在拆域 | **本次不拆，只登记边界与路线** | 保留 D03 现状（库存/履约/物流/寄售）；后续拆分路线：D03a 库存核心（`inventory_*`、`stock_*`、`wave_*`、`handling_unit`、`hu_*`）、D03b 履约物流（`shipment*`、`receipt*`、`transfer_*`、`delivery_*`、`pickup_*`、`transport_*`、`fulfillment_*`）、D03c 寄售与冲销（`consignment_*`、`internal_iso_*`、`reverse_consumption`、`reversal_primitives`）。前置条件：先清零 D03 的 L0/L1/L2 例外，并保持 D03→D08 唯一过账端口。 |

### 13.3 三轴目标模型 v2（现状 → 目标映射）

**目标三轴（口径）**

- **纵轴 TL2 域层**：业务域平级，域间只能按声明的 `may_depend_on` / 端口依赖；跨域访问经契约或事件，禁止直接 import 实现。
- **纵轴 TL1 业务平台**：BO 框架、元数据运行时、查询/列表、规则执行运行时、`doc_flow` 引擎、计划轴（项目+任务）、主数据服务与组织/人力基础服务。
- **纵轴 TL0 技术平台**：数据源/事务/租户/日志/安全/集成/元模型/权限/审计/基础设施/平台治理。
- **横切 X1 编排协同**：workflow / approval / notification / case / event / task / doc_flow / subflow（垂直注入 TL1）。
- **横切 X2 治理交付**：权限策略 + 审计 + 变更治理（当前未注册为独立域；建议 = P02 + P03 + P07 的逻辑归并，基线暂保留 P02/P03/P07 三个桶以便精确守卫）。
- **横切 X3 共享能力**：定价/汇率/税/账期/金额重算/质量判定/SSC；允许位于 L5（内核）与 L1（被 L1 直接依赖的 SSC），禁止 import 业务域实现。

**现有桶 → 目标轴映射**

| 现有桶 | 现状层 | 目标纵轴 | 目标横切/域 | 迁移说明 |
|---|---|---|---|---|
| D01 销售 | L4 | TL2 | D01 | 现状保留 L4；`sales_*_pricing_service` 留 D01/L4（域适配） |
| D02 采购与寻源 | L4 | TL2 | D02 | 现状保留 L4 |
| D03 库存与履约 | L4 | TL2 | D03 | 后续拆 D03a/b/c/d（见 13.2、§13.8.4） |
| D04 制造 | L2/L3 | TL2 | D04 | 现状跨 L2/L3，目标合并到 TL2 |
| D05 设备资产 | L3 | TL2 | D05 | 现状保留 L3 |
| D06 合同与变更 | L4 | TL2 | D06 | 现状保留 L4 |
| D07 服务与售后 | L1/L4 | TL2 | D07 | 例外 L4 1 个（`service_acceptance_service`） |
| D08 财务交易 | L4 | TL2 | D08 | 现状保留 L4 |
| D09 主数据 | L2 | TL2 | D09 | 迁移期保留 L2；目标域层 |
| D10 组织与人力 | L1 | TL2 | D10 | 迁移期保留 L1（被多域依赖）；目标域层 |
| D11 零售 | L4 | TL2 | D11 | 现状保留 L4 |
| D12 全渠道 | L4 | TL2 | D12 | 现状保留 L4 |
| D13 电商渠道 | L4 | TL2 | D13 | 现状保留 L4 |
| D14 财务与费控 | L1 | TL2 | D14 | 现状保留 L1（费用/费控） |
| X1 计划与编排协同 | L0/L1 | TL1 | X1 | `doc_flow_*` L0 4 个、`subflow_*` L1 3 个；目标统一 TL1 |
| X3 共享能力 | L1/L5 | 横切 | X3 | SSC L1；定价/质量/金额内核 L5；`allocation_service` L5 |
| P01 元模型与规则 | L0（例外 L1/L2） | TL0 | P01 | 规则运行时已下沉 L0；元模型/规则引擎未来可上移 TL1 运行时 |
| P02 权限与安全 | L0（例外 L1） | TL0 | P02（X2 逻辑归并） | 权限引擎留 TL0 |
| P03 审计与日志 | L0 | TL0 | P03（X2 逻辑归并） | 现状保留 L0 |
| P04 集成与遥测 | L0（例外 L3） | TL0 | P04 | 现状保留 L0 |
| P05 导入导出与输出 | L0（例外 L4） | TL0 | P05 | 现状保留 L0 |
| P06 运行时与基础设施 | L0（例外 L1/L2/L4） | TL0 | P06 | 现状保留 L0 |
| P07 平台治理与变更 | L1 | TL0 | P07（X2 逻辑归并） | 新增域；变更控制/制品/灰度/发布旗/治理授权/种子/策略决策；未来并入 X2 治理交付 |

> 现状 6 层（L0–L5）在迁移期继续作为守卫的纵轴编码；目标 3 层（TL0/TL1/TL2）先以「桶 → 目标轴」映射表与守卫白名单表达，物理层码切换放到阶段 3，避免一次性改名造成大面积棘轮失效。

### 13.4 阶段任务（T17–T24）

| # | 阶段 | 任务 | 改动范围 | 验收 |
|---|---|---|---|---|
| T17 | P0（已完成） | 41 未归层 / 32 未归域补登记；新增 P07；prefix_registry 同步；跨层 import 清零 | baseline + quality contract + quality_inspection_service + spec | 36 passed / 2 skipped；未归层/域 0；跨层违例 0 |
| T18 | P1（✅ 2026-12-25 完成） | 守卫漏洞修复 + 自证措施 + 规则化棘轮：`_scan_all_domain_edges` 全模块口径（M3/M4）、mutation canary 三场景（M1）、分母校验（M3）、`_ratchet_edges` 非退化下限（M2）、docstring 自描述（M6）；X3/X1→D* 全禁专项测试；基线新增 `business_direct_violations`（32 对/138 引用）、`boundary_out_violations`（P* 存量 11 对/18 引用）、`platform_bucket_violations`（26 对/222 引用）三棘轮（含 owner/expiry 元数据）；详见 §13.8.1–13.8.2、§13.9 | baseline + test_layering_contract.py | 42 passed / 2 skipped；canary 三场景全绿；M5 真实金丝雀以「T19 清零前断言泄漏非空、清零后随棘轮收缩删除」方式落地 |
| T19 | P1（✅ 2026-12-25 完成） | 边界外→业务域清零：X3 4 条（`transport_pricing_service` 归 D03/L4；`quality_inspection_service` 两个 resolver 走 quality 契约；`configuration_price_service` 走新建 pricing 契约；`expense_shared_service_adapter` 归 X3/L1）+ X1 2 处（`approval_workflow_service` 两处 ExpenseError 改 `meta.core.domain_error.DomainError`）+ **额外发现并清零 `D08→D03` 1 条**（`customer_invoice/lookup_mixin` 的 AR 数量基准两函数走 finance 契约；全模块口径挖出的顶层扫描漏网边）；`forbidden_edges` 收缩为仅 `D03->D08`；contract_exports 3 包 15 函数 | baseline + contracts/{quality,pricing,finance}.py + 4 个 service + customer_invoice/lookup_mixin + 守卫 test 模块映射 | 最终扫描 X3/X1→biz = NONE、D03↔D08 = NONE；质量 21 passed / 定价 41 passed / 审批费控回归通过 |
| T20 | P1（✅ 2026-12-25 完成） | 平台桶互依赖治理：① 组合根 `bo_action_registrations` 登记 `composition_root_modules` 并从棘轮剔除（26 对/222 → 24 对/205）；② `rule_package_delivery_service` P01→P07 迁移（P01 pattern 负向排除 + registry + golden，P01→P07/P01→X1 清零，→ 22 对/198）；③ 方向矩阵 `platform_direction_matrix`（P06 底座 + TL0=P01/P02/P03/P04、TL1=P05/P07/X1/X3，allowed 20 对 + pending 3 对软约束：P01→X3/P02→X1/P07→X1）+ `test_platform_direction_matrix` / `test_platform_bucket_no_two_cycles` 负向用例（互逆环清零断言） | baseline + 守卫 | 守卫 44→45 passed；组合根外新跨桶方向判红；二元环清零断言生效 |
| T21 | P2 | D03 拆分预研：现状 94 模块（T19 迁入 `transport_pricing_service` 后 95）→ D03a 23 / D03b 50（含 `work_order_fulfillment_actions`）/ D03c 15 / **D03d 6（新增：需求与承诺）**，T19 后 D03b 51；9 个例外逐项给 owner/到期；详见 §13.8.4 | spec + baseline 注记 | 94/95 模块零遗漏；例外逐项有 owner/到期；拆分后直连棘轮重算规则已定义 |
| T22 | P2 | D10 子边界落地：95 模块 = 组织 21（`org_*` 18 + `position_hierarchy_service` + `security_member_exception_service` + `party_scope_service`）+ 人力/权限协作 74；逐模块出分组表；P02 权限引擎复核；详见 §13.8.5 | spec + baseline 注记 | 95 模块逐项有子边界归属；无跨边界误归；HCM 文件不拆 |
| T23 | P2 | X3/SSC 子边界：10 个 SSC 模块（9 `shared_service_*` + `payment_shared_service_adapter`，T19 后含 `expense_shared_service_adapter` 共 11）以 SSC 子域管理；评估是否拆 X4 | spec + baseline | 评估结论入 spec；SSC 归属不再变化 |
| T24 | P1（✅ 2026-12-25 完成） | 文档数字自动校验：spec §13.8.6 内嵌 `ssot-facts` JSON 块（service_modules=799 / service_lines=327344 / prefix=258 / domains=23 / 组合=13 / 棘轮对 22·32·10 / violations={}）；`test_spec_ssot_facts_matches_baseline` 逐字段比对；**test 通过数不纳入自动断言**（自引用） | 守卫 + spec | 上线当轮即拦住 2 处手写漂移（328063→327814、21→13）；手改静态数字导致测试失败 |

**阶段 3（后续，不在本轮）**

1. 物理层码切换：L0–L5 → TL0/TL1/TL2（提供别名映射与一次性棘轮重算）；同步更新 `layers.order`、`may_import`、`prefix_registry`。
2. D03 物理拆分（D03a/b/c/d）；X3 拆分为 X3a 定价与税额分摊、X3b 质量、X3c SSC（或 X4）。
3. 前端分层按 §5 推进（B→D、T→D 清零，B→X 存量下降）。
4. `meta/core` 对 `meta/services` 的 54 行存量 import 继续只降不增；`guard_registry.py` 对 `inspection_characteristic_service`/`sampling_policy_service` 的运行期 import 在 T19 后评估迁入契约。

### 13.5 守卫改造与负向用例（T18–T24 细则）

| 规则 | 现状 | 目标 | 负向用例 |
|---|---|---|---|
| 层归属 G1 | 已强制，未命中即失败 | 保持；新增前缀必须登记 `prefix_registry` | 新增未登记模块 → 失败 |
| 域归属 G3 | 已强制 `unclassified_policy: fail` | 保持；schema 侧同样 fail | 新增 schema 未命中 → 失败 |
| 跨层方向 | `layer_violations = {}` 全零 | 保持全零；仅 L3→L4 过账端口白名单 | 任意新跨层 import → 失败 |
| 域禁止边 | ✅ T18 完成：`_scan_all_domain_edges` 全量口径，X3/X1→D* 专项全禁测试 + mutation canary；`forbidden_edges` 收缩为仅 `D03->D08`（端口白名单） | X3/X1 专项断言保持；`D03->D08` 仅 `inventory_posting_service` 放行 | X3/X1 import 业务域、子包新增域边 → 失败 |
| 业务域直连 | ✅ T18 冻结 **32 域对 / 138 引用**（全模块口径，`business_direct_violations` 棘轮 + M2 下限 100），只降不增 | T21 拆 D03 时一次性重算 | 新直连域对/引用 → 失败 |
| 平台桶互依赖 | ✅ T20 完成：组合根剔除 + 迁移后 **22 域对 / 198 引用**（`platform_bucket_violations` 棘轮 + 下限 100）+ 方向矩阵（allowed 20 对 / pending 3 对）+ 二元环清零断言 | pending 3 对（P01→X3/P02→X1/P07→X1）待契约化收缩 | 新方向/新环/新边 → 失败 |
| 边界外→业务域 | ✅ T18/T19：X3/X1 全禁已清零；P* 存量 **11 对 / 18 引用**入 `boundary_out_violations` 棘轮（下限 10），T20 治理 | T20 allowlist 模块级登记 | X3/X1 任何新边、P* 新边/新引用 → 失败 |
| 契约导出 | ✅ `contract_exports` 3 包 15 函数 callable 校验（finance/quality/pricing 映射） | 新增契约必须同步 modules 映射（缺失即失败） | 契约函数缺失/不可调用/新契约未登记映射 → 失败 |
| 文档一致性 | 无 | T24 spec 内嵌 `ssot-facts` JSON；守卫比对静态事实（不含 test 通过数） | 手改 spec 静态数字 → 失败 |

**验收标准（本轮 T17）**

1. `python d:\filework\test.py --file meta/tests/test_layering_contract.py`：36 passed / 2 skipped，0 failed。
2. `meta/services` 799 个模块：未归层 = 0、未归域 = 0。
3. `layer_violations = {}`、`domain_violations = {}`；X3→D01/D02/D08 = 0。
4. `python d:\filework\test.py --file meta/tests/service/quality/test_quality_inspection_service.py`：21 passed。
5. 负向用例保持可判红：未登记前缀/模块、新增跨层边、X3 直连业务域。

### 13.6 风险与回滚

- **匹配顺序敏感**：`layers.order` 与 `domains.order` 都是首个命中生效；本轮调整 `domains.order`（X3/P01/P07 前置）与新增负向前瞻模式，任何后续改动必须先用等价脚本 dry-run 并核对 golden_modules，再改 baseline。
- **基线自动收缩**：守卫在实测小于基线时会写回 JSON；提交前必须 `git diff` 核对，防止自动写回夹带无关变更。
- **契约运行期解析**：`quality.py` 使用 `import_module` 延迟解析，静态 import 清零但保留运行期依赖；由 `test_x3_contracts_registered` 与质量测试双重兜底。
- **回滚**：本轮仅改 4 个文件（`layering_baseline.json`、`meta/core/contracts/quality.py`、`meta/services/quality_inspection_service.py`、本 spec），无物理文件搬迁、无表结构变更；回滚单次提交即可恢复原六层/域基线。

### 13.7 单一事实（SSOT）审视（2026-12-25）

> 本节按 §11/§12 的方法复审本 spec 与 `layering_baseline.json` / 守卫 / 契约的事实一致性。结论：**代码归属与治理规则只有 `layering_baseline.json` 一个可写源**；spec 中的数字与清单是**快照**，发现 9 处漂移并已修正。

**事实源清单**

| 事实 | 唯一可写源 | 派生 / 视图 | 守卫 / 重生 |
|---|---|---|---|
| 层、域、`order`、`allowed_layers`、`exceptions`、`prefix_registry`、`forbidden_edges`、`golden_modules` | `meta/tests/layering_baseline.json` | `prefix_registry`（派生冻结）、矩阵工具、§13 快照 | `meta/tests/test_layering_contract.py`（36 passed / 2 skipped） |
| 跨域契约函数 | `meta/core/contracts/*.py` + `domains.contract_exports` | 运行期 `import_module` 解析实现 | `test_x3_contracts_registered`（callable） |
| 模块数 / 行数 / 测试通过数 | 实测结果（baseline 扫描 + `test.py`） | spec 中的数字快照 | T24（待实现自动校验） |
| 域名称 | `layering_baseline.json::domains.definitions` | §3.1 / §13 表格 | G3 / 元一致性测试 |
| spec 索引 | `docs/specs/*.md` | `docs/specs/INDEX.md` | `python scripts/gen_specs_index.py`（禁止手改） |

**本轮发现并修正的漂移**

| # | 漂移 | 旧表述 | 真源实测 | 修正位置 |
|---|---|---|---|---|
| 1 | 模块数 | 535 个（429 顶层 + 106 子包） | 799 个 | §2 / §9.2 / §11.6 |
| 2 | 测试通过数 | 33 passed | 36 passed / 2 skipped | §11.4 F7 |
| 3 | 域/桶范围 | D01–D10 / P01–P06 | D01–D14 / P01–P07 | §3.1 / §11.4 F8 / §11.5 / §13 |
| 4 | D10 名称 | 组织与权限 | 组织与人力 | §3.1 / §8 / baseline |
| 5 | X2 落点 | P02 / P03 | P02 / P03 / P07 | §3.1 / §11.4 T0 |
| 6 | 域-层例外组合数 | 50 个 | 21 个 | §2.1 实测更新 |
| 7 | 服务代码行数 | 约 29.3 万行 | 328,063 行 | §13.1 |
| 8 | prefix_registry 层漂移修正数 | 5 条 | 3 条 | §13.1 |
| 9 | `INDEX.md` 行数 | 手改为 730 行 | `gen_specs_index.py` 重生（输出 768 行） | 重生命令（不手改） |

**剩余缺口（已挂任务，不在本轮范围）**

- T18 未实现：`forbidden_edges` 仍是 5 条枚举；更关键的是 `_scan_domain_edges` 只扫顶层、只统计 forbidden_edges，`test_x3_has_no_domain_imports` 当前为空断言（见 §13.8.1）。
- T19 未实现：X3 实测仍有 4 条业务域静态 import（D03/D04×2/D14），X1 有 1 条（D14）。
- T20 未实现：平台桶互依赖实测 26 域对 / 132 引用，未设方向矩阵与棘轮。
- T24 未实现：spec 数字目前靠人工按真源核对，后续由守卫断言 `ssot-facts` 静态块（test 通过数除外）。
- baseline 的 `_shrink` 会自动写回；每次提交前必须 `git diff` 核对，避免夹带自动变更。

### 13.8 实现方案可行性核查与细化（T18–T24，2026-12-25）

> 核查方式：对 `meta/services` **全部 799 个模块（含子包、排除 `__init__.py`）** 做 AST 扫描，统计所有 `Import/ImportFrom`（含函数内延迟 import）；域/层归属取 `layering_baseline.json` 当前值。
> 结论：T17 的登记结果可信；但原 §13.4 中 T18/T19/T20 的数字与范围有 5 处与代码事实不符（51/120、13 条环、X3 仅 1 条边等），已按实测修正，并把每个动作细化到文件/函数/验收。

#### 13.8.0 统计口径（T18 必须写进测试注释与基线字段）

- **模块范围**：`_iter_all_service_modules()`（含 `receipt.*`、`case_executors.*`、`document_extraction.*`、`import_export.*` 等子包）；禁止再用 `_iter_top_level_services()` 做域边统计。
- **引用计数**：AST 中每条指向目标域模块的 import 语句计 1（同一模块内重复 import 重复计）；`SRC->TGT` 为「源模块所属域 → 目标模块所属域」，`SRC == TGT` 不计。
- **三类边分开统计**（T19 清零后实测基线）：
  1. 边界外（X1/X3/P01–P07）→ 业务域：X3/X1 已清零（专项全禁）；P* 存量 11 域对 / 18 引用（`boundary_out_violations`）；
  2. 业务域 → 业务域直连：32 域对 / 138 引用（`business_direct_violations`）；
  3. 平台桶 → 平台桶：26 域对 / 222 引用（`platform_bucket_violations`）。
- **端口豁免**：`D03->D08` 仅 `ports[].modules`（当前 `inventory_posting_service`）放行，其余 D03→D08 违例。
- **T19 清零记录**（2026-12-25）：X3 4 条（D03/D04×2/D14）+ X1 1 对 2 处（D14）+ `D08→D03` 1 条（全模块口径挖出的顶层扫描漏网边，`customer_invoice/lookup_mixin` 经 finance 契约清零）。

#### 13.8.1 守卫漏洞：当前 X3 断言是空断言（T18 第一步）

核查 `meta/tests/test_layering_contract.py`：

- `_scan_domain_edges`（L620–L649）先执行 `if key not in domains.get('forbidden_edges', []): continue`，只统计 5 条枚举边（`X3->D01/D02/D08`、`D08->D03`、`D03->D08`）；且只遍历 `_iter_top_level_services()`。
- 后果：
  - `test_x3_has_no_domain_imports`（L654）断言 `_scan_domain_edges` 中不存在 `X3->*` 键；由于 X3 实际 4 条边（D03/D04×2/D14）均未列入 `forbidden_edges`，该测试当前**恒真**，并未守住 §4 R4。
  - `test_domain_dependency_ratchet` 同样只覆盖 5 条枚举边，业务域直连 32 对 / 99 引用、子包域边完全未进入统计。

T18 改造步骤（两次提交，先让新用例红、再清零）：

1. 新增 `_scan_all_domain_edges(domains)`：用 `_iter_all_service_modules()`，不按 `forbidden_edges` 过滤，返回 `{ 'SRC->TGT': {'count': n, 'refs': [(src_rel, tgt_rel, target_module), ...]} }`；原 `_scan_domain_edges` 保留为「仅 forbidden_edges 子集」的兼容视图，避免一次性改坏现有 3 个测试。
2. 新增测试：
   - `test_x3_has_no_business_imports`：对所有 `_scan_all_domain_edges` 中 `src == 'X3'` 且 `tgt` 属于 D01–D14 的边断言为空（不依赖 forbidden_edges 枚举）；
   - `test_x1_has_no_business_imports`：同上，`src == 'X1'`；
   - `test_business_direct_edges_ratchet`：基线增 `domains.business_direct_violations`（32 个 `SRC->TGT` 计数，合计 99），实测大于基线即失败；实测变小自动收缩；
   - `test_platform_business_allowlist_ratchet`：基线增 `domains.platform_business_allowlist`（模块级条目，见 13.8.2），未登记引用失败、存量只减不增；
   - `test_platform_bucket_cycle_guard`：读取 `domains.platform_bucket_edges`（26 对 / 132 引用，组合根剔除后另算），新增边/环失败（见 13.8.3）。
3. 负向用例（用内存合成模块或 monkeypatch 的 AST 样例，不写生产文件）：
   - X3 模块 import D04 → 红；
   - X1 模块 import D14 → 红；
   - 子包模块（如 `receipt.common` import D09 模块）新增跨域边 → 红；
   - 业务域新增 `D05->D01` 直连 → 红；
   - 未登记的 `P01` 模块 import D09 → 红。

#### 13.8.2 边界外 → 业务域清单（14 对 / 21 引用）与 T19 逐条方案

实测清单（源模块 → 目标模块）：

| 源域 | 目标域 | 源模块 → 目标模块 | 处理方案（T19/T20） |
|---|---|---|---|
| X3 | D03 | `transport_pricing_service` → `transport_masterdata_service` | **改归 D03/L4**：与 `sales_*_pricing_service`(D01)、`purchase_pricing_service`(D02) 一致，运输定价是 D03 域适配；删除 X3 `^transport_pricing_service$`、`prefix_registry` 对应条目；D03 现有 `^transport_` 直接命中；X3.L4 5→4；`golden_modules` 增 `transport_pricing_service:D03` |
| X3 | D04 | `configuration_price_service` → `item_structure_config_service` | **保留 X3/L5，改走新契约 `meta/core/contracts/pricing.py`**：暴露 `item_structure_config_service(data_source)` 工厂 + `item_structure_config_error()`（返回 `ItemStructureConfigError`）；替换 21 处构造/异常引用；`contract_exports.pricing` 登记；`test_x3_contracts_registered` 的 `modules` 映射加 `'pricing': pricing_contracts` |
| X3 | D04 | `quality_inspection_service` → `work_definition_inspection_resolver` | **改走 quality 契约**：`meta/core/contracts/quality.py` 增 `resolve_plan_lines_for_operation`、`resolve_plan_lines_for_plan` 两个转发函数（`import_module('meta.services.work_definition_inspection_resolver')`）；`quality_inspection_service.py` L39 改 `quality_contracts.*`；`contract_exports.quality` 追加两条 |
| X3 | D14 | `shared_service_adapter` → `expense_shared_service_adapter`（L114 延迟 import） | **改归 X3/L1**：与 `payment_shared_service_adapter`（已 X3/L1）一致，SSC 统一边界；X3 `module_patterns` 增 `^expense_shared_service_adapter$`（X3 在 `domains.order` 首位，先于 D14 `^expense_` 命中）；层已是 L1；`prefix_registry` 增条目；X3 36→35→36（transport 出、expense adapter 进） |
| X1 | D14 | `approval_workflow_service` → `expense_common`（L114/L133 延迟 import `ExpenseError`） | **去域依赖**：strict 失败路径改为 `meta.core` 通用领域错误（保留 code `expense_approval_task_failed` 与文案），不 import D14；无测试直接断言该异常类型（已 grep 确认） |
| P01 | D01 | `default_resolvers` → `customer_sales_org_service` | **T20 登记 allowlist（近端）**；目标态：业务解析器改注册式/移回 D01（`default_resolvers` 属组合根，见 13.8.3） |
| P01 | D03 | `rule_catalog_service` → `reverse_policy_service` | allowlist；目标态：规则目录只存元数据，不放业务策略实现引用 |
| P01 | D04 | `configuration_guard_interceptor` → `variant_item_materialize_service`；`configuration_guard_service` → `item_structure_guard_service`；`configuration_match_service` → `item_structure_config_service` | allowlist（3 条）；目标态：配置守卫/匹配的业务 Hook 由 D04 注册，P01 只保留接口 |
| P01 | D06 | `rule_catalog_service`、`rule_config_publish_service` → `contract_clause_rule_service` | allowlist（2 条）；目标态：合同条款规则声明移至 D06 元数据/通过 registry 注入 |
| P01 | D09 | `attribute_guard_interceptor` → `batch_attribute_value_service`；`default_resolvers` → `party_address_service`、`salesperson_service` | allowlist（3 条）；目标态同 D04 配置 Hook |
| P06 | D03 | `bo_action_registrations` → `customer_consignment_actions` | **组合根特例**：`bo_action_registrations` 是动作注册表（同时产生 P06→P01/P02/P03/X1/X3/业务域共 13+ 引用）；T20 在基线登记 `domains.composition_roots`（模块级 allowlist，owner/expiry），域边统计时跳过并单列审计；长期迁到应用装配层 |
| P06 | D04 | `bo_action_registrations` → `item_structure_baseline_service` | 同上（组合根） |
| P06 | D08 | `document_extraction.draft_service` → `vendor_invoice_match_service` | allowlist；目标态：草稿抽取只产出结构，匹配由 D08 调用方触发 / 契约注入 |
| P06 | D09 | `batch_write_service` → `batch_service` | allowlist；目标态：批量写通用层不感知批次业务服务（批次逻辑由 D09 回调） |
| P06 | D10 | `resource_matching_service` → `employee_service`、`skill_holding_adapter` | allowlist（2 条）；目标态：资源匹配器改为能力提供者注册（D10 启动时注册） |

统计：X3 3 对/4 引用；X1 1 对/1 引用；P01 5 对/10 引用；P06 5 对/6 引用；合计 **14 对 / 21 引用**。

T19 验收：

1. `_scan_all_domain_edges` 中 `X3/X1 -> D01–D14` 为空；
2. 新增契约 `pricing.py` 与扩展的 `quality.py` 函数均 `callable`，`contract_exports` 同步；
3. 受影响测试：`test_quality_inspection_service.py`（21 passed）、定价相关（`grep -l configuration_price_service meta/tests` 所列用例）、SSC 费控（`test_ssc_phase1_expense.py`）、运输定价（`grep -l transport_pricing_service meta/tests`）、审批相关（`approval_workflow_service` 调用方）全绿；
4. T19 完成后 D03 模块数 94→95（`transport_pricing_service` 迁入），X3 保持 36，D14 14→13；§13.1/§13.8 快照同步。

#### 13.8.3 T20 平台桶互依赖：26 对 / 222 引用（全模块口径），7 组二元环

**实测方向矩阵**（行→列，数字=引用数）：

| 源 \ 目标 | P01 | P02 | P03 | P04 | P05 | P06 | P07 | X1 | X3 |
|---|---|---|---|---|---|---|---|---|---|
| P01 | — | 1 | 1 | — | — | 7 | 3 | 2 | 1 |
| P02 | 3 | — | 1 | — | — | 5 | — | 3 | — |
| P05 | 5 | 8 | — | — | — | 27 | — | — | — |
| P06 | 9 | 18 | 5 | — | — | — | — | 3 | 2 |
| P07 | 5 | — | — | — | — | — | — | 1 | — |
| X1 | 8 | — | 1 | 5 | — | 5 | — | — | — |
| X3 | 1 | — | — | — | — | 2 | — | — | — |

二元环 7 组：`P01↔P02`、`P01↔P06`、`P01↔P07`、`P01↔X1`、`P01↔X3`、`P06↔X1`、`P06↔X3`（另 P05→P01/P02/P06 单向、P07→P01/X1 单向、X1→P04 单向）。

T20 分三步（每步独立验证/提交）：

1. **先剔除组合根**：`bo_action_registrations`、`action_handlers`（待实测确认）等「注册表/装配器」模块按模块级列入 `domains.composition_roots`（字段：`module`, `owner`, `expires_at`, `reason`），域边统计时跳过并在测试输出单列；这一步预计消掉 P06→X1 3 条、P06→X3 2 条以及 P06→P01/P02/P03/business 的大量引用。
2. **迁移 `rule_package_delivery_service`：P01/L1 → P07/L1**：
   - 依据：其唯一外部引用方是 P07 的 `package_registry_service`、`effect_adapters`、`change_control_service`（已 grep 确认）；迁移后 P01→P07 3→0、P01→X1 2→0，P07→P01 5→2（3 条变为同域 P07 内部），同时消掉 `P01↔P07`、`P01↔X1` 两组环中 P01 侧出边。
   - 改动：P07 `module_patterns` 增 `^rule_package_delivery_service$`；`domains.order` 调整为 `X3 → P07 → P01 → …`（P07 需先于 P01 `^rule_` 命中；dry-run 确认不抢 `master_data_seed_service` 等）；`prefix_registry` 增条目并同步删除/修正 `rule_package_delivery` 旧条目；`golden_modules` 增 `rule_package_delivery_service:P07`。
3. **方向矩阵定稿（草案，T20 评审后写入 baseline `domains.platform_bucket_edges`）**：
   - TL0 基础：P01（元模型 + 规则运行时的 L0 部分）、P02（权限安全）、P03（审计日志）、P04（集成遥测）；
   - TL1 平台能力：P06（运行时）、P05（导入导出）、X1（编排协同）、X3（共享能力）、P07（治理变更）、P01 的 L1 规则/配置运行时（P01b）；
   - 允许方向：TL1→TL0（如 P06/X1/X3/P07/P05→P01/P02/P03/P04）；同层 DAG：`P05→P06`、`X1→P06`、`X3→P06`、`P07→P01`、`P07→X1`；
   - 需拆解的剩余同层环（组合根剔除 + 迁移后重新实测）：`P01b↔P06`（当前 7/9，剔除组合根后逐条核）、`P01b↔X3`（1/1，`default_resolvers→vendor_payment_term_service` vs `shared_service_routing_service→decision_table_service`，候选：P01→X3 走契约、X3→P01 的 decision_table 走 contract 注册）；`P01↔P02` 在 P01b(TL1)→P02(TL0) 口径下自动单向合法；`P06→X1/X3`、`P01→P07/X1` 由步骤 1/2 消除。
   - 验收：`platform_bucket_edges` 与实测完全相等（只减不增）；新增/反向边红；环检测测试对桶图做 DFS 断言无环（组合根跳过项单独列示）。

#### 13.8.4 T21 D03 拆分预研（94 → 95 模块零遗漏）

| 子域 | 模块数（现状 94） | 覆盖 | 遗留说明 |
|---|---|---|---|
| D03a 库存核心 | 23 | `inventory_*`(15)、`stock_*`(2)、`wave_*`(2)、`handling_unit_service`(1)、`hu_*`(3) | 含 L0 例外 `inventory_document_sequence`、L2 例外 `handling_unit_service`/`hu_*` 4 个 |
| D03b 履约物流 | 50 | `shipment*`(3)、`receipt*` 子包+actions/guard(20)、`transfer_*`(7)、`delivery_*`(5)、`pickup_*`(1)、`transport_*`(5)、`fulfillment_*`(8)、`work_order_fulfillment_actions`(1) | T19 迁入 `transport_pricing_service` 后 51；含 L1 例外 `fulfillment_routing_service`、`fulfillment_templates` |
| D03c 寄售与冲销 | 15 | `consignment_*`(4)、`customer_consignment_*`(2)、`internal_iso_*`(5)、`internal_trade_policy`、`reversal_primitives`、`reverse_consumption`、`reverse_policy_service` | 含 L1 例外 `reverse_policy_service`；`D03->D08` 仅 `inventory_posting_service` 端口 |
| **D03d 需求与承诺（新增）** | **6** | `commitment_handlers`、`commitment_policies`、`commitment_service`、`demand_entry_guard_interceptor`、`demand_entry_service`、`demand_trace_service` | 原 leftover；含 L1 例外 `commitment_policies` |
| 合计 | **94** | 零遗漏 | T19 后 95（D03b 51） |

9 个例外的归属与到期（T21 产出 owner/expiry 表，先登记不改层）：

| 现状层 | 模块 | 拆分后子域 | 处理建议 |
|---|---|---|---|
| L0 | `inventory_document_sequence` | D03a | 目标 L4（或 P06 通用单据编号）；在例外表中挂到期 |
| L1 | `commitment_policies` | D03d | 若 D03d 保留 L1 需为该子域扩 `allowed_layers`，否则上收 L4 |
| L1 | `fulfillment_routing_service`、`fulfillment_templates` | D03b | 同上，优先上收 L4 |
| L1 | `reverse_policy_service` | D03c | 同上 |
| L2 | `handling_unit_service`、`hu_consistency_service`、`hu_event_service`、`hu_projection_service` | D03a | 目标 L4；或保留 L2 并挂到期 |

拆分前置条件与影响：拆分前必须先让 `domains.business_direct_violations`（32 对 / 138 引用）冻结；拆分会使 D03 的入/出边按子域重新展开，T21 交付物必须附**新旧边映射表**，拆分提交时一次性重算基线，不得用自动收缩掩盖新增边。

#### 13.8.5 T22 D10 子边界（95 模块）

- **组织边界 21**：`org_*` 18（`org_service`、`org_hierarchy_service`、`org_role_service`、`org_scope_*`、`org_classification_*`、`org_adjustment_*`、`org_party_mirror_*`、`org_membership_projection_service`、`org_context_resolver`、`org_function_service`、`org_admin_*`、`org_masterdata_write_guard_interceptor`、`org_projection_guard_interceptor`）+ `position_hierarchy_service` + `security_member_exception_service` + `party_scope_service`（原 leftover，补入组织边界）。
- **人力/协作边界 74**（前缀分布）：`absence_*` 6、`assignment_*` 2、`attendance_*` 13、`benefit_*` 7、`employee_*` 6、`external_worker_*` 3、`payroll_*` 5、`performance_*` 5、`self_service_*` 4、`skill_*` 4、`person_*` 2，其余单模块：`calibration_service`、`certificate_templates`、`compliance_record_service`、`gig_assignment_service`、`goal_service`、`headcount_check_service`、`holiday_calendar_service`、`income_statement_provider`、`internal_opportunity_service`、`journey_service`、`offer_service`、`payslip_templates`、`piece_rate_service`、`process_instance_service`、`qualification_recertification_service`、`recruiting_service`、`resource_capability_guard`。
- T22 交付物：逐模块三列（模块 / 子边界：组织｜人力核心：员工·考勤·薪酬福利·绩效招聘｜协作与授权：委托·自助·技能·外部用工 / 当前层均 L1）；不搬文件、不改层；P02 权限引擎（`permission_*`、`data_permission_*`、`field_policy_engine` 等）继续留 P02/L0，`security_member_exception_service` 仅因组织成员例外归 D10，涉及权限判定的逻辑仍走 P02。

#### 13.8.6 T24 文档数字自动校验（可落地形态）

- 在 spec 末尾放置机器可读块（现有 spec 可由守卫按正则提取第一个 ` ```json ssot-facts ` 代码块）：

```json ssot-facts
{
  "service_modules": 799,
  "service_lines": 327344,
  "prefix_registry_entries": 258,
  "domains_total": 23,
  "domain_layer_alignment_combos": 13,
  "layer_violations": {},
  "domain_violations": {},
  "platform_bucket_pairs": 22,
  "business_direct_pairs": 32,
  "boundary_out_pairs": 10
}
```

- 守卫 `test_spec_ssot_facts`：解析该 JSON 块，与 baseline 实测对比：`service_modules`（`len(list(iter_all_service_modules()))`）、`service_lines`（模块文件总行数）、`prefix_registry_entries`（`len(domains.prefix_registry)`）、`domains_total`（`len(definitions)`=14 + X1/X3 2 + P01–P07 7 = **23**；X2 未注册独立桶，逻辑归并 P02+P03+P07）、`domain_layer_alignment_combos`（`domain_layer_alignment.exceptions` 的域-层组合数，T19 迁移与 allowed_layers 扩容后实测 **13**，非模块数）、`layer_violations` / `domain_violations` 与 baseline 键值完全相等；另断言三个新棘轮的域对数（`platform_bucket_pairs`=22 / `business_direct_pairs`=32 / `boundary_out_pairs`=10；DTBO-13 批 A–D 删除 `bo_action_registrations.py` 对 5 个服务模块的 import 后由 11 降为 10）。
- **不纳入自动断言**：`test_layering_contract.py` 的 passed/skipped 数量（测试内无法自引用）、spec 文件行数、`INDEX.md` 行数（由 `scripts/gen_specs_index.py` 派生）。这些仍由提交前人工/CI 记录。
- 任何合法基线变更后，同步更新 `ssot-facts` 块并重跑守卫；守卫输出差异字段与实测值，避免手改猜数。

#### 13.8.7 T18–T24 执行顺序与依赖

> **✅ T18/T19/T20/T24 已于 2026-12-25 完成**：T18 扫描器重构 + canary/母验/下限 + X3/X1 全禁 + 三个棘轮基线；T19 清零（X3 4 条 + X1 2 处 + 额外 D08→D03 1 条）；T20 组合根剔除 + `rule_package_delivery_service` 迁移 + 方向矩阵 + 二元环清零（平台桶 26 对/222 → **22 对/198**）；T24 `ssot-facts` 自动校验（当轮拦截 2 处手写漂移）。守卫 **45 passed / 2 skipped**。剩余 T21/T22/T23 为 P2 文档任务。

1. ~~T18 第一步~~（✅ 已完成，见上）
2. ~~T19~~（✅ 已完成：X3 4 条 + X1 2 处 + D08→D03 1 条清零；quality/pricing/finance 契约扩充；质量 21 passed、定价 41 passed）
3. ~~T18 第二步~~（✅ 已完成：三个棘轮键已入基线并带 owner/expiry 元数据）
4. ~~T20~~（✅ 已完成：组合根剔除 + 迁移 + 方向矩阵 + 环清零断言；平台桶棘轮 22 对 / 198 引用；3 对 pending_review 软约束待后续契约化）
5. **T21 / T22 / T23**（P2 文档任务）：D03 拆分注记（拆分时重算直连棘轮 32 对 / 138 引用并附边映射表）、D10 95 模块分组表、SSC 拆 X4 评估结论。
6. ~~T24~~（✅ 已完成：`ssot-facts` 块 + `test_spec_ssot_facts_matches_baseline`；任何基线变更后同步更新该块并重跑守卫）。

### 13.9 守卫自证措施（防同类漏洞，2026-12-25）

> 背景：§13.8.1 发现 `test_x3_has_no_domain_imports` 是恒真空断言。本节对这类「守卫失效但不报错」的问题做根因归类，并给出必要性判定后的防复发措施。

**根因链（X3 空断言事件）**

1. **复用窄口径扫描器**：`_scan_domain_edges` 为 T6 棘轮而生（只统计 5 条 `forbidden_edges`、只扫顶层）；T8 复用它断言「X3 无域 import」→ 断言的输入永远为空。
2. **空断言恒真**：`assert not leaked` 对空集合恒真；守卫从未失败过，因此也从未暴露失效。
3. **无自证**：整套守卫没有「植入违例必须被抓到」的自测；扫描口径漂移（顶层 vs 全模块）无人知晓。
4. **附带风险**：`_shrink` 在扫描器失效返回 `{}` 时会把基线写成 `{}`——冻结数字被清空、历史回归被抹掉。

**措施清单（必要性判定）**

| # | 措施 | 必要性 | 实现要点 | 挂靠 |
|---|---|---|---|---|
| M1 | 守卫自测（mutation canary） | **必须** | 每条「禁止类」守卫配一个自测：内存构造含违例 import 的 AST 样例喂给扫描器，断言能检出；不写生产文件、不改 baseline。全零棘轮（`layer_violations` / `domain_violations` 目标态为空集）无法用非空下限保护，只能靠本项兜底 | T18 步骤 1 |
| M2 | 棘轮非退化下限 | **必须** | 实测已知非空的棘轮（业务直连 32 对、平台桶 26 对等）在 `_shrink` 之前先 `assert actual` 非空（且 ≥ 下限）：扫描器失效返回空时先红，防止空结果写回清空基线 | T18 步骤 2 |
| M3 | 扫描口径统一 + 分母校验 | **必须** | 域边扫描统一用 `_iter_all_service_modules()`；加一条测试断言扫描输入模块数 == G1/G3 的模块总数（799），防止再次漂移回顶层口径 | T18 步骤 1 |
| M4 | 扫描器返回全量边、过滤移到断言侧 | **必须** | 禁止在扫描器内按 `forbidden_edges`/allowlist 预过滤；扫描器只做分类计数，测试按需断言。否则未来每加一条新断言都可能再次空转 | T18 步骤 1 |
| M5 | 已知泄漏金丝雀（限时） | **应该** | T19 清零前，固定断言扫描器**必须看到**当前真实存在的 X3/X1→业务域 5 条边（逐条列出模块对）；T19 完成时删除。M1 用合成样例验逻辑，金丝雀用真实文件验集成（子包路径、import 解析），两者互补 | T18 步骤 1 建 → T19 删 |
| M6 | 守卫测试自描述 | **应该（低成本）** | 每条守卫 docstring 写明：扫描范围（全模块/顶层）、如何失败（引用对应自测名）；评审按此检查，防止再次复用窄口径扫描器 | T18 步骤 1 |
| M7 | spec 数字自动校验 | 已规划 | 见 §13.8.6（`ssot-facts`）；本次手写 51/120 与实测 32/99 的漂移正属此类 | T24 |

**不采纳（过度设计）**

- 对守卫测试文件本身做静态 lint 找「可能为空的断言」——误报率高，M1 自测已覆盖同一风险。
- 为每条守卫引入第二套独立实现互验——同文件双实现会同时漂移；M3 分母校验 + M5 真实金丝雀已提供交叉验证。
- 守卫拆独立包/进程运行——问题不在执行环境，徒增复杂度。

**落地顺序**（并入 §13.8.7 步骤 1）：M3/M4（扫描器重构）→ M1/M5/M6（自测 + 金丝雀 + docstring）→ M2（下限随新基线键一起上）。全部改动限于 `test_layering_contract.py` + `layering_baseline.json`，无生产代码。T19 清零后删金丝雀，`domain_violations` 的 5 条已知泄漏随收缩语义自动清空。

> **T18/T19 落地记录（2026-12-25）**：M1–M6 全部实现——`_scan_all_domain_edges`（全模块、零预过滤）+ `_resolve_target_domain`（子包逐段解析）；canary 三场景（X3→D03 / X1→D14 延迟 / 子包 D03→D09）；分母校验；`_ratchet_edges` 统一「下限 + 棘轮 + 收缩」；X3/X1 专项全禁。M5 金丝雀实现为：T18 提交时三个棘轮断言泄漏非空（X3 5 边/X1 2 边可见），T19 清零后随棘轮收缩为空集——无需独立金丝雀测试，收缩语义即验证。`forbidden_edges` 收缩为仅 `D03->D08`；守卫 36→42 个测试。

### 13.10 BO 层系统分析 → 分层残留靶点（2026-12-26）

> 来源：对「领域业务事务单据 BO 层」的系统分析（结论与现状快照见 `spec-domain-transaction-bo-ssot-2026-12-24.md` §13）。核心结论：**纵切（单据共性单源化）已由 DTBO M0–M7 收口；横切（BO 框架与域的物理解耦）即本 spec P2 任务**。DTBO 的单源化降低了搬家风险——状态机/审批/确认执行路径已不依赖文件物理位置。以下把 BO 层残留逐项落到 T21/T22/T23：

| BO 层残留（DTBO 分析 §13.6） | 实测规模 | 落位靶点 | 备注 |
|---|---|---|---|
| core 内域内容文件：`retail_guards`(56KB) / `omni_guards` / `fulfillment_reconcile` / `fulfillment_qty_materializer` / `fulfillment_static_scan` / `work_order_commands` / `work_order_status` / `asset_rule_codes` / `asset_rule_params` / `contract_clause_rule_engine` / `pricing_seed` / `tm_masterdata_seed` / `wms_masterdata_seed` / `stocking_type_policy` 等 | ~14 文件 | **T21/T22 物理迁移**（D03/D04/D05/D06/D14 各自归位） | M5 `validation_guards` 已登记身份，迁移不动执行；`retail_guards` 保持 frozenset |
| core→services import 存量 | 54 行（黑名单 6 冻结） | 阶段 3 第 4 条（继续只降不增） | `guard_registry` 对 quality service 的运行期 import 待评估迁契约 |
| 跨域直连 | 33 域对 / 139 引用（D03→D09 45 / D13→D12 10 / D04→D09 10 为大头） | **T21** 拆 D03 时一次性重算；大域对沿 D03→D08 finance 契约先例拆端口 | `business_direct_violations` 棘轮守住 |
| 域-层错位豁免 | D06 16 文件在 L1；P01 在 L1/L2 共 17；X3 在 L2/L4 共 8 | **T22**（D10 子边界顺带 D06 归位）/ **T23**（X3/SSC） | `domain_layer_alignment.exceptions` 只减不增 |
| 组合根内 12 类平台 Action 硬注册 | 25 个 | **不归本 spec**：DTBO-13 候选（声明化，见 DTBO spec §13.3） | 组合根已从平台桶棘轮剔除（T20） |
| 数量守恒无声明模型 | 散在 fulfillment_* 与域 service | **不归本 spec**：DTBO-14 候选（invariant kind，见 DTBO spec §13.4） | M5 validation_guards 已有身份登记底座 |

裁决口径：P2 三个任务（T21/T22/T23）启动时，上表第 1/3/4 行作为其验收输入；DTBO-13/14 若立项，与本 spec 守卫无耦合（组合根剔除逻辑已先行落地）。

---

## 附录 A：未归层 20 个文件

合同/签署（10）：`contract_clause_rule_service`、`strategic_contract_actions`、`strategic_contract_clause_insight`、`strategic_contract_clause_triggers`、`strategic_contract_link`、`strategic_contract_obligation`、`strategic_contract_publish`、`strategic_contract_redline`、`strategic_contract_revision`、`strategic_contract_signature`

返利（8）：`rebate_accrual_service`、`rebate_actions`、`rebate_contract_service`、`rebate_fulfillment`、`rebate_report_service`、`rebate_settlement_run_service`、`rebate_settlement_service`、`rebate_volume_service`

其他（2）：`master_data_change_interceptor`、`rf_telemetry_service`

## 附录 B：域专规索引

资产 / 合同 / 质量 / 集成 / 编排各自的字段与流程以现有 Spec 为准，本文只定归属与依赖方向，不重复定义对象模型。