# -*- coding: utf-8 -*-
"""v504 —— 自动菜单重复入口回收（第二批：平台 / 组织 / 采购 / 返利域）。

背景同 v503：MenuAutoGenerator 只插不改、init_menu_permissions 步骤 7.5 只清
auto_generated=0 的 stale 行，因此 BO 后来补上手工菜单后，早期自动生成的
`<bo>-list` 仍活跃，侧边栏出现两条入口（/x 与 /xs，或 /x 与 /x-management）。

与 v503 的差别:
  v503 只处理「BO 声明了 ui_view_config.skip_auto_menu」的重复；
  本批 24 条的 BO 未声明该开关，但仍与手工入口重复，属同一种漂移。

判定: 每条都要求收纳入口自身活跃且祖先链活跃（已逐个核对），否则跳过不回收。

不做: 不物理删除（is_active=0，可 downgrade）；不改 BO yaml。
幂等: 按 menu_code 置 is_active，重复执行终态一致。
"""
import sqlite3

MIGRATION_NAME = 'v504__auto_menu_duplicate_cleanup_p2'

MENUS_TABLE = 'menus'
MENU_PERMISSIONS_TABLE = 'menu_permissions'

#: (待回收的自动菜单, 收纳入口)
RETIREMENTS = (
    # 财务与资源主数据
    ('payment_term-list', 'payment-term-management'),
    ('calendar_day-list', 'calendar-list'),
    # 物料与 BOM
    ('product-list', 'product-management'),
    ('uom_group-list', 'uom-list'),
    # 组织与权限
    ('org-list', 'org-management'),
    ('permission_set-list', 'permission-set-management'),
    ('user-list', 'user-management'),
    # 平台与集成
    ('audit_log-list', 'audit-log'),
    ('enum_type-list', 'business-config'),
    ('control_parameter_def-list', 'control-parameter-management'),
    ('automation_task-list', 'automation-task'),
    # 战略合同
    ('contract-list', 'strategic-contracts'),
    ('contract_clause-list', 'contract-clauses'),
    ('contract_obligation-list', 'contract-obligations'),
    ('contract_revision-list', 'contract-revisions'),
    ('contract_template-list', 'contract-templates'),
    # 采购
    ('sourcing_rule-list', 'sourcing-rule-management'),
    # 返利
    ('rebate_accrual-list', 'rebate-accruals'),
    ('rebate_contract-list', 'rebate-contracts'),
    ('rebate_settlement_calendar-list', 'rebate-calendars'),
    ('rebate_settlement_run-list', 'rebate-settlement-runs'),
    ('rebate_volume_snapshot-list', 'rebate-volume-report'),
    ('rebate_settlement-list', 'rebate-settlements'),
    # 生产执行
    ('device_signal_mapping-list', 'device-signal-mapping'),
)


def _has_table(conn, name):
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", [name]).fetchone())


def _active(conn, code):
    row = conn.execute('SELECT is_active FROM menus WHERE menu_code=?',
                       (code,)).fetchone()
    return None if row is None else row[0]


def _reachable(conn, code):
    """自身活跃且祖先链全部活跃（避免收纳入口在已下线容器里）。"""
    seen = 0
    while code and seen < 6:
        row = conn.execute('SELECT parent_menu, is_active FROM menus WHERE menu_code=?',
                            (code,)).fetchone()
        if not row or row[1] != 1:
            return False
        code, seen = row[0], seen + 1
    return True


def migrate_conn(conn):
    try:
        print('[v504] 开始: 回收第二批重复自动菜单')
        if not _has_table(conn, MENUS_TABLE):
            print('[v504] [SKIP] menus 表不存在')
            return True

        retired, skipped = [], []
        for old_code, keeper in RETIREMENTS:
            if not _reachable(conn, keeper):
                skipped.append((old_code, keeper))
                continue
            if _active(conn, old_code) != 1:
                continue
            conn.execute('UPDATE menus SET is_active=0 WHERE menu_code=?', (old_code,))
            if _has_table(conn, MENU_PERMISSIONS_TABLE):
                conn.execute(
                    'UPDATE menu_permissions SET is_active=0 WHERE menu_code=?',
                    (old_code,))
            retired.append(old_code)

        conn.commit()
        print('[v504] 完成: 回收 %d 条 %s' % (len(retired), ', '.join(retired)))
        if skipped:
            print('[v504] [SKIP] 收纳入口不可达，保留 %s'
                  % ', '.join('%s(%s)' % item for item in skipped))
        return True
    except Exception:
        conn.rollback()
        raise


def migrate(db_path, skip_backup=False):
    # skip_backup: MigrationRunner 已统一备份
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        return migrate_conn(conn)
    finally:
        conn.close()


def verify_conn(conn):
    if not _has_table(conn, MENUS_TABLE):
        print('[v504 verify] [SKIP] menus 表不存在')
        return True
    bad = []
    for old_code, keeper in RETIREMENTS:
        if not _reachable(conn, keeper):
            continue
        if _active(conn, old_code) == 1:
            bad.append(old_code)
        if _has_table(conn, MENU_PERMISSIONS_TABLE):
            row = conn.execute(
                'SELECT is_active FROM menu_permissions WHERE menu_code=?',
                (old_code,)).fetchone()
            if row and row[0] != 0:
                bad.append(old_code + '(perm)')
    if bad:
        print('[v504 verify] FAIL: 仍活跃 %s' % ', '.join(bad))
        return False
    print('[v504 verify] OK: 第二批重复入口均已回收')
    return True


def verify(db_path):
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def downgrade_conn(conn):
    try:
        print('[v504] 回滚: 恢复被回收的自动菜单')
        for old_code, _keeper in RETIREMENTS:
            conn.execute('UPDATE menus SET is_active=1 WHERE menu_code=?', (old_code,))
            if _has_table(conn, MENU_PERMISSIONS_TABLE):
                conn.execute(
                    'UPDATE menu_permissions SET is_active=1 WHERE menu_code=?',
                    (old_code,))
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise


def downgrade(db_path):
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        return downgrade_conn(conn)
    finally:
        conn.close()


upgrade = migrate