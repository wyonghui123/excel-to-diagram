# -*- coding: utf-8 -*-
"""[MODULE] 导出表头 / 字段集解析 Mixin

[DESCRIPTION] P1-③ 第 3 批从 import_export_service.py 抽离，供 ImportExportService 继承。
包含字段集解析、默认排除、可编辑判定、父对象 FK 列与表头映射等 11 个方法。
"""
import logging
from typing import Any, Dict, List, Optional

from meta.core.models import MetaObject, registry
from meta.core.tenancy import is_tenant_scoped
from meta.core.tenant_sql_guard import apply_tenant_scope
from meta.services.import_export.constants import (
    PARENT_FK_COMMENT,
    READONLY_SYSTEM_COMMENT,
)

logger = logging.getLogger('meta.services.import_export_service')


class ExportHeadersMixin:
    """导出表头解析：字段集缩窄、默认排除、可编辑判定与父对象 FK 列。"""

    def _get_export_headers_with_editable(self, meta_obj: MetaObject, options: Optional[Dict[str, Any]], mode: str = 'update') -> tuple:
        """获取导出表头及可编辑列索引

        默认导出规则（参考 SAP Fiori "所见即所导" 原则）：
        1. 列表中可见的字段（ui.visible: true）默认可导出
        2. 显式设置 export_visible: true 的字段额外导出（不在列表中但需要导出）
        3. 显式设置 export_visible: false 的字段排除（在列表中但不导出）
        4. 默认排除系统字段：id, created_at, updated_at, created_by, updated_by
        5. 默认排除层级外键字段：version_id, product_id 等

        [NEW v1.2.3 2026-06-17] mode 参数:
        - mode='create' (默认 for 模板导出): 父对象编码列可填（批量新增/重新分类）
        - mode='update' (默认 for 主调用): 父对象编码列只读
        由调用方根据场景传入。

        返回：
        - headers: 表头列表
        - editable_columns: 可编辑列索引（普通可编辑字段）
        - readonly_columns: 只读列索引（ID、系统字段等）
        - parent_key_columns: 父对象业务键列索引（新增时需要填写）
        - create_required_columns: 新增必填列索引（business_key、parent_key等）
        """
        options = options or {}
        include_hierarchy_path = options.get("include_hierarchy_path", True)

        hierarchy_fields = self._get_hierarchy_field_names(meta_obj)

        default_exclude_fields = self._build_default_exclude_fields(meta_obj)

        headers = []
        header_comments = []
        header_to_field = {}
        editable_columns = []
        readonly_columns = []
        parent_key_columns = []
        # [NEW 2026-06-16 BMRD] FK 编码显示字段列 (parent_key_display)
        fk_display_code_columns = []
        create_required_columns = []
        enum_value_maps = {}
        bo_display_fields = {}
        col_idx = 0

        def should_export_field(f):
            return self._should_export_field(meta_obj, f)

        # [FieldSet 2026-11-20] 声明了 options.field_set 时先按清单缩窄，
        # 再走 should_export_field（权限/敏感性仍是最终关卡，field_set 只缩窄）。
        field_set = self._resolve_field_set(meta_obj, options)

        # 调试日志
        all_fields = list(meta_obj.fields)
        if field_set is not None:
            allowed = set(field_set.fields)
            all_fields = [f for f in all_fields if f.id in allowed]
        excluded_by_default = [f for f in all_fields if f.id in default_exclude_fields]
        excluded_by_storage = [f for f in all_fields if f.storage.value == "virtual" and not hasattr(f, 'ui')]
        passed_fields = [f for f in all_fields if should_export_field(f)]
        
        hierarchy_fields = self._get_hierarchy_field_names(meta_obj)
        
        logger.info(f"[Export] 对象类型: {meta_obj.id}, 总字段数: {len(all_fields)}")
        logger.info(f"[Export] hierarchy_fields: {hierarchy_fields}")
        logger.info(f"[Export] 因默认排除而过滤的字段: {[f.id for f in excluded_by_default]}")
        logger.info(f"[Export] 因virtual且无ui而过滤的字段: {[f.id for f in excluded_by_storage]}")
        logger.info(f"[Export] 通过 should_export_field 的字段: {[f.id for f in passed_fields]}")
        logger.info(f"[Export] 最终导出的字段 (排除hierarchy): {[f.name or f.id for f in passed_fields if (f.name or f.id) not in hierarchy_fields]}")
        
        # [REWRITE 2026-06-16 BMRD] sort key: business_key 排第一, 其余按 import_order 排序
        # 之前 storage.value != "virtual" 强制让 virtual 字段排到 physical 之后,
        # 导致 source_bo_code (import_order=3) 被排到 source_bo_id (no import_order) 之后,
        # 不符合"按用户规范排序"的需求.
        # 新策略: import_order 是用户/PM 指定的列顺序, 应优先于 storage 类型
        # [FIX v1.2.43 2026-06-21] 统计列(virtual+computed)分离出来, 排在父对象FK列之后
        # 之前统计列在 passed_fields 中(import_order=999), 排在父对象FK列之前, 顺序错误
        # [FIX v1.2.43b 2026-06-21] computed 是 MetaField 顶层属性, 不是 semantics 属性
        regular_fields = []
        stats_fields = []
        for f in passed_fields:
            storage_val = f.storage.value if hasattr(f.storage, 'value') else str(f.storage)
            is_stats = (storage_val == "virtual" and getattr(f, 'computed', False))
            if is_stats:
                stats_fields.append(f)
            else:
                regular_fields.append(f)
        export_fields = sorted(
            regular_fields,
            key=lambda f: (
                0 if meta_obj.is_business_key_field(f) else 1,
                f.semantics.import_order if f.semantics.import_order is not None else 999
            )
        )
        # 统计列按 import_order 排序（通常无 import_order, 保持原序）
        stats_fields = sorted(
            stats_fields,
            key=lambda f: f.semantics.import_order if f.semantics.import_order is not None else 999
        )

        # [FIX 2026-06-11] 优先用 list columns 的 title 作为 export header
        # 保持 list 视图与 export 列名一致
        list_title_map = {}
        if (meta_obj.ui_view_config and meta_obj.ui_view_config.list
                and meta_obj.ui_view_config.list.columns):
            for col in meta_obj.ui_view_config.list.columns:
                key = getattr(col, 'key', None)
                title = getattr(col, 'title', None)
                if key and title:
                    list_title_map[key] = title

        for f in export_fields:
            field_name = f.name or f.id
            if field_name not in hierarchy_fields:
                # 优先用 list title, 保持 list/excel 一致
                header_name = list_title_map.get(f.id, field_name)
                headers.append(header_name)
                header_to_field[header_name] = f.id
                
                if f.enum_values:
                    enum_map = {ev.get('value'): ev.get('label', ev.get('value')) for ev in f.enum_values}
                    enum_value_maps[f.id] = enum_map
                else:
                    vh_enum_map = self._get_enum_value_map_from_value_help(f)
                    if vh_enum_map:
                        enum_value_maps[f.id] = vh_enum_map

                vh = self._get_value_help(f)
                if vh:
                    vh_source = getattr(vh, 'source', None)
                    if vh_source and getattr(vh_source, 'type', None) == 'bo':
                        _vh_target_bo = getattr(vh_source, 'target_bo', '')
                        _vh_code_field = getattr(vh_source, 'code_field', 'code') or 'code'
                        _vh_display_field = getattr(vh_source, 'display_field', 'name') or 'name'
                        # [FIX 2026-09-04 组织导出] 自引用父级 FK (关联目标与当前对象同一张表,
                        # 如 org.parent_id → orgs) 在 Excel 数据列应显示上级记录的业务编码,
                        # 而不是 "显示名 (技术id)" (例: 上级组织列不得出现 "大业务应用架构 (253)")。
                        _export_as_code = False
                        if _vh_target_bo and _vh_code_field and _vh_code_field != _vh_display_field:
                            try:
                                from meta import get_meta_object as _gmo
                                _tmeta = _gmo(_vh_target_bo)
                                _export_as_code = bool(
                                    _tmeta and meta_obj.table_name
                                    and _tmeta.table_name == meta_obj.table_name
                                )
                            except Exception:
                                _export_as_code = False
                        bo_display_fields[f.id] = {
                            'target_bo': _vh_target_bo,
                            'display_field': _vh_display_field,
                            'value_field': getattr(vh_source, 'value_field', 'id') or 'id',
                            'code_field': _vh_code_field,
                            'export_as_code': _export_as_code,
                        }
                
                comment_parts = []
                if f.description:
                    comment_parts.append(f.description)

                # 只在有控制信息时添加标识
                has_control_info = False
                # [NEW v1.1 2026-06-11] KeyTemplate user_editable 差异化标识
                kt_user_editable = self._get_key_template_user_editable(meta_obj)
                is_auto_or_manual_code = (
                    meta_obj.is_business_key_field(f)
                    and kt_user_editable == 'auto_or_manual'
                )
                # [NEW 2026-06-14 BMRD] 关键修复: key_template 完整信息 (格式 + 示例)
                # 用于业务编码列头 comment, 用户已反馈 5 次以上
                kt_info = self._get_key_template_info(meta_obj)

                # [FIX 2026-06-24] 父对象/FK 编码字段统一 comment (只显示 PARENT_FK_COMMENT)
                # 范围: parent_key (含 polymorphic FK, 如 annotation.target_type) + parent_key_display
                # 业务规则: 父对象编码或者FK对象编码字段，创建必填，更新不可变更
                is_parent_fk_field = (
                    getattr(f.semantics, 'parent_key', False)
                    or getattr(f.semantics, 'parent_key_display', False)
                )

                if meta_obj.is_business_key_field(f):
                    if is_auto_or_manual_code:
                        # [FIX v1.2.43 2026-06-21] 恢复18号格式: 用分号连接, 参考列说明
                        bk_comment = "留空由系统自动生成；填写则使用填入值；（系统会校验是否重复）"
                    else:
                        # [FIX v1.2.43 2026-06-21] 恢复18号格式: 简洁明了
                        bk_comment = "每行唯一标识，用户必填"
                    # [NEW 2026-06-14 BMRD] 关键: 追加 key_template 格式 + 示例
                    # [FIX v1.2.43 2026-06-21] 恢复18号格式: "自动生成编码规则:" + 中文变量名
                    if kt_info.get('pattern'):
                        pattern_zh = self._localize_key_template_pattern(kt_info['pattern'])
                        bk_comment += f"\n自动生成编码规则: {pattern_zh}"
                    if kt_info.get('preview'):
                        bk_comment += f"\n示例: {kt_info['preview']}"
                    # [FIX 2026-06-16 BMRD] 跳过 f.description (避免与 bk_comment 内容重复)
                    # 之前 f.description = "业务对象编码" / "关系实例编码" 跟 "业务编码（必填）" 重复
                    # [FIX v1.2.43 2026-06-21] 恢复18号格式: 首行用字段描述(如"编码"/"关系编码"), 用\n连接
                    # 18号格式: "编码\n每行唯一标识，用户必填" 或 "编码\n留空由系统自动生成..."
                    if f.description:
                        comment_parts = [f.description, bk_comment]
                    else:
                        comment_parts = [bk_comment]
                    has_control_info = True
                    create_required_columns.append(col_idx)
                    # [FIX v1.2.43 2026-06-21] business_key 用\n连接(覆盖后续的；join)
                    header_comments.append("\n".join(comment_parts))
                    # 跳过后续的 "；".join(comment_parts) 逻辑
                    if self._is_field_editable(f):
                        editable_columns.append(col_idx)
                    else:
                        readonly_columns.append(col_idx)
                    # [NEW v1.1 2026-06-11] 记录 auto_or_manual code 列索引（用于差异化底色）
                    if is_auto_or_manual_code:
                        if not hasattr(self, '_auto_or_manual_code_columns'):
                            self._auto_or_manual_code_columns = {}
                        self._auto_or_manual_code_columns.setdefault(meta_obj.name, []).append(col_idx)
                    col_idx += 1
                    continue
                elif is_parent_fk_field:
                    # [FIX 2026-06-24] 父对象/FK 编码字段: comment 严格只显示 PARENT_FK_COMMENT
                    # 不附加字段描述 (避免 "源业务对象编码（与 source_code 一致，命名对称）")
                    # 不附加 【只读】 (避免与说明部分文案冲突)
                    # [FIX 2026-06-24 v2] 修复底色 bug: 必须把列加入正确的分类列表
                    #  - parent_key: true → parent_key_columns (浅绿色, _apply_classification_fill 给到 BUSINESS_KEY_FILL)
                    #  - parent_key_display: true → fk_display_code_columns (浅绿色, 同上)
                    # 之前版本把这些列加到 create_required_columns (浅黄) 或 readonly_columns (灰色),
                    # 导致源/目标业务对象编码列显示为黄色或灰色, 与说明部分的"浅绿色"颜色示例不符.
                    # [FIX 2026-06-24 v3] 区分 comment:
                    #  - parent_key (如 SM.sub_domain_code, BO.service_module_code): 创建必填, 更新不可变更 → PARENT_FK_COMMENT
                    #  - parent_key_display (如 SM.domain_code, BO.domain_code): 系统填充只读 → READONLY_SYSTEM_COMMENT
                    if getattr(f.semantics, 'parent_key', False):
                        parent_key_columns.append(col_idx)
                    if getattr(f.semantics, 'parent_key_display', False):
                        fk_display_code_columns.append(col_idx)
                    # [FIX 2026-06-24 v3] parent_key_display 优先 (更具体的分类), 都是 true 时归类为 readonly system
                    if getattr(f.semantics, 'parent_key_display', False) and not getattr(f.semantics, 'parent_key', False):
                        # 纯 parent_key_display 字段: 系统填充只读
                        comment_text = READONLY_SYSTEM_COMMENT
                    else:
                        # parent_key 字段 (用户必须选父对象) 或两者都有的情况: 创建必填
                        comment_text = PARENT_FK_COMMENT
                    comment_parts = [comment_text]
                    has_control_info = True
                    header_comments.append(comment_text)
                    # 父对象 FK 编码字段不附加其他描述，直接使用对应 comment
                    if self._is_field_editable(f):
                        editable_columns.append(col_idx)
                    else:
                        readonly_columns.append(col_idx)
                    if is_auto_or_manual_code:
                        if not hasattr(self, '_auto_or_manual_code_columns'):
                            self._auto_or_manual_code_columns = {}
                        self._auto_or_manual_code_columns.setdefault(meta_obj.name, []).append(col_idx)
                    col_idx += 1
                    continue
                elif f.required or getattr(f.semantics, 'mandatory', False):
                    comment_parts.append("【必填】")
                    has_control_info = True

                # [FIX v1.2.43 2026-06-21] 恢复18号行为: business_key 字段不标注【只读】
                # 18号 Excel 中业务编码列从未标注【只读】, 即使 immutable=true
                # 原因: business_key 是业务标识, 用户需要能看到并理解这是编码字段, 【只读】会造成困惑
                if not self._is_field_editable(f) and not meta_obj.is_business_key_field(f):
                    comment_parts.append("【只读】")
                    has_control_info = True

                # [NEW 2026-06-16 BMRD] FK 编码显示字段 (parent_key_display)
                # 例: relationship.source_bo_code / target_bo_code
                # 用途: 跟随 source_bo_id / target_bo_id 自动带出编码
                # 视觉: 浅绿色 (与父对象编码一致), 但语义是"自动带出, 无需填写"
                # [FIX 2026-06-24] 该分支已被上方的 is_parent_fk_field 优先捕获, 此处仅作防御
                # [FIX 2026-06-24 v3] 防御性 fallback: parent_key_display 用 READONLY_SYSTEM_COMMENT
                if getattr(f.semantics, 'parent_key_display', False):
                    fk_display_code_columns.append(col_idx)
                    if READONLY_SYSTEM_COMMENT not in "；".join(comment_parts):
                        comment_parts.append(READONLY_SYSTEM_COMMENT)
                    has_control_info = True

                # [NEW v1.1 2026-06-11] 记录 auto_or_manual code 列索引（用于差异化底色）
                if is_auto_or_manual_code:
                    if not hasattr(self, '_auto_or_manual_code_columns'):
                        self._auto_or_manual_code_columns = {}
                    self._auto_or_manual_code_columns.setdefault(meta_obj.name, []).append(col_idx)

                header_comments.append("；".join(comment_parts) if has_control_info else "")
                
                if self._is_field_editable(f):
                    editable_columns.append(col_idx)
                else:
                    readonly_columns.append(col_idx)
                col_idx += 1

        if include_hierarchy_path:
            headers.append("层级路径")
            header_to_field["层级路径"] = "层级路径"
            header_comments.append("对象的完整层级路径，如：领域/子领域/服务模块")
            readonly_columns.append(col_idx)
            col_idx += 1

        # [FIX 2026-06-08] 重构：使用 _build_parent_fk_columns SSOT 替代原本的 inline 循环
        # 行为保持完全一致：
        #   - 第一个非 context_field 父对象的编码列 → parent_key（可填写）
        #   - 其他编码列 + 所有名称列 → readonly
        # [NEW v1.2.3 2026-06-17] 传 mode 参数
        #   - mode='create' → 父对象编码列可填（用户重新分类场景）
        #   - mode='update' → 父对象编码列只读（向后兼容）
        parent_fk_columns = self._build_parent_fk_columns(meta_obj, mode=mode)
        for col_def in parent_fk_columns:
            header_name = col_def['header_name']
            headers.append(header_name)
            header_to_field[header_name] = header_name

            if col_def['kind'] == '编码':
                if col_def['classification'] == 'parent_key':
                    comment_msg = PARENT_FK_COMMENT
                    parent_key_columns.append(col_idx)
                else:
                    # [FIX 2026-06-24 v3] 非最近一级的父对象编码列: 系统填充只读
                    # 例如 BO.service_module_code (parent_key) 之外的上层父对象编码
                    comment_msg = READONLY_SYSTEM_COMMENT
                    readonly_columns.append(col_idx)
            else:  # 名称
                comment_msg = "父对象名称，只读"
                readonly_columns.append(col_idx)

            header_comments.append(comment_msg)
            col_idx += 1

        # [FIX v1.2.43 2026-06-21] 统计列排在最后（父对象FK列之后）
        # 18号 Excel 中统计列(关系数量/业务对象数量/服务模块数量)始终排在最后
        # 21号回滚后统计列排在父对象FK列之前, 顺序错误
        for f in stats_fields:
            field_name = f.name or f.id
            if field_name not in hierarchy_fields:
                header_name = list_title_map.get(f.id, field_name)
                headers.append(header_name)
                header_to_field[header_name] = f.id

                # 统计列 comment: 描述 + "（统计/计算字段，自动计算无需填写）"
                # [FIX v1.2.43 2026-06-21] 恢复18号格式: 不用【只读】, 用统计字段说明
                comment_parts = []
                if f.description:
                    comment_parts.append(f.description)
                comment_parts.append("（统计/计算字段，自动计算无需填写）")
                header_comments.append("\n".join(comment_parts))

                # 统计列始终只读
                readonly_columns.append(col_idx)
                col_idx += 1

        return headers, editable_columns, readonly_columns, parent_key_columns, create_required_columns, header_comments, header_to_field, enum_value_maps, bo_display_fields, fk_display_code_columns

    def _build_parent_fk_columns(self, meta_obj, mode: str = 'update'):
        """统一的 parent FK 列定义（SSOT）

        沿 meta_obj.parent_object 链向上追溯，生成 (编码, 名称) 列定义。

        [FR-009] 使用 _iter_parent_chain 替代 inline while 循环。
        [NEW v1.2.3 2026-06-17] 增加 mode 参数，区分 create/update 场景
        - mode='create': 模板可填父对象编码（适用于批量新增/重新分类）
        - mode='update'（默认）: 父对象编码只读（运行时保护 FK 引用/审计链）
        - parent_key_template_editable='always' 强制 parent_key 列可填（无视 mode）
        - parent_key_template_editable='create_only' 在 mode='create' 时可填
        - parent_key_template_editable='never' 始终只读

        返回 list[dict]，每个 dict 包含：
        - parent_obj: 父对象的 MetaObject
        - parent_fk_field_id: 例如 "product_id" / "domain_id"（用于从子数据取 parent_id）
        - kind: '编码' | '名称'
        - lookup_field: 'code' | 'name'（用于从父表取显示值）
        - header_name: 如 "产品线编码" / "产品线名称"
        - classification: 'parent_key'（最近一级可填写的 FK）| 'readonly'
        - is_first_parent: True 表示最近的父对象
        - readonly_always: 父对象的 FK 字段是否声明 readonly_always

        设计要点：
        - 第一个非 context_field 的父对象编码列标记为 'parent_key'（可填写），
          其他编码列 + 所有名称列标记为 'readonly'
        - 遇到 context_field 字段时停止向上追溯（上下文边界，之外通过导入界面选择）
        """
        columns = []
        is_first_parent = True

        for current_obj, parent_obj, parent_fk_field_id, is_context_boundary in \
                self._iter_parent_chain(meta_obj, stop_at_context_field=True):
            if is_context_boundary:
                break

            parent_key_field = current_obj.get_field(parent_fk_field_id)
            readonly_always = parent_key_field and getattr(
                parent_key_field.semantics, 'readonly_always', False
            )

            # [NEW v1.2.3 2026-06-17] 优先看 parent_key_template_editable
            # [FIX 2026-06-23] parent_key_template_editable 默认是 "" (空字符串), not None
            # 需要把空字符串也当作"未设置"，走 fallback 逻辑
            template_editable = parent_key_field and getattr(
                parent_key_field.semantics, 'parent_key_template_editable', ''
            )
            is_template_editable = False
            if template_editable == 'always':
                is_template_editable = True
            elif template_editable == 'create_only' and mode == 'create':
                is_template_editable = True
            elif template_editable == 'never':
                is_template_editable = False
            elif template_editable in ('', None):
                # [FIX 2026-06-23] 同时处理 "" 和 None 两种未设置情况
                # fallback: 旧的 readonly_always 逻辑（保持向后兼容）
                is_template_editable = (is_first_parent and parent_key_field and not readonly_always)

            # 编码列：可填写（parent_key）或只读（readonly）
            code_classification = 'parent_key' if is_template_editable else 'readonly'
            columns.append({
                'parent_obj': parent_obj,
                'parent_fk_field_id': parent_fk_field_id,
                'kind': '编码',
                'lookup_field': 'code',
                'header_name': "{0}编码".format(parent_obj.name),
                'classification': code_classification,
                'is_first_parent': is_first_parent,
                'readonly_always': readonly_always,
            })
            # 名称列：始终只读
            columns.append({
                'parent_obj': parent_obj,
                'parent_fk_field_id': parent_fk_field_id,
                'kind': '名称',
                'lookup_field': 'name',
                'header_name': "{0}名称".format(parent_obj.name),
                'classification': 'readonly',
                'is_first_parent': is_first_parent,
                'readonly_always': True,
            })

            is_first_parent = False

        return columns

    def _query_parent_fk_value_maps(self, data, parent_fk_columns):
        """根据 parent_fk_columns 预查询父对象编码/名称映射

        用法：先用 _build_parent_fk_columns(meta_obj) 获取列定义，
        然后用本方法批量预查询所有需要的父对象 code/name 映射。

        Args:
            data: 子对象数据列表
            parent_fk_columns: _build_parent_fk_columns 返回的列定义列表

        Returns:
            dict[列索引 -> dict[parent_id -> value]]
            例如：{0: {1: 'TEST15', 2: 'TEST14'}, 1: {1: '产品A', 2: '产品B'}}
            列索引 0 对应"产品线编码"，列索引 1 对应"产品线名称"
        """
        value_maps = {}
        for col_idx, col_def in enumerate(parent_fk_columns):
            parent_obj = col_def['parent_obj']
            parent_fk_field_id = col_def['parent_fk_field_id']
            lookup_field = col_def['lookup_field']

            # 收集所有出现的 parent ID
            parent_ids = list({
                r.get(parent_fk_field_id)
                for r in data
                if r.get(parent_fk_field_id) is not None
            })
            if not parent_ids:
                value_maps[col_idx] = {}
                continue

            try:
                placeholders = ','.join(['?'] * len(parent_ids))
                sql = "SELECT id, {0} FROM {1} WHERE id IN ({2})".format(
                    lookup_field, parent_obj.table_name, placeholders
                )
                sql_params = list(parent_ids)
                if is_tenant_scoped(parent_obj.table_name):
                    sql, sql_params = apply_tenant_scope(
                        sql, sql_params, parent_obj.table_name,
                        data_source=self.data_source)
                cursor = self.data_source.execute(sql, tuple(sql_params))
                value_maps[col_idx] = {row[0]: row[1] for row in cursor.fetchall()}
            except Exception as e:
                logger.warning(
                    f"[Export] 查询父对象 {parent_obj.id}.{lookup_field} 失败: {e}"
                )
                value_maps[col_idx] = {}

        return value_maps

    def _get_export_headers(self, meta_obj: MetaObject, options: Optional[Dict[str, Any]]) -> List[str]:
        """获取导出表头"""
        options = options or {}
        include_hierarchy_path = options.get("include_hierarchy_path", True)
        include_readonly = options.get("include_readonly", True)

        hierarchy_fields = self._get_hierarchy_field_names(meta_obj)

        headers = []

        export_fields = sorted(
            [f for f in meta_obj.fields if f.semantics.export_visible and f.storage.value != "virtual"],
            key=lambda f: f.semantics.import_order
        )

        for f in export_fields:
            field_name = f.name or f.id
            if field_name not in hierarchy_fields:
                if include_readonly and not self._is_field_editable(f):
                    headers.append("{0}(只读)".format(field_name))
                else:
                    headers.append(field_name)

        if include_hierarchy_path:
            headers.append("层级路径")

        # [FR-009] 使用 _iter_parent_chain 替代 inline while 循环
        for current_obj, parent_obj, parent_fk_field_id, _ in \
                self._iter_parent_chain(meta_obj, stop_at_context_field=False):
            headers.append("{0}编码".format(parent_obj.name))
            headers.append("{0}名称".format(parent_obj.name))

        return headers

    def _is_field_editable(self, field, mode: str = 'edit') -> bool:
        """判断字段是否可编辑（用于导入导出）

        参考 SAP CDS View 字段控制逻辑：
        1. 系统字段：始终只读
        2. readonly_always 字段：始终只读（新建+编辑）
        3. 计算字段（computation.formula 或 semantics.computed）：始终只读
        4. virtual 字段（无 computation）：如果是搜索帮助则可编辑，否则只读
        5. immutable 字段：编辑时只读
        6. parent_key 字段：可编辑（SAP One Model 允许移动层级）
        7. ui.editable=false：始终只读
        8. [NEW v1.2.3 2026-06-17] parent_key + parent_key_template_editable 优先级最高
           - 区分"运行时不可改"(readonly_always) 与 "Excel 模板是否可填"(parent_key_template_editable)
           - 用户场景：service_module_id 是 parent_key + readonly_always，但批量重新分类需可填
        """
        readonly_field_ids = {'id', 'created_at', 'updated_at', 'created_by', 'updated_by'}

        if field.id in readonly_field_ids:
            return False

        # 计算字段（computation.formula）始终只读
        if hasattr(field, 'computation') and getattr(field.computation, 'formula', None):
            return False

        # 计算字段（semantics.computed）始终只读
        if getattr(field.semantics, 'computed', False):
            return False

        is_parent_key = getattr(field.semantics, 'parent_key', False)

        # [NEW v1.2.3 2026-06-17] parent_key_template_editable 优先级最高
        # 明确声明"Excel 模板可填"，与 readonly_always 完全解耦
        # [FIX 2026-06-23] 默认是 "" 而非 None, 需要兼容
        if is_parent_key:
            template_editable = getattr(field.semantics, 'parent_key_template_editable', '')
            if template_editable == 'always':
                return True
            if template_editable == 'create_only' and mode == 'create':
                return True
            if template_editable == 'never':
                return False
            # [FIX 2026-06-23] 未显式声明 ("" 或 None), fallback 到 readonly_always 判断
            if getattr(field.semantics, 'readonly_always', False):
                return False
            # parent_key 字段默认可编辑（SAP One Model 允许移动层级）
            if mode == 'create':
                return True
            # edit 模式: 再看 immutable
            if getattr(field.semantics, 'immutable', False):
                return False
            return True

        # readonly_always 始终只读（非 parent_key 字段）
        if getattr(field.semantics, 'readonly_always', False):
            return False

        # virtual 字段：如果是计算字段则只读，如果是外键/搜索帮助则可编辑
        if field.storage.value == 'virtual' or getattr(field.semantics, 'virtual', False):
            # 有 ui.relation 的 virtual 字段是外键/搜索帮助，可编辑
            if hasattr(field, 'ui') and hasattr(field.ui, 'relation') and field.ui.relation:
                pass  # 可编辑
            else:
                return False  # 计算字段，只读

        if mode == 'edit':
            if getattr(field.semantics, 'immutable', False):
                return False

        if hasattr(field, 'ui') and hasattr(field.ui, 'editable') and field.ui.editable is False:
            return False

        if hasattr(field.semantics, 'import_editable') and field.semantics.import_editable is False:
            return False

        return True

    def _build_default_exclude_fields(self, meta_obj: MetaObject) -> set:
        """从 hierarchy 配置自动推导默认排除字段

        替代硬编码的 default_exclude_fields 集合。
        系统字段 + 层级 FK/名称字段 + association 虚拟字段均从配置推导。

        [FIX v1.2.43c 2026-06-22] 备注信息 sheet 特殊豁免: 保留 ID 字段
        18号 Excel 备注信息 col 2 是"ID"列, 业务上需要通过 ID 定位备注
        """
        from meta.services.config_driven_hierarchy_filter import HierarchyConfigLoader

        exclude = {
            'id', 'created_at', 'updated_at', 'created_by', 'updated_by',
            'version_id', 'product_id', 'version_name', 'product_name',
            'product_line', 'product_line_id', 'version_code',
            '版本编码', '版本名称', '产品线编码', '产品线名称',
            'ID'
        }

        # [FIX v1.2.43c 2026-06-22] 备注信息 sheet 特殊豁免: 允许 ID 字段导出
        if meta_obj.id == 'annotation':
            exclude.discard('id')
            exclude.discard('ID')

        levels = HierarchyConfigLoader.get_levels()
        for level in levels:
            obj = level.get('object')
            kind = level.get('kind', 'entity')
            display_name = level.get('display_name', '')

            if kind == 'entity':
                exclude.add(obj + '_id')
                exclude.add(obj + '_name')
                exclude.add(display_name)
                exclude.add(display_name + '编码')
                exclude.add(display_name + '名称')

        level_config = HierarchyConfigLoader.get_level_by_object(meta_obj.id)
        if level_config.get('kind') == 'association':
            filter_config = HierarchyConfigLoader.get_association_filter_config(meta_obj.id)
            if filter_config:
                for fl in filter_config.get('hierarchy_filter_levels', []):
                    src_col = fl.get('source_column', '')
                    tgt_col = fl.get('target_column', '')
                    if not fl.get('direct_filter'):
                        exclude.add(src_col)
                        exclude.add(tgt_col)

            for f in meta_obj.fields:
                if f.storage.value == 'virtual' and not getattr(f.semantics, 'export_visible', False):
                    exclude.add(f.id)
                    if f.name:
                        exclude.add(f.name)

        return exclude

    def _object_has_field(self, object_type: str, field_id: str) -> bool:
        """检查对象类型是否有指定字段"""
        obj = registry.get(object_type)
        if not obj:
            return False
        return any(f.id == field_id for f in obj.fields)

    def _should_export_field(self, meta_obj: MetaObject, field) -> bool:
        """判断字段是否应导出（统一规则）

        导出规则：
        1. 在默认排除列表中 → 不导出
        2. 敏感字段（sensitivity: restricted/confidential） → 不导出
        3. virtual 且无 ui → 不导出
        4. ui.hidden_in_list: true → 不导出（与列表显示保持一致）
        5. ui.hidden_in_form: true → 不导出（表单中隐藏，导出也应隐藏）
        6. 显式 export_visible: false → 不导出
        7. 显式 export_visible: true → 导出
        8. ui.visible: true → 导出
        9. 以上都不满足 → 导出（默认导出）

        [FIX BUG-V023 2026-06-27] 删除 business_key 早返回 (line 4706-4709):
        原代码让 product_code (virtual, export_visible=False, business_key=True) 提前返回 True
        导致 product_code 出现在子对象 sheet 中, 破坏列顺序并造成冗余 (product_code 已在 parent_fk 列提供)
        还原 10:24 之前行为: virtual 且无 export_visible=True 的字段被排除
        round-trip 改用 _write_child_sheet 的 is_business_key 早返回 (更精确控制)

        [FIX BUG-V024 2026-06-27] counting 列 (computed=True, storage=virtual) 保留导出但排最后:
        保持 child_count 等统计字段导出, 但排序时使用 storage 优先级确保放最后
        """
        default_exclude_fields = self._build_default_exclude_fields(meta_obj)

        if field.id in default_exclude_fields:
            return False

        sensitivity = getattr(field.semantics, 'sensitivity', None)
        if sensitivity in ('restricted', 'confidential'):
            return False

        # [PII 2026-12-14] L3/L4 字段不走通用导出：通用导出没有审批、水印与一次性下载，
        # 直接导出会绕过「PII 默认掩码」。授权导出请走 /api/v2/person/pii/export
        # （L3 审批 + 水印 + 一次性 token；L4 该通道亦禁止）。
        pii = getattr(getattr(field, 'semantics', None), 'pii', None)
        if isinstance(pii, dict) and pii:
            level = str(pii.get('level') or '').upper()
            if level in ('L3', 'L4') or pii.get('mask'):
                return False

        # [REMOVED BUG-V023 2026-06-27] business_key 早返回已删除 (理由见 docstring)
        # if getattr(field.semantics, 'business_key', False):
        #     return True

        if field.storage.value == "virtual" and not hasattr(field, 'ui'):
            return False

        if hasattr(field, 'ui'):
            # 检查 ui.hidden_in_list - 与列表显示保持一致
            if hasattr(field.ui, 'hidden_in_list') and field.ui.hidden_in_list:
                return False
            # 检查 ui.hidden_in_form - 表单中隐藏，导出也应隐藏
            if hasattr(field.ui, 'hidden_in_form') and field.ui.hidden_in_form:
                return False
            # 检查 ui.visible - 显式设置为不可见
            if hasattr(field.ui, 'visible') and field.ui.visible is False:
                return False

        if hasattr(field.semantics, 'export_visible'):
            if field.semantics.export_visible is False:
                return False
            if field.semantics.export_visible is True:
                return True

        # [FIX 2026-06-11] ui.export_visible 作为 fallback（activity_label 等字段在此声明）
        if hasattr(field, 'ui') and hasattr(field.ui, 'export_visible'):
            if field.ui.export_visible is False:
                return False
            if field.ui.export_visible is True:
                return True

        if hasattr(field, 'ui') and hasattr(field.ui, 'visible'):
            return field.ui.visible is True

        return True

    def _get_hierarchy_field_names(self, meta_obj: MetaObject) -> set:
        """获取与层级关联的字段名集合（排除这些字段避免重复）

        只排除父对象的业务键字段，因为它们已通过层级编码/名称列显示。
        当前对象自己的业务键字段（如编码）应该保留。
        """
        hierarchy_fields = set()

        # [SSOT 2026-06-08] 使用 _iter_parent_chain helper
        for _current_obj, parent_obj, _parent_fk_field_id, _is_context_boundary in self._iter_parent_chain(meta_obj):
            hierarchy_fields.add("{0}_id".format(parent_obj.id))
            hierarchy_fields.add("{0}_name".format(parent_obj.id))
            hierarchy_fields.add("{0}ID".format(parent_obj.name))
            hierarchy_fields.add("{0}名".format(parent_obj.name))
            hierarchy_fields.add("{0}编码".format(parent_obj.name))
            hierarchy_fields.add("{0}名称".format(parent_obj.name))
            hierarchy_fields.add("{0}_id".format(parent_obj.name.lower()))
            hierarchy_fields.add("{0}_name".format(parent_obj.name.lower()))
            hierarchy_fields.add(parent_obj.name)

        return hierarchy_fields

    def _get_parent_key_headers(self, meta_obj: MetaObject, headers: List[str]) -> Dict[str, Dict[str, str]]:
        """获取父对象业务键表头映射
        
        返回格式：{ "父对象编码": { "parent_type": "parent_object_id", "id_field": "parent_id" } }
        例如：{ "服务模块编码": { "parent_type": "service_module", "id_field": "service_module_id" } }
        """
        result = {}
        
        if not meta_obj.parent_object:
            return result
        
        parent_obj = registry.get(meta_obj.parent_object)
        if not parent_obj:
            return result
        
        parent_code_header = "{0}编码".format(parent_obj.name)
        if parent_code_header in headers:
            result[parent_code_header] = {
                "parent_type": meta_obj.parent_object,
                "id_field": "{0}_id".format(meta_obj.parent_object)
            }
        
        return result

    def _header_to_field_id(self, meta_obj: MetaObject, header: str) -> str:
        """将表头转换为字段ID"""
        for f in meta_obj.fields:
            if f.name == header or f.id == header:
                return f.id
        return header
