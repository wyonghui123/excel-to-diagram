# -*- coding: utf-8 -*-
"""质量检验领域服务（P0）。

依据: docs/specs/spec-quality-inspection-p0-2026-11-21.md
      §17.13.4（服务契约）、§17.13.5（入口接线）、§17.15.6/.7（字段）、
      §17.15.11（服务端校验）、§17.15.16（服务物料边界）

设计约束:
  · 服务不自开事务：conn 由 API / ReceiptService 传入，失败由调用方回滚。
  · 状态、批次质量状态、派生数量只由本服务写；禁止前端 / 通用 CRUD 直改。
  · 判定纯函数在 quality_decision.py；本模块只做读写与编排。
  · 物料可用性唯一真源 = batches.quality_status / serial_numbers.quality_status。
"""

from __future__ import annotations

import logging
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Iterable, Mapping, Optional, Sequence

from meta.core.contracts import quality as quality_contracts
from meta.core.meta_repository import MetaRepository
from meta.core.state_action import apply_state
from meta.services import quality_decision as decision
from meta.services import quality_qualification_service as qualification
from meta.services import equipment_calibration_service as calibration
from meta.services import sampling_policy_service as sampling_policy
from meta.services.quality_decision import QualityError
from meta.services.quality_rollup import (
    recompute_batch_quality,
    set_batch_serials_status,
)
from meta.core.coercion import now_str, today_str
from meta.core.parameter_reader import parameter_data_source, read_parameter
from meta.core.tenant_sql_guard import tenant_condition

logger = logging.getLogger(__name__)

#: 未完结状态
OPEN_STATUSES = ('pending', 'in_progress')
#: 终态
FINAL_STATUSES = ('accepted', 'rejected', 'cancelled')
#: 检验类型 ↔ 来源类型
SOURCE_INSPECTION_TYPE = {
    'receipt': 'receiving',
    'delivery': 'receiving',
    'inventory': 'inventory',
    'manual': 'inventory',
    'production': 'production',
}

INSPECTION_COLUMNS = (
    'id', 'inspection_no', 'inspection_type', 'source_doc_type', 'source_doc_id',
    'source_line_id', 'source_doc_no', 'source_key', 'org_id', 'item_id',
    'batch_id', 'serial_id', 'uom_id', 'lot_qty', 'quality_status_before',
    'scope_type', 'active_scope_key', 'sampling_method', 'sample_size',
    'sample_qty_per_unit', 'sampling_standard_code', 'sampling_standard_edition',
    'inspection_level', 'aql', 'sample_size_code', 'accept_number', 'reject_number',
    'sample_uom', 'serial_disposition_mode',
    'plan_id', 'plan_version', 'plan_priority', 'plan_specificity_rank',
    'matched_reason', 'policy_value', 'instrument_id', 'equipment_id',
    'status', 'result', 'disposition',
    'disposition_note', 'inspection_date', 'started_at', 'ended_at', 'note',
)

LINE_COLUMNS = (
    'id', 'inspection_id', 'line_no', 'sample_no', 'characteristic_id',
    'characteristic_code', 'characteristic_name', 'data_type', 'severity',
    'is_required', 'target_value', 'lower_limit', 'upper_limit', 'uom_id',
    'result_value', 'result_note', 'result_state',
)

PLAN_COLUMNS = (
    'id', 'plan_no', 'inspection_type', 'org_id', 'item_id', 'item_category_id',
    'equipment_id', 'instrument_id', 'supplier_id', 'supplier_site_id',
    'priority', 'version',
    'status', 'approved_scope_key',
    'sampling_method', 'sample_size', 'sample_qty_per_unit', 'sampling_percentage',
    'sampling_standard_code', 'sampling_standard_edition', 'inspection_level', 'aql',
)

#: P2-1：计划头/行抽样字段（空 = 继承）
SAMPLING_FIELDS = sampling_policy.SAMPLING_FIELDS
#: P2-5：抽样字段 + AQL 选择器字段（计划头/行透传与继承）
ALL_SAMPLING_FIELDS = sampling_policy.ALL_SAMPLING_FIELDS


def _exec(conn: Any, sql: str, params: Sequence = ()) -> Any:
    return conn.execute(sql, tuple(params)) if params else conn.execute(sql)


def _rows(conn: Any, sql: str, params: Sequence = ()) -> list:
    cursor = _exec(conn, sql, params)
    if hasattr(cursor, 'fetchall'):
        return list(cursor.fetchall())
    return list(cursor or [])


def _row(conn: Any, sql: str, params: Sequence = ()) -> Optional[Any]:
    rows = _rows(conn, sql, params)
    return rows[0] if rows else None


def _dict(row: Any, columns: Sequence[str]) -> dict:
    if row is None:
        return {}
    if hasattr(row, 'keys'):
        return {key: row[key] for key in columns if key in row.keys()}
    return dict(zip(columns, row))


def _bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if value in (None, ''):
        return False
    return str(value).strip().lower() in decision.TRUE_TOKENS


def _qty(value: Any, field: str) -> Any:
    return decision.to_decimal(value, field, 6)


class _SqliteConnDataSource:
    """裸 sqlite3 连接 → NumberSequenceEngine 需要的最小 DataSource 形状。"""

    dialect = 'sqlite'

    def __init__(self, conn: Any):
        self._conn = conn

    @property
    def in_transaction(self) -> bool:
        return bool(getattr(self._conn, 'in_transaction', False))

    def execute(self, sql: str, params: Sequence[Any] = ()):
        return self._conn.execute(sql, tuple(params or ()))

    def query(self, sql: str, params: Sequence[Any] = ()) -> list:
        cursor = self._conn.execute(sql, tuple(params or ()))
        columns = [item[0] for item in (cursor.description or [])]
        return [dict(zip(columns, row)) for row in cursor.fetchall()]

    def commit(self) -> None:
        self._conn.commit()

    def rollback(self) -> None:
        self._conn.rollback()

    @contextmanager
    def transaction(self):
        if self.in_transaction:
            yield
            return
        starter = getattr(self._conn, 'begin_transaction', None)
        if callable(starter):
            starter()
        else:
            self._conn.execute('BEGIN IMMEDIATE')
        try:
            yield
            self._conn.commit()
        except Exception:
            self._conn.rollback()
            raise


def validate_plan_scope(conn: Any, plan: Mapping, *, query=None,
                        check_anchor: bool = True) -> None:
    """T-Q5a：检验计划适用范围校验（类别/供应商地点/锚点）。

    · 锚点 item_id / item_category_id / equipment_id 至少其一；
    · item_category_id 非空须存在 item_groups.id；
    · supplier_site_id 非空须 supplier_id 必填，且地点存在、location_type='supplier_site'、
      地点 party_id == supplier_id；违规抛 QUALITY_PLAN_SCOPE_INVALID。
    · 精简夹具缺表/缺列时跳过对应存在性校验（fail-open），锚点校验始终生效。
    """
    def blank(value: Any) -> bool:
        return value in (None, '')

    def fetch(sql: str, params: Sequence = ()) -> Optional[Any]:
        if query is not None:
            rows = list(query(sql, list(params)) or [])
            return rows[0] if rows else None
        return _row(conn, sql, params)

    def value_of(row: Any, key: str, index: int) -> Any:
        if hasattr(row, 'keys'):
            return row[key]
        return row[index]

    if check_anchor and (blank(plan.get('item_id'))
                         and blank(plan.get('item_category_id'))
                         and blank(plan.get('equipment_id'))):
        raise QualityError('QUALITY_PLAN_SCOPE_INVALID',
                           '计划必须指定物料、物料类别或设备之一', 'item_id')

    category_id = plan.get('item_category_id')
    if not blank(category_id):
        try:
            row = fetch('SELECT id FROM item_groups WHERE id=?', (category_id,))
        except Exception as exc:  # noqa: BLE001 - 精简夹具缺表/缺列：跳过
            logger.debug('[quality] 校验物料类别跳过：%s', exc)
            row = {'id': category_id}
        if not row:
            raise QualityError(
                'QUALITY_PLAN_SCOPE_INVALID',
                '物料类别不存在: {0!r}'.format(category_id), 'item_category_id')

    site_id = plan.get('supplier_site_id')
    if not blank(site_id):
        supplier_id = plan.get('supplier_id')
        if blank(supplier_id):
            raise QualityError(
                'QUALITY_PLAN_SCOPE_INVALID',
                '指定供应商地点时必须指定供应商', 'supplier_id')
        skip = False
        try:
            row = fetch(
                'SELECT id, location_type, party_id FROM locations WHERE id=?',
                (site_id,))
        except Exception as exc:  # noqa: BLE001 - 精简夹具缺表/缺列：跳过
            logger.debug('[quality] 校验供应商地点跳过：%s', exc)
            skip = True
            row = None
        if skip:
            return
        if not row:
            raise QualityError(
                'QUALITY_PLAN_SCOPE_INVALID',
                '供应商地点不存在: {0!r}'.format(site_id), 'supplier_site_id')
        location_type = value_of(row, 'location_type', 1)
        party_id = value_of(row, 'party_id', 2)
        if str(location_type or '') != 'supplier_site':
            raise QualityError(
                'QUALITY_PLAN_SCOPE_INVALID',
                '地点不是供应商地点（location_type 须为 supplier_site）',
                'supplier_site_id')
        if str(party_id if party_id not in (None, '') else '') != str(supplier_id):
            raise QualityError(
                'QUALITY_PLAN_SCOPE_INVALID',
                '供应商地点不属于指定供应商', 'supplier_site_id')


class QualityInspectionService:
    """检验单读写 + 判定编排。"""

    def __init__(self, conn: Any):
        self.conn = conn

    # ──────────────────────────────────────────────────────────────
    # 读取工具
    # ──────────────────────────────────────────────────────────────

    def _select_inspection(self, inspection_id) -> Optional[dict]:
        row = _row(self.conn,
                   'SELECT %s FROM inspections WHERE id=?' % ', '.join(INSPECTION_COLUMNS),
                   (inspection_id,))
        return _dict(row, INSPECTION_COLUMNS) or None

    def _require_inspection(self, inspection_id) -> dict:
        inspection = self._select_inspection(inspection_id)
        if not inspection:
            raise QualityError('QUALITY_NOT_FOUND',
                               '检验单不存在: {0!r}'.format(inspection_id))
        return inspection

    def _apply_transition(self, action: str, inspection: Mapping, *,
                          extra_sets: Optional[dict] = None) -> None:
        """[P4-0] 状态写入统一走 apply_state（读状态 → guard → CAS）。

        inspections 表无 updated_at 列，故关闭时间戳写入；目标状态只来自声明，
        CAS 冲突转成领域错误，避免 API 层把并发冲突当成 500。
        """
        apply_state(
            self.conn, 'inspection', 'inspections', action, inspection['id'],
            extra_fields=extra_sets,
            updated_at_column=None,
            error_factory=lambda error: QualityError(
                'QUALITY_STATE_INVALID', '状态已被并发修改，请刷新后重试',
                'status'))

    def _lines(self, inspection_id) -> list:
        rows = _rows(
            self.conn,
            'SELECT %s FROM inspection_lines WHERE inspection_id=? ORDER BY line_no, sample_no'
            % ', '.join(LINE_COLUMNS), (inspection_id,))
        return [_dict(row, LINE_COLUMNS) for row in rows]

    # ──────────────────────────────────────────────────────────────
    # 编号 / 范围键
    # ──────────────────────────────────────────────────────────────

    @staticmethod
    def _number_sequence_config(conn: Any, code: str) -> Optional[dict]:
        """读取 number_sequences(code, status='active') 配置；缺失返回 None。"""
        try:
            cursor = conn.execute(
                "SELECT * FROM number_sequences WHERE code=? AND status='active'",
                (code,))
            row = cursor.fetchone()
        except Exception as exc:  # noqa: BLE001 - 精简夹具未建 number_sequences
            logger.debug('[quality] number_sequences 不可读（%s）: %s', code, exc)
            return None
        if not row:
            return None
        columns = [item[0] for item in (cursor.description or [])]
        data = dict(zip(columns, row))
        if not str(data.get('pattern') or '').strip():
            return None
        return {
            'code': data.get('code') or code,
            'pattern': data.get('pattern'),
            'date_field': data.get('date_field') or 'created_at',
            'start_value': data.get('start_value') or 1,
            'on_exhaust': data.get('on_exhaust') or 'error',
            'scope_fields': data.get('scope_fields'),
        }

    @staticmethod
    def _sequence_data_source(conn: Any) -> Any:
        """把裸 sqlite 连接包装成 NumberSequenceEngine 可用的最小数据源。"""
        if hasattr(conn, 'transaction') and hasattr(conn, 'execute'):
            return conn
        return _SqliteConnDataSource(conn)

    @staticmethod
    def _next_no(conn: Any, table: str, field: str, prefix: str,
                 business_date: str) -> str:
        """取号：优先 NumberSequenceEngine（number_sequences 配置），缺失时表扫描兜底。"""
        business_date = str(business_date or today_str())[:10]
        config = QualityInspectionService._number_sequence_config(conn, prefix)
        if config is not None:
            from meta.core.number_sequence_engine import NumberSequenceEngine
            ds = QualityInspectionService._sequence_data_source(conn)
            engine = NumberSequenceEngine(ds)
            date_values = {str(config.get('date_field') or 'created_at'):
                           business_date}
            if getattr(ds, 'in_transaction', False):
                return engine.allocate_in_transaction(config, {}, date_values)
            return engine.allocate(config, {}, date_values)
        # 兜底：精简夹具未配置 number_sequences（主库/测试基线均有 QPL/QIN 行）
        month = business_date[:7].replace('-', '')
        like = '{0}-{1}-%'.format(prefix, month)
        row = _row(conn,
                   'SELECT {0} FROM {1} WHERE {0} LIKE ? ORDER BY {0} DESC LIMIT 1'
                   .format(field, table), (like,))
        seq = 1
        if row:
            try:
                seq = int(str(row[0]).rsplit('-', 1)[-1]) + 1
            except (TypeError, ValueError):
                seq = 1
        return '{0}-{1}-{2:06d}'.format(prefix, month, seq)

    @staticmethod
    def build_scope_key(*, org_id, item_id, batch_id=None, serial_id=None) -> Optional[str]:
        if batch_id not in (None, ''):
            return '{0}|{1}|batch:{2}'.format(org_id, item_id, batch_id)
        if serial_id not in (None, ''):
            return '{0}|{1}|serial:{2}'.format(org_id, item_id, serial_id)
        return None

    @staticmethod
    def build_plan_scope_key(plan: Mapping) -> str:
        def norm(value):
            return '*' if value in (None, '') else str(value)
        return '|'.join((
            norm(plan.get('org_id')),
            norm(plan.get('item_id')),
            norm(plan.get('item_category_id')),
            norm(plan.get('supplier_id')),
            norm(plan.get('supplier_site_id')),
            norm(plan.get('equipment_id')),
            norm(plan.get('inspection_type')),
        ))

    # ──────────────────────────────────────────────────────────────
    # 计划解析
    # ──────────────────────────────────────────────────────────────

    def resolve_plan(self, *, org_id, item_id, item_category_id=None,
                     supplier_id=None, supplier_site_id=None,
                     equipment_id=None,
                     inspection_type: str = 'receiving',
                     on_date: Optional[str] = None) -> Optional[dict]:
        """按组织+物料/类别+设备+供应商匹配已批准计划；返回最佳命中或 None。"""
        if on_date is None:
            on_date = today_str()
        rows = _rows(
            self.conn,
            'SELECT %s FROM inspection_plans '
            'WHERE status=\'approved\' AND org_id=? AND inspection_type=? '
            'AND (item_id=? OR (item_id IS NULL AND item_category_id=?) '
            '     OR (item_id IS NULL AND item_category_id IS NULL '
            '         AND equipment_id IS NOT NULL)) '
            'AND (supplier_id IS NULL OR supplier_id=?) '
            "AND (supplier_site_id IS NULL OR supplier_site_id=?) "
            "AND (equipment_id IS NULL OR equipment_id=?)"
            % ', '.join(PLAN_COLUMNS),
            (org_id, inspection_type, item_id,
             item_category_id if item_category_id not in (None, '') else -1,
             supplier_id if supplier_id not in (None, '') else -1,
             supplier_site_id if supplier_site_id not in (None, '') else -1,
             equipment_id if equipment_id not in (None, '') else -1))
        if not rows:
            return None

        candidates = []
        for row in rows:
            plan = _dict(row, PLAN_COLUMNS)
            rank, reason = self._specificity(plan)
            candidates.append((int(plan.get('priority') or 100), rank,
                               int(plan.get('id')), plan, reason))
        candidates.sort(key=lambda item: (item[0], item[1], item[2]))
        _, rank, _, plan, reason = candidates[0]
        header_sampling = {key: plan.get(key) for key in ALL_SAMPLING_FIELDS
                           if plan.get(key) not in (None, '')}
        line_sampling = self._plan_line_sampling_override(plan['id'])
        merged_sampling = dict(header_sampling)
        merged_sampling.update(line_sampling)
        return {
            'plan_id': plan['id'],
            'plan_version': plan.get('version'),
            'priority': plan.get('priority'),
            'specificity_rank': rank,
            'matched_reason': reason,
            'plan': plan,
            # P2-1：抽样配置透传（行覆盖优先）；最终解析在 insert_inspection 单点完成
            'line_sampling': line_sampling,
            'sampling': merged_sampling,
            'sampling_source': (
                'line' if line_sampling
                else ('header' if header_sampling else 'parameter')),
        }

    def _plan_line_sampling_override(self, plan_id) -> dict:
        """取首条声明了抽样覆盖的计划行（按 line_no 升序）；行内字段空 = 继承计划头。"""
        for line in self._plan_lines(plan_id):
            override = {key: line.get(key) for key in ALL_SAMPLING_FIELDS
                        if line.get(key) not in (None, '')}
            if override:
                return override
        return {}

    @staticmethod
    def _specificity(plan: Mapping):
        has_equipment = plan.get('equipment_id') not in (None, '')
        has_item = plan.get('item_id') not in (None, '')
        has_site = plan.get('supplier_site_id') not in (None, '')
        has_supplier = plan.get('supplier_id') not in (None, '')
        if has_equipment:
            if has_item and has_site:
                return 1, 'equipment_item_supplier_site'
            if has_item and has_supplier:
                return 2, 'equipment_item_supplier'
            if has_item:
                return 3, 'equipment_item'
            return 4, 'equipment'
        if has_item and has_site:
            return 5, 'item_supplier_site'
        if has_item and has_supplier:
            return 6, 'item_supplier'
        if has_item:
            return 7, 'item'
        return 8, 'item_category'

    def _no_plan_policy_registry(self) -> tuple:
        """值域取枚举 quality_no_plan_policy，默认取控制参数 def 注册表。"""
        fallback_values = ('block', 'warn', 'skip')
        allowed = None
        try:
            rows = _rows(
                self.conn,
                'SELECT code FROM enum_values WHERE enum_type_id=? '
                'AND is_active=1 ORDER BY sort_order',
                ('quality_no_plan_policy',))
            codes = {str(row[0]).strip().lower() for row in rows
                     if row and row[0] not in (None, '')}
            if codes:
                allowed = codes
        except Exception as exc:  # noqa: BLE001 - 精简夹具无枚举表
            logger.debug('[quality] quality_no_plan_policy 枚举不可读: %s', exc)
        if allowed is None:
            allowed = set(fallback_values)
        default = None
        try:
            row = _row(
                self.conn,
                "SELECT default_value FROM control_parameter_defs "
                "WHERE code=? AND status='active'",
                ('quality.inspection.no_plan_policy',))
            if row and row[0] not in (None, ''):
                default = str(row[0]).strip().lower()
        except Exception as exc:  # noqa: BLE001 - 精简夹具无参数定义表
            logger.debug('[quality] no_plan_policy 默认值不可读: %s', exc)
        if default not in allowed:
            default = 'block' if 'block' in allowed else sorted(allowed)[0]
        return allowed, default

    def no_plan_policy(self, org_id=None) -> str:
        """读取控制参数 quality.inspection.no_plan_policy（值域/默认来自注册表）。"""
        allowed, default = self._no_plan_policy_registry()
        raw = read_parameter(
            parameter_data_source(self.conn),
            'quality.inspection.no_plan_policy', default,
            org_id=org_id, empty_as_default=True)
        value = str(raw).strip().lower() if raw not in (None, '') else default
        if value not in allowed:
            logger.warning(
                '[quality] 非法 no_plan_policy=%r，保守回落 block', raw)
            return 'block' if 'block' in allowed else default
        return value

    # ──────────────────────────────────────────────────────────────
    # 前置守卫
    # ──────────────────────────────────────────────────────────────

    def _item_type(self, item_id) -> Optional[str]:
        """物料类型；老库无 item_type 列时返回 None（按实物处理）。"""
        try:
            row = _row(self.conn, 'SELECT item_type FROM items WHERE id=?', (item_id,))
        except Exception as exc:  # noqa: BLE001 - v344a 前 / 精简库无该列
            logger.debug('[quality] items.item_type 不可读: %s', exc)
            return None
        return str(row[0] or '') if row else None

    def _assert_item_testable(self, item_id) -> None:
        if not _row(self.conn, 'SELECT 1 FROM items WHERE id=?', (item_id,)):
            raise QualityError('QUALITY_NOT_FOUND', '物料不存在: {0!r}'.format(item_id),
                               'item_id')
        if self._item_type(item_id) == 'service':
            raise QualityError(
                'QUALITY_SERVICE_ITEM',
                '服务物料不建立检验单（P0 仅支持实物 item_type=goods）', 'item_id')

    def _is_service_item(self, item_id) -> bool:
        """批量入口用：服务物料不建检验单（按 P0 边界跳过，不报错）。"""
        return self._item_type(item_id) == 'service'

    def assert_no_active(self, *, org_id, item_id, batch_id=None,
                         serial_id=None) -> None:
        scope_key = self.build_scope_key(
            org_id=org_id, item_id=item_id, batch_id=batch_id, serial_id=serial_id)
        if not scope_key:
            return
        row = _row(self.conn,
                   'SELECT id FROM inspections WHERE active_scope_key=? '
                   'AND status IN (?, ?)', (scope_key,) + OPEN_STATUSES)
        if row:
            raise QualityError(
                'QUALITY_DUPLICATE_ACTIVE',
                '该批次/序列已有未完结检验单: {0}'.format(row[0]), 'active_scope_key',
                {'inspection_id': row[0]})

    def _quality_status(self, *, batch_id=None, serial_id=None) -> str:
        if batch_id not in (None, ''):
            row = _row(self.conn, 'SELECT quality_status FROM batches WHERE id=?',
                       (batch_id,))
            if row is None:
                raise QualityError('QUALITY_NOT_FOUND', '批次不存在: {0!r}'.format(batch_id),
                                   'batch_id')
            return str(row[0] or 'unrestricted')
        if serial_id not in (None, ''):
            row = _row(self.conn, 'SELECT quality_status FROM serial_numbers WHERE id=?',
                       (serial_id,))
            if row is None:
                raise QualityError('QUALITY_NOT_FOUND',
                                   '序列号不存在: {0!r}'.format(serial_id), 'serial_id')
            return str(row[0] or 'unrestricted')
        return 'unrestricted'

    def freeze_material(self, *, batch_id=None, serial_id=None) -> str:
        """把物料置为 inspection（blocked 不回退），返回原状态。"""
        before = self._quality_status(batch_id=batch_id, serial_id=serial_id)
        if batch_id not in (None, ''):
            _exec(self.conn,
                  "UPDATE batches SET quality_status='inspection' "
                  "WHERE id=? AND quality_status<>'blocked'", (batch_id,))
        elif serial_id not in (None, ''):
            _exec(self.conn,
                  "UPDATE serial_numbers SET quality_status='inspection' "
                  "WHERE id=? AND quality_status<>'blocked'", (serial_id,))
        return before

    def set_material_status(self, *, batch_id=None, serial_id=None,
                            status: str = 'unrestricted') -> None:
        if status not in ('unrestricted', 'inspection', 'blocked'):
            raise QualityError('QUALITY_STATE_INVALID',
                               '非法物料质量状态: {0!r}'.format(status))
        if batch_id not in (None, ''):
            _exec(self.conn, 'UPDATE batches SET quality_status=? WHERE id=?',
                  (status, batch_id))
        elif serial_id not in (None, ''):
            _exec(self.conn, 'UPDATE serial_numbers SET quality_status=? WHERE id=?',
                  (status, serial_id))

    def _apply_material_status(self, inspection: Mapping, status: str) -> None:
        """判定/取消后写回物料状态（串联序列与批次汇总，§18.2）。"""
        batch_id = inspection.get('batch_id')
        serial_id = inspection.get('serial_id')
        mode = str(inspection.get('serial_disposition_mode') or 'lot')
        if serial_id not in (None, ''):
            self.set_material_status(serial_id=serial_id, status=status)
            row = _row(self.conn, 'SELECT batch_id FROM serial_numbers WHERE id=?',
                       (serial_id,))
            if row and row[0] not in (None, ''):
                recompute_batch_quality(self.conn, row[0])
            return
        self.set_material_status(batch_id=batch_id, status=status)
        if mode == 'lot' and batch_id not in (None, ''):
            set_batch_serials_status(self.conn, batch_id, status)

    # ──────────────────────────────────────────────────────────────
    # 建单
    # ──────────────────────────────────────────────────────────────

    def _snapshot_lines(self, plan_line_rows: Iterable[Mapping]) -> list:
        lines = []
        for index, row in enumerate(plan_line_rows, start=1):
            item = dict(row)
            uom_id = item.get('uom_id')
            is_required = item.get('is_required')
            lines.append({
                'line_no': item.get('line_no') or index * 10,
                'sample_no': 1,
                'characteristic_id': item['characteristic_id'],
                'characteristic_code': item.get('characteristic_code'),
                'characteristic_name': item.get('characteristic_name'),
                'data_type': item.get('data_type'),
                'severity': item.get('severity') or 'major',
                'is_required': True if is_required in (None, '') else _bool(is_required),
                'target_value': item.get('override_target')
                if item.get('override_target') not in (None, '')
                else item.get('target_value'),
                'lower_limit': item.get('override_lower')
                if item.get('override_lower') not in (None, '')
                else item.get('lower_limit'),
                'upper_limit': item.get('override_upper')
                if item.get('override_upper') not in (None, '')
                else item.get('upper_limit'),
                'uom_id': uom_id if uom_id not in (None, '') else item.get('default_uom_id'),
            })
        return lines

    def _plan_lines(self, plan_id) -> list:
        l_clause, l_extra = tenant_condition(
            'inspection_plan_lines', self.conn, column_prefix='l.')
        c_clause, c_extra = tenant_condition(
            'inspection_characteristics', self.conn, column_prefix='c.')
        sql = (
            'SELECT l.line_no, l.characteristic_id, '
            'l.target_value AS override_target, '
            'l.lower_limit AS override_lower, l.upper_limit AS override_upper, '
            'l.uom_id, l.is_required, '
            'l.sampling_method, l.sample_size, l.sample_qty_per_unit, '
            'l.sampling_percentage, l.sampling_standard_code, '
            'l.sampling_standard_edition, l.inspection_level, l.aql, '
            'c.code AS characteristic_code, c.name AS characteristic_name, '
            'c.data_type, c.severity, c.target_value, c.lower_limit, '
            'c.upper_limit, c.uom_id AS default_uom_id '
            'FROM inspection_plan_lines l '
            'JOIN inspection_characteristics c ON c.id = l.characteristic_id '
            'WHERE l.plan_id=?'
        )
        params = [plan_id]
        if l_clause:
            sql += ' AND ' + l_clause
            params += l_extra
        if c_clause:
            sql += ' AND ' + c_clause
            params += c_extra
        sql += ' ORDER BY l.line_no'
        cursor = _exec(self.conn, sql, tuple(params))
        columns = [desc[0] for desc in cursor.description]
        return [dict(zip(columns, row)) for row in cursor.fetchall()]

    def insert_inspection(self, *, source_doc_type: str, inspection_type: str,
                          source_doc_id=None, source_line_id=None,
                          source_doc_no=None, source_key=None,
                          org_id, item_id, batch_id=None, serial_id=None,
                          uom_id=None, lot_qty, scope_type: str,
                          snapshot: Optional[Mapping] = None,
                          lines: Optional[Sequence[Mapping]] = None,
                          supplier_id=None, supplier_site_id=None,
                          sample_uom=None, serial_disposition_mode: str = 'lot',
                          sampling_method=None, sample_size=None,
                          sample_qty_per_unit=None, sampling_percentage=None,
                          sampling_standard_code=None,
                          sampling_standard_edition=None,
                          inspection_level=None, aql=None,
                          inspection_date=None, user_id=None,
                          instrument_id=None, equipment_id=None,
                          check_active: bool = True) -> dict:
        """插入检验单 + 行快照；返回 {inspection_id, inspection_no, quality_status_before}。

        P2-1：抽样快照唯一写入点——调用 sampling_policy_service.resolve_sampling
        （显式入参 > 计划行覆盖 > 计划头默认 > 控制参数），不再硬编码 full。
        """
        if batch_id in (None, '') and serial_id in (None, '') and source_line_id in (None, ''):
            raise QualityError('QUALITY_NO_INVENTORY_ANCHOR',
                               '至少需要一个库存落点（批次 / 序列 / 来源行）')

        self._assert_item_testable(item_id)
        lot = _qty(lot_qty, 'lot_qty')
        if lot <= 0:
            raise QualityError('QUALITY_RESULT_INVALID', '检验批量必须大于 0', 'lot_qty')

        plan = dict(snapshot or {})
        header_sampling: dict = {}
        plan_row = plan.get('plan')
        if isinstance(plan_row, Mapping):
            header_sampling = {key: plan_row.get(key) for key in ALL_SAMPLING_FIELDS
                               if plan_row.get(key) not in (None, '')}
        elif any(plan.get(key) not in (None, '') for key in ALL_SAMPLING_FIELDS):
            header_sampling = {key: plan.get(key) for key in ALL_SAMPLING_FIELDS
                               if plan.get(key) not in (None, '')}
        line_sampling = dict(plan.get('line_sampling') or {})
        resolved = sampling_policy.resolve_sampling(
            self.conn, lot_qty=lot,
            method=sampling_method, sample_size=sample_size,
            sample_qty_per_unit=sample_qty_per_unit,
            percentage=sampling_percentage,
            sampling_standard_code=sampling_standard_code,
            sampling_standard_edition=sampling_standard_edition,
            inspection_level=inspection_level, aql=aql,
            org_id=org_id, inspection_type=inspection_type,
            line=line_sampling, header=header_sampling)
        logger.info(
            '[quality] 抽样解析 source=%s inspection=%s method=%s sample_size=%s '
            'qty_per_unit=%s source_level=%s forced_full=%s',
            source_doc_type, inspection_type, resolved['sampling_method'],
            resolved['sample_size'], resolved['sample_qty_per_unit'],
            resolved['source_level'], resolved['forced_full'])
        sampling_total = (Decimal(str(resolved['sample_size']))
                          * Decimal(str(resolved['sample_qty_per_unit'])))
        same_uom = (sample_uom in (None, '') or uom_id in (None, '')
                    or str(sample_uom) == str(uom_id))
        if not same_uom:
            logger.info('[quality] 样本单位 %s 与库存单位 %s 不同，P2-A 不做换算仅记录',
                        sample_uom, uom_id)
        elif sampling_total > lot:
            logger.warning('[quality] 抽样总量 %s 超过批量 %s（%s）',
                           sampling_total, lot, source_doc_type)

        scope_key = self.build_scope_key(
            org_id=org_id, item_id=item_id, batch_id=batch_id, serial_id=serial_id)
        active_key = scope_key
        if check_active:
            self.assert_no_active(org_id=org_id, item_id=item_id,
                                  batch_id=batch_id, serial_id=serial_id)

        # P2-4b（T-Q7b）：设备快照只解析一次（显式入参 > 计划头），门禁与追溯只读快照
        snapshot_instrument = instrument_id if instrument_id not in (None, '') else (
            plan_row.get('instrument_id') if isinstance(plan_row, Mapping)
            else plan.get('instrument_id'))
        snapshot_equipment = equipment_id if equipment_id not in (None, '') else (
            plan_row.get('equipment_id') if isinstance(plan_row, Mapping)
            else plan.get('equipment_id'))
        business_date = str(inspection_date or today_str())[:10]
        # P2-4b：建检阶段校准门禁（开关/目标关闭时短路；block→409，warn→仅告警审计）
        calibration.enforce_inspection_calibration_gate(
            self.conn,
            {'org_id': org_id, 'instrument_id': snapshot_instrument,
             'equipment_id': snapshot_equipment},
            at_date=business_date, actor=user_id)

        # T-Q5f：取号在业务写副作用之前（独立短事务，避免嵌入调用方事务）
        inspection_no = self._next_no(self.conn, 'inspections', 'inspection_no',
                                      'QIN', business_date)
        before = self.freeze_material(batch_id=batch_id, serial_id=serial_id)
        if batch_id not in (None, '') and serial_id in (None, '') \
                and str(serial_disposition_mode or 'lot') == 'lot':
            # lot 处置：批次级检验同时冻结批内序列
            set_batch_serials_status(self.conn, batch_id, 'inspection')
        if not source_key:
            source_key = 'manual:{0}'.format(uuid.uuid4().hex)

        plan_id = plan.get('plan_id')
        now = now_str()
        # 生产环境 conn 为 DataSource（API / ReceiptService 传入），走平台审计；
        # 单测夹具传裸 sqlite 连接，不具备审计写入能力（AuditService 需 DataSource）。
        audit_enabled = hasattr(self.conn, 'insert')
        inspection_id = MetaRepository(self.conn, 'inspection').insert({
            'inspection_no': inspection_no,
            'inspection_type': inspection_type,
            'source_doc_type': source_doc_type,
            'source_doc_id': source_doc_id,
            'source_line_id': source_line_id,
            'source_doc_no': source_doc_no,
            'source_key': source_key,
            'org_id': org_id,
            'item_id': item_id,
            'batch_id': batch_id,
            'serial_id': serial_id,
            'uom_id': uom_id,
            'lot_qty': float(lot),
            'quality_status_before': before,
            'scope_type': scope_type,
            'active_scope_key': active_key,
            'sampling_method': resolved['sampling_method'],
            'sample_size': float(resolved['sample_size']),
            'sample_qty_per_unit': float(resolved['sample_qty_per_unit']),
            'sampling_standard_code': resolved.get('sampling_standard_code'),
            'sampling_standard_edition': resolved.get('sampling_standard_edition'),
            'inspection_level': resolved.get('inspection_level'),
            'aql': (float(resolved['aql']) if resolved.get('aql') is not None else None),
            'sample_size_code': resolved.get('sample_size_code'),
            'accept_number': resolved.get('accept_number'),
            'reject_number': resolved.get('reject_number'),
            'sample_uom': sample_uom,
            'serial_disposition_mode': serial_disposition_mode,
            'plan_id': plan_id,
            'plan_version': plan.get('plan_version'),
            'plan_priority': plan.get('priority'),
            'plan_specificity_rank': plan.get('specificity_rank'),
            'matched_reason': plan.get('matched_reason'),
            'policy_value': plan.get('policy_value'),
            'instrument_id': snapshot_instrument,
            'equipment_id': snapshot_equipment,
            'status': 'pending',
            'inspection_date': business_date,
            'created_at': now,
            'created_by': str(user_id) if user_id is not None else None,
        }, audit=audit_enabled)

        snapshot_rows = list(lines) if lines is not None else (
            self._snapshot_lines(self._plan_lines(plan_id)) if plan_id else [])
        line_repo = MetaRepository(self.conn, 'inspection_line')
        for line in snapshot_rows:
            line_repo.insert({
                'inspection_id': inspection_id,
                'line_no': line.get('line_no'),
                'sample_no': line.get('sample_no') or 1,
                'characteristic_id': line.get('characteristic_id'),
                'characteristic_code': line.get('characteristic_code'),
                'characteristic_name': line.get('characteristic_name'),
                'data_type': line.get('data_type'),
                'severity': line.get('severity') or 'major',
                'is_required': (
                    True if line.get('is_required') is None
                    else bool(line.get('is_required'))),
                'target_value': line.get('target_value'),
                'lower_limit': line.get('lower_limit'),
                'upper_limit': line.get('upper_limit'),
                'uom_id': line.get('uom_id'),
            }, audit=audit_enabled)

        return {
            'inspection_id': inspection_id,
            'inspection_no': inspection_no,
            'source_key': source_key,
            'quality_status_before': before,
        }

    def create_manual(self, payload: Mapping, user_id=None) -> dict:
        """手工建单（库存临时检验 / 无计划补单）。"""
        data = dict(payload or {})
        item_id = data.get('item_id')
        org_id = data.get('org_id')
        if item_id in (None, '') or org_id in (None, ''):
            raise QualityError('QUALITY_NO_INVENTORY_ANCHOR',
                               '手工建单必须提供 org_id 与 item_id')
        batch_id = data.get('batch_id')
        serial_id = data.get('serial_id')
        if batch_id in (None, '') and serial_id in (None, ''):
            raise QualityError('QUALITY_NO_INVENTORY_ANCHOR',
                               '手工建单必须指定批次或序列号')

        snapshot = data.get('snapshot')
        if snapshot is None:
            snapshot = self.resolve_plan(
                org_id=org_id, item_id=item_id,
                item_category_id=data.get('item_category_id'),
                supplier_id=data.get('supplier_id'),
                supplier_site_id=data.get('supplier_site_id'),
                inspection_type='inventory')
            if snapshot is not None:
                snapshot = dict(snapshot)
                snapshot['policy_value'] = None
            else:
                snapshot = {'plan_id': None,
                            'matched_reason': 'no_plan',
                            'policy_value': 'warn'}

        scope_type = data.get('scope_type') or (
            'batch' if batch_id not in (None, '') else 'serial_set')
        inspection_type = data.get('inspection_type') or 'inventory'
        result = self.insert_inspection(
            source_doc_type='manual', inspection_type=inspection_type,
            source_doc_id=None, source_line_id=None,
            source_doc_no=data.get('source_doc_no'),
            source_key=data.get('source_key'),
            org_id=org_id, item_id=item_id, batch_id=batch_id, serial_id=serial_id,
            uom_id=data.get('uom_id'), lot_qty=data.get('lot_qty'),
            scope_type=scope_type, snapshot=snapshot,
            lines=data.get('lines'), inspection_date=data.get('inspection_date'),
            sample_uom=data.get('sample_uom'),
            sampling_method=data.get('sampling_method'),
            sample_size=data.get('sample_size'),
            sample_qty_per_unit=data.get('sample_qty_per_unit'),
            sampling_percentage=data.get('sampling_percentage'),
            sampling_standard_code=data.get('sampling_standard_code'),
            sampling_standard_edition=data.get('sampling_standard_edition'),
            inspection_level=data.get('inspection_level'),
            aql=data.get('aql'),
            instrument_id=data.get('instrument_id'),
            equipment_id=data.get('equipment_id'),
            user_id=user_id)
        return result

    def _receipt_rows(self, receipt_id) -> list:
        """把收货行归一化为建检行（lot_no/serial_no → 批次/序列 id）。"""
        columns = ('line_id', 'org_id', 'item_id', 'lot_no', 'serial_no',
                   'uom_id', 'net_qty', 'supplier_id', 'supplier_site_id',
                   'receipt_no')
        l_clause, l_extra = tenant_condition(
            'delivery_lines', self.conn, column_prefix='l.')
        d_clause, d_extra = tenant_condition(
            'deliveries', self.conn, column_prefix='d.')
        sql = (
            'SELECT l.id AS line_id, d.org_id, l.item_id, l.lot_no, '
            'l.serial_no, l.uom_id, '
            'COALESCE(l.posted_qty, l.arrived_qty, l.planned_qty) AS net_qty, '
            'd.supplier_id, d.supplier_site_id, '
            'd.delivery_no AS receipt_no '
            'FROM delivery_lines l JOIN deliveries d ON d.id = l.delivery_id '
            'WHERE l.delivery_id=?'
        )
        params = [receipt_id]
        if l_clause:
            sql += ' AND ' + l_clause
            params += l_extra
        if d_clause:
            sql += ' AND ' + d_clause
            params += d_extra
        sql += ' ORDER BY l.line_no'
        b_clause, b_extra = tenant_condition('batches', self.conn)
        s_clause, s_extra = tenant_condition('serial_numbers', self.conn)
        i_clause, i_extra = tenant_condition('items', self.conn)
        result = []
        for row in _rows(self.conn, sql, tuple(params)):
            data = _dict(row, columns)
            data['batch_id'] = None
            data['serial_id'] = None
            if data.get('lot_no'):
                b_sql = ('SELECT id FROM batches WHERE item_id=? AND org_id=? '
                         'AND batch_no=?')
                b_params = [data['item_id'], data['org_id'], data['lot_no']]
                if b_clause:
                    b_sql += ' AND ' + b_clause
                    b_params += b_extra
                found = _row(self.conn, b_sql, tuple(b_params))
                data['batch_id'] = found[0] if found else None
            if data.get('serial_no'):
                s_sql = ('SELECT id FROM serial_numbers WHERE item_id=? '
                         'AND serial_no=?')
                s_params = [data['item_id'], data['serial_no']]
                if s_clause:
                    s_sql += ' AND ' + s_clause
                    s_params += s_extra
                found = _row(self.conn, s_sql, tuple(s_params))
                data['serial_id'] = found[0] if found else None
            i_sql = 'SELECT inspection_required FROM items WHERE id=?'
            i_params = [data['item_id']]
            if i_clause:
                i_sql += ' AND ' + i_clause
                i_params += i_extra
            flag = _row(self.conn, i_sql, tuple(i_params))
            data['inspection_required'] = 1 if flag and flag[0] else 0
            result.append(data)
        return result

    def create_from_receipt(self, receipt_id, user_id=None,
                            lines: Optional[Sequence[Mapping]] = None,
                            source_key_prefix: str = 'receipt_line',
                            qualification_override_reason=None) -> dict:
        """收货单整体建检：按行构建幂等键，已存在即计 duplicates。

        `source_key_prefix` 用于区分单据类型（spec SS27）：委外收货传
        `subcontract_receipt_line`，普通收货沿用 `receipt_line`。
        """
        rows = list(lines or [])
        if not rows:
            rows = self._receipt_rows(receipt_id)
        created, skipped, duplicates = [], [], []
        for row in rows:
            if not _bool(row.get('inspection_required')):
                skipped.append(row.get('line_id'))
                continue
            if float(row.get('net_qty') or 0) <= 0:
                skipped.append(row.get('line_id'))
                continue
            if self._is_service_item(row.get('item_id')):
                skipped.append(row.get('line_id'))
                continue
            source_key = '{0}:{1}'.format(source_key_prefix, row.get('line_id'))
            if row.get('serial_id') not in (None, ''):
                source_key += ':{0}'.format(row['serial_id'])
            exists = _row(self.conn,
                          'SELECT id FROM inspections WHERE source_key=?', (source_key,))
            if exists:
                duplicates.append(exists[0])
                continue
            snapshot = self.resolve_plan(
                org_id=row.get('org_id'), item_id=row.get('item_id'),
                supplier_id=row.get('supplier_id'),
                supplier_site_id=row.get('supplier_site_id'),
                inspection_type='receiving')
            policy = self.no_plan_policy(row.get('org_id'))
            if snapshot is None:
                if policy == 'block':
                    raise QualityError(
                        'NO_INSPECTION_PLAN',
                        '物料 {0} 无已批准检验计划，且策略为 block'.format(row.get('item_id')))
                if policy == 'skip':
                    skipped.append(row.get('line_id'))
                    continue
                snapshot = {'plan_id': None, 'matched_reason': 'no_plan',
                            'policy_value': 'warn'}
            else:
                snapshot['policy_value'] = policy
            # P2-2（T-Q7a）：收货建检阶段供应商资质门禁（开关/时点关闭时短路）
            plan_ctx = {
                'id': snapshot.get('plan_id') if snapshot else None,
                'org_id': row.get('org_id'),
                'supplier_id': row.get('supplier_id'),
                'supplier_site_id': row.get('supplier_site_id'),
                'item_id': row.get('item_id'),
                'item_category_id': None,
            }
            if snapshot and isinstance(snapshot.get('plan'), Mapping):
                plan_ctx['item_category_id'] = snapshot['plan'].get('item_category_id')
            gate = self._apply_qualification_gate(
                plan_ctx, phase='receipt',
                override_reason=qualification_override_reason,
                actor=user_id, plan_id=plan_ctx.get('id'))
            if gate.get('warn_only') and snapshot is not None:
                snapshot = dict(snapshot)
                snapshot['qualification_warning'] = gate.get('code')
            scope_type = 'serial_set' if row.get('serial_id') not in (None, '') else 'batch'
            result = self.insert_inspection(
                source_doc_type='receipt', inspection_type='receiving',
                source_doc_id=receipt_id, source_line_id=row.get('line_id'),
                source_doc_no=row.get('receipt_no'), source_key=source_key,
                org_id=row.get('org_id'), item_id=row.get('item_id'),
                batch_id=row.get('batch_id'), serial_id=row.get('serial_id'),
                uom_id=row.get('uom_id'), lot_qty=row.get('net_qty'),
                scope_type=scope_type, snapshot=snapshot, user_id=user_id)
            created.append(result['inspection_id'])
        return {'created': created, 'skipped': skipped, 'duplicates': duplicates}

    # ──────────────────────────────────────────────────────────────
    # 录入 / 判定 / 取消 / 冲销
    # ──────────────────────────────────────────────────────────────

    def save_results(self, inspection_id, lines: Sequence[Mapping],
                     user_id=None) -> dict:
        inspection = self._require_inspection(inspection_id)
        if inspection['status'] not in OPEN_STATUSES:
            raise QualityError('QUALITY_STATE_INVALID',
                               '当前状态 {0} 不允许录入结果'.format(inspection['status']),
                               'status')
        existing = {row['id']: row for row in self._lines(inspection_id)}
        if not lines:
            raise QualityError('QUALITY_LINE_INCOMPLETE', '未提交任何检验行', 'lines')

        updated = 0
        for payload in lines:
            line_id = payload.get('id') or payload.get('line_id')
            current = existing.get(line_id)
            if not current:
                raise QualityError('QUALITY_NOT_FOUND',
                                   '检验行不存在: {0!r}'.format(line_id), 'lines')
            data_type = current['data_type']
            value = payload.get('result_value')
            if value in (None, ''):
                _exec(self.conn,
                      'UPDATE inspection_lines SET result_value=NULL, result_note=NULL, '
                      'result_state=NULL WHERE id=?', (line_id,))
                updated += 1
                continue
            normalized = decision.normalize_result(data_type, value)
            computed = decision.evaluate_line(
                data_type, normalized, current.get('target_value'),
                current.get('lower_limit'), current.get('upper_limit'), 6)
            state = computed or str(payload.get('result_state') or '').strip() or None
            if state is not None and state not in decision.RESULTS:
                raise QualityError('QUALITY_RESULT_INVALID',
                                   '单项判定非法: {0!r}'.format(state), 'result_state')
            _exec(self.conn,
                  'UPDATE inspection_lines SET result_value=?, result_note=?, '
                  'result_state=? WHERE id=?',
                  (normalized, payload.get('result_note'), state, line_id))
            updated += 1
        return {'line_count': updated,
                'result': self._preview_result(inspection_id)}

    def _preview_result(self, inspection_id) -> Optional[str]:
        states = [row.get('result_state') for row in self._lines(inspection_id)
                  if row.get('result_value') not in (None, '')]
        if not states or any(state not in decision.RESULTS for state in states):
            return None
        return 'fail' if 'fail' in states else 'pass'

    def _lines_with_precision(self, inspection_id) -> list:
        lines = self._lines(inspection_id)
        for line in lines:
            characteristic = _row(
                self.conn,
                'SELECT precision FROM inspection_characteristics WHERE id=?',
                (line['characteristic_id'],))
            line['precision'] = characteristic[0] if characteristic else 6
        return lines

    def preview_complete(self, inspection_id, disposition,
                         note=None) -> dict:
        """判定预演（只读），供事务外预取案件编号。"""
        inspection = self._require_inspection(inspection_id)
        if inspection['status'] != 'in_progress':
            raise QualityError(
                'QUALITY_STATE_INVALID',
                '只有检验中（in_progress）可判定，当前 {0}'.format(inspection['status']),
                'status')
        return decision.validate_complete(
            self._lines_with_precision(inspection_id), disposition, note)

    def complete(self, inspection_id, disposition, note=None, user_id=None,
                 case_service=None, case_no=None,
                 defect_type=None) -> dict:
        inspection = self._require_inspection(inspection_id)
        if inspection['status'] != 'in_progress':
            raise QualityError(
                'QUALITY_STATE_INVALID',
                '只有检验中（in_progress）可判定，当前 {0}'.format(inspection['status']),
                'status')
        lines = self._lines_with_precision(inspection_id)
        verdict = decision.validate_complete(lines, disposition, note)
        result = verdict['result']
        code = verdict['disposition']

        target_status = 'unrestricted' if code in decision.RELEASING_DISPOSITIONS \
            else 'blocked'
        self._apply_material_status(inspection, target_status)
        now = now_str()
        final_status = 'accepted' if result == 'pass' else 'rejected'
        # [P4-0] 状态写入统一走 apply_state（目标状态来自声明）
        self._apply_transition(
            'accept' if result == 'pass' else 'reject', inspection,
            extra_sets={'result': result, 'disposition': code,
                        'disposition_note': note, 'ended_at': now,
                        'active_scope_key': None})

        # [SS30] 委外收货：有检验单时 UD 是 defect_type / rejection_disposition
        # 的唯一终态写者，终态落库后单向回写收货行（幂等，二次回写报错）。
        self._writeback_subcontract_quality(inspection, code, defect_type)

        case_id = None
        if result == 'fail' and case_service is not None:
            case_id = self._open_quality_case(
                inspection_id, inspection, note, user_id, now, case_service,
                case_no=case_no)
        return {
            'status': final_status,
            'result': result,
            'disposition': code,
            'case_id': case_id,
        }

    def _writeback_subcontract_quality(self, inspection, code, defect_type):
        """委外收货检验终态 → 回写收货行（spec SS30 / R-OS-19）。

        仅当来源单据行属于 `deliveries.doc_type='subcontract_receipt'` 时生效；
        其余收货单（普通采购收货）不参与委外档位写回。
        """
        if inspection.get('source_doc_type') != 'receipt':
            return
        if not hasattr(self.conn, 'query'):
            return
        line_id = inspection.get('source_line_id')
        if line_id in (None, ''):
            return
        dl_clause, dl_extra = tenant_condition(
            'delivery_lines', self.conn, column_prefix='dl.')
        d_clause, d_extra = tenant_condition(
            'deliveries', self.conn, column_prefix='d.')
        sql = (
            'SELECT d.doc_type FROM delivery_lines dl '
            'JOIN deliveries d ON d.id = dl.delivery_id '
            'WHERE dl.id = ?'
        )
        params = [line_id]
        if dl_clause:
            sql += ' AND ' + dl_clause
            params += dl_extra
        if d_clause:
            sql += ' AND ' + d_clause
            params += d_extra
        sql += ' LIMIT 1'
        row = _row(self.conn, sql, tuple(params))
        if not row or row[0] != 'subcontract_receipt':
            return
        quality_contracts.apply_subcontract_quality_decision(
            self.conn, inspection['id'], code, defect_type=defect_type)

    def _case_severity(self, inspection_id) -> str:
        """[SS-Q10][T-Q6] 议题严重度：取检验行最高严重度，缺省回落 case_types 默认值。"""
        rank = {'minor': 1, 'major': 2, 'critical': 3}
        try:
            rows = _rows(
                self.conn,
                'SELECT severity FROM inspection_lines WHERE inspection_id=? '
                "AND severity IN ('minor','major','critical')",
                (inspection_id,))
            values = [str(row[0]) for row in rows if row and row[0]]
            if values:
                return max(values, key=lambda item: rank.get(item, 0))
        except Exception as exc:  # noqa: BLE001 - 精简夹具缺表
            logger.debug('[quality] 读取检验行严重度失败: %s', exc)
        try:
            row = _row(
                self.conn,
                "SELECT default_severity FROM case_types WHERE code='QUALITY'")
            if row and row[0]:
                return str(row[0])
        except Exception as exc:  # noqa: BLE001 - 精简夹具缺表
            logger.debug('[quality] 读取 case_types 默认严重度失败: %s', exc)
        return 'major'

    def _open_quality_case(self, inspection_id, inspection, note, user_id,
                           now, case_service, case_no=None) -> Optional[Any]:
        """拒收自动建议题（§6.5，one-per-inspection，幂等）。

        case 表缺失或案件类型未种子时只记 warning：质量判定已落库，
        不因下游追溯失败而回滚（与 §12「P0 只做状态联动」一致）。
        """
        try:
            existing = _rows(
                self.conn,
                "SELECT id FROM cases WHERE source_object_type='inspection' "
                "AND source_object_id=? AND status<>'cancelled' "
                "ORDER BY id LIMIT 1",
                (str(inspection_id),))
        except Exception:  # 精简 schema / 老库无 cases 表
            existing = []
        if existing:
            return existing[0][0]

        payload = {
            'case_type_code': 'QUALITY',
            'case_no': case_no,
            'source_object_type': 'inspection',
            'source_object_id': str(inspection_id),
            'severity': self._case_severity(inspection_id),
            'title': '检验不合格 {0}'.format(inspection['inspection_no']),
            'description': note or '',
            'detected_at': now,
        }
        try:
            from meta.services.quality_case_executors import ensure_registered
            ensure_registered()
            opened = case_service.open_case(
                payload, actor=str(user_id or ''), commit=False)
        except Exception as error:  # noqa: BLE001 - 下游追溯失败不阻断判定
            logger.warning('[quality] 拒收议题未创建（%s）: %s',
                           inspection['inspection_no'], error)
            return None
        return opened.get('id') if isinstance(opened, Mapping) else opened

    def start(self, inspection_id, user_id=None) -> dict:
        inspection = self._require_inspection(inspection_id)
        if inspection['status'] != 'pending':
            raise QualityError(
                'QUALITY_STATE_INVALID',
                '只有待检验（pending）可开始，当前 {0}'.format(inspection['status']),
                'status')
        # [P4-0] 状态写入统一走 apply_state（目标状态来自声明）
        self._apply_transition('start', inspection,
                               extra_sets={'started_at': now_str()})
        return {'status': 'in_progress'}

    def cancel(self, inspection_id, reason=None, user_id=None) -> dict:
        inspection = self._require_inspection(inspection_id)
        # §6.8：来源单据（收货等）不允许人工取消，只能走来源冲销
        if str(inspection.get('source_doc_type') or 'manual') != 'manual':
            raise QualityError(
                'QUALITY_STATE_INVALID',
                '来源单据检验不支持人工取消，请走来源冲销流程', 'source_doc_type')
        return self._cancel_open(inspection, reason)

    def _cancel_open(self, inspection: Mapping, reason=None) -> dict:
        """取消未完结且无结果的检验单，并恢复物料原状态。"""
        inspection_id = inspection['id']
        if inspection['status'] not in OPEN_STATUSES:
            raise QualityError('QUALITY_STATE_INVALID',
                               '当前状态 {0} 不可取消'.format(inspection['status']),
                               'status')
        if _row(self.conn,
                'SELECT 1 FROM inspection_lines WHERE inspection_id=? '
                "AND result_value IS NOT NULL AND TRIM(result_value) <> '' LIMIT 1",
                (inspection_id,)):
            raise QualityError('QUALITY_STATE_INVALID',
                               '已有检验结果，禁止直接取消', 'status')
        before = inspection.get('quality_status_before') or 'unrestricted'
        self._apply_material_status(inspection, before)
        # [P4-0] 状态写入统一走 apply_state（目标状态来自声明）
        self._apply_transition(
            'cancel', inspection,
            extra_sets={'disposition_note': reason, 'ended_at': now_str(),
                        'active_scope_key': None})
        return {'status': 'cancelled',
                'quality_status_restored': before}

    def void_for_source(self, source_doc_type, source_doc_id, user_id=None) -> dict:
        rows = _rows(self.conn,
                     'SELECT i.id, i.status, '
                     '(SELECT COUNT(1) FROM inspection_lines l '
                     ' WHERE l.inspection_id = i.id AND l.result_value IS NOT NULL '
                     " AND TRIM(l.result_value) <> '') AS filled "
                     'FROM inspections i WHERE i.source_doc_type=? '
                     'AND i.source_doc_id=? AND i.status IN (?, ?)',
                     (source_doc_type, source_doc_id) + OPEN_STATUSES)
        # §5.5：in_progress 或已有结果 → 409，由质量负责人先处理
        for row in rows:
            if str(row[1]) == 'in_progress' or int(row[2] or 0) > 0:
                raise QualityError(
                    'INSPECTION_IN_PROGRESS',
                    '检验 {0} 已开始或有结果，禁止来源冲销'.format(row[0]),
                    'status', {'inspection_id': row[0]})
        voided = 0
        for row in rows:
            self._cancel_open(self._require_inspection(row[0]),
                              reason='来源单据冲销')
            voided += 1
        return {'voided': voided}

    # ──────────────────────────────────────────────────────────────
    # 计划状态（approve / hold / obsolete）
    # ──────────────────────────────────────────────────────────────

    def _apply_plan_transition(self, action: str, plan: Mapping, *,
                               extra_sets: Optional[dict] = None) -> None:
        """[U-H5] 计划状态写入统一走 apply_state（读状态 → guard → CAS）。

        inspection_plans 无 updated_at 列，故关闭时间戳写入；CAS 冲突转成
        领域错误，避免 API 层把并发冲突当成 500。
        """
        apply_state(
            self.conn, 'inspection_plan', 'inspection_plans', action, plan['id'],
            extra_fields=extra_sets,
            updated_at_column=None,
            record=plan,
            error_factory=lambda error: QualityError(
                'QUALITY_STATE_INVALID', '状态已被并发修改，请刷新后重试',
                'status'))

    def _apply_qualification_gate(self, plan: Mapping, *, phase: str,
                                  override_reason=None, actor=None,
                                  plan_id=None, at_date=None) -> dict:
        """P2-2（T-Q7a）供应商资质门禁：开关/时点短路；例外放行需权限+理由+审计。"""
        if not qualification.should_check(self.conn, plan.get('org_id'), phase):
            return {'required': False, 'passed': True}
        result = qualification.evaluate_supplier_qualification(
            self.conn, plan, at_date=at_date)
        target_id = plan_id if plan_id is not None else plan.get('id')
        if result.get('passed'):
            if result.get('conditional'):
                qualification.record_audit(
                    self.conn, target_id, result, event='conditional_accept',
                    actor=actor)
            return result
        if override_reason is not None:
            if not qualification.has_override_permission():
                raise QualityError(
                    qualification.CODE_OVERRIDE_FORBIDDEN,
                    '无供应商资质例外放行权限（{0}）'.format(
                        qualification.OVERRIDE_PERMISSION), 'supplier_id')
            reason = str(override_reason).strip()
            if not reason:
                raise QualityError(
                    qualification.CODE_OVERRIDE_REASON_REQUIRED,
                    '例外放行必须填写理由', 'qualification_override_reason')
            qualification.record_audit(
                self.conn, target_id, result, event='override',
                actor=actor, override_reason=reason,
                failure_code=result.get('code'))
            logger.warning('[quality] 供应商资质例外放行 plan=%s code=%s reason=%s',
                           target_id, result.get('code'), reason)
            return dict(result, overridden=True, override_reason=reason)
        if phase == 'receipt' \
                and qualification.block_mode(self.conn, plan.get('org_id')) == 'warn':
            logger.warning('[quality] 供应商资质校验未通过（warn 仅记录）: %s %s',
                           result.get('code'), result.get('message'))
            return dict(result, warn_only=True)
        code = result.get('code')
        if phase == 'receipt':
            code = qualification.CODE_BLOCKED
        raise QualityError(code, result.get('message') or '供应商资质校验未通过',
                           result.get('field') or 'supplier_id')

    def approve_plan(self, plan_id, user_id=None,
                     qualification_override_reason=None) -> dict:
        plan = _dict(_row(self.conn,
                          'SELECT %s FROM inspection_plans WHERE id=?'
                          % ', '.join(PLAN_COLUMNS), (plan_id,)), PLAN_COLUMNS)
        if not plan:
            raise QualityError('QUALITY_NOT_FOUND', '检验计划不存在', 'plan_id')
        if plan['status'] not in ('draft', 'on_hold'):
            raise QualityError('QUALITY_STATE_INVALID',
                               '当前状态 {0} 不可批准'.format(plan['status']))
        if plan.get('item_id') in (None, '') \
                and plan.get('item_category_id') in (None, '') \
                and plan.get('equipment_id') in (None, ''):
            raise QualityError('QUALITY_PLAN_INVALID',
                               '计划必须指定物料、物料类别或设备之一', 'item_id')
        if plan.get('supplier_site_id') not in (None, '') \
                and plan.get('supplier_id') in (None, ''):
            raise QualityError('QUALITY_PLAN_SCOPE_INVALID',
                               '指定供应商地点时必须指定供应商', 'supplier_id')
        validate_plan_scope(self.conn, plan, check_anchor=False)
        # P2-1：批准前校抽样字段（计划头 + 各行覆盖继承），与 BO 守卫同一实现
        sampling_policy.validate_plan_sampling(self.conn, plan)
        line_count = _row(self.conn,
                          'SELECT COUNT(*) FROM inspection_plan_lines WHERE plan_id=?',
                          (plan_id,))[0]
        if not line_count:
            raise QualityError('QUALITY_PLAN_INVALID', '计划至少需要一行检验项', 'lines')
        inactive_line = _row(
            self.conn,
            'SELECT l.characteristic_id FROM inspection_plan_lines l '
            'LEFT JOIN inspection_characteristics c ON c.id = l.characteristic_id '
            "WHERE l.plan_id=? AND (c.id IS NULL OR c.status<>'active') "
            'ORDER BY l.line_no LIMIT 1', (plan_id,))
        if inactive_line:
            raise QualityError(
                'QUALITY_PLAN_INVALID',
                '计划行引用了不可用检验项: {0!r}'.format(inactive_line[0]),
                'lines')
        line_rows = _rows(
            self.conn,
            'SELECT sampling_method, sample_size, sample_qty_per_unit, '
            'sampling_percentage FROM inspection_plan_lines WHERE plan_id=? '
            'ORDER BY line_no', (plan_id,))
        for line_row in line_rows:
            sampling_policy.validate_line_sampling(
                _dict(line_row, SAMPLING_FIELDS), header=plan, conn=self.conn)
        # P2-2（T-Q7a）：批准前供应商资质门禁（开关/时点关闭时短路）
        self._apply_qualification_gate(
            plan, phase='approve', override_reason=qualification_override_reason,
            actor=user_id, plan_id=plan_id)
        # P2-4b（T-Q7b）：批准前设备校准门禁（按 gate_target 取 instrument/equipment，today 校验）
        calibration.validate_plan_calibration_gate(self.conn, plan)

        scope_key = self.build_plan_scope_key(plan)
        version = int(plan.get('version') or 1)
        if plan['status'] == 'on_hold':
            version += 1
        try:
            self._apply_plan_transition(
                'approve', plan,
                extra_sets={'approved_scope_key': scope_key,
                            'approved_at': now_str(), 'approved_by': user_id,
                            'version': version})
        except sqlite3.IntegrityError:
            raise QualityError(
                'QUALITY_PLAN_SCOPE_CONFLICT',
                '同一适用范围已有生效计划，请先挂起原计划', 'approved_scope_key')
        return {'status': 'approved', 'version': version,
                'approved_scope_key': scope_key}

    def hold_plan(self, plan_id, user_id=None) -> dict:
        plan = _dict(_row(self.conn,
                          'SELECT %s FROM inspection_plans WHERE id=?'
                          % ', '.join(PLAN_COLUMNS), (plan_id,)), PLAN_COLUMNS)
        if not plan:
            raise QualityError('QUALITY_NOT_FOUND', '检验计划不存在', 'plan_id')
        if plan['status'] != 'approved':
            raise QualityError('QUALITY_STATE_INVALID',
                               '只有已批准计划可挂起，当前 {0}'.format(plan['status']))
        self._apply_plan_transition(
            'approve', plan, extra_sets={'approved_scope_key': None})
        return {'status': 'on_hold'}

    def obsolete_plan(self, plan_id, user_id=None) -> dict:
        plan = _dict(_row(self.conn,
                          'SELECT %s FROM inspection_plans WHERE id=?'
                          % ', '.join(PLAN_COLUMNS), (plan_id,)), PLAN_COLUMNS)
        if not plan:
            raise QualityError('QUALITY_NOT_FOUND', '检验计划不存在', 'plan_id')
        if plan['status'] == 'obsolete':
            return {'status': 'obsolete'}
        active = _row(self.conn,
                      'SELECT id FROM inspections WHERE plan_id=? AND status IN (?, ?)',
                      (plan_id,) + OPEN_STATUSES)
        if active:
            raise QualityError(
                'QUALITY_PLAN_IMMUTABLE',
                '存在未完结检验单 {0}，不能作废计划'.format(active[0]), 'plan_id')
        self._apply_plan_transition(
            'manage', plan, extra_sets={'approved_scope_key': None})
        return {'status': 'obsolete'}

    # ──────────────────────────────────────────────────────────────
    # 计划行写入守卫
    # ──────────────────────────────────────────────────────────────

    def assert_plan_editable(self, plan_id) -> None:
        row = _row(self.conn, 'SELECT status FROM inspection_plans WHERE id=?',
                   (plan_id,))
        if not row:
            raise QualityError('QUALITY_NOT_FOUND', '检验计划不存在', 'plan_id')
        if str(row[0]) != 'draft':
            raise QualityError('QUALITY_PLAN_IMMUTABLE',
                               '只有草稿计划可编辑检验项', 'status')
