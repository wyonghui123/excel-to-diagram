# 设备在保判定与提示（P2-16 细化方案）

> 状态：**细化方案 v1.1 已实现并提交（2026-12-20；验收记录见 §8）**。
> 版本记录：v1.0 初稿；**v1.1 = 单一事实（SS-1~SS-7）/ 元数据模型驱动（MD-1~MD-5）审视修正**：枚举标签与列名改走元数据、提示 DTO 收敛为服务唯一出口、前端挂载改 YAML 声明（`detail.warranty_hint.enabled`）+ `detailSections` 通用分支，见 §10。
> 上游：[spec-warranty-coverage-lifecycle-2026-12-20.md](spec-warranty-coverage-lifecycle-2026-12-20.md) §4.1/§4.2（D1/D5/D6/P2-16）｜[spec-asset-master-data-2026-12-20.md](spec-asset-master-data-2026-12-20.md) §7 P2-16。
> 证据：〔我〕= 实码/实测（2026-12-20，v627 落地后）；行号以当前 `main` 工作区为准。
> 边界：**只读判定 + 只读提示**；不做自动改价、不做索赔、不做到期提醒任务、不做计量到期、不做模板自动实例化。

---

## 0. 实现契约摘要

### 0.1 任务清单

| 任务 | 优先级 | 内容 | 改动面 |
|---|---|---|---|
| T01 | P0 | 只读查询服务 `EquipmentWarrantyService`：`find_active_coverage(s)` / `coverage_view(s)` / `summary` / `format_warranty_hint` / `build_warranty_warning` + 实体解析辅助 | 新增 `meta/services/equipment_warranty_service.py`；**无 DDL** |
| T02 | P0 | 只读 API：单设备 / 批量 / 工单提示 / 报修提示 / 概览(D6) | 新增 `meta/api/equipment_warranty_api.py`；`meta/core/app_builder.py` 注册 blueprint |
| T03 | P0 | 退役非阻断提示：`equipment.retire` action + `asset_tasks` retire 确认回执追加 `warnings` | 改 `meta/services/asset_lifecycle_actions.py`、`meta/services/asset_task_service.py` |
| T04 | P0 | 前端只读提示区（YAML 声明驱动、元数据挂载） | 3 个 BO YAML 增 `detail.warranty_hint` 声明；改 `detailSections.js` + `DetailPageContent.vue`；新增 `WarrantyHintBanner.vue` |
| T05 | P1 | 概览统计接口（D6：在保设备数 / 到期清单 / 按类型·供应商·合同分布） | 同 T01/T02 的 `/summary` |
| T06 | P1 | 测试矩阵与验收记录 | 新增 3 个测试文件（服务/API/退役提示）+ 声明测试；§8 验收表 |

### 0.2 关键决策（勿重复讨论）

| # | 决策 |
|---|---|
| D1 | **唯一判定口径**：`EquipmentWarrantyService.find_active_coverage`（及其同谓词衍生方法）是「在保」唯一判据；下游（API / 前端 / 退役 / 后续索赔/提醒）一律调用它，禁止另写 SQL 或只按日期/只按明细状态判断。 |
| D2 | **无迁移、无新权限、无新菜单、无生成物变更**：不建表/不改字段/索引/DDL；API 复用既有权限码 `equipment:read` / `work_order:read` / `case:read`（均在库中存在）。唯一 YAML 改动 = 3 个 BO 的 `ui_view_config.detail.warranty_hint.enabled: true`（声明式开关，不进 DDL 生成物）；前端挂载由该开关驱动。 |
| D3 | **服务命名服从分层基线**：`layering_baseline.json` 的 D05（设备资产）与 L3（作业执行）只收 `^asset_` / `^equipment_` / `^device_`，不含 `^warranty_`（D05 L341-357、L3 L2711-2734）；故模块命名 `equipment_warranty_service.py`，**不修改** `layering_baseline.json`。对外方法名沿用上游 `find_active_coverage`。 |
| D4 | **只读不阻断**：不改 `work_orders.coverage_id`（仍指向 `sla_coverages`）、不改 `work_order_cost_snapshot`/`work_orders`/`sla_coverages`/保修两表；不自动套价、不自动建索赔；退役照常成功，仅追加非阻断提示。 |
| D5 | **日期边界在应用层判定**：SQL 只做租户 + `status='ACTIVE'` 过滤，日期（含首尾、`end_date` 空=长期）与优先级排序统一在 Python 完成（避免 SQLite/PG 日期函数差异，兼容 `YYYY-MM-DD` 与带时间后缀的存储值）。 |
| D6 | **报修来源口径**：`cases` 无 `equipment_id` 列，按多态来源 `source_object_type='equipment'` + `source_object_id`（字符串化主键）解析；非设备来源返回 `applicable=false`，不报错、不提示。 |
| D7 | **前端挂载点元数据驱动**：由 BO YAML `ui_view_config.detail.warranty_hint.enabled: true` 声明（仅 `equipment` / `work_order` / `case` 三个 BO 开启），`detailSections.js` 按既有 `detail.approval_progress`/`related_cases` 模式（L406-452）把声明转为只读 section，`DetailPageContent.vue` 在 section 槽按 `section.key='warranty_hint'` 渲染组件；**禁止**在前端硬编码对象类型白名单。 |
| D8 | **工单清单/报修清单暂不做标记**：批量接口 `/coverages` 先就绪，前端列表标记列 P2 后续（本轮非目标）。 |
| D9 | **工单创建表单不做实时提示**：本轮提示落在详情页与退役回执；创建表单内联提示需要平台表单 slot 能力，列后续。 |
| D10 | **失败降级**：保修表/列不存在（未迁移库）时服务 fail-open（返回无在保 / 空统计 + warning 日志），不得让工单/报修/设备详情/退役 500。 |

---

## 1. 单一事实与边界

| 事实 | 真源 | 本方案 |
|---|---|---|
| 设备当前在保 | `warranty_contracts`（头，`status='ACTIVE'`）+ `warranty_coverages`（明细，`status='ACTIVE'`）+ 日期区间 + `warranty_type` 优先级 | 只读查询，不落冗余列、不缓存 |
| 合同覆盖开关 | 合同头 `is_cover_parts` / `is_cover_labor`（DB 列 `cover_parts` / `cover_labor`；`coverage_scope` 仅描述文本，不参与判定） | 原样带出供展示，不做金额/比例解析 |
| SLA 覆盖/工单成本 | `sla_coverages`、`work_orders.coverage_id`、`work_order_cost_snapshot` | **完全不改**（两套事实不合并） |
| 设备历史保修列 | `equipment.warranty_start/end`（已冻结只读，仅 v627 回填） | 不读（以 `warranty_coverages` 为准） |
| 合同条款/文本 | `contracts` / `contract_clauses` | 不读（P2-15 未做） |

**明确不做（非目标）**：自动改工单价/自动建索赔（P2-17）、到期提醒定时任务与工作台（P2-18）、计量到期（P2-19）、延保合同化（P2-15）、模板自动生成（P2-11）、采购联动（P2-20）、按设备父子继承保修、写入任何表/发事件。

---

## 2. 服务契约（`meta/services/equipment_warranty_service.py`）

### 2.1 定位与文件约定

- 层/域：L3 作业执行 / D05 设备资产（命中 `^equipment_`，无需改 baseline）。
- 文件头：`# ALLOW_RAW_SQL: 只读在保判定 join 查询（warranty_coverages/warranty_contracts/equipment/parties）`。
- 只读：模块内不得出现 INSERT/UPDATE/DELETE、`transaction()`、事件 outbox。
- 物理表名经 `MetadataResolver.table_name('<bo>', '<fallback>')` 解析（`warranty_coverage`→`warranty_coverages`、`warranty_contract`→`warranty_contracts`、`equipment`→`equipment`、`work_order`→`work_orders`、`work_order_equipment`→`work_order_equipments`、`case`→`cases`、`party`→`parties`）。
- **列名不复制**：字段→DB 列经 `MetadataResolver.get_column_name('<bo>', '<field_id>')` 解析并回退字面量（`is_cover_parts`→`cover_parts`、`is_cover_labor`→`cover_labor`；`party` 显示字段取 `MetadataResolver.get_display_field('party')` 再映射列，回退 `name`）。若 YAML `db_column` 变更，查询随元数据自动跟走。
- **枚举标签不硬编码**：`warranty_type_label` 由元数据解析——`meta.core.models.registry.get('warranty_contract').get_field('warranty_type')` → `meta.core.enum_resolver.get_enum_map(field, ds)`（优先 YAML 内联 `enum_values`，其次 DB `enum_values`）；元数据不可用时回退原码（不复制中文标签）。中文标签唯一真源 = `meta/schemas/warranty_contract.yaml` 的 `enum_values`。
- 租户过滤统一用 `meta.core.tenant_sql_guard.tenant_condition(table, ds, column_prefix=...)`（join 场景必须带前缀 `c.` / `h.` / `e.` / `p.`）；不得手写 `org_id IN` 或绕过租户谓词。
- 构造：`EquipmentWarrantyService(data_source=None)`；`data_source=None` 时懒取 `get_data_source('sqlite', database=get_meta_db_path())`（与 `AssetLifecycleService` L160-172 同款）。

### 2.2 公共方法

```python
class EquipmentWarrantyService:
    def __init__(self, data_source=None): ...

    def find_active_coverage(self, equipment_id, on_date=None) -> Optional[dict]: ...
    def find_active_coverages(self, equipment_ids, on_date=None) -> Dict[int, Optional[dict]]: ...
    # 提示 DTO 唯一出口（A1~A4 必须复用，不得在 API 层另拼 {covered,hit,text}）
    def coverage_view(self, equipment_id, on_date=None) -> dict: ...   # {equipment_id, covered, hit, text}
    def coverage_views(self, equipment_ids, on_date=None) -> List[dict]: ...
    def summary(self, *, org_id=None, on_date=None, expiring_days=30) -> dict: ...
    # 实体解析辅助（供 API 薄编排，全部只读 + 租户过滤）
    def equipment_exists(self, equipment_id) -> bool: ...
    def equipment_briefs(self, equipment_ids) -> Dict[int, dict]: ...   # {id: {equipment_no, name, org_id}}
    def work_order_equipment_ids(self, work_order_id) -> Optional[List[int]]: ...  # None=工单不存在
    def case_equipment_ref(self, case_id) -> Optional[dict]: ...       # None=案例不存在；{applicable, equipment_id}

def format_warranty_hint(hit: dict) -> str: ...
def build_warranty_warning(hit: Optional[dict]) -> Optional[dict]: ...
```

### 2.3 判定谓词（单一真源）

**SQL 只做**：按设备（或设备集合/组织）取「明细 ACTIVE 且合同头 ACTIVE」的 join 行：

```sql
SELECT c.id, c.warranty_contract_id, c.equipment_id, c.start_date, c.end_date,
       c.status AS coverage_status, c.note,
       h.id AS contract_id, h.contract_no, h.warranty_type, h.org_id,
       h.supplier_party_id, h.{cover_parts_col} AS is_cover_parts,
       h.{cover_labor_col} AS is_cover_labor, h.coverage_scope,
       h.status AS contract_status, p.{party_name_col} AS supplier_name
FROM {warranty_coverages} c
JOIN {warranty_contracts} h ON h.id = c.warranty_contract_id
LEFT JOIN {parties} p ON p.id = h.supplier_party_id
WHERE c.equipment_id = ?            -- 批量时 IN (?,...), 按 500 分批
  AND c.status = 'ACTIVE' AND h.status = 'ACTIVE'
  -- 追加 tenant_condition：c. / h. / p. 三个前缀各一条（无 tenant_id 列/旧库自动跳过）
```

> `{...}` 占位均由 `MetadataResolver.table_name / get_column_name / get_display_field` 解析后代入（§2.1）；示例中的 `is_cover_parts`/`is_cover_labor` 是 YAML field id，DB 列当前为 `cover_parts`/`cover_labor`。

**Python 统一判定**（单查、批查、概览共用同一组内部函数，不得各写一份）：

- `_parse_on_date(value)`：空 → `today_str()`（`meta.core.coercion`）；非 `YYYY-MM-DD` → `ValueError`；返回 `YYYY-MM-DD`。
- `_day(value)`：空/null → `None`；否则 `str(value)[:10]`（兼容 `YYYY-MM-DD` 与 `YYYY-MM-DD HH:MM:SS`）。
- 命中条件：`start = _day(start_date)`，`end = _day(end_date)`；`start <= on_date` 且 `(end is None or end >= on_date)`（**含首尾**；`end` 空 = 长期）。
- 排序：`warranty_type` 优先级 `EXTENDED=1 > SUPPLIER=2 > MANUFACTURER=3 > OTHER/未知=4` → `start_date` 晚者优先 → `coverage.id` 大者优先；取第 1 条。
- 头 `status != 'ACTIVE'` 使该头下全部明细失效（SQL 已过滤）；明细 `status='VOID'` 不参与（SQL 已过滤）；**不**按设备父级继承；不落状态、不做缓存。

### 2.4 返回结构（`hit`）

```python
hit = {
  'contract': {
    'id': 1, 'contract_no': 'WC-2026-001', 'warranty_type': 'EXTENDED',
    'warranty_type_label': '延保',   # 元数据解析（§2.1），缺失时回退原码
    'org_id': 1, 'supplier_party_id': 5, 'supplier_name': 'XX 维保',
    'is_cover_parts': True,   # 源列 cover_parts（YAML field id = is_cover_parts）
    'is_cover_labor': True,   # 源列 cover_labor
    'coverage_scope': '整机', 'status': 'ACTIVE',
  },
  'coverage': {
    'id': 3, 'warranty_contract_id': 1, 'equipment_id': 10,
    'start_date': '2026-01-01', 'end_date': '2027-01-01',
    'status': 'ACTIVE', 'note': None,
  },
}
```

- `is_cover_parts` / `is_cover_labor` 统一转 bool（空/`0`/`false` → False）。
- 无命中返回 `None`；`find_active_coverages` 对每个请求 id 都返回 key（无命中为 `None`，未知设备也 `None`），去重、非法 id 抛 `ValueError`。

### 2.5 文本与警告（单一措辞真源）

- `format_warranty_hint(hit) -> str`：例如
  `设备仍在保：延保 WC-2026-001（责任方 XX 维保，至 2027-01-01，含备件/含人工）`
  - 类型中文取 `hit.contract.warranty_type_label`（元数据解析，§2.1；唯一真源 = `warranty_contract.yaml` 的 `enum_values`），元数据不可用回退原码（**不在代码中复制中文标签**）；
  - 责任方：有 `supplier_name` 显示名称，只有 id 显示 `责任方 #{id}`，都无则省略该段；
  - 到期：`end_date` 空 → `长期有效`，否则 `至 YYYY-MM-DD`；
  - 覆盖：`含备件`/`不含备件` + `含人工`/`不含人工`。
- `build_warranty_warning(hit) -> Optional[dict]`：`hit` 为空返回 `None`；否则
  ```python
  {'code': 'EQUIPMENT_IN_WARRANTY', 'message': format_warranty_hint(hit),
   'contract_id': ..., 'contract_no': ..., 'warranty_type': ..., 'end_date': ...}
  ```

### 2.6 概览（D6）

`summary(org_id=None, on_date=None, expiring_days=30)`：用同一 join + 条件（额外 `JOIN equipment e ON e.id = c.equipment_id`，`org_id` 给定时 `e.org_id = ?`；租户谓词含 `e.`），在 Python 聚合：

```python
{
  'org_id': org_id, 'on_date': '2026-12-20', 'expiring_days': 30,
  'active_equipment_count': 12,   # 在保覆盖涉及的 DISTINCT 设备数
  'active_coverage_count': 15,    # 在保明细行数（同设备可多合同：厂商 + 延保）
  'expiring_count': 2,
  'expiring': [  # 仅 end_date 非空且 0 <= (end - on_date).days <= expiring_days；按 end_date、equipment_id、coverage_id 升序
    {'equipment_id': 10, 'equipment_no': 'EQ-000010', 'equipment_name': '输送机',
     'contract_id': 1, 'contract_no': 'WC-2026-001', 'warranty_type': 'EXTENDED',
     'supplier_party_id': 5, 'supplier_name': 'XX 维保', 'end_date': '2027-01-10', 'days_left': 21},
  ],
  'by_warranty_type': [{'warranty_type': 'EXTENDED', 'count': 3}],          # count DESC, type ASC
  'by_supplier': [{'supplier_party_id': 5, 'supplier_name': 'XX 维保', 'count': 3}],  # count DESC, id ASC（空 id 组 name=None）
  'by_contract': [{'contract_id': 1, 'contract_no': 'WC-2026-001', 'count': 5}],      # count DESC, id ASC
}
```

- `expiring_days` 仅接受 `0..365` 的整数，否则 `ValueError`；分布基于**全部在保明细行**（不是每设备最佳一条），口径在 API 文档与本行固定。
- 与单设备判定共用同一组内部谓词/排序函数（`_active_rows` / `_matches` / `_rank`），仅聚合粒度不同：单设备展示取排序第 1 条，概览按全部命中行统计；「在保设备数」= 存在任一命中明细的 DISTINCT 设备数（`active_coverage_count` 才是命中行数）。
- 空库/未迁移：返回同结构零值（`expiring: []`、分布 `[]`）。

### 2.7 失败降级

- 查询抛错且消息命中 `no such table` / `no such column` / `does not exist` → `logger.warning` + 返回 `None` / 全 `None` 映射 / 零值概览 / `equipment_exists=False`；**其它异常照常抛出**（由 API 返回 500）。
- 实体解析辅助读的主表（`equipment` / `work_orders` / `work_order_equipments` / `cases` / `parties`）在真实库均存在，缺表仅见于最小测试夹具；同样按 fail-open 返回中性值（`equipment_exists=False`、`equipment_briefs={}`、`work_order_equipment_ids=None`、`case_equipment_ref=None`），不抛异常。

---

## 3. 只读 API（`meta/api/equipment_warranty_api.py`）

### 3.1 蓝图与注册

- Blueprint：`equipment_warranty_bp = Blueprint('equipment_warranty', __name__, url_prefix='/api/v2/equipment-warranty')`。
- 注册：`meta/core/app_builder.py` 在 `equipment_runtime_bp` 同处 import（L427 附近）与 `app.register_blueprint(equipment_warranty_bp)`（L611 附近）。
- 测试注入：仿 `equipment_runtime_api.py` L33-49，提供 `init_equipment_warranty_ds(ds)` 与 `_get_ds()`；`_service()` 返回 `EquipmentWarrantyService(_get_ds())`。
- 响应封装：`from meta.api._response_contract import ok, error_response`；成功 `ok(data)`，错误 `error_response(msg, code=..., status=...)`。
- 鉴权：`@require_permission(...)` 复用既有权限码（见下表）；不新增权限/菜单/迁移。
- 参数校验统一：`on_date` 非法 → 400 `INVALID_ARGUMENT`（`on_date 格式非法（应为 YYYY-MM-DD）`）；路径/查询 id 非正整数 → 400 `INVALID_ARGUMENT`；资源不存在 → 404；异常不泄露堆栈。
- **提示 DTO 唯一出口**：A1~A4 的 `{equipment_id, covered, hit, text}` 一律取 `EquipmentWarrantyService.coverage_view / coverage_views`，API 层只做参数校验、实体存在性判断与响应封装，不自行拼 `covered`/`text`、不自行翻译枚举。

| # | Method | Path | 权限 | 用途 |
|---|---|---|---|---|
| A1 | GET | `/coverage?equipment_id=&on_date=` | `equipment:read` | 单设备在保判定 |
| A2 | GET | `/coverages?equipment_ids=1,2,3&on_date=` | `equipment:read` | 批量判定（列表标记预留，最多 200 个 id） |
| A3 | GET | `/work-orders/<int:work_order_id>/hints?on_date=` | `work_order:read` | 工单设备在保提示（主设备 + `work_order_equipments`） |
| A4 | GET | `/cases/<int:case_id>/hint?on_date=` | `case:read` | 报修来源设备在保提示 |
| A5 | GET | `/summary?org_id=&on_date=&expiring_days=30` | `equipment:read` | 概览统计（D6） |

### 3.2 响应契约

**A1 `/coverage`**（设备不存在 → 404 `EQUIPMENT_NOT_FOUND`）：
```json
{"success": true, "data": {
  "equipment_id": 10, "on_date": "2026-12-20", "covered": true,
  "hit": {"contract": {"...": "见 §2.4"}, "coverage": {"...": "见 §2.4"}},
  "text": "设备仍在保：延保 WC-2026-001（责任方 XX 维保，至 2027-01-01，含备件/含人工）"
}}
```
无在保：`covered=false, hit=null, text=null`。

**A2 `/coverages`**（`equipment_ids` 空/超 200/含非法 → 400）：不因未知 id 报 404；每个 id 都返回一项，按请求顺序去重：
```json
{"success": true, "data": {"on_date": "2026-12-20", "items": [
  {"equipment_id": 10, "covered": true, "hit": {"...": "..."}, "text": "设备仍在保：..."},
  {"equipment_id": 11, "covered": false, "hit": null, "text": null}
]}}
```

**A3 `/work-orders/<id>/hints`**（工单不存在 → 404 `WORK_ORDER_NOT_FOUND`）：
- 设备集合 = `work_orders.equipment_id`（主设备，若有）∪ `work_order_equipments.equipment_id`；去重；顺序：主设备优先，其余按 `is_primary DESC, sequence ASC, id ASC` 后首次出现序。
- 无设备 → `hints: []`。
```json
{"success": true, "data": {"work_order_id": 7, "on_date": "2026-12-20", "hints": [
  {"equipment_id": 10, "equipment_no": "EQ-000010", "equipment_name": "输送机",
   "covered": true, "hit": {"...": "..."}, "text": "设备仍在保：..."}
]}}
```
只返回工单关联设备的提示（**不**写回 `work_orders.coverage_id`、不返回 SLA 覆盖、不影响成本终算）。

**A4 `/cases/<id>/hint`**（案例不存在 → 404 `CASE_NOT_FOUND`）：
- 读 `cases.source_object_type` / `source_object_id`；仅 `source_object_type='equipment'` 且可解析为正整数设备 id 时 `applicable=true`；否则 `applicable=false`（不报错）。
```json
{"success": true, "data": {
  "case_id": 12, "on_date": "2026-12-20", "applicable": true,
  "equipment_id": 10, "equipment_no": "EQ-000010", "equipment_name": "输送机",
  "covered": true, "hit": {"...": "..."}, "text": "设备仍在保：..."
}}
```
- 非设备来源：`{"case_id":12,"on_date":"...","applicable":false,"equipment_id":null,"equipment_no":null,"covered":false,"hit":null,"text":null}`。
- `applicable=true` 但设备行缺失：`covered=false, hit=null`，不回退 404。

**A5 `/summary`**：参数 `org_id`（可选正整数）、`on_date`、`expiring_days`（默认 30，0..365）；`data` 结构见 §2.6。非法参数 → 400 `INVALID_ARGUMENT`。

### 3.3 错误码

| 场景 | HTTP | code |
|---|---|---|
| 缺参/参数格式非法/`equipment_ids` 超限 | 400 | `INVALID_ARGUMENT` |
| 设备不存在（A1） / 工单不存在（A3） / 案例不存在（A4） | 404 | `EQUIPMENT_NOT_FOUND` / `WORK_ORDER_NOT_FOUND` / `CASE_NOT_FOUND` |
| 无权限 | 403 | 由 `@require_permission` 统一返回 |
| 未迁移库（缺保修表） | 200 | 降级为无在保 / 空统计（§2.7） |

---

## 4. 接入点（只提示、不阻断）

### 4.1 设备退役 BO action（`equipment.retire`）

- 文件：`meta/services/asset_lifecycle_actions.py::retire_handler`（L225-244）。
- 改动：`service = _service()` → `result = service.retire(...)` 成功后，调用
  `warning = build_warranty_warning(EquipmentWarrantyService(service.ds).find_active_coverage(equipment_id))`（`on_date` 缺省=今天）。
- 命中时：
  - `result['warnings'] = [warning]`（结构见 §2.5）；
  - `message = message + '；' + warning['message']`（如 `设备退役完成；设备仍在保：延保 WC-2026-001（…）`）。
- 未命中：**不新增/不改** `result` 字段与 `message`（保持既有返回结构与断言）。
- 提示查询整体包 `try/except Exception`：异常仅 `logger.warning`，**退役仍成功**（绝不因提示失败返回失败）。
- 幂等命中（`result.idempotent=True`）同样按上述规则附带（仍在保就提示）。
- `retire_blockers` 不变（保修不进入阻断项）。

### 4.2 资产作业 retire 确认（`asset_tasks`）

- 文件：`meta/services/asset_task_service.py::_confirm` / `_summary`（L44-106、L208-222）。
- 改动：`_confirm` 的两条成功返回（幂等回放 L86-87、正常完成 L106）经同一辅助 `_with_warranty_warning(summary, asset)`：
  - 仅当 `str(asset.get('asset_action') or '').strip() == 'retire'` 时，调用
    `build_warranty_warning(EquipmentWarrantyService(self.ds).find_active_coverage(asset.get('equipment_id')))`；
  - 命中 → `summary['warnings'] = [warning]`；未命中/查询异常（catch + log）→ 不改 summary。
- 不改库存事务、任务事件、`equipment` 更新逻辑；不阻断确认。

### 4.3 设备 / 工单 / 报修详情（前端，见 §5）

- 设备详情：A1；工单详情：A3；报修详情：A4。仅展示，不提供任何写操作。

---

## 5. 前端（只读提示条）

### 5.1 组件

- 新增：`src/components/business/WarrantyHint/WarrantyHintBanner.vue`。
- Props：`objectType`（`'equipment' | 'work_order' | 'case'`）、`objectId`（Number/String，正整数）。
- 数据获取（`import { apiV2 } from '@/utils/httpClient'`，baseURL=`/api/v2`，见 `src/utils/api.js` L13-14）：
  - `equipment` → `apiV2.get('/equipment-warranty/coverage', { params: { equipment_id: objectId } })`
  - `work_order` → `apiV2.get(`/equipment-warranty/work-orders/${objectId}/hints`)`
  - `case` → `apiV2.get(`/equipment-warranty/cases/${objectId}/hint`)`
  - 响应取 `res.data`（`httpClient` 统一解包后的业务 data）；`onMounted` + `watch([() => props.objectType, () => props.objectId])` 重新拉取；旧请求返回时丢弃（对象/ID 已变则忽略）。
  - 失败静默：`catch` 后 `console.warn`，不渲染、不弹错、不阻断页面。

### 5.2 渲染规则

- `equipment`：`covered===true` → `AppAlert type="success"`，标题 `设备在保`，正文 `data.text`（类型中文/责任方/到期/覆盖已由服务 `format_warranty_hint` 统一生成；**前端不自行翻译 `warranty_type` 或拼文案**）。未覆盖/加载中 → 不渲染。
- `work_order`：`data.hints` 中 `covered===true` 的条目才显示；每条一行 `{equipment_no} {equipment_name}：{text}`（无编号时用 `设备 #{equipment_id}`）。全部未覆盖 → 不渲染。
- `case`：`applicable===true && covered===true` → 同设备样式（带 `equipment_no`/`equipment_name`）；否则不渲染。
- 纯只读：无按钮/无跳转/无编辑；不使用任何写接口；样式用一个根容器 + `AppAlert`（复用 `src/components/ui/AppAlert/AppAlert.vue`）。
- 组件入口守卫：`objectId` 为空/`'new'`/非正整数 → 不发请求、不渲染（YAML 仅在 `!isAddMode` 注入 section，双保险）。

### 5.3 挂载点（元数据声明驱动，禁止前端白名单）

1. **YAML 声明**（仅 3 个 BO 的 `ui_view_config.detail` 增加，不改任何字段/表/索引）：
   ```yaml
   detail:
     warranty_hint:
       enabled: true
       label: 在保信息
       icon: info        # 可选，缺省 info
   ```
   落点：`meta/schemas/equipment.yaml`（`detail` L1255）、`meta/schemas/case.yaml`（`detail` L972）、`meta/schemas/work_order.yaml`（`detail` L1595；facets 布局同样由 `detailConfig` 读取，无需新增 tab）。其余 BO 不声明 → 零影响。
2. **`detailSections.js` 通用分支**（新增在 `related_cases` 块 L428-452 之后，复用 `detailConfig` L103）：
   ```js
   const warrantyHint = detailConfig?.warranty_hint
   if (warrantyHint?.enabled && !isAddMode) {
     sections.push({
       key: 'warranty_hint',
       label: warrantyHint.label || '在保信息',
       icon: warrantyHint.icon || 'info',
       type: 'custom',
       panelType: 'warranty_hint',
       display: 'always'
     })
   }
   ```
   先例：`detail.approval_progress`/`detail.related_cases`（L406-452）与 `case_messages`/`kb_feedback`（L291-301）。
3. **`DetailPageContent.vue` section 槽渲染**（在 L61-93 的 `v-for="section in sections"` 分支链中新增，与 `CaseMessageTimeline`/`ArticleFeedbackPanel` L82-91 同构）：
   ```vue
   <WarrantyHintBanner
     v-else-if="section.key === 'warranty_hint'"
     :object-type="objectType"
     :object-id="objectId"
   />
   ```
   组件仅依赖当前 `objectType`/`objectId`；**前端不再维护 `['equipment','work_order','case']` 对象类型白名单**，是否出现由 YAML 声明决定；`DetailPage.vue` drawer（L11-32）与 `ObjectDetailPage.vue` standalone（L68-86）共用 `DetailPageContent`，一处生效。
4. 生成物：`ui_view_config` 不进 DDL 生成物，无需 `sync_schema --generate`；实现后跑 `schema_lint` + `sync_schema --check` 确认无新增漂移（他人并行 WIP 除外）。

### 5.4 验收交互

- 设备详情：有在保 → YAML 声明的「在保信息」只读区展示合同号/类型/责任方/到期/覆盖（复用 `data.text`）；无在保 → 不渲染该区内容、页面与原状一致。
- 工单详情：主设备或工单设备中任一在保 → 逐行提示；工单的 SLA 覆盖字段与成本区无变化。
- 报修详情：来源为设备且在保 → 提示；来源非设备 → 无提示、无报错。
- 打开/刷新不产生任何写请求（Network 仅 GET `/api/v2/equipment-warranty/...`）。

---

## 6. 测试矩阵

### 6.1 服务层（`meta/tests/service/equipment/test_equipment_warranty_service.py`，文件头 `# ALLOW_RAW_SQL`）

夹具：最小 SQLite 表 `warranty_contracts` / `warranty_coverages` / `equipment` / `parties`（含 `tenant_id`），`tenant_scope(1)` autouse；用例直接构造行。

| 编号 | 断言 |
|---|---|
| UT-01 | 同设备多条在保：`EXTENDED > SUPPLIER > MANUFACTURER > OTHER`；同类型取 `start_date` 晚者，再取 `id` 大者 |
| UT-02 | 日期含首尾：`start_date == on_date` 命中、`end_date == on_date` 命中；`on_date < start` / `> end` 不命中；`end_date NULL` 与空串=长期命中；带时间后缀 `YYYY-MM-DD 00:00:00` 按日判定；`on_date` 缺省=今天 |
| UT-03 | 状态：明细 `VOID` 不参与；合同头 `VOID` 使明细 `ACTIVE` 也失效；仅剩非 ACTIVE 时返回 `None` |
| UT-04 | 批量 `find_active_coverages`：每设备各自最优；未知设备为 `None`；空列表 `{}`；重复 id 去重 |
| UT-05 | 租户隔离：`tenant_id=2` 的合同/明细对租户 1 不可见（join 两侧都过滤）；`tenant_scope(2)` 可见 |
| UT-06 | 失败降级：删表/缺列时 `find_active_coverage` 返回 `None`、`find_active_coverages` 全 `None`、`summary` 零值，不抛异常 |
| UT-07 | `format_warranty_hint` / `build_warranty_warning`：类型标签来自 YAML 元数据（`warranty_type_label='延保'` 等；元数据未加载回退原码）、责任方名称或 `#id` 或省略、`长期有效`、`含备件/不含备件`、`含人工/不含人工` 组合；`coverage_view(s)` DTO 与 `hit`/`text` 一致 |
| UT-08 | `summary`：多合同同设备时 `active_equipment_count` 去重、`active_coverage_count` 计行；`expiring` 仅 `end_date` 非空且 `days_left∈[0,expiring_days]`（含 0 与边界）；`by_*` 排序与计数；`org_id` 过滤；`expiring_days` 越界抛 `ValueError` |
| UT-09 | 实体解析辅助：`equipment_exists`、`equipment_briefs`（缺设备略过）、`work_order_equipment_ids`（主设备优先 + 子表按 `is_primary/sequence/id` 去重；工单不存在 `None`）、`case_equipment_ref`（设备/非设备/非法 id/案例不存在） |

### 6.2 API 层（`meta/tests/api/test_equipment_warranty_api.py`，文件头 `# ALLOW_RAW_SQL`）

夹具：Flask test client + `init_equipment_warranty_ds(ds)` + 认证 monkeypatch（同 `test_equipment_runtime_api.py` L62-86）。

| 编号 | 断言 |
|---|---|
| UT-10 | A1：在保/无在保/设备不存在 404/缺参或非法 id 400/非法 `on_date` 400；响应含 `covered/hit/text` |
| UT-11 | A2：批量返回全部请求 id（按输入顺序去重）、超 200 个 400、空 400；未知设备 `covered=false` 而非 404 |
| UT-12 | A3：工单主设备 + `work_order_equipments` 合并去重、排序；无设备 `hints=[]`；工单不存在 404；权限 `work_order:read`（无权限 403） |
| UT-13 | A4：设备来源（字符串 id）命中/不命中；非设备来源 `applicable=false`；案例不存在 404；权限 `case:read` |
| UT-14 | A5：`summary` 输出与 UT-08 同口径；`org_id`/`expiring_days` 校验 400；权限 `equipment:read` |
| UT-15 | 只读不变量：依次调用 A1~A5 前后，`warranty_contracts`、`warranty_coverages`、`work_orders.coverage_id`、`work_order_cost_snapshot` 行数据逐字节一致 |

### 6.3 退役/作业提示（`meta/tests/service/asset/test_asset_warranty_retire_hint.py`）

| 编号 | 断言 |
|---|---|
| UT-16 | `retire_handler`：在保设备退役成功（状态 `RETIRED`），`data.warnings[0].code='EQUIPMENT_IN_WARRANTY'`、`message` 含合同号/到期日；未在保时返回结构与原有一致（无 `warnings` 键）；提示查询抛异常时退役仍成功 |
| UT-17 | `AssetTaskService.confirm`（`asset_action='retire'`）：正常完成与幂等回放两条返回都带 `warnings`（在保时）；非 retire 作业不带；查询异常不影响确认 |
| UT-18 | 只读边界：上述两路径前后 `work_orders.coverage_id`、`work_order_cost_snapshot`、`sla_coverages` 不变 |

### 6.4 回归与冒烟

- 回归（`python d:\filework\test.py --file ...`）：`meta/tests/service/asset/test_asset_lifecycle_service.py`、`test_asset_card_handlers.py`、`test_asset_master_guards.py`、`meta/tests/migrations/test_v627_asset_master_data.py`、`meta/tests/service/asset/test_asset_master_services.py`、`test_asset_master_seed.py`、`meta/tests/service/work_order/test_work_order_creation_all.py`、`test_work_order_coverage_p1c.py`、`meta/tests/service/case/test_case_kernel.py`、`meta/tests/test_layering_contract.py`、租户 raw-sql 门禁相关用例。
- 改造：`meta/tests/api/test_equipment_runtime_api.py` 等不涉及；既有 retire 用例因 fail-open 保持绿（断言结构兼容，见 §4.1）。
- 声明测试：`meta/tests/declaration/test_warranty_hint_declaration.py`（UT-19）——断言 `equipment`/`work_order`/`case` 的 `ui_view_config.detail.warranty_hint.enabled is True`、未声明该键的 BO 不受影响；并跑 `schema_lint` + `meta/tests/service/quality/test_quality_schema_contract.py` 同类声明门禁无新增失败。
- SM-01（人工/Playwright 验收）：v627 种子库中给 `EQ-*` 建保修合同+明细 → 设备详情「在保信息」区显示在保提示；新建/打开带该设备工单 → 工单详情显示提示；建 `case(source_object_type='equipment', source_object_id=<eq id>)` → 报修详情显示提示；执行 `equipment.retire` → 退役成功且回执含在保提示；`work_orders.coverage_id` 仍为空/原值。
- 前端门禁：`npm run type-check`；Playwright 冒烟三页面（有在保/无在保/非设备来源三种态）。

---

## 7. 文件清单

| # | 文件 | 动作 | 说明 |
|---:|---|---|---|
| 1 | `meta/services/equipment_warranty_service.py` | 新增 | 唯一判定/T5 概览/实体解析/措辞；只读 |
| 2 | `meta/api/equipment_warranty_api.py` | 新增 | A1~A5 蓝图 + DS 注入 |
| 3 | `meta/core/app_builder.py` | 修改 | import + `register_blueprint(equipment_warranty_bp)` |
| 4 | `meta/services/asset_lifecycle_actions.py` | 修改 | `retire_handler` 成功后追加非阻断 `warnings`/message |
| 5 | `meta/services/asset_task_service.py` | 修改 | retire 确认摘要追加 `warnings`（正常 + 幂等两路） |
| 6 | `meta/schemas/equipment.yaml`、`case.yaml`、`work_order.yaml` | 修改 | 仅 `ui_view_config.detail.warranty_hint: {enabled: true, label: 在保信息, icon: info}` 声明（无字段/表/索引变更） |
| 7 | `meta/core/models_ui_config.py` | 修改 | `UIDetailViewConfig` 增 `warranty_hint` 字段（实现补充：否则 `asdict` 不透传声明） |
| 8 | `meta/core/yaml_loader.py` | 修改 | `parse_ui_detail_view_config` 透传 `detail.warranty_hint`；YAML 对象缓存版本 v3→v4 且依赖戳纳入 `models_ui_config.py`（避免旧 pickle 缺属性） |
| 9 | `src/components/business/WarrantyHint/WarrantyHintBanner.vue` | 新增 | 只读提示区（三对象复用） |
| 10 | `src/components/business/DetailPage/detailSections.js` | 修改 | 新增 `detailConfig.warranty_hint` 通用声明分支（仿 L406-452） |
| 11 | `src/components/business/DetailPage/DetailPageContent.vue` | 修改 | section 槽分支 `section.key==='warranty_hint'` 渲染组件（仿 L82-91） |
| 12 | `meta/tests/service/equipment/test_equipment_warranty_service.py` | 新增 | UT-01~09 |
| 13 | `meta/tests/api/test_equipment_warranty_api.py` | 新增 | UT-10~15 |
| 14 | `meta/tests/service/asset/test_asset_warranty_retire_hint.py` | 新增 | UT-16~18 |
| 15 | `meta/tests/declaration/test_warranty_hint_declaration.py` | 新增 | UT-19（YAML 声明门禁） |
| 16 | `docs/specs/spec-equipment-warranty-in-coverage-2026-12-20.md` | 新增 | 本文 |

**不改动**：`meta/schemas/generated_schema*.sql` 等生成物（YAML 仅改 `ui_view_config`，不进 DDL）、`meta/migrations/**`、`meta/tests/layering_baseline.json`、`meta/scripts/init_menu_permissions.py`、权限/菜单表、`work_orders`/`sla_coverages`/`work_order_cost_snapshot` 写路径、`docs/specs/INDEX.md`（由库主维护）。

---

## 8. 验收记录（实现后填）

| 项 | 结果（2026-12-20 实现后回填） |
|---|---|
| 实现提交 | **已提交至 `main`**（PM 授权；仅选择性提交 P2-16 文件，未纳入共享工作区其他人的在途改动；未改 `docs/specs/INDEX.md`） |
| 迁移/生成物 | **无 DDL / 无迁移 / 无生成物变更**；仅 3 个 BO 的 `ui_view_config.detail.warranty_hint` 声明（不进 DDL）。`sync_schema --check --against snapshot` 无本任务新增漂移（既有 4 表缺失为他人 WIP：`doc_flow_rule`/`extension_package_installations`/`package_deployments`/`seed_deployments`）；`schema_lint` 仅既有 `absence_plan.eligibility_scope` 报错，本任务 YAML 无新增告警。另：为透传 `warranty_hint` 增 `UIDetailViewConfig` 字段并升级 YAML 缓存版本 v3→v4（见 §7 #7/#8），不涉及 DB/DDL |
| 测试执行 | 新增 4 文件 **29 passed**：服务 UT-01~09（12）、API UT-10~15 + 缺表降级（7）、退役提示 UT-16~18（8）、声明 UT-19（2）。§6.4 回归全绿：`test_asset_lifecycle_service.py` 36、`test_asset_card_handlers.py` 9、`test_asset_master_guards.py` 21、`test_v627_asset_master_data.py` 7、`test_asset_master_services.py` 8、`test_asset_master_seed.py` 3、`test_work_order_creation_all.py` 29、`test_work_order_coverage_p1c.py` 6、`test_case_kernel.py` 27、`test_quality_schema_contract.py` 6、`test_declaration_consumers.py` 3。既有门禁失败均与本轮无关：`test_layering_contract.py`（未登记的其他在途模块/域与 v627 schema 分配，新服务 `equipment_warranty_service` 未出现于违规列表）、`test_tenant_paths_all.py`（其他新增 API 的 raw-sql 基线，本轮新文件未列入新违规）、`test_ui_view_config_schema.py`（`decision_variant.yaml` 既有 `inputNumber`） |
| 前端门禁 | 仓库 `package.json` **无 `type-check` 脚本**；改用 `npx eslint` 校验 3 个改动文件：**0 errors**，仅既有 `detailSections.js` `getAssociationType` unused 告警。SM-01 三页面浏览器冒烟**未执行**（需启动服务的联调/人工或 Playwright 验收，留待合并前补） |
| 只读核对 | UT-15（A1~A5 前后快照）与 UT-18（两条退役路径前后快照）通过：`warranty_contracts`/`warranty_coverages`/`work_orders.coverage_id`/`work_order_cost_snapshot`/`sla_coverages` 行数据一致；实现代码无写路径、无 `transaction()`、无事件 outbox |
| 遗留 | 列表行标记（D8）、创建表单内联提示（D9）、SM-01 浏览器冒烟、P2-15/P2-17/P2-18/P2-19 仍按原 spec 轮流推进 |

---

## 9. 风险与边界确认（评审点）

1. **性能**：单/批查按设备 id 过滤 + 500 分批，索引 `ix_warranty_coverages_equipment`（v627）与 `ix_warranty_contracts_org` 命中；`summary` 以组织维度拉在保行后在 Python 聚合，数据量大时再下推 SQL 聚合（当前 P2 规模可接受，且无缓存保持单一事实）。
2. **PG 兼容**：不使用 `substr/date()` 等方言函数；日期比较在 Python；租户谓词与 `IN` 占位符由 `tenant_condition` / 参数化查询生成（SQLite/PG 均可用）。
3. **空/缺表**：未迁移库 fail-open，不阻断设备/工单/报修/退役；迁移后自动生效（无开关）。
4. **权限最小化**：提示只读且只暴露合同号/类型/责任方/起止/覆盖开关；复用既有读权限，不新增授权面。
5. **与 SLA 的边界**：提示文案固定用「设备仍在保」，不使用「保修覆盖」「SLA 覆盖」等易混淆词；SLA 仍走 `sla_coverages` / `work_orders.coverage_id`。
6. **数据权限边界**：提示接口只做租户隔离 + 功能权限（`equipment:read` / `work_order:read` / `case:read`），不套 BO 行级数据权限/org 范围（与 `equipment_runtime_api` 同边界）；返回仅含合同号/类型/责任方/起止/覆盖开关，敏感度低。若后续要求按 org 数据范围过滤，统一由平台数据权限层接入，不在本模块自建。
7. **元数据加载**：生产由启动期加载 YAML registry；单测夹具需显式加载 YAML（`register_from_directory(get_yaml_schema_dir())`）才断言中文类型标签，未加载时按 §2.1 回退原码。
8. **既有债务（不在本轮修）**：设备退役存在两条写路径（`AssetLifecycleService.retire` 与 `asset_task_service._apply_asset` 直接 UPDATE）；本方案只保证提示统一走 `build_warranty_warning`，写路径合并另立项。

---

## 10. 单一事实 / 元数据模型驱动审视（v1.1）

| 编号 | 视角 | 发现 | 处置 |
|---|---|---|---|
| SS-1 | 单一事实 | `format_warranty_hint` 硬编码中文类型标签，与 `warranty_contract.yaml` 的 `enum_values` 形成双份事实 | 改由 `enum_resolver.get_enum_map` 取标签并写入 `hit.contract.warranty_type_label`；元数据缺失回退原码；服务内不再复制中文标签（§2.1/§2.4/§2.5） |
| SS-2 | 单一事实 | `{covered, hit, text}` 若由 A1~A4 各自拼装，易出现提示文案/默认值漂移 | 服务新增唯一 DTO 出口 `coverage_view/coverage_views`，API 层只做参数校验与封装（§2.2/§3.1） |
| SS-3 | 单一事实 | SQL 手写表名/列名（`warranty_coverages`/`cover_parts`/`parties.name`）是 YAML 的第二副本 | 统一经 `MetadataResolver.table_name / get_column_name / get_display_field` 解析并保留回退（§2.1/§2.3） |
| SS-4 | 单一事实 | 单设备判定、批量、概览若各写谓词，可能出现「在保」两种口径 | 三者共用同一 `_active_rows/_matches/_rank` 内部函数；明确单设备取最优 1 条、概览按全部命中行计数（§2.3/§2.6） |
| SS-5 | 单一事实 | 前端若自行翻译类型或拼「在保」文案，与后端 `text` 双源 | 前端默认只渲染服务 `text`；类型标签仅来自 `warranty_type_label`（§5.2） |
| SS-6 | 单一事实 | 退役存在 `equipment.retire` 与 `asset_task_service._apply_asset` 两条写路径 | 提示均委托 `build_warranty_warning` 保持一致；写路径合并登记为既有债务（§4.1/§4.2/§9-8），不扩大本轮范围 |
| MD-1 | 元数据驱动 | 前端用 `['equipment','work_order','case']` 硬编码决定是否显示提示 | 改由 3 个 BO 的 `ui_view_config.detail.warranty_hint.enabled` 声明 + `detailSections.js` 通用分支 + `DetailPageContent` section 槽渲染，删除前端白名单（§5.3、D7） |
| MD-2 | 元数据驱动 | 提示区标题/图标/位置硬编码 | `label`/`icon`/`enabled` 由 YAML 声明，通用分支给缺省值（§5.3） |
| MD-3 | 元数据驱动 | 责任方/设备展示字段硬编码 | `party` 显示列走 `get_display_field` + `get_column_name` 回退（§2.1/§2.3） |
| MD-4 | 元数据驱动 | 可能为提示新造权限/菜单导致权限表与 YAML 双维护 | 复用既有 `equipment:read` / `work_order:read` / `case:read`，零权限/菜单/迁移改动（§3.1、D2） |
| MD-5 | 元数据驱动 | 需确认 `detail.warranty_hint` 不引起生成物漂移 | `ui_view_config` 不进 DDL 生成物；实现后跑 `schema_lint` + `sync_schema --check`（§5.3、§7） |

**审视后保留的取舍**：
1. 端点分发（`objectType → /equipment-warranty/...`）保留在组件内，属接口层常量而非业务元数据；出现/位置/标题由 YAML 决定。
2. 提示只做租户 + 功能权限（§9-6）；`summary` 的聚合口径固定在 spec，不做可配置开关（避免配置项膨胀）。
3. 批量接口先就绪、列表标记与创建表单内联提示仍按 D8/D9 延后。

---
