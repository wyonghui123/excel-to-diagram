# -*- coding: utf-8 -*-
"""事实目录服务（spec-rule-model-evolution §9.6 / FR-007 / M6）。

聚合对象字段 / 派生度量 / 命名决策输出与算子能力声明；
供规则中心 API、前端条件构建器与模型审计工具共用。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from meta.core.models import registry
from meta.core.rule_fact_catalog import (
    object_facts,
    operators_payload,
)


class RuleFactCatalogService:
    """对象事实目录（只读；命名决策输出可选用 DB 解析）。"""

    def __init__(self, data_source=None, *, include_decisions: bool = True):
        self._ds = data_source
        self._include_decisions = include_decisions

    def _decision_fields_by_object(self) -> Dict[str, Dict[str, set]]:
        if not self._include_decisions:
            return {}
        try:
            from meta.core.decision_runtime import (
                DecisionRuntime,
                default_meta_data_source,
            )
            from meta.core.tenant_sql_guard import tenant_scoped_query

            ds = self._ds or default_meta_data_source()
            runtime = DecisionRuntime(ds=ds)
            keys = runtime.active_definition_keys()
            if not keys:
                return {}
            table_to_obj: Dict[str, str] = {}
            try:
                rows = tenant_scoped_query(
                    ds, 'SELECT code, object_id FROM decision_tables', ()) or []
                table_to_obj = {
                    str(row.get('code') or ''): str(row.get('object_id') or '')
                    for row in rows
                }
            except Exception:  # noqa: BLE001
                table_to_obj = {}
            grouped: Dict[str, Dict[str, set]] = {}
            for key in keys:
                definition = runtime.definition(key) or {}
                if isinstance(definition, dict):
                    source_object = definition.get('source_object_id')
                    table_code = definition.get('source_table_code')
                else:
                    source_object = getattr(definition, 'source_object_id', None)
                    table_code = getattr(definition, 'source_table_code', None)
                object_id = source_object or table_to_obj.get(str(table_code or ''))
                if not object_id:
                    continue
                try:
                    fields = runtime.declared_output_fields(key)
                except Exception:  # noqa: BLE001
                    fields = set()
                if fields:
                    grouped.setdefault(str(object_id), {})[key] = set(fields)
            return grouped
        except Exception:  # noqa: BLE001 - 旧库/测试环境无决策表时返回空
            return {}

    def _custom_fields_by_object(self) -> Dict[str, List[Dict[str, Any]]]:
        from meta.services.rule_custom_field_service import (
            load_active_custom_fields_map,
        )
        try:
            return load_active_custom_fields_map(self._ds)
        except Exception:  # noqa: BLE001 - 旧库/测试库无自定义字段表时为空
            return {}

    def get_catalog(self, object_type: Optional[str] = None) -> Dict[str, Any]:
        decision_fields = self._decision_fields_by_object()
        custom_fields = self._custom_fields_by_object()
        if object_type:
            facts = object_facts(
                object_type,
                decision_fields.get(object_type, {}),
                custom_fields=custom_fields.get(object_type, []))
            objects = [facts] if facts is not None else []
        else:
            objects = []
            for meta_object in registry.all():
                object_id = str(getattr(meta_object, 'id', '') or '')
                if not object_id:
                    continue
                facts = object_facts(
                    object_id, decision_fields.get(object_id, {}),
                    custom_fields=custom_fields.get(object_id, []))
                if facts is not None:
                    objects.append(facts)
        payload = operators_payload()
        payload['objects'] = objects
        payload['total'] = len(objects)
        return payload

    def get_object_facts(self, object_type: str) -> Optional[Dict[str, Any]]:
        decision_fields = self._decision_fields_by_object()
        custom_fields = self._custom_fields_by_object()
        return object_facts(
            object_type, decision_fields.get(object_type, {}),
            custom_fields=custom_fields.get(object_type, []))


def get_rule_fact_catalog_service() -> RuleFactCatalogService:
    return RuleFactCatalogService()
