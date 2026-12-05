# 头部产品平台分层与治理对标（2026-12-03）

> 目的：为 `spec-platform-l1-governance-2026-12-03` 的守卫/收敛方案提供外部依据。
> 方法：官方文档优先（P0），逐产品核对「分层载体 / 依赖方向强制 / 扩展边界 / 灰度与例外」。
> 范围：SAP S/4HANA、Microsoft Dynamics 365 F&O、ServiceNow、Odoo、Salesforce、金蝶云苍穹、用友 BIP，另加工程侧 ArchUnit 作为守卫工具参考。

## 1. 结论摘要

1. **分层首先落在“可部署单元/作用域”，不是目录**：Dynamics 用 3 个 model 编译成独立 assembly 且只依赖下层；ServiceNow 用 application scope 隔离工件与数据；Odoo 用 manifest `depends` 定义加载顺序。
2. **扩展只允许走声明边界**：SAP Clean Core 明确“不允许修改 SAP 对象，只允许稳定公开 API 与扩展点”；Dynamics 云端禁止 overlayering、改用 extension/Chain of Command；金蝶用继承/扩展构建应用。
3. **依赖方向靠构建或测试强制**：Dynamics 由 model→assembly 依赖保证；Odoo 由 manifest 解析器保证；ArchUnit 把“分层规则”写成单元测试；ServiceNow 提供依赖跟踪。
4. **越界默认禁止，例外必须显式**：ServiceNow 私有 scope 是默认、global scope 需列出三条理由；SAP 用 A–D 成熟度分级；Dynamics 用 app sealing 逐步封死扩展点。
5. **跨作用域/租户过滤是运行时硬约束**：Salesforce 在运行时强制 governor 限制；ServiceNow 在设计期与运行期同时做 scope 隔离。说明“靠评审约定”不够，必须有运行时兜底。
6. **演进普遍采用“只降不升 + 分阶段”**：SAP A–D、Dynamics sealing、ServiceNow 默认 private，都不是一次性切换。
7. **事件/集成走 side-by-side 或公开 API**：SAP 把创新放 BTP；用友平台层通过 OpenAPI/MCP 连接；金蝶 aPaaS 提供扩展继承。核心域不直接依赖扩展域。

## 2. 对标矩阵

| 维度 | SAP S/4HANA | Dynamics 365 F&O | ServiceNow | Odoo | Salesforce | 金蝶云苍穹 | 用友 BIP 6 |
|---|---|---|---|---|---|---|---|
| 分层载体 | Clean Core + 扩展分层（on-stack / side-by-side） | Application Platform / Foundation / Suite 三 model | Application scope（private/global） | 模块 manifest | 平台/应用包（2GP） | aPaaS 技术平台 + 业务应用 | 数据/模型/平台/应用四层 |
| 依赖方向强制 | 只允许 released API 与扩展点 | model 依赖下层 assembly，App Platform 不依赖其他 model | scope 内工件互访，跨 scope 需显式开放 | `depends` 决定加载顺序，工具可查缺失依赖 | 包依赖 + 运行时 governor | 继承/扩展，不侵入标准 | 平台层支撑应用扩展与集成 |
| 扩展边界 | 禁改标准对象；扩展与核心解耦 | 云端禁 overlayering；extension/CoC | 私有 scope 默认，global 需理由 | 模块化覆盖/继承，按依赖加载 | 受 governor 限额约束 | 扩展继承 | 开放 API/连接集成 |
| 例外与灰度 | A–D 成熟度分级 | app sealing 渐进封口 | 三条 global 例外清单 | 依赖图可审计 | 限额硬失败 | 分层构建 | 四层演进 |
| 对本项目最有价值的一条 | “禁改核心、只走公开边界” | “model 依赖只能向下” | “默认私有、跨域显式开放” | “依赖声明可被工具校验” | “运行时硬约束” | “平台/应用分层” | “平台支撑应用扩展” |

## 3. 对本项目 G1–G8 的映射

| 我方缺口 | 头部做法 | 可借鉴结论 |
|---|---|---|
| G1 L1 写边界未覆盖 / 越层依赖 | Dynamics model→assembly 只能向下；SAP 禁改标准 | 写边界扫描扩到 L1；越层实现搬到上层模块，L1 只留协议与注册表 |
| G2 L1 组织谓词整体豁免 | ServiceNow 私有 scope 默认隔离 | 豁免收窄到 org/permission/rule 文件白名单，其余 L1 与 L2–L4 同规 |
| G3 `allowed_doc_ref_types` 未接线 | Odoo `depends` 由加载器统一校验 | 把校验下沉到唯一入口（`child_task.ensure_task`），而不是各调用方自觉 |
| G4 project_task 只产需求 | SAP released API 只读语义 | `project_task` 仅作需求来源；执行任务类型配置排除，运行期拒绝 |
| G5 租户隔离无守卫 | Salesforce governor 运行时硬失败 | 静态守卫 + shadow 运行时断言，观察后再 enforce |
| G6 前端分层未落地 | ArchUnit 把分层写成测试 | 用测试冻结 views→services / components↛views，只减不增 |
| G7 事件完整性无守卫 | Odoo manifest 缺依赖即失败 | 事件类型登记表 + 发布端扫描，未登记即红 |
| G8 org_scope 默认 off | SAP A–D、Dynamics sealing | compat 差异计数→分域 enforce，参数可回退 |

## 4. 分歧与不确定项

- SAP 的 A–D 成熟度来自社区解读（P2），官方白皮书只明确“禁改标准对象、只用 released API/扩展点”（P1）；本文只把后者作为硬依据。
- Salesforce 的 governor 是资源限额，不是分层机制；仅作为“运行时强制”的旁证，不作为分层依据。
- 金蝶/用友的四层/分层表述来自厂商产品页（P1），未见“依赖方向自动校验”的公开条款，标 `[INSUFFICIENT DATA]`。
- ServiceNow global scope 的三条例外是官方推荐口径，不排除平台仍允许其他用法。

## 5. TBD 决策补充研究

| TBD | 外部依据 | 建议 |
|---|---|---|
| TBD-1 项目基线服务归属 | Dynamics 三模型「每个 model 编译成独立 assembly，只依赖下层」；SAP「扩展与核心解耦」 | 代码归位到**拥有依赖的层**：整体迁 L2；只有 L1 确有消费者时才引入 hook 间接层。实测无 L1 调用方，故不用 hook |
| TBD-2 前端越层数量 | ArchUnit 把分层规则写成可执行测试；前端可用同构扫描 | 以实测生产文件为基线（1 view + 7 components = 8），测试文件排除，只减不增 |
| TBD-3 未登记事件处理 | Confluent Schema Registry 在**生产端注册/序列化时校验**，不兼容即失败；默认 BACKWARD | 采用 fail-fast：生产与测试都拒绝未登记类型；对存量建 legacy 白名单并设到期，白名单外拒绝 |
| TBD-4 动态 SQL 表名 | OWASP：「表名/列名等结构部分无法参数化，必须映射到应用内固定 allowlist，未知即拒绝」；Microsoft 同口径 | 复用已有 `platform_baseline.json` 的 `table_const` 基线：L1 新增零容忍，L2–L3 存量冻结；不允许变量表名 |
| TBD-5 越层边 owner/到期 | ArchUnit / fitness function 强调「架构规则进流水线」；债务登记需要责任人与到期 | owner = 模块负责人，架构组仲裁；统一 90 天到期（2027-03-31），季度复核，到期输出清单 |

结论：TBD-1/2/4 可直接决策；TBD-3/5 建议采纳，但 TBD-3 先对存量做一期 legacy 白名单观察。

## 6. 来源

- SAP — Clean Core Extensibility for S/4HANA Cloud（白皮书，禁改标准对象/只用 released API 与扩展点）：https://d1da7yrcucvk6m.cloudfront.net/sites/572/media/1338599_20250411_CleanCoreExtensibilityWIthABAPCloud_SBN_upload.pdf
- SAP — Clean core operations（官方白皮书入口）：https://www.sap.com/documents/2026/07/5c1068a8-5d7f-0010-bca6-c68f7e60039b.html
- SAP Clean Core A–D 分级（社区解读，P2）：https://avotechs.com/blog/what-is-clean-core-a-d-extensibility-model/
- Microsoft — Model split（Platform/Foundation/Suite，依赖下层 assembly）：https://learn.microsoft.com/en-us/dynamics365/fin-ops-core/dev-itpro/dev-tools/model-split
- Microsoft — Customize through extension and overlayering：https://learn.microsoft.com/en-US/dynamics365/fin-ops-core/dev-itpro/extensibility/customization-overlayering-extensions
- Microsoft — Extensibility FAQ / app sealing（云端不支持 overlayering）：https://learn.microsoft.com/en-us/dynamics365/fin-ops-core/dev-itpro/extensibility/app-sealing-faq
- Microsoft — Method wrapping and Chain of Command：https://learn.microsoft.com/en-au/dynamics365/fin-ops-core/dev-itpro/extensibility/method-wrapping-coc
- ServiceNow — Plan before you build（private scope 默认，global 三条例外）：https://www.servicenow.com/docs/r/australia/application-development/plan-before-you-build.html
- ServiceNow — Global scope：https://www.servicenow.com/docs/r/pt-BR/application-development/c_GlobalScope.html
- ServiceNow — Managing your Deployments（设计期/运行期隔离、依赖跟踪）：https://www.servicenow.com/community/s/cgfwn76974/attachments/cgfwn76974/now-platform-events/115/1/Platform%20Academy%2029%20-%20Deployments.pdf
- Odoo — Module Manifests（`depends` 加载顺序）：https://www.odoo.com/documentation/18.0/developer/reference/backend/module.html
- Salesforce — Execution Governors and Limits：https://developer.salesforce.com/docs/atlas.en-us.apexcode.meta/apexcode/apex_gov_limits.htm
- ArchUnit — User Guide（分层/依赖方向测试）：https://www.archunit.org/userguide/html/000_Index.html
- 金蝶 — 苍穹开发服务云（aPaaS、扩展继承）：https://m.kingdee.com/products/cosmic_development_services.html
- 用友 — BIP 6 产品介绍（数据/模型/平台/应用四层）：https://www.yonyou.com/subject/quanqiuhua/news/6468
- Confluent — Schema Evolution and Compatibility（生产端注册/校验，默认 BACKWARD）：https://docs.confluent.io/platform/current/schema-registry/fundamentals/schema-evolution.html
- OWASP — SQL Injection Prevention Cheat Sheet（动态表名/列名走固定 allowlist）：https://cheatsheetseries.owasp.org/cheatsheets/SQL_Injection_Prevention_Cheat_Sheet
- Microsoft — SQL 连接安全最佳实践（动态标识符 allowlist）：https://learn.microsoft.com/da-dk/sql/connect/golang/security-best-practices?view=azuresqldb-current
- Software Architecture Guild — Measuring and Governing（fitness functions）：https://software-architecture-guild.com/guide/architecture/characteristics/measuring-and-governing/
