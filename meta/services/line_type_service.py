# -*- coding: utf-8 -*-
"""行类型确定 —— 单据类型 × 物料组 → 行类型。

依据: meta/schemas/line_type_assignment.yaml 头注释「命中规则」

  ① 只在同一单据类型下取候选；
  ② 行匹配 = 记录物料组为空（通配）或等于单据行的物料组；
  ③ 候选按 (specificity_rank, id) 升序，首个命中获胜；
  ④ 全不命中回落单据类型（type_definitions.level='header'）的 default_type_id；
  ⑤ 单据类型不存在或未配置默认行类型 → 返回 None，由调用方决定报错还是放行。

单据类型候选按实例的 `scope_bo` 过滤；构造参数默认 `sales_order`，
其他域（如 `transfer_order`）显式传入即可，既有调用零改动。

性能口径: 一次装载全部 active 确定规则 + 单据类型默认值，内存匹配；实例级缓存，
配置写入后 invalidate()（类型字典 / 销售配置拦截器在 after_action 里调用）。
配置表规模是「单据类型数 × 物料组数」，远小于按行查询的机会成本，禁止 N+1。

边界: 本服务只回答「用哪个行类型」，不做行类型本身的行为判定 ——
行为开关统一走 control_parameter_def / control_parameter_value。
"""

import logging
from typing import Any, Dict, List, Optional

from meta.core.tenant_context import current_tenant_id
from meta.core.tenant_sql_guard import apply_tenant_scope

logger = logging.getLogger(__name__)

_RANK_FALLBACK = 100
_DEFAULT_SCOPE_BO = 'sales_order'


class LineTypeError(ValueError):
    """行类型确定失败（当前仅用于参数缺失等硬错误）。"""


class LineTypeResolver:
    """按单据类型 + 物料组确定行类型。

    覆写 `_fetch_assignments` / `_fetch_doc_types` 即可注入测试数据（不依赖真实库）。
    """

    ASSIGNMENT_SQL = (
        "SELECT id, document_type_id, item_group_id, specificity_rank, "
        "line_type_id, status FROM line_type_assignments "
        "WHERE status = 'active'")
    #: 试算草稿模式专用：draft 只在发布流内置位，运行期解析仍走 ASSIGNMENT_SQL
    DRAFT_ASSIGNMENT_SQL = (
        "SELECT id, document_type_id, item_group_id, specificity_rank, "
        "line_type_id, status FROM line_type_assignments "
        "WHERE status IN ('active', 'draft')")

    def __init__(self, data_source=None, scope_bo: str = _DEFAULT_SCOPE_BO):
        self._ds = data_source
        self.scope_bo = scope_bo or _DEFAULT_SCOPE_BO
        self._by_doc_type: Dict[Any, Dict[Any, List[Dict[str, Any]]]] = {}
        self._defaults: Dict[Any, Dict[Any, Any]] = {}

    @property
    def doc_type_sql(self) -> str:
        """单据类型候选按实例 `scope_bo` 过滤（默认销售域）。"""
        return (
            "SELECT id, code, default_type_id FROM type_definitions "
            "WHERE scope_bo = '%s' AND level = 'header' AND status = 'active'"
            % self.scope_bo)

    @property
    def ds(self):
        """懒取默认数据源（避免 import 期连库）。"""
        if self._ds is None:
            from meta.core.db_path import get_meta_db_path
            from meta.core.datasource import get_data_source
            self._ds = get_data_source('sqlite', database=get_meta_db_path())
        return self._ds

    def invalidate(self) -> None:
        """配置写入后调用，丢弃缓存。"""
        self._by_doc_type = {}
        self._defaults = {}

    # ------------------------------------------------------------------
    # 对外入口
    # ------------------------------------------------------------------

    def resolve(self, doc_type_id: Any,
                item_group_id: Any = None,
                include_draft: bool = False) -> Dict[str, Any]:
        """确定单据行应使用的行类型。

        Returns:
            {
              'line_type_id': int | None,
              'source': 'assignment' | 'default' | 'missing',
              'assignment_id': int | None,
              'specificity_rank': int | None,
              'doc_type_id': 入参,
              'item_group_id': 入参,
            }
        """
        by_doc_type, defaults = self._ensure_loaded(include_draft)
        base = {
            'line_type_id': None,
            'source': 'missing',
            'assignment_id': None,
            'specificity_rank': None,
            'doc_type_id': doc_type_id,
            'item_group_id': item_group_id,
        }

        if doc_type_id is None or str(doc_type_id) not in defaults:
            logger.warning('[line_type] 单据类型 %r 不存在或已停用', doc_type_id)
            return base

        hit = self._match(by_doc_type.get(str(doc_type_id), []), item_group_id)
        if hit is not None:
            base.update({
                'line_type_id': hit.get('line_type_id'),
                'source': 'assignment',
                'assignment_id': hit.get('id'),
                'specificity_rank': _rank(hit.get('specificity_rank')),
            })
            return base

        default_line_type = defaults.get(str(doc_type_id))
        if default_line_type is not None:
            base.update({'line_type_id': default_line_type,
                         'source': 'default'})
        return base

    def explain(self, doc_type_id: Any,
                item_group_id: Any = None,
                include_draft: bool = False) -> Dict[str, Any]:
        """返回命中链，供实施排查「为什么这一行用了这个行类型」。"""
        by_doc_type, defaults = self._ensure_loaded(include_draft)
        rows = by_doc_type.get(str(doc_type_id), [])
        matched = [r for r in rows if _matches(r, item_group_id)]
        result = self.resolve(doc_type_id, item_group_id, include_draft)
        result['candidates'] = [
            {'assignment_id': r.get('id'),
             'item_group_id': r.get('item_group_id'),
             'specificity_rank': _rank(r.get('specificity_rank')),
             'line_type_id': r.get('line_type_id')}
            for r in matched
        ]
        result['default_type_id'] = defaults.get(str(doc_type_id))
        return result

    def candidates(self, doc_type_id: Any, item_group_id: Any = None,
                   include_draft: bool = False) -> Dict[str, Any]:
        """返回同单据类型下全部候选行（含未命中行），供试算展示候选集。"""
        by_doc_type, defaults = self._ensure_loaded(include_draft)
        rows = by_doc_type.get(str(doc_type_id), [])
        return {
            'doc_type_id': doc_type_id,
            'doc_type_exists': doc_type_id is not None and str(doc_type_id) in defaults,
            'rows': list(rows),
            'hit': self._match(rows, item_group_id),
            'default_type_id': defaults.get(str(doc_type_id)),
            'item_group_id': item_group_id,
        }

    # ------------------------------------------------------------------
    # 装载与匹配
    # ------------------------------------------------------------------

    def _ensure_loaded(self, include_draft: bool = False):
        mode = (current_tenant_id(), bool(include_draft))
        if mode not in self._by_doc_type:
            grouped: Dict[Any, List[Dict[str, Any]]] = {}
            defaults: Dict[Any, Any] = {}
            try:
                for row in self._fetch_assignments(bool(include_draft)) or []:
                    grouped.setdefault(str(row.get('document_type_id')), []).append(row)
                for row in self._fetch_doc_types() or []:
                    defaults[str(row.get('id'))] = row.get('default_type_id')
            except Exception as e:
                logger.error(f'[line_type] 装载确定规则失败: {e}')
                grouped, defaults = {}, {}
            for rows in grouped.values():
                rows.sort(key=lambda r: (_rank(r.get('specificity_rank')),
                                         r.get('id') or 0))
            self._by_doc_type[mode] = grouped
            self._defaults[mode] = defaults
        return self._by_doc_type[mode], self._defaults[mode]

    def _fetch_assignments(self, include_draft: bool = False) -> List[Dict[str, Any]]:
        sql, params = apply_tenant_scope(
            self.DRAFT_ASSIGNMENT_SQL if include_draft else self.ASSIGNMENT_SQL,
            [], 'line_type_assignments', data_source=self.ds)
        return self.ds.query(sql, params)

    def _fetch_doc_types(self) -> List[Dict[str, Any]]:
        """CD-2：type_definitions 租户化后按当前租户过滤；缓存键含 tenant_id。"""
        sql, params = apply_tenant_scope(
            self.doc_type_sql, [], 'type_definitions', data_source=self.ds)
        return self.ds.query(sql, params)

    @staticmethod
    def _match(rows: List[Dict[str, Any]],
               item_group_id: Any) -> Optional[Dict[str, Any]]:
        for row in rows:
            if _matches(row, item_group_id):
                return row
        return None


def _matches(row: Dict[str, Any], item_group_id: Any) -> bool:
    """物料组为空 = 通配；否则必须与调用方一致。"""
    expected = row.get('item_group_id')
    if expected is None:
        return True
    if item_group_id is None:
        return False
    return str(expected) == str(item_group_id)


def _rank(value: Any) -> int:
    if value is None:
        return _RANK_FALLBACK
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return _RANK_FALLBACK


_resolver: Optional[LineTypeResolver] = None


def get_line_type_resolver() -> LineTypeResolver:
    """进程级单例（懒创建）。"""
    global _resolver
    if _resolver is None:
        _resolver = LineTypeResolver()
    return _resolver
