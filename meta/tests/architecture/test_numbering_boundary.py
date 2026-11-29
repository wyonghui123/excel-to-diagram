# -*- coding: utf-8 -*-
"""取号边界架构测试（CAP-08 / U-A5）。

测试入口（唯一）::

    python d:\\filework\\test.py --file meta/tests/architecture/test_numbering_boundary.py

守住两条边界：
  1. `meta/services` 禁止用秒级时间戳拼单号（并发建单必撞号）；
  2. 直连 `number_sequences` 表只允许门面 / 引擎 / 库存文档序列 + 存量豁免名单，
     新代码一律走 `DocumentNumberService`（只减不增）。
"""

import os
import re

_SERVICES_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    'services')

#: 允许直连 number_sequences 的取号真源
_ALLOWED_SEQUENCE_ACCESS = {
    'document_number_service.py',
    'inventory_document_sequence.py',
    'number_sequence_engine.py',
}

#: 存量直连（历史欠账，只减不增；迁走后必须从本集合删除）
_LEGACY_SEQUENCE_ACCESS = {
    'asset_lifecycle_service.py',
    'case_service.py',
    'rule_catalog_service.py',
    'shipment_service.py',
    'supplier_award_service.py',
    'supplier_negotiation_service.py',
}

#: 四类单据取号点必须经过门面（有 numbering 走序列，无规则回落旧格式）
_NUMBERING_CALL_SITES = (
    'work_order_service.py',
    'shipment_service.py',
    'demand_entry_service.py',
    'wave_template_service.py',
)

_SECOND_LEVEL_STAMP = re.compile(r"strftime\(\s*['\"]%Y%m%d%H%M%S['\"]\s*\)")
_SEQUENCE_TABLE = re.compile(r'number_sequences')


def _service_files():
    return sorted(name for name in os.listdir(_SERVICES_DIR)
                  if name.endswith('.py'))


def _read(name):
    with open(os.path.join(_SERVICES_DIR, name), encoding='utf-8') as handle:
        return handle.read()


def test_no_second_level_timestamp_numbering():
    """秒级时间戳拼单号在并发下必然撞号，一律禁止。"""
    offenders = [name for name in _service_files()
                 if _SECOND_LEVEL_STAMP.search(_read(name))]
    assert not offenders, '禁止用秒级时间戳拼单号（并发必撞）: %s' % offenders


def test_number_sequences_access_is_whitelisted():
    """直连 number_sequences 必须登记白名单，防止绕过取号门面。"""
    allowed = _ALLOWED_SEQUENCE_ACCESS | _LEGACY_SEQUENCE_ACCESS
    offenders = [name for name in _service_files()
                 if _SEQUENCE_TABLE.search(_read(name)) and name not in allowed]
    assert not offenders, '直连 number_sequences 必须走门面并登记白名单: %s' % offenders


def test_document_number_call_sites_go_through_facade():
    """四类单据取号点必须接入门面（无规则时门面内回落并告警）。"""
    missing = [name for name in _NUMBERING_CALL_SITES
               if 'DocumentNumberService' not in _read(name)]
    assert not missing, '取号点未接入 DocumentNumberService: %s' % missing