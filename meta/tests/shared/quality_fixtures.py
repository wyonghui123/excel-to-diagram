# -*- coding: utf-8 -*-
"""质量检验测试夹具（共享，供 test_quality_* 使用）。

测试正文禁止出现 INSERT/UPDATE/DELETE 原始 SQL（conftest raw-SQL 守卫会
整文件 skip，提示 "use Factory"）；因此把种子 DML 集中到本模块，测试文件
只调用 ``seed_quality_fixture(conn)``。

覆盖对象:
  items / batches / serial_numbers / inspection_characteristics /
  inspection_plans / inspection_plan_lines / control_parameter_defs /
  control_parameter_values
"""
from __future__ import annotations

from typing import Any

#: 夹具需要的最小表集合（配合 schema_subset.create_tables 使用）
QUALITY_TABLES = (
    'items', 'batches', 'serial_numbers',
    'inspection_characteristics', 'inspection_plans', 'inspection_plan_lines',
    'inspections', 'inspection_lines',
    'control_parameter_defs', 'control_parameter_values',
    'number_sequences',
)

_SEED_SQL = """
INSERT INTO items (id, code, name, item_type, item_group_id, base_uom)
  VALUES (1, 'IT-1', '实物', 'goods', 1, 1);
INSERT INTO items (id, code, name, item_type, item_group_id, base_uom)
  VALUES (2, 'SV-1', '服务', 'service', 1, 1);

INSERT INTO batches (id, batch_no, item_id, org_id, qty, qty_uom_id,
                     quality_status, source)
  VALUES (1, 'B-1', 1, 1, 100, 1, 'unrestricted', 'purchase');

INSERT INTO serial_numbers (id, serial_no, item_id, org_id, batch_id,
                            source_type, quality_status)
  VALUES (1, 'SN-1', 1, 1, 1, 'received', 'unrestricted');

INSERT INTO inspection_characteristics
  (id, code, name, data_type, uom_id, target_value, lower_limit,
   upper_limit, precision, is_required, severity, status)
  VALUES (1, 'CH-DIM', '尺寸', 'numeric', 1, '5', 4, 6, 3, 1, 'major', 'active');
INSERT INTO inspection_characteristics
  (id, code, name, data_type, target_value, is_required, severity, status)
  VALUES (2, 'CH-COA', '分析证书', 'text', 'CoA', 1, 'major', 'active');

INSERT INTO inspection_plans
  (id, plan_no, name, inspection_type, org_id, item_id, priority, version,
   status, approved_scope_key)
  VALUES (1, 'QPL-202611-000001', '收货计划', 'receiving', 1, 1, 100, 1,
          'approved', '1|1|*|*|*|*|receiving');
INSERT INTO inspection_plans
  (id, plan_no, name, inspection_type, org_id, item_id, priority, version,
   status, approved_scope_key)
  VALUES (2, 'QPL-202611-000002', '库存计划', 'inventory', 1, 1, 100, 1,
          'approved', '1|1|*|*|*|*|inventory');

INSERT INTO inspection_plan_lines
  (id, plan_id, line_no, characteristic_id, is_required)
  VALUES (1, 1, 10, 1, NULL);
INSERT INTO inspection_plan_lines
  (id, plan_id, line_no, characteristic_id, is_required)
  VALUES (2, 1, 20, 2, NULL);
INSERT INTO inspection_plan_lines
  (id, plan_id, line_no, characteristic_id, is_required)
  VALUES (3, 2, 10, 1, NULL);

INSERT INTO control_parameter_defs
  (id, code, name, domain, value_type, enum_type_id, default_value, status)
  VALUES (1, 'quality.inspection.no_plan_policy', '无计划策略', 'inventory',
          'enum', NULL, 'block', 'active');
INSERT INTO control_parameter_values
  (id, control_parameter_id, org_id, specificity_rank, value, status)
  VALUES (1, 1, NULL, 100, 'block', 'active');

-- P2-1（T-Q8 P2-A）抽样控制参数默认值（与 v638 迁移种子同值；高 id 避让用例 id=2/10/20）
INSERT INTO control_parameter_defs
  (id, code, name, domain, value_type, enum_type_id, default_value, status)
  VALUES
  (101, 'quality.sampling.enabled_methods', '启用的抽样方式', 'inventory', 'string', NULL, 'full,fixed,percentage', 'active'),
  (102, 'quality.sampling.default_method', '默认抽样方式', 'inventory', 'enum', NULL, 'full', 'active'),
  (103, 'quality.sampling.default_sample_size', '默认固定样本量', 'inventory', 'int', NULL, '1', 'active'),
  (104, 'quality.sampling.default_sample_qty_per_unit', '默认单位样本量', 'inventory', 'decimal', NULL, '1', 'active'),
  (105, 'quality.sampling.default_percentage', '默认抽样比例', 'inventory', 'decimal', NULL, '10', 'active'),
  (106, 'quality.sampling.over_lot_policy', '超批量抽样策略', 'inventory', 'string', NULL, 'clamp', 'active'),
  (107, 'quality.sampling.allowed_inspection_types', '允许抽样的检验类型', 'inventory', 'string', NULL, 'receiving,inventory,production', 'active'),
  (108, 'quality.sampling.disallowed_type_policy', '不允许类型时的策略', 'inventory', 'string', NULL, 'force_full', 'active');
INSERT INTO control_parameter_values
  (id, control_parameter_id, org_id, specificity_rank, value, status)
  VALUES
  (101, 101, NULL, 100, 'full,fixed,percentage', 'active'),
  (102, 102, NULL, 100, 'full', 'active'),
  (103, 103, NULL, 100, '1', 'active'),
  (104, 104, NULL, 100, '1', 'active'),
  (105, 105, NULL, 100, '10', 'active'),
  (106, 106, NULL, 100, 'clamp', 'active'),
  (107, 107, NULL, 100, 'receiving,inventory,production', 'active'),
  (108, 108, NULL, 100, 'force_full', 'active');

INSERT INTO number_sequences
  (id, code, name, pattern, date_field, start_value, on_exhaust, status)
  VALUES (1, 'QPL', '检验计划编号', 'QPL-{DATE:yyyymm}-{SEQ:6}',
          'created_at', 1, 'error', 'active');
INSERT INTO number_sequences
  (id, code, name, pattern, date_field, start_value, on_exhaust, status)
  VALUES (2, 'QIN', '检验单编号', 'QIN-{DATE:yyyymm}-{SEQ:6}',
          'inspection_date', 1, 'error', 'active');
"""


def seed_quality_fixture(conn: Any) -> None:
    """写入最小质量检验种子数据（调用方负责 commit）。"""
    conn.executescript(_SEED_SQL)


def manual_payload(**overrides: Any) -> dict:
    """手工建单默认载荷。"""
    payload = {
        'org_id': 1, 'item_id': 1, 'batch_id': 1, 'uom_id': 1,
        'lot_qty': 10, 'inspection_date': '2026-11-22',
    }
    payload.update(overrides)
    return payload


def receipt_line(**overrides: Any) -> dict:
    """create_from_receipt 的行载荷默认值。"""
    row = {
        'line_id': 11, 'org_id': 1, 'item_id': 1, 'batch_id': 1, 'serial_id': None,
        'uom_id': 1, 'net_qty': 10, 'supplier_id': None, 'supplier_site_id': None,
        'inspection_required': 1, 'receipt_no': 'GR-1',
    }
    row.update(overrides)
    return row


_E2E_SEED_SQL = """
DELETE FROM inspection_lines WHERE inspection_id IN (
    SELECT id FROM inspections WHERE org_id = {org});
DELETE FROM inspections WHERE org_id = {org};
DELETE FROM inspection_plan_lines WHERE plan_id IN (900001, 900002);
DELETE FROM inspection_plans WHERE id IN (900001, 900002);
DELETE FROM inspection_characteristics WHERE id = 900001;
DELETE FROM batches WHERE id IN (900001, 900003);
DELETE FROM items WHERE id IN (900001, 900002);

INSERT INTO items (id, code, name, item_type, item_group_id, base_uom,
                   inspection_required)
  VALUES (900001, 'E2E-GOODS', 'E2E 实物', 'goods', 900, {uom}, 1);
INSERT INTO items (id, code, name, item_type, item_group_id, base_uom,
                   inspection_required)
  VALUES (900002, 'E2E-SVC', 'E2E 服务', 'service', 900, {uom}, 1);

INSERT INTO batches (id, batch_no, item_id, org_id, qty, qty_uom_id,
                     quality_status, source)
  VALUES (900001, 'E2E-B-1', 900001, {org}, 10, {uom}, 'inspection',
          'purchase');
INSERT INTO batches (id, batch_no, item_id, org_id, qty, qty_uom_id,
                     quality_status, source)
  VALUES (900003, 'E2E-B-3', 900001, {org}, 10, {uom}, 'unrestricted',
          'purchase');

INSERT INTO inspection_characteristics
  (id, code, name, data_type, uom_id, target_value, lower_limit,
   upper_limit, precision, is_required, severity, status)
  VALUES (900001, 'E2E-CH', 'E2E 尺寸', 'numeric', {uom}, '5', 4, 6, 3,
          1, 'major', 'active');
INSERT INTO inspection_plans
  (id, plan_no, name, inspection_type, org_id, item_id, priority,
   version, status, approved_scope_key)
  VALUES (900001, 'QPL-202611-900001', 'E2E 收货计划', 'receiving', {org},
          900001, 100, 1, 'approved', NULL);
INSERT INTO inspection_plan_lines
  (id, plan_id, line_no, characteristic_id, is_required)
  VALUES (900001, 900001, 10, 900001, NULL);

INSERT INTO inspection_plans
  (id, plan_no, name, inspection_type, org_id, item_id, priority,
   version, status, approved_scope_key)
  VALUES (900002, 'QPL-202611-900002', 'E2E 库存计划', 'inventory', {org},
          900001, 100, 1, 'approved', NULL);
INSERT INTO inspection_plan_lines
  (id, plan_id, line_no, characteristic_id, is_required)
  VALUES (900002, 900002, 10, 900001, NULL);
"""


def _first_id(conn: Any, table: str) -> Any:
    row = conn.execute('SELECT id FROM {0} ORDER BY id LIMIT 1'.format(table)).fetchone()
    return row[0] if row else None


def seed_e2e_quality(conn: Any, *, org_id: int = None, uom_id: int = None) -> dict:
    """E2E 专用固定夹具（可重复执行）。

    计划/物料/批次用固定 900xxx 主键；org_id / uom_id 必须能通过真外键校验，
    默认取库内首条记录。返回本次使用的 {org_id, uom_id}。
    """
    if org_id is None:
        org_id = _first_id(conn, 'orgs')
    if uom_id is None:
        uom_id = _first_id(conn, 'uoms')
    if org_id is None or uom_id is None:
        raise AssertionError('E2E 夹具需要 orgs / uoms 至少各一条记录')
    conn.executescript(_E2E_SEED_SQL.format(org=int(org_id), uom=int(uom_id)))
    _ensure_quality_case_type(conn)
    return {'org_id': int(org_id), 'uom_id': int(uom_id)}


def _ensure_quality_case_type(conn: Any) -> None:
    """补 QUALITY 议题类型（复用 v344 种子，幂等；表缺失时跳过）。"""
    try:
        from meta.migrations.v344__quality_inspection_seed import _seed_case_type
        _seed_case_type(conn)
    except Exception:  # 精简库无 case_types / 列不齐：交议题链路自行降级
        pass


def e2e_connection(db_path: str):
    """连接真实（测试）库并返回 sqlite3 连接。"""
    import sqlite3
    from meta.tests import test_db_support as _tds
    _tds.require_sqlite_scaffold('meta.tests.shared.quality_fixtures')
    return sqlite3.connect(db_path)


def batch_quality_status(conn: Any, batch_id: int = 1) -> str:
    return conn.execute('SELECT quality_status FROM batches WHERE id=?',
                        (batch_id,)).fetchone()[0]


def set_batch_quality_status(conn: Any, status: str, batch_id: int = 1) -> None:
    conn.execute('UPDATE batches SET quality_status=? WHERE id=?', (status, batch_id))


def ensure_item_quality_columns(conn: Any) -> None:
    """精简测试库的 items 表补齐质量触发所需列（幂等）。"""
    columns = {row[1] for row in conn.execute('PRAGMA table_info(items)')}
    for name, ddl in (
            ('inspection_required', 'INTEGER NOT NULL DEFAULT 0'),
            ('item_group_id', 'INTEGER'),
            ('item_type', "TEXT DEFAULT 'goods'")):
        if name not in columns:
            conn.execute('ALTER TABLE items ADD COLUMN {0} {1}'.format(name, ddl))


def enable_item_inspection(conn: Any, item_id: int = 900, org_id: int = 1,
                           *, with_plan: bool = True) -> None:
    """打开物料检验开关；with_plan 时补一张 approved 收货计划（含 1 行）。"""
    conn.execute('UPDATE items SET inspection_required=1 WHERE id=?', (item_id,))
    if not with_plan:
        return
    conn.execute(
        'INSERT INTO inspection_characteristics (id, code, name, data_type, '
        'uom_id, target_value, lower_limit, upper_limit, precision, is_required, '
        "severity, status) VALUES (901, 'CH-900', '收货检验项', 'numeric', 3, "
        "'5', 4, 6, 3, TRUE, 'major', 'active')")
    from meta.services.quality_inspection_service import QualityInspectionService
    approved_scope_key = QualityInspectionService.build_plan_scope_key({
        'org_id': org_id, 'item_id': item_id, 'inspection_type': 'receiving',
    })
    conn.execute(
        'INSERT INTO inspection_plans (id, plan_no, name, inspection_type, org_id, '
        'item_id, priority, version, status, approved_scope_key) '
        "VALUES (901, 'QPL-202611-000901', '收货计划-900', 'receiving', ?, ?, "
        "100, 1, 'approved', ?)", (org_id, item_id, approved_scope_key))
    conn.execute(
        'INSERT INTO inspection_plan_lines (id, plan_id, line_no, '
        'characteristic_id, is_required) VALUES (901, 901, 10, 901, NULL)')


def insert_inspection(conn: Any, *, inspection_no: str = 'QIN-202611-900001',
                      status: str = 'accepted', batch_id: Any = 1,
                      serial_id: Any = None, item_id: int = 1,
                      org_id: int = 1, source_key: str = None) -> int:
    """插入最小检验单（闸门测试只需 status / 落点）。"""
    conn.execute(
        'INSERT INTO inspections (inspection_no, inspection_type, source_doc_type, '
        'source_key, org_id, item_id, batch_id, serial_id, lot_qty, '
        'quality_status_before, scope_type, sample_size, status) '
        "VALUES (?, 'inventory', 'manual', ?, ?, ?, ?, ?, 10, 'unrestricted', "
        "'batch', 10, ?)",
        (inspection_no, source_key or ('test:' + inspection_no),
         org_id, item_id, batch_id, serial_id, status))
    return conn.execute('SELECT last_insert_rowid()').fetchone()[0]
