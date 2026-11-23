# -*- coding: utf-8 -*-
"""[P0 T3 2026-11-23] 资产域参数与字典种子（主库 rollout）

依据:
  docs/specs/spec-asset-procurement-lifecycle-2026-11-22.md §6.5 / §11 G8 / §13 种子
  docs/specs/asset-p0-schema-exec-2026-11-22/spec.md

内容:
  1. `control_parameter_defs` + `control_parameter_values`：11 个资产参数（全局默认，
     维度全空 + specificity_rank=100，作为「阈值覆盖模板」的基座）；
  2. `number_sequences`：`EQUIPMENT_NO` —— 从 `meta/schemas/equipment.yaml`
     的 `seeds.numbering` 现场读取，不手抄模式；
  3. `inventory_transaction_types`：`ISSUE_TO_ASSET`（库存转资产出库，direction=out，
     affects_on_hand=1），供 `inventory_issue` 建卡模式使用。

单一真源:
  - 参数默认值真源 = 本迁移（spec §6.5 明确「代码不得再写死默认值」）；
  - 设备编号模式真源 = equipment.yaml `seeds.numbering`，本文件只负责落库。

不变量:
  - `control_parameter_defs.domain` 仅允许 sales/procurement/inventory/tolerance/
    platform/demand/billing；资产参数按语义借用 procurement/inventory/tolerance，
    **不扩平台 CHECK**（spec §6.6 决议：不改平台表）；
  - 全部幂等：按业务键先查后写，重复执行 [SKIP]/[SYNC]。
"""

import sqlite3
import sys
from datetime import datetime
from pathlib import Path

MIGRATION_NAME = 'v357__asset_p0_parameters_seed'

TENANT_ID = 1
TYPES_TABLE = 'inventory_transaction_types'

#: 11 个资产参数: (code, name, domain, value_type, default_value, description)
PARAMETERS = (
    ('asset.capitalization.threshold', '资本化金额阈值', 'procurement', 'decimal',
     '5000', '达到该金额建固定资产卡；按物料组映射资产类别覆盖'),
    ('asset.low_value.threshold', '低值资产上限', 'procurement', 'decimal',
     '20000', '≥资本化阈值且 < 本值：建台账、NOT_CAPITALIZED、low_value_flag=1'),
    ('asset.capitalization.currency', '资本化阈值币种', 'procurement', 'string',
     'CNY', '资本化阈值的比较币种'),
    ('asset.ledger.creation_timing', '台账建卡时点', 'inventory', 'string',
     'receipt', 'receipt/inventory_issue/installation —— 唯一建卡参数'),
    ('asset.receipt.destination', '收货默认去向', 'inventory', 'string',
     'INVENTORY', 'INVENTORY/ASSET_DIRECT，PO 行可覆盖'),
    ('asset.cost.tolerance_pct', '成本差异容差%', 'tolerance', 'decimal',
     '5', '发票与 PO 成本差异容差百分比'),
    ('asset.cost.variance.approval_pct', '差异审批比例%', 'tolerance', 'decimal',
     '10', '差异比例超过该值需审批'),
    ('asset.cost.variance.approval_amount', '差异审批金额', 'tolerance', 'decimal',
     '50000', '差异金额超过该值需审批'),
    ('asset.nonserial.unit_card', '非序列逐件拆卡', 'procurement', 'bool',
     'false', 'false=一行一卡；true=按数量逐件拆卡'),
    ('asset.nonserial.max_cards', '逐件拆卡上限', 'procurement', 'int',
     '50', '非序列逐件拆卡的单行最大卡数'),
    ('asset.capitalization.date_basis', '资本化日期基准', 'procurement', 'string',
     'commissioning', 'commissioning/acceptance/receipt'),
)

#: 库存转资产出库: (code, name, category, direction, affects_on_hand, sort_order, description)
ISSUE_TO_ASSET = ('ISSUE_TO_ASSET', '库存转资产出库', 'issue', 'out', 1, 70,
                  '库存物料领用转资产卡：出库扣减库存 + 序列 in_stores→issued + 建卡')


def _now() -> str:
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
        (name,)).fetchone() is not None


def _equipment_numbering() -> dict:
    """从声明读取设备编号序列（单一真源），不手抄 pattern。"""
    import yaml
    root = Path(__file__).resolve().parents[2]
    path = root / 'meta' / 'schemas' / 'equipment.yaml'
    with open(path, 'r', encoding='utf-8') as handle:
        data = yaml.safe_load(handle)
    numbering = (data.get('seeds') or {}).get('numbering')
    if not isinstance(numbering, dict) or not numbering.get('code'):
        raise RuntimeError('equipment.yaml 缺 seeds.numbering 声明')
    return numbering


# ────────────────────────────────────────────
# migrate 子步骤
# ────────────────────────────────────────────

def _do_parameters(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, 'control_parameter_defs'):
        raise RuntimeError('control_parameter_defs 不存在')
    now = _now()
    for code, name, domain, value_type, default_value, desc in PARAMETERS:
        row = conn.execute(
            'SELECT id FROM control_parameter_defs WHERE tenant_id=? AND code=?',
            (TENANT_ID, code)).fetchone()
        if row:
            conn.execute(
                'UPDATE control_parameter_defs SET name=?, domain=?, value_type=?, '
                'default_value=?, description=?, updated_at=? WHERE id=?',
                (name, domain, value_type, default_value, desc, now, row[0]))
            print('  - [SYNC] 参数 %s' % code)
            continue
        conn.execute(
            'INSERT INTO control_parameter_defs (code, name, domain, value_type, '
            'default_value, description, status, created_at, tenant_id) '
            "VALUES (?, ?, ?, ?, ?, ?, 'active', ?, ?)",
            (code, name, domain, value_type, default_value, desc, now, TENANT_ID))
        print('  - [NEW] 参数 %s' % code)


def _do_parameter_values(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, 'control_parameter_values'):
        raise RuntimeError('control_parameter_values 不存在')
    now = _now()
    for code, _name, _domain, _vt, default_value, _desc in PARAMETERS:
        row = conn.execute(
            'SELECT id FROM control_parameter_defs WHERE tenant_id=? AND code=?',
            (TENANT_ID, code)).fetchone()
        if not row:
            raise RuntimeError('参数定义缺失: %s' % code)
        def_id = row[0]
        value_row = conn.execute(
            'SELECT id FROM control_parameter_values WHERE control_parameter_id=? '
            'AND tenant_id=? AND org_id IS NULL AND document_type_id IS NULL '
            'AND line_type_id IS NULL AND item_group_id IS NULL',
            (def_id, TENANT_ID)).fetchone()
        if value_row:
            conn.execute(
                'UPDATE control_parameter_values SET value=?, status=\'active\' '
                'WHERE id=?', (default_value, value_row[0]))
            print('  - [SYNC] 参数值 %s' % code)
            continue
        conn.execute(
            'INSERT INTO control_parameter_values (control_parameter_id, '
            'specificity_rank, value, status, created_at, tenant_id) '
            "VALUES (?, 100, ?, 'active', ?, ?)",
            (def_id, default_value, now, TENANT_ID))
        print('  - [NEW] 参数值 %s' % code)


def _do_number_sequence(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, 'number_sequences'):
        raise RuntimeError('number_sequences 不存在')
    numbering = _equipment_numbering()
    code = numbering['code']
    if conn.execute('SELECT id FROM number_sequences WHERE code=?',
                    (code,)).fetchone():
        print('  - [SKIP] 编号序列 %s 已存在' % code)
        return
    conn.execute(
        'INSERT INTO number_sequences (code, name, pattern, date_field, '
        'start_value, on_exhaust, status, description, created_at) '
        "VALUES (?, ?, ?, ?, ?, ?, 'active', ?, ?)",
        (code, numbering['name'], numbering['pattern'],
         numbering.get('date_field'), int(numbering.get('start_value') or 1),
         numbering.get('on_exhaust') or 'error',
         '设备台账编号（声明真源 meta/schemas/equipment.yaml seeds.numbering）',
         _now()))
    print('  - [NEW] 编号序列 %s（%s）' % (code, numbering['pattern']))


def _do_transaction_type(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, TYPES_TABLE):
        raise RuntimeError('%s 不存在' % TYPES_TABLE)
    code, name, category, direction, affects, sort_order, desc = ISSUE_TO_ASSET
    if conn.execute('SELECT id FROM %s WHERE code=?' % TYPES_TABLE,
                    (code,)).fetchone():
        print('  - [SKIP] 移动类型 %s 已存在' % code)
        return
    conn.execute(
        'INSERT INTO %s (code, name, category, direction, affects_on_hand, '
        'status, sort_order, description, created_at) '
        "VALUES (?, ?, ?, ?, ?, 'active', ?, ?, ?)" % TYPES_TABLE,
        (code, name, category, direction, affects, sort_order, desc, _now()))
    print('  - [NEW] 移动类型 %s（%s）' % (code, name))


# ────────────────────────────────────────────
# migrate / verify / rollback
# ────────────────────────────────────────────

def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v357] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=60)
    try:
        print('[v357] 开始: 资产域参数与字典种子')
        conn.execute('BEGIN IMMEDIATE')
        _do_parameters(conn)
        _do_parameter_values(conn)
        _do_number_sequence(conn)
        _do_transaction_type(conn)
        conn.commit()
        print('[v357] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v357] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def _verify_rows(conn: sqlite3.Connection) -> bool:
    ok = True

    # 1) 参数定义 + 全局取值
    for code, _name, domain, value_type, default_value, _desc in PARAMETERS:
        row = conn.execute(
            'SELECT id, domain, value_type, default_value, status '
            'FROM control_parameter_defs WHERE tenant_id=? AND code=?',
            (TENANT_ID, code)).fetchone()
        if not row:
            print('[v357 verify] FAIL: 缺参数 %s' % code)
            ok = False
            continue
        if row[1] != domain or row[2] != value_type or row[4] != 'active':
            print('[v357 verify] FAIL: 参数属性不符 %s' % code)
            ok = False
        if str(row[3]) != str(default_value):
            print('[v357 verify] FAIL: 参数默认值不符 %s (%r != %r)'
                  % (code, row[3], default_value))
            ok = False
        value_row = conn.execute(
            'SELECT value, status FROM control_parameter_values '
            'WHERE control_parameter_id=? AND tenant_id=? AND org_id IS NULL '
            'AND document_type_id IS NULL AND line_type_id IS NULL '
            'AND item_group_id IS NULL', (row[0], TENANT_ID)).fetchone()
        if not value_row:
            print('[v357 verify] FAIL: 缺全局参数值 %s' % code)
            ok = False
        elif str(value_row[0]) != str(default_value) or value_row[1] != 'active':
            print('[v357 verify] FAIL: 全局参数值不符 %s' % code)
            ok = False

    # 2) 设备编号序列
    numbering = _equipment_numbering()
    seq = conn.execute(
        'SELECT pattern, status FROM number_sequences WHERE code=?',
        (numbering['code'],)).fetchone()
    if not seq:
        print('[v357 verify] FAIL: 缺编号序列 %s' % numbering['code'])
        ok = False
    elif seq[0] != numbering['pattern'] or seq[1] != 'active':
        print('[v357 verify] FAIL: 编号序列模式不符 %s' % numbering['code'])
        ok = False

    # 3) 库存转资产移动类型
    code, _n, category, direction, affects, _s, _d = ISSUE_TO_ASSET
    if not _table_exists(conn, TYPES_TABLE):
        print('[v357 verify] FAIL: 缺表 %s' % TYPES_TABLE)
        ok = False
    else:
        row = conn.execute(
            'SELECT category, direction, affects_on_hand, status FROM %s '
            'WHERE code=?' % TYPES_TABLE, (code,)).fetchone()
        if not row:
            print('[v357 verify] FAIL: 缺移动类型 %s' % code)
            ok = False
        elif (row[0], row[1], int(row[2]), row[3]) != (
                category, direction, int(affects), 'active'):
            print('[v357 verify] FAIL: 移动类型属性不符 %s' % code)
            ok = False
    return ok


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v357 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        ok = _verify_rows(conn)
        print('[v357 verify]', 'PASS' if ok else 'FAIL')
        return ok
    finally:
        conn.close()


def rollback(db_path) -> bool:
    """回退本迁移写入的种子（被业务引用时拒绝删除移动类型/序列）。"""
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v357 rollback] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        conn.execute('BEGIN IMMEDIATE')
        # 参数值 + 参数定义
        for code, _name, _d, _vt, _dv, _desc in PARAMETERS:
            row = conn.execute(
                'SELECT id FROM control_parameter_defs WHERE tenant_id=? AND code=?',
                (TENANT_ID, code)).fetchone()
            if not row:
                continue
            conn.execute(
                'DELETE FROM control_parameter_values WHERE control_parameter_id=?',
                (row[0],))
            conn.execute('DELETE FROM control_parameter_defs WHERE id=?', (row[0],))
            print('  - [DROP] 参数 %s' % code)

        # 移动类型：被库存事务引用则保留
        code = ISSUE_TO_ASSET[0]
        row = conn.execute('SELECT id FROM %s WHERE code=?' % TYPES_TABLE,
                           (code,)).fetchone() if _table_exists(conn, TYPES_TABLE) \
            else None
        if row:
            used = conn.execute(
                'SELECT 1 FROM inventory_transactions WHERE transaction_type_id=? LIMIT 1',
                (row[0],)).fetchone() if _table_exists(conn, 'inventory_transactions') \
                else None
            if used:
                print('  - [KEEP] 移动类型 %s 已被库存事务引用' % code)
            else:
                conn.execute('DELETE FROM %s WHERE id=?' % TYPES_TABLE, (row[0],))
                print('  - [DROP] 移动类型 %s' % code)

        # 编号序列：已有设备则保留
        numbering = _equipment_numbering()
        row = conn.execute('SELECT id FROM number_sequences WHERE code=?',
                           (numbering['code'],)).fetchone()
        if row:
            used = conn.execute('SELECT 1 FROM equipment LIMIT 1').fetchone() \
                if _table_exists(conn, 'equipment') else None
            if used:
                print('  - [KEEP] 编号序列 %s 已有设备引用' % numbering['code'])
            else:
                conn.execute('DELETE FROM number_sequences WHERE id=?', (row[0],))
                print('  - [DROP] 编号序列 %s' % numbering['code'])
        conn.commit()
        print('[v357 rollback] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v357 rollback] 失败: %s' % exc)
        return False
    finally:
        conn.close()


downgrade = rollback


if __name__ == '__main__':
    root_dir = Path(__file__).resolve().parents[2]
    if str(root_dir) not in sys.path:
        sys.path.insert(0, str(root_dir))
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
