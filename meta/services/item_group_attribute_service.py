# -*- coding: utf-8 -*-
"""物料组属性模板服务（模板维护 / 继承合并 / 必填与默认值校验）

依据: docs/specs/spec-item-master-data-2026-12-13.md
  §4.5 item_group_attributes（类目级模板）
  §5.2 I-19 模板只做「默认值 + 必填校验」，不做读值继承：
             属性值仍只存在 item_attribute_values（单一真源）
       I-20 父类目模板对子类目生效（校验时沿 parent_id 合并，子类目同
              attribute_code 覆盖父项），但不复制行
  §12.2 T14

硬口径:
  - 属性必须存在且 status='active' 才允许写入模板行
  - default_value_text 按 attribute_definitions.data_type 解析，并落在
    value_domain_type / value_domain_ref 声明的值域内
  - 合并只发生在读取（resolve_template），表内不产生继承行
"""

import re
from datetime import datetime
from typing import Any, Dict, List, Optional

from meta.core.audit_service import AuditService
from meta.core.attribute_origin import (
    ATTRIBUTE_ORIGINS, DEFAULT_ORIGIN, ORIGIN_EXTENSION,
    row_layer_rank)
from meta.core.coercion import as_bool, is_blank
from meta.core.tenant_context import current_tenant_id
from meta.core.tenant_sql_guard import apply_tenant_scope

_TABLE = 'item_group_attributes'
_GROUP_TABLE = 'item_groups'
_DEF_TABLE = 'attribute_definitions'
_OBJECT = 'item_group_attribute'

#: 允许调用方写入的列（id/tenant_id/审计列不在内）
_WRITABLE = frozenset({
    'item_group_id', 'attribute_code', 'is_required',
    'default_value_text', 'display_order',
})

#: 父链最大深度（防脏数据成环 / 超深）
_MAX_DEPTH = 32

_TRUE_VALUES = frozenset({'true', '1', 'yes', 'on', 'y'})
_FALSE_VALUES = frozenset({'false', '0', 'no', 'off', 'n'})

_RANGE_RE = re.compile(
    r'^\s*\[\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*\]\s*$')

_DATE_FORMATS = ('%Y-%m-%d',)
_DATETIME_FORMATS = (
    '%Y-%m-%d %H:%M:%S',
    '%Y-%m-%d %H:%M',
    '%Y-%m-%dT%H:%M:%S',
    '%Y-%m-%dT%H:%M',
)


class ItemGroupAttributeError(Exception):
    """模板维护 / 校验被拒绝。`code` 为对外错误码，`field_name` 指向出错字段。"""

    def __init__(self, message: str, code: str, field_name: str = ''):
        super().__init__(message)
        self.code = code
        self.field_name = field_name


class ItemGroupAttributeService:
    """物料组（类目）属性模板维护与生效模板合并。注入方式同 ItemBarcodeService。"""

    def __init__(self, data_source, audit_service: Optional[Any] = None):
        self.ds = data_source
        self._audit_service = audit_service

    # ------------------------------------------------------------------
    # 维护
    # ------------------------------------------------------------------
    def upsert(self, data: Dict[str, Any], *,
               origin: str = DEFAULT_ORIGIN,
               source_package_code: str = '',
               source_package_version: str = '',
               tenant_id: Optional[int] = None) -> Dict[str, Any]:
        """按 (item_group_id, attribute_code, origin, source_package_code) 新增或更新模板行。

        默认 ``origin='tenant'``：租户维护不覆盖扩展包基线行（baseline 与 override 并存）；
        包交付适配器以 ``origin='extension'`` + provenance 写租户物化基线。
        """
        origin = str(origin or DEFAULT_ORIGIN).strip()
        if origin not in ATTRIBUTE_ORIGINS:
            raise ItemGroupAttributeError(
                f'未知来源层级: {origin}', 'ORIGIN_INVALID', 'origin')
        source_package_code = str(source_package_code or '').strip()
        source_package_version = str(source_package_version or '').strip()
        if origin != ORIGIN_EXTENSION:
            source_package_code = ''
            source_package_version = ''
        payload = self._pick_writable(data)
        group_id = payload.get('item_group_id')
        if group_id in (None, ''):
            raise ItemGroupAttributeError(
                '必须指定物料组', 'ITEM_GROUP_REQUIRED', 'item_group_id')
        group = self._require_group(group_id)
        # [CD-6b] 稳定业务引用快照：跨实例交付按 item_group_code 定位目标类目
        payload['item_group_code'] = str(group.get('code') or '')

        code = str(payload.get('attribute_code') or '').strip()
        if not code:
            raise ItemGroupAttributeError(
                '必须指定属性编码', 'ATTRIBUTE_CODE_REQUIRED', 'attribute_code')
        definition = self._require_definition(code)
        payload['attribute_code'] = code

        existing = self._find_row(
            group_id, code, origin=origin,
            source_package_code=source_package_code)
        if 'is_required' in payload:
            payload['is_required'] = 1 if as_bool(payload['is_required']) else 0
        if 'display_order' in payload and payload['display_order'] is not None:
            payload['display_order'] = int(payload['display_order'])
        elif existing is None:
            payload['display_order'] = 100
        if 'default_value_text' in payload:
            payload['default_value_text'] = self._normalize_default(
                definition, payload['default_value_text'])

        if existing is not None:
            changes = {k: v for k, v in payload.items() if k != 'item_group_id'}
            if origin == ORIGIN_EXTENSION:
                changes['source_package_code'] = source_package_code
                changes['source_package_version'] = source_package_version
            if not changes:
                return existing
            with self.ds.transaction():
                self.ds.update(_TABLE, existing['id'], changes)
                self._audit('UPDATE', existing['id'],
                            old_data=existing, new_data=changes)
            return self.ds.find_by_id(_TABLE, existing['id']) or {}

        payload['origin'] = origin
        payload['source_package_code'] = source_package_code
        payload['source_package_version'] = source_package_version
        if tenant_id is not None:
            # 包交付/显式租户物化：不依赖数据源的当前租户上下文注入
            payload['tenant_id'] = int(tenant_id)
        with self.ds.transaction():
            row_id = self.ds.insert(_TABLE, payload)
            self._audit('CREATE', row_id, new_data=dict(payload))
        return self.ds.find_by_id(_TABLE, row_id) or {}

    # ------------------------------------------------------------------
    # 读取：继承合并（I-20）
    # ------------------------------------------------------------------
    def list_for_group(self, group_id: Any) -> List[Dict[str, Any]]:
        """某类目自身的模板行（不含继承），按 display_order 升序。"""
        self._require_group(group_id)
        return self._rows_for_group(group_id)

    def resolve_template(self, group_id: Any) -> List[Dict[str, Any]]:
        """类目生效模板：根 → 叶逐层合并，子类目同 code 覆盖父项，不复制行。

        返回项含 `item_group_id`（模板行实际所属类目）与 `inherited`
        （True = 来自祖先类目且未被本类目覆盖）。
        """
        chain = self._group_chain(group_id)
        leaf_id = chain[0]['id']
        merged: Dict[str, Dict[str, Any]] = {}
        for group in reversed(chain):
            for row in self._rows_for_group(group['id']):
                code = row['attribute_code']
                merged[code] = {
                    'row_id': row.get('id'),
                    'attribute_code': code,
                    'is_required': bool(row.get('is_required')),
                    'default_value_text': row.get('default_value_text'),
                    'display_order': row.get('display_order') or 100,
                    'item_group_id': group['id'],
                    'inherited': group['id'] != leaf_id,
                }
        return sorted(
            merged.values(),
            key=lambda item: (item['display_order'], item['attribute_code']))

    # ------------------------------------------------------------------
    # 校验：必填（I-19）+ 默认值
    # ------------------------------------------------------------------
    def validate_values(self, group_id: Any, values: Dict[str, Any]) -> None:
        """校验一组属性值是否满足生效模板的必填约束；缺失即拒绝。"""
        data = values or {}
        missing = [
            item['attribute_code']
            for item in self.resolve_template(group_id)
            if item['is_required'] and is_blank(
                data.get(item['attribute_code']))
        ]
        if missing:
            raise ItemGroupAttributeError(
                '缺少必填属性: ' + ', '.join(missing),
                'ATTRIBUTE_REQUIRED', missing[0])

    def apply_defaults(self, group_id: Any,
                       values: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """把生效模板的默认值填入未提供的属性；已有值不覆盖。"""
        result = dict(values or {})
        for item in self.resolve_template(group_id):
            code = item['attribute_code']
            if is_blank(result.get(code)):
                default = item.get('default_value_text')
                if default not in (None, ''):
                    result[code] = default
        return result

    # ------------------------------------------------------------------
    # 查询 / 校验
    # ------------------------------------------------------------------
    def _pick_writable(self, data: Dict[str, Any]) -> Dict[str, Any]:
        return {k: v for k, v in (data or {}).items() if k in _WRITABLE}

    def _require_group(self, group_id: Any) -> Dict[str, Any]:
        group = self._find_group(group_id)
        if not group:
            raise ItemGroupAttributeError(
                f'物料组不存在: {group_id}', 'ITEM_GROUP_NOT_FOUND', 'item_group_id')
        return group

    def _find_group(self, group_id: Any) -> Optional[Dict[str, Any]]:
        if group_id in (None, ''):
            return None
        sql = (f"SELECT id, code, name, parent_id, status FROM {_GROUP_TABLE}"
               " WHERE id = ?")
        sql, params = apply_tenant_scope(sql, [group_id], _GROUP_TABLE,
                                         data_source=self.ds)
        rows = self.ds.query(sql, params)
        return rows[0] if rows else None

    def _group_chain(self, group_id: Any) -> List[Dict[str, Any]]:
        """[本类目, 父, 祖父, …]；成环或超深时报错。"""
        chain: List[Dict[str, Any]] = []
        seen = set()
        current = self._require_group(group_id)
        while current is not None:
            current_id = current.get('id')
            if current_id in seen:
                raise ItemGroupAttributeError(
                    '物料组父链成环', 'TEMPLATE_CYCLE', 'parent_id')
            seen.add(current_id)
            chain.append(current)
            if len(chain) >= _MAX_DEPTH:
                raise ItemGroupAttributeError(
                    f'物料组父链超过 {_MAX_DEPTH} 层', 'TEMPLATE_DEPTH_EXCEEDED',
                    'parent_id')
            parent_id = current.get('parent_id')
            current = (self._find_group(parent_id)
                       if parent_id not in (None, '') else None)
        return chain

    def _rows_for_group(self, group_id: Any) -> List[Dict[str, Any]]:
        """类目自身模板行；同 code 按来源层级取生效行（tenant > extension）。"""
        sql = (f"SELECT * FROM {_TABLE} WHERE item_group_id = ?"
               " ORDER BY display_order ASC, id ASC")
        sql, params = apply_tenant_scope(sql, [group_id], _TABLE,
                                         data_source=self.ds)
        rows = self.ds.query(sql, params) or []
        best: Dict[str, Any] = {}
        best_key: Dict[str, tuple] = {}
        for row in rows:
            code = str(row.get('attribute_code') or '')
            row_id = int(row.get('id') or 0)
            rank = row_layer_rank(row)
            key = (rank, row_id)
            if code in best_key and key < best_key[code]:
                continue
            best_key[code] = key
            best[code] = row
        return sorted(
            best.values(),
            key=lambda row: (row.get('display_order') or 100,
                             str(row.get('attribute_code') or '')))

    def _find_row(self, group_id: Any, code: str, *,
                  origin: str = DEFAULT_ORIGIN,
                  source_package_code: str = '') -> Optional[Dict[str, Any]]:
        sql = (f"SELECT * FROM {_TABLE} WHERE item_group_id = ? "
               "AND attribute_code = ? AND origin = ?")
        params: List[Any] = [group_id, code, origin]
        if origin == ORIGIN_EXTENSION:
            sql += " AND source_package_code = ?"
            params.append(source_package_code)
        else:
            sql += " AND (source_package_code IS NULL OR source_package_code = '')"
        sql, scoped_params = apply_tenant_scope(sql, params, _TABLE,
                                                data_source=self.ds)
        rows = self.ds.query(sql, scoped_params) or []
        if not rows:
            if origin != ORIGIN_EXTENSION:
                return None
            # 跨包编码变更（或旧包基线）时沿用同 code 的最新扩展基线行，
            # upsert 时会把 provenance 更新为当前包（保留租户覆盖行不动）。
            fallback_sql = (f"SELECT * FROM {_TABLE} WHERE item_group_id = ? "
                            "AND attribute_code = ? AND origin = ?")
            fallback_sql, fallback_params = apply_tenant_scope(
                fallback_sql, [group_id, code, origin], _TABLE,
                data_source=self.ds)
            fallback_rows = self.ds.query(fallback_sql, fallback_params) or []
            return sorted(
                fallback_rows,
                key=lambda row: int(row.get('id') or 0),
                reverse=True)[0] if fallback_rows else None
        return sorted(
            rows, key=lambda row: int(row.get('id') or 0), reverse=True)[0]

    def _require_definition(self, code: str) -> Dict[str, Any]:
        """按编码取生效属性定义（origin 层级 tenant > extension > platform）；必须 active（I-19）。"""
        tenant_id = int(current_tenant_id() or 0)
        sql = (f"SELECT * FROM {_DEF_TABLE} WHERE code = ? "
               "AND tenant_id IN (0, ?)")
        rows = self.ds.query(sql, [code, tenant_id]) or []
        if not rows:
            raise ItemGroupAttributeError(
                f'属性定义不存在: {code}', 'ATTRIBUTE_NOT_FOUND', 'attribute_code')
        active = [row for row in rows if row.get('status') == 'active']
        if not active:
            raise ItemGroupAttributeError(
                f'属性 {code} 已停用 / 废弃，不允许写入模板',
                'ATTRIBUTE_INACTIVE', 'attribute_code')
        ranked = sorted(
            active,
            key=lambda row: (row_layer_rank(row), int(row.get('id') or 0)))
        return ranked[-1]

    # ------------------------------------------------------------------
    # 默认值解析（data_type + value_domain）
    # ------------------------------------------------------------------
    def _normalize_default(self, definition: Dict[str, Any],
                           raw: Any) -> Optional[str]:
        if raw is None or str(raw).strip() == '':
            return None
        text = str(raw).strip()
        data_type = definition.get('data_type') or 'string'

        if data_type == 'integer':
            try:
                value = int(text)
            except ValueError as exc:
                raise ItemGroupAttributeError(
                    f'默认值不是整数: {text}', 'DEFAULT_VALUE_TYPE_MISMATCH',
                    'default_value_text') from exc
            self._check_range(definition, value)
            return str(value)
        if data_type == 'number':
            try:
                value = float(text)
            except ValueError as exc:
                raise ItemGroupAttributeError(
                    f'默认值不是数值: {text}', 'DEFAULT_VALUE_TYPE_MISMATCH',
                    'default_value_text') from exc
            self._check_range(definition, value)
            return text
        if data_type == 'boolean':
            lowered = text.lower()
            if lowered in _TRUE_VALUES:
                return 'true'
            if lowered in _FALSE_VALUES:
                return 'false'
            raise ItemGroupAttributeError(
                f'默认值不是布尔值: {text}', 'DEFAULT_VALUE_TYPE_MISMATCH',
                'default_value_text')
        if data_type == 'date':
            self._parse_datetime_formats(definition, text, _DATE_FORMATS)
            return text[:10]
        if data_type == 'datetime':
            self._parse_datetime_formats(definition, text, _DATETIME_FORMATS)
            return text
        # string
        self._check_list_domain(definition, text)
        return text

    @staticmethod
    def _parse_datetime_formats(definition: Dict[str, Any], text: str,
                                formats) -> None:
        for fmt in formats:
            try:
                datetime.strptime(text, fmt)
                return
            except ValueError:
                continue
        raise ItemGroupAttributeError(
            f'默认值日期格式非法: {text}', 'DEFAULT_VALUE_TYPE_MISMATCH',
            'default_value_text')

    def _check_range(self, definition: Dict[str, Any], value: float) -> None:
        if (definition.get('value_domain_type') or 'none') != 'range':
            return
        match = _RANGE_RE.match(str(definition.get('value_domain_ref') or ''))
        if not match:
            return  # 区间表达式不可解析时不做拦截（由属性定义侧负责）
        low, high = float(match.group(1)), float(match.group(2))
        if value < low or value > high:
            raise ItemGroupAttributeError(
                f'默认值 {value} 超出值域 [{low}, {high}]',
                'DEFAULT_VALUE_DOMAIN_VIOLATION', 'default_value_text')

    def _check_list_domain(self, definition: Dict[str, Any], text: str) -> None:
        if (definition.get('value_domain_type') or 'none') != 'list':
            return
        ref = str(definition.get('value_domain_ref') or '').strip()
        if not ref:
            return
        rows = self.ds.query(
            'SELECT 1 FROM enum_values WHERE enum_type_id = ? AND code = ?'
            ' AND is_active = 1 LIMIT 1', [ref, text])
        if not rows:
            raise ItemGroupAttributeError(
                f'默认值 {text} 不在枚举清单 {ref} 内',
                'DEFAULT_VALUE_DOMAIN_VIOLATION', 'default_value_text')

    # ------------------------------------------------------------------
    # 审计
    # ------------------------------------------------------------------
    def _audit(self, action: str, object_id: Any,
               old_data: Optional[Dict[str, Any]] = None,
               new_data: Optional[Dict[str, Any]] = None) -> None:
        service = self._audit_service or AuditService(self.ds)
        service.log(_OBJECT, object_id, action,
                    old_data=old_data, new_data=new_data)