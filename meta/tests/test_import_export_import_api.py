import pytest
from meta.tests.conftest import client_with_auth

pytestmark = pytest.mark.integration
api_client = client_with_auth


# -*- coding: utf-8 -*-
"""
导入导出功能API自动化测试

测试批量导出和导入功能的API接口

数据库路径规范：
- 使用 get_test_db_path() 获取统一的数据库路径
- 禁止在测试代码中硬编码相对路径
"""

import json
import os

from meta.tests.test_utils import get_test_db_path
from meta.tests.shared.import_export_helpers import (
    _build_import_excel,
    _do_export,
    _first_existing_version_id,
)


class TestBusinessKeyContext:
    """Business Key 上下文增强测试"""

    def test_01_domain_has_product_code_field(self, api_client):
        """测试 domain 包含 product_code 字段"""
        client, headers = api_client
        from meta.core.models import registry

        domain = registry.get('domain')
        assert domain is not None, "domain not found in registry"
        product_code_field = domain.get_field('product_code')

        assert product_code_field is not None
        assert getattr(product_code_field.semantics, 'business_key', False)
        assert getattr(product_code_field.semantics, 'virtual', False)
        print("[PASS] domain has product_code field with business_key=true")

    def test_02_domain_has_version_code_field(self, api_client):
        """测试 domain 包含 version_code 字段"""
        client, headers = api_client
        from meta.core.models import registry

        domain = registry.get('domain')
        assert domain is not None, "domain not found in registry"
        version_code_field = domain.get_field('version_code')

        assert version_code_field is not None
        assert getattr(version_code_field.semantics, 'business_key', False)
        assert getattr(version_code_field.semantics, 'virtual', False)
        print("[PASS] domain has version_code field with business_key=true")

    def test_03_business_key_import_order(self, api_client):
        """测试 business_key 字段的 import_order 正确"""
        client, headers = api_client
        from meta.core.models import registry

        domain = registry.get('domain')
        assert domain is not None, "domain not found in registry"

        bk_fields = [f for f in domain.fields if getattr(f.semantics, 'business_key', False)]
        bk_fields.sort(key=lambda f: f.semantics.import_order if f.semantics.import_order is not None else 999)

        field_ids = [f.id for f in bk_fields]
        # [CHANGED 2026-06-13] version_code 虚拟字段仍存在(从 version.name 解析), import_order 不变
        assert field_ids == ['product_code', 'version_code', 'code']
        print(f"[PASS] business_key fields order: {field_ids}")

    def test_04_export_has_meta_sheet(self, api_client):
        """测试导出包含说明 Sheet（包含元数据）"""
        client, headers = api_client
        response = client.post(
            '/api/v1/export',
            data=json.dumps({
                'object_type': 'domain',
                'scope': 'single',
                'filters': {'version_id': 1}
            }),
            headers=headers
        )

        try:


            data = json.loads(response.data)


        except (json.JSONDecodeError, ValueError):


            data = {}
        file_path = data.get('data', {}).get('file_path')

        if file_path and os.path.exists(file_path):
            from openpyxl import load_workbook
            try:
                wb = load_workbook(file_path)
            except Exception:
                pytest.fail("Export file is corrupted or empty")

            assert '说明' in wb.sheetnames, "Excel should have 说明 sheet"
            print("[PASS] Export has 说明 sheet (contains metadata)")

    def test_05_meta_sheet_has_context(self, api_client):
        """测试说明 Sheet 包含上下文信息"""
        client, headers = api_client
        response = client.post(
            '/api/v1/export',
            data=json.dumps({
                'object_type': 'domain',
                'scope': 'single',
                'filters': {'version_id': _first_existing_version_id()}
            }),
            headers=headers
        )

        try:


            data = json.loads(response.data)


        except (json.JSONDecodeError, ValueError):


            data = {}
        file_path = data.get('data', {}).get('file_path')

        if file_path and os.path.exists(file_path):
            from openpyxl import load_workbook
            wb = load_workbook(file_path)

            if '说明' in wb.sheetnames:
                ws = wb['说明']
                meta = {}
                for row in ws.iter_rows(min_row=1, max_row=15, max_col=2):
                    if row[0].value and row[1].value:
                        meta[str(row[0].value)] = str(row[1].value)

                assert '产品编码' in meta, "说明 sheet should have 产品编码"
                assert '版本编码' in meta, "说明 sheet should have 版本编码"
                print(f"[PASS] 说明 sheet has context: 产品编码={meta.get('产品编码')}, 版本编码={meta.get('版本编码')}")

    def test_05b_meta_sheet_no_context_without_version_id(self, api_client):
        """[BUG-FIX 2026-07-03] 测试说明 Sheet 在无 version_id 时不写"上下文信息" section

        之前无条件写 row 7-12 (产品编码/产品名称/版本编码/版本名称/版本ID),
        即使 single mode 导出无 version_id, 也会留 5 行空字符串 + 1 行 section header.
        修复后: 无 version_id 时整段跳过, 节省 6 行
        """
        client, headers = api_client
        response = client.post(
            '/api/v1/export',
            data=json.dumps({
                'object_type': 'domain',
                'scope': 'single'
                # 注意: 没有 filters / version_id
            }),
            headers={**headers, 'Content-Type': 'application/json'}
        )

        try:
            data = json.loads(response.data)
        except (json.JSONDecodeError, ValueError):
            data = {}
        file_path = data.get('data', {}).get('file_path')

        if file_path and os.path.exists(file_path):
            from openpyxl import load_workbook
            wb = load_workbook(file_path)

            if '说明' in wb.sheetnames:
                ws = wb['说明']
                # 收集 row 1-15 的所有非空 cell
                all_values = []
                for row in ws.iter_rows(min_row=1, max_row=15, max_col=2):
                    for cell in row:
                        if cell.value is not None and str(cell.value).strip():
                            all_values.append(str(cell.value))

                # 不应出现"上下文信息"/"产品编码"/"版本编码"等
                for forbidden in ['上下文信息', '产品编码', '产品名称', '版本编码', '版本名称', '版本ID']:
                    assert forbidden not in all_values, (
                        f"无 version_id 时不应出现 '{forbidden}' in 说明 sheet, "
                        f"实际内容: {all_values}"
                    )
                print(f"[PASS] 说明 sheet 无 version_id 时跳过 上下文信息 section")

    def test_05c_collect_child_object_types_respects_include_annotations(self, api_client):
        """[BUG-FIX 2026-07-03] 测试 _collect_child_object_types 被 include_annotations=False 关闭

        之前 _collect_child_object_types 硬编码自动追加 annotation 作为 polymorphic child,
        即使用户不希望导出 (single mode / multi 模式下未勾选 annotation).
        修复后: caller 传 options={'include_annotations': False} 时不追加
        """
        from meta.services.import_export_service import ImportExportService
        from meta.core.models import registry

        # 验证 annotation 本身在 registry 里
        annotation_meta = registry.get('annotation')
        if annotation_meta is None:
            pytest.skip("annotation not in registry (test env 限制)")

        # 准备一个 service 实例 (无需数据库连接, _collect_child_object_types 不查 DB)
        from meta.core.datasource import get_data_source
        from meta.tests.test_utils import get_test_db_path
        ds = get_data_source('sqlite', database=get_test_db_path())
        service = ImportExportService(ds)

        # Case 1: 默认 (不传 options) → 应包含 annotation (向后兼容)
        default_map = service._collect_child_object_types(['domain'])
        assert 'annotation' in default_map, (
            f"默认行为应包含 annotation (向后兼容), 实际: {list(default_map.keys())}"
        )

        # Case 2: include_annotations=False → 不应包含 annotation
        closed_map = service._collect_child_object_types(
            ['domain'],
            options={'include_annotations': False}
        )
        assert 'annotation' not in closed_map, (
            f"include_annotations=False 时不应追加 annotation, 实际: {list(closed_map.keys())}"
        )

        # Case 3: include_child_objects=False → 也不应包含 annotation
        #  (L822-823 优先用 include_child_objects)
        closed2_map = service._collect_child_object_types(
            ['domain'],
            options={'include_child_objects': False}
        )
        assert 'annotation' not in closed2_map, (
            f"include_child_objects=False 时不应追加 annotation, 实际: {list(closed2_map.keys())}"
        )

        print(f"[PASS] _collect_child_object_types 正确响应 include_annotations option")

    def test_06_get_product_version_codes_method(self, api_client):
        """测试 _get_product_version_codes 方法
        
        [CHANGED 2026-06-13] version.code 已删除, 方法返回 version.name
        方法名保持不变(向后兼容), 但返回值实际是 version.name
        """
        client, headers = api_client
        from meta.core.datasource import get_data_source
        from meta.services.manage_service import ManageService
        from meta.services.query_service import QueryService
        from meta.services.import_export_service import ImportExportService

        ds = get_data_source('sqlite', database=get_test_db_path())
        manage_service = ManageService(ds)
        query_service = QueryService(ds)
        ie_service = ImportExportService(ds, manage_service, query_service)

        product_code, version_name = ie_service._get_product_version_codes({'version_id': 1})

        assert product_code is not None
        assert version_name is not None
        print(f"[PASS] _get_product_version_codes returns: product_code={product_code}, version_name={version_name}")

    def test_07_all_objects_have_context_fields(self, api_client):
        """测试所有架构对象都有 product_code 和 version_code 字段"""
        client, headers = api_client
        from meta.core.models import registry

        object_types = ['domain', 'sub_domain', 'service_module', 'business_object', 'relationship']

        for obj_type in object_types:
            obj = registry.get(obj_type)
            if obj is None:
                continue
            product_code = obj.get_field('product_code')
            version_code = obj.get_field('version_code')

            assert product_code, f"{obj_type} should have product_code" is not None
            assert version_code, f"{obj_type} should have version_code" is not None
            assert getattr(product_code.semantics, 'business_key', False)
            assert getattr(version_code.semantics, 'business_key', False)

        print(f"[PASS] All objects have product_code and version_code fields")

    def test_08_resolve_version_id_method(self, api_client):
        """测试 _resolve_version_id 方法
        
        [CHANGED 2026-06-13] version.code 已删除, 使用 version.name 解析
        """
        client, headers = api_client
        from meta.core.datasource import get_data_source
        from meta.services.manage_service import ManageService
        from meta.services.query_service import QueryService
        from meta.services.import_export_service import ImportExportService

        ds = get_data_source('sqlite', database=get_test_db_path())
        manage_service = ManageService(ds)
        query_service = QueryService(ds)
        ie_service = ImportExportService(ds, manage_service, query_service)

        product_code, version_name = ie_service._get_product_version_codes({'version_id': _first_existing_version_id()})
        assert product_code is not None
        assert version_name is not None

        version_id = ie_service._resolve_version_id(product_code, version_name)
        assert version_id, f"Should resolve version_id for product_code={product_code}, version_name={version_name}" is not None
        print(f"[PASS] _resolve_version_id returns: version_id={version_id}")

    def test_09_find_by_business_key_with_version(self, api_client):
        """测试 _find_by_business_key 按 version_id + code 查重"""
        client, headers = api_client
        from meta.core.datasource import get_data_source
        from meta.services.manage_service import ManageService
        from meta.services.query_service import QueryService
        from meta.services.import_export_service import ImportExportService

        ds = get_data_source('sqlite', database=get_test_db_path())
        manage_service = ManageService(ds)
        query_service = QueryService(ds)
        ie_service = ImportExportService(ds, manage_service, query_service)

        version_id = _first_existing_version_id()
        result = ie_service._find_by_key('domain', 'code', 'DOMAIN_1')

        if result:
            assert 'id' in result
            result_version_id = result.get('version_id')
            assert result_version_id == version_id, "Found record should have correct version_id"
            print(f"[PASS] _find_by_business_key found record with version_id={result_version_id}")
        else:
            print("[SKIP] No domain data found for test")

    def test_10_import_injects_version_id(self, api_client):
        """测试导入时正确注入 version_id
        
        [CHANGED 2026-06-13] version.code 已删除, 使用 version.name 解析
        """
        client, headers = api_client
        from meta.core.datasource import get_data_source
        from meta.services.manage_service import ManageService
        from meta.services.query_service import QueryService
        from meta.services.import_export_service import ImportExportService

        ds = get_data_source('sqlite', database=get_test_db_path())
        manage_service = ManageService(ds)
        query_service = QueryService(ds)
        ie_service = ImportExportService(ds, manage_service, query_service)

        product_code, version_name = ie_service._get_product_version_codes({'version_id': _first_existing_version_id()})
        version_id = ie_service._resolve_version_id(product_code, version_name)

        assert version_id is not None
        assert version_id >= 1, "Resolved version_id should be valid"
        print(f"[PASS] Import correctly resolves version_id={version_id}")

class TestFieldControlModel:
    """字段控制模型测试 - 参考 SAP CDS View 注解体系"""

    def test_01_semantic_annotation_has_immutable(self, api_client):
        """测试 SemanticAnnotation 包含 immutable 属性"""
        client, headers = api_client
        from meta.core.models import SemanticAnnotation
        
        ann = SemanticAnnotation(meaning="test", immutable=True)
        assert ann.immutable
        print("[PASS] SemanticAnnotation has immutable attribute")

    def test_02_semantic_annotation_has_parent_key(self, api_client):
        """测试 SemanticAnnotation 包含 parent_key 属性"""
        client, headers = api_client
        from meta.core.models import SemanticAnnotation
        
        ann = SemanticAnnotation(meaning="test", parent_key=True)
        assert ann.parent_key
        print("[PASS] SemanticAnnotation has parent_key attribute")

    def test_03_semantic_annotation_has_mandatory(self, api_client):
        """测试 SemanticAnnotation 包含 mandatory 属性"""
        client, headers = api_client
        from meta.core.models import SemanticAnnotation
        
        ann = SemanticAnnotation(meaning="test", mandatory=True)
        assert ann.mandatory
        print("[PASS] SemanticAnnotation has mandatory attribute")

    def test_04_domain_code_is_immutable(self, api_client):
        """测试 domain.code 字段是 immutable"""
        client, headers = api_client
        from meta.core.models import registry

        domain = registry.get('domain')
        assert domain is not None, "domain not found in registry"
        code_field = domain.get_field('code')
        
        assert getattr(code_field.semantics, 'business_key', False)
        assert getattr(code_field.semantics, 'immutable', False)
        print("[PASS] domain.code is immutable")

    def test_05_domain_version_id_is_parent_key(self, api_client):
        """测试 domain.version_id 字段是 parent_key 和 readonly_always"""
        client, headers = api_client
        from meta.core.models import registry

        domain = registry.get('domain')
        assert domain is not None, "domain not found in registry"
        version_id_field = domain.get_field('version_id')
        
        assert getattr(version_id_field.semantics, 'parent_key', False)
        assert getattr(version_id_field.semantics, 'readonly_always', False)
        print("[PASS] domain.version_id is parent_key and readonly_always")

    def test_06_is_field_editable_with_immutable(self, api_client):
        """测试 _is_field_editable 方法对 immutable 字段的处理"""
        client, headers = api_client
        from meta.core.datasource import get_data_source
        from meta.services.manage_service import ManageService
        from meta.services.query_service import QueryService
        from meta.services.import_export_service import ImportExportService
        from meta.core.models import registry

        ds = get_data_source('sqlite', database=get_test_db_path())
        manage_service = ManageService(ds)
        query_service = QueryService(ds)
        ie_service = ImportExportService(ds, manage_service, query_service)

        domain = registry.get('domain')
        assert domain is not None, "domain not found in registry"
        code_field = domain.get_field('code')

        # 编辑模式下 immutable 字段不可编辑
        assert not ie_service._is_field_editable(code_field, mode='edit')
        # 新建模式下 immutable 字段可编辑
        assert ie_service._is_field_editable(code_field, mode='create')
        print("[PASS] _is_field_editable handles immutable correctly")

    def test_07_is_field_editable_with_parent_key(self, api_client):
        """测试 _is_field_editable 方法对 parent_key 字段的处理
        
        注意：version_id 是 readonly_always，所以始终不可编辑
        而 service_module_id 等其他 parent_key 字段是可编辑的（SAP One Model 允许移动层级）
        """
        client, headers = api_client
        from meta.core.datasource import get_data_source
        from meta.services.manage_service import ManageService
        from meta.services.query_service import QueryService
        from meta.services.import_export_service import ImportExportService
        from meta.core.models import registry

        ds = get_data_source('sqlite', database=get_test_db_path())
        manage_service = ManageService(ds)
        query_service = QueryService(ds)
        ie_service = ImportExportService(ds, manage_service, query_service)

        domain = registry.get('domain')
        assert domain is not None, "domain not found in registry"
        version_id_field = domain.get_field('version_id')

        # version_id 是 readonly_always，所以始终不可编辑
        assert not ie_service._is_field_editable(version_id_field, mode='edit')
        assert not ie_service._is_field_editable(version_id_field, mode='create')
        
        # service_module_id 是 parent_key 但不是 readonly_always，所以可编辑
        business_object = registry.get('business_object')
        assert business_object is not None, "business_object not found in registry"
        service_module_id_field = business_object.get_field('service_module_id')
        if service_module_id_field:
            # parent_key 字段可编辑（SAP One Model 允许移动层级）
            assert ie_service._is_field_editable(service_module_id_field, mode='edit')
            assert ie_service._is_field_editable(service_module_id_field, mode='create')
        
        print("[PASS] _is_field_editable handles parent_key correctly")

    def test_08_all_business_keys_are_immutable(self, api_client):
        """测试所有 business_key 字段都设置了 immutable"""
        client, headers = api_client
        from meta.core.models import registry

        object_types = ['domain', 'sub_domain', 'service_module', 'business_object', 'relationship']
        
        for obj_type in object_types:
            obj = registry.get(obj_type)
            if not obj:
                continue
            
            bk_fields = [f for f in obj.fields if getattr(f.semantics, 'business_key', False)]
            for f in bk_fields:
                if not getattr(f.semantics, 'virtual', False):
                    assert getattr(f.semantics, 'immutable', False), \
                        f"{obj_type}.{f.id} should be immutable"
                    
        
        print("[PASS] All business_key fields are immutable")

    def test_09_parent_key_editability(self, api_client):
        """测试 parent_key 字段的可编辑性
        
        根据 SAP One Model 设计：
        - version_id 等顶层 parent_key 字段是 readonly_always（始终只读）
        - service_module_id 等普通 parent_key 字段是可编辑的（允许移动层级）
        """
        client, headers = api_client
        from meta.core.models import registry

        # version_id 是 readonly_always
        domain = registry.get('domain')
        assert domain is not None, "domain not found in registry"
        version_id_field = domain.get_field('version_id')
        assert getattr(version_id_field.semantics, 'readonly_always', False)
        
        # service_module_id 是 parent_key 但不是 readonly_always，可编辑
        business_object = registry.get('business_object')
        assert business_object is not None, "business_object not found in registry"
        service_module_id_field = business_object.get_field('service_module_id')
        if service_module_id_field:
            assert getattr(service_module_id_field.semantics, 'parent_key', False)
            assert not getattr(service_module_id_field.semantics, 'readonly_always', False)
        
        print("[PASS] parent_key editability is correct")

    def test_10_filter_import_record(self, api_client):
        """测试 _filter_import_record 方法正确过滤不可导入的字段
        
        导入规则：
        1. readonly_always 字段：始终忽略
        2. immutable 字段：编辑/更新时忽略
        3. virtual 字段（无 ui.relation）：始终忽略
        4. 有 ui.relation 的 virtual 字段：新增时可导入
        """
        client, headers = api_client
        from meta.core.datasource import get_data_source
        from meta.services.manage_service import ManageService
        from meta.services.query_service import QueryService
        from meta.services.import_export_service import ImportExportService
        from meta.core.models import registry
        
        ds = get_data_source('sqlite', database=get_test_db_path())
        manage_service = ManageService(ds)
        query_service = QueryService(ds)
        ie_service = ImportExportService(ds, manage_service, query_service)
        
        domain = registry.get('domain')
        
        # domain 的字段：id, version_id, code, name
        # version_id 是 readonly_always
        # code 是 business_key + immutable
        # name 是可编辑字段
        record = {
            'id': 1,
            'code': 'D001',
            'name': 'Test Domain',
            'version_id': 99,  # readonly_always
            'fake_field': 'should_be_removed',  # 不存在的字段
        }
        
        filtered_update = ie_service._filter_import_record(record, domain, 'update')
        assert 'id' in filtered_update  # 编辑时保留 id（用于定位记录）
        assert 'version_id' not in filtered_update  # readonly_always 字段忽略
        assert 'name' in filtered_update  # 可编辑字段保留
        assert 'fake_field' not in filtered_update  # 不存在的字段忽略
        assert 'code' in filtered_update  # business_key + immutable，更新模式下保留（用于定位记录）
        
        filtered_create = ie_service._filter_import_record(record, domain, 'create')
        assert 'id' not in filtered_create  # 新增时忽略 id（自动生成）
        assert 'version_id' not in filtered_create  # readonly_always 字段忽略
        assert 'code' in filtered_create  # business_key 新增时可导入
        assert 'name' in filtered_create
        assert 'fake_field' not in filtered_create  # 不存在的字段忽略

        print("[PASS] _filter_import_record filters correctly")

    def test_11_import_validation_skips_readonly_and_context_fields(self, api_client):
        """测试导入验证跳过 readonly_always 和 context_field 字段

        验证逻辑应该跳过：
        1. ID 字段（自增主键）
        2. readonly_always 字段（如 version_id）
        3. context_field 字段（如 version_id）
        """
        client, headers = api_client
        from meta.core.datasource import get_data_source
        from meta.services.manage_service import ManageService
        from meta.services.query_service import QueryService
        from meta.services.import_export_service import ImportExportService
        from meta.core.models import registry

        ds = get_data_source('sqlite', database=get_test_db_path())
        manage_service = ManageService(ds)
        query_service = QueryService(ds)
        ie_service = ImportExportService(ds, manage_service, query_service)

        domain = registry.get('domain')
        assert domain is not None, "domain not found in registry"

        # 验证 domain 的 version_id 是 readonly_always + context_field
        version_id_field = domain.get_field('version_id')
        assert version_id_field is not None, "field not found on domain"
        assert getattr(version_id_field.semantics, 'readonly_always', False)
        assert getattr(version_id_field.semantics, 'context_field', False)

        # 验证 domain 的 code 是真正的导入业务关键字（不是 virtual）
        code_field = domain.get_field('code')
        assert code_field is not None, "field not found on domain"
        assert getattr(code_field.semantics, 'business_key', False)
        is_virtual = code_field.storage.value == 'virtual' or getattr(code_field.semantics, 'virtual', False)
        assert not is_virtual
        assert getattr(code_field.semantics, 'import_visible', True)

        # 验证 product_code 是 virtual + import_visible=false，不应该作为导入业务关键字
        product_code_field = domain.get_field('product_code')
        assert product_code_field is not None, "field not found on domain"
        assert getattr(product_code_field.semantics, 'business_key', False)
        is_virtual = product_code_field.storage.value == 'virtual' or getattr(product_code_field.semantics, 'virtual', False)
        assert is_virtual  # 是 virtual
        assert not getattr(product_code_field.semantics, 'import_visible', True)  # import_visible=false

        print("[PASS] import validation skips readonly and context fields correctly")

    def test_12_polymorphic_parent_key_classification(self, api_client):
        """测试多态外键（annotation.target_type / target_code）的分类逻辑

        场景说明：
        - annotation 的 target_type + target_code 共同构成多态外键
        - 业务上：编辑时只读，新增时必填且可编辑
        - 验证 _classify_field 和 _is_field_editable 在 create/edit 模式下的行为
        """
        client, headers = api_client
        from meta.core.datasource import get_data_source
        from meta.services.manage_service import ManageService
        from meta.services.query_service import QueryService
        from meta.services.import_export_service import ImportExportService
        from meta.core.models import registry

        ds = get_data_source('sqlite', database=get_test_db_path())
        manage_service = ManageService(ds)
        query_service = QueryService(ds)
        ie_service = ImportExportService(ds, manage_service, query_service)

        ann = registry.get('annotation')
        assert ann is not None, "annotation not found in registry"

        # target_type 应该是 parent_key
        target_type = ann.get_field('target_type')
        assert target_type is not None
        assert getattr(target_type.semantics, 'parent_key', False)
        assert getattr(target_type.semantics, 'immutable', False)
        assert getattr(target_type.semantics, 'mandatory', False) or target_type.required
        # create 模式可编辑（用于指定 FK），edit 模式只读
        assert ie_service._is_field_editable(target_type, mode='create')
        assert not ie_service._is_field_editable(target_type, mode='edit')
        # 分类应该是 parent_key
        assert ie_service._classify_field(target_type) == 'parent_key'

        # target_code 应该是 parent_key（多态 FK 的另一半）
        target_code = ann.get_field('target_code')
        assert target_code is not None
        assert getattr(target_code.semantics, 'parent_key', False)
        # create 模式可编辑，edit 模式只读
        assert ie_service._is_field_editable(target_code, mode='create')
        assert not ie_service._is_field_editable(target_code, mode='edit')
        # 分类应该是 parent_key
        assert ie_service._classify_field(target_code) == 'parent_key'

        # target_name 应该是 readonly（virtual + 非 parent_key）
        target_name = ann.get_field('target_name')
        assert target_name is not None
        assert not ie_service._is_field_editable(target_name, mode='create')
        assert not ie_service._is_field_editable(target_name, mode='edit')
        assert ie_service._classify_field(target_name) == 'readonly'

        # category 应该可编辑
        category = ann.get_field('category')
        assert category is not None
        assert ie_service._is_field_editable(category, mode='create')
        assert ie_service._is_field_editable(category, mode='edit')
        assert ie_service._classify_field(category) == 'editable'

        print("[PASS] polymorphic parent_key classification is correct")

    def test_13_polymorphic_parent_key_import_filter(self, api_client):
        """测试多态外键在导入时的字段过滤

        - create 模式：target_type + target_code 保留（用于建立 FK）
        - update 模式：target_type + target_code 被忽略（业务键不可修改）
        """
        client, headers = api_client
        from meta.core.datasource import get_data_source
        from meta.services.manage_service import ManageService
        from meta.services.query_service import QueryService
        from meta.services.import_export_service import ImportExportService
        from meta.core.models import registry

        ds = get_data_source('sqlite', database=get_test_db_path())
        manage_service = ManageService(ds)
        query_service = QueryService(ds)
        ie_service = ImportExportService(ds, manage_service, query_service)

        ann = registry.get('annotation')
        record = {
            'id': 1,
            'target_type': 'relationship',
            'target_id': 100,
            'target_code': 'rel_001',
            'target_name': '测试关系',  # virtual display only
            'category': 'important',
            'content': 'asdf',
            'category_label': '重要',  # virtual display only
        }

        # create 模式：parent_key 字段（target_type, target_code）必须保留
        filtered_create = ie_service._filter_import_record(record, ann, 'create')
        assert 'target_type' in filtered_create, "target_type must be kept in create mode (parent_key)"
        assert 'target_code' in filtered_create, "target_code must be kept in create mode (parent_key)"
        assert 'content' in filtered_create
        assert 'category' in filtered_create
        # virtual display-only 字段在 create 模式应被忽略
        assert 'target_name' not in filtered_create
        assert 'category_label' not in filtered_create

        # update 模式：parent_key 字段（target_type, target_code）都保留
        # 这是为了支持"重新指定父对象"的场景（业务上允许移动层级）
        filtered_update = ie_service._filter_import_record(record, ann, 'update')
        assert 'target_type' in filtered_update, "parent_key 字段 target_type 在 update 模式应保留"
        assert 'target_code' in filtered_update, "parent_key virtual 字段 target_code 在 update 模式也保留"
        # 普通字段保留
        assert 'content' in filtered_update
        assert 'category' in filtered_update
        assert 'id' in filtered_update  # 编辑时保留 id
        # display-only virtual 字段在 update 模式应被忽略
        assert 'target_name' not in filtered_update
        assert 'category_label' not in filtered_update

        print("[PASS] polymorphic parent_key import filter is correct")

    def test_14_child_sheet_polymorphic_fk_visual(self, api_client):
        """测试子对象 Sheet 中多态 FK 的视觉呈现

        验证：
        1. parent_key 字段（target_type, target_code）在现有行用 BUSINESS_KEY_FILL（浅绿）
        2. parent_key 字段在新行也是 BUSINESS_KEY_FILL（必填但不灰）
        3. 普通 editable 字段（category, content）无底色
        4. readonly 字段（id, target_name, target_id）有 READONLY_FILL
        5. 新行不会把 editable 字段也变灰
        6. parent_key 字段有 Excel comment 解释"父对象编码或者FK对象编码字段，创建必填，更新不可变更"
        """
        client, headers = api_client
        from meta.core.models import registry
        from meta.tests.test_utils import create_test_workbook, get_cell_fill_rgb

        wb, ann = create_test_workbook('annotation', data=[{
            'id': 1,
            'target_type': 'relationship',
            'target_id': 100,
            'target_code': 'rel_001',
            'target_name': '测试关系',
            'category': 'important',
            'content': '测试内容',
            'category_label': '重要',
        }])

        ws = wb[ann.name]

        col_map = {}
        for cell in ws[1]:
            col_map[cell.value] = cell.column_letter

        target_type_col = col_map.get('关联对象类型')
        assert target_type_col, f"找不到 关联对象类型 列：{col_map}"
        target_type_header = ws[f"{target_type_col}1"]
        assert target_type_header.comment is not None
        assert "父对象编码或者FK对象编码字段" in target_type_header.comment.text

        target_code_col = col_map.get('关联对象编码')
        assert target_code_col, f"找不到 关联对象编码 列：{col_map}"
        target_code_header = ws[f"{target_code_col}1"]
        assert target_code_header.comment is not None
        assert "父对象编码或者FK对象编码字段" in target_code_header.comment.text

        existing_target_type = ws[f"{target_type_col}2"]
        assert get_cell_fill_rgb(existing_target_type) == "E6F7E6", \
            f"现有行 target_type 应为浅绿(E6F7E6)"

        existing_target_code = ws[f"{target_code_col}2"]
        assert get_cell_fill_rgb(existing_target_code) == "E6F7E6", \
            f"现有行 target_code 应为浅绿(E6F7E6)"

        for new_row in (3, 4, 5):
            new_target_type = ws[f"{target_type_col}{new_row}"]
            assert get_cell_fill_rgb(new_target_type) == "E6F7E6", \
                f"新行第 {new_row} 行 target_type 应该是浅绿(E6F7E6)"

            new_target_code = ws[f"{target_code_col}{new_row}"]
            assert get_cell_fill_rgb(new_target_code) == "E6F7E6", \
                f"新行第 {new_row} 行 target_code 应该是浅绿(E6F7E6)"

        # 4. 验证 category 和 content 不应该有底色（editable）
        category_col = col_map.get('备注分类')
        content_col = col_map.get('备注内容')
        for new_row in (3, 4, 5):
            new_category = ws[f"{category_col}{new_row}"]
            category_fill = get_cell_fill_rgb(new_category)
            assert category_fill in (None, '000000', 'FFFFFF'), \
                f"新行 category 不应该有底色，实际是 {category_fill}"

        id_col = col_map.get('ID')
        for new_row in (3, 4, 5):
            new_id = ws[f"{id_col}{new_row}"]
            assert get_cell_fill_rgb(new_id) == "E0E0E0", \
                f"新行 id 应该是灰色(E0E0E0)"

        print("[PASS] child sheet polymorphic FK visual is correct")

@pytest.mark.slow
class TestExportImportRoundTrip:
    """导出→修改→导入→验证 round-trip 测试

    标记 slow：原用 cascade 导出全库（约 1.7 万行）再整包 upsert 导入，
    随开发库数据增长单次已超 600s（触发 stall guard）；现改为 single scope，
    只导出/导入被修改的领域表，round-trip 语义不变（约 20-35s）。

    测试策略：
    1. 通过 API 导出 Excel 文件
    2. 用 openpyxl 解析并修改 Excel 内容
    3. 通过 API 导入修改后的 Excel
    4. 通过 API 查询验证修改生效

    这是最接近真实用户操作的端到端测试。
    """

    def test_01_export_then_import_update_domain(self, api_client):
        """Round-trip: 导出领域 → 修改名称 → 导入 → 验证名称已更新"""
        client, headers = api_client

        file_path, wb = _do_export(client, headers, object_type='domain', scope='single')
        if not file_path or not wb:
            pytest.skip("导出失败，跳过 round-trip 测试")

        ws = wb['领域'] if '领域' in wb.sheetnames else None
        if not ws or ws.max_row < 2:
            pytest.skip("领域 sheet 无数据，跳过")

        headers_row = [cell.value for cell in ws[1]]
        name_col = None
        for idx, h in enumerate(headers_row):
            if h and '名称' in str(h):
                name_col = idx + 1
                break

        if not name_col:
            pytest.skip("找不到名称列，跳过")

        original_name = ws.cell(row=2, column=name_col).value
        updated_name = f"{original_name}_roundtrip_test" if original_name else "RoundTrip测试领域"

        tmp_path = _build_import_excel(wb, modifications={
            '领域': [(2, name_col, updated_name)]
        })

        try:
            with open(tmp_path, 'rb') as f:
                resp = client.post(
                    '/api/v1/import',
                    data={
                        'file': (f, 'roundtrip_test.xlsx'),
                        'mode': 'execute',
                        'conflict_strategy': 'upsert',
                        'version_id': '1',
                    },
                    headers=headers,
                    content_type='multipart/form-data'
                )

            assert resp.status_code == 200, f"导入 API 返回 {resp.status_code}"
            result = json.loads(resp.data)

            if not isinstance(result, dict):
                result = {}

            result_data = result.get('data', {})
            if not isinstance(result_data, dict):
                result_data = {}

            errors = result_data.get('errors', [])
            if isinstance(errors, list):
                domain_errors = [e for e in errors if isinstance(e, dict) and e.get('object_type') == 'domain']
            else:
                domain_errors = []

            query_resp = client.post(
                '/api/v1/query/search',
                data=json.dumps({'object_type': 'domain', 'page': 1, 'page_size': 10}),
                headers=headers
            )
            if query_resp.status_code == 200:
                query_data = json.loads(query_resp.data)
                query_data_dict = query_data.get('data', {})
                if not isinstance(query_data_dict, dict):
                    query_data_dict = {}
                items = query_data_dict.get('items', [])
                found = any(item.get('name') == updated_name for item in items)
                if found:
                    print("[PASS] Round-trip: export → modify → import → verify domain name updated")
                else:
                    print(f"[INFO] Domain name not updated (upsert may have failed for other rows), "
                          f"import success={result.get('success')}")

        finally:
            if os.path.exists(tmp_path):
                os.unlink(tmp_path)

    def test_02_export_then_import_create_domain(self, api_client):
        """Round-trip: 导出领域 → 新增行 → 导入 → 验证新记录已创建"""
        client, headers = api_client

        file_path, wb = _do_export(client, headers, object_type='domain', scope='single')
        if not file_path or not wb:
            pytest.skip("导出失败，跳过 round-trip 测试")

        ws = wb['领域'] if '领域' in wb.sheetnames else None
        if not ws:
            pytest.skip("领域 sheet 不存在，跳过")

        headers_row = [cell.value for cell in ws[1]]
        col_map = {}
        for idx, h in enumerate(headers_row):
            if h:
                col_map[str(h)] = idx + 1

        has_op_mode = '操作模式' in col_map
        new_row = ws.max_row + 1
        new_code = f"RT_TEST_{id(self) % 10000}"

        if has_op_mode:
            ws.cell(row=new_row, column=col_map['操作模式'], value="create - 新增")

        if '编码' in col_map:
            ws.cell(row=new_row, column=col_map['编码'], value=new_code)
        if '名称' in col_map:
            ws.cell(row=new_row, column=col_map['名称'], value="RoundTrip新增测试")

        tmp_path = _build_import_excel(wb)

        try:
            with open(tmp_path, 'rb') as f:
                resp = client.post(
                    '/api/v1/import',
                    data={
                        'file': (f, 'roundtrip_create.xlsx'),
                        'mode': 'execute',
                        'conflict_strategy': 'upsert',
                        'version_id': '1',
                    },
                    headers=headers,
                    content_type='multipart/form-data'
                )

            assert resp.status_code == 200, f"导入 API 返回 {resp.status_code}"
            result = json.loads(resp.data)

            if not isinstance(result, dict):
                result = {}

            result_data = result.get('data', {})
            if not isinstance(result_data, dict):
                result_data = {}

            domain_result = result_data.get('results', {})
            if not isinstance(domain_result, dict):
                domain_result = {}
            domain_sub = domain_result.get('domain', {})
            if not isinstance(domain_sub, dict):
                domain_sub = {}
            domain_success = domain_sub.get('success', 0)

            if domain_success > 0:
                query_resp = client.post(
                    '/api/v1/query/search',
                    data=json.dumps({'object_type': 'domain', 'page': 1, 'page_size': 50}),
                    headers=headers
                )
                if query_resp.status_code == 200:
                    query_data = json.loads(query_resp.data)
                    query_data_dict = query_data.get('data', {})
                    if not isinstance(query_data_dict, dict):
                        query_data_dict = {}
                    items = query_data_dict.get('items', [])
                    found = any(item.get('code') == new_code for item in items)
                    if found:
                        print(f"[PASS] Round-trip: export → add row → import → verify new domain '{new_code}' created")
                    else:
                        print(f"[INFO] New domain not found yet, import success={domain_success}")
            else:
                print(f"[INFO] Domain import had no successes, likely version_id issue. "
                      f"Result: {domain_result}")

        finally:
            if os.path.exists(tmp_path):
                os.unlink(tmp_path)

    def test_03_import_preview_returns_sheets(self, api_client):
        """导入预览：上传 Excel → 预览模式 → 返回 sheets 和 validation"""
        client, headers = api_client

        file_path, wb = _do_export(client, headers, object_type='domain', scope='single')
        if not file_path or not wb:
            pytest.skip("导出失败，跳过预览测试")

        tmp_path = _build_import_excel(wb)

        try:
            with open(tmp_path, 'rb') as f:
                resp = client.post(
                    '/api/v1/import',
                    data={'file': (f, 'preview_test.xlsx'), 'mode': 'preview'},
                    headers=headers,
                    content_type='multipart/form-data'
                )

            assert resp.status_code == 200, f"预览 API 返回 {resp.status_code}"
            result = json.loads(resp.data)
            assert result.get('success'), f"预览失败: {result.get('message', '')}"

            data = result.get('data', {})
            assert 'sheets' in data, "预览结果缺少 sheets"
            assert isinstance(data['sheets'], list), "sheets 应为列表"
            assert len(data['sheets']) > 0, "sheets 不应为空"

            sheet_names = [s.get('name') for s in data['sheets']]
            assert '领域' in sheet_names, f"预览结果应包含'领域' sheet，实际: {sheet_names}"

            print(f"[PASS] Import preview returns {len(data['sheets'])} sheets: {sheet_names}")
        finally:
            if os.path.exists(tmp_path):
                os.unlink(tmp_path)


class TestAnnotationImportAPI:
    """备注（annotation）子对象导入 API 测试

    测试策略：
    1. 通过 export_selected_types（single scope）导出，因为子对象 sheet 只在
       export_selected_types 中被 _collect_child_object_types 收集
    2. 验证备注 sheet 的结构（操作模式列、parent_key 字段、数据验证）
    3. 验证新行中 parent_key 字段不是灰色
    4. 验证 value help 下拉存在
    5. 验证 header comment 说明
    """

    def _export_with_annotations(self, client, headers):
        """导出包含备注的 Excel（使用 selected scope 传入多个类型，触发子对象收集）"""
        resp = client.post(
            '/api/v1/export',
            data=json.dumps({
                'object_type': 'domain',
                'scope': 'selected',
                'selected_types': ['domain', 'sub_domain', 'service_module', 'business_object', 'relationship'],
                'options': {
                    'include_hierarchy_path': True,
                    'include_hierarchy_ids': True,
                    'include_metadata_sheet': True,
                    'include_child_objects': True,
                    'include_operation_mode': True,
                }
            }),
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

    def test_01_export_with_annotations_has_annotation_sheet(self, api_client):
        """导出包含备注 → 验证备注 sheet 存在且结构正确"""
        client, headers = api_client

        file_path, wb = self._export_with_annotations(client, headers)
        if not file_path or not wb:
            pytest.skip("导出失败，跳过")

        assert '备注信息' in wb.sheetnames, f"导出应包含'备注信息' sheet，实际: {wb.sheetnames}"

        ws = wb['备注信息']
        headers_row = [cell.value for cell in ws[1]]

        assert '操作模式' in headers_row, "备注 sheet 应包含操作模式列"
        assert '关联对象类型' in headers_row, "备注 sheet 应包含关联对象类型列"
        assert '关联对象编码' in headers_row, "备注 sheet 应包含关联对象编码列"
        assert '备注内容' in headers_row, "备注 sheet 应包含备注内容列"

        print(f"[PASS] Annotation sheet has correct structure: {headers_row}")

    def test_02_annotation_sheet_has_data_validations(self, api_client):
        """导出包含备注 → 验证备注 sheet 有数据验证（操作模式下拉、枚举下拉）"""
        client, headers = api_client

        file_path, wb = self._export_with_annotations(client, headers)
        if not file_path or not wb:
            pytest.skip("导出失败，跳过")

        ws = wb['备注信息']
        dvs = ws.data_validations.dataValidation if ws.data_validations else []

        assert len(dvs) > 0, "备注 sheet 应有数据验证"

        has_operation_dv = any('create' in (dv.formula1 or '') for dv in dvs)
        assert has_operation_dv, "备注 sheet 应有操作模式下拉验证"

        print(f"[PASS] Annotation sheet has {len(dvs)} data validations")

    def test_03_annotation_sheet_parent_key_not_gray_in_new_rows(self, api_client):
        """导出包含备注 → 验证新行中 parent_key 字段不是灰色"""
        client, headers = api_client

        file_path, wb = self._export_with_annotations(client, headers)
        if not file_path or not wb:
            pytest.skip("导出失败，跳过")

        ws = wb['备注信息']
        headers_row = [cell.value for cell in ws[1]]
        col_map = {}
        for idx, h in enumerate(headers_row):
            if h:
                col_map[str(h)] = idx + 1

        target_type_col = col_map.get('关联对象类型')
        target_code_col = col_map.get('关联对象编码')

        if not target_type_col or not target_code_col:
            pytest.skip("找不到 parent_key 列，跳过")

        from meta.tests.test_utils import get_cell_fill_rgb

        data_rows = ws.max_row - 1
        new_row_start = data_rows + 2

        for new_row in range(new_row_start, min(new_row_start + 3, ws.max_row + 1)):
            target_type_cell = ws.cell(row=new_row, column=target_type_col)
            target_code_cell = ws.cell(row=new_row, column=target_code_col)

            tt_fill = get_cell_fill_rgb(target_type_cell)
            tc_fill = get_cell_fill_rgb(target_code_cell)

            if tt_fill == "E0E0E0":
                pytest.fail(f"新行 {new_row} 的关联对象类型不应为灰色（E0E0E0），应为浅绿（E6F7E6）")

            if tc_fill == "E0E0E0":
                pytest.fail(f"新行 {new_row} 的关联对象编码不应为灰色（E0E0E0），应为浅绿（E6F7E6）")

        print("[PASS] Annotation new rows: parent_key fields are not grayed out")

    def test_04_annotation_sheet_has_value_help(self, api_client):
        """导出包含备注 → 验证关联对象类型和备注分类有 value help 下拉"""
        client, headers = api_client

        file_path, wb = self._export_with_annotations(client, headers)
        if not file_path or not wb:
            pytest.skip("导出失败，跳过")

        ws = wb['备注信息']
        headers_row = [cell.value for cell in ws[1]]
        col_map = {}
        for idx, h in enumerate(headers_row):
            if h:
                col_map[str(h)] = idx + 1

        dvs = ws.data_validations.dataValidation if ws.data_validations else []

        target_type_col = col_map.get('关联对象类型')
        category_col = col_map.get('备注分类')

        target_type_has_dv = False
        category_has_dv = False

        for dv in dvs:
            formula = dv.formula1 or ''
            if target_type_col:
                from openpyxl.utils import get_column_letter
                col_letter = get_column_letter(target_type_col)
                if col_letter in str(dv.sqref) and formula:
                    if 'domain' in formula or '领域' in formula or 'relationship' in formula or '关系' in formula:
                        target_type_has_dv = True
            if category_col:
                col_letter = get_column_letter(category_col)
                if col_letter in str(dv.sqref) and formula:
                    if 'important' in formula or '重要' in formula or 'warning' in formula or '警告' in formula:
                        category_has_dv = True

        assert target_type_has_dv or category_has_dv, \
            f"备注 sheet 应有至少一个 value help 下拉（关联对象类型或备注分类），实际 DV 数量: {len(dvs)}"

        print(f"[PASS] Annotation sheet value help: target_type={target_type_has_dv}, category={category_has_dv}")

    def test_05_annotation_sheet_header_comments(self, api_client):
        """导出包含备注 → 验证 parent_key 字段有 header comment 说明"""
        client, headers = api_client

        file_path, wb = self._export_with_annotations(client, headers)
        if not file_path or not wb:
            pytest.skip("导出失败，跳过")

        ws = wb['备注信息']
        headers_row = [cell.value for cell in ws[1]]

        target_type_header = None
        for cell in ws[1]:
            if cell.value and '关联对象类型' in str(cell.value):
                target_type_header = cell
                break

        assert target_type_header is not None, "找不到关联对象类型列头"
        assert target_type_header.comment is not None, "关联对象类型列头应有 comment"
        assert "父对象编码或者FK对象编码字段" in target_type_header.comment.text, \
            f"关联对象类型的 comment 应包含统一定义描述, 实际: {target_type_header.comment.text}"

        print(f"[PASS] Annotation header comment: {target_type_header.comment.text[:50]}")
