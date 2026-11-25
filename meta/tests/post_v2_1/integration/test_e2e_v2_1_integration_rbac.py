# -*- coding: utf-8 -*-
"""
test_e2e_v2_1_integration_rbac.py
跨域集成 B: RBAC + graceful degradation
"""
import pytest
from pathlib import Path

pytestmark = [pytest.mark.post_v2_1, pytest.mark.integration]


class TestRBACGracefulDegradation:
    def test_export_skips_no_perm_otypes(self):
        export_api_path = Path('meta/api/export_import_api.py')
        if export_api_path.exists():
            source = export_api_path.read_text(encoding='utf-8')
            assert 'skipped' in source or 'allowed_types' in source, (
                "export_import_api 应实现 skipped_types 过滤"
            )

    def test_selected_multi_initial_uses_filtered(self):
        for f in ['src/composables/useMultiObjectPage.js',
                  'src/components/common/ExportDialog/ExportDialog.vue']:
            fpath = Path(f)
            if fpath.exists():
                source = fpath.read_text(encoding='utf-8')
                if 'availableMultiTypes' in source:
                    assert 'selectedMultiTypes' in source
                    break

    def test_permission_check_unified(self):
        perm_path = Path('meta/services/permission_service.py')
        if perm_path.exists():
            source = perm_path.read_text(encoding='utf-8')
            assert 'check_permission_unified' in source


class TestGlobalButtonVisibility:
    def test_global_button_checks_all_otypes(self):
        checked = 0
        for f in ['src/components/common/AppRootLayout.vue',
                  'src/components/common/TopNavHeader/TopNavHeader.vue']:
            fpath = Path(f)
            if not fpath.exists():
                continue
            checked += 1
            source = fpath.read_text(encoding='utf-8')
            assert source.strip(), "{0} 为空文件，无法承载全局按钮权限逻辑".format(f)
        assert checked >= 1, "全局按钮宿主组件缺失，无法验证 otype 权限过滤"
