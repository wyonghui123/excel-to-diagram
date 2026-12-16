# -*- coding: utf-8 -*-
"""规则配置发布流（FR-018 / §9.6.8）。

范围：控制参数取值、行类型确定规则两类已 BO 化的配置（P2）。
状态机：draft →（校验通过）active →（被同键新版本取代）inactive；回滚回到上一个发布版本。
``validated`` 是发布前的校验闸门，不落库、不新增枚举值（零 DDL）。

约束：
    - 编辑只写 draft；运行期解析只读 active，因此草稿天然不参与解析。
    - 同键多条 active 在发布时置为 inactive（历史行保留，供回滚）。
    - 每次 save / publish / rollback 都写 audit_logs：object_type=rule_config，
      object_id=<target>:<rule_key>，old_data/new_data 携带前后快照。
"""
from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from meta.core.rule_keys import (
    control_parameter_value_key,
    line_type_assignment_key,
    split_key,
)
from meta.core.rule_targets import RULE_TARGETS, target_for_rule_key

logger = logging.getLogger(__name__)

AUDIT_OBJECT_TYPE = 'rule_config'
MAX_HISTORY = 50

#: 合同条款规则允许的比较符（与 strategic_contract_clause_triggers.OPS 一致）。
CLAUSE_RULE_OPS = ('>=', '>', '<=', '<', '==', '!=', 'in')


class RuleConfigError(ValueError):
    """配置发布入参或状态非法（API 层转 400）。"""


class RuleConfigNotFound(RuleConfigError):
    """目标配置不存在（API 层转 404）。"""


def _meta_db():
    from meta.core.db_path import get_meta_db_path
    from meta.core.datasource import get_data_source
    return get_data_source('sqlite', database=get_meta_db_path())


def _now() -> str:
    return datetime.now().isoformat()


def _to_int(value: Any) -> Optional[int]:
    if value is None or value == '':
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        raise RuleConfigError(f'期望整数，收到 {value!r}')


def _natural_int(value: Any) -> Optional[int]:
    """rule_key 天然键中的整数段：``None`` / 空串表示无该维度。"""
    if value in (None, '', 'None', 'null'):
        return None
    return _to_int(value)


class RuleConfigPublishService:
    """配置草稿 / 发布 / 回滚 / 历史（均为写路径，调用方须校验写权限）。"""

    def __init__(self, data_source=None):
        self._ds = data_source

    @property
    def ds(self):
        if self._ds is None:
            self._ds = _meta_db()
        return self._ds

    def _scoped_query(self, sql: str,
                      params: tuple = ()) -> List[Dict[str, Any]]:
        from meta.core.tenant_sql_guard import tenant_scoped_query
        return tenant_scoped_query(self.ds, sql, params)

    def _scoped_execute(self, sql: str, params: tuple = ()) -> Any:
        from meta.core.tenant_sql_guard import tenant_scoped_execute
        return tenant_scoped_execute(self.ds, sql, params)

    # ------------------------------------------------------------------
    # 草稿
    # ------------------------------------------------------------------

    def save_draft(self, target: str, payload: Dict[str, Any],
                   user_id: Any = None, user_name: str = None) -> Dict[str, Any]:
        spec = self._spec(target)
        data = self._normalize(target, payload)
        self.validate(target, data)

        rule_key = self._rule_key(target, data)
        existing = self._find_draft(target, data)
        now = _now()
        if existing:
            values = {f: data.get(f) for f in spec['value_fields']}
            sets = ', '.join(f'{f} = ?' for f in values)
            self._scoped_execute(
                f"UPDATE {spec['table']} SET {sets} WHERE id = ?",
                tuple(list(values.values()) + [existing['id']]))
            draft_id = existing['id']
            action = 'SAVE'
        else:
            columns = list(spec['key_fields']) + list(spec['value_fields'])
            row = {f: data.get(f) for f in columns}
            row['status'] = 'draft'
            row['created_at'] = now
            placeholders = ', '.join('?' for _ in row)
            self._scoped_execute(
                f"INSERT INTO {spec['table']} ({', '.join(row)}) VALUES ({placeholders})",
                tuple(row.values()))
            draft_id = self._last_id(spec['table'])
            action = 'SAVE'

        draft = self._load(target, draft_id)
        self._audit(action, target, rule_key, user_id, user_name,
                    before=None, after=draft,
                    extra={'draft_id': draft_id, 'rule_key': rule_key})
        # 草稿不参与 active 解析，但会进入 include_draft 的试算结果，需清试算缓存
        self._invalidate()
        return self._envelope(target, rule_key, draft, draft_id, status='draft')

    # ------------------------------------------------------------------
    # 单条规则写草稿 / 删除草稿（目录 rule_key → 发布目标反查）
    # ------------------------------------------------------------------

    def save_draft_from_rule_key(self, rule_key: str,
                                 payload: Optional[Dict[str, Any]] = None,
                                 user_id: Any = None,
                                 user_name: str = None) -> Dict[str, Any]:
        """按目录 rule_key 保存草稿（仅 configurable 来源开放）。

        key 字段（控制参数定义 / 单据类型 / 物料组 / 维度）由 rule_key 解析，
        取值字段缺省时继承当前生效行，便于前端只提交「改了什么」。
        """
        target, row = self._row_from_rule_key(rule_key, payload or {})
        result = self.save_draft(target, row, user_id=user_id, user_name=user_name)
        result['rule_key'] = rule_key
        return result

    def discard_draft(self, rule_key: str,
                      payload: Optional[Dict[str, Any]] = None,
                      user_id: Any = None,
                      user_name: str = None) -> Dict[str, Any]:
        """删除 rule_key 对应的草稿行（无草稿时 404）。"""
        target, row = self._row_from_rule_key(rule_key, payload or {})
        spec = self._spec(target)
        draft = self._find_draft(target, row)
        if not draft:
            raise RuleConfigNotFound(f'未找到待删除的草稿: {rule_key}')
        self._scoped_execute(
            f"DELETE FROM {spec['table']} WHERE id = ? AND status = 'draft'",
            (draft.get('id'),))
        self._audit('DISCARD', target, self._rule_key(target, row),
                    user_id, user_name, before=draft, after=None,
                    extra={'draft_id': draft.get('id'), 'rule_key': rule_key})
        self._invalidate()
        return {
            'target': target,
            'rule_key': rule_key,
            'id': draft.get('id'),
            'status': 'discarded',
        }

    def _row_from_rule_key(self, rule_key: str,
                           payload: Dict[str, Any]
                           ) -> Tuple[str, Dict[str, Any]]:
        target = target_for_rule_key(rule_key)
        if not target:
            raise RuleConfigError(f'该规则来源不支持配置写操作: {rule_key}')
        split = split_key(rule_key)
        if not split:
            raise RuleConfigError(f'无法解析规则键: {rule_key}')
        _source, natural = split
        spec = self._spec(target)
        data: Dict[str, Any] = {}
        if target == 'control_parameter_value':
            definition = self._one(
                "SELECT id FROM control_parameter_defs "
                "WHERE code = ? AND status = 'active'", (natural,))
            if not definition:
                raise RuleConfigNotFound(f'控制参数不存在或已停用: {natural}')
            data['control_parameter_id'] = definition.get('id')
            for field in ('org_id', 'document_type_id', 'line_type_id',
                          'item_group_id'):
                data[field] = _to_int(payload.get(field))
        elif target == 'contract_clause_rule':
            data['rule_key'] = natural
        else:
            document_part, _, group_part = natural.partition('.')
            data['document_type_id'] = _natural_int(document_part)
            data['item_group_id'] = _natural_int(group_part)

        # 取值字段缺省继承生效行 / 已有草稿，避免前端重复提交全量字段
        baseline = None
        active = self._active_rows(target, data)
        if active:
            baseline = dict(active[0])
        if baseline is None:
            baseline = self._find_draft(target, data)
        for field in spec['value_fields']:
            if payload.get(field) not in (None, ''):
                data[field] = payload.get(field)
            elif baseline:
                data[field] = baseline.get(field)
            else:
                data[field] = None
        return target, self._normalize(target, data)

    # ------------------------------------------------------------------
    # 发布
    # ------------------------------------------------------------------

    def publish(self, target: str, payload: Optional[Dict[str, Any]] = None,
                draft_id: Any = None, user_id: Any = None,
                user_name: str = None) -> Dict[str, Any]:
        spec = self._spec(target)
        payload = payload or {}
        if draft_id is not None:
            draft = self._load(target, _to_int(draft_id))
            if not draft:
                raise RuleConfigNotFound('草稿不存在')
        else:
            data = self._normalize(target, payload)
            draft = self._find_draft(target, data)
            if not draft:
                raise RuleConfigNotFound('未找到待发布的草稿')

        if str(draft.get('status') or '') != 'draft':
            raise RuleConfigError('只有 draft 状态可发布，当前状态: {0}'.format(
                draft.get('status')))
        self.validate(target, draft)

        rule_key = self._rule_key(target, draft)
        superseded = self._active_rows(target, draft)
        previous = [dict(r) for r in superseded]

        with self.ds.transaction():
            for row in superseded:
                self._scoped_execute(
                    f"UPDATE {spec['table']} SET status = 'inactive' WHERE id = ?",
                    (row.get('id'),))
            self._scoped_execute(
                f"UPDATE {spec['table']} SET status = 'active' WHERE id = ?",
                (draft.get('id'),))

        self._invalidate()
        published = self._load(target, draft.get('id')) or draft
        self._audit('PUBLISH', target, rule_key, user_id, user_name,
                    before={'rows': previous}, after=published,
                    extra={'draft_id': draft.get('id'),
                           'superseded_ids': [r.get('id') for r in previous],
                           'rule_key': rule_key})
        result = self._envelope(target, rule_key, published, draft.get('id'),
                                status='active')
        result['superseded'] = len(previous)
        return result

    # ------------------------------------------------------------------
    # 回滚
    # ------------------------------------------------------------------

    def rollback(self, target: str, payload: Dict[str, Any],
                 user_id: Any = None, user_name: str = None) -> Dict[str, Any]:
        spec = self._spec(target)
        payload = payload or {}
        rule_key = payload.get('rule_key') or self._rule_key(
            target, self._normalize(target, payload))
        object_id, mode = self._history_object_id(target, rule_key)
        last = (self._last_publish(object_id) if mode == 'exact'
                else self._last_publish_prefix(object_id))
        if not last:
            raise RuleConfigNotFound('该规则没有可回滚的发布版本')
        rule_key = (last.get('extra') or {}).get('rule_key') or rule_key

        before_rows = (last.get('before') or {}).get('rows') or []
        if not before_rows:
            raise RuleConfigError('上一个发布版本没有可恢复的前值')

        key = {f: last.get('after', {}).get(f) for f in spec['key_fields']}
        current = self._active_rows(target, key)
        restored_ids: List[Any] = []
        with self.ds.transaction():
            for row in current:
                self._scoped_execute(
                    f"UPDATE {spec['table']} SET status = 'inactive' WHERE id = ?",
                    (row.get('id'),))
            for row in before_rows:
                restored = {f: row.get(f) for f in
                            spec['key_fields'] + spec['value_fields']}
                if self._load(target, row.get('id')) is not None:
                    sets = ', '.join(f'{f} = ?' for f in restored)
                    self._scoped_execute(
                        f"UPDATE {spec['table']} SET {sets}, status = 'active' "
                        f"WHERE id = ?",
                        tuple(list(restored.values()) + [row.get('id')]))
                    restored_ids.append(row.get('id'))
                else:
                    restored['status'] = 'active'
                    restored['created_at'] = _now()
                    placeholders = ', '.join('?' for _ in restored)
                    self._scoped_execute(
                        f"INSERT INTO {spec['table']} ({', '.join(restored)}) "
                        f"VALUES ({placeholders})",
                        tuple(restored.values()))
                    restored_ids.append(self._last_id(spec['table']))

        self._invalidate()
        after = [self._load(target, rid) for rid in restored_ids]
        self._audit('ROLLBACK', target, rule_key, user_id, user_name,
                    before={'rows': current}, after={'rows': after},
                    extra={'restored_ids': restored_ids,
                           'source_publish_audit_id': last.get('id'),
                           'rule_key': rule_key})
        result = self._envelope(target, rule_key,
                                after[0] if after else None,
                                restored_ids[0] if restored_ids else None,
                                status='active')
        result['restored'] = len(restored_ids)
        return result

    # ------------------------------------------------------------------
    # 历史
    # ------------------------------------------------------------------

    def history(self, target: Optional[str] = None,
                rule_key: Optional[str] = None,
                limit: int = 20) -> Dict[str, Any]:
        if not target and rule_key:
            target = self._target_from_rule_key(rule_key)
        sql = ("SELECT id, object_id, action, user_id, user_name, created_at, "
               "extra_data, trace_id FROM audit_logs "
               "WHERE object_type = ?")
        params: List[Any] = [AUDIT_OBJECT_TYPE]
        if target:
            sql += " AND object_id LIKE ?"
            params.append(f'{target}:%')
        if rule_key:
            object_id, mode = self._history_object_id(target, rule_key)
            if mode == 'prefix':
                sql += " AND object_id LIKE ?"
                params.append(f'{object_id}%')
            else:
                sql += " AND object_id = ?"
                params.append(object_id)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(max(1, min(int(limit or 20), MAX_HISTORY)))
        try:
            rows = self._scoped_query(sql, tuple(params))
        except Exception as e:  # noqa: BLE001
            raise RuleConfigError(f'读取配置历史失败: {e}') from e

        items = []
        for row in rows:
            extra = _json(row.get('extra_data')) or {}
            items.append({
                'id': row.get('id'),
                'action': row.get('action'),
                'operator': row.get('user_name') or row.get('user_id'),
                'created_at': row.get('created_at'),
                'trace_id': row.get('trace_id'),
                'before': extra.get('before'),
                'after': extra.get('after'),
                'extra': extra,
            })
        return {'items': items, 'total': len(items)}

    # ------------------------------------------------------------------
    # 校验
    # ------------------------------------------------------------------

    def validate(self, target: str, data: Dict[str, Any]) -> None:
        spec = self._spec(target)
        errors: List[str] = []
        for field in spec['required']:
            if data.get(field) in (None, ''):
                errors.append(f'{field} 不能为空')

        if target == 'control_parameter_value':
            definition = self._one(
                "SELECT * FROM control_parameter_defs WHERE id = ? AND status = 'active'",
                (data.get('control_parameter_id'),))
            if not definition:
                errors.append('控制参数定义不存在或已停用')
            else:
                value = data.get('value')
                if value not in (None, ''):
                    try:
                        from meta.services.control_parameter_service import (
                            get_control_parameter_resolver,
                        )
                        get_control_parameter_resolver()._convert(definition, value)
                    except Exception as e:  # noqa: BLE001
                        errors.append(f'取值不合法: {e}')
            for field, table in (('document_type_id', 'type_definitions'),
                                 ('line_type_id', 'type_definitions'),
                                 ('item_group_id', 'item_groups')):
                value = data.get(field)
                if value is not None and not self._exists(table, value):
                    errors.append(f'{field} 引用的记录不存在: {value}')
        elif target == 'line_type_assignment':
            if not self._exists('type_definitions', data.get('document_type_id')):
                errors.append('document_type_id 引用的单据类型不存在')
            if not self._exists('type_definitions', data.get('line_type_id')):
                errors.append('line_type_id 引用的行类型不存在')
            item_group_id = data.get('item_group_id')
            if item_group_id is not None and not self._exists('item_groups', item_group_id):
                errors.append(f'item_group_id 引用的物料组不存在: {item_group_id}')
        elif target == 'contract_clause_rule':
            self._validate_clause_rule(data, errors)

        rank = data.get('specificity_rank')
        if rank is not None:
            try:
                if int(rank) < 0:
                    errors.append('specificity_rank 不能为负')
            except (TypeError, ValueError):
                errors.append('specificity_rank 必须为整数')

        # [B2 2026-11-13] 载荷若携带 condition 文本（复用本发布闸门的规则来源），
        #   必须能被求值链路完整解析：OR / 嵌套 / 未知算子一律拒绝发布，
        #   禁止「存 A 求 B」的静默丢弃。
        condition = data.get('condition')
        if condition not in (None, ''):
            from meta.core.condition_converter import ConditionParseError, validate_condition_text
            try:
                validate_condition_text(condition)
            except ConditionParseError as e:
                errors.append(str(e))

        if errors:
            raise RuleConfigError('；'.join(errors))

    def _validate_clause_rule(self, data: Dict[str, Any],
                              errors: List[str]) -> None:
        """合同条款规则：JSON 形状 + 比较符白名单 + 引用存在性（配置期失败）。"""
        rule_key = data.get('rule_key') or '<unknown>'

        def _bad(message: str) -> None:
            errors.append(f'rule_key={rule_key}: {message}')

        contract_type_id = data.get('contract_type_id')
        if contract_type_id is not None and not self._exists(
                'contract_types', contract_type_id):
            _bad(f'contract_type_id 引用的合同类型不存在: {contract_type_id}')

        when = _json(data.get('when_json'))
        if not isinstance(when, dict) or not when:
            _bad('when_json 必须是非空 JSON 对象 {field, op, value}')
        else:
            field = str(when.get('field') or '').strip()
            op = str(when.get('op') or '').strip()
            if not field:
                _bad('when_json.field 不能为空')
            if op not in CLAUSE_RULE_OPS:
                _bad('when_json.op 仅允许 {0}，收到 {1!r}'.format(
                    '/'.join(CLAUSE_RULE_OPS), op))
            if 'value' not in when:
                _bad('when_json.value 不能缺失')
            elif op == 'in' and not isinstance(when.get('value'), list):
                _bad('when_json.op=in 时 value 必须是数组')

        codes = _json(data.get('required_clause_codes_json'))
        if not isinstance(codes, list) or not codes:
            _bad('required_clause_codes_json 必须是非空 JSON 数组')
        elif any(not str(code or '').strip() for code in codes):
            _bad('required_clause_codes_json 不能包含空条款编码')

        priority = data.get('priority')
        if priority is not None:
            try:
                if not 0 <= int(priority) <= 9999:
                    _bad('priority 必须在 0~9999')
            except (TypeError, ValueError):
                _bad('priority 必须为整数')

        effective_from = data.get('effective_from')
        effective_to = data.get('effective_to')
        if effective_from and effective_to and str(effective_from) > str(effective_to):
            _bad('effective_from 不能晚于 effective_to')

    # ------------------------------------------------------------------
    # 查询辅助
    # ------------------------------------------------------------------

    def _spec(self, target: str) -> Dict[str, Any]:
        spec = RULE_TARGETS.get(target)
        if not spec:
            raise RuleConfigError(
                '不支持的配置目标: {0}；可选 {1}'.format(target, list(RULE_TARGETS)))
        return spec

    def _normalize(self, target: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        spec = self._spec(target)
        if target == 'contract_clause_rule':
            return self._normalize_clause_rule(payload)
        data: Dict[str, Any] = {}
        for field in spec['key_fields']:
            data[field] = _to_int(payload.get(field))
        for field in spec['value_fields']:
            if field == 'description':
                data[field] = payload.get(field)
            elif field == 'value':
                data[field] = payload.get(field)
            else:
                data[field] = _to_int(payload.get(field))
        if 'specificity_rank' in spec['value_fields'] and data.get('specificity_rank') is None:
            data['specificity_rank'] = 100
        return data

    def _normalize_clause_rule(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """合同条款规则：文本 / JSON / 布尔 / 日期字段不做整数强转。"""

        def _text(value: Any) -> Optional[str]:
            if value is None or value == '':
                return None
            return str(value).strip()

        def _json_text(value: Any, default: str) -> str:
            if isinstance(value, (dict, list)):
                return json.dumps(value, ensure_ascii=False, sort_keys=True)
            text = _text(value)
            return text if text is not None else default

        enabled = payload.get('enabled')
        if isinstance(enabled, str):
            enabled = enabled.strip().lower() not in ('', '0', 'false', 'no', 'off')
        elif enabled is None:
            enabled = True
        else:
            enabled = bool(enabled)

        priority = payload.get('priority')
        return {
            'rule_key': _text(payload.get('rule_key')) or '',
            'contract_type_id': _natural_int(payload.get('contract_type_id')),
            'when_json': _json_text(payload.get('when_json'), '{}'),
            'required_clause_codes_json': _json_text(
                payload.get('required_clause_codes_json'), '[]'),
            'priority': 100 if priority in (None, '') else _to_int(priority),
            'enabled': enabled,
            'version': _text(payload.get('version')),
            'effective_from': _text(payload.get('effective_from')),
            'effective_to': _text(payload.get('effective_to')),
            'description': _text(payload.get('description')),
        }

    def _key_where(self, spec: Dict[str, Any], row: Dict[str, Any]
                   ) -> Tuple[str, List[Any]]:
        clauses: List[str] = []
        params: List[Any] = []
        for field in spec['key_fields']:
            value = row.get(field)
            if value is None:
                clauses.append(f'{field} IS NULL')
            else:
                clauses.append(f'{field} = ?')
                params.append(value)
        return ' AND '.join(clauses), params

    def _find_draft(self, target: str, row: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        spec = self._spec(target)
        where, params = self._key_where(spec, row)
        return self._one(
            f"SELECT * FROM {spec['table']} WHERE {where} AND status = 'draft' "
            f"ORDER BY id DESC LIMIT 1", tuple(params))

    def _active_rows(self, target: str, row: Dict[str, Any]) -> List[Dict[str, Any]]:
        spec = self._spec(target)
        where, params = self._key_where(spec, row)
        return list(self._scoped_query(
            f"SELECT * FROM {spec['table']} WHERE {where} AND status = 'active'",
            tuple(params)) or [])

    def _load(self, target: str, row_id: Any) -> Optional[Dict[str, Any]]:
        spec = self._spec(target)
        return self._one(f"SELECT * FROM {spec['table']} WHERE id = ?", (row_id,))

    def _one(self, sql: str, params: tuple) -> Optional[Dict[str, Any]]:
        rows = self._scoped_query(sql, params) or []
        return dict(rows[0]) if rows else None

    def _exists(self, table: str, value: Any) -> bool:
        if value is None:
            return False
        try:
            return self._one(
                f"SELECT id FROM {table} WHERE id = ? AND status = 'active'",
                (value,)) is not None
        except Exception:  # noqa: BLE001 - 表不存在时不做强校验
            return True

    def _last_id(self, table: str) -> Any:
        row = self._one(f"SELECT MAX(id) AS id FROM {table}", ())
        return row.get('id') if row else None

    def _rule_key(self, target: str, row: Dict[str, Any]) -> str:
        if target == 'contract_clause_rule':
            return str(row.get('rule_key') or '')
        if target == 'control_parameter_value':
            code = self._param_code(row.get('control_parameter_id'))
            return control_parameter_value_key(code, row)
        return line_type_assignment_key(
            row.get('document_type_id'), row.get('item_group_id'))

    def _param_code(self, control_parameter_id: Any) -> str:
        definition = self._one(
            "SELECT code FROM control_parameter_defs WHERE id = ?",
            (control_parameter_id,))
        return str((definition or {}).get('code') or control_parameter_id)

    @staticmethod
    def _target_from_rule_key(rule_key: str) -> Optional[str]:
        """目录 rule_key 前缀 → 发布目标；未知前缀返回 None（见 rule_targets）。"""
        return target_for_rule_key(rule_key)

    def _history_object_id(self, target: Optional[str],
                           rule_key: str) -> Tuple[str, str]:
        """把规则目录的 rule_key 映射为 audit_logs.object_id 与匹配模式。

        目录键：control_parameter:<code> / line_type:<doc>.<group>
        审计键：<target>:<code|dims> / <target>:<doc>.<group>
        控制参数按定义聚合多条维度行，故用前缀匹配。
        """
        prefix = f'{target}:' if target else '%:'
        split = split_key(rule_key)
        if not split:
            return f'{prefix}{rule_key}', 'exact'
        source, natural = split
        if source == 'control_parameter':
            return f'{prefix}{natural}|', 'prefix'
        return f'{prefix}{natural}', 'exact'

    def _last_publish(self, object_id: str) -> Optional[Dict[str, Any]]:
        return self._last_publish_where("object_id = ?", (object_id,))

    def _last_publish_prefix(self, object_id_prefix: str) -> Optional[Dict[str, Any]]:
        return self._last_publish_where("object_id LIKE ?", (f'{object_id_prefix}%',))

    def _last_publish_where(self, where: str,
                            params: tuple) -> Optional[Dict[str, Any]]:
        row = self._one(
            f"SELECT * FROM audit_logs WHERE object_type = ? AND {where} "
            f"AND action = 'PUBLISH' ORDER BY id DESC LIMIT 1",
            (AUDIT_OBJECT_TYPE,) + params)
        if not row:
            return None
        extra = _json(row.get('extra_data')) or {}
        return {
            'id': row.get('id'),
            'before': extra.get('before') or {},
            'after': extra.get('after') or {},
            'extra': extra,
        }

    def _envelope(self, target: str, rule_key: str, row: Optional[Dict[str, Any]],
                  row_id: Any, status: str) -> Dict[str, Any]:
        return {
            'target': target,
            'rule_key': rule_key,
            'id': row_id,
            'status': status,
            'row': row,
        }

    def _audit(self, action: str, target: str, rule_key: str, user_id: Any,
               user_name: Optional[str], before: Any, after: Any,
               extra: Dict[str, Any]) -> None:
        try:
            from meta.services.audit_service import AuditService
            AuditService(self.ds).log(
                object_type=AUDIT_OBJECT_TYPE,
                object_id=f'{target}:{rule_key}',
                action=action,
                user_id=user_id,
                user_name=user_name,
                old_data=before,
                new_data=after,
                extra_data=dict(extra, biz_type=AUDIT_OBJECT_TYPE,
                                target=target, before=before, after=after),
            )
        except Exception as e:  # noqa: BLE001 - 审计失败不回滚业务写
            logger.exception('规则配置审计写入失败: %s', e)

    def _invalidate(self) -> None:
        try:
            from meta.services.control_parameter_service import (
                get_control_parameter_resolver,
            )
            from meta.services.line_type_service import get_line_type_resolver
            from meta.services.rule_simulate_service import invalidate_simulate_cache
            from meta.services.contract_clause_rule_service import (
                invalidate_effective_rules_cache,
            )

            get_control_parameter_resolver().invalidate()
            get_line_type_resolver().invalidate()
            invalidate_simulate_cache()
            invalidate_effective_rules_cache()
        except Exception as e:  # noqa: BLE001
            logger.warning('规则配置缓存失效失败: %s', e)


def _json(value: Any) -> Any:
    if value in (None, ''):
        return None
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return value


_publisher: Optional[RuleConfigPublishService] = None


def get_rule_config_publish_service() -> RuleConfigPublishService:
    global _publisher
    if _publisher is None:
        _publisher = RuleConfigPublishService()
    return _publisher