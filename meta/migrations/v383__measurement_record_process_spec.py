# -*- coding: utf-8 -*-
"""[v383 2026-11-27] measurement_records 补工艺参数回链与规格快照三列。

依据:
  - docs/specs/spec-wms-work-execution-d1-d6-2026-11-26.md §9.3/§9.4（工艺参数采集细化）
  - SOT-E29（工艺参数规格唯一权威 process_instruction）/ SOT-E30（采集值 measurement_record）/
    SOT-E31（in_range 读时派生不落表）
  - 裁定 W-20：规格走**快照**（采集时点副本，只读），历史判定不随规格变更漂移

内容（幂等，逐列判断存在）:
  - process_instruction_id INTEGER  —— 回链 process_instructions(id)，仅工艺参数采集非空
  - spec_min_value VARCHAR(200)     —— 采集时规格下限快照（TEXT，同 min_value 口径）
  - spec_max_value VARCHAR(200)     —— 采集时规格上限快照
  - idx_measurement_records_process_instruction_id
    注：SQLite 的 ALTER TABLE ADD COLUMN 无法附加外键；新建库的外键由
    generated_schema.sql 生成（FOREIGN KEY (process_instruction_id) REFERENCES
    process_instructions(id)），既有库以索引 + 服务层校验兜底。

回滚:
  drop 三列与索引。注意：新库（generated_schema 含
  `FOREIGN KEY (process_instruction_id) REFERENCES process_instructions(id)`）
  下 SQLite 拒绝 DROP COLUMN，rollback 返回 False 并提示「需重建表」；
  仅无 FK 的旧库可真正删列（保全一致，不做半删）。
"""
import sqlite3
import sys
from pathlib import Path

MIGRATION_NAME = 'v383__measurement_record_process_spec'

TABLE = 'measurement_records'
NEW_COLUMNS = (
    ('process_instruction_id', 'INTEGER'),
    ('spec_min_value', 'VARCHAR(200)'),
    ('spec_max_value', 'VARCHAR(200)'),
)
INDEX = 'idx_measurement_records_process_instruction_id'


def _bootstrap() -> None:
    root = Path(__file__).resolve().parents[2]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))


def _table_exists(conn, name) -> bool:
    return conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None


def _columns(conn, table) -> set:
    rows = conn.execute('PRAGMA table_info(%s)' % table).fetchall()
    return {row[1] for row in rows}


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[%s] DB 不存在: %s' % (MIGRATION_NAME, db_path))
        return False
    conn = sqlite3.connect(str(db_path), timeout=60)
    try:
        if not _table_exists(conn, TABLE):
            print('[%s] %s 不存在，请先执行 schema 同步'
                  % (MIGRATION_NAME, TABLE))
            return False
        conn.execute('BEGIN IMMEDIATE')
        existing = _columns(conn, TABLE)
        added = []
        for name, ddl_type in NEW_COLUMNS:
            if name in existing:
                print('[%s] SKIP: 列 %s 已存在' % (MIGRATION_NAME, name))
                continue
            conn.execute('ALTER TABLE %s ADD COLUMN %s %s'
                         % (TABLE, name, ddl_type))
            added.append(name)
        conn.execute(
            'CREATE INDEX IF NOT EXISTS %s ON %s(process_instruction_id)'
            % (INDEX, TABLE))
        conn.commit()
        print('[%s] 新增列 %s，索引 %s' % (MIGRATION_NAME, added or '无', INDEX))
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[%s] 失败: %s' % (MIGRATION_NAME, exc))
        return False
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[%s verify] FAIL: DB 不存在' % MIGRATION_NAME)
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        ok = True
        if not _table_exists(conn, TABLE):
            print('[%s verify] FAIL: %s 不存在' % (MIGRATION_NAME, TABLE))
            return False
        cols = _columns(conn, TABLE)
        for name, _ in NEW_COLUMNS:
            if name not in cols:
                print('[%s verify] FAIL: 缺列 %s' % (MIGRATION_NAME, name))
                ok = False
        idx_rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='index' AND name=?",
            (INDEX,)).fetchall()
        if not idx_rows:
            print('[%s verify] FAIL: 缺索引 %s' % (MIGRATION_NAME, INDEX))
            ok = False
        print('[%s verify]' % MIGRATION_NAME, 'PASS' if ok else 'FAIL')
        return ok
    finally:
        conn.close()


def _has_fk_on(conn, table, column) -> bool:
    """表内是否有外键引用该列（SQLite DROP COLUMN 会因此拒绝）。"""
    for row in conn.execute('PRAGMA foreign_key_list(%s)' % table):
        if row[3] == column:
            return True
    return False


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        conn.execute('BEGIN IMMEDIATE')
        if not _table_exists(conn, TABLE):
            conn.commit()
            print('[%s rollback] %s 不存在，无操作' % (MIGRATION_NAME, TABLE))
            return True
        existing = _columns(conn, TABLE)
        pending = [name for name, _ in NEW_COLUMNS if name in existing]
        # 有外键引用该列时 SQLite 拒绝 DROP COLUMN；不做半删，明确报不可逆
        blocked = [name for name in pending if _has_fk_on(conn, TABLE, name)]
        if blocked:
            conn.rollback()
            print('[%s rollback] 不可逆：外键引用 %s，需重建表才能删列'
                  % (MIGRATION_NAME, blocked))
            return False
        conn.execute('DROP INDEX IF EXISTS %s' % INDEX)
        for name in pending:
            conn.execute('ALTER TABLE %s DROP COLUMN %s' % (TABLE, name))
        conn.commit()
        print('[%s rollback] 已删除工艺参数三列与索引' % MIGRATION_NAME)
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[%s rollback] 失败: %s' % (MIGRATION_NAME, exc))
        return False
    finally:
        conn.close()


if __name__ == '__main__':
    import argparse

    _bootstrap()
    from meta.core.db_path import get_meta_db_path

    parser = argparse.ArgumentParser(description=MIGRATION_NAME)
    parser.add_argument('command', choices=('migrate', 'verify', 'rollback'))
    parser.add_argument('--db-path', default=None)
    args = parser.parse_args()
    target = Path(args.db_path) if args.db_path else Path(get_meta_db_path())
    fn = {'migrate': migrate, 'verify': verify, 'rollback': rollback}[args.command]
    sys.exit(0 if fn(target) else 1)
