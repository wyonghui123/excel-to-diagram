# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 只读在保判定 join 查询（warranty_coverages/warranty_contracts/equipment/parties）。
"""设备在保判定只读服务（P2-16）。

口径见 docs/specs/spec-equipment-warranty-in-coverage-2026-12-20.md：
  · 唯一判据 = 明细 ACTIVE + 合同头 ACTIVE + 日期区间（含首尾，end 空=长期）；
  · SQL 只做租户 / 状态过滤，日期与优先级排序统一在 Python 执行；
  · 表名 / 列名 / 枚举标签 / 责任方显示字段均从元数据解析并保留回退；
  · 只读：不写任何表、不落缓存；缺表 / 缺列 fail-open。
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional, Tuple

from meta.core.coercion import today_str
from meta.core.metadata_resolver import MetadataResolver
from meta.core.tenant_sql_guard import tenant_condition

logger = logging.getLogger(__name__)

_BATCH_SIZE = 500
_WARRANTY_TYPE_WEIGHTS = {
    'EXTENDED': 4,
    'SUPPLIER': 3,
    'MANUFACTURER': 2,
    'OTHER': 1,
}
_ON_DATE_ERROR = 'on_date 格式非法（应为 YYYY-MM-DD）'


# ---------------------------------------------------------------- 基础工具
def _is_missing_schema_error(exc: Exception) -> bool:
    message = str(exc).lower()
    return any(token in message for token in (
        'no such table', 'no such column', 'does not exist'))


def _day(value: Any) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    return text[:10]


def _parse_on_date(value: Any) -> str:
    if value is None or (isinstance(value, str) and not value.strip()):
        return today_str()
    text = str(value).strip()
    if len(text) != 10 or text[4] != '-' or text[7] != '-':
        raise ValueError(_ON_DATE_ERROR)
    try:
        datetime.strptime(text, '%Y-%m-%d')
    except ValueError:
        raise ValueError(_ON_DATE_ERROR)
    return text


# 供 API 层复用同一日期校验口径。
parse_on_date = _parse_on_date


def _positive_int_or_none(value: Any) -> Optional[int]:
    if value is None or isinstance(value, bool):
        return None
    text = str(value).strip()
    if not text.isdigit():
        return None
    number = int(text)
    return number if number > 0 else None


def _coerce_id(value: Any, label: str = 'equipment_id') -> int:
    number = _positive_int_or_none(value)
    if number is None:
        raise ValueError('{0} 必须是正整数'.format(label))
    return number


def _dedupe_ids(values: Iterable[Any], label: str = 'equipment_id') -> List[int]:
    seen = set()
    ordered: List[int] = []
    for value in values:
        number = _coerce_id(value, label)
        if number in seen:
            continue
        seen.add(number)
        ordered.append(number)
    return ordered


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    if isinstance(value, (int, float)):
        return bool(value)
    return str(value).strip().lower() in ('1', 'true', 'yes', 'y', 'on', 't')


def _matches(row: Dict[str, Any], on_date: str) -> bool:
    start = _day(row.get('start_date'))
    if start is None or start > on_date:
        return False
    end = _day(row.get('end_date'))
    return end is None or end >= on_date


def _rank(row: Dict[str, Any]) -> Tuple[Any, ...]:
    raw_type = str(row.get('warranty_type') or '').strip().upper()
    weight = _WARRANTY_TYPE_WEIGHTS.get(raw_type, 1)
    start = _day(row.get('start_date')) or ''
    coverage_id = _positive_int_or_none(row.get('coverage_id')) or 0
    return (weight, start, coverage_id)


def _table_name(bo: str, fallback: str) -> str:
    try:
        return MetadataResolver.table_name(bo, fallback)
    except Exception:  # noqa: BLE001 - 元数据不可用时回退
        return fallback


def _column_name(bo: str, field_id: str, fallback: str) -> str:
    try:
        return MetadataResolver.get_column_name(bo, field_id) or fallback
    except Exception:  # noqa: BLE001
        return fallback


def _party_name_column() -> str:
    try:
        display = MetadataResolver.get_display_field('party') or 'name'
        return MetadataResolver.get_column_name('party', display) or display
    except Exception:  # noqa: BLE001
        return 'name'


def _warranty_type_labels(ds: Any) -> Dict[str, str]:
    try:
        from meta.core.models import registry
        obj = registry.get('warranty_contract')
        field = obj.get_field('warranty_type') if obj else None
        if field is None:
            return {}
        from meta.core.enum_resolver import get_enum_map
        return get_enum_map(field, ds) or {}
    except Exception:  # noqa: BLE001 - 元数据缺失回退原码
        logger.debug('保修类型枚举标签解析失败', exc_info=True)
        return {}


# ---------------------------------------------------------------- 文本 / 警告
def format_warranty_hint(hit: Dict[str, Any]) -> str:
    """在保提示文案唯一措辞出口。"""
    if not hit:
        return ''
    contract = hit.get('contract') or {}
    coverage = hit.get('coverage') or {}

    type_label = contract.get('warranty_type_label') \
        or contract.get('warranty_type') or ''
    contract_no = contract.get('contract_no') or ''
    head = ' '.join(str(part) for part in (type_label, contract_no) if part)

    details: List[str] = []
    supplier_name = contract.get('supplier_name')
    supplier_id = contract.get('supplier_party_id')
    if supplier_name:
        details.append('责任方 {0}'.format(supplier_name))
    elif supplier_id is not None and str(supplier_id).strip() != '':
        details.append('责任方 #{0}'.format(supplier_id))

    end_day = _day(coverage.get('end_date'))
    details.append('至 {0}'.format(end_day) if end_day else '长期有效')

    parts = '含备件' if _as_bool(contract.get('is_cover_parts')) else '不含备件'
    labor = '含人工' if _as_bool(contract.get('is_cover_labor')) else '不含人工'
    details.append('{0}/{1}'.format(parts, labor))

    return '设备仍在保：{0}（{1}）'.format(head, '，'.join(details))


def build_warranty_warning(hit: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """在保命中 → 非阻断警告 DTO；未命中返回 None。"""
    if not hit:
        return None
    contract = hit.get('contract') or {}
    coverage = hit.get('coverage') or {}
    return {
        'code': 'EQUIPMENT_IN_WARRANTY',
        'message': format_warranty_hint(hit),
        'contract_id': contract.get('id'),
        'contract_no': contract.get('contract_no'),
        'warranty_type': contract.get('warranty_type'),
        'end_date': _day(coverage.get('end_date')),
    }


# ---------------------------------------------------------------- 服务
class EquipmentWarrantyService:
    """设备在保只读判定（单一判定口径）。"""

    def __init__(self, data_source=None):
        self._ds = data_source

    @property
    def ds(self):
        if self._ds is None:
            from meta.core.datasource import get_data_source
            from meta.core.db_path import get_meta_db_path
            self._ds = get_data_source('sqlite', database=get_meta_db_path())
        return self._ds

    # ------------------------------------------------------------ SQL 组装
    def _tenant_parts(self, tables: List[Tuple[str, str]]) -> Tuple[List[str], List[Any]]:
        clauses: List[str] = []
        params: List[Any] = []
        for table, prefix in tables:
            clause, extra = tenant_condition(table, self.ds, column_prefix=prefix)
            if clause:
                clauses.append(clause)
                params.extend(extra)
        return clauses, params

    def _query_active_rows(self, equipment_ids: Optional[List[int]] = None,
                           org_id: Optional[int] = None,
                           with_equipment: bool = False) -> List[Dict[str, Any]]:
        coverage_table = _table_name('warranty_coverage', 'warranty_coverages')
        contract_table = _table_name('warranty_contract', 'warranty_contracts')
        party_table = _table_name('party', 'parties')
        equipment_table = _table_name('equipment', 'equipment')
        cover_parts_col = _column_name(
            'warranty_contract', 'is_cover_parts', 'cover_parts')
        cover_labor_col = _column_name(
            'warranty_contract', 'is_cover_labor', 'cover_labor')
        party_name_col = _party_name_column()

        columns = (
            'c.id AS coverage_id, c.warranty_contract_id, c.equipment_id, '
            'c.start_date, c.end_date, c.status AS coverage_status, c.note, '
            'h.id AS contract_id, h.contract_no, h.warranty_type, h.org_id, '
            'h.supplier_party_id, h.{cover_parts} AS is_cover_parts, '
            'h.{cover_labor} AS is_cover_labor, h.coverage_scope, '
            'h.status AS contract_status, '
            'p.{party_name} AS supplier_name'
        ).format(cover_parts=cover_parts_col, cover_labor=cover_labor_col,
                 party_name=party_name_col)
        if with_equipment:
            columns += (
                ', e.equipment_no AS equipment_no, '
                'e.name AS equipment_name, e.org_id AS equipment_org_id')

        params: List[Any] = []
        where: List[str] = []
        if equipment_ids is not None:
            placeholders = ','.join('?' for _ in equipment_ids)
            where.append('c.equipment_id IN ({0})'.format(placeholders))
            params.extend(equipment_ids)
        where.append("c.status = 'ACTIVE'")
        where.append("h.status = 'ACTIVE'")
        if org_id is not None:
            where.append('e.org_id = ?')
            params.append(org_id)

        # p. 的租户谓词必须放在 LEFT JOIN ON 中，否则会丢掉无责任方的合同行。
        party_clause, party_params = tenant_condition(
            party_table, self.ds, column_prefix='p.')
        tenant_tables: List[Tuple[str, str]] = [
            (coverage_table, 'c.'),
            (contract_table, 'h.'),
        ]
        if with_equipment:
            tenant_tables.append((equipment_table, 'e.'))
        tenant_clauses, tenant_params = self._tenant_parts(tenant_tables)
        where.extend(tenant_clauses)
        params.extend(tenant_params)

        sql = (
            'SELECT {columns} FROM {coverage} c '
            'JOIN {contract} h ON h.id = c.warranty_contract_id '
            'LEFT JOIN {party} p ON p.id = h.supplier_party_id'
        ).format(columns=columns, coverage=coverage_table,
                 contract=contract_table, party=party_table)
        if party_clause:
            sql += ' AND ' + party_clause
        if with_equipment:
            sql += ' JOIN {0} e ON e.id = c.equipment_id'.format(
                equipment_table)
        sql += ' WHERE ' + ' AND '.join(where)
        all_params = list(party_params) + list(params)

        try:
            return self.ds.query(sql, all_params)
        except Exception as exc:  # noqa: BLE001 - 缺表/缺列 fail-open
            if _is_missing_schema_error(exc):
                logger.warning('保修在保查询失败（表/列缺失，降级为空）：%s', exc)
                return []
            raise

    @staticmethod
    def _row_to_hit(row: Dict[str, Any],
                    label_map: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
        labels = label_map or {}
        warranty_type = row.get('warranty_type')
        type_label = labels.get(str(warranty_type), warranty_type) \
            if warranty_type is not None else None
        return {
            'contract': {
                'id': row.get('contract_id'),
                'contract_no': row.get('contract_no'),
                'warranty_type': warranty_type,
                'warranty_type_label': type_label,
                'org_id': row.get('org_id'),
                'supplier_party_id': row.get('supplier_party_id'),
                'supplier_name': row.get('supplier_name'),
                'is_cover_parts': _as_bool(row.get('is_cover_parts')),
                'is_cover_labor': _as_bool(row.get('is_cover_labor')),
                'coverage_scope': row.get('coverage_scope'),
                'status': row.get('contract_status'),
            },
            'coverage': {
                'id': row.get('coverage_id'),
                'warranty_contract_id': row.get('warranty_contract_id'),
                'equipment_id': row.get('equipment_id'),
                'start_date': _day(row.get('start_date')),
                'end_date': _day(row.get('end_date')),
                'status': row.get('coverage_status'),
                'note': row.get('note'),
            },
        }

    # ------------------------------------------------------------ 判定
    def find_active_coverages(self, equipment_ids: Iterable[Any],
                              on_date: Any = None) -> Dict[int, Optional[Dict[str, Any]]]:
        on_date_text = _parse_on_date(on_date)
        ordered = _dedupe_ids(equipment_ids)
        result: Dict[int, Optional[Dict[str, Any]]] = {
            equipment_id: None for equipment_id in ordered}
        if not ordered:
            return result

        grouped: Dict[int, List[Dict[str, Any]]] = {}
        for start in range(0, len(ordered), _BATCH_SIZE):
            chunk = ordered[start:start + _BATCH_SIZE]
            for row in self._query_active_rows(equipment_ids=chunk):
                equipment_id = _positive_int_or_none(row.get('equipment_id'))
                if equipment_id is None:
                    continue
                grouped.setdefault(equipment_id, []).append(row)

        label_map: Optional[Dict[str, str]] = None
        for equipment_id in ordered:
            candidates = [
                row for row in grouped.get(equipment_id, [])
                if _matches(row, on_date_text)]
            if not candidates:
                continue
            if label_map is None:
                label_map = _warranty_type_labels(self.ds)
            best = max(candidates, key=_rank)
            result[equipment_id] = self._row_to_hit(best, label_map)
        return result

    def find_active_coverage(self, equipment_id: Any,
                             on_date: Any = None) -> Optional[Dict[str, Any]]:
        equipment_key = _coerce_id(equipment_id)
        return self.find_active_coverages(
            [equipment_key], on_date=on_date).get(equipment_key)

    @staticmethod
    def _view_from_hit(equipment_id: int,
                       hit: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        return {
            'equipment_id': equipment_id,
            'covered': hit is not None,
            'hit': hit,
            'text': format_warranty_hint(hit) if hit else None,
        }

    def coverage_view(self, equipment_id: Any,
                      on_date: Any = None) -> Dict[str, Any]:
        equipment_key = _coerce_id(equipment_id)
        hit = self.find_active_coverage(equipment_key, on_date=on_date)
        return self._view_from_hit(equipment_key, hit)

    def coverage_views(self, equipment_ids: Iterable[Any],
                       on_date: Any = None) -> List[Dict[str, Any]]:
        ordered = _dedupe_ids(equipment_ids)
        hits = self.find_active_coverages(ordered, on_date=on_date)
        return [self._view_from_hit(equipment_id, hits.get(equipment_id))
                for equipment_id in ordered]

    # ------------------------------------------------------------ 概览
    def summary(self, *, org_id: Any = None, on_date: Any = None,
                expiring_days: Any = 30) -> Dict[str, Any]:
        on_date_text = _parse_on_date(on_date)
        if org_id is None or (isinstance(org_id, str) and not org_id.strip()):
            org_key = None
        else:
            org_key = _coerce_id(org_id, 'org_id')

        if isinstance(expiring_days, bool) or not isinstance(
                expiring_days, (int, str)):
            raise ValueError('expiring_days 必须是 0..365 的整数')
        try:
            days = int(str(expiring_days).strip())
        except (TypeError, ValueError):
            raise ValueError('expiring_days 必须是 0..365 的整数')
        if days < 0 or days > 365:
            raise ValueError('expiring_days 必须是 0..365 的整数')

        base = {
            'org_id': org_key,
            'on_date': on_date_text,
            'expiring_days': days,
            'active_equipment_count': 0,
            'active_coverage_count': 0,
            'expiring_count': 0,
            'expiring': [],
            'by_warranty_type': [],
            'by_supplier': [],
            'by_contract': [],
        }

        rows = self._query_active_rows(org_id=org_key, with_equipment=True)
        matched = [row for row in rows if _matches(row, on_date_text)]
        if not matched:
            return base

        active_equipment = set()
        expiring_rows: List[Dict[str, Any]] = []
        by_type: Dict[Any, int] = {}
        by_supplier: Dict[Any, Dict[str, Any]] = {}
        by_contract: Dict[Any, Dict[str, Any]] = {}

        for row in matched:
            equipment_id = row.get('equipment_id')
            if equipment_id is not None:
                active_equipment.add(equipment_id)

            warranty_type = row.get('warranty_type')
            by_type[warranty_type] = by_type.get(warranty_type, 0) + 1

            supplier_id = row.get('supplier_party_id')
            supplier_entry = by_supplier.setdefault(supplier_id, {
                'supplier_party_id': supplier_id,
                'supplier_name': None,
                'count': 0,
            })
            if not supplier_entry['supplier_name'] and row.get('supplier_name'):
                supplier_entry['supplier_name'] = row.get('supplier_name')
            supplier_entry['count'] += 1

            contract_id = row.get('contract_id')
            contract_entry = by_contract.setdefault(contract_id, {
                'contract_id': contract_id,
                'contract_no': row.get('contract_no'),
                'count': 0,
            })
            contract_entry['count'] += 1

            end_day = _day(row.get('end_date'))
            if end_day:
                try:
                    days_left = (datetime.strptime(end_day, '%Y-%m-%d').date()
                                 - datetime.strptime(
                                     on_date_text, '%Y-%m-%d').date()).days
                except ValueError:
                    days_left = None
                if days_left is not None and 0 <= days_left <= days:
                    expiring_rows.append({
                        'equipment_id': equipment_id,
                        'equipment_no': row.get('equipment_no'),
                        'equipment_name': row.get('equipment_name'),
                        'contract_id': contract_id,
                        'contract_no': row.get('contract_no'),
                        'warranty_type': warranty_type,
                        'supplier_party_id': supplier_id,
                        'supplier_name': row.get('supplier_name'),
                        'end_date': end_day,
                        'days_left': days_left,
                        '_coverage_id': row.get('coverage_id'),
                    })

        expiring_rows.sort(key=lambda item: (
            item.get('end_date') or '',
            item.get('equipment_id') or 0,
            item.get('_coverage_id') or 0,
        ))
        expiring = []
        for item in expiring_rows:
            item.pop('_coverage_id', None)
            expiring.append(item)

        by_type_list = [
            {'warranty_type': key, 'count': count}
            for key, count in sorted(
                by_type.items(),
                key=lambda pair: (-pair[1], str(pair[0] or '')))
        ]
        by_supplier_list = sorted(
            by_supplier.values(),
            key=lambda item: (
                -item['count'],
                item['supplier_party_id'] is None,
                item['supplier_party_id'] if item['supplier_party_id'] is not None else 0,
            ))
        by_contract_list = sorted(
            by_contract.values(),
            key=lambda item: (
                -item['count'],
                item['contract_id'] is None,
                item['contract_id'] if item['contract_id'] is not None else 0,
            ))

        base.update({
            'active_equipment_count': len(active_equipment),
            'active_coverage_count': len(matched),
            'expiring_count': len(expiring),
            'expiring': expiring,
            'by_warranty_type': by_type_list,
            'by_supplier': by_supplier_list,
            'by_contract': by_contract_list,
        })
        return base

    # ------------------------------------------------------------ 实体解析辅助
    def equipment_exists(self, equipment_id: Any) -> bool:
        equipment_key = _positive_int_or_none(equipment_id)
        if equipment_key is None:
            return False
        table = _table_name('equipment', 'equipment')
        clause, extra = tenant_condition(table, self.ds)
        sql = 'SELECT 1 FROM {0} WHERE id = ?'.format(table)
        if clause:
            sql += ' AND ' + clause
        sql += ' LIMIT 1'
        try:
            rows = self.ds.query(sql, [equipment_key] + extra)
        except Exception as exc:  # noqa: BLE001 - 缺表 fail-open
            if _is_missing_schema_error(exc):
                logger.warning('设备存在性查询失败（降级为不存在）：%s', exc)
                return False
            raise
        return bool(rows)

    def equipment_briefs(self, equipment_ids: Iterable[Any]) -> Dict[int, Dict[str, Any]]:
        ordered: List[int] = []
        seen = set()
        for value in equipment_ids:
            number = _positive_int_or_none(value)
            if number is None or number in seen:
                continue
            seen.add(number)
            ordered.append(number)
        if not ordered:
            return {}

        table = _table_name('equipment', 'equipment')
        clause, extra = tenant_condition(table, self.ds)
        result: Dict[int, Dict[str, Any]] = {}
        for start in range(0, len(ordered), _BATCH_SIZE):
            chunk = ordered[start:start + _BATCH_SIZE]
            placeholders = ','.join('?' for _ in chunk)
            sql = (
                'SELECT id, equipment_no, name, org_id FROM {table} '
                'WHERE id IN ({placeholders})'
            ).format(table=table, placeholders=placeholders)
            if clause:
                sql += ' AND ' + clause
            try:
                rows = self.ds.query(sql, list(chunk) + list(extra))
            except Exception as exc:  # noqa: BLE001 - 缺表 fail-open
                if _is_missing_schema_error(exc):
                    logger.warning('设备简要信息查询失败（降级为空）：%s', exc)
                    return {}
                raise
            for row in rows:
                row_id = _positive_int_or_none(row.get('id'))
                if row_id is None:
                    continue
                result[row_id] = {
                    'equipment_no': row.get('equipment_no'),
                    'name': row.get('name'),
                    'org_id': row.get('org_id'),
                }
        return result

    def work_order_equipment_ids(self, work_order_id: Any) -> Optional[List[int]]:
        wo_key = _positive_int_or_none(work_order_id)
        if wo_key is None:
            return None
        work_order_table = _table_name('work_order', 'work_orders')
        clause, extra = tenant_condition(work_order_table, self.ds)
        sql = 'SELECT id, equipment_id FROM {0} WHERE id = ?'.format(
            work_order_table)
        if clause:
            sql += ' AND ' + clause
        try:
            rows = self.ds.query(sql, [wo_key] + extra)
        except Exception as exc:  # noqa: BLE001 - 缺表 fail-open
            if _is_missing_schema_error(exc):
                logger.warning('工单设备查询失败（降级为空）：%s', exc)
                return None
            raise
        if not rows:
            return None

        relation_table = _table_name(
            'work_order_equipment', 'work_order_equipments')
        rel_clause, rel_extra = tenant_condition(relation_table, self.ds)
        rel_sql = (
            'SELECT id, equipment_id, is_primary, sequence FROM {0} '
            'WHERE work_order_id = ?'
        ).format(relation_table)
        if rel_clause:
            rel_sql += ' AND ' + rel_clause
        rel_sql += ' ORDER BY is_primary DESC, sequence ASC, id ASC'
        try:
            relation_rows = self.ds.query(rel_sql, [wo_key] + rel_extra)
        except Exception as exc:  # noqa: BLE001 - 缺表 fail-open
            if _is_missing_schema_error(exc):
                logger.warning('工单设备关联查询失败（降级为空）：%s', exc)
                return None
            raise

        ordered: List[int] = []
        seen = set()
        main_equipment = _positive_int_or_none(rows[0].get('equipment_id'))
        if main_equipment is not None:
            ordered.append(main_equipment)
            seen.add(main_equipment)
        for row in relation_rows:
            equipment_id = _positive_int_or_none(row.get('equipment_id'))
            if equipment_id is None or equipment_id in seen:
                continue
            ordered.append(equipment_id)
            seen.add(equipment_id)
        return ordered

    def case_equipment_ref(self, case_id: Any) -> Optional[Dict[str, Any]]:
        case_key = _positive_int_or_none(case_id)
        if case_key is None:
            return None
        table = _table_name('case', 'cases')
        clause, extra = tenant_condition(table, self.ds)
        sql = (
            'SELECT id, source_object_type, source_object_id FROM {0} '
            'WHERE id = ?'
        ).format(table)
        if clause:
            sql += ' AND ' + clause
        try:
            rows = self.ds.query(sql, [case_key] + extra)
        except Exception as exc:  # noqa: BLE001 - 缺表 fail-open
            if _is_missing_schema_error(exc):
                logger.warning('报修来源查询失败（降级为空）：%s', exc)
                return None
            raise
        if not rows:
            return None
        row = rows[0]
        source_type = str(row.get('source_object_type') or '').strip().lower()
        equipment_id = _positive_int_or_none(row.get('source_object_id'))
        if source_type == 'equipment' and equipment_id is not None:
            return {'applicable': True, 'equipment_id': equipment_id}
        return {'applicable': False, 'equipment_id': None}
