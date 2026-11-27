# -*- coding: utf-8 -*-
"""[MODULE] 关联对象查询 Mixin

[DESCRIPTION] P1-③ 第 5 批从 import_export_service.py 抽离，供 ImportExportService 继承。
包含关联对象的层级过滤查询、按 id/level/version 查询与导出上限/类型标签等 11 个方法。
"""
import logging
from typing import Any, Dict, List, Optional

from meta.core.models import registry

logger = logging.getLogger('meta.services.import_export_service')


class ExportAssociationMixin:
    """关联对象（relationship/association）查询与导出范围计算。"""

    def _query_association_with_hierarchy_filters(self, object_type: str,
                                                     filters: Dict[str, Any]) -> List[Dict[str, Any]]:
        """配置驱动的 association 层级过滤查询

        从 hierarchies.yaml 的 association_filter_config 读取配置，
        按优先级（从细粒度到粗粒度）匹配过滤器，使用通用 SQL 查询 + 回退机制。

        支持任意 association 类型和任意层级结构，无需硬编码。
        """
        from meta.services.config_driven_hierarchy_filter import HierarchyConfigLoader

        filter_config = HierarchyConfigLoader.get_association_filter_config(object_type)
        if not filter_config:
            return []

        meta_obj = registry.get(object_type)
        table_name = meta_obj.table_name if meta_obj else object_type + 's'
        version_id = self._normalize_scalar_id(filters.get('version_id'))
        relation_codes = filters.get('relation_codes', [])
        if not isinstance(relation_codes, list):
            relation_codes = [relation_codes] if relation_codes else []

        # [FIX 2026-07-02] 优先支持 id__in 精确ID过滤 (与 UI 列表对齐)
        #   背景: UI 表格通过 scopeSource.selectedRelationIds 拿到精确关系ID列表,
        #   通过 id__in=<逗号串或数组> 传给后端; 但 _query_association_with_hierarchy_filters
        #   之前只识别 level_ids (子领域/服务模块/业务对象), 忽略 id__in, 导致 UI 显示 168 条
        #   而导出返回 216 条 (误用 relation_codes 反查匹配更多记录).
        #   修复: 在最前面处理 id__in, 直接按精确ID查询, 跳过 level 层级反查.
        # [FIX 2026-07-02 v2] 兼容 relation_id__in: 多 sheet 导出场景下,
        #   实体 sheet 的 id__in = 实体 ID, 关系 sheet 的 id__in = 关系 ID,
        #   两个语义不同但共用 filter 字段会互相覆盖. 前端把关系 ID 写到 relation_id__in
        #   避免污染实体 sheet. 这里同时识别 id__in 和 relation_id__in (兼容旧版).
        id_filter_raw = filters.get('relation_id__in') or filters.get('id__in') or filters.get('id')
        if id_filter_raw:
            # 支持 '1,2,3' (逗号字符串) 或 [1,2,3] (数组) 两种格式
            if isinstance(id_filter_raw, str):
                id_list = [int(x) for x in id_filter_raw.split(',') if x.strip().lstrip('-').isdigit()]
            elif isinstance(id_filter_raw, list):
                id_list = [self._normalize_scalar_id(v) for v in id_filter_raw if self._normalize_scalar_id(v) is not None]
            else:
                id_list = [id_filter_raw]
            if id_list:
                return self._query_association_by_id(
                    object_type, table_name, version_id, id_list, relation_codes
                )

        filter_levels = filter_config.get('hierarchy_filter_levels', [])

        for level_config in filter_levels:
            level_object = level_config.get('object')
            filter_key = level_object + '_id'
            level_ids = filters.get(filter_key, [])

            if not level_ids:
                continue
            if not isinstance(level_ids, list):
                level_ids = [level_ids]
            # 防御性拍平：确保 level_ids 内部元素不是列表
            level_ids = [
                self._normalize_scalar_id(v) for v in level_ids
                if self._normalize_scalar_id(v) is not None
            ]

            return self._query_association_by_level(
                object_type, table_name, version_id, level_ids,
                level_config, filter_config, relation_codes
            )

        if version_id:
            return self._query_association_by_version(object_type, table_name, version_id, relation_codes)

        return []

    def _query_association_by_id(self, object_type: str, table_name: str,
                                   version_id: Optional[int], id_list: List[int],
                                   relation_codes: List[str]) -> List[Dict[str, Any]]:
        """[FIX 2026-07-02] 按精确关系ID列表查询 association (支持 UI 表格 168 vs 导出对齐)

        与 _query_association_by_level 区别: 直接按 r.id IN (...) 过滤, 不经过子领域/服务模块反查,
        保证 UI 表格与导出共用同一份"精确ID"语义, 避免层级反查引入额外记录.
        """
        from meta.core.enrichment_engine import enrich_records

        if not id_list:
            return []

        # [FIX FR-001] 软删除过滤
        soft_delete_filter = ""
        meta_obj = registry.get(object_type)
        if meta_obj and any(f.id == 'is_deleted' for f in meta_obj.fields):
            soft_delete_filter = " AND (r.is_deleted IS NULL OR r.is_deleted = 0)"

        # [FIX FR-002] 数据权限过滤
        perm_filter_sql, perm_params = self._build_permission_filter(object_type, 'r')

        # 收集所有 WHERE 子句和参数, 在最后拼接, 避免 AND 顺序问题
        where_clauses = [f"r.id IN ({','.join(['?'] * len(id_list))})"]
        params = list(id_list)

        if version_id is not None:
            where_clauses.append("r.version_id = ?")
            params.append(version_id)

        if relation_codes:
            code_placeholders = ','.join(['?'] * len(relation_codes))
            where_clauses.append(f"r.relation_code IN ({code_placeholders})")
            params.extend(relation_codes)

        # perm_filter_sql 已包含 WHERE 关键字, 需拆出条件
        perm_where = perm_filter_sql.replace('WHERE', '').strip() if perm_filter_sql else ''
        if perm_where:
            where_clauses.append(f"({perm_where})")
        params.extend(perm_params)

        sql = f"""
            SELECT r.* FROM {table_name} r
            WHERE {' AND '.join(where_clauses)}
            {soft_delete_filter}
            ORDER BY r.id ASC
        """

        cursor = self.data_source.execute(sql, tuple(params))
        columns = [desc[0] for desc in cursor.description]
        data = [dict(zip(columns, row)) for row in cursor.fetchall()]

        # [FIX 2026-06-14 BMRD] direct SQL 路径 - 先计算 hierarchy_scope
        data = self._ensure_hierarchy_scope_computed(object_type, data)

        data = enrich_records(object_type, data)

        return data

    def _query_association_by_level(self, object_type: str, table_name: str,
                                      version_id: int, level_ids: List[int],
                                      level_config: Dict[str, Any],
                                      filter_config: Dict[str, Any],
                                      relation_codes: List[str]) -> List[Dict[str, Any]]:
        """通用层级关联查询：直接查 association 表的 source/target 列，无结果则回退到子级"""
        from meta.core.enrichment_engine import enrich_records

        if not level_ids:
            return []

        source_col = level_config.get('source_column')
        target_col = level_config.get('target_column')
        if not source_col or not target_col:
            return []

        placeholders = ','.join(['?'] * len(level_ids))
        # [FIX FR-001] 软删除过滤 + 默认排序
        soft_delete_filter = ""
        meta_obj = registry.get(object_type)
        if meta_obj and any(f.id == 'is_deleted' for f in meta_obj.fields):
            soft_delete_filter = " AND (r.is_deleted IS NULL OR r.is_deleted = 0)"

        # [FIX FR-002] 数据权限过滤
        perm_filter_sql, perm_params = self._build_permission_filter(object_type, 'r')

        sql = f"""
            SELECT r.* FROM {table_name} r
            WHERE r.version_id = ?
            AND (r.{source_col} IN ({placeholders}) OR r.{target_col} IN ({placeholders}))
            {soft_delete_filter}{perm_filter_sql}
            ORDER BY r.id ASC
        """
        params = [version_id, *level_ids, *level_ids] + perm_params

        if relation_codes:
            code_placeholders = ','.join(['?'] * len(relation_codes))
            sql += f" AND r.relation_code IN ({code_placeholders})"
            params.extend(relation_codes)

        cursor = self.data_source.execute(sql, tuple(params))
        columns = [desc[0] for desc in cursor.description]
        data = [dict(zip(columns, row)) for row in cursor.fetchall()]

        # [FIX 2026-06-14 BMRD] direct SQL 路径 - 先计算 hierarchy_scope
        data = self._ensure_hierarchy_scope_computed(object_type, data)

        if not data:
            fallback = level_config.get('fallback')
            if fallback:
                child_object = fallback.get('child_object')
                child_fk_field = fallback.get('child_fk_field')
                if child_object and child_fk_field:
                    child_level = self._get_table_name_for_object(child_object)
                    child_placeholders = ','.join(['?'] * len(level_ids))
                    child_sql = f"SELECT id FROM {child_level} WHERE {child_fk_field} IN ({child_placeholders})"
                    cursor2 = self.data_source.execute(child_sql, tuple(level_ids))
                    child_ids = [row[0] for row in cursor2.fetchall()]
                    if child_ids:
                        child_level_config = self._find_filter_level_config(
                            object_type, child_object
                        )
                        if child_level_config:
                            return self._query_association_by_level(
                                object_type, table_name, version_id, child_ids,
                                child_level_config, filter_config, relation_codes
                            )

        data = enrich_records(object_type, data)

        # [FIX 2026-06-14 BMRD] direct SQL 路径必须显式计算 hierarchy_scope
        return self._ensure_hierarchy_scope_computed(object_type, data)

    def _find_filter_level_config(self, object_type: str, target_object: str) -> Optional[Dict[str, Any]]:
        """在 association_filter_config 中查找指定 object 的层级配置"""
        from meta.services.config_driven_hierarchy_filter import HierarchyConfigLoader
        filter_levels = HierarchyConfigLoader.get_association_filter_levels(object_type)
        for level in filter_levels:
            if level.get('object') == target_object:
                return level
        return None

    def _query_association_by_version(self, object_type: str, table_name: str,
                                        version_id: int,
                                        relation_codes: List[str]) -> List[Dict[str, Any]]:
        """按 version_id 查询 association 数据（无层级过滤时使用）"""
        from meta.core.enrichment_engine import enrich_records

        # [FIX FR-001] 软删除过滤 + 默认排序
        soft_delete_filter = ""
        meta_obj = registry.get(object_type)
        if meta_obj and any(f.id == 'is_deleted' for f in meta_obj.fields):
            soft_delete_filter = " AND (is_deleted IS NULL OR is_deleted = 0)"

        # [FIX FR-002] 数据权限过滤
        perm_filter_sql, perm_params = self._build_permission_filter(object_type)

        sql = f"SELECT * FROM {table_name} WHERE version_id = ?"
        params = [version_id]

        if relation_codes:
            code_placeholders = ','.join(['?'] * len(relation_codes))
            sql += f" AND relation_code IN ({code_placeholders})"
            params.extend(relation_codes)

        sql += soft_delete_filter + perm_filter_sql + " ORDER BY id ASC"
        params.extend(perm_params)

        cursor = self.data_source.execute(sql, tuple(params))
        columns = [desc[0] for desc in cursor.description]
        data = [dict(zip(columns, row)) for row in cursor.fetchall()]

        data = enrich_records(object_type, data)

        # [FIX 2026-06-14 BMRD] direct SQL 路径必须显式计算 hierarchy_scope,
        # 否则 category_label/category_type 在 export 时为 None
        return self._ensure_hierarchy_scope_computed(object_type, data)

    def _is_association_type(self, object_type: str) -> bool:
        """检查对象类型是否是 association 类型"""
        from meta.services.config_driven_hierarchy_filter import HierarchyConfigLoader
        level = HierarchyConfigLoader.get_level_by_object(object_type)
        return level.get('kind') == 'association'

    def _ensure_association_types_in_order(self, type_order: List[str]) -> List[str]:
        """确保 association 类型出现在 type_order 末尾

        从 hierarchies.yaml 的 levels 中查找 kind=association 的类型，
        自动追加到 type_order 末尾（如果尚未存在）。
        """
        from meta.services.config_driven_hierarchy_filter import HierarchyConfigLoader
        levels = HierarchyConfigLoader.get_levels()
        for level in levels:
            if level.get('kind') == 'association':
                obj = level.get('object')
                if obj and obj not in type_order:
                    type_order = type_order + [obj]
        return type_order

    def _get_export_limit(self, object_type: str) -> int:
        """获取导出数量限制

        优先从 meta_obj.import_export.max_export_limit 读取，
        默认 10000。
        """
        meta_obj = registry.get(object_type)
        if meta_obj and meta_obj.import_export:
            limit = getattr(meta_obj.import_export, 'max_export_limit', None)
            if limit:
                return limit
        return 10000

    def _build_type_labels(self) -> Dict[str, str]:
        """从 hierarchies.yaml 的 levels 配置构建类型标签映射"""
        from meta.services.config_driven_hierarchy_filter import HierarchyConfigLoader
        labels = {}
        levels = HierarchyConfigLoader.get_levels()
        for level in levels:
            obj = level.get('object')
            display_name = level.get('display_name', '')
            if obj and display_name:
                labels[obj] = display_name
        return labels

    def _build_full_data_sheets(self) -> set:
        """从 hierarchies.yaml 的 levels 配置构建需要完整数据的 sheet 集合

        entity 类型（kind=entity）的层级对象需要完整数据（可能被其他 sheet 引用）。
        """
        from meta.services.config_driven_hierarchy_filter import HierarchyConfigLoader
        sheets = set()
        levels = HierarchyConfigLoader.get_levels()
        for level in levels:
            if level.get('kind', 'entity') == 'entity':
                obj = level.get('object')
                table = level.get('table_name', '')
                if obj:
                    sheets.add(obj)
                    if table:
                        sheets.add(table)
        return sheets

    def _get_association_bound_types(self, existing_types: set) -> set:
        """获取与已有类型绑定的 association 类型

        从 hierarchies.yaml 的 levels 中查找 kind=association 的类型，
        如果其 source_entity 在 existing_types 中，则该 association 也应被包含。
        """
        from meta.services.config_driven_hierarchy_filter import HierarchyConfigLoader
        result = set()
        levels = HierarchyConfigLoader.get_levels()
        for level in levels:
            if level.get('kind') == 'association':
                source_entity = level.get('source_entity', '')
                if source_entity in existing_types:
                    result.add(level.get('object'))
        return result
