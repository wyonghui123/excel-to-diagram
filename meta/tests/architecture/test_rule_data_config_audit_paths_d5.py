# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 本文件仅做正则/静态扫描自检，不执行裸 SQL；样例 SQL 以字符串形式验证扫描器。
"""D5 写路径审计盘点守卫。

1) 19 张配置表在 D1 清单中均声明 audit_enabled=True；
2) 生产代码对配置表的裸 SQL 写路径全部已登记（未登记即失败）；
3) 登记表中的文件路径真实存在（防过期登记）；
4) 扫描器本身能识别新增未登记写路径（用临时样例自检）。
"""
import os
from pathlib import Path

import pytest

os.environ.setdefault('ALLOW_RAW_SQL', '1')

from meta.tools.rule_data_config_write_audit import (
    ROOT,
    SANCTIONED_WRITE_PATHS,
    _WRITE_LITERAL,
    check,
    scan,
)
from meta.tools.rule_data_config_matrix import CONFIG_ASSETS, build_matrix

pytestmark = pytest.mark.unit


def test_all_config_assets_declare_audit_enabled():
    """19 张配置资产均开启审计语义（D1 清单口径）。"""
    assert len(CONFIG_ASSETS) == 19
    assets = build_matrix()['assets']
    assert len(assets) == 19
    missing = [a['table'] for a in assets if not a.get('audit_enabled')]
    assert missing == []


def test_no_unregistered_raw_sql_writes_to_config_tables():
    """生产代码裸 SQL 写配置表路径为 0 未登记。"""
    result = check()
    assert result['unregistered'] == [], result['unregistered']
    assert result['ok'] is True


def test_scan_actually_detects_raw_writes():
    """扫描器自检：确实扫到了已登记的裸 SQL 写（避免正则失效导致假通过）。"""
    hits = scan()
    assert hits, '应至少存在种子/发布流等已登记裸 SQL 写路径'
    assert all(h['table'] in {a['table'] for a in CONFIG_ASSETS}
               or h['table'] == '*dynamic*' for h in hits)


def test_sanctioned_entries_paths_exist():
    """登记表路径真实存在，防止登记过期后失去约束。"""
    for entry in SANCTIONED_WRITE_PATHS:
        assert (ROOT / entry['path']).exists(), entry['path']
        assert entry.get('reason'), entry['path']


def test_literal_detector_matches_write_statements():
    """正则覆盖 INSERT/UPDATE/DELETE 三类写语句（大小写/反引号不敏感）。"""
    sample = """
    INSERT INTO pricing_determinations (id) VALUES (1)
    update `control_parameter_values` set value = 'x'
    DELETE FROM sourcing_rules WHERE id = 1
    """
    found = [m.group(2).lower() for m in _WRITE_LITERAL.finditer(sample)]
    assert found == [
        'pricing_determinations',
        'control_parameter_values',
        'sourcing_rules',
    ]
