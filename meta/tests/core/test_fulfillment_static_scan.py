# -*- coding: utf-8 -*-
"""履约静态扫描 M6-①②③④ 单元测试（spec §13.14）。

用临时目录构造最小源码 / YAML，验证四条规则的正反例与白名单收敛；
最后一条用例直接扫描真实仓库，作为 CI 之外的本地基线守卫。

ALLOW_RAW_SQL: 本文件把 SQL 当作「待扫描字符串数据」写入临时源码，自身不执行 SQL。
"""
import sys
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(_REPO_ROOT))

from meta.core import fulfillment_static_scan as scan  # noqa: E402

pytestmark = pytest.mark.unit


def _write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding='utf-8')


# --------------------------------------------------------------------------
# M6-① 来源差异硬编码
# --------------------------------------------------------------------------

def test_m6_1_detects_literal_and_constant_branch(tmp_path):
    _write(tmp_path / 'meta/services/demo_service.py', (
        "OTHER = 'sales_order'\n"
        "def f(row):\n"
        "    if row.get('source_object_type') == 'transfer_order':\n"
        "        return 1\n"
        "    if row['source_type'] == OTHER:\n"
        "        return 2\n"
        "    if row.get('source_type') != 'service_order':\n"
        "        return 3\n"
        "    if row.get('source_type') == 'padding':\n"
        "        return 4\n"
    ))

    findings, scanned = scan.scan_m6_1(tmp_path)

    assert scanned == 1
    assert len(findings) == 3
    assert {item.line for item in findings} == {3, 5, 7}
    assert all(item.rule == 'M6-1' for item in findings)


def test_m6_1_allowlist_and_other_domain_silent(tmp_path):
    _write(tmp_path / 'meta/services/receipt/prepare_mixin.py', (
        "def f(source_type):\n"
        "    if source_type == 'transfer_order':\n"
        "        return 1\n"
    ))
    _write(tmp_path / 'meta/services/case_service.py', (
        "def f(source_object_type):\n"
        "    if source_object_type == 'equipment':\n"
        "        return 1\n"
    ))

    findings, _ = scan.scan_m6_1(tmp_path)

    assert findings == []


# --------------------------------------------------------------------------
# M6-② 派生字段直接写入
# --------------------------------------------------------------------------

def test_m6_2_detects_sql_and_ds_write(tmp_path):
    _write(tmp_path / 'meta/services/demo_service.py', (
        "def f(ds):\n"
        "    ds.execute(\n"
        "        \"UPDATE fulfillment_order_lines SET qty_fulfilled = ?, \"\n"
        "        \"status = ? WHERE id = ?\", (1, 'fulfilled', 9))\n"
        "    ds.update('fulfillment_order_lines', {'qty_shipped': 1})\n"
        "    ds.execute(\n"
        "        'INSERT INTO fulfillment_order_lines (qty_fulfilled, status) '\n"
        "        'VALUES (?, ?)', (0, 'pending'))\n"
    ))

    findings, _ = scan.scan_m6_2(tmp_path)

    lines = sorted(item.line for item in findings)
    assert len(findings) == 3
    assert lines == [3, 5, 7]
    assert all(item.rule == 'M6-2' for item in findings)


def test_m6_2_owner_and_table_scope_silent(tmp_path):
    # 物化器是登记的唯一写入口
    _write(tmp_path / 'meta/core/fulfillment_qty_materializer.py', (
        "def f(ds):\n"
        "    ds.execute('UPDATE fulfillment_order_lines SET qty_fulfilled = ? "
        "WHERE id = ?', (1, 2))\n"
    ))
    # 同名列但非派生表（调拨单实发是事实源）
    _write(tmp_path / 'meta/services/transfer_service.py', (
        "def f(ds):\n"
        "    ds.execute('UPDATE transfer_order_lines SET qty_shipped = ? "
        "WHERE id = ?', (1, 2))\n"
    ))

    findings, _ = scan.scan_m6_2(tmp_path)

    assert findings == []


def test_m6_2_dynamic_table_still_requires_owner(tmp_path):
    _write(tmp_path / 'meta/services/demo_service.py', (
        "def f(ds, table):\n"
        "    ds.execute('UPDATE %s SET billed_amount = ? WHERE id = ?' % table, (1, 2))\n"
    ))

    findings, _ = scan.scan_m6_2(tmp_path)

    assert len(findings) == 1
    assert '<动态表>' in findings[0].message


def test_m6_2_detects_open_qty_at_build_outside_owner(tmp_path):
    """open_qty_at_build 由履约行服务独占写入，其它文件直写应报 M6-2。"""
    _write(tmp_path / 'meta/services/x.py', (
        "def f(ds):\n"
        "    ds.execute('INSERT INTO fulfillment_order_lines "
        "(order_line_id, open_qty_at_build) VALUES (?, ?)', (1, 10))\n"
    ))

    findings, _ = scan.scan_m6_2(tmp_path)

    assert len(findings) == 1
    assert findings[0].rule == 'M6-2'
    assert 'open_qty_at_build' in findings[0].message


def test_m6_2_open_qty_at_build_owner_is_silent(tmp_path):
    _write(tmp_path / 'meta/services/fulfillment_order_line_service.py', (
        "def f(ds):\n"
        "    ds.execute('UPDATE fulfillment_order_lines "
        "SET open_qty_at_build = ? WHERE id = ?', (10, 1))\n"
    ))

    findings, _ = scan.scan_m6_2(tmp_path)

    assert findings == []


def test_m6_2_detects_packing_unit_id_write(tmp_path):
    """装箱缓存真源 = handling_units，履约行任何直写即 M6-2 违规（§17.6.2）。"""
    _write(tmp_path / 'meta/services/x.py', (
        "def f(ds):\n"
        "    ds.execute('UPDATE fulfillment_order_lines "
        "SET packing_unit_id = ? WHERE id = ?', (9, 1))\n"
    ))

    findings, _ = scan.scan_m6_2(tmp_path)

    assert len(findings) == 1
    assert 'packing_unit_id' in findings[0].message


# --------------------------------------------------------------------------
# M6-③ YAML 枚举 ↔ 代码常量
# --------------------------------------------------------------------------

def _enum_spec() -> dict:
    return {
        'yaml': 'meta/schemas/demo.yaml',
        'field': 'demo_field',
        'module': 'meta/core/demo_consts.py',
        'constant': 'DEMO_VALUES',
    }


def test_m6_3_match_silent(tmp_path, monkeypatch):
    _write(tmp_path / 'meta/schemas/demo.yaml',
           'fields:\n  - id: demo_field\n    enum_values:\n      - a\n      - b\n')
    _write(tmp_path / 'meta/core/demo_consts.py', "DEMO_VALUES = ('a', 'b')\n")
    monkeypatch.setattr(scan, 'ENUM_CHECKS', (_enum_spec(),))

    findings, scanned = scan.scan_m6_3(tmp_path)

    assert scanned == 1
    assert findings == []


def test_m6_3_detects_mismatch(tmp_path, monkeypatch):
    _write(tmp_path / 'meta/schemas/demo.yaml',
           'fields:\n  - id: demo_field\n    enum_values:\n      - a\n'
           '      - b\n      - c\n')
    _write(tmp_path / 'meta/core/demo_consts.py', "DEMO_VALUES = ('a', 'b')\n")
    monkeypatch.setattr(scan, 'ENUM_CHECKS', (_enum_spec(),))

    findings, _ = scan.scan_m6_3(tmp_path)

    assert len(findings) == 1
    assert '不一致' in findings[0].message
    assert 'c' in findings[0].message


def test_m6_3_missing_field_or_constant(tmp_path, monkeypatch):
    _write(tmp_path / 'meta/schemas/demo.yaml',
           'fields:\n  - id: other_field\n    enum_values:\n      - a\n')
    _write(tmp_path / 'meta/core/demo_consts.py', 'OTHER = 1\n')
    monkeypatch.setattr(scan, 'ENUM_CHECKS', (_enum_spec(),))

    findings, _ = scan.scan_m6_3(tmp_path)

    assert len(findings) == 1
    assert '缺少 enum_values' in findings[0].message


# --------------------------------------------------------------------------
# M6-④ 履约域薪资 / 费率字段
# --------------------------------------------------------------------------

def test_m6_4_detects_payroll_fields(tmp_path, monkeypatch):
    _write(tmp_path / 'meta/schemas/time_entry.yaml', (
        'fields:\n'
        '  - id: hourly_rate\n'
        '    db_column: hourly_rate\n'
        '  - id: minutes\n'
        '    db_column: minutes\n'
    ))
    monkeypatch.setattr(
        scan, 'PAYROLL_SCAN_YAMLS', ('meta/schemas/time_entry.yaml',))

    findings, scanned = scan.scan_m6_4(tmp_path)

    assert scanned == 1
    assert len(findings) == 1
    assert findings[0].rule == 'M6-4'
    assert 'hourly_rate' in findings[0].message


def test_m6_4_silent_for_non_payroll_fields(tmp_path, monkeypatch):
    _write(tmp_path / 'meta/schemas/time_entry.yaml', (
        'fields:\n'
        '  - id: minutes\n'
        '    db_column: minutes\n'
        '  - id: labor_type\n'
        '    db_column: labor_type\n'
    ))
    monkeypatch.setattr(
        scan, 'PAYROLL_SCAN_YAMLS', ('meta/schemas/time_entry.yaml',))

    findings, _ = scan.scan_m6_4(tmp_path)

    assert findings == []


# --------------------------------------------------------------------------
# M6-⑤ 履约维度 SN 数量字段
# --------------------------------------------------------------------------

def test_m6_5_detects_serial_qty_fields(tmp_path, monkeypatch):
    _write(tmp_path / 'meta/schemas/fulfillment_order_line.yaml', (
        'fields:\n'
        '  - id: serial_count\n'
        '    db_column: serial_count\n'
        '  - id: qty_requested\n'
        '    db_column: qty_requested\n'
    ))
    monkeypatch.setattr(
        scan, 'SERIAL_QTY_SCAN_YAMLS',
        ('meta/schemas/fulfillment_order_line.yaml',))

    findings, scanned = scan.scan_m6_5(tmp_path)

    assert scanned == 1
    assert len(findings) == 1
    assert findings[0].rule == 'M6-5'
    assert 'serial_count' in findings[0].message


def test_m6_5_silent_without_serial_qty(tmp_path, monkeypatch):
    _write(tmp_path / 'meta/schemas/fulfillment_order_line.yaml', (
        'fields:\n'
        '  - id: lot_id\n'
        '    db_column: lot_id\n'
        '  - id: packing_unit_id\n'
        '    db_column: packing_unit_id\n'
    ))
    monkeypatch.setattr(
        scan, 'SERIAL_QTY_SCAN_YAMLS',
        ('meta/schemas/fulfillment_order_line.yaml',))

    findings, _ = scan.scan_m6_5(tmp_path)

    assert findings == []


# --------------------------------------------------------------------------
# 真实仓库基线
# --------------------------------------------------------------------------

def test_real_repo_is_clean():
    report = scan.run()

    assert report.ok, [item.to_dict() for item in report.findings]