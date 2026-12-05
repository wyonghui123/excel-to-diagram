"""[v448 2026-12-04] 供应商生命周期核心表（流程 + 参与人）

依据:
  docs/specs/spec-supplier-lifecycle-object-model-2026-12-03.md v0.7 §19.3
  meta/schemas/supplier_lifecycle_process.yaml（列结构真源）
  meta/schemas/supplier_process_participant.yaml（列结构真源）

范围:
  1. supplier_lifecycle_process（聚合根，6 类流程共用单根，类型落 document_type_id）
  2. supplier_process_participant（业务参与人，role 不含 approver，A-06）
  3. 索引含 R-09 同 scope in-flight 部分唯一索引
  4. 种子：type_definitions 6 行 / number_sequences 6 条 / permissions 7 项 / control_parameter_defs 10 项

口径:
  · 不建流程类型表：类型由 type_definitions（seeds.types 6 行）承载；
  · 流程只产结论，不回写 vendor_account / party_relation；
  · 列结构以 meta/schemas/generated_schema.sql（sync_schema --dry-run）为准。

幂等: 表 / 索引 IF NOT EXISTS；种子按 code 先查后插。
回滚: DROP TABLE supplier_process_participant → supplier_lifecycle_process（种子按 code 手工清理）。
"""
import sqlite3
from pathlib import Path

PROCESS = 'supplier_lifecycle_process'
PARTICIPANT = 'supplier_process_participant'
SCOPE_BO = 'supplier_lifecycle_process'

# ---- 种子（与 YAML seeds 节一致，声明式唯一真源在 supplier_lifecycle_process.yaml） ----
# (code, name, pattern_code)
NUMBERINGS = (
    ('SR', '供应商引入申请编号'),
    ('RG', '供应商注册编号'),
    ('QL', '资格认定编号'),
    ('PF', '首选认定编号'),
    ('DQ', '淘汰流程编号'),
    ('CH', '变更流程编号'),
)
# (code, name, numbering_code, is_default) —— level 固定 header
TYPES = (
    ('request', '供应商引入申请', 'SR', 1),
    ('registration', '供应商注册', 'RG', 0),
    ('qualification', '资格认定/复评', 'QL', 0),
    ('preferred', '首选认定', 'PF', 0),
    ('disqualification', '淘汰', 'DQ', 0),
    ('change', '变更/重激活', 'CH', 0),
)
PERMISSIONS = (
    'supplier_lifecycle_process:view',
    'supplier_lifecycle_process:create',
    'supplier_lifecycle_process:update',
    'supplier_lifecycle_process:delete',
    'supplier_lifecycle_process:submit',
    'supplier_lifecycle_process:approve',
    'supplier_lifecycle_process:cancel',
)
CONTROL_PARAMETERS = (
    ('supplier.allow_self_request', '允许供应商自助提交请求'),
    ('supplier.allow_open_ended_qualification', '允许资格无到期日'),
    ('supplier.qualification_validity_months', '资格默认有效期（月）'),
    ('supplier.requalification_lead_days', '再认证提前天数'),
    ('supplier.requalification_cooldown_days', '淘汰后重新认证冷却期（天）'),
    ('supplier.require_qualification_for_sourcing', '寻源邀请强控资格'),
    ('supplier.require_qualification_for_contracting', '合同强控资格'),
    ('supplier.auto_preferred_after_qualification', '资格后自动建首选流程'),
    ('supplier.performance_review_threshold', '触发复评的绩效等级阈值'),
    ('supplier.registration_invite_valid_days', '注册邀请有效期（天）'),
)
# 枚举注册（与 YAML enum_values 一一对应，LINT-2 口径）
# (enum_type_id, enum_type_name, [(code, name, name_en), ...])
ENUMS = (
    ('supplier_lifecycle_process_status', '供应商生命周期流程状态', (
        ('draft', '草稿', 'draft'),
        ('invited', '已邀请', 'invited'),
        ('in_progress', '进行中', 'in_progress'),
        ('submitted', '已提交', 'submitted'),
        ('in_review', '审批中', 'in_review'),
        ('approved', '已批准', 'approved'),
        ('rejected', '已拒绝', 'rejected'),
        ('completed', '已完成', 'completed'),
        ('cancelled', '已取消', 'cancelled'),
        ('expired', '已失效', 'expired'),
    )),
    ('supplier_process_source', '供应商流程来源', (
        ('internal', '内部发起', 'internal'),
        ('supplier_self', '供应商自助', 'supplier_self'),
        ('import', '导入', 'import'),
        ('system', '系统自动', 'system'),
    )),
    ('supplier_process_reason_code', '供应商流程原因分类', (
        ('quality', '质量', 'quality'),
        ('compliance', '合规', 'compliance'),
        ('risk', '风险', 'risk'),
        ('fraud', '欺诈', 'fraud'),
        ('performance', '绩效', 'performance'),
        ('supplier_exit', '供应商退出', 'supplier_exit'),
        ('other', '其他', 'other'),
    )),
    ('supplier_process_change_type', '供应商变更类型', (
        ('contact', '联系人', 'contact'),
        ('address', '地址', 'address'),
        ('bank', '银行账户', 'bank'),
        ('tax', '税务信息', 'tax'),
        ('legal_name', '法定名称', 'legal_name'),
        ('category_add', '新增品类', 'category_add'),
        ('category_remove', '删除品类', 'category_remove'),
        ('reactivate', '重新激活', 'reactivate'),
    )),
    ('supplier_process_decision', '供应商流程结论', (
        ('none', '未结论', 'none'),
        ('registered', '已注册', 'registered'),
        ('qualified', '合格', 'qualified'),
        ('conditionally_qualified', '有条件合格', 'conditionally_qualified'),
        ('not_qualified', '不合格', 'not_qualified'),
        ('preferred', '首选', 'preferred'),
        ('disqualified', '已淘汰', 'disqualified'),
        ('approved', '通过', 'approved'),
        ('rejected', '拒绝', 'rejected'),
    )),
    ('supplier_process_approval_status', '供应商流程审批状态', (
        ('not_required', '无需审批', 'not_required'),
        ('pending', '审批中', 'pending'),
        ('approved', '已批准', 'approved'),
        ('rejected', '已拒绝', 'rejected'),
    )),
    ('supplier_process_participant_role', '供应商流程参与角色', (
        ('supplier_contact', '供应商联系人', 'supplier_contact'),
        ('reviewer', '评审人', 'reviewer'),
        ('owner', '负责人', 'owner'),
        ('observer', '观察者', 'observer'),
    )),
)

DDL_PROCESS = """
CREATE TABLE IF NOT EXISTS supplier_lifecycle_process (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    process_no VARCHAR(40) NOT NULL,
    document_type_id INTEGER NOT NULL,
    status VARCHAR(200) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'invited', 'in_progress', 'submitted', 'in_review', 'approved', 'rejected', 'completed', 'cancelled', 'expired')),
    subject_party_id INTEGER,
    relation_id INTEGER,
    vendor_account_id INTEGER,
    category_id INTEGER,
    org_id INTEGER NOT NULL,
    site_id INTEGER,
    parent_process_id INTEGER,
    source VARCHAR(200) NOT NULL DEFAULT 'internal' CHECK (source IN ('internal', 'supplier_self', 'import', 'system')),
    owner_user_id INTEGER,
    reason TEXT,
    reason_code VARCHAR(200) CHECK (reason_code IN ('quality', 'compliance', 'risk', 'fraud', 'performance', 'supplier_exit', 'other')),
    change_type VARCHAR(200) CHECK (change_type IN ('contact', 'address', 'bank', 'tax', 'legal_name', 'category_add', 'category_remove', 'reactivate')),
    decision VARCHAR(200) NOT NULL DEFAULT 'none' CHECK (decision IN ('none', 'registered', 'qualified', 'conditionally_qualified', 'not_qualified', 'preferred', 'disqualified', 'approved', 'rejected')),
    decision_note TEXT,
    conditions TEXT,
    valid_from DATETIME,
    valid_to DATETIME,
    approval_status VARCHAR(200) NOT NULL DEFAULT 'not_required' CHECK (approval_status IN ('not_required', 'pending', 'approved', 'rejected')),
    submitted_at DATETIME,
    decided_at DATETIME,
    closed_at DATETIME,
    error_log TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, process_no)
)
"""

DDL_PARTICIPANT = """
CREATE TABLE IF NOT EXISTS supplier_process_participant (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    process_id INTEGER NOT NULL,
    party_id INTEGER NOT NULL,
    user_id INTEGER,
    role VARCHAR(200) NOT NULL DEFAULT 'observer' CHECK (role IN ('supplier_contact', 'reviewer', 'owner', 'observer')),
    is_primary INTEGER NOT NULL DEFAULT 0,
    notified_at DATETIME,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (process_id) REFERENCES supplier_lifecycle_process(id),
    FOREIGN KEY (party_id) REFERENCES parties(id),
    FOREIGN KEY (user_id) REFERENCES users(id)
)
"""

INDEXES = [
    # supplier_lifecycle_process
    'CREATE UNIQUE INDEX IF NOT EXISTS idx_supplier_lifecycle_process_process_no ON supplier_lifecycle_process(tenant_id, process_no)',
    'CREATE INDEX IF NOT EXISTS idx_supplier_lifecycle_process_status_document_type_id ON supplier_lifecycle_process(status, document_type_id)',
    'CREATE INDEX IF NOT EXISTS idx_supplier_lifecycle_process_relation_id_created_at ON supplier_lifecycle_process(relation_id, created_at)',
    'CREATE INDEX IF NOT EXISTS idx_supplier_lifecycle_process_subject_party_id ON supplier_lifecycle_process(subject_party_id)',
    'CREATE INDEX IF NOT EXISTS idx_supplier_lifecycle_process_category_id_org_id_status ON supplier_lifecycle_process(category_id, org_id, status)',
    'CREATE INDEX IF NOT EXISTS idx_supplier_lifecycle_process_owner_user_id_status ON supplier_lifecycle_process(owner_user_id, status)',
    'CREATE INDEX IF NOT EXISTS idx_supplier_lifecycle_process_parent_process_id ON supplier_lifecycle_process(parent_process_id)',
    # R-09：同 scope 仅一条 in-flight 流程
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_supplier_process_inflight_scope ON supplier_lifecycle_process(tenant_id, relation_id, document_type_id, COALESCE(change_type, ''), category_id, COALESCE(org_id, 0), COALESCE(site_id, 0)) WHERE status NOT IN ('completed','rejected','cancelled')",
    'CREATE INDEX IF NOT EXISTS idx_supplier_lifecycle_process_tenant ON supplier_lifecycle_process(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_supplier_lifecycle_process_uid ON supplier_lifecycle_process(uid)',
    # supplier_process_participant
    'CREATE INDEX IF NOT EXISTS idx_supplier_process_participant_user_id ON supplier_process_participant(user_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_supplier_process_participant ON supplier_process_participant(tenant_id, process_id, party_id, role)',
    'CREATE INDEX IF NOT EXISTS idx_supplier_participant_process ON supplier_process_participant(process_id)',
    'CREATE INDEX IF NOT EXISTS idx_supplier_participant_party ON supplier_process_participant(party_id)',
    'CREATE INDEX IF NOT EXISTS idx_supplier_process_participant_id ON supplier_process_participant(id)',
    'CREATE INDEX IF NOT EXISTS idx_supplier_process_participant_tenant ON supplier_process_participant(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_supplier_process_participant_uid ON supplier_process_participant(uid)',
]


def _table_exists(conn, name):
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone()
    return row is not None


def _columns(conn, table):
    return [row[1] for row in conn.execute('PRAGMA table_info({0})'.format(table)).fetchall()]


def _seed(conn):
    """编号 / 类型 / 权限 / 控制参数（create-only，按 code 幂等）。"""
    seq_ids = {}
    if _table_exists(conn, 'number_sequences'):
        for code, name in NUMBERINGS:
            row = conn.execute(
                'SELECT id FROM number_sequences WHERE code=?', (code,)).fetchone()
            if row:
                seq_ids[code] = row[0]
                continue
            cur = conn.execute(
                'INSERT INTO number_sequences (code, name, pattern, date_field, '
                "start_value, on_exhaust, status) VALUES (?, ?, ?, 'created_at', 1, 'error', 'active')",
                (code, name, '{0}-{{DATE:yyyy}}-{{SEQ:6}}'.format(code)))
            seq_ids[code] = cur.lastrowid
            print('  + INSERT number_sequence {0}'.format(code))

    if _table_exists(conn, 'type_definitions'):
        for code, name, numbering, is_default in TYPES:
            exists = conn.execute(
                "SELECT 1 FROM type_definitions WHERE scope_bo=? AND level='header' AND code=?",
                (SCOPE_BO, code)).fetchone()
            if exists:
                continue
            conn.execute(
                'INSERT INTO type_definitions (scope_bo, level, code, name, status, '
                'is_default, number_sequence_id) '
                "VALUES (?, 'header', ?, ?, 'active', ?, ?)",
                (SCOPE_BO, code, name, is_default, seq_ids.get(numbering)))
            print('  + INSERT type {0}'.format(code))

    if _table_exists(conn, 'permissions'):
        for code in PERMISSIONS:
            if conn.execute('SELECT 1 FROM permissions WHERE code=?', (code,)).fetchone():
                continue
            conn.execute('INSERT INTO permissions (code, name) VALUES (?, ?)', (code, code))
            print('  + INSERT permission {0}'.format(code))

    if _table_exists(conn, 'control_parameter_defs'):
        for code, name in CONTROL_PARAMETERS:
            if conn.execute('SELECT 1 FROM control_parameter_defs WHERE code=?', (code,)).fetchone():
                continue
            conn.execute(
                'INSERT INTO control_parameter_defs (code, name, domain, target_bo) '
                'VALUES (?, ?, ?, ?)', (code, name, 'procurement', SCOPE_BO))
            print('  + INSERT control_parameter {0}'.format(code))


def _do_enums(conn):
    """注册 7 个状态/角色枚举（create-only，按 enum_type_id + code 幂等）。"""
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
        print('[v448] DB 不存在: {0}'.format(db_path))
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        print('[v448] 开始: 供应商生命周期核心表 + 种子')
        conn.execute(DDL_PROCESS)
        conn.execute(DDL_PARTICIPANT)
        for sql in INDEXES:
            conn.execute(sql)
        _seed(conn)
        _do_enums(conn)
        conn.commit()
        print('[v448] 迁移提交完成')
        return True
    except Exception as e:
        conn.rollback()
        print('[v448] 失败: {0}'.format(e))
        raise
    finally:
        conn.close()


def verify(db_path: Path) -> bool:
    if not db_path.exists():
        print('[v448 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        for table in (PROCESS, PARTICIPANT):
            if not _table_exists(conn, table):
                print('[v448 verify] FAIL: 缺表 {0}'.format(table))
                return False
        required = {
            PROCESS: ('process_no', 'document_type_id', 'status', 'decision',
                      'approval_status', 'conditions', 'error_log', 'tenant_id'),
            PARTICIPANT: ('process_id', 'party_id', 'user_id', 'role', 'is_primary'),
        }
        for table, columns in required.items():
            actual = set(_columns(conn, table))
            missing = [c for c in columns if c not in actual]
            if missing:
                print('[v448 verify] FAIL: {0} 缺列 {1}'.format(table, missing))
                return False
        # 种子校验（表不存在时跳过，兼容平台精简库）
        if _table_exists(conn, 'type_definitions'):
            count = conn.execute(
                'SELECT COUNT(*) FROM type_definitions WHERE scope_bo=?',
                (SCOPE_BO,)).fetchone()[0]
            if count < len(TYPES):
                print('[v448 verify] FAIL: 类型种子不足 {0}/{1}'.format(count, len(TYPES)))
                return False
        if _table_exists(conn, 'number_sequences'):
            for code, _ in NUMBERINGS:
                if not conn.execute(
                        'SELECT 1 FROM number_sequences WHERE code=?', (code,)).fetchone():
                    print('[v448 verify] FAIL: 缺编号序列 {0}'.format(code))
                    return False
        if _table_exists(conn, 'enum_values'):
            for enum_type_id, _, values in ENUMS:
                count = conn.execute(
                    'SELECT COUNT(*) FROM enum_values WHERE enum_type_id=?',
                    (enum_type_id,)).fetchone()[0]
                if count < len(values):
                    print('[v448 verify] FAIL: 枚举 {0} 值不足 {1}/{2}'.format(
                        enum_type_id, count, len(values)))
                    return False
        print('[v448 verify] PASS')
        return True
    finally:
        conn.close()