# -*- coding: utf-8 -*-
"""供应商资质校验门禁服务（P2-2 / T-Q7a）。

依据: docs/specs/spec-quality-master-data-2026-12-20.md §11.1 / §11.6

唯一入口（禁止守卫 / 服务 / API 各自解析映射或各写判定）:
  · should_check()                       开关 + 校验时点（approve|receipt|both）
  · resolve_qualification_scope()        scope_map 唯一消费点（SS-Q16）
  · evaluate_supplier_qualification()    实时查询判定，不缓存、不回写投影（SS-Q17）
  · validate_supplier_qualification()    失败即抛 QualityError（审批 / BO 守卫共用）
  · has_override_permission()            例外放行权限判定（quality_plan:override_supplier_qualification）

口径:
  · 资质真源 = 供应商域投影 supplier_qualification（质量域只读）；
  · valid_from 左闭、valid_to 右开；allow_open_valid_to=false 时 valid_to IS NULL 记失败；
  · 条件合格（conditionally_qualified）默认放行但必须审计留痕（条件/复评日/作用域/映射版本）；
  · 参数默认值唯一真源 = control_parameter_defs（服务只读注册表，_FALLBACK_DEFS 仅精简夹具兜底）；
  · 不改 resolve_inspection_required 的「是否建检」语义，资质门禁只作用于需建检的批准/收货。
"""
from __future__ import annotations

import json
import logging
from datetime import date, datetime
from typing import Any, Mapping, Optional, Sequence

from meta.core.parameter_reader import parameter_data_source, read_parameter
from meta.services.quality_decision import QualityError

logger = logging.getLogger(__name__)

PARAM_REQUIRE = 'quality.inspection.require_supplier_qualification'
PARAM_SCOPE_MAP = 'quality.qualification.scope_map'
PARAM_CHECK_AT = 'quality.inspection.qualification_check_at'
PARAM_BLOCK_MODE = 'quality.inspection.qualification_block_mode'

OVERRIDE_PERMISSION = 'quality_plan:override_supplier_qualification'

CODE_NOT_QUALIFIED = 'QUALITY_SUPPLIER_NOT_QUALIFIED'
CODE_EXPIRED = 'QUALITY_SUPPLIER_QUALIFICATION_EXPIRED'
CODE_MAPPING_MISSING = 'QUALITY_SUPPLIER_MAPPING_MISSING'
CODE_BLOCKED = 'QUALITY_SUPPLIER_QUALIFICATION_BLOCKED'
CODE_OVERRIDE_FORBIDDEN = 'QUALITY_SUPPLIER_QUALIFICATION_OVERRIDE_FORBIDDEN'
CODE_OVERRIDE_REASON_REQUIRED = (
    'QUALITY_SUPPLIER_QUALIFICATION_OVERRIDE_REASON_REQUIRED')

_CHECK_AT_VALUES = ('approve', 'receipt', 'both')
_BLOCK_MODES = ('block', 'warn')
_TERMINAL_STATUSES = ('expired', 'revoked', 'superseded')
_PURCHASE_ORG_TYPES = ('company', 'division')

#: 仅精简夹具（缺 control_parameter_defs 表）兜底；真实库一律读注册表。
_FALLBACK_DEFS = {
    PARAM_REQUIRE: 'false',
    PARAM_SCOPE_MAP: '{}',
    PARAM_CHECK_AT: 'approve',
    PARAM_BLOCK_MODE: 'block',
}


# ──────────────────────────────────────────────────────────────
# 基础读取
# ──────────────────────────────────────────────────────────────

def _present(value: Any) -> bool:
    return value not in (None, '')


def _as_bool(value: Any, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    text = str(value).strip().lower()
    if text in ('1', 'true', 'yes', 'on', 'y'):
        return True
    if text in ('0', 'false', 'no', 'off', 'n', ''):
        return False
    return default


def _cell(row: Any, key: str, index: int) -> Any:
    if row is None:
        return None
    if hasattr(row, 'keys'):
        try:
            return row[key]
        except Exception:  # noqa: BLE001 - sqlite3.Row 缺键
            return None
    try:
        return row[index]
    except Exception:  # noqa: BLE001
        return None


def _fetch_all(conn: Any, sql: str, params: Sequence[Any] = ()) -> list:
    if conn is None:
        return []
    query = getattr(conn, 'query', None)
    if callable(query):
        try:
            return list(query(sql, list(params)) or [])
        except TypeError:
            return list(query(sql, tuple(params)) or [])
    cur = conn.execute(sql, tuple(params)) if params else conn.execute(sql)
    return list(cur.fetchall() or [])


def _registry_default(conn: Any, code: str) -> str:
    rows = []
    try:
        rows = _fetch_all(
            conn,
            "SELECT default_value FROM control_parameter_defs "
            "WHERE code=? AND status='active'", (code,))
    except Exception as exc:  # noqa: BLE001 - 精简夹具缺表
        logger.debug('[qualification] 参数定义不可读 %s: %s', code, exc)
    if rows:
        value = _cell(rows[0], 'default_value', 0)
        if _present(value):
            return str(value).strip()
    return str(_FALLBACK_DEFS.get(code, ''))


def _param(conn: Any, code: str, org_id: Any = None) -> str:
    default = _registry_default(conn, code)
    try:
        raw = read_parameter(
            parameter_data_source(conn), code, default,
            org_id=org_id, empty_as_default=True)
    except Exception as exc:  # noqa: BLE001 - 参数不可读不打断业务
        logger.debug('[qualification] 参数 %s 读取失败，回落默认 %r: %s',
                     code, default, exc)
        raw = default
    value = default if raw is None or (isinstance(raw, str) and not raw.strip()) else raw
    return str(value).strip()


def is_qualification_required(conn: Any, org_id: Any = None) -> bool:
    return _as_bool(_param(conn, PARAM_REQUIRE, org_id), False)


def should_check(conn: Any, org_id: Any, phase: str) -> bool:
    """开关开启且校验时点覆盖当前阶段（approve / receipt）时才执行。"""
    if phase not in ('approve', 'receipt'):
        return False
    if not is_qualification_required(conn, org_id):
        return False
    check_at = _param(conn, PARAM_CHECK_AT, org_id).lower()
    if check_at not in _CHECK_AT_VALUES:
        logger.warning('[qualification] 非法 qualification_check_at=%r，回落 approve',
                       check_at)
        check_at = 'approve'
    return check_at == 'both' or check_at == phase


def block_mode(conn: Any, org_id: Any = None) -> str:
    mode = _param(conn, PARAM_BLOCK_MODE, org_id).lower()
    if mode not in _BLOCK_MODES:
        logger.warning('[qualification] 非法 qualification_block_mode=%r，回落 block',
                       mode)
        return 'block'
    return mode


def _normalize_day(at_date: Any) -> str:
    if at_date in (None, ''):
        return date.today().isoformat()
    if isinstance(at_date, datetime):
        return at_date.date().isoformat()
    if isinstance(at_date, date):
        return at_date.isoformat()
    return str(at_date).strip()[:10]


def has_override_permission(user: Optional[Mapping] = None) -> bool:
    """例外放行权限判定（显式 user 或当前请求/线程用户上下文）。"""
    from meta.core.permission_gate import evaluate_code
    from meta.core.user_context import current_user

    info = dict(user) if isinstance(user, Mapping) else current_user()
    return bool(evaluate_code(info or {}, OVERRIDE_PERMISSION))


# ──────────────────────────────────────────────────────────────
# 范围解析（scope_map 唯一消费点）
# ──────────────────────────────────────────────────────────────

def _mapping_error(message: str, field: str = 'supplier_id') -> QualityError:
    return QualityError(CODE_MAPPING_MISSING, message, field)


def _load_scope_map(conn: Any, org_id: Any) -> dict:
    raw = _param(conn, PARAM_SCOPE_MAP, org_id)
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except (ValueError, TypeError) as exc:
        raise _mapping_error(
            '供应商资质作用域映射 quality.qualification.scope_map 不是合法 JSON: %s'
            % exc, 'supplier_id')
    if not isinstance(data, dict):
        raise _mapping_error(
            'quality.qualification.scope_map 必须为 JSON 对象', 'supplier_id')
    return data


def validate_scope_map_config(
    conn: Any, *, org_id: Any = None,
    sample_plan: Optional[Mapping] = None,
) -> dict:
    """scope_map 运维就绪校验唯一入口（缺映射/多映射/默认范围不明确 → issues）。"""
    issues = []

    def add(field: str, message: str, fix_hint: str, code: str = CODE_MAPPING_MISSING):
        issues.append({
            'code': code, 'field': field, 'message': message,
            'fix_hint': fix_hint,
        })

    raw = _param(conn, PARAM_SCOPE_MAP, org_id)
    try:
        data = json.loads(raw) if raw else {}
    except (ValueError, TypeError) as exc:
        add('scope_map', 'scope_map 不是合法 JSON: %s' % exc,
            '在参数质量域配置中写入合法 JSON 对象：'
            '{"version":"v1","groups":{...},"orgs":{...},"sites":{...}}')
        return {'ok': False, 'version': '', 'issues': issues,
                'mapping_counts': {'groups': 0, 'orgs': 0, 'sites': 0}}
    if not isinstance(data, dict):
        add('scope_map', 'scope_map 必须为 JSON 对象',
            '改为 JSON 对象（version/groups/orgs/sites）')
        return {'ok': False, 'version': '', 'issues': issues,
                'mapping_counts': {'groups': 0, 'orgs': 0, 'sites': 0}}
    version = str(data.get('version') or '').strip()
    if not version:
        add('version', 'scope_map 缺少 version（默认范围/版本不可判定）',
            '补充顶层 version（如 "v1"），并在变更映射时递增版本')
    counts = {}
    for section in ('groups', 'orgs', 'sites'):
        mapping = data.get(section)
        if mapping in (None, {}):
            counts[section] = 0
            if section == 'groups':
                add(section, 'scope_map 缺少 groups 映射（物料组→资质类别）',
                    '在 quality.qualification.scope_map.groups 配置 '
                    '{"<item_category_id>": <qualification_category_id>}')
            continue
        if not isinstance(mapping, dict):
            counts[section] = 0
            add(section, 'scope_map.%s 必须为对象' % section,
                '改为 {源ID: 目标ID} 的 JSON 对象')
            continue
        good = 0
        for key, value in mapping.items():
            if not str(key).strip() or value in (None, ''):
                add(section, 'scope_map.%s 存在空映射: %r→%r' % (section, key, value),
                    '补齐源/目标 ID 或移除该空映射')
                continue
            good += 1
        counts[section] = good
        if good == 0:
            add(section, 'scope_map.%s 无有效映射' % section,
                '至少配置一条非空映射')
    # 默认范围不明确：orgs 行既未显式映射、又非 company/division 类型
    try:
        org_rows = _fetch_all(conn, 'SELECT id, org_type FROM orgs')
    except Exception:  # noqa: BLE001 - 精简夹具缺表时仅显式映射校验
        org_rows = []
    orgs_map = data.get('orgs') if isinstance(data.get('orgs'), dict) else {}
    for row in org_rows or ():
        oid = _cell(row, 'id', 0)
        otype = str(_cell(row, 'org_type', 1) or '')
        if oid is None:
            continue
        if str(oid) not in orgs_map and otype not in _PURCHASE_ORG_TYPES:
            add('orgs', '库存组织 %r（type=%s）缺采购组织映射且无法按默认范围推断'
                % (oid, otype or 'unknown'),
                '在 scope_map.orgs 显式配置 %r 的采购组织映射，或确认其为 '
                'company/division 类型' % str(oid))
    # 多映射/歧义：同一供应商存在多条 vendor 往来关系
    try:
        dup_rows = _fetch_all(
            conn,
            "SELECT party_id, COUNT(*) AS cnt FROM ("
            "SELECT party1_id AS party_id FROM party_relations WHERE role='vendor' "
            'UNION ALL SELECT party2_id AS party_id FROM party_relations '
            "WHERE role='vendor') GROUP BY party_id HAVING COUNT(*) > 1")
    except Exception:  # noqa: BLE001 - 精简夹具缺表
        dup_rows = []
    ambiguous = []
    for row in dup_rows or ():
        pid = _cell(row, 'party_id', 0)
        cnt = _cell(row, 'cnt', 1)
        if pid is not None:
            ambiguous.append({'party_id': pid, 'relation_count': cnt})
    if ambiguous:
        add('supplier_id', '存在 %d 个供应商匹配多条 vendor 往来关系（多映射歧义）: %s'
            % (len(ambiguous), ','.join(str(item['party_id']) for item in ambiguous[:5])),
            '清理/停用重复 guest 往来关系，确保每个供应商仅一条有效 vendor relation')
    if sample_plan:
        try:
            resolve_qualification_scope(conn, dict(sample_plan))
        except QualityError as exc:
            add(exc.field or 'scope_map', str(exc),
                '按报错字段补齐 scope_map 映射或往来关系后重试（sample_plan=%r）'
                % dict(sample_plan))
    return {
        'ok': not issues,
        'version': version,
        'mapping_counts': counts,
        'ambiguous_relations': ambiguous,
        'issues': issues,
    }


def _resolve_relation_id(conn: Any, supplier_id: Any) -> Any:
    rows = _fetch_all(
        conn,
        "SELECT id FROM party_relations WHERE role='vendor' "
        'AND (party1_id=? OR party2_id=?) ORDER BY id', (supplier_id, supplier_id))
    ids = []
    for row in rows:
        value = _cell(row, 'id', 0)
        if value is not None and value not in ids:
            ids.append(value)
    if not ids:
        raise _mapping_error(
            '供应商 {0!r} 无 vendor 类型往来关系，无法解析 relation_id'.format(
                supplier_id), 'supplier_id')
    if len(ids) > 1:
        raise _mapping_error(
            '供应商 {0!r} 匹配到多条 vendor 往来关系 {1}，无法唯一解析 relation_id'
            .format(supplier_id, ids), 'supplier_id')
    return ids[0]


def _resolve_group_id(conn: Any, plan: Mapping) -> Any:
    group_id = plan.get('item_category_id')
    if _present(group_id):
        return group_id
    item_id = plan.get('item_id')
    if _present(item_id):
        try:
            rows = _fetch_all(conn, 'SELECT item_group_id FROM items WHERE id=?',
                              (item_id,))
        except Exception as exc:  # noqa: BLE001 - 精简夹具缺表
            logger.debug('[qualification] 物料组解析降级: %s', exc)
            rows = []
        if rows:
            group_id = _cell(rows[0], 'item_group_id', 0)
    return group_id


def resolve_qualification_scope(conn: Any, plan: Mapping) -> dict:
    """按显式映射解析资质作用域（唯一消费 scope_map 的入口，缺失 fail-closed）。"""
    plan = dict(plan or {})
    org_id = plan.get('org_id')
    supplier_id = plan.get('supplier_id')
    site_id = plan.get('supplier_site_id')

    scope_map = _load_scope_map(conn, org_id)
    version = str(scope_map.get('version') or '')
    accept_conditional = _as_bool(scope_map.get('accept_conditional'), True)
    allow_open_valid_to = _as_bool(scope_map.get('allow_open_valid_to'), False)

    if not _present(supplier_id):
        raise _mapping_error('计划未指定供应商，无法解析资质作用域', 'supplier_id')
    relation_id = _resolve_relation_id(conn, supplier_id)

    group_id = _resolve_group_id(conn, plan)
    if not _present(group_id):
        raise _mapping_error(
            '无法解析物料组（计划无 item_category_id 且物料无 item_group_id）',
            'item_category_id')
    groups = scope_map.get('groups') or {}
    if not isinstance(groups, dict) or str(group_id) not in groups:
        raise _mapping_error(
            '物料组 {0!r} 未配置资质类别映射（quality.qualification.scope_map.groups）'
            .format(group_id), 'item_category_id')
    category_id = groups[str(group_id)]

    orgs = scope_map.get('orgs') or {}
    purchase_org = None
    if isinstance(orgs, dict) and str(org_id) in orgs:
        purchase_org = orgs[str(org_id)]
    else:
        # 未配置 orgs 映射：仅当 orgs 中存在该组织且类型为公司/事业部（采购组织用途）时同 id
        org_type = None
        try:
            rows = _fetch_all(conn, 'SELECT org_type FROM orgs WHERE id=?', (org_id,))
            if rows:
                org_type = _cell(rows[0], 'org_type', 0)
        except Exception as exc:  # noqa: BLE001 - 精简夹具缺表
            logger.debug('[qualification] 组织解析降级: %s', exc)
        if org_type is not None and str(org_type) in _PURCHASE_ORG_TYPES:
            purchase_org = org_id
        else:
            raise _mapping_error(
                '库存组织 {0!r} 未配置采购组织映射（quality.qualification.scope_map.orgs）'
                .format(org_id), 'org_id')

    if _present(site_id):
        sites = scope_map.get('sites') or {}
        if not isinstance(sites, dict) or str(site_id) not in sites:
            raise _mapping_error(
                '供应商地点 {0!r} 未配置资质站点映射（quality.qualification.scope_map.sites）'
                .format(site_id), 'supplier_site_id')
        qualification_site_id = sites[str(site_id)]
    else:
        qualification_site_id = None

    return {
        'version': version,
        'supplier_id': supplier_id,
        'inventory_org_id': org_id,
        'relation_id': relation_id,
        'category_id': category_id,
        'org_id': purchase_org,
        'site_id': qualification_site_id,
        'accept_conditional': accept_conditional,
        'allow_open_valid_to': allow_open_valid_to,
    }


# ──────────────────────────────────────────────────────────────
# 判定（实时查询，不缓存 / 不回写）
# ──────────────────────────────────────────────────────────────

_QUALIFICATION_COLUMNS = (
    'id', 'qualification_no', 'decision', 'status', 'valid_from', 'valid_to',
    'conditions', 'next_review_at', 'evidence_ref',
)


def _qualification_dict(row: Any) -> dict:
    return {key: _cell(row, key, idx)
            for idx, key in enumerate(_QUALIFICATION_COLUMNS)}


def _select_sql(where_extra: str) -> str:
    return ('SELECT %s FROM supplier_qualification WHERE '
            % ', '.join(_QUALIFICATION_COLUMNS) + where_extra)


def evaluate_supplier_qualification(conn: Any, plan: Mapping, *,
                                    at_date: Any = None) -> dict:
    """实时判定供应商资质；返回结构化结果（不抛业务异常，供审批/收货/守卫共用）。"""
    plan = dict(plan or {})
    org_id = plan.get('org_id')
    if not is_qualification_required(conn, org_id):
        return {'required': False, 'passed': True, 'code': None, 'field': None,
                'message': '', 'scope': None, 'qualification': None,
                'conditional': False, 'at_date': _normalize_day(at_date)}
    day = _normalize_day(at_date)
    base = {'required': True, 'passed': False, 'conditional': False,
            'at_date': day, 'scope': None, 'qualification': None}
    try:
        scope = resolve_qualification_scope(conn, plan)
    except QualityError as exc:
        return dict(base, code=exc.code, field=exc.field, message=str(exc))

    params = (scope['relation_id'], scope['category_id'], scope['org_id'],
              scope['site_id'], day, day)
    scope_where = (
        'relation_id=? AND category_id=? AND org_id=? '
        'AND COALESCE(site_id, 0)=COALESCE(?, 0) ')
    try:
        rows = _fetch_all(
            conn,
            _select_sql(scope_where
                        + "AND status='active' AND valid_from<=? "
                        'AND (valid_to IS NULL OR valid_to>?) ORDER BY valid_from DESC, id DESC'),
            params)
    except Exception as exc:  # noqa: BLE001 - 资质表缺失/不可用 fail-closed
        logger.warning('[qualification] supplier_qualification 查询失败: %s', exc)
        return dict(base, code=CODE_NOT_QUALIFIED, field='supplier_id',
                    message='供应商资质表不可用，无法完成资质校验', scope=scope)

    open_only = False
    pass_row = None
    conditional_row = None
    for row in rows:
        record = _qualification_dict(row)
        if record['valid_to'] is None:
            if not scope['allow_open_valid_to']:
                open_only = True
                continue
        decision = str(record['decision'] or '')
        if decision == 'qualified':
            pass_row = record
            break
        if decision == 'conditionally_qualified':
            if conditional_row is None:
                conditional_row = record
            if scope['accept_conditional']:
                pass_row = record
                break

    if pass_row is not None:
        conditional = str(pass_row['decision'] or '') == 'conditionally_qualified'
        return dict(base, passed=True, conditional=conditional,
                    qualification=pass_row, scope=scope)

    # 失败：区分过期/状态异常 vs 不合格 vs 无记录
    code = CODE_NOT_QUALIFIED
    message = '供应商 {0!r} 未通过资质校验'.format(scope['supplier_id'])
    latest = None
    try:
        latest_rows = _fetch_all(
            conn,
            _select_sql(scope_where + 'ORDER BY id DESC LIMIT 1'),
            params[:4])
        latest = _qualification_dict(latest_rows[0]) if latest_rows else None
    except Exception as exc:  # noqa: BLE001
        logger.debug('[qualification] 资质历史查询降级: %s', exc)

    if latest is not None:
        latest_status = str(latest['status'] or '')
        latest_to = latest['valid_to']
        latest_from = latest['valid_from']
        expired = (latest_status in _TERMINAL_STATUSES
                   or (_present(latest_to) and str(latest_to) <= day)
                   or (_present(latest_from) and str(latest_from) > day)
                   or (latest_to is None and not scope['allow_open_valid_to']))
        if expired:
            code = CODE_EXPIRED
            message = ('供应商资质已过期/失效（status={0}, valid_to={1}）'
                       .format(latest_status or '-', latest_to or '未设置'))
        elif str(latest['decision'] or '') == 'conditionally_qualified' \
                and not scope['accept_conditional']:
            message = '供应商仅为有条件合格且 accept_conditional=false，不予放行'
        elif open_only:
            code = CODE_EXPIRED
            message = '供应商资质 valid_to 为空且 allow_open_valid_to=false，不予放行'
    elif open_only:
        code = CODE_EXPIRED
        message = '供应商资质 valid_to 为空且 allow_open_valid_to=false，不予放行'

    return dict(base, code=code, field='supplier_id', message=message,
                scope=scope, qualification=latest or conditional_row)


def validate_supplier_qualification(conn: Any, plan: Mapping, *,
                                    at_date: Any = None) -> dict:
    """校验失败即抛 QualityError（计划批准 / BO 守卫共用）。"""
    result = evaluate_supplier_qualification(conn, plan, at_date=at_date)
    if result['required'] and not result['passed']:
        raise QualityError(result['code'], result['message'],
                           result['field'] or 'supplier_id')
    return result


# ──────────────────────────────────────────────────────────────
# 审计留痕（条件合格 / 例外放行）
# ──────────────────────────────────────────────────────────────

def _audit_payload(result: Mapping, *, event: str, at_date: str,
                   override_reason: Optional[str] = None,
                   failure_code: Optional[str] = None) -> dict:
    scope = result.get('scope') or {}
    qualification = result.get('qualification') or {}
    payload = {
        'event': event,
        'at_date': at_date,
        'scope_map_version': scope.get('version'),
        'scope': {
            'relation_id': scope.get('relation_id'),
            'category_id': scope.get('category_id'),
            'org_id': scope.get('org_id'),
            'site_id': scope.get('site_id'),
            'supplier_id': scope.get('supplier_id'),
        },
        'qualification': {
            'qualification_no': qualification.get('qualification_no'),
            'decision': qualification.get('decision'),
            'status': qualification.get('status'),
            'valid_from': qualification.get('valid_from'),
            'valid_to': qualification.get('valid_to'),
            'conditions': qualification.get('conditions'),
            'next_review_at': qualification.get('next_review_at'),
            'evidence_ref': qualification.get('evidence_ref'),
        },
    }
    if override_reason is not None:
        payload['override_reason'] = override_reason
    if failure_code:
        payload['failure_code'] = failure_code
    return payload


def record_audit(conn: Any, plan_id: Any, result: Mapping, *,
                 event: str, actor: Any = None,
                 override_reason: Optional[str] = None,
                 failure_code: Optional[str] = None) -> bool:
    """通过领域审计唯一门面留痕（条件合格 / 例外放行）。"""
    from meta.core.domain_audit import write_domain_audit

    at_date = result.get('at_date') or _normalize_day(None)
    extra = {'supplier_qualification': _audit_payload(
        result, event=event, at_date=at_date,
        override_reason=override_reason, failure_code=failure_code)}
    return write_domain_audit(
        conn, 'inspection_plan', plan_id if plan_id is not None else 0, 'approve',
        actor=actor, reason=override_reason, extra_data=extra, source='quality')


__all__ = [
    'block_mode',
    'evaluate_supplier_qualification',
    'has_override_permission',
    'is_qualification_required',
    'record_audit',
    'resolve_qualification_scope',
    'should_check',
    'validate_supplier_qualification',
]
