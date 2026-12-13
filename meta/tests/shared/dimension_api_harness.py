# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 共享测试脚手架，本文件含维度 API 测试库的最小 DDL 与种子数据
"""[v5.45 T1] 维度权限 API 测试脚手架（去重）

`test_management_dimension_api.py` 与 `test_permission_dimension_api.py`
原先各自复制了一整套脚手架（`MockDataSource`、约 110 行 DDL、seed、
`_setup_engine`、class 级 fixture）：5 行重复块 326 个、文本相似度 91.5%。
两者用例本身不同——前者测 `management_dimension_api`（`roles.role_id`），
后者测 `permission_dimension_api`（`permission_sets.permission_set_id`）——
所以这里只收敛脚手架，用例全部保留。

用法：

    @pytest.fixture(scope='class')
    def mgmt_dimension_client():
        with dimension_client(
            api_module='meta.api.management_dimension_api',
            register=register_management_dimension_apis,
            engine_cls=ManagementDimensionEngine,
            subject_table='roles',
            subject_column='role_id',
        ) as ctx:
            yield ctx
"""

from __future__ import annotations

import contextlib
import importlib
import os
import sqlite3
import tempfile

from flask import Flask


class MockDataSource:
    """最小数据源：只需 execute(sql, params) / close()，够维度引擎与 API 使用。"""

    def __init__(self, db_path):
        self.db_path = db_path
        self.conn = sqlite3.connect(db_path)
        self.conn.row_factory = sqlite3.Row

    def execute(self, sql, params=None):
        cursor = self.conn.cursor()
        if params:
            cursor.execute(sql, params)
        else:
            cursor.execute(sql)
        self.conn.commit()
        return cursor

    def close(self):
        self.conn.close()


_COMMON_DDL = (
    """
        CREATE TABLE IF NOT EXISTS products (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            code TEXT
        )
    """,
    """
        CREATE TABLE IF NOT EXISTS versions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            product_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            code TEXT,
            FOREIGN KEY (product_id) REFERENCES products(id)
        )
    """,
    """
        CREATE TABLE IF NOT EXISTS domains (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            version_id INTEGER NOT NULL,
            domain_name TEXT NOT NULL,
            code TEXT NOT NULL,
            FOREIGN KEY (version_id) REFERENCES versions(id)
        )
    """,
    """
        CREATE TABLE IF NOT EXISTS sub_domains (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            domain_id INTEGER NOT NULL,
            sub_domain_name TEXT NOT NULL,
            code TEXT NOT NULL,
            FOREIGN KEY (domain_id) REFERENCES domains(id)
        )
    """,
    """
        CREATE TABLE IF NOT EXISTS service_modules (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sub_domain_id INTEGER NOT NULL,
            module_name TEXT NOT NULL,
            code TEXT NOT NULL,
            FOREIGN KEY (sub_domain_id) REFERENCES sub_domains(id)
        )
    """,
    """
        CREATE TABLE IF NOT EXISTS business_objects (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            service_module_id INTEGER NOT NULL,
            object_name TEXT NOT NULL,
            code TEXT NOT NULL,
            FOREIGN KEY (service_module_id) REFERENCES service_modules(id)
        )
    """,
)


def create_dimension_schema(ds, *, subject_table='roles', subject_column='role_id'):
    """建维度 API 测试库：公共六表 + 权限主体表 + permission_rules。

    `subject_table`/`subject_column` 是两套 API 的唯一差异：
    management 域用 `roles.role_id`，permission 域用
    `permission_sets.permission_set_id`（v138 角色退役后改名）。
    """
    for sql in _COMMON_DDL:
        ds.execute(sql)
    ds.execute(f"""
        CREATE TABLE IF NOT EXISTS {subject_table} (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            code TEXT NOT NULL
        )
    """)
    ds.execute(f"""
        CREATE TABLE IF NOT EXISTS permission_rules (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            {subject_column} INTEGER NOT NULL,
            resource_type TEXT NOT NULL,
            condition TEXT NOT NULL,
            permission_level TEXT NOT NULL DEFAULT 'read',
            is_denied INTEGER DEFAULT 0,
            inherit_to_children INTEGER DEFAULT 1,
            propagate_to_parents INTEGER DEFAULT 1,
            analysis_mode TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            created_by INTEGER,
            updated_at TEXT,
            FOREIGN KEY ({subject_column}) REFERENCES {subject_table}(id)
        )
    """)


def seed_dimension_data(ds, *, subject_table='roles', subject_column='role_id'):
    """写入两套 API 共用的种子数据（产品/版本/域/子域/模块/对象/权限主体/一条规则）。"""
    ds.execute("INSERT INTO products (id, name, code) VALUES (1, '产品A', 'PROD_A')")
    ds.execute("INSERT INTO versions (id, product_id, name, code) VALUES (1, 1, 'V1.0', 'V1')")
    ds.execute("INSERT INTO domains (id, version_id, domain_name, code) VALUES (1, 1, '供应链', 'SUPPLY_CHAIN')")
    ds.execute("INSERT INTO domains (id, version_id, domain_name, code) VALUES (2, 1, '财务', 'FINANCE')")
    ds.execute("INSERT INTO sub_domains (id, domain_id, sub_domain_name, code) VALUES (1, 1, '采购管理', 'PROCUREMENT')")
    ds.execute("INSERT INTO sub_domains (id, domain_id, sub_domain_name, code) VALUES (2, 1, '库存管理', 'INVENTORY')")
    ds.execute("INSERT INTO service_modules (id, sub_domain_id, module_name, code) VALUES (1, 1, '采购订单', 'PO')")
    ds.execute("INSERT INTO business_objects (id, service_module_id, object_name, code) VALUES (1, 1, '采购订单头', 'PO_HEADER')")
    ds.execute(f"INSERT INTO {subject_table} (id, name, code) VALUES (1, '供应链管理员', 'SUPPLY_CHAIN_ADMIN')")
    ds.execute(f"""
        INSERT INTO permission_rules
        ({subject_column}, resource_type, condition, permission_level, is_denied, inherit_to_children, propagate_to_parents)
        VALUES (1, 'domain', 'id = 1', 'write', 0, 1, 1)
    """)


@contextlib.contextmanager
def dimension_client(*, api_module, register, engine_cls, subject_table='roles', subject_column='role_id'):
    """起一个只注册维度 API 的 Flask app，返回 `(client, ds)`。

    同时把 `api_module._data_source` / `api_module._engine` 指向临时库，
    与原测试脚手架的注入方式保持一致；退出时关库、删临时文件、还原 FLASK_ENV。
    """
    os.environ['FLASK_ENV'] = 'testing'

    db_fd, db_path = tempfile.mkstemp(suffix='.db')
    ds = MockDataSource(db_path)
    create_dimension_schema(ds, subject_table=subject_table, subject_column=subject_column)
    seed_dimension_data(ds, subject_table=subject_table, subject_column=subject_column)

    app = Flask(__name__)
    app.config['TESTING'] = True
    app.config['SECRET_KEY'] = 'test-secret-key'

    module = importlib.import_module(api_module)
    module._data_source = ds
    module._engine = engine_cls(ds, ttl_seconds=300)

    register(app)
    client = app.test_client()

    try:
        yield client, ds
    finally:
        ds.close()
        os.close(db_fd)
        os.unlink(db_path)
        os.environ.pop('FLASK_ENV', None)