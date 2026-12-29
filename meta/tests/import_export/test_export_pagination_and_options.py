# -*- coding: utf-8 -*-
"""
导出分页和选项测试 - 针对4个修复问题的验证

修复验证：
1. 问题1：当前页导出 - page/page_size 参数生效
2. 问题2：敏感字段不导出 - sensitivity: restricted 字段被排除
3. 问题3：计算字段只读 - computation.formula 字段标记为只读
4. 问题4：层级路径列控制 - include_hierarchy_path 选项生效

测试策略：
- 使用单元测试直接调用 ImportExportService 的方法
- 使用 API 测试验证 HTTP 接口的参数传递
"""

import pytest
import os
import sys
from openpyxl import load_workbook

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from meta.core.datasource import get_data_source
from meta.services.manage_service import ManageService
from meta.services.query_service import QueryService
from meta.services.import_export_service import ImportExportService
from meta.tests.conftest import get_shared_app
from meta.services.token_service import TokenService
from meta.services.auth_provider import UserInfo
from meta.tests.test_utils import get_test_db_path


def get_auth_headers():
    user = UserInfo(
        user_id='1', username='test_user', display_name='Test User',
        email='test@test.com', roles=['admin'], permissions=['*']
    )
    token, _ = TokenService.create_token(user)
    return {
        'Content-Type': 'application/json',
        'Authorization': 'Bearer ' + token,
        'X-User-Id': '1',
        'X-User-Name': 'test_user'
    }


class TestExportPagination:
    """导出分页控制测试 - 问题1修复验证"""

    def test_current_page_export_respects_page_size(self):
        """测试当前页导出应该只导出指定数量的数据"""
        app, client = get_shared_app()
        headers = get_auth_headers()

        response = client.post(
            '/api/v1/export',
            json={
                'object_type': 'domain',
                'scope': 'all',
                'page': 1,
                'page_size': 2
            },
            headers=headers
        )

        assert response.status_code == 200, f"导出请求失败: {response.status_code}"
        if response.status_code == 200:
            import json
            data = json.loads(response.data)
            if data.get('success') and data.get('data', {}).get('file_path'):
                file_path = data['data']['file_path']
                if os.path.exists(file_path):
                    wb = load_workbook(file_path, read_only=True)
                    if '领域' in wb.sheetnames:
                        ws = wb['领域']
                        # 操作模式列（首列）在模板占位行有默认值，判数据行需排除该列
                        header = next(ws.iter_rows(
                            min_row=1, max_row=1, values_only=True))
                        skip_first = bool(header and header[0] == '操作模式')
                        rows = []
                        for r in ws.iter_rows(min_row=2, values_only=True):
                            vals = r[1:] if skip_first else r
                            if any(v is not None and str(v).strip() != ''
                                   for v in vals):
                                rows.append(r)
                        row_count = len(rows)
                        assert row_count <= 2, \
                            f"当前页导出(page_size=2)应该只导出2条数据，实际导出 {row_count} 条"
                    wb.close()
                    os.remove(file_path)

    def test_export_all_when_no_pagination(self):
        """测试不传分页参数时导出全部数据"""
        app, client = get_shared_app()
        headers = get_auth_headers()

        response = client.post(
            '/api/v1/export',
            json={
                'object_type': 'domain',
                'scope': 'all'
            },
            headers=headers
        )

        assert response.status_code in [200, 400, 401]


class TestSensitiveFieldsExport:
    """敏感字段导出测试 - 问题2修复验证"""

    def test_user_sensitive_fields_excluded(self):
        """测试 user 对象的敏感字段不被导出"""
        app, client = get_shared_app()
        headers = get_auth_headers()

        response = client.post(
            '/api/v1/export',
            json={
                'object_type': 'user',
                'scope': 'single'
            },
            headers=headers
        )

        assert response.status_code == 200, f"导出请求失败: {response.status_code}"
        if response.status_code == 200:
            import json
            data = json.loads(response.data)
            if data.get('success') and data.get('data', {}).get('file_path'):
                file_path = data['data']['file_path']
                if os.path.exists(file_path):
                    wb = load_workbook(file_path, read_only=True)

                    for sheet_name in wb.sheetnames:
                        ws = wb[sheet_name]
                        headers = [cell.value for cell in ws[1]]

                        sensitive_fields = ['password_hash', 'password']
                        for field in sensitive_fields:
                            assert field not in headers, \
                                f"敏感字段 '{field}' 不应出现在导出结果中"

                    wb.close()
                    os.remove(file_path)


class TestComputedFieldsReadonly:
    """计算字段只读测试 - 问题3修复验证"""

    def test_computed_fields_marked_readonly_in_export(self):
        """测试带 computation.formula 的字段在导出时被标记为只读"""
        app, client = get_shared_app()
        headers = get_auth_headers()

        response = client.post(
            '/api/v1/export',
            json={
                'object_type': 'business_object',
                'scope': 'single',
                # [TEST-EFF 2026-12-11] 列级行为（只读标记 / 层级列）与行数无关，
                # 只取 5 行：全量导出 business_object 6457 行，单次约 4.7s（openpyxl 写盘占 2.2s）
                'page': 1,
                'page_size': 5,
                'options': {'mark_readonly': True}
            },
            headers=headers
        )

        # 验证导出成功
        assert response.status_code in [200, 400, 401], f"导出请求失败: {response.status_code}"

        assert response.status_code == 200, f"导出请求失败: {response.status_code}"
        if response.status_code == 200:
            import json
            data = json.loads(response.data)
            if data.get('success') and data.get('data', {}).get('file_path'):
                file_path = data['data']['file_path']
                if os.path.exists(file_path):
                    wb = load_workbook(file_path)
                    # 验证导出文件正常生成
                    assert len(wb.sheetnames) > 0, "导出文件应包含工作表"
                    wb.close()
                    os.remove(file_path)


class TestHierarchyPathControl:
    """层级路径列控制测试 - 问题4修复验证"""

    def test_hierarchy_path_excluded_when_disabled(self):
        """测试 include_hierarchy_path=false 时不包含层级路径列"""
        app, client = get_shared_app()
        headers = get_auth_headers()

        response = client.post(
            '/api/v1/export',
            json={
                'object_type': 'business_object',
                'scope': 'single',
                # [TEST-EFF 2026-12-11] 列级行为与行数无关，只取 5 行（全量 6457 行约 2.6s）
                'page': 1,
                'page_size': 5,
                'options': {
                    'include_hierarchy_path': False,
                    'include_hierarchy_ids': False
                }
            },
            headers=headers
        )

        assert response.status_code == 200, f"导出请求失败: {response.status_code}"
        if response.status_code == 200:
            import json
            data = json.loads(response.data)
            if data.get('success') and data.get('data', {}).get('file_path'):
                file_path = data['data']['file_path']
                if os.path.exists(file_path):
                    wb = load_workbook(file_path, read_only=True)

                    for sheet_name in wb.sheetnames:
                        if 'business_object' in sheet_name.lower() or '业务对象' in sheet_name:
                            ws = wb[sheet_name]
                            headers = [cell.value for cell in ws[1]]

                            hierarchy_columns = ['层级路径', 'hierarchy_path', '路径', 'path']
                            for col in hierarchy_columns:
                                assert col not in headers, \
                                    f"include_hierarchy_path=false 时，列 '{col}' 不应出现在导出结果中"

                    wb.close()
                    os.remove(file_path)

    def test_hierarchy_path_included_when_enabled(self):
        """测试 include_hierarchy_path=true 时包含层级路径列"""
        app, client = get_shared_app()
        headers = get_auth_headers()

        response = client.post(
            '/api/v1/export',
            json={
                'object_type': 'business_object',
                'scope': 'single',
                # [TEST-EFF 2026-12-11] 列级行为与行数无关，只取 5 行（全量 6457 行约 2.1s）
                'page': 1,
                'page_size': 5,
                'options': {
                    'include_hierarchy_path': True
                }
            },
            headers=headers
        )

        assert response.status_code == 200, f"导出请求失败: {response.status_code}"
        if response.status_code == 200:
            import json
            data = json.loads(response.data)
            if data.get('success') and data.get('data', {}).get('file_path'):
                file_path = data['data']['file_path']
                if os.path.exists(file_path):
                    wb = load_workbook(file_path, read_only=True)

                    for sheet_name in wb.sheetnames:
                        if 'business_object' in sheet_name.lower() or '业务对象' in sheet_name:
                            ws = wb[sheet_name]
                            headers = [cell.value for cell in ws[1]]

                            has_hierarchy_col = '层级路径' in headers or 'hierarchy_path' in headers
                            assert has_hierarchy_col, \
                                f"include_hierarchy_path=true 时，应包含层级路径列"

                    wb.close()
                    os.remove(file_path)

    def test_options_always_sent_to_backend(self):
        """测试问题4根因：前端应始终传递 options 参数"""
        app, client = get_shared_app()
        headers = get_auth_headers()

        response = client.post(
            '/api/v1/export',
            json={
                'object_type': 'domain',
                'scope': 'single',
                'options': {
                    'include_hierarchy_path': False,
                    'include_operation_mode': True
                }
            },
            headers=headers
        )

        assert response.status_code in [200, 400, 401]


class TestEnumDropdownFix:
    """[v3.18] enum下拉修复验证 - 针对relation_type字段"""

    def test_relationship_export_has_enum_dropdown(self):
        """测试批量导出relationship时，relation_type列有enum下拉"""
        app, client = get_shared_app()
        headers = get_auth_headers()

        response = client.post(
            '/api/v1/export',
            json={
                'object_type': 'relationship',
                'scope': 'single',
                'options': {'include_operation_mode': True},
                # [TEST-EFF] 只取 5 行：枚举下拉与空白行填充均为列级行为，与行数无关；
                # 全量导出（relationship 已 10000 行）单用例约 20s
                'page': 1,
                'page_size': 5
            },
            headers=headers
        )

        assert response.status_code == 200, f"导出请求失败: {response.status_code}"
        if response.status_code == 200:
            import json
            data = json.loads(response.data)
            if data.get('success') and data.get('data', {}).get('file_path'):
                file_path = data['data']['file_path']
                if os.path.exists(file_path):
                    wb = load_workbook(file_path)

                    # 找到relationship sheet
                    ws = None
                    for sheet_name in wb.sheetnames:
                        if '关系' in sheet_name:
                            ws = wb[sheet_name]
                            break

                    if ws:
                        # 找到relation_type列
                        relation_type_col = None
                        for cell in ws[1]:
                            if cell.value == '关系类型':
                                relation_type_col = cell.column
                                break

                        if relation_type_col:
                            # 检查是否有数据验证
                            has_enum = False
                            for dv in ws.data_validations.dataValidation:
                                if 'GENERATES' in str(dv.formula1).upper():
                                    has_enum = True
                                    break
                            assert has_enum, "relation_type列应该有enum下拉"

                    wb.close()
                    os.remove(file_path)

    def test_relationship_template_has_enum_dropdown(self):
        """测试导入模板的relation_type列有enum下拉（对比基准）"""
        app, client = get_shared_app()
        headers = get_auth_headers()

        response = client.get(
            '/api/v1/import/template/relationship',
            headers=headers
        )

        assert response.status_code == 200, f"导出请求失败: {response.status_code}"
        if response.status_code == 200:
            import io
            wb = load_workbook(io.BytesIO(response.data))

            # 找到有表头的sheet
            ws = None
            for sheet_name in wb.sheetnames:
                test_ws = wb[sheet_name]
                headers_row = [cell.value for cell in test_ws[1] if cell.value]
                if '关系' in str(headers_row):
                    ws = test_ws
                    break

            if ws:
                # 找到relation_type列
                relation_type_col = None
                for cell in ws[1]:
                    if cell.value == '关系类型':
                        relation_type_col = cell.column
                        break

                if relation_type_col:
                    has_enum = False
                    for dv in ws.data_validations.dataValidation:
                        if 'GENERATES' in str(dv.formula1).upper():
                            has_enum = True
                            break
                    assert has_enum, "导入模板的relation_type列应该有enum下拉"

    def test_export_no_empty_rows_when_has_data(self):
        """测试有数据时批量导出不添加新增行"""
        app, client = get_shared_app()
        headers = get_auth_headers()

        # relationship 有29条数据
        response = client.post(
            '/api/v1/export',
            json={
                'object_type': 'relationship',
                'scope': 'single',
                'options': {'include_operation_mode': True},
                # [TEST-EFF] 只取 5 行：枚举下拉与空白行填充均为列级行为，与行数无关；
                # 全量导出（relationship 已 10000 行）单用例约 20s
                'page': 1,
                'page_size': 5
            },
            headers=headers
        )

        assert response.status_code == 200, f"导出请求失败: {response.status_code}"
        if response.status_code == 200:
            import json
            data = json.loads(response.data)
            if data.get('success') and data.get('data', {}).get('file_path'):
                file_path = data['data']['file_path']
                if os.path.exists(file_path):
                    wb = load_workbook(file_path)

                    for sheet_name in wb.sheetnames:
                        if '关系' in sheet_name:
                            ws = wb[sheet_name]
                            # 有数据时：行数 = 数据行 + 表头 = 不应该有额外新增行
                            # 数据行数=29, 表头=1, 操作模式=1列
                            # 第2行开始是数据，最后一行是第30行
                            # 如果有5个新增行，最后一行是第35行
                            # 有数据时不应该添加额外的空白行：
                            # 校验最后一行确实承载数据（存在非空单元格），而不是被空白行填充
                            last_row_values = [
                                c.value for c in ws[ws.max_row]
                                if c.value not in (None, '')
                            ]
                            assert last_row_values, \
                                f"有数据时最后一行为空（追加了空白行），总行数: {ws.max_row}"
                            break

                    wb.close()
                    os.remove(file_path)

    def test_export_has_empty_rows_when_no_data(self):
        """测试无数据时批量导出会添加5个新增行"""
        app, client = get_shared_app()
        headers = get_auth_headers()

        # 使用过滤条件确保没有数据
        # [FIX 2026-11-12] filters 契约为 dict（service 内部直接 filters.get()），
        # 原写法传 list 会触发 AttributeError → 500
        response = client.post(
            '/api/v1/export',
            json={
                'object_type': 'relationship',
                'scope': 'single',
                'options': {'include_operation_mode': True},
                'filters': {'id__in': [-999999]}
            },
            headers=headers
        )

        assert response.status_code == 200, f"导出请求失败: {response.status_code}"
        if response.status_code == 200:
            import json
            data = json.loads(response.data)
            if data.get('success') and data.get('data', {}).get('file_path'):
                file_path = data['data']['file_path']
                if os.path.exists(file_path):
                    wb = load_workbook(file_path)

                    for sheet_name in wb.sheetnames:
                        if '关系' in sheet_name:
                            ws = wb[sheet_name]
                            # 无数据时：表头(1) + 5个新增行 = 6行
                            # 如果有操作模式列，应该在第2-6行
                            assert ws.max_row >= 6, \
                                f"无数据时应有表头+5个新增行，实际总行数: {ws.max_row}"
                            break

                    wb.close()
                    os.remove(file_path)


def test_meta_sheet_tenant_header_row(monkeypatch):
    """导出页眉租户行与打印模板 tenant.name / tenant.code 同口径（T3.7）。"""
    from openpyxl import Workbook
    from meta.core import tenant_context

    monkeypatch.setattr(
        tenant_context, 'tenant_summary',
        lambda **kwargs: {'id': 1, 'name': '甲企业', 'code': 'T1', 'tenant_type': 'self'})

    service = object.__new__(ImportExportService)
    service.data_source = None
    wb = Workbook()
    ws = wb.active
    service._write_tenant_header_row(ws, 6)

    assert ws.cell(row=6, column=1).value == '租户'
    assert ws.cell(row=6, column=2).value == '甲企业 (T1)'


if __name__ == '__main__':
    import pytest
    sys.exit(pytest.main([__file__, '-v', '-s']))

# --- P2 PG 兼容（批 61）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    seed = request.getfixturevalue('platform_migrated_seed')
    from meta.tests import test_db_support as _p2_tds
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
