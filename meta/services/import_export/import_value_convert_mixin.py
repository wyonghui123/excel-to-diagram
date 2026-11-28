# -*- coding: utf-8 -*-
"""[MODULE] 导入值转换 Mixin

[DESCRIPTION] P1-③ 第 15 批从 import_export_service.py 抽离，供 ImportExportService 继承。
包含基于 value_help 的枚举值映射/枚举类型解析/BO 显示名映射，以及单元格原始值→字段值转换。
"""
import logging
from datetime import datetime
from typing import Any, Dict, List, Optional

logger = logging.getLogger('meta.services.import_export_service')


class ImportValueConvertMixin:
    """导入单元格值转换。"""

    def _get_enum_value_map_from_value_help(self, meta_field) -> Optional[Dict[str, str]]:
        """[FR-006] 委托到 enum_resolver.get_enum_map"""
        from meta.core.enum_resolver import get_enum_map
        return get_enum_map(meta_field, self.data_source)

    def _get_enum_type_id_from_value_help(self, meta_field) -> Optional[str]:
        """[FR-006] 委托到 enum_resolver.get_enum_type_id"""
        from meta.core.enum_resolver import get_enum_type_id
        return get_enum_type_id(meta_field)

    def _get_bo_display_map_from_value_help(self, meta_field, record_ids: List[Any]) -> Optional[Dict[Any, str]]:
        vh = self._get_value_help(meta_field)
        if not vh:
            return None

        source = getattr(vh, 'source', None)
        if not source or getattr(source, 'type', None) != 'bo':
            return None

        target_bo = getattr(source, 'target_bo', None)
        display_field = getattr(source, 'display_field', 'name') or 'name'

        if not target_bo or not record_ids:
            return None

        try:
            # [FR-010] 批量 SQL 查询替代逐条 BOEngine.get_record
            from meta import get_meta_object
            meta_obj = get_meta_object(target_bo)
            if not meta_obj:
                return None

            target_table = meta_obj.table_name or target_bo + 's'
            valid_ids = [rid for rid in record_ids if rid is not None]
            if not valid_ids:
                return None

            placeholders = ','.join(['?'] * len(valid_ids))
            sql = f"SELECT id, {display_field} FROM {target_table} WHERE id IN ({placeholders})"
            cursor = self.data_source.execute(sql, valid_ids)

            result_map = {}
            for row in cursor.fetchall():
                result_map[row[0]] = str(row[1]) if row[1] else ''
            return result_map if result_map else None
        except Exception as e:
            logger.warning(f"[ValueHelp] 获取BO显示名映射失败: {target_bo} - {e}")
        return None

    def _convert_value(self, value: Any, meta_field) -> Any:
        if value is None:
            return None

        from meta.core.models import FieldType

        try:
            enum_map = None
            if meta_field.enum_values:
                enum_map = {ev.get('value'): ev.get('label', ev.get('value')) for ev in meta_field.enum_values}
            elif not meta_field.enum_values:
                enum_map = self._get_enum_value_map_from_value_help(meta_field)

            if enum_map:
                valid_keys = set(enum_map.keys())
                label_to_key = {v: k for k, v in enum_map.items()}

                if isinstance(value, str):
                    if ' - ' in value:
                        key_part = value.split(' - ')[0].strip()
                        if key_part in valid_keys:
                            return key_part

                    if value in valid_keys:
                        return value

                    if value in label_to_key:
                        return label_to_key[value]

            if isinstance(value, str):
                vh_bo = self._get_value_help(meta_field)
                if vh_bo:
                    vh_source = getattr(vh_bo, 'source', None)
                    if vh_source and getattr(vh_source, 'type', None) == 'bo':
                        import re
                        # [FIX v1.2.15 2026-06-19] 支持多种 BO display 格式:
                        # 1) "name (id)"  e.g. "客户 (16)" → 16
                        m = re.search(r'\((\d+)\)\s*$', value)
                        if m:
                            return int(m.group(1))
                        # 2) "CODE - NAME"  e.g. "BO_CUSTOMER - 客户" → BO_CUSTOMER
                        #    返回 code (string), FK resolve loop 会用 lookup_index 转 id
                        if ' - ' in value:
                            code_part = value.split(' - ', 1)[0].strip()
                            if code_part:
                                return code_part
                        # 3) 纯 name / 纯 code → 原样返回, FK resolve loop 会查 lookup_index

            if meta_field.field_type == FieldType.INTEGER:
                return int(value)
            elif meta_field.field_type == FieldType.FLOAT:
                return float(value)
            elif meta_field.field_type == FieldType.BOOLEAN:
                if isinstance(value, str):
                    return value.lower() in ("true", "1", "yes")
                return bool(value)
            elif meta_field.field_type == FieldType.DATETIME:
                if isinstance(value, datetime):
                    return value.isoformat()
                return str(value)
            return value
        except (ValueError, TypeError):
            return value
