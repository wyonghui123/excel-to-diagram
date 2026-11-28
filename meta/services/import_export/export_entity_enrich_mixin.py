# -*- coding: utf-8 -*-
"""[MODULE] 导出实体富化 Mixin

[DESCRIPTION] P1-③ 第 14 批从 import_export_service.py 抽离，供 ImportExportService 继承。
包含层级字段/ID/名称补充、关系与关联记录富化、按 id 取 BO、按 id 取带层级的实体 7 个方法。
"""
import logging
from typing import Any, Dict, Optional

from meta.core.models import MetaObject, registry
from meta.core.tenant_sql_guard import tenant_condition

logger = logging.getLogger('meta.services.import_export_service')


class ExportEntityEnrichMixin:
    """导出实体富化。"""

    def _add_hierarchy_fields(self, record: Dict[str, Any], meta_obj: MetaObject, options: Dict[str, Any],
                              enrichment_cache: Optional[Dict[str, Any]] = None):
        """添加层级字段（编码和名称）- 向上追溯所有父对象

        注意：遇到 context_field 时停止追溯，这是上下文边界

        [perf-2026-06-30] 支持 enrichment_cache 批量预加载, 避免 N+1.
        """
        current_record = record
        for current_obj, parent_obj, parent_fk_field_id, is_context_boundary in self._iter_parent_chain(
            meta_obj, stop_at_context_field=True
        ):
            # helper 已在 is_context_boundary=True 时停止
            parent_id = current_record.get(parent_fk_field_id)
            if not parent_id:
                break
            # [perf-2026-06-30] 优先从 enrichment_cache 查父级
            cached_parent = None
            if enrichment_cache is not None:
                cached_parent = enrichment_cache.get('parent_by_type_id', {}).get((parent_obj.id, parent_id))
                if cached_parent is None and parent_obj.id == 'business_object':
                    # BO 父级: 在 bo_with_hierarchy 缓存中按 bo_id 查
                    cached_parent = enrichment_cache.get('bo_with_hierarchy', {}).get(parent_id)
            parent_record = cached_parent if cached_parent is not None else self._get_parent_record(parent_obj.id, parent_id)
            bk_fields = [f for f in parent_obj.fields
                        if getattr(f.semantics, 'business_key', False)
                        and not getattr(f.semantics, 'virtual', False)]
            code = parent_record.get(bk_fields[0].id, "") if bk_fields else parent_record.get("code", "")
            record["{0}编码".format(parent_obj.name)] = code
            name = parent_record.get("name", "")
            record["{0}名称".format(parent_obj.name)] = name
            current_record = parent_record

    def _add_hierarchy_ids(self, record: Dict[str, Any], meta_obj: MetaObject):
        """添加层级ID列（保留兼容性）"""
        pass

    def _add_hierarchy_names(self, record: Dict[str, Any], meta_obj: MetaObject):
        """添加层级名称列（保留兼容性）"""
        pass

    def _enrich_relationship_record(self, record: Dict[str, Any],
                                    enrichment_cache: Optional[Dict[str, Any]] = None):
        """填充关系记录的 virtual 字段 - 兼容入口"""
        self._enrich_association_record('relationship', record, enrichment_cache)

    def _enrich_association_record(self, object_type: str, record: Dict[str, Any],
                                    enrichment_cache: Optional[Dict[str, Any]] = None):
        """填充 association 记录的 virtual 字段（配置驱动）

        从 hierarchies.yaml 的 association_filter_config 读取 source/target 列名和实体类型，
        动态填充层级名称字段。

        [perf-2026-06-30] 支持 enrichment_cache 批量预加载, 避免 N+1.
        """
        from meta.services.config_driven_hierarchy_filter import HierarchyConfigLoader
        filter_config = HierarchyConfigLoader.get_association_filter_config(object_type)
        if not filter_config:
            return

        source_prefix = filter_config.get('source_prefix', 'source')
        target_prefix = filter_config.get('target_prefix', 'target')
        entity_id_field = filter_config.get('entity_id_field', 'bo_id')
        source_entity = HierarchyConfigLoader.get_level_by_object(object_type).get('source_entity', '')

        source_id = record.get(source_prefix + '_' + entity_id_field)
        target_id = record.get(target_prefix + '_' + entity_id_field)
        relation_code = record.get('relation_code')

        if relation_code:
            enum_info = self._get_enum_value_info('relation_type', relation_code)
            if enum_info:
                record['relation_type_name'] = enum_info.get('name', relation_code)
                record['relation_type_name_en'] = enum_info.get('name_en', '')
                if enum_info.get('dimensions'):
                    record['relation_type_dimensions'] = enum_info['dimensions']
            else:
                record['relation_type_name'] = relation_code

        if source_id and source_entity:
            # [perf-2026-06-30] 优先从缓存查 BO + 层级
            source_entity_data = None
            if enrichment_cache is not None:
                source_entity_data = enrichment_cache.get('bo_with_hierarchy', {}).get(source_id)
            if source_entity_data is None:
                source_entity_data = self._get_entity_with_hierarchy(source_entity, source_id)
            if source_entity_data:
                record[source_prefix + '_bo_name'] = source_entity_data.get('name', '')
                record[source_prefix + '_bo_code'] = source_entity_data.get('code', '')
                record[source_prefix + '_code'] = record.get(source_prefix + '_code') or source_entity_data.get('code', '')
                for key, value in source_entity_data.items():
                    if key.endswith('_name') and key != 'name':
                        record[source_prefix + '_' + key] = value

        if target_id and source_entity:
            # [perf-2026-06-30] 优先从缓存查 BO + 层级
            target_entity_data = None
            if enrichment_cache is not None:
                target_entity_data = enrichment_cache.get('bo_with_hierarchy', {}).get(target_id)
            if target_entity_data is None:
                target_entity_data = self._get_entity_with_hierarchy(source_entity, target_id)
            if target_entity_data:
                record[target_prefix + '_bo_name'] = target_entity_data.get('name', '')
                record[target_prefix + '_bo_code'] = target_entity_data.get('code', '')
                record[target_prefix + '_code'] = record.get(target_prefix + '_code') or target_entity_data.get('code', '')
                for key, value in target_entity_data.items():
                    if key.endswith('_name') and key != 'name':
                        record[target_prefix + '_' + key] = value

    def _get_bo_by_id(self, bo_id: int) -> Dict[str, Any]:
        """根据 ID 获取业务对象（包含层级信息）- 配置驱动动态 JOIN"""
        return self._get_entity_with_hierarchy('business_object', bo_id)

    def _get_entity_with_hierarchy(self, object_type: str, entity_id: int) -> Dict[str, Any]:
        """根据 ID 获取实体对象（包含层级名称信息）

        从 hierarchies.yaml 的层级链动态构建 LEFT JOIN SQL，
        而非硬编码 bo → sm → sd → d 四表 JOIN。
        """
        from meta.services.config_driven_hierarchy_filter import HierarchyConfigLoader

        meta_obj = registry.get(object_type)
        if not meta_obj:
            return {}

        table_name = meta_obj.table_name
        levels = HierarchyConfigLoader.get_levels()

        object_to_level = {l.get('object'): l for l in levels}
        current = object_type
        join_parts = []
        join_params = []
        select_parts = ["t0.id", "t0.code", "t0.name"]
        result_keys = ['id', 'code', 'name']
        table_idx = 0

        while current:
            level = object_to_level.get(current, {})
            parent_object = level.get('parent_object')
            if not parent_object or parent_object == 'version':
                break

            parent_level = object_to_level.get(parent_object, {})
            parent_table = parent_level.get('table_name')
            fk_field = level.get('foreign_key_field')

            if not parent_table or not fk_field:
                break

            table_idx += 1
            parent_alias = "t{0}".format(table_idx)
            child_alias = "t{0}".format(table_idx - 1)
            on_clause = "{0}.{1} = {2}.id".format(
                child_alias, fk_field, parent_alias)
            scope_sql, scope_params = tenant_condition(
                parent_table, self.data_source,
                column_prefix=parent_alias + '.')
            if scope_sql:
                on_clause += ' AND ' + scope_sql
                join_params.extend(scope_params)
            join_parts.append(
                "LEFT JOIN {0} {1} ON {2}".format(
                    parent_table, parent_alias, on_clause
                )
            )
            name_key = parent_object + '_name'
            select_parts.append("{0}.name as {1}".format(parent_alias, name_key))
            result_keys.append(name_key)

            current = parent_object

        where_sql = "t0.id = ?"
        base_sql, base_params = tenant_condition(
            table_name, self.data_source, column_prefix='t0.')
        if base_sql:
            where_sql += ' AND ' + base_sql
        sql = "SELECT {0} FROM {1} t0 {2} WHERE {3} LIMIT 1".format(
            ', '.join(select_parts), table_name, ' '.join(join_parts),
            where_sql
        )

        try:
            cursor = self.data_source.execute(
                sql, tuple(join_params + [entity_id] + base_params))
            row = cursor.fetchone()
            if row:
                result = {}
                for i, key in enumerate(result_keys):
                    result[key] = row[i] if row[i] is not None else ''
                return result
        except Exception as e:
            logger.warning("[Enrichment] Failed to get %s by id %s: %s", object_type, entity_id, e)
        return {}
