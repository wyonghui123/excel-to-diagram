# -*- coding: utf-8 -*-
"""AssociationEngine 真实 SQL 场景测试的数据源替身（后端无关 + 造数）。

[P2] 数据源由 test_db_support.make_ds 按当前测试后端创建
（sqlite → 临时库文件；pg → 每用例隔离 schema）；建表/播种按语句执行，
DDL 使用跨后端可翻译的 ``INTEGER PRIMARY KEY`` 写法（PG 适配器自动补自增触发器）。

放这里的理由：conftest 对 `test_*.py` 内的 raw SQL 会整文件 SKIP，
建表与造数必须留在非测试模块。

库形状（对齐关联引擎读取的三类落点）：

  biz_orders   源对象表（id / code / name / role_id  ← reference 的外键落点）
  sys_roles    目标对象表（id / name / code / created_at）
  order_roles  多对多中间表（order_id / role_id + 元数据列 sort_order）
  order_lines  组合子表（order_id 指向父对象）
  role_menus   角色的第二组多对多（menus_count computed 列的 COUNT 来源）

种子数据（订单 1 关联角色 10/11，订单 2 关联角色 12；订单 2 无 owner）：
  biz_orders:   1=订单A(role_id=10)  2=订单B(role_id=NULL)
  sys_roles:    10=管理员(admin,2026-01-05) 11=审核员(auditor,2026-03-10) 12=查看者(viewer,2026-06-01)
  order_roles:  (1,10,sort=1) (1,11,sort=2) (2,12,sort=3)
  role_menus:   角色 10 有 2 个菜单、11 有 0 个、12 有 1 个
  order_lines:  (id=1,order=1,line_no=1,amount=100,memo='首行')
                (id=2,order=1,line_no=2,amount=250,memo='赠品')
                (id=3,order=2,line_no=1,amount=9,  memo='补发')
"""
import tempfile
from pathlib import Path

from meta.tests import test_db_support as _tds
from meta.tests.test_db_support import _AdapterCompatConnection

_DDL = (
    'CREATE TABLE biz_orders ('
    'id INTEGER PRIMARY KEY, code TEXT, name TEXT, role_id INTEGER)',
    'CREATE TABLE sys_roles ('
    'id INTEGER PRIMARY KEY, name TEXT, code TEXT, created_at TEXT)',
    'CREATE TABLE order_roles ('
    'id INTEGER PRIMARY KEY, order_id INTEGER, role_id INTEGER, '
    'sort_order INTEGER)',
    'CREATE TABLE order_lines ('
    'id INTEGER PRIMARY KEY, order_id INTEGER, line_no INTEGER, '
    'amount REAL, memo TEXT)',
    # 角色的第二组多对多（用于 computed count：menus_count 过滤/排序）
    'CREATE TABLE role_menus ('
    'id INTEGER PRIMARY KEY, role_id INTEGER, menu_id INTEGER)',
)

_ORDERS = (
    (1, 'ORD-1', '订单A', 10),
    (2, 'ORD-2', '订单B', None),
)

_ROLES = (
    (10, '管理员', 'admin', '2026-01-05'),
    (11, '审核员', 'auditor', '2026-03-10'),
    (12, '查看者', 'viewer', '2026-06-01'),
)

_ORDER_ROLES = (
    (1, 10, 1),
    (1, 11, 2),
    (2, 12, 3),
)

_ORDER_LINES = (
    (1, 1, 1, 100.0, '首行'),
    (2, 1, 2, 250.0, '赠品'),
    (3, 2, 1, 9.0, '补发'),
)

#: 角色 10 有 2 个菜单、11 有 0 个、12 有 1 个
_ROLE_MENUS = (
    (10, 1),
    (10, 2),
    (12, 3),
)


class _DoublesDS:
    """适配器薄包装：对用例暴露 execute/query，并提供 ``.conn`` 兼容口。"""

    def __init__(self, adapter):
        self._adapter = adapter
        self.conn = _AdapterCompatConnection(adapter)

    def execute(self, sql, params=None):
        return self._adapter.execute(sql, params)

    def query(self, sql, params=None):
        return self._adapter.query(sql, params)

    def __getattr__(self, name):
        return getattr(self._adapter, name)


def association_db():
    """建库 + 造数，返回与生产 ds 同形的后端无关数据源替身。"""
    tmpdir = tempfile.mkdtemp(prefix='assoc_engine_')
    adapter = _tds.make_ds(Path(tmpdir), 'association_engine.db')
    for ddl in _DDL:
        adapter.execute(ddl)
    for row in _ORDERS:
        adapter.execute(
            'INSERT INTO biz_orders (id, code, name, role_id) VALUES (?,?,?,?)', row)
    for row in _ROLES:
        adapter.execute(
            'INSERT INTO sys_roles (id, name, code, created_at) VALUES (?,?,?,?)', row)
    for row in _ORDER_ROLES:
        adapter.execute(
            'INSERT INTO order_roles (order_id, role_id, sort_order) VALUES (?,?,?)', row)
    for row in _ORDER_LINES:
        adapter.execute(
            'INSERT INTO order_lines (id, order_id, line_no, amount, memo) '
            'VALUES (?,?,?,?,?)', row)
    for row in _ROLE_MENUS:
        adapter.execute(
            'INSERT INTO role_menus (role_id, menu_id) VALUES (?,?)', row)
    return _DoublesDS(adapter)


def role_ids(ds, order_id):
    """某订单在中间表里的角色 ID（升序，便于断言集合语义）。"""
    return [row['role_id'] for row in ds.query(
        'SELECT role_id FROM order_roles WHERE order_id = ? ORDER BY role_id',
        [order_id])]


def through_count(ds):
    """中间表总行数：用于验证幂等/拒绝分支没有偷偷写库。"""
    return ds.query('SELECT COUNT(*) AS n FROM order_roles')[0]['n']


def role_sort_order(ds, order_id, role_id):
    """中间表元数据列（associate 的 metadata_fields 默认值落点）。"""
    rows = ds.query(
        'SELECT sort_order FROM order_roles WHERE order_id = ? AND role_id = ?',
        [order_id, role_id])
    return rows[0]['sort_order'] if rows else None


def order_role_fk(ds, order_id):
    """源表上的 reference 外键值。"""
    rows = ds.query('SELECT role_id FROM biz_orders WHERE id = ?', [order_id])
    return rows[0]['role_id'] if rows else None


def line_owner(ds, line_id):
    """子表行当前指向的父对象。"""
    rows = ds.query('SELECT order_id FROM order_lines WHERE id = ?', [line_id])
    return rows[0]['order_id'] if rows else None
