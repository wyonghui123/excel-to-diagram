# -*- coding: utf-8 -*-
"""前端分层守卫（spec-platform-layering-execution-kernel-2026-12-01 TR-006）。

规则（只约束生产代码，测试文件不计入冻结）：
  1. `src/views/**` 不得新增 axios / fetch 直连，HTTP 调用应落在 services 层；
  2. `src/components/**` 不得新增对 `views/` 的 import，组件只依赖 components /
     composables / services，反向依赖视图视为分层违规；
  3. `src/utils/**`（FE-L0 纯工具）不得 import `views/` 或 `components/`；
  4. `src/platform/**`（FE-L0 平台能力包）不得 import `views/`、`stores/`、
     `services/`、`router/` 与 `components/business/`；
  5. 业务侧（views / components / services / stores）不得深层 import
     `composables/useMermaid/**` 或 `platform/diagram/MermaidComponent.vue`，
     必须经 `@/platform/diagram`（含 `syntax.js` / `annotation.js` 纯 JS 子入口）消费；
  6. FE-L1 业务平台（services / components/business|common / composables/useMeta*）
     不得 import `views/`（components 由规则 2 覆盖，此规则补齐 services 与 composables）；
  7. FE-L1 业务平台不得 import `stores/`（横切，B→X）；
  8. FE-L0 技术平台中尚未被规则 3/4 覆盖的 constants / styles / components/ui
     不得 import `views/`（T→D）；
  9. FE-L1 服务/composable 与横切 stores 不得 import `components/` 或 `views/`
     （R11，服务与状态层只依赖下层能力）；
 10. FE-L1 primitive 组件不得 import engine 组件（R10，基础控件不反向依赖页面编排）。

存量冻结为下列文件集合，只减不增；新增违规即红（TBD-7）。

注：WP1a 已将 MetaTable / MetaListPage 等业务组件迁入 `src/components/business/**`，
`common` 仅保留 App Shell 与少量 ui 遗留项；守卫仍只守「组件不得反向依赖页面」这条边界。
"""
import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[3]
SRC_DIR = REPO_ROOT / 'src'
VIEWS_DIR = REPO_ROOT / 'src' / 'views'
COMPONENTS_DIR = REPO_ROOT / 'src' / 'components'
UTILS_DIR = REPO_ROOT / 'src' / 'utils'
PLATFORM_DIR = REPO_ROOT / 'src' / 'platform'
BUSINESS_DIRS = (
    SRC_DIR / 'views',
    SRC_DIR / 'components',
    SRC_DIR / 'services',
    SRC_DIR / 'stores',
)

SOURCE_SUFFIXES = frozenset({'.vue', '.js', '.ts'})
TEST_MARKERS = ('__tests__', '.spec.', '.test.')

#: 生产 view 直连 HTTP 的存量（仅 OrgFunctionPanel.vue，3 处 axios 调用）。
FROZEN_VIEW_HTTP_FILES = frozenset({
    'src/views/SystemManagement/components/OrgFunctionPanel.vue',
})

#: 生产 components 反向 import views 的存量（WP1a-1 已清零）。
FROZEN_COMPONENT_VIEW_FILES = frozenset()

#: 生产 utils 反向依赖 views/components 的存量（当前为 0）。
FROZEN_UTILS_UPWARD_FILES = frozenset()

#: 生产 platform 向上依赖 views/stores/services/router/business 的存量（当前为 0）。
FROZEN_PLATFORM_UPWARD_FILES = frozenset()

#: 业务侧深层引用图表包内部的存量（只减不增）。
#: - components/AADiagramApp.vue：已标注 @deprecated 且无生产引用，下轮清理时整体删除。
#: - components/MermaidComponent.vue 已于 WP2 迁入 platform/diagram，条目已删除。
FROZEN_DIAGRAM_INTERNAL_FILES = frozenset({
    'src/components/AADiagramApp.vue',
})

#: FE-L1 业务平台目录（components/common 由规则 2 覆盖 views 依赖，此处仍算 B 层）。
BUSINESS_PLATFORM_DIRS = (
    SRC_DIR / 'services',
    SRC_DIR / 'components' / 'business',
    SRC_DIR / 'components' / 'common',
)

#: R11 约束目录：服务 / 状态 / 组合式函数层，不得反向依赖 UI。
SERVICE_STORE_COMPOSABLE_DIRS = (
    SRC_DIR / 'services',
    SRC_DIR / 'stores',
    SRC_DIR / 'composables',
)

#: FE-L0 技术平台中规则 3/4 未覆盖的目录（platform / utils 已有独立规则）。
TECHNICAL_PLATFORM_DIRS = (
    SRC_DIR / 'constants',
    SRC_DIR / 'styles',
    SRC_DIR / 'components' / 'ui',
)

#: B→D：业务平台反向依赖 views 的存量（WP1a-1 已清零，components/common 待 T5 拆分归位）。
FROZEN_BUSINESS_DOMAIN_FILES = frozenset()

#: B→X：业务平台 import stores（横切）的存量（只减不增，目标 0）。
FROZEN_BUSINESS_CROSSCUT_FILES = frozenset({
    'src/components/common/AppLayout/AppLayout.vue',
    'src/components/common/AppRootLayout.vue',
    'src/components/business/DetailPage/DetailPage.vue',
    'src/components/business/ExportDialog/ExportDialog.vue',
    'src/components/business/MetaListPage/MetaListPage.vue',
    'src/components/business/MetaResourcePage.vue',
    'src/components/business/MultiObjectManagementPage/MultiObjectManagementPage.vue',
    'src/components/business/ObjectPage/AssociationSection.vue',
    'src/components/business/ObjectPage/ObjectRelationsSection.vue',
    'src/components/business/PageShell/PageShell.vue',
    'src/components/business/RelationScopeTree/RelationScopeTree.vue',
    'src/components/business/TenantBadge.vue',
    'src/components/business/TenantNotice.vue',
    'src/components/business/TenantSwitcher.vue',
    'src/components/common/TopNavHeader/TopNavHeader.vue',
    'src/composables/useMetaList.js',
    'src/services/platform/DateFormatService.js',
    'src/services/platform/baseService.js',
    'src/services/platform/graphqlClient.js',
    'src/services/platform/rfLocalState.js',
})

#: T→D：constants / styles / components/ui 反向依赖 views 的存量（T4 已迁走 pageTypes，当前 0）。
FROZEN_PLATFORM_DOMAIN_FILES = frozenset()

#: R11：services / stores / composables 反向依赖 components/views 的存量（WP3 已清零）。
FROZEN_SERVICE_UI_IMPORT_FILES = frozenset()

#: R10：primitive（基础控件 / 弹窗）与 engine（页面级编排）文件名单。
PRIMITIVE_FILES = (
    COMPONENTS_DIR / 'business' / 'MetaTable.vue',
    COMPONENTS_DIR / 'business' / 'MetaForm.vue',
    COMPONENTS_DIR / 'business' / 'MetaDialog.vue',
    COMPONENTS_DIR / 'bo' / 'StateTransitionButtons.vue',
    COMPONENTS_DIR / 'business' / 'ImportDialog' / 'ImportDialog.vue',
    COMPONENTS_DIR / 'business' / 'ExportDialog' / 'ExportDialog.vue',
)
ENGINE_FILES = (
    COMPONENTS_DIR / 'business' / 'MetaListPage' / 'MetaListPage.vue',
    COMPONENTS_DIR / 'business' / 'DetailPage' / 'DetailPage.vue',
    COMPONENTS_DIR / 'business' / 'DetailPage' / 'AssociationSection.vue',
    COMPONENTS_DIR / 'business' / 'ObjectPage' / 'ObjectPage.vue',
    COMPONENTS_DIR / 'business' / 'ObjectPage' / 'AssociationSection.vue',
    COMPONENTS_DIR / 'business' / 'MultiObjectHubPage' / 'MultiObjectHubPage.vue',
    COMPONENTS_DIR / 'business' / 'PageShell' / 'PageShell.vue',
)

#: R10：primitive 反向依赖 engine 的存量（迁移后当前 0）。
FROZEN_PRIMITIVE_ENGINE_IMPORT_FILES = frozenset()

VIEW_HTTP_RE = re.compile(
    r"from\s+['\"]axios['\"]|require\(\s*['\"]axios['\"]\s*\)|\bfetch\s*\(",
)
DOMAIN_IMPORT_RE = re.compile(
    r"(?:from|import\()\s*['\"][^'\"]*views/",
)
CROSSCUT_IMPORT_RE = re.compile(
    r"(?:from|import\()\s*['\"][^'\"]*stores/",
)
UTILS_UPWARD_IMPORT_RE = re.compile(
    r"(?:from|import\()\s*['\"][^'\"]*(?:views|components)/",
)
PLATFORM_UPWARD_IMPORT_RE = re.compile(
    r"(?:from|import\()\s*['\"][^'\"]*(?:views|stores|services|router)/"
    r"|(?:from|import\()\s*['\"][^'\"]*components/business/",
)
SERVICE_UI_IMPORT_RE = re.compile(
    r"(?:from|import\()\s*['\"][^'\"]*(?:components|views)/",
)
PRIMITIVE_ENGINE_IMPORT_RE = re.compile(
    r"(?:from|import\()\s*['\"][^'\"]*(?:%s)" % '|'.join(
        sorted({path.stem for path in ENGINE_FILES})
    ),
)
DIAGRAM_INTERNAL_IMPORT_RE = re.compile(
    r"(?:from|import\()\s*['\"][^'\"]*composables/useMermaid/"
    r"|(?:from|import\()\s*['\"][^'\"]*MermaidComponent\.vue['\"]",
)


def _is_test_file(path):
    rel = path.as_posix()
    return any(marker in rel for marker in TEST_MARKERS)


def _iter_sources(root):
    """产出 root 下的非测试源文件。"""
    if not root.is_dir():
        return
    for path in root.rglob('*'):
        if not path.is_file() or path.suffix not in SOURCE_SUFFIXES:
            continue
        if _is_test_file(path):
            continue
        yield path


def _scan_files(files, pattern, base=None):
    """返回 files 中命中 pattern 的文件（相对 base 的 POSIX 路径）。"""
    base = base or REPO_ROOT
    found = set()
    for path in files:
        try:
            text = path.read_text(encoding='utf-8')
        except (OSError, UnicodeDecodeError):
            continue
        if pattern.search(text):
            found.add(path.relative_to(base).as_posix())
    return found


def _scan(root, pattern, base=None):
    """返回 root 下命中 pattern 的非测试源文件（相对 base 的 POSIX 路径）。"""
    return _scan_files(_iter_sources(root), pattern, base)


def _scan_many(roots, pattern, base=None):
    found = set()
    for root in roots:
        found |= _scan(root, pattern, base)
    return found


def _scan_business_platform(pattern):
    """扫描 FE-L1 业务平台（services / components/business|common / composables/useMeta*）。"""
    files = []
    for root in BUSINESS_PLATFORM_DIRS:
        files.extend(_iter_sources(root))
    files.extend(
        path for path in _iter_sources(SRC_DIR / 'composables')
        if path.name.startswith('useMeta')
    )
    return _scan_files(files, pattern)


def test_views_no_new_direct_http():
    actual = _scan(VIEWS_DIR, VIEW_HTTP_RE)
    added = sorted(actual - FROZEN_VIEW_HTTP_FILES)
    assert not added, 'views 新增直连 HTTP（应下沉 services）：%s' % added


def test_components_no_new_view_imports():
    actual = _scan(COMPONENTS_DIR, DOMAIN_IMPORT_RE)
    added = sorted(actual - FROZEN_COMPONENT_VIEW_FILES)
    assert not added, 'components 新增对 views 的反向依赖：%s' % added


def test_business_platform_no_domain_imports():
    actual = _scan_business_platform(DOMAIN_IMPORT_RE)
    added = sorted(actual - FROZEN_BUSINESS_DOMAIN_FILES)
    assert not added, '业务平台新增对 views 的反向依赖（B→D）：%s' % added


def test_business_platform_no_crosscut_imports():
    actual = _scan_business_platform(CROSSCUT_IMPORT_RE)
    added = sorted(actual - FROZEN_BUSINESS_CROSSCUT_FILES)
    assert not added, '业务平台新增对 stores 的依赖（B→X）：%s' % added


def test_services_no_ui_imports():
    actual = _scan_many(SERVICE_STORE_COMPOSABLE_DIRS, SERVICE_UI_IMPORT_RE)
    added = sorted(actual - FROZEN_SERVICE_UI_IMPORT_FILES)
    assert not added, 'services/stores/composables 新增对 components/views 的依赖（R11）：%s' % added


def test_primitives_no_engine_imports():
    actual = _scan_files(PRIMITIVE_FILES, PRIMITIVE_ENGINE_IMPORT_RE)
    added = sorted(actual - FROZEN_PRIMITIVE_ENGINE_IMPORT_FILES)
    assert not added, 'primitive 组件新增对 engine 组件的依赖（R10）：%s' % added


def test_technical_platform_no_domain_imports():
    actual = _scan_many(TECHNICAL_PLATFORM_DIRS, DOMAIN_IMPORT_RE)
    added = sorted(actual - FROZEN_PLATFORM_DOMAIN_FILES)
    assert not added, '技术平台新增对 views 的依赖（T→D）：%s' % added


def test_utils_no_upward_imports():
    actual = _scan(UTILS_DIR, UTILS_UPWARD_IMPORT_RE)
    added = sorted(actual - FROZEN_UTILS_UPWARD_FILES)
    assert not added, 'utils 新增对 views/components 的反向依赖：%s' % added


def test_platform_no_upward_imports():
    actual = _scan(PLATFORM_DIR, PLATFORM_UPWARD_IMPORT_RE)
    added = sorted(actual - FROZEN_PLATFORM_UPWARD_FILES)
    assert not added, 'platform 新增向上依赖（views/stores/services/router/business）：%s' % added


def test_business_no_deep_diagram_imports():
    actual = set()
    for root in BUSINESS_DIRS:
        actual |= _scan(root, DIAGRAM_INTERNAL_IMPORT_RE)
    added = sorted(actual - FROZEN_DIAGRAM_INTERNAL_FILES)
    assert not added, '业务侧深层引用图表包内部（应经 @/platform/diagram）：%s' % added


def test_guard_detects_violation(tmp_path):
    view = tmp_path / 'views' / 'BadView.vue'
    view.parent.mkdir()
    view.write_text(
        "<script setup>\nimport axios from 'axios'\naxios.get('/api/x')\n</script>\n",
        encoding='utf-8')
    comp = tmp_path / 'components' / 'BadComponent.vue'
    comp.parent.mkdir()
    comp.write_text(
        "<script setup>\nimport Panel from '@/views/Foo.vue'\n</script>\n",
        encoding='utf-8')

    assert _scan(tmp_path / 'views', VIEW_HTTP_RE, base=tmp_path) == {'views/BadView.vue'}
    assert _scan(tmp_path / 'components', DOMAIN_IMPORT_RE,
                 base=tmp_path) == {'components/BadComponent.vue'}

    util = tmp_path / 'utils' / 'badUtils.js'
    util.parent.mkdir()
    util.write_text("import X from '@/views/Foo.vue'\n", encoding='utf-8')
    assert _scan(tmp_path / 'utils', UTILS_UPWARD_IMPORT_RE,
                 base=tmp_path) == {'utils/badUtils.js'}

    platform = tmp_path / 'platform' / 'badPlatform.js'
    platform.parent.mkdir()
    platform.write_text("import svc from '@/services/enumService'\n", encoding='utf-8')
    assert _scan(tmp_path / 'platform', PLATFORM_UPWARD_IMPORT_RE,
                 base=tmp_path) == {'platform/badPlatform.js'}

    deep_view = tmp_path / 'views' / 'DeepDiagramView.vue'
    deep_view.write_text(
        "<script setup>\nimport { useTooltip } from '@/composables/useMermaid/tooltip/useTooltip.js'\n</script>\n",
        encoding='utf-8')
    assert _scan(tmp_path / 'views', DIAGRAM_INTERNAL_IMPORT_RE,
                 base=tmp_path) == {'views/DeepDiagramView.vue'}

    service = tmp_path / 'services' / 'badService.js'
    service.parent.mkdir()
    service.write_text("import V from '@/views/Foo.vue'\n", encoding='utf-8')
    assert _scan(tmp_path / 'services', DOMAIN_IMPORT_RE,
                 base=tmp_path) == {'services/badService.js'}

    store_user = tmp_path / 'components' / 'BadStoreUser.vue'
    store_user.write_text(
        "<script setup>\nimport { useAuthStore } from '@/stores/authStore'\n</script>\n",
        encoding='utf-8')
    assert _scan(tmp_path / 'components', CROSSCUT_IMPORT_RE,
                 base=tmp_path) == {'components/BadStoreUser.vue'}

    page_types = tmp_path / 'constants' / 'badPageTypes.js'
    page_types.parent.mkdir()
    page_types.write_text(
        "export const Foo = () => import('@/views/Foo.vue')\n", encoding='utf-8')
    assert _scan_many([tmp_path / 'constants'], DOMAIN_IMPORT_RE,
                      base=tmp_path) == {'constants/badPageTypes.js'}