# -*- coding: utf-8 -*-
"""物料结构展开服务 —— 把一版结构摊平成「组件 + 累计用量」清单。

依据: meta/schemas/item_structure.yaml / item_structure_line.yaml
定位: 只读展开，不落结果表；供成本估算、可用量检查、订单行配置展开的前置步骤。

展开口径（写死，消费方不得自行解释）:
  1. 根节点由调用方指定具体结构版本（`explode_structure`）或按生效版本解析
     （`explode_item`：同 item + usage + alternative_no 下 status=active 且日期覆盖
     as_of 的唯一版本；S1 已保证不重叠，命中多条视为数据异常并报
     item_structure_version_ambiguous）。
  2. 行用量：`fixed_qty` 非空 ⇒ 取固定用量（不随父项数量放大，也不除基准数量）；
     否则 `total_qty = 父项数量 × qty_per / 结构头 base_qty`。
  3. `phantom_flag = true` 的行是虚拟件：不产出结果行，穿透到其生效结构继续展开；
     虚拟件没有生效结构时不丢行，按叶子产出并记 warning
     （item_structure_phantom_without_structure）。
  4. 非虚拟件不再向下穿透 —— 本服务是「单层 + 虚拟件穿透」，不是无限深展开。
  5. `optional_flag = true` 的行默认不参与展开（P1 尚无配置结果）；显式
     include_optional=True 时按全选展开；include_optional_defaults=True 时仅纳入
     default_flag=true 的可选行（设计默认配置）。被跳过的行计入 skipped_optional。
  6. 行 / 结构的生效判定统一委托 effectivity 解析器：日期窗口不覆盖 as_of 或
     非日期 effectivity 未命中的行不参与展开；上下文缺失时行不生效并给
     CONTEXT_MISSING 警告。未提供非日期上下文且无 effectivity 子表数据时
     行为与旧版日期闸门完全一致。
  6.1 include_lineage=True 时每个叶子结果附加 `structure_line_id`（叶子结构行 id，
     用于追溯来源设计 BOM 行）；默认 False 不附加，返回结构与旧版一致。
  7. 展开链上任一组件物料重复出现即判环（覆盖跨版本），抛 item_structure_cycle；
     深度超过 max_depth 抛 item_structure_max_depth_exceeded。
  8. 组件物料不存在（item_structure_component_missing）或未签发
     （item_structure_component_inactive）只记 warning，不阻断展开。
  9. 替代组：同 substitute_group_code 内必选锚点正常展开，可选替代行不产出结果行，
     随锚点作为 substitutes 元数据返回（计入锚点 path）。
 10. P1 只有 usage = production 参与展开；其余用途的 explode_item 返回空集合并给出提示。

已知边界：拦截器链与配置结果尚未接线，本服务不校验「选配是否已定」；
非虚拟件的下层结构是否存在不影响结果（不展开即无需存在）。
"""

import logging
from datetime import date
from typing import Any, Dict, List, Optional, Sequence

from meta.services.item_structure_effectivity_resolver import (
    REASON_CONTEXT_MISSING,
    EffectivityError,
    EffectivityResolver,
    covers,
    normalize_context,
)
from meta.services.item_structure_guard_service import (
    _is_blank,
    _to_date_text,
    _to_decimal,
)

logger = logging.getLogger(__name__)

_STRUCTURE_TABLE = 'item_structures'
_LINE_TABLE = 'item_structure_lines'
_FAR_FUTURE = '9999-12-31'


class ItemStructureExplodeError(ValueError):
    """展开失败（数据问题而非查询问题）。`rule` / `path` 供调用方定位。"""

    def __init__(self, message: str, rule: str = '', path: str = ''):
        super().__init__(message)
        self.rule = rule
        self.path = path


def _covers(as_of: str, valid_from: Any, valid_to: Any) -> bool:
    """保留本地导出：统一日期闸门口径委托解析器 `covers`。"""
    return covers(as_of, valid_from, valid_to)


class ItemStructureExplodeService:
    """结构展开（只读）。查询方法可覆写，便于单测注入。"""

    def __init__(self, data_source):
        self.ds = data_source

    # ---------- 公开入口 ----------

    @staticmethod
    def _resolve_context(as_of: Optional[str],
                         effectivity_context: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        try:
            return normalize_context(effectivity_context, as_of)
        except EffectivityError as e:
            raise ItemStructureExplodeError(str(e), rule=e.code) from e

    def explode_structure(self, structure_id: Any, qty: Any = 1,
                          include_optional: bool = False,
                          as_of: Optional[str] = None,
                          max_depth: int = 20,
                          include_lineage: bool = False,
                          include_optional_defaults: bool = False,
                          effectivity_context: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """展开指定结构版本。根结构不要求 active（允许预览草稿）。"""
        context = self._resolve_context(as_of, effectivity_context)
        as_of = context['as_of']
        resolver = EffectivityResolver(self.ds)
        root = self._fetch_structure(structure_id)
        if not root:
            raise ItemStructureExplodeError(
                f'结构不存在: {structure_id}', rule='item_structure_not_found')

        root_qty = _to_decimal(qty)
        base_qty = _to_decimal(root.get('base_qty') or 1)
        result: Dict[str, Any] = {
            'structure_id': root.get('id'),
            'item_id': root.get('item_id'),
            'usage': root.get('usage'),
            'alternative_no': root.get('alternative_no'),
            'revision': root.get('revision'),
            'base_qty': float(base_qty),
            'qty': float(root_qty),
            'as_of': as_of,
            'lines': [],
            'warnings': [],
            'substitutes': [],
            'skipped_optional': 0,
        }
        self._explode(
            structure=root,
            parent_qty=root_qty,
            base_qty=base_qty,
            parent_path='',
            level=1,
            item_chain=[root.get('item_id')],
            include_optional=include_optional,
            as_of=as_of,
            max_depth=max_depth,
            result=result,
            include_lineage=include_lineage,
            include_optional_defaults=include_optional_defaults,
            resolver=resolver,
            context=context,
        )
        return result

    def explode_item(self, item_id: Any, usage: str = 'production',
                     alternative_no: Any = 1, qty: Any = 1,
                     include_optional: bool = False,
                     as_of: Optional[str] = None,
                     max_depth: int = 20,
                     include_lineage: bool = False,
                     include_optional_defaults: bool = False,
                     effectivity_context: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """按生效版本解析结构后展开；无生效版本抛 item_structure_no_active_version。"""
        context = self._resolve_context(as_of, effectivity_context)
        as_of = context['as_of']
        resolver = EffectivityResolver(self.ds)
        if usage != 'production':
            # P1 只有生产用途参与展开；其余用途不误用别用途的结构
            return {
                'structure_id': None,
                'item_id': item_id,
                'usage': usage,
                'alternative_no': alternative_no,
                'revision': None,
                'base_qty': 1.0,
                'qty': float(_to_decimal(qty)),
                'as_of': as_of,
                'lines': [],
                'warnings': [{
                    'rule': 'item_structure_usage_not_enabled',
                    'component_item_id': None,
                    'message': f'当前只有生产（production）用途参与展开，'
                               f'{usage} 结构暂不启用；本次返回空集合',
                }],
                'substitutes': [],
                'skipped_optional': 0,
            }
        structure = self._find_active_structure(
            item_id, usage, alternative_no, as_of, resolver=resolver)
        if not structure:
            raise ItemStructureExplodeError(
                f'物料 {item_id} 在 {as_of} 没有生效的 {usage} 结构',
                rule='item_structure_no_active_version')
        return self.explode_structure(
            structure['id'], qty=qty, include_optional=include_optional,
            as_of=as_of, max_depth=max_depth, include_lineage=include_lineage,
            include_optional_defaults=include_optional_defaults,
            effectivity_context=context)

    # ---------- 递归 ----------

    def _explode(self, structure: Dict[str, Any], parent_qty, base_qty: Any,
                 parent_path: str, level: int, item_chain: Sequence[Any],
                 include_optional: bool, as_of: str, max_depth: int,
                 result: Dict[str, Any], include_lineage: bool = False,
                 include_optional_defaults: bool = False,
                 resolver: Optional[EffectivityResolver] = None,
                 context: Optional[Dict[str, Any]] = None) -> None:
        if level > max_depth:
            raise ItemStructureExplodeError(
                f'展开深度超过 {max_depth} 层，疑似结构异常',
                rule='item_structure_max_depth_exceeded', path=parent_path or 'root')

        resolver = resolver or EffectivityResolver(self.ds)
        eval_context = context or normalize_context(None, as_of)
        raw_lines = self._fetch_lines(structure['id'])
        try:
            evaluated = resolver.evaluate_lines(raw_lines, eval_context)
        except EffectivityError as e:
            raise ItemStructureExplodeError(
                str(e), rule=e.code, path=parent_path or 'root') from e

        active_ids = set()
        for item in evaluated['lines']:
            if item['included']:
                active_ids.add(item['line_id'])
                continue
            for warning in item.get('warnings') or []:
                if warning.get('code') != REASON_CONTEXT_MISSING:
                    continue
                line_no = item.get('line_no')
                path = f"{parent_path}.{line_no}" if parent_path else str(line_no)
                result['warnings'].append({
                    'rule': warning.get('code'),
                    'path': path,
                    'line_no': line_no,
                    'component_item_id': item.get('component_item_id'),
                    'effectivity_type': warning.get('effectivity_type'),
                    'message': warning.get('message'),
                })

        active_lines = [line for line in raw_lines
                        if line.get('id') in active_ids]
        anchored_groups = self._anchored_groups(active_lines)
        substitute_members = self._substitute_members(active_lines)

        for line in active_lines:
            optional = bool(line.get('optional_flag'))
            group_code = str(line.get('substitute_group_code') or '')
            if optional and not include_optional:
                # 设计默认配置：仅纳入 default_flag=true 的可选行（替代组成员除外）
                is_default_option = (
                    include_optional_defaults and not group_code
                    and bool(line.get('default_flag')))
                if not is_default_option:
                    # 替代组内的可选行随锚点进 substitutes，不计入 skipped_optional
                    if not group_code:
                        result['skipped_optional'] += 1
                    continue

            component_id = line.get('component_item_id')
            path = f"{parent_path}.{line.get('line_no')}" if parent_path \
                else str(line.get('line_no'))
            if component_id in item_chain:
                raise ItemStructureExplodeError(
                    f'组件物料 {component_id} 在展开链上重复出现，结构成环',
                    rule='item_structure_cycle', path=path)

            total_qty = self._line_total_qty(line, parent_qty, base_qty)
            is_phantom = bool(line.get('phantom_flag'))

            if is_phantom:
                child = self._find_active_structure(
                    component_id, structure.get('usage'),
                    structure.get('alternative_no'), as_of, resolver=resolver)
                if child:
                    self._explode(
                        structure=child,
                        parent_qty=total_qty,
                        base_qty=_to_decimal(child.get('base_qty') or 1),
                        parent_path=path,
                        level=level + 1,
                        item_chain=list(item_chain) + [component_id],
                        include_optional=include_optional,
                        as_of=as_of,
                        max_depth=max_depth,
                        result=result,
                        include_lineage=include_lineage,
                        include_optional_defaults=include_optional_defaults,
                        resolver=resolver,
                        context=eval_context,
                    )
                    continue
                result['warnings'].append({
                    'rule': 'item_structure_phantom_without_structure',
                    'path': path,
                    'component_item_id': component_id,
                    'message': '虚拟件没有生效结构，按叶子产出',
                })

            warning = self._component_warning(line, path)
            if warning:
                result['warnings'].append(warning)

            result['lines'].append({
                'path': path,
                'level': level,
                'structure_id': structure['id'],
                'line_id': line.get('id'),
                'line_no': line.get('line_no'),
                'component_item_id': component_id,
                'qty_per': self._num(line.get('qty_per')),
                'fixed_qty': self._num(line.get('fixed_qty')),
                'total_qty': float(total_qty),
                'optional_flag': optional,
                'phantom_flag': is_phantom,
                'included_in_base_price': bool(line.get('included_in_base_price')),
                'operation_seq': line.get('operation_seq'),
                'substitute_group_code': line.get('substitute_group_code'),
                **({'structure_line_id': line.get('id')}
                   if include_lineage else {}),
            })

            if group_code and not optional and group_code in anchored_groups:
                members = substitute_members.get(group_code) or []
                if members:
                    result['substitutes'].append({
                        'path': path,
                        'group_code': group_code,
                        'component_item_id': component_id,
                        'components': [{
                            'component_item_id': m.get('component_item_id'),
                            'line_id': m.get('id'),
                            'line_no': m.get('line_no'),
                            'qty_per': self._num(m.get('qty_per')),
                            'fixed_qty': self._num(m.get('fixed_qty')),
                        } for m in members],
                    })

    @staticmethod
    def _anchored_groups(lines: Sequence[Dict[str, Any]]) -> set:
        """有必选锚点的替代组（无锚点的组按普通可选项处理）。"""
        return {
            str(line.get('substitute_group_code')) for line in lines
            if line.get('substitute_group_code') and not bool(line.get('optional_flag'))}

    @staticmethod
    def _substitute_members(lines: Sequence[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
        members: Dict[str, List[Dict[str, Any]]] = {}
        for line in lines:
            code = line.get('substitute_group_code')
            if code and bool(line.get('optional_flag')):
                members.setdefault(str(code), []).append(line)
        return members

    def _component_warning(self, line: Dict[str, Any], path: str) -> Optional[Dict[str, Any]]:
        """R9：组件不存在或未签发只告警，不阻断展开。"""
        component_id = line.get('component_item_id')
        state = self._fetch_item_state(component_id)
        if state is None:
            return {
                'rule': 'item_structure_component_missing',
                'path': path,
                'line_no': line.get('line_no'),
                'component_item_id': component_id,
                'message': f'组件物料 {component_id} 不存在',
            }
        status = str(state.get('status') or '')
        if status and status != 'active':
            return {
                'rule': 'item_structure_component_inactive',
                'path': path,
                'line_no': line.get('line_no'),
                'component_item_id': component_id,
                'status': status,
                'message': f'组件物料 {component_id} 状态为 {status}，不可用于新单据',
            }
        return None

    @staticmethod
    def _line_total_qty(line: Dict[str, Any], parent_qty, base_qty: Any) -> Any:
        """固定用量不随父项放大；否则父项数量 × 单位用量 / 结构头基准数量。"""
        if not _is_blank(line.get('fixed_qty')):
            return _to_decimal(line.get('fixed_qty'))
        qty = parent_qty * _to_decimal(line.get('qty_per'))
        denominator = _to_decimal(base_qty)
        return qty / denominator if denominator else qty

    @staticmethod
    def _num(value: Any) -> Optional[float]:
        return None if _is_blank(value) else float(_to_decimal(value))

    # ---------- 查询（可覆写，便于单测注入）----------

    def _fetch_structure(self, structure_id: Any) -> Optional[Dict[str, Any]]:
        try:
            rows = self.ds.query(
                "SELECT id, item_id, usage, alternative_no, revision, status, "
                f"base_qty, valid_from, valid_to FROM {_STRUCTURE_TABLE} "
                "WHERE id = ?", [structure_id])
        except Exception as e:  # 展开是只读路径，查询失败直接上抛更安全
            logger.warning(f'[item_structure_explode] 读取结构头失败: {e}')
            raise
        return rows[0] if rows else None

    def _fetch_lines(self, structure_id: Any) -> List[Dict[str, Any]]:
        try:
            rows = self.ds.query(
                "SELECT id, line_no, component_item_id, qty_per, fixed_qty, "
                "optional_flag, default_flag, phantom_flag, included_in_base_price, "
                "valid_from, valid_to, operation_seq, substitute_group_code "
                f"FROM {_LINE_TABLE} WHERE structure_id = ? ORDER BY line_no", [structure_id])
        except Exception as e:
            logger.warning(f'[item_structure_explode] 读取结构行失败: {e}')
            raise
        return rows or []

    def _fetch_item_state(self, item_id: Any) -> Optional[Dict[str, Any]]:
        """返回 None 表示物料不存在；{} 表示查询失败（不告警）；否则为物料状态行。"""
        try:
            rows = self.ds.query(
                "SELECT id, status FROM items WHERE id = ?", [item_id])
        except Exception as e:
            logger.warning(f'[item_structure_explode] 读取组件物料状态失败: {e}')
            return {}
        return rows[0] if rows else None

    def _find_active_structure(self, item_id: Any, usage: Any,
                               alternative_no: Any, as_of: str,
                               resolver: Optional[EffectivityResolver] = None
                               ) -> Optional[Dict[str, Any]]:
        resolver = resolver or EffectivityResolver(self.ds)
        try:
            return resolver.find_active_structure(
                item_id, usage, alternative_no, as_of)
        except EffectivityError as e:
            raise ItemStructureExplodeError(str(e), rule=e.code) from e
