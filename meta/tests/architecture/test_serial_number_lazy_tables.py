# -*- coding: utf-8 -*-
"""[B0] serial_number_service 导入期不得无兜底解析元数据。

依据: docs/specs/spec-domain-rule-config-completion-2026-12-15.md §2
"""

import importlib

from meta.core.document_status import (
    DOC_TYPE_RECEIPT,
    DOC_TYPE_SHIPMENT,
    DOC_TYPE_TRANSFER_ORDER,
)
from meta.core.metadata_resolver import MetadataResolver
from meta.core.models import registry


def test_import_module_without_registry(monkeypatch):
    """registry 未加载时导入模块成功，且固定行表映射可用。"""
    saved_objects = dict(registry._objects)
    saved_cache = dict(MetadataResolver._cache)
    try:
        registry._objects.clear()
        MetadataResolver._cache.clear()
        import meta.services.serial_number_service as svc
        importlib.reload(svc)
        assert svc._line_table_by_doc(DOC_TYPE_TRANSFER_ORDER) == 'transfer_order_lines'
        assert svc._FIXED_LINE_TABLE_BY_DOC[DOC_TYPE_TRANSFER_ORDER] == 'transfer_order_lines'
    finally:
        registry._objects.clear()
        registry._objects.update(saved_objects)
        MetadataResolver._cache.clear()
        MetadataResolver._cache.update(saved_cache)
        import meta.services.serial_number_service as svc
        importlib.reload(svc)


def test_line_table_resolves_yaml_after_registry_loaded():
    """registry 加载后，单据行表名来自 YAML 声明且不缓存解析失败。"""
    if not registry.list_objects():
        registry.reload()
    import meta.services.serial_number_service as svc
    assert svc._line_table_by_doc(DOC_TYPE_RECEIPT) == 'receipt_lines'
    assert svc._line_table_by_doc(DOC_TYPE_SHIPMENT) == 'shipment_lines'
