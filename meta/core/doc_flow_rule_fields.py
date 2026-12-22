# -*- coding: utf-8 -*-
"""DocFlow 规则字段消费者登记与守卫（L25 S0）。

目的：杜绝 ``doc_flow_rule.yaml`` 新增字段只存储、无运行期消费者（伪元数据）。
- :data:`FIELD_CONSUMERS`：已证实有运行期/契约/存储消费者的字段；
- :data:`KNOWN_DEAD_FIELDS`：当前只声明/静态校验、运行期未消费的字段，
  必须明确目标切片（S5 hook / S7 策略），由对应切片消除或显式保留；
- :data:`RESERVED_FIELDS`：显式保留不参与行为字段。

守卫测试读取 ``meta/schemas/doc_flow_rule.yaml`` 字段集合与本登记表核对；
新增/删除字段未同步登记会失败。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Tuple

#: 消费者 owner 路径（相对仓库根），守卫测试校验文件存在性
CONSUMER_OWNERS: Dict[str, str] = {
    'contract': 'meta/core/doc_conversion_contract.py',
    'store': 'meta/core/doc_flow_rule_store.py',
    'engine': 'meta/core/doc_flow_derive_engine.py',
    'batch': 'meta/core/doc_flow_batch_engine.py',
    'service': 'meta/services/doc_flow_service.py',
    'api': 'meta/api/doc_flow_api.py',
    'lookup': 'meta/core/doc_flow_mapping_hooks.py',
    'registry': 'meta/core/doc_flow_schema.py',
    'hooks': 'meta/core/doc_flow_runtime_hooks.py',
    'forms': 'meta/core/doc_flow_form_services.py',
    'admin': 'meta/services/doc_flow_rule_admin_service.py',
    'validation': 'meta/core/doc_flow_rule_validation.py',
    'ui_contract': 'meta/core/doc_flow_workbench_contract.py',
}

#: 字段 -> 消费者 owner id 列表（均需在 CONSUMER_OWNERS 中声明）
FIELD_CONSUMERS: Dict[str, Tuple[str, ...]] = {
    'tenant_id': ('store', 'contract'),
    'rule_id': ('contract', 'store', 'service'),
    'source_bo': ('contract', 'store', 'engine', 'ui_contract'),
    'target_bo': ('contract', 'store', 'engine', 'ui_contract'),
    'direction': ('contract', 'store', 'ui_contract'),
    'source_qty_field': ('contract', 'store', 'engine'),
    'target_qty_field': ('contract', 'store', 'engine'),
    'pool': ('store', 'engine', 'batch', 'registry'),
    'condition': ('contract', 'store', 'engine'),
    'field_map': ('contract', 'store', 'engine'),
    'copied_fields': ('contract', 'store', 'engine'),
    'transform': ('contract', 'store', 'engine'),
    'lookup_ref': ('contract', 'store', 'engine', 'lookup'),
    'split_key': ('contract', 'store', 'batch', 'engine'),
    'target_line_bo': ('store', 'batch', 'engine'),
    'head_fk_field': ('store', 'batch', 'engine'),
    'display_fields': ('store', 'service', 'api', 'ui_contract'),
    'check_hook': ('contract', 'store', 'engine', 'service', 'hooks'),
    'map_hook': ('contract', 'store', 'engine', 'service', 'hooks'),
    'create_hook': ('contract', 'store', 'engine', 'hooks'),
    'source_doc_type': ('contract', 'store', 'validation', 'engine', 'service', 'ui_contract'),
    'target_doc_type': ('contract', 'store', 'validation', 'engine', 'service', 'ui_contract'),
    'source_line_type': ('contract', 'store', 'validation', 'engine', 'service', 'ui_contract'),
    'target_line_type': ('contract', 'store', 'validation', 'engine', 'service', 'ui_contract'),
    'merge_key': ('contract', 'store', 'validation'),
    'merge_strategy': ('contract', 'store', 'validation'),
    'selection_conditions': ('contract', 'store', 'service', 'batch', 'ui_contract'),
    'sort_by': ('contract', 'store', 'service', 'batch', 'ui_contract'),
    'aggregation': ('contract', 'store', 'batch', 'service', 'ui_contract'),
    'form_services': ('contract', 'store', 'engine', 'service', 'forms', 'ui_contract'),
    'base_version': ('store', 'admin', 'service', 'api'),
    'base_hash': ('store', 'admin', 'service', 'api'),
    'edge_kind': ('contract', 'store', 'validation', 'engine', 'batch',
                  'service', 'ui_contract'),
    'reversal_anchor': ('contract', 'store', 'validation', 'engine',
                        'ui_contract'),
    'idem_key_fields': ('contract', 'store', 'validation', 'engine',
                        'ui_contract'),
    'origin_ref_fields': ('contract', 'store', 'validation', 'engine',
                          'batch', 'service', 'ui_contract'),
    'return_base_field': ('contract', 'store', 'validation', 'engine',
                          'batch', 'service', 'ui_contract'),
    'status': ('contract', 'store', 'service', 'api'),
    'created_at': ('store',),
    'updated_at': ('store',),
}

#: 只声明/静态校验、运行期未消费的字段（目标切片消除，不允许静默永久保留）
#: [L25 S7-08] G9/G10 已消除：四类类型字段由 validation/engine/service 消费；
#: merge_key/merge_strategy 由 validation 拒绝非默认值（fix_hint 指向 aggregation）。
KNOWN_DEAD_FIELDS: Dict[str, Dict[str, str]] = {}

#: 显式保留字段（当前无）
RESERVED_FIELDS: Dict[str, str] = {}


def classify_field(field_name: str) -> Dict[str, Any]:
    """返回单个字段的归类信息（未知字段 status=unclassified）。"""
    if field_name in FIELD_CONSUMERS:
        return {
            'field': field_name,
            'status': 'consumed',
            'consumers': list(FIELD_CONSUMERS[field_name]),
            'target_slice': '',
            'reason': '',
        }
    if field_name in KNOWN_DEAD_FIELDS:
        meta = KNOWN_DEAD_FIELDS[field_name]
        return {
            'field': field_name,
            'status': 'known_dead',
            'consumers': ['contract'],
            'target_slice': meta.get('target_slice', ''),
            'reason': meta.get('reason', ''),
        }
    if field_name in RESERVED_FIELDS:
        return {
            'field': field_name,
            'status': 'reserved',
            'consumers': [],
            'target_slice': '',
            'reason': RESERVED_FIELDS[field_name],
        }
    return {
        'field': field_name,
        'status': 'unclassified',
        'consumers': [],
        'target_slice': '',
        'reason': '字段未在 FIELD_CONSUMERS/KNOWN_DEAD_FIELDS/RESERVED_FIELDS 登记',
    }


def validate_field_registry(
    schema_field_names: Iterable[str], *,
    repo_root: Path | None = None,
) -> List[Dict[str, Any]]:
    """校验 schema 字段与消费者登记是否闭环；返回问题列表（空 = 通过）。"""
    issues: List[Dict[str, Any]] = []
    names = [str(name) for name in schema_field_names]
    name_set = set(names)
    if len(names) != len(name_set):
        issues.append({'code': 'FIELD_DUPLICATE', 'message': 'schema 字段列表有重复'})

    for field_name in names:
        info = classify_field(field_name)
        if info['status'] == 'unclassified':
            issues.append({
                'code': 'FIELD_UNCLASSIFIED',
                'field': field_name,
                'message': '字段未登记消费者/reserved',
            })
        if info['status'] == 'consumed':
            consumers = info['consumers']
            if not consumers:
                issues.append({
                    'code': 'FIELD_NO_CONSUMER',
                    'field': field_name,
                    'message': 'consumed 字段必须至少一个消费者',
                })
            for owner_id in consumers:
                if owner_id not in CONSUMER_OWNERS:
                    issues.append({
                        'code': 'FIELD_OWNER_UNKNOWN',
                        'field': field_name,
                        'message': '未知消费者 owner: %s' % owner_id,
                    })
        if info['status'] == 'known_dead' and not info.get('target_slice'):
            issues.append({
                'code': 'FIELD_KNOWN_DEAD_NO_TARGET',
                'field': field_name,
                'message': 'known_dead 字段必须声明目标切片',
            })

    registered = (set(FIELD_CONSUMERS) | set(KNOWN_DEAD_FIELDS)
                  | set(RESERVED_FIELDS))
    for extra in sorted(registered - name_set):
        issues.append({
            'code': 'FIELD_REGISTRY_ORPHAN',
            'field': extra,
            'message': '登记表字段不在 schema 中（需清理或补 schema）',
        })

    if repo_root is not None:
        for owner_id, rel_path in CONSUMER_OWNERS.items():
            if not (Path(repo_root) / rel_path).exists():
                issues.append({
                    'code': 'FIELD_OWNER_PATH_MISSING',
                    'field': owner_id,
                    'message': '消费者 owner 文件不存在: %s' % rel_path,
                })
    return issues


def known_dead_inventory() -> Dict[str, Dict[str, str]]:
    """返回当前已知死字段及目标切片的副本（供报告/测试）。"""
    return {name: dict(meta) for name, meta in KNOWN_DEAD_FIELDS.items()}
