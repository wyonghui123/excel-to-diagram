# -*- coding: utf-8 -*-
"""[v432 2026-12-02] 返利域 W0：编号序列 / 默认合同类型 / 权限 / 菜单

依据:
  docs/superpowers/specs/2026-12-02-rebate-domain-spec.md v0.7
  docs/superpowers/plans/2026-12-02-rebate-domain-execution-plan.md RB-04

范围:
  1. enum_types / enum_values：返利域 26 组枚举字典（YAML value_help 引用）。
  2. number_sequences：REBATE_CONTRACT（RB-年月-5 位）、
     REBATE_SETTLEMENT（RS-年月-5 位）。
  3. rebate_contract_type 默认类型 RB_STD（标准客户返利），绑定合同编号序列。
  4. permissions：合同 / 结算日历 / 应计 / 结算单 / 结算运行。
  5. menus：返利顶层分组 + 五个 object_list 入口
     （菜单由 migration 维护 ⇒ 已登记 meta/scripts/init_menu_permissions.py
      的 MIGRATION_OWNED_MENUS，否则启动时会被当 stale 物理删除）。
  6. 授权：全部权限授予 admin 权限集（沿用 v413 口径）。

非目标:
  - 表结构 DDL：由 `python -m meta.tools.sync_schema --execute` 从 YAML 推导，
    本迁移不手写十张表的字段定义。

回滚:
  编号序列 / 默认类型置 inactive；菜单退役 + 清理 menu_permissions / 授权行，
  不物理删菜单、不删权限码（避免历史授权审计断链）。
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v432__rebate_domain'

SCOPE_ROOT = 'rebate'
ROOT_MENU = {
    'menu_code': 'rebate',
    'menu_name': '返利',
    'icon': 'Present',
    'color': '#f59e0b',
    'description': '返利域：合同 / 结算日历 / 应计台账 / 结算单 / 结算运行',
    'sort_order': 55,
}

SEQUENCES = (
    # (code, name, pattern, date_field, start_value, on_exhaust, description)
    ('REBATE_CONTRACT', '返利合同编号', 'RB-{DATE:yyyymm}-{SEQ:5}',
     'valid_from', 1, 'error', '返利合同取号：RB-年月-5 位流水'),
    ('REBATE_SETTLEMENT', '返利结算单编号', 'RS-{DATE:yyyymm}-{SEQ:5}',
     'period_to', 1, 'error', '返利结算单取号：RS-年月-5 位流水'),
)

CONTRACT_TYPE = {
    'code': 'RB_STD',
    'name': '标准客户返利',
    'description': '标准客户返利合同：开票口径结算 / 开票口径按月应计 / 整档 / 累计式 / 贷项',
    'direction': 'customer',
    'default_settlement_basis': 'invoice_date',
    'default_accrual_basis': 'invoice_date',
    'default_accrual_frequency': 'month',
    'default_tier_mode': 'whole_band',
    'default_partial_mode': 'cumulative',
    'default_settlement_method': 'credit_note',
    'default_rounding_mode': 'half_up',
    'default_rounding_scale': 2,
    'allow_negative_rebate': 1,
    'allow_clawback': 0,
    'approval_required': 0,
}

# 返利域枚举字典：YAML 字段的 value_help.source.enum_type_id 引用这些类型。
# (type_id, name, description, ((code, name_zh, name_en), ...))
ENUM_SEEDS = (
    ('rebate_direction', '返利方向', '返利方向取值（客户 / 供应商）',
     (('customer', '客户返利', 'Customer'),
      ('supplier', '供应商返利', 'Supplier'))),
    ('rebate_settlement_basis', '返利结算口径', '结算数量/金额的取数日期口径',
     (('invoice_date', '开票日期', 'Invoice Date'),
      ('actual_ship_date', '实际发货日期', 'Actual Ship Date'),
      ('order_date', '订单日期', 'Order Date'),
      ('requested_ship_date', '请求发货日期', 'Requested Ship Date'))),
    ('rebate_accrual_basis', '返利应计口径', '应计数量/金额的取数日期口径',
     (('invoice_date', '开票日期', 'Invoice Date'),
      ('receipt_date', '收货日期', 'Receipt Date'),
      ('actual_ship_date', '实际发货日期', 'Actual Ship Date'),
      ('order_date', '订单日期', 'Order Date'))),
    ('rebate_accrual_frequency', '返利应计频率', '应计周期频率',
     (('day', '按日', 'Day'),
      ('week', '按周', 'Week'),
      ('month', '按月', 'Month'),
      ('quarter', '按季', 'Quarter'),
      ('year', '按年', 'Year'))),
    ('rebate_tier_mode', '返利档位模式', '阶梯返利的档位计算方式',
     (('whole_band', '整档', 'Whole Band'),
      ('progressive', '累进', 'Progressive'))),
    ('rebate_achievement_mode', '返利达成模式', '目标达成后的返利计算方式',
     (('retrospective', '回溯', 'Retrospective'),
      ('incremental', '增量', 'Incremental'))),
    ('rebate_partial_mode', '返利部分达成模式', '未达最高档时的处理方式',
     (('cumulative', '累计式', 'Cumulative'),
      ('separate', '单独式', 'Separate'))),
    ('rebate_settlement_method', '返利结算方式', '返利的兑现方式',
     (('credit_note', '贷项通知单', 'Credit Note'),)),
    ('rebate_rounding_mode', '返利舍入方式', '返利金额舍入规则',
     (('half_up', '四舍五入', 'Half Up'),
      ('half_even', '银行家舍入', 'Half Even'),
      ('down', '向下取整', 'Down'))),
    ('rebate_contract_status', '返利合同状态', '合同生命周期状态',
     (('draft', '草稿', 'Draft'),
      ('approved', '已审批', 'Approved'),
      ('released', '已放行', 'Released'),
      ('locked', '已锁版', 'Locked'),
      ('closed', '已关闭', 'Closed'),
      ('expired', '已到期', 'Expired'),
      ('cancelled', '已取消', 'Cancelled'))),
    ('rebate_contract_type_status', '返利合同类型状态', '合同类型启用状态',
     (('draft', '草稿', 'Draft'),
      ('active', '启用', 'Active'),
      ('inactive', '停用', 'Inactive'))),
    ('rebate_active_status', '返利通用启用状态', '资格/条件等子行的启用状态',
     (('active', '启用', 'Active'),
      ('inactive', '停用', 'Inactive'))),
    ('rebate_accrual_type', '返利应计类型', '应计类型取值',
     (('periodic', '周期应计', 'Periodic'),
      ('delta', '差异应计', 'Delta'),
      ('manual', '手工应计', 'Manual'),
      ('initial', '初始应计', 'Initial'))),
    ('rebate_accrual_status', '返利应计状态', '应计单生命周期状态',
     (('pending', '待过账', 'Pending'),
      ('posted', '已过账', 'Posted'),
      ('reversed', '已冲回', 'Reversed'),
      ('cancelled', '已取消', 'Cancelled'))),
    ('rebate_condition_role', '返利条件角色', '条件用于结算还是应计',
     (('settlement', '结算', 'Settlement'),
      ('accrual', '应计', 'Accrual'))),
    ('rebate_estimate_type', '返利暂估方式', '应计暂估费率的表达方式',
     (('percent', '百分比', 'Percent'),
      ('amount', '金额', 'Amount'),
      ('none', '无', 'None'))),
    ('rebate_match_level', '返利匹配层级', '资格匹配的层级',
     (('item', '商品', 'Item'),
      ('category', '品类', 'Category'),
      ('all', '全部', 'All'))),
    ('rebate_include_exclude', '返利包含排除', '资格规则的包含/排除方向',
     (('include', '包含', 'Include'),
      ('exclude', '排除', 'Exclude'))),
    ('rebate_amount_basis', '返利金额基数', '资格金额基数字段',
     (('net_value', '净额', 'Net Value'),
      ('list_value', '牌价', 'List Value'),
      ('quantity', '数量', 'Quantity'),
      ('weight', '重量', 'Weight'),
      ('volume', '体积', 'Volume'))),
    ('rebate_date_basis_override', '返利日期口径覆盖', '资格行覆盖合同默认日期口径',
     (('invoice_date', '开票日期', 'Invoice Date'),
      ('receipt_date', '收货日期', 'Receipt Date'),
      ('actual_ship_date', '实际发货日期', 'Actual Ship Date'),
      ('order_date', '订单日期', 'Order Date'),
      ('requested_ship_date', '请求发货日期', 'Requested Ship Date'))),
    ('rebate_settlement_type', '返利结算类型', '结算单类型',
     (('partial', '部分结算', 'Partial'),
      ('final', '最终结算', 'Final'),
      ('delta', '差异结算', 'Delta'))),
    ('rebate_settlement_status', '返利结算状态', '结算单生命周期状态',
     (('draft', '草稿', 'Draft'),
      ('calculated', '已计算', 'Calculated'),
      ('approved', '已审批', 'Approved'),
      ('posted', '已过账', 'Posted'),
      ('closed', '已关闭', 'Closed'),
      ('reversed', '已冲回', 'Reversed'),
      ('cancelled', '已取消', 'Cancelled'))),
    ('rebate_calendar_settlement_type', '返利日历结算类型', '结算日历行的结算类型',
     (('delta_accrual', '差异应计', 'Delta Accrual'),
      ('partial', '部分结算', 'Partial'),
      ('final', '最终结算', 'Final'),
      ('delta', '差异结算', 'Delta'))),
    ('rebate_reference_date_type', '返利日历参考日期类型', '结算日历参考日期的来源',
     (('none', '无', 'None'),
      ('final', '最终', 'Final'),
      ('delta', '差异', 'Delta'))),
    ('rebate_calendar_status', '返利日历状态', '结算日历行状态',
     (('open', '开放', 'Open'),
      ('settled', '已结算', 'Settled'),
      ('skipped', '跳过', 'Skipped'),
      ('error', '错误', 'Error'))),
    ('rebate_run_status', '返利结算运行状态', '结算运行批次状态',
     (('created', '已创建', 'Created'),
      ('posted', '已过账', 'Posted'),
      ('failed', '失败', 'Failed'))),
)

PERMISSIONS = (
    # 配置：合同类型
    ('rebate_contract_type:read', '返利合同类型查看', 'rebate_contract_type', 'read'),
    ('rebate_contract_type:create', '返利合同类型新建', 'rebate_contract_type', 'create'),
    ('rebate_contract_type:update', '返利合同类型修改', 'rebate_contract_type', 'update'),
    ('rebate_contract_type:delete', '返利合同类型删除', 'rebate_contract_type', 'delete'),
    ('rebate_contract_type:activate', '返利合同类型启用', 'rebate_contract_type', 'activate'),
    ('rebate_contract_type:deactivate', '返利合同类型停用', 'rebate_contract_type', 'deactivate'),
    # 计划：合同
    ('rebate_contract:read', '返利合同查看', 'rebate_contract', 'read'),
    ('rebate_contract:create', '返利合同新建', 'rebate_contract', 'create'),
    ('rebate_contract:update', '返利合同修改', 'rebate_contract', 'update'),
    ('rebate_contract:delete', '返利合同删除', 'rebate_contract', 'delete'),
    ('rebate_contract:approve', '返利合同审批', 'rebate_contract', 'approve'),
    ('rebate_contract:release', '返利合同放行', 'rebate_contract', 'release'),
    ('rebate_contract:lock', '返利合同锁版', 'rebate_contract', 'lock'),
    ('rebate_contract:unlock', '返利合同解锁', 'rebate_contract', 'unlock'),
    ('rebate_contract:close', '返利合同关闭', 'rebate_contract', 'close'),
    ('rebate_contract:cancel', '返利合同取消', 'rebate_contract', 'cancel'),
    ('rebate_contract:expire', '返利合同失效', 'rebate_contract', 'expire'),
    ('rebate_contract:backdate', '返利合同追溯生效', 'rebate_contract', 'backdate'),
    # 计划：资格 / 条件（随合同版本维护）
    ('rebate_eligibility:read', '返利资格查看', 'rebate_eligibility', 'read'),
    ('rebate_eligibility:create', '返利资格新建', 'rebate_eligibility', 'create'),
    ('rebate_eligibility:update', '返利资格修改', 'rebate_eligibility', 'update'),
    ('rebate_eligibility:delete', '返利资格删除', 'rebate_eligibility', 'delete'),
    ('rebate_condition:read', '返利条件查看', 'rebate_condition', 'read'),
    ('rebate_condition:create', '返利条件新建', 'rebate_condition', 'create'),
    ('rebate_condition:update', '返利条件修改', 'rebate_condition', 'update'),
    ('rebate_condition:delete', '返利条件删除', 'rebate_condition', 'delete'),
    # 计划：结算日历
    ('rebate_settlement_calendar:read', '返利结算日历查看',
     'rebate_settlement_calendar', 'read'),
    ('rebate_settlement_calendar:create', '返利结算日历新建',
     'rebate_settlement_calendar', 'create'),
    ('rebate_settlement_calendar:update', '返利结算日历修改',
     'rebate_settlement_calendar', 'update'),
    ('rebate_settlement_calendar:delete', '返利结算日历删除',
     'rebate_settlement_calendar', 'delete'),
    ('rebate_settlement_calendar:settle', '返利结算日历执行结算',
     'rebate_settlement_calendar', 'settle'),
    ('rebate_settlement_calendar:skip', '返利结算日历跳过',
     'rebate_settlement_calendar', 'skip'),
    ('rebate_settlement_calendar:fail', '返利结算日历置失败',
     'rebate_settlement_calendar', 'fail'),
    ('rebate_settlement_calendar:retry', '返利结算日历重试',
     'rebate_settlement_calendar', 'retry'),
    # 事实：业务量快照（只读）
    ('rebate_volume_snapshot:read', '返利业务量快照查看', 'rebate_volume_snapshot', 'read'),
    # 过程：应计台账
    ('rebate_accrual:read', '返利应计查看', 'rebate_accrual', 'read'),
    ('rebate_accrual:create', '返利应计新建', 'rebate_accrual', 'create'),
    ('rebate_accrual:post', '返利应计计入台账', 'rebate_accrual', 'post'),
    ('rebate_accrual:reverse', '返利应计冲回', 'rebate_accrual', 'reverse'),
    ('rebate_accrual:cancel', '返利应计取消', 'rebate_accrual', 'cancel'),
    # 过程：结算运行
    ('rebate_settlement_run:read', '返利结算运行查看', 'rebate_settlement_run', 'read'),
    ('rebate_settlement_run:create', '返利结算运行新建', 'rebate_settlement_run', 'create'),
    ('rebate_settlement_run:check', '返利结算运行检查', 'rebate_settlement_run', 'check'),
    ('rebate_settlement_run:post', '返利结算运行过账', 'rebate_settlement_run', 'post'),
    ('rebate_settlement_run:fail', '返利结算运行置失败', 'rebate_settlement_run', 'fail'),
    ('rebate_settlement_run:retry', '返利结算运行重试', 'rebate_settlement_run', 'retry'),
    # 结果：结算单 / 结算行
    ('rebate_settlement:read', '返利结算单查看', 'rebate_settlement', 'read'),
    ('rebate_settlement:create', '返利结算单新建', 'rebate_settlement', 'create'),
    ('rebate_settlement:update', '返利结算单修改', 'rebate_settlement', 'update'),
    ('rebate_settlement:delete', '返利结算单删除', 'rebate_settlement', 'delete'),
    ('rebate_settlement:calculate', '返利结算计算', 'rebate_settlement', 'calculate'),
    ('rebate_settlement:approve', '返利结算单审批', 'rebate_settlement', 'approve'),
    ('rebate_settlement:post', '返利结算单过账', 'rebate_settlement', 'post'),
    ('rebate_settlement:close', '返利结算单关闭', 'rebate_settlement', 'close'),
    ('rebate_settlement:reverse', '返利结算单冲回', 'rebate_settlement', 'reverse'),
    ('rebate_settlement:cancel', '返利结算单取消', 'rebate_settlement', 'cancel'),
    ('rebate_settlement_line:read', '返利结算行查看', 'rebate_settlement_line', 'read'),
    ('rebate_settlement_line:create', '返利结算行新建', 'rebate_settlement_line', 'create'),
    ('rebate_settlement_line:update', '返利结算行修改', 'rebate_settlement_line', 'update'),
    ('rebate_settlement_line:delete', '返利结算行删除', 'rebate_settlement_line', 'delete'),
)

GRANT_TO_SETS = ('admin',)

MENUS = (
    {
        'menu_code': 'rebate-contracts',
        'menu_name': '返利合同',
        'menu_path': '/rebate-contracts',
        'bo_id': 'rebate_contract',
        'required_permissions': ['rebate_contract:read'],
        'icon': 'Ticket',
        'color': '#f59e0b',
        'sort_order': 1,
        'description': '返利合同：资格 / 条件 / 版本 / 结算日历生成',
    },
    {
        'menu_code': 'rebate-calendars',
        'menu_name': '结算日历',
        'menu_path': '/rebate-calendars',
        'bo_id': 'rebate_settlement_calendar',
        'required_permissions': ['rebate_settlement_calendar:read'],
        'icon': 'Calendar',
        'color': '#f59e0b',
        'sort_order': 2,
        'description': '返利结算日历：增量应计 / 部分结算 / 最终结算 / 差额结算',
    },
    {
        'menu_code': 'rebate-accruals',
        'menu_name': '应计台账',
        'menu_path': '/rebate-accruals',
        'bo_id': 'rebate_accrual',
        'required_permissions': ['rebate_accrual:read'],
        'icon': 'Money',
        'color': '#f59e0b',
        'sort_order': 3,
        'description': '返利应计台账：余额 / 冲回 / 手工调整',
    },
    {
        'menu_code': 'rebate-settlements',
        'menu_name': '返利结算单',
        'menu_path': '/rebate-settlements',
        'bo_id': 'rebate_settlement',
        'required_permissions': ['rebate_settlement:read'],
        'icon': 'Document',
        'color': '#f59e0b',
        'sort_order': 4,
        'description': '返利结算单：计算 / 审批 / 过账 / 冲回 / 贷项',
    },
    {
        'menu_code': 'rebate-settlement-runs',
        'menu_name': '结算运行',
        'menu_path': '/rebate-settlement-runs',
        'bo_id': 'rebate_settlement_run',
        'required_permissions': ['rebate_settlement_run:read'],
        'icon': 'Refresh',
        'color': '#f59e0b',
        'sort_order': 5,
        'description': '返利结算运行：挑单 / 执行 / 重试',
    },
)

DATA_PERMISSION_HINT = {
    'resource_types': [],
    'message': '返利单据随客户/供应商档案继承数据权限',
}


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (name,)).fetchone())


def _do_sequences(conn: sqlite3.Connection) -> dict:
    ids = {}
    if not _table_exists(conn, 'number_sequences'):
        print('  - [SKIP] 表 number_sequences 不存在, 跳过编号序列种子')
        return ids
    for code, name, pattern, date_field, start_value, on_exhaust, desc in SEQUENCES:
        row = conn.execute(
            'SELECT id FROM number_sequences WHERE code=?', (code,)).fetchone()
        if row:
            conn.execute(
                "UPDATE number_sequences SET status='active' WHERE id=?", (row[0],))
            ids[code] = int(row[0])
            print('  - [SKIP] 编号序列 %s 已存在 (id=%s)' % (code, row[0]))
            continue
        cur = conn.execute(
            'INSERT INTO number_sequences '
            '(code, name, pattern, scope_fields, date_field, start_value, '
            ' on_exhaust, preview, status, description, created_at) '
            "VALUES (?, ?, ?, NULL, ?, ?, ?, NULL, 'active', ?, datetime('now'))",
            (code, name, pattern, date_field, start_value, on_exhaust, desc))
        ids[code] = int(cur.lastrowid)
        print('  - [NEW] 编号序列 %s (id=%s)' % (code, cur.lastrowid))
    return ids


def _do_contract_type(conn: sqlite3.Connection, sequence_id) -> None:
    if not _table_exists(conn, 'rebate_contract_type'):
        print('  - [SKIP] 表 rebate_contract_type 不存在（先执行 sync_schema --execute）')
        return
    row = conn.execute(
        'SELECT id FROM rebate_contract_type WHERE code=?',
        (CONTRACT_TYPE['code'],)).fetchone()
    if row:
        conn.execute(
            "UPDATE rebate_contract_type SET status='active', number_sequence_id=COALESCE("
            'number_sequence_id, ?) WHERE id=?', (sequence_id, row[0]))
        print('  - [SKIP] 合同类型 %s 已存在 (id=%s)' % (CONTRACT_TYPE['code'], row[0]))
        return
    cols = (
        'code', 'name', 'description', 'direction',
        'default_settlement_basis', 'default_accrual_basis',
        'default_accrual_frequency', 'default_tier_mode', 'default_partial_mode',
        'default_settlement_method', 'default_rounding_mode',
        'default_rounding_scale', 'allow_negative_rebate', 'allow_clawback',
        'approval_required', 'number_sequence_id', 'status', 'created_at',
    )
    placeholders = ', '.join(['?'] * (len(cols) - 1)) + ", datetime('now')"
    values = (
        CONTRACT_TYPE['code'], CONTRACT_TYPE['name'], CONTRACT_TYPE['description'],
        CONTRACT_TYPE['direction'], CONTRACT_TYPE['default_settlement_basis'],
        CONTRACT_TYPE['default_accrual_basis'],
        CONTRACT_TYPE['default_accrual_frequency'],
        CONTRACT_TYPE['default_tier_mode'], CONTRACT_TYPE['default_partial_mode'],
        CONTRACT_TYPE['default_settlement_method'],
        CONTRACT_TYPE['default_rounding_mode'],
        CONTRACT_TYPE['default_rounding_scale'],
        CONTRACT_TYPE['allow_negative_rebate'], CONTRACT_TYPE['allow_clawback'],
        CONTRACT_TYPE['approval_required'], sequence_id, 'active',
    )
    conn.execute(
        'INSERT INTO rebate_contract_type (%s) VALUES (%s)'
        % (', '.join(cols), placeholders), values)
    print('  - [NEW] 合同类型 %s（绑定编号序列 id=%s）'
          % (CONTRACT_TYPE['code'], sequence_id))


def _do_enums(conn: sqlite3.Connection) -> None:
    if not (_table_exists(conn, 'enum_types') and _table_exists(conn, 'enum_values')):
        print('  - enum_types / enum_values 不存在, 跳过枚举种子')
        return
    for type_id, type_name, description, values in ENUM_SEEDS:
        if conn.execute('SELECT 1 FROM enum_types WHERE id=?', (type_id,)).fetchone():
            print('  - [SKIP] 枚举类型 %s 已存在' % type_id)
        else:
            conn.execute(
                "INSERT INTO enum_types (id, name, category, mutability, "
                "dimension_schema, description, created_at) "
                "VALUES (?, ?, 'business', 'extensible', NULL, ?, datetime('now'))",
                (type_id, type_name, description))
            print('  - [NEW] 枚举类型 %s (%s)' % (type_id, type_name))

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
            print('    - [NEW] 枚举值 %s.%s' % (type_id, code))


def _do_permissions(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, 'permissions'):
        print('  - permissions 表不存在, 跳过权限写入')
        return
    created = 0
    for code, name, resource_type, action in PERMISSIONS:
        cur = conn.execute(
            'INSERT OR IGNORE INTO permissions (code, name, resource_type, action) '
            'VALUES (?, ?, ?, ?)', (code, name, resource_type, action))
        if cur.rowcount:
            created += 1
            print('  - [NEW] 权限 %s' % code)
    print('  - [SUMMARY] permissions: +%s' % created)


def _do_grants(conn: sqlite3.Connection) -> None:
    if not (_table_exists(conn, 'permissions')
            and _table_exists(conn, 'permission_sets')
            and _table_exists(conn, 'permission_set_permissions')):
        print('  - 权限集相关表缺失, 跳过授权')
        return
    cols = {row[1] for row in
            conn.execute('PRAGMA table_info(permission_set_permissions)')}
    id_col = ('permission_set_id' if 'permission_set_id' in cols
              else 'role_id' if 'role_id' in cols else '')
    if not id_col:
        return
    has_code_col = 'permission_code' in cols
    granted = 0
    for set_code in GRANT_TO_SETS:
        row = conn.execute(
            'SELECT id FROM permission_sets WHERE code=? AND is_active=1',
            (set_code,)).fetchone()
        if not row:
            print('  - [WARN] 权限集 %s 不存在, 跳过授权' % set_code)
            continue
        set_id = row[0]
        for code, _name, _rtype, _action in PERMISSIONS:
            prow = conn.execute(
                'SELECT id FROM permissions WHERE code=?', (code,)).fetchone()
            if not prow:
                continue
            if conn.execute(
                    'SELECT 1 FROM permission_set_permissions WHERE %s=? '
                    'AND permission_id=?' % id_col,
                    (set_id, prow[0])).fetchone():
                continue
            if has_code_col:
                conn.execute(
                    'INSERT INTO permission_set_permissions '
                    '(%s, permission_code, permission_id, granted, created_at) '
                    "VALUES (?, ?, ?, 1, datetime('now'))" % id_col,
                    (set_id, code, prow[0]))
            else:
                conn.execute(
                    'INSERT INTO permission_set_permissions '
                    '(%s, permission_id, granted, created_at) '
                    "VALUES (?, ?, 1, datetime('now'))" % id_col,
                    (set_id, prow[0]))
            granted += 1
    print('  - [SUMMARY] permission_set_permissions: +%s' % granted)


def _upsert_root_menu(conn: sqlite3.Connection) -> None:
    row = conn.execute(
        'SELECT 1 FROM menus WHERE menu_code=?', (ROOT_MENU['menu_code'],)).fetchone()
    if row:
        return
    conn.execute(
        'INSERT INTO menus (menu_code, menu_name, menu_path, page_type, '
        'object_types, primary_object_type, bo_bindings, required_permissions, '
        'parent_menu, icon, color, description, sort_order, is_active, '
        'show_in_sidebar, auto_generated) '
        "VALUES (?, ?, '', '', '[]', '', '[]', '[]', '', ?, ?, ?, ?, 1, 1, 0)",
        (ROOT_MENU['menu_code'], ROOT_MENU['menu_name'], ROOT_MENU['icon'],
         ROOT_MENU['color'], ROOT_MENU['description'], ROOT_MENU['sort_order']))
    print('  - [NEW] 父菜单 %s' % ROOT_MENU['menu_code'])


def _upsert_menu(conn: sqlite3.Connection, menu: dict) -> None:
    required = json.dumps(menu['required_permissions'], ensure_ascii=False)
    object_types = json.dumps([menu['bo_id']], ensure_ascii=False)
    bindings = json.dumps([{
        'bo_id': menu['bo_id'],
        'role': 'primary',
        'include_actions': ['create', 'read', 'update', 'delete', 'list'],
    }], ensure_ascii=False)
    existing = conn.execute(
        'SELECT 1 FROM menus WHERE menu_code=?', (menu['menu_code'],)).fetchone()
    if existing:
        conn.execute(
            'UPDATE menus SET menu_name=?, menu_path=?, page_type=?, '
            'object_types=?, primary_object_type=?, bo_bindings=?, '
            'required_permissions=?, parent_menu=?, icon=?, color=?, '
            'description=?, sort_order=?, is_active=1, show_in_sidebar=1 '
            'WHERE menu_code=?',
            (menu['menu_name'], menu['menu_path'], 'object_list', object_types,
             menu['bo_id'], bindings, required, SCOPE_ROOT, menu['icon'],
             menu['color'], menu['description'], menu['sort_order'],
             menu['menu_code']))
        print('  - [UPDATE] 菜单 %s' % menu['menu_code'])
    else:
        conn.execute(
            "INSERT INTO menus (menu_code, menu_name, menu_path, page_type, "
            "object_types, primary_object_type, bo_bindings, "
            "required_permissions, parent_menu, icon, color, description, "
            "sort_order, is_active, show_in_sidebar, auto_generated) "
            "VALUES (?, ?, ?, 'object_list', ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 1, 0)",
            (menu['menu_code'], menu['menu_name'], menu['menu_path'],
             object_types, menu['bo_id'], bindings, required, SCOPE_ROOT,
             menu['icon'], menu['color'], menu['description'],
             menu['sort_order']))
        print('  - [NEW] 菜单 %s (%s)' % (menu['menu_code'], menu['menu_name']))

    if not _table_exists(conn, 'menu_permissions'):
        return
    hint = json.dumps(DATA_PERMISSION_HINT, ensure_ascii=False)
    row = conn.execute(
        'SELECT 1 FROM menu_permissions WHERE menu_code=?',
        (menu['menu_code'],)).fetchone()
    if row:
        conn.execute(
            'UPDATE menu_permissions SET menu_name=?, menu_path=?, '
            'required_permissions=?, parent_menu=?, icon=?, sort_order=?, '
            'is_active=1, data_permission_hint=? WHERE menu_code=?',
            (menu['menu_name'], menu['menu_path'], required, SCOPE_ROOT,
             menu['icon'], menu['sort_order'], hint, menu['menu_code']))
    else:
        conn.execute(
            'INSERT INTO menu_permissions (menu_code, menu_name, menu_path, '
            'required_permissions, required_any_permission, parent_menu, '
            'icon, sort_order, is_active, data_permission_hint) '
            'VALUES (?, ?, ?, ?, 0, ?, ?, ?, 1, ?)',
            (menu['menu_code'], menu['menu_name'], menu['menu_path'], required,
             SCOPE_ROOT, menu['icon'], menu['sort_order'], hint))


def _do_menus(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, 'menus'):
        print('  - menus 表不存在, 跳过菜单写入')
        return
    _upsert_root_menu(conn)
    for menu in MENUS:
        _upsert_menu(conn, menu)


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    print('[v432] 开始: 返利域 W0 种子（编号 / 类型 / 权限 / 菜单）')
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        sequences = _do_sequences(conn)
        _do_enums(conn)
        _do_contract_type(conn, sequences.get('REBATE_CONTRACT'))
        _do_permissions(conn)
        _do_grants(conn)
        _do_menus(conn)
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify(db_path: Path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v432] FAIL: DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        if _table_exists(conn, 'number_sequences'):
            for code, _name, _pattern, _df, _sv, _oe, _desc in SEQUENCES:
                if not conn.execute(
                        "SELECT 1 FROM number_sequences WHERE code=? AND status='active'",
                        (code,)).fetchone():
                    print('[v432] FAIL: 缺编号序列 %s' % code)
                    return False

        if not _table_exists(conn, 'rebate_contract_type'):
            print('[v432] FAIL: 缺表 rebate_contract_type（先执行 sync_schema --execute）')
            return False
        row = conn.execute(
            'SELECT id, number_sequence_id, status FROM rebate_contract_type '
            'WHERE code=?', (CONTRACT_TYPE['code'],)).fetchone()
        if not row:
            print('[v432] FAIL: 缺合同类型 %s' % CONTRACT_TYPE['code'])
            return False
        if not row[1] or row[2] != 'active':
            print('[v432] FAIL: 合同类型编号序列未绑定或未启用: %s' % (row,))
            return False

        if _table_exists(conn, 'permissions'):
            for code, _name, _rtype, _action in PERMISSIONS:
                if not conn.execute('SELECT 1 FROM permissions WHERE code=?',
                                    (code,)).fetchone():
                    print('[v432] FAIL: 缺权限 %s' % code)
                    return False

        if _table_exists(conn, 'menus'):
            if not conn.execute('SELECT 1 FROM menus WHERE menu_code=?',
                                (SCOPE_ROOT,)).fetchone():
                print('[v432] FAIL: 缺父菜单 %s' % SCOPE_ROOT)
                return False
            for menu in MENUS:
                row = conn.execute(
                    'SELECT page_type, is_active, show_in_sidebar, '
                    'primary_object_type, required_permissions, parent_menu '
                    'FROM menus WHERE menu_code=?',
                    (menu['menu_code'],)).fetchone()
                if not row:
                    print('[v432] FAIL: 缺菜单 %s' % menu['menu_code'])
                    return False
                if (row[0] != 'object_list' or not row[1] or not row[2]
                        or row[3] != menu['bo_id'] or row[5] != SCOPE_ROOT):
                    print('[v432] FAIL: 菜单属性不符 %s: %s'
                          % (menu['menu_code'], (row,)))
                    return False
                if menu['required_permissions'][0] not in (row[4] or ''):
                    print('[v432] FAIL: 菜单权限门槛缺失 %s' % menu['menu_code'])
                    return False
    finally:
        conn.close()
    print('[v432] PASS: 编号 / 类型 / 权限 / 菜单就绪')
    return True


def rollback(db_path: Path) -> bool:
    db_path = Path(db_path)
    print('[v432] 开始回滚: 编号/类型退役 + 菜单退役')
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        if _table_exists(conn, 'number_sequences'):
            for code, _name, _pattern, _df, _sv, _oe, _desc in SEQUENCES:
                conn.execute(
                    "UPDATE number_sequences SET status='inactive' WHERE code=?",
                    (code,))
        if _table_exists(conn, 'rebate_contract_type'):
            conn.execute(
                "UPDATE rebate_contract_type SET status='inactive' WHERE code=?",
                (CONTRACT_TYPE['code'],))
        if _table_exists(conn, 'menus'):
            for menu in MENUS:
                conn.execute('UPDATE menus SET is_active=0 WHERE menu_code=?',
                             (menu['menu_code'],))
            conn.execute('UPDATE menus SET is_active=0 WHERE menu_code=?',
                         (SCOPE_ROOT,))
        if _table_exists(conn, 'menu_permissions'):
            for menu in MENUS:
                conn.execute('DELETE FROM menu_permissions WHERE menu_code=?',
                             (menu['menu_code'],))
        if _table_exists(conn, 'permission_set_permissions'):
            for code, _name, _rtype, _action in PERMISSIONS:
                prow = conn.execute(
                    'SELECT id FROM permissions WHERE code=?', (code,)).fetchone()
                if prow:
                    conn.execute(
                        'DELETE FROM permission_set_permissions '
                        'WHERE permission_id=?', (prow[0],))
        conn.commit()
        print('[v432] 回滚完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v432] 回滚失败: %s' % exc)
        return False
    finally:
        conn.close()


downgrade = rollback

if __name__ == '__main__':
    import sys

    path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path('meta.db')
    migrate(path)
    verify(path)