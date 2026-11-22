# -*- coding: utf-8 -*-
"""[P0-6 2026-11-22] 资产域维保 case 类型与故障码枚举种子

依据:
  docs/specs/plan-asset-management-p0-implementation-2026-11-22.md §8.2 / §8.3 / §13
  docs/specs/spec-asset-p0-schema-2026-11-22.md §14.2 / §14.3

范围:
  1. enum_types + enum_values: FAULT_DAMAGE / FAULT_CAUSE / FAULT_ACTION
     （用 parent_code 组织层级树，深度 ≤4；code ≤40 字符，兼容 case_lines.defect_code）
  2. case_types: MAINT_NOTIFICATION（报修）/ MAINT_FAILURE（故障）
     reason_enum_type_id=FAULT_CAUSE、defect_enum_type_id=FAULT_DAMAGE；
     number_sequence_id 按 code=CASE_NO 查 id，不写死数字。

不新增表 / 列；动作码一律小写蛇形（case_kernel L4 口径），
文档中的 CREATE_WORK_ORDER 等大写只作展示。

执行器（create_work_order / record_downtime / scrap）留在 P0-6b：
本迁移落地后这两类 case 因 L12 门禁暂不可创建，属预期 fail-closed。

幂等: 逐行先查后用；重复执行打印 [SKIP]。
回滚: cases 引用任一类型时拒绝；否则删类型 / 枚举（不动 CASE_NO 序列）。
"""

import json
import sqlite3
import sys
from pathlib import Path

MIGRATION_NAME = 'v353__asset_p0_maintenance_case_types'

# ────────────────────────────────────────────
# 种子
# ────────────────────────────────────────────

#: 元组: (code, name, name_en, parent_code)
ENUMS = (
    {
        'id': 'FAULT_DAMAGE',
        'name': '故障损坏部位',
        'description': '故障损坏部位/对象四级码（case_lines.defect_code 取值）',
        'values': (
            ('MECH', '机械', 'Mechanical', None),
            ('MECH_BEARING', '轴承', 'Bearing', 'MECH'),
            ('MECH_BEARING_INNER', '轴承内圈', 'Bearing Inner Race', 'MECH_BEARING'),
            ('MECH_BEARING_INNER_WEAR', '内圈磨损', 'Inner Race Wear',
             'MECH_BEARING_INNER'),
            ('MECH_BEARING_INNER_BURN', '内圈烧蚀', 'Inner Race Burn',
             'MECH_BEARING_INNER'),
            ('MECH_BEARING_OUTER', '轴承外圈', 'Bearing Outer Race', 'MECH_BEARING'),
            ('MECH_BEARING_OUTER_WEAR', '外圈磨损', 'Outer Race Wear',
             'MECH_BEARING_OUTER'),
            ('MECH_GEAR', '齿轮', 'Gear', 'MECH'),
            ('MECH_GEAR_TOOTH', '齿面', 'Gear Tooth', 'MECH_GEAR'),
            ('MECH_GEAR_TOOTH_WEAR', '齿面磨损', 'Tooth Wear', 'MECH_GEAR_TOOTH'),
            ('MECH_GEAR_TOOTH_BREAK', '齿面断裂', 'Tooth Break', 'MECH_GEAR_TOOTH'),
            ('ELEC', '电气', 'Electrical', None),
            ('ELEC_MOTOR', '电机', 'Motor', 'ELEC'),
            ('ELEC_MOTOR_COIL', '线圈', 'Coil', 'ELEC_MOTOR'),
            ('ELEC_MOTOR_COIL_BURN', '线圈烧毁', 'Coil Burn', 'ELEC_MOTOR_COIL'),
            ('ELEC_CABLE', '线缆', 'Cable', 'ELEC'),
            ('ELEC_CABLE_INSULATION', '绝缘层', 'Insulation', 'ELEC_CABLE'),
            ('ELEC_CABLE_INSULATION_AGING', '绝缘老化', 'Insulation Aging',
             'ELEC_CABLE_INSULATION'),
            ('LEAK', '泄漏', 'Leak', None),
            ('LEAK_SEAL', '密封', 'Seal', 'LEAK'),
            ('LEAK_SEAL_GASKET', '垫片', 'Gasket', 'LEAK_SEAL'),
            ('LEAK_SEAL_GASKET_BREAK', '垫片破损', 'Gasket Break',
             'LEAK_SEAL_GASKET'),
            ('STRUCT', '结构', 'Structure', None),
            ('STRUCT_FRAME', '机架', 'Frame', 'STRUCT'),
            ('STRUCT_FRAME_DEFORM', '机架变形', 'Frame Deformation', 'STRUCT_FRAME'),
            ('OTHER', '其他', 'Other', None),
        ),
    },
    {
        'id': 'FAULT_CAUSE',
        'name': '故障原因',
        'description': '故障原因四级码（cases.reason_code / root_cause 取值）',
        'values': (
            ('DESIGN', '设计', 'Design', None),
            ('DESIGN_SELECTION', '选型', 'Selection', 'DESIGN'),
            ('DESIGN_SELECTION_UNDERSPEC', '规格不足', 'Underspecified',
             'DESIGN_SELECTION'),
            ('DESIGN_SELECTION_UNDERSPEC_LOAD', '负载不匹配', 'Load Mismatch',
             'DESIGN_SELECTION_UNDERSPEC'),
            ('DESIGN_STRUCTURE', '结构设计', 'Structure Design', 'DESIGN'),
            ('DESIGN_STRUCTURE_STRESS', '应力集中', 'Stress Concentration',
             'DESIGN_STRUCTURE'),
            ('OPERATION', '运行', 'Operation', None),
            ('OPERATION_OVERLOAD', '超负荷', 'Overload', 'OPERATION'),
            ('OPERATION_OVERLOAD_CONTINUOUS', '长期超载', 'Continuous Overload',
             'OPERATION_OVERLOAD'),
            ('OPERATION_MISUSE', '操作不当', 'Misuse', 'OPERATION'),
            ('OPERATION_MISUSE_PARAM', '参数设置错误', 'Wrong Parameter',
             'OPERATION_MISUSE'),
            ('MAINTENANCE', '维护', 'Maintenance', None),
            ('MAINTENANCE_LUBE', '润滑', 'Lubrication', 'MAINTENANCE'),
            ('MAINTENANCE_LUBE_MISSING', '润滑缺失', 'Missing Lubrication',
             'MAINTENANCE_LUBE'),
            ('MAINTENANCE_LUBE_MISSING_OVERDUE', '超期未加注', 'Overdue Lubrication',
             'MAINTENANCE_LUBE_MISSING'),
            ('MAINTENANCE_CLEAN', '清洁', 'Cleaning', 'MAINTENANCE'),
            ('MAINTENANCE_CLEAN_BLOCK', '污堵', 'Blockage', 'MAINTENANCE_CLEAN'),
            ('WEAR', '磨损劣化', 'Wear', None),
            ('WEAR_FATIGUE', '疲劳', 'Fatigue', 'WEAR'),
            ('WEAR_CORROSION', '腐蚀', 'Corrosion', 'WEAR'),
            ('WEAR_ABRASION', '磨粒磨损', 'Abrasion', 'WEAR'),
            ('EXTERNAL', '外部因素', 'External', None),
            ('EXTERNAL_POWER', '电源异常', 'Power Abnormality', 'EXTERNAL'),
            ('EXTERNAL_ENV', '环境影响', 'Environment', 'EXTERNAL'),
            ('OTHER', '其他', 'Other', None),
        ),
    },
    {
        'id': 'FAULT_ACTION',
        'name': '故障处置动作',
        'description': '故障处置动作码（case_actions.action_code 参考取值）',
        'values': (
            ('REPLACE', '更换', 'Replace', None),
            ('REPLACE_PART', '更换零件', 'Replace Part', 'REPLACE'),
            ('REPLACE_PART_SAME', '同型替换', 'Same Model Replacement',
             'REPLACE_PART'),
            ('REPLACE_PART_UPGRADE', '升级替换', 'Upgrade Replacement',
             'REPLACE_PART'),
            ('REPLACE_ASSEMBLY', '更换总成', 'Replace Assembly', 'REPLACE'),
            ('REPAIR', '修复', 'Repair', None),
            ('REPAIR_WELD', '焊接修复', 'Weld Repair', 'REPAIR'),
            ('REPAIR_MACHINE', '机加工修复', 'Machining Repair', 'REPAIR'),
            ('REPAIR_ELECTRIC', '电气修复', 'Electrical Repair', 'REPAIR'),
            ('ADJUST', '调整', 'Adjust', None),
            ('ADJUST_ALIGN', '对中调整', 'Alignment Adjustment', 'ADJUST'),
            ('ADJUST_PARAM', '参数调整', 'Parameter Adjustment', 'ADJUST'),
            ('CLEAN', '清洗', 'Clean', None),
            ('CLEAN_FLUSH', '冲洗', 'Flush', 'CLEAN'),
            ('CLEAN_SURFACE', '表面清理', 'Surface Cleaning', 'CLEAN'),
            ('LUBRICATE', '润滑', 'Lubricate', None),
            ('LUBRICATE_ADD', '补加润滑', 'Add Lubricant', 'LUBRICATE'),
            ('LUBRICATE_CHANGE', '换油', 'Oil Change', 'LUBRICATE'),
            ('TIGHTEN', '紧固', 'Tighten', None),
            ('TIGHTEN_BOLT', '螺栓紧固', 'Bolt Tightening', 'TIGHTEN'),
            ('MONITOR', '监测', 'Monitor', None),
            ('MONITOR_VIBRATION', '振动监测', 'Vibration Monitoring', 'MONITOR'),
            ('MONITOR_TEMP', '温度监测', 'Temperature Monitoring', 'MONITOR'),
            ('OTHER', '其他', 'Other', None),
        ),
    },
)

#: 2 个维保 case 类型
CASE_TYPES = (
    {
        'code': 'MAINT_NOTIFICATION',
        'name': '报修',
        'domain': 'maintenance',
        'source_object_types': ['equipment', 'location'],
        'default_severity': 'major',
        'stages': ['triage', 'dispatch', 'execution', 'verification'],
        'reason_enum_type_id': 'FAULT_CAUSE',
        'defect_enum_type_id': 'FAULT_DAMAGE',
        'allowed_action_codes': ['create_work_order', 'record_downtime'],
        'default_action_by_reason': {},
        'liability_mode': 'none',
        'liability_party_types': [],
        'approval_action_codes': [],
        'approval_rules': [],
        'due_days': 2,
        'action_due_days': 1,
        'verification_days': 2,
        'close_requires_verification': 0,
        'close_evidence_required': 0,
        # R8：报修允许带未完工单关闭（仅登记类）
        'allow_close_with_open_order': 1,
        'sort_order': 50,
        'description': '设备报修（MAINT_NOTIFICATION）：来源 equipment/location；'
                       '分派后可转维修工单；允许带未完工单关闭。',
    },
    {
        'code': 'MAINT_FAILURE',
        'name': '故障',
        'domain': 'maintenance',
        'source_object_types': ['equipment'],
        'default_severity': 'critical',
        'stages': ['triage', 'dispatch', 'repair', 'verification'],
        'reason_enum_type_id': 'FAULT_CAUSE',
        'defect_enum_type_id': 'FAULT_DAMAGE',
        'allowed_action_codes': ['create_work_order', 'record_downtime', 'scrap'],
        'default_action_by_reason': {},
        'liability_mode': 'none',
        'liability_party_types': [],
        'approval_action_codes': [],
        'approval_rules': [],
        'due_days': 1,
        'action_due_days': 1,
        'verification_days': 2,
        'close_requires_verification': 1,
        'close_evidence_required': 1,
        # R8：故障必须关联工单完工后才能关闭
        'allow_close_with_open_order': 0,
        'sort_order': 51,
        'description': '设备故障事件（MAINT_FAILURE）：来源 equipment；'
                       '停机时长可经 record_downtime 记录；关闭需验证且无未完工单。',
    },
)

CASE_TYPE_CODES = tuple(item['code'] for item in CASE_TYPES)
ENUM_IDS = tuple(item['id'] for item in ENUMS)

#: 层级深度上限（spec §14.3 / case_lines.defect_code 40 字符）
MAX_ENUM_DEPTH = 4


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
        for sort_order, (code, value_name, name_en, parent_code) in enumerate(
                enum['values'], start=1):
            if conn.execute(
                    'SELECT 1 FROM enum_values WHERE enum_type_id=? AND code=?',
                    (enum['id'], code)).fetchone():
                continue
            conn.execute(
                "INSERT INTO enum_values (enum_type_id, code, name, name_en, "
                "parent_code, sort_order, is_active, is_system, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, 1, 0, datetime('now'))",
                (enum['id'], code, value_name, name_en, parent_code, sort_order))
            created += 1
        print('  - [SUMMARY] 枚举值 %s: +%d 新增' % (enum['id'], created))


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
            ' close_requires_verification, allow_close_with_open_order, '
            ' close_evidence_required, '
            ' workflow_key, workflow_version, number_sequence_id, config, '
            ' status, sort_order, description, tenant_id, created_at) '
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, "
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
                spec['allow_close_with_open_order'],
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
        print('[v353] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        print('[v353] 开始: 资产维保 case 类型与故障码枚举种子')
        conn.execute('BEGIN IMMEDIATE')
        for table in ('enum_types', 'enum_values', 'case_types',
                      'number_sequences'):
            if not _table_exists(conn, table):
                raise RuntimeError('缺表 %s（需先执行 v316）' % table)
        _do_enums(conn)
        _do_case_types(conn)
        conn.commit()
        print('[v353] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v353] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def _check_enum_depth(conn: sqlite3.Connection, enum_id: str) -> bool:
    """校验 parent_code 链存在且深度 ≤ MAX_ENUM_DEPTH。"""
    rows = conn.execute(
        'SELECT code, parent_code FROM enum_values WHERE enum_type_id=?',
        (enum_id,)).fetchall()
    parents = {row[0]: row[1] for row in rows}
    ok = True
    for code in parents:
        depth = 1
        current = parents.get(code)
        seen = {code}
        while current:
            if current in seen:
                print('[v353 verify] FAIL: %s 枚举 %s 存在环'
                      % (enum_id, code))
                ok = False
                break
            seen.add(current)
            depth += 1
            if depth > MAX_ENUM_DEPTH:
                print('[v353 verify] FAIL: %s 枚举 %s 层级超过 %d'
                      % (enum_id, code, MAX_ENUM_DEPTH))
                ok = False
                break
            if current not in parents:
                print('[v353 verify] FAIL: %s 枚举 %s 的父级 %r 不存在'
                      % (enum_id, code, current))
                ok = False
                break
            current = parents[current]
    return ok


def _verify_rows(conn: sqlite3.Connection) -> bool:
    ok = True
    for enum in ENUMS:
        if not conn.execute('SELECT 1 FROM enum_types WHERE id=?',
                            (enum['id'],)).fetchone():
            print('[v353 verify] FAIL: 缺枚举类型 %s' % enum['id'])
            ok = False
        codes = {r[0] for r in conn.execute(
            'SELECT code FROM enum_values WHERE enum_type_id=? AND is_active=1',
            (enum['id'],)).fetchall()}
        expected = {value[0] for value in enum['values']}
        if expected - codes:
            print('[v353 verify] FAIL: %s 缺枚举值 %s'
                  % (enum['id'], sorted(expected - codes)))
            ok = False
        if not _check_enum_depth(conn, enum['id']):
            ok = False

    seq = conn.execute(
        'SELECT id FROM number_sequences WHERE code=?', ('CASE_NO',)).fetchone()
    sequence_id = seq[0] if seq else None
    for spec in CASE_TYPES:
        row = conn.execute(
            'SELECT domain, reason_enum_type_id, defect_enum_type_id, '
            ' number_sequence_id, status, close_requires_verification, '
            ' close_evidence_required, allow_close_with_open_order, '
            ' allowed_action_codes '
            'FROM case_types WHERE tenant_id=1 AND code=?',
            (spec['code'],)).fetchone()
        if not row:
            print('[v353 verify] FAIL: 缺案例类型 %s' % spec['code'])
            ok = False
            continue
        checks = (
            ('domain', row[0], spec['domain']),
            ('reason_enum_type_id', row[1], spec['reason_enum_type_id']),
            ('defect_enum_type_id', row[2], spec['defect_enum_type_id']),
            ('number_sequence_id', row[3], sequence_id),
            ('status', row[4], 'active'),
            ('close_requires_verification', row[5],
             spec['close_requires_verification']),
            ('close_evidence_required', row[6],
             spec['close_evidence_required']),
            ('allow_close_with_open_order', row[7],
             spec['allow_close_with_open_order']),
        )
        for column, actual, expected in checks:
            if expected is not None and actual != expected:
                print('[v353 verify] FAIL: %s %s=%r（期望 %r）'
                      % (spec['code'], column, actual, expected))
                ok = False
        try:
            actions = json.loads(row[8] or '[]')
        except ValueError:
            actions = []
        if actions != spec['allowed_action_codes']:
            print('[v353 verify] FAIL: %s allowed_action_codes=%r（期望 %r）'
                  % (spec['code'], actions, spec['allowed_action_codes']))
            ok = False
    return ok


def _verify_lint(conn: sqlite3.Connection) -> bool:
    """L1–L13 lint；L12（执行器注册）留待 P0-6b，这里传 None 跳过。"""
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
                action_exists=None,
            )
        except Exception as exc:  # noqa: BLE001
            print('[v353 verify] FAIL: %s lint 失败: %s' % (spec['code'], exc))
            ok = False
    return ok


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v353 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        ok = _verify_rows(conn)
        if ok:
            ok = _verify_lint(conn)
        print('[v353 verify]', 'PASS' if ok else 'FAIL')
        return ok
    finally:
        conn.close()


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v353 rollback] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        if _table_exists(conn, 'cases'):
            placeholders = ', '.join('?' for _ in CASE_TYPE_CODES)
            count = conn.execute(
                'SELECT COUNT(*) FROM cases WHERE case_type_code IN (%s)'
                % placeholders, CASE_TYPE_CODES).fetchone()[0]
            if count:
                print('[v353 rollback] REFUSED: cases 有 %d 行引用本迁移类型'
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
        conn.commit()
        print('[v353 rollback] 已删除 2 个案例类型、3 个枚举')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v353 rollback] 失败: %s' % exc)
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
