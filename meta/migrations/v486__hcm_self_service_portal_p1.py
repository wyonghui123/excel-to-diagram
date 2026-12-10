"""v486 — HCM 员工自助门户 P1：文档类型注册、表单 schema、签发快照与核验配置

依据:
  docs/specs/spec-hcm-self-service-portal-p1-2026-12-10.md §2 / §3 / §3.4 / P1-K19~K23

范围:
  1. person_documents 增 4 列（verify_code / template_code / source_request_id /
     issued_for_purpose）+ 2 个唯一索引（P1-K6 / K21 / K23）。
  2. service_catalog_items 增 payload_schema（P1-K20）。
  3. 播种 person_document_types 3 行（P1-K19 唯一真源）。
  4. 新增目录项 HR_INCOME_CERT / HR_EXIT_CERT；置 HR_QUALIFICATION_RENEWAL active；
     按 code 回填 4 个目录项的 payload_schema（已有非空值不覆盖）。
  5. enum_type cert_purpose（6 值）+ person_document_type_category/status（value_help 依赖）。
  6. control_parameter_defs 5 个 + 全局 control_parameter_values（§2.4）。
  7. control_parameter_defs.domain 值域补 document。

幂等:
  · 列：PRAGMA 检查后 ALTER；索引：CREATE ... IF NOT EXISTS。
  · 行：全部按业务键（code / enum_type_id+code / (tenant_id, code)）判存后插入。
  · domain CHECK：rebuild_table_with_checks 在值域一致时 no-op。

回滚:
  · 删除本迁移新增的目录项 / 文档类型 / 参数 / 枚举值；HR_QUALIFICATION_RENEWAL 还原 inactive。
  · 不回退列与索引（保留快照列，避免存量文档丢失 provenance）。
"""
import json
import sqlite3
from pathlib import Path

from meta.core.schema_generator import rebuild_table_with_checks
from meta.core.tenancy import DEFAULT_TENANT_ID

MIGRATION_NAME = 'v486__hcm_self_service_portal_p1'

DOCUMENT_COLUMNS = (
    ('verify_code', 'VARCHAR(32)'),
    ('template_code', 'VARCHAR(64)'),
    ('source_request_id', 'INTEGER'),
    ('issued_for_purpose', 'VARCHAR(64)'),
)

INDEXES = (
    ('uk_person_document_verify_code',
     'CREATE UNIQUE INDEX IF NOT EXISTS uk_person_document_verify_code '
     'ON person_documents (tenant_id, verify_code)'),
    ('uidx_person_document_source_request',
     'CREATE UNIQUE INDEX IF NOT EXISTS uidx_person_document_source_request '
     'ON person_documents (tenant_id, source_request_id)'),
)

DOCUMENT_TYPE_SEEDS = (
    ('employment_certificate', '在职证明', 'certificate', 'EC', 1,
     'employment_certificate.v1'),
    ('income_certificate', '收入证明', 'certificate', 'INC', 1,
     'income_certificate.v1'),
    ('exit_certificate', '离职证明', 'certificate', 'EXIT', None,
     'exit_certificate.v1'),
)

CATALOG_SEEDS = (
    (
        'HR_INCOME_CERT', '收入证明', 'active', 'medium', 1,
        '{"approver_roles": ["hr"]}',
        '员工自助申请收入证明，审批通过后由收入端口取数并生成证明文件',
    ),
    (
        'HR_EXIT_CERT', '离职证明', 'active', 'medium', 1,
        '{"approver_roles": ["hr"]}',
        '离职员工在窗口期内自助申请离职证明',
    ),
)

PAYLOAD_SCHEMAS = {
    'HR_EMPLOYMENT_CERT': {
        'version': 1,
        'fields': [
            {
                'key': 'purpose', 'label': '用途', 'type': 'enum',
                'required': True, 'enum_type': 'cert_purpose',
                'allow_other': True, 'other_key': 'purpose_note',
            },
            {
                'key': 'purpose_note', 'label': '用途说明', 'type': 'string',
                'max_length': 64,
                'required_when': {'field': 'purpose', 'eq': 'other'},
            },
            {
                'key': 'recipient', 'label': '接收单位', 'type': 'string',
                'max_length': 128,
            },
            {
                'key': 'language', 'label': '语言', 'type': 'enum',
                'enum': ['zh', 'en'], 'default': 'zh',
            },
        ],
    },
    'HR_INCOME_CERT': {
        'version': 1,
        'fields': [
            {
                'key': 'period_start', 'label': '起始日期', 'type': 'date',
                'required': True,
            },
            {
                'key': 'period_end', 'label': '截止日期', 'type': 'date',
                'required': True,
            },
            {
                'key': 'purpose', 'label': '用途', 'type': 'enum',
                'required': True, 'enum_type': 'cert_purpose',
                'allow_other': True, 'other_key': 'purpose_note',
            },
            {
                'key': 'purpose_note', 'label': '用途说明', 'type': 'string',
                'max_length': 64,
                'required_when': {'field': 'purpose', 'eq': 'other'},
            },
            {
                'key': 'language', 'label': '语言', 'type': 'enum',
                'enum': ['zh', 'en'], 'default': 'zh',
            },
        ],
    },
    'HR_EXIT_CERT': {
        'version': 1,
        'fields': [
            {
                'key': 'purpose', 'label': '用途', 'type': 'enum',
                'required': True, 'enum_type': 'cert_purpose',
                'allow_other': True, 'other_key': 'purpose_note',
            },
            {
                'key': 'purpose_note', 'label': '用途说明', 'type': 'string',
                'max_length': 64,
                'required_when': {'field': 'purpose', 'eq': 'other'},
            },
            {
                'key': 'language', 'label': '语言', 'type': 'enum',
                'enum': ['zh', 'en'], 'default': 'zh',
            },
        ],
    },
    'HR_QUALIFICATION_RENEWAL': {
        'version': 1,
        'fields': [
            {
                'key': 'holding_id', 'label': '资质持有记录', 'type': 'ref',
                'required': True, 'target_bo': 'qualification_holding',
                'display_field': 'certificate_no',
            },
            {
                'key': 'certificate_no', 'label': '证书编号', 'type': 'string',
                'max_length': 64,
            },
            {
                'key': 'issue_date', 'label': '发证日期', 'type': 'date',
                'required': True,
            },
            {
                'key': 'expiry_date', 'label': '到期日期', 'type': 'date',
                'required': True,
            },
            {
                'key': 'level', 'label': '等级', 'type': 'string',
                'max_length': 32,
            },
            {
                'key': 'evidence_ref', 'label': '证据文件', 'type': 'string',
                'required': True, 'max_length': 256,
                'pattern': (r'^(?:(?:attachments|tenants/\d+/attachments)/'
                            r'\d{4}/\d{2}/[0-9a-f]{2}/[0-9a-f]{64}'
                            r'|self/\d+/\d+/\d{6}/[0-9a-f]{32}\.'
                            r'(?:pdf|jpg|jpeg|png))$'),
            },
        ],
    },
}

ENUMS = (
    ('cert_purpose', '证明用途', (
        ('housing_fund', '公积金', 'Housing Fund'),
        ('visa', '签证', 'Visa'),
        ('rental', '租房', 'Rental'),
        ('schooling', '子女入学', 'Schooling'),
        ('background_check', '背景调查', 'Background Check'),
        ('other', '其他', 'Other'),
    )),
    ('person_document_type_category', '文档类型分类', (
        ('certificate', '证明', 'Certificate'),
        ('contract', '合同', 'Contract'),
        ('other', '其他', 'Other'),
    )),
    ('person_document_type_status', '文档类型状态', (
        ('active', '启用', 'Active'),
        ('inactive', '停用', 'Inactive'),
    )),
)

#: (code, name, domain, value_type, default_value, description)
PARAM_DEFS = (
    ('hcm.exit_cert.window_days', '离职证明申请窗口(天)', 'platform', 'int',
     '365', '离职员工可申请离职证明的天数窗口（自离职日起；0=关闭）'),
    ('hcm.income_cert.provider', '收入证明数据源', 'platform', 'string',
     'none', '收入证明取数提供方；none=未接入（目录不可用）'),
    ('hcm.cert_render.mode', '证明渲染模式', 'platform', 'string',
     'watermark', '证明渲染模式；legacy=回落 P0 纯 HTML（仅故障期）'),
    ('document.seal.provider', '电子章提供方', 'document', 'string',
     'none', '通用电子签章端口实现；none=不盖章'),
    ('document.verify.base_url', '文档核验地址', 'document', 'string',
     '', '公开核验页基础地址（二维码 URL）；为空拒绝出证'),
)

DOMAIN_VALUES = ['sales', 'procurement', 'inventory', 'tolerance', 'platform',
                 'demand', 'billing', 'document']

_CATALOG_COLUMNS = ('code', 'name', 'status', 'default_priority',
                    'requires_approval', 'approval_policy', 'description')


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute(
        "SELECT type FROM sqlite_master WHERE name = ?", (name,)).fetchone()
    return bool(row) and row[0] == 'table'


def _columns(conn: sqlite3.Connection, table: str) -> set:
    return {row[1] for row in conn.execute(
        'PRAGMA table_info({0})'.format(table)).fetchall()}


def _ensure_columns(conn: sqlite3.Connection) -> int:
    if not _table_exists(conn, 'person_documents'):
        print('  - [SKIP] person_documents 不存在')
        return 0
    existing = _columns(conn, 'person_documents')
    added = 0
    for name, ddl in DOCUMENT_COLUMNS:
        if name in existing:
            continue
        conn.execute('ALTER TABLE person_documents ADD COLUMN {0} {1}'.format(
            name, ddl))
        print('  + ALTER person_documents ADD {0}'.format(name))
        added += 1
    return added


def _ensure_catalog_column(conn: sqlite3.Connection) -> int:
    if not _table_exists(conn, 'service_catalog_items'):
        print('  - [SKIP] service_catalog_items 不存在')
        return 0
    if 'payload_schema' in _columns(conn, 'service_catalog_items'):
        return 0
    conn.execute('ALTER TABLE service_catalog_items ADD COLUMN payload_schema TEXT')
    print('  + ALTER service_catalog_items ADD payload_schema')
    return 1


def _ensure_indexes(conn: sqlite3.Connection) -> int:
    if not _table_exists(conn, 'person_documents'):
        return 0
    created = 0
    for _name, sql in INDEXES:
        conn.execute(sql)
        created += 1
    return created


def _seed_document_types(conn: sqlite3.Connection) -> int:
    if not _table_exists(conn, 'person_document_types'):
        print('  - [SKIP] person_document_types 不存在')
        return 0
    inserted = 0
    for (code, name, category, prefix, months, template_code) in DOCUMENT_TYPE_SEEDS:
        if conn.execute(
                'SELECT 1 FROM person_document_types '
                'WHERE tenant_id = ? AND code = ?',
                (DEFAULT_TENANT_ID, code)).fetchone():
            continue
        conn.execute(
            'INSERT INTO person_document_types '
            '(tenant_id, code, name, category, number_prefix, validity_months, '
            ' template_code, is_self_service, status, created_at, updated_at) '
            "VALUES (?, ?, ?, ?, ?, ?, ?, 1, 'active', datetime('now'), "
            "datetime('now'))",
            (DEFAULT_TENANT_ID, code, name, category, prefix, months,
             template_code))
        print('  + INSERT person_document_type {0}'.format(code))
        inserted += 1
    return inserted


def _seed_catalog(conn: sqlite3.Connection) -> int:
    if not _table_exists(conn, 'service_catalog_items'):
        return 0
    inserted = 0
    placeholders = ', '.join('?' * len(_CATALOG_COLUMNS))
    for row in CATALOG_SEEDS:
        cur = conn.execute(
            'INSERT INTO service_catalog_items (tenant_id, {cols}) '
            'SELECT ?, {ph} WHERE NOT EXISTS ('
            'SELECT 1 FROM service_catalog_items WHERE tenant_id = ? AND code = ?)'
            .format(cols=', '.join(_CATALOG_COLUMNS), ph=placeholders),
            (DEFAULT_TENANT_ID,) + row + (DEFAULT_TENANT_ID, row[0]))
        if cur.rowcount:
            print('  + INSERT catalog {0}'.format(row[0]))
            inserted += cur.rowcount
    return inserted


def _activate_renewal(conn: sqlite3.Connection) -> int:
    if not _table_exists(conn, 'service_catalog_items'):
        return 0
    cur = conn.execute(
        "UPDATE service_catalog_items SET status = 'active', updated_at = datetime('now') "
        "WHERE tenant_id = ? AND code = 'HR_QUALIFICATION_RENEWAL' "
        "AND status = 'inactive'", (DEFAULT_TENANT_ID,))
    if cur.rowcount:
        print('  ~ UPDATE HR_QUALIFICATION_RENEWAL -> active')
    return cur.rowcount


def _backfill_payload_schema(conn: sqlite3.Connection) -> int:
    if not _table_exists(conn, 'service_catalog_items'):
        return 0
    if 'payload_schema' not in _columns(conn, 'service_catalog_items'):
        return 0
    updated = 0
    for code, schema in PAYLOAD_SCHEMAS.items():
        payload = json.dumps(schema, ensure_ascii=False, sort_keys=True)
        cur = conn.execute(
            'UPDATE service_catalog_items SET payload_schema = ?, '
            "updated_at = datetime('now') "
            'WHERE tenant_id = ? AND code = ? '
            "AND (payload_schema IS NULL OR TRIM(payload_schema) = '')",
            (payload, DEFAULT_TENANT_ID, code))
        if cur.rowcount:
            print('  ~ UPDATE payload_schema {0}'.format(code))
            updated += cur.rowcount
    return updated


def _seed_enums(conn: sqlite3.Connection) -> int:
    if not (_table_exists(conn, 'enum_types') and _table_exists(conn, 'enum_values')):
        print('  - [SKIP] enum_types / enum_values 不存在')
        return 0
    inserted = 0
    for enum_type_id, enum_name, values in ENUMS:
        if not conn.execute(
                'SELECT 1 FROM enum_types WHERE id = ?',
                (enum_type_id,)).fetchone():
            conn.execute(
                'INSERT INTO enum_types (id, name, category, mutability, '
                'dimension_schema, description, created_at) '
                "VALUES (?, ?, 'business', 'extensible', NULL, ?, datetime('now'))",
                (enum_type_id, enum_name, enum_name))
            print('  + INSERT enum_type {0}'.format(enum_type_id))
            inserted += 1
        for sort_order, (code, name, name_en) in enumerate(values, start=1):
            if conn.execute(
                    'SELECT 1 FROM enum_values WHERE enum_type_id = ? AND code = ?',
                    (enum_type_id, code)).fetchone():
                continue
            conn.execute(
                'INSERT INTO enum_values (enum_type_id, code, name, name_en, '
                'sort_order, is_active, is_system, created_at) '
                "VALUES (?, ?, ?, ?, ?, 1, 0, datetime('now'))",
                (enum_type_id, code, name, name_en, sort_order))
            inserted += 1
    return inserted


def _seed_parameters(conn: sqlite3.Connection) -> int:
    if not _table_exists(conn, 'control_parameter_defs'):
        print('  - [SKIP] control_parameter_defs 不存在')
        return 0
    inserted = 0
    for code, name, domain, value_type, default_value, desc in PARAM_DEFS:
        row = conn.execute(
            'SELECT id FROM control_parameter_defs WHERE tenant_id = ? AND code = ?',
            (DEFAULT_TENANT_ID, code)).fetchone()
        if row:
            conn.execute(
                'UPDATE control_parameter_defs SET name = ?, domain = ?, '
                'value_type = ?, default_value = ?, description = ?, status = ? '
                "WHERE id = ?",
                (name, domain, value_type, default_value, desc, 'active', row[0]))
            param_id = row[0]
        else:
            cur = conn.execute(
                'INSERT INTO control_parameter_defs '
                '(tenant_id, code, name, domain, value_type, target_bo, '
                ' default_value, status, description, created_at) '
                "VALUES (?, ?, ?, ?, ?, NULL, ?, 'active', ?, datetime('now'))",
                (DEFAULT_TENANT_ID, code, name, domain, value_type,
                 default_value, desc))
            param_id = cur.lastrowid
            print('  + INSERT param def {0}'.format(code))
            inserted += 1
        if _table_exists(conn, 'control_parameter_values'):
            if not conn.execute(
                    'SELECT 1 FROM control_parameter_values '
                    'WHERE control_parameter_id = ? AND org_id IS NULL '
                    'AND specificity_rank = 100',
                    (param_id,)).fetchone():
                conn.execute(
                    'INSERT INTO control_parameter_values '
                    '(control_parameter_id, org_id, document_type_id, '
                    ' line_type_id, item_group_id, specificity_rank, value, '
                    ' status, created_at) '
                    "VALUES (?, NULL, NULL, NULL, NULL, 100, ?, 'active', "
                    "datetime('now'))",
                    (param_id, default_value))
    return inserted


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v486] DB 不存在: %s' % db_path)
        return False

    print('[v486] 开始: HCM 门户 P1（类型注册 / 表单 schema / 快照列 / 核验配置）')
    # domain 值域先补齐，后续 document.* 参数才可写入
    if rebuild_table_with_checks(
            str(db_path), 'control_parameter_defs', {'domain': DOMAIN_VALUES}):
        print('  - [REBUILD] control_parameter_defs.domain 已补 document')

    conn = sqlite3.connect(str(db_path))
    try:
        _ensure_columns(conn)
        _ensure_catalog_column(conn)
        _ensure_indexes(conn)
        _seed_document_types(conn)
        _seed_catalog(conn)
        _activate_renewal(conn)
        _backfill_payload_schema(conn)
        _seed_enums(conn)
        _seed_parameters(conn)
        conn.commit()
        print('[v486] 迁移提交完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v486] 失败: %s' % exc)
        raise
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v486 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path))
    try:
        cols = _columns(conn, 'person_documents')
        missing = [name for name, _ in DOCUMENT_COLUMNS if name not in cols]
        if missing:
            print('[v486 verify] FAIL: person_documents 缺列 %s' % missing)
            return False
        if 'payload_schema' not in _columns(conn, 'service_catalog_items'):
            print('[v486 verify] FAIL: service_catalog_items 缺 payload_schema')
            return False
        count = conn.execute(
            'SELECT COUNT(*) FROM person_document_types WHERE tenant_id = ?',
            (DEFAULT_TENANT_ID,)).fetchone()[0]
        if count < len(DOCUMENT_TYPE_SEEDS):
            print('[v486 verify] FAIL: person_document_types seed 不足 (%s)' % count)
            return False
        catalog = conn.execute(
            "SELECT COUNT(*) FROM service_catalog_items WHERE tenant_id = ? "
            "AND code IN ('HR_INCOME_CERT', 'HR_EXIT_CERT') AND status = 'active'",
            (DEFAULT_TENANT_ID,)).fetchone()[0]
        if catalog < 2:
            print('[v486 verify] FAIL: 新目录项未激活')
            return False
        params = conn.execute(
            'SELECT COUNT(*) FROM control_parameter_defs WHERE tenant_id = ? '
            'AND code IN (%s)' % ','.join('?' * len(PARAM_DEFS)),
            (DEFAULT_TENANT_ID,) + tuple(p[0] for p in PARAM_DEFS)).fetchone()[0]
        if params < len(PARAM_DEFS):
            print('[v486 verify] FAIL: 控制参数 seed 不足')
            return False
    finally:
        conn.close()
    print('[v486 verify] OK')
    return True


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v486 rollback] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(
            "DELETE FROM service_catalog_items WHERE tenant_id = ? "
            "AND code IN ('HR_INCOME_CERT', 'HR_EXIT_CERT')",
            (DEFAULT_TENANT_ID,))
        conn.execute(
            "UPDATE service_catalog_items SET status = 'inactive' "
            "WHERE tenant_id = ? AND code = 'HR_QUALIFICATION_RENEWAL'",
            (DEFAULT_TENANT_ID,))
        conn.execute(
            'UPDATE service_catalog_items SET payload_schema = NULL '
            'WHERE tenant_id = ? AND code IN (%s)'
            % ','.join('?' * len(PAYLOAD_SCHEMAS)),
            (DEFAULT_TENANT_ID,) + tuple(PAYLOAD_SCHEMAS))
        conn.execute(
            'DELETE FROM person_document_types WHERE tenant_id = ? AND code IN (%s)'
            % ','.join('?' * len(DOCUMENT_TYPE_SEEDS)),
            (DEFAULT_TENANT_ID,) + tuple(r[0] for r in DOCUMENT_TYPE_SEEDS))
        conn.execute(
            'DELETE FROM control_parameter_values WHERE control_parameter_id IN ('
            'SELECT id FROM control_parameter_defs WHERE tenant_id = ? AND code IN (%s))'
            % ','.join('?' * len(PARAM_DEFS)),
            (DEFAULT_TENANT_ID,) + tuple(p[0] for p in PARAM_DEFS))
        conn.execute(
            'DELETE FROM control_parameter_defs WHERE tenant_id = ? AND code IN (%s)'
            % ','.join('?' * len(PARAM_DEFS)),
            (DEFAULT_TENANT_ID,) + tuple(p[0] for p in PARAM_DEFS))
        for enum_type_id, _name, _values in ENUMS:
            conn.execute('DELETE FROM enum_values WHERE enum_type_id = ?',
                         (enum_type_id,))
            conn.execute('DELETE FROM enum_types WHERE id = ?', (enum_type_id,))
        conn.commit()
        print('[v486 rollback] 已回退 P1 seed；列与索引保留')
        return True
    finally:
        conn.close()