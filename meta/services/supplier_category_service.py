# -*- coding: utf-8 -*-
"""采购品类树服务（FR-P2-05 SC-R01~SC-R08）。

职责:
  - 品类新增/修改/移动/启用/停用/删除/子树 path 重建
  - 写保护: code 不可变、status 只能走 transitions、path 服务端派生
  - 树校验: 父品类存在且启用、禁止成环、深度上限（参数
    ``supplier.category.max_depth``，默认 4 级）

path 规则（D1）: ``parent.path + '/' + code``，根节点即 ``code``；
移动后由 :meth:`rebuild_subtree` 重算整棵子树（D2）。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, Optional

from meta.core.parameter_reader import read_parameter
from meta.core.state_action import apply_state

TABLE = 'supplier_categories'
OBJECT = 'supplier_category'

MAX_DEPTH_PARAM = 'supplier.category.max_depth'
DEFAULT_MAX_DEPTH = 4

CATEGORY_TYPES = ('direct', 'indirect', 'service', 'capex')

UPDATABLE_FIELDS = (
    'name',
    'parent_id',
    'category_type',
    'is_contract_required',
    'is_temporary_vendor_allowed',
    'category_manager_employee_id',
    'description',
)

#: 错误码（spec §6.3）
ERROR_NOT_FOUND = 'SUPPLIER_CATEGORY_NOT_FOUND'
ERROR_CODE_DUPLICATE = 'SUPPLIER_CATEGORY_CODE_DUPLICATE'
ERROR_CODE_IMMUTABLE = 'SUPPLIER_CATEGORY_CODE_IMMUTABLE'
ERROR_PARENT_NOT_FOUND = 'SUPPLIER_CATEGORY_PARENT_NOT_FOUND'
ERROR_PARENT_INACTIVE = 'SUPPLIER_CATEGORY_PARENT_INACTIVE'
ERROR_CYCLE = 'SUPPLIER_CATEGORY_CYCLE'
ERROR_DEPTH_EXCEEDED = 'SUPPLIER_CATEGORY_DEPTH_EXCEEDED'
ERROR_HAS_CHILDREN = 'SUPPLIER_CATEGORY_HAS_CHILDREN'
ERROR_IN_USE = 'SUPPLIER_CATEGORY_IN_USE'
ERROR_PROTECTED_FIELD = 'SUPPLIER_CATEGORY_PROTECTED_FIELD'
ERROR_INVALID_FIELD = 'SUPPLIER_CATEGORY_INVALID_FIELD'


class SupplierCategoryError(ValueError):
    """采购品类业务校验错误（带稳定错误码）。"""

    def __init__(self, code: str, message: str, field_name: Optional[str] = None):
        super().__init__(message)
        self.code = code
        self.rule = code
        self.field_name = field_name


def _as_int(value: Any, default: Optional[int] = None) -> Optional[int]:
    if value in (None, ''):
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _as_bool(value: Any) -> int:
    if isinstance(value, str):
        return 1 if value.strip().lower() in ('1', 'true', 'yes', 'y', 'on') else 0
    return 1 if value else 0


class SupplierCategoryService:
    """采购品类树服务。"""

    def __init__(self, data_source):
        self.ds = data_source

    # ------------------------------------------------------------------ 读取
    def get(self, category_id: Any) -> Dict[str, Any]:
        row = self._load(category_id)
        return row

    def _load(self, category_id: Any) -> Dict[str, Any]:
        cid = _as_int(category_id)
        if cid is None:
            raise SupplierCategoryError(ERROR_NOT_FOUND, 'category_id 必填', 'id')
        rows = self.ds.query(
            'SELECT id, code, name, parent_id, path, status, category_type, '
            'is_contract_required, is_temporary_vendor_allowed, '
            'category_manager_employee_id, description '
            'FROM %s WHERE id = ?' % TABLE, [cid])
        if not rows:
            raise SupplierCategoryError(
                ERROR_NOT_FOUND, '采购品类 id=%s 不存在' % cid, 'id')
        return dict(rows[0])

    def _find_by_code(self, code: str) -> Optional[Dict[str, Any]]:
        rows = self.ds.query(
            'SELECT id, code FROM %s WHERE code = ?' % TABLE, [code])
        return dict(rows[0]) if rows else None

    def _max_depth(self) -> int:
        value = read_parameter(self.ds, MAX_DEPTH_PARAM, DEFAULT_MAX_DEPTH)
        depth = _as_int(value, DEFAULT_MAX_DEPTH)
        return max(1, depth or DEFAULT_MAX_DEPTH)

    def _subtree_height(self, category_id: int) -> int:
        """计算子树高度（含自身层数为 1，返回额外层数）。"""
        height = 0
        frontier = [int(category_id)]
        guard = 0
        while frontier and guard < 64:
            guard += 1
            placeholders = ','.join('?' for _ in frontier)
            rows = self.ds.query(
                'SELECT id FROM %s WHERE parent_id IN (%s)' % (TABLE, placeholders),
                list(frontier))
            frontier = [int(row['id']) for row in rows]
            if frontier:
                height += 1
        return height

    def _ancestor_depth(self, parent_id: Optional[int]) -> int:
        """父节点自身深度（根=1）；异常数据最多回溯 64 层。"""
        depth = 0
        current = parent_id
        guard = 0
        while current is not None and guard < 64:
            guard += 1
            rows = self.ds.query(
                'SELECT id, parent_id FROM %s WHERE id = ?' % TABLE, [current])
            if not rows:
                break
            depth += 1
            current = _as_int(rows[0]['parent_id'])
        return depth

    # ------------------------------------------------------------------ 校验
    def validate_parent(self, parent_id: Any, exclude_id: Any = None,
                        extra_depth: int = 0) -> Optional[Dict[str, Any]]:
        """校验父品类：存在、启用、非自身/后代、深度不超限。

        返回父节点行（根节点返回 None）。
        """
        pid = _as_int(parent_id)
        if pid is None:
            if 1 + extra_depth > self._max_depth():
                raise SupplierCategoryError(
                    ERROR_DEPTH_EXCEEDED,
                    '品类层级超过上限 %s' % self._max_depth(), 'parent_id')
            return None

        parent = self._load(pid)
        if parent.get('status') != 'active':
            raise SupplierCategoryError(
                ERROR_PARENT_INACTIVE, '父品类已停用，不能挂接', 'parent_id')

        exclude = _as_int(exclude_id)
        if exclude is not None:
            if pid == exclude:
                raise SupplierCategoryError(
                    ERROR_CYCLE, '不能把品类挂到自身', 'parent_id')
            current = _as_int(parent.get('parent_id'))
            guard = 0
            while current is not None and guard < 64:
                guard += 1
                if current == exclude:
                    raise SupplierCategoryError(
                        ERROR_CYCLE, '不能把品类挂到自己的后代', 'parent_id')
                rows = self.ds.query(
                    'SELECT parent_id FROM %s WHERE id = ?' % TABLE, [current])
                current = _as_int(rows[0]['parent_id']) if rows else None

        depth = self._ancestor_depth(pid) + 1 + extra_depth
        if depth > self._max_depth():
            raise SupplierCategoryError(
                ERROR_DEPTH_EXCEEDED,
                '品类层级超过上限 %s（当前 %s 级）'
                % (self._max_depth(), depth), 'parent_id')
        return parent

    def assert_deletable(self, category_id: Any) -> None:
        """删除前引用校验：子节点 / 供应商品类授权 / 物料组映射。"""
        cid = _as_int(category_id)
        if cid is None:
            raise SupplierCategoryError(ERROR_NOT_FOUND, 'category_id 必填', 'id')
        if self._count_reference(TABLE, 'parent_id', cid) > 0:
            raise SupplierCategoryError(
                ERROR_HAS_CHILDREN, '存在子品类，不能删除', 'parent_id')
        for table in ('vendor_categories', 'item_groups'):
            if self._count_reference(table, 'supplier_category_id', cid) > 0:
                raise SupplierCategoryError(
                    ERROR_IN_USE,
                    '品类已被 %s 引用，不能删除' % table,
                    'supplier_category_id')

    def _count_reference(self, table: str, column: str, value: int) -> int:
        try:
            rows = self.ds.query(
                'SELECT COUNT(*) AS cnt FROM %s WHERE %s = ?' % (table, column),
                [value])
        except Exception:  # noqa: BLE001 - 表尚未迁移时视为无引用
            return 0
        return int(rows[0]['cnt']) if rows else 0

    # ------------------------------------------------------------------ 写入
    def create(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        data = dict(payload or {})
        code = str(data.get('code') or '').strip()
        name = str(data.get('name') or '').strip()
        if not code:
            raise SupplierCategoryError(ERROR_INVALID_FIELD, 'code 必填', 'code')
        if not name:
            raise SupplierCategoryError(ERROR_INVALID_FIELD, 'name 必填', 'name')
        if self._find_by_code(code):
            raise SupplierCategoryError(
                ERROR_CODE_DUPLICATE, '品类编码 %s 已存在' % code, 'code')

        category_type = str(data.get('category_type') or 'direct').strip()
        if category_type not in CATEGORY_TYPES:
            raise SupplierCategoryError(
                ERROR_INVALID_FIELD, 'category_type 非法: %s' % category_type,
                'category_type')

        parent_id = _as_int(data.get('parent_id'))
        parent = self.validate_parent(parent_id)
        path = code if parent is None else '%s/%s' % (
            parent.get('path') or parent.get('code'), code)

        record = {
            'code': code,
            'name': name,
            'parent_id': parent_id,
            'path': path,
            'status': 'active',
            'category_type': category_type,
            'is_contract_required': _as_bool(data.get('is_contract_required')),
            'is_temporary_vendor_allowed': _as_bool(
                data.get('is_temporary_vendor_allowed', True)),
            'category_manager_employee_id': _as_int(
                data.get('category_manager_employee_id')),
            'description': data.get('description'),
            'created_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
        }
        new_id = self.ds.insert(TABLE, record)
        return self._load(new_id)

    def update(self, category_id: Any, payload: Dict[str, Any]) -> Dict[str, Any]:
        existing = self._load(category_id)
        cid = int(existing['id'])
        data = dict(payload or {})

        if 'code' in data and str(data.get('code') or '').strip() != existing['code']:
            raise SupplierCategoryError(
                ERROR_CODE_IMMUTABLE, '品类编码创建后不可修改', 'code')
        if 'status' in data and data.get('status') != existing['status']:
            raise SupplierCategoryError(
                ERROR_PROTECTED_FIELD,
                '状态只能通过启用/停用动作修改', 'status')

        fields: Dict[str, Any] = {}
        for key in UPDATABLE_FIELDS:
            if key not in data:
                continue
            if key == 'parent_id':
                continue
            if key == 'category_type':
                value = str(data.get(key) or '').strip()
                if value not in CATEGORY_TYPES:
                    raise SupplierCategoryError(
                        ERROR_INVALID_FIELD,
                        'category_type 非法: %s' % value, 'category_type')
                fields[key] = value
            elif key in ('is_contract_required', 'is_temporary_vendor_allowed'):
                fields[key] = _as_bool(data.get(key))
            elif key == 'category_manager_employee_id':
                fields[key] = _as_int(data.get(key))
            elif key == 'name':
                value = str(data.get(key) or '').strip()
                if not value:
                    raise SupplierCategoryError(
                        ERROR_INVALID_FIELD, 'name 必填', 'name')
                fields[key] = value
            else:
                fields[key] = data.get(key)

        parent_changed = False
        if 'parent_id' in data:
            new_parent_id = _as_int(data.get('parent_id'))
            parent_changed = new_parent_id != _as_int(existing.get('parent_id'))
            if parent_changed:
                parent = self.validate_parent(
                    new_parent_id, exclude_id=cid,
                    extra_depth=self._subtree_height(cid))
                new_path = existing['code'] if parent is None else '%s/%s' % (
                    parent.get('path') or parent.get('code'), existing['code'])
                fields['parent_id'] = new_parent_id
                fields['path'] = new_path

        if fields:
            columns = ', '.join('%s = ?' % key for key in fields)
            self.ds.execute(
                'UPDATE %s SET %s WHERE id = ?' % (TABLE, columns),
                list(fields.values()) + [cid])

        if parent_changed:
            self.rebuild_subtree(cid)
        return self._load(cid)

    def move(self, category_id: Any, new_parent_id: Any) -> Dict[str, Any]:
        """移动品类到新父节点并重建子树 path。"""
        return self.update(category_id, {'parent_id': new_parent_id})

    # ------------------------------------------------------------------ 状态
    def activate(self, category_id: Any) -> Dict[str, Any]:
        existing = self._load(category_id)
        if existing.get('parent_id') is not None:
            parent = self._load(existing['parent_id'])
            if parent.get('status') != 'active':
                raise SupplierCategoryError(
                    ERROR_PARENT_INACTIVE, '父品类已停用，不能启用', 'parent_id')
        return self._apply(existing, 'activate')

    def deactivate(self, category_id: Any) -> Dict[str, Any]:
        existing = self._load(category_id)
        cid = int(existing['id'])
        rows = self.ds.query(
            "SELECT COUNT(*) AS cnt FROM %s "
            "WHERE parent_id = ? AND status = 'active'" % TABLE, [cid])
        if rows and int(rows[0]['cnt']) > 0:
            raise SupplierCategoryError(
                ERROR_HAS_CHILDREN, '存在启用子品类，不能停用', 'parent_id')
        return self._apply(existing, 'deactivate')

    def _apply(self, existing: Dict[str, Any], action: str) -> Dict[str, Any]:
        cid = int(existing['id'])
        try:
            apply_state(
                self.ds, OBJECT, TABLE, action, cid,
                status_column='status',
                updated_at_column=None,
                record=existing)
        except Exception as exc:  # noqa: BLE001 - TransitionConflict 统一转为业务错误
            raise SupplierCategoryError(
                ERROR_PROTECTED_FIELD, str(exc), 'status') from exc
        return self._load(cid)

    # ------------------------------------------------------------------ 删除
    def delete(self, category_id: Any) -> bool:
        existing = self._load(category_id)
        cid = int(existing['id'])
        self.assert_deletable(cid)
        self.ds.execute('DELETE FROM %s WHERE id = ?' % TABLE, [cid])
        return True

    # ------------------------------------------------------------------ path
    def rebuild_subtree(self, category_id: Any) -> int:
        """按父节点 path 重算自身及全部后代 path，返回更新行数。"""
        cid = _as_int(category_id)
        if cid is None:
            return 0
        rows = self.ds.query(
            'SELECT id, code, parent_id, path FROM %s WHERE id = ?' % TABLE,
            [cid])
        if not rows:
            return 0
        node = dict(rows[0])
        self._write_path(node)
        count = 1
        frontier = [cid]
        guard = 0
        while frontier and guard < 64:
            guard += 1
            placeholders = ','.join('?' for _ in frontier)
            children = self.ds.query(
                'SELECT id, code, parent_id, path FROM %s '
                'WHERE parent_id IN (%s)' % (TABLE, placeholders),
                list(frontier))
            next_frontier = []
            for child in children:
                self._write_path(dict(child))
                count += 1
                next_frontier.append(int(child['id']))
            frontier = next_frontier
        return count

    def _write_path(self, node: Dict[str, Any]) -> None:
        parent_id = _as_int(node.get('parent_id'))
        if parent_id is None:
            path = node['code']
        else:
            rows = self.ds.query(
                'SELECT path, code FROM %s WHERE id = ?' % TABLE, [parent_id])
            if not rows:
                path = node['code']
            else:
                base = rows[0]['path'] or rows[0]['code']
                path = '%s/%s' % (base, node['code'])
        if path != node.get('path'):
            self.ds.execute(
                'UPDATE %s SET path = ? WHERE id = ?' % TABLE,
                [path, node['id']])

    # ------------------------------------------------------------------ 派生钩子
    @staticmethod
    def derive_path(data_source, data: Dict[str, Any]) -> Dict[str, Any]:
        """ComputedFieldHandler 钩子：写前派生 path（支持只传增量字段）。"""
        merged = dict(data or {})
        cid = _as_int(merged.get('id'))
        if cid is not None:
            rows = data_source.query(
                'SELECT code, parent_id FROM %s WHERE id = ?' % TABLE, [cid])
            if rows:
                for key in ('code', 'parent_id'):
                    if key not in merged:
                        merged[key] = rows[0][key]
        code = str(merged.get('code') or '').strip()
        if not code:
            return merged
        parent_id = _as_int(merged.get('parent_id'))
        if parent_id is None:
            merged['path'] = code
            return merged
        rows = data_source.query(
            'SELECT path, code FROM %s WHERE id = ?' % TABLE, [parent_id])
        if not rows:
            return merged
        base = rows[0]['path'] or rows[0]['code']
        merged['path'] = '%s/%s' % (base, code)
        return merged