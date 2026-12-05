"""[v450 2026-12-04] 供应商资格投影表

依据:
  docs/specs/spec-supplier-lifecycle-object-model-2026-12-03.md v0.7 §19.3 / §19.2 A-03 / A-04
  meta/schemas/supplier_qualification.yaml（列结构真源）

范围:
  1. supplier_qualification（只读投影，source_process_id NOT NULL）
  2. 同起点部分唯一索引（active/expired 内 scope+valid_from 不重复）
  3. 区间索引 + 到期扫描索引

口径:
  · 投影只由 projection service 在 approve 事务内写，禁止通用 CRUD；
  · status 是查询缓存：active ⟺ revoked_at IS NULL AND valid_to > today（A-03）；
  · 列结构以 meta/schemas/generated_schema.sql（sync_schema --dry-run）为准。

幂等: 表 / 索引 IF NOT EXISTS。
回滚: DROP TABLE supplier_qualification。
"""
import sqlite3
from pathlib import Path

TABLE = 'supplier_qualification'

# 枚举注册（与 YAML enum_values 一一对应，LINT-2 口径）
ENUMS = (
    ('supplier_qualification_decision', '供应商资格决定', (
        ('qualified', '合格', 'qualified'),
        ('conditionally_qualified', '有条件合格', 'conditionally_qualified'),
        ('not_qualified', '不合格', 'not_qualified'),
    )),
    ('supplier_qualification_status', '供应商资格状态', (
        ('active', '有效', 'active'),
        ('expired', '已到期', 'expired'),
        ('revoked', '已撤销', 'revoked'),
        ('superseded', '已取代', 'superseded'),
    )),
)

DDL = """
CREATE TABLE IF NOT EXISTS supplier_qualification (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    qualification_no VARCHAR(40) NOT NULL,
    relation_id INTEGER NOT NULL,
    vendor_account_id INTEGER,
    category_id INTEGER NOT NULL,
    org_id INTEGER NOT NULL,
    site_id INTEGER,
    decision VARCHAR(200) NOT NULL CHECK (decision IN ('qualified', 'conditionally_qualified', 'not_qualified')),
    score REAL,
    valid_from DATETIME NOT NULL,
    valid_to DATETIME,
    status VARCHAR(200) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'expired', 'revoked', 'superseded')),
    source_process_id INTEGER NOT NULL,
    evidence_ref VARCHAR(128),
    next_review_at DATETIME,
    revoked_by_process_id INTEGER,
    conditions TEXT,
    revoked_at DATETIME,
    revoked_reason TEXT,
    superseded_by_id INTEGER,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, qualification_no),
    FOREIGN KEY (relation_id) REFERENCES party_relations(id),
    FOREIGN KEY (vendor_account_id) REFERENCES vendor_accounts(id),
    FOREIGN KEY (category_id) REFERENCES category(id),
    FOREIGN KEY (org_id) REFERENCES orgs(id),
    FOREIGN KEY (site_id) REFERENCES site(id),
    FOREIGN KEY (source_process_id) REFERENCES supplier_lifecycle_process(id),
    FOREIGN KEY (revoked_by_process_id) REFERENCES supplier_lifecycle_process(id)
)
"""

INDEXES = [
    'CREATE INDEX IF NOT EXISTS idx_supplier_qualification_vendor_account_id ON supplier_qualification(vendor_account_id)',
    'CREATE INDEX IF NOT EXISTS idx_supplier_qualification_category_id ON supplier_qualification(category_id)',
    'CREATE INDEX IF NOT EXISTS idx_supplier_qualification_org_id ON supplier_qualification(org_id)',
    'CREATE INDEX IF NOT EXISTS idx_supplier_qualification_site_id ON supplier_qualification(site_id)',
    # 同起点唯一（A-03 区间语义）
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_supplier_qualification_scope_start ON supplier_qualification(tenant_id, relation_id, category_id, org_id, COALESCE(site_id, 0), valid_from) WHERE status IN ('active','expired')",
    'CREATE INDEX IF NOT EXISTS idx_supplier_qualification_scope ON supplier_qualification(relation_id, category_id, org_id, site_id, valid_from)',
    'CREATE INDEX IF NOT EXISTS idx_supplier_qualification_review ON supplier_qualification(status, next_review_at)',
    'CREATE INDEX IF NOT EXISTS idx_supplier_qualification_tenant ON supplier_qualification(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_supplier_qualification_uid ON supplier_qualification(uid)',
]


def _table_exists(conn, name):
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone()
    return row is not None


def _columns(conn, table):
    return [row[1] for row in conn.execute('PRAGMA table_info({0})'.format(table)).fetchall()]


def _do_enums(conn):
    """注册 2 个资格枚举（create-only，按 enum_type_id + code 幂等）。"""
    if not _table_exists(conn, 'enum_types') or not _table_exists(conn, 'enum_values'):
        print('  - [SKIP] enum_types / enum_values 不存在')
        return
    for enum_type_id, enum_type_name, values in ENUMS:
        if not conn.execute(
                'SELECT 1 FROM enum_types WHERE id=?', (enum_type_id,)).fetchone():
            conn.execute(
                'INSERT INTO enum_types (id, name, category, mutability, '
                'dimension_schema, description, created_at) '
                "VALUES (?, ?, 'business', 'extensible', NULL, ?, datetime('now'))",
                (enum_type_id, enum_type_name, enum_type_name))
            print('  + INSERT enum_type {0}'.format(enum_type_id))
        for sort_order, (code, name, name_en) in enumerate(values, start=1):
            if conn.execute(
                    'SELECT 1 FROM enum_values WHERE enum_type_id=? AND code=?',
                    (enum_type_id, code)).fetchone():
                continue
            conn.execute(
                'INSERT INTO enum_values (enum_type_id, code, name, name_en, '
                'sort_order, is_active, is_system, created_at) '
                'VALUES (?, ?, ?, ?, ?, 1, 0, datetime(\'now\'))',
                (enum_type_id, code, name, name_en, sort_order))
            print('    + INSERT enum_value {0}.{1}'.format(enum_type_id, code))


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    if not db_path.exists():
        print('[v450] DB 不存在: {0}'.format(db_path))
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        print('[v450] 开始: 供应商资格投影表')
        conn.execute(DDL)
        for sql in INDEXES:
            conn.execute(sql)
        _do_enums(conn)
        conn.commit()
        print('[v450] 迁移提交完成')
        return True
    except Exception as e:
        conn.rollback()
        print('[v450] 失败: {0}'.format(e))
        raise
    finally:
        conn.close()


def verify(db_path: Path) -> bool:
    if not db_path.exists():
        print('[v450 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        if not _table_exists(conn, TABLE):
            print('[v450 verify] FAIL: 缺表 {0}'.format(TABLE))
            return False
        columns = set(_columns(conn, TABLE))
        for column in ('qualification_no', 'relation_id', 'category_id', 'org_id',
                       'decision', 'valid_from', 'valid_to', 'status',
                       'source_process_id', 'revoked_at', 'revoked_reason',
                       'superseded_by_id', 'tenant_id'):
            if column not in columns:
                print('[v450 verify] FAIL: 缺列 {0}'.format(column))
                return False
        if _table_exists(conn, 'enum_values'):
            for enum_type_id, _, values in ENUMS:
                count = conn.execute(
                    'SELECT COUNT(*) FROM enum_values WHERE enum_type_id=?',
                    (enum_type_id,)).fetchone()[0]
                if count < len(values):
                    print('[v450 verify] FAIL: 枚举 {0} 值不足 {1}/{2}'.format(
                        enum_type_id, count, len(values)))
                    return False
        print('[v450 verify] PASS')
        return True
    finally:
        conn.close()