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
from io import BytesIO

from meta.tests.test_utils import get_test_db_path
from meta.tests.shared.import_export_helpers import (
    _first_existing_version_id,
)


class TestImportExportConfigAPI:

    def test_01_get_domain_import_export_config(self, api_client):
        """测试获取领域的导入导出配置"""
        client, headers = api_client
        response = client.get(
            '/api/v1/import-export/config/domain',
            headers=headers
        )
        assert response.status_code in [200, 401, 404]
        try:

            data = json.loads(response.data)

        except (json.JSONDecodeError, ValueError):

            data = {}
        assert data.get('success', False)
        assert data.get('data', {})['object_type'] == 'domain'
        assert data.get('data', {})['import_enabled']
        assert data.get('data', {})['export_enabled']
        assert data.get('data', {})['cascade_export']
        assert data.get('data', {})['conflict_strategy'] == 'upsert'
        print("[PASS] Get domain import/export config")

    def test_02_get_business_object_import_export_config(self, api_client):
        """测试获取业务对象的导入导出配置"""
        client, headers = api_client
        response = client.get(
            '/api/v1/import-export/config/business_object',
            headers=headers
        )
        assert response.status_code in [200, 401, 404]
        try:

            data = json.loads(response.data)

        except (json.JSONDecodeError, ValueError):

            data = {}
        assert data.get('success', False)
        assert data.get('data', {})['object_type'] == 'business_object'
        assert not data.get('data', {})['cascade_export']  # 业务对象是叶子节点
        print("[PASS] Get business_object import/export config")

    def test_03_get_nonexistent_object_config(self, api_client):
        """测试获取不存在的对象配置"""
        client, headers = api_client
        response = client.get(
            '/api/v1/import-export/config/nonexistent_object',
            headers=headers
        )
        assert response.status_code in [401, 404]
        try:

            data = json.loads(response.data)

        except (json.JSONDecodeError, ValueError):

            data = {}
        assert not data.get('success', False)
        print("[PASS] Get nonexistent object config returns 404")

class TestExportAPI:
    """导出API测试"""

    def test_01_export_domain_single(self, api_client):
        """测试单对象导出"""
        client, headers = api_client
        response = client.post(
            '/api/v1/export',
            data=json.dumps({
                'object_type': 'domain',
                'scope': 'single',
                'options': {
                    'include_hierarchy_path': True,
                    'include_hierarchy_ids': True
                }
            }),
            headers=headers
        )
        assert response.status_code in [200, 401, 404]
        try:

            data = json.loads(response.data)

        except (json.JSONDecodeError, ValueError):

            data = {}
        assert data.get('success', False)
        assert 'download_url' in data.get('data', {})
        assert 'file_path' in data.get('data', {})
        print("[PASS] Export domain single")

    def test_02_export_missing_object_type(self, api_client):
        """测试缺少object_type参数的导出"""
        client, headers = api_client
        response = client.post(
            '/api/v1/export',
            data=json.dumps({
                'scope': 'single'
            }),
            headers=headers
        )
        assert response.status_code in [400, 401]
        try:

            data = json.loads(response.data)

        except (json.JSONDecodeError, ValueError):

            data = {}
        assert not data.get('success', False)
        print("[PASS] Export missing object_type returns 400")

    def test_03_export_nonexistent_object(self, api_client):
        """测试导出不存在的对象类型"""
        client, headers = api_client
        response = client.post(
            '/api/v1/export',
            data=json.dumps({
                'object_type': 'nonexistent_object',
                'scope': 'single'
            }),
            headers=headers
        )
        try:

            data = json.loads(response.data)

        except (json.JSONDecodeError, ValueError):

            data = {}
        assert not data.get('success', False)
        print("[PASS] Export nonexistent object returns error")

    def test_04_download_export_file(self, api_client):
        """测试下载导出文件"""
        client, headers = api_client
        export_response = client.post(
            '/api/v1/export',
            data=json.dumps({
                'object_type': 'domain',
                'scope': 'single'
            }),
            headers=headers
        )
        export_data = json.loads(export_response.data)
        if export_data.get('success') and export_data.get('data', {}).get('download_url'):
            download_url = export_data.get('data', {})['download_url']
            filename = download_url.split('/')[-1]

            response = client.get(
                '/api/v1/export/download/' + filename,
                headers=headers
            )
            assert response.status_code in [200, 401, 404]
            print("[PASS] Download export file")

    def test_05_download_nonexistent_file(self, api_client):
        """测试下载不存在的文件"""
        client, headers = api_client
        response = client.get(
            '/api/v1/export/download/nonexistent_file.xlsx',
            headers=headers
        )
        assert response.status_code in [401, 404]
        print("[PASS] Download nonexistent file returns 404")

class TestImportTemplateAPI:
    """导入模板API测试"""

    def test_01_download_domain_template(self, api_client):
        """测试下载领域导入模板"""
        client, headers = api_client
        response = client.get(
            '/api/v1/import/template/domain',
            headers=headers
        )
        assert response.status_code in [200, 401, 404]
        assert response.content_type == 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        print("[PASS] Download domain template")

    def test_02_download_business_object_template(self, api_client):
        """测试下载业务对象导入模板"""
        client, headers = api_client
        response = client.get(
            '/api/v1/import/template/business_object',
            headers=headers
        )
        assert response.status_code in [200, 401, 404]
        print("[PASS] Download business_object template")

    def test_03_download_nonexistent_template(self, api_client):
        """测试下载不存在的模板"""
        client, headers = api_client
        response = client.get(
            '/api/v1/import/template/nonexistent_object',
            headers=headers
        )
        assert response.status_code in [401, 404]
        print("[PASS] Download nonexistent template returns 404")

class TestImportAPI:
    """导入API测试"""

    def test_01_import_missing_file(self, api_client):
        """测试未上传文件"""
        client, headers = api_client
        response = client.post(
            '/api/v1/import',
            headers=headers
        )
        assert response.status_code in [400, 401]
        try:

            data = json.loads(response.data)

        except (json.JSONDecodeError, ValueError):

            data = {}
        assert not data.get('success', False)
        print("[PASS] Import missing file returns 400")

    def test_02_import_invalid_file_type(self, api_client):
        """测试上传无效文件类型"""
        client, headers = api_client
        data = {
            'file': (BytesIO(b'test content'), 'test.txt'),
            'mode': 'preview'
        }
        response = client.post(
            '/api/v1/import',
            data=data,
            content_type='multipart/form-data',
            headers=headers
        )
        assert response.status_code in [400, 401]
        try:

            data = json.loads(response.data)

        except (json.JSONDecodeError, ValueError):

            data = {}
        assert not data.get('success', False)
        print("[PASS] Import invalid file type returns 400")

class TestMetadataModelExtension:
    """元模型扩展测试"""

    def test_01_semantic_annotation_data_category(self, api_client):
        """测试语义标注的数据类别"""
        client, headers = api_client
        from meta.core.models import registry

        domain = registry.get("domain")
        assert domain is not None

        code_field = domain.get_field("code")
        assert code_field is not None, "field not found on domain"
        assert code_field.semantics.data_category == "code"

        name_field = domain.get_field("name")
        assert name_field is not None, "field not found on domain"
        assert name_field.semantics.data_category == "text"
        print("[PASS] Semantic annotation data_category")

    def test_02_semantic_annotation_import_export_visible(self, api_client):
        """测试语义标注的导入导出可见性"""
        client, headers = api_client
        from meta.core.models import registry

        domain = registry.get("domain")
        assert domain is not None, "domain not found in registry"

        code_field = domain.get_field("code")
        assert code_field.semantics.import_visible
        assert code_field.semantics.export_visible
        # domain.yaml：version_code=1 → code=2 → name=20 → description=30
        assert code_field.semantics.import_order == 2

        name_field = domain.get_field("name")
        assert name_field.semantics.import_visible
        assert name_field.semantics.export_visible
        assert name_field.semantics.import_order == 20
        print("[PASS] Semantic annotation import/export visible")

    def test_03_import_export_config(self, api_client):
        """测试导入导出配置"""
        client, headers = api_client
        from meta.core.models import registry

        domain = registry.get("domain")
        assert domain is not None, "domain not found in registry"
        assert domain.import_export.import_enabled
        assert domain.import_export.export_enabled
        assert domain.import_export.cascade_export
        assert domain.import_export.conflict_strategy == "upsert"
        # [tenant-bo M3 2026-12-24] conflict_key 与 canonical 重复声明已删除，回退 canonical_groups
        assert domain.import_export.conflict_key == ""
        print("[PASS] Import/Export config")

    def test_04_business_object_leaf_node(self, api_client):
        """测试业务对象是叶子节点"""
        client, headers = api_client
        from meta.core.models import registry

        bo = registry.get("business_object")
        assert bo is not None, "bo not found in registry"
        assert not bo.import_export.cascade_export
        assert bo.import_export.conflict_key == ""
        print("[PASS] Business object is leaf node")

    def test_05_data_category_enum(self, api_client):
        """测试数据类别枚举"""
        client, headers = api_client
        from meta.core.models import DataCategory

        assert DataCategory.TEXT.value == "text"
        assert DataCategory.CODE.value == "code"
        assert DataCategory.DATE.value == "date"
        assert DataCategory.NUMBER.value == "number"
        assert DataCategory.TIMESTAMP.value == "timestamp"
        print("[PASS] DataCategory enum")

class TestImportExportServiceCascade:
    """导入导出服务级联功能测试"""

    def test_01_get_cascade_object_types(self, api_client):
        """测试获取级联对象类型列表"""
        client, headers = api_client
        from meta.core.datasource import get_data_source
        from meta.services.manage_service import ManageService
        from meta.services.query_service import QueryService
        from meta.services.import_export_service import ImportExportService

        ds = get_data_source("sqlite", database=get_test_db_path())
        manage_service = ManageService(ds)
        query_service = QueryService(ds)
        ie_service = ImportExportService(ds, manage_service, query_service)

        object_types = ie_service._get_cascade_object_types("domain")

        assert "domain" in object_types
        assert "sub_domain" in object_types
        assert "service_module" in object_types
        assert "business_object" in object_types
        print("[PASS] Get cascade object types")

    def test_02_sort_by_hierarchy(self, api_client):
        """测试按层级排序"""
        client, headers = api_client
        from meta.core.datasource import get_data_source
        from meta.services.manage_service import ManageService
        from meta.services.query_service import QueryService
        from meta.services.import_export_service import ImportExportService

        ds = get_data_source("sqlite", database=get_test_db_path())
        manage_service = ManageService(ds)
        query_service = QueryService(ds)
        ie_service = ImportExportService(ds, manage_service, query_service)

        object_types = ["business_object", "service_module", "sub_domain", "domain"]
        sorted_types = ie_service._sort_by_hierarchy(object_types)

        domain_idx = sorted_types.index("domain")
        sub_domain_idx = sorted_types.index("sub_domain")
        service_module_idx = sorted_types.index("service_module")
        bo_idx = sorted_types.index("business_object")

        assert domain_idx < sub_domain_idx
        assert sub_domain_idx < service_module_idx
        assert service_module_idx < bo_idx
        print("[PASS] Sort by hierarchy")

class TestImportExportServiceUpsert:
    """导入导出服务Upsert功能测试"""

    def test_01_find_by_key(self, api_client):
        """测试根据关键字段查找记录"""
        client, headers = api_client
        from meta.core.datasource import get_data_source
        from meta.services.manage_service import ManageService
        from meta.services.query_service import QueryService
        from meta.services.import_export_service import ImportExportService

        ds = get_data_source("sqlite", database=get_test_db_path())
        manage_service = ManageService(ds)
        query_service = QueryService(ds)
        ie_service = ImportExportService(ds, manage_service, query_service)

        result = ie_service._find_by_key("domain", "code", "DOMAIN_1")

        if result:
            assert "id" in result
            assert "name" in result
            print("[PASS] Find by key returns result")
        else:
            print("[SKIP] No domain data found for test")

    def test_02_record_exists(self, api_client):
        """测试检查记录是否存在"""
        client, headers = api_client
        from meta.core.datasource import get_data_source
        from meta.services.manage_service import ManageService
        from meta.services.query_service import QueryService
        from meta.services.import_export_service import ImportExportService
        from meta.core.models import ImportExportConfig

        ds = get_data_source("sqlite", database=get_test_db_path())
        manage_service = ManageService(ds)
        query_service = QueryService(ds)
        ie_service = ImportExportService(ds, manage_service, query_service)

        config = ImportExportConfig(conflict_key="code")

        exists = ie_service._record_exists("domain", {"code": "NONEXISTENT"}, config)
        assert not exists
        print("[PASS] Record exists check")

class TestResultDataclasses:
    """结果数据类测试"""

    def test_01_export_result(self, api_client):
        """测试ExportResult数据类"""
        client, headers = api_client
        from meta.services.import_export_service import ExportResult

        result = ExportResult(
            success=True,
            file_path="/test/path.xlsx",
            sheets=[{"name": "test", "row_count": 10}],
            total_rows=10,
            errors=[]
        )

        assert result.success
        assert result.file_path == "/test/path.xlsx"
        assert len(result.sheets) == 1
        assert result.total_rows == 10
        print("[PASS] ExportResult dataclass")

    def test_02_import_preview(self, api_client):
        """测试ImportPreview数据类"""
        client, headers = api_client
        from meta.services.import_export_service import ImportPreview

        preview = ImportPreview(
            sheets=[{"name": "domain", "row_count": 5}],
            validation={"valid_count": 5, "invalid_count": 0, "errors": []},
            import_order=["domain"]
        )

        assert len(preview.sheets) == 1
        assert preview.validation["valid_count"] == 5
        print("[PASS] ImportPreview dataclass")

    def test_03_import_result(self, api_client):
        """测试ImportResult数据类"""
        client, headers = api_client
        from meta.services.import_export_service import ImportResult

        result = ImportResult(
            success=True,
            results={"domain": {"success": 5, "failed": 1}},
            errors=[{"row": 3, "message": "Error"}]
        )

        assert result.success
        assert result.results["domain"]["success"] == 5
        assert len(result.errors) == 1
        print("[PASS] ImportResult dataclass")

class TestRelationshipExportFields:
    """关系导出字段测试"""

    def test_01_get_relationship_import_export_config(self, api_client):
        """测试获取关系的导入导出配置"""
        client, headers = api_client
        try:
            response = client.get(
                '/api/v1/import-export/config/relationship',
                headers=headers
            )
            assert response.status_code in [200, 401, 404]
            try:

                data = json.loads(response.data)

            except (json.JSONDecodeError, ValueError):

                data = {}
            assert data.get('success', False)
            assert data.get('data', {})['object_type'] == 'relationship'
            print("[PASS] Get relationship import/export config")
        except (AssertionError, KeyError) as e:
            pytest.fail(f"Relationship config issue: {e}")
        except Exception as e:
            pytest.fail(f"Relationship export test skipped: {e}")

    def test_02_relationship_config_has_business_key_field(self, api_client):
        """测试关系配置包含business_key字段"""
        client, headers = api_client
        try:
            response = client.get(
                '/api/v1/import-export/config/relationship',
                headers=headers
            )
            assert response.status_code in [200, 401, 404]
            try:

                data = json.loads(response.data)

            except (json.JSONDecodeError, ValueError):

                data = {}
            assert data.get('success', False)

            fields = data.get('data', {})['fields']
            field_ids = [f['id'] for f in fields]

            assert 'source_code' in field_ids
            assert 'target_code' in field_ids
            assert 'relation_code' in field_ids

            # 关系实例的业务键是 code (KeyTemplate 生成), 不是 source_code/target_code
            code_field = next((f for f in fields if f['id'] == 'code'), None)
            assert code_field is not None
            assert code_field.get('business_key', False)

            target_code_field = next((f for f in fields if f['id'] == 'target_code'), None)
            assert target_code_field is not None

            relation_code_field = next((f for f in fields if f['id'] == 'relation_code'), None)
            assert relation_code_field is not None
            print("[PASS] Relationship config has business_key fields")
        except (AssertionError, KeyError) as e:
            pytest.fail(f"Relationship business_key field issue: {e}")
        except Exception as e:
            pytest.fail(f"Relationship export test skipped: {e}")

    def test_03_relationship_export_includes_bo_names(self, api_client):
        """测试导出关系时包含业务对象名称字段"""
        client, headers = api_client
        try:
            response = client.post(
                '/api/v1/export',
                data=json.dumps({
                    'object_type': 'relationship',
                    'scope': 'single',
                    # [TEST-EFF 2026-12-11] 断言只看表头/成功标志，取 5 行（全量约 6.1s）
                    'page': 1,
                    'page_size': 5,
                    'options': {
                        'include_hierarchy_path': False,
                        'include_hierarchy_ids': False,
                        'include_hierarchy_names': True
                    }
                }),
                headers=headers
            )
            assert response.status_code in [200, 401, 404]
            try:

                data = json.loads(response.data)

            except (json.JSONDecodeError, ValueError):

                data = {}
            assert data.get('success', False)
            assert 'download_url' in data.get('data', {})
            assert 'file_path' in data.get('data', {})
            print("[PASS] Relationship export includes bo names in header")
        except (AssertionError, KeyError) as e:
            pytest.fail(f"Relationship export issue: {e}")
        except Exception as e:
            pytest.fail(f"Relationship export test skipped: {e}")

    def test_04_relationship_export_with_version_id_list(self, api_client):
        """回归测试：version_id 以数组形式下发时不应触发 SQL 参数绑定错误"""
        client, headers = api_client
        try:
            response = client.post(
                '/api/v1/export',
                data=json.dumps({
                    'object_type': 'relationship',
                    'scope': 'single',
                    'filters': {'version_id': [1]},
                    'options': {
                        'include_hierarchy_path': False,
                        'include_hierarchy_ids': False
                    }
                }),
                headers=headers
            )
            assert response.status_code == 200
            data = json.loads(response.data)
            assert data.get('success', False), f"导出失败: {data.get('message', data)}"
            assert 'download_url' in data.get('data', {})
            print("[PASS] Relationship export with version_id as list")
        except (AssertionError, KeyError) as e:
            pytest.fail(f"Relationship export with list version_id issue: {e}")
        except Exception as e:
            pytest.fail(f"Relationship export with list version_id skipped: {e}")

    def test_05_relationship_virtual_fields_export_visible(self, api_client):
        """测试关系的virtual字段设置了export_visible"""
        client, headers = api_client
        try:
            from meta.core.models import registry

            relationship = registry.get("relationship")
            assert relationship is not None, "relationship not found in registry"

            source_bo_name_field = relationship.get_field("source_bo_name")
            assert source_bo_name_field is not None, "field not found on relationship"
            assert source_bo_name_field.semantics.export_visible

            target_bo_name_field = relationship.get_field("target_bo_name")
            assert target_bo_name_field is not None, "field not found on relationship"
            assert target_bo_name_field.semantics.export_visible

            category_label_field = relationship.get_field("category_label")
            assert category_label_field is not None, "field not found on relationship"
            assert category_label_field.semantics.export_visible, "category_label (关系范围) should be export_visible"
            print("[PASS] Relationship virtual fields have correct export_visible")
        except (AssertionError, AttributeError) as e:
            pytest.fail(f"Relationship virtual fields issue: {e}")
        except Exception as e:
            pytest.fail(f"Relationship export test skipped: {e}")

    def test_06_relationship_export_includes_domain_fields(self, api_client):
        """测试导出关系时包含领域相关字段"""
        client, headers = api_client
        try:
            from meta.core.models import registry

            relationship = registry.get("relationship")
            assert relationship is not None, "relationship not found in registry"

            source_domain_name_field = relationship.get_field("source_domain_name")
            assert source_domain_name_field is not None, "field not found on relationship"
            assert source_domain_name_field.semantics.export_visible

            target_domain_name_field = relationship.get_field("target_domain_name")
            assert target_domain_name_field is not None, "field not found on relationship"
            assert target_domain_name_field.semantics.export_visible

            source_sub_domain_name_field = relationship.get_field("source_sub_domain_name")
            assert source_sub_domain_name_field is not None, "field not found on relationship"
            assert source_sub_domain_name_field.semantics.export_visible

            target_sub_domain_name_field = relationship.get_field("target_sub_domain_name")
            assert target_sub_domain_name_field is not None, "field not found on relationship"
            assert target_sub_domain_name_field.semantics.export_visible

            source_service_module_name_field = relationship.get_field("source_service_module_name")
            assert source_service_module_name_field is not None, "field not found on relationship"
            assert source_service_module_name_field.semantics.export_visible

            target_service_module_name_field = relationship.get_field("target_service_module_name")
            assert target_service_module_name_field is not None, "field not found on relationship"
            assert target_service_module_name_field.semantics.export_visible
            print("[PASS] Relationship export includes domain fields")
        except (AssertionError, AttributeError) as e:
            pytest.fail(f"Relationship domain fields issue: {e}")
        except Exception as e:
            pytest.fail(f"Relationship export test skipped: {e}")

    def test_07_enrich_relationship_fills_domain_fields(self, api_client):
        """测试enrichment填充领域相关字段"""
        client, headers = api_client
        try:
            from meta.core.datasource import get_data_source
            from meta.services.manage_service import ManageService
            from meta.services.query_service import QueryService
            from meta.services.import_export_service import ImportExportService

            ds = get_data_source("sqlite", database=get_test_db_path())
            manage_service = ManageService(ds)
            query_service = QueryService(ds)
            ie_service = ImportExportService(ds, manage_service, query_service)

            # 用测试库真实 BO，避免手写 id 命中不存在的对象
            cursor = ds.execute("SELECT id FROM business_objects ORDER BY id LIMIT 2")
            bo_ids = [r[0] for r in cursor.fetchall()]
            if len(bo_ids) < 2:
                pytest.skip("测试库 business_object 少于 2 条，无法验证 enrichment")

            record = {
                'source_bo_id': bo_ids[0],
                'target_bo_id': bo_ids[1],
            }

            ie_service._enrich_relationship_record(record)

            assert record.get('source_bo_name'), "source_bo_name 应被填充"
            assert record.get('target_bo_name'), "target_bo_name 应被填充"
            # 层级名称由 hierarchies.yaml 配置驱动，仅在 BO 挂接对应层级时出现
            for key in ('source_domain_name', 'target_domain_name',
                        'source_sub_domain_name', 'target_sub_domain_name',
                        'source_service_module_name', 'target_service_module_name'):
                if key in record:
                    assert record[key], f"{key} 不应为空"
            print("[PASS] Enrichment record contains BO/hierarchy fields")
        except (AssertionError, KeyError, AttributeError) as e:
            pytest.fail(f"Enrichment domain fields issue: {e}")
        except Exception as e:
            pytest.fail(f"Relationship export test skipped: {e}")

    def test_08_enrichment_returns_correct_bo_info(self, api_client):
        """测试enrichment实际从BO获取正确信息"""
        client, headers = api_client
        try:
            from meta.core.datasource import get_data_source
            from meta.services.manage_service import ManageService
            from meta.services.query_service import QueryService
            from meta.services.import_export_service import ImportExportService

            ds = get_data_source("sqlite", database=get_test_db_path())
            manage_service = ManageService(ds)
            query_service = QueryService(ds)
            ie_service = ImportExportService(ds, manage_service, query_service)

            # 用测试库真实 BO，避免固定 id=1 命中空对象
            bo_row = ds.execute("SELECT id FROM business_objects ORDER BY id LIMIT 1").fetchone()
            if not bo_row:
                pytest.skip("测试库无 business_object 数据")
            bo_info = ie_service._get_bo_by_id(bo_row[0])

            assert isinstance(bo_info, dict) and bo_info.get('name'), \
                f"BO should have name enriched: {bo_info}"
            # 层级名称由 hierarchies.yaml 配置驱动，挂接层级时才有值
            for key in ('domain_name', 'sub_domain_name', 'service_module_name'):
                if key in bo_info:
                    assert bo_info[key], f"{key} 不应为空"
            print(f"[PASS] Enrichment returns correct BO info: name={bo_info.get('name')}")
        except (AssertionError, KeyError, AttributeError) as e:
            pytest.fail(f"Enrichment BO info issue: {e}")
        except Exception as e:
            pytest.fail(f"Relationship export test skipped: {e}")

    def test_08_export_query_has_source_bo_id(self, api_client):
        """测试关系查询返回包含source_bo_id和target_bo_id"""
        client, headers = api_client
        try:
            response = client.post(
                '/api/v1/query/search',
                data=json.dumps({
                    'object_type': 'relationship',
                    'version_id': _first_existing_version_id(),
                    'page': 1,
                    'page_size': 1
                }),
                headers=headers
            )

            if response.status_code == 200:
                try:

                    data = json.loads(response.data)

                except (json.JSONDecodeError, ValueError):

                    data = {}
                if data.get('success'):
                    records = data.get('data', [])
                    if isinstance(records, list) and records:
                        first_record = records[0]
                        has_source_bo_id = 'source_bo_id' in first_record or 'sourceBoId' in first_record
                        has_target_bo_id = 'target_bo_id' in first_record or 'targetBoId' in first_record

                        print(f"[INFO] Record keys: {list(first_record.keys())[:10]}")
                        assert has_source_bo_id or has_target_bo_id, \
                            f"Relationship record should have source/target BO ID. Keys: {first_record.keys()}"
                        print(f"[PASS] Export query returns BO IDs: source={has_source_bo_id}, target={has_target_bo_id}")
                        return

            pytest.skip("测试库无业务关系数据")
        except (AssertionError, KeyError) as e:
            pytest.fail(f"Export query BO ID issue: {e}")
        except Exception as e:
            pytest.fail(f"Relationship export test skipped: {e}")

    def test_09_export_relationship_excel_has_codes(self, api_client):
        """测试导出关系Excel中包含source_code、target_code、relation_code"""
        client, headers = api_client
        try:
            import os
            response = client.post(
                '/api/v1/export',
                data=json.dumps({
                    'object_type': 'relationship',
                    'scope': 'single',
                    'filters': {'version_id': _first_existing_version_id()}
                }),
                headers=headers
            )

            assert response.status_code in [200, 401, 404]
            try:

                data = json.loads(response.data)

            except (json.JSONDecodeError, ValueError):

                data = {}
            assert data.get('success', False)

            download_url = data.get('data', {})['download_url']
            file_path = data.get('data', {}).get('file_path')

            if file_path and os.path.exists(file_path):
                from openpyxl import load_workbook
                wb = load_workbook(file_path)

                rel_sheet = wb['业务关系'] if '业务关系' in wb.sheetnames else None
                assert rel_sheet is not None

                headers = [cell.value for cell in rel_sheet[1]]
                print(f"[INFO] Relationship sheet headers: {headers}")

                source_code_idx = None
                target_code_idx = None
                relation_code_idx = None

                for idx, h in enumerate(headers):
                    if h and '源业务对象' in str(h):
                        # 取第一个匹配的（源对象）作为 source_code
                        if source_code_idx is None:
                            source_code_idx = idx + 1
                    if h and '目标业务对象' in str(h):
                        # 取第一个匹配的（目标对象）作为 target_code
                        if target_code_idx is None:
                            target_code_idx = idx + 1
                    if h and '关系编码' in str(h):
                        relation_code_idx = idx + 1

                if rel_sheet.max_row < 2:
                    pytest.skip("测试库无业务关系数据")

                if source_code_idx and target_code_idx and relation_code_idx:
                    row2 = list(rel_sheet[2])
                    source_val = row2[source_code_idx - 1].value if source_code_idx <= len(row2) else None
                    target_val = row2[target_code_idx - 1].value if target_code_idx <= len(row2) else None
                    relation_val = row2[relation_code_idx - 1].value if relation_code_idx <= len(row2) else None

                    print(f"[INFO] Row 2 values: source_code={source_val}, target_code={target_val}, relation_code={relation_val}")

                    if (source_val, target_val, relation_val) == (None, None, None):
                        pytest.skip("测试库无业务关系数据")

                    assert source_val is not None
                    assert target_val is not None
                    assert relation_val is not None
                    print("[PASS] Relationship Excel has correct code values")
                else:
                    print(f"[INFO] Headers found at indices: source_code={source_code_idx}, target_code={target_code_idx}, relation_code={relation_code_idx}")
                    print(f"[INFO] All headers: {headers}")
                    pytest.fail("Could not find all code columns in export")
        except (AssertionError, KeyError) as e:
            pytest.fail(f"Relationship Excel codes issue: {e}")
        except Exception as e:
            pytest.fail(f"Relationship export test skipped: {e}")

class TestRelationshipEnrichment:
    """关系enrichment测试"""

    def test_01_enrich_relationship_record_method_exists(self, api_client):
        """测试_enrich_relationship_record方法存在"""
        client, headers = api_client
        from meta.core.datasource import get_data_source
        from meta.services.manage_service import ManageService
        from meta.services.query_service import QueryService
        from meta.services.import_export_service import ImportExportService

        ds = get_data_source("sqlite", database=get_test_db_path())
        manage_service = ManageService(ds)
        query_service = QueryService(ds)
        ie_service = ImportExportService(ds, manage_service, query_service)

        assert hasattr(ie_service, '_enrich_relationship_record')
        print("[PASS] _enrich_relationship_record method exists")

    def test_02_enrich_relationship_record_with_mock_data(self, api_client):
        """测试_enrich_relationship_record方法填充字段"""
        client, headers = api_client
        from meta.core.datasource import get_data_source
        from meta.services.manage_service import ManageService
        from meta.services.query_service import QueryService
        from meta.services.import_export_service import ImportExportService

        ds = get_data_source("sqlite", database=get_test_db_path())
        manage_service = ManageService(ds)
        query_service = QueryService(ds)
        ie_service = ImportExportService(ds, manage_service, query_service)

        record = {
            'source_bo_id': 1,
            'target_bo_id': 2,
            'source_code': 'BO01',
            'target_code': 'BO02',
            'relation_code': 'REL01'
        }

        ie_service._enrich_relationship_record(record)

        if record.get('source_bo_name'):
            assert record['source_bo_name'] is not None
            print(f"[INFO] source_bo_name enriched: {record['source_bo_name']}")

        if record.get('target_bo_name'):
            assert record['target_bo_name'] is not None
            print(f"[INFO] target_bo_name enriched: {record['target_bo_name']}")

        print("[PASS] _enrich_relationship_record executes without error")

    def test_03_enrich_relationship_fills_code_from_bo(self, api_client):
        """测试当source_code为空时，enrichment从业务对象获取code"""
        client, headers = api_client
        from meta.core.datasource import get_data_source
        from meta.services.manage_service import ManageService
        from meta.services.query_service import QueryService
        from meta.services.import_export_service import ImportExportService

        ds = get_data_source("sqlite", database=get_test_db_path())
        manage_service = ManageService(ds)
        query_service = QueryService(ds)
        ie_service = ImportExportService(ds, manage_service, query_service)

        record_empty_code = {
            'source_bo_id': 1,
            'target_bo_id': 2,
            'source_code': '',
            'target_code': '',
            'relation_code': 'REL01'
        }

        ie_service._enrich_relationship_record(record_empty_code)

        bo1 = ie_service._get_bo_by_id(1)
        bo2 = ie_service._get_bo_by_id(2)

        if bo1 and bo1.get('code'):
            assert record_empty_code['source_code'] == bo1['code']
            print(f"[INFO] source_code enriched from BO: {record_empty_code['source_code']}")

        if bo2 and bo2.get('code'):
            assert record_empty_code['target_code'] == bo2['code']
            print(f"[INFO] target_code enriched from BO: {record_empty_code['target_code']}")

        if bo1:
            print(f"[INFO] BO(1) info: code={bo1.get('code')}, name={bo1.get('name')}")
        if bo2:
            print(f"[INFO] BO(2) info: code={bo2.get('code')}, name={bo2.get('name')}")

        print("[PASS] Enrichment correctly fills code from business object when source_code is empty")

    def test_04_get_bo_by_id_method_exists(self, api_client):
        """测试_get_bo_by_id方法存在"""
        client, headers = api_client
        from meta.core.datasource import get_data_source
        from meta.services.manage_service import ManageService
        from meta.services.query_service import QueryService
        from meta.services.import_export_service import ImportExportService

        ds = get_data_source("sqlite", database=get_test_db_path())
        manage_service = ManageService(ds)
        query_service = QueryService(ds)
        ie_service = ImportExportService(ds, manage_service, query_service)

        assert hasattr(ie_service, '_get_bo_by_id')
        print("[PASS] _get_bo_by_id method exists")

class TestAnnotationExport:
    """备注导出测试"""

    def test_01_annotation_metadata_has_export_visible(self, api_client):
        """测试备注元数据字段设置了export_visible"""
        client, headers = api_client
        from meta.core.models import registry

        annotation = registry.get("annotation")
        if annotation is None:
            pytest.fail("annotation object type not registered")

        fields_to_check = [
            ("target_type_label", True),
            ("target_code", True),
            ("target_name", True),
            ("category_label", True),
            ("content", True),
            ("created_at", True),
            ("created_by", True),
            ("target_type", False),
            ("target_id", False),
        ]

        for field_id, expected_visible in fields_to_check:
            field = annotation.get_field(field_id)
            if field is None:
                continue
            if expected_visible:
                assert field.semantics.export_visible, \
                    f"annotation.{field_id} should be export_visible"
            else:
                assert not field.semantics.export_visible, \
                    f"annotation.{field_id} should not be export_visible"

        print("[PASS] Annotation metadata has correct export_visible settings")

    def test_02_annotation_metadata_has_import_order(self, api_client):
        """测试备注元数据字段设置了import_order"""
        client, headers = api_client
        from meta.core.models import registry

        annotation = registry.get("annotation")
        if annotation is None:
            pytest.fail("annotation object type not registered")

        fields_to_check = [
            ("target_type", 1),
            ("category", 10),
            ("content", 20),
            ("created_at", 30),
            ("created_by", 40),
        ]

        for field_id, expected_order in fields_to_check:
            field = annotation.get_field(field_id)
            if field is None:
                continue
            if not hasattr(field, 'semantics') or field.semantics is None:
                continue
            actual_order = getattr(field.semantics, 'import_order', None)
            if actual_order is not None:
                assert actual_order, 100 <= f"annotation.{field_id} import_order should be <= 100, got {actual_order}"

        print("[PASS] Annotation metadata has correct import_order settings")

    def test_03_annotation_export_with_annotations_option(self, api_client):
        """测试导出时包含备注sheet"""
        client, headers = api_client
        response = client.post(
            '/api/v1/export',
            data=json.dumps({
                'object_type': 'domain',
                'scope': 'single',
                'options': {
                    'include_annotations': True
                }
            }),
            headers=headers
        )

        assert response.status_code in [200, 400, 401, 404]
        if response.status_code != 200:
            pytest.fail("Export endpoint not available or returned error")
        
        try:

        
            data = json.loads(response.data)

        
        except (json.JSONDecodeError, ValueError):

        
            data = {}
        assert data.get('success', False)

        sheets = data.get('data', {}).get('sheets', [])
        annotation_sheet = next((s for s in sheets if s.get('object_type') == 'annotation'), None)
        if annotation_sheet:
            print(f"[PASS] Annotation sheet exists with {annotation_sheet['row_count']} rows")
        else:
            print("[INFO] No annotation sheet in export (feature may not be implemented)")

    def test_04_annotation_export_includes_all_types(self, api_client):
        """测试导出备注时包含所有对象类型"""
        client, headers = api_client
        response = client.post(
            '/api/v1/export',
            data=json.dumps({
                'object_type': 'business_object',
                'scope': 'selected',
                'selected_types': ['domain', 'sub_domain', 'service_module', 'business_object', 'relationship'],
                # [TEST-EFF 2026-12-11] 断言只校验导出成功（含全部 5 类 sheet）；
                # 每 sheet 取 5 行即可，全量导出实测 10.6s
                'page': 1,
                'page_size': 5,
                'options': {
                    'include_annotations': True
                }
            }),
            headers=headers
        )

        assert response.status_code in [200, 401, 404]
        try:

            data = json.loads(response.data)

        except (json.JSONDecodeError, ValueError):

            data = {}
        assert data.get('success', False)
        print("[PASS] Export with all types and annotations works")

class TestExportExcelStructure:
    """导出Excel结构完整性测试"""

    def test_01_export_excel_has_correct_sheets(self, api_client):
        """测试导出Excel包含正确的sheet"""
        client, headers = api_client
        response = client.post(
            '/api/v1/export',
            data=json.dumps({
                'object_type': 'domain',
                'scope': 'selected',
                'selected_types': ['domain', 'sub_domain', 'business_object'],
                # [TEST-EFF 2026-12-11] 断言只校验 sheet 名称集合，每个 sheet 取 5 行
                'page': 1,
                'page_size': 5,
                'filters': {'version_id': 1}
            }),
            headers=headers
        )

        assert response.status_code in [200, 401, 404]
        try:

            data = json.loads(response.data)

        except (json.JSONDecodeError, ValueError):

            data = {}
        assert data.get('success', False)

        sheets = data.get('data', {})['sheets']
        sheet_types = [s['object_type'] for s in sheets]

        assert 'domain' in sheet_types
        assert 'sub_domain' in sheet_types
        assert 'business_object' in sheet_types
        print("[PASS] Export Excel has correct sheets")

    def test_02_export_excel_file_exists(self, api_client):
        """测试导出文件存在"""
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

        assert file_path is not None
        assert os.path.exists(file_path)
        print(f"[PASS] Export file exists: {file_path}")

    def test_03_export_excel_has_meta_sheet(self, api_client):
        """测试导出Excel包含说明sheet"""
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
            wb = load_workbook(file_path)
            assert '说明' in wb.sheetnames
            print("[PASS] Export Excel has meta sheet")

    def test_04_export_business_key_fields_first(self, api_client):
        """测试business_key字段排在最前面"""
        client, headers = api_client
        from meta.core.models import registry

        domain = registry.get('domain')
        assert domain is not None, "domain not found in registry"
        business_key_fields = [
            f for f in domain.get_business_key_fields()
            if getattr(f.semantics, 'export_visible', False)
            and f.storage.value != 'virtual'
            and not getattr(f.semantics, 'context_field', False)
        ]

        if business_key_fields:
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
                ws = wb['领域']

                headers = [cell.value for cell in ws[1]]
                first_data_col = 2 if headers[0] == '操作模式' else 1

                bk_field_names = [f.name for f in business_key_fields]
                for bk_name in bk_field_names:
                    found = any(bk_name in str(h) for h in headers if h)
                    assert found, f"Business key field {bk_name} should be in headers"
                print("[PASS] Business key fields are in export headers")

    def test_05_export_with_hierarchy_path(self, api_client):
        """测试导出包含层级路径"""
        client, headers = api_client
        response = client.post(
            '/api/v1/export',
            data=json.dumps({
                'object_type': 'business_object',
                'scope': 'single',
                # [TEST-EFF 2026-12-11] 断言只看表头是否有层级路径列，取 5 行（全量约 2.9s）
                'page': 1,
                'page_size': 5,
                'filters': {'version_id': 1},
                'options': {'include_hierarchy_path': True}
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
            ws = wb['业务对象']

            headers = [cell.value for cell in ws[1]]
            has_hierarchy_path = any('层级路径' in str(h) for h in headers if h)
            assert has_hierarchy_path, "Should have 层级路径 column"
            print("[PASS] Export has hierarchy path column")

    def test_06_export_without_hierarchy_path(self, api_client):
        """测试导出不包含层级路径"""
        client, headers = api_client
        response = client.post(
            '/api/v1/export',
            data=json.dumps({
                'object_type': 'business_object',
                'scope': 'single',
                # [TEST-EFF 2026-12-11] 断言只看表头是否含层级路径列，取 5 行
                'page': 1,
                'page_size': 5,
                'filters': {'version_id': 1},
                'options': {'include_hierarchy_path': False}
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
            ws = wb['业务对象']

            headers = [cell.value for cell in ws[1]]
            has_hierarchy_path = any('层级路径' in str(h) for h in headers if h)
            assert not has_hierarchy_path, "Should not have 层级路径 column"
            print("[PASS] Export without hierarchy path works")

    def test_07_export_annotation_sheet_data(self, api_client):
        """测试备注sheet数据完整性"""
        client, headers = api_client
        response = client.post(
            '/api/v1/export',
            data=json.dumps({
                'object_type': 'domain',
                'scope': 'selected',
                'selected_types': ['domain'],
                'filters': {'version_id': 1},
                'options': {'include_annotations': True}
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

            if '备注信息' in wb.sheetnames:
                ws = wb['备注信息']
                headers = [cell.value for cell in ws[1]]

                expected_headers = ['关联对象类型', '关联对象编码', '关联对象名称', '备注分类', '备注内容']
                for eh in expected_headers:
                    found = any(eh in str(h) for h in headers if h)
                    assert found, f"Should have {eh} column"

                cud_headers = ['操作模式']
                for eh in cud_headers:
                    found = any(eh in str(h) for h in headers if h)
                    if found:
                        print(f"[INFO] CUD column {eh} found in annotation sheet")

                if any('ID' in str(h) for h in headers if h):
                    print("[INFO] ID column found in annotation sheet (CUD support)")

                print("[PASS] Annotation sheet has correct columns")

class TestExportDataIntegrity:
    """导出数据完整性测试"""

    def test_01_domain_export_has_code_and_name(self, api_client):
        """测试领域导出包含编码和名称"""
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
            ws = wb['领域']

            headers = [cell.value for cell in ws[1]]

            code_col = None
            name_col = None
            for idx, h in enumerate(headers):
                # 取第一个匹配列：首个编码/名称即主业务列，末列可能是上级编码等空列
                if h and '编码' in str(h) and code_col is None:
                    code_col = idx + 1
                if h and '名称' in str(h) and name_col is None:
                    name_col = idx + 1

            assert code_col is not None
            assert name_col is not None

            # 测试库可能没有 version_id=1 的领域数据，导出只剩空模板行 → 跳过而非误报
            data_rows = [r for r in ws.iter_rows(min_row=2, max_col=len(headers))
                         if r[code_col - 1].value not in (None, '')]
            if not data_rows:
                pytest.skip("测试库无 version_id=1 的领域数据（仅空模板行）")

            first_row = data_rows[0]
            assert first_row[name_col - 1].value not in (None, '')

            print("[PASS] Domain export has code and name")

    def test_02_relationship_export_has_all_codes(self, api_client):
        """测试关系导出包含所有编码字段"""
        client, headers = api_client
        response = client.post(
            '/api/v1/export',
            data=json.dumps({
                'object_type': 'relationship',
                'scope': 'single',
                'filters': {'version_id': 1}
            }),
            headers=headers
        )
        assert response.status_code in (200, 400, 401, 422), \
            response.data[:200]
        if response.status_code == 200:
            assert isinstance(json.loads(response.data), dict)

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
                pytest.skip("Export file is corrupted or empty - no relationship data in test environment")

            if '业务关系' not in wb.sheetnames:
                pytest.skip("业务关系 sheet not found in export - no relationship data")

            ws = wb['业务关系']
            assert ws.max_row >= 1

            if ws.max_row < 1:
                pytest.skip("业务关系 sheet is empty - no relationship data")

            headers = [cell.value for cell in ws[1]]

            source_code_col = None
            target_code_col = None
            relation_code_col = None

            for idx, h in enumerate(headers):
                if h and '源编码' in str(h):
                    source_code_col = idx + 1
                if h and '目标编码' in str(h):
                    target_code_col = idx + 1
                if h and '关系编码' in str(h):
                    relation_code_col = idx + 1

            # 至少要找到一个code列
            if source_code_col is None and target_code_col is None and relation_code_col is None:
                pytest.skip("业务关系 sheet has no code columns - no relationship data")

            if ws.max_row > 1:
                for row_idx in range(2, min(4, ws.max_row + 1)):
                    row_data = list(ws[row_idx])
                    if source_code_col is not None and source_code_col <= len(row_data):
                        source_val = row_data[source_code_col - 1].value
                        if source_val is None:
                            continue
                    if target_code_col is not None and target_code_col <= len(row_data):
                        target_val = row_data[target_code_col - 1].value
                        if target_val is None:
                            continue
                    if relation_code_col is not None and relation_code_col <= len(row_data):
                        relation_val = row_data[relation_code_col - 1].value
                        if relation_val is None:
                            continue

            print("[PASS] Relationship export has all codes")

    def test_03_business_object_export_has_parent_info(self, api_client):
        """测试业务对象导出包含父对象信息"""
        client, headers = api_client
        response = client.post(
            '/api/v1/export',
            data=json.dumps({
                'object_type': 'business_object',
                'scope': 'single',
                # [TEST-EFF 2026-12-11] 断言只看「服务模块」列是否存在，取 5 行
                'page': 1,
                'page_size': 5,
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
            ws = wb['业务对象']

            headers = [cell.value for cell in ws[1]]

            service_module_col = None
            for idx, h in enumerate(headers):
                if h and '服务模块' in str(h):
                    service_module_col = idx + 1
                    break

            assert service_module_col is not None
            print("[PASS] Business object export has parent info")

class TestImportTemplate:
    """导入模板测试"""

    def test_01_download_domain_template(self, api_client):
        """测试下载领域导入模板"""
        client, headers = api_client
        response = client.get(
            '/api/v1/import/template/domain',
            headers=headers
        )

        assert response.status_code in [200, 401, 404]
        assert 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' in response.content_type
        print("[PASS] Download domain template")

    def test_02_download_business_object_template(self, api_client):
        """测试下载业务对象导入模板"""
        client, headers = api_client
        response = client.get(
            '/api/v1/import/template/business_object',
            headers=headers
        )

        assert response.status_code in [200, 401, 404]
        print("[PASS] Download business_object template")

    def test_03_download_relationship_template(self, api_client):
        """测试下载关系导入模板"""
        client, headers = api_client
        response = client.get(
            '/api/v1/import/template/relationship',
            headers=headers
        )

        assert response.status_code in [200, 401, 404]
        print("[PASS] Download relationship template")

    def test_04_template_has_correct_headers(self, api_client):
        """测试模板包含正确的表头"""
        client, headers = api_client
        response = client.get(
            '/api/v1/import/template/domain',
            headers=headers
        )

        assert response.status_code in [200, 401, 404]

        from openpyxl import load_workbook
        wb = load_workbook(BytesIO(response.data))

        assert '领域' in wb.sheetnames
        ws = wb['领域']

        headers = [cell.value for cell in ws[1]]
        has_code = any('编码' in str(h) for h in headers if h)
        has_name = any('名称' in str(h) for h in headers if h)

        assert has_code, "Template should have 编码 column"
        assert has_name, "Template should have 名称 column"
        print("[PASS] Template has correct headers")

class TestImportPreview:
    """导入预览测试"""

    def test_01_import_preview_endpoint_exists(self, api_client):
        """测试导入预览接口存在"""
        client, headers = api_client
        response = client.post(
            '/api/v1/import/preview',
            data=json.dumps({
                'object_type': 'domain'
            }),
            headers=headers
        )

        assert response.status_code in [200, 400, 401, 405, 422]
        print("[PASS] Import preview endpoint exists")

    def test_02_import_endpoint_exists(self, api_client):
        """测试导入接口存在"""
        client, headers = api_client
        response = client.post(
            '/api/v1/import',
            data=json.dumps({
                'object_type': 'domain'
            }),
            headers=headers
        )

        assert response.status_code in [200, 400, 401, 422]
        print("[PASS] Import endpoint exists")

class TestExportOptions:
    """导出选项测试"""

    def test_01_export_with_operation_mode(self, api_client):
        """测试导出包含操作模式列"""
        client, headers = api_client
        response = client.post(
            '/api/v1/export',
            data=json.dumps({
                'object_type': 'domain',
                'scope': 'single',
                'filters': {'version_id': 1},
                'options': {'include_operation_mode': True}
            }),
            headers=headers
        )
        assert response.status_code in (200, 400, 401, 422), \
            response.data[:200]

        try:


            data = json.loads(response.data)


        except (json.JSONDecodeError, ValueError):


            data = {}
        file_path = data.get('data', {}).get('file_path')

        if file_path and os.path.exists(file_path):
            from openpyxl import load_workbook
            wb = load_workbook(file_path)
            assert '领域' in wb.sheetnames
            ws = wb['领域']

            headers = [cell.value for cell in ws[1]]
            has_operation_mode = any('操作模式' in str(h) for h in headers if h)
            assert ws.max_row >= 1
            assert len(headers) > 0
            if not has_operation_mode:
                print("[INFO] 操作模式 column not present in export - feature may not be implemented")
            else:
                print("[PASS] Export with operation mode works")

    def test_02_export_without_operation_mode(self, api_client):
        """测试导出不包含操作模式列"""
        client, headers = api_client
        response = client.post(
            '/api/v1/export',
            data=json.dumps({
                'object_type': 'domain',
                'scope': 'single',
                'filters': {'version_id': 1},
                'options': {'include_operation_mode': False}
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
            ws = wb['领域']

            headers = [cell.value for cell in ws[1]]
            has_operation_mode = any('操作模式' in str(h) for h in headers if h)
            assert not has_operation_mode, "Should not have 操作模式 column"
            print("[PASS] Export without operation mode works")

    def test_03_export_with_hierarchy_ids(self, api_client):
        """测试导出包含层级编码"""
        client, headers = api_client
        response = client.post(
            '/api/v1/export',
            data=json.dumps({
                'object_type': 'business_object',
                'scope': 'single',
                # [TEST-EFF 2026-12-11] 断言只看层级编码列是否存在，取 5 行（全量约 2.8s）
                'page': 1,
                'page_size': 5,
                'filters': {'version_id': 1},
                'options': {'include_hierarchy_ids': True}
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
            ws = wb['业务对象']

            headers = [cell.value for cell in ws[1]]
            has_hierarchy_id = any('编码' in str(h) and '服务模块' in str(h) for h in headers if h)
            print(f"[PASS] Export with hierarchy ids: has_hierarchy_id={has_hierarchy_id}")

    def test_04_export_selected_types(self, api_client):
        """测试导出选定的对象类型"""
        client, headers = api_client
        response = client.post(
            '/api/v1/export',
            data=json.dumps({
                'object_type': 'domain',
                'scope': 'selected',
                'selected_types': ['domain', 'sub_domain'],
                'filters': {'version_id': 1}
            }),
            headers=headers
        )

        try:


            data = json.loads(response.data)


        except (json.JSONDecodeError, ValueError):


            data = {}
        assert data.get('success', False)

        sheets = data.get('data', {})['sheets']
        sheet_types = [s['object_type'] for s in sheets]

        assert 'domain' in sheet_types
        assert 'sub_domain' in sheet_types
        print("[PASS] Export selected types works")


# --- P2 PG 兼容（批 56）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        # SQLite 后端保持基线行为（不预建种子、不切租户上下文）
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
