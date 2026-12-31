# -*- coding: utf-8 -*-
"""v612：客服工作台权限码 + 角色权限集（cs_agent / cs_supervisor / ...）。

依据 docs/specs/spec-commerce-after-sales-customer-service-2026-12-17.md
  §6.1 权限与角色 / §6.2 PII 与导出 / §9 T9

内容:
  ① 播种权限码（cs_workbench / cs_case / cs_after_sale / cs_evidence / cs_compensate / cs_stats）；
  ② 播种 5 个角色权限集（permission_sets）并绑定权限（permission_set_permissions）：
       cs_agent / cs_supervisor / after_sale_specialist / warehouse_receiver / cs_analyst；
  ③ 幂等：已存在权限 / 权限集 / 绑定时跳过；回滚仅清理本迁移播种的运行时权限与权限集。
"""
import sqlite3
import sys
from pathlib import Path

from meta.migrations._migration_schema import (
    has_table as _ms_has_table,
    table_columns as _ms_table_columns,
)

MIGRATION_NAME = 'v612__cs_permissions_and_roles'

TENANT_ID = 1

PERMISSIONS = (
    ('cs_workbench:view', '客服工作台查看', 'cs_workbench', 'view'),
    ('cs_workbench:export', '客服工作台导出', 'cs_workbench', 'export'),
    ('cs_workbench:approve', '客服工作台动作审批', 'cs_workbench', 'approve'),
    ('cs_case:reply', '客服工单回复', 'case', 'reply'),
    ('cs_case:claim', '客服工单认领', 'case', 'claim'),
    ('cs_case:assign', '客服工单分派', 'case', 'assign'),
    ('cs_case:escalate', '客服工单升级', 'case', 'escalate'),
    ('cs_case:resolve', '客服工单解决', 'case', 'resolve'),
    ('cs_case:close', '客服工单关闭', 'case', 'close'),
    ('cs_case:reopen', '客服工单重开', 'case', 'reopen'),
    ('cs_after_sale:submit', '代客申请售后', 'channel_after_sale', 'submit'),
    ('cs_after_sale:review', '平台售后审核', 'channel_after_sale', 'review'),
    ('cs_after_sale:refund_request', '发起退款请求', 'sales_order', 'refund_request'),
    ('cs_after_sale:refund_adjust', '调整退款金额', 'sales_order', 'refund_adjust'),
    ('cs_after_sale:receive', '收货确认/验货', 'channel_after_sale', 'receive'),
    ('cs_after_sale:disposition', '退货处置', 'channel_after_sale', 'disposition'),
    ('cs_evidence:submit', '上传举证/发起协商', 'case_evidence', 'submit'),
    ('cs_compensate', '客服补偿', 'sales_order', 'compensate'),
    ('cs_stats:view', '客服统计查看', 'cs_workbench', 'view_stats'),
    ('pii:view', '查看敏感 PII 明文', 'pii', 'view'),
    ('case_evidence:read', '通用举证-读取', 'case_evidence', 'read'),
    ('case_evidence:create', '通用举证-提交', 'case_evidence', 'create'),
)

ALL_CS_CODES = tuple(item[0] for item in PERMISSIONS)

AGENT_CODES = (
    'cs_workbench:view', 'cs_case:reply', 'cs_case:claim', 'cs_case:resolve',
    'cs_case:close', 'cs_after_sale:submit', 'cs_evidence:submit',
    'case_evidence:read', 'case_evidence:create',
)

ROLE_SETS = (
    ('cs_agent', '客服坐席', '一线客服：查看/回复/认领/关闭/代申售后/举证',
     AGENT_CODES),
    ('cs_supervisor', '客服主管', '客服主管：全部客服与售后权限（调价/手工退款需审批）',
     ALL_CS_CODES),
    ('after_sale_specialist', '售后专员', '平台售后审核/退款申请/处置/举证',
     ('cs_workbench:view', 'cs_after_sale:review',
      'cs_after_sale:refund_request', 'cs_after_sale:disposition',
      'cs_evidence:submit', 'case_evidence:read', 'case_evidence:create')),
    ('warehouse_receiver', '退货收货员', '收货确认/验货与处置',
     ('cs_after_sale:receive', 'cs_after_sale:disposition',
      'case_evidence:read')),
    ('cs_analyst', '客服分析员', '只读查看 + 导出（含审计）',
     ('cs_workbench:view', 'cs_workbench:export', 'cs_stats:view',
      'case_evidence:read')),
)

#: 回滚保留：v604 读模型授权依赖
KEEP_PERMISSIONS = ('cs_workbench:view',)


def _bootstrap() -> None:
    root = Path(__file__).resolve().parents[2]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))


def _has_table(conn: sqlite3.Connection, name: str) -> bool:
    return _ms_has_table(conn, name)


def _columns(conn: sqlite3.Connection, table: str):
    return set(_ms_table_columns(conn, table))


def _seed_permissions(conn: sqlite3.Connection) -> int:
    if not _has_table(conn, 'permissions'):
        return 0
    cols = _columns(conn, 'permissions')
    created = 0
    for code, name, resource_type, action in PERMISSIONS:
        if conn.execute('SELECT 1 FROM permissions WHERE code = ?',
                        (code,)).fetchone():
            continue
        row = {
            'code': code, 'name': name,
            'resource_type': resource_type, 'action': action,
            'description': name,
        }
        keys = [key for key in row if key in cols]
        conn.execute(
            'INSERT INTO permissions (%s) VALUES (%s)'
            % (', '.join(keys), ', '.join('?' for _ in keys)),
            [row[key] for key in keys])
        created += 1
    return created


def _seed_sets(conn: sqlite3.Connection) -> int:
    if not _has_table(conn, 'permission_sets'):
        return 0
    cols = _columns(conn, 'permission_sets')
    created = 0
    for code, name, description, _codes in ROLE_SETS:
        if conn.execute('SELECT 1 FROM permission_sets WHERE code = ?',
                        (code,)).fetchone():
            continue
        row = {
            'code': code, 'name': name, 'description': description,
            'is_active': 1, 'is_system': 0,
            'created_by': 'migration:v605',
        }
        keys = [key for key in row if key in cols]
        conn.execute(
            'INSERT INTO permission_sets (%s) VALUES (%s)'
            % (', '.join(keys), ', '.join('?' for _ in keys)),
            [row[key] for key in keys])
        created += 1
    return created


def _seed_grants(conn: sqlite3.Connection) -> int:
    if not (_has_table(conn, 'permissions')
            and _has_table(conn, 'permission_sets')
            and _has_table(conn, 'permission_set_permissions')):
        return 0
    cols = _columns(conn, 'permission_set_permissions')
    id_col = ('permission_set_id' if 'permission_set_id' in cols
              else 'role_id' if 'role_id' in cols else '')
    if not id_col:
        return 0
    has_code_col = 'permission_code' in cols
    granted = 0
    for code, _name, _description, codes in ROLE_SETS:
        set_row = conn.execute(
            'SELECT id FROM permission_sets WHERE code = ?', (code,)).fetchone()
        if not set_row:
            continue
        set_id = set_row[0]
        for permission_code in codes:
            perm = conn.execute(
                'SELECT id FROM permissions WHERE code = ?',
                (permission_code,)).fetchone()
            if not perm:
                continue
            if conn.execute(
                    'SELECT 1 FROM permission_set_permissions WHERE %s = ? '
                    'AND permission_id = ?' % id_col,
                    (set_id, perm[0])).fetchone():
                continue
            params = [set_id, perm[0]]
            insert_cols = [id_col, 'permission_id']
            if has_code_col:
                insert_cols.insert(1, 'permission_code')
                params.insert(1, permission_code)
            if 'granted' in cols:
                insert_cols.append('granted')
                params.append(1)
            if 'created_at' in cols:
                insert_cols.append('created_at')
                params.append('2026-12-17 00:00:00')
            conn.execute(
                'INSERT INTO permission_set_permissions (%s) VALUES (%s)'
                % (', '.join(insert_cols),
                   ', '.join('?' for _ in insert_cols)),
                params)
            granted += 1
    return granted


def migrate_conn(conn: sqlite3.Connection) -> bool:
    perms = _seed_permissions(conn)
    sets = _seed_sets(conn)
    grants = _seed_grants(conn)
    print('  - [v612] permissions=+%d permission_sets=+%d grants=+%d'
          % (perms, sets, grants))
    return True


def migrate(db_path, skip_backup: bool = False) -> bool:  # noqa: ARG001
    path = Path(db_path)
    if not path.exists():
        print('[v612] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v612] 开始: 客服工作台权限码 + 角色权限集')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v612] 迁移提交完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


upgrade = migrate


def verify_conn(conn: sqlite3.Connection) -> bool:
    problems = []
    if _has_table(conn, 'permissions'):
        for code, _name, _rtype, _action in PERMISSIONS:
            if not conn.execute('SELECT 1 FROM permissions WHERE code = ?',
                                (code,)).fetchone():
                problems.append('缺权限: %s' % code)
    else:
        problems.append('缺 permissions 表')
    if _has_table(conn, 'permission_sets'):
        for code, _name, _desc, _codes in ROLE_SETS:
            if not conn.execute('SELECT 1 FROM permission_sets WHERE code = ?',
                                (code,)).fetchone():
                problems.append('缺权限集: %s' % code)
    else:
        problems.append('缺 permission_sets 表')
    if problems:
        print('[v612 verify] FAIL: ' + '；'.join(problems))
        return False
    print('[v612 verify] OK: %d 权限码 + %d 角色权限集'
          % (len(PERMISSIONS), len(ROLE_SETS)))
    return True


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        return False
    conn = sqlite3.connect(str(path), timeout=10)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback_conn(conn) -> bool:
    try:
        conn.execute('BEGIN IMMEDIATE')
        if _has_table(conn, 'permission_sets') and _has_table(
                conn, 'permission_set_permissions'):
            cols = _columns(conn, 'permission_set_permissions')
            id_col = ('permission_set_id' if 'permission_set_id' in cols
                      else 'role_id' if 'role_id' in cols else '')
            if id_col:
                for code, _name, _desc, _codes in ROLE_SETS:
                    row = conn.execute(
                        'SELECT id FROM permission_sets WHERE code = ?',
                        (code,)).fetchone()
                    if row:
                        conn.execute(
                            'DELETE FROM permission_set_permissions '
                            'WHERE %s = ?' % id_col, (row[0],))
            conn.execute(
                'DELETE FROM permission_sets WHERE code IN (%s)'
                % ', '.join('?' for _ in ROLE_SETS),
                [item[0] for item in ROLE_SETS])
        if _has_table(conn, 'permissions'):
            removable = [code for code, _a, _b, _c in PERMISSIONS
                         if code not in KEEP_PERMISSIONS]
            conn.execute(
                'DELETE FROM permissions WHERE code IN (%s)'
                % ', '.join('?' for _ in removable), removable)
        conn.commit()
        print('[v612 rollback] 已回滚客服权限码 / 角色权限集 / 绑定')
        return True
    except Exception:
        conn.rollback()
        raise


def rollback(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v612 rollback] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        return rollback_conn(conn)
    finally:
        conn.close()


def migrate_pg(data_source):
    from meta.migrations._pg_migration_shim import run_pg_migration_conn
    return run_pg_migration_conn(data_source, migrate_conn)
