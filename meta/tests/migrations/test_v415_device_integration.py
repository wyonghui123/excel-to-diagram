# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 旧库基线用 AUTOINCREMENT / sqlite_master，由兼容层翻译到 PG
# ALLOW_RAW_SQL: 迁移测试在 tmp_path 临时库建 reason_codes/enum/编号最小表并插旧库种子行，
# 用文件自身声明豁免 raw-SQL 守卫；不写进程级 env，避免 --all 同进程泄漏。
"""v415：设备集成层 P2（映射/事件/任务三表 + 字段扩展 + 字典/原因码/权限/菜单/编号播种）。"""

from meta.migrations import v415__device_integration_p2 as v415
from meta.migrations._migration_schema import has_table, table_columns
from meta.tests.test_db_support import new_compat_conn


def _make_db(tmp_path):
    conn = new_compat_conn('meta.db', tmp_path=tmp_path)
    # 旧库：reason_codes.scope 的 CHECK不含 automation_task，且无 is_system 列
    conn.execute(
        "CREATE TABLE reason_codes ("
        " id INTEGER PRIMARY KEY AUTOINCREMENT,"
        " scope VARCHAR(20) NOT NULL CHECK ("
        "scope IN ('production', 'quality', 'wms', 'transport', 'common', 'equipment')),"
        " code VARCHAR(30) NOT NULL,"
        " name VARCHAR(100) NOT NULL,"
        " category VARCHAR(30),"
        " description VARCHAR(255),"
        " is_active INTEGER NOT NULL DEFAULT 1,"
        " sort_order INTEGER,"
        " created_at DATETIME,"
        " updated_at DATETIME)")
    conn.execute(
        "INSERT INTO reason_codes (scope, code, name, category, is_active, "
        "sort_order) VALUES ('production', 'SCRAP_X', '旧原因', 'scrap', 1, 10)")
    conn.execute(
        "INSERT INTO reason_codes (scope, code, name, category, is_active, "
        "sort_order) VALUES ('equipment', 'UNATTRIBUTED', '未归因', 'downtime', 1, 90)")
    conn.execute(
        'CREATE TABLE enum_types (id TEXT PRIMARY KEY, name TEXT, '
        'category TEXT, mutability TEXT, dimension_schema TEXT, '
        'description TEXT, created_at TEXT)')
    conn.execute(
        'CREATE TABLE enum_values (id INTEGER PRIMARY KEY AUTOINCREMENT, '
        'enum_type_id TEXT, code TEXT, name TEXT, name_en TEXT, '
        'sort_order INTEGER, is_active INTEGER, is_system INTEGER, '
        'created_at TEXT)')
    conn.execute(
        "INSERT INTO enum_types (id, name, category, mutability) "
        "VALUES ('reason_code_scope', '原因码适用范围', 'business', 'extensible')")
    conn.execute(
        "INSERT INTO enum_values (enum_type_id, code, name, sort_order, is_active) "
        "VALUES ('reason_code_scope', 'equipment', '设备', 0, 1)")
    conn.execute(
        'CREATE TABLE number_sequences (id INTEGER PRIMARY KEY AUTOINCREMENT, '
        'code TEXT UNIQUE, name TEXT, pattern TEXT, date_field TEXT, '
        'start_value INTEGER, on_exhaust TEXT, status TEXT, description TEXT, '
        'created_at TEXT)')
    conn.execute(
        'CREATE TABLE permissions (id INTEGER PRIMARY KEY AUTOINCREMENT, '
        'code TEXT UNIQUE, name TEXT, resource_type TEXT, action TEXT)')
    conn.execute(
        "CREATE TABLE menus (id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "menu_code TEXT UNIQUE, menu_name TEXT, menu_path TEXT, "
        "page_type TEXT, object_types TEXT, primary_object_type TEXT, "
        "bo_bindings TEXT, required_permissions TEXT, parent_menu TEXT, "
        "icon TEXT, color TEXT, description TEXT, sort_order INTEGER, "
        "is_active INTEGER DEFAULT 1, show_in_sidebar INTEGER DEFAULT 1, "
        "auto_generated INTEGER DEFAULT 0)")
    conn.execute(
        "CREATE TABLE menu_permissions (id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "menu_code TEXT UNIQUE, menu_name TEXT, menu_path TEXT, "
        "required_permissions TEXT, required_any_permission INTEGER DEFAULT 0, "
        "parent_menu TEXT, icon TEXT, sort_order INTEGER, "
        "is_active INTEGER DEFAULT 1, data_permission_hint TEXT)")
    conn.execute(
        "INSERT INTO menus (menu_code, menu_name, menu_path, is_active) "
        "VALUES ('system', '系统设置', '/system', 1)")
    # 旧库设备 / 资源组表（仅验证 ALTER 增列路径）
    conn.execute('CREATE TABLE equipment (id INTEGER PRIMARY KEY AUTOINCREMENT, '
                 'equipment_no TEXT)')
    conn.execute('CREATE TABLE resource_groups (id INTEGER PRIMARY KEY '
                 'AUTOINCREMENT, group_no TEXT)')
    conn.commit()
    return conn


def _query(conn, sql, params=()):
    return conn.execute(sql, params).fetchall()


def _columns(conn, table):
    return set(table_columns(conn, table))


def _index_sql(conn, name):
    if getattr(conn, 'is_pg_shim', False):
        row = conn.execute(
            'SELECT indexdef FROM pg_indexes WHERE indexname = ?', (name,)
        ).fetchone()
        return row[0] if row else ''
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='index' AND name=?", (name,)
    ).fetchone()
    return row[0] if row else ''


def test_migrate_creates_tables_and_seeds(tmp_path):
    conn = _make_db(tmp_path)
    try:
        assert v415.migrate_conn(conn) is True
        conn.commit()
        assert v415.verify_conn(conn) is True

        for table in v415.NEW_TABLES:
            assert has_table(conn, table)

        assert {'task_no', 'task_type', 'status', 'is_retryable', 'tenant_id'} <= _columns(
            conn, v415.TASK_TABLE)
        assert {'event_id', 'connection_id', 'event_type', 'status'} <= _columns(
            conn, v415.EVENT_TABLE)
        assert {'connection_id', 'tag', 'tag_kind', 'equipment_id'} <= _columns(
            conn, v415.SIGNAL_TABLE)

        # 旧表增列
        assert 'equipment_kind' in _columns(conn, 'equipment')
        assert 'work_center_kind' in _columns(conn, 'resource_groups')

        # 唯一索引
        assert _index_sql(conn, 'uk_device_signal_connection_tag')
        assert _index_sql(conn, 'uk_device_event_connection_event')
        assert _index_sql(conn, 'uk_automation_task_no')

        # 原因码：旧数据保留，UNATTRIBUTED 升为系统码
        assert _query(conn, "SELECT COUNT(*) FROM reason_codes "
                            "WHERE scope='production' AND code='SCRAP_X'")[0][0] == 1
        assert _query(conn, "SELECT COUNT(*) FROM reason_codes "
                            "WHERE scope='automation_task'")[0][0] == len(v415.REASON_SEEDS)
        assert _query(conn, "SELECT is_system FROM reason_codes "
                            "WHERE scope='equipment' AND code='UNATTRIBUTED'")[0][0] == 1

        # CHECK 已支持 automation_task（重建后可写入）
        conn.execute(
            "INSERT INTO reason_codes (scope, code, name, category, is_active) "
            "VALUES ('automation_task', 'TMP_TEST', '临时', 'exception', 1)")
        conn.commit()

        # 枚举
        assert _query(
            conn,
            "SELECT COUNT(*) FROM enum_values WHERE enum_type_id='equipment_kind'"
        )[0][0] == len(v415.EQUIPMENT_KIND_VALUES)
        assert _query(
            conn,
            "SELECT COUNT(*) FROM enum_values "
            "WHERE enum_type_id='resource_group_work_center_kind'"
        )[0][0] == len(v415.WORK_CENTER_KIND_VALUES)
        assert _query(
            conn,
            "SELECT COUNT(*) FROM enum_values WHERE enum_type_id='reason_code_scope' "
            "AND code='automation_task'")[0][0] == 1

        # 编号 / 权限 / 菜单
        assert _query(conn, "SELECT pattern FROM number_sequences "
                            "WHERE code='AUTOMATION_TASK_NO'")[0][0] == v415.NUMBERING_PATTERN
        assert _query(conn, "SELECT COUNT(*) FROM permissions "
                            "WHERE code LIKE 'automation_task:%'")[0][0] == 6
        assert _query(conn, "SELECT COUNT(*) FROM permissions "
                            "WHERE code LIKE 'device_signal_mapping:%'")[0][0] == 3
        for menu in v415.MENUS:
            row = _query(conn, "SELECT parent_menu FROM menus WHERE menu_code=? "
                               "AND is_active=1", (menu['menu_code'],))
            assert row and row[0][0] == 'system'
            assert _query(conn, "SELECT COUNT(*) FROM menu_permissions "
                                "WHERE menu_code=?", (menu['menu_code'],))[0][0] == 1
    finally:
        conn.close()


def test_migrate_is_idempotent(tmp_path):
    conn = _make_db(tmp_path)
    try:
        assert v415.migrate_conn(conn) is True
        conn.commit()
        assert v415.migrate_conn(conn) is True
        conn.commit()
        assert v415.verify_conn(conn) is True

        assert _query(conn, "SELECT COUNT(*) FROM reason_codes "
                            "WHERE scope='automation_task'")[0][0] == len(v415.REASON_SEEDS)
        assert _query(
            conn,
            "SELECT COUNT(*) FROM enum_values WHERE enum_type_id='equipment_kind'"
        )[0][0] == len(v415.EQUIPMENT_KIND_VALUES)
        assert _query(conn, "SELECT COUNT(*) FROM number_sequences "
                            "WHERE code='AUTOMATION_TASK_NO'")[0][0] == 1
        assert _query(conn, "SELECT COUNT(*) FROM permissions WHERE code LIKE "
                            "'automation_task:%'")[0][0] == 6
    finally:
        conn.close()


def test_rollback_removes_seeds_keeps_tables(tmp_path):
    conn = _make_db(tmp_path)
    try:
        assert v415.migrate_conn(conn) is True
        conn.commit()

        # spec §8：SQLite 无法移除新表/新列，回滚只清播种数据并返回 False
        assert v415.rollback_conn(conn) is False
        conn.commit()

        for table in v415.NEW_TABLES:
            assert has_table(conn, table)
        assert _query(conn, "SELECT COUNT(*) FROM reason_codes "
                            "WHERE scope='automation_task'")[0][0] == 0
        assert _query(conn, "SELECT is_system FROM reason_codes "
                            "WHERE scope='equipment' AND code='UNATTRIBUTED'")[0][0] == 0
        assert _query(conn, "SELECT COUNT(*) FROM permissions WHERE code LIKE "
                            "'automation_task:%'")[0][0] == 0
        assert _query(conn, "SELECT COUNT(*) FROM menus WHERE menu_code IN "
                            "('automation-task', 'device-signal-mapping')")[0][0] == 0
        # 旧数据不受影响
        assert _query(conn, "SELECT COUNT(*) FROM reason_codes "
                            "WHERE scope='production' AND code='SCRAP_X'")[0][0] == 1
    finally:
        conn.close()
