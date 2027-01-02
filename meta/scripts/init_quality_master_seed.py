# -*- coding: utf-8 -*-
"""S17 · 质量检验主数据基线种子（P0 · T-Q2）。

依据: docs/specs/spec-quality-master-data-2026-12-20.md §4.3（D-Q05a/D-Q06a~d/D-Q07a）

口径:
  · 业务编码统一 ``SCN-`` 前缀；幂等（自然键先查后插），第二次运行
    输出 ``idempotent=True``、``created=0``；
  · 仅种：1 个供应商地点 + 4 个检验项（numeric/text/boolean/date）
    + 2 个已批准检验计划（物料级 / 类别+供应商地点级）+ 1 个既有
    ``SCN-`` 实物物料的 ``inspection_required=1``；
  · 不新建/不修改物料、供应商、物料组、单位、组织；不改 ``batch_tracked`` /
    ``serial_tracked``；不写系统/审计列与计划派生列（``approved_scope_key`` /
    ``approved_at`` / ``approved_by`` / ``version`` 仅由
    ``QualityInspectionService.approve_plan`` 写入）；
  · 默认拒绝对主库 ``meta/architecture.db`` 执行，需 ``--allow-main``。

用法:
    python -m meta.scripts.init_quality_master_seed --db-path <db> [options]
    --verify / --cleanup / --reset / --allow-main
    --item-code / --item-group-code / --supplier-party-id / --org-id
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

SITE_CODE = 'SCN-QC-SUP-SITE-001'
PLAN_A_NAME = 'SCN-QC-PLAN-ITEM'
PLAN_B_NAME = 'SCN-QC-PLAN-CAT-SITE'
PLAN_NAME_PREFIX = 'SCN-QC-PLAN-'
CHAR_CODE_PREFIX = 'SCN-QC-CHAR-'
DEFAULT_ITEM_GROUP_CODE = 'FEIG1'
PLAN_NO_PATTERN = re.compile(r'^QPL-\d{6}-\d{6}$')
DEFAULT_DB_REL = Path('meta') / 'architecture.db'

CHARACTERISTIC_SPECS: Tuple[Dict[str, Any], ...] = (
    {
        'code': 'SCN-QC-CHAR-DIM', 'name': 'SCN 尺寸',
        'data_type': 'numeric', 'target_value': '100',
        'lower_limit': 98, 'upper_limit': 102, 'precision': 2,
        'is_required': 1, 'severity': 'major', 'status': 'active',
        'description': 'S17 尺寸检验项（numeric）',
    },
    {
        'code': 'SCN-QC-CHAR-PACK', 'name': 'SCN 包装',
        'data_type': 'text', 'target_value': '完好',
        'lower_limit': None, 'upper_limit': None, 'precision': None,
        'is_required': 1, 'severity': 'minor', 'status': 'active',
        'description': 'S17 包装检验项（text）',
    },
    {
        'code': 'SCN-QC-CHAR-SEAL', 'name': 'SCN 密封',
        'data_type': 'boolean', 'target_value': 'true',
        'lower_limit': None, 'upper_limit': None, 'precision': None,
        'is_required': 1, 'severity': 'critical', 'status': 'active',
        'description': 'S17 密封检验项（boolean）',
    },
    {
        'code': 'SCN-QC-CHAR-DATE', 'name': 'SCN 日期',
        'data_type': 'date', 'target_value': '2026-01-01',
        'lower_limit': None, 'upper_limit': None, 'precision': None,
        'is_required': 1, 'severity': 'minor', 'status': 'active',
        'description': 'S17 日期检验项（date）',
    },
)

REQUIRED_TABLES = (
    'orgs', 'uoms', 'items', 'item_groups', 'locations', 'parties',
    'party_relations', 'inspection_characteristics', 'inspection_plans',
    'inspection_plan_lines', 'inspections', 'inspection_lines',
)

#: 直写对象 → 已注册守卫（质量对象守卫已在 YAML guards 声明：T-Q5a/T-Q5c）
OBJECT_GUARDS: Dict[str, Tuple[str, ...]] = {
    'location': (
        'location_class_requires_bin', 'warehouse_role_requires_warehouse',
        'mixed_org_class_requires_null_location_org',
        'location_geo_consistency', 'location_object_level_derived',
        'location_serials_allowed_type_valid',
    ),
    'inspection_characteristic': ('inspection_characteristic_spec_valid',),
    'inspection_plan': ('inspection_plan_scope_valid',),
    'inspection_plan_line': ('inspection_plan_line_parent_draft',),
}


class SeedError(RuntimeError):
    """种子前置缺失或校验失败。"""


class _ConnGuardDS:
    """同事务守卫用 data_source 适配器（直连当前 connection，不另开连接）。"""

    dialect = 'sqlite'

    def __init__(self, conn):
        self._conn = conn

    def execute(self, sql, params=()):
        return self._conn.execute(sql, tuple(params or ()))

    def query(self, sql, params=()):
        cursor = self._conn.execute(sql, tuple(params or ()))
        names = [item[0] for item in (cursor.description or [])]
        return [dict(zip(names, row)) for row in cursor.fetchall()]


# ---------------------------------------------------------------- 基础工具
def ensure_schemas_registered() -> None:
    try:
        from meta.core import table_name_validator
        from meta.core.yaml_loader import get_yaml_schema_dir, register_from_directory
        register_from_directory(get_yaml_schema_dir())
        table_name_validator.invalidate_cache()
    except Exception:  # noqa: BLE001 - 精简环境无 schema 注册表时不影响直写
        pass


def ensure_guards_registered() -> None:
    from meta.core import guard_registry  # noqa: F401


def _one(conn, sql: str, params: Tuple = ()):
    row = conn.execute(sql, params).fetchone()
    return row


def _row_dict(conn, sql: str, params: Tuple = ()) -> Optional[Dict[str, Any]]:
    cursor = conn.execute(sql, params)
    row = cursor.fetchone()
    if row is None:
        return None
    columns = [item[0] for item in cursor.description]
    return dict(zip(columns, row))


def _table_exists(conn, table: str) -> bool:
    return _one(conn,
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                (table,)) is not None


def _next_plan_no(conn, business_date: str) -> str:
    from meta.services.quality_inspection_service import QualityInspectionService
    return QualityInspectionService._next_no(
        conn, 'inspection_plans', 'plan_no', 'QPL', business_date)


def _today() -> str:
    from datetime import date
    return date.today().strftime('%Y-%m-%d')


def _actor_resolution(conn, *, item_code=None, item_group_code=DEFAULT_ITEM_GROUP_CODE,
                      supplier_party_id=None, org_id=None) -> Dict[str, Any]:
    """解析既有主数据依赖；缺失即明确报错，不静默新建。"""
    if item_code:
        item = _row_dict(
            conn,
            "SELECT id, code, base_uom, item_group_id FROM items "
            "WHERE code=? AND item_type='goods'", (item_code,))
    else:
        item = _row_dict(
            conn,
            "SELECT id, code, base_uom, item_group_id FROM items "
            "WHERE code LIKE 'SCN-%' AND item_type='goods' "
            "ORDER BY code LIMIT 1")
    if not item:
        raise SeedError(
            '缺少依赖：未找到 SCN- 前缀实物物料（items.code LIKE SCN-%, '
            'item_type=goods），请先运行前置物料种子或使用 --item-code 指定')

    group = _row_dict(
        conn, 'SELECT id, code FROM item_groups WHERE code=?',
        (item_group_code,))
    if not group:
        raise SeedError(
            '缺少依赖：未找到物料组 %s（item_groups），请先运行前置主数据种子'
            '或使用 --item-group-code 指定' % item_group_code)

    if supplier_party_id not in (None, ''):
        party = _row_dict(conn, 'SELECT id FROM parties WHERE id=?',
                          (int(supplier_party_id),))
        if not party:
            raise SeedError('缺少依赖：指定的供应商伙伴 id=%s 不存在（parties）'
                            % supplier_party_id)
        supplier_id = int(supplier_party_id)
    else:
        row = _one(
            conn,
            'SELECT pr.party1_id FROM party_relations pr '
            'JOIN parties p ON p.id = pr.party1_id '
            "WHERE pr.role='vendor' ORDER BY pr.party1_id LIMIT 1")
        if not row:
            raise SeedError(
                '缺少依赖：未找到 vendor 伙伴（party_relations.role=vendor 且 '
                'parties 存在），请先运行前置往来主数据种子或使用 '
                '--supplier-party-id 指定')
        supplier_id = int(row[0])

    if org_id not in (None, ''):
        org = _one(conn, 'SELECT id FROM orgs WHERE id=?', (int(org_id),))
        if not org:
            raise SeedError('缺少依赖：指定的组织 id=%s 不存在（orgs）' % org_id)
        resolved_org = int(org_id)
    else:
        row = _one(conn,
                   'SELECT org_id FROM locations WHERE org_id IS NOT NULL '
                   'ORDER BY id LIMIT 1')
        if not row:
            row = _one(conn,
                       "SELECT id FROM orgs WHERE status='active' "
                       "ORDER BY id LIMIT 1")
            if not row:
                row = _one(conn, 'SELECT id FROM orgs ORDER BY id LIMIT 1')
        if not row:
            raise SeedError('缺少依赖：orgs 为空，无法确定计划 org_id（可用 --org-id）')
        resolved_org = int(row[0])

    uom_id = None
    if item.get('base_uom') not in (None, ''):
        row = _one(conn, 'SELECT id FROM uoms WHERE id=?', (int(item['base_uom']),))
        if row:
            uom_id = int(row[0])
    if uom_id is None:
        row = _one(conn, "SELECT id FROM uoms WHERE code='FEA' ORDER BY id LIMIT 1")
        if not row:
            row = _one(conn, 'SELECT id FROM uoms ORDER BY id LIMIT 1')
        if row:
            uom_id = int(row[0])
    if uom_id is None:
        raise SeedError('缺少依赖：uoms 为空，numeric 检验项需要 uom_id')

    return {
        'item_id': int(item['id']), 'item_code': item['code'],
        'item_group_id': int(group['id']),
        'supplier_id': supplier_id, 'org_id': resolved_org, 'uom_id': uom_id,
    }


def _check_guards(ds, object_id: str, action: str, params: Dict[str, Any],
                  old_data: Optional[Dict[str, Any]] = None,
                  row_id: Any = None) -> None:
    from meta.core.guard_registry import GUARDS, GuardContext
    for name in OBJECT_GUARDS.get(object_id, ()):
        func = GUARDS.get(name)
        if func is None:
            raise SeedError('守卫未注册: %s (%s)' % (name, object_id))
        ctx = GuardContext(
            object_id=object_id, action=action, params=dict(params or {}),
            old_data=dict(old_data or {}), data_source=ds, row_id=row_id)
        result = func(ctx)
        if not result.ok:
            raise SeedError('%s 守卫 %s 拒绝：%s（字段 %s）' % (
                object_id, name, result.message, result.field_name or '-'))


def _seed_characteristics(conn, ds, uom_id: int, stats: Dict[str, Any],
                          ids: Dict[str, Any]) -> Dict[str, int]:
    result = {}
    for spec in CHARACTERISTIC_SPECS:
        resolved_uom = uom_id if spec['data_type'] == 'numeric' else None
        _check_guards(ds, 'inspection_characteristic', 'crud_create', {
            'code': spec['code'], 'name': spec['name'],
            'data_type': spec['data_type'], 'uom_id': resolved_uom,
            'target_value': spec['target_value'],
            'lower_limit': spec['lower_limit'],
            'upper_limit': spec['upper_limit'],
            'precision': spec['precision'],
        })
        row = _one(conn,
                   'SELECT id FROM inspection_characteristics WHERE code=?',
                   (spec['code'],))
        if row:
            result[spec['code']] = int(row[0])
            stats['skipped'] += 1
            continue
        cursor = conn.execute(
            'INSERT INTO inspection_characteristics '
            '(code, name, data_type, uom_id, target_value, lower_limit, '
            'upper_limit, precision, is_required, severity, status, description) '
            'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            (spec['code'], spec['name'], spec['data_type'],
             uom_id if spec['data_type'] == 'numeric' else None,
             spec['target_value'], spec['lower_limit'], spec['upper_limit'],
             spec['precision'], spec['is_required'], spec['severity'],
             spec['status'], spec['description']))
        result[spec['code']] = int(cursor.lastrowid)
        stats['created'] += 1
    ids['characteristics'] = result
    return result


def _seed_plans(conn, ds, actors: Dict[str, Any], char_ids: Dict[str, int],
                site_id: int, stats: Dict[str, Any],
                ids: Dict[str, Any]) -> Dict[str, int]:
    from meta.services.quality_inspection_service import QualityInspectionService
    plans = (
        {
            'name': PLAN_A_NAME,
            'item_id': actors['item_id'],
            'item_category_id': None,
            'supplier_id': None,
            'supplier_site_id': None,
            'priority': 100,
            'lines': (
                ('SCN-QC-CHAR-DIM', 99, 101),
                ('SCN-QC-CHAR-PACK', None, None),
                ('SCN-QC-CHAR-SEAL', None, None),
            ),
        },
        {
            'name': PLAN_B_NAME,
            'item_id': None,
            'item_category_id': actors['item_group_id'],
            'supplier_id': actors['supplier_id'],
            'supplier_site_id': site_id,
            'priority': 200,
            'lines': (
                ('SCN-QC-CHAR-DIM', None, None),
                ('SCN-QC-CHAR-DATE', None, None),
            ),
        },
    )
    service = QualityInspectionService(conn)
    plan_ids: Dict[str, int] = {}
    for plan in plans:
        existing = _row_dict(
            conn, 'SELECT id, status FROM inspection_plans WHERE name=? '
            'ORDER BY id LIMIT 1', (plan['name'],))
        if existing:
            plan_id = int(existing['id'])
            plan_ids[plan['name']] = plan_id
            if str(existing['status']) == 'draft':
                service.approve_plan(plan_id)
                stats['created'] += 1
            else:
                stats['skipped'] += 1
            continue

        plan_no = _next_plan_no(conn, _today())
        _check_guards(ds, 'inspection_plan', 'crud_create', {
            'plan_no': plan_no, 'name': plan['name'],
            'inspection_type': 'receiving', 'org_id': actors['org_id'],
            'item_id': plan['item_id'],
            'item_category_id': plan['item_category_id'],
            'supplier_id': plan['supplier_id'],
            'supplier_site_id': plan['supplier_site_id'],
            'priority': plan['priority'], 'status': 'draft',
        })
        cursor = conn.execute(
            'INSERT INTO inspection_plans '
            '(plan_no, name, inspection_type, org_id, item_id, item_category_id, '
            'supplier_id, supplier_site_id, priority, version, status) '
            "VALUES (?, ?, 'receiving', ?, ?, ?, ?, ?, ?, 1, 'draft')",
            (plan_no, plan['name'], actors['org_id'], plan['item_id'],
             plan['item_category_id'], plan['supplier_id'],
             plan['supplier_site_id'], plan['priority']))
        plan_id = int(cursor.lastrowid)
        for line_index, (char_code, lower, upper) in enumerate(plan['lines'], start=1):
            _check_guards(ds, 'inspection_plan_line', 'crud_create', {
                'plan_id': plan_id, 'line_no': line_index * 10,
                'characteristic_id': char_ids[char_code],
                'target_value': None, 'lower_limit': lower, 'upper_limit': upper,
            })
            conn.execute(
                'INSERT INTO inspection_plan_lines '
                '(plan_id, line_no, characteristic_id, target_value, '
                'lower_limit, upper_limit, uom_id, is_required, note) '
                'VALUES (?, ?, ?, NULL, ?, ?, NULL, NULL, NULL)',
                (plan_id, line_index * 10, char_ids[char_code], lower, upper))
        service.approve_plan(plan_id)
        plan_ids[plan['name']] = plan_id
        stats['created'] += 1
    ids['plans'] = plan_ids
    return plan_ids


def seed_quality_master_data(
    db_path=None,
    *,
    item_code: Optional[str] = None,
    item_group_code: str = DEFAULT_ITEM_GROUP_CODE,
    supplier_party_id: Optional[int] = None,
    org_id: Optional[int] = None,
    conn=None,
) -> Dict[str, Any]:
    """幂等写入 S17 质量主数据；返回 {idempotent, created, skipped, errors, ids}。

    conn 传入时复用调用方连接（SQLite / PG compat 通用），负责提交/回滚但不关闭。
    """
    ensure_schemas_registered()
    ensure_guards_registered()
    if conn is None:
        conn = sqlite3.connect(str(db_path), timeout=30)
        own_conn = True
    else:
        own_conn = False
    try:
        missing = [table for table in dict.fromkeys(REQUIRED_TABLES)
                   if not _table_exists(conn, table)]
        if missing:
            raise SeedError('缺少前置表：%s' % ', '.join(missing))

        stats: Dict[str, Any] = {'created': 0, 'skipped': 0, 'errors': 0}
        ids: Dict[str, Any] = {}
        actors = _actor_resolution(
            conn, item_code=item_code, item_group_code=item_group_code,
            supplier_party_id=supplier_party_id, org_id=org_id)
        ids['actors'] = actors

        ds = _ConnGuardDS(conn)

        # 1. 供应商地点
        site = _row_dict(conn, 'SELECT * FROM locations WHERE code=?', (SITE_CODE,))
        if site:
            site_id = int(site['id'])
            stats['skipped'] += 1
        else:
            location_data = {
                'code': SITE_CODE,
                'name': 'SCN 演示供应商地点 001',
                'location_type': 'supplier_site',
                'stocking_type': 'standard',
                'object_level': 0,
                'is_virtual': 0,
                'serials_allowed': 0,
                'party_id': actors['supplier_id'],
                'status': 'active',
                'description': 'S17 质量检验供应商地点',
            }
            _check_guards(ds, 'location', 'crud_create', location_data)
            cursor = conn.execute(
                'INSERT INTO locations (code, name, location_type, stocking_type, '
                'object_level, is_virtual, serials_allowed, party_id, status, '
                "description) VALUES (?, ?, 'supplier_site', 'standard', 0, 0, 0, "
                "?, 'active', ?)",
                (SITE_CODE, location_data['name'], actors['supplier_id'],
                 location_data['description']))
            site_id = int(cursor.lastrowid)
            stats['created'] += 1
        ids['site_id'] = site_id

        # 2. 检验项 ×4
        char_ids = _seed_characteristics(conn, ds, actors['uom_id'], stats, ids)

        # 3. 计划 ×2（draft → approve_plan）
        _seed_plans(conn, ds, actors, char_ids, site_id, stats, ids)

        # 4. 既有 SCN 实物物料检验开关
        row = _one(conn, 'SELECT inspection_required FROM items WHERE id=?',
                   (actors['item_id'],))
        if row and int(row[0] or 0) == 1:
            stats['skipped'] += 1
        else:
            conn.execute(
                'UPDATE items SET inspection_required=1 WHERE id=?',
                (actors['item_id'],))
            stats['created'] += 1

        conn.commit()
        return {
            'idempotent': stats['created'] == 0 and stats['errors'] == 0,
            'created': stats['created'],
            'skipped': stats['skipped'],
            'errors': stats['errors'],
            'ids': ids,
        }
    except Exception:
        conn.rollback()
        raise
    finally:
        if own_conn:
            conn.close()


def cleanup_quality_master_data(
    db_path=None,
    *,
    item_code: Optional[str] = None,
    item_group_code: str = DEFAULT_ITEM_GROUP_CODE,
    supplier_party_id: Optional[int] = None,
    org_id: Optional[int] = None,
    conn=None,
) -> Dict[str, int]:
    """按 FK 逆序仅删除 SCN 关联对象，并复位演示物料检验开关。"""
    if conn is None:
        conn = sqlite3.connect(str(db_path), timeout=30)
        own_conn = True
    else:
        own_conn = False
    deleted: Dict[str, int] = {}
    try:
        cursor = conn.execute(
            'DELETE FROM inspection_plan_lines WHERE plan_id IN '
            '(SELECT id FROM inspection_plans WHERE name LIKE ?)',
            (PLAN_NAME_PREFIX + '%',))
        deleted['inspection_plan_lines'] = cursor.rowcount or 0
        cursor = conn.execute(
            'DELETE FROM inspection_plans WHERE name LIKE ?',
            (PLAN_NAME_PREFIX + '%',))
        deleted['inspection_plans'] = cursor.rowcount or 0
        cursor = conn.execute(
            'DELETE FROM inspection_characteristics WHERE code LIKE ?',
            (CHAR_CODE_PREFIX + '%',))
        deleted['inspection_characteristics'] = cursor.rowcount or 0
        cursor = conn.execute(
            'DELETE FROM locations WHERE code=?', (SITE_CODE,))
        deleted['locations'] = cursor.rowcount or 0

        reset_items = 0
        try:
            actors = _actor_resolution(
                conn, item_code=item_code, item_group_code=item_group_code,
                supplier_party_id=supplier_party_id, org_id=org_id)
        except SeedError:
            actors = None
        if actors:
            cursor = conn.execute(
                'UPDATE items SET inspection_required=0 '
                'WHERE id=? AND inspection_required', (actors['item_id'],))
            reset_items = cursor.rowcount or 0
        deleted['items_inspection_required_reset'] = reset_items
        conn.commit()
        return deleted
    except Exception:
        conn.rollback()
        raise
    finally:
        if own_conn:
            conn.close()


def verify_quality_master_data(
    db_path=None,
    *,
    item_code: Optional[str] = None,
    item_group_code: str = DEFAULT_ITEM_GROUP_CODE,
    supplier_party_id: Optional[int] = None,
    org_id: Optional[int] = None,
    conn=None,
) -> bool:
    """逐对象断言存在/字段/行数/批准状态，输出 PASS/FAIL。"""
    if conn is None:
        conn = sqlite3.connect(str(db_path))
        own_conn = True
    else:
        own_conn = False
    checks: List[Tuple[str, bool]] = []
    try:
        actors = _actor_resolution(
            conn, item_code=item_code, item_group_code=item_group_code,
            supplier_party_id=supplier_party_id, org_id=org_id)
        site = _row_dict(conn, 'SELECT * FROM locations WHERE code=?', (SITE_CODE,))
        checks.append((
            '供应商地点 %s（supplier_site + vendor 伙伴）' % SITE_CODE,
            bool(site) and site.get('location_type') == 'supplier_site'
            and int(site.get('party_id') or 0) == actors['supplier_id']))

        chars = {}
        for spec in CHARACTERISTIC_SPECS:
            row = _row_dict(
                conn, 'SELECT * FROM inspection_characteristics WHERE code=?',
                (spec['code'],))
            chars[spec['code']] = row
            ok = (bool(row)
                  and row.get('data_type') == spec['data_type']
                  and row.get('status') == 'active'
                  and str(row.get('target_value')) == str(spec['target_value']))
            if spec['data_type'] == 'numeric':
                ok = ok and bool(row.get('uom_id'))
                ok = ok and float(row.get('lower_limit')) == float(spec['lower_limit'])
                ok = ok and float(row.get('upper_limit')) == float(spec['upper_limit'])
            checks.append(('检验项 %s（%s/active）' % (spec['code'], spec['data_type']), ok))

        expected_plans = (
            (PLAN_A_NAME, 3, (('SCN-QC-CHAR-DIM', 99, 101),
                              ('SCN-QC-CHAR-PACK', None, None),
                              ('SCN-QC-CHAR-SEAL', None, None))),
            (PLAN_B_NAME, 2, (('SCN-QC-CHAR-DIM', None, None),
                              ('SCN-QC-CHAR-DATE', None, None))),
        )
        for name, line_count, expected_lines in expected_plans:
            plan = _row_dict(
                conn, 'SELECT * FROM inspection_plans WHERE name=? '
                'ORDER BY id LIMIT 1', (name,))
            ok = bool(plan)
            if ok:
                ok = ok and str(plan.get('status')) == 'approved'
                ok = ok and bool(PLAN_NO_PATTERN.match(str(plan.get('plan_no') or '')))
                ok = ok and bool(plan.get('approved_scope_key'))
                ok = ok and bool(plan.get('approved_at'))
                ok = ok and int(plan.get('version') or 0) >= 1
            if ok:
                line_cursor = conn.execute(
                    'SELECT l.*, c.code AS char_code, c.status AS char_status '
                    'FROM inspection_plan_lines l '
                    'LEFT JOIN inspection_characteristics c '
                    'ON c.id = l.characteristic_id WHERE l.plan_id=? '
                    'ORDER BY l.line_no', (int(plan['id']),))
                columns = [item[0] for item in line_cursor.description]
                lines = [dict(zip(columns, row)) for row in line_cursor.fetchall()]
                ok = ok and len(lines) == line_count
                if ok:
                    for index, (char_code, lower, upper) in enumerate(expected_lines):
                        line = lines[index]
                        if line.get('char_code') != char_code:
                            ok = False
                        if line.get('char_status') != 'active':
                            ok = False
                        if lower is not None and float(line.get('lower_limit')) != float(lower):
                            ok = False
                        if upper is not None and float(line.get('upper_limit')) != float(upper):
                            ok = False
            checks.append(('检验计划 %s（approved/%d 行/plan_no 正则）'
                           % (name, line_count), ok))

        item = _row_dict(conn,
                         'SELECT inspection_required FROM items WHERE id=?',
                         (actors['item_id'],))
        checks.append(('物料 %s inspection_required=1'
                       % actors['item_code'],
                       bool(item) and int(item.get('inspection_required') or 0) == 1))
    finally:
        if own_conn:
            conn.close()

    ok = True
    for label, passed in checks:
        print('[verify] {0} {1}'.format('PASS' if passed else 'FAIL', label))
        ok = ok and passed
    print('[verify] checks={0}'.format(len(checks)))
    return ok


def reset_quality_master_data(db_path=None, *, conn=None, **kwargs) -> Dict[str, Any]:
    cleanup_quality_master_data(db_path, conn=conn, **kwargs)
    return seed_quality_master_data(db_path, conn=conn, **kwargs)


def _is_main_db(db_path: str) -> bool:
    main_path = (PROJECT_ROOT / DEFAULT_DB_REL).resolve()
    try:
        return Path(db_path).resolve() == main_path
    except OSError:
        return False


def _main(argv: List[str], *, conn=None) -> int:
    parser = argparse.ArgumentParser(description='S17 质量检验主数据基线种子')
    parser.add_argument('--db-path', default=str(PROJECT_ROOT / DEFAULT_DB_REL))
    parser.add_argument('--verify', action='store_true')
    parser.add_argument('--cleanup', action='store_true')
    parser.add_argument('--reset', action='store_true')
    parser.add_argument('--allow-main', action='store_true')
    parser.add_argument('--item-code')
    parser.add_argument('--item-group-code', default=DEFAULT_ITEM_GROUP_CODE)
    parser.add_argument('--supplier-party-id', type=int)
    parser.add_argument('--org-id', type=int)
    args = parser.parse_args(argv[1:])
    kwargs = {
        'item_code': args.item_code,
        'item_group_code': args.item_group_code,
        'supplier_party_id': args.supplier_party_id,
        'org_id': args.org_id,
        'conn': conn,
    }
    is_write = not args.verify
    if is_write and _is_main_db(args.db_path) and not args.allow_main:
        print('[refuse] 拒绝对主库执行（%s）：请显式加 --allow-main 确认'
              % args.db_path)
        return 2
    try:
        if args.verify:
            return 0 if verify_quality_master_data(args.db_path, **kwargs) else 1
        if args.cleanup and not args.reset:
            print('[cleanup]', json.dumps(
                cleanup_quality_master_data(args.db_path, **kwargs),
                ensure_ascii=False, sort_keys=True))
            return 0
        if args.reset:
            result = reset_quality_master_data(args.db_path, **kwargs)
        else:
            result = seed_quality_master_data(args.db_path, **kwargs)
        print('[seed] idempotent={0} created={1} skipped={2} errors={3}'.format(
            result['idempotent'], result['created'], result['skipped'],
            result['errors']))
        print('[seed] ids=', json.dumps(result['ids'], ensure_ascii=False,
                                        sort_keys=True, default=str))
        return 0 if result['errors'] == 0 else 1
    except SeedError as error:
        print('[error] %s' % error)
        return 1


if __name__ == '__main__':
    raise SystemExit(_main(sys.argv))
