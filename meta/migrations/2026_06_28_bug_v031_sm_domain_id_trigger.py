# -*- coding: utf-8 -*-
"""BUG-V031: service_module / BO / relationship 冗余 domain 列自动维护。

原文件: 2026_06_28_bug_v031_sm_domain_id_trigger.sql
改为 .py 的原因: 存量库早已通过手工 ALTER 加过这些列，
  重放 SQL 会在 `ALTER TABLE ... ADD COLUMN domain_id` 处报 duplicate column，
  runner 只能记 FAILED 且永远无法重跑成功。这里改为按 PRAGMA 先查后加，幂等。

内容:
  0. 添加冗余列（已存在则跳过）
  1. 一次性回填当前 NULL 数据
  2. SM / BO / relationship 8 个 trigger（总是覆盖，防止错误值）

幂等: 列存在性守卫 + CREATE INDEX IF NOT EXISTS + DROP TRIGGER IF EXISTS。
回滚: 见原 SQL 头部的 DROP TRIGGER 清单。
"""
import sqlite3
from pathlib import Path

COLUMNS = (
    ('service_modules', 'domain_id', 'INTEGER'),
    ('business_objects', 'domain_id', 'INTEGER'),
    ('business_objects', 'sub_domain_id', 'INTEGER'),
    ('relationships', 'source_domain_id', 'INTEGER'),
    ('relationships', 'source_sub_domain_id', 'INTEGER'),
    ('relationships', 'source_service_module_id', 'INTEGER'),
    ('relationships', 'target_domain_id', 'INTEGER'),
    ('relationships', 'target_sub_domain_id', 'INTEGER'),
    ('relationships', 'target_service_module_id', 'INTEGER'),
)

INDEXES = (
    'CREATE INDEX IF NOT EXISTS idx_sm_domain_id ON service_modules(domain_id)',
    'CREATE INDEX IF NOT EXISTS idx_bo_domain_id ON business_objects(domain_id)',
    'CREATE INDEX IF NOT EXISTS idx_bo_sub_domain_id ON business_objects(sub_domain_id)',
    'CREATE INDEX IF NOT EXISTS idx_rel_src_domain_id ON relationships(source_domain_id)',
    'CREATE INDEX IF NOT EXISTS idx_rel_tgt_domain_id ON relationships(target_domain_id)',
)

BACKFILL = (
    """UPDATE service_modules
       SET domain_id = (
           SELECT sd.domain_id FROM sub_domains sd
           WHERE sd.id = service_modules.sub_domain_id)
       WHERE service_modules.sub_domain_id IS NOT NULL""",
    """UPDATE business_objects
       SET domain_id = (
               SELECT sm.domain_id FROM service_modules sm
               WHERE sm.id = business_objects.service_module_id),
           sub_domain_id = (
               SELECT sm.sub_domain_id FROM service_modules sm
               WHERE sm.id = business_objects.service_module_id)
       WHERE service_module_id IS NOT NULL""",
    """UPDATE relationships
       SET source_domain_id = (
               SELECT bo.domain_id FROM business_objects bo
               WHERE bo.id = relationships.source_bo_id),
           source_sub_domain_id = (
               SELECT bo.sub_domain_id FROM business_objects bo
               WHERE bo.id = relationships.source_bo_id),
           source_service_module_id = (
               SELECT bo.service_module_id FROM business_objects bo
               WHERE bo.id = relationships.source_bo_id),
           target_domain_id = (
               SELECT bo.domain_id FROM business_objects bo
               WHERE bo.id = relationships.target_bo_id),
           target_sub_domain_id = (
               SELECT bo.sub_domain_id FROM business_objects bo
               WHERE bo.id = relationships.target_bo_id),
           target_service_module_id = (
               SELECT bo.service_module_id FROM business_objects bo
               WHERE bo.id = relationships.target_bo_id)
       WHERE source_bo_id IS NOT NULL AND target_bo_id IS NOT NULL""",
)

TRIGGERS = (
    (
        'trg_sm_domain_id_insert',
        """CREATE TRIGGER trg_sm_domain_id_insert
           AFTER INSERT ON service_modules
           FOR EACH ROW
           WHEN NEW.sub_domain_id IS NOT NULL
           BEGIN
               UPDATE service_modules
               SET domain_id = (SELECT sd.domain_id FROM sub_domains sd
                                WHERE sd.id = NEW.sub_domain_id)
               WHERE id = NEW.id;
           END""",
    ),
    (
        'trg_sm_domain_id_update',
        """CREATE TRIGGER trg_sm_domain_id_update
           AFTER UPDATE OF sub_domain_id ON service_modules
           FOR EACH ROW
           WHEN NEW.sub_domain_id IS NOT NULL
           BEGIN
               UPDATE service_modules
               SET domain_id = (SELECT sd.domain_id FROM sub_domains sd
                                WHERE sd.id = NEW.sub_domain_id)
               WHERE id = NEW.id;
           END""",
    ),
    (
        'trg_bo_domain_id_insert',
        """CREATE TRIGGER trg_bo_domain_id_insert
           AFTER INSERT ON business_objects
           FOR EACH ROW
           WHEN NEW.service_module_id IS NOT NULL
           BEGIN
               UPDATE business_objects
               SET domain_id = (SELECT sm.domain_id FROM service_modules sm
                                WHERE sm.id = NEW.service_module_id),
                   sub_domain_id = (SELECT sm.sub_domain_id FROM service_modules sm
                                    WHERE sm.id = NEW.service_module_id)
               WHERE id = NEW.id;
           END""",
    ),
    (
        'trg_bo_domain_id_update',
        """CREATE TRIGGER trg_bo_domain_id_update
           AFTER UPDATE OF service_module_id ON business_objects
           FOR EACH ROW
           WHEN NEW.service_module_id IS NOT NULL
           BEGIN
               UPDATE business_objects
               SET domain_id = (SELECT sm.domain_id FROM service_modules sm
                                WHERE sm.id = NEW.service_module_id),
                   sub_domain_id = (SELECT sm.sub_domain_id FROM service_modules sm
                                    WHERE sm.id = NEW.service_module_id)
               WHERE id = NEW.id;
           END""",
    ),
    (
        'trg_rel_src_domain_insert',
        """CREATE TRIGGER trg_rel_src_domain_insert
           AFTER INSERT ON relationships
           FOR EACH ROW
           WHEN NEW.source_bo_id IS NOT NULL
           BEGIN
               UPDATE relationships
               SET source_domain_id = (SELECT bo.domain_id FROM business_objects bo
                                       WHERE bo.id = NEW.source_bo_id),
                   source_sub_domain_id = (SELECT bo.sub_domain_id FROM business_objects bo
                                           WHERE bo.id = NEW.source_bo_id),
                   source_service_module_id = (SELECT bo.service_module_id FROM business_objects bo
                                               WHERE bo.id = NEW.source_bo_id)
               WHERE id = NEW.id;
           END""",
    ),
    (
        'trg_rel_src_domain_update',
        """CREATE TRIGGER trg_rel_src_domain_update
           AFTER UPDATE OF source_bo_id ON relationships
           FOR EACH ROW
           WHEN NEW.source_bo_id IS NOT NULL
           BEGIN
               UPDATE relationships
               SET source_domain_id = (SELECT bo.domain_id FROM business_objects bo
                                       WHERE bo.id = NEW.source_bo_id),
                   source_sub_domain_id = (SELECT bo.sub_domain_id FROM business_objects bo
                                           WHERE bo.id = NEW.source_bo_id),
                   source_service_module_id = (SELECT bo.service_module_id FROM business_objects bo
                                               WHERE bo.id = NEW.source_bo_id)
               WHERE id = NEW.id;
           END""",
    ),
    (
        'trg_rel_tgt_domain_insert',
        """CREATE TRIGGER trg_rel_tgt_domain_insert
           AFTER INSERT ON relationships
           FOR EACH ROW
           WHEN NEW.target_bo_id IS NOT NULL
           BEGIN
               UPDATE relationships
               SET target_domain_id = (SELECT bo.domain_id FROM business_objects bo
                                       WHERE bo.id = NEW.target_bo_id),
                   target_sub_domain_id = (SELECT bo.sub_domain_id FROM business_objects bo
                                           WHERE bo.id = NEW.target_bo_id),
                   target_service_module_id = (SELECT bo.service_module_id FROM business_objects bo
                                               WHERE bo.id = NEW.target_bo_id)
               WHERE id = NEW.id;
           END""",
    ),
    (
        'trg_rel_tgt_domain_update',
        """CREATE TRIGGER trg_rel_tgt_domain_update
           AFTER UPDATE OF target_bo_id ON relationships
           FOR EACH ROW
           WHEN NEW.target_bo_id IS NOT NULL
           BEGIN
               UPDATE relationships
               SET target_domain_id = (SELECT bo.domain_id FROM business_objects bo
                                       WHERE bo.id = NEW.target_bo_id),
                   target_sub_domain_id = (SELECT bo.sub_domain_id FROM business_objects bo
                                           WHERE bo.id = NEW.target_bo_id),
                   target_service_module_id = (SELECT bo.service_module_id FROM business_objects bo
                                               WHERE bo.id = NEW.target_bo_id)
               WHERE id = NEW.id;
           END""",
    ),
)


def _table_exists(conn, table):
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone() is not None


def _columns(conn, table):
    return {row[1] for row in conn.execute('PRAGMA table_info(%s)' % table)}


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[bug_v031] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        print('[bug_v031] 开始: 冗余 domain 列 + 回填 + trigger')
        for table, column, column_type in COLUMNS:
            if not _table_exists(conn, table):
                print('[bug_v031] SKIP: 表 %s 不存在' % table)
                continue
            if column in _columns(conn, table):
                print('[bug_v031] SKIP: 列 %s.%s 已存在' % (table, column))
                continue
            conn.execute('ALTER TABLE %s ADD COLUMN %s %s'
                         % (table, column, column_type))
            print('[bug_v031] ADD: 列 %s.%s' % (table, column))

        for index_sql in INDEXES:
            conn.execute(index_sql)
        for backfill_sql in BACKFILL:
            conn.execute(backfill_sql)
        for trigger_name, trigger_sql in TRIGGERS:
            conn.execute('DROP TRIGGER IF EXISTS %s' % trigger_name)
            conn.execute(trigger_sql)
        conn.commit()
        print('[bug_v031] 完成: 9 列 / 5 索引 / 8 trigger')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify(db_path: Path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[bug_v031 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        problems = []
        for table, column, _type in COLUMNS:
            if not _table_exists(conn, table):
                problems.append('缺少表 %s' % table)
            elif column not in _columns(conn, table):
                problems.append('缺少列 %s.%s' % (table, column))
        for trigger_name, _sql in TRIGGERS:
            row = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='trigger' AND name=?",
                (trigger_name,)).fetchone()
            if not row:
                problems.append('缺少 trigger %s' % trigger_name)
        if problems:
            print('[bug_v031 verify] FAIL: %s' % '; '.join(problems))
            return False
        print('[bug_v031 verify] OK')
        return True
    finally:
        conn.close()
