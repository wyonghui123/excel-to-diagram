# -*- coding: utf-8 -*-
"""前端通用化守卫 —— 三条口径只减不增。

依据 docs/specs/spec-bo-generalization-p8-2026-12-12.md §10.5（前端盘点 F3）：
  1. `src/views/**` 不得新增 pageSize 字面量：分页大小应由 ui_view_config 的
     pageSize 或列表组件统一决策，页面只读元数据；
  2. 生产前端不得新增硬编码 '/api/' 前缀：应走 @/utils/httpClient 的
     API_BASE / API_BASE_V2。平台客户端 src/utils/api.js、src/utils/httpClient.js
     与测试工厂 src/test/** 是合法单点，不计入；
  3. 不得新增本地字面量状态映射（STATUS_LABEL* / statusOptions / statusMap 直接
     赋值为 [ 或 { 字面量）：状态中文与色调应来自后端枚举
     （useEnumMeta / columns.enum_values）或唯一真源 src/constants/taskStatus.js
     （task.v1 状态，后端暂无 label 端点，见该文件头注释）；
  4. src/constants/taskStatus.js 的状态键集合必须与后端
     meta/core/task_schema.py::TASK_STATUSES 逐项一致（只比代码集合，不看文案）：
     该文件是展示副本，候选枚举以 task_schema 为准，前端不得先长出后端没有的状态。
  5. 不得新增 `const ELEMENT_PLUS_WIDGET_MAP`：字段类型/编辑类型 → el-* 控件的
     映射只允许在 src/utils/fieldWidgets.js（resolveWidgetComponent /
     resolveWidgetByFieldType / resolveWidgetByEditType），组件内再建一份会漂移
     （历史两份已出现 `number` 别名差异，见 spec §15.3）。
  6. src/views/self-service/** 不得出现本地只读格式化（`replace('T'` 与
     三元 `? '是' : '否'`）：只读描述档的日期/布尔/空值口径由
     src/utils/viewDescriptor.js 单点提供（spec §15.7）。
  7. `const NON_HIERARCHY_LABELS` 只允许出现在 src/services/meta/hierarchyService.js：
     非层级对象的中文名/图标曾在该文件与 useHierarchyTypes.js 各存一份
     （spec §16.2 F14-A1）。

棘轮语义：实测更小时自动写回基线（只降不升），与 ssot_adoption / layering 一致。
基线文件：meta/tests/frontend_convention_baseline.json。
"""
import json
import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / 'src'
BASELINE_PATH = Path(__file__).resolve().parent / 'frontend_convention_baseline.json'

SOURCE_SUFFIXES = ('.vue', '.js', '.ts')
TEST_MARKERS = ('__tests__', '.spec.', '.test.')

_PAGE_SIZE_LITERAL = re.compile(r'pageSize:\s*\d+')
_RAW_API_PREFIX = re.compile(r'''['"]/api/''')
_LOCAL_STATUS_MAP = re.compile(
    r'^\s*(?:export\s+)?const\s+\w*(?:STATUS_LABELS|STATUS_LABEL|statusOptions|statusMap)'
    r'\s*=\s*(?:Object\.freeze\()?\s*[\[{]', re.M)
#: 规则 5：字段控件映射表（只允许出现在 src/utils/fieldWidgets.js，见 ::_element_widget_map_files）。
_ELEMENT_WIDGET_MAP_DEF = re.compile(r'^\s*const\s+ELEMENT_PLUS_WIDGET_MAP\s*=', re.M)
#: 规则 6：自助页本地只读格式化（日期 ISO 截断 / 布尔中文三元）。
_SELF_SERVICE_LOCAL_FORMAT = re.compile(r"replace\(\s*'T'|\?\s*'是'\s*:\s*'否'")
#: 规则 7：非层级对象中文名（唯一真源在 hierarchyService）。
_NON_HIERARCHY_LABELS_DEF = re.compile(
    r'^\s*(?:export\s+)?const\s+NON_HIERARCHY_LABELS\s*=', re.M)
_NON_HIERARCHY_LABELS_ALLOW = frozenset({'src/services/meta/hierarchyService.js'})

#: 平台客户端与测试工厂：'/api/' 前缀是它们的职责，不计入规则 2。
#: useDynamicFilterOptions 按后端声明的 options_source.url 前缀路由到
#: httpClient 命名空间（只比较前缀、不发请求），同属该职责。
_RAW_API_ALLOW = frozenset({
    'src/utils/api.js',
    'src/utils/httpClient.js',
    'src/components/business/MetaListPage/useDynamicFilterOptions.js',
})
_TEST_DIR_PREFIX = 'src/test/'

#: 规则 4：前端任务状态展示副本（唯一真源文件）。
_TASK_STATUS_JS = ROOT / 'src' / 'constants' / 'taskStatus.js'


def _load_baseline():
    return json.loads(BASELINE_PATH.read_text(encoding='utf-8'))


def _shrink(**updates):
    """实测值更小时写回基线；只读环境忽略。"""
    baseline = _load_baseline()
    changed = {k: v for k, v in updates.items() if baseline.get(k) != v}
    if not changed:
        return
    baseline.update(changed)
    baseline['updated_at'] = 'auto'
    try:
        BASELINE_PATH.write_text(
            json.dumps(baseline, ensure_ascii=False, indent=2) + '\n',
            encoding='utf-8')
    except OSError:
        pass


def _production_files():
    for path in SRC.rglob('*'):
        if path.suffix not in SOURCE_SUFFIXES:
            continue
        if '__tests__' in path.parts or any(m in path.name for m in TEST_MARKERS):
            continue
        yield path


def _views_page_size_files():
    result = []
    for path in _production_files():
        rel = path.relative_to(ROOT).as_posix()
        if not rel.startswith('src/views/'):
            continue
        if _PAGE_SIZE_LITERAL.search(path.read_text(encoding='utf-8', errors='ignore')):
            result.append(rel)
    return sorted(result)


def _raw_api_prefix_files():
    result = []
    for path in _production_files():
        rel = path.relative_to(ROOT).as_posix()
        if rel in _RAW_API_ALLOW or rel.startswith(_TEST_DIR_PREFIX):
            continue
        if _RAW_API_PREFIX.search(path.read_text(encoding='utf-8', errors='ignore')):
            result.append(rel)
    return sorted(result)


def _local_status_map_files():
    result = []
    for path in _production_files():
        if _LOCAL_STATUS_MAP.search(path.read_text(encoding='utf-8', errors='ignore')):
            result.append(path.relative_to(ROOT).as_posix())
    return sorted(result)


def _element_widget_map_files():
    """规则 5：出现 `const ELEMENT_PLUS_WIDGET_MAP` 的生产文件（应始终为空）。"""
    result = []
    for path in _production_files():
        if _ELEMENT_WIDGET_MAP_DEF.search(path.read_text(encoding='utf-8', errors='ignore')):
            result.append(path.relative_to(ROOT).as_posix())
    return sorted(result)


def _self_service_local_format_files():
    """规则 6：自助页出现本地只读格式化的文件。"""
    result = []
    for path in _production_files():
        rel = path.relative_to(ROOT).as_posix()
        if not rel.startswith('src/views/self-service/'):
            continue
        if _SELF_SERVICE_LOCAL_FORMAT.search(path.read_text(encoding='utf-8', errors='ignore')):
            result.append(rel)
    return sorted(result)


def _non_hierarchy_label_files():
    """规则 7：定义 NON_HIERARCHY_LABELS 的文件（只允许 hierarchyService）。"""
    result = []
    for path in _production_files():
        rel = path.relative_to(ROOT).as_posix()
        if rel in _NON_HIERARCHY_LABELS_ALLOW:
            continue
        if _NON_HIERARCHY_LABELS_DEF.search(path.read_text(encoding='utf-8', errors='ignore')):
            result.append(rel)
    return sorted(result)


def test_views_page_size_literal_ratchet():
    baseline = _load_baseline()
    actual = _views_page_size_files()
    limit = baseline['views_page_size_literal_files']
    added = sorted(set(actual) - set(baseline['views_page_size_literal_list']))
    assert len(actual) <= limit, (
        'src/views 新增了 pageSize 字面量：{0} > {1}。'
        '请把分页大小声明到 BO YAML 的 ui_view_config.pageSize，页面读元数据，'
        '不要写死数字。新增文件：{2}'.format(len(actual), limit, added))
    _shrink(views_page_size_literal_files=len(actual),
            views_page_size_literal_list=actual)


def test_raw_api_prefix_ratchet():
    baseline = _load_baseline()
    actual = _raw_api_prefix_files()
    limit = baseline['raw_api_prefix_files']
    added = sorted(set(actual) - set(baseline['raw_api_prefix_list']))
    assert len(actual) <= limit, (
        '生产前端新增了硬编码 "/api/" 前缀：{0} > {1}。'
        '请改用 @/utils/httpClient（API_BASE / API_BASE_V2 单点，含认证与错误处理）。'
        '新增文件：{2}'.format(len(actual), limit, added))
    _shrink(raw_api_prefix_files=len(actual),
            raw_api_prefix_list=actual)


def test_local_status_map_ratchet():
    baseline = _load_baseline()
    actual = _local_status_map_files()
    limit = baseline['local_status_map_files']
    added = sorted(set(actual) - set(baseline['local_status_map_list']))
    assert len(actual) <= limit, (
        '新增了本地字面量状态映射：{0} > {1}。'
        '状态中文/色调请改用后端枚举（useEnumMeta / columns.enum_values），'
        '任务状态统一走 src/constants/taskStatus.js 的 statusLabel()/statusTone()，'
        '不要各自新建映射表。新增文件：{2}'.format(len(actual), limit, added))
    _shrink(local_status_map_files=len(actual),
            local_status_map_list=actual)


def test_element_widget_map_ratchet():
    """规则 5：组件内不得再建字段控件映射表（唯一入口 src/utils/fieldWidgets.js）。"""
    baseline = _load_baseline()
    actual = _element_widget_map_files()
    limit = baseline['element_widget_map_files']
    assert len(actual) <= limit, (
        '检测到组件内新增 ELEMENT_PLUS_WIDGET_MAP：{0} > {1}。'
        '字段类型/编辑类型 → el-* 控件请改用 @/utils/fieldWidgets 的 '
        'resolveWidgetComponent / resolveWidgetByFieldType / resolveWidgetByEditType，'
        '不要在组件内再建一份映射。新增文件：{2}'.format(len(actual), limit, actual))
    _shrink(element_widget_map_files=len(actual),
            element_widget_map_list=actual)


def test_self_service_local_format_guard():
    """规则 6：自助页不得自写只读格式化（口径单点在 viewDescriptor.js）。"""
    baseline = _load_baseline()
    actual = _self_service_local_format_files()
    limit = baseline['self_service_local_format_files']
    assert len(actual) <= limit, (
        '自助页新增了本地只读格式化：{0} > {1}。'
        '日期/布尔/空值口径请走 @/utils/viewDescriptor 的 formatCell / formatValue，'
        '不要在页面里写 replace(\'T\') 或 ? \'是\' : \'否\'。新增文件：{2}'.format(
            len(actual), limit, actual))
    _shrink(self_service_local_format_files=len(actual),
            self_service_local_format_list=actual)


def test_non_hierarchy_labels_single_source():
    """规则 7：非层级对象中文名只允许 hierarchyService 定义一份。"""
    baseline = _load_baseline()
    actual = _non_hierarchy_label_files()
    limit = baseline['non_hierarchy_labels_files']
    assert len(actual) <= limit, (
        '检测到 NON_HIERARCHY_LABELS 出现第二份定义：{0} > {1}。'
        '该表唯一真源是 src/services/meta/hierarchyService.js，'
        'useHierarchyTypes 等消费方请直接引用，不要复制。新增文件：{2}'.format(
            len(actual), limit, actual))
    _shrink(non_hierarchy_labels_files=len(actual),
            non_hierarchy_labels_list=actual)


def _js_task_status_keys():
    text = _TASK_STATUS_JS.read_text(encoding='utf-8')
    block = re.search(r'export const TASK_STATUS_LABELS = \{(.*?)\n\}', text, re.S)
    assert block, 'taskStatus.js 的 TASK_STATUS_LABELS 结构变了，请同步本守卫'
    return set(re.findall(r'^\s+(\w+):', block.group(1), re.M))


def test_task_status_frontend_parity():
    """前端 taskStatus.js 与后端 TASK_STATUSES 的键集合必须一致。"""
    from meta.core.task_schema import TASK_STATUSES

    js_keys = _js_task_status_keys()
    backend = set(TASK_STATUSES)
    assert js_keys == backend, (
        'taskStatus.js 与后端 TASK_STATUSES 漂移：前端多出 {0}，前端缺少 {1}。'
        '前端只是展示副本，候选枚举以 meta/core/task_schema.py 为准；'
        '新增/删除任务状态请先改后端，再同步 statusLabel()/statusTone()。'
        .format(sorted(js_keys - backend), sorted(backend - js_keys)))