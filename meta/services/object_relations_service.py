# -*- coding: utf-8 -*-
"""对象关系分区（平台通用读模型）。

按对象 YAML 的 ``detail.tabs[].relation_config`` 组装「关联对象」分区。
所有子查询都走元数据 ``table_name`` / ``display_name_field`` 与多态引用解析，
Case 只是配置的第一个消费者，其他对象可直接复用。

配置形状::

    relation_config:
      source:
        object_type_field: source_object_type
        object_id_field: source_object_id
        doc_no_field: source_doc_no
        label: 来源对象
      links:
        object: case_link
        foreign_key: case_id
        relation_field: relation
        target_type_field: object_type
        target_id_field: object_id
        direction_field: direction
        remark_field: remark
        label: 关联对象
      execution:
        object: case_action
        foreign_key: case_id
        ref_field: external_ref
        label: 执行凭据
      parent:
        field: parent_case_id
        object_type: case
        label: 父案例
      children:
        - object: case_line
          parent_field: case_id
          label: 案例行
          limit: 50
      holds:
        object_types: [case, case_action, case_line]
        label: 生效挂起
"""
from datetime import datetime
from typing import Any, Dict, List, Optional

from meta.core.models import registry
from meta.core.tenant_sql_guard import apply_tenant_scope
from meta.services.object_ref_resolver import resolve_object_ref

_HOLDS_TABLE = 'holds'

#: 反向「相关案例」默认不视为超期的终态（与 case.yaml list.markers 口径一致）
_CASE_TERMINAL_STATUSES = ('resolved', 'closed', 'cancelled')


def build_relation_groups(data_source, object_type: str, record: Dict[str, Any],
                          config: Optional[Dict[str, Any]] = None
                          ) -> List[Dict[str, Any]]:
    """按 relation_config 组装关系分区（空分区不返回）。"""
    config = config or {}
    record_id = record.get('id')
    groups: List[Dict[str, Any]] = []

    group = _source_group(data_source, config.get('source'), record)
    if group:
        groups.append(group)

    links = _link_rows(data_source, config.get('links'), record_id)
    group = _links_group(data_source, config.get('links'), links)
    if group:
        groups.append(group)

    group = _execution_group(data_source, config.get('execution'), record_id, links)
    if group:
        groups.append(group)

    group = _parent_group(data_source, config.get('parent'), object_type, record)
    if group:
        groups.append(group)

    child_ids: List[Any] = [record_id]
    children = _children_groups(data_source, config.get('children'), object_type,
                                record_id, child_ids)
    groups.extend(children)

    group = _holds_group(data_source, config.get('holds'), object_type, child_ids)
    if group:
        groups.append(group)

    # [K10e 2026-11-20] 来源对象反向「相关案例」：按 cases.source_* 反查
    group = _related_cases_group(data_source, config.get('related_cases'),
                                 object_type, record)
    if group:
        groups.append(group)

    return groups


# ── 来源对象 ──────────────────────────────────────────────────────────

def _source_group(data_source, source_cfg, record) -> Optional[Dict[str, Any]]:
    if not source_cfg:
        return None
    type_field = source_cfg.get('object_type_field') or 'source_object_type'
    id_field = source_cfg.get('object_id_field') or 'source_object_id'
    doc_field = source_cfg.get('doc_no_field') or 'source_doc_no'
    source_type = record.get(type_field) or ''
    source_id = record.get(id_field)
    if not source_type or source_id in (None, ''):
        return None
    ref = resolve_object_ref(data_source, source_type, source_id,
                             display_hint=record.get(doc_field) or '')
    return {
        'key': 'source',
        'kind': 'source',
        'label': source_cfg.get('label') or '来源对象',
        'items': [{'relation': 'source', 'relation_label': '来源',
                   'ref': ref, 'direction': 'out'}],
    }


# ── 多态关联行 ────────────────────────────────────────────────────────

def _link_rows(data_source, links_cfg, record_id) -> List[Dict[str, Any]]:
    if not links_cfg:
        return []
    link_type = links_cfg.get('object') or 'case_link'
    meta_obj = registry.get(link_type)
    table_name = getattr(meta_obj, 'table_name', '') if meta_obj else ''
    foreign_key = links_cfg.get('foreign_key') or 'case_id'
    if not table_name or record_id in (None, ''):
        return []

    columns = ['id']
    for cfg_key, default in (('relation_field', 'relation'),
                             ('target_type_field', 'object_type'),
                             ('target_id_field', 'object_id'),
                             ('direction_field', 'direction'),
                             ('remark_field', 'remark')):
        columns.append(links_cfg.get(cfg_key) or default)
    select_sql = ', '.join('"%s"' % col for col in dict.fromkeys(columns))
    sql, params = apply_tenant_scope(
        'SELECT %s FROM "%s" WHERE "%s" = ? ORDER BY id'
        % (select_sql, table_name, foreign_key),
        [record_id], table=table_name, data_source=data_source)
    try:
        return list(data_source.query(sql, params))
    except Exception:  # noqa: BLE001 - 关联表缺失不阻断详情页
        return []


def _links_group(data_source, links_cfg, rows) -> Optional[Dict[str, Any]]:
    if not rows:
        return None
    links_cfg = links_cfg or {}
    relation_field = links_cfg.get('relation_field') or 'relation'
    type_field = links_cfg.get('target_type_field') or 'object_type'
    id_field = links_cfg.get('target_id_field') or 'object_id'
    direction_field = links_cfg.get('direction_field') or 'direction'
    remark_field = links_cfg.get('remark_field') or 'remark'
    labels = links_cfg.get('relation_labels') or {}

    items = []
    for row in rows:
        relation = row.get(relation_field) or ''
        ref = resolve_object_ref(data_source, row.get(type_field), row.get(id_field))
        if not ref['object_type'] and not ref['object_id']:
            continue
        items.append({
            'relation': relation,
            'relation_label': labels.get(relation) or relation,
            'ref': ref,
            'direction': row.get(direction_field) or 'out',
            'remark': row.get(remark_field) or '',
        })
    if not items:
        return None
    return {'key': 'links', 'kind': 'links',
            'label': links_cfg.get('label') or '关联对象', 'items': items}


# ── 执行凭据 ──────────────────────────────────────────────────────────

def _execution_group(data_source, exec_cfg, record_id, links) -> Optional[Dict[str, Any]]:
    if not exec_cfg:
        return None
    exec_type = exec_cfg.get('object') or 'case_action'
    meta_obj = registry.get(exec_type)
    table_name = getattr(meta_obj, 'table_name', '') if meta_obj else ''
    foreign_key = exec_cfg.get('foreign_key') or 'case_id'
    ref_field = exec_cfg.get('ref_field') or 'external_ref'
    if not table_name or record_id in (None, ''):
        return None

    sql, params = apply_tenant_scope(
        'SELECT id, action_code, action_group, status, "%s" AS external_ref '
        'FROM "%s" WHERE "%s" = ? AND "%s" IS NOT NULL AND "%s" <> \'\' '
        'ORDER BY id' % (ref_field, table_name, foreign_key, ref_field, ref_field),
        [record_id], table=table_name, data_source=data_source)
    try:
        rows = data_source.query(sql, params)
    except Exception:  # noqa: BLE001
        return None

    link_index = {}
    for item in links or []:
        ref = item.get('ref') or {}
        link_index[str(ref.get('object_id'))] = ref

    items = []
    for row in rows:
        external_ref = row.get('external_ref') or ''
        ref = link_index.get(external_ref) or {
            'object_type': '', 'object_id': external_ref,
            'label': '执行凭据', 'display_name': external_ref, 'exists': bool(external_ref)}
        items.append({
            'relation': 'execution',
            'relation_label': '执行凭据',
            'action': {
                'id': row.get('id'),
                'action_code': row.get('action_code') or '',
                'action_group': row.get('action_group') or '',
                'status': row.get('status') or '',
                'external_ref': external_ref,
            },
            'ref': ref,
            'direction': 'out',
        })
    if not items:
        return None
    return {'key': 'execution', 'kind': 'execution',
            'label': exec_cfg.get('label') or '执行凭据', 'items': items}


# ── 父子对象 ──────────────────────────────────────────────────────────

def _parent_group(data_source, parent_cfg, object_type, record) -> Optional[Dict[str, Any]]:
    if not parent_cfg:
        return None
    field = parent_cfg.get('field') or ''
    parent_type = parent_cfg.get('object_type') or object_type
    parent_id = record.get(field) if field else None
    if parent_id in (None, ''):
        return None
    ref = resolve_object_ref(data_source, parent_type, parent_id)
    return {'key': 'parent', 'kind': 'parent',
            'label': parent_cfg.get('label') or '父对象',
            'items': [{'relation': 'parent',
                       'relation_label': parent_cfg.get('label') or '父对象',
                       'ref': ref, 'direction': 'out'}]}


def _children_groups(data_source, children_cfg, object_type, record_id,
                     child_ids: List[Any]) -> List[Dict[str, Any]]:
    groups = []
    for spec in children_cfg or []:
        if not isinstance(spec, dict):
            continue
        child_type = spec.get('object') or ''
        child_meta = registry.get(child_type)
        if child_meta is None:
            continue
        table_name = getattr(child_meta, 'table_name', '') or ''
        parent_field = (spec.get('parent_field')
                        or getattr(getattr(child_meta, 'document', None),
                                   'line_parent_field', '')
                        or '%s_id' % object_type)
        if not table_name or record_id in (None, ''):
            continue
        display_field = getattr(child_meta, 'display_name_field', '') or 'id'
        limit = max(1, min(int(spec.get('limit') or 50), 200))
        # 租户谓词先于分页参数：避免 tenant_id 被追加到 LIMIT 之后导致绑定错位。
        sql, params = apply_tenant_scope(
            'SELECT id, "%s" AS display_name FROM "%s" WHERE "%s" = ?'
            % (display_field, table_name, parent_field),
            [record_id], table=table_name, data_source=data_source)
        sql += ' ORDER BY id LIMIT ?'
        params = params + [limit]
        try:
            rows = data_source.query(sql, params)
        except Exception:  # noqa: BLE001
            continue
        items = []
        for row in rows:
            child_ids.append(row.get('id'))
            items.append({
                'relation': 'child',
                'relation_label': spec.get('label') or child_type,
                'ref': {
                    'object_type': child_type,
                    'object_id': row.get('id'),
                    'label': spec.get('label') or child_type,
                    'display_name': str(row.get('display_name') or row.get('id')),
                    'exists': True,
                },
                'direction': 'out',
            })
        if items:
            groups.append({'key': 'children:%s' % child_type, 'kind': 'children',
                           'label': spec.get('label') or child_type,
                           'items': items})
    return groups


# ── 生效挂起 ──────────────────────────────────────────────────────────

def _holds_group(data_source, holds_cfg, object_type, object_ids) -> Optional[Dict[str, Any]]:
    object_types = list((holds_cfg or {}).get('object_types') or [object_type])
    ids = [oid for oid in dict.fromkeys(object_ids) if oid not in (None, '')]
    if not object_types or not ids:
        return None

    type_ph = ','.join('?' * len(object_types))
    id_ph = ','.join('?' * len(ids))
    sql, params = apply_tenant_scope(
        'SELECT id, object_type, record_id, rule_key, code, reason, '
        'applied_by, applied_at FROM %s WHERE object_type IN (%s) '
        'AND record_id IN (%s) AND released_at IS NULL ORDER BY applied_at, id'
        % (_HOLDS_TABLE, type_ph, id_ph),
        object_types + ids, table=_HOLDS_TABLE, data_source=data_source)
    try:
        rows = data_source.query(sql, params)
    except Exception:  # noqa: BLE001 - 未启用挂起时不阻断
        return None
    if not rows:
        return None
    items = []
    for row in rows:
        items.append({
            'hold_id': row.get('id'),
            'object_type': row.get('object_type') or '',
            'object_id': row.get('record_id'),
            'rule_key': row.get('rule_key') or '',
            'code': row.get('code') or '',
            'reason': row.get('reason') or '',
            'applied_by': row.get('applied_by') or '',
            'applied_at': row.get('applied_at') or '',
            'ref': resolve_object_ref(data_source, row.get('object_type'),
                                      row.get('record_id')),
        })
    return {'key': 'holds', 'kind': 'holds',
            'label': (holds_cfg or {}).get('label') or '生效挂起', 'items': items}


# ── 反向「相关案例」 ──────────────────────────────────────────────────

def _related_cases_group(data_source, cfg, object_type, record
                         ) -> Optional[Dict[str, Any]]:
    """来源对象详情反查：cases.source_object_type/id = 当前对象。"""
    if not cfg or not object_type:
        return None
    case_type = cfg.get('object') or 'case'
    meta_obj = registry.get(case_type)
    table_name = getattr(meta_obj, 'table_name', '') if meta_obj else ''
    if not table_name:
        return None
    record_id = record.get('id')
    if record_id in (None, ''):
        return None
    type_field = cfg.get('source_type_field') or 'source_object_type'
    id_field = cfg.get('source_id_field') or 'source_object_id'
    limit = max(1, min(int(cfg.get('limit') or 20), 200))
    terminal = tuple(cfg.get('terminal_statuses') or _CASE_TERMINAL_STATUSES)
    status_field = cfg.get('status_field') or 'status'
    due_field = cfg.get('due_field') or 'due_at'

    # 租户谓词先于分页参数，避免 LIMIT 绑定错位
    sql, params = apply_tenant_scope(
        'SELECT id, case_no, case_type_code, "%s" AS status, severity, '
        '"%s" AS due_at, opened_at FROM "%s" WHERE "%s" = ? AND "%s" = ?'
        % (status_field, due_field, table_name, type_field, id_field),
        [object_type, record_id], table=table_name, data_source=data_source)
    sql += ' ORDER BY opened_at DESC, id DESC LIMIT ?'
    params = params + [limit]
    try:
        rows = data_source.query(sql, params)
    except Exception:  # noqa: BLE001 - 表缺失不阻断详情页
        return None
    if not rows:
        return None

    now = datetime.now().isoformat(sep=' ', timespec='seconds')
    items = []
    for row in rows:
        status = str(row.get('status') or '')
        due_at = str(row.get('due_at') or '')
        overdue = bool(due_at) and due_at < now and status not in terminal
        doc_no = str(row.get('case_no') or row.get('id'))
        items.append({
            'relation': 'related_cases',
            'relation_label': cfg.get('label') or '相关案例',
            'ref': {
                'object_type': case_type,
                'object_id': row.get('id'),
                'label': '案例',
                'display_name': doc_no,
                'exists': True,
            },
            'direction': 'in',
            'status': status,
            'case_type_code': row.get('case_type_code') or '',
            'severity': row.get('severity') or '',
            'due_at': due_at,
            'overdue': overdue,
        })
    return {'key': 'related_cases', 'kind': 'related_cases',
            'label': cfg.get('label') or '相关案例', 'items': items}
