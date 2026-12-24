# -*- coding: utf-8 -*-
"""租户契约（P0：只定义分类，不改变任何运行时行为）

依据: docs/specs/spec-tenant-model-2026-11-17/spec.md §3.2 / §11.1
约定:
- tenant_id = 0 表示平台层（不可登录），业务租户从 1 开始；1 固定为 self 本企业。
- 三类集合互斥且覆盖 generated_schema.sql 全部表；新增表未分类时由
  meta/tests/test_tenant_classification.py 直接失败。
"""

from __future__ import annotations

import datetime as _dt
import importlib
from pathlib import Path
from typing import Any, Dict, Mapping, Optional, Tuple

from meta.core import tenancy_meta_model as model
from meta.core import yaml_compat as yaml
from meta.core.tenant_tables_generated import (
    SCHEMA_EXEMPT_TABLES,
    SCHEMA_PLATFORM_TABLES,
    SCHEMA_SHARED_TABLES,
    SCHEMA_TENANT_TABLES,
)

DEFAULT_ROOT = Path(__file__).resolve().parents[2]

PLATFORM_TENANT_ID = 0
DEFAULT_TENANT_ID = 1
TENANT_TYPES = ("platform", "self", "customer")

# 分类单一真源（spec-tenant-defense-hardening-2026-12-23 WP3）：
# 平台表 / 豁免表 / 共享表 / 租户表全部由 schema 声明 + tools/gen_tenant_tables.py 生成；
# tenancy.py 不再维护手写平行集合，也不再用「相减」掩盖冲突。

# 平台层：元数据定义、权限"定义"、菜单、枚举、全局标准字典、测试残留表。不含业务数据。
PLATFORM_TABLES = frozenset(SCHEMA_PLATFORM_TABLES)

# 豁免表：沿用旧 tenant_id 语义（0=平台共享定义 / N=租户私有）或按 org 隔离的表。
EXEMPT_TABLES = frozenset(SCHEMA_EXEMPT_TABLES)

# 平台运维总览视图：跨租户审计检索，仅管理员入口，不做租户行级过滤。
# 与 EXEMPT_TABLES 分开，避免稀释「属性表豁免」的语义。
PLATFORM_VIEWS = frozenset({"v_audit_all"})

# 其余全部业务/身份/平台能力运行表：P1 迁移统一加 tenant_id 并回填 1。
LEGACY_TENANT_TABLES = frozenset({
    "_sequences",
    "access_audit_logs",
    "addresses",
    "adjustments",
    "allocation_results",
    "allocation_rules",
    "annotations",
    "app_deployments",
    "approval_policies",
    "approval_policy_conditions",
    "approval_policy_steps",
    "attachment_extraction_fields",
    "attachment_extractions",
    "attachment_links",
    "attachments",
    "audit_logs",
    "batch_selection_policies",
    "batches",
    "calc_details",
    "calc_procedure_steps",
    "calc_procedures",
    "calc_results",
    "calendar_days",
    "calendar_shifts",
    "calendars",
    "case_actions",
    "case_lines",
    "case_links",
    "case_types",
    "cases",
    "change_events",
    "change_request_lines",
    "change_requests",
    "change_subscriptions",
    "config_rule_terms",
    "config_rules",
    "configuration_components",
    "configuration_values",
    "configurations",
    "control_parameter_defs",
    "control_parameter_values",
    "cumulative_usages",
    "currencies",
    "currency_rates",
    "customer_accounts",
    "customer_invoice_lines",
    "customer_invoice_schedules",
    "customer_invoices",
    "customer_sales_orgs",
    "customer_salesperson_assignments",
    "data_permissions",
    "deliveries",
    "delivery_lines",
    "demand_allocations",
    "demand_trace_links",
    "divisions",
    "doc_flow_edges",
    "document_hu_links",
    "document_serial_links",
    "employee_data_scopes",
    "employee_shift_assignments",
    "employees",
    "engineering_change_lines",
    "engineering_changes",
    "exclusion_groups",
    "external_rate_sources",
    "factor_catalogs",
    "filter_variants",
    "fulfillment_orders",
    "fulfillment_routing_rules",
    "group_data_permissions",
    "handling_unit_items",
    "handling_units",
    "holds",
    "hu_transactions",
    "import_staging_rows",
    "integration_connection",
    "inventory_adjustment_lines",
    "inventory_adjustments",
    "inventory_balances",
    "inventory_count_lines",
    "inventory_counts",
    "inventory_reservations",
    "inventory_transactions",
    "item_groups",
    "item_structure_attributes",
    "item_structure_lines",
    "item_structures",
    "item_uom_conversions",
    "item_xrefs",
    "items",
    "line_type_assignments",
    "locations",
    "lookup_sequences",
    "message_occurrences",
    "migration_profiles",
    "notification_deliveries",
    "number_sequences",
    "operation_resource_requirements",
    "org_data_permissions",
    "org_members",
    "org_permission_sets",
    "orgs",
    "parties",
    "party_addresses",
    "party_groups",
    "party_relations",
    "party_tax_registrations",
    "payment_allocations",
    "payment_term_lines",
    "payment_terms",
    "person_profiles",
    "pricing_determinations",
    "pricing_periods",
    "print_bindings",
    "print_runs",
    "print_templates",
    "process_instructions",
    "production_versions",
    "products",
    "project_structure_baselines",
    "project_task_dependencies",
    "project_tasks",
    "projects",
    "purchase_contract_lines",
    "purchase_contract_schedules",
    "purchase_contracts",
    "purchase_order_lines",
    "purchase_order_schedules",
    "purchase_orders",
    "rate_records",
    "rate_tables",
    "rate_types",
    "receipt_lines",
    "receipts",
    "requisition_lines",
    "requisitions",
    "resource_assignments",
    "resource_availabilities",
    "resource_capabilities",
    "resource_capacities",
    "resource_group_members",
    "resource_groups",
    "resource_rates",
    "resource_territory_assignments",
    "resources",
    "sales_contract_lines",
    "sales_contract_schedules",
    "sales_contracts",
    "sales_order_lines",
    "sales_order_schedules",
    "sales_orders",
    "sales_quotation_conversions",
    "sales_quotation_lines",
    "sales_quotations",
    "salesperson_territory_assignments",
    "salespersons",
    "serial_numbers",
    "serial_transactions",
    "service_catalog_items",
    "service_events",
    "service_request_lines",
    "service_requests",
    "shifts",
    "shipment_lines",
    "shipments",
    "skills",
    "sla_coverage_rules",
    "sla_coverages",
    "sla_milestones",
    "sourcing_mode_policies",
    "sourcing_rule_assignments",
    "sourcing_rule_lines",
    "sourcing_rules",
    "task_events",
    "task_runs",
    "task_templates",
    "task_worklogs",
    "tasks",
    "tax_classifications",
    "tax_codes",
    "tax_rates",
    "territories",
    "territory_account_assignments",
    "time_entries",
    "transfer_order_lines",
    "transfer_orders",
    "transfer_shipment_lines",
    "transfer_shipments",
    "uom_conversions",
    "uom_groups",
    "uoms",
    "usage_groups",
    "user_permission_sets",
    "users",
    "vendor_accounts",
    "vendor_invoice_lines",
    "vendor_invoice_schedules",
    "vendor_invoices",
    "work_definition_operation_outputs",
    "work_definition_operations",
    "work_definition_sequences",
    "work_definitions",
    "work_order_components",
    "work_order_operations",
    "work_orders",
    "workflow_runs",
    "workflows",
})

# 租户域 = 历史遗留租户表 ∪ schema 租户表（生成器已保证与 platform/exempt/shared 互斥）。
TENANT_SCOPED_TABLES = LEGACY_TENANT_TABLES | SCHEMA_TENANT_TABLES

ALL_TABLES = (
    PLATFORM_TABLES | EXEMPT_TABLES | PLATFORM_VIEWS
    | SCHEMA_SHARED_TABLES | TENANT_SCOPED_TABLES
)

#: classify_table() 四态
CLASSIFICATION_STATES = ("tenant", "platform", "exempt", "unknown")


class TenancyPolicyError(ValueError):
    """租户分类策略/例外注册表缺失、版本不受支持或结构非法（fail-closed）。"""


# ── 策略加载（版本/规则唯一真源 = tenancy_policy.yaml）──────────────────────

_POLICY_CACHE: Dict[str, Tuple[Any, Dict[str, Any]]] = {}


def policy_path(root: Optional[Path] = None) -> Path:
    base = Path(root) if root is not None else DEFAULT_ROOT
    candidate = base / model.POLICY_PATH
    if candidate.is_file():
        return candidate
    return DEFAULT_ROOT / model.POLICY_PATH


def validate_tenancy_policy(payload: Any, source: str = '') -> Dict[str, Any]:
    """校验分类策略结构与版本（fail-closed）。"""
    where = source or model.POLICY_PATH
    if not isinstance(payload, Mapping):
        raise TenancyPolicyError('租户分类策略必须是映射: {0}'.format(where))
    version = payload.get('version')
    if version not in model.SUPPORTED_POLICY_VERSIONS:
        raise TenancyPolicyError(
            '租户分类策略版本不受支持: {0!r}（支持 {1}；{2}）'.format(
                version, sorted(model.SUPPORTED_POLICY_VERSIONS), where))
    states = payload.get('states')
    if not isinstance(states, list) or not states or len(set(states)) != len(states):
        raise TenancyPolicyError('租户分类策略 states 必须是非空且唯一的列表: {0}'.format(where))
    if payload.get('default_for_missing') not in states:
        raise TenancyPolicyError(
            '租户分类策略 default_for_missing 不在 states 内: {0}'.format(where))
    require_reason = payload.get('require_reason') or []
    if not isinstance(require_reason, list) or not set(require_reason) <= set(states):
        raise TenancyPolicyError(
            '租户分类策略 require_reason 必须是 states 子集: {0}'.format(where))
    registry = payload.get('registry') or {}
    sets = registry.get('sets') or {}
    if not isinstance(sets, Mapping) or set(sets) != set(states):
        raise TenancyPolicyError(
            '租户分类策略 registry.sets 必须与 states 一一对应: {0}'.format(where))
    if not str(registry.get('generated_file') or '').strip():
        raise TenancyPolicyError(
            '租户分类策略缺少 registry.generated_file: {0}'.format(where))
    rules = payload.get('object_kind_rules') or {}
    if not isinstance(rules, Mapping) or not rules:
        raise TenancyPolicyError(
            '租户分类策略缺少 object_kind_rules: {0}'.format(where))
    fallback = payload.get('category_fallback') or {}
    if not isinstance(fallback, Mapping) or fallback.get('business_state') not in states \
            or fallback.get('default_state') not in states:
        raise TenancyPolicyError(
            '租户分类策略 category_fallback 状态不在 states 内: {0}'.format(where))
    return dict(payload)


def load_tenancy_policy(root: Optional[Path] = None) -> Dict[str, Any]:
    """加载并校验租户分类策略（按文件签名缓存）。"""
    path = policy_path(root)
    try:
        stat = path.stat()
        sig = (str(path), stat.st_mtime_ns, stat.st_size)
    except OSError as exc:
        raise TenancyPolicyError('租户分类策略不可读 {0}: {1}'.format(path, exc))
    cached = _POLICY_CACHE.get('default')
    if cached is not None and cached[0] == sig:
        return cached[1]
    try:
        payload = yaml.safe_load(path.read_text(encoding='utf-8'))
    except Exception as exc:  # noqa: BLE001
        raise TenancyPolicyError('租户分类策略 YAML 解析失败 {0}: {1}'.format(path, exc))
    validated = validate_tenancy_policy(payload, str(path))
    _POLICY_CACHE['default'] = (sig, validated)
    return validated


_REGISTRY_MODULES: Dict[str, Any] = {}


def _registry_module(policy: Mapping[str, Any]) -> Any:
    rel = str((policy.get('registry') or {}).get('generated_file') or '').strip()
    mod_name = rel.replace('\\', '/').split('/')
    if mod_name and mod_name[-1].endswith('.py'):
        mod_name[-1] = mod_name[-1][:-3]
    name = '.'.join(mod_name)
    module = _REGISTRY_MODULES.get(name)
    if module is None:
        module = importlib.import_module(name)
        _REGISTRY_MODULES[name] = module
    return module


def registry_tenancy(table: str) -> Optional[str]:
    """按策略声明的注册表集合查询表所属原始状态（保留 shared）；未登记返回 None。"""
    if not table:
        return None
    name = str(table).strip()
    if not name:
        return None
    policy = load_tenancy_policy()
    module = _registry_module(policy)
    for state in policy['states']:
        attr_name = (policy['registry']['sets'] or {}).get(state)
        if attr_name and name in (getattr(module, attr_name, None) or ()):
            return state
    return None


def _obj_field(meta_object: Any, key: str, default: Any = None) -> Any:
    if isinstance(meta_object, Mapping):
        return meta_object.get(key, default)
    value = getattr(meta_object, key, default)
    return getattr(value, 'value', value) if hasattr(value, 'value') else value


def _semantics_category(meta_object: Any) -> str:
    if isinstance(meta_object, Mapping):
        semantics = meta_object.get('semantics')
    else:
        semantics = getattr(meta_object, 'semantics', None)
    category = _obj_field(semantics, 'category', '') if semantics is not None else ''
    return str(category or '')


def resolve_object_tenancy(meta_object: Any) -> str:
    """唯一 tenancy 解释器：返回四态 ``tenant/platform/exempt/shared``（保留 shared）。

    优先级来自 policy.precedence：显式声明 > 生成注册表集合 > 类别兜底。
    非法显式值 fail-closed（抛 TenancyPolicyError）。
    """
    policy = load_tenancy_policy()
    states = list(policy['states'])
    explicit = str(_obj_field(meta_object, 'tenancy', '') or '').strip().lower()
    if explicit:
        if explicit not in states:
            raise TenancyPolicyError(
                '非法 tenancy 值 {0!r}（允许 {1}）'.format(explicit, '/'.join(states)))
        return explicit
    table = str(_obj_field(meta_object, 'table_name', '') or '')
    state = registry_tenancy(table)
    if state is not None:
        return state
    category = _semantics_category(meta_object)
    fallback = policy.get('category_fallback') or {}
    prefix = str(fallback.get('business_prefix') or 'business')
    if category.startswith(prefix):
        return str(fallback.get('business_state') or policy['default_for_missing'])
    return str(fallback.get('default_state') or policy['default_for_missing'])


def is_view_object(meta_object: Any) -> bool:
    """是否视图对象（兼容 MetaObject.is_view 与 schema 文档 object_type=view）。"""
    if _obj_field(meta_object, 'is_view', False):
        return True
    object_type = str(_obj_field(meta_object, 'object_type', '') or '').strip().lower()
    return object_type == 'view'


def derive_object_kind(meta_object: Any) -> str:
    """由 persistent/is_view 派生元模型对象种类：meta_config / view_alias / bo_table。

    规则来自 policy.object_kind_rules（不新增重复 object_kind 字段，不按 category 推断）。
    """
    policy = load_tenancy_policy()
    persistent_raw = _obj_field(meta_object, 'persistent', None)
    effective_persistent = True if persistent_raw is None else bool(persistent_raw)
    is_view = is_view_object(meta_object)
    for kind, rule in (policy.get('object_kind_rules') or {}).items():
        rule = rule or {}
        if 'persistent' in rule and bool(rule['persistent']) != effective_persistent:
            continue
        if 'is_view' in rule and bool(rule['is_view']) != is_view:
            continue
        return str(kind)
    return 'bo_table'


def _parse_expiry(value: Any) -> Optional[_dt.date]:
    if isinstance(value, _dt.datetime):
        return value.date()
    if isinstance(value, _dt.date):
        return value
    text = str(value or '').strip()
    if not text:
        return None
    try:
        return _dt.date.fromisoformat(text)
    except ValueError:
        return None


def load_legacy_exceptions(root: Optional[Path] = None, *,
                           today: Optional[_dt.date] = None
                           ) -> Tuple[Dict[str, Dict[str, Any]], list]:
    """加载并校验 legacy 无 schema 租户表例外注册表；返回 (映射, 问题列表)。"""
    base = Path(root) if root is not None else DEFAULT_ROOT
    policy = load_tenancy_policy(base)
    rel = str(policy.get('legacy_exceptions_file') or '').strip()
    issues: list = []
    if not rel:
        return {}, issues
    path = base / rel
    if not path.is_file():
        issues.append('legacy 例外注册表不存在: {0}'.format(path))
        return {}, issues
    try:
        payload = yaml.safe_load(path.read_text(encoding='utf-8'))
    except Exception as exc:  # noqa: BLE001
        issues.append('legacy 例外注册表解析失败 {0}: {1}'.format(path, exc))
        return {}, issues
    if not isinstance(payload, Mapping):
        issues.append('legacy 例外注册表必须是映射: {0}'.format(path))
        return {}, issues
    if payload.get('version') not in model.SUPPORTED_POLICY_VERSIONS:
        issues.append('legacy 例外注册表版本不受支持: {0!r}'.format(payload.get('version')))
    entries = payload.get('legacy_without_schema') or []
    if not isinstance(entries, list):
        issues.append('legacy_without_schema 必须是列表')
        entries = []
    check_day = today or _dt.date.today()
    mapping: Dict[str, Dict[str, Any]] = {}
    for idx, entry in enumerate(entries):
        if not isinstance(entry, Mapping):
            issues.append('legacy_without_schema[{0}] 必须是映射'.format(idx))
            continue
        table = str(entry.get('table') or '').strip()
        if not table:
            issues.append('legacy_without_schema[{0}] 缺少 table'.format(idx))
            continue
        if table in mapping:
            issues.append('legacy_without_schema 重复 table: {0}'.format(table))
            continue
        for key in ('reason', 'owner', 'expires_on'):
            if not str(entry.get(key) or '').strip():
                issues.append('legacy 例外 {0} 缺少 {1}'.format(table, key))
        expiry = _parse_expiry(entry.get('expires_on'))
        if expiry is None:
            issues.append('legacy 例外 {0} expires_on 非法: {1!r}'.format(
                table, entry.get('expires_on')))
        elif expiry < check_day:
            issues.append('legacy 例外 {0} 已过期（{1}）'.format(table, expiry))
        mapping[table] = dict(entry)
    return mapping, issues


def classify_table(table: str) -> str:
    """表租户分类四态：``tenant`` / ``platform`` / ``exempt`` / ``unknown``。

    shared 在展示/运行期隔离判定中折叠到 policy.display_buckets（与 platform 同桶），
    原始 shared 语义由 ``resolve_object_tenancy`` / ``registry_tenancy`` 保留。
    unknown 表示既不在 schema 生成清单也不在遗留清单：运行期调用方按 fail-closed
    处理（``is_tenant_scoped`` 返回 True；严格 guard 直接抛错），不再默认放过。
    """
    if not table:
        return "unknown"
    name = str(table).strip()
    if not name:
        return "unknown"
    if name in PLATFORM_VIEWS:
        return "platform"
    state = registry_tenancy(name)
    if state is not None:
        buckets = load_tenancy_policy().get('display_buckets') or {}
        return str(buckets.get(state, state))
    if name in LEGACY_TENANT_TABLES:
        return "tenant"
    return "unknown"


def is_tenant_scoped(table: str) -> bool:
    """该表是否参与行级租户隔离（**反向默认**：未知表按租户表 fail-closed）。

    平台层、EXEMPT 表与 schema 声明 ``tenancy: shared`` 的表返回 False；其余
    （tenant + unknown）返回 True，由调用方再用 ``has_tenant_column`` 探针确认列。
    """
    if not table:
        return False
    return classify_table(table) in ("tenant", "unknown")


# ── 证据 token 评估器（审视/门禁投影只读）──────────────────────────────────

def _result(status: str, detail: str) -> Dict[str, Any]:
    return {'status': status, 'detail': detail}


def _eval_tenancy_declared(ctx: Mapping[str, Any]) -> Dict[str, Any]:
    doc = ctx.get('doc')
    explicit = str(_obj_field(doc, 'tenancy', '') or '').strip().lower()
    if not explicit:
        return _result('pass', 'tenancy 未显式声明，按 policy 缺省/注册表解析')
    if explicit not in load_tenancy_policy()['states']:
        return _result('gap', '非法 tenancy 声明: {0!r}'.format(explicit))
    return _result('pass', 'tenancy={0}'.format(explicit))


def _eval_reason_present(ctx: Mapping[str, Any]) -> Dict[str, Any]:
    doc = ctx.get('doc')
    resolved = str(ctx.get('resolved') or resolve_object_tenancy(doc))
    if resolved in (load_tenancy_policy().get('require_reason') or []):
        reason = str(_obj_field(doc, 'tenancy_reason', '') or '').strip()
        if not reason:
            return _result('gap', 'tenancy={0} 缺少 tenancy_reason'.format(resolved))
    return _result('pass', 'tenancy_reason 满足 policy.require_reason')


def _eval_registry_parity(ctx: Mapping[str, Any]) -> Dict[str, Any]:
    doc = ctx.get('doc')
    table = str(_obj_field(doc, 'table_name', '') or '')
    if not table:
        return _result('not_applicable', '无 table_name（元配置/视图配置）')
    explicit = str(_obj_field(doc, 'tenancy', '') or '').strip().lower()
    registered = registry_tenancy(table)
    if explicit and registered and explicit != registered:
        return _result('gap', '显式 tenancy={0} 与注册表 {1}={2} 漂移'.format(
            explicit, table, registered))
    resolved = resolve_object_tenancy(doc)
    if registered and resolved != registered:
        return _result('gap', '解析 tenancy={0} 与注册表 {1}={2} 漂移'.format(
            resolved, table, registered))
    return _result('pass', 'tenancy 解析与注册表一致（{0}）'.format(
        registered or resolved))


def _eval_object_kind(ctx: Mapping[str, Any]) -> Dict[str, Any]:
    return _result('pass', 'object_kind={0}'.format(derive_object_kind(ctx.get('doc'))))


def _eval_ddl_scope(ctx: Mapping[str, Any]) -> Dict[str, Any]:
    doc = ctx.get('doc')
    resolved = str(ctx.get('resolved') or resolve_object_tenancy(doc))
    table = str(_obj_field(doc, 'table_name', '') or '')
    scoped = is_tenant_scoped(table) if table else resolved == 'tenant'
    return _result('pass', 'tenancy={0}; tenant_scoped={1}'.format(resolved, scoped))


_TOKEN_EVALUATORS = {
    'tenancy.declared': _eval_tenancy_declared,
    'tenancy.reason_present': _eval_reason_present,
    'tenancy.registry_parity': _eval_registry_parity,
    'tenancy.object_kind': _eval_object_kind,
    'tenancy.ddl_scope': _eval_ddl_scope,
}

model.register_token_evaluators(_TOKEN_EVALUATORS)


def resolve_tenant_db(tenant_id: int) -> str:
    """租户库文件解析（P0 恒返回主库，为 Silo 部署预留）。

    本期 Pool 模式：所有租户共用主库，由查询层强制 tenant_id 谓词。
    """
    if tenant_id is None:
        raise ValueError("tenant_id 不能为空")
    from meta.core.sql_config import DatabaseConfig

    return DatabaseConfig.from_env().db_path or "meta/architecture.db"
