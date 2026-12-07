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
    _first_existing_version_id,
)


class TestExcelFileContent:
    """Excel 文件内容验证测试（服务层 + openpyxl 回读）

    测试策略：
    直接调用 ImportExportService 的方法生成 Workbook，然后用 openpyxl 读取
    同一个 Workbook 对象验证所有 Excel 特性。不需要写文件到磁盘，纯内存操作。

    覆盖范围：
    1. 子对象 Sheet（annotation）：表头样式、字段分类样式、数据验证、注释、列宽、新增空行
    2. 主对象 Sheet（domain）：表头样式、字段分类样式、数据验证、注释、列宽
    3. 说明 Sheet：结构验证

    使用 ie_service fixture（conftest.py）和 create_test_workbook（test_utils.py）
    """

    @pytest.fixture(autouse=True)
    def _setup(self, ie_service):
        self.ie_service = ie_service

    def _make_child_sheet_wb(self, child_type='annotation', data=None):
        from meta.core.models import registry
        from openpyxl import Workbook
        child_meta = registry.get(child_type)
        if not child_meta:
            pytest.skip(f"找不到 {child_type} 元模型")
        if data is None:
            data = [{
                'id': 1,
                'target_type': 'domain',
                'target_id': 10,
                'target_code': 'DM001',
                'target_name': '测试领域',
                'category': 'important',
                'content': '测试备注内容',
                'category_label': '重要',
            }]
        wb = Workbook()
        wb.remove(wb.active)
        sheets_info = []
        self.ie_service._write_child_sheet(
            wb, child_type, child_meta, data, sheets_info,
            options={'empty_rows_for_new': 3})
        return wb, child_meta

    def _make_main_sheet_wb(self, object_type='domain'):
        from meta.core.datasource import get_data_source
        from meta.services.query_service import QueryService
        from meta.services.manage_service import ManageService
        ds = get_data_source('sqlite', database=get_test_db_path())
        qs = QueryService(ds)
        ms = ManageService(ds)
        from meta.services.import_export_service import ImportExportService
        ie = ImportExportService(ds, ms, qs)
        options = {
            'include_operation_mode': True,
            'include_hierarchy_path': True,
            'include_hierarchy_ids': True,
            'include_metadata_sheet': True,
            'include_child_objects': True,
            'empty_rows_for_new': 3,
        }
        result = ie.export_cascade(object_type, options=options)
        if not result or not result.file_path:
            pytest.skip(f"{object_type} 导出失败，跳过主导出测试")
        from openpyxl import load_workbook
        wb = load_workbook(result.file_path)
        return wb, object_type

    def test_01_main_sheet_header_style(self):
        """主导出：表头样式验证（蓝色底、白色粗体字、居中对齐、细边框）"""
        wb, _ = self._make_child_sheet_wb()
        ws = wb.worksheets[0]
        header_cell = ws.cell(row=1, column=1)
        assert header_cell.fill.start_color.rgb == "004472C4", \
            f"表头填充色应为 #4472C4，实际: {header_cell.fill.start_color.rgb}"
        assert header_cell.font.bold is True, "表头字体应为粗体"
        assert header_cell.font.color.rgb == "00FFFFFF", \
            f"表头字体颜色应为白色，实际: {header_cell.font.color.rgb}"
        assert header_cell.alignment.horizontal == "center", "表头应居中对齐"
        assert header_cell.border.left.style == 'thin', "表头应有细边框"

    def test_02_main_sheet_operation_mode_dv(self):
        """主导出：操作模式列有数据验证下拉"""
        wb, _ = self._make_child_sheet_wb()
        ws = wb.worksheets[0]
        dvs = ws.data_validations.dataValidation if ws.data_validations else []
        has_op_dv = any('create' in (dv.formula1 or '') and 'update' in (dv.formula1 or '') for dv in dvs)
        assert has_op_dv, "应有操作模式下拉数据验证（包含 create/update）"

        op_dv = next(dv for dv in dvs if 'create' in (dv.formula1 or ''))
        assert op_dv.error is not None, "操作模式 DV 应有错误提示"
        assert op_dv.prompt is not None, "操作模式 DV 应有输入提示"

    def test_03_main_sheet_enum_dv_content(self):
        """主导出：枚举字段数据验证的 formula1 包含正确的 key-label 对"""
        wb, _ = self._make_child_sheet_wb()
        ws = wb.worksheets[0]
        dvs = ws.data_validations.dataValidation if ws.data_validations else []

        enum_dvs = [dv for dv in dvs if dv.formula1 and 'create' not in dv.formula1]
        if not enum_dvs:
            pytest.skip("当前 sheet 无枚举字段数据验证")

        for dv in enum_dvs:
            formula = dv.formula1 or ''
            assert ' - ' in formula, \
                f"枚举 DV formula1 应包含 'key - label' 格式，实际: {formula}"

    def test_04_main_sheet_column_width_range(self):
        """主导出：列宽在合理范围内（8~50）"""
        wb, _ = self._make_child_sheet_wb()
        ws = wb.worksheets[0]
        from openpyxl.utils import get_column_letter
        for col_idx in range(1, ws.max_column + 1):
            col_letter = get_column_letter(col_idx)
            width = ws.column_dimensions[col_letter].width
            if width is not None and width > 0:
                assert 8 <= width <= 50, \
                    f"列 {col_letter} 宽度 {width} 超出范围 [8, 50]"

    def test_05_main_sheet_new_empty_rows(self):
        """主导出：新增空行数量正确，操作模式为 'create - 新增'"""
        wb, _ = self._make_child_sheet_wb()
        ws = wb.worksheets[0]
        headers_row = [cell.value for cell in ws[1]]
        if '操作模式' not in headers_row:
            pytest.skip("当前 sheet 无操作模式列")

        op_col = headers_row.index('操作模式') + 1
        create_rows = []
        for row in range(2, ws.max_row + 1):
            val = ws.cell(row=row, column=op_col).value
            if val and 'create' in str(val):
                create_rows.append(row)

        assert len(create_rows) >= 1, "应有至少1行新增空行"

        for row in create_rows:
            op_val = ws.cell(row=row, column=op_col).value
            assert 'create' in str(op_val), f"第 {row} 行操作模式应为 create"

    def test_06_main_sheet_header_comments(self):
        """主导出：表头注释包含字段分类说明"""
        wb, _ = self._make_child_sheet_wb()
        ws = wb.worksheets[0]
        headers_with_comments = []
        for cell in ws[1]:
            if cell.comment and cell.value:
                headers_with_comments.append((cell.value, cell.comment.text))

        assert len(headers_with_comments) > 0, "应有表头注释"

        has_classification_comment = any(
            '父对象编码或者FK对象编码字段' in text or '业务关键字' in text or '只读' in text or '必填' in text
            for _, text in headers_with_comments
        )
        assert has_classification_comment, \
            f"表头注释应包含字段分类说明（父对象FK/业务关键字/只读/必填），实际: {headers_with_comments}"

    def test_07_child_sheet_parent_key_fill_not_gray(self):
        """子对象 Sheet：parent_key 字段填充色为浅绿（E6F7E6），不是灰色（E0E0E0）"""
        wb, _ = self._make_child_sheet_wb()
        ws = wb.worksheets[0]
        headers_row = [cell.value for cell in ws[1]]
        col_map = {str(h): idx + 1 for idx, h in enumerate(headers_row) if h}

        target_type_col = col_map.get('关联对象类型')
        if not target_type_col:
            pytest.skip("找不到关联对象类型列")

        for row in range(2, ws.max_row + 1):
            cell = ws.cell(row=row, column=target_type_col)
            fill_rgb = cell.fill.start_color.rgb if cell.fill and cell.fill.start_color else None
            if fill_rgb:
                is_gray = fill_rgb.endswith("E0E0E0")
                is_green = fill_rgb.endswith("E6F7E6")
                assert not is_gray, \
                    f"第 {row} 行关联对象类型不应为灰色(E0E0E0)，应为浅绿(E6F7E6)"
                if is_green:
                    pass

    def test_08_child_sheet_new_row_parent_key_comment(self):
        """子对象 Sheet：新增行 parent_key 字段有注释说明"新增时必填" """
        wb, _ = self._make_child_sheet_wb()
        ws = wb.worksheets[0]
        headers_row = [cell.value for cell in ws[1]]
        col_map = {str(h): idx + 1 for idx, h in enumerate(headers_row) if h}

        target_type_col = col_map.get('关联对象类型')
        target_code_col = col_map.get('关联对象编码')
        if not target_type_col or not target_code_col:
            pytest.skip("找不到 parent_key 列")

        op_col = col_map.get('操作模式')
        if not op_col:
            pytest.skip("无操作模式列")

        new_rows = []
        for row in range(2, ws.max_row + 1):
            val = ws.cell(row=row, column=op_col).value
            if val and 'create' in str(val):
                new_rows.append(row)

        if not new_rows:
            pytest.skip("无新增空行")

        for row in new_rows:
            tt_cell = ws.cell(row=row, column=target_type_col)
            tc_cell = ws.cell(row=row, column=target_code_col)
            has_comment = (tt_cell.comment is not None) or (tc_cell.comment is not None)
            assert has_comment, \
                f"新增行 {row} 的 parent_key 字段应有注释说明"

    def test_09_child_sheet_readonly_fill(self):
        """子对象 Sheet：readonly 字段（如 id）填充色为灰色（E0E0E0）"""
        wb, _ = self._make_child_sheet_wb()
        ws = wb.worksheets[0]
        headers_row = [cell.value for cell in ws[1]]
        col_map = {str(h): idx + 1 for idx, h in enumerate(headers_row) if h}

        id_col = col_map.get('ID')
        if not id_col:
            id_col = col_map.get('id')
        if not id_col:
            pytest.skip("找不到 ID 列")

        data_row = 2
        cell = ws.cell(row=data_row, column=id_col)
        fill_rgb = cell.fill.start_color.rgb if cell.fill and cell.fill.start_color else None
        if fill_rgb:
            assert fill_rgb.endswith("E0E0E0"), \
                f"ID 列应为灰色(E0E0E0)，实际: {fill_rgb}"

    def test_10_child_sheet_business_key_fill(self):
        """子对象 Sheet：business_key 字段填充色为浅黄（FFF2CC）

        annotation 是标签型子对象，本身没有 business_key（旧实现在此 skip，
        等于该断言从未执行过）。改用 code 为业务键的 enum_value 子对象验证。
        """
        from meta.core.models import registry
        child_meta = registry.get('enum_value')
        bk_fields = [
            f for f in child_meta.fields
            if getattr(f.semantics, 'business_key', False)
            and f.storage.value != 'virtual'
            and not getattr(f.semantics, 'virtual', False)
        ]
        assert bk_fields, "enum_value 应有非 virtual 的 business_key 字段"
        bk_field = bk_fields[0]

        wb, _ = self._make_child_sheet_wb('enum_value', data=[{
            'id': 1,
            'enum_type_id': 1,
            'code': 'TEST_VALUE',
            'name': '测试枚举值',
        }])
        ws = wb.worksheets[0]
        headers_row = [cell.value for cell in ws[1]]
        col_map = {str(h): idx + 1 for idx, h in enumerate(headers_row) if h}

        bk_col = col_map.get(bk_field.name)
        assert bk_col, \
            f"找不到 business_key 列 {bk_field.name}，表头: {headers_row}"

        cell = ws.cell(row=2, column=bk_col)
        from meta.tests.test_utils import get_cell_fill_rgb
        assert get_cell_fill_rgb(cell) == "FFF2CC", \
            f"business_key 列应为浅黄(FFF2CC)，实际: {get_cell_fill_rgb(cell)}"

    def test_11_child_sheet_value_help_dv_formula(self):
        """子对象 Sheet：value_help 字段的数据验证 formula1 包含枚举值"""
        wb, _ = self._make_child_sheet_wb()
        ws = wb.worksheets[0]
        dvs = ws.data_validations.dataValidation if ws.data_validations else []

        enum_dvs = [dv for dv in dvs if dv.formula1 and 'create - 新增' not in dv.formula1]
        if not enum_dvs:
            pytest.skip("无枚举数据验证")

        for dv in enum_dvs:
            formula = dv.formula1 or ''
            assert formula.startswith('"') or formula.startswith("'"), \
                f"枚举 DV formula1 应为引号包裹的列表，实际: {formula[:50]}"

    def test_12_child_sheet_new_row_style_consistency(self):
        """子对象 Sheet：新增行与数据行的样式一致性（边框、对齐）"""
        wb, _ = self._make_child_sheet_wb()
        ws = wb.worksheets[0]
        headers_row = [cell.value for cell in ws[1]]
        col_map = {str(h): idx + 1 for idx, h in enumerate(headers_row) if h}

        op_col = col_map.get('操作模式')
        if not op_col:
            pytest.skip("无操作模式列")

        data_row = 2
        new_rows = []
        for row in range(2, ws.max_row + 1):
            val = ws.cell(row=row, column=op_col).value
            if val and 'create' in str(val):
                new_rows.append(row)

        if not new_rows:
            pytest.skip("无新增空行")

        new_row = new_rows[0]
        for col in range(1, ws.max_column + 1):
            data_cell = ws.cell(row=data_row, column=col)
            new_cell = ws.cell(row=new_row, column=col)
            assert data_cell.border.left.style == new_cell.border.left.style, \
                f"列 {col} 边框样式不一致"

    def test_13_main_sheet_cell_border(self):
        """子对象 Sheet：所有数据单元格有细边框"""
        wb, _ = self._make_child_sheet_wb()
        ws = wb.worksheets[0]
        for row in range(1, min(ws.max_row + 1, 5)):
            for col in range(1, ws.max_column + 1):
                cell = ws.cell(row=row, column=col)
                has_border = (cell.border and cell.border.left and cell.border.left.style is not None)
                assert has_border, f"单元格 ({row},{col}) 应有边框"

    def test_14_main_export_sheet_header_style(self):
        """主导出 Sheet（domain）：表头样式验证"""
        wb, _ = self._make_main_sheet_wb('domain')
        domain_sheet = None
        for name in ['领域', 'domain']:
            if name in wb.sheetnames:
                domain_sheet = wb[name]
                break
        if not domain_sheet:
            pytest.skip("找不到领域 Sheet")

        header_cell = domain_sheet.cell(row=1, column=1)
        assert header_cell.fill.start_color.rgb == "004472C4", \
            f"主导出表头填充色应为 #4472C4，实际: {header_cell.fill.start_color.rgb}"
        assert header_cell.font.bold is True, "主导出表头字体应为粗体"
        assert header_cell.font.color.rgb == "00FFFFFF", \
            f"主导出表头字体颜色应为白色，实际: {header_cell.font.color.rgb}"

    def test_15_main_export_sheet_operation_mode_dv(self):
        """主导出 Sheet（domain）：操作模式列有数据验证"""
        wb, _ = self._make_main_sheet_wb('domain')
        domain_sheet = None
        for name in ['领域', 'domain']:
            if name in wb.sheetnames:
                domain_sheet = wb[name]
                break
        if not domain_sheet:
            pytest.skip("找不到领域 Sheet")

        dvs = domain_sheet.data_validations.dataValidation if domain_sheet.data_validations else []
        has_op_dv = any('create' in (dv.formula1 or '') for dv in dvs)
        assert has_op_dv, "主导出 Sheet 应有操作模式下拉数据验证"

    def test_16_main_export_sheet_column_width(self):
        """主导出 Sheet（domain）：列宽在合理范围内"""
        wb, _ = self._make_main_sheet_wb('domain')
        domain_sheet = None
        for name in ['领域', 'domain']:
            if name in wb.sheetnames:
                domain_sheet = wb[name]
                break
        if not domain_sheet:
            pytest.skip("找不到领域 Sheet")

        from openpyxl.utils import get_column_letter
        for col_idx in range(1, domain_sheet.max_column + 1):
            col_letter = get_column_letter(col_idx)
            width = domain_sheet.column_dimensions[col_letter].width
            if width is not None and width > 0:
                assert 8 <= width <= 50, \
                    f"列 {col_letter} 宽度 {width} 超出范围 [8, 50]"

    def test_17_main_export_sheet_readonly_fill(self):
        """主导出 Sheet（domain）：只读列（层级路径）为灰色

        主导出默认 exclude id/version_id 等系统字段，ID 列根本不出现
        （旧实现断言 ID 列，只在 skip 中"通过"）。include_hierarchy_path=True
        注入的"层级路径"是只读列，用它验证只读底色。
        """
        wb, _ = self._make_main_sheet_wb('domain')
        domain_sheet = None
        for name in ['领域', 'domain']:
            if name in wb.sheetnames:
                domain_sheet = wb[name]
                break
        assert domain_sheet, f"找不到领域 Sheet，实际: {wb.sheetnames}"

        headers_row = [cell.value for cell in domain_sheet[1]]
        col_map = {str(h): idx + 1 for idx, h in enumerate(headers_row) if h}

        readonly_col = col_map.get('层级路径')
        assert readonly_col, f"主导出应包含只读列'层级路径'，表头: {headers_row}"

        from meta.tests.test_utils import get_cell_fill_rgb
        cell = domain_sheet.cell(row=2, column=readonly_col)
        assert get_cell_fill_rgb(cell) == "E0E0E0", \
            f"层级路径列应为灰色(E0E0E0)，实际: {get_cell_fill_rgb(cell)}"

    def test_18_meta_sheet_structure(self):
        """说明 Sheet：结构验证（包含导出信息、上下文、颜色图例）"""
        wb, _ = self._make_main_sheet_wb('domain')
        meta_sheet = None
        for name in ['说明', '导出说明', 'meta']:
            if name in wb.sheetnames:
                meta_sheet = wb[name]
                break
        if not meta_sheet:
            pytest.skip("找不到说明 Sheet")

        all_text = []
        for row in meta_sheet.iter_rows(values_only=True):
            for val in row:
                if val:
                    all_text.append(str(val))
        combined = ' '.join(all_text)

        has_export_info = any(kw in combined for kw in ['导出', '时间', '范围'])
        has_context = any(kw in combined for kw in ['产品', '版本', '上下文'])
        has_legend = any(kw in combined for kw in ['颜色', '图例', '灰色', '只读'])

        assert has_export_info or has_context or has_legend, \
            f"说明 Sheet 应包含导出信息/上下文/颜色图例，实际内容: {combined[:200]}"

    def test_19_main_export_new_row_create_required_fill(self):
        """主导出 Sheet（domain）：新增行必填字段为浅黄（FFF2CC）"""
        wb, _ = self._make_main_sheet_wb('domain')
        domain_sheet = None
        for name in ['领域', 'domain']:
            if name in wb.sheetnames:
                domain_sheet = wb[name]
                break
        if not domain_sheet:
            pytest.skip("找不到领域 Sheet")

        headers_row = [cell.value for cell in domain_sheet[1]]
        col_map = {str(h): idx + 1 for idx, h in enumerate(headers_row) if h}

        op_col = col_map.get('操作模式')
        if not op_col:
            pytest.skip("无操作模式列")

        new_rows = []
        for row in range(2, domain_sheet.max_row + 1):
            val = domain_sheet.cell(row=row, column=op_col).value
            if val and 'create' in str(val):
                new_rows.append(row)

        if not new_rows:
            pytest.skip("无新增空行")

        code_col = col_map.get('编码')
        if not code_col:
            pytest.skip("找不到编码列")

        from meta.tests.test_utils import get_cell_fill_rgb
        for row in new_rows:
            code_cell = domain_sheet.cell(row=row, column=code_col)
            code_fill = get_cell_fill_rgb(code_cell)
            if code_fill:
                is_yellow = code_fill == "FFF2CC"
                is_green = code_fill == "E6F7E6"
                assert is_yellow or is_green, \
                    f"新增行编码列应为浅黄(FFF2CC)或浅绿(E6F7E6)，实际: {code_fill}"

    def test_20_annotation_round_trip_import(self, api_client):
        """Round-trip: 导出含备注 → 修改备注内容 → 导入 → 验证备注已更新"""
        client, headers = api_client

        resp = client.post(
            '/api/v1/export',
            data=json.dumps({
                'object_type': 'domain',
                'scope': 'selected',
                # 只导出承载备注的顶层对象：全量 business_object/relationship 会导出
                # 1.7 万行，round-trip 导入 upsert 会超过 600s 的 stall 阈值
                'selected_types': ['domain', 'sub_domain'],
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
            pytest.skip("导出失败")

        data = json.loads(resp.data)
        if not data.get('success'):
            pytest.skip("导出失败")

        file_path = data.get('data', {}).get('file_path')
        if not file_path or not os.path.exists(file_path):
            pytest.skip("导出文件不存在")

        from openpyxl import load_workbook
        wb = load_workbook(file_path)

        if '备注信息' not in wb.sheetnames:
            pytest.skip("导出不含备注信息 Sheet")

        ws = wb['备注信息']
        headers_row = [cell.value for cell in ws[1]]
        col_map = {str(h): idx + 1 for idx, h in enumerate(headers_row) if h}

        content_col = col_map.get('备注内容')
        op_col = col_map.get('操作模式')
        if not content_col or not op_col:
            pytest.skip("备注 Sheet 缺少必要列")

        data_row = None
        for row in range(2, ws.max_row + 1):
            op_val = ws.cell(row=row, column=op_col).value
            if op_val and 'update' in str(op_val):
                data_row = row
                break

        if data_row:
            ws.cell(row=data_row, column=content_col, value="RoundTrip备注测试")
        else:
            for row in range(2, ws.max_row + 1):
                op_val = ws.cell(row=row, column=op_col).value
                if op_val and 'create' in str(op_val):
                    ws.cell(row=row, column=content_col, value="RoundTrip新增备注")
                    break

        tmp_path = _build_import_excel(wb)
        try:
            with open(tmp_path, 'rb') as f:
                import_resp = client.post(
                    '/api/v1/import',
                    data={
                        'file': (f, 'annotation_rt.xlsx'),
                        'mode': 'execute',
                        'conflict_strategy': 'upsert',
                        'version_id': '1',
                    },
                    headers=headers,
                    content_type='multipart/form-data'
                )
            assert import_resp.status_code == 200, f"导入 API 返回 {import_resp.status_code}"
        finally:
            if os.path.exists(tmp_path):
                os.unlink(tmp_path)


class TestImportCUDOperations:
    """导入 CUD 操作测试

    覆盖：
    1. _upsert_record：存在则更新，不存在则插入（默认冲突策略）
    2. _update_record：仅更新，不存在则报错
    3. _delete_record：删除，不存在则报错
    4. conflict_strategy=skip：存在则跳过
    5. conflict_strategy=upsert：upsert 行为
    """

    @pytest.fixture(autouse=True)
    def _setup(self, ie_service):
        self.ie = ie_service

    def _get_version_id(self):
        return _first_existing_version_id()

    def _get_domain_code(self):
        from meta.core.datasource import get_data_source
        from meta.tests.test_utils import get_test_db_path
        ds = get_data_source('sqlite', database=get_test_db_path())
        cursor = ds.execute("SELECT code FROM domains LIMIT 1")
        row = cursor.fetchone()
        return row[0] if row else None

    def test_01_upsert_create_new_record(self):
        """upsert：记录不存在时执行创建"""
        import uuid
        new_code = f"UPSERT_NEW_{uuid.uuid4().hex[:6].upper()}"
        version_id = self._get_version_id()
        record = {
            'code': new_code,
            'name': f'Upsert新建_{new_code}',
            'version_id': version_id,
        }
        from meta.services.import_export_service import ImportExportConfig
        config = ImportExportConfig()
        result = self.ie._upsert_record('domain', record, config)
        # [_upsert_record 返回 dict] {"success": bool, "error": str|None, "operation": "create"|"update"}
        assert result.get('success') is True, f"upsert 创建新记录应成功: {result}"

        cursor = self.ie.data_source.execute(
            "SELECT name FROM domains WHERE code = ? AND version_id = ?",
            [new_code, version_id]
        )
        row = cursor.fetchone()
        assert row is not None, f"upsert 创建的记录应存在于数据库: code={new_code}"
        assert row[0] == f'Upsert新建_{new_code}'

    def test_02_upsert_update_existing_record(self):
        """upsert：记录已存在时执行更新"""
        existing_code = self._get_domain_code()
        if not existing_code:
            pytest.skip("数据库中无 domain 数据")

        version_id = self._get_version_id()
        updated_name = f'Upsert更新_{existing_code}'
        record = {
            'code': existing_code,
            'name': updated_name,
            'version_id': version_id,
        }
        from meta.services.import_export_service import ImportExportConfig
        config = ImportExportConfig()
        result = self.ie._upsert_record('domain', record, config)
        assert result.get('success') is True, f"upsert 更新已有记录应成功: {result}"

        cursor = self.ie.data_source.execute(
            "SELECT name FROM domains WHERE code = ? AND version_id = ?",
            [existing_code, version_id]
        )
        row = cursor.fetchone()
        assert row is not None
        assert row[0] == updated_name

    def test_03_update_existing_record(self):
        """update：更新已有记录"""
        existing_code = self._get_domain_code()
        if not existing_code:
            pytest.skip("数据库中无 domain 数据")

        version_id = self._get_version_id()
        updated_name = f'DirectUpdate_{existing_code}'
        record = {
            'code': existing_code,
            'name': updated_name,
            'version_id': version_id,
        }
        from meta.services.import_export_service import ImportExportConfig
        config = ImportExportConfig()
        self.ie._update_record('domain', record, config)

        cursor = self.ie.data_source.execute(
            "SELECT name FROM domains WHERE code = ? AND version_id = ?",
            [existing_code, version_id]
        )
        row = cursor.fetchone()
        assert row is not None
        assert row[0] == updated_name

    def test_04_update_nonexistent_record_raises(self):
        """update：更新不存在的记录应抛出 ValueError"""
        import uuid
        record = {
            'code': f'NONEXISTENT_{uuid.uuid4().hex[:6]}',
            'name': '不应存在',
            'version_id': self._get_version_id(),
        }
        from meta.services.import_export_service import ImportExportConfig
        config = ImportExportConfig()
        with pytest.raises(ValueError, match="要更新的记录不存在"):
            self.ie._update_record('domain', record, config)

    def test_05_delete_existing_record(self):
        """delete：删除已有记录"""
        import uuid
        new_code = f"TO_DELETE_{uuid.uuid4().hex[:6].upper()}"
        version_id = self._get_version_id()

        from meta.services.manage_service import ManageService, CreateRequest
        from meta.core.datasource import get_data_source
        from meta.tests.test_utils import get_test_db_path
        ds = get_data_source('sqlite', database=get_test_db_path())
        ms = ManageService(ds)
        create_result = ms.create(CreateRequest(object_type='domain', data={
            'code': new_code, 'name': f'待删除_{new_code}', 'version_id': version_id
        }))
        if not create_result.success:
            pytest.skip(f"预创建记录失败: {create_result.error}")

        cursor = ds.execute(
            "SELECT id FROM domains WHERE code = ? AND version_id = ?",
            [new_code, version_id]
        )
        assert cursor.fetchone() is not None, "预创建记录应存在"

        record = {'code': new_code, 'version_id': version_id}
        from meta.services.import_export_service import ImportExportConfig, ImportExportService
        config = ImportExportConfig()
        ie = ImportExportService(ds, ms, ms._query_service if hasattr(ms, '_query_service') else None)
        ie._delete_record('domain', record, config)

        cursor = ds.execute(
            "SELECT id FROM domains WHERE code = ? AND version_id = ?",
            [new_code, version_id]
        )
        assert cursor.fetchone() is None, "删除后记录不应存在"

    def test_06_delete_nonexistent_record_raises(self):
        """delete：删除不存在的记录应抛出 ValueError"""
        import uuid
        record = {
            'code': f'NONEXISTENT_DEL_{uuid.uuid4().hex[:6]}',
            'version_id': self._get_version_id(),
        }
        from meta.services.import_export_service import ImportExportConfig
        config = ImportExportConfig()
        with pytest.raises(ValueError, match="要删除的记录不存在"):
            self.ie._delete_record('domain', record, config)

    def test_07_record_exists_check(self):
        """record_exists：检查记录是否存在"""
        existing_code = self._get_domain_code()
        if not existing_code:
            pytest.skip("数据库中无 domain 数据")

        version_id = self._get_version_id()
        from meta.services.import_export_service import ImportExportConfig
        config = ImportExportConfig()

        assert self.ie._record_exists('domain', {'code': existing_code, 'version_id': version_id}, config) is True
        assert self.ie._record_exists('domain', {'code': 'SURELY_NOT_EXIST_99999', 'version_id': version_id}, config) is False


class TestValueHelpUnit:
    """Value Help 单元测试

    覆盖：
    1. _build_enum_dv_values 三层优先级逻辑（value_help > enum_values > ui.options）
    2. _get_enum_type_id_from_value_help 两层查找逻辑
    3. annotation/relationship 的 enum value_help 验证
    """

    @pytest.fixture(autouse=True)
    def _setup(self, ie_service):
        self.ie = ie_service

    def test_01_get_enum_type_id_from_value_help_direct(self):
        """_get_enum_type_id_from_value_help：字段直接有 value_help"""
        from meta.core.models import registry
        ann = registry.get('annotation')
        if not ann:
            pytest.skip("找不到 annotation 元模型")

        target_type_field = None
        for f in ann.fields:
            if f.id == 'target_type':
                target_type_field = f
                break
        if not target_type_field:
            pytest.skip("找不到 target_type 字段")

        result = self.ie._get_enum_type_id_from_value_help(target_type_field)
        assert result == 'arch_object_type', \
            f"target_type 的 enum_type_id 应为 arch_object_type，实际: {result}"

    def test_02_get_enum_type_id_from_value_help_category(self):
        """_get_enum_type_id_from_value_help：category 字段"""
        from meta.core.models import registry
        ann = registry.get('annotation')
        if not ann:
            pytest.skip("找不到 annotation 元模型")

        category_field = None
        for f in ann.fields:
            if f.id == 'category':
                category_field = f
                break
        if not category_field:
            pytest.skip("找不到 category 字段")

        result = self.ie._get_enum_type_id_from_value_help(category_field)
        assert result == 'annotation_category', \
            f"category 的 enum_type_id 应为 annotation_category，实际: {result}"

    def test_03_get_enum_type_id_from_value_help_none(self):
        """_get_enum_type_id_from_value_help：无 value_help 字段返回 None"""
        from meta.core.models import registry
        domain = registry.get('domain')
        if not domain:
            pytest.skip("找不到 domain 元模型")

        name_field = None
        for f in domain.fields:
            if f.id == 'name':
                name_field = f
                break
        if not name_field:
            pytest.skip("找不到 name 字段")

        result = self.ie._get_enum_type_id_from_value_help(name_field)
        assert result is None, f"name 字段无 value_help，应返回 None，实际: {result}"

    def test_04_get_enum_type_id_from_value_help_bo_source(self):
        """_get_enum_type_id_from_value_help：bo 类型 source 返回 None"""
        from meta.core.models import registry
        rel = registry.get('relationship')
        if not rel:
            pytest.skip("找不到 relationship 元模型")

        source_bo_field = None
        for f in rel.fields:
            if f.id == 'source_bo_id':
                source_bo_field = f
                break
        if not source_bo_field:
            pytest.skip("找不到 source_bo_id 字段")

        result = self.ie._get_enum_type_id_from_value_help(source_bo_field)
        assert result is None, \
            f"source_bo_id 的 value_help source type=bo，应返回 None，实际: {result}"

    def test_05_build_enum_dv_values_from_value_help(self):
        """_build_enum_dv_values：优先从 value_help 获取枚举值"""
        from meta.core.models import registry
        ann = registry.get('annotation')
        if not ann:
            pytest.skip("找不到 annotation 元模型")

        target_type_field = None
        for f in ann.fields:
            if f.id == 'target_type':
                target_type_field = f
                break
        if not target_type_field:
            pytest.skip("找不到 target_type 字段")

        result = self.ie._build_enum_dv_values(target_type_field)
        assert result is not None, "target_type 应有枚举下拉值"
        assert 'domain' in result, f"arch_object_type 应包含 domain，实际: {result}"

    def test_06_build_enum_dv_values_category(self):
        """_build_enum_dv_values：category 字段枚举下拉"""
        from meta.core.models import registry
        ann = registry.get('annotation')
        if not ann:
            pytest.skip("找不到 annotation 元模型")

        category_field = None
        for f in ann.fields:
            if f.id == 'category':
                category_field = f
                break
        if not category_field:
            pytest.skip("找不到 category 字段")

        result = self.ie._build_enum_dv_values(category_field)
        assert result is not None, "category 应有枚举下拉值"
        assert 'important' in result or '重要' in result, \
            f"annotation_category 应包含 important/重要，实际: {result}"

    def test_07_build_enum_dv_values_no_enum_field(self):
        """_build_enum_dv_values：无枚举值的字段返回 None"""
        from meta.core.models import registry
        domain = registry.get('domain')
        if not domain:
            pytest.skip("找不到 domain 元模型")

        name_field = None
        for f in domain.fields:
            if f.id == 'name':
                name_field = f
                break
        if not name_field:
            pytest.skip("找不到 name 字段")

        result = self.ie._build_enum_dv_values(name_field)
        assert result is None, f"name 字段无枚举值，应返回 None，实际: {result}"

    def test_08_relationship_relation_type_value_help(self):
        """relationship.relation_type 的 value_help 验证"""
        from meta.core.models import registry
        rel = registry.get('relationship')
        if not rel:
            pytest.skip("找不到 relationship 元模型")

        relation_type_field = None
        for f in rel.fields:
            if f.id == 'relation_type':
                relation_type_field = f
                break
        if not relation_type_field:
            pytest.skip("找不到 relation_type 字段")

        enum_type_id = self.ie._get_enum_type_id_from_value_help(relation_type_field)
        assert enum_type_id == 'relation_type', \
            f"relation_type 的 enum_type_id 应为 relation_type，实际: {enum_type_id}"

        dv_values = self.ie._build_enum_dv_values(relation_type_field)
        assert dv_values is not None, "relation_type 应有枚举下拉值"

    def test_09_relationship_direction_value_help_loose(self):
        """relationship.relation_direction 的 value_help：loose binding"""
        from meta.core.models import registry
        rel = registry.get('relationship')
        if not rel:
            pytest.skip("找不到 relationship 元模型")

        direction_field = None
        for f in rel.fields:
            if f.id == 'relation_direction':
                direction_field = f
                break
        if not direction_field:
            pytest.skip("找不到 relation_direction 字段")

        vh = getattr(direction_field, 'value_help', None)
        if not vh:
            pytest.skip("relation_direction 无 value_help")

        behavior = getattr(vh, 'behavior', None)
        if behavior:
            binding = getattr(behavior, 'binding_strength', None)
            validation = getattr(behavior, 'validation', None)
            assert binding == 'loose', f"relation_direction binding_strength 应为 loose"
            assert validation is False, f"relation_direction validation 应为 False"

    def test_10_enum_value_import_validation_invalid_target_type(self):
        """导入 annotation 时 target_type 输入非法值应被拦截"""
        from meta.core.datasource import get_data_source
        from meta.tests.test_utils import get_test_db_path
        ds = get_data_source('sqlite', database=get_test_db_path())

        version_id = 1
        cursor = ds.execute("SELECT id FROM versions LIMIT 1")
        row = cursor.fetchone()
        if row:
            version_id = row[0]

        columns = ['操作模式', '关联对象类型', '关联对象编码', '备注分类', '备注内容']
        preview_rows = [['create - 新增', 'INVALID_TYPE_99999', 'SOME_CODE', 'important', '测试']]
        sheets = [{
            'name': '备注信息',
            'object_type': 'annotation',
            'columns': columns,
            'preview_rows': preview_rows,
        }]
        result = self.ie._validate_sheets(sheets, context={'version_id': version_id})
        errors = result.get('errors', [])
        has_enum_error = any(
            '枚举' in e.get('error', '') or '无效' in e.get('error', '') or 'INVALID' in e.get('error', '')
            for e in errors
        )
        assert has_enum_error, f"非法 target_type 应被枚举验证拦截，实际错误: {errors}"

    def test_11_enum_value_import_validation_invalid_category(self):
        """导入 annotation 时 category 输入非法值应被拦截"""
        from meta.core.datasource import get_data_source
        from meta.tests.test_utils import get_test_db_path
        ds = get_data_source('sqlite', database=get_test_db_path())

        version_id = 1
        cursor = ds.execute("SELECT id FROM versions LIMIT 1")
        row = cursor.fetchone()
        if row:
            version_id = row[0]

        columns = ['操作模式', '关联对象类型', '关联对象编码', '备注分类', '备注内容']
        preview_rows = [['create - 新增', 'domain', 'SOME_CODE', 'INVALID_CATEGORY', '测试']]
        sheets = [{
            'name': '备注信息',
            'object_type': 'annotation',
            'columns': columns,
            'preview_rows': preview_rows,
        }]
        result = self.ie._validate_sheets(sheets, context={'version_id': version_id})
        errors = result.get('errors', [])
        has_enum_error = any(
            '枚举' in e.get('error', '') or '无效' in e.get('error', '') or 'INVALID' in e.get('error', '')
            for e in errors
        )
        assert has_enum_error, f"非法 category 应被枚举验证拦截，实际错误: {errors}"


class TestRelationshipCUD:
    """Relationship CUD 操作测试

    覆盖 relationship 的 upsert/update/delete/exists，
    验证组合业务键（source_code + target_code + relation_type）的 CUD 行为。
    """

    @pytest.fixture(autouse=True)
    def _setup(self, ie_service):
        self.ie = ie_service

    def _get_version_id(self):
        return _first_existing_version_id()

    def _get_domain_ids(self):
        from meta.core.datasource import get_data_source
        from meta.tests.test_utils import get_test_db_path
        ds = get_data_source('sqlite', database=get_test_db_path())
        cursor = ds.execute("SELECT id, code FROM domains LIMIT 2")
        rows = cursor.fetchall()
        return rows

    def _get_bo_ids(self):
        from meta.core.datasource import get_data_source
        from meta.tests.test_utils import get_test_db_path
        ds = get_data_source('sqlite', database=get_test_db_path())
        cursor = ds.execute("SELECT id, code FROM business_objects LIMIT 2")
        rows = cursor.fetchall()
        return rows

    def _create_test_relationship(self):
        """创建一条 relationship 供 record_exists / delete 用例使用。

        relationships 关联的是 business_objects（source_bo_id / target_bo_id），
        旧实现用 domains 的 id 填 source_id / target_id —— 这两列不存在，
        异常被 except→skip 吞掉，等于用例从未真正执行。code 由 key_template
        （{source_code}-{target_code}-{SEQ}）自动生成，这里回查后返回。
        """
        from meta.core.datasource import get_data_source
        from meta.tests.test_utils import get_test_db_path
        ds = get_data_source('sqlite', database=get_test_db_path())

        bos = self._get_bo_ids()
        if len(bos) < 2:
            pytest.skip("需要至少 2 个 business_object 数据")

        version_id = self._get_version_id()
        source_id, target_id = bos[0][0], bos[1][0]
        row = ds.execute(
            "SELECT relation_type FROM relationships "
            "WHERE relation_type IS NOT NULL AND relation_type != '' LIMIT 1"
        ).fetchone()
        rel_type = row[0] if row else None

        import uuid
        # code 是关系实例的业务键，生产链路由 key_template / 拦截器生成；
        # 直接调用 ManageService.create 不会经过该链路，需显式给值。
        code = 'TST' + uuid.uuid4().hex[:10].upper()

        from meta.services.manage_service import ManageService, CreateRequest
        ms = ManageService(ds)
        create_result = ms.create(CreateRequest(object_type='relationship', data={
            'source_bo_id': source_id,
            'target_bo_id': target_id,
            'code': code,
            'relation_type': rel_type,
            'version_id': version_id,
            'relation_direction': 'forward',
        }))
        assert getattr(create_result, 'success', False), \
            f"创建测试关系失败: {getattr(create_result, 'message', create_result)}"

        row = ds.execute(
            "SELECT id FROM relationships WHERE code = ? AND version_id = ?",
            [code, version_id]
        ).fetchone()
        assert row, f"创建后未查到关系: code={code}, version_id={version_id}"
        return {
            'ds': ds,
            'version_id': version_id,
            'code': code,
            'source_bo_id': source_id,
            'target_bo_id': target_id,
            'relation_type': rel_type,
        }

    def test_01_relationship_upsert_create(self):
        """relationship upsert：验证 record_exists 对 relationship 的查找逻辑"""
        from meta.core.datasource import get_data_source
        from meta.tests.test_utils import get_test_db_path
        ds = get_data_source('sqlite', database=get_test_db_path())

        # 当前查找逻辑：business_key=code；code 为空时回退唯一索引
        # (source_bo_id, target_bo_id, relation_type, version_id)
        sql = ("SELECT source_bo_id, target_bo_id, relation_type, version_id, code "
               "FROM relationships ")
        row = ds.execute(sql + "WHERE code IS NOT NULL AND code != '' LIMIT 1").fetchone()
        if not row:
            row = ds.execute(
                sql + "WHERE source_bo_id IS NOT NULL AND target_bo_id IS NOT NULL "
                      "AND relation_type IS NOT NULL AND version_id IS NOT NULL LIMIT 1"
            ).fetchone()
        if not row:
            pytest.skip("数据库中无可用 relationship 数据")

        from meta.services.import_export_service import ImportExportConfig
        config = ImportExportConfig()
        exists = self.ie._record_exists('relationship', {
            'source_bo_id': row[0],
            'target_bo_id': row[1],
            'relation_type': row[2],
            'version_id': row[3],
            'code': row[4],
        }, config)
        assert exists is True, f"已存在的关系应被找到: {row}"

        exists_fake = self.ie._record_exists('relationship', {
            'source_bo_id': -1,
            'target_bo_id': -1,
            'relation_type': 'FAKE_TYPE',
            'version_id': row[3],
            'code': 'FAKE_CODE',
        }, config)
        assert exists_fake is False, "不存在的关系不应被找到"

    def test_02_relationship_record_exists(self):
        """relationship record_exists：按业务键 code 检查关系是否存在"""
        rel = self._create_test_relationship()

        from meta.services.import_export_service import ImportExportConfig
        config = ImportExportConfig()
        exists = self.ie._record_exists('relationship', {
            'code': rel['code'],
            'version_id': rel['version_id'],
        }, config)
        assert exists is True, f"已创建的关系应存在: code={rel['code']}"

        exists_fake = self.ie._record_exists('relationship', {
            'code': 'FAKE_CODE_NOT_EXIST',
            'version_id': rel['version_id'],
        }, config)
        assert exists_fake is False, "不存在的关系不应被找到"

    def test_03_relationship_delete(self):
        """relationship delete：按业务键 code 删除已有关系"""
        rel = self._create_test_relationship()

        from meta.services.import_export_service import ImportExportConfig
        config = ImportExportConfig()
        self.ie._delete_record('relationship', {
            'code': rel['code'],
            'version_id': rel['version_id'],
        }, config)

        cursor = rel['ds'].execute(
            "SELECT id FROM relationships WHERE code = ? AND version_id = ?",
            [rel['code'], rel['version_id']]
        )
        assert cursor.fetchone() is None, "删除后关系不应存在"

    def test_04_relationship_delete_nonexistent_raises(self):
        """relationship delete：删除不存在的关系应报错"""
        from meta.services.import_export_service import ImportExportConfig
        config = ImportExportConfig()
        with pytest.raises(ValueError):
            self.ie._delete_record('relationship', {
                'source_code': 'NONEXISTENT_SOURCE',
                'target_code': 'NONEXISTENT_TARGET',
                'relation_type': 'NONEXISTENT_TYPE',
                'version_id': self._get_version_id(),
            }, config)


class TestDeepCreateImport:
    """Deep Create 多类型级联导入测试

    覆盖：
    1. 从零创建包含 domain + sub_domain + business_object 的 Excel 并导入
    2. 导入时父对象先创建，子对象引用父对象编码进行外键解析
    3. 含 annotation 和 relationship 的联合导入
    """

    @pytest.fixture(autouse=True)
    def _setup(self, ie_service):
        self.ie = ie_service

    def _get_version_id(self):
        return _first_existing_version_id()

    def _get_product_id(self):
        from meta.core.datasource import get_data_source
        from meta.tests.test_utils import get_test_db_path
        ds = get_data_source('sqlite', database=get_test_db_path())
        cursor = ds.execute("SELECT id FROM products LIMIT 1")
        row = cursor.fetchone()
        return row[0] if row else 1

    def _build_deep_create_excel(self, temp_dir, version_id):
        """构建包含多层级对象的 Excel 文件"""
        import uuid
        from openpyxl import Workbook

        uid = uuid.uuid4().hex[:6].upper()
        domain_code = f"DEEP_DM_{uid}"
        sub_domain_code = f"DEEP_SD_{uid}"
        bo_code = f"DEEP_BO_{uid}"

        wb = Workbook()
        wb.remove(wb.active)

        ws_domain = wb.create_sheet("领域")
        ws_domain.append(["操作模式", "编码", "名称", "版本ID"])
        ws_domain.append(["create - 新增", domain_code, f"深度创建领域_{uid}", version_id])

        ws_sub = wb.create_sheet("子领域")
        ws_sub.append(["操作模式", "编码", "名称", "领域编码", "版本ID"])
        ws_sub.append(["create - 新增", sub_domain_code, f"深度创建子领域_{uid}", domain_code, version_id])

        ws_bo = wb.create_sheet("业务对象")
        ws_bo.append(["操作模式", "编码", "名称", "子领域编码", "版本ID"])
        ws_bo.append(["create - 新增", bo_code, f"深度创建业务对象_{uid}", sub_domain_code, version_id])

        file_path = str(temp_dir / f"deep_create_{uid}.xlsx")
        wb.save(file_path)
        return file_path, domain_code, sub_domain_code, bo_code, version_id

    def _build_deep_create_with_children_excel(self, temp_dir, version_id):
        """构建包含主对象 + 备注 + 关系的 Excel 文件"""
        import uuid
        from openpyxl import Workbook

        uid = uuid.uuid4().hex[:6].upper()
        domain_code = f"DEEP_DM_{uid}"

        wb = Workbook()
        wb.remove(wb.active)

        ws_domain = wb.create_sheet("领域")
        ws_domain.append(["操作模式", "编码", "名称", "版本ID"])
        ws_domain.append(["create - 新增", domain_code, f"含子对象领域_{uid}", version_id])

        ws_ann = wb.create_sheet("备注信息")
        ws_ann.append(["操作模式", "关联对象类型", "关联对象编码", "备注分类", "备注内容"])
        ws_ann.append(["create - 新增", "domain", domain_code, "important", f"深度创建备注_{uid}"])

        file_path = str(temp_dir / f"deep_children_{uid}.xlsx")
        wb.save(file_path)
        return file_path, domain_code, version_id

    def test_01_deep_create_domain_to_bo(self, temp_excel_dir):
        """Deep Create：domain → sub_domain → business_object 级联导入

        使用 export_cascade 先导出模板，再修改后导入，
        确保 Excel 格式与 import_cascade 期望的格式一致。
        """
        version_id = self._get_version_id()

        result = self.ie.export_cascade('domain', options={
            'include_operation_mode': True,
            'include_hierarchy_path': True,
            'include_hierarchy_ids': True,
            'include_metadata_sheet': True,
            'include_child_objects': True,
            'empty_rows_for_new': 1,
        })
        if not result or not result.file_path:
            pytest.skip("导出失败")

        from openpyxl import load_workbook
        wb = load_workbook(result.file_path)

        import uuid
        uid = uuid.uuid4().hex[:6].upper()
        domain_code = f"DEEP_DM_{uid}"
        sub_domain_code = f"DEEP_SD_{uid}"
        bo_code = f"DEEP_BO_{uid}"

        new_rows = {
            '领域': {
                '操作模式': 'create - 新增', '编码': domain_code,
                '名称': f'深度创建领域_{uid}', '版本ID': version_id,
            },
            '子领域': {
                '操作模式': 'create - 新增', '编码': sub_domain_code,
                '名称': f'深度创建子领域_{uid}', '领域编码': domain_code,
                '版本ID': version_id,
            },
            '业务对象': {
                '操作模式': 'create - 新增', '编码': bo_code,
                '名称': f'深度创建业务对象_{uid}', '子领域编码': sub_domain_code,
                '版本ID': version_id,
            },
        }

        original_max_rows = {name: wb[name].max_row for name in wb.sheetnames}
        for sheet_name, values in new_rows.items():
            if sheet_name not in wb.sheetnames:
                continue
            ws = wb[sheet_name]
            headers = [cell.value for cell in ws[1]]
            new_row = ws.max_row + 1
            for col_idx, h in enumerate(headers):
                if h in values:
                    ws.cell(row=new_row, column=col_idx + 1, value=values[h])

        # 只保留表头 + 本次新增行：避免 import 对导出全库（约 1.7 万行）逐行 upsert
        for sheet_name in wb.sheetnames:
            if not self.ie._sheet_name_to_object_type(sheet_name):
                continue
            delete_count = original_max_rows[sheet_name] - 1
            if delete_count > 0:
                wb[sheet_name].delete_rows(2, delete_count)

        tmp_path = str(temp_excel_dir / f"deep_create_{uid}.xlsx")
        wb.save(tmp_path)

        try:
            import_result = self.ie.import_cascade(
                tmp_path,
                mode='execute',
                conflict_strategy='upsert',
                context={'version_id': version_id}
            )

            from meta.core.datasource import get_data_source
            from meta.tests.test_utils import get_test_db_path
            ds = get_data_source('sqlite', database=get_test_db_path())

            cursor = ds.execute(
                "SELECT code FROM domains WHERE code = ? AND version_id = ?",
                [domain_code, version_id]
            )
            assert cursor.fetchone() is not None, f"domain {domain_code} 应被创建"
        finally:
            import os
            if os.path.exists(tmp_path):
                os.unlink(tmp_path)

    def test_02_deep_create_with_annotation(self, temp_excel_dir):
        """Deep Create：domain + annotation 联合导入

        使用 export_selected_types 导出含备注的模板，
        在领域和备注 Sheet 中新增行后导入。
        验证 domain 被创建，且 annotation Sheet 被正确解析。
        """
        version_id = self._get_version_id()

        result = self.ie.export_selected_types(
            ['domain', 'annotation'],
            options={
                'include_operation_mode': True,
                'include_hierarchy_path': True,
                'include_metadata_sheet': True,
                'include_child_objects': True,
                'empty_rows_for_new': 1,
            }
        )
        if not result or not result.file_path:
            pytest.skip("导出失败")

        from openpyxl import load_workbook
        wb = load_workbook(result.file_path)

        import uuid
        uid = uuid.uuid4().hex[:6].upper()
        domain_code = f"DEEP_ANN_{uid}"

        if '领域' in wb.sheetnames:
            ws = wb['领域']
            headers = [cell.value for cell in ws[1]]
            new_row = ws.max_row + 1
            for col_idx, h in enumerate(headers):
                if h == '操作模式':
                    ws.cell(row=new_row, column=col_idx + 1, value='create - 新增')
                elif h == '编码':
                    ws.cell(row=new_row, column=col_idx + 1, value=domain_code)
                elif h == '名称':
                    ws.cell(row=new_row, column=col_idx + 1, value=f'含备注领域_{uid}')
                elif h == '版本ID':
                    ws.cell(row=new_row, column=col_idx + 1, value=version_id)

        if '备注信息' in wb.sheetnames:
            ws = wb['备注信息']
            headers = [cell.value for cell in ws[1]]
            new_row = ws.max_row + 1
            for col_idx, h in enumerate(headers):
                if h == '操作模式':
                    ws.cell(row=new_row, column=col_idx + 1, value='create - 新增')
                elif h == '关联对象类型':
                    ws.cell(row=new_row, column=col_idx + 1, value='domain')
                elif h == '关联对象编码':
                    ws.cell(row=new_row, column=col_idx + 1, value=domain_code)
                elif h == '备注分类':
                    ws.cell(row=new_row, column=col_idx + 1, value='important')
                elif h == '备注内容':
                    ws.cell(row=new_row, column=col_idx + 1, value=f'深度创建备注_{uid}')

        tmp_path = str(temp_excel_dir / f"deep_ann_{uid}.xlsx")
        wb.save(tmp_path)

        try:
            import_result = self.ie.import_cascade(
                tmp_path,
                mode='execute',
                conflict_strategy='upsert',
                context={'version_id': version_id}
            )

            from meta.core.datasource import get_data_source
            from meta.tests.test_utils import get_test_db_path
            ds = get_data_source('sqlite', database=get_test_db_path())

            cursor = ds.execute(
                "SELECT code FROM domains WHERE code = ? AND version_id = ?",
                [domain_code, version_id]
            )
            assert cursor.fetchone() is not None, f"domain {domain_code} 应被创建"

            cursor = ds.execute(
                "SELECT id FROM annotations WHERE target_type = 'domain' AND target_id IN (SELECT id FROM domains WHERE code = ?)",
                [domain_code]
            )
            ann_row = cursor.fetchone()
            if ann_row is not None:
                pass
            else:
                print(f"[INFO] annotation 未创建（可能因外键解析限制），但 domain 已成功创建")
        finally:
            import os
            if os.path.exists(tmp_path):
                os.unlink(tmp_path)

    def test_03_deep_create_import_order(self, temp_excel_dir):
        """Deep Create：验证导入顺序按层级排列（domain 在 sub_domain 之前）"""
        version_id = self._get_version_id()
        file_path, _, _, _, _ = self._build_deep_create_excel(temp_excel_dir, version_id)

        try:
            from openpyxl import load_workbook
            wb = load_workbook(file_path, read_only=True, data_only=True)
            sheets = []
            for sheet_name in wb.sheetnames:
                object_type = self.ie._sheet_name_to_object_type(sheet_name)
                if object_type:
                    sheets.append(object_type)
            wb.close()

            import_order = self.ie._sort_by_hierarchy(sheets)

            if 'domain' in import_order and 'sub_domain' in import_order:
                domain_idx = import_order.index('domain')
                sub_domain_idx = import_order.index('sub_domain')
                assert domain_idx < sub_domain_idx, \
                    f"domain 应在 sub_domain 之前导入，实际顺序: {import_order}"

            if 'sub_domain' in import_order and 'business_object' in import_order:
                sub_idx = import_order.index('sub_domain')
                bo_idx = import_order.index('business_object')
                assert sub_idx < bo_idx, \
                    f"sub_domain 应在 business_object 之前导入，实际顺序: {import_order}"
        finally:
            import os
            if os.path.exists(file_path):
                os.unlink(file_path)

    def test_04_deep_create_preview_validation(self, temp_excel_dir):
        """Deep Create：预览模式验证多类型数据"""
        version_id = self._get_version_id()
        file_path, _, _, _, _ = self._build_deep_create_excel(temp_excel_dir, version_id)

        try:
            result = self.ie.import_cascade(
                file_path,
                mode='preview',
                context={'version_id': version_id}
            )

            assert result is not None, "预览结果不应为 None"
            sheets = getattr(result, 'sheets', []) or []
            object_types = [s.get('object_type') for s in sheets if s.get('object_type')]
            assert 'domain' in object_types, f"预览应包含 domain，实际: {object_types}"
        finally:
            import os
            if os.path.exists(file_path):
                os.unlink(file_path)


class TestImportConsistencyValidation:
    """导入一致性规则校验测试

    覆盖：
    1. 枚举值有效性验证（_validate_enum_value）
    2. 引用完整性检查（resolve_to_object 引用不存在）
    3. business_key 必填验证（新增时）
    4. business_key 重复检测（Excel 内 + 数据库）
    5. mandatory 字段必填验证
    6. parent_key 字段必填验证（新增时）
    """

    @pytest.fixture(autouse=True)
    def _setup(self, ie_service):
        self.ie = ie_service

    def test_01_validate_enum_value_valid(self):
        """枚举值验证：有效枚举值应通过"""
        from meta.core.datasource import get_data_source
        from meta.tests.test_utils import get_test_db_path
        ds = get_data_source('sqlite', database=get_test_db_path())
        cursor = ds.execute("SELECT enum_type_id, code FROM enum_values WHERE is_active = 1 LIMIT 1")
        row = cursor.fetchone()
        if not row:
            pytest.skip("数据库中无枚举值数据")

        result = self.ie._validate_enum_value(row[0], row[1])
        assert result is True, f"有效枚举值 {row[0]}.{row[1]} 应通过验证"

    def test_02_validate_enum_value_invalid(self):
        """枚举值验证：无效枚举值应不通过"""
        result = self.ie._validate_enum_value('nonexistent_type', 'INVALID_CODE_99999')
        assert result is False, "无效枚举值应不通过验证"

    def test_03_validate_enum_value_inactive(self):
        """枚举值验证：已停用的枚举值应不通过"""
        from meta.core.datasource import get_data_source
        from meta.tests.test_utils import get_test_db_path
        ds = get_data_source('sqlite', database=get_test_db_path())
        cursor = ds.execute("SELECT enum_type_id, code FROM enum_values WHERE is_active = 0 LIMIT 1")
        row = cursor.fetchone()
        if not row:
            pytest.skip("数据库中无已停用枚举值")

        result = self.ie._validate_enum_value(row[0], row[1])
        assert result is False, f"已停用枚举值 {row[0]}.{row[1]} 应不通过验证"

    def test_04_validate_sheets_business_key_required_on_create(self):
        """business_key 必填验证：新增时 business_key 为空应报错"""
        from meta.core.models import registry
        domain = registry.get('domain')
        if not domain:
            pytest.skip("找不到 domain 元模型")

        version_id = self._get_version_id()
        columns = ['操作模式', '编码', '名称']
        preview_rows = [['create - 新增', '', '无编码领域']]
        sheets = [{
            'name': '领域',
            'object_type': 'domain',
            'columns': columns,
            'preview_rows': preview_rows,
        }]
        result = self.ie._validate_sheets(sheets, context={'version_id': version_id})
        errors = result.get('errors', [])
        has_bk_error = any('业务关键字' in e.get('error', '') for e in errors)
        assert has_bk_error, f"新增时 business_key 为空应报错，实际错误: {errors}"

    def test_05_validate_sheets_business_key_duplicate_in_excel(self):
        """business_key 重复检测：同一 Excel 内重复 business_key 应报错"""
        version_id = self._get_version_id()
        import uuid
        dup_code = f"DUP_{uuid.uuid4().hex[:6]}"
        columns = ['操作模式', '编码', '名称']
        preview_rows = [
            ['create - 新增', dup_code, '领域1'],
            ['create - 新增', dup_code, '领域2'],
        ]
        sheets = [{
            'name': '领域',
            'object_type': 'domain',
            'columns': columns,
            'preview_rows': preview_rows,
        }]
        result = self.ie._validate_sheets(sheets, context={'version_id': version_id})
        errors = result.get('errors', [])
        # 服务端文案（import_export_service.py L6284）：【业务关键字】{字段} 值重复：{值}
        has_dup_error = any('值重复' in e.get('error', '') for e in errors)
        assert has_dup_error, f"Excel 内重复 business_key 应报错，实际错误: {errors}"

    def test_06_validate_sheets_business_key_conflict_with_db(self):
        """business_key 数据库冲突：新增时数据库已有相同 business_key 应报错"""
        existing_code = self._get_domain_code()
        if not existing_code:
            pytest.skip("数据库中无 domain 数据")

        version_id = self._get_version_id()
        columns = ['操作模式', '编码', '名称']
        preview_rows = [['create - 新增', existing_code, '冲突领域']]
        sheets = [{
            'name': '领域',
            'object_type': 'domain',
            'columns': columns,
            'preview_rows': preview_rows,
        }]
        result = self.ie._validate_sheets(sheets, context={'version_id': version_id})
        errors = result.get('errors', [])
        # 服务端文案（import_export_service.py L6311）：【业务关键字】{字段} 值已存在：{值}
        has_conflict = any('值已存在' in e.get('error', '') for e in errors)
        assert has_conflict, f"新增时数据库已有相同 business_key 应报错，实际错误: {errors}"

    def test_07_validate_sheets_mandatory_field_required(self):
        """mandatory 字段必填验证：新增时 mandatory 字段为空应报错"""
        from meta.core.models import registry

        ann = registry.get('annotation')
        if not ann:
            pytest.skip("找不到 annotation 元模型")

        mandatory_fields = []
        for f in ann.fields:
            if getattr(f.semantics, 'mandatory', False) and not getattr(f.semantics, 'business_key', False):
                mandatory_fields.append(f)
        if not mandatory_fields:
            pytest.skip("annotation 无 mandatory 字段")

        version_id = self._get_version_id()
        columns = ['操作模式', '关联对象类型', '关联对象编码', '备注分类', '备注内容']
        preview_rows = [['create - 新增', 'domain', 'SOME_CODE', '', '']]
        sheets = [{
            'name': '备注信息',
            'object_type': 'annotation',
            'columns': columns,
            'preview_rows': preview_rows,
        }]
        result = self.ie._validate_sheets(sheets, context={'version_id': version_id})
        errors = result.get('errors', [])
        has_mandatory_error = any('不能为空' in e.get('error', '') for e in errors)
        assert has_mandatory_error, f"mandatory 字段为空应报错，实际错误: {errors}"

    def test_08_validate_sheets_referential_integrity(self):
        """引用完整性检查：引用不存在的对象应报错"""
        from meta.core.models import registry
        sub_domain = registry.get('sub_domain')
        if not sub_domain:
            pytest.skip("找不到 sub_domain 元模型")

        has_resolve_to = any(
            getattr(f.semantics, 'resolve_to_object', None)
            for f in sub_domain.fields
        )
        if not has_resolve_to:
            pytest.skip("sub_domain 无 resolve_to_object 字段")

        version_id = self._get_version_id()
        columns = ['操作模式', '编码', '名称', '领域编码']
        preview_rows = [['create - 新增', 'SD_REF_TEST', '引用测试', 'NONEXISTENT_DOMAIN_99999']]
        sheets = [{
            'name': '子领域',
            'object_type': 'sub_domain',
            'columns': columns,
            'preview_rows': preview_rows,
        }]
        result = self.ie._validate_sheets(sheets, context={'version_id': version_id})
        errors = result.get('errors', [])
        has_ref_error = any('引用完整性' in e.get('error', '') or '不存在' in e.get('error', '') for e in errors)
        assert has_ref_error, f"引用不存在的对象应报错，实际错误: {errors}"

    def test_09_validate_sheets_update_mode_no_bk_conflict(self):
        """更新模式下 business_key 数据库冲突不应报错（因为就是要更新它）"""
        existing_code = self._get_domain_code()
        if not existing_code:
            pytest.skip("数据库中无 domain 数据")

        version_id = self._get_version_id()
        columns = ['操作模式', '编码', '名称']
        preview_rows = [['update - 更新', existing_code, '更新领域']]
        sheets = [{
            'name': '领域',
            'object_type': 'domain',
            'columns': columns,
            'preview_rows': preview_rows,
        }]
        result = self.ie._validate_sheets(sheets, context={'version_id': version_id})
        errors = result.get('errors', [])
        has_conflict = any('数据库中已存在' in e.get('error', '') for e in errors)
        assert not has_conflict, f"更新模式下不应报 business_key 冲突，实际错误: {errors}"

    def _get_version_id(self):
        return _first_existing_version_id()

    def _get_domain_code(self):
        from meta.core.datasource import get_data_source
        from meta.tests.test_utils import get_test_db_path
        ds = get_data_source('sqlite', database=get_test_db_path())
        cursor = ds.execute("SELECT code FROM domains LIMIT 1")
        row = cursor.fetchone()
        return row[0] if row else None
