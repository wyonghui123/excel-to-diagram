"""[v451 2026-12-04] 采购组织 → 法人主体映射表（N:M）

依据:
  docs/specs/spec-supplier-lifecycle-object-model-2026-12-03.md v0.7 §14 Q1 / §19.3 / §19.2 A-05

范围:
  1. org_legal_entity_map（N:M 映射，含主映射标记与有效期）
  2. 每个 org 至多一个主映射（部分唯一索引）

口径:
  · 门禁按交易 org 经本表解析 LE 集合，再与 party_relation.le_org_id 求交；
  · 本表不是 BO，无 YAML，由管理侧维护；
  · 不强制 1:1：单法人/单国家/无跨 LE 采购时可只建 1 条映射后按 1:1 运行。

幂等: 表 / 索引 IF NOT EXISTS。
回滚: DROP TABLE org_legal_entity_map。
"""
import sqlite3
from pathlib import Path

TABLE = 'org_legal_entity_map'

DDL = """
CREATE TABLE IF NOT EXISTS org_legal_entity_map (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    org_id INTEGER NOT NULL,
    legal_entity_id INTEGER NOT NULL,
    is_primary INTEGER NOT NULL DEFAULT 0,
    valid_from DATETIME,
    valid_to DATETIME,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (tenant_id, org_id, legal_entity_id),
    FOREIGN KEY (org_id) REFERENCES orgs(id),
    FOREIGN KEY (legal_entity_id) REFERENCES org_legal_entity(id)
)
"""

INDEXES = [
    'CREATE INDEX IF NOT EXISTS idx_org_legal_entity_map_org ON org_legal_entity_map(org_id)',
    'CREATE INDEX IF NOT EXISTS idx_org_legal_entity_map_le ON org_legal_entity_map(legal_entity_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_org_legal_entity_map_primary ON org_legal_entity_map(tenant_id, org_id) WHERE is_primary = 1',
]


def _table_exists(conn, name):
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone()
    return row is not None


def _columns(conn, table):
    return [row[1] for row in conn.execute('PRAGMA table_info({0})'.format(table)).fetchall()]


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    if not db_path.exists():
        print('[v451] DB 不存在: {0}'.format(db_path))
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        print('[v451] 开始: 采购组织-法人主体映射表')
        conn.execute(DDL)
        for sql in INDEXES:
            conn.execute(sql)
        conn.commit()
        print('[v451] 迁移提交完成')
        return True
    except Exception as e:
        conn.rollback()
        print('[v451] 失败: {0}'.format(e))
        raise
    finally:
        conn.close()


def verify(db_path: Path) -> bool:
    if not db_path.exists():
        print('[v451 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        if not _table_exists(conn, TABLE):
            print('[v451 verify] FAIL: 缺表 {0}'.format(TABLE))
            return False
        columns = set(_columns(conn, TABLE))
        for column in ('org_id', 'legal_entity_id', 'is_primary',
                       'valid_from', 'valid_to', 'tenant_id'):
            if column not in columns:
                print('[v451 verify] FAIL: 缺列 {0}'.format(column))
                return False
        print('[v451 verify] PASS')
        return True
    finally:
        conn.close()