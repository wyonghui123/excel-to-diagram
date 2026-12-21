# -*- coding: utf-8 -*-
"""自定义字段元数据服务（M9b-1 / spec-rule-model-evolution §15.2.1）。

职责:
  1. rule_custom_fields 表的租户隔离 CRUD / 生命周期（draft -> active -> inactive）；
  2. field_id 生命周期守卫：cf_ 前缀、对象内唯一、旧字段 id 不复用、别名 previous_ids；
  3. 规则引用扫描与停用/删除保护；
  4. 向事实目录/编译器提供 active 自定义字段（load_active_custom_fields）。

不在此处实现: 规则条件求值、字段值物理存储、UI。值语义继续由 rule_predicate owner 决定。
"""
from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from meta.core.rule_predicate import FACT_UNKNOWN as RULE_FACT_UNKNOWN
from meta.core.rule_custom_fields import (
    CUSTOM_FIELD_STATUSES,
    RULE_CUSTOM_FIELD_ALIAS_REUSED,
    RULE_CUSTOM_FIELD_ID_INVALID,
    RULE_CUSTOM_FIELD_ID_REUSED,
    RULE_CUSTOM_FIELD_INCOMPATIBLE,
    RULE_CUSTOM_FIELD_IN_USE,
    RULE_CUSTOM_FIELD_MISSING,
    RULE_CUSTOM_FIELD_TYPE_CHANGE_FORBIDDEN,
    RULE_CUSTOM_FIELD_TYPE_INVALID,
    is_supported_data_type,
    is_valid_field_id,
    normalize_previous_ids,
    referenced_field_ids,
)

CUSTOM_FIELD_TABLE = 'rule_custom_fields'
CUSTOM_FIELD_COLUMNS: Tuple[str, ...] = (
    'id', 'object_id', 'field_id', 'label', 'description', 'data_type',
    'nullable', 'status', 'previous_ids', 'storage_column', 'permission_scope',
    'created_at', 'created_by', 'updated_by',
)


class RuleCustomFieldError(ValueError):
    """带 owner 错误码的自定义字段错误。"""

    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__('[%s] %s' % (code, message))


def _now() -> str:
    return datetime.now().isoformat()


def _json_dumps(value: Any) -> str:
    return json.dumps(list(value or []), ensure_ascii=False)


def _is_missing_table_error(exc: Exception) -> bool:
    """旧库/测试库未建表（SQLite: no such table；PG: relation ... does not exist）。"""
    msg = str(exc).lower()
    return 'no such table' in msg or 'does not exist' in msg


def _row_to_dict(row: Any) -> Dict[str, Any]:
    if isinstance(row, dict):
        data = dict(row)
    else:
        data = {}
        for key in getattr(row, 'keys', lambda: [])():
            data[key] = row[key]
    previous = data.get('previous_ids')
    if isinstance(previous, str):
        try:
            previous = json.loads(previous)
        except (TypeError, ValueError):
            previous = [item.strip() for item in previous.split(',') if item.strip()]
    data['previous_ids'] = list(previous or [])
    if 'nullable' in data:
        data['nullable'] = bool(data.get('nullable', True))
    return data


def _meta_db():
    from meta.core.db_path import get_meta_db_path
    from meta.core.datasource import get_data_source
    return get_data_source('sqlite', database=get_meta_db_path())


def invalidate_custom_field_caches() -> None:
    """自定义字段元数据变化后失效规则目录/模拟/编译缓存（M9b-2）。"""
    try:
        from meta.core.decision_table_compiler import (
            invalidate_decision_table_cache,
        )
        invalidate_decision_table_cache()
    except Exception:  # noqa: BLE001
        pass
    try:
        from meta.core.rule_customization import invalidate_customization_cache
        invalidate_customization_cache()
    except Exception:  # noqa: BLE001
        pass
    try:
        from meta.services.rule_simulate_service import invalidate_simulate_cache
        invalidate_simulate_cache()
    except Exception:  # noqa: BLE001
        pass


class RuleCustomFieldService:
    """rule_custom_fields 的唯一写/读服务（租户上下文由 tenant_sql_guard 提供）。"""

    def __init__(self, data_source=None):
        self.ds = data_source or _meta_db()

    def _query(self, sql: str, params: Tuple[Any, ...] = ()) -> List[Dict[str, Any]]:
        from meta.core.tenant_sql_guard import tenant_scoped_query
        return tenant_scoped_query(self.ds, sql, params)

    def _execute(self, sql: str, params: Tuple[Any, ...] = ()) -> Any:
        from meta.core.tenant_sql_guard import tenant_scoped_execute
        return tenant_scoped_execute(self.ds, sql, params)

    # ------------------------------------------------------------------
    # 查询
    # ------------------------------------------------------------------
    def list_fields(
            self,
            object_id: Optional[str] = None,
            *,
            include_inactive: bool = False,
            include_draft: bool = True,
    ) -> List[Dict[str, Any]]:
        sql = 'SELECT * FROM %s' % CUSTOM_FIELD_TABLE
        clauses: List[str] = []
        params: List[Any] = []
        if object_id:
            clauses.append('object_id = ?')
            params.append(str(object_id))
        if not include_inactive:
            if include_draft:
                clauses.append("status IN ('draft', 'active')")
            else:
                clauses.append("status = 'active'")
        if clauses:
            sql += ' WHERE ' + ' AND '.join(clauses)
        sql += ' ORDER BY object_id, field_id, id'
        try:
            rows = self._query(sql, tuple(params))
        except Exception as exc:  # noqa: BLE001 - 旧库/测试库未建表时按空处理
            if _is_missing_table_error(exc):
                return []
            raise
        return [_row_to_dict(row) for row in rows]

    def get_field(
            self,
            object_id: str,
            field_id: str,
            *,
            include_inactive: bool = True,
            allow_alias: bool = True,
    ) -> Optional[Dict[str, Any]]:
        rows = self.list_fields(
            object_id, include_inactive=include_inactive, include_draft=True)
        field_id = str(field_id or '').strip()
        for row in rows:
            if row.get('field_id') == field_id:
                return row
        if allow_alias:
            for row in rows:
                if field_id in (row.get('previous_ids') or []):
                    resolved = dict(row)
                    resolved['matched_alias'] = field_id
                    return resolved
        return None

    def resolve_field(
            self,
            object_id: str,
            field_id: str,
            *,
            require_active: bool = False,
    ) -> Optional[Dict[str, Any]]:
        """按当前 field_id 或 previous_ids 别名解析到当前字段定义。"""
        row = self.get_field(object_id, field_id, include_inactive=True)
        if row is not None and require_active and row.get('status') != 'active':
            raise RuleCustomFieldError(
                RULE_CUSTOM_FIELD_INCOMPATIBLE,
                '自定义字段 %s.%s 状态为 %r，不可用于新规则'
                % (object_id, row.get('field_id'), row.get('status')))
        return row

    # ------------------------------------------------------------------
    # 写入/生命周期
    # ------------------------------------------------------------------
    def _check_object(self, object_id: str) -> None:
        from meta.core.yaml_loader import get_meta_object
        if not object_id or get_meta_object(object_id) is None:
            raise RuleCustomFieldError(
                RULE_CUSTOM_FIELD_INCOMPATIBLE,
                '未知业务对象: %r' % (object_id,))

    def _validate_status(self, status: Any) -> str:
        text = str(status or 'draft').strip().lower()
        if text not in CUSTOM_FIELD_STATUSES:
            raise RuleCustomFieldError(
                RULE_CUSTOM_FIELD_INCOMPATIBLE,
                '自定义字段状态非法: %r' % (status,))
        return text

    def _validate_payload(
            self,
            object_id: str,
            field_id: str,
            data: Dict[str, Any],
            *,
            existing: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        if not is_valid_field_id(field_id):
            raise RuleCustomFieldError(
                RULE_CUSTOM_FIELD_ID_INVALID,
                '字段标识非法（需 cf_ 前缀小写 slug，且不得使用保留前缀）: %r'
                % (field_id,))
        data_type = str(data.get('data_type') or 'string').strip().lower()
        if not is_supported_data_type(data_type):
            raise RuleCustomFieldError(
                RULE_CUSTOM_FIELD_TYPE_INVALID,
                '字段类型不受支持: %r' % (data_type,))
        status = self._validate_status(data.get('status', 'draft'))
        previous_ids = normalize_previous_ids(data.get('previous_ids'))
        for prev in previous_ids:
            if prev == field_id or not is_valid_field_id(prev):
                raise RuleCustomFieldError(
                    RULE_CUSTOM_FIELD_ALIAS_REUSED,
                    'previous_ids 含非法或当前重复别名: %r' % (prev,))
        payload = {
            'object_id': object_id,
            'field_id': field_id,
            'label': str(data.get('label') or field_id).strip(),
            'description': data.get('description'),
            'data_type': data_type,
            'nullable': bool(data.get('nullable', True)),
            'status': status,
            'previous_ids': list(previous_ids),
            'storage_column': data.get('storage_column'),
            'permission_scope': data.get('permission_scope'),
        }
        if existing is not None:
            if (existing.get('data_type') != data_type
                    and (existing.get('status') == 'active'
                         or self.scan_references(object_id, existing.get('field_id')))):
                raise RuleCustomFieldError(
                    RULE_CUSTOM_FIELD_TYPE_CHANGE_FORBIDDEN,
                    '已激活或被规则引用的字段不允许修改 data_type')
        return payload

    def _find_conflicts(
            self,
            object_id: str,
            field_id: str,
            previous_ids: Sequence[str],
            *,
            exclude_id: Optional[int] = None,
    ) -> None:
        rows = self.list_fields(object_id, include_inactive=True)
        for row in rows:
            if exclude_id is not None and row.get('id') == exclude_id:
                continue
            if row.get('field_id') == field_id:
                raise RuleCustomFieldError(
                    RULE_CUSTOM_FIELD_ID_REUSED,
                    '字段标识 %s.%s 已存在，旧字段 id 不可复用' % (object_id, field_id))
            if field_id in (row.get('previous_ids') or []):
                raise RuleCustomFieldError(
                    RULE_CUSTOM_FIELD_ID_REUSED,
                    '字段标识 %s.%s 曾作为别名使用，不可复用' % (object_id, field_id))
            existing_previous = set(row.get('previous_ids') or [])
            for prev in previous_ids:
                if prev == row.get('field_id') or prev in existing_previous:
                    raise RuleCustomFieldError(
                        RULE_CUSTOM_FIELD_ALIAS_REUSED,
                        '别名 %s.%s 已被使用' % (object_id, prev))

    def create_field(
            self,
            payload: Dict[str, Any],
            user_id: Any = None,
    ) -> Dict[str, Any]:
        object_id = str(payload.get('object_id') or '').strip()
        field_id = str(payload.get('field_id') or '').strip()
        self._check_object(object_id)
        data = self._validate_payload(object_id, field_id, payload)
        self._find_conflicts(object_id, field_id, data['previous_ids'])
        now = _now()
        row = {
            'object_id': object_id,
            'field_id': field_id,
            'label': data['label'],
            'description': data['description'],
            'data_type': data['data_type'],
            'nullable': 1 if data['nullable'] else 0,
            'status': data['status'],
            'previous_ids': _json_dumps(data['previous_ids']),
            'storage_column': data['storage_column'],
            'permission_scope': data['permission_scope'],
            'created_at': now,
            'created_by': str(user_id) if user_id is not None else None,
            'updated_by': str(user_id) if user_id is not None else None,
        }
        placeholders = ', '.join('?' for _ in row)
        self._execute(
            'INSERT INTO %s (%s) VALUES (%s)'
            % (CUSTOM_FIELD_TABLE, ', '.join(row), placeholders),
            tuple(row.values()))
        invalidate_custom_field_caches()
        created = self.get_field(object_id, field_id, include_inactive=True)
        if created is None:
            raise RuleCustomFieldError(
                RULE_CUSTOM_FIELD_MISSING,
                '创建后未能读取字段 %s.%s' % (object_id, field_id))
        return created

    def update_field(
            self,
            object_id: str,
            field_id: str,
            payload: Dict[str, Any],
            user_id: Any = None,
    ) -> Dict[str, Any]:
        object_id = str(object_id or '').strip()
        field_id = str(field_id or '').strip()
        self._check_object(object_id)
        existing = self.get_field(object_id, field_id, include_inactive=True)
        if existing is None:
            raise RuleCustomFieldError(
                RULE_CUSTOM_FIELD_MISSING,
                '字段不存在: %s.%s' % (object_id, field_id))
        merged = {key: existing.get(key) for key in (
            'object_id', 'field_id', 'label', 'description', 'data_type',
            'nullable', 'status', 'previous_ids', 'storage_column',
            'permission_scope')}
        merged.update(payload or {})
        data = self._validate_payload(
            object_id, field_id, merged, existing=existing)
        self._find_conflicts(
            object_id, field_id, data['previous_ids'],
            exclude_id=existing.get('id'))
        now = _now()
        updates = {
            'label': data['label'],
            'description': data['description'],
            'data_type': data['data_type'],
            'nullable': 1 if data['nullable'] else 0,
            'status': data['status'],
            'previous_ids': _json_dumps(data['previous_ids']),
            'storage_column': data['storage_column'],
            'permission_scope': data['permission_scope'],
            'updated_by': str(user_id) if user_id is not None else existing.get('updated_by'),
        }
        assignments = ', '.join('%s = ?' % key for key in updates)
        params = tuple(updates.values()) + (existing.get('id'),)
        self._execute(
            'UPDATE %s SET %s WHERE id = ?' % (CUSTOM_FIELD_TABLE, assignments),
            params)
        invalidate_custom_field_caches()
        return self.get_field(object_id, field_id, include_inactive=True) or {}

    def rename_field(
            self,
            object_id: str,
            old_field_id: str,
            new_field_id: str,
            user_id: Any = None,
    ) -> Dict[str, Any]:
        old_field_id = str(old_field_id or '').strip()
        new_field_id = str(new_field_id or '').strip()
        existing = self.get_field(
            object_id, old_field_id, include_inactive=True, allow_alias=False)
        if existing is None:
            raise RuleCustomFieldError(
                RULE_CUSTOM_FIELD_MISSING,
                '字段不存在: %s.%s' % (object_id, old_field_id))
        if not is_valid_field_id(new_field_id):
            raise RuleCustomFieldError(
                RULE_CUSTOM_FIELD_ID_INVALID,
                '新字段标识非法: %r' % (new_field_id,))
        previous = list(existing.get('previous_ids') or [])
        if old_field_id not in previous:
            previous.append(old_field_id)
        self._find_conflicts(
            object_id, new_field_id, previous, exclude_id=existing.get('id'))
        now = _now()
        self._execute(
            'UPDATE %s SET field_id = ?, previous_ids = ?, updated_by = ? '
            'WHERE id = ?' % CUSTOM_FIELD_TABLE,
            (new_field_id, _json_dumps(previous),
             str(user_id) if user_id is not None else existing.get('updated_by'),
             existing.get('id')))
        invalidate_custom_field_caches()
        renamed = self.get_field(
            object_id, new_field_id, include_inactive=True)
        if renamed is None:
            raise RuleCustomFieldError(
                RULE_CUSTOM_FIELD_MISSING,
                '重命名后未能读取字段 %s.%s' % (object_id, new_field_id))
        return renamed

    def set_status(
            self,
            object_id: str,
            field_id: str,
            status: str,
            user_id: Any = None,
    ) -> Dict[str, Any]:
        status = self._validate_status(status)
        existing = self.get_field(object_id, field_id, include_inactive=True)
        if existing is None:
            raise RuleCustomFieldError(
                RULE_CUSTOM_FIELD_MISSING,
                '字段不存在: %s.%s' % (object_id, field_id))
        self._execute(
            'UPDATE %s SET status = ?, updated_by = ? WHERE id = ?'
            % CUSTOM_FIELD_TABLE,
            (status,
             str(user_id) if user_id is not None else existing.get('updated_by'),
             existing.get('id')))
        invalidate_custom_field_caches()
        return self.get_field(object_id, field_id, include_inactive=True) or {}

    def delete_field(
            self,
            object_id: str,
            field_id: str,
    ) -> bool:
        existing = self.get_field(object_id, field_id, include_inactive=True)
        if existing is None:
            return False
        if existing.get('status') == 'active':
            raise RuleCustomFieldError(
                RULE_CUSTOM_FIELD_IN_USE,
                'active 字段不可删除，请先停用并确保无规则引用')
        refs = self.scan_references(object_id, existing.get('field_id'))
        if refs:
            raise RuleCustomFieldError(
                RULE_CUSTOM_FIELD_IN_USE,
                '字段仍被规则引用: %s'
                % ', '.join(ref.get('code') or str(ref) for ref in refs))
        self._execute(
            'DELETE FROM %s WHERE id = ?' % CUSTOM_FIELD_TABLE,
            (existing.get('id'),))
        invalidate_custom_field_caches()
        return True

    # ------------------------------------------------------------------
    # 引用扫描 / 规则校验
    # ------------------------------------------------------------------
    def scan_references(
            self,
            object_id: str,
            field_id: str,
    ) -> List[Dict[str, Any]]:
        """扫描 decision_tables（draft/active）条件/输出对字段（含别名）的引用。"""
        row = self.get_field(object_id, field_id, include_inactive=True)
        names = {str(field_id)}
        if row:
            names.update(row.get('previous_ids') or [])
            names.add(row.get('field_id') or '')
        names.discard('')
        if not names:
            return []
        try:
            tables = self._query(
                "SELECT id, code, name, status, version FROM decision_tables "
                "WHERE object_id = ? AND status IN ('draft', 'active') "
                "ORDER BY code, id", (str(object_id),))
        except Exception as exc:  # noqa: BLE001
            if _is_missing_table_error(exc):
                return []
            raise
        refs: List[Dict[str, Any]] = []
        for table in tables:
            table = _row_to_dict(table)
            try:
                entries = self._query(
                    'SELECT condition_json, output_json FROM decision_table_entries '
                    'WHERE table_id = ? ORDER BY seq, id', (table.get('id'),))
            except Exception as exc:  # noqa: BLE001
                if _is_missing_table_error(exc):
                    break
                raise
            used = set()
            for entry in entries:
                entry = _row_to_dict(entry)
                for key in ('condition_json', 'output_json'):
                    raw = entry.get(key)
                    if isinstance(raw, str):
                        try:
                            parsed = json.loads(raw)
                        except (TypeError, ValueError):
                            parsed = raw
                    else:
                        parsed = raw
                    used.update(referenced_field_ids(parsed))
            matched = sorted(names & used)
            if matched:
                refs.append({
                    'target': 'decision_table',
                    'code': table.get('code'),
                    'name': table.get('name'),
                    'status': table.get('status'),
                    'version': table.get('version'),
                    'fields': matched,
                })

        # 审批策略条件引用（approval_policy_conditions.field_id）
        try:
            placeholders = ', '.join('?' for _ in names)
            policies = self._query(
                "SELECT DISTINCT p.code, p.name, p.status, p.version "
                "FROM approval_policy_conditions c "
                "JOIN approval_policies p ON p.id = c.policy_id "
                "WHERE c.field_id IN (%s) "
                "AND p.status IN ('draft', 'active') ORDER BY p.code" %
                placeholders, tuple(sorted(names)))
        except Exception as exc:  # noqa: BLE001
            if _is_missing_table_error(exc):
                policies = []
            else:
                raise
        for policy in policies or []:
            policy = _row_to_dict(policy)
            refs.append({
                'target': 'approval_policy',
                'code': policy.get('code'),
                'name': policy.get('name'),
                'status': policy.get('status'),
                'version': policy.get('version'),
                'fields': sorted(names),
            })
        return refs

    def validate_rule_references(
            self,
            object_id: str,
            field_ids: Iterable[str],
            *,
            require_active: bool = True,
    ) -> Dict[str, Dict[str, Any]]:
        """校验规则引用的自定义字段可用（存在/active/别名解析）；返回映射。"""
        resolved: Dict[str, Dict[str, Any]] = {}
        for raw in field_ids or []:
            field_id = str(raw or '').strip()
            if not field_id or not is_valid_field_id(field_id):
                continue
            row = self.get_field(object_id, field_id, include_inactive=True)
            if row is None:
                raise RuleCustomFieldError(
                    RULE_FACT_UNKNOWN,
                    '未知自定义字段: %s.%s' % (object_id, field_id))
            if require_active and row.get('status') != 'active':
                raise RuleCustomFieldError(
                    RULE_CUSTOM_FIELD_INCOMPATIBLE,
                    '自定义字段 %s.%s 状态为 %r，不可用于新规则'
                    % (object_id, row.get('field_id'), row.get('status')))
            resolved[field_id] = row
        return resolved


# ----------------------------------------------------------------------
# 事实目录 / 编译器共用读取入口
# ----------------------------------------------------------------------
def load_active_custom_fields_map(
        data_source=None,
) -> Dict[str, List[Dict[str, Any]]]:
    """一次性读取所有对象的 active 自定义字段（按 object_id 分组）；缺表返回空。"""
    try:
        service = RuleCustomFieldService(data_source)
        rows = service.list_fields(
            None, include_inactive=False, include_draft=False)
    except RuleCustomFieldError:
        return {}
    except Exception as exc:  # noqa: BLE001
        if _is_missing_table_error(exc):
            return {}
        raise
    grouped: Dict[str, List[Dict[str, Any]]] = {}
    for row in rows:
        grouped.setdefault(str(row.get('object_id') or ''), []).append(row)
    return grouped


def load_active_custom_fields(
        object_id: str,
        data_source=None,
) -> List[Dict[str, Any]]:
    """读取对象 active 自定义字段；旧库未建表时返回空列表。"""
    return load_active_custom_fields_map(data_source).get(str(object_id), [])


def load_custom_fields_for_bundle(
        object_ids: Iterable[str],
        data_source=None,
) -> List[Dict[str, Any]]:
    """导出/校验 bundle 时按对象集合读取字段定义（含 draft/active，供漂移扫描）。"""
    service = RuleCustomFieldService(data_source)
    result: List[Dict[str, Any]] = []
    seen = set()
    for object_id in sorted({str(item) for item in object_ids or [] if item}):
        for row in service.list_fields(
                object_id, include_inactive=True, include_draft=True):
            key = (row.get('object_id'), row.get('field_id'))
            if key in seen:
                continue
            seen.add(key)
            result.append(row)
    return result
