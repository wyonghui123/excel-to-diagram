# -*- coding: utf-8 -*-
"""[MTD P2-1 2026-12-23] 主数据只读快照统一刷新/审计服务。

设计约束（spec-masterdata-target-dependency-2026-12-23 §4.4 / P2-1）：
  · 快照关系元数据唯一来源 = schema `fields[].snapshot_source`；
  · 失效策略缺省值唯一来源 = `masterdata_target_contract.snapshot_default_policy`
    读取的 `snapshot_defaults`（代码内不隐藏默认值、不回填 schema）；
  · 按 `invalidation` 分派：
      - read_through：读路径实时解析，不写快照列；
      - on_write：写入方同事务调用 `refresh_snapshot`，值变化时刷新快照列；
      - ttl：超过 `ttl_seconds` 后刷新。
"""
from __future__ import annotations

import datetime as _dt
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from meta.core.declaration_schema import SNAPSHOT_INVALIDATION_VALUES
from meta.core.masterdata_target_contract import (
    ROOT,
    load_domain_config,
    snapshot_default_policy,
)
from meta.core.relation_contract import load_schema_documents
from meta.core.yaml_loader import parse_snapshot_source

_IDENT_RE = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*$')


class SnapshotContractError(ValueError):
    """快照声明/配置契约错误（非法 invalidation、缺 ttl_seconds、缺缺省策略等）。"""


@dataclass(frozen=True)
class SnapshotSpec:
    """一个快照字段的解析结果（元数据驱动，无硬编码对象清单）。"""

    object_id: str
    table: str
    field_id: str
    column: str
    source_object: str
    source_table: str
    source_field: str
    source_column: str
    via: str
    sync: str = ''
    declared_invalidation: Optional[str] = None
    ttl_seconds: Optional[int] = None
    invalidation: str = 'on_write'
    invalidation_source: str = 'declared'
    # relation | composite | self | unresolved
    lookup_mode: str = 'relation'
    # ((source_column, owner_column), ...)
    conditions: Tuple[Tuple[str, str], ...] = ()


def _ident(name: str) -> str:
    value = str(name or '')
    if not _IDENT_RE.match(value):
        raise SnapshotContractError('非法标识符: {0!r}'.format(name))
    return value


def _field_columns(raw: Mapping[str, Any]) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for item in raw.get('fields') or []:
        if not isinstance(item, Mapping):
            continue
        fid = str(item.get('id') or '').strip()
        if not fid:
            continue
        out[fid] = str(item.get('db_column') or fid)
    return out


def _owner_column(owner_cols: Mapping[str, str], field_id: str) -> str:
    return owner_cols.get(field_id, field_id)


def _resolve_lookup(owner_raw: Mapping[str, Any], owner_cols: Mapping[str, str],
                    source_raw: Mapping[str, Any], source_cols: Mapping[str, str],
                    source_object: str, source_field: str, source_column: str,
                    via: str) -> Tuple[str, Tuple[Tuple[str, str], ...]]:
    if '+' in via:
        conditions: List[Tuple[str, str]] = []
        for part in via.split('+'):
            part = part.strip()
            if not part or part not in source_cols:
                return 'unresolved', ()
            conditions.append((source_cols[part], _owner_column(owner_cols, part)))
        return 'composite', tuple(conditions)
    for relation in owner_raw.get('relations') or []:
        if not isinstance(relation, Mapping):
            continue
        if relation.get('target') != source_object:
            continue
        if str(relation.get('source_field') or '') != via:
            continue
        target_field = str(relation.get('target_field') or 'id')
        target_col = source_cols.get(target_field, target_field)
        return 'relation', ((target_col, _owner_column(owner_cols, via)),)
    if via == source_field or (
            source_field != 'id' and via.endswith('_' + source_field)):
        return 'self', ((source_column, _owner_column(owner_cols, via)),)
    return 'unresolved', ()


def resolve_invalidation(spec: Any, *, existing: bool = True,
                         config: Optional[Mapping[str, Any]] = None,
                         root: Optional[Path] = None) -> str:
    """解析字段失效策略：声明优先；缺省时唯一回落 `snapshot_defaults`。

    不得在代码里隐式给出默认值：配置缺失/非法一律抛 SnapshotContractError。
    """
    declared = getattr(spec, 'declared_invalidation', None)
    if declared is not None:
        value = str(declared).strip()
        if value not in SNAPSHOT_INVALIDATION_VALUES:
            raise SnapshotContractError(
                'invalidation 非法: {0!r}（允许 {1}）'.format(
                    declared, sorted(SNAPSHOT_INVALIDATION_VALUES)))
    else:
        value = snapshot_default_policy(existing, config, root=root)
        if not value:
            raise SnapshotContractError(
                '缺少 snapshot_defaults 缺省策略（禁止隐式默认）')
        if value not in SNAPSHOT_INVALIDATION_VALUES:
            raise SnapshotContractError(
                'snapshot_defaults 策略非法: {0!r}'.format(value))
    if value == 'ttl' and getattr(spec, 'ttl_seconds', None) is None:
        raise SnapshotContractError('invalidation=ttl 必须声明 ttl_seconds')
    return value


def load_snapshot_specs(root: Optional[Path] = None,
                        config: Optional[Mapping[str, Any]] = None,
                        *, existing: bool = True
                        ) -> List[SnapshotSpec]:
    """加载全部快照字段声明（按 object_id/field_id 排序，便于稳定审计输出）。"""
    base = Path(root) if root is not None else ROOT
    schemas = load_schema_documents(base)
    if config is None:
        config = load_domain_config(base)
    specs: List[SnapshotSpec] = []
    for object_id in sorted(schemas):
        owner_raw = schemas[object_id]
        owner_cols = _field_columns(owner_raw)
        owner_table = str(owner_raw.get('table_name') or '')
        for item in owner_raw.get('fields') or []:
            if not isinstance(item, Mapping):
                continue
            raw_snapshot = item.get('snapshot_source')
            if raw_snapshot in (None, ''):
                continue
            parsed = parse_snapshot_source(raw_snapshot)
            record = _build_spec(object_id, owner_raw, owner_cols, owner_table,
                                 item, parsed, schemas, config, base, existing)
            specs.append(record)
    specs.sort(key=lambda s: (s.object_id, s.field_id))
    return specs


def _build_spec(object_id: str, owner_raw: Mapping[str, Any],
                owner_cols: Mapping[str, str], owner_table: str,
                item: Mapping[str, Any], parsed: Mapping[str, Any],
                schemas: Mapping[str, Mapping[str, Any]],
                config: Mapping[str, Any], base: Path,
                existing: bool) -> SnapshotSpec:
    source_object = str(parsed.get('object') or '').strip()
    source_raw = schemas.get(source_object)
    if not isinstance(source_raw, Mapping):
        raise SnapshotContractError(
            '{0}.{1}: snapshot_source.object 不存在: {2!r}'.format(
                object_id, item.get('id'), source_object))
    source_table = str(source_raw.get('table_name') or '')
    if not owner_table or not source_table:
        raise SnapshotContractError(
            '{0}.{1}: 缺少 table_name'.format(object_id, item.get('id')))
    source_cols = _field_columns(source_raw)
    source_field = str(parsed.get('field') or 'id').strip()
    source_column = source_cols.get(source_field, source_field)
    via = str(parsed.get('via') or '').strip()
    if not via:
        raise SnapshotContractError(
            '{0}.{1}: snapshot_source.via 必填'.format(object_id, item.get('id')))
    lookup_mode, conditions = _resolve_lookup(
        owner_raw, owner_cols, source_raw, source_cols, source_object,
        source_field, source_column, via)
    declared = parsed.get('invalidation')
    ttl_seconds = parsed.get('ttl_seconds')
    draft = SnapshotSpec(
        object_id=object_id,
        table=_ident(owner_table),
        field_id=str(item.get('id') or ''),
        column=_ident(str(item.get('db_column') or item.get('id') or '')),
        source_object=source_object,
        source_table=_ident(source_table),
        source_field=source_field,
        source_column=_ident(source_column),
        via=via,
        sync=str(parsed.get('sync') or ''),
        declared_invalidation=declared,
        ttl_seconds=ttl_seconds,
        lookup_mode=lookup_mode,
        conditions=conditions,
    )
    invalidation = resolve_invalidation(
        draft, existing=existing, config=config, root=base)
    source = 'declared' if declared is not None else 'default'
    return SnapshotSpec(
        object_id=draft.object_id,
        table=draft.table,
        field_id=draft.field_id,
        column=draft.column,
        source_object=draft.source_object,
        source_table=draft.source_table,
        source_field=draft.source_field,
        source_column=draft.source_column,
        via=draft.via,
        sync=draft.sync,
        declared_invalidation=draft.declared_invalidation,
        ttl_seconds=draft.ttl_seconds,
        invalidation=invalidation,
        invalidation_source=source,
        lookup_mode=draft.lookup_mode,
        conditions=draft.conditions,
    )


def _parse_time(value: Any) -> Optional[_dt.datetime]:
    if value is None:
        return None
    if isinstance(value, _dt.datetime):
        return value.replace(tzinfo=None) if value.tzinfo else value
    text = str(value).strip()
    if not text:
        return None
    for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%dT%H:%M:%S', '%Y-%m-%d %H:%M:%S.%f',
                '%Y-%m-%dT%H:%M:%S.%f'):
        try:
            return _dt.datetime.strptime(text[:26], fmt)
        except ValueError:
            continue
    try:
        parsed = _dt.datetime.fromisoformat(text)
        return parsed.replace(tzinfo=None) if parsed.tzinfo else parsed
    except ValueError:
        return None


def _coerce_now(value: Any) -> _dt.datetime:
    if value is None:
        return _dt.datetime.now()
    if isinstance(value, _dt.datetime):
        return value.replace(tzinfo=None) if value.tzinfo else value
    parsed = _parse_time(value)
    if parsed is None:
        raise SnapshotContractError('非法 now 值: {0!r}'.format(value))
    return parsed


class MasterdataSnapshotService:
    """主数据只读快照统一入口：`refresh_snapshot` / `audit_snapshots`。"""

    def __init__(self, data_source: Any, root: Optional[Path] = None,
                 config: Optional[Mapping[str, Any]] = None,
                 specs: Optional[Sequence[SnapshotSpec]] = None,
                 existing: bool = True,
                 value_resolver: Optional[Callable[[SnapshotSpec, Mapping[str, Any]],
                                                    Any]] = None):
        self.ds = data_source
        self.root = Path(root) if root is not None else ROOT
        self.config = config
        self.existing = existing
        self.value_resolver = value_resolver
        self._specs = list(specs) if specs is not None else load_snapshot_specs(
            self.root, config=self.config, existing=self.existing)

    def specs(self, object_id: Optional[str] = None) -> List[SnapshotSpec]:
        if object_id is None:
            return list(self._specs)
        return [s for s in self._specs if s.object_id == object_id]

    # ------------------------------------------------------------------ 工具
    def _columns(self, table: str) -> Optional[List[str]]:
        getter = getattr(self.ds, 'get_table_columns', None)
        if getter is None:
            return None
        try:
            return list(getter(table) or [])
        except Exception:  # noqa: BLE001 - 表不存在/适配器差异按无列信息处理
            return None

    def _table_exists(self, table: str) -> bool:
        checker = getattr(self.ds, 'table_exists', None)
        if checker is not None:
            try:
                return bool(checker(table))
            except Exception:  # noqa: BLE001
                pass
        cols = self._columns(table)
        return bool(cols)

    def _fetch_row(self, table: str, row_id: Any,
                   tenant_id: Any = None) -> Optional[Mapping[str, Any]]:
        cols = self._columns(table)
        use_tenant = (tenant_id is not None and cols is not None
                      and 'tenant_id' in cols)
        clause, tparams = ('', [])
        if use_tenant:
            from meta.core.tenant_sql_guard import tenant_condition
            try:
                clause, tparams = tenant_condition(
                    table, self.ds, tenant_id=tenant_id)
            except Exception:  # noqa: BLE001 - 精简夹具按原逻辑兜底
                clause, tparams = '', []
        where = ['id = ?']
        params: List[Any] = [row_id]
        if use_tenant and clause:
            where.append(clause)
            params += list(tparams)
        elif use_tenant:
            where.append('tenant_id = ?')
            params.append(tenant_id)
        sql = 'SELECT * FROM {0} WHERE {1} LIMIT 1'.format(
            _ident(table), ' AND '.join(where))
        rows = self.ds.query(sql, params)
        return rows[0] if rows else None

    def _resolve_sql(self, spec: SnapshotSpec,
                     row: Mapping[str, Any]) -> Tuple[Optional[Any], Optional[str]]:
        if self.value_resolver is not None:
            result = self.value_resolver(spec, row)
            if isinstance(result, tuple) and len(result) == 2 and (
                    result[1] is None or isinstance(result[1], str)):
                return result[0], result[1]
            return result, None
        if spec.lookup_mode == 'unresolved':
            return None, 'unresolved_via:{0}'.format(spec.via)
        conditions: List[Tuple[str, Any]] = []
        for source_col, owner_col in spec.conditions:
            value = row.get(owner_col)
            if value is None:
                return None, 'missing_via_value:{0}'.format(owner_col)
            conditions.append((source_col, value))
        cols = self._columns(spec.source_table)
        clause, tparams = ('', [])
        if cols is not None and 'tenant_id' in cols:
            tenant = row.get('tenant_id')
            if tenant is not None:
                from meta.core.tenant_sql_guard import tenant_condition
                try:
                    clause, tparams = tenant_condition(
                        spec.source_table, self.ds, tenant_id=tenant)
                except Exception:  # noqa: BLE001 - 精简夹具按原逻辑兜底
                    clause, tparams = '', []
        where_parts = ['{0} = ?'.format(_ident(col)) for col, _ in conditions]
        params = [value for _, value in conditions]
        if clause:
            where_parts.append(clause)
            params += list(tparams)
        sql = 'SELECT {0} FROM {1}'.format(
            _ident(spec.source_column), _ident(spec.source_table))
        if where_parts:
            sql += ' WHERE ' + ' AND '.join(where_parts)
        sql += ' LIMIT 1'
        try:
            rows = self.ds.query(sql, params)
        except Exception as exc:  # noqa: BLE001 - 源表缺失/查询失败按不可解析上报
            return None, 'query_error:{0}'.format(exc)
        if not rows:
            return None, 'source_missing'
        return rows[0].get(spec.source_column), None

    def _ttl_fresh(self, spec: SnapshotSpec,
                   row: Mapping[str, Any], now: _dt.datetime) -> bool:
        if spec.ttl_seconds is None:
            raise SnapshotContractError(
                '{0}.{1}: invalidation=ttl 缺少 ttl_seconds'.format(
                    spec.object_id, spec.field_id))
        updated_at = _parse_time(row.get('updated_at'))
        if updated_at is None:
            return False
        age = (now - updated_at).total_seconds()
        return 0 <= age < spec.ttl_seconds

    # ------------------------------------------------------------------ 刷新
    def refresh_snapshot(self, object_id: str, row_id: Any,
                         tenant_id: Any = None,
                         now: Any = None) -> Dict[str, Any]:
        """按 invalidation 分派刷新/解析单个对象的快照字段。"""
        specs = self.specs(object_id)
        result: Dict[str, Any] = {
            'object': object_id, 'id': row_id, 'fields': [], 'updated': [],
        }
        if not specs:
            return result
        table = specs[0].table
        if not self._table_exists(table):
            result['skipped'] = 'table_missing'
            return result
        row = self._fetch_row(table, row_id, tenant_id=tenant_id)
        if row is None:
            result['skipped'] = 'row_missing'
            return result
        moment = _coerce_now(now)
        for spec in specs:
            entry = self._refresh_field(spec, row, row_id, moment)
            result['fields'].append(entry)
            if entry['updated']:
                result['updated'].append(spec.column)
                row = dict(row)
                row[spec.column] = entry['value']
        return result

    def _refresh_field(self, spec: SnapshotSpec, row: Mapping[str, Any],
                       row_id: Any, now: _dt.datetime) -> Dict[str, Any]:
        invalidation = spec.invalidation
        stored = row.get(spec.column)
        entry: Dict[str, Any] = {
            'field': spec.field_id,
            'column': spec.column,
            'invalidation': invalidation,
            'status': '',
            'value': stored,
            'stored': stored,
            'updated': False,
            'reason': None,
        }
        if invalidation == 'ttl' and self._ttl_fresh(spec, row, now):
            entry['status'] = 'fresh'
            return entry
        value, reason = self._resolve_sql(spec, row)
        if reason is not None:
            entry['status'] = 'unresolved'
            entry['reason'] = reason
            return entry
        entry['value'] = value
        if invalidation == 'read_through':
            entry['status'] = 'resolved'
            return entry
        if value == stored:
            entry['status'] = 'fresh'
            return entry
        self.ds.update(spec.table, row_id, {spec.column: value})
        entry['status'] = 'refreshed'
        entry['updated'] = True
        return entry

    # ------------------------------------------------------------------ 审计
    def audit_snapshots(self, object_id: Optional[str] = None,
                        tenant_id: Any = None, now: Any = None,
                        limit: Optional[int] = None) -> Dict[str, Any]:
        """比对快照列与主数据实时值（read_through 仅校验可解析性）。"""
        moment = _coerce_now(now)
        specs = self.specs(object_id)
        report: Dict[str, Any] = {
            'checked': 0, 'drift': 0, 'unresolved': 0,
            'items': [], 'unresolved_items': [],
            'specs': [], 'skipped': [],
        }
        by_table: Dict[str, List[SnapshotSpec]] = {}
        for spec in specs:
            report['specs'].append({
                'object': spec.object_id, 'field': spec.field_id,
                'invalidation': spec.invalidation,
                'invalidation_source': spec.invalidation_source,
                'lookup_mode': spec.lookup_mode,
            })
            by_table.setdefault(spec.table, []).append(spec)
        for table in sorted(by_table):
            group = by_table[table]
            if not self._table_exists(table):
                for spec in group:
                    report['skipped'].append({
                        'object': spec.object_id, 'field': spec.field_id,
                        'reason': 'table_missing'})
                continue
            cols = self._columns(table)
            use_tenant = (tenant_id is not None and cols is not None
                          and 'tenant_id' in cols)
            clause, tparams = ('', [])
            if use_tenant:
                from meta.core.tenant_sql_guard import tenant_condition
                try:
                    clause, tparams = tenant_condition(
                        table, self.ds, tenant_id=tenant_id)
                except Exception:  # noqa: BLE001 - 精简夹具按原逻辑兜底
                    clause, tparams = '', []
            sql = 'SELECT * FROM {0}'.format(_ident(table))
            params: List[Any] = []
            if use_tenant and clause:
                sql += ' WHERE ' + clause
                params += list(tparams)
            elif use_tenant:
                sql += ' WHERE tenant_id = ?'
                params.append(tenant_id)
            if limit is not None:
                sql += ' LIMIT ?'
                params.append(int(limit))
            try:
                rows = self.ds.query(sql, params)
            except Exception as exc:  # noqa: BLE001
                for spec in group:
                    report['skipped'].append({
                        'object': spec.object_id, 'field': spec.field_id,
                        'reason': 'query_error:{0}'.format(exc)})
                continue
            for spec in group:
                for row in rows:
                    self._audit_row(spec, row, moment, report)
        report['drift'] = len(report['items'])
        report['unresolved'] = len(report['unresolved_items'])
        return report

    def _audit_row(self, spec: SnapshotSpec, row: Mapping[str, Any],
                   now: _dt.datetime, report: Dict[str, Any]) -> None:
        if spec.invalidation == 'ttl' and self._ttl_fresh(spec, row, now):
            return
        value, reason = self._resolve_sql(spec, row)
        if reason is not None:
            report['unresolved_items'].append({
                'object': spec.object_id, 'id': row.get('id'),
                'field': spec.field_id, 'reason': reason})
            return
        report['checked'] += 1
        if spec.invalidation == 'read_through':
            return
        stored = row.get(spec.column)
        if value != stored:
            report['items'].append({
                'object': spec.object_id, 'id': row.get('id'),
                'field': spec.field_id, 'column': spec.column,
                'stored': stored, 'expected': value,
                'invalidation': spec.invalidation})
