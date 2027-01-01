# -*- coding: utf-8 -*-
"""[v440 2026-12-03] 战略合同域 W0：枚举字典 + 7 个合同类型种子

依据:
  docs/specs/spec-strategic-contract-2026-12-03.md v1.2 §11.3 / §15.6
  meta/schemas/contract*.yaml（value_help.source.enum_type_id 引用）

范围:
  1. enum_types / enum_values：战略合同域 16 组枚举字典。
  2. contract_types：7 个种子类型（sales / purchase / service_frame /
     nda / cooperation / lease / labor），仅 tenant_id=1，按 code 判重幂等。

非目标:
  - 表结构 DDL：由 v438 / v439 搬运。
  - 条款库 / 模板主数据：按 §15.6 由业务配置，不在种子写示例合同。
  - 权限 / 菜单：后续阶段单独迁移。

回滚:
  删除 7 个种子类型；删除本迁移写入的枚举值 / 枚举类型。
"""

import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v440__strategic_contract_seed'

# (type_id, name, description, ((code, name_zh, name_en), ...))
ENUM_SEEDS = (
    ('contract_category', '战略合同类型分类', '合同类型分类',
     (('sales', '销售', 'Sales'),
      ('purchase', '采购', 'Purchase'),
      ('legal', '法务', 'Legal'),
      ('general', '通用', 'General'))),
    ('contract_counterparty_type', '相对方类型', '战略合同相对方类型',
     (('customer', '客户', 'Customer'),
      ('supplier', '供应商', 'Supplier'),
      ('other', '其他', 'Other'))),
    ('contract_status', '战略合同状态', '战略合同生命周期状态',
     (('draft', '草稿', 'Draft'),
      ('pending', '审批中', 'Pending'),
      ('published', '已生效', 'Published'),
      ('on_hold', '已暂停', 'On Hold'),
      ('draft_amendment', '修订草稿', 'Draft Amendment'),
      ('expired', '已到期', 'Expired'),
      ('terminated', '已终止', 'Terminated'),
      ('closed', '已关闭', 'Closed'),
      ('renewed', '已续约', 'Renewed'),
      ('cancelled', '已取消', 'Cancelled'))),
    ('contract_version_status', '合同版本状态', '战略合同版本生命周期状态',
     (('draft', '草稿', 'Draft'),
      ('pending', '待发布', 'Pending'),
      ('published', '已发布', 'Published'),
      ('superseded', '已替代', 'Superseded'),
      ('terminated', '已终止', 'Terminated'))),
    ('contract_revision_type', '合同修订类型', '修订单业务类型',
     (('administrative', '行政修订', 'Administrative'),
      ('amendment', '合同变更', 'Amendment'),
      ('termination', '终止', 'Termination'),
      ('price_update', '价格更新', 'Price Update'))),
    ('contract_revision_status', '合同修订状态', '修订单生命周期状态',
     (('draft', '草稿', 'Draft'),
      ('submitted', '审批中', 'Submitted'),
      ('approved', '已批准', 'Approved'),
      ('applied', '已生效', 'Applied'),
      ('rejected', '已驳回', 'Rejected'),
      ('cancelled', '已取消', 'Cancelled'))),
    ('contract_link_role', '合同关联角色', '战略合同与运营对象的关联角色',
     (('execution', '执行', 'Execution'),
      ('reference', '参考', 'Reference'),
      ('amendment_target', '变更目标', 'Amendment Target'))),
    ('contract_link_target', '合同关联对象类型', '战略合同可挂接的运营对象类型',
     (('sales_contract', '销售合同', 'Sales Contract'),
      ('purchase_contract', '采购合同', 'Purchase Contract'),
      ('sales_order', '销售订单', 'Sales Order'),
      ('purchase_order', '采购订单', 'Purchase Order'))),
    ('contract_sync_status', '合同同步状态', '战略合同向运营对象下发状态',
     (('pending', '待下发', 'Pending'),
      ('synced', '已同步', 'Synced'),
      ('failed', '失败', 'Failed'))),
    ('contract_obligation_type', '合同义务类型', '合同义务 / 里程碑类型',
     (('payment', '付款', 'Payment'),
      ('delivery', '交付', 'Delivery'),
      ('report', '报告', 'Report'),
      ('other', '其他', 'Other'))),
    ('contract_obligation_status', '合同义务状态', '合同义务生命周期状态',
     (('pending', '待履行', 'Pending'),
      ('overdue', '已逾期', 'Overdue'),
      ('done', '已完成', 'Done'),
      ('waived', '已豁免', 'Waived'))),
    ('contract_deviation_level', '条款偏离级别', '条款相对标准文本的偏离程度',
     (('none', '无偏离', 'None'),
      ('minor', '轻微', 'Minor'),
      ('major', '重大', 'Major'))),
    ('contract_template_status', '合同模板状态', '战略合同模板头状态',
     (('draft', '草稿', 'Draft'),
      ('active', '启用', 'Active'),
      ('retired', '停用', 'Retired'))),
    ('contract_template_version_status', '合同模板版本状态', '模板版本生命周期状态',
     (('draft', '草稿', 'Draft'),
      ('published', '已发布', 'Published'),
      ('retired', '已停用', 'Retired'))),
    ('contract_clause_status', '合同条款状态', '条款库条目生命周期状态',
     (('draft', '草稿', 'Draft'),
      ('active', '生效', 'Active'),
      ('retired', '停用', 'Retired'))),
    ('contract_type_status', '合同类型状态', '战略合同类型启用状态',
     (('active', '启用', 'Active'),
      ('inactive', '停用', 'Inactive'))),
)

# 7 个种子合同类型（§11.3 表格）
# (code, name, category, allow_release, requires_signature, obligation_enabled)
# [2026-12-12] 列名以 meta/schemas/contract_type.yaml 为准：YAML 早于本迁移把
# allow_release/requires_signature/auto_renew/obligation_enabled 改名为
# is_allow_release / is_signature_required / is_auto_renew / is_obligation_enabled，
# 旧列名会让冷构建 INSERT 直接 "no such column"，整笔事务回滚（枚举也一起丢）。
CONTRACT_TYPE_SEEDS = (
    ('sales', '销售合同', 'sales', 1, 1, 0),
    ('purchase', '采购合同', 'purchase', 1, 1, 0),
    ('service_frame', '服务框架协议', 'purchase', 1, 1, 1),
    ('nda', '保密协议', 'legal', 0, 1, 0),
    ('cooperation', '合作协议', 'legal', 0, 1, 0),
    ('lease', '租赁合同', 'general', 0, 1, 1),
    ('labor', '劳动合同', 'general', 0, 1, 1),
)


# --------------------------------------------------------------------- helpers

def _connect(db_path):
    return sqlite3.connect(str(db_path))


def _table_exists(conn, table):
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        [table]).fetchone() is not None


# ----------------------------------------------------------------------- seeds

def _do_enums(conn):
    if not (_table_exists(conn, 'enum_types') and _table_exists(conn, 'enum_values')):
        print('[v440] SKIP: enum_types / enum_values 不存在')
        return
    for type_id, type_name, description, values in ENUM_SEEDS:
        if conn.execute('SELECT 1 FROM enum_types WHERE id=?',
                        (type_id,)).fetchone():
            print('[v440] SKIP: 枚举类型 %s 已存在' % type_id)
        else:
            conn.execute(
                "INSERT INTO enum_types (id, name, category, mutability, "
                "dimension_schema, description, created_at) "
                "VALUES (?, ?, 'business', 'extensible', NULL, ?, datetime('now'))",
                (type_id, type_name, description))
            print('[v440] NEW: 枚举类型 %s (%s)' % (type_id, type_name))

        for sort_order, (code, value_name, name_en) in enumerate(values, start=1):
            if conn.execute(
                    'SELECT 1 FROM enum_values WHERE enum_type_id=? AND code=?',
                    (type_id, code)).fetchone():
                continue
            conn.execute(
                "INSERT INTO enum_values (enum_type_id, code, name, name_en, "
                "sort_order, is_active, is_system, created_at) "
                "VALUES (?, ?, ?, ?, ?, 1, 0, datetime('now'))",
                (type_id, code, value_name, name_en, sort_order))
            print('[v440]   + %s.%s' % (type_id, code))


def _boolean_column_names(conn):
    """v438 冷建库仍是旧列名（v444 才改名），YAML 直建库已是 is_ 前缀。

    两种库都可能在迁移链上出现，按实际列名选择，避免冷构建 INSERT
    报 "no column named is_allow_release" 导致整笔事务回滚。
    """
    cols = {row[1] for row in conn.execute('PRAGMA table_info("contract_types")')}
    if 'is_allow_release' in cols:
        return ('is_allow_release', 'is_signature_required', 'is_auto_renew',
                'is_obligation_enabled')
    return ('allow_release', 'requires_signature', 'auto_renew',
            'obligation_enabled')


def _do_contract_types(conn):
    if not _table_exists(conn, 'contract_types'):
        print('[v440] SKIP: contract_types 不存在')
        return
    allow_col, signature_col, renew_col, obligation_col = \
        _boolean_column_names(conn)
    for (code, name, category, allow_release, requires_signature,
         obligation_enabled) in CONTRACT_TYPE_SEEDS:
        if conn.execute(
                'SELECT 1 FROM contract_types WHERE tenant_id=1 AND code=?',
                (code,)).fetchone():
            print('[v440] SKIP: 合同类型 %s 已存在' % code)
            continue
        conn.execute(
            "INSERT INTO contract_types ("
            "code, name, category, {0}, {1}, "
            "default_template_id, approval_route_id, required_clause_codes, "
            "renewal_remind_days, {2}, renewal_term_months, "
            "{3}, retention_years, status, tenant_id, created_at"
            ") VALUES (?, ?, ?, ?, ?, NULL, NULL, '[]', 60, 0, 12, ?, 10, "
            "'active', 1, datetime('now'))".format(
                allow_col, signature_col, renew_col, obligation_col),
            (code, name, category, allow_release, requires_signature,
             obligation_enabled))
        print('[v440] NEW: 合同类型 %s (%s)' % (code, name))


# ------------------------------------------------------------------- migrate

def migrate_conn(conn) -> bool:
    """在已打开连接上种入枚举字典与合同类型（双后端 / 测试复用，本函数负责提交）。"""
    print('[v440] 开始: 战略合同枚举字典 + 7 个合同类型种子')
    _do_enums(conn)
    _do_contract_types(conn)
    conn.commit()
    return True


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    conn = _connect(db_path)
    try:
        return migrate_conn(conn)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# -------------------------------------------------------------------- verify

def verify_conn(conn) -> bool:
    problems = []
    for type_id, _name, _desc, values in ENUM_SEEDS:
        if not conn.execute('SELECT 1 FROM enum_types WHERE id=?',
                            (type_id,)).fetchone():
            problems.append('缺少枚举类型 %s' % type_id)
            continue
        for code, _zh, _en in values:
            if not conn.execute(
                    'SELECT 1 FROM enum_values WHERE enum_type_id=? AND code=?',
                    (type_id, code)).fetchone():
                problems.append('缺少枚举值 %s.%s' % (type_id, code))
    for row in CONTRACT_TYPE_SEEDS:
        if not conn.execute(
                'SELECT 1 FROM contract_types WHERE tenant_id=1 AND code=?',
                (row[0],)).fetchone():
            problems.append('缺少合同类型 %s' % row[0])

    if problems:
        for problem in problems:
            print('[v440] FAIL: %s' % problem)
        return False
    print('[v440] PASS: 16 组枚举 / 7 个合同类型齐备')
    return True


def verify(db_path: Path) -> bool:
    db_path = Path(db_path)
    conn = _connect(db_path)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


# ------------------------------------------------------------------- downgrade

def downgrade_conn(conn) -> bool:
    print('[v440] 开始回滚: 删种子合同类型 / 枚举字典')
    for row in CONTRACT_TYPE_SEEDS:
        conn.execute(
            'DELETE FROM contract_types WHERE tenant_id=1 AND code=?',
            (row[0],))
        print('[v440] DROP: 合同类型 %s' % row[0])
    for type_id, _name, _desc, _values in reversed(ENUM_SEEDS):
        conn.execute('DELETE FROM enum_values WHERE enum_type_id=?',
                     (type_id,))
        conn.execute('DELETE FROM enum_types WHERE id=?', (type_id,))
        print('[v440] DROP: 枚举类型 %s' % type_id)
    conn.commit()
    return True


def downgrade(db_path: Path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    conn = _connect(db_path)
    try:
        return downgrade_conn(conn)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


if __name__ == '__main__':
    import sys
    target = sys.argv[1] if len(sys.argv) > 1 else 'meta/architecture.db'
    migrate(Path(target))
    verify(Path(target))