# -*- coding: utf-8 -*-
"""[P4-3 2026-11-23] 错误码映射覆盖率测试（spec-p4 §5 G6）。"""
from pathlib import Path

from meta.core.error_mapping import (
    KNOWN_HTTP_STATUS,
    collect_service_codes,
    http_status_for,
    missing_codes,
)

SERVICES_DIR = Path(__file__).resolve().parents[2] / 'services'


def test_known_code_returns_declared_status():
    assert http_status_for('INVALID_ARGUMENT') == 400
    assert http_status_for('OBJECT_NOT_FOUND') == 404


def test_unknown_code_falls_back_to_500():
    assert http_status_for('NOT_REGISTERED_CODE') == 500


def test_domain_code_returns_declared_status():
    assert http_status_for('E_VERSION_CONFLICT') == 412
    assert http_status_for('E_TRANSITION_GATE_FAILED') == 409
    assert http_status_for('DOCUMENT_NUMBER_UNAVAILABLE') == 503


def test_bo_table_does_not_duplicate_platform_codes():
    from meta.core.error_codes import ERROR_HTTP_STATUS
    from meta.core.error_mapping import BO_HTTP_STATUS

    duplicated = set(BO_HTTP_STATUS) & set(ERROR_HTTP_STATUS)
    assert not duplicated, '领域码表重复声明平台码: {0}'.format(
        sorted(duplicated))


def test_all_service_codes_are_mapped():
    found = collect_service_codes(SERVICES_DIR)
    assert found, '扫描结果不应为空'

    missing = missing_codes(found)
    assert not missing, '未登记错误码: {0}'.format(
        ', '.join('{0}（{1}）'.format(code, found[code][0])
                  for code in sorted(missing)))


def test_mapping_values_are_http_status():
    for code, status in KNOWN_HTTP_STATUS.items():
        assert isinstance(status, int) and 100 <= status <= 599, code
