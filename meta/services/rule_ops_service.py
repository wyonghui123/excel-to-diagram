# -*- coding: utf-8 -*-
"""规则运营服务（spec-rule-model-evolution §15.6 / M10c）。

覆盖 P2 运营体验中不依赖规则包（M9c Deferred）的能力：
1. 决策表测试场景：复用 DecisionTableService.simulate，会话内可保存测试数据；
2. 决策表行 CSV/Excel 兼容导出导入：列由 schema 元数据派生，只写 draft；
3. where-used 影响分析：基于 DB 索引/依赖表查询，不做运行期全表 grep；
4. draft/active 与 bundle diff：复用 RuleConfigPublishService 归一与 canonical JSON；
5. 租户/角色校验与审计事件。
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import threading
from datetime import datetime
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from meta.core.rule_model_bundle import canonical_serialize
from meta.core.rule_keys import bo_yaml_key, decision_table_key
from meta.core.rule_targets import RULE_TARGETS, target_for_rule_key
from meta.core.schema_metadata import schema_field_map

RULE_OPS_INVALID_INPUT = 'RULE_OPS_INVALID_INPUT'
RULE_OPS_TARGET_INVALID = 'RULE_OPS_TARGET_INVALID'
RULE_OPS_PERMISSION_DENIED = 'RULE_OPS_PERMISSION_DENIED'
RULE_OPS_NOT_FOUND = 'RULE_OPS_NOT_FOUND'
RULE_OPS_CSV_INVALID = 'RULE_OPS_CSV_INVALID'
RULE_OPS_CSV_FORMULA_FORBIDDEN = 'RULE_OPS_CSV_FORMULA_FORBIDDEN'
RULE_OPS_HASH_MISMATCH = 'RULE_OPS_HASH_MISMATCH'
RULE_OPS_VALIDATION_FAILED = 'RULE_OPS_VALIDATION_FAILED'

RULE_OPS_ERROR_CODES: Tuple[str, ...] = (
    RULE_OPS_INVALID_INPUT,
    RULE_OPS_TARGET_INVALID,
    RULE_OPS_PERMISSION_DENIED,
    RULE_OPS_NOT_FOUND,
    RULE_OPS_CSV_INVALID,
    RULE_OPS_CSV_FORMULA_FORBIDDEN,
    RULE_OPS_HASH_MISMATCH,
    RULE_OPS_VALIDATION_FAILED,
)

WRITE_ROLES = frozenset({'admin', 'rule_admin', 'config_admin'})
READ_ROLES = frozenset({
    'admin', 'rule_admin', 'config_admin', 'rule_editor', 'rule_viewer',
    'viewer', 'auditor',
})
ENTRY_CSV_COLUMNS: Tuple[str, ...] = (
    'seq', 'condition_json', 'output_json', 'enabled',
    'effective_from', 'effective_to',
)


class RuleOpsError(ValueError):
    """规则运营错误（稳定错误码 + 可审计上下文）。"""

    def __init__(self, code: str, message: str, **context: Any):
        super().__init__('[%s] %s' % (code, message))
        self.code = code
        self.message = message
        self.context = context

    def to_dict(self) -> Dict[str, Any]:
        return {
            'code': self.code,
            'message': self.message,
            'context': dict(self.context),
        }


def _now_text() -> str:
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')


def _json_text(value: Any) -> str:
    if value is None:
        return ''
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(',', ':'))


def _parse_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    text = str(value if value is not None else '').strip().lower()
    return text not in ('', '0', 'false', 'no', 'off')


def _hash_payload(payload: Any) -> str:
    text = canonical_serialize(payload if isinstance(payload, Mapping)
                               else {'value': payload})
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def csv_columns() -> List[Dict[str, str]]:
    """决策表行 CSV 列契约：由 schema 元数据派生（不手工维护第二份列名表）。"""
    field_map = schema_field_map('decision_table_entry')
    db_to_field: Dict[str, Dict[str, Any]] = {}
    for field_id, meta in field_map.items():
        meta = meta if isinstance(meta, Mapping) else {}
        db_col = str(meta.get('db_column') or field_id)
        if db_col in ENTRY_CSV_COLUMNS:
            db_to_field[db_col] = {
                'field_id': field_id,
                'column': db_col,
                'label': str(meta.get('name') or field_id),
            }
    missing = [col for col in ENTRY_CSV_COLUMNS if col not in db_to_field]
    if missing:
        raise RuleOpsError(
            RULE_OPS_INVALID_INPUT,
            'decision_table_entry schema 缺少 CSV 列: %s' % ', '.join(missing))
    return [db_to_field[col] for col in ENTRY_CSV_COLUMNS]


def export_entries_csv(entries: Iterable[Mapping[str, Any]]) -> str:
    columns = [item['column'] for item in csv_columns()]
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=columns,
                            lineterminator='\n')
    writer.writeheader()
    for raw in entries or []:
        row = raw if isinstance(raw, Mapping) else {}
        writer.writerow({
            'seq': row.get('seq', ''),
            'condition_json': _json_text(
                row.get('condition_json', row.get('condition'))),
            'output_json': _json_text(
                row.get('output_json', row.get('output'))),
            'enabled': '1' if _parse_bool(
                row.get('enabled', row.get('is_enabled', True))) else '0',
            'effective_from': row.get('effective_from') or '',
            'effective_to': row.get('effective_to') or '',
        })
    return buffer.getvalue()


def parse_entries_csv(csv_text: str) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """解析 CSV 为决策表行；返回 (entries, errors)，不执行公式/脚本。"""
    errors: List[Dict[str, Any]] = []
    text = str(csv_text or '').lstrip('\ufeff')
    if not text.strip():
        return [], [{'row': 1, 'column': '', 'code': RULE_OPS_CSV_INVALID,
                     'message': 'CSV 内容为空'}]
    reader = csv.DictReader(io.StringIO(text))
    expected = [item['column'] for item in csv_columns()]
    header = [str(name or '').strip() for name in (reader.fieldnames or [])]
    if header != expected:
        return [], [{
            'row': 1, 'column': '', 'code': RULE_OPS_CSV_INVALID,
            'message': 'CSV 列不匹配：期望 %s，实际 %s' % (expected, header),
        }]
    entries: List[Dict[str, Any]] = []
    for index, raw in enumerate(reader, start=2):
        row = {key: ('' if value is None else str(value).strip())
               for key, value in raw.items() if key is not None}
        formula_col = None
        for column in expected:
            value = row.get(column, '')
            if value.startswith('=') or value.startswith('@'):
                formula_col = column
                break
        if formula_col:
            errors.append({
                'row': index, 'column': formula_col,
                'code': RULE_OPS_CSV_FORMULA_FORBIDDEN,
                'message': 'CSV 不允许公式/脚本单元格',
            })
            continue
        row_errors: List[Dict[str, Any]] = []
        try:
            seq = int(row.get('seq') or 0)
            if seq < 1:
                raise ValueError
        except (TypeError, ValueError):
            row_errors.append({
                'row': index, 'column': 'seq', 'code': RULE_OPS_CSV_INVALID,
                'message': 'seq 必须为正整数',
            })
            seq = index - 1
        parsed: Dict[str, Any] = {}
        for column in ('condition_json', 'output_json'):
            text_value = row.get(column, '')
            try:
                value = json.loads(text_value) if text_value else {}
            except ValueError as exc:
                row_errors.append({
                    'row': index, 'column': column, 'code': RULE_OPS_CSV_INVALID,
                    'message': 'JSON 解析失败: %s' % exc,
                })
                continue
            if not isinstance(value, (dict, bool)):
                row_errors.append({
                    'row': index, 'column': column, 'code': RULE_OPS_CSV_INVALID,
                    'message': '必须是 JSON 对象或布尔值',
                })
                continue
            parsed[column] = value
        if row_errors:
            errors.extend(row_errors)
            continue
        entries.append({
            'seq': seq,
            'condition_json': parsed.get('condition_json', {}),
            'output_json': parsed.get('output_json', {}),
            'enabled': _parse_bool(row.get('enabled', '1')),
            'effective_from': row.get('effective_from') or None,
            'effective_to': row.get('effective_to') or None,
        })
    return entries, errors


_SCENARIO_STORE: Dict[Tuple[Any, Any], Dict[str, Dict[str, Any]]] = {}
_SCENARIO_LOCK = threading.RLock()
_SCENARIO_SEQ = 0


class RuleOpsService:
    """规则运营服务（租户/角色感知；写操作全部落审计事件）。"""

    def __init__(self, data_source: Any = None, *, tenant_id: Optional[Any] = None,
                 roles: Optional[Iterable[str]] = None,
                 actor: Optional[str] = None,
                 audit_sink=None):
        self._ds = data_source
        self.tenant_id = tenant_id
        self.roles = set(roles) if roles is not None else None
        self.actor = actor or 'rule_ops'
        self._audit_sink = audit_sink
        self.audit_events: List[Dict[str, Any]] = []

    @property
    def ds(self):
        if self._ds is None:
            from meta.services.decision_table_service import _meta_db
            self._ds = _meta_db()
        return self._ds

    def _scenario_bucket(self) -> Dict[str, Dict[str, Any]]:
        """测试场景仓库：按数据库路径 + 租户共享（HTTP 每请求新建服务实例）。"""
        ds = self._ds
        if ds is None:
            try:
                ds = self.ds
            except Exception:  # noqa: BLE001
                ds = None
        db_key = str(getattr(ds, '_db_path', '') or id(ds))
        return _SCENARIO_STORE.setdefault((db_key, self.tenant_id), {})

    # ------------------------------------------------------------------
    # 权限 / 审计 / 查询基础
    # ------------------------------------------------------------------

    def _require_read(self) -> None:
        if self.roles is not None and not (self.roles & READ_ROLES):
            raise RuleOpsError(RULE_OPS_PERMISSION_DENIED,
                               '当前角色无规则运营读取权限')

    def _require_write(self) -> None:
        if self.roles is not None and not (self.roles & WRITE_ROLES):
            raise RuleOpsError(RULE_OPS_PERMISSION_DENIED,
                               '当前角色无规则运营写入权限')

    def _audit(self, event: str, *, target_type: str, target_key: str,
               action: str, detail: Optional[Mapping[str, Any]] = None) -> None:
        item = {
            'event': event,
            'tenant_id': self.tenant_id,
            'actor': self.actor,
            'target_type': target_type,
            'target_key': target_key,
            'action': action,
            'detail': dict(detail or {}),
            'at': _now_text(),
        }
        self.audit_events.append(item)
        if self._audit_sink is not None:
            try:
                self._audit_sink(item)
            except Exception:  # noqa: BLE001
                pass

    def _query(self, sql: str, params: tuple = ()) -> List[Dict[str, Any]]:
        from meta.core.tenant_sql_guard import tenant_scoped_query
        try:
            rows = tenant_scoped_query(self.ds, sql, params) or []
        except Exception as exc:  # noqa: BLE001
            if 'no such table' in str(exc).lower():
                return []
            raise
        return [dict(row) if not isinstance(row, dict) else dict(row)
                for row in rows]

    def _table_exists(self, table: str) -> bool:
        rows = self._query(
            "SELECT name FROM sqlite_master WHERE type='table' AND name = ?",
            (table,))
        return bool(rows)

    # ------------------------------------------------------------------
    # 1. 测试场景
    # ------------------------------------------------------------------

    def save_scenario(self, table_code: str, name: str, record: Mapping[str, Any],
                      *, context: Any = None,
                      customization_context: Any = None,
                      case_id: Optional[str] = None,
                      user_id: Any = None) -> Dict[str, Any]:
        self._require_write()
        if not isinstance(record, Mapping):
            raise RuleOpsError(RULE_OPS_INVALID_INPUT, '测试场景 record 必须是对象')
        with _SCENARIO_LOCK:
            global _SCENARIO_SEQ
            _SCENARIO_SEQ += 1
            cid = str(case_id or 'sc_%s_%d' % (table_code, _SCENARIO_SEQ))
            item = {
                'case_id': cid,
                'tenant_id': self.tenant_id,
                'table_code': str(table_code),
                'name': str(name or cid),
                'record': dict(record),
                'context': context,
                'customization_context': customization_context,
                'created_by': user_id,
                'created_at': _now_text(),
            }
            self._scenario_bucket()[cid] = item
        self._audit('scenario.save', target_type='decision_table',
                    target_key=str(table_code), action='SAVE',
                    detail={'case_id': cid, 'user_id': user_id})
        return dict(item)

    def list_scenarios(self, table_code: Optional[str] = None) -> List[Dict[str, Any]]:
        self._require_read()
        with _SCENARIO_LOCK:
            items = [dict(item) for item in self._scenario_bucket().values()
                     if item.get('tenant_id') == self.tenant_id
                     and (not table_code or item.get('table_code') == table_code)]
        return sorted(items, key=lambda item: item.get('created_at') or '')

    def delete_scenario(self, case_id: str, *, user_id: Any = None) -> bool:
        self._require_write()
        with _SCENARIO_LOCK:
            bucket = self._scenario_bucket()
            item = bucket.get(str(case_id))
            if item is None or item.get('tenant_id') != self.tenant_id:
                raise RuleOpsError(RULE_OPS_NOT_FOUND, '测试场景不存在: %s' % case_id)
            bucket.pop(str(case_id), None)
        self._audit('scenario.delete', target_type='decision_table',
                    target_key=item.get('table_code') or '', action='DELETE',
                    detail={'case_id': case_id, 'user_id': user_id})
        return True

    def run_scenario(self, table_code: str, *, record: Optional[Mapping[str, Any]] = None,
                     context: Any = None, config_mode: str = 'baseline',
                     customization_context: Any = None,
                     case_id: Optional[str] = None) -> Dict[str, Any]:
        """执行测试场景：复用 DecisionTableService.simulate（baseline/draft/both）。"""
        self._require_read()
        effective_code = str(table_code)
        effective_record: Mapping[str, Any] = record or {}
        effective_context = context
        effective_customization = customization_context
        if case_id:
            with _SCENARIO_LOCK:
                item = self._scenario_bucket().get(str(case_id))
            if item is None or item.get('tenant_id') != self.tenant_id:
                raise RuleOpsError(RULE_OPS_NOT_FOUND, '测试场景不存在: %s' % case_id)
            effective_code = item.get('table_code') or effective_code
            if not record:
                effective_record = item.get('record') or {}
            if context is None:
                effective_context = item.get('context')
            if customization_context is None:
                effective_customization = item.get('customization_context')
        from meta.services.decision_table_service import (
            DecisionTableError,
            DecisionTableNotFound,
            DecisionTableService,
        )
        service = DecisionTableService(self.ds)
        try:
            result = service.simulate(
                effective_code, record=effective_record, context=effective_context,
                config_mode=config_mode,
                customization_context=effective_customization)
        except DecisionTableNotFound as exc:
            raise RuleOpsError(RULE_OPS_NOT_FOUND, str(exc),
                               table_code=effective_code) from exc
        except DecisionTableError as exc:
            raise RuleOpsError(RULE_OPS_INVALID_INPUT, str(exc),
                               table_code=effective_code) from exc
        self._audit('scenario.run', target_type='decision_table',
                    target_key=effective_code, action='SIMULATE',
                    detail={'case_id': case_id, 'config_mode': config_mode})
        if case_id:
            result['scenario_case_id'] = str(case_id)
        return result

    # ------------------------------------------------------------------
    # 2. CSV 导出 / 草稿导入
    # ------------------------------------------------------------------

    def export_table_csv(self, table_code: str,
                         *, include_draft: bool = False) -> Dict[str, Any]:
        self._require_read()
        from meta.services.decision_table_service import DecisionTableService
        service = DecisionTableService(self.ds)
        data = service.get_draft(table_code) if include_draft else None
        if data is None:
            data = service.get_active(table_code)
        if data is None:
            raise RuleOpsError(RULE_OPS_NOT_FOUND,
                               '决策表不存在: %s' % table_code)
        entries = data.get('entries') or []
        csv_text = export_entries_csv(entries)
        return {
            'ok': True,
            'table_code': table_code,
            'version': (data.get('table') or {}).get('version'),
            'status': (data.get('table') or {}).get('status'),
            'columns': csv_columns(),
            'csv': csv_text,
            'entry_count': len(entries),
            'hash': _hash_payload({
                'entries': [
                    {
                        'seq': item.get('seq'),
                        'condition_json': item.get('condition_json'),
                        'output_json': item.get('output_json'),
                        'enabled': item.get('enabled', item.get('is_enabled', True)),
                        'effective_from': item.get('effective_from'),
                        'effective_to': item.get('effective_to'),
                    } for item in entries
                ],
            }),
        }

    def import_entries_to_draft(
            self, table_code: str, csv_text: str, *,
            dry_run: bool = False,
            expected_hash: Optional[str] = None,
            user_id: Any = None, user_name: Optional[str] = None) -> Dict[str, Any]:
        """导入 CSV 决策表行：只写 draft（复用 RuleConfigPublishService.save_draft）。"""
        self._require_write()
        entries, errors = parse_entries_csv(csv_text)
        if errors:
            self._audit('table.import', target_type='decision_table',
                        target_key=str(table_code), action='IMPORT',
                        detail={'dry_run': dry_run, 'error_count': len(errors)})
            return {'ok': False, 'written': False, 'errors': errors}
        new_hash = _hash_payload({'entries': entries})
        if expected_hash and str(expected_hash) != new_hash:
            return {
                'ok': False, 'written': False,
                'errors': [{
                    'row': 0, 'column': '', 'code': RULE_OPS_HASH_MISMATCH,
                    'message': '导入内容 hash 与预期不一致',
                    'expected': expected_hash, 'actual': new_hash,
                }],
            }
        from meta.services.decision_table_service import DecisionTableService
        service = DecisionTableService(self.ds)
        draft = service.get_draft(table_code)
        active = service.get_active(table_code)
        base = draft or active
        if base is None:
            raise RuleOpsError(RULE_OPS_NOT_FOUND,
                               '决策表不存在: %s' % table_code)
        base_entries = base.get('entries') or []
        existing_hash = _hash_payload({
            'entries': [
                {
                    'seq': item.get('seq'),
                    'condition_json': item.get('condition_json'),
                    'output_json': item.get('output_json'),
                    'enabled': item.get('enabled', item.get('is_enabled', True)),
                    'effective_from': item.get('effective_from'),
                    'effective_to': item.get('effective_to'),
                } for item in base_entries
            ],
        })
        payload = dict(base.get('table') or {})
        payload['entries'] = entries
        from meta.services.rule_config_publish_service import (
            RuleConfigPublishService,
        )
        publish = RuleConfigPublishService(self.ds)
        try:
            normalized = publish.normalize_target('decision_table', payload)
        except Exception as exc:  # noqa: BLE001
            return {
                'ok': False, 'written': False,
                'errors': [{
                    'row': 0, 'column': '', 'code': RULE_OPS_VALIDATION_FAILED,
                    'message': str(exc),
                }],
            }
        if dry_run:
            diff = self._diff_entry_lists(base_entries, entries)
            self._audit('table.import', target_type='decision_table',
                        target_key=str(table_code), action='IMPORT_PREVIEW',
                        detail={'dry_run': True, 'entry_count': len(entries),
                                'hash': new_hash})
            return {
                'ok': True, 'written': False, 'dry_run': True,
                'table_code': table_code,
                'entry_count': len(entries),
                'hash': new_hash,
                'existing_hash': existing_hash,
                'changed': new_hash != existing_hash,
                'diff': diff,
                'normalized': normalized,
            }
        try:
            result = publish.save_draft(
                'decision_table', payload, user_id=user_id,
                user_name=user_name,
                audit_extra={'source': 'csv_import', 'hash': new_hash})
        except Exception as exc:  # noqa: BLE001
            self._audit('table.import', target_type='decision_table',
                        target_key=str(table_code), action='IMPORT',
                        detail={'written': False, 'error': str(exc)})
            return {
                'ok': False, 'written': False,
                'errors': [{
                    'row': 0, 'column': '', 'code': RULE_OPS_VALIDATION_FAILED,
                    'message': str(exc),
                }],
            }
        self._audit('table.import', target_type='decision_table',
                    target_key=str(table_code), action='IMPORT',
                    detail={'written': True, 'entry_count': len(entries),
                            'hash': new_hash, 'draft_id': result.get('draft_id')})
        return {
            'ok': True, 'written': True, 'dry_run': False,
            'table_code': table_code,
            'entry_count': len(entries),
            'hash': new_hash,
            'existing_hash': existing_hash,
            'changed': new_hash != existing_hash,
            'diff': self._diff_entry_lists(base_entries, entries),
            'draft': result,
        }

    # ------------------------------------------------------------------
    # 3. where-used 影响分析
    # ------------------------------------------------------------------

    def where_used(self, target_type: str, target_key: str) -> Dict[str, Any]:
        self._require_read()
        ttype, key = self._resolve_target(target_type, target_key)
        references: List[Dict[str, Any]] = []
        if ttype == 'custom_field':
            references = self._where_used_custom_field(key)
        elif ttype == 'decision_table':
            references = self._where_used_decision_table(key)
        elif ttype == 'decision_definition':
            references = self._where_used_decision_definition(key)
        elif ttype == 'decision_variant':
            references = []
        groups: Dict[str, List[Dict[str, Any]]] = {
            'decision_tables': [], 'decision_definitions': [],
            'decision_variants': [], 'approval_policies': [],
            'rule_sets': [], 'packages': [],
        }
        for item in references:
            group = item.get('group') or 'decision_tables'
            groups.setdefault(group, []).append(item)
        blocking: List[Dict[str, Any]] = []
        for item in references:
            status = str(item.get('status') or '').lower()
            if status == 'active':
                blocking.append({
                    'type': item.get('target') or item.get('type'),
                    'key': item.get('code') or item.get('key'),
                    'status': status,
                    'reason': 'referenced_by_active_rule',
                })
            elif status == 'draft':
                blocking.append({
                    'type': item.get('target') or item.get('type'),
                    'key': item.get('code') or item.get('key'),
                    'status': status,
                    'reason': 'referenced_by_draft_rule',
                })
        self._audit('where_used', target_type=ttype, target_key=key,
                    action='READ', detail={'total': len(references)})
        return {
            'ok': True,
            'target_type': ttype,
            'target_key': key,
            'references': references,
            'groups': groups,
            'blocking': blocking,
            'blocked': bool(blocking),
            'total': len(references),
        }

    def _resolve_target(self, target_type: str,
                        target_key: str) -> Tuple[str, str]:
        ttype = str(target_type or '').strip()
        key = str(target_key or '').strip()
        if not ttype or not key:
            raise RuleOpsError(RULE_OPS_TARGET_INVALID, 'target_type/target_key 不能为空')
        if ttype == 'rule_key':
            resolved = target_for_rule_key(key)
            prefix, _, rest = key.partition(':')
            if resolved is None and prefix in RULE_TARGETS:
                resolved = prefix
            if resolved not in ('decision_table', 'decision_definition',
                                'decision_variant') or not rest:
                raise RuleOpsError(
                    RULE_OPS_TARGET_INVALID,
                    '不支持的规则 key 或缺少 key 值: %s' % key)
            return resolved, rest
        if ttype not in ('decision_table', 'decision_definition',
                         'decision_variant', 'custom_field'):
            raise RuleOpsError(RULE_OPS_TARGET_INVALID,
                               '不支持的 target_type: %s' % ttype)
        return ttype, key

    def _where_used_custom_field(self, key: str) -> List[Dict[str, Any]]:
        if ':' in key:
            object_id, _, field_id = key.partition(':')
        elif '.' in key:
            object_id, _, field_id = key.partition('.')
        else:
            raise RuleOpsError(RULE_OPS_TARGET_INVALID,
                               'custom_field 目标键应为 object_id.field_id')
        from meta.services.rule_custom_field_service import RuleCustomFieldService
        refs = RuleCustomFieldService(self.ds).scan_references(
            object_id, field_id)
        result: List[Dict[str, Any]] = []
        for ref in refs or []:
            item = dict(ref)
            item['group'] = (
                'approval_policies'
                if item.get('target') == 'approval_policy'
                else 'decision_tables')
            item['relation'] = 'field_reference'
            result.append(item)
        result.extend(self._where_used_rule_sets(object_id, field_id))
        return result

    def _where_used_rule_sets(self, object_id: str,
                              field_id: str) -> List[Dict[str, Any]]:
        """BO YAML 规则集引用（M10c 21.4）：只扫描目标 BO 自身的 rules。

        不做全表 grep；规则集随 BO YAML 承载，没有 DB 依赖表，因此按对象
        元数据在内存中匹配 target_fields 或 condition/action 表达式中的字段标识符。
        """
        from meta.core.models import registry
        meta_obj = registry.get(object_id)
        if meta_obj is None:
            return []
        token = re.compile(
            r'(?<![A-Za-z0-9_])%s(?![A-Za-z0-9_])' % re.escape(field_id))
        result: List[Dict[str, Any]] = []
        for rule in getattr(meta_obj, 'rules', None) or []:
            target_fields = getattr(rule, 'target_fields', None) or []
            expression = '%s\n%s' % (
                getattr(rule, 'condition', '') or '',
                getattr(rule, 'action', '') or '')
            if field_id not in target_fields and not token.search(expression):
                continue
            rule_id = str(getattr(rule, 'id', '') or '')
            rule_type = getattr(rule, 'rule_type', '')
            rule_type_text = str(getattr(rule_type, 'value', rule_type) or '')
            result.append({
                'target': 'rule_set', 'type': 'rule_set',
                'group': 'rule_sets',
                'code': bo_yaml_key(object_id, rule_id),
                'key': bo_yaml_key(object_id, rule_id),
                'rule_id': rule_id,
                'name': str(getattr(rule, 'name', '') or rule_id),
                'status': ('active' if getattr(rule, 'enabled', True)
                           else 'inactive'),
                'version': str(getattr(rule, 'version', '') or ''),
                'relation': 'bo_rule_field_reference',
                'object_id': object_id,
                'field_id': field_id,
                'rule_type': rule_type_text,
            })
        return result

    def _where_used_decision_table(self, code: str) -> List[Dict[str, Any]]:
        result: List[Dict[str, Any]] = []
        if self._table_exists('decision_variants'):
            rows = self._query(
                "SELECT code, name, target_type, base_key, variant_key, status, "
                "version FROM decision_variants WHERE base_key = ? "
                "OR (target_type = 'decision_table' AND variant_key = ?) "
                "ORDER BY code, id", (code, code))
            for row in rows:
                relation = 'base' if row.get('base_key') == code else 'override'
                result.append({
                    'target': 'decision_variant', 'type': 'decision_variant',
                    'group': 'decision_variants',
                    'code': row.get('code'), 'key': row.get('code'),
                    'name': row.get('name'), 'status': row.get('status'),
                    'version': row.get('version'), 'relation': relation,
                })
        if self._table_exists('decision_definitions'):
            rows = self._query(
                "SELECT key, name, status, version, source_kind, "
                "source_table_code FROM decision_definitions "
                "WHERE source_kind = 'decision_table' AND source_table_code = ? "
                "ORDER BY key, id", (code,))
            for row in rows:
                result.append({
                    'target': 'decision_definition', 'type': 'decision_definition',
                    'group': 'decision_definitions',
                    'code': row.get('key'), 'key': row.get('key'),
                    'name': row.get('name'), 'status': row.get('status'),
                    'version': row.get('version'), 'relation': 'source_table',
                })
        return result

    def _where_used_decision_definition(self, key: str) -> List[Dict[str, Any]]:
        result: List[Dict[str, Any]] = []
        if self._table_exists('decision_dependencies'):
            rows = self._query(
                "SELECT d.key AS parent_key, d.name AS parent_name, "
                "d.status AS parent_status, d.version AS parent_version "
                "FROM decision_dependencies dep "
                "JOIN decision_definitions d ON d.id = dep.decision_id "
                "WHERE dep.depends_on_key = ? ORDER BY d.key", (key,))
            for row in rows:
                result.append({
                    'target': 'decision_definition', 'type': 'decision_definition',
                    'group': 'decision_definitions',
                    'code': row.get('parent_key'), 'key': row.get('parent_key'),
                    'name': row.get('parent_name'),
                    'status': row.get('parent_status'),
                    'version': row.get('parent_version'),
                    'relation': 'depends_on',
                })
        if self._table_exists('decision_variants'):
            rows = self._query(
                "SELECT code, name, target_type, base_key, variant_key, status, "
                "version FROM decision_variants WHERE target_type = "
                "'decision_definition' AND (base_key = ? OR variant_key = ?) "
                "ORDER BY code, id", (key, key))
            for row in rows:
                relation = 'base' if row.get('base_key') == key else 'override'
                result.append({
                    'target': 'decision_variant', 'type': 'decision_variant',
                    'group': 'decision_variants',
                    'code': row.get('code'), 'key': row.get('code'),
                    'name': row.get('name'), 'status': row.get('status'),
                    'version': row.get('version'), 'relation': relation,
                })
        return result

    # ------------------------------------------------------------------
    # 4. draft / active / bundle diff
    # ------------------------------------------------------------------

    @staticmethod
    def _entry_map(entries: Iterable[Mapping[str, Any]]) -> Dict[int, Dict[str, Any]]:
        result: Dict[int, Dict[str, Any]] = {}
        for index, raw in enumerate(entries or []):
            row = raw if isinstance(raw, Mapping) else {}
            seq = row.get('seq')
            try:
                seq_value = int(seq)
            except (TypeError, ValueError):
                seq_value = index + 1
            result[seq_value] = {
                'seq': seq_value,
                'condition_json': _json_text(
                    row.get('condition_json', row.get('condition'))),
                'output_json': _json_text(
                    row.get('output_json', row.get('output'))),
                'enabled': _parse_bool(
                    row.get('enabled', row.get('is_enabled', True))),
                'effective_from': row.get('effective_from'),
                'effective_to': row.get('effective_to'),
            }
        return result

    def _diff_entry_lists(self, before: Iterable[Mapping[str, Any]],
                          after: Iterable[Mapping[str, Any]]) -> Dict[str, Any]:
        before_map = self._entry_map(before)
        after_map = self._entry_map(after)
        added = [after_map[seq] for seq in sorted(set(after_map) - set(before_map))]
        removed = [before_map[seq] for seq in sorted(set(before_map) - set(after_map))]
        modified: List[Dict[str, Any]] = []
        for seq in sorted(set(before_map) & set(after_map)):
            old, new = before_map[seq], after_map[seq]
            if old != new:
                changed = [field for field in old
                           if old.get(field) != new.get(field)]
                modified.append({
                    'seq': seq, 'before': old, 'after': new,
                    'changed_fields': changed,
                })
        return {'added': added, 'removed': removed, 'modified': modified}

    def diff_draft_active(self, table_code: str) -> Dict[str, Any]:
        """draft 与 active 归一后 canonical JSON 字段/行级 diff。"""
        self._require_read()
        from meta.services.decision_table_service import DecisionTableService
        service = DecisionTableService(self.ds)
        draft = service.get_draft(table_code)
        active = service.get_active(table_code)
        if draft is None and active is None:
            raise RuleOpsError(RULE_OPS_NOT_FOUND,
                               '决策表不存在: %s' % table_code)
        from meta.services.rule_config_publish_service import (
            RuleConfigPublishService,
        )
        publish = RuleConfigPublishService(self.ds)

        def _payload(data: Optional[Mapping[str, Any]]) -> Optional[Dict[str, Any]]:
            if data is None:
                return None
            payload = dict(data.get('table') or {})
            payload['entries'] = list(data.get('entries') or [])
            return publish.normalize_target('decision_table', payload)

        normalized_draft = _payload(draft)
        normalized_active = _payload(active)
        draft_hash = _hash_payload(normalized_draft) if normalized_draft else ''
        active_hash = _hash_payload(normalized_active) if normalized_active else ''
        changed_fields: List[Dict[str, Any]] = []
        if normalized_draft is not None and normalized_active is not None:
            for field in sorted(set(normalized_draft) | set(normalized_active)):
                if field == 'entries':
                    continue
                if normalized_draft.get(field) != normalized_active.get(field):
                    changed_fields.append({
                        'field': field,
                        'before': normalized_active.get(field),
                        'after': normalized_draft.get(field),
                    })
        diff = self._diff_entry_lists(
            (normalized_active or {}).get('entries') or [],
            (normalized_draft or {}).get('entries') or [])
        risks: List[Dict[str, Any]] = []
        draft_entries = (normalized_draft or {}).get('entries') or []
        seen: Dict[str, List[int]] = {}
        for row in draft_entries:
            condition = str(row.get('condition_json') or '')
            seen.setdefault(condition, []).append(row.get('seq'))
        for condition, seqs in seen.items():
            if condition and len(seqs) > 1:
                risks.append({
                    'code': 'DUPLICATE_CONDITION',
                    'message': 'draft 存在重复条件行',
                    'seqs': seqs,
                })
        return {
            'ok': True,
            'target': 'decision_table',
            'key': table_code,
            'rule_key': decision_table_key(table_code),
            'draft_present': normalized_draft is not None,
            'active_present': normalized_active is not None,
            'same': draft_hash == active_hash,
            'draft_hash': draft_hash,
            'active_hash': active_hash,
            'changed_fields': changed_fields,
            'entries': diff,
            'risks': risks,
            'draft': normalized_draft,
            'active': normalized_active,
        }

    def diff_bundles(self, before: Mapping[str, Any],
                     after: Mapping[str, Any]) -> Dict[str, Any]:
        """bundle/包级 diff：复用 canonical_serialize hash + 顶层 section 差异。"""
        self._require_read()
        before_payload = dict(before or {})
        after_payload = dict(after or {})
        before_hash = _hash_payload(before_payload)
        after_hash = _hash_payload(after_payload)
        sections: List[Dict[str, Any]] = []
        for key in sorted(set(before_payload) | set(after_payload)):
            old = before_payload.get(key)
            new = after_payload.get(key)
            if old != new:
                sections.append({'section': key, 'same': False,
                                 'before_hash': _hash_payload(old) if old is not None else '',
                                 'after_hash': _hash_payload(new) if new is not None else ''})
        return {
            'ok': True,
            'same': before_hash == after_hash,
            'before_hash': before_hash,
            'after_hash': after_hash,
            'changed_sections': sections,
        }


def get_rule_ops_service(data_source: Any = None, **kwargs: Any) -> RuleOpsService:
    return RuleOpsService(data_source, **kwargs)
