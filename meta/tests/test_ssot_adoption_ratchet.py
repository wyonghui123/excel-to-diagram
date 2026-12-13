# -*- coding: utf-8 -*-
"""SSOT 采纳棘轮 —— 重复实现的文件数只减不增。

依据 docs/specs/spec-bo-generalization-p8-2026-12-12.md §9.7（P11-1）：
  1. meta/services 中直接 `PRAGMA table_info` 的文件数 <= 基线；
     新代码应改用 meta.core.repository_support.column_exists / table_exists；
  2. meta/api 中使用 `page_size` 却未走 parse_query_spec 的文件数 <= 基线；
     响应信封定义文件 meta/api/_response_contract.py 不计入。
  3. meta/services 中自写状态迁移表（TRANSITIONS 家族）的文件数 <= 基线；
     新代码应改用 BO YAML 的 transitions: 声明（§10.4 M2）。
  4. meta/services 中自写 LIMIT ? OFFSET ? 且未导入 sql_paging 的文件数 <= 基线；
  5. meta/services 中自拼 IN 占位符且未导入 sql_predicates 的文件数 <= 基线；
  6. 本地重定义 `_scoped_query` / `_atomic` / `_created_id` / `_raise_validation`
     的文件数 <= 基线（口径 = 符号重定义，不是底层写法，避免误报）。

棘轮语义：实测更小时自动写回基线（只降不升），与 layering/code_size 棘轮一致。
基线文件：meta/tests/ssot_adoption_baseline.json。
"""
import json
import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
BASELINE_PATH = Path(__file__).resolve().parent / 'ssot_adoption_baseline.json'

_CONTRACT_FILE = 'meta/api/_response_contract.py'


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


def _py_files(base):
    return [p for p in base.rglob('*.py') if '__pycache__' not in p.parts]


def _pragma_files():
    base = ROOT / 'meta' / 'services'
    return sorted(
        p.relative_to(ROOT).as_posix() for p in _py_files(base)
        if 'PRAGMA table_info' in p.read_text(encoding='utf-8'))


def _api_page_size_files():
    base = ROOT / 'meta' / 'api'
    files = []
    for path in _py_files(base):
        rel = path.relative_to(ROOT).as_posix()
        if rel == _CONTRACT_FILE:
            continue
        text = path.read_text(encoding='utf-8')
        if 'page_size' in text and 'parse_query_spec' not in text:
            files.append(rel)
    return sorted(files)


def _service_transition_tables():
    pattern = re.compile(
        r'^\s*(TRANSITIONS|REQUEST_TRANSITIONS|TASK_TRANSITIONS|'
        r'STATUS_TRANSITIONS)\s*[:=]', re.M)
    base = ROOT / 'meta' / 'services'
    return sorted(
        p.relative_to(ROOT).as_posix() for p in _py_files(base)
        if pattern.search(p.read_text(encoding='utf-8')))


def _services_without_primitive(primitive, detector):
    base = ROOT / 'meta' / 'services'
    result = []
    for path in _py_files(base):
        text = path.read_text(encoding='utf-8')
        if primitive not in text and detector(text):
            result.append(path.relative_to(ROOT).as_posix())
    return sorted(result)


def _sql_paging_files():
    return _services_without_primitive(
        'meta.core.sql_paging',
        lambda text: re.search(r'LIMIT\s+\?\s+OFFSET\s+\?', text))


def _in_clause_files():
    return _services_without_primitive(
        'meta.core.sql_predicates',
        lambda text: "','.join(" in text and "'?'" in text)


def _local_def_files(names):
    """按「本地重定义能力符号」计数：`def _scoped_query(` 等。"""
    base = ROOT / 'meta' / 'services'
    patterns = [re.compile(r'^\s*def %s\(' % re.escape(n), re.M) for n in names]
    result = []
    for path in _py_files(base):
        text = path.read_text(encoding='utf-8')
        if any(pattern.search(text) for pattern in patterns):
            result.append(path.relative_to(ROOT).as_posix())
    return sorted(result)


def test_pragma_table_info_ratchet():
    baseline = _load_baseline()
    actual = _pragma_files()
    limit = baseline['pragma_table_info_files']
    added = sorted(set(actual) - set(baseline['pragma_table_info_list']))
    assert len(actual) <= limit, (
        'meta/services 新增了 PRAGMA table_info 自写探测：{0} > {1}。'
        '请改用 meta.core.repository_support.column_exists / table_exists。'
        '新增文件：{2}'.format(len(actual), limit, added))
    _shrink(pragma_table_info_files=len(actual),
            pragma_table_info_list=actual)


def test_api_page_size_parse_query_spec_ratchet():
    baseline = _load_baseline()
    actual = _api_page_size_files()
    limit = baseline['api_page_size_without_parse_query_spec_files']
    added = sorted(set(actual) - set(
        baseline['api_page_size_without_parse_query_spec_list']))
    assert len(actual) <= limit, (
        'meta/api 新增了未走 parse_query_spec 的 page_size 解析：{0} > {1}。'
        '请改用 meta.core.query_spec.parse_query_spec，保持 items/total/page/page_size 契约。'
        '新增文件：{2}'.format(len(actual), limit, added))
    _shrink(api_page_size_without_parse_query_spec_files=len(actual),
            api_page_size_without_parse_query_spec_list=actual)


def test_service_transition_table_ratchet():
    baseline = _load_baseline()
    actual = _service_transition_tables()
    limit = baseline['service_transition_table_files']
    added = sorted(set(actual) - set(baseline['service_transition_table_list']))
    assert len(actual) <= limit, (
        'meta/services 新增了服务内自写状态迁移表：{0} > {1}。'
        '请改用 BO YAML 的 transitions: 声明（参考 state_machine_loader）。'
        '新增文件：{2}'.format(len(actual), limit, added))
    _shrink(service_transition_table_files=len(actual),
            service_transition_table_list=actual)


def test_sql_paging_adoption_ratchet():
    baseline = _load_baseline()
    actual = _sql_paging_files()
    limit = baseline['sql_paging_adoption_files']
    added = sorted(set(actual) - set(baseline['sql_paging_adoption_list']))
    assert len(actual) <= limit, (
        'meta/services 新增了未走分页内核的 LIMIT ? OFFSET ? 自写：{0} > {1}。'
        '请改用 meta.core.sql_paging.page_query（COUNT 取值 + 参数顺序统一）。'
        '新增文件：{2}'.format(len(actual), limit, added))
    _shrink(sql_paging_adoption_files=len(actual),
            sql_paging_adoption_list=actual)


def test_in_clause_adoption_ratchet():
    baseline = _load_baseline()
    actual = _in_clause_files()
    limit = baseline['in_clause_adoption_files']
    assert len(actual) <= limit, (
        'meta/services 新增了未走 IN 内核的自拼占位符：{0} > {1}。'
        '请改用 meta.core.sql_predicates.in_clause(column, values)，'
        '空集语义（=0 行 / 恒真）由调用方显式声明。'.format(len(actual), limit))
    _shrink(in_clause_adoption_files=len(actual))


def test_scoped_query_local_definition_ratchet():
    baseline = _load_baseline()
    actual = _local_def_files(['_scoped_query'])
    limit = baseline['scoped_query_local_definition_files']
    added = sorted(
        set(actual) - set(baseline['scoped_query_local_definition_list']))
    assert len(actual) <= limit, (
        'meta/services 新增了本地 _scoped_query 定义：{0} > {1}。'
        '请改用 meta.core.data_access.scoped_query（无租户作用域需求时直接 ds.query）。'
        '存量 11 处为委托壳或语义相反（fail-open），只降不升。'
        '新增文件：{2}'.format(len(actual), limit, added))
    _shrink(scoped_query_local_definition_files=len(actual),
            scoped_query_local_definition_list=actual)


def test_atomic_local_definition_ratchet():
    baseline = _load_baseline()
    actual = _local_def_files(['_atomic'])
    limit = baseline['atomic_local_definition_files']
    assert len(actual) <= limit, (
        'meta/services 新增了本地 _atomic 定义：{0} > {1}。'
        '请改用 `with meta.core.data_access.atomic(ds):`。'
        '新增文件：{2}'.format(len(actual), limit, actual))
    _shrink(atomic_local_definition_files=len(actual))


def test_created_id_local_definition_ratchet():
    baseline = _load_baseline()
    actual = _local_def_files(['_created_id'])
    limit = baseline['created_id_local_definition_files']
    added = sorted(
        set(actual) - set(baseline['created_id_local_definition_list']))
    assert len(actual) <= limit, (
        'meta/services 新增了本地 _created_id 定义：{0} > {1}。'
        '请改用 meta.core.action_kernel.created_id(result, error_cls, code)，'
        '错误类/错误码/文案由调用方注入。'
        '新增文件：{2}'.format(len(actual), limit, added))
    _shrink(created_id_local_definition_files=len(actual),
            created_id_local_definition_list=actual)


def test_raise_validation_local_definition_ratchet():
    baseline = _load_baseline()
    actual = _local_def_files(['_raise_validation'])
    limit = baseline['raise_validation_local_definition_files']
    added = sorted(
        set(actual) - set(baseline['raise_validation_local_definition_list']))
    assert len(actual) <= limit, (
        'meta/services 新增了本地 _raise_validation 定义：{0} > {1}。'
        '请改用 meta.core.exceptions.raise_validation（带字段/规则上下文）。'
        '存量 8 处为守卫拦截器专用签名，只降不升。'
        '新增文件：{2}'.format(len(actual), limit, added))
    _shrink(raise_validation_local_definition_files=len(actual),
            raise_validation_local_definition_list=actual)