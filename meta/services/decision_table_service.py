# -*- coding: utf-8 -*-
"""决策表配置服务（spec-rule-model-evolution §9.4 / FR-005 / M4）。

职责：
  - 读取 ``decision_tables`` + ``decision_table_entries``（仅读；写入走发布流）；
  - 编译 active/draft 表并缓存（发布/回滚/草稿保存后由发布服务失效）；
  - 提供求值（evaluate）、试算（simulate，统一信封）与规则目录描述器数据；
  - 不处理处置动作副作用（由调用方消费 typed decision）。

发布状态机复用 ``rule_config_publish_service``（draft → active → inactive / rollback）。
"""
from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Dict, List, Mapping, Optional, Sequence

from meta.core.decision_table_compiler import (
    ROW_ORDER_SQL,
    DecisionTableCompileError,
    DecisionTableError,
    cache_table,
    cached_table,
    compile_table,
    evaluate_table,
    invalidate_decision_table_cache,
    serialize_evaluation,
)
from meta.core.rule_keys import decision_table_key


class DecisionTableNotFound(DecisionTableError):
    """决策表或指定状态版本不存在。"""

    def __init__(self, message: str):
        super().__init__(message, code='DECISION_TABLE_NOT_FOUND')


class DecisionTableService:
    """决策表只读服务 + 求值/试算（数据源可注入便于测试）。"""

    def __init__(self, data_source=None):
        self._ds = data_source

    @property
    def ds(self):
        if self._ds is None:
            self._ds = _meta_db()
        return self._ds

    def _query(self, sql: str, params: tuple = ()) -> List[Dict[str, Any]]:
        from meta.core.tenant_sql_guard import tenant_scoped_query
        return tenant_scoped_query(self.ds, sql, params)

    # ------------------------------------------------------------------
    # 读取
    # ------------------------------------------------------------------
    def list_tables(self, *, include_inactive: bool = True,
                    status: Optional[str] = None) -> List[Dict[str, Any]]:
        clauses = []
        params: List[Any] = []
        if status:
            clauses.append('status = ?')
            params.append(str(status))
        elif not include_inactive:
            clauses.append("status != 'inactive'")
        where = (' WHERE ' + ' AND '.join(clauses)) if clauses else ''
        rows = self._query(
            'SELECT * FROM decision_tables%s ORDER BY code ASC, id DESC' % where,
            tuple(params))
        counts: Dict[Any, int] = {}
        try:
            count_rows = self._query(
                'SELECT table_id, COUNT(*) AS cnt FROM decision_table_entries '
                'GROUP BY table_id')
            counts = {row.get('table_id'): int(row.get('cnt') or 0)
                      for row in count_rows}
        except Exception:  # 明细表不可用时列表仍可见
            counts = {}
        for row in rows:
            row['entry_count'] = counts.get(row.get('id'), 0)
        return rows

    def _entries_for(self, table_id: Any) -> List[Dict[str, Any]]:
        return self._query(
            'SELECT * FROM decision_table_entries WHERE table_id = ? '
            'ORDER BY seq ASC, id ASC', (table_id,))

    def _row_by_id(self, table_id: Any) -> Optional[Dict[str, Any]]:
        rows = self._query(
            'SELECT * FROM decision_tables WHERE id = ?', (table_id,))
        return rows[0] if rows else None

    def _rows_for_code(self, code: str) -> List[Dict[str, Any]]:
        return self._query(
            'SELECT * FROM decision_tables WHERE code = ? ORDER BY id DESC',
            (code,))

    def _alias_code(self, code: str) -> Optional[str]:
        """旧编码别名解析：优先 active/draft 声明的 previous_ids 目标。"""
        try:
            from meta.core.rule_keys import normalize_previous_ids
            rows = self._query(
                'SELECT code, status, id, previous_ids FROM decision_tables '
                'WHERE previous_ids IS NOT NULL ORDER BY id DESC')
        except Exception:  # noqa: BLE001 - 旧库未加列/表不可用时不做别名解析
            return None
        rank = {'active': 3, 'draft': 2, 'inactive': 1}
        best = None
        best_rank = 0
        for row in rows:
            try:
                previous_ids = normalize_previous_ids(row.get('previous_ids'))
            except ValueError:
                continue
            if code not in previous_ids:
                continue
            row_rank = rank.get(str(row.get('status') or ''), 0)
            if row_rank > best_rank:
                best = str(row.get('code') or '').strip() or None
                best_rank = row_rank
        return best

    @staticmethod
    def _pick_from_rows(rows: List[Dict[str, Any]], status: Optional[str],
                        preferred: Sequence[str]) -> Optional[Dict[str, Any]]:
        if not rows:
            return None
        if status:
            for row in rows:
                if row.get('status') == status:
                    return row
            return None
        for wanted in preferred:
            for row in rows:
                if row.get('status') == wanted:
                    return row
        return rows[0]

    def _pick_row(self, code: str, status: Optional[str] = None,
                  preferred: Sequence[str] = ('active', 'draft')) -> Optional[Dict[str, Any]]:
        target = self._alias_code(code)
        if target and target != code:
            picked = self._pick_from_rows(
                self._rows_for_code(target), status, preferred)
            if picked is not None:
                return picked
        return self._pick_from_rows(
            self._rows_for_code(code), status, preferred)

    def get_table(self, code: str, *, status: Optional[str] = None) -> Optional[Dict[str, Any]]:
        row = self._pick_row(code, status=status)
        if row is None:
            return None
        return {'table': row, 'entries': self._entries_for(row.get('id'))}

    def get_table_by_id(self, table_id: Any) -> Optional[Dict[str, Any]]:
        row = self._row_by_id(table_id)
        if row is None:
            return None
        return {'table': row, 'entries': self._entries_for(row.get('id'))}

    def get_active(self, code: str) -> Optional[Dict[str, Any]]:
        return self.get_table(code, status='active')

    def get_draft(self, code: str) -> Optional[Dict[str, Any]]:
        return self.get_table(code, status='draft')

    # ------------------------------------------------------------------
    # 编译与缓存
    # ------------------------------------------------------------------
    @staticmethod
    def _db_sig(table_row: Mapping[str, Any],
                entries: Sequence[Mapping[str, Any]]) -> tuple:
        entry_sig = tuple(
            (entry.get('id'), entry.get('seq'), entry.get('enabled'),
             entry.get('condition_json'), entry.get('output_json'),
             entry.get('effective_from'), entry.get('effective_to'))
            for entry in entries
        )
        return (table_row.get('id'), table_row.get('code'),
                table_row.get('decision_type'), table_row.get('hit_policy'),
                table_row.get('status'), table_row.get('version'),
                table_row.get('effective_from'), table_row.get('effective_to'),
                entry_sig)

    def compile_row(self, table_row: Mapping[str, Any],
                    entries: Sequence[Mapping[str, Any]],
                    *, strict: bool = False) -> Dict[str, Any]:
        from meta.services.rule_custom_field_service import (
            load_active_custom_fields,
        )
        custom_fields = load_active_custom_fields(
            str(table_row.get('object_id') or ''), self.ds)
        compiled = compile_table(
            table_row, entries, strict=strict, custom_fields=custom_fields)
        compiled['_db_sig'] = self._db_sig(table_row, entries)
        from meta.core.rule_custom_fields import custom_field_alias_map
        compiled['custom_field_aliases'] = custom_field_alias_map(custom_fields)
        return compiled

    def get_compiled(self, code: str, *, include_draft: bool = False,
                     strict: bool = False) -> Dict[str, Any]:
        if include_draft:
            draft = self.get_draft(code)
            if draft is not None:
                return self.compile_row(draft['table'], draft['entries'],
                                        strict=strict)
        active = self.get_active(code)
        if active is None:
            if include_draft:
                draft = self.get_draft(code)
                if draft is not None:
                    return self.compile_row(draft['table'], draft['entries'],
                                            strict=strict)
            raise DecisionTableNotFound('决策表 %s 没有已发布(active)版本' % code)
        sig = self._db_sig(active['table'], active['entries'])
        cached = cached_table(code)
        if cached is not None and cached.get('_db_sig') == sig:
            return cached
        compiled = self.compile_row(active['table'], active['entries'],
                                    strict=strict)
        if compiled['table'].get('status') == 'active':
            cache_table(code, compiled)
        return compiled

    # ------------------------------------------------------------------
    # 求值与试算
    # ------------------------------------------------------------------
    def evaluate_compiled(self, compiled: Mapping[str, Any],
                          record: Mapping[str, Any], *,
                          context: Any = None,
                          now: Any = None) -> Dict[str, Any]:
        if not isinstance(record, Mapping):
            raise DecisionTableError('record 必须是映射',
                                     code='DECISION_TABLE_INPUT_INVALID')
        aliases = compiled.get('custom_field_aliases') or {}
        if aliases:
            from meta.core.rule_custom_fields import apply_custom_field_aliases
            record = apply_custom_field_aliases(record, aliases)
        return evaluate_table(compiled, record, context=context, now=now)

    def _resolve_table_code(self, code: str, customization_context: Any):
        if customization_context is None:
            return code, None
        from meta.core.rule_customization import (
            VariantResolutionError,
            resolve_variant,
        )
        try:
            resolution = resolve_variant(
                'decision_table', code, customization_context,
                data_source=self.ds)
        except VariantResolutionError as exc:
            raise DecisionTableError(exc.message, code=exc.code) from exc
        return resolution.resolved_key, resolution

    @staticmethod
    def _merge_customization_context(context: Any,
                                     customization_context: Any) -> Any:
        if customization_context is None:
            return context
        if isinstance(context, Mapping):
            merged = dict(context)
            merged.setdefault('customization_context', customization_context)
            return merged
        return {'customization_context': customization_context}

    def evaluate(self, code: str, record: Mapping[str, Any], *,
                 context: Any = None, now: Any = None,
                 include_draft: bool = False,
                 customization_context: Any = None) -> Dict[str, Any]:
        resolved_code, resolution = self._resolve_table_code(
            code, customization_context)
        eval_context = self._merge_customization_context(
            context, customization_context)
        compiled = self.get_compiled(
            resolved_code, include_draft=include_draft)
        raw = self.evaluate_compiled(
            compiled, record, context=eval_context, now=now)
        payload = serialize_evaluation(raw)
        result = {
            'ok': True,
            'status': 'ok',
            'scenario': 'decision_table',
            'table_code': resolved_code,
            'rule_key': decision_table_key(resolved_code),
            'decision_type': payload.get('decision_type'),
            'hit_policy': payload.get('hit_policy'),
            'decision': payload.get('decision'),
            'candidates': payload.get('candidates') or [],
            'selected': payload.get('selected') or [],
            'decisions': payload.get('decisions') or [],
            'explain': payload.get('explain') or [],
            'unmatched_reason': payload.get('unmatched_reason') or '',
            'final': payload.get('final'),
            'source_version': compiled.get('source_version') or '',
            'table_id': compiled['table'].get('id'),
            'row_order': ROW_ORDER_SQL,
        }
        if resolution is not None:
            result['requested_table_code'] = code
            result['customization'] = resolution.to_dict()
        return result

    def simulate(self, code: str, *,
                 record: Optional[Mapping[str, Any]] = None,
                 context: Any = None,
                 config_mode: str = 'baseline',
                 now: Any = None,
                 customization_context: Any = None) -> Dict[str, Any]:
        record = dict(record or {})
        mode = str(config_mode or 'baseline').lower()
        if mode not in ('baseline', 'draft', 'both'):
            raise DecisionTableError(
                'config_mode 非法: %s；可选 baseline/draft/both' % config_mode,
                code='DECISION_TABLE_INPUT_INVALID')
        resolved_code, resolution = self._resolve_table_code(
            code, customization_context)
        eval_context = self._merge_customization_context(
            context, customization_context)

        def _run(compiled: Mapping[str, Any]) -> Dict[str, Any]:
            eval_record = record
            aliases = compiled.get('custom_field_aliases') or {}
            if aliases:
                from meta.core.rule_custom_fields import apply_custom_field_aliases
                eval_record = apply_custom_field_aliases(record, aliases)
            raw = evaluate_table(
                compiled, eval_record, context=eval_context, now=now)
            return serialize_evaluation(raw)

        baseline = draft = None
        baseline_version = draft_version = ''
        if mode in ('baseline', 'both'):
            active = self.get_active(resolved_code)
            if active is None:
                raise DecisionTableNotFound(
                    '决策表 %s 没有已发布(active)版本' % resolved_code)
            baseline_compiled = self.get_compiled(resolved_code)
            baseline_version = baseline_compiled.get('source_version') or ''
            baseline = _run(baseline_compiled)
        if mode in ('draft', 'both'):
            draft_data = self.get_draft(resolved_code)
            if draft_data is None:
                raise DecisionTableNotFound(
                    '决策表 %s 没有草稿(draft)版本' % resolved_code)
            draft_compiled = self.compile_row(
                draft_data['table'], draft_data['entries'])
            draft_version = draft_compiled.get('source_version') or ''
            draft = _run(draft_compiled)

        primary = baseline or draft or {}
        result = {
            'ok': True,
            'status': 'ok',
            'scenario': 'decision_table',
            'config_mode': mode,
            'table_code': resolved_code,
            'rule_key': decision_table_key(resolved_code),
            'decision': primary.get('decision'),
            'candidates': primary.get('candidates') or [],
            'selected': primary.get('selected') or [],
            'decisions': primary.get('decisions') or [],
            'explain': primary.get('explain') or [],
            'unmatched_reason': primary.get('unmatched_reason') or '',
            'final': primary.get('final'),
            'source_version': draft_version or baseline_version or resolved_code,
            'cached_at': _now_text(),
            'cached': False,
        }
        if resolution is not None:
            result['requested_table_code'] = code
            result['customization'] = resolution.to_dict()
        if mode == 'both':
            result['baseline'] = baseline
            result['draft'] = draft
            result['diff'] = _diff(baseline, draft)
            result['decision'] = (draft or {}).get('decision')
            result['candidates'] = (draft or {}).get('candidates') or []
            result['selected'] = (draft or {}).get('selected') or []
            result['decisions'] = (draft or {}).get('decisions') or []
            result['explain'] = (draft or {}).get('explain') or []
            result['unmatched_reason'] = (draft or {}).get('unmatched_reason') or ''
            result['final'] = (draft or {}).get('final')
        return result

    def list_active_for_object(self, object_type: str) -> List[Dict[str, Any]]:
        rows = self.list_tables(status='active')
        result: List[Dict[str, Any]] = []
        for row in rows:
            if str(row.get('object_id') or '') != str(object_type):
                continue
            try:
                result.append(self.get_compiled(str(row.get('code') or '')))
            except (DecisionTableError, DecisionTableCompileError):
                continue
        return result

    @staticmethod
    def invalidate_cache(code: Optional[str] = None) -> None:
        invalidate_decision_table_cache(code)


def _now_text() -> str:
    return datetime.now().strftime('%Y-%m-%dT%H:%M:%S')


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False,
                      separators=(',', ':'), default=str)


def _diff(baseline: Optional[Dict[str, Any]],
          draft: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    diffs: List[Dict[str, Any]] = []
    for key in ('decision', 'candidates', 'selected', 'decisions',
                'unmatched_reason', 'final'):
        left = (baseline or {}).get(key)
        right = (draft or {}).get(key)
        if _canonical(left) != _canonical(right):
            diffs.append({'key': key, 'baseline': left, 'draft': right})
    return diffs


def _meta_db():
    from meta.core.db_path import get_meta_db_path
    from meta.core.datasource import get_data_source
    return get_data_source('sqlite', database=get_meta_db_path())


def get_decision_table_service() -> DecisionTableService:
    return DecisionTableService()
