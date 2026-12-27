# -*- coding: utf-8 -*-
"""[v698 2026-12-04] CRM P0 枚举与编号种子

依据: docs/specs/spec-crm-platform-2026-12-04.md §14.3 P0-01

范围:
  1. enum_types + enum_values:
       - crm_lead_source        线索来源
       - crm_opportunity_stage  商机阶段
       - activity_type          活动类型（6 值）
       - crm_decision_role      联系人决策角色
       - contact_status         联系人状态（LINT-2 要求枚举字段绑定字典，故补此第 5 组）
       - crm_lead_pool_status   线索池状态（同上，第 6 组）
       - crm_forecast_category  商机预测分类（同上，第 7 组）
  2. number_sequences:
       - CRM_LEAD_NO  LEAD-{DATE:yyyymmdd}-{SEQ:4}
       - CRM_OPP_NO   OPP-{DATE:yyyymmdd}-{SEQ:4}
       - CONTACT_NO   CON-{DATE:yyyymmdd}-{SEQ:4}
       - ACTIVITY_NO  ACT-{DATE:yyyymmdd}-{SEQ:4}

说明:
  · 线索来源（web/phone/referral/exhibition/partner/advertisement/other）
    在 spec §4.4 只给出字段未枚举取值，此处按方案 v2.3 决策补齐。
  · 其余三组枚举取值逐字取自 spec §4.4 / §5.3 / §5.9。

回滚:
  DELETE enum_values / enum_types（四组）；DELETE number_sequences（仅当无对象引用）。
  回滚不删除业务数据表。

幂等:
  按 id / code 先查后插，重复执行输出 [SKIP]。
"""

import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v459__crm_enums'

#: (enum_type_id, name, description, values[(code, name, name_en)])
ENUMS = (
    (
        'crm_lead_source', '线索来源',
        'crm_leads.source 取值',
        (
            ('web', '网站', 'Web'),
            ('phone', '电话', 'Phone'),
            ('referral', '转介绍', 'Referral'),
            ('exhibition', '展会', 'Exhibition'),
            ('partner', '合作伙伴', 'Partner'),
            ('advertisement', '广告', 'Advertisement'),
            ('other', '其他', 'Other'),
        ),
    ),
    (
        'crm_opportunity_stage', '商机阶段',
        'crm_opportunities.stage 取值（单步前进/回退由服务层守卫）',
        (
            ('qualify', '资格确认', 'Qualify'),
            ('develop', '需求发展', 'Develop'),
            ('propose', '方案报价', 'Propose'),
            ('negotiate', '商务谈判', 'Negotiate'),
            ('close', '成交', 'Close'),
        ),
    ),
    (
        'activity_type', '活动类型',
        'activities.activity_type 取值',
        (
            ('visit', '拜访', 'Visit'),
            ('call', '电话', 'Call'),
            ('email', '邮件', 'Email'),
            ('meeting', '会议', 'Meeting'),
            ('wechat', '微信', 'WeChat'),
            ('other', '其他', 'Other'),
        ),
    ),
    (
        'crm_decision_role', '决策角色',
        'contacts.decision_role 取值',
        (
            ('economic', '经济决策者', 'Economic Buyer'),
            ('technical', '技术决策者', 'Technical Buyer'),
            ('user', '使用者', 'User'),
            ('coach', '内线', 'Coach'),
        ),
    ),
    (
        'contact_status', '联系人状态',
        'contacts.status 取值',
        (
            ('active', '有效', 'Active'),
            ('inactive', '停用', 'Inactive'),
        ),
    ),
    (
        'crm_lead_pool_status', '线索池状态',
        'crm_leads.pool_status 取值',
        (
            ('private', '私有', 'Private'),
            ('public', '公海', 'Public'),
        ),
    ),
    (
        'crm_forecast_category', '商机预测分类',
        'crm_opportunities.forecast_category 取值',
        (
            ('pipeline', '管道', 'Pipeline'),
            ('best_case', '最佳情形', 'Best Case'),
            ('commit', '承诺', 'Commit'),
            ('omitted', '不计入', 'Omitted'),
        ),
    ),
)

#: (code, name, pattern, date_field, description)
SEQUENCES = (
    ('CRM_LEAD_NO', '线索编号', 'LEAD-{DATE:yyyymmdd}-{SEQ:4}', 'created_at',
     '线索编号：LEAD-年月日-4 位流水，按创建日期复位'),
    ('CRM_OPP_NO', '商机编号', 'OPP-{DATE:yyyymmdd}-{SEQ:4}', 'created_at',
     '商机编号：OPP-年月日-4 位流水，按创建日期复位'),
    ('CONTACT_NO', '联系人编号', 'CON-{DATE:yyyymmdd}-{SEQ:4}', 'created_at',
     '联系人编号：CON-年月日-4 位流水，按创建日期复位'),
    ('ACTIVITY_NO', '活动编号', 'ACT-{DATE:yyyymmdd}-{SEQ:4}', 'created_at',
     '活动编号：ACT-年月日-4 位流水，按创建日期复位'),
)


def _table_exists(conn, name):
    row = conn.execute(
        "SELECT type FROM sqlite_master WHERE name = ?", (name,)).fetchone()
    return bool(row) and row[0] == 'table'


def _seed_enums(conn):
    for enum_id, name, description, values in ENUMS:
        if conn.execute('SELECT 1 FROM enum_types WHERE id = ?',
                        (enum_id,)).fetchone():
            print('  - [SKIP] 枚举类型 %s 已存在' % enum_id)
        else:
            conn.execute(
                'INSERT INTO enum_types (id, name, category, mutability, '
                'dimension_schema, description, created_at) '
                "VALUES (?, ?, 'business', 'extensible', NULL, ?, "
                "datetime('now'))",
                (enum_id, name, description))
            print('  - [NEW] 枚举类型 %s (%s)' % (enum_id, name))
        created = 0
        for sort_order, (code, label, name_en) in enumerate(values, start=1):
            if conn.execute(
                    'SELECT 1 FROM enum_values WHERE enum_type_id=? AND code=?',
                    (enum_id, code)).fetchone():
                continue
            conn.execute(
                'INSERT INTO enum_values (enum_type_id, code, name, name_en, '
                'sort_order, is_active, is_system, created_at) '
                "VALUES (?, ?, ?, ?, ?, 1, 0, datetime('now'))",
                (enum_id, code, label, name_en, sort_order))
            created += 1
        print('  - [SUMMARY] 枚举值 %s: +%d 新增' % (enum_id, created))


def _seed_sequences(conn):
    for code, name, pattern, date_field, description in SEQUENCES:
        if conn.execute('SELECT 1 FROM number_sequences WHERE code = ?',
                        (code,)).fetchone():
            print('  - [SKIP] 编号序列 %s 已存在' % code)
            continue
        conn.execute(
            'INSERT INTO number_sequences '
            '(code, name, pattern, scope_fields, date_field, start_value, '
            ' on_exhaust, preview, status, description, created_at) '
            "VALUES (?, ?, ?, NULL, ?, 1, 'error', NULL, 'active', ?, "
            "datetime('now'))",
            (code, name, pattern, date_field, description))
        print('  - [NEW] 编号序列 %s' % code)


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    print('[v698] 开始: CRM 枚举与编号种子')
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        for table in ('enum_types', 'enum_values', 'number_sequences'):
            if not _table_exists(conn, table):
                raise RuntimeError('缺表 %s' % table)
        conn.execute('BEGIN IMMEDIATE')
        _seed_enums(conn)
        _seed_sequences(conn)
        conn.commit()
        print('[v698] 完成: 4 组枚举 + 4 个编号序列')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify(db_path: Path) -> bool:
    db_path = Path(db_path)
    conn = sqlite3.connect(str(db_path), timeout=30)
    ok = True
    try:
        for enum_id, _name, _desc, values in ENUMS:
            if not conn.execute('SELECT 1 FROM enum_types WHERE id=?',
                                (enum_id,)).fetchone():
                print('[v698 verify] FAIL: 缺枚举类型 %s' % enum_id)
                ok = False
                continue
            codes = {row[0] for row in conn.execute(
                'SELECT code FROM enum_values WHERE enum_type_id=? AND is_active=1',
                (enum_id,))}
            missing = {v[0] for v in values} - codes
            if missing:
                print('[v698 verify] FAIL: %s 缺值 %s'
                      % (enum_id, ', '.join(sorted(missing))))
                ok = False
        for code, *_rest in SEQUENCES:
            if not conn.execute('SELECT 1 FROM number_sequences WHERE code=?',
                                (code,)).fetchone():
                print('[v698 verify] FAIL: 缺编号序列 %s' % code)
                ok = False
    finally:
        conn.close()
    if ok:
        print('[v698 verify] PASS: 枚举与编号序列就绪')
    return ok


def rollback(db_path: Path) -> bool:
    db_path = Path(db_path)
    print('[v698] 开始回滚: 删除 CRM 枚举与编号序列')
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        for enum_id, *_rest in ENUMS:
            conn.execute('DELETE FROM enum_values WHERE enum_type_id=?',
                         (enum_id,))
            conn.execute('DELETE FROM enum_types WHERE id=?', (enum_id,))
        for code, *_rest in SEQUENCES:
            conn.execute('DELETE FROM number_sequences WHERE code=?', (code,))
        conn.commit()
        print('[v698] 回滚完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v698] 回滚失败: %s' % exc)
        return False
    finally:
        conn.close()


downgrade = rollback


if __name__ == '__main__':
    import sys
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path('meta/architecture.db')
    migrate(target)
    verify(target)