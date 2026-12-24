# -*- coding: utf-8 -*-
"""[MODULE] 导入记录准备 Mixin

[DESCRIPTION] P1-③ 第 10 批从 import_export_service.py 抽离，供 ImportExportService 继承。
包含 key_template 读取/本地化/自动生成 code、导入记录字段过滤、业务键判定等 6 个方法。
"""
import logging
from typing import Any, Dict, Optional

from meta.core.models import registry

logger = logging.getLogger('meta.services.import_export_service')


class ImportRecordPrepMixin:
    """导入记录预处理（键模板 + 字段过滤）。"""

    def _get_key_template_user_editable(self, meta_obj) -> str:
        """[NEW v1.1 2026-06-11] 获取对象的 key_template user_editable 模式

        返回 'auto_only' / 'auto_or_manual' / 'manual_only'，未配置时返回空字符串。
        参数兼容 MetaObject / dict / str（object_type）。
        """
        if meta_obj is None:
            return ''
        if isinstance(meta_obj, str):
            try:
                meta_obj = registry.get(meta_obj)
                if meta_obj is None:
                    return ''
            except Exception:
                return ''
        if isinstance(meta_obj, dict):
            kt = meta_obj.get('key_template', {}) or {}
        else:
            kt = getattr(meta_obj, 'key_template', None) or {}
        if isinstance(kt, dict):
            return kt.get('user_editable', '')
        return ''

    def _get_key_template_info(self, meta_obj) -> dict:
        """[NEW 2026-06-14 BMRD] 获取对象的完整 key_template 信息, 用于表头 comment

        返回 dict 包含:
        - enabled: 是否启用 key_template
        - user_editable: 'auto_only' / 'auto_or_manual' / 'manual_only'
        - pattern: 编码格式模板 (如 '{source_code}-{target_code}-{SEQ:2}')
        - preview: 示例 (如 'PUM01')
        未配置时返回空 dict.

        [REWRITE 2026-06-16 BMRD] 5次反馈未生效的根因是: 此函数在 stash 恢复时丢失,
        重新实现并明确绑定到字段 comment.
        """
        if meta_obj is None:
            return {}
        if isinstance(meta_obj, str):
            try:
                meta_obj = registry.get(meta_obj)
                if meta_obj is None:
                    return {}
            except Exception:
                return {}
        if isinstance(meta_obj, dict):
            kt = meta_obj.get('key_template', {}) or {}
        else:
            kt = getattr(meta_obj, 'key_template', None) or {}
        if isinstance(kt, dict):
            return {
                'enabled': kt.get('enabled', False),
                'user_editable': kt.get('user_editable', ''),
                'auto_suggest': kt.get('auto_suggest', False),
                'pattern': kt.get('pattern', ''),
                'preview': kt.get('preview', ''),
            }
        return {}

    def _localize_key_template_pattern(self, pattern: str) -> str:
        """[NEW v1.2.43 2026-06-21] 将 key_template pattern 中的英文变量名转为中文

        用于列头 comment 展示，让业务用户能直接看懂编码规则。
        例: '{service_module_code}{SEQ:2}' → '{服务模块编码}{2位自增序号}'
            '{source_code}-{target_code}-{SEQ:2}' → '{源业务对象编码}-{目标业务对象编码}-{2位自增序号}'
        """
        if not pattern:
            return pattern
        import re
        # 英文变量名 → 中文映射
        var_map = {
            'service_module_code': '服务模块编码',
            'source_code': '源业务对象编码',
            'target_code': '目标业务对象编码',
            'sub_domain_code': '子领域编码',
            'domain_code': '领域编码',
            'product_code': '产品编码',
            'version_code': '版本编码',
        }
        def replace_var(match):
            var = match.group(1)
            # SEQ:N → {N位自增序号}
            if var.upper().startswith('SEQ'):
                parts = var.split(':')
                if len(parts) > 1 and parts[1].isdigit():
                    return f'{{{parts[1]}位自增序号}}'
                return '{自增序号}'
            return '{' + var_map.get(var, var) + '}'
        return re.sub(r'\{([^}]+)\}', replace_var, pattern)

    def _auto_generate_code_from_key_template(self, object_type: str, record: Dict[str, Any]) -> Optional[str]:
        """[NEW 2026-06-17] 使用 key_template 自动生成 code

        action_executor._do_create 不走 bo_framework 拦截器链，
        KeyTemplateInterceptor 不会执行，需要在导入时手动生成。

        Args:
            object_type: 对象类型
            record: 记录数据

        Returns:
            生成的 code，如果无法生成则返回 None
        """
        try:
            meta_obj = registry.get(object_type)
            if not meta_obj:
                return None

            kt = getattr(meta_obj, 'key_template', None) or {}
            if not isinstance(kt, dict) or not kt.get('enabled') or not kt.get('auto_suggest'):
                return None

            from meta.core.key_template_engine import KeyTemplateEngine, KeyTemplateConfig
            config = KeyTemplateConfig.from_dict(object_type, kt)
            if not config.enabled or not config.auto_suggest:
                return None

            engine = KeyTemplateEngine(self.data_source)

            # 准备 field_values（从 record 中提取）
            field_values = dict(record)
            logger.info(f"[KeyTemplate] Auto-generate code for {object_type}, field_values keys={list(field_values.keys())}, service_module_code={field_values.get('service_module_code')}, source_code={field_values.get('source_code')}")

            # 解析 pattern 中的父字段引用
            import re
            field_refs = re.findall(r'\{([a-zA-Z_][a-zA-Z0-9_]*)\}', config.pattern)
            for ref in field_refs:
                if ref.upper().startswith('SEQ'):
                    continue
                if ref not in field_values or not field_values[ref]:
                    # 尝试从 FK 解析获取
                    # 例如 source_code → source_bo_id → business_object.code
                    resolve_to = None
                    for field in meta_obj.fields:
                        if field.id == ref:
                            resolve_to = getattr(field.semantics, 'resolve_to_object', None)
                            break
                    if resolve_to:
                        # 从 resolve_from_field 获取值
                        for field in meta_obj.fields:
                            rff = getattr(field.semantics, 'resolve_from_field', None)
                            if rff == ref:
                                resolve_from_val = record.get(field.id)
                                if resolve_from_val:
                                    # 查询目标对象获取 code
                                    target_obj = registry.get(resolve_to)
                                    if target_obj:
                                        target_record = self.data_source.find_by_business_key(
                                            target_obj.table_name, resolve_from_val
                                        )
                                        if target_record:
                                            field_values[ref] = target_record.get('code') or target_record.get(ref)

            # 解析物理表名
            physical_table = meta_obj.table_name
            tokens = engine._parser.parse(config.pattern)
            prefix_filter = engine._parser.resolve_prefix(tokens, field_values)

            code = engine.generate_code(
                config, field_values, object_type,
                table_name=physical_table,
                prefix_filter=prefix_filter
            )
            return code
        except Exception as e:
            logger.warning(f"[Import] Key template auto-generate failed for {object_type}: {e}")
            return None

    def _filter_import_record(self, record: Dict[str, Any], meta_obj, operation_mode: str = 'update') -> Dict[str, Any]:
        """过滤导入记录，只保留可导入的字段
        
        导入规则（参考 _is_field_editable）：
        1. 系统字段（id, created_at 等）：新增时忽略，编辑时保留
        2. readonly_always 字段：始终忽略
        3. virtual 字段：始终忽略（除非有 ui.relation 作为搜索帮助字段，且操作是新增）
        4. immutable 字段：编辑模式下忽略（业务键不可修改）
        5. ui.editable=false：始终忽略
        """
        filtered = {}
        system_fields = {'id', 'created_at', 'updated_at', 'created_by', 'updated_by'}
        
        is_create = operation_mode in ["新增", "插入", "create", "insert", "Create", "Insert"]
        is_update = operation_mode in ["更新", "update", "Update"]
        # 删除和更新都需要保留业务键来定位记录
        is_need_bk = operation_mode in ["更新", "update", "Update", "删除", "delete", "Delete"]
        
        # [FIX v1.2.18j 2026-06-20] 预计算 FK 解析来源字段集合
        # 这些字段（如 relationship.source_code / target_code）即使 ui.editable=false
        # 也必须在过滤后保留，否则 FK resolve 拿不到值，导致 source_bo_id 无法解析。
        resolve_from_sources: set = set()
        for f in meta_obj.fields:
            rf = getattr(f.semantics, 'resolve_from_field', None)
            if rf:
                resolve_from_sources.add(rf)

        for field_id, value in record.items():
            if field_id in system_fields:
                if is_create:
                    continue  # 新增时忽略 id 等系统字段
                else:
                    filtered[field_id] = value  # 编辑时保留 id 等系统字段
                    continue

            field = meta_obj.get_field(field_id)
            if not field:
                continue

            # 业务键字段始终保留（用于定位记录）
            is_bk = meta_obj.is_business_key_field(field)
            # FK 解析来源字段同样必须保留（即使 ui.editable=false / virtual）
            is_resolve_source = field_id in resolve_from_sources
            is_parent_key = getattr(field.semantics, 'parent_key', False)

            # readonly_always 字段忽略（业务键 / FK 解析来源字段除外）
            if getattr(field.semantics, 'readonly_always', False) and not is_bk and not is_resolve_source:
                continue

            # ui.editable=false 字段忽略（业务键 / FK 解析来源字段除外）
            if hasattr(field, 'ui') and hasattr(field.ui, 'editable') and field.ui.editable is False and not is_bk and not is_resolve_source:
                continue

            # import_editable=false 字段忽略（业务键 / FK 解析来源字段除外）
            if hasattr(field.semantics, 'import_editable') and field.semantics.import_editable is False and not is_bk and not is_resolve_source:
                continue

            # virtual 字段的处理
            is_virtual = field.storage.value == 'virtual' or getattr(field.semantics, 'virtual', False)
            has_relation = hasattr(field, 'ui') and hasattr(field.ui, 'relation') and field.ui.relation

            if is_virtual:
                if (has_relation or is_parent_key) and is_create:
                    filtered[field_id] = value
                elif is_parent_key and is_need_bk:
                    filtered[field_id] = value
                elif is_resolve_source and value is not None:
                    # resolve_from_field 的虚拟字段:保留到 FK 解析后由后续步骤清掉
                    filtered[field_id] = value
                else:
                    continue

            # immutable 字段在编辑/更新/删除时忽略（业务键不可修改）
            # 但 business_key 字段必须保留，用于查找记录
            # [SYMBOL] 关键修复：parent_key 字段也必须保留，用于建立父子关系
            # [FIX v2.1.10 2026-06-24] resolve_from_field 源字段（如 source_code/target_code）
            #   是 immutable 的 stored 字段，但被 FK 解析依赖，必须保留才能解析 source_bo_id/target_bo_id
            #   之前的修复 (v1.2.18j) 只在 virtual 字段处理时考虑 resolve_from_source
            #   这里对 immutable + stored 的 resolve_from_source 也要保留
            if is_update and getattr(field.semantics, 'immutable', False):
                if not is_bk and not is_parent_key and not is_resolve_source:
                    continue

            # 删除模式下，非 business_key 的 immutable 字段也忽略
            # [FIX v2.1.10] resolve_from_source 字段（如 source_code）在删除模式下也需要保留（用于定位记录）
            if operation_mode in ["删除", "delete", "Delete"] and getattr(field.semantics, 'immutable', False):
                if not is_bk and not is_resolve_source:
                    continue

            filtered[field_id] = value
        
        return filtered
    
    def _is_business_key(self, field, meta_obj=None) -> bool:
        """判断字段是否为业务键（[W6] canonical 优先 / legacy 兜底）。"""
        if meta_obj is not None and hasattr(meta_obj, 'is_business_key_field'):
            return meta_obj.is_business_key_field(field)
        return hasattr(field.semantics, 'business_key') and field.semantics.business_key is True
