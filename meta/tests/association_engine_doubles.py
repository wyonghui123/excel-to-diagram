# -*- coding: utf-8 -*-
"""AssociationEngine 真实 SQL 场景测试的数据源替身（内存 sqlite + 造数）。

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
import sqlite3

from meta.tests.labor_costing_doubles import DictDS

_DDL = (
    'CREATE TABLE biz_orders ('
    'id INTEGER PRIMARY KEY, code TEXT, name TEXT, role_id INTEGER)',
    'CREATE TABLE sys_roles ('
    'id INTEGER PRIMARY KEY, name TEXT, code TEXT, created_at TEXT)',
    'CREATE TABLE order_roles ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, order_id INTEGER, role_id INTEGER, '
    'sort_order INTEGER)',
    'CREATE TABLE order_lines ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, order_id INTEGER, line_no INTEGER, '
    'amount REAL, memo TEXT)',
    # 角色的第二组多对多（用于 computed count：menus_count 过滤/排序）
    'CREATE TABLE role_menus ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, role_id INTEGER, menu_id INTEGER)',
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


def association_db():
    """建库 + 造数，返回与生产 ds 同形的 DictDS。"""
    conn = sqlite3.connect(':memory:')
    for ddl in _DDL:
        conn.execute(ddl)
    conn.executemany(
        'INSERT INTO biz_orders (id, code, name, role_id) VALUES (?,?,?,?)', _ORDERS)
    conn.executemany(
        'INSERT INTO sys_roles (id, name, code, created_at) VALUES (?,?,?,?)', _ROLES)
    conn.executemany(
        'INSERT INTO order_roles (order_id, role_id, sort_order) VALUES (?,?,?)',
        _ORDER_ROLES)
    conn.executemany(
        'INSERT INTO order_lines (id, order_id, line_no, amount, memo) '
        'VALUES (?,?,?,?,?)', _ORDER_LINES)
    conn.executemany(
        'INSERT INTO role_menus (role_id, menu_id) VALUES (?,?)', _ROLE_MENUS)
    conn.commit()
    return DictDS(conn)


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
