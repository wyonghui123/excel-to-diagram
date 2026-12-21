# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 服务测试在内存库建最小表（复用 v548 迁移/明细 DDL）并直接翻批次状态构造门禁场景。
"""薪资结果承接服务（B6 / P1-T2 导入 + T3 对账 + T4 发布撤销）。

依据: docs/specs/spec-hcm-payroll-result-payslip-2026-12-13.md §3.1 ~ §3.6
  · 首导落库：status=IMPORTED，汇总三列 = 明细聚合，员工数去重统计
  · 幂等：(tenant_id, source_system, source_batch_no) 重导全量替换明细，批次 id 不变
  · 校验失败零写入：TOTAL_MISMATCH / MULTI_CURRENCY / INVALID_LINE（带行号）
  · 状态门禁：PUBLISHED → IMMUTABLE；REVOKED → INVALID_STATE
  · 对账：结果明细 vs B1 导出基线（payroll_item → source_item_code 映射），
    strict 差异先落摘要再抛 PayrollReconcileDiff；warn 需 override_reason 放行
  · 发布：工资条快照 = 明细聚合（逐分相等），回填 payslip_id；撤销保留数据但员工不可见
"""

import sqlite3

import pytest

from meta.migrations import v548__hcm_payroll_result_payslip as v548
from meta.services import payroll_result_service as svc
from meta.tests import test_db_support as _tds
from meta.tests.test_db_support import _AdapterCompatConnection
import tempfile
from pathlib import Path

def _p2_mem_conn():
    return _AdapterCompatConnection(
        _tds.make_ds(Path(tempfile.mkdtemp(prefix='p2_')), 'mem.db'))

PERIOD_DDL = """CREATE TABLE payroll_periods (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    period_code VARCHAR(40) NOT NULL,
    period_start DATETIME,
    period_end DATETIME,
    status VARCHAR(16) NOT NULL DEFAULT 'OPEN',
    org_id INTEGER,
    tenant_id INTEGER NOT NULL DEFAULT 1
)"""

EMPLOYEE_DDL = """CREATE TABLE employees (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    employee_no VARCHAR(40) NOT NULL,
    name VARCHAR(200),
    tenant_id INTEGER NOT NULL DEFAULT 1
)"""

CURRENCY_DDL = """CREATE TABLE currencies (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(3) NOT NULL,
    name VARCHAR(100),
    tenant_id INTEGER NOT NULL DEFAULT 1
)"""

# B1 导出批次（对账基线）最小表：只保留对账读取的列
PAYROLL_INPUT_DDL = """CREATE TABLE attendance_payroll_inputs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(40) NOT NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'DRAFT',
    tenant_id INTEGER NOT NULL DEFAULT 1
)"""

PAYROLL_INPUT_LINE_DDL = """CREATE TABLE attendance_payroll_input_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id INTEGER NOT NULL,
    employee_id INTEGER NOT NULL,
    item_code VARCHAR(64) NOT NULL,
    quantity DECIMAL(18, 4),
    amount DECIMAL(18, 2),
    org_id INTEGER,
    tenant_id INTEGER NOT NULL DEFAULT 1
)"""

# 工资项映射（对账白名单唯一真源：source_item_code 非空）
PAYROLL_ITEM_DDL = """CREATE TABLE payroll_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(64) NOT NULL,
    source_item_code VARCHAR(64),
    tenant_id INTEGER NOT NULL DEFAULT 1
)"""


@pytest.fixture
def conn():
    connection = _p2_mem_conn()
    connection.row_factory = sqlite3.Row
    for sql in (PERIOD_DDL, EMPLOYEE_DDL, CURRENCY_DDL, PAYROLL_INPUT_DDL,
                PAYROLL_INPUT_LINE_DDL, PAYROLL_ITEM_DDL,
                v548.TABLE_BATCH_SQL, v548.TABLE_LINE_SQL,
                v548.TABLE_PAYSLIP_SQL):
        connection.execute(sql)
    for sql in (v548.INDEX_BATCH_SQLS + v548.INDEX_LINE_SQLS
                + v548.INDEX_PAYSLIP_SQLS):
        connection.execute(sql)
    connection.execute(
        "INSERT INTO payroll_periods (id, period_code, period_start, period_end, "
        "status, tenant_id) VALUES (1, '2026-12', '2026-12-01', '2026-12-31', "
        "'OPEN', 1)")
    connection.execute(
        "INSERT INTO employees (id, employee_no, name, tenant_id) VALUES "
        "(1, 'E001', '张三', 1)")
    connection.execute(
        "INSERT INTO employees (id, employee_no, name, tenant_id) VALUES "
        "(2, 'E002', '李四', 1)")
    connection.execute(
        "INSERT INTO currencies (id, code, name, tenant_id) VALUES (1, 'CNY', '人民币', 1)")
    # 对账基线：B1 已导出批次 #1 + 两名员工的应发/扣款明细
    connection.execute(
        "INSERT INTO attendance_payroll_inputs (id, code, status, tenant_id) "
        "VALUES (1, 'API-202612-001', 'EXPORTED', 1)")
    for employee_id, item_code, amount in (
            (1, 'ATT_BASE_SALARY', 8000), (2, 'ATT_BASE_SALARY', 5000),
            (1, 'ATT_SOCIAL_INSURANCE', 1200), (2, 'ATT_SOCIAL_INSURANCE', 800)):
        connection.execute(
            "INSERT INTO attendance_payroll_input_lines (batch_id, employee_id, "
            "item_code, quantity, amount, tenant_id) VALUES (1, ?, ?, NULL, ?, 1)",
            (employee_id, item_code, amount))
    for code, source_item_code in (
            ('BASE_SALARY', 'ATT_BASE_SALARY'),
            ('SOCIAL_INSURANCE', 'ATT_SOCIAL_INSURANCE')):
        connection.execute(
            "INSERT INTO payroll_items (code, source_item_code, tenant_id) "
            "VALUES (?, ?, 1)", (code, source_item_code))
    try:
        yield connection
    finally:
        connection.close()


def _payload():
    """2 名员工 × 应发/扣款 + 单位成本/统计项（后两类不进净额）。"""
    return {
        'payroll_period_id': 1,
        'source_system': 'SAP_HCM',
        'source_batch_no': 'B-001',
        'attendance_payroll_input_id': 1,
        'currency_id': 1,
        'total': {'employee_count': 2, 'gross': 13000.0,
                  'deduction': 2000.0, 'net': 11000.0},
        'lines': [
            {'employee_id': 1, 'employee_no': 'E001', 'item_code': 'BASE_SALARY',
             'item_name': '基本工资', 'category': 'EARNING', 'amount': 8000,
             'currency': 'CNY', 'source_line_no': 1},
            {'employee_id': 2, 'employee_no': 'E002', 'item_code': 'BASE_SALARY',
             'item_name': '基本工资', 'category': 'EARNING', 'amount': 5000,
             'currency': 'CNY', 'source_line_no': 2},
            {'employee_id': 1, 'employee_no': 'E001', 'item_code': 'SOCIAL_INSURANCE',
             'item_name': '社保个人部分', 'category': 'DEDUCTION', 'amount': 1200,
             'currency': 'CNY', 'source_line_no': 3},
            {'employee_id': 2, 'employee_no': 'E002', 'item_code': 'SOCIAL_INSURANCE',
             'item_name': '社保个人部分', 'category': 'DEDUCTION', 'amount': 800,
             'currency': 'CNY', 'source_line_no': 4},
            {'employee_id': 1, 'employee_no': 'E001', 'item_code': 'EMPLOYER_INSURANCE',
             'item_name': '单位社保', 'category': 'EMPLOYER_COST', 'amount': 3000,
             'currency': 'CNY', 'source_line_no': 5},
            {'employee_id': 1, 'employee_no': 'E001', 'item_code': 'ATTENDANCE_DAYS',
             'item_name': '出勤天数', 'category': 'STATISTIC', 'quantity': 22,
             'unit': 'DAY', 'amount': 22, 'currency': 'CNY', 'source_line_no': 6},
        ],
    }


def _count(conn, table):
    return conn.execute('SELECT COUNT(*) FROM %s' % table).fetchone()[0]


def _batch(conn, tenant_id=1, source_batch_no='B-001'):
    return conn.execute(
        'SELECT * FROM payroll_result_batches WHERE tenant_id = ? AND '
        'source_batch_no = ?', (tenant_id, source_batch_no)).fetchone()


# ----------------------------------------------------------------------
# 首导：落库 + 聚合
# ----------------------------------------------------------------------
def test_首次导入落库与汇总聚合(conn):
    result = svc.import_payroll_result(conn, 1, _payload())

    assert result['status'] == svc.STATUS_IMPORTED
    assert result['replaced'] is False
    assert result['employee_count'] == 2
    assert result['gross_total'] == 13000.0
    assert result['deduction_total'] == 2000.0
    assert result['net_total'] == 11000.0
    assert result['line_count'] == 6

    batch = _batch(conn)
    assert batch['id'] == result['id']
    assert batch['code'] == result['code']
    assert batch['status'] == 'IMPORTED'
    assert batch['imported_at']
    assert batch['payroll_period_id'] == 1
    assert batch['currency_id'] == 1
    assert batch['net_total'] == 11000.0
    assert _count(conn, 'payroll_result_lines') == 6


def test_未声明币种的明细按批次币种落库(conn):
    payload = _payload()
    for line in payload['lines']:
        line.pop('currency', None)

    svc.import_payroll_result(conn, 1, payload)

    currencies = {row['currency'] for row in conn.execute(
        'SELECT currency FROM payroll_result_lines').fetchall()}
    assert currencies == {'CNY'}


# ----------------------------------------------------------------------
# 幂等：同来源批次全量替换
# ----------------------------------------------------------------------
def test_同来源批次重导全量替换明细(conn):
    first = svc.import_payroll_result(conn, 1, _payload())

    again = _payload()
    again['lines'].append({
        'employee_id': 1, 'employee_no': 'E001', 'item_code': 'BONUS',
        'item_name': '绩效奖金', 'category': 'EARNING', 'amount': 100,
        'currency': 'CNY', 'source_line_no': 7,
    })
    again['total'] = {'employee_count': 2, 'gross': 13100.0,
                      'deduction': 2000.0, 'net': 11100.0}

    second = svc.import_payroll_result(conn, 1, again)

    assert second['replaced'] is True
    assert second['id'] == first['id']
    assert second['code'] == first['code']
    assert second['line_count'] == 7
    assert second['gross_total'] == 13100.0

    assert _count(conn, 'payroll_result_batches') == 1
    assert _count(conn, 'payroll_result_lines') == 7
    batch = _batch(conn)
    assert batch['status'] == 'IMPORTED'
    assert batch['gross_total'] == 13100.0


def test_不同来源系统的同批次号相互独立(conn):
    svc.import_payroll_result(conn, 1, _payload())

    other = _payload()
    other['source_system'] = 'WORKDAY'

    svc.import_payroll_result(conn, 1, other)

    assert _count(conn, 'payroll_result_batches') == 2


# ----------------------------------------------------------------------
# 校验失败零写入
# ----------------------------------------------------------------------
def test_汇总与明细聚合不一致零写入(conn):
    payload = _payload()
    payload['total']['gross'] = 12999.0

    with pytest.raises(ValueError, match=svc.CODE_TOTAL_MISMATCH):
        svc.import_payroll_result(conn, 1, payload)

    assert _count(conn, 'payroll_result_batches') == 0
    assert _count(conn, 'payroll_result_lines') == 0


def test_员工数与明细不一致零写入(conn):
    payload = _payload()
    payload['total']['employee_count'] = 3

    with pytest.raises(ValueError, match=svc.CODE_TOTAL_MISMATCH):
        svc.import_payroll_result(conn, 1, payload)

    assert _count(conn, 'payroll_result_batches') == 0


def test_明细多币种零写入(conn):
    payload = _payload()
    payload['lines'][1]['currency'] = 'USD'

    with pytest.raises(ValueError, match=svc.CODE_MULTI_CURRENCY):
        svc.import_payroll_result(conn, 1, payload)

    assert _count(conn, 'payroll_result_batches') == 0
    assert _count(conn, 'payroll_result_lines') == 0


@pytest.mark.parametrize('mutate, keyword', [
    (lambda line: line.update({'amount': 0}), 'amount'),
    (lambda line: line.update({'category': 'OTHER'}), 'category'),
    (lambda line: line.update({'employee_no': 'E999'}), '不匹配'),
    (lambda line: line.update({'employee_id': 99, 'employee_no': 'E099'}), '不存在'),
])
def test_非法行带行号零写入(conn, mutate, keyword):
    payload = _payload()
    mutate(payload['lines'][2])  # 第 3 行（source_line_no = 3）

    with pytest.raises(ValueError) as excinfo:
        svc.import_payroll_result(conn, 1, payload)

    message = str(excinfo.value)
    assert svc.CODE_INVALID_LINE in message
    assert '第 3 行' in message
    assert keyword in message
    assert _count(conn, 'payroll_result_batches') == 0


def test_周期不存在被拒(conn):
    payload = _payload()
    payload['payroll_period_id'] = 999

    with pytest.raises(ValueError, match=svc.CODE_PERIOD_NOT_FOUND):
        svc.import_payroll_result(conn, 1, payload)


def test_币种不存在被拒(conn):
    payload = _payload()
    payload['currency_id'] = 999

    with pytest.raises(ValueError, match=svc.CODE_CURRENCY_NOT_FOUND):
        svc.import_payroll_result(conn, 1, payload)


# ----------------------------------------------------------------------
# 状态门禁
# ----------------------------------------------------------------------
def test_已发布批次拒绝重导(conn):
    imported = svc.import_payroll_result(conn, 1, _payload())
    conn.execute("UPDATE payroll_result_batches SET status = 'PUBLISHED', "
                 "published_at = '2026-12-31 10:00:00' WHERE id = ?",
                 (imported['id'],))

    with pytest.raises(ValueError, match=svc.CODE_IMMUTABLE):
        svc.import_payroll_result(conn, 1, _payload())

    batch = _batch(conn)
    assert batch['status'] == 'PUBLISHED'
    assert _count(conn, 'payroll_result_lines') == 6


def test_已撤销批次拒绝重导(conn):
    imported = svc.import_payroll_result(conn, 1, _payload())
    conn.execute("UPDATE payroll_result_batches SET status = 'REVOKED' WHERE id = ?",
                 (imported['id'],))

    with pytest.raises(ValueError, match=svc.CODE_INVALID_STATE):
        svc.import_payroll_result(conn, 1, _payload())

    assert _count(conn, 'payroll_result_lines') == 6


def test_已对账批次重导回到已导入(conn):
    imported = svc.import_payroll_result(conn, 1, _payload())
    conn.execute("UPDATE payroll_result_batches SET status = 'RECONCILED', "
                 "reconcile_summary_json = '{\"missing\": 0}' WHERE id = ?",
                 (imported['id'],))

    result = svc.import_payroll_result(conn, 1, _payload())

    assert result['replaced'] is True
    batch = _batch(conn)
    assert batch['status'] == 'IMPORTED'
    assert batch['reconcile_summary_json'] is None


# ----------------------------------------------------------------------
# 对账（T3）：结果明细 vs B1 导出基线
# ----------------------------------------------------------------------
def _mismatch_payload():
    """E001 社保个人部分与基线不同（1200 → 1100），总额同步下调。"""
    payload = _payload()
    payload['lines'][2]['amount'] = 1100
    payload['total'] = {'employee_count': 2, 'gross': 13000.0,
                        'deduction': 1900.0, 'net': 11100.0}
    return payload


def test_对账零差异通过并落摘要(conn):
    imported = svc.import_payroll_result(conn, 1, _payload())

    result = svc.reconcile_payroll_result(conn, 1, imported['id'])

    assert result['status'] == svc.STATUS_RECONCILED
    assert result['baseline_missing'] is False
    assert result['summary']['blocking_total'] == 0
    # 单位成本 / 出勤天数不在 payroll_items 白名单 → 计 extra，不阻断
    assert result['summary']['counts']['extra'] == 2
    assert result['summary']['checked_keys'] == 4

    batch = _batch(conn)
    assert batch['status'] == 'RECONCILED'
    assert batch['reconcile_summary_json']
    assert batch['override_reason'] is None


def test_对账金额不符严格模式阻断且状态不变(conn):
    imported = svc.import_payroll_result(conn, 1, _mismatch_payload())

    with pytest.raises(svc.PayrollReconcileDiff) as excinfo:
        svc.reconcile_payroll_result(conn, 1, imported['id'])

    assert excinfo.value.code == svc.CODE_RECONCILE_DIFF
    assert excinfo.value.summary['counts']['amount_mismatch'] == 1
    assert excinfo.value.summary['blocking_total'] == 1

    batch = _batch(conn)
    assert batch['status'] == 'IMPORTED'  # 状态不变，仅落摘要
    assert '"amount_mismatch": 1' in batch['reconcile_summary_json']


def test_对账缺行计入missing(conn):
    payload = _payload()
    payload['lines'] = [line for line in payload['lines']
                        if not (line['employee_no'] == 'E002'
                                and line['item_code'] == 'SOCIAL_INSURANCE')]
    payload['total'] = {'employee_count': 2, 'gross': 13000.0,
                        'deduction': 1200.0, 'net': 11800.0}
    imported = svc.import_payroll_result(conn, 1, payload)

    with pytest.raises(svc.PayrollReconcileDiff) as excinfo:
        svc.reconcile_payroll_result(conn, 1, imported['id'])

    summary = excinfo.value.summary
    assert summary['counts']['missing'] == 1
    assert summary['counts']['amount_mismatch'] == 0
    assert summary['samples']['missing'][0]['item_code'] == 'ATT_SOCIAL_INSURANCE'
    assert _batch(conn)['status'] == 'IMPORTED'


def test_warn模式必须提供放行原因(conn):
    imported = svc.import_payroll_result(conn, 1, _mismatch_payload())

    with pytest.raises(ValueError, match=svc.CODE_INVALID_PAYLOAD):
        svc.reconcile_payroll_result(conn, 1, imported['id'],
                                     mode=svc.RECONCILE_WARN)

    assert _batch(conn)['status'] == 'IMPORTED'

    result = svc.reconcile_payroll_result(
        conn, 1, imported['id'], mode=svc.RECONCILE_WARN,
        override_reason='薪资系统已确认该差异')

    assert result['status'] == svc.STATUS_RECONCILED
    assert result['summary']['blocking_total'] == 1
    batch = _batch(conn)
    assert batch['status'] == 'RECONCILED'
    assert batch['override_reason'] == '薪资系统已确认该差异'
    assert batch['reconcile_summary_json']


def test_无基线严格模式拒绝对账(conn):
    payload = _payload()
    payload.pop('attendance_payroll_input_id')
    imported = svc.import_payroll_result(conn, 1, payload)

    with pytest.raises(ValueError, match=svc.CODE_BASELINE_MISSING):
        svc.reconcile_payroll_result(conn, 1, imported['id'])

    assert _batch(conn)['status'] == 'IMPORTED'


def test_无基线warn带原因放行(conn):
    payload = _payload()
    payload.pop('attendance_payroll_input_id')
    imported = svc.import_payroll_result(conn, 1, payload)

    result = svc.reconcile_payroll_result(
        conn, 1, imported['id'], mode=svc.RECONCILE_WARN,
        override_reason='基线批次尚未导出')

    assert result['status'] == svc.STATUS_RECONCILED
    assert result['baseline_missing'] is True
    assert result['summary']['baseline_missing'] is True
    batch = _batch(conn)
    assert batch['status'] == 'RECONCILED'
    assert batch['override_reason'] == '基线批次尚未导出'


def test_重复对账幂等(conn):
    imported = svc.import_payroll_result(conn, 1, _payload())
    first = svc.reconcile_payroll_result(conn, 1, imported['id'])
    second = svc.reconcile_payroll_result(conn, 1, imported['id'])

    assert second['idempotent'] is True
    assert second['status'] == svc.STATUS_RECONCILED
    assert second['summary'] == first['summary']
    assert _count(conn, 'payroll_result_batches') == 1


def test_已发布批次拒绝对账(conn):
    imported = svc.import_payroll_result(conn, 1, _payload())
    conn.execute("UPDATE payroll_result_batches SET status = 'PUBLISHED' "
                 "WHERE id = ?", (imported['id'],))

    with pytest.raises(ValueError, match=svc.CODE_INVALID_STATE):
        svc.reconcile_payroll_result(conn, 1, imported['id'])

    assert _batch(conn)['status'] == 'PUBLISHED'


def test_对账数量口径差异计入quantity_mismatch(conn):
    # 加班小时为纯数量项（基线 amount 为空）：按数量比对
    conn.execute("INSERT INTO payroll_items (code, source_item_code, tenant_id) "
                 "VALUES ('OVERTIME_HOURS', 'ATT_OVERTIME_HOURS', 1)")
    conn.execute("INSERT INTO attendance_payroll_input_lines (batch_id, "
                 "employee_id, item_code, quantity, amount, tenant_id) "
                 "VALUES (1, 1, 'ATT_OVERTIME_HOURS', 10, NULL, 1)")

    payload = _payload()
    payload['lines'].append({
        'employee_id': 1, 'employee_no': 'E001', 'item_code': 'OVERTIME_HOURS',
        'item_name': '加班小时', 'category': 'STATISTIC', 'quantity': 12,
        'unit': 'HOUR', 'amount': 12, 'currency': 'CNY', 'source_line_no': 7,
    })
    imported = svc.import_payroll_result(conn, 1, payload)

    with pytest.raises(svc.PayrollReconcileDiff) as excinfo:
        svc.reconcile_payroll_result(conn, 1, imported['id'])

    summary = excinfo.value.summary
    assert summary['counts']['quantity_mismatch'] == 1
    assert summary['counts']['missing'] == 0
    assert summary['samples']['mismatch'][0]['field'] == 'quantity'


# ----------------------------------------------------------------------
# 发布 / 撤销（T4）：工资条快照投影与员工侧可见性
# ----------------------------------------------------------------------
def _lock_period(conn):
    conn.execute("UPDATE payroll_periods SET status = 'LOCKED' WHERE id = 1")


def _reconciled(conn):
    """导入 + 零差异对账，返回批次 id（发布前置）。"""
    imported = svc.import_payroll_result(conn, 1, _payload())
    svc.reconcile_payroll_result(conn, 1, imported['id'])
    return imported['id']


def test_发布生成工资条快照并回填明细(conn):
    batch_id = _reconciled(conn)
    _lock_period(conn)

    result = svc.publish_payroll_result(conn, 1, batch_id)

    assert result['status'] == svc.STATUS_PUBLISHED
    assert result['payslip_count'] == 2
    assert result['gross_total'] == 13000.0
    assert result['deduction_total'] == 2000.0
    assert result['net_total'] == 11000.0

    slips = conn.execute(
        'SELECT * FROM payslips WHERE tenant_id = 1 AND batch_id = ? '
        'ORDER BY employee_id', (batch_id,)).fetchall()
    assert len(slips) == 2
    first, second = slips
    assert (first['employee_id'], first['gross_amount'],
            first['deduction_amount'], first['net_amount']) == (1, 8000.0, 1200.0, 6800.0)
    assert (second['employee_id'], second['net_amount']) == (2, 4200.0)
    assert first['status'] == 'PUBLISHED'
    assert first['currency'] == 'CNY'
    assert first['period_code'] == '2026-12'
    assert first['published_at']

    # 明细回填 payslip_id（工资条快照到明细的归属唯一）
    for slip in slips:
        orphans = conn.execute(
            'SELECT COUNT(*) FROM payroll_result_lines WHERE tenant_id = 1 '
            'AND batch_id = ? AND employee_id = ? AND payslip_id IS NULL',
            (batch_id, slip['employee_id'])).fetchone()[0]
        assert orphans == 0

    batch = _batch(conn)
    assert batch['status'] == 'PUBLISHED'
    assert batch['published_at']


def test_非已对账批次拒绝发布(conn):
    imported = svc.import_payroll_result(conn, 1, _payload())
    _lock_period(conn)

    with pytest.raises(ValueError, match=svc.CODE_NOT_RECONCILED):
        svc.publish_payroll_result(conn, 1, imported['id'])

    assert _batch(conn)['status'] == 'IMPORTED'
    assert _count(conn, 'payslips') == 0


def test_周期未锁定拒绝发布(conn):
    batch_id = _reconciled(conn)  # 周期仍为 OPEN

    with pytest.raises(ValueError, match=svc.CODE_PERIOD_NOT_LOCKED):
        svc.publish_payroll_result(conn, 1, batch_id)

    assert _batch(conn)['status'] == 'RECONCILED'
    assert _count(conn, 'payslips') == 0


def test_重复发布幂等(conn):
    batch_id = _reconciled(conn)
    _lock_period(conn)
    first = svc.publish_payroll_result(conn, 1, batch_id)
    second = svc.publish_payroll_result(conn, 1, batch_id)

    assert second['idempotent'] is True
    assert second['payslip_count'] == first['payslip_count']
    assert second['published_at'] == first['published_at']
    assert _count(conn, 'payslips') == 2


def test_撤销后工资条不可见且数据保留(conn):
    batch_id = _reconciled(conn)
    _lock_period(conn)
    svc.publish_payroll_result(conn, 1, batch_id)
    payslip_id = conn.execute(
        'SELECT id FROM payslips WHERE tenant_id = 1 AND employee_id = 1'
    ).fetchone()[0]

    result = svc.revoke_payroll_result(conn, 1, batch_id, '工资核算错误，重新回传')

    assert result['status'] == svc.STATUS_REVOKED
    assert result['payslip_count'] == 2
    assert _batch(conn)['status'] == 'REVOKED'
    # 数据保留：行数不变，仅投影状态改写
    assert _count(conn, 'payslips') == 2
    assert conn.execute(
        'SELECT COUNT(*) FROM payslips WHERE status = ?',
        (svc.STATUS_REVOKED,)).fetchone()[0] == 2
    # 员工侧不再可见
    listing = svc.list_employee_payslips(conn, 1, 1)
    assert listing['items'] == [] and listing['total'] == 0
    with pytest.raises(ValueError, match=svc.CODE_PAYSLIP_NOT_FOUND):
        svc.get_employee_payslip(conn, 1, 1, payslip_id)


def test_撤销必须提供原因(conn):
    batch_id = _reconciled(conn)
    _lock_period(conn)
    svc.publish_payroll_result(conn, 1, batch_id)

    with pytest.raises(ValueError, match=svc.CODE_INVALID_PAYLOAD):
        svc.revoke_payroll_result(conn, 1, batch_id, '   ')

    assert _batch(conn)['status'] == 'PUBLISHED'
    assert conn.execute(
        'SELECT COUNT(*) FROM payslips WHERE status = ?',
        (svc.STATUS_PUBLISHED,)).fetchone()[0] == 2


def test_未发布批次拒绝撤销(conn):
    batch_id = _reconciled(conn)  # 仍为 RECONCILED

    with pytest.raises(ValueError, match=svc.CODE_INVALID_STATE):
        svc.revoke_payroll_result(conn, 1, batch_id, '不需要撤销')


def test_员工只能查看本人工资条(conn):
    batch_id = _reconciled(conn)
    _lock_period(conn)
    svc.publish_payroll_result(conn, 1, batch_id)
    own = conn.execute(
        'SELECT id FROM payslips WHERE tenant_id = 1 AND employee_id = 1'
    ).fetchone()[0]

    detail = svc.get_employee_payslip(conn, 1, 1, own)
    assert detail['payslip']['id'] == own
    assert detail['payslip']['net_amount'] == 6800.0

    # 员工 2 查看员工 1 的工资条：统一 NOT_FOUND 口径（不泄露存在性）
    with pytest.raises(ValueError, match=svc.CODE_PAYSLIP_NOT_FOUND):
        svc.get_employee_payslip(conn, 1, 2, own)


def test_工资条明细按类别分组(conn):
    batch_id = _reconciled(conn)
    _lock_period(conn)
    svc.publish_payroll_result(conn, 1, batch_id)
    payslip_id = conn.execute(
        'SELECT id FROM payslips WHERE tenant_id = 1 AND employee_id = 1'
    ).fetchone()[0]

    groups = svc.group_payslip_lines(conn, 1, payslip_id)

    assert [row['item_name'] for row in groups['earnings']] == ['基本工资']
    assert [row['amount'] for row in groups['deductions']] == [1200.0]
    assert [row['amount'] for row in groups['employer_costs']] == [3000.0]
    # STATISTIC（出勤天数）不进工资条
    assert all(row['item_name'] != '出勤天数'
               for rows in groups.values() for row in rows)


def test_员工读工资条记录viewed事件(conn, monkeypatch):
    """T5 读埋点：列表与详情各记一条 payslip.viewed，只带 employee / 入口。"""
    from meta.core import change_event_emitter

    events = []

    class _Spy:
        def __init__(self, ds, object_type):
            self.object_type = object_type

        def emit(self, oid, event_type, changes):
            events.append((self.object_type, int(oid), event_type, changes))
            return True

    monkeypatch.setattr(change_event_emitter, 'ChangeEventEmitter', _Spy)

    batch_id = _reconciled(conn)
    _lock_period(conn)
    svc.publish_payroll_result(conn, 1, batch_id)
    events.clear()  # 发布链路事件不计入读埋点断言

    listed = svc.list_employee_payslips(conn, 1, 1)
    payslip_id = listed['items'][0]['id']
    svc.get_employee_payslip(conn, 1, 1, payslip_id)

    viewed = [e for e in events if e[2] == 'payslip.viewed']
    assert len(viewed) == 2
    assert {e[0] for e in viewed} == {'payslip'}
    assert {e[1] for e in viewed} == {int(payslip_id)}
    assert {e[3]['origin'][1] for e in viewed} == {'list', 'detail'}
    # 载荷只含 employee / 入口，不得携带金额
    assert set(viewed[0][3]) == {'employee_id', 'origin'}


def test_列表只返回已发布工资条(conn):
    batch_id = _reconciled(conn)
    _lock_period(conn)
    svc.publish_payroll_result(conn, 1, batch_id)

    listing = svc.list_employee_payslips(conn, 1, 1)

    assert listing['total'] == 1
    assert listing['items'][0]['period_code'] == '2026-12'
    assert listing['items'][0]['net_amount'] == 6800.0

@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
