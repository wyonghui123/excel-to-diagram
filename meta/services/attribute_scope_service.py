# -*- coding: utf-8 -*-
"""属性适用范围解析 —— 来源层级优先 + 同层就近覆盖、不累加。

依据: docs/superpowers/specs/2026-10-25-attribute-extension-and-dictionary-spec.md §4（R7）
      + docs/specs/spec-layered-config-delivery-ai-coding-2026-12-19.md §9 决策 6（CD-6）

优先级（高 → 低）:
  1. (租户覆盖 tenant, 具体分类)
  2. (租户覆盖 tenant, 对象)
  3. (扩展包基线 extension, 具体分类)
  4. (扩展包基线 extension, 对象)
  5. (平台 platform, 具体分类)
  6. (平台 platform, 对象)

只取优先级最高的一条，不把多档规则叠加 —— 叠加会让「上层必填、下层可选」无法表达。
来源编码/层级分由 meta/core/attribute_origin.py 声明；平台层行 tenant_id = 0、
扩展包基线物化到目标租户行（origin=extension + provenance）、租户覆盖 origin=tenant。
同租户同 code 允许 baseline 与 override 并存，解析按属性编码归并后取最高优先级行。
"""

import logging
from typing import Any, Dict, List, Optional
from meta.core.attribute_origin import row_layer_rank
from meta.core.coercion import as_int

logger = logging.getLogger(__name__)

#: 平台层租户保留值
PLATFORM_TENANT_ID = 0

#: 同层具体度加分（item_group > object）
_SPECIFICITY_ITEM_GROUP = 1


class AttributeScopeService:
    """按租户 / 对象 / 物料分类解析属性的适用范围与必填性。"""

    SCOPE_TABLE = 'attribute_scopes'
    DEFINITION_TABLE = 'attribute_definitions'

    def __init__(self, data_source):
        self.ds = data_source

    def resolve(self, tenant_id: int, object_id: str,
                item_group_code: Optional[str] = None) -> Dict[int, Dict[str, Any]]:
        """返回 {attribute_id: {required, scope_type, scope_ref, tenant_id}}。

        Args:
            tenant_id: 调用方租户；0 表示只看平台层
            object_id: 对象编码（如 party）
            item_group_code: 物料分类编码；为空则只考虑对象级范围

        同 code 多层/多范围并存时只保留优先级最高的一行，返回键为该生效行的
        attribute_id（即生效属性定义的 id）。
        """
        rows = self._load_rows(tenant_id, object_id, item_group_code)
        effective_defs: Optional[Dict[str, Any]] = None
        resolved: Dict[Any, Dict[str, Any]] = {}
        best_rank: Dict[Any, int] = {}
        best_id: Dict[Any, int] = {}
        for row in rows:
            attribute_id = row.get('attribute_id')
            if attribute_id is None:
                continue
            group_key = self._attribute_group_key(row)
            rank = self._rank(row, tenant_id, object_id, item_group_code)
            row_id = _as_int(row.get('id'))
            if group_key in best_rank:
                if rank < best_rank[group_key]:
                    continue
                if rank == best_rank[group_key] and row_id <= best_id[group_key]:
                    continue
            best_rank[group_key] = rank
            best_id[group_key] = row_id
            resolved[group_key] = {
                'required': bool(row.get('required_flag')),
                'scope_type': row.get('scope_type'),
                'scope_ref': row.get('scope_ref'),
                'tenant_id': row.get('tenant_id'),
                '_attribute_id': attribute_id,
            }
        result: Dict[int, Dict[str, Any]] = {}
        for group_key, value in resolved.items():
            attribute_id = value.pop('_attribute_id')
            if isinstance(group_key, str) and group_key.startswith('code:'):
                if effective_defs is None:
                    effective_defs = self._effective_definition_ids(tenant_id)
                code = group_key[len('code:'):]
                attribute_id = effective_defs.get(code, attribute_id)
            result[attribute_id] = value
        return result

    def required_attribute_ids(self, tenant_id: int, object_id: str,
                               item_group_code: Optional[str] = None) -> List[int]:
        """只返回必填的属性 id（供归属对象保存时校验）。"""
        resolved = self.resolve(tenant_id, object_id, item_group_code)
        return [aid for aid, info in resolved.items() if info.get('required')]

    # ---------- 内部 ----------

    @staticmethod
    def _attribute_group_key(row: Dict[str, Any]) -> Any:
        """按属性编码归并（联表带 code 时）；测试桩缺列回退 attribute_id。"""
        code = row.get('attribute_code')
        if code:
            return 'code:%s' % str(code)
        return 'id:%s' % row.get('attribute_id')

    @staticmethod
    def _rank(row: Dict[str, Any], tenant_id: int, object_id: str,
              item_group_code: Optional[str]) -> int:
        """优先级分：来源层级 × 2 + 同层具体度（item_group +1）。"""
        layer = row_layer_rank(row)
        specificity = 0
        if item_group_code and row.get('scope_type') == 'item_group' \
                and row.get('scope_ref') == item_group_code:
            specificity = _SPECIFICITY_ITEM_GROUP
        return layer * 2 + specificity

    def _effective_definition_ids(self, tenant_id: int) -> Dict[str, Any]:
        """同 code 生效属性定义 id（来源层级 tenant > extension > platform）。"""
        sql = (
            'SELECT id, tenant_id, code, origin, status '
            f'FROM {self.DEFINITION_TABLE} '
            "WHERE tenant_id IN (?, ?) AND status = 'active'"
        )
        try:
            rows = self.ds.query(sql, [PLATFORM_TENANT_ID, tenant_id]) or []
        except Exception as e:
            logger.warning(f'[attribute_scope] 生效定义解析失败: {e}')
            return {}
        ranked: Dict[str, tuple] = {}
        for row in rows:
            code = str(row.get('code') or '')
            if not code:
                continue
            key = (row_layer_rank(row), _as_int(row.get('id')))
            if code not in ranked or key > ranked[code]:
                ranked[code] = key
        return {code: value[1] for code, value in ranked.items()}

    def _load_rows(self, tenant_id: int, object_id: str,
                   item_group_code: Optional[str]) -> List[Dict[str, Any]]:
        """一次捞全候选行：平台层 + 本租户层（含扩展包基线与租户覆盖）；对象级 + 分类级。"""
        tenant_id = _as_int(tenant_id)
        sql = (
            'SELECT s.*, d.code AS attribute_code '
            f'FROM {self.SCOPE_TABLE} s '
            f'JOIN {self.DEFINITION_TABLE} d ON d.id = s.attribute_id '
            "WHERE s.status = 'active' AND d.status = 'active' "
            'AND s.tenant_id IN (?, ?) '
            "AND ((s.scope_type = 'object' AND s.scope_ref = ?) "
            "  OR (s.scope_type = 'item_group' AND s.scope_ref = ?))"
        )
        params = [PLATFORM_TENANT_ID, tenant_id, object_id, item_group_code or '']
        try:
            return self.ds.query(sql, params) or []
        except Exception as e:  # 解析失败 → 返回空表（不阻断归属对象写入）
            logger.warning(f'[attribute_scope] 范围解析失败: {e}')
            return []


def _as_int(value: Any) -> int:
    return as_int(value, default=0)
