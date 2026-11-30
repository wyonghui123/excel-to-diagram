# 头部产品研究：元数据驱动的分析看板（analytics view BO + 通用 UI）

> 目的：为「把只读投影视图注册成 BO，并用一个通用看板组件渲染」找可对标的成熟做法。
> 结论用于 `docs/specs/spec-analytics-view-bo-ui-2026-11-30.md`。
> 调研时间：2026-11-30。

## 1. 对标产品与关键事实

| 产品 | 元数据承载 | KPI | 分组/小计 | 层级 | 下钻 | 导出 | 权限模型 |
|---|---|---|---|---|---|---|---|
| **SAP Fiori Analytical List Page (ALP)** | CDS 视图 + `@Analytics.dataCategory:#CUBE` + `@UI.chart` / `@UI.dataPoint` 注解 | 全局 KPI Tag（独立于筛选区）+ KPI Card（目标值/偏差/趋势） | 图表 + 明细表联动，图表按维度聚合 | 维度可配层级，图表与表联动 | 点图表/行 → 明细列表（同数据源） | 表格原生导出 | 注解 + 后端授权，查询走 OData 服务，行级由服务实现 |
| **Odoo pivot view** | XML `<pivot>` 声明 `row` / `col` / `measure` / `interval` | 无独立 KPI 卡，行列合计即汇总 | ✅ 行/列双向分组，自动合计 | row 字段顺序即层级深度 | 单元格/行 → 打开对象列表（domain 过滤） | 原生「下载 xlsx」 | 记录规则（ir.rule）在 ORM 层统一过滤 |
| **Salesforce Report Builder** | `Report` 元数据类型（reportType + 列/筛选/分组 XML），可部署 | 报表摘要字段 | ✅ 分组小计 + 总计 | 最多三级分组 | 单元格 → 明细记录 | 原生导出 xlsx/csv | 报表类型 + 对象/字段级权限；Analytics 数据集支持行级谓词（Security User 决定可见行） |
| **Power BI Embedded（App-owns-data）** | 语义模型（表/关系/度量） | 卡片视觉对象 | ✅ 矩阵视觉对象自动小计 | 矩阵行层级 | 钻取 / 钻取到明细页 | 原生导出 | **RLS：embed token 携带角色与身份**，多租户建议单模型 + RLS（租户少时）或每租户独立模型 |

## 2. 共性规律（6 条）

1. **聚合与明细同源**：四家都要求「看板聚合」和「下钻明细」来自同一语义层（CDS 视图 / Odoo model / report type / 语义模型），不允许看板另算一遍。
2. **元数据只声明「可聚合什么」，不声明「怎么画」**：`measures` 带聚合方式与格式、`dimensions` 带层级；图表类型是可选项。
3. **分组层级顺序即层级深度**：Odoo 用 row 字段顺序、Salesforce 用最多三级分组、ALP 用维度层级——**没有一家用 `GROUPING SETS` 式后端 rollup 做主路径**，小计由「按前缀维度再查一次」或前端累加得到。
4. **合计行 = 无维度的同口径聚合**：避免「小计相加 ≠ 总计」的口径漂移。
5. **下钻是跳转，不是弹窗里再查一次聚合**：统一跳到「该对象的明细列表」，带上当前维度的过滤条件。
6. **权限与行级安全在下沉层**：Odoo ir.rule（ORM）、Power BI RLS（token）、Salesforce 数据集谓词——**没有一家让看板自己拼 WHERE 做隔离**。这是本次设计里最需要提前补的缺口。

## 3. 对我们方案的直接映射

| 对标做法 | 我们的落法 |
|---|---|
| CDS Analytical View / 语义模型 | `object_type: view` 的只读 BO（`v_supplier_uninvoiced_line` 等） |
| `@Analytics.dataCategory` / `<pivot>` | YAML `analytical_model` 块（fact / measures / dimensions / hierarchy_level；注意键名不是 `analytics`） |
| 图表+表联动 | 通用组件 `AnalyticsBoard`：KPI 区 + 分组表 + 合计行 |
| 前缀维度再查得小计 | 组件按 `dimensions[0..n]` 前缀发多次请求（SQLite 无 GROUPING SETS） |
| 单元格下钻 | 跳同 BO 通用列表，`filters` 由维度值拼出 |
| RLS / ir.rule | 后端 `/stats/olap/*` 与 `/analytics/<object_type>` **两处**统一加 `authorization` 权限码 + `apply_tenant_scope`（现状：stats 路由连 login 都没有，见 spec §3 G1–G4） |
| 导出 | 聚合结果前端转 CSV（后端已有原始行导出，不重复造） |

## 4. 反面教训（必须避开的坑）

- **Odoo 的代价**：pivot 全靠 ORM 层聚合，数据量一大就慢；我们直接下推 SQL，但要给 `limit` 与超时护栏。
- **Power BI 的代价**：RLS 单模型方案在租户多/模型大时性能与运维都吃紧；我们的等价约束是「analytics 只能跑在带 `tenant_id` 的视图上」，跨租户 join 一律禁止。
- **Salesforce 的代价**：Report 元数据可部署但难以复用组件（每张报表独立定义）；我们应把「展示配置」收敛到 BO 的 `ui_view_config`，避免再造一套报表定义。

## 5. 参考

- [Analytical List Page (SAP Fiori for Web)](https://experience.sap.com/fiori-design-web/v1-70/analytical-list-page/)
- [SAP Fiori Elements Analytical 实现要点（CDS 注解）](https://sapblog.netlify.app/blog/sap-fiori-elements-analytical/)
- [Odoo Views 参考：pivot / row / col / measure / interval](https://www.odoo.com/documentation/saas-15.2/developer/reference/backend/views.html)
- [Salesforce Metadata API：Report](https://developer.salesforce.com/docs/atlas.en-us.238.0.api_meta.meta/api_meta/meta_report.htm)
- [Salesforce：Analytics 行级安全（Security User）](https://resources.docs.salesforce.com/208/latest/en-us/sfdc/pdf/bi_admin_guide_security.pdf)
- [Power BI Embedded 多租户与 RLS](https://learn.microsoft.com/zh-cn/power-bi/developer/embedded/embed-multi-tenancy)
- [Power BI Embedded：cloud RLS 与 embed token 角色](https://learn.microsoft.com/en-ca/%20power-bi/developer/embedded/cloud-rls)