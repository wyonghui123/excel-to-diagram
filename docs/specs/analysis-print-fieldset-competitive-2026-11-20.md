# 头部产品打印字段集能力对标（2026-11-20）

> 目的：为 `spec-print-fieldset-2026-11-20` 的 3 个决策提供外部依据。
> 方法：官方产品手册优先（P0），逐产品核对"字段集载体 / 行项目粒度 / 失效处理 / 单号约束"。

## 1. 结论摘要

1. 头部产品的字段集属于**数据源/表单接口**，模板只引用已注册字段，不自行声明字段范围。
2. 字段集变更被视为**元数据升级事件**（用友要求升级打印元数据；SAP 需重新激活表单）。
3. 行项目字段收窄普遍支持，但粒度落在子数据源层。
4. 未有产品把"必须含单号"做成发布硬校验，通行做法是默认模板保证 + 字段存在性校验。
5. 失效处理存在分歧：SAP/Oracle/用友偏严格（激活/重发布/报错），NetSuite 对缺失字段渲染空值。

## 2. 对标矩阵

| 维度 | SAP S/4HANA（Adobe Forms） | Oracle Fusion（BI Publisher） | NetSuite（Advanced PDF/HTML） | 金蝶云星空（套打） | 用友 YonBIP（打印） |
|---|---|---|---|---|---|
| 字段集载体 | Form Interface（接口→上下文→布局） | Data Model（SQL/WS 产出 XML） | 源记录 + 模板字段表 | 数据源（单据头/体/关联数据源） | 数据集（注册业务对象，支持主子孙表） |
| 字段粒度 | 接口结构级 | 数据模型列 | 记录字段 | 设计器字段拖拽 | 数据集字段（可搜索） |
| 行项目 | 接口表结构 | 行集由 SQL 决定 | 集合字段可选 | 明细表绑定子数据源后选列 | 子表数据集 |
| 失效处理 | 重新激活表单 | 运行期报错 | 渲染为空值 | 升级打印元数据后重新发布 | 必须升级打印元数据 |
| 强制含单号 | 无 | 无 | 无 | 无（默认模板含） | 无 |

未覆盖：Dynamics 365（SSRS/Word 模板）、Odoo QWeb；Salesforce 原生打印弱，通常经 Conga/VF 扩展，未纳入矩阵。

## 3. 对本项目的映射

| 我方决策 | 结论 | 依据 |
|---|---|---|
| D1 `print_header` 是否强制含单号 | 不强制，改 warning | 无产品做硬校验；默认模板已含单号 |
| D2 行项目是否收窄 | v1 不做，v2 扩 `MetaFieldSet.collections` | 头部均为子数据源粒度，声明式子集结构一致 |
| D3 字段集失效 | 发布 409 + `mark_stale` 标 stale，禁止静默回退 | 用友/SAP 的升级语义；NetSuite 空值模式对企业单据是事故 |

补充：`field_set` 定义在 BO YAML（数据源层）、模板只存 id，与头部模式一致，避免模板各自声明字段导致元数据碎片化。

## 4. 不确定项

- 金蝶/用友发布期是否校验单号：官方文档未见条款，标 `[INSUFFICIENT DATA]`。
- 各产品"模板冻结"实现（快照 vs 引用）描述不一，本文仅采信"存在版本/发布动作"这一可证实事实。

## 5. 来源

- SAP EWM Help — Adobe Forms（VBAK/VBAP 销售订单表单）：https://www.sapewmhelp.com/?question_tags=adobe-forms
- SAP Adobe Forms Transaktion（SFP 三层结构）：https://www.eubuleus.de/wissen/sap-adobe-forms-transaktion/
- Oracle BI Publisher — Accessing Data for Building Templates：http://docs.oracle.com/cd/E36909_01/bi.1111/e22254/create_rft_bldr.htm
- Oracle — Designing RTF Templates / Locating the Data Source：https://docs.oracle.com/cd/E70477_01/bcm/pdf/180/html/reports_user_guide/ap_designing_rtf_templates.htm
- NetSuite — Creating Custom Print Templates and Files：http://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/section_0206031419.html
- NetSuite — Printing Transactions（字段/占位符表）：https://docs.cloud.oracle.com/en/cloud/saas/netsuite/ns-online-help/subsect_160154427786.html
- NetSuite — Fields and Placeholders in ALF Templates：http://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/article_161529420241.html
- 金蝶云产品手册 — 模板设计与应用：https://help.open.kingdee.com/dokuwiki/doku.php?id=模板设计与应用
- 金蝶云产品手册 — 单据类报表设计与应用：https://help.open.kingdee.com/dokuwiki/doku.php?id=%E5%8D%95%E6%8D%AE%E7%B1%BB%E6%8A%A5%E8%A1%A8%E8%AE%BE%E8%AE%A1%E4%B8%8E%E5%BA%94%E7%94%A8
- 金蝶云社区 — 打印模板关联数据源的使用方法：https://club.kdcloud.com/knowledge/195609899563433472
- 用友 YonBIP — 数据集：https://c2.yonyoucloud.com/iuap-hc-client/ucf-wh/client/index.html#/detail/DYMB12
- 用友 YonBIP — 配置打印模板：https://c2.yonyoucloud.com/iuap-hc-client/ucf-wh/client/index.html#/detail/DYKK12
