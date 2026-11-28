# -*- coding: utf-8 -*-
"""[MODULE] 备注查询 Mixin

[DESCRIPTION] P1-③ 第 13 批从 import_export_service.py 抽离，供 ImportExportService 继承。
包含备注(annotation)批量查询实现、对外入口与父记录读取 3 个方法。
"""
import logging
from typing import Any, Dict, List, Optional

from meta.core.models import QueryOperator
from meta.services.query_service import QueryCondition, SearchRequest

logger = logging.getLogger('meta.services.import_export_service')


class AnnotationQueryMixin:
    """备注查询链路。"""

    def _query_annotations_impl(self, parent_types: List[str],
                                 filters: Optional[Dict[str, Any]] = None,
                                 parent_record_ids_by_type: Optional[Dict[str, set]] = None) -> List[Dict[str, Any]]:
        """查询备注信息（内部实现，供 _query_child_object 调用）

        [FIX 2026-07-02] 按 target_id 过滤: 当 parent_record_ids_by_type 提供时,
            按 target_type 分组查询, 每组用 target_id IN (...) 限定到选中范围的
            实际父对象 id. 避免导出选中范围外的备注.
            无 parent_record_ids_by_type 时回退到原行为 (仅按 target_type 过滤).
        """
        from meta.core.models import registry
        from collections import defaultdict

        category_labels = {
            "important": "重要",
            "warning": "警告",
            "info": "信息",
            "tip": "提示"
        }

        type_labels = self._build_type_labels()

        try:
            # [FIX 2026-07-02] 按 target_type 分组查询, 每组用 target_id IN (...) 过滤
            #   原 bug: 只用 target_type IN parent_types, 导致导出全部 annotation
            annotations = []
            if parent_record_ids_by_type:
                for ttype in parent_types:
                    ids = parent_record_ids_by_type.get(ttype)
                    if not ids:
                        continue
                    ids_list = list(ids)
                    search_request = SearchRequest(
                        object_type="annotation",
                        conditions=[
                            QueryCondition(field="target_type", operator=QueryOperator.EQ, value=ttype),
                            QueryCondition(field="target_id", operator=QueryOperator.IN, values=ids_list),
                        ],
                        page=1,
                        page_size=len(ids_list) * 10,
                    )
                    result = self.query_service.search(search_request)
                    if result.data:
                        annotations.extend(result.data)
            else:
                conditions = [QueryCondition(field="target_type", operator=QueryOperator.IN, values=parent_types)]
                search_request = SearchRequest(
                    object_type="annotation",
                    conditions=conditions,
                    page=1,
                    page_size=100000,
                )
                result = self.query_service.search(search_request)
                annotations = result.data or []

            # [perf-2026-06-30] 批量查询 target 对象: 按 target_type 分组收集 target_id,
            #   一次 IN 查询替代 N 次单条查询 (18887 annotation → 7 次批量查询 vs 18887 次)
            target_ids_by_type = defaultdict(set)
            for ann in annotations:
                ttype = ann.get("target_type", "")
                tid = ann.get("target_id")
                if ttype and tid:
                    target_ids_by_type[ttype].add(tid)

            # 批量查每个 target_type 的对象，构建 (type, id) → (code, name) lookup
            target_lookup = {}
            for ttype, ids in target_ids_by_type.items():
                try:
                    target_obj = registry.get(ttype)
                    if not target_obj:
                        continue
                    batch_result = self.query_service.search(SearchRequest(
                        object_type=ttype,
                        conditions=[QueryCondition(field="id", operator=QueryOperator.IN, values=list(ids))],
                        page=1,
                        page_size=len(ids),
                    ))
                    if not batch_result.data:
                        continue

                    bk_fields = [f for f in target_obj.fields
                                if getattr(f.semantics, 'business_key', False)
                                and not getattr(f.semantics, 'virtual', False)]
                    name_field = next((f for f in target_obj.fields if f.id == "name" or "name" in f.id.lower()), None)

                    for item in batch_result.data:
                        item_id = item.get("id")
                        if item_id is None:
                            continue
                        if ttype == "relationship":
                            # [FIX 2026-07-02 v2] 关系编码重写:
                            #   code 字段是必有 (business_key=true, key_template 生成:
                            #     pattern: '{source_code}-{target_code}-{SEQ:2}'
                            #     separator: '-'
                            #   关系 record 上同时存在:
                            #     - code            (必有, key_template 生成, 例: ORDER-USER-01)
                            #     - relation_code   (历史字段 default='', 与新字段名不同)
                            #
                            #   之前主路径用 relation_code (经常空), fallback 用 " -> " 拼 source→target,
                            #   导致导出 sheet 出现 "XXX -> YYY" 这种不正确编码.
                            #   改为: 直接读 'code' (主路径), 永远不会是 ' -> '.
                            #
                            #   relation_code 是历史字段, 这里不再 fallback 到它 (避免误导).
                            #   如果 code 真为空 (理论上不可能, 因为 bk=true), 降级用 source-target 拼接 (separator='-').
                            code = item.get("code", "")
                            if not code:
                                src = item.get("source_code", "") or ""
                                tgt = item.get("target_code", "") or ""
                                if src and tgt:
                                    code = f"{src}-{tgt}"
                                elif src or tgt:
                                    code = src or tgt
                            # name 也用 '-' 与 key_template separator 一致
                            name = item.get("relation_desc", "") or " - ".join(filter(None, [item.get("source_code", ""), item.get("target_code", "")]))
                        elif bk_fields:
                            code = item.get(bk_fields[0].id, "")
                            name = item.get(name_field.id, "") if name_field else ""
                        else:
                            code = item.get("code", "")
                            name = item.get("name", "")
                        target_lookup[(ttype, item_id)] = (code, name)
                except Exception:
                    pass

            enriched_annotations = []
            for ann in annotations:
                target_type = ann.get("target_type", "")
                target_id = ann.get("target_id")

                target_code = ""
                target_name = ""
                if target_type and target_id:
                    looked_up = target_lookup.get((target_type, target_id))
                    if looked_up:
                        target_code, target_name = looked_up

                created_at_raw = ann.get("created_at", "")
                created_at_formatted = ""
                if created_at_raw:
                    try:
                        from datetime import datetime
                        if isinstance(created_at_raw, datetime):
                            created_at_formatted = created_at_raw.strftime("%Y-%m-%d %H:%M")
                        elif isinstance(created_at_raw, str):
                            try:
                                dt = datetime.fromisoformat(created_at_raw.replace("Z", "+00:00"))
                                created_at_formatted = dt.strftime("%Y-%m-%d %H:%M")
                            except ValueError:
                                created_at_formatted = created_at_raw
                        else:
                            created_at_formatted = str(created_at_raw)
                    except Exception:
                        created_at_formatted = str(created_at_raw)

                enriched_annotations.append({
                    "id": ann.get("id"),
                    "target_type": target_type,
                    "target_type_label": type_labels.get(target_type, target_type),
                    "target_code": target_code,
                    "target_name": target_name,
                    "category": ann.get("category", ""),
                    "category_label": category_labels.get(ann.get("category", ""), ann.get("category", "")),
                    "content": ann.get("content", ""),
                    "created_at": created_at_formatted,
                    "created_by": ann.get("created_by", "")
                })

            return enriched_annotations
        except Exception:
            return []

    def _query_annotations(self, object_types: List[str], filters: Optional[Dict[str, Any]],
                           parent_record_ids_by_type: Optional[Dict[str, set]] = None) -> List[Dict[str, Any]]:
        """查询备注信息（已废弃，请使用 _query_child_object）

        保留此方法用于向后兼容。
        """
        return self._query_annotations_impl(object_types, filters, parent_record_ids_by_type)

    def _get_parent_record(self, object_type: str, record_id: int) -> Dict[str, Any]:
        """获取父记录

        [perf-2026-07-02] 优先从 self._current_enrichment_cache 取, 命中直接返回,
        避免走 query_service.search 的 page_size=1 查询.
        之前 _build_hierarchy_path 在每条记录上走 5 层链,
        3230 BO × 5 层 = 16150 次 page_size=1 查询, 导出卡死 15+ 分钟.
        """
        if getattr(self, '_current_enrichment_cache', None) is not None:
            cached = self._current_enrichment_cache.get('parent_by_type_id', {}).get((object_type, record_id))
            if cached is not None:
                return cached
            # [diag-2026-07-02] 缓存未命中, 走 fallback
            if hasattr(self, '_parent_fallback_count'):
                self._parent_fallback_count += 1
                if self._parent_fallback_count <= 5:
                    logger.warning(f"[ParentFallback] #{self._parent_fallback_count} object_type={object_type} id={record_id} not in cache")
        try:
            search_request = SearchRequest(
                object_type=object_type,
                conditions=[QueryCondition(field="id", operator="eq", value=record_id)],
                page=1,
                page_size=1,
            )
            result = self.query_service.search(search_request)
            record = result.data[0] if result.data else {}
        except Exception:
            record = {}
        # [perf-2026-11-07] 回填缓存: 同一父级会被数千条子记录重复访问
        # (3228 BO × 5 层 + 5756 relationship), 预加载链未覆盖时每次都走
        # page_size=1 查询, 单次导出 35k+ 次 → 26s。回填后每个 (类型, id) 只查一次。
        cache = getattr(self, '_current_enrichment_cache', None)
        if cache is not None:
            cache.setdefault('parent_by_type_id', {})[(object_type, record_id)] = record
        return record
