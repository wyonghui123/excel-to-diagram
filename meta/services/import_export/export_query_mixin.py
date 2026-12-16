# -*- coding: utf-8 -*-
"""[MODULE] 导出查询链路 Mixin

[DESCRIPTION] P1-③ 第 12 批从 import_export_service.py 抽离，供 ImportExportService 继承。
包含带层级过滤的导出查询、产品/版本上下文解析、子对象类型收集与子对象查询等 6 个方法。
"""
import logging
from typing import Any, Dict, List, Optional

from meta.core.models import registry
from meta.services.query_service import QueryCondition, SearchRequest

logger = logging.getLogger('meta.services.import_export_service')


class ExportQueryMixin:
    """导出查询链路。"""

    def _query_with_hierarchy(self, object_type: str, filters: Optional[Dict[str, Any]],
                              options: Optional[Dict[str, Any]], sort_by: str = None, 
                              sort_order: str = 'asc',
                              page: int = None, page_size: int = None) -> List[Dict[str, Any]]:
        """查询数据并添加层级信息
        
        使用与列表查询相同的 resolve_conditions 方法，确保导出和列表数据一致性
        
        Args:
            object_type: 对象类型
            filters: 筛选条件
            options: 导出选项
            sort_by: 排序字段
            sort_order: 排序方向 (asc/desc)
            page: 页码（分页导出时使用，优先级高于 MAX_EXPORT_LIMIT）
            page_size: 每页数量（分页导出时使用）
        """
        conditions = []
        normalized_filters = {}
        if filters:
            # 防御性规范化：version_id / product_id 等上下文字段应为标量
            normalized_filters = {
                key: self._normalize_scalar_id(value) if key in ('version_id', 'product_id') else value
                for key, value in filters.items()
            }
            # [FIX 2026-07-02 v3] 命名空间隔离: 多 sheet 导出共用一个 filters,
            #   实体 sheet 不能用同一个 id__in (关系 sheet 的 id__in 是关系 ID).
            #   前端 exportFilters 现在输出:
            #     - ${objectType}_id__in: 实体 ID (各类型用自己的 key, 不覆盖)
            #     - relation_id__in: 关系 ID (只在 association sheet 识别)
            #     - id__in: 兼容旧版, 但仅用于当前 sheet 正好匹配 object_type 时
            #   把当前 sheet 的 entity_id__in 映射回 id__in 让 resolve_conditions 识别.
            #
            #   [FIX 2026-07-02 v3] 同时处理 FK 回退字段的命名空间:
            #     前端 buildHierarchyFilterParams 输出 FK 字段如 service_module_id__in (通用 key),
            #     这对所有 sheet 都生效. 但同一 filter 里的 service_module_id__in 应该是
            #     "service_module 这个类型的 id 列表" (来自 scope), 而不是 "当前 sheet 的 service_module_id FK 列表".
            #     多 sheet 共用同一个 FK 字段语义是 OK 的, 但不能和实体的 id__in 混淆.
            if not self._is_association_type(object_type):
                # 实体 sheet: 把当前 type 对应的 entity_id__in 映射回 id__in
                entity_id_key = f'{object_type}_id__in'
                if entity_id_key in normalized_filters:
                    normalized_filters['id__in'] = normalized_filters.pop(entity_id_key)
            else:
                # association sheet: 移除 entity_id__in (与关系 sheet 无关), 只保留关系过滤
                # 关系 sheet 不需要 entity_id__in (这是其他 sheet 的精确 ID)
                entity_id_keys_to_remove = [k for k in normalized_filters if k.endswith('_id__in') and k != 'relation_id__in']
                for k in entity_id_keys_to_remove:
                    normalized_filters.pop(k, None)

            args_dict = {}
            for key, value in normalized_filters.items():
                if isinstance(value, list):
                    args_dict[key] = [str(v) for v in value]
                else:
                    args_dict[key] = [str(value)] if value is not None else []

            conditions = self.hierarchy_filter.resolve_conditions(object_type, args_dict)
            print(f"[Export DEBUG] {object_type} conditions from filters {normalized_filters}: {conditions}")

        if self._is_association_type(object_type) and filters:
            print(f"[Export DEBUG] association_type detected, calling _query_association_with_hierarchy_filters for {object_type}")
            result = self._query_association_with_hierarchy_filters(object_type, normalized_filters)
            print(f"[Export DEBUG] _query_association_with_hierarchy_filters returned {len(result)} records")
            return result

        print(f"[Export DEBUG] NOT association_type: {object_type}, is_association={self._is_association_type(object_type)}, has_filters={bool(filters)}")

        MAX_EXPORT_LIMIT = self._get_export_limit(object_type)

        if page is not None and page_size is not None:
            actual_page = page
            actual_page_size = page_size
            print(f"[Export] 使用分页参数: page={actual_page}, page_size={actual_page_size}")
        else:
            actual_page = 1
            actual_page_size = MAX_EXPORT_LIMIT
            print(f"[Export] 开始查询 {object_type}，限制最大 {actual_page_size} 条")

        search_request = SearchRequest(
            object_type=object_type,
            conditions=conditions,
            page=actual_page,
            page_size=actual_page_size,
            sort_by=sort_by or '',
            sort_order=sort_order or 'asc',
        )

        search_result = self.query_service.search(search_request)
        data = search_result.data or []

        print(f"[Export] 查询完成，获取 {len(data)} 条数据")

        # [FIX BUG-V014 2026-06-26 (no-op)] owner exception 修补
        # 实际验证: TEST333 角色 5433 (limited) + 5970 (owner), dim scope 已通过 owner role 覆盖
        # 460 个 domain 都能被搜到, 无需修补
        # 保留代码以便未来 dim scope 不含 owner role 时使用
        # try:
        #     owner_extra_data = self._query_owner_exception_extra(...)
        #     ...
        # except Exception as e:
        #     print(f"[Export BUG-V014] owner exception extra query failed: {e}")

        data = self._inject_hierarchy_info(data, object_type, filters, options)

        print(f"[Export 层级信息注入完成")

        return data

    @staticmethod
    def _normalize_scalar_id(value: Any) -> Any:
        """将可能是列表的标量 ID 规范化为单个标量值。

        前端某些场景会把单个 version_id / product_id 以数组形式下发
        （如 {"version_id": [764]}），直接绑定到 SQL 的 `= ?` 会报
        "Error binding parameter 1: type 'list' is not supported"。
        本方法在保留 None / 空值语义的前提下，取列表第一个元素。
        """
        if value is None:
            return None
        if isinstance(value, list):
            if not value:
                return None
            return value[0]
        return value

    def _get_product_version_info(self, filters: Optional[Dict[str, Any]]) -> tuple:
        """获取产品线和版本名称"""
        product_name = ""
        version_name = ""
        
        if not filters:
            return product_name, version_name
        
        version_id = self._normalize_scalar_id(filters.get("version_id"))
        if version_id:
            try:
                version_obj = registry.get("version")
                if version_obj:
                    search_request = SearchRequest(
                        object_type="version",
                        conditions=[QueryCondition(field="id", operator="eq", value=version_id)],
                        page=1,
                        page_size=1,
                    )
                    result = self.query_service.search(search_request)
                    if result.data:
                        version_data = result.data[0]
                        version_name = version_data.get("name", "")
                        product_id = version_data.get("product_id")
                        if product_id:
                            product_search = SearchRequest(
                                object_type="product",
                                conditions=[QueryCondition(field="id", operator="eq", value=product_id)],
                                page=1,
                                page_size=1,
                            )
                            product_result = self.query_service.search(product_search)
                            if product_result.data:
                                product_name = product_result.data[0].get("name", "")
            except Exception:
                pass
        
        return product_name, version_name

    def _get_product_version_codes(self, filters: Optional[Dict[str, Any]]) -> tuple:
        """根据 filters 中的 version_id 获取 product_code 和 version_code
        
        Args:
            filters: 包含 version_id 的过滤条件
            
        Returns:
            tuple: (product_code, version_code)
        """
        if not filters:
            return ('', '')
        
        version_id = self._normalize_scalar_id(filters.get('version_id'))
        if not version_id:
            return ('', '')

        try:
            from meta.core.tenant_sql_guard import tenant_condition
            p_clause, p_params = tenant_condition(
                'products', self.data_source, column_prefix='p.')
            p_extra = (' AND ' + p_clause) if p_clause else ''
            query = ("""
                SELECT p.code as product_code, v.name as version_code
                FROM versions v
                LEFT JOIN products p ON v.product_id = p.id""" + p_extra + """
                WHERE v.id = ?
                LIMIT 1
            """)
            cursor = self.data_source.execute(
                query, list(p_params) + [version_id])
            row = cursor.fetchone()
            if row:
                return (row[0] or '', row[1] or '')
        except Exception as e:
            logger.warning(f"Failed to get product/version codes: {e}")
        
        return ('', '')

    def _collect_child_object_types(self, selected_types: List[str],
                                     options: Optional[Dict[str, Any]] = None) -> Dict[str, List[str]]:
        """从 child_sections 配置收集子对象类型及其父对象映射

        扫描每个选中类型的 ui_view_config.child_sections 配置，
        收集所有 child_object 类型并记录父对象映射。

        [FIX v1.2.36 BUG-V027 2026-06-27] 自动包含 polymorphic children:
          - annotation (target_type/target_id) 自动跟随所有 parent 类型
          - 之前必须每个 yaml 的 child_sections 显式声明 child_object: annotation,
            但 yaml 历史从未声明, 导致导出丢失"备注信息" sheet
          - 现在扫描所有 selected_types 时, 自动追加 annotation 作为 child

        [BUG-FIX 2026-07-03] annotation 自动追加可被 options.include_annotations=false 关闭
          - 之前是 hard-code 永远追加, 即使 single mode (导出无 version_id 单对象)
            也会带出"备注信息" sheet, 与用户预期不符
          - 修复后: caller (如 ExportDialog) 可在 options 显式传 include_annotations=false
            关闭这个行为; 默认仍为 True 保持 BUG-V027 修复效果

        Args:
            selected_types: 选中的对象类型列表
            options: 导出选项, 用于控制 include_annotations / include_child_objects

        Returns:
            Dict[str, List[str]]: {child_object_type: [parent_type_1, parent_type_2, ...]}
        """
        from meta.core.models import registry

        options = options or {}
        # [BUG-FIX 2026-07-03] 默认 True 保持向后兼容, 但 caller 可通过 options 关闭
        include_annotations = options.get("include_child_objects",
                                          options.get("include_annotations", True))

        child_parent_map = {}
        for obj_type in selected_types:
            meta_obj = registry.get(obj_type)
            if not meta_obj:
                continue
            child_sections = getattr(meta_obj.ui_view_config, 'child_sections', [])
            for section in child_sections:
                child_type = section.get('child_object')
                if child_type:
                    # [BUG-FIX 2026-07-03] annotation 即使 yaml 显式声明 (如 domain.yaml L234-235)
                    #   也走 include_annotations 守卫. 之前: yaml 显式声明会绕过此守卫,
                    #   导致 single/multi 模式无法关闭 annotation 自动追加.
                    if child_type == 'annotation' and not include_annotations:
                        continue
                    if child_type not in child_parent_map:
                        child_parent_map[child_type] = []
                    if obj_type not in child_parent_map[child_type]:
                        child_parent_map[child_type].append(obj_type)

            # [FIX v1.2.36 BUG-V027] 自动追加 polymorphic child: annotation
            # [BUG-FIX 2026-07-03] 仅在 include_annotations=True 时追加
            # annotation 通过 target_type+target_id 多态关联到所有 parent 对象
            # yaml 显式配置不是必需的 (避免每个 yaml 都加同样的 child_sections)
            if include_annotations:
                annotation_meta = registry.get('annotation')
                if annotation_meta and 'annotation' not in child_parent_map:
                    child_parent_map['annotation'] = []
                if annotation_meta and obj_type not in child_parent_map.get('annotation', []):
                    child_parent_map.setdefault('annotation', []).append(obj_type)

        return child_parent_map

    def _query_child_object(self, child_type: str, parent_types: List[str],
                            filters: Optional[Dict[str, Any]] = None,
                            parent_record_ids_by_type: Optional[Dict[str, set]] = None) -> List[Dict[str, Any]]:
        """通用子对象查询

        自动判断关联类型：
        - 多态关联（annotation）：通过 associations 的 polymorphic_type_field 查询
        - 直接 FK 关联（enum_value、version 等）：通过子对象 parent_object 字段反查父对象数据

        Args:
            child_type: 子对象类型 ID（如 'annotation', 'enum_value', 'version'）
            parent_types: 父对象类型 ID 列表
            filters: 导出过滤条件
            parent_record_ids_by_type: 各父对象类型实际查询到的记录 id 集合,
                用于 annotation 按 target_id 过滤 (避免导出选中范围外的备注)

        Returns:
            List[Dict]: 增强后的子对象数据列表
        """
        from meta.core.models import registry

        child_meta = registry.get(child_type)
        if not child_meta:
            return []

        if child_type == 'annotation':
            return self._query_annotations_impl(parent_types, filters, parent_record_ids_by_type)

        parent_object = getattr(child_meta, 'parent_object', None)
        if parent_object and parent_object in parent_types:
            return self._query_direct_fk_child(child_type, child_meta, parent_object, filters)

        return []
