# -*- coding: utf-8 -*-
"""[v702 2026-12-04] CRM P0 商机明细行表 crm_opportunity_lines

依据: docs/specs/spec-crm-platform-2026-12-04.md §14.3 P0-05 / §4.4
      元数据: meta/schemas/crm_opportunity_line.yaml（DDL 取自 generated_schema.sql）

范围:
  1. 新建 crm_opportunity_lines（parent_object=crm_opportunity 的行对象）。
  2. amount = quantity × unit_price × (1 - discount_rate)，由
     crm_opportunity_service 重算并回写抬头 amount。
  3. 无 uid / updated_at（与生成快照一致）。

回滚:
  DROP TABLE IF EXISTS crm_opportunity_lines。

幂等:
  全部语句 IF NOT EXISTS，可重复执行。
"""

import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v463__crm_opportunity_line'

TABLE_NAME = 'crm_opportunity_lines'

LINE_DDL = (
    """
CREATE TABLE IF NOT EXISTS crm_opportunity_lines (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    opportunity_id INTEGER NOT NULL,
    line_no INTEGER NOT NULL,
    product_id INTEGER,
    item_name_text VARCHAR(200),
    quantity REAL NOT NULL,
    uom_id INTEGER,
    unit_price REAL NOT NULL,
    discount_rate REAL DEFAULT 0,
    amount REAL,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (opportunity_id) REFERENCES crm_opportunities(id)
)
""",
    'CREATE INDEX IF NOT EXISTS idx_crm_opportunity_lines_tenant ON crm_opportunity_lines(tenant_id)',
    # 行对象按父单读取
    'CREATE INDEX IF NOT EXISTS idx_crm_opportunity_lines_parent '
    'ON crm_opportunity_lines(opportunity_id, line_no)',
)


def _connect(db_path):
    return sqlite3.connect(str(db_path))


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    print('[v702] 开始: 商机明细行表 crm_opportunity_lines')
    conn = _connect(db_path)
    try:
        for statement in LINE_DDL:
            conn.execute(statement)
        conn.commit()
        print('[v702] 完成: crm_opportunity_lines + 索引')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify(db_path: Path) -> bool:
    conn = _connect(db_path)
    try:
        row = conn.execute(
            "SELECT type FROM sqlite_master WHERE name = ?", (TABLE_NAME,)).fetchone()
        if not row or row[0] != 'table':
            print('[v702] FAIL: 缺表 %s' % TABLE_NAME)
            return False
        columns = {r[1] for r in conn.execute('PRAGMA table_info(%s)' % TABLE_NAME)}
        required = {
            'id', 'opportunity_id', 'line_no', 'product_id', 'item_name_text',
            'quantity', 'uom_id', 'unit_price', 'discount_rate', 'amount',
            'tenant_id',
        }
        missing = required - columns
        if missing:
            print('[v702] FAIL: 缺列 %s' % ', '.join(sorted(missing)))
            return False
        indexes = {r[1] for r in conn.execute('PRAGMA index_list(%s)' % TABLE_NAME)}
        if 'idx_crm_opportunity_lines_parent' not in indexes:
            print('[v702] FAIL: 缺索引 idx_crm_opportunity_lines_parent')
            return False
    finally:
        conn.close()
    print('[v702] PASS: crm_opportunity_lines 表 + 索引就绪')
    return True


def rollback(db_path: Path) -> bool:
    print('[v702] 开始回滚: 删除 crm_opportunity_lines')
    conn = _connect(db_path)
    try:
        conn.execute('DROP TABLE IF EXISTS %s' % TABLE_NAME)
        conn.commit()
        print('[v702] 回滚完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v702] 回滚失败: %s' % exc)
        return False
    finally:
        conn.close()


downgrade = rollback


if __name__ == '__main__':
    import sys
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path('meta.db')
    migrate(target)
    verify(target)