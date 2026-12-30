# -*- coding: utf-8 -*-
"""[OD-P3 2026-12-18] 组织调整单 + 组织版本唯一写手（OrgAdjustmentService）。

依据: docs/specs/spec-org-domain-unification-2026-12-18.md §2.5 / §3 P3-2~P3-5

契约摘要:
  · 调整单生命周期 draft → submitted → approved → published；draft/submitted/approved → cancelled；
    状态更新统一走 meta.core.state_action.apply_state（transitions 声明在 org_adjustment.yaml）；
  · approve 不应用；publish/apply_due_adjustments 仅在 effective_date <= as_of 时生效，
    否则 ORG_ADJUSTMENT_NOT_EFFECTIVE；
  · 整单事务应用（SAVEPOINT）：任一明细失败 → 整单回滚，状态保持 approved，
    retry_count+=1、写 last_error/last_attempt_at、失败明细 status='failed'；
  · 版本区间半开 [effective_from, effective_to)；同一组织区间不重叠；
    orgs/org_unit 只保存当前快照，历史/as_of 读 org_entity_versions；
  · versioned 字段（org_domain.get_versioned_fields）变更唯一入口即本服务；
    ORG_ADJUSTMENT_ENFORCED=true 时拦截器封锁直写；
  · 补偿调整单 = 新 draft 单引用 compensates_adjustment_id + 由原单 before_json 反演明细，
    不改写已发布历史。
"""
from __future__ import annotations

import json
from contextlib import nullcontext
from datetime import datetime, timedelta
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from meta.core import org_adjustment_scope, org_domain, org_function
from meta.core.domain_error import DomainError
from meta.core.state_action import apply_state
from meta.core.tenant_sql_guard import tenant_condition

ADJUSTMENT_TABLE = 'org_adjustments'
ITEM_TABLE = 'org_adjustment_items'
VERSION_TABLE = 'org_entity_versions'
ENTITY_TABLES = {'org': 'orgs', 'org_unit': 'org_unit'}

STATE_INVALID = 'ORG_ADJUSTMENT_STATE_INVALID'
NOT_EFFECTIVE = 'ORG_ADJUSTMENT_NOT_EFFECTIVE'
ITEM_INVALID = 'ORG_ADJUSTMENT_ITEM_INVALID'
APPLY_FAILED = 'ORG_ADJUSTMENT_APPLY_FAILED'
VERSION_NOT_FOUND = 'ORG_VERSION_NOT_FOUND'

ITEM_TYPES = (
    'create_org', 'update_org', 'deactivate_org', 'activate_org',
    'move_parent', 'change_manager', 'change_subtype', 'publish_hierarchy',
)
TARGET_ENTITIES = ('org', 'org_unit')
SCOPE_ENTITIES = ('org', 'org_unit', 'mixed')
from meta.generated.state_codes import states_of as _states_of
ORG_STATUSES = _states_of('org')
MAX_TREE_DEPTH = 10

CREATE_PAYLOAD_KEYS = {
    'org': {
        'code', 'name', 'org_kind', 'org_subtype', 'org_type', 'parent_id',
        'parent_code', 'status', 'manager_ref', 'description',
    },
    'org_unit': {
        'code', 'name', 'org_type', 'org_subtype', 'parent_id', 'parent_code',
        'status', 'manager_ref', 'legal_entity_id', 'security_org_id',
    },
}
UPDATE_PAYLOAD_KEYS = {
    'org': {
        'code', 'name', 'parent_id', 'parent_code', 'status', 'org_kind',
        'org_subtype', 'org_type', 'manager_ref',
    },
    'org_unit': {
        'code', 'name', 'parent_id', 'parent_code', 'status', 'org_type',
        'org_subtype', 'manager_ref',
    },
}
CHANGE_SUBTYPE_KEYS = {
    'org': {'org_kind', 'org_subtype', 'org_type'},
    'org_unit': {'org_type', 'org_subtype'},
}

_UNSET = object()


class OrgAdjustmentService:
    def __init__(self, ds):
        self.ds = ds

    # ------------------------------------------------------------------
    # 基础工具
    # ------------------------------------------------------------------

    @staticmethod
    def _rows_to_dicts(cursor) -> List[Dict[str, Any]]:
        columns = [d[0] for d in cursor.description] if cursor.description else []
        return [dict(zip(columns, row)) for row in cursor.fetchall()]

    @staticmethod
    def _now() -> str:
        return datetime.now().strftime('%Y-%m-%d %H:%M:%S')

    @staticmethod
    def _assert_writable() -> None:
        if org_adjustment_scope.is_read_only():
            raise DomainError(
                STATE_INVALID,
                '组织调整单服务处于只读模式（ORG_ADJUSTMENT_READ_ONLY=1）', 422)

    def _table_exists(self, table: str) -> bool:
        row = self.ds.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
            [table]).fetchone()
        return row is not None

    def _columns(self, table: str) -> set:
        if not self._table_exists(table):
            return set()
        return {row[1] for row in self.ds.execute(
            'PRAGMA table_info({0})'.format(table))}

    def _ensure_tables(self, *tables: str) -> None:
        for table in tables:
            if not self._table_exists(table):
                raise DomainError(
                    ITEM_INVALID,
                    '缺少组织调整表 %s（请先执行 v627 迁移）' % table, 422)

    def _org_unit_kind(self) -> Optional[str]:
        policy = org_domain.get_config().get('org_kind_policy') or {}
        for kind, item in policy.items():
            if (item or {}).get('entity_store') == 'org_unit':
                return kind
        return None

    def _org_unit_subtypes(self) -> List[str]:
        kind = self._org_unit_kind()
        if not kind:
            return []
        return list((org_domain.get_config().get('subtypes_by_kind') or {}).get(kind) or [])

    def _tenant_id(self) -> int:
        row = self.ds.execute('SELECT 1').fetchone()
        return 1 if row is None else 1

    def _tenant_clause(self, table: str, params: List[Any]) -> str:
        tc, tp = tenant_condition(table, self.ds)
        if tc:
            params.extend(tp)
            return ' AND ' + tc
        return ''

    def _find_adjustment(self, adjustment_id: Any) -> Optional[Dict[str, Any]]:
        if not self._table_exists(ADJUSTMENT_TABLE):
            return None
        params: List[Any] = [adjustment_id]
        sql = 'SELECT * FROM org_adjustments WHERE id = ?' + self._tenant_clause(
            ADJUSTMENT_TABLE, params)
        rows = self._rows_to_dicts(self.ds.execute(sql, params))
        return rows[0] if rows else None

    def _get_adjustment(self, adjustment_id: Any) -> Dict[str, Any]:
        self._ensure_tables(ADJUSTMENT_TABLE)
        row = self._find_adjustment(adjustment_id)
        if not row:
            raise DomainError(
                'NOT_FOUND', '组织调整单不存在: %r' % (adjustment_id,), 404)
        return row

    def _get_item(self, item_id: Any) -> Dict[str, Any]:
        self._ensure_tables(ITEM_TABLE)
        params: List[Any] = [item_id]
        sql = 'SELECT * FROM org_adjustment_items WHERE id = ?' + self._tenant_clause(
            ITEM_TABLE, params)
        rows = self._rows_to_dicts(self.ds.execute(sql, params))
        if not rows:
            raise DomainError('NOT_FOUND', '组织调整明细不存在: %r' % (item_id,), 404)
        return rows[0]

    def _load_items(self, adjustment_id: Any) -> List[Dict[str, Any]]:
        if not self._table_exists(ITEM_TABLE):
            return []
        return self._rows_to_dicts(self.ds.execute(
            'SELECT * FROM org_adjustment_items WHERE adjustment_id = ? ORDER BY id',
            [adjustment_id]))

    # ------------------------------------------------------------------
    # 查询契约
    # ------------------------------------------------------------------

    def get_adjustment(self, adjustment_id: Any) -> Dict[str, Any]:
        return self._get_adjustment(adjustment_id)

    def list_adjustments(self, *, status: Optional[str] = None,
                         scope_entities: Optional[str] = None,
                         limit: int = 200) -> List[Dict[str, Any]]:
        self._ensure_tables(ADJUSTMENT_TABLE)
        params: List[Any] = []
        sql = 'SELECT * FROM org_adjustments WHERE 1=1'
        if status:
            sql += ' AND status = ?'
            params.append(status)
        if scope_entities:
            sql += ' AND scope_entities = ?'
            params.append(scope_entities)
        sql += self._tenant_clause(ADJUSTMENT_TABLE, params)
        sql += ' ORDER BY id DESC LIMIT ?'
        params.append(int(limit))
        return self._rows_to_dicts(self.ds.execute(sql, params))

    def list_items(self, adjustment_id: Any) -> List[Dict[str, Any]]:
        self._ensure_tables(ADJUSTMENT_TABLE, ITEM_TABLE)
        self._get_adjustment(adjustment_id)
        return self._load_items(adjustment_id)

    # ------------------------------------------------------------------
    # 草稿/明细编辑
    # ------------------------------------------------------------------

    def _next_adjustment_no(self, effective_date: str) -> str:
        prefix = 'OA-%s-' % effective_date.replace('-', '')
        rows = self.ds.execute(
            'SELECT adjustment_no FROM org_adjustments WHERE adjustment_no LIKE ?',
            [prefix + '%']).fetchall()
        used = {row[0] for row in rows}
        seq = len(used) + 1
        while True:
            candidate = '%s%04d' % (prefix, seq)
            if candidate not in used:
                return candidate
            seq += 1

    def create_draft(self, title: str, effective_date: Any, *,
                     adjustment_no: Optional[str] = None,
                     scope_entities: str = 'org',
                     reason: Optional[str] = None,
                     compensates_adjustment_id: Optional[int] = None,
                     actor: Optional[Any] = None) -> Dict[str, Any]:
        self._assert_writable()
        self._ensure_tables(ADJUSTMENT_TABLE)
        clean_title = (title or '').strip()
        if not clean_title:
            raise DomainError(ITEM_INVALID, '调整单标题不能为空', 422)
        eff = org_adjustment_scope.iso_date(effective_date)
        if scope_entities not in SCOPE_ENTITIES:
            raise DomainError(
                ITEM_INVALID,
                '非法 scope_entities=%r（允许 %s）' % (scope_entities, list(SCOPE_ENTITIES)), 422)
        if compensates_adjustment_id is not None:
            source = self._find_adjustment(compensates_adjustment_id)
            if not source:
                raise DomainError(
                    ITEM_INVALID,
                    '被补偿调整单不存在: %r' % (compensates_adjustment_id,), 422)
        number = (adjustment_no or '').strip() or self._next_adjustment_no(eff)
        dup = self.ds.execute(
            'SELECT id FROM org_adjustments WHERE adjustment_no = ?', [number]).fetchone()
        if dup:
            raise DomainError('DATA_CONFLICT', '调整单号已存在: %s' % number, 409)
        now = self._now()
        cols = self._columns(ADJUSTMENT_TABLE)
        values = {
            'adjustment_no': number,
            'title': clean_title,
            'effective_date': eff,
            'status': 'draft',
            'scope_entities': scope_entities,
            'reason': reason,
            'compensates_adjustment_id': compensates_adjustment_id,
            'retry_count': 0,
            'created_at': now,
            'updated_at': now,
            'created_by': actor,
            'updated_by': actor,
            'tenant_id': self._tenant_id(),
        }
        insert_cols = [col for col in values if col in cols]
        placeholders = ', '.join('?' for _ in insert_cols)
        cursor = self.ds.execute(
            'INSERT INTO org_adjustments ({0}) VALUES ({1})'.format(
                ', '.join(insert_cols), placeholders),
            [values[col] for col in insert_cols])
        return self._get_adjustment(cursor.lastrowid)

    def create_draft_with_items(self, title: Any, effective_date: Any, *,
                                scope_entities: Any = 'org',
                                reason: Optional[str] = None,
                                items: Optional[Any] = None,
                                actor: Optional[Any] = None,
                                **_unused: Any) -> Dict[str, Any]:
        """[OM-UI-P3 2026-12-19] 向导保存草稿：头 + 明细一次 action 调用。"""
        if scope_entities in (None, ''):
            scope_entities = 'org'
        if items is not None and not isinstance(items, list):
            raise DomainError(ITEM_INVALID, 'items 必须为数组', 422)
        draft = self.create_draft(
            title, effective_date, scope_entities=scope_entities,
            reason=reason, actor=actor)
        created: List[Dict[str, Any]] = []
        for index, raw_item in enumerate(items or []):
            if not isinstance(raw_item, dict):
                raise DomainError(
                    ITEM_INVALID, 'items[%d] 必须为对象' % index, 422)
            created.append(self.add_item(
                draft['id'],
                raw_item.get('item_type'),
                target_entity=raw_item.get('target_entity'),
                target_id=raw_item.get('target_id'),
                payload=raw_item.get('payload'),
            ))
        return {'adjustment': draft, 'items': created}

    def update_draft(self, adjustment_id: Any, *,
                     title: Any = _UNSET,
                     effective_date: Any = _UNSET,
                     reason: Any = _UNSET,
                     scope_entities: Any = _UNSET,
                     compensates_adjustment_id: Any = _UNSET,
                     actor: Optional[Any] = None) -> Dict[str, Any]:
        self._assert_writable()
        self._ensure_tables(ADJUSTMENT_TABLE)
        adjustment = self._get_adjustment(adjustment_id)
        if adjustment.get('status') != 'draft':
            raise DomainError(
                STATE_INVALID,
                '仅 draft 状态可编辑调整单（当前 %r）' % (adjustment.get('status'),), 422)
        updates: Dict[str, Any] = {}
        if title is not _UNSET:
            clean = (title or '').strip()
            if not clean:
                raise DomainError(ITEM_INVALID, '调整单标题不能为空', 422)
            updates['title'] = clean
        if effective_date is not _UNSET:
            updates['effective_date'] = org_adjustment_scope.iso_date(effective_date)
        if reason is not _UNSET:
            updates['reason'] = reason
        if scope_entities is not _UNSET:
            if scope_entities not in SCOPE_ENTITIES:
                raise DomainError(
                    ITEM_INVALID, '非法 scope_entities=%r' % (scope_entities,), 422)
            items = self._load_items(adjustment_id)
            if any(item['target_entity'] != scope_entities
                   for item in items) and scope_entities != 'mixed':
                raise DomainError(
                    ITEM_INVALID,
                    '已有明细目标实体与 scope_entities=%r 不一致' % (scope_entities,), 422)
            updates['scope_entities'] = scope_entities
        if compensates_adjustment_id is not _UNSET:
            if compensates_adjustment_id is not None:
                source = self._find_adjustment(compensates_adjustment_id)
                if not source:
                    raise DomainError(
                        ITEM_INVALID,
                        '被补偿调整单不存在: %r' % (compensates_adjustment_id,), 422)
                if source.get('id') == adjustment.get('id'):
                    raise DomainError(ITEM_INVALID, '补偿调整单不能引用自身', 422)
            updates['compensates_adjustment_id'] = compensates_adjustment_id
        if not updates:
            return adjustment
        cols = self._columns(ADJUSTMENT_TABLE)
        if 'updated_at' in cols:
            updates['updated_at'] = self._now()
        if 'updated_by' in cols and actor is not None:
            updates['updated_by'] = actor
        assignments = ', '.join('%s = ?' % col for col in updates)
        self.ds.execute(
            'UPDATE org_adjustments SET %s WHERE id = ?' % assignments,
            list(updates.values()) + [adjustment_id])
        return self._get_adjustment(adjustment_id)

    def delete_item(self, adjustment_id: Any, item_id: Any) -> bool:
        self._assert_writable()
        self._ensure_tables(ADJUSTMENT_TABLE, ITEM_TABLE)
        adjustment = self._get_adjustment(adjustment_id)
        if adjustment.get('status') != 'draft':
            raise DomainError(
                STATE_INVALID,
                '仅 draft 状态可删除明细（当前 %r）' % (adjustment.get('status'),), 422)
        item = self._get_item(item_id)
        if item.get('adjustment_id') != adjustment.get('id'):
            raise DomainError(ITEM_INVALID, '明细不属于指定调整单', 422)
        self.ds.execute('DELETE FROM org_adjustment_items WHERE id = ?', [item_id])
        return True

    def add_item(self, adjustment_id: Any, item_type: str, target_entity: str, *,
                 target_id: Optional[int] = None,
                 payload: Any = None) -> Dict[str, Any]:
        self._assert_writable()
        self._ensure_tables(ADJUSTMENT_TABLE, ITEM_TABLE)
        adjustment = self._get_adjustment(adjustment_id)
        if adjustment.get('status') != 'draft':
            raise DomainError(
                STATE_INVALID,
                '仅 draft 状态可追加明细（当前 %r）' % (adjustment.get('status'),), 422)
        if item_type not in ITEM_TYPES:
            raise DomainError(
                ITEM_INVALID,
                '非法明细类型 item_type=%r（允许 %s）' % (item_type, list(ITEM_TYPES)), 422)
        if target_entity not in TARGET_ENTITIES:
            raise DomainError(
                ITEM_INVALID, '非法 target_entity=%r' % (target_entity,), 422)
        scope = adjustment.get('scope_entities') or 'org'
        if scope != 'mixed' and target_entity != scope:
            raise DomainError(
                ITEM_INVALID,
                'target_entity=%r 超出调整单范围 scope_entities=%r' % (
                    target_entity, scope), 422)
        if isinstance(target_id, bool) or (
                target_id is not None and not isinstance(target_id, int)):
            raise DomainError(ITEM_INVALID, 'target_id 必须为整数或空', 422)
        raw = self._parse_payload_value(payload)
        if item_type == 'create_org':
            if target_id is not None:
                raise DomainError(ITEM_INVALID, 'create_org 的 target_id 必须为空', 422)
            normalized = self._normalize_payload(
                item_type, target_entity, raw, existing_snapshot=None)
        else:
            if target_id is None:
                raise DomainError(
                    ITEM_INVALID, '%s 明细必须指定 target_id' % item_type, 422)
            existing = self._snapshot_for_existing(target_entity, target_id)
            normalized = self._normalize_payload(
                item_type, target_entity, raw, existing_snapshot=existing,
                target_id=target_id)
        now = self._now()
        cols = self._columns(ITEM_TABLE)
        values = {
            'adjustment_id': adjustment_id,
            'item_type': item_type,
            'target_entity': target_entity,
            'target_id': target_id,
            'payload_json': json.dumps(normalized, ensure_ascii=False, sort_keys=True),
            'before_json': None,
            'status': 'pending',
            'error_message': None,
            'applied_at': None,
            'created_at': now,
            'updated_at': now,
            'tenant_id': adjustment.get('tenant_id') or 1,
        }
        insert_cols = [col for col in values if col in cols]
        cursor = self.ds.execute(
            'INSERT INTO org_adjustment_items ({0}) VALUES ({1})'.format(
                ', '.join(insert_cols),
                ', '.join('?' for _ in insert_cols)),
            [values[col] for col in insert_cols])
        return self._get_item(cursor.lastrowid)

    # ------------------------------------------------------------------
    # 明细载荷校验/归一
    # ------------------------------------------------------------------

    @staticmethod
    def _parse_payload_value(payload: Any) -> Dict[str, Any]:
        if payload is None:
            return {}
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except Exception:
                raise DomainError(ITEM_INVALID, 'payload 不是合法 JSON', 422)
        if not isinstance(payload, dict):
            raise DomainError(ITEM_INVALID, 'payload 必须为对象', 422)
        return dict(payload)

    def _parse_payload(self, item: Dict[str, Any]) -> Dict[str, Any]:
        raw = item.get('payload_json')
        if not raw:
            return {}
        try:
            data = json.loads(raw)
        except Exception:
            raise DomainError(
                ITEM_INVALID, '明细 %r payload_json 损坏' % (item.get('id'),), 422)
        if not isinstance(data, dict):
            raise DomainError(
                ITEM_INVALID, '明细 %r payload 非对象' % (item.get('id'),), 422)
        return data

    @staticmethod
    def _require_non_empty_str(payload: Mapping[str, Any], key: str) -> str:
        value = payload.get(key)
        if not isinstance(value, str) or not value.strip():
            raise DomainError(ITEM_INVALID, 'payload.%s 必须为非空字符串' % key, 422)
        return value.strip()

    @staticmethod
    def _optional_int(payload: Mapping[str, Any], key: str) -> Optional[int]:
        if key not in payload:
            return None
        value = payload.get(key)
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, int):
            raise DomainError(ITEM_INVALID, 'payload.%s 必须为整数或空' % key, 422)
        return value

    def _validate_manager_ref(self, value: Any) -> Optional[int]:
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, int):
            raise DomainError(
                ITEM_INVALID, 'manager_ref 必须为员工/岗位引用整数或空，不接受自由文本', 422)
        return value

    def _validate_manager_projection(self, entity: str, target_id: Optional[int],
                                     manager_ref: Optional[int]) -> None:
        """manager_ref 只能来自 org_role_assignment 当前主负责人（真源），不接受自由值。"""
        if not self._table_exists('org_role_assignments'):
            return
        if target_id is None:
            if manager_ref is not None:
                raise DomainError(
                    ITEM_INVALID,
                    '新组织负责人须创建后经 org_role_assignment 分配，不得随创建直填', 422)
            return
        role_code = org_domain.get_org_role_policy().get('manager_code')
        assignee_type = 'user' if entity == 'org' else 'employee'
        rows = self.ds.execute(
            "SELECT assignee_id FROM org_role_assignments WHERE org_entity = ? "
            "AND org_id = ? AND role_code = ? AND status = 'active' "
            'AND is_primary = 1 AND effective_to IS NULL AND assignee_type = ?',
            [entity, target_id, role_code, assignee_type]).fetchall()
        current = rows[0][0] if rows else None
        if manager_ref is None:
            if current is not None:
                raise DomainError(
                    ITEM_INVALID,
                    '组织 %s#%s 存在生效主负责人分派 %r，须先结束 org_role_assignment' % (
                        entity, target_id, current), 422)
            return
        if current != manager_ref:
            raise DomainError(
                ITEM_INVALID,
                'manager_ref=%r 与组织 %s#%s 的 org_role_assignment 主负责人 %r 不一致' % (
                    manager_ref, entity, target_id, current), 422)

    def _validate_unit_subtype(self, subtype: Any) -> str:
        allowed = self._org_unit_subtypes()
        if not subtype or subtype not in allowed:
            raise DomainError(
                'ORG_SUBTYPE_INVALID',
                'org_unit 非法子类型 %r（允许 %s）' % (subtype, allowed), 422)
        return subtype

    def _validate_status(self, value: Any) -> str:
        if value not in ORG_STATUSES:
            raise DomainError(
                ITEM_INVALID, '非法组织状态 %r（允许 %s）' % (value, list(ORG_STATUSES)), 422)
        return value

    def _normalize_org_classification(self, payload: Dict[str, Any],
                                      existing_snapshot: Optional[Dict[str, Any]],
                                      require: bool) -> None:
        has_any = any(key in payload for key in
                      ('org_kind', 'org_subtype', 'org_type'))
        if not has_any and not require:
            payload.pop('org_type', None)
            return
        kind = payload.get('org_kind')
        subtype = payload.get('org_subtype')
        org_type = payload.get('org_type')
        if existing_snapshot:
            if kind is None:
                kind = existing_snapshot.get('org_kind')
            if subtype is None and org_type is None:
                subtype = existing_snapshot.get('org_subtype')
        if kind is None and org_type is not None:
            inferred = org_domain.infer_classification_from_legacy(org_type)
            kind, subtype = inferred['kind'], inferred['subtype']
            org_type = None
        if org_type is not None and subtype is not None and existing_snapshot is None:
            raise DomainError(
                'ORG_SUBTYPE_MISMATCH',
                '不得同时提供 org_subtype 与 org_type', 422)
        result = org_domain.validate_org_classification(
            kind, subtype, org_type, entity_store='org')
        payload['org_kind'] = result['kind']
        payload['org_subtype'] = result['subtype']
        payload.pop('org_type', None)

    def _normalize_payload(self, item_type: str, entity: str,
                           payload: Dict[str, Any],
                           existing_snapshot: Optional[Dict[str, Any]],
                           target_id: Optional[int] = None) -> Dict[str, Any]:
        data = dict(payload)
        if item_type == 'create_org':
            allowed = CREATE_PAYLOAD_KEYS[entity]
            extra = set(data) - allowed
            if extra:
                raise DomainError(
                    ITEM_INVALID, 'create_org 未知载荷键: %s' % sorted(extra), 422)
            data['code'] = self._require_non_empty_str(data, 'code')
            data['name'] = self._require_non_empty_str(data, 'name')
            data['status'] = self._validate_status(data.get('status') or 'active')
            if 'parent_id' in data and 'parent_code' in data:
                raise DomainError(
                    ITEM_INVALID, '不得同时提供 parent_id 与 parent_code', 422)
            if 'parent_id' in data:
                data['parent_id'] = self._optional_int(data, 'parent_id')
            if 'parent_code' in data and data['parent_code'] is not None:
                data['parent_code'] = self._require_non_empty_str(data, 'parent_code')
            if 'manager_ref' in data or entity == 'org':
                data['manager_ref'] = self._validate_manager_ref(
                    self._optional_int(data, 'manager_ref'))
                self._validate_manager_projection(entity, None, data['manager_ref'])
            if entity == 'org':
                self._normalize_org_classification(data, None, require=True)
            else:
                subtype = data.get('org_type') or data.get('org_subtype')
                data['org_type'] = self._validate_unit_subtype(subtype)
                data.pop('org_subtype', None)
                legal = self._optional_int(data, 'legal_entity_id')
                if legal is not None and not self._is_legal_entity(legal):
                    raise DomainError(
                        ITEM_INVALID,
                        'org_unit.legal_entity_id=%r 不是 legal_entity 组织' % (legal,), 422)
                data['legal_entity_id'] = legal
                data['security_org_id'] = self._optional_int(data, 'security_org_id')
            return data
        if item_type == 'update_org':
            allowed = UPDATE_PAYLOAD_KEYS[entity]
            extra = set(data) - allowed
            if extra:
                raise DomainError(
                    ITEM_INVALID, 'update_org 未知载荷键: %s' % sorted(extra), 422)
            if not data:
                raise DomainError(ITEM_INVALID, 'update_org 至少需要一个字段', 422)
            if 'code' in data:
                data['code'] = self._require_non_empty_str(data, 'code')
            if 'name' in data:
                data['name'] = self._require_non_empty_str(data, 'name')
            if 'status' in data:
                data['status'] = self._validate_status(data['status'])
            if 'parent_id' in data and 'parent_code' in data:
                raise DomainError(
                    ITEM_INVALID, '不得同时提供 parent_id 与 parent_code', 422)
            if 'parent_id' in data:
                data['parent_id'] = self._optional_int(data, 'parent_id')
            if 'parent_code' in data and data['parent_code'] is not None:
                data['parent_code'] = self._require_non_empty_str(data, 'parent_code')
            if 'manager_ref' in data:
                data['manager_ref'] = self._validate_manager_ref(data['manager_ref'])
                self._validate_manager_projection(entity, target_id, data['manager_ref'])
            if entity == 'org':
                self._normalize_org_classification(data, existing_snapshot, require=False)
            else:
                if 'org_type' in data or 'org_subtype' in data:
                    subtype = data.get('org_type') or data.get('org_subtype')
                    data['org_type'] = self._validate_unit_subtype(subtype)
                    data.pop('org_subtype', None)
            return data
        if item_type == 'deactivate_org' or item_type == 'activate_org':
            if data:
                raise DomainError(
                    ITEM_INVALID, '%s 不接受载荷字段' % item_type, 422)
            return {}
        if item_type == 'move_parent':
            extra = set(data) - {'parent_id', 'parent_code'}
            if extra:
                raise DomainError(
                    ITEM_INVALID, 'move_parent 未知载荷键: %s' % sorted(extra), 422)
            if 'parent_id' in data and 'parent_code' in data:
                raise DomainError(
                    ITEM_INVALID, '不得同时提供 parent_id 与 parent_code', 422)
            if 'parent_id' not in data and 'parent_code' not in data:
                raise DomainError(
                    ITEM_INVALID, 'move_parent 需要 parent_id 或 parent_code', 422)
            if 'parent_id' in data:
                data['parent_id'] = self._optional_int(data, 'parent_id')
            if data.get('parent_code') is not None:
                data['parent_code'] = self._require_non_empty_str(data, 'parent_code')
            return data
        if item_type == 'change_manager':
            extra = set(data) - {'manager_ref'}
            if extra:
                raise DomainError(
                    ITEM_INVALID, 'change_manager 未知载荷键: %s' % sorted(extra), 422)
            if 'manager_ref' not in data:
                raise DomainError(ITEM_INVALID, 'change_manager 需要 manager_ref', 422)
            data['manager_ref'] = self._validate_manager_ref(data['manager_ref'])
            self._validate_manager_projection(entity, target_id, data['manager_ref'])
            return data
        if item_type == 'change_subtype':
            allowed = CHANGE_SUBTYPE_KEYS[entity]
            extra = set(data) - allowed
            if extra:
                raise DomainError(
                    ITEM_INVALID, 'change_subtype 未知载荷键: %s' % sorted(extra), 422)
            if not data:
                raise DomainError(
                    ITEM_INVALID, 'change_subtype 至少需要一个分类字段', 422)
            if entity == 'org':
                self._normalize_org_classification(data, existing_snapshot, require=True)
            else:
                subtype = data.get('org_type') or data.get('org_subtype')
                data['org_type'] = self._validate_unit_subtype(subtype)
                data.pop('org_subtype', None)
            return data
        if item_type == 'publish_hierarchy':
            extra = set(data) - {'version_id'}
            if extra:
                raise DomainError(
                    ITEM_INVALID, 'publish_hierarchy 未知载荷键: %s' % sorted(extra), 422)
            version_id = self._optional_int(data, 'version_id')
            if version_id is None:
                raise DomainError(
                    ITEM_INVALID, 'publish_hierarchy 需要 version_id', 422)
            data['version_id'] = version_id
            return data
        raise DomainError(ITEM_INVALID, '未知明细类型: %r' % (item_type,), 422)

    def _is_legal_entity(self, org_id: int) -> bool:
        if not self._table_exists('orgs'):
            return False
        cols = self._columns('orgs')
        if 'org_kind' not in cols:
            return False
        params: List[Any] = [org_id]
        sql = 'SELECT org_kind FROM orgs WHERE id = ?' + self._tenant_clause('orgs', params)
        row = self.ds.execute(sql, params).fetchone()
        return bool(row and row[0] == org_function.LEGAL_ENTITY)

    def _snapshot_for_existing(self, entity: str, target_id: int) -> Dict[str, Any]:
        table = ENTITY_TABLES[entity]
        if not self._table_exists(table):
            raise DomainError(ITEM_INVALID, '缺少实体表 %s' % table, 422)
        params: List[Any] = [target_id]
        sql = 'SELECT * FROM {0} WHERE id = ?'.format(table) + self._tenant_clause(
            table, params)
        rows = self._rows_to_dicts(self.ds.execute(sql, params))
        if not rows:
            raise DomainError(
                ITEM_INVALID,
                '目标组织不存在: %s#%r' % (entity, target_id), 422)
        return self._row_to_snapshot(entity, rows[0])

    @staticmethod
    def _row_to_snapshot(entity: str, row: Dict[str, Any]) -> Dict[str, Any]:
        if entity == 'org':
            return {
                'code': row.get('code'),
                'name': row.get('name'),
                'parent_id': row.get('parent_id'),
                'status': row.get('status'),
                'org_kind': row.get('org_kind'),
                'org_subtype': row.get('org_subtype'),
                'manager_ref': row.get('manager_id'),
            }
        return {
            'code': row.get('code'),
            'name': row.get('name'),
            'parent_id': row.get('parent_id'),
            'status': row.get('status'),
            'org_kind': None,
            'org_subtype': row.get('org_type'),
            'manager_ref': row.get('manager_employee_id'),
        }

    # ------------------------------------------------------------------
    # 同单校验
    # ------------------------------------------------------------------

    def _validate_same_adjustment(self, adjustment: Dict[str, Any]) -> None:
        adjustment_id = adjustment.get('id')
        items = self._load_items(adjustment_id)
        if not items:
            raise DomainError(ITEM_INVALID, '调整单至少需要一条调整明细', 422)
        scope = adjustment.get('scope_entities') or 'org'
        if scope != 'mixed':
            mismatched = [item['id'] for item in items
                          if item.get('target_entity') != scope]
            if mismatched:
                raise DomainError(
                    ITEM_INVALID,
                    '明细目标实体超出调整单范围 scope_entities=%r: %s' % (
                        scope, mismatched), 422)
        created_codes: Dict[str, Dict[str, int]] = {}
        seen_pairs = set()
        active_flags: Dict[Tuple[str, int], str] = {}
        snapshots: Dict[Tuple[str, int], Dict[str, Any]] = {}
        for item in items:
            item_id = item.get('id')
            item_type = item.get('item_type')
            entity = item.get('target_entity')
            if item_type not in ITEM_TYPES or entity not in TARGET_ENTITIES:
                raise DomainError(
                    ITEM_INVALID, '明细 %r 类型/实体非法' % (item_id,), 422)
            payload = self._parse_payload(item)
            existing_snapshot = None
            if item_type == 'create_org':
                if item.get('target_id') is not None:
                    raise DomainError(
                        ITEM_INVALID, 'create_org 明细 %r 不应有 target_id' % (item_id,), 422)
                normalized = self._normalize_payload(
                    item_type, entity, payload, existing_snapshot=None)
                code = normalized['code']
                codes = created_codes.setdefault(entity, {})
                if code in codes:
                    raise DomainError(
                        ITEM_INVALID,
                        '同单重复创建 %s code=%r（明细 %r 与 %r）' % (
                            entity, code, codes[code], item_id), 422)
                self._check_parent_code_reference(
                    entity, normalized, created_codes, item_id)
                codes[code] = item_id
                parent = normalized.get('parent_id')
                if normalized.get('parent_code'):
                    parent = ('new', codes[normalized['parent_code']])
                self._validate_parent_target(
                    entity, parent, item_id, created_codes,
                    allow_new=True, normalized=normalized)
                snapshots[(entity, ('new', item_id))] = normalized
                continue
            target_id = item.get('target_id')
            if target_id is None:
                raise DomainError(
                    ITEM_INVALID, '明细 %r (%s) 缺少 target_id' % (item_id, item_type), 422)
            existing_snapshot = self._snapshot_for_existing(entity, target_id)
            normalized = self._normalize_payload(
                item_type, entity, payload, existing_snapshot=existing_snapshot,
                target_id=target_id)
            key = (entity, target_id)
            if item_type != 'publish_hierarchy':
                pair = (key, item_type)
                if pair in seen_pairs:
                    raise DomainError(
                        ITEM_INVALID,
                        '同单对同一目标 %s#%s 重复明细类型 %s' % (
                            entity, target_id, item_type), 422)
                seen_pairs.add(pair)
            if item_type in ('deactivate_org', 'activate_org'):
                other = 'activate_org' if item_type == 'deactivate_org' else 'deactivate_org'
                if active_flags.get(key) == other:
                    raise DomainError(
                        ITEM_INVALID,
                        '同单互斥动作: %s#%s 同时存在 %s 与 %s' % (
                            entity, target_id, item_type, other), 422)
                active_flags[key] = item_type
            if item_type in ('move_parent', 'update_org'):
                self._check_parent_code_reference(
                    entity, normalized, created_codes, item_id)
                if any(key_name in normalized for key_name in ('parent_id', 'parent_code')):
                    parent = normalized.get('parent_id')
                    if normalized.get('parent_code'):
                        parent = ('new', created_codes[entity][normalized['parent_code']])
                    self._validate_parent_target(
                        entity, parent, item_id, created_codes,
                        allow_new=True, normalized=normalized)
                    if isinstance(parent, int) and parent == target_id:
                        raise DomainError(
                            ITEM_INVALID,
                            '明细 %r 不能将组织设为自己的上级' % (item_id,), 422)
            if item_type == 'publish_hierarchy':
                self._validate_hierarchy_version_ref(item, normalized)
            snapshots[key] = normalized
        # 列出所有需要参与成环/深度校验的实体
        for entity in TARGET_ENTITIES:
            self._validate_tree(entity, items, created_codes)

    def _check_parent_code_reference(self, entity: str, normalized: Dict[str, Any],
                                     created_codes: Dict[str, Dict[str, int]],
                                     item_id: Any) -> None:
        code = normalized.get('parent_code')
        if not code:
            return
        codes = created_codes.get(entity) or {}
        if code not in codes:
            raise DomainError(
                ITEM_INVALID,
                '明细 %r 的 parent_code=%r 未在同单更早的 create_org 明细中出现' % (
                    item_id, code), 422)

    def _validate_parent_target(self, entity: str, parent: Any, item_id: Any,
                                created_codes: Dict[str, Dict[str, int]],
                                allow_new: bool = True,
                                normalized: Optional[Dict[str, Any]] = None) -> None:
        if parent is None:
            return
        if isinstance(parent, tuple):
            return  # parent_code 已校验指向同单创建项
        if isinstance(parent, bool) or not isinstance(parent, int):
            raise DomainError(
                ITEM_INVALID, '明细 %r 的 parent_id 必须为整数或空' % (item_id,), 422)
        if parent <= 0:
            raise DomainError(
                ITEM_INVALID, '明细 %r 的 parent_id 非法: %r' % (item_id, parent), 422)
        table = ENTITY_TABLES[entity]
        if not self._table_exists(table):
            return
        row = self.ds.execute(
            'SELECT id FROM {0} WHERE id = ?'.format(table), [parent]).fetchone()
        if not row:
            raise DomainError(
                ITEM_INVALID,
                '明细 %r 的上级组织不存在: %s#%s' % (item_id, entity, parent), 422)

    def _validate_hierarchy_version_ref(self, item: Dict[str, Any],
                                        normalized: Dict[str, Any]) -> None:
        version_id = normalized.get('version_id')
        if not self._table_exists('org_hierarchy_versions'):
            return
        row = self.ds.execute(
            'SELECT id, hierarchy_id, status, scope_entity FROM org_hierarchy_versions '
            'WHERE id = ?', [version_id]).fetchone() if 'scope_entity' in self._columns(
            'org_hierarchy_versions') else self.ds.execute(
            'SELECT id, hierarchy_id, status FROM org_hierarchy_versions WHERE id = ?',
            [version_id]).fetchone()
        if not row:
            raise DomainError(
                ITEM_INVALID,
                'publish_hierarchy 明细 %r 引用的层级版本不存在: %r' % (
                    item.get('id'), version_id), 422)
        if row[2] != 'draft':
            raise DomainError(
                ITEM_INVALID,
                'publish_hierarchy 仅接受 draft 版本（当前 %r）' % (row[2],), 422)
        if len(row) >= 4:
            def_cols = self._columns('org_hierarchy_defs')
            if 'scope_entity' in def_cols:
                def_row = self.ds.execute(
                    'SELECT scope_entity FROM org_hierarchy_defs WHERE id = ?',
                    [row[1]]).fetchone()
                if def_row and def_row[0] != item.get('target_entity'):
                    raise DomainError(
                        ITEM_INVALID,
                        'publish_hierarchy 目标实体 %r 与层级 scope_entity=%r 不一致' % (
                            item.get('target_entity'), def_row[0]), 422)

    def _validate_tree(self, entity: str, items: Sequence[Dict[str, Any]],
                       created_codes: Dict[str, Dict[str, int]]) -> None:
        table = ENTITY_TABLES[entity]
        if not self._table_exists(table):
            return
        cols = self._columns(table)
        if 'parent_id' not in cols:
            return
        parent_map: Dict[Any, Any] = {}
        for row in self.ds.execute('SELECT id, parent_id FROM {0}'.format(table)):
            parent_map[row[0]] = row[1]
        touched: List[Any] = []
        created_ids = {iid: code for code, iid in (created_codes.get(entity) or {}).items()}
        for item in items:
            if item.get('target_entity') != entity:
                continue
            item_id = item.get('id')
            item_type = item.get('item_type')
            payload = self._parse_payload(item)
            node = item.get('target_id')
            if item_type == 'create_org':
                node = ('new', item_id)
                parent_map[node] = None
            elif node not in parent_map:
                continue
            if item_type in ('create_org', 'update_org', 'move_parent'):
                if 'parent_id' in payload or 'parent_code' in payload:
                    parent = payload.get('parent_id')
                    if payload.get('parent_code'):
                        ref = (created_codes.get(entity) or {}).get(payload['parent_code'])
                        parent = ('new', ref) if ref is not None else None
                    parent_map[node] = parent
                    touched.append(node)
        all_nodes = set(parent_map) | set(touched)
        for node in all_nodes:
            self._check_cycle_and_depth(node, parent_map)

    @staticmethod
    def _check_cycle_and_depth(node: Any, parent_map: Dict[Any, Any]) -> None:
        seen = set()
        current = node
        depth = 0
        while current is not None:
            if current in seen:
                raise DomainError(
                    ITEM_INVALID,
                    '组织层级成环: 节点 %r 的上级链闭合' % (node,), 422)
            seen.add(current)
            depth += 1
            if depth > MAX_TREE_DEPTH:
                raise DomainError(
                    ITEM_INVALID,
                    '组织层级深度超过上限 %s: 节点 %r' % (MAX_TREE_DEPTH, node), 422)
            current = parent_map.get(current)
            if current is not None and current not in parent_map:
                break

    # ------------------------------------------------------------------
    # 状态流转
    # ------------------------------------------------------------------

    def _transition(self, adjustment: Dict[str, Any], action: str,
                    extra_fields: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        fields = dict(extra_fields or {})
        fields.pop('updated_at', None)
        try:
            apply_state(
                self.ds, 'org_adjustment', ADJUSTMENT_TABLE, action,
                adjustment.get('id'), extra_fields=fields, record=adjustment,
                error_factory=lambda exc: DomainError(
                    STATE_INVALID,
                    '调整单 %r 不允许动作 %r（当前状态 %r）: %s' % (
                        adjustment.get('adjustment_no'), action,
                        adjustment.get('status'), exc), 422))
        except DomainError:
            raise
        except Exception as exc:  # noqa: BLE001 - 统一映射状态机错误
            raise DomainError(
                STATE_INVALID,
                '调整单 %r 状态流转失败: %s' % (adjustment.get('id'), exc), 422)
        return self._get_adjustment(adjustment.get('id'))

    def submit(self, adjustment_id: Any, actor: Optional[Any] = None) -> Dict[str, Any]:
        self._assert_writable()
        self._ensure_tables(ADJUSTMENT_TABLE, ITEM_TABLE)
        adjustment = self._get_adjustment(adjustment_id)
        if adjustment.get('status') != 'draft':
            raise DomainError(
                STATE_INVALID,
                '仅 draft 状态可提交（当前 %r）' % (adjustment.get('status'),), 422)
        self._validate_same_adjustment(adjustment)
        return self._transition(
            adjustment, 'submit',
            {'submitted_by': actor, 'submitted_at': self._now()})

    def approve(self, adjustment_id: Any, actor: Optional[Any] = None) -> Dict[str, Any]:
        self._assert_writable()
        self._ensure_tables(ADJUSTMENT_TABLE, ITEM_TABLE)
        adjustment = self._get_adjustment(adjustment_id)
        if adjustment.get('status') != 'submitted':
            raise DomainError(
                STATE_INVALID,
                '仅 submitted 状态可审批（当前 %r）' % (adjustment.get('status'),), 422)
        self._validate_same_adjustment(adjustment)
        return self._transition(
            adjustment, 'approve',
            {'approved_by': actor, 'approved_at': self._now()})

    def cancel(self, adjustment_id: Any, actor: Optional[Any] = None,
               reason: Optional[str] = None) -> Dict[str, Any]:
        self._assert_writable()
        self._ensure_tables(ADJUSTMENT_TABLE)
        adjustment = self._get_adjustment(adjustment_id)
        if adjustment.get('status') not in ('draft', 'submitted', 'approved'):
            raise DomainError(
                STATE_INVALID,
                '仅 draft/submitted/approved 可取消（当前 %r）' % (
                    adjustment.get('status'),), 422)
        fields: Dict[str, Any] = {}
        if reason:
            old = adjustment.get('reason') or ''
            note = '取消原因: %s' % reason
            fields['reason'] = ('%s\n%s' % (old, note)) if old else note
        return self._transition(adjustment, 'cancel', fields)

    # ------------------------------------------------------------------
    # 生效应用
    # ------------------------------------------------------------------

    def publish(self, adjustment_id: Any, actor: Optional[Any] = None,
                as_of: Optional[Any] = None) -> Dict[str, Any]:
        self._assert_writable()
        self._ensure_tables(ADJUSTMENT_TABLE, ITEM_TABLE, VERSION_TABLE)
        adjustment = self._get_adjustment(adjustment_id)
        if adjustment.get('status') != 'approved':
            raise DomainError(
                STATE_INVALID,
                '仅 approved 状态可发布生效（当前 %r）' % (adjustment.get('status'),), 422)
        if not org_adjustment_scope.is_effective(adjustment.get('effective_date'), as_of):
            raise DomainError(
                NOT_EFFECTIVE,
                '调整单 %s 生效日 %s 晚于基准日 %s，不能提前生效' % (
                    adjustment.get('adjustment_no'),
                    str(adjustment.get('effective_date'))[:10],
                    org_adjustment_scope.today(as_of).isoformat()), 422)
        return self._apply_adjustment(adjustment, actor=actor, as_of=as_of)

    def apply_due_adjustments(self, as_of: Optional[Any] = None,
                              actor: Optional[Any] = None) -> Dict[str, Any]:
        self._assert_writable()
        self._ensure_tables(ADJUSTMENT_TABLE, ITEM_TABLE, VERSION_TABLE)
        today = org_adjustment_scope.today(as_of)
        point = today.isoformat()
        params: List[Any] = [(today + timedelta(days=1)).isoformat()]
        sql = ("SELECT * FROM org_adjustments WHERE status = 'approved' "
               "AND effective_date < ?")
        sql += self._tenant_clause(ADJUSTMENT_TABLE, params)
        sql += ' ORDER BY effective_date, id'
        due = self._rows_to_dicts(self.ds.execute(sql, params))
        applied: List[Any] = []
        failed: List[Dict[str, Any]] = []
        for adjustment in due:
            try:
                self._apply_adjustment(adjustment, actor=actor, as_of=as_of)
                applied.append(adjustment.get('id'))
            except DomainError as exc:
                if exc.code != APPLY_FAILED:
                    raise
                failed.append({
                    'adjustment_id': adjustment.get('id'),
                    'adjustment_no': adjustment.get('adjustment_no'),
                    'error': exc.message if hasattr(exc, 'message') else str(exc),
                })
        return {
            'as_of': point,
            'due_count': len(due),
            'applied': applied,
            'failed': failed,
        }

    def _apply_adjustment(self, adjustment: Dict[str, Any],
                          actor: Optional[Any] = None,
                          as_of: Optional[Any] = None) -> Dict[str, Any]:
        adjustment_id = adjustment.get('id')
        now = self._now()
        current_item: Optional[Dict[str, Any]] = None
        # [OD-P3 修复] 真实服务端为 DELETE 日志 + 写队列：未进入事务时裸 SAVEPOINT 会被
        #   当作读语句路由到读连接，与写队列的写连接互锁（60s 超时，整单回滚失效）。
        #   统一用 ds.transaction() 包裹，使 SAVEPOINT/读写都落在同一写连接；
        #   测试用裸 sqlite 连接无 transaction()，用 nullcontext 保持原 SAVEPOINT 语义。
        tx_factory = getattr(self.ds, 'transaction', None)
        ctx = tx_factory() if callable(tx_factory) else nullcontext()
        failure_error: Optional[DomainError] = None
        failure_cause: Optional[Exception] = None
        with ctx:
            self.ds.execute('SAVEPOINT org_adjustment_apply')
            try:
                self._validate_same_adjustment(adjustment)
                items = self._load_items(adjustment_id)
                items = [item for item in items if item.get('status') != 'skipped']
                if not items:
                    raise DomainError(ITEM_INVALID, '调整单没有可应用明细', 422)
                self.ds.execute(
                    "UPDATE org_adjustment_items SET status = 'pending', "
                    "error_message = NULL, applied_at = NULL, updated_at = ? "
                    "WHERE adjustment_id = ?", [now, adjustment_id])
                created: Dict[Tuple[str, str], int] = {}
                for item in items:
                    current_item = item
                    result = self._apply_item(adjustment, item, created)
                    before_json = json.dumps(
                        result.get('before'), ensure_ascii=False, sort_keys=True
                    ) if result.get('before') is not None else None
                    self.ds.execute(
                        "UPDATE org_adjustment_items SET target_id = COALESCE(?, target_id), "
                        "before_json = ?, status = 'applied', error_message = NULL, "
                        "applied_at = ?, updated_at = ? WHERE id = ?",
                        [result.get('target_id'), before_json, now, now, item.get('id')])
                current_item = None
                fields = {'published_by': actor, 'published_at': now}
                apply_state(
                    self.ds, 'org_adjustment', ADJUSTMENT_TABLE, 'publish', adjustment_id,
                    extra_fields=fields, record=adjustment,
                    error_factory=lambda exc: DomainError(
                        STATE_INVALID,
                        '调整单 %r 发布状态迁移失败: %s' % (adjustment_id, exc), 422))
                self.ds.execute('RELEASE SAVEPOINT org_adjustment_apply')
            except Exception as exc:  # noqa: BLE001 - 整单回滚并登记失败
                self.ds.execute('ROLLBACK TO SAVEPOINT org_adjustment_apply')
                self.ds.execute('RELEASE SAVEPOINT org_adjustment_apply')
                if isinstance(exc, DomainError) and exc.code == STATE_INVALID:
                    latest = self._find_adjustment(adjustment_id)
                    if latest and latest.get('status') == 'published':
                        return latest
                self._record_apply_failure(
                    adjustment_id, current_item, exc, now)
                failure_cause = exc
                if isinstance(exc, DomainError) and exc.code == STATE_INVALID:
                    failure_error = DomainError(
                        STATE_INVALID,
                        '调整单 %r 发布失败（状态可能已变化）: %s' % (adjustment_id, exc), 422)
                else:
                    failure_error = DomainError(
                        APPLY_FAILED,
                        '调整单 %s 生效失败，整单已回滚: %s' % (
                            adjustment.get('adjustment_no'), exc), 422)
        if failure_error is not None:
            raise failure_error from failure_cause
        return self._get_adjustment(adjustment_id)

    def _record_apply_failure(self, adjustment_id: Any,
                              failing_item: Optional[Dict[str, Any]],
                              exc: Exception, now: str) -> None:
        message = str(exc)
        item_cols = self._columns(ITEM_TABLE)
        if 'updated_at' in item_cols:
            self.ds.execute(
                "UPDATE org_adjustment_items SET status = 'pending', "
                "error_message = NULL, applied_at = NULL, updated_at = ? "
                "WHERE adjustment_id = ?", [now, adjustment_id])
        else:
            self.ds.execute(
                "UPDATE org_adjustment_items SET status = 'pending', "
                "error_message = NULL, applied_at = NULL WHERE adjustment_id = ?",
                [adjustment_id])
        if failing_item is not None and 'error_message' in item_cols:
            self.ds.execute(
                "UPDATE org_adjustment_items SET status = 'failed', "
                "error_message = ?, updated_at = ? WHERE id = ?",
                [message[:2000], now, failing_item.get('id')])
        elif failing_item is not None:
            self.ds.execute(
                "UPDATE org_adjustment_items SET status = 'failed', error_message = ? "
                "WHERE id = ?", [message[:2000], failing_item.get('id')])
        adj_cols = self._columns(ADJUSTMENT_TABLE)
        assignments = ['retry_count = COALESCE(retry_count, 0) + 1']
        params: List[Any] = []
        if 'last_error' in adj_cols:
            assignments.append('last_error = ?')
            params.append(message[:2000])
        if 'last_attempt_at' in adj_cols:
            assignments.append('last_attempt_at = ?')
            params.append(now)
        if 'updated_at' in adj_cols:
            assignments.append('updated_at = ?')
            params.append(now)
        params.append(adjustment_id)
        self.ds.execute(
            'UPDATE org_adjustments SET %s WHERE id = ?' % ', '.join(assignments),
            params)

    # ------------------------------------------------------------------
    # 明细应用（单事务内由 _apply_adjustment 调用）
    # ------------------------------------------------------------------

    def _resolve_parent_id(self, entity: str, payload: Dict[str, Any],
                           created: Dict[Tuple[str, str], int]) -> Optional[int]:
        if payload.get('parent_code'):
            code = payload['parent_code']
            key = (entity, code)
            if key not in created:
                raise DomainError(
                    ITEM_INVALID,
                    'parent_code=%r 未在同单创建（%s）' % (code, entity), 422)
            return created[key]
        return payload.get('parent_id')

    def _check_no_cycle(self, entity: str, target_id: int,
                        new_parent_id: Optional[int]) -> None:
        if new_parent_id is None:
            return
        if new_parent_id == target_id:
            raise DomainError(ITEM_INVALID, '组织不能作为自己的上级', 422)
        table = ENTITY_TABLES[entity]
        current = new_parent_id
        visited = set()
        while current is not None:
            if current == target_id:
                raise DomainError(
                    ITEM_INVALID,
                    '调整上级后将成环: %s#%s -> %s#%s' % (
                        entity, target_id, entity, new_parent_id), 422)
            if current in visited:
                break
            visited.add(current)
            row = self.ds.execute(
                'SELECT parent_id FROM {0} WHERE id = ?'.format(table),
                [current]).fetchone()
            current = row[0] if row else None

    def _apply_item(self, adjustment: Dict[str, Any], item: Dict[str, Any],
                    created: Dict[Tuple[str, str], int]) -> Dict[str, Any]:
        item_type = item.get('item_type')
        entity = item.get('target_entity')
        payload = self._normalize_payload(
            item_type, entity, self._parse_payload(item),
            existing_snapshot=(self._snapshot_for_existing(entity, item.get('target_id'))
                               if item_type != 'create_org' and item_type != 'publish_hierarchy'
                               else None),
            target_id=item.get('target_id'))
        if item_type == 'publish_hierarchy':
            return self._apply_publish_hierarchy(adjustment, item, payload)
        if item_type == 'create_org':
            return self._apply_create_org(adjustment, item, entity, payload, created)
        target_id = item.get('target_id')
        before = self._snapshot_for_existing(entity, target_id)
        after = dict(before)
        if item_type == 'update_org':
            for key, value in payload.items():
                if key == 'parent_code':
                    continue
                if key == 'parent_id':
                    if payload.get('parent_code'):
                        continue
                    parent = value
                    self._check_no_cycle(entity, target_id, parent)
                    after['parent_id'] = parent
                    continue
                if key == 'org_type' and entity == 'org_unit':
                    after['org_subtype'] = value
                    continue
                after[key] = value
            if 'parent_code' in payload and payload.get('parent_code'):
                parent = self._resolve_parent_id(entity, payload, created)
                self._check_no_cycle(entity, target_id, parent)
                after['parent_id'] = parent
        elif item_type == 'deactivate_org':
            after['status'] = 'inactive'
        elif item_type == 'activate_org':
            after['status'] = 'active'
        elif item_type == 'move_parent':
            parent = self._resolve_parent_id(entity, payload, created)
            self._check_no_cycle(entity, target_id, parent)
            after['parent_id'] = parent
        elif item_type == 'change_manager':
            after['manager_ref'] = payload.get('manager_ref')
        elif item_type == 'change_subtype':
            if entity == 'org':
                after['org_kind'] = payload.get('org_kind')
                after['org_subtype'] = payload.get('org_subtype')
            else:
                after['org_subtype'] = payload.get('org_type')
        else:
            raise DomainError(ITEM_INVALID, '未知明细类型: %r' % (item_type,), 422)
        self._validate_final_snapshot(entity, after)
        self._write_version(entity, target_id, after, adjustment, item,
                            before=before)
        self._sync_current_row(entity, target_id, after)
        return {'target_id': target_id, 'before': before}

    def _validate_final_snapshot(self, entity: str, snapshot: Dict[str, Any]) -> None:
        if not snapshot.get('code') or not snapshot.get('name'):
            raise DomainError(ITEM_INVALID, '组织编码/名称不能为空', 422)
        if snapshot.get('status') not in ORG_STATUSES:
            raise DomainError(
                ITEM_INVALID, '非法组织状态 %r' % (snapshot.get('status'),), 422)
        if entity == 'org':
            org_domain.validate_org_classification(
                snapshot.get('org_kind'), snapshot.get('org_subtype'))
        else:
            self._validate_unit_subtype(snapshot.get('org_subtype'))

    def _apply_create_org(self, adjustment: Dict[str, Any], item: Dict[str, Any],
                          entity: str, payload: Dict[str, Any],
                          created: Dict[Tuple[str, str], int]) -> Dict[str, Any]:
        table = ENTITY_TABLES[entity]
        cols = self._columns(table)
        if not cols:
            raise DomainError(ITEM_INVALID, '缺少实体表 %s' % table, 422)
        parent_id = self._resolve_parent_id(entity, payload, created)
        if parent_id is not None:
            row = self.ds.execute(
                'SELECT id FROM {0} WHERE id = ?'.format(table), [parent_id]).fetchone()
            if not row:
                raise DomainError(
                    ITEM_INVALID, '上级组织不存在: %s#%s' % (entity, parent_id), 422)
        code = payload['code']
        name = payload['name']
        status = payload.get('status') or 'active'
        manager_ref = payload.get('manager_ref')
        now = self._now()
        values: Dict[str, Any] = {
            'code': code,
            'name': name,
            'parent_id': parent_id,
            'status': status,
            'tenant_id': adjustment.get('tenant_id') or self._tenant_id(),
        }
        if entity == 'org':
            classification = org_domain.validate_org_classification(
                payload.get('org_kind'), payload.get('org_subtype'))
            values['org_kind'] = classification['kind']
            values['org_subtype'] = classification['subtype']
            values['org_type'] = classification['org_type']
            if 'manager_id' in cols:
                values['manager_id'] = manager_ref
            if 'description' in cols and payload.get('description') is not None:
                values['description'] = payload.get('description')
            if 'created_at' in cols:
                values['created_at'] = now
            snapshot = {
                'code': code, 'name': name, 'parent_id': parent_id,
                'status': status, 'org_kind': classification['kind'],
                'org_subtype': classification['subtype'], 'manager_ref': manager_ref,
            }
        else:
            subtype = self._validate_unit_subtype(
                payload.get('org_type') or payload.get('org_subtype'))
            values['org_type'] = subtype
            if 'manager_employee_id' in cols:
                values['manager_employee_id'] = manager_ref
            if 'legal_entity_id' in cols:
                values['legal_entity_id'] = payload.get('legal_entity_id')
            if 'security_org_id' in cols:
                values['security_org_id'] = payload.get('security_org_id')
            snapshot = {
                'code': code, 'name': name, 'parent_id': parent_id,
                'status': status, 'org_kind': self._org_unit_kind(),
                'org_subtype': subtype, 'manager_ref': manager_ref,
            }
        insert_cols = [col for col in values if col in cols]
        cursor = self.ds.execute(
            'INSERT INTO {0} ({1}) VALUES ({2})'.format(
                table, ', '.join(insert_cols),
                ', '.join('?' for _ in insert_cols)),
            [values[col] for col in insert_cols])
        new_id = cursor.lastrowid
        created[(entity, code)] = new_id
        self._write_version(entity, new_id, snapshot, adjustment, item, before=None)
        return {'target_id': new_id, 'before': None}

    def _write_version(self, entity: str, org_id: int, snapshot: Dict[str, Any],
                       adjustment: Dict[str, Any], item: Dict[str, Any],
                       before: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        effective_from = org_adjustment_scope.iso_date(adjustment.get('effective_date'))
        tenant_id = adjustment.get('tenant_id') or self._tenant_id()
        if entity == 'org_unit' and not snapshot.get('org_kind'):
            snapshot = dict(snapshot)
            snapshot['org_kind'] = self._org_unit_kind()
        latest_rows = self._rows_to_dicts(self.ds.execute(
            'SELECT * FROM org_entity_versions WHERE org_entity = ? AND org_id = ? '
            'ORDER BY version_no DESC LIMIT 1', [entity, org_id]))
        latest_row: Optional[Dict[str, Any]] = latest_rows[0] if latest_rows else None
        same_adjustment_version = False
        if latest_row is not None:
            latest_from = str(latest_row.get('effective_from') or '')[:10]
            if (latest_row.get('adjustment_id') == adjustment.get('id')
                    and latest_from == effective_from):
                # 同单多条明细命中同一组织：合并到同一版本快照，不重复开区间
                same_adjustment_version = True
                self.ds.execute(
                    'UPDATE org_entity_versions SET code = ?, name = ?, org_kind = ?, '
                    'org_subtype = ?, parent_id = ?, status = ?, manager_ref = ?, '
                    'updated_at = ? WHERE id = ?',
                    [snapshot.get('code'), snapshot.get('name'),
                     snapshot.get('org_kind'), snapshot.get('org_subtype'),
                     snapshot.get('parent_id'), snapshot.get('status'),
                     snapshot.get('manager_ref'), self._now(),
                     latest_row.get('id')])
            else:
                if effective_from <= latest_from:
                    raise DomainError(
                        ITEM_INVALID,
                        '生效日 %s 必须晚于组织 %s#%s 当前开放版本起始日 %s' % (
                            effective_from, entity, org_id, latest_from), 422)
                if latest_row.get('effective_to') is None:
                    self.ds.execute(
                        'UPDATE org_entity_versions SET effective_to = ?, updated_at = ? '
                        'WHERE id = ?',
                        [effective_from, self._now(), latest_row.get('id')])
            version_no = int(latest_row.get('version_no') or 0) + 1
        else:
            version_no = 1
        if same_adjustment_version:
            return {
                'id': latest_row.get('id'),
                'version_no': latest_row.get('version_no'),
                'effective_from': effective_from,
                'effective_to': None,
                'merged': True,
            }
        cols = self._columns(VERSION_TABLE)
        values = {
            'tenant_id': tenant_id,
            'org_entity': entity,
            'org_id': org_id,
            'version_no': version_no,
            'effective_from': effective_from,
            'effective_to': None,
            'adjustment_id': adjustment.get('id'),
            'adjustment_item_id': item.get('id'),
            'code': snapshot.get('code'),
            'name': snapshot.get('name'),
            'org_kind': snapshot.get('org_kind'),
            'org_subtype': snapshot.get('org_subtype'),
            'parent_id': snapshot.get('parent_id'),
            'status': snapshot.get('status'),
            'manager_ref': snapshot.get('manager_ref'),
            'attributes_json': None,
            'created_at': self._now(),
            'updated_at': self._now(),
        }
        insert_cols = [col for col in values if col in cols]
        cursor = self.ds.execute(
            'INSERT INTO org_entity_versions ({0}) VALUES ({1})'.format(
                ', '.join(insert_cols), ', '.join('?' for _ in insert_cols)),
            [values[col] for col in insert_cols])
        return {
            'id': cursor.lastrowid,
            'version_no': version_no,
            'effective_from': effective_from,
            'effective_to': None,
        }

    def _sync_current_row(self, entity: str, target_id: int,
                          snapshot: Dict[str, Any]) -> None:
        table = ENTITY_TABLES[entity]
        cols = self._columns(table)
        updates: Dict[str, Any] = {}
        for key in ('code', 'name', 'parent_id', 'status'):
            if key in cols:
                updates[key] = snapshot.get(key)
        if entity == 'org':
            if 'org_kind' in cols:
                updates['org_kind'] = snapshot.get('org_kind')
            if 'org_subtype' in cols:
                updates['org_subtype'] = snapshot.get('org_subtype')
            if 'org_type' in cols:
                updates['org_type'] = org_domain.compat_org_type(
                    snapshot.get('org_kind'), snapshot.get('org_subtype'))
            if 'manager_id' in cols:
                updates['manager_id'] = snapshot.get('manager_ref')
            if 'updated_at' in cols:
                updates['updated_at'] = self._now()
        else:
            if 'org_type' in cols:
                updates['org_type'] = snapshot.get('org_subtype')
            if 'manager_employee_id' in cols:
                updates['manager_employee_id'] = snapshot.get('manager_ref')
        if not updates:
            return
        assignments = ', '.join('%s = ?' % col for col in updates)
        self.ds.execute(
            'UPDATE {0} SET {1} WHERE id = ?'.format(table, assignments),
            list(updates.values()) + [target_id])

    def _apply_publish_hierarchy(self, adjustment: Dict[str, Any],
                                 item: Dict[str, Any],
                                 payload: Dict[str, Any]) -> Dict[str, Any]:
        from meta.services.org_hierarchy_service import OrgHierarchyService
        version_id = payload.get('version_id')
        self._validate_hierarchy_version_ref(item, payload)
        published = OrgHierarchyService(self.ds).publish_version(
            version_id, effective_from=adjustment.get('effective_date'),
            adjustment_id=adjustment.get('id'))
        return {
            'target_id': item.get('target_id') or version_id,
            'before': {
                'hierarchy_version_id': published.get('id'),
                'effective_from': published.get('effective_from'),
                'status': published.get('status'),
            },
        }

    # ------------------------------------------------------------------
    # 版本 as_of 读取
    # ------------------------------------------------------------------

    def list_versions(self, org_entity: str, org_id: int) -> List[Dict[str, Any]]:
        self._ensure_tables(VERSION_TABLE)
        if org_entity not in TARGET_ENTITIES:
            raise DomainError(
                'ORG_VERSION_NOT_FOUND', '非法 org_entity=%r' % (org_entity,), 404)
        rows = self._rows_to_dicts(self.ds.execute(
            'SELECT * FROM org_entity_versions WHERE org_entity = ? AND org_id = ? '
            'ORDER BY version_no', [org_entity, org_id]))
        return rows

    def get_version_as_of(self, org_entity: str, org_id: int,
                          as_of: Optional[Any] = None) -> Dict[str, Any]:
        self._ensure_tables(VERSION_TABLE)
        if org_entity not in TARGET_ENTITIES:
            raise DomainError(
                'ORG_VERSION_NOT_FOUND', '非法 org_entity=%r' % (org_entity,), 404)
        point = org_adjustment_scope.iso_date(
            as_of if as_of is not None else org_adjustment_scope.today())
        rows = self._rows_to_dicts(self.ds.execute(
            'SELECT * FROM org_entity_versions WHERE org_entity = ? AND org_id = ? '
            "AND effective_from <= ? "
            "AND (effective_to IS NULL OR effective_to > ?) "
            'ORDER BY effective_from DESC LIMIT 1',
            [org_entity, org_id, point, point]))
        if not rows:
            raise DomainError(
                VERSION_NOT_FOUND,
                '组织 %s#%s 在 %s 无可用版本' % (org_entity, org_id, point), 404)
        return rows[0]

    def reconciliation_report(self, org_entity: Optional[str] = None) -> Dict[str, Any]:
        """对账：当前表快照 vs 最新开放版本；未强制前直写偏差在此暴露。"""
        self._ensure_tables(VERSION_TABLE)
        entities = [org_entity] if org_entity in TARGET_ENTITIES else list(TARGET_ENTITIES)
        differences: List[Dict[str, Any]] = []
        for entity in entities:
            table = ENTITY_TABLES[entity]
            if not self._table_exists(table):
                continue
            rows = self._rows_to_dicts(self.ds.execute(
                'SELECT * FROM {0} ORDER BY id'.format(table)))
            for row in rows:
                snapshot = self._row_to_snapshot(entity, row)
                version_rows = self._rows_to_dicts(self.ds.execute(
                    'SELECT * FROM org_entity_versions WHERE org_entity = ? '
                    'AND org_id = ? ORDER BY version_no DESC LIMIT 1',
                    [entity, row.get('id')]))
                if not version_rows:
                    differences.append({
                        'org_entity': entity, 'org_id': row.get('id'),
                        'field': '*', 'current': None, 'version': None,
                        'reason': 'missing_version',
                    })
                    continue
                version = version_rows[0]
                for field in ('code', 'name', 'parent_id', 'status',
                              'org_kind', 'org_subtype', 'manager_ref'):
                    if entity == 'org_unit' and field == 'org_kind':
                        continue
                    current_value = snapshot.get(field)
                    version_value = version.get(field)
                    if current_value != version_value:
                        differences.append({
                            'org_entity': entity, 'org_id': row.get('id'),
                            'field': field, 'current': current_value,
                            'version': version_value, 'reason': 'value_mismatch',
                        })
        return {'ok': not differences, 'checked_entities': entities,
                'enforced': org_adjustment_scope.is_enforced(),
                'differences': differences}

    # ------------------------------------------------------------------
    # 补偿调整单
    # ------------------------------------------------------------------

    def create_compensation(self, source_adjustment_id: Any, *,
                            effective_date: Any,
                            title: Optional[str] = None,
                            reason: Optional[str] = None,
                            actor: Optional[Any] = None) -> Dict[str, Any]:
        self._assert_writable()
        self._ensure_tables(ADJUSTMENT_TABLE, ITEM_TABLE, VERSION_TABLE)
        source = self._get_adjustment(source_adjustment_id)
        if source.get('status') != 'published':
            raise DomainError(
                STATE_INVALID,
                '仅已发布(published)调整单可生成补偿单（当前 %r）' % (
                    source.get('status'),), 422)
        inverse_items = self._derive_inverse_items(source)
        if not inverse_items:
            raise DomainError(
                ITEM_INVALID, '原调整单没有可反演的已应用明细', 422)
        draft = self.create_draft(
            title or '补偿: %s' % (source.get('title') or source.get('adjustment_no')),
            effective_date,
            scope_entities='mixed',
            reason=reason or '补偿调整单，原单 %s' % (source.get('adjustment_no'),),
            compensates_adjustment_id=source.get('id'),
            actor=actor)
        for spec in inverse_items:
            self.add_item(
                draft.get('id'), spec['item_type'], spec['target_entity'],
                target_id=spec.get('target_id'), payload=spec.get('payload'))
        return self._get_adjustment(draft.get('id'))

    def _derive_inverse_items(self, source: Dict[str, Any]) -> List[Dict[str, Any]]:
        items = self._load_items(source.get('id'))
        result: List[Dict[str, Any]] = []
        for item in items:
            if item.get('status') != 'applied':
                continue
            item_type = item.get('item_type')
            entity = item.get('target_entity')
            target_id = item.get('target_id')
            payload = self._parse_payload(item)
            before = None
            if item.get('before_json'):
                try:
                    before = json.loads(item.get('before_json'))
                except Exception:  # noqa: BLE001
                    before = None
            if item_type == 'create_org':
                if target_id is None:
                    continue
                result.append({
                    'item_type': 'deactivate_org', 'target_entity': entity,
                    'target_id': target_id, 'payload': {},
                })
            elif item_type == 'deactivate_org':
                result.append({
                    'item_type': 'activate_org', 'target_entity': entity,
                    'target_id': target_id, 'payload': {},
                })
            elif item_type == 'activate_org':
                result.append({
                    'item_type': 'deactivate_org', 'target_entity': entity,
                    'target_id': target_id, 'payload': {},
                })
            elif item_type in ('update_org', 'move_parent',
                               'change_manager', 'change_subtype'):
                if not before:
                    raise DomainError(
                        ITEM_INVALID,
                        '原明细 %r 缺少应用前快照，无法生成补偿' % (item.get('id'),), 422)
                inverse = self._invert_payload(item_type, entity, payload, before)
                if not inverse:
                    continue
                result.append({
                    'item_type': item_type, 'target_entity': entity,
                    'target_id': target_id, 'payload': inverse,
                })
        return result

    @staticmethod
    def _invert_payload(item_type: str, entity: str, payload: Dict[str, Any],
                        before: Dict[str, Any]) -> Dict[str, Any]:
        if item_type == 'update_org':
            inverse: Dict[str, Any] = {}
            for key in payload:
                if key in ('parent_id', 'parent_code'):
                    inverse['parent_id'] = before.get('parent_id')
                elif key == 'manager_ref':
                    inverse['manager_ref'] = before.get('manager_ref')
                elif key in before:
                    inverse[key] = before.get(key)
            if entity == 'org_unit' and 'org_type' in inverse:
                inverse['org_type'] = before.get('org_subtype')
            return inverse
        if item_type == 'move_parent':
            return {'parent_id': before.get('parent_id')}
        if item_type == 'change_manager':
            return {'manager_ref': before.get('manager_ref')}
        if item_type == 'change_subtype':
            if entity == 'org':
                return {
                    'org_kind': before.get('org_kind'),
                    'org_subtype': before.get('org_subtype'),
                }
            return {'org_type': before.get('org_subtype')}
        return {}
