# -*- coding: utf-8 -*-
"""[MODULE] 导出计算字段 / 层级拓扑 / 过滤补全 Mixin

[DESCRIPTION] P1-③ 第 4 批从 import_export_service.py 抽离，供 ImportExportService 继承。
包含 computed 字段计算、父子对象拓扑、层级排序与导出 filter 补全等 8 个方法。
"""
import logging
from typing import Any, Dict, List, Optional

from meta.core.models import QueryOperator, registry
from meta.services.query_service import QueryCondition, SearchRequest

logger = logging.getLogger('meta.services.import_export_service')


class ExportHierarchyMixin:
    """导出链路中的 computed 字段、层级拓扑与 filter 补全。"""

    def _compute_list_computed_fields_for_export(self, meta_obj, data):
        """为导出数据计算 list 中配置的 computed 字段（如 child_count）

        [FR-005] 使用 computation_service.collect_computed_columns SSOT，
        与 query_service._compute_list_computed_fields 统一。
        [FIX 2026-06-14 BMRD] 同时调用 compute_by_semantics,
        修复 bug: 导出 relationship 时 category_label/category_type 字段为空
        (因为 computed_by: hierarchy_scope 字段在 collect_computed_columns 路径中不计算,
        需要单独走 compute_by_semantics)
        """
        from meta.services.computation_service import computation_service

        # 1. 计算 ui_view_config + rules 中的 computed 字段 (如 child_count)
        computed_cols = computation_service.collect_computed_columns(meta_obj)

        if computed_cols:
            computation_service.compute_batch(self.data_source, meta_obj.id, data, computed_cols)

        # 2. [FIX 2026-06-14 BMRD] 计算 semantics.computed_by 字段 (如 hierarchy_scope)
        # 与 query_service.search() 路径保持一致
        try:
            computation_service.compute_by_semantics(meta_obj.id, data, self.data_source)
        except Exception as e:
            logger = __import__('logging').getLogger(__name__)
            logger.warning(
                f"[Export] compute_by_semantics failed for {meta_obj.id}: {e}"
            )

    def _compute_hierarchy_scope_for_export(self, meta_obj, data):
        """[NEW 2026-06-16 BMRD] 为导出数据计算 hierarchy_scope 虚拟字段 (category_label / category_type)

        复刻 query_service._compute_hierarchy_scope_for_export 的逻辑.
        之前 import_export 路径没调用 compute_by_semantics, 导致 category_label 在此路径上为 None,
        Excel 导出后该列永远是空.
        """
        if not data:
            return data
        try:
            from meta.services.computation_service import computation_service
            computation_service.compute_by_semantics(meta_obj.id, data, self.data_source)
        except Exception as e:
            logger = __import__('logging').getLogger(__name__)
            logger.warning(f"[Export] compute_by_semantics failed: {e}")
        return data

    def _ensure_hierarchy_scope_computed(self, object_type: str, data: list) -> list:
        """[FIX 2026-06-14 BMRD] 确保 hierarchy_scope 虚拟字段已计算

        _query_association_with_hierarchy_filters / _query_association_by_version /
        _query_association_by_level 是 direct SQL 路径, 不走 search() 因此不调用
        compute_by_semantics. 此方法显式调用, 使 category_label/category_type
        在导出数据中非空.

        [SSOT 2026-06-14] query_service.search() 内部已包含此逻辑,
        本方法保证 direct SQL 路径也具备同样能力.
        """
        if not data:
            return data
        try:
            from meta.services.computation_service import computation_service
            computation_service.compute_by_semantics(object_type, data, self.data_source)
        except Exception as e:
            logger = __import__('logging').getLogger(__name__)
            logger.warning(f"[Export] compute_by_semantics failed for {object_type}: {e}")
        return data

    def _get_cascade_object_types(self, object_type: str) -> List[str]:
        """获取级联导出的对象类型列表
        
        级联导出包含：
        1. 当前对象的所有父对象（向上追溯）
        2. 当前对象的所有子对象（向下追溯）
        3. 如果包含业务对象，则自动包含关系对象
        
        这样可以导出完整的层级数据。
        """
        result = set()
        result.add(object_type)
        
        parent_types = self._get_parent_object_types(object_type)
        result.update(parent_types)
        
        child_types = self._get_child_object_types(object_type)
        result.update(child_types)
        
        result.update(self._get_association_bound_types(result))
        
        return list(result)

    def _get_parent_object_types(self, object_type: str) -> set:
        """向上获取所有父对象类型"""
        result = set()
        current_type = object_type
        
        while current_type:
            obj = registry.get(current_type)
            if obj and obj.parent_object:
                parent_obj = registry.get(obj.parent_object)
                if parent_obj:
                    result.add(obj.parent_object)
                    current_type = obj.parent_object
                else:
                    break
            else:
                break
        
        return result

    def _get_child_object_types(self, object_type: str) -> set:
        """向下获取所有子对象类型"""
        result = set()
        
        for obj_id in registry.list_objects():
            obj = registry.get(obj_id)
            if obj and obj.parent_object == object_type:
                result.add(obj_id)
                result.update(self._get_child_object_types(obj_id))
        
        return result

    def _sort_by_hierarchy(self, object_types: List[str]) -> List[str]:
        """按层级排序（父对象在前，子对象在后）

        [FR-008] 委托到 HierarchyConfigLoader.sort_by_hierarchy，
        统一 4 个导出/导入入口的排序逻辑。
        """
        from meta.services.cascade_service import HierarchyConfigLoader
        return HierarchyConfigLoader.sort_by_hierarchy(object_types)

    def _enrich_export_filters(self, filters: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        """[FIX 2026-07-02] 补全层级 filter, 确保层级链完整.

        场景: 用户在树形选择器中同时选了 SP(子领域) 和 PUM(服务模块, 属 MM 子领域).
        前端 exportFilters 生成的 filter:
            {domain_id: [MFG], sub_domain_id: [SP], service_module_id: [PUM, ...]}
        sub_domain_id 只有 SP, 不含 MM(PUM 的父级).
        导致:
        - 子领域 sheet 只有 SP, 缺失 MM
        - 业务对象查询被 sub_domain_id IN (SP) 过滤, 排除了 PUM(MM) 下的 BO

        修复: 从 service_module_id 反推 sub_domain_id, 从 sub_domain_id 反推 domain_id,
        合并到 filter 中. 补全后 sub_domain_id=[SP, MM], domain_id=[MFG, SCM].

        [FIX 2026-07-02 v2] 修正 key 名: subdomain_id -> sub_domain_id
        原因: hierarchies.yaml 中 filter_param='sub_domain_id'(有下划线),
        前端也使用 sub_domain_id. 之前用 subdomain_id(无下划线) 导致
        resolve_conditions 无法识别, sub_domain_id 未被补全.
        """
        if not filters:
            return filters

        enriched = dict(filters)
        logger.info(f"[EnrichFilters] 输入 filters: {enriched}")

        try:
            sm_ids = enriched.get('service_module_id')
            if sm_ids:
                ids_list = list(sm_ids) if isinstance(sm_ids, (list, tuple, set)) else [sm_ids]
                result = self.query_service.search(SearchRequest(
                    object_type='service_module',
                    conditions=[QueryCondition(field='id', operator=QueryOperator.IN, values=ids_list)],
                    page=1, page_size=len(ids_list),
                ))
                sd_ids_from_sm = set()
                for r in (result.data or []):
                    sd_id = r.get('sub_domain_id')
                    if sd_id is not None:
                        sd_ids_from_sm.add(sd_id)

                logger.info(f"[EnrichFilters] service_module -> sub_domain_id: {sd_ids_from_sm}")
                if sd_ids_from_sm:
                    existing_sd = enriched.get('sub_domain_id')
                    existing_set = set(existing_sd) if existing_sd else set()
                    merged = existing_set | sd_ids_from_sm
                    enriched['sub_domain_id'] = list(merged)

            sd_ids = enriched.get('sub_domain_id')
            if sd_ids:
                ids_list = list(sd_ids) if isinstance(sd_ids, (list, tuple, set)) else [sd_ids]
                result = self.query_service.search(SearchRequest(
                    object_type='sub_domain',
                    conditions=[QueryCondition(field='id', operator=QueryOperator.IN, values=ids_list)],
                    page=1, page_size=len(ids_list),
                ))
                d_ids_from_sd = set()
                for r in (result.data or []):
                    d_id = r.get('domain_id')
                    if d_id is not None:
                        d_ids_from_sd.add(d_id)

                logger.info(f"[EnrichFilters] sub_domain -> domain_id: {d_ids_from_sd}")
                if d_ids_from_sd:
                    existing_d = enriched.get('domain_id')
                    existing_set = set(existing_d) if existing_d else set()
                    merged = existing_set | d_ids_from_sd
                    enriched['domain_id'] = list(merged)
        except Exception as e:
            logger.warning(f"[EnrichFilters] 补全层级 filter 失败: {e}")

        logger.info(f"[EnrichFilters] 输出 filters: {enriched}")
        return enriched
