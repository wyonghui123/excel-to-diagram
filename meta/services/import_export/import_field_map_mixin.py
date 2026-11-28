# -*- coding: utf-8 -*-
"""[MODULE] 导入表头映射 Mixin

[DESCRIPTION] P1-③ 第 17 批从 import_export_service.py 抽离，供 ImportExportService 继承。
承载 _auto_map_fields：把 Excel 表头按 field id / 中文名 / alias / list view title / 归一化 id
多层规则映射到字段 id，并处理纯展示虚拟字段→stored code 字段的重定向。
"""
import logging
from typing import Any, Dict, List, Optional

from meta.core.models import MetaObject

logger = logging.getLogger('meta.services.import_export_service')


class ImportFieldMapMixin:
    """导入表头→字段映射。"""

    def _auto_map_fields(self, meta_object: MetaObject, headers: List[str]) -> Dict[str, str]:
        field_map = {}
        field_by_id = {f.id: f for f in meta_object.fields}
        # [FIX 2026-06-16 BMRD] field_by_name 改为 list[(name, field)] 以避免
        # 多个字段共享同一中文名时 dict 互相覆盖 (例如 annotation 的
        # category 和 category_label 都叫 "备注分类", 之前 dict 写法会
        # 随机保留最后一个, 导致 "备注分类" 列被映射到 virtual 的
        # category_label 而非 stored 的 category, 数据丢失).
        field_by_name_list = []
        for f in meta_object.fields:
            field_by_name_list.append((f.name, f))
        field_by_alias = {}

        def _is_pure_display_virtual(f) -> bool:
            """判断是否为"纯展示虚拟字段" (类似 *_bo_name / *_bo_code)
            特征: storage=virtual, 有 redundancy.type=virtual
            """
            if not (f.storage and f.storage.value == 'virtual') and not getattr(f.semantics, 'virtual', False):
                return False
            redundancy = getattr(f.semantics, 'redundancy', None)
            if not redundancy:
                return False
            # [FIX 2026-06-16 BMRD] redundancy 是 dict, 必须用 .get() 而非 getattr()
            # getattr(dict, 'type', None) 返回 None (dict 没有 .type 属性)
            rtype = redundancy.get('type') if isinstance(redundancy, dict) else getattr(redundancy, 'type', None)
            if rtype != 'virtual':
                return False
            return True

        # [FIX 2026-06-16 BMRD] 预计算"resolve_from_field 源字段"集合
        # 这些字段存储的是用于解析 FK 的编码值, 导入时优先选它们
        # 场景: '源业务对象编码' 匹配到 virtual 的 source_bo_code (display)
        #       但应映射到 stored 的 source_code (FK 解析源)
        resolve_from_sources: set = set()
        # virtual_field_id -> related_stored_code_field_id 映射
        # 用途: 当按 name 匹配到 virtual display 字段时, 自动改用 stored code 字段
        # 例: source_bo_code (virtual display) -> source_code (stored resolve_from source)
        virtual_display_to_stored_code: Dict[str, str] = {}
        for f in meta_object.fields:
            resolve_from = getattr(f.semantics, 'resolve_from_field', None)
            if resolve_from:
                resolve_from_sources.add(resolve_from)
                # f 是 FK 字段 (如 source_bo_id), resolve_from 是其解析源 (如 source_code)
                # 找到所有跟 f 同 source_field 的 virtual display 字段
                fk_id = f.id
                stored_code_id = resolve_from
                for vf in meta_object.fields:
                    if vf.id == stored_code_id or vf.id == fk_id:
                        continue
                    if _is_pure_display_virtual(vf):
                        vf_redundancy = getattr(vf.semantics, 'redundancy', None)
                        # [FIX 2026-06-16 BMRD] vf_redundancy 是 dict, 用 .get() 而非 getattr()
                        vf_source_field = vf_redundancy.get('source_field') if isinstance(vf_redundancy, dict) else (getattr(vf_redundancy, 'source_field', None) if vf_redundancy else None)
                        # [FIX 2026-06-16 BMRD] 只映射 derived_from 以 .code 结尾的虚拟字段
                        # 避免把 source_sub_domain_id (derived_from=sub_domain.name)
                        # 也映射到 source_code (只有 source_bo_code derived_from=business_object.code 才应映射)
                        vf_derived_from = vf_redundancy.get('derived_from', '') if isinstance(vf_redundancy, dict) else ''
                        is_code_display = isinstance(vf_derived_from, str) and vf_derived_from.endswith('.code')
                        if vf_source_field == fk_id and is_code_display:
                            virtual_display_to_stored_code[vf.id] = stored_code_id

        for f in meta_object.fields:
            if f.semantics and f.semantics.aliases:
                for alias in f.semantics.aliases:
                    field_by_alias[alias] = f

        def _is_stored_code_field(f) -> bool:
            """判断是否为"stored code field" (类似 source_code)
            特征: 不是 virtual, 且被某个 FK 字段用作 resolve_from_field 源
            """
            if _is_pure_display_virtual(f):
                return False
            return f.id in resolve_from_sources

        def _pick_best_field(candidates, header: str = ''):
            """从同名字段中选最优先的:
            1. resolve_from_field 源字段 (stored, 用于 FK 解析) > 最高优先
            2. stored 字段 (非 virtual)
            3. import_visible=True
            4. field.id 字典序在前
            """
            if not candidates:
                return None
            def _score(f):
                is_virtual = (
                    (f.storage and f.storage.value == 'virtual')
                    or getattr(f.semantics, 'virtual', False)
                )
                import_visible = getattr(f.semantics, 'import_visible', True)
                is_resolve_source = f.id in resolve_from_sources
                # 数字越小越优先
                # resolve_from_source 字段给 -1 (最高优先)
                # stored + import_visible 给 0,0
                # stored + not import_visible 给 0,1
                # virtual + import_visible 给 1,0
                # virtual + not import_visible 给 1,1
                resolve_score = -1 if is_resolve_source else 0
                return (resolve_score, 1 if is_virtual else 0, 1 if not import_visible else 0, f.id)
            return sorted(candidates, key=_score)[0]

        # [FIX 2026-11-28] 原注解为 'Field | None'，Field 从未定义（ruff F821），
        # 运行时字符串注解不参与求值故一直未暴露；改为 Optional[Any] 保持语义不变。
        def _resolve_pure_display_to_stored(picked_field) -> 'Optional[Any]':
            """如果 picked_field 是"纯展示虚拟字段", 找其相关的 stored code 字段
            例: source_bo_code (virtual display) -> source_code (stored resolve_from)
            """
            if picked_field.id in virtual_display_to_stored_code:
                stored_id = virtual_display_to_stored_code[picked_field.id]
                stored_field = field_by_id.get(stored_id)
                if stored_field:
                    return stored_field
            return None

        # [FIX 2026-06-17] 构建 list view title -> field_id 映射
        # 导出时优先用 list view 的 title 作为列标题 (L1505),
        # 导入时也必须能按 list title 反向映射到 field_id
        # 例: relation_direction 的 name="关系方向", 但 list title="方向"
        #     导出列标题是"方向", 导入时按 name 匹配不到, 需要按 list title 匹配
        list_title_to_field_id: Dict[str, str] = {}
        if (meta_object.ui_view_config and meta_object.ui_view_config.list
                and meta_object.ui_view_config.list.columns):
            for col in meta_object.ui_view_config.list.columns:
                col_key = getattr(col, 'key', None)
                col_title = getattr(col, 'title', None)
                if col_key and col_title:
                    list_title_to_field_id[col_title] = col_key

        for header in headers:
            if not header:
                continue

            if header in field_by_id:
                # [FIX 2026-06-16 BMRD] header 也是 field id 时, 检查是否纯展示虚拟字段
                # 例: header='source_bo_code' (virtual display) -> 改用 source_code
                picked = field_by_id[header]
                stored_alt = _resolve_pure_display_to_stored(picked)
                if stored_alt:
                    field_map[header] = stored_alt.id
                else:
                    field_map[header] = header
                continue

            # 按 name 查找所有候选
            name_candidates = [f for (n, f) in field_by_name_list if n == header]
            if name_candidates:
                best = _pick_best_field(name_candidates, header)
                if best:
                    # [FIX 2026-06-16 BMRD] 纯展示虚拟字段 → 改用 stored code 字段
                    # 例: '源业务对象编码' -> source_bo_code (virtual) -> source_code (stored)
                    stored_alt = _resolve_pure_display_to_stored(best)
                    if stored_alt:
                        field_map[header] = stored_alt.id
                    else:
                        field_map[header] = best.id
                    continue

            if header in field_by_alias:
                field_map[header] = field_by_alias[header].id
                continue

            # [FIX 2026-06-17] 按 list view title 查找
            # 导出用 list title 作列标题, 导入必须能反向映射
            if header in list_title_to_field_id:
                field_id = list_title_to_field_id[header]
                field = field_by_id.get(field_id)
                if field:
                    stored_alt = _resolve_pure_display_to_stored(field)
                    if stored_alt:
                        field_map[header] = stored_alt.id
                    else:
                        field_map[header] = field_id
                    continue

            header_lower = header.lower().replace(" ", "_").replace("-", "_")
            for f in meta_object.fields:
                fid_lower = f.id.lower().replace(" ", "_").replace("-", "_")
                if header_lower == fid_lower:
                    field_map[header] = f.id
                    break
                fname_lower = (f.name or "").lower().replace(" ", "_").replace("-", "_")
                if header_lower == fname_lower:
                    field_map[header] = f.id
                    break

        return field_map
