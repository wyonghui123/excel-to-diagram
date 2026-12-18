# -*- coding: utf-8 -*-
"""[P2 2026-11-24] 单据行明细内核（spec-bo-generalization-p4 §15.4）。

各服务把「按父键读行 / 读单行 / 取下一个序号 / 插行」各写一遍（16 组变体），
表名与父键/序号字段也各写一遍。本模块按 BO YAML 的 `document:` 声明提供
唯一入口，写入复用 `MetaRepository`（列白名单 + 租户谓词 + 事务升级）：

    items = LineItems(ds, 'inventory_adjustment')
    items.load(adjustment_id)                  # ORDER BY <line_sequence_field>, id
    items.load_one(line_id, adjustment_id)     # 带父键校验
    items.next_sequence(adjustment_id)         # MAX(<seq>) + step（声明 line_sequence.step）
    items.insert(adjustment_id, [{'item_id': 1, 'qty': 5}])

边界（有意不接管）：
  · 合计重算 —— 已有单一真源 `computed_fields.apply_computed` + YAML `computed:`；
  · 批量替换 / 序号重排 —— 存量只有 1 处「删行重插」，出现第二个采用者再补；
  · 行级业务校验与审计事件 —— 仍由各域服务负责。
"""
from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional, Sequence

from meta.core.meta_repository import MetaRepository

Seq = Sequence[Mapping[str, Any]]


class LineItemsError(ValueError):
    """行对象声明缺失 / 参数非法。"""

    def __init__(self, message: str, *, code: str = 'LINE_ITEMS_INVALID'):
        super().__init__(message)
        self.code = code
        self.message = message

    def to_dict(self) -> Dict[str, Any]:
        return {'code': self.code, 'message': self.message}


class LineItems:
    """按 `document:` 声明读写某 BO 的行明细表。"""

    def __init__(self, data_source: Any, header_object_id: str, *,
                 line_object_id: Optional[str] = None,
                 tenant_id: Optional[int] = None) -> None:
        self.ds = data_source
        self.header_object_id = header_object_id
        from meta.core.yaml_loader import get_meta_object

        header_meta = get_meta_object(header_object_id)
        if header_meta is None:
            raise LineItemsError(
                '未注册的表头对象: {0}'.format(header_object_id),
                code='LINE_HEADER_NOT_FOUND')
        profile = getattr(header_meta, 'document_profile', None)
        line_object_id = line_object_id or str(
            getattr(profile, 'line_object', '') or '')
        if not line_object_id:
            raise LineItemsError(
                '{0} 未声明 document.line_object'.format(header_object_id),
                code='LINE_OBJECT_UNDECLARED')
        parent_field = str(getattr(profile, 'line_parent_field', '') or '')
        if not parent_field:
            raise LineItemsError(
                '{0} 未声明 document.line_parent_field'.format(header_object_id),
                code='LINE_PARENT_UNDECLARED')

        self.line_object_id = line_object_id
        self.parent_field = parent_field
        self.sequence_field = str(
            getattr(profile, 'line_sequence_field', '') or '')
        # [P6-B4 2026-12-12] 步长读 `document.line_sequence.step`（缺省 1）；
        # 序号列存非数字历史值的域在调用时传 numeric_only=True。
        self.sequence_step = self._declared_step(profile)
        self.repository = MetaRepository(data_source, line_object_id,
                                         tenant_id=tenant_id)

    # ------------------------------------------------------------------ 读
    @property
    def table(self) -> str:
        return self.repository.table

    def load(self, parent_id: Any, *, columns: str = '*',
             order_by: Optional[str] = None) -> List[Dict[str, Any]]:
        """按父键读取全部行，缺省按声明序号排序。"""
        where = '{0} = ?'.format(self.repository.column(self.parent_field))
        order = order_by or self._default_order()
        return self.repository.query(where, [parent_id],
                                     columns=columns, order_by=order)

    def load_one(self, line_id: Any, parent_id: Any = None, *,
                 columns: str = '*') -> Optional[Dict[str, Any]]:
        """按主键读取一行；传 `parent_id` 时同时校验父键（越父返回 None）。"""
        where = 'id = ?'
        params: List[Any] = [line_id]
        if parent_id is not None:
            where += ' AND {0} = ?'.format(
                self.repository.column(self.parent_field))
            params.append(parent_id)
        rows = self.repository.query(where, params, columns=columns)
        return rows[0] if rows else None

    def next_sequence(self, parent_id: Any, *, step: Optional[int] = None,
                      numeric_only: bool = False) -> int:
        """下一个行序号；未声明序号字段时返回 0（调用方按主键排序）。

        步长缺省取 `document.line_sequence.step`（未声明 = 1）。
        `numeric_only` 供序号列存非数字历史值的域使用：先 CAST 再取 MAX，
        并跳过非数字值（等价于原 `line_no NOT GLOB '*[^0-9]*'` 口径）。
        """
        if not self.sequence_field:
            return 0
        column = self.repository.column(self.sequence_field)
        where = '{0} = ?'.format(self.repository.column(self.parent_field))
        increment = self.sequence_step if step is None else int(step)
        if numeric_only:
            # 非数字历史值在 Python 侧过滤（等价原 SQLite `NOT GLOB '*[^0-9]*'`），
            # 避免 SQLite 专有 GLOB 语法阻断 PG。
            rows = self.repository.query(where, [parent_id], columns=column)
            best = 0
            for row in rows:
                value = row.get(column) if hasattr(row, 'get') else None
                if value is None:
                    continue
                text = str(value)
                if not (text.isascii() and text.isdigit()):
                    continue
                best = max(best, int(text))
            return best + increment
        select = 'MAX({0}) AS max_seq'.format(column)
        rows = self.repository.query(where, [parent_id], columns=select)
        current = rows[0].get('max_seq') if rows else None
        try:
            return int(current or 0) + increment
        except (TypeError, ValueError):
            return 1

    # ------------------------------------------------------------------ 写
    def insert(self, parent_id: Any, rows: Seq, *,
               audit: bool = True) -> List[int]:
        """插入一至多行：自动补父键；行内未带序号时按当前最大值续号。"""
        prepared: List[Dict[str, Any]] = []
        sequence = self.next_sequence(parent_id) if self.sequence_field else 0
        for row in rows or ():
            values = dict(row or {})
            values[self.parent_field] = parent_id
            if self.sequence_field and self._blank(values.get(self.sequence_field)):
                values[self.sequence_field] = sequence
                sequence += 1
            prepared.append(values)
        if not prepared:
            return []
        if len(prepared) == 1:
            return [self.repository.insert(prepared[0], audit=audit)]
        return self.repository.batch_insert(prepared, audit=audit)

    # ------------------------------------------------------------------ 内部
    @staticmethod
    def _declared_step(profile: Any) -> int:
        """`document.line_sequence.step`；未声明 = 1（解析期已校验为正整数）。"""
        config = getattr(profile, 'line_sequence', None) or {}
        if not isinstance(config, Mapping):
            return 1
        try:
            step = int(config.get('step') or 1)
        except (TypeError, ValueError):
            return 1
        return step if step > 0 else 1

    def _default_order(self) -> str:
        if self.sequence_field:
            return '{0}, id'.format(self.repository.column(self.sequence_field))
        return 'id'

    @staticmethod
    def _blank(value: Any) -> bool:
        return value is None or (isinstance(value, str) and not value.strip())


__all__ = ['LineItems', 'LineItemsError']
