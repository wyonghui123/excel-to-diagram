# -*- coding: utf-8 -*-
"""[K9a 2026-11-20] 服务案例与 GRC 案例类型种子

依据:
  docs/specs/spec-platform-case-2026-11-19/spec-k9-service-case-draft.md §4 / §13.1

范围:
  1. enum_types + enum_values: CASE_COMPLAINT_REASON（8 值）/ CASE_FINDING_REASON（6 值）
  2. control_parameter_defs: case.severity.critical_threshold=5 /
     case.severity.major_threshold=4（严重度阈值唯一事实，不写进 config / 代码）
  3. case_types: CUSTOMER_COMPLAINT / AUDIT_FINDING / CONTROL_DEFICIENCY
     （reason_enum_type_id / number_sequence_id 按 code 查 id，不写死数字）

不新增表 / 列 / 权限码 / 菜单；held 规则键由 case_hold_bridge 常量声明，holds 表无规则目录约束。

审批口径:
  只播种「是否审」的 approval_action_codes / approval_rules；
  「谁审」仍由 approval_policies + tasks 决定，未配置时运行期 fail-closed。
  CUSTOMER_COMPLAINT 的 approval_action_codes 只含 recall（risk_accept 不在该类型
  allowed_action_codes 内，L7 禁止其出现在审批动作中）。

幂等: 逐行先查后用；重复执行打印 [SKIP]。
回滚: cases 引用任一类型时拒绝；否则删类型 / 枚举 / 控制参数（不动 CASE_NO 序列）。
"""

import json
import sqlite3
import sys
from pathlib import Path

MIGRATION_NAME = 'v322__case_service_grc_types'

# ────────────────────────────────────────────
# 种子
# ────────────────────────────────────────────

ENUMS = (
    {
        'id': 'CASE_COMPLAINT_REASON',
        'name': '客户投诉原因',
        'description': '客户投诉原因码（cases.reason_code / case_actions.reason_code 取值）',
        'values': (
            ('QUALITY', '质量不合格', 'Quality'),
            ('DAMAGE', '破损', 'Damage'),
            ('WRONG_ITEM', '错发', 'Wrong Item'),
            ('SHORT', '短收', 'Short'),
            ('LATE', '迟交', 'Late'),
            ('MALFUNCTION', '功能故障', 'Malfunction'),
            ('DOC_MISMATCH', '单证不符', 'Doc Mismatch'),
            ('OTHER', '其他', 'Other'),
        ),
    },
    {
        'id': 'CASE_FINDING_REASON',
        'name': '审计与控制发现原因',
        'description': 'GRC 发现原因码（审计发现 / 控制缺陷）',
        'values': (
            ('CONTROL_FAILURE', '控制失效', 'Control Failure'),
            ('POLICY_VIOLATION', '政策违规', 'Policy Violation'),
            ('SOD_CONFLICT', '职责冲突', 'SoD Conflict'),
            ('AUDIT_OBSERVATION', '审计观察', 'Audit Observation'),
            ('REGULATORY', '监管要求', 'Regulatory'),
            ('OTHER', '其他', 'Other'),
        ),
    },
)

#: (code, name, default_value, description)
CONTROL_PARAMETERS = (
    ('case.severity.critical_threshold', '案例严重度 critical 阈值', '5',
     'impact + urgency ≥ 该值 → critical（1..3 各维，缺参数回落 default_severity）'),
    ('case.severity.major_threshold', '案例严重度 major 阈值', '4',
     'impact + urgency ≥ 该值 → major，否则 minor'),
)

#: 3 个类型；reason_enum / sequence 按 code 查 id
CASE_TYPES = (
    {
        'code': 'CUSTOMER_COMPLAINT',
        'name': '客户投诉',
        'domain': 'service',
        'source_object_types': ['service_request', 'sales_order', 'delivery'],
        'default_severity': 'major',
        'stages': ['triage', 'containment', 'investigation',
                   'disposition', 'execution', 'verification'],
        'reason_enum_type_id': 'CASE_COMPLAINT_REASON',
        'defect_enum_type_id': None,
        'allowed_action_codes': [
            'accept', 'credit_only', 'replace', 'repair', 'recall', 'quarantine',
            'corrective_action', 'preventive_action',
        ],
        'default_action_by_reason': {
            'QUALITY': 'repair',
            'MALFUNCTION': 'repair',
            'DAMAGE': 'replace',
            'WRONG_ITEM': 'replace',
            'SHORT': 'replace',
            'OTHER': 'accept',
        },
        'liability_mode': 'required',
        'liability_party_types': ['customer', 'supplier', 'carrier', 'internal'],
        'approval_action_codes': ['recall'],
        'approval_rules': [{'action_code': 'replace', 'min_amount': 2000}],
        'due_days': 15,
        'action_due_days': 5,
        'verification_days': 10,
        'close_requires_verification': 1,
        'close_evidence_required': 1,
        'sort_order': 20,
        'description': '客户投诉（服务案例）：受理层 service_requests 单向开案；'
                       '责任方必填；补发 / 维修 / 召回 / 隔离；召回恒需审批，'
                       '补发金额 ≥2000 需审批。',
    },
    {
        'code': 'AUDIT_FINDING',
        'name': '审计发现',
        'domain': 'audit',
        'source_object_types': ['audit_engagement', 'manual'],
        'default_severity': 'major',
        'stages': ['triage', 'investigation', 'remediation', 'verification'],
        'reason_enum_type_id': 'CASE_FINDING_REASON',
        'defect_enum_type_id': None,
        'allowed_action_codes': [
            'corrective_action', 'preventive_action', 'risk_accept',
        ],
        'default_action_by_reason': {
            'CONTROL_FAILURE': 'corrective_action',
            'OTHER': 'corrective_action',
        },
        'liability_mode': 'none',
        'liability_party_types': [],
        'approval_action_codes': ['risk_accept'],
        'approval_rules': [],
        'due_days': 30,
        'action_due_days': 10,
        'verification_days': 30,
        'close_requires_verification': 1,
        'close_evidence_required': 1,
        'sort_order': 30,
        'description': 'GRC 审计发现：整改（纠正 / 预防）与风险接受；'
                       '风险接受恒需审批；无数量守恒语义，case_lines 可为空。',
    },
    {
        'code': 'CONTROL_DEFICIENCY',
        'name': '控制缺陷',
        'domain': 'compliance',
        'source_object_types': ['control_test', 'manual'],
        'default_severity': 'major',
        'stages': ['triage', 'investigation', 'remediation', 'verification'],
        'reason_enum_type_id': 'CASE_FINDING_REASON',
        'defect_enum_type_id': None,
        'allowed_action_codes': [
            'corrective_action', 'preventive_action', 'risk_accept',
            'compensating_control',
        ],
        'default_action_by_reason': {
            'CONTROL_FAILURE': 'corrective_action',
            'SOD_CONFLICT': 'compensating_control',
            'OTHER': 'corrective_action',
        },
        'liability_mode': 'none',
        'liability_party_types': [],
        'approval_action_codes': ['risk_accept'],
        'approval_rules': [],
        'due_days': 60,
        'action_due_days': 15,
        'verification_days': 90,
        'close_requires_verification': 1,
        'close_evidence_required': 1,
        'sort_order': 40,
        'description': 'GRC 控制缺陷：纠正 / 预防 / 补偿性控制 / 风险接受；'
                       'SoD 冲突默认补偿性控制；风险接受恒需审批。',
    },
)

CASE_TYPE_CODES = tuple(item['code'] for item in CASE_TYPES)
ENUM_IDS = tuple(item['id'] for item in ENUMS)
PARAM_CODES = tuple(item[0] for item in CONTROL_PARAMETERS)


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute(
        "SELECT type FROM sqlite_master WHERE name = ?", (name,)).fetchone()
    return bool(row) and row[0] == 'table'


# ────────────────────────────────────────────
# 种子写入
# ────────────────────────────────────────────

def _do_enums(conn: sqlite3.Connection) -> None:
    for enum in ENUMS:
        if conn.execute('SELECT 1 FROM enum_types WHERE id = ?',
                        (enum['id'],)).fetchone():
            print('  - [SKIP] 枚举类型 %s 已存在' % enum['id'])
        else:
            conn.execute(
                "INSERT INTO enum_types (id, name, category, mutability, "
                "dimension_schema, description, created_at) "
                "VALUES (?, ?, 'business', 'extensible', NULL, ?, datetime('now'))",
                (enum['id'], enum['name'], enum['description']))
            print('  - [NEW] 枚举类型 %s (%s)' % (enum['id'], enum['name']))

        created = 0
        for sort_order, (code, value_name, name_en) in enumerate(
                enum['values'], start=1):
            if conn.execute(
                    'SELECT 1 FROM enum_values WHERE enum_type_id=? AND code=?',
                    (enum['id'], code)).fetchone():
                continue
            conn.execute(
                "INSERT INTO enum_values (enum_type_id, code, name, name_en, "
                "sort_order, is_active, is_system, created_at) "
                "VALUES (?, ?, ?, ?, ?, 1, 0, datetime('now'))",
                (enum['id'], code, value_name, name_en, sort_order))
            created += 1
        print('  - [SUMMARY] 枚举值 %s: +%d 新增' % (enum['id'], created))


def _do_control_parameters(conn: sqlite3.Connection) -> None:
    for code, name, default_value, description in CONTROL_PARAMETERS:
        if conn.execute(
                'SELECT 1 FROM control_parameter_defs WHERE tenant_id=1 AND code=?',
                (code,)).fetchone():
            print('  - [SKIP] 控制参数 %s 已存在' % code)
            continue
        conn.execute(
            "INSERT INTO control_parameter_defs (code, name, domain, value_type, "
            "default_value, description, status, created_at, tenant_id) "
            "VALUES (?, ?, 'platform', 'int', ?, ?, 'active', datetime('now'), 1)",
            (code, name, default_value, description))
        print('  - [NEW] 控制参数 %s = %s' % (code, default_value))


def _sequence_id(conn: sqlite3.Connection):
    row = conn.execute(
        'SELECT id FROM number_sequences WHERE code = ?', ('CASE_NO',)).fetchone()
    if not row:
        raise RuntimeError('缺少 CASE_NO 编号序列（需先执行 v316）')
    return int(row[0])


def _do_case_types(conn: sqlite3.Connection) -> None:
    sequence_id = _sequence_id(conn)
    for spec in CASE_TYPES:
        if conn.execute(
                'SELECT 1 FROM case_types WHERE tenant_id=1 AND code=?',
                (spec['code'],)).fetchone():
            print('  - [SKIP] 案例类型 %s 已存在' % spec['code'])
            continue
        conn.execute(
            'INSERT INTO case_types (code, name, domain, source_object_types, '
            ' default_severity, stages, reason_enum_type_id, defect_enum_type_id, '
            ' allowed_action_codes, default_action_by_reason, liability_mode, '
            ' liability_party_types, approval_action_codes, approval_rules, '
            ' due_days, action_due_days, verification_days, '
            ' close_requires_verification, close_evidence_required, '
            ' workflow_key, workflow_version, number_sequence_id, config, '
            ' status, sort_order, description, tenant_id, created_at) '
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, "
            " NULL, NULL, ?, NULL, 'active', ?, ?, 1, datetime('now'))",
            (
                spec['code'], spec['name'], spec['domain'],
                json.dumps(spec['source_object_types'], ensure_ascii=False),
                spec['default_severity'],
                json.dumps(spec['stages'], ensure_ascii=False),
                spec['reason_enum_type_id'], spec['defect_enum_type_id'],
                json.dumps(spec['allowed_action_codes'], ensure_ascii=False),
                json.dumps(spec['default_action_by_reason'], ensure_ascii=False),
                spec['liability_mode'],
                json.dumps(spec['liability_party_types'], ensure_ascii=False),
                json.dumps(spec['approval_action_codes'], ensure_ascii=False),
                json.dumps(spec['approval_rules'], ensure_ascii=False),
                spec['due_days'], spec['action_due_days'],
                spec['verification_days'],
                spec['close_requires_verification'],
                spec['close_evidence_required'],
                sequence_id, spec['sort_order'], spec['description'],
            ))
        print('  - [NEW] 案例类型 %s' % spec['code'])


# ────────────────────────────────────────────
# migrate / verify / rollback
# ────────────────────────────────────────────

def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v322] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        print('[v322] 开始: 服务案例与 GRC 案例类型种子')
        conn.execute('BEGIN IMMEDIATE')
        for table in ('enum_types', 'enum_values', 'control_parameter_defs',
                      'case_types', 'number_sequences'):
            if not _table_exists(conn, table):
                raise RuntimeError('缺表 %s（需先执行 v316）' % table)
        _do_enums(conn)
        _do_control_parameters(conn)
        _do_case_types(conn)
        conn.commit()
        print('[v322] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v322] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def _verify_rows(conn: sqlite3.Connection) -> bool:
    ok = True
    for enum in ENUMS:
        if not conn.execute('SELECT 1 FROM enum_types WHERE id=?',
                            (enum['id'],)).fetchone():
            print('[v322 verify] FAIL: 缺枚举类型 %s' % enum['id'])
            ok = False
        codes = {r[0] for r in conn.execute(
            'SELECT code FROM enum_values WHERE enum_type_id=? AND is_active=1',
            (enum['id'],)).fetchall()}
        expected = {value[0] for value in enum['values']}
        if expected - codes:
            print('[v322 verify] FAIL: %s 缺枚举值 %s'
                  % (enum['id'], sorted(expected - codes)))
            ok = False

    for code, _name, default_value, _desc in CONTROL_PARAMETERS:
        row = conn.execute(
            'SELECT default_value, value_type FROM control_parameter_defs '
            'WHERE tenant_id=1 AND code=?', (code,)).fetchone()
        if not row:
            print('[v322 verify] FAIL: 缺控制参数 %s' % code)
            ok = False
        elif str(row[0]) != default_value or row[1] != 'int':
            print('[v322 verify] FAIL: 控制参数 %s default=%r type=%r'
                  % (code, row[0], row[1]))
            ok = False

    seq = conn.execute(
        'SELECT id FROM number_sequences WHERE code=?', ('CASE_NO',)).fetchone()
    sequence_id = seq[0] if seq else None
    for spec in CASE_TYPES:
        row = conn.execute(
            'SELECT reason_enum_type_id, number_sequence_id, status, '
            'allowed_action_codes FROM case_types WHERE tenant_id=1 AND code=?',
            (spec['code'],)).fetchone()
        if not row:
            print('[v322 verify] FAIL: 缺案例类型 %s' % spec['code'])
            ok = False
            continue
        if row[0] != spec['reason_enum_type_id']:
            print('[v322 verify] FAIL: %s reason_enum_type_id=%r'
                  % (spec['code'], row[0]))
            ok = False
        if sequence_id is not None and row[1] != sequence_id:
            print('[v322 verify] FAIL: %s number_sequence_id=%r'
                  % (spec['code'], row[1]))
            ok = False
        if row[2] != 'active':
            print('[v322 verify] FAIL: %s status=%r' % (spec['code'], row[2]))
            ok = False
        try:
            actions = json.loads(row[3] or '[]')
        except ValueError:
            actions = []
        if not actions:
            print('[v322 verify] FAIL: %s allowed_action_codes 不可解析或为空'
                  % spec['code'])
            ok = False
    return ok


def _verify_lint(conn: sqlite3.Connection) -> bool:
    """L1–L12 lint（执行器注册表不可用时只跳过 L12）。"""
    try:
        import meta.services.case_executors.case_service_grc  # noqa: F401
        from meta.core.case_kernel.executors import is_action_registered
        action_exists = is_action_registered
    except Exception:  # noqa: BLE001 - K9a 阶段执行器尚未落地
        action_exists = None

    from meta.core.case_kernel.config import CaseTypeConfig, lint_config

    def enum_type_exists(enum_type_id):
        return bool(conn.execute('SELECT 1 FROM enum_types WHERE id=?',
                                 (enum_type_id,)).fetchone())

    def enum_value_exists(enum_type_id, code):
        return bool(conn.execute(
            'SELECT 1 FROM enum_values WHERE enum_type_id=? AND code=? '
            'AND is_active=1', (enum_type_id, code)).fetchone())

    def sequence_exists(sequence_id):
        return bool(conn.execute(
            "SELECT 1 FROM number_sequences WHERE id=? AND status='active'",
            (sequence_id,)).fetchone())

    ok = True
    columns = (
        'id, tenant_id, code, name, domain, source_object_types, default_severity, '
        'stages, reason_enum_type_id, defect_enum_type_id, allowed_action_codes, '
        'default_action_by_reason, liability_mode, liability_party_types, '
        'approval_action_codes, approval_rules, due_days, action_due_days, '
        'verification_days, close_requires_verification, close_evidence_required, '
        'workflow_key, workflow_version, number_sequence_id, config, status, '
        'sort_order, description')
    for spec in CASE_TYPES:
        row = conn.execute(
            'SELECT %s FROM case_types WHERE tenant_id=1 AND code=?' % columns,
            (spec['code'],)).fetchone()
        if not row:
            continue
        keys = [part.strip() for part in columns.split(',')]
        try:
            cfg = CaseTypeConfig.from_row(dict(zip(keys, row)))
            lint_config(
                cfg,
                sequence_exists=sequence_exists,
                enum_type_exists=enum_type_exists,
                enum_value_exists=enum_value_exists,
                action_exists=action_exists,
            )
        except Exception as exc:  # noqa: BLE001
            print('[v322 verify] FAIL: %s lint 失败: %s' % (spec['code'], exc))
            ok = False
    return ok


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v322 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        ok = _verify_rows(conn)
        if ok:
            ok = _verify_lint(conn)
        print('[v322 verify]', 'PASS' if ok else 'FAIL')
        return ok
    finally:
        conn.close()


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v322 rollback] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        if _table_exists(conn, 'cases'):
            placeholders = ', '.join('?' for _ in CASE_TYPE_CODES)
            count = conn.execute(
                'SELECT COUNT(*) FROM cases WHERE case_type_code IN (%s)'
                % placeholders, CASE_TYPE_CODES).fetchone()[0]
            if count:
                print('[v322 rollback] REFUSED: cases 有 %d 行引用本迁移类型'
                      % count)
                return False
        conn.execute('BEGIN IMMEDIATE')
        for code in CASE_TYPE_CODES:
            conn.execute('DELETE FROM case_types WHERE tenant_id=1 AND code=?',
                         (code,))
        for enum in ENUMS:
            used = conn.execute(
                'SELECT COUNT(*) FROM case_types WHERE reason_enum_type_id=? '
                'OR defect_enum_type_id=?', (enum['id'], enum['id'])).fetchone()[0]
            if used:
                print('  - [SKIP] 枚举 %s 仍被 %d 个类型引用' % (enum['id'], used))
                continue
            conn.execute('DELETE FROM enum_values WHERE enum_type_id=?',
                         (enum['id'],))
            conn.execute('DELETE FROM enum_types WHERE id=?', (enum['id'],))
        for code in PARAM_CODES:
            conn.execute(
                'DELETE FROM control_parameter_defs WHERE tenant_id=1 AND code=?',
                (code,))
        conn.commit()
        print('[v322 rollback] 已删除 3 个案例类型、2 个枚举、2 个控制参数')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v322 rollback] 失败: %s' % exc)
        return False
    finally:
        conn.close()


downgrade = rollback


if __name__ == '__main__':
    _REPO_ROOT = Path(__file__).resolve().parents[2]
    if str(_REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(_REPO_ROOT))
    from meta.core.db_path import get_meta_db_path

    db = Path(sys.argv[1]) if len(sys.argv) > 1 and not sys.argv[1].startswith('-') \
        else Path(get_meta_db_path())
    print('DB: %s' % db)
    if '--verify' in sys.argv:
        sys.exit(0 if verify(db) else 1)
    if '--rollback' in sys.argv:
        sys.exit(0 if rollback(db) else 1)
    if not migrate(db):
        sys.exit(1)
    sys.exit(0 if verify(db) else 1)
