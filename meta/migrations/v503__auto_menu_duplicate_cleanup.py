# -*- coding: utf-8 -*-
"""v503 —— 自动菜单重复入口回收（同 BO 的手工入口已存在）。

背景:
  MenuAutoGenerator 的 INSERT OR IGNORE 只插不改，init_menu_permissions 的
  步骤 7.5 又只清理 auto_generated=0 的 stale 行 —— 于是 BO 后来补了手工菜单
  （或从一开始就声明了 ui_view_config.skip_auto_menu）时，早期自动生成的
  `<bo>-list` 仍活跃，与新入口并列显示，形成重复入口（路径 /x 与 /xs 两份）。

判定:
  仅回收「同 BO 已有活跃手工入口」的自动菜单（32 条）。每条都要求收纳入口
  处于 is_active=1，否则跳过 —— 回收唯一入口会让功能不可达。

不做:
  · 不动「同 BO 无其它活跃入口」的 88 条自动菜单：它们是该 BO 的唯一界面，
    下线即不可达，须先由产品确认「保留界面（改 yaml）还是下线（改导航）」
  · 不物理删除：保留行、is_active=0，可 downgrade 复原

幂等: 按 menu_code 置 is_active，重复执行终态一致。
"""
import sqlite3

MIGRATION_NAME = 'v503__auto_menu_duplicate_cleanup'

MENUS_TABLE = 'menus'
MENU_PERMISSIONS_TABLE = 'menu_permissions'

#: (待回收的自动菜单, 收纳入口)。收纳入口必须活跃，否则不回收。
RETIREMENTS = (
    ('calendar_shift-list', 'calendar-shift-list'),
    ('incoterm-list', 'incoterm-management'),
    ('resource_assignment-list', 'resource-assignment-list'),
    ('resource_availability-list', 'resource-availability-list'),
    ('resource_capability-list', 'resource-capability-list'),
    ('resource_capacity-list', 'resource-capacity-list'),
    ('resource_group-list', 'resource-group-list'),
    ('resource_group_member-list', 'resource-group-member-list'),
    ('resource_rate-list', 'resource-rate-list'),
    ('resource_territory_assignment-list', 'resource-territory-assignment-list'),
    ('tax_classification-list', 'tax-classification-management'),
    ('tax_code-list', 'tax-management'),
    ('inventory_balance-list', 'inventory-aging-report'),
    ('transfer_order-list', 'transfer-order-management'),
    ('transfer_shipment-list', 'transfer-shipment-management'),
    ('item_structure-list', 'item-structure-management'),
    ('operation_resource_requirement-list',
     'operation-resource-requirement-list'),
    ('version-list', 'product-management'),
    ('work_definition-list', 'work-definition-list'),
    ('work_definition_operation-list', 'work-definition-operation-list'),
    ('party_relation-list', 'party-management'),
    ('attribute_definition-list', 'attribute-definition-management'),
    ('attribute_scope-list', 'attribute-scope-management'),
    ('type_definition-list', 'type-definition-management'),
    ('pricing_determination-list', 'pricing-determination-list'),
    ('receipt-list', 'goods-receipt-management'),
    ('sourcing_mode_policy-list', 'sourcing-mode-policy-management'),
    ('project-list', 'project-management'),
    ('project_task-list', 'project-task'),
    ('time_entry-list', 'time-entry'),
    ('sales_order-list', 'sales-order-management'),
    ('task_run-list', 'task-runs'),
)


def _has_table(conn, name):
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", [name]).fetchone())


def _active(conn, code):
    row = conn.execute('SELECT is_active FROM menus WHERE menu_code=?',
                       (code,)).fetchone()
    return None if row is None else row[0]


def migrate_conn(conn):
    print('[v503] 开始: 回收与手工入口重复的自动菜单')
    if not _has_table(conn, MENUS_TABLE):
        print('[v503] [SKIP] menus 表不存在')
        return True

    conn.execute('BEGIN')
    try:
        retired, skipped = [], []
        for old_code, keeper in RETIREMENTS:
            # 收纳入口必须在库且活跃；否则保留旧自动菜单，避免功能不可达
            if _active(conn, keeper) != 1:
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
        print('[v503] 完成: 回收 %d 条 %s' % (len(retired), ', '.join(retired)))
        if skipped:
            print('[v503] [SKIP] 收纳入口不可用，保留 %s'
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
        print('[v503 verify] [SKIP] menus 表不存在')
        return True
    bad = []
    for old_code, keeper in RETIREMENTS:
        # 收纳入口本来就不可用的组合：本次不回收，跳过校验
        if _active(conn, keeper) != 1:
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
        print('[v503 verify] FAIL: 仍活跃 %s' % ', '.join(bad))
        return False
    print('[v503 verify] OK: 重复自动入口均已回收（收纳入口可用）')
    return True


def verify(db_path):
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def downgrade_conn(conn):
    print('[v503] 回滚: 恢复被回收的自动菜单')
    conn.execute('BEGIN')
    try:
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