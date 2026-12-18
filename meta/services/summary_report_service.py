# -*- coding: utf-8 -*-
"""平台通用汇总报表聚合框架（PF-16）。

口径：
  · 数据范围（员工/经理/组织）统一经 DataScopeResolver 解析，报表配置不写范围 SQL；
  · 维度/指标由调用方配置（GroupSpec），平台只做过滤、分组、求和与舍入；
  · 不持久化汇总结果；预算/费用等用量与报表数据保持动态聚合。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple, Union

from meta.core.domain_repo import round_money
from meta.services.data_scope_resolver import (
    resolve_actor_employee_id,
    visible_employee_ids,
)


def _default_value(row: Dict[str, Any], field: str) -> Any:
    value = row.get(field)
    return 0 if value in (None, '') else value


@dataclass(frozen=True)
class GroupSpec:
    """报表分组声明。"""

    name: str
    key_field: str
    key_as: Optional[str] = None
    key_coerce: Optional[Callable[[Any], Any]] = None
    count_key: str = 'count'
    sum_fields: Tuple[Tuple[str, str], ...] = ()
    extras: Tuple[Tuple[str, Union[str, Callable[[Dict[str, Any]], Any]]], ...] = ()
    default_filter: Optional[Callable[[Dict[str, Any]], bool]] = None


class SummaryReportService:
    def __init__(self, ds):
        self.ds = ds

    # ── 数据范围 ─────────────────────────────────────────────────────────
    def resolve_visible_ids(self, *, manager_employee_id: Any = None,
                            actor: Any = None) -> Optional[set]:
        if manager_employee_id in (None, '') and actor in (None, ''):
            return None
        if manager_employee_id in (None, ''):
            manager_employee_id = resolve_actor_employee_id(self.ds, actor)
        if manager_employee_id in (None, ''):
            return None
        return visible_employee_ids(self.ds, manager_employee_id=manager_employee_id)

    @staticmethod
    def filter_rows(rows: Iterable[Dict[str, Any]], *,
                    scope_field: Optional[str] = None,
                    visible_ids: Optional[set] = None,
                    filters: Optional[Dict[str, Any]] = None,
                    row_filter: Optional[Callable[[Dict[str, Any]], bool]] = None
                    ) -> List[Dict[str, Any]]:
        result: List[Dict[str, Any]] = []
        for row in rows or []:
            if row_filter and not row_filter(row):
                continue
            if visible_ids is not None and scope_field:
                try:
                    key = int(row.get(scope_field) or 0)
                except (TypeError, ValueError):
                    continue
                if key not in visible_ids:
                    continue
            matched = True
            for field, expected in (filters or {}).items():
                if expected in (None, ''):
                    continue
                actual = row.get(field)
                if field in ('org_id', 'requester_employee_id', 'legal_entity_id'):
                    try:
                        actual = int(actual or 0)
                        expected_cmp = int(expected)
                    except (TypeError, ValueError):
                        expected_cmp = expected
                else:
                    expected_cmp = expected
                if actual != expected_cmp:
                    matched = False
                    break
            if matched:
                result.append(row)
        return result

    # ── 聚合 ─────────────────────────────────────────────────────────────
    def group(self, rows: Iterable[Dict[str, Any]], spec: GroupSpec, *,
              round_places: Optional[int] = 2) -> List[Dict[str, Any]]:
        buckets: Dict[Any, Dict[str, Any]] = {}
        for row in rows or []:
            if spec.default_filter and not spec.default_filter(row):
                continue
            raw_key = row.get(spec.key_field)
            if raw_key in (None, ''):
                raw_key = 0
            key = spec.key_coerce(raw_key) if spec.key_coerce else raw_key
            bucket = buckets.get(key)
            if bucket is None:
                bucket = {
                    (spec.key_as or spec.key_field): key,
                    spec.count_key: 0,
                }
                for out_key, source in spec.extras:
                    if callable(source):
                        bucket[out_key] = source(row)
                    else:
                        bucket[out_key] = row.get(source)
                for out_key, _src in spec.sum_fields:
                    bucket[out_key] = 0.0
                buckets[key] = bucket
            bucket[spec.count_key] += 1
            for out_key, src in spec.sum_fields:
                value = row.get(src)
                if value in (None, '') and out_key == 'approved_amount':
                    value = row.get('claimed_amount')
                try:
                    bucket[out_key] += float(value or 0)
                except (TypeError, ValueError):
                    pass
        result = list(buckets.values())
        if round_places is not None:
            for bucket in result:
                for out_key, _src in spec.sum_fields:
                    bucket[out_key] = round_money(bucket[out_key], round_places)
        return result

    def totals(self, rows: Sequence[Dict[str, Any]], *,
               sum_fields: Sequence[Tuple[str, str]],
               round_places: Optional[int] = 2) -> Dict[str, Any]:
        totals: Dict[str, Any] = {'count': len(list(rows))}
        for out_key, src in sum_fields:
            total = 0.0
            for row in rows:
                try:
                    total += float(row.get(src) or 0)
                except (TypeError, ValueError):
                    pass
            totals[out_key] = (round_money(total, round_places)
                               if round_places is not None else total)
        return totals

    def build(self, rows: Iterable[Dict[str, Any]],
              groups: Sequence[GroupSpec], *,
              scope_field: Optional[str] = None,
              visible_ids: Optional[set] = None,
              filters: Optional[Dict[str, Any]] = None,
              row_filter: Optional[Callable[[Dict[str, Any]], bool]] = None,
              round_places: Optional[int] = 2) -> Dict[str, Any]:
        filtered = self.filter_rows(
            rows, scope_field=scope_field, visible_ids=visible_ids,
            filters=filters, row_filter=row_filter)
        return {
            'rows': filtered,
            'row_count': len(filtered),
            'groups': {spec.name: self.group(filtered, spec, round_places=round_places)
                       for spec in groups},
        }


__all__ = ['GroupSpec', 'SummaryReportService']
