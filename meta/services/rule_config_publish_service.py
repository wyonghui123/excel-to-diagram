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
                   user_id: Any = None, user_name: str = None,
                   audit_extra: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        spec = self._spec(target)
        data = self._normalize(target, payload)
        self.validate(target, data)

        rule_key = self._rule_key(target, data)
        existing = self._find_draft(target, data)
        now = _now()
        if spec.get('aggregate'):
            with self.ds.transaction():
                draft_id = self._write_draft_header(spec, data, existing, now)
                self._replace_children(
                    target, draft_id,
                    data.get(spec.get('children_field') or 'entries') or [])
        else:
            draft_id = self._write_draft_header(spec, data, existing, now)
        action = 'SAVE'

        draft = self._load(target, draft_id)
        extra = {'draft_id': draft_id, 'rule_key': rule_key}
        warnings = list(getattr(self, '_validation_warnings', []) or [])
        if warnings:
            extra['validation_warnings'] = warnings
        if audit_extra:
            extra.update(audit_extra)
        self._audit(action, target, rule_key, user_id, user_name,
                    before=None, after=draft, extra=extra)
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
        if spec.get('aggregate'):
            with self.ds.transaction():
                self._delete_children(target, draft.get('id'))
                self._scoped_execute(
                    f"DELETE FROM {spec['table']} WHERE id = ? AND status = 'draft'",
                    (draft.get('id'),))
        else:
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
            prefix, sep, natural_part = str(rule_key or '').partition(':')
            if sep and prefix == target and natural_part:
                split = (prefix, natural_part)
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
        elif target == 'decision_table':
            data['code'] = natural
        elif target == 'decision_definition':
            data['key'] = natural
        elif target == 'decision_variant':
            data['code'] = natural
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
        # 命名决策切换 source_kind 时，不继承另一组来源列（否则会出现双组列冲突）
        inherit_baseline = True
        if target == 'decision_definition' and payload.get('source_kind') and baseline:
            if baseline.get('source_kind') != payload.get('source_kind'):
                inherit_baseline = False
        for field in spec['value_fields']:
            if payload.get(field) not in (None, ''):
                data[field] = payload.get(field)
            elif baseline and not (
                    field.startswith('source_') and not inherit_baseline):
                data[field] = baseline.get(field)
            else:
                data[field] = None
        if spec.get('aggregate'):
            child_field = spec.get('children_field') or 'entries'
            if payload.get(child_field) is not None:
                data[child_field] = payload.get(child_field)
            elif baseline:
                loaded = self._load(target, baseline.get('id')) or baseline
                data[child_field] = loaded.get(child_field) or []
            else:
                data[child_field] = []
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
        self.validate(target, draft, publishing=True)

        rule_key = self._rule_key(target, draft)
        superseded = list(self._active_rows(target, draft))
        if target in ('decision_table', 'decision_definition',
                      'decision_variant'):
            from meta.core.rule_keys import normalize_previous_ids
            code_field = spec['natural_key']
            try:
                previous_ids = normalize_previous_ids(draft.get('previous_ids'))
            except ValueError:
                previous_ids = ()
            seen_ids = {row.get('id') for row in superseded}
            for alias in previous_ids:
                for row in self._active_rows(target, {code_field: alias}):
                    if row.get('id') not in seen_ids:
                        superseded.append(row)
                        seen_ids.add(row.get('id'))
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
        publish_extra = {
            'draft_id': draft.get('id'),
            'superseded_ids': [r.get('id') for r in previous],
            'rule_key': rule_key,
        }
        warnings = list(getattr(self, '_validation_warnings', []) or [])
        if warnings:
            publish_extra['validation_warnings'] = warnings
        self._audit('PUBLISH', target, rule_key, user_id, user_name,
                    before={'rows': previous}, after=published,
                    extra=publish_extra)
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

    def validate(self, target: str, data: Dict[str, Any],
                 *, publishing: bool = False) -> None:
        spec = self._spec(target)
        self._validation_warnings: List[str] = []
        errors: List[str] = []
        for field in spec['required']:
            if data.get(field) in (None, ''):
                errors.append(f'{field} 不能为空')

        if target == 'control_parameter_value':
            from meta.core.control_parameter_service import validate_typed_value
            from meta.services.rule_config_semantic_guard import (
                RuleConfigSemanticError,
                validate_control_parameter_value,
            )

            definition = self._one(
                "SELECT * FROM control_parameter_defs WHERE id = ? AND status = 'active'",
                (data.get('control_parameter_id'),))
            if not definition:
                errors.append('控制参数定义不存在或已停用')
            else:
                value = data.get('value')
                if value not in (None, ''):
                    try:
                        validate_typed_value(definition, value)
                    except Exception as e:  # noqa: BLE001
                        errors.append(f'取值不合法: {e}')
            for field, table in (('document_type_id', 'type_definitions'),
                                 ('line_type_id', 'type_definitions'),
                                 ('item_group_id', 'item_groups')):
                value = data.get(field)
                if value is not None and not self._exists(table, value):
                    errors.append(f'{field} 引用的记录不存在: {value}')
            if publishing and not errors:
                exclude_ids = []
                if data.get('id') is not None:
                    exclude_ids.append(data.get('id'))
                try:
                    exclude_ids.extend(
                        row.get('id')
                        for row in self._active_rows(target, data))
                except Exception:  # noqa: BLE001 - 查询失败交给 semantic guard fail-closed
                    pass
                check_data = dict(data)
                check_data['status'] = 'active'
                try:
                    validate_control_parameter_value(
                        self.ds, check_data, exclude_ids=exclude_ids,
                        check_uniqueness=True, fail_closed=True)
                except RuleConfigSemanticError as exc:
                    errors.append('[%s] %s' % (exc.code, exc.message))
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
        elif target == 'decision_table':
            self._validate_decision_table(data, errors)
        elif target == 'decision_definition':
            self._validate_decision_definition(data, errors)
        elif target == 'decision_variant':
            self._validate_decision_variant(data, errors, publishing=publishing)
        if target in ('decision_table', 'decision_definition',
                      'decision_variant'):
            self._validate_previous_ids(target, data, errors)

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
                code = getattr(e, 'code', None) or 'RULE_CONDITION_INVALID'
                errors.append(f'[{code}] {e}')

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
            from meta.core.rule_predicate import validate_condition
            for item in validate_condition(when):
                _bad('[%s] %s' % (item.get('code'), item.get('message')))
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

    def _validate_previous_ids(self, target: str, data: Dict[str, Any],
                               errors: List[str]) -> None:
        """曾用键别名校验：旧键不得复用、别名冲突、目标必须曾存在。"""
        from meta.core.rule_keys import normalize_previous_ids

        spec = self._spec(target)
        code_field = spec['natural_key']
        table = spec['table']
        current_key = str(data.get(code_field) or '').strip()
        prefix = f'{code_field}={current_key or "<unknown>"}: '
        try:
            previous_ids = normalize_previous_ids(data.get('previous_ids'))
        except ValueError as exc:
            errors.append(prefix + '[RULE_KEY_PREVIOUS_INVALID] ' + str(exc))
            return
        if current_key and current_key in previous_ids:
            errors.append(prefix + '[RULE_KEY_PREVIOUS_INVALID] previous_ids 不能包含当前键')
            return
        rows = self._scoped_query(
            f"SELECT id, {code_field} AS natural_key, status, previous_ids FROM {table} "
            "WHERE previous_ids IS NOT NULL") or []
        alias_set = set(previous_ids)
        for row in rows:
            row_key = str(row.get('natural_key') or '').strip()
            if row_key == current_key:
                continue
            try:
                row_prev = set(normalize_previous_ids(row.get('previous_ids')))
            except ValueError:
                row_prev = set()
            overlap = alias_set & row_prev
            if overlap:
                errors.append(
                    prefix + '[RULE_KEY_PREVIOUS_CONFLICT] previous_ids 已被 %s 占用: %s'
                    % (row_key, ','.join(sorted(overlap))))
            if current_key and current_key in row_prev:
                errors.append(
                    prefix + '[RULE_KEY_ALIAS_REUSED] 键已被 %s 声明为曾用键，不得复用'
                    % row_key)
        if not previous_ids:
            existing = self._scoped_query(
                f"SELECT status FROM {table} WHERE {code_field} = ?", (current_key,)) or []
            if existing and not any(str(r.get('status') or '') in ('active', 'draft')
                                    for r in existing):
                errors.append(
                    prefix + '[RULE_KEY_REUSED] 已发布并停用的键不得复用，请改用新键并声明 previous_ids')
            return
        for alias in previous_ids:
            existed = self._one(
                f"SELECT id FROM {table} WHERE {code_field} = ? LIMIT 1",
                (alias,))
            if existed is None:
                errors.append(
                    prefix + '[RULE_KEY_PREVIOUS_UNKNOWN] previous_ids 键不存在: %s' % alias)

    def _validate_decision_table(self, data: Dict[str, Any],
                                 errors: List[str]) -> None:
        """决策表头 + 行：复用 decision_table_compiler（规范 AST/typed output）。

        [§13.4 / M7a] 默认 standard：unique exact/suspect 阻断，unknown WARNING；
        严格模式与 allowlist 由编译器统一解析，发布不再自行读取开关。
        """
        from meta.core.decision_table_compiler import validate_table
        from meta.services.rule_custom_field_service import (
            load_active_custom_fields,
        )

        custom_fields = load_active_custom_fields(
            str(data.get('object_id') or ''), self.ds)
        report = validate_table(
            data, data.get('entries') or [], custom_fields=custom_fields)
        errors.extend(report.get('errors') or [])
        # 允许重叠告警（如 RULE_OVERLAP_WAIVED/UNKNOWN）进入发布审计
        self._validation_warnings.extend(report.get('warnings') or [])

    def _validate_decision_definition(self, data: Dict[str, Any],
                                      errors: List[str]) -> None:
        """命名决策：显式 source_* 列组合 + 依赖存在/停用/成环校验。"""
        import re

        from meta.core.models import registry
        from meta.core.rule_keys import RULE_TYPES
        from meta.core.rule_type_registry import RULE_TYPE_SPECS

        key = str(data.get('key') or '').strip()
        prefix = f'key={key or "<unknown>"}: '
        if not key:
            errors.append(prefix + 'key 不能为空')
        elif not re.match(r'^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)*$', key):
            errors.append(prefix + 'key 必须是小写 slug（可含点分段）')

        source_kind = str(data.get('source_kind') or '').strip()
        table_code = str(data.get('source_table_code') or '').strip()
        object_id = str(data.get('source_object_id') or '').strip()
        rule_type = str(data.get('source_rule_type') or '').strip()
        key_prefix = str(data.get('source_rule_key_prefix') or '').strip()
        valid_rule_types = set(RULE_TYPES) | {
            spec.id for spec in RULE_TYPE_SPECS}
        if source_kind == 'decision_table':
            if not table_code:
                errors.append(prefix + '[DECISION_SOURCE_INVALID] decision_table 来源必须填写 source_table_code')
            if object_id or rule_type or key_prefix:
                errors.append(prefix + '[DECISION_SOURCE_INVALID] decision_table 来源不得填写 rule_set 列')
            if table_code and not self._one(
                    "SELECT id FROM decision_tables WHERE code = ? "
                    "AND status IN ('active', 'draft')", (table_code,)):
                errors.append(prefix + '[DECISION_SOURCE_TABLE_UNKNOWN] 来源决策表不存在: %s' % table_code)
        elif source_kind == 'rule_set':
            if table_code:
                errors.append(prefix + '[DECISION_SOURCE_INVALID] rule_set 来源不得填写 source_table_code')
            if not object_id:
                errors.append(prefix + '[DECISION_SOURCE_INVALID] rule_set 来源必须填写 source_object_id')
            elif registry.get(object_id) is None:
                errors.append(prefix + '[DECISION_SOURCE_OBJECT_UNKNOWN] 来源对象不存在: %s' % object_id)
            if bool(rule_type) == bool(key_prefix):
                errors.append(prefix + '[DECISION_SOURCE_INVALID] source_rule_type 与 source_rule_key_prefix 必须且只能填一个')
            elif rule_type and rule_type not in valid_rule_types:
                errors.append(prefix + '[DECISION_SOURCE_INVALID] source_rule_type 非法: %s' % rule_type)
        else:
            errors.append(prefix + '[DECISION_SOURCE_INVALID] source_kind 必须是 decision_table 或 rule_set')

        dependencies = data.get('dependencies') or []
        seen = set()
        dep_keys: List[str] = []
        for index, dep in enumerate(dependencies):
            if not isinstance(dep, dict):
                errors.append(prefix + 'dependencies[%d] 必须是对象' % index)
                continue
            dep_key = str(dep.get('depends_on_key') or '').strip()
            if not dep_key:
                errors.append(prefix + '[DECISION_DEP_UNKNOWN] dependencies[%d].depends_on_key 不能为空' % index)
                continue
            if dep_key == key:
                errors.append(prefix + '[DECISION_DEP_CYCLE] 不能依赖自身: %s' % dep_key)
                continue
            if dep_key in seen:
                errors.append(prefix + '[DECISION_DEP_DUPLICATE] 依赖重复: %s' % dep_key)
                continue
            seen.add(dep_key)
            dep_keys.append(dep_key)
            target = self._one(
                "SELECT status FROM decision_definitions WHERE key = ? "
                "ORDER BY CASE status WHEN 'draft' THEN 0 WHEN 'active' THEN 1 ELSE 2 END, id DESC LIMIT 1",
                (dep_key,))
            if not target:
                errors.append(prefix + '[DECISION_DEP_UNKNOWN] 依赖的决策不存在: %s' % dep_key)
            elif str(target.get('status') or '') not in ('active', 'draft'):
                errors.append(prefix + '[DECISION_DEP_DISABLED] 依赖的决策已停用: %s' % dep_key)

        if key and dep_keys and not errors:
            graph = self._definition_dependency_graph()
            graph[key] = list(dep_keys)
            if self._has_cycle_from(key, graph):
                errors.append(prefix + '[DECISION_DEP_CYCLE] 命名决策依赖成环')

    def _variant_target_statuses(self, target_type: str,
                                 target_key: str) -> List[str]:
        spec = RULE_TARGETS.get(target_type) or {}
        table = spec.get('table')
        key_column = spec.get('natural_key')
        if not table or not key_column or not target_key:
            return []
        try:
            rows = self._scoped_query(
                f"SELECT status FROM {table} WHERE {key_column} = ?",
                (target_key,)) or []
        except Exception:  # noqa: BLE001 - 未迁移环境按不可用处理
            return []
        return [str(row.get('status') or '') for row in rows]

    def _validate_decision_variant(self, data: Dict[str, Any],
                                   errors: List[str],
                                   *, publishing: bool = False) -> None:
        """决策变体：owner 纯校验 + 目标可用性 + active 冲突阻断。"""
        from meta.core import rule_customization as rc

        code = str(data.get('code') or '').strip()
        prefix = f'code={code or "<unknown>"}: '
        for code_name, message in rc.validate_variant_payload(data):
            errors.append(prefix + '[%s] %s' % (code_name, message))

        target_type = str(data.get('target_type') or '').strip()
        if target_type in rc.VARIANT_TARGET_TYPES:
            for role, key in (('base_key', data.get('base_key')),
                              ('variant_key', data.get('variant_key'))):
                target_key = str(key or '').strip()
                if not target_key:
                    continue
                statuses = self._variant_target_statuses(
                    target_type, target_key)
                if not any(status in ('active', 'draft') for status in statuses):
                    errors.append(
                        prefix + '[%s] %s 目标不存在: %s'
                        % (rc.RULE_VARIANT_TARGET_UNAVAILABLE, role,
                           target_key))
                elif publishing and 'active' not in statuses:
                    errors.append(
                        prefix + '[%s] 发布要求 %s 目标为 active: %s'
                        % (rc.RULE_VARIANT_TARGET_UNAVAILABLE, role,
                           target_key))

            base_key = str(data.get('base_key') or '').strip()
            if base_key:
                try:
                    rows = self._scoped_query(
                        "SELECT * FROM decision_variants "
                        "WHERE target_type = ? AND base_key = ? "
                        "AND status = 'active'",
                        (target_type, base_key)) or []
                except Exception:  # noqa: BLE001
                    rows = []
                for row in rows:
                    if (data.get('id') is not None
                            and row.get('id') == data.get('id')):
                        continue
                    if rc.variants_conflict(data, row):
                        errors.append(
                            prefix + '[%s] 与 active 变体 %s 作用域/生效期/'
                            '优先级冲突' % (rc.RULE_VARIANT_SCOPE_CONFLICT,
                                           row.get('code')))

    def _definition_dependency_graph(self) -> Dict[str, List[str]]:
        """加载所有命名决策 key → 直接依赖 key 列表（当前候选由调用方覆盖）。"""
        graph: Dict[str, List[str]] = {}
        try:
            rows = self._scoped_query(
                "SELECT id, key FROM decision_definitions", ()) or []
            by_id = {}
            for row in rows:
                key = str(row.get('key') or '')
                if not key:
                    continue
                by_id[row.get('id')] = key
                graph.setdefault(key, [])
            dep_rows = self._scoped_query(
                "SELECT decision_id, depends_on_key FROM decision_dependencies "
                "ORDER BY decision_id ASC, seq ASC, id ASC", ()) or []
            for dep in dep_rows:
                owner = by_id.get(dep.get('decision_id'))
                dep_key = str(dep.get('depends_on_key') or '')
                if owner and dep_key and dep_key not in graph[owner]:
                    graph[owner].append(dep_key)
        except Exception:  # noqa: BLE001 - 表不可用时退回空图（单键校验仍生效）
            return {}
        return graph

    @staticmethod
    def _has_cycle_from(start: str, graph: Dict[str, List[str]]) -> bool:
        visiting = set()
        visited = set()

        def _walk(node: str) -> bool:
            if node in visiting:
                return True
            if node in visited:
                return False
            visiting.add(node)
            for nxt in graph.get(node) or []:
                if _walk(nxt):
                    return True
            visiting.discard(node)
            visited.add(node)
            return False

        return _walk(start)

    # ------------------------------------------------------------------
    # 查询辅助
    # ------------------------------------------------------------------

    def _spec(self, target: str) -> Dict[str, Any]:
        spec = RULE_TARGETS.get(target)
        if not spec:
            raise RuleConfigError(
                '不支持的配置目标: {0}；可选 {1}'.format(target, list(RULE_TARGETS)))
        return spec

    def _write_draft_header(self, spec: Dict[str, Any], data: Dict[str, Any],
                            existing: Optional[Dict[str, Any]],
                            now: str) -> Any:
        if existing:
            values = {f: data.get(f) for f in spec['value_fields']}
            sets = ', '.join(f'{f} = ?' for f in values)
            self._scoped_execute(
                f"UPDATE {spec['table']} SET {sets} WHERE id = ?",
                tuple(list(values.values()) + [existing['id']]))
            return existing['id']
        columns = list(spec['key_fields']) + list(spec['value_fields'])
        row = {f: data.get(f) for f in columns}
        row['status'] = 'draft'
        row['created_at'] = now
        placeholders = ', '.join('?' for _ in row)
        self._scoped_execute(
            f"INSERT INTO {spec['table']} ({', '.join(row)}) VALUES ({placeholders})",
            tuple(row.values()))
        return self._last_id(spec['table'])

    @staticmethod
    def _child_columns(target: str) -> Tuple[str, ...]:
        if target == 'decision_table':
            return ('seq', 'condition_json', 'output_json', 'enabled',
                    'effective_from', 'effective_to')
        if target == 'decision_definition':
            return ('seq', 'depends_on_key')
        return ()

    def _delete_children(self, target: str, parent_id: Any) -> None:
        spec = self._spec(target)
        child_table = spec.get('child_table')
        if not child_table:
            return
        self._scoped_execute(
            f"DELETE FROM {child_table} WHERE {spec['child_fk']} = ?",
            (parent_id,))

    def _replace_children(self, target: str, parent_id: Any,
                          children: List[Any]) -> None:
        spec = self._spec(target)
        child_table = spec.get('child_table')
        if not child_table:
            return
        self._delete_children(target, parent_id)
        columns = self._child_columns(target)
        fk = spec['child_fk']
        now = _now()
        for child in children or []:
            if not isinstance(child, dict):
                continue
            row = {fk: parent_id}
            for column in columns:
                row[column] = child.get(column)
            if target == 'decision_table':
                row['enabled'] = 1 if child.get('enabled', True) else 0
            row['created_at'] = now
            placeholders = ', '.join('?' for _ in row)
            self._scoped_execute(
                f"INSERT INTO {child_table} ({', '.join(row)}) "
                f"VALUES ({placeholders})",
                tuple(row.values()))

    def _normalize_decision_header(
            self, target: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        """按 target/schema 元数据归一决策表/命名决策头字段（不手抄字段列表）。"""
        from meta.core.schema_metadata import (
            schema_field_defaults,
            schema_required_fields,
        )

        def _text(value: Any) -> Optional[str]:
            if value is None or value == '':
                return None
            return str(value).strip()

        spec = self._spec(target)
        schema = spec.get('schema')
        required = set(schema_required_fields(schema)) if schema else set()
        defaults = schema_field_defaults(schema) if schema else {}
        header: Dict[str, Any] = {}
        for field in spec['key_fields']:
            header[field] = _text(payload.get(field)) or ''
        for field in spec['value_fields']:
            raw = payload.get(field)
            if raw is None and field in defaults:
                raw = defaults.get(field)
            if field == 'previous_ids':
                header[field] = self._canonical_previous_ids(raw)
            elif field in required:
                header[field] = _text(raw) or ''
            else:
                header[field] = _text(raw)
        return header

    def _normalize_decision(self, target: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        def _text(value: Any) -> Optional[str]:
            if value is None or value == '':
                return None
            return str(value).strip()

        if target == 'decision_table':
            entries_raw = payload.get('entries') or []
            entries: List[Dict[str, Any]] = []
            for index, raw in enumerate(entries_raw if isinstance(entries_raw, list) else []):
                if not isinstance(raw, dict):
                    entries.append({'seq': index + 1, 'condition_json': '',
                                    'output_json': '', 'enabled': True})
                    continue
                seq = raw.get('seq')
                seq_value: Any = index + 1 if seq in (None, '') else _to_int(seq)
                condition_raw = raw.get('condition_json', raw.get('condition'))
                output_raw = raw.get('output_json', raw.get('output'))
                condition_text = self._canonical_json_or_raw(condition_raw, normalize_ast=True)
                output_text = self._canonical_json_or_raw(output_raw, normalize_ast=False)
                enabled = raw.get('is_enabled', raw.get('enabled', True))
                if isinstance(enabled, str):
                    enabled = enabled.strip().lower() not in ('', '0', 'false', 'no', 'off')
                entries.append({
                    'seq': seq_value,
                    'condition_json': condition_text,
                    'output_json': output_text,
                    'enabled': bool(enabled),
                    'effective_from': _text(raw.get('effective_from')),
                    'effective_to': _text(raw.get('effective_to')),
                })
            header = self._normalize_decision_header(target, payload)
            header['entries'] = entries
            return header

        deps_raw = payload.get('dependencies') or []
        dependencies: List[Dict[str, Any]] = []
        for index, raw in enumerate(deps_raw if isinstance(deps_raw, list) else []):
            if not isinstance(raw, dict):
                continue
            seq = raw.get('seq')
            seq_value = _to_int(seq) if seq not in (None, '') else index + 1
            dependencies.append({
                'seq': seq_value,
                'depends_on_key': _text(raw.get('depends_on_key')) or '',
            })
        header = self._normalize_decision_header(target, payload)
        header['dependencies'] = dependencies
        return header

    def _normalize_variant(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """按 schema 元数据归一决策变体头字段（priority 整数，空作用域通配）。"""
        from meta.core.schema_metadata import (
            schema_field_defaults,
            schema_required_fields,
        )

        def _text(value: Any) -> Optional[str]:
            if value is None or value == '':
                return None
            return str(value).strip()

        spec = self._spec('decision_variant')
        schema = spec.get('schema')
        required = set(schema_required_fields(schema)) if schema else set()
        defaults = schema_field_defaults(schema) if schema else {}
        header: Dict[str, Any] = {}
        for field in spec['key_fields']:
            header[field] = _text(payload.get(field)) or ''
        for field in spec['value_fields']:
            raw = payload.get(field)
            if raw in (None, '') and field in defaults:
                raw = defaults.get(field)
            if field == 'previous_ids':
                header[field] = self._canonical_previous_ids(raw)
            elif field == 'priority':
                if raw in (None, ''):
                    header[field] = 0
                elif isinstance(raw, bool):
                    header[field] = raw
                else:
                    try:
                        header[field] = _to_int(raw)
                    except RuleConfigError:
                        header[field] = raw
            elif field in required:
                header[field] = _text(raw) or ''
            else:
                header[field] = _text(raw)
        return header

    @staticmethod
    def _canonical_previous_ids(value: Any) -> Optional[str]:
        from meta.core.rule_keys import previous_ids_to_json
        try:
            return previous_ids_to_json(value)
        except ValueError:
            if value in (None, ''):
                return None
            return str(value).strip() or None

    @staticmethod
    def _canonical_json_or_raw(value: Any, *, normalize_ast: bool) -> str:
        if value is None or value == '':
            return ''
        if isinstance(value, (dict, list)):
            parsed: Any = value
        else:
            text = str(value).strip()
            try:
                parsed = json.loads(text)
            except (TypeError, ValueError):
                return text
        if normalize_ast:
            try:
                from meta.core.rule_predicate import normalize_condition
                parsed = normalize_condition(parsed)
            except ValueError:
                pass
        try:
            return json.dumps(parsed, ensure_ascii=False, sort_keys=True,
                              separators=(',', ':'))
        except (TypeError, ValueError):
            return str(parsed)

    def normalize_target(self, target: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        """公开归一入口：供 diff / 运营工具复用同一套 schema 归一逻辑。"""
        return self._normalize(target, payload)

    def _normalize(self, target: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        spec = self._spec(target)
        if target == 'contract_clause_rule':
            return self._normalize_clause_rule(payload)
        if target in ('decision_table', 'decision_definition'):
            return self._normalize_decision(target, payload)
        if target == 'decision_variant':
            return self._normalize_variant(payload)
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
        row = self._one(f"SELECT * FROM {spec['table']} WHERE id = ?", (row_id,))
        if row is None:
            return None
        if spec.get('aggregate'):
            child_table = spec.get('child_table')
            fk = spec.get('child_fk')
            children_field = spec.get('children_field') or 'entries'
            try:
                children = self._scoped_query(
                    f"SELECT * FROM {child_table} WHERE {fk} = ? "
                    f"ORDER BY seq ASC, id ASC", (row_id,)) or []
            except Exception:  # noqa: BLE001
                children = []
            row[children_field] = [dict(item) for item in children]
        return row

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
        if target == 'decision_table':
            return str(row.get('code') or '')
        if target == 'decision_definition':
            return str(row.get('key') or '')
        if target == 'decision_variant':
            return str(row.get('code') or '')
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
            raw_key = str(rule_key or '')
            if target and raw_key.startswith(f'{target}:'):
                return f'{prefix}{raw_key.split(":", 1)[1]}', 'exact'
            return f'{prefix}{raw_key}', 'exact'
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
            from meta.core.decision_table_compiler import (
                invalidate_decision_table_cache,
            )
            from meta.core.rule_customization import (
                invalidate_customization_cache,
            )

            get_control_parameter_resolver().invalidate()
            get_line_type_resolver().invalidate()
            invalidate_simulate_cache()
            invalidate_effective_rules_cache()
            invalidate_decision_table_cache()
            invalidate_customization_cache()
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