# -*- coding: utf-8 -*-
"""
过滤变体 API
参考 SAP Fiori SmartFilterBar 的变体管理功能
"""

from flask import Blueprint, request, jsonify
from meta.api._response_contract import error_response, ok, ok_message
import os
import json
import logging
from datetime import datetime

from meta.core.safe_connect import safe_connect_for_read, safe_connect_for_write
from meta.core.bo_framework import bo_framework
from meta.core.db_path import get_meta_db_path
from meta.core.tenant_sql_guard import tenant_condition

logger = logging.getLogger(__name__)

filter_variant_bp = Blueprint('filter_variant', __name__, url_prefix='/api/v1/filter-variants')

_db_path = None
# [V007.40 BUG-FIX] _init_table 一次性执行标志
# 背景: before_request 每次请求都调 _init_table → CREATE TABLE IF NOT EXISTS.
#       虽然 IF NOT EXISTS 是幂等的, 但 db 仍会执行 schema check + 写 db header
#       → 高频请求场景加重 mmap 视图失效风险.
# 修法: 加 _table_initialized 标志, 首次初始化后不再重复执行.
_table_initialized = False


def _get_db_path():
    global _db_path
    if _db_path is None:
        _db_path = get_meta_db_path()
    return _db_path


def _get_current_user_id():
    """获取当前用户ID"""
    from flask import g
    return getattr(g, 'user_id', None) or 1


def _is_admin():
    """检查是否为管理员"""
    from flask import g
    return getattr(g, 'is_admin', False)


def _execute_read_query(sql, params=()):
    """[V007.41] L0 只读查询

    用 safe_connect_for_read 统一入口, timeout + busy_timeout 已封装.
    """
    db_path = _get_db_path()
    with safe_connect_for_read(db_path) as conn:
        cursor = conn.cursor()
        cursor.execute(sql, params)
        rows = cursor.fetchall()
        return [dict(row) for row in rows]


def _execute_write_query(sql, params=()):
    """[V007.41] L0 写查询 (force_no_tx)

    [BUG-FIX 2026-11-09] 本函数每次开独立裸连接，外层 bo_framework.transaction()
    的 commit 作用在 datasource 自己的连接上，无法提交这里的写事务；若不在本函数内
    commit，连接关闭时 SQLite 会回滚 → 过滤变体写入静默丢失（列表永远为空）。
    因此必须在此显式 commit，恢复 V007.40 的持久化语义。
    """
    db_path = _get_db_path()
    with safe_connect_for_write(db_path, force_no_tx=True) as conn:
        cursor = conn.cursor()
        cursor.execute(sql, params)
        conn.commit()
        return cursor.lastrowid


# 兼容旧调用 (V007.40 接口). 内部根据 fetch 决定走 read 还是 write.
def _execute_query(sql, params=(), fetch=True):
    """[V007.41] 兼容旧调用, 内部拆分 read/write."""
    if fetch:
        return _execute_read_query(sql, params)
    return _execute_write_query(sql, params)


class _TenantProbe(object):
    """把裸 sqlite 连接包成 tenant_sql_guard 列探针需要的形状。"""

    def __init__(self, conn, db_path):
        self._conn = conn
        self._db_path = db_path

    def execute(self, sql):
        return self._conn.execute(sql)


def _tenant_condition():
    """filter_variants 的租户谓词。

    旧库 / 最小测试库没有 ``tenant_id`` 列时返回空，保持原行为；
    有列时返回 ``('tenant_id = ?', [tid])``。
    """
    db_path = _get_db_path()
    with safe_connect_for_read(db_path) as conn:
        return tenant_condition('filter_variants', _TenantProbe(conn, db_path))


def _init_table():
    """初始化过滤变体表

    [V007.40 BUG-FIX] 改成一次性执行
    背景: before_request 每次请求都调, 触发 CREATE TABLE IF NOT EXISTS.
          IF NOT EXISTS 是幂等的, 但 db 仍会执行 schema check + 写 db header.
    修法: 加 _table_initialized 标志, 首次初始化后不再重复执行.
    """
    global _table_initialized
    if _table_initialized:
        return
    sql = '''
    CREATE TABLE IF NOT EXISTS filter_variants (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        object_type TEXT NOT NULL,
        filters TEXT NOT NULL,
        user_id INTEGER,
        is_shared INTEGER DEFAULT 0,
        is_default INTEGER DEFAULT 0,
        created_at TEXT,
        updated_at TEXT,
        tenant_id INTEGER NOT NULL DEFAULT 1
    )
    '''
    with bo_framework.transaction() as txn:
        _execute_query(sql, fetch=False)

        _execute_query('CREATE INDEX IF NOT EXISTS idx_fv_user_obj ON filter_variants(user_id, object_type)', fetch=False)
        _execute_query('CREATE INDEX IF NOT EXISTS idx_fv_shared ON filter_variants(is_shared, object_type)', fetch=False)

    _table_initialized = True


@filter_variant_bp.before_request
def before_request():
    _init_table()


@filter_variant_bp.route('', methods=['GET'])
def list_variants():
    """获取过滤变体列表
    
    查询参数:
    - object_type: 对象类型（可选）
    - include_shared: 是否包含共享变体（默认true）
    """
    user_id = _get_current_user_id()
    object_type = request.args.get('object_type', '')
    include_shared = request.args.get('include_shared', 'true').lower() == 'true'
    
    sql = 'SELECT * FROM filter_variants WHERE 1=1'
    params = []
    tenant_sql, tenant_params = _tenant_condition()
    if tenant_sql:
        sql += ' AND ' + tenant_sql
        params.extend(tenant_params)
    
    if object_type:
        sql += ' AND object_type = ?'
        params.append(object_type)
    
    if include_shared:
        sql += ' AND (user_id = ? OR is_shared = 1)'
        params.append(user_id)
    else:
        sql += ' AND user_id = ?'
        params.append(user_id)
    
    sql += ' ORDER BY is_default DESC, updated_at DESC'
    
    variants = _execute_query(sql, params)
    
    for v in variants:
        v['is_shared'] = bool(v.get('is_shared', 0))
        v['is_default'] = bool(v.get('is_default', 0))
        if v.get('filters'):
            try:
                v['filters'] = json.loads(v['filters'])
            except:
                v['filters'] = {}
    
    return jsonify({
        'success': True,
        'data': variants
    })


@filter_variant_bp.route('/<int:variant_id>', methods=['GET'])
def get_variant(variant_id):
    """获取单个过滤变体"""
    user_id = _get_current_user_id()
    
    sql = 'SELECT * FROM filter_variants WHERE id = ? AND (user_id = ? OR is_shared = 1)'
    params = [variant_id, user_id]
    tenant_sql, tenant_params = _tenant_condition()
    if tenant_sql:
        sql += ' AND ' + tenant_sql
        params.extend(tenant_params)
    variant = _execute_query(sql, params)
    
    if not variant:
        return error_response('变体不存在或无权访问', status=404)
    
    variant = variant[0]
    variant['is_shared'] = bool(variant.get('is_shared', 0))
    variant['is_default'] = bool(variant.get('is_default', 0))
    if variant.get('filters'):
        try:
            variant['filters'] = json.loads(variant['filters'])
        except:
            variant['filters'] = {}
    
    return ok(variant)


@filter_variant_bp.route('', methods=['POST'])
def create_variant():
    """创建过滤变体
    
    请求体:
    - name: 变体名称
    - object_type: 对象类型
    - filters: 过滤条件
    - is_shared: 是否共享（默认false）
    - is_default: 是否默认（默认false）
    """
    data = request.get_json() or {}
    user_id = _get_current_user_id()
    
    name = data.get('name', '').strip()
    object_type = data.get('object_type', '')
    filters = data.get('filters', {})
    is_shared = 1 if data.get('is_shared', False) else 0
    is_default = 1 if data.get('is_default', False) else 0
    
    if not name:
        return error_response('变体名称不能为空')
    
    if not object_type:
        return error_response('对象类型不能为空')
    
    if is_shared and not _is_admin():
        return error_response('只有管理员可以创建共享变体', status=403)
    
    tenant_sql, tenant_params = _tenant_condition()

    # [V007.41 BUG-FIX] 用 bo_framework.transaction() 包裹, 根治 silent partial commit
    with bo_framework.transaction() as txn:
        if is_default:
            sql = 'UPDATE filter_variants SET is_default = 0 WHERE user_id = ? AND object_type = ?'
            params = [user_id, object_type]
            if tenant_sql:
                sql += ' AND ' + tenant_sql
                params.extend(tenant_params)
            _execute_query(sql, params, fetch=False)

        now = datetime.now().isoformat()
        columns = ['name', 'object_type', 'filters', 'user_id', 'is_shared',
                   'is_default', 'created_at', 'updated_at']
        values = [name, object_type, json.dumps(filters), user_id, is_shared,
                  is_default, now, now]
        if tenant_sql:
            columns.append('tenant_id')
            values.extend(tenant_params)
        sql = 'INSERT INTO filter_variants (%s) VALUES (%s)' % (
            ', '.join(columns), ', '.join('?' for _ in columns))
        variant_id = _execute_query(sql, values, fetch=False)

    return ok({
        'id': variant_id,
        'name': name,
        'object_type': object_type,
        'filters': filters,
        'is_shared': bool(is_shared),
        'is_default': bool(is_default)
    })


@filter_variant_bp.route('/<int:variant_id>', methods=['PUT'])
def update_variant(variant_id):
    """更新过滤变体"""
    data = request.get_json() or {}
    user_id = _get_current_user_id()
    
    tenant_sql, tenant_params = _tenant_condition()
    select_sql = 'SELECT * FROM filter_variants WHERE id = ? AND user_id = ?'
    select_params = [variant_id, user_id]
    if tenant_sql:
        select_sql += ' AND ' + tenant_sql
        select_params.extend(tenant_params)
    existing = _execute_query(select_sql, select_params)
    
    if not existing:
        return error_response('变体不存在或无权修改', status=404)
    
    existing = existing[0]
    name = data.get('name', existing['name']).strip()
    filters = data.get('filters', json.loads(existing['filters'] or '{}'))
    is_shared = 1 if data.get('is_shared', existing['is_shared']) else 0
    # [B21] 未显式传 is_default 时保留原默认标记，避免误清本人默认偏好
    is_default = 1 if data.get('is_default', existing['is_default']) else 0
    
    if is_shared and not _is_admin():
        return error_response('只有管理员可以创建共享变体', status=403)

    # [V007.41 BUG-FIX] 用 bo_framework.transaction() 包裹
    with bo_framework.transaction() as txn:
        if is_default:
            sql = 'UPDATE filter_variants SET is_default = 0 WHERE user_id = ? AND object_type = ?'
            params = [user_id, existing['object_type']]
            if tenant_sql:
                sql += ' AND ' + tenant_sql
                params.extend(tenant_params)
            _execute_query(sql, params, fetch=False)

        now = datetime.now().isoformat()
        sql = ('UPDATE filter_variants SET name = ?, filters = ?, is_shared = ?, '
               'is_default = ?, updated_at = ? WHERE id = ?')
        params = [name, json.dumps(filters), is_shared, is_default, now, variant_id]
        if tenant_sql:
            sql += ' AND ' + tenant_sql
            params.extend(tenant_params)
        _execute_query(sql, params, fetch=False)

    return ok({
        'id': variant_id,
        'name': name,
        'filters': filters,
        'is_shared': bool(is_shared),
        'is_default': bool(is_default)
    })


@filter_variant_bp.route('/<int:variant_id>', methods=['DELETE'])
def delete_variant(variant_id):
    """删除过滤变体"""
    user_id = _get_current_user_id()
    
    tenant_sql, tenant_params = _tenant_condition()
    select_sql = 'SELECT * FROM filter_variants WHERE id = ? AND user_id = ?'
    select_params = [variant_id, user_id]
    if tenant_sql:
        select_sql += ' AND ' + tenant_sql
        select_params.extend(tenant_params)
    existing = _execute_query(select_sql, select_params)
    
    if not existing:
        return error_response('变体不存在或无权删除', status=404)
    
    delete_sql = 'DELETE FROM filter_variants WHERE id = ?'
    delete_params = [variant_id]
    if tenant_sql:
        delete_sql += ' AND ' + tenant_sql
        delete_params.extend(tenant_params)
    with bo_framework.transaction() as txn:
        _execute_query(delete_sql, delete_params, fetch=False)
    
    return ok_message('变体已删除')


@filter_variant_bp.route('/<int:variant_id>/set-default', methods=['POST'])
def set_default_variant(variant_id):
    """设置默认变体"""
    user_id = _get_current_user_id()
    
    tenant_sql, tenant_params = _tenant_condition()
    # [B21] L3 个人偏好仅本人可写：共享变体只读，不能设默认（否则会改写
    # 他人的 is_default 行），仅允许操作 user_id = 当前用户的变体。
    select_sql = ('SELECT * FROM filter_variants '
                  'WHERE id = ? AND user_id = ?')
    select_params = [variant_id, user_id]
    if tenant_sql:
        select_sql += ' AND ' + tenant_sql
        select_params.extend(tenant_params)
    existing = _execute_query(select_sql, select_params)
    
    if not existing:
        return error_response('变体不存在或无权修改', status=404)
    
    existing = existing[0]

    # [V007.41 BUG-FIX] 用 bo_framework.transaction() 包裹
    with bo_framework.transaction() as txn:
        sql = 'UPDATE filter_variants SET is_default = 0 WHERE user_id = ? AND object_type = ?'
        params = [user_id, existing['object_type']]
        if tenant_sql:
            sql += ' AND ' + tenant_sql
            params.extend(tenant_params)
        _execute_query(sql, params, fetch=False)

        sql = 'UPDATE filter_variants SET is_default = 1 WHERE id = ? AND user_id = ?'
        params = [variant_id, user_id]
        if tenant_sql:
            sql += ' AND ' + tenant_sql
            params.extend(tenant_params)
        _execute_query(sql, params, fetch=False)

    return ok_message('已设置为默认变体')
