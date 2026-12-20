# -*- coding: utf-8 -*-
"""导入导出测试拆分后共用的模块级辅助函数。

从 meta/tests/test_import_export_api.py 抽出，供以下三个文件共用：
- test_import_export_export_api.py
- test_import_export_import_api.py
- test_import_export_structure_api.py
"""

import json
import os
import sys
import tempfile
from datetime import datetime

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
sys.path.insert(0, _PROJECT_ROOT)

from meta.core.datasource import get_data_source
from meta.tests.test_utils import get_test_db_path


def _first_existing_version_id() -> int:
    """取真实存在的版本 id，测试库为空时补一条基线产品 + 版本。

    [2026-11-07] 测试库数据会被重建（当前 versions 从 id=3 起），不再保证
    version_id=1 存在；硬编码 1 会让上下文/关系导出类用例拿不到任何数据。
    [2026-11-19] version_id 已有 value_help 校验，空表时回退 1 会直接创建失败，
    因此改为按需补基线数据。
    """
    from meta.core import db_backends as _db
    from meta.tests import test_db_support as _tds
    is_pg = _db.resolve_test_backend() == _db.BACKEND_PG
    if is_pg:
        # [P2 批 56] PG 后端：使用会话种子绑定的平台数据源（禁止回落 SQLite）
        from meta.core.datasource import get_platform_data_source
        ds = get_platform_data_source()
    else:
        _tds.require_sqlite_scaffold(
            'meta.tests.shared.import_export_helpers::_first_existing_version_id')
        ds = get_data_source('sqlite', database=get_test_db_path())
    row = ds.execute("SELECT id FROM versions ORDER BY id LIMIT 1").fetchone()
    if not row:
        now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        bool_true = 'TRUE' if is_pg else '1'
        # 用 INSERT OR IGNORE：同一测试进程内多次调用 / 并发初始化不应冲突
        if is_pg:
            # PG 模板 products.tenant_id 默认值读取 app.tenant_id GUC，显式给默认租户
            ds.execute(
                "INSERT OR IGNORE INTO products "
                "(name, code, description, is_active, tenant_id, created_at, created_by) "
                "VALUES ('测试产品', 'TEST_PRODUCT', '', TRUE, 1, ?, 'system')", [now])
        else:
            ds.execute(
                "INSERT OR IGNORE INTO products "
                "(name, code, description, is_active, created_at, created_by) "
                "VALUES ('测试产品', 'TEST_PRODUCT', '', 1, ?, 'system')", [now])
        product = ds.execute(
            "SELECT id FROM products WHERE code = 'TEST_PRODUCT' LIMIT 1").fetchone()
        product_id = product[0] if not isinstance(product, dict) else product['id']
        ds.execute(
            "INSERT OR IGNORE INTO versions "
            "(product_id, name, description, is_current, visibility, "
            " created_at, created_by) "
            "VALUES (?, 'v1.0', '测试基线版本', %s, 'public', ?, 'system')"
            % bool_true, [product_id, now])
        row = ds.execute("SELECT id FROM versions ORDER BY id LIMIT 1").fetchone()
    return row[0] if not isinstance(row, dict) else row['id']


def _do_export(client, headers, object_type='domain', scope='cascade',
               filters=None, options=None):
    """辅助函数：调用导出 API 并返回 (file_path, wb) 或 (None, None)"""
    body = {
        'object_type': object_type,
        'scope': scope,
        'options': options or {
            'include_hierarchy_path': True,
            'include_hierarchy_ids': True,
            'include_metadata_sheet': True,
            'include_child_objects': True,
            'include_operation_mode': True,
        }
    }
    if filters:
        body['filters'] = filters

    resp = client.post(
        '/api/v1/export',
        data=json.dumps(body),
        headers=headers
    )
    if resp.status_code != 200:
        return None, None

    data = json.loads(resp.data)
    if not data.get('success'):
        return None, None

    file_path = data.get('data', {}).get('file_path')
    if not file_path or not os.path.exists(file_path):
        return None, None

    from openpyxl import load_workbook
    wb = load_workbook(file_path)
    return file_path, wb


def _build_import_excel(wb, modifications=None):
    """从导出的 Workbook 构造导入文件

    Args:
        wb: 导出的 openpyxl Workbook
        modifications: dict，格式 {sheet_name: [(row_idx, col_idx, value), ...]}

    Returns:
        临时文件路径
    """
    modifications = modifications or {}
    for sheet_name, changes in modifications.items():
        if sheet_name not in wb.sheetnames:
            continue
        ws = wb[sheet_name]
        for row_idx, col_idx, value in changes:
            ws.cell(row=row_idx, column=col_idx, value=value)

    tmp = tempfile.NamedTemporaryFile(suffix='.xlsx', delete=False)
    wb.save(tmp.name)
    tmp.close()
    return tmp.name
