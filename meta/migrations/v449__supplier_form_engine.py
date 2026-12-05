"""[v449 2026-12-04] 供应商表单引擎（模板 / 版本 / 应答 / 答案）

依据:
  docs/specs/spec-supplier-lifecycle-object-model-2026-12-03.md v0.7 §19.3
  meta/schemas/supplier_form_template.yaml
  meta/schemas/supplier_form_template_version.yaml
  meta/schemas/supplier_form_response.yaml
  meta/schemas/supplier_form_answer.yaml

范围:
  1. supplier_form_template（模板头，唯一 template_code）
  2. supplier_form_template_version（平台级配置，无 tenant_id，版本不可变）
  3. supplier_form_response（应答，唯一版本真源 A-08，total_score 缓存 A-10）
  4. supplier_form_answer（答案，UNIQUE(response_id, question_code)）

口径:
  · 模板版本发布后 schema_json 不可 UPDATE（服务守卫，非 DDL 约束）；
  · 应答通过 template_version_id 锁定版本，不随模板升级；
  · 列结构以 meta/schemas/generated_schema.sql（sync_schema --dry-run）为准。

幂等: 表 / 索引 IF NOT EXISTS。
回滚: DROP TABLE supplier_form_answer → _response → _template_version → _template。
"""
import sqlite3
from pathlib import Path

TABLES = (
    'supplier_form_template',
    'supplier_form_template_version',
    'supplier_form_response',
    'supplier_form_answer',
)

# 枚举注册（与 YAML enum_values 一一对应，LINT-2 口径）
ENUMS = (
    ('supplier_form_template_type', '供应商表单模板类型', (
        ('registration', '供应商注册', 'registration'),
        ('qualification', '资格认证', 'qualification'),
        ('change', '变更', 'change'),
        ('performance_survey', '绩效问卷', 'performance_survey'),
    )),
    ('supplier_form_template_status', '供应商表单模板状态', (
        ('draft', '草稿', 'draft'),
        ('published', '已发布', 'published'),
        ('retired', '已停用', 'retired'),
    )),
    ('supplier_form_scoring_mode', '供应商表单评分方式', (
        ('none', '不计分', 'none'),
        ('sum', '累加', 'sum'),
        ('weighted', '加权', 'weighted'),
    )),
    ('supplier_form_template_version_status', '供应商表单模板版本状态', (
        ('draft', '草稿', 'draft'),
        ('published', '已发布', 'published'),
        ('retired', '已停用', 'retired'),
    )),
    ('supplier_form_response_status', '供应商问卷应答状态', (
        ('draft', '草稿', 'draft'),
        ('submitted', '已提交', 'submitted'),
        ('returned', '已退回', 'returned'),
        ('accepted', '已受理', 'accepted'),
        ('rejected', '已拒绝', 'rejected'),
    )),
)

DDL_TEMPLATE = """
CREATE TABLE IF NOT EXISTS supplier_form_template (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    template_code VARCHAR(40) NOT NULL,
    template_type VARCHAR(200) NOT NULL CHECK (template_type IN ('registration', 'qualification', 'change', 'performance_survey')),
    name VARCHAR(120) NOT NULL,
    description TEXT,
    category_id INTEGER,
    country_code VARCHAR(2),
    status VARCHAR(200) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'published', 'retired')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (tenant_id, template_code),
    FOREIGN KEY (category_id) REFERENCES category(id)
)
"""

DDL_VERSION = """
CREATE TABLE IF NOT EXISTS supplier_form_template_version (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    template_id INTEGER NOT NULL,
    version_no INTEGER NOT NULL,
    schema_json TEXT NOT NULL,
    scoring_mode VARCHAR(200) NOT NULL DEFAULT 'none' CHECK (scoring_mode IN ('none', 'sum', 'weighted')),
    status VARCHAR(200) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'published', 'retired')),
    published_at DATETIME,
    published_by VARCHAR(80),
    created_at DATETIME,
    updated_at DATETIME,
    FOREIGN KEY (template_id) REFERENCES supplier_form_template(id)
)
"""

DDL_RESPONSE = """
CREATE TABLE IF NOT EXISTS supplier_form_response (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    response_no VARCHAR(40) NOT NULL,
    process_id INTEGER NOT NULL,
    template_version_id INTEGER NOT NULL,
    status VARCHAR(200) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'submitted', 'returned', 'accepted', 'rejected')),
    revision_no INTEGER NOT NULL DEFAULT 1,
    total_score REAL,
    submitted_at DATETIME,
    accepted_at DATETIME,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, response_no),
    FOREIGN KEY (process_id) REFERENCES supplier_lifecycle_process(id),
    FOREIGN KEY (template_version_id) REFERENCES supplier_form_template_version(id)
)
"""

DDL_ANSWER = """
CREATE TABLE IF NOT EXISTS supplier_form_answer (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    response_id INTEGER NOT NULL,
    question_code VARCHAR(64) NOT NULL,
    answer_text TEXT,
    answer_number REAL,
    answer_date DATETIME,
    answer_json TEXT,
    attachment_id INTEGER,
    score REAL,
    is_knockout INTEGER NOT NULL DEFAULT 0,
    created_at DATETIME,
    updated_at DATETIME,
    FOREIGN KEY (response_id) REFERENCES supplier_form_response(id),
    FOREIGN KEY (attachment_id) REFERENCES attachments(id)
)
"""

INDEXES = [
    'CREATE INDEX IF NOT EXISTS idx_supplier_form_template_type_status ON supplier_form_template(template_type, status)',
    'CREATE INDEX IF NOT EXISTS idx_supplier_form_template_category ON supplier_form_template(category_id)',
    'CREATE INDEX IF NOT EXISTS idx_supplier_form_template_name ON supplier_form_template(name)',
    'CREATE INDEX IF NOT EXISTS idx_supplier_form_template_id ON supplier_form_template(id)',
    'CREATE INDEX IF NOT EXISTS idx_supplier_form_template_tenant ON supplier_form_template(tenant_id)',
    'CREATE INDEX IF NOT EXISTS idx_supplier_form_template_version_template_id ON supplier_form_template_version(template_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_supplier_form_template_version ON supplier_form_template_version(template_id, version_no)',
    'CREATE INDEX IF NOT EXISTS idx_supplier_form_version_template_status ON supplier_form_template_version(template_id, status)',
    'CREATE INDEX IF NOT EXISTS idx_supplier_form_response_process_id ON supplier_form_response(process_id)',
    'CREATE INDEX IF NOT EXISTS idx_supplier_form_response_process_status ON supplier_form_response(process_id, status)',
    'CREATE INDEX IF NOT EXISTS idx_supplier_form_response_version ON supplier_form_response(template_version_id)',
    'CREATE INDEX IF NOT EXISTS idx_supplier_form_response_submitted_at ON supplier_form_response(submitted_at)',
    'CREATE INDEX IF NOT EXISTS idx_supplier_form_response_tenant ON supplier_form_response(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_supplier_form_response_uid ON supplier_form_response(uid)',
    'CREATE INDEX IF NOT EXISTS idx_supplier_form_answer_attachment_id ON supplier_form_answer(attachment_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_supplier_form_answer_question ON supplier_form_answer(response_id, question_code)',
    'CREATE INDEX IF NOT EXISTS idx_supplier_form_answer_response ON supplier_form_answer(response_id)',
]


def _table_exists(conn, name):
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone()
    return row is not None


def _columns(conn, table):
    return [row[1] for row in conn.execute('PRAGMA table_info({0})'.format(table)).fetchall()]


def _do_enums(conn):
    """注册 5 个表单枚举（create-only，按 enum_type_id + code 幂等）。"""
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
        print('[v449] DB 不存在: {0}'.format(db_path))
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        print('[v449] 开始: 供应商表单引擎')
        conn.execute(DDL_TEMPLATE)
        conn.execute(DDL_VERSION)
        conn.execute(DDL_RESPONSE)
        conn.execute(DDL_ANSWER)
        for sql in INDEXES:
            conn.execute(sql)
        _do_enums(conn)
        conn.commit()
        print('[v449] 迁移提交完成')
        return True
    except Exception as e:
        conn.rollback()
        print('[v449] 失败: {0}'.format(e))
        raise
    finally:
        conn.close()


def verify(db_path: Path) -> bool:
    if not db_path.exists():
        print('[v449 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        for table in TABLES:
            if not _table_exists(conn, table):
                print('[v449 verify] FAIL: 缺表 {0}'.format(table))
                return False
        required = {
            'supplier_form_template': ('template_code', 'template_type', 'status', 'category_id'),
            'supplier_form_template_version': ('template_id', 'version_no', 'schema_json', 'scoring_mode'),
            'supplier_form_response': ('response_no', 'process_id', 'template_version_id',
                                       'status', 'revision_no', 'total_score'),
            'supplier_form_answer': ('response_id', 'question_code', 'answer_text',
                                     'answer_number', 'score', 'is_knockout'),
        }
        for table, columns in required.items():
            actual = set(_columns(conn, table))
            missing = [c for c in columns if c not in actual]
            if missing:
                print('[v449 verify] FAIL: {0} 缺列 {1}'.format(table, missing))
                return False
        if _table_exists(conn, 'enum_values'):
            for enum_type_id, _, values in ENUMS:
                count = conn.execute(
                    'SELECT COUNT(*) FROM enum_values WHERE enum_type_id=?',
                    (enum_type_id,)).fetchone()[0]
                if count < len(values):
                    print('[v449 verify] FAIL: 枚举 {0} 值不足 {1}/{2}'.format(
                        enum_type_id, count, len(values)))
                    return False
        print('[v449 verify] PASS')
        return True
    finally:
        conn.close()