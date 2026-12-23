# DocFlow S8 评估备忘：尾差 / 单位换算与 translator / 集团组织作用域 / 全链路可视化

> 日期：2026-12-22
> 所属：`docs/specs/spec-doc-flow-metadata-platform-2026-12-22.md` §4.9.6 与实施计划 S8（P2 只评估/登记，不落运行逻辑）
> 结论：四项均**不改变当前运行代码/规则 schema**；仅登记决策项与 `meta/config/trigger_gates.yaml` 触发门禁，待人类立项确认后再进入独立 spec。

---

## S8-01 尾差策略（Q9）

### 业务场景
1. **合并聚合舍入**：多源行数量/金额按 `aggregation` 的 `sum/avg` 合并后，按目标精度取舍（如金额 2 位、数量 3 位）可能产生 0.01/0.001 级尾差。
2. **比例分摊**：合并后按金额比例/数量比例拆分到多行时，各分项四舍五入后合计与总额不等，需要尾差归集到指定行。
3. **税额/价税分离**：含税金额拆不含税+税额，分项舍入导致合计不闭合。

### 现状边界（S7 已实现）
- `derive_batch` 聚合按目标字段 `sum/avg/count/min/max/join` 输出，并在写边后校验总数量守恒；不一致抛 `DOC_FLOW_QTY_CONSERVATION_VIOLATION` 并整单回滚，**不做隐式尾差**。
- `simulate` 返回聚合配置与 warning，不写库。
- 旧 `merge_key/merge_strategy` 已弃用并由发布校验拒绝非默认值（fix_hint 指向 `aggregation`）。

### 需要业务确认的口径
- 舍入规则：四舍五入（half-up）/ 银行家舍入（half-even）/ 截断，按字段还是全局默认；
- 尾差归集：最大行、末行、指定行或单独尾差行；
- 容差阈值：是否允许显式声明 `tolerance`（超差仍 fail-closed）；
- 与补偿/红冲的关系：尾差调整生成独立补偿边还是改目标行；
- 是否作为新字段（如 `residual_policy`）还是内置表单服务（如 `allocate_residual`）。

### 建议与触发
- 登记门禁 `TG-L25-S8-01-tail-difference`（manual decision，pending）。
- 项目确认口径后另立 spec，按 additive 字段 + 发布校验 + simulate + 守恒测试落地；当前先由业务在规则里用 `form_services`/hook 显式处理。

---

## S8-02 单位换算 / translator（Q9）

### 评估范围
- 源/目标字段可能单位不同（如 kg↔g、箱↔件），或类型不同（文本↔枚举、参照↔编码）。
- 现有能力：`lookup_ref` 已支持字典值映射（租户/平台 lookup 码表）；S2/S7 已落地字段类型兼容矩阵（数值→数值/文本、文本→文本、日期→日期等，不兼容发布拒绝）。
- 当前**没有**通用 UoM 换算运行器；S7 不新增隐式转换器，转换只能通过显式 `field_map`/`transform`/`lookup_ref` 或平台内置 `form_services` 表达。

### 边界结论
- 单位换算属于有损/有业务语义的转换，必须显式声明，禁止运行期按字段名/单位猜算。
- 若后续立项，优先评估：
  1. 复用现有物料主数据 UoM 因子 + 声明式 `unit_conversion` 配置（源单位字段、目标单位字段、因子来源、舍入口径）；
  2. translator 作为平台内置注册表（代码服务），声明 `code/params_schema/allowed_fields`，禁止租户脚本；
  3. 发布校验要求不兼容类型必须带显式 translator/换算声明（当前已能以 `DOC_FLOW_FIELD_TYPE_INCOMPATIBLE` 拒绝缺失基础兼容的情况）。

### 触发
- 登记门禁 `TG-L25-S8-02-uom-translator`（manual decision，pending），由业务确认是否存在跨 UoM 高频转单需求。

---

## S8-03 集团 / 组织作用域（Q7）

### 现状
- `doc_flow_rule` 仅有 `tenant_id` 二级作用域：`0` 平台基线，`>0` 租户覆盖；唯一约束 `(tenant_id, rule_id)`。
- 权限/包 scope/审计均复用租户模型；S7-06 只登记 `base_version/base_hash` 基线元数据与 stale 标记。

### 选项评估
| 方案 | 优点 | 风险/成本 |
|---|---|---|
| A. 保持租户级（推荐短期） | 不改隔离/权限/包边界；无 schema 迁移 | 无法按集团内组织设不同规则 |
| B. 增加 `org_id` 作用域层（0 平台 / 集团 / 组织） | 支持集团多组织差异 | 影响 `doc_flow_rule` 唯一键、effective 解析优先级、租户隔离、权限、包 scope 与全部管理 API/UI；需独立 spec + 迁移 |
| C. 组织差异用规则条件/租户覆盖 + 参数化 | 不改作用域模型 | 规则数量膨胀、可维护性差 |

### 结论
- 不在 S0–S7 增加 `org_id`；短期以租户覆盖 + 规则条件表达组织差异。
- 若真实客户出现集团多组织差异化规则需求，再立项评估方案 B（届时应先扩展 spec/权限/包 scope，再改表）。
- 登记门禁 `TG-L25-S8-03-org-scope`（manual decision，pending）。

---

## S8-04 全链路可视化

### 现状
- 已有 `doc_flow_edges`（源→目标边，含 rule_id/pool/quantity）、`GET /api/v2/doc-flow/edges`、`GET /api/v2/doc-flow/trace`（头→行展开上下游）与前端 `DocFlowTracePanel`。
- 尚无基于 `node_groups` 的图级 lineage 聚合视图/可视化（多级转单跨单据图形）。

### 评估建议
- 后续独立 spec 建议提供只读 lineage API（如按根单据返回 nodes/edges/分组汇总），复用 `edges`+`trace` 事实，不新建平行账本；
- 前端以只读图/树展示，权限复用 `doc_flow_rule:read`/对象读权限；
- 不阻塞 S0–S7 交付。

### 触发
- 登记门禁 `TG-L25-S8-04-lineage-visualization`（manual decision，pending）。

---

## 决策项汇总（Q7/Q9）

| 编号 | 事项 | 当前状态 | 触发门禁 |
|---|---|---|---|
| D-L25-01 | 尾差舍入/归集口径 | pending（需业务确认） | TG-L25-S8-01-tail-difference |
| D-L25-02 | UoM 换算/translator 是否立项 | pending | TG-L25-S8-02-uom-translator |
| D-L25-03 | 集团/组织作用域是否引入 `org_id` | pending（短期建议 A 保持租户级） | TG-L25-S8-03-org-scope |
| D-L25-04 | 全链路图形化 lineage 是否立项 | pending | TG-L25-S8-04-lineage-visualization |

> 门禁仅登记，不自动实现；全部满足/批准后仍需人类立项才能编写运行代码。
