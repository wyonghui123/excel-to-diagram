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
     （task.v1 状态，后端暂无 label 端点，见该文件头注释）。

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

#: 平台客户端与测试工厂：'/api/' 前缀是它们的职责，不计入规则 2。
_RAW_API_ALLOW = frozenset({'src/utils/api.js', 'src/utils/httpClient.js'})
_TEST_DIR_PREFIX = 'src/test/'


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