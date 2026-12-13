# -*- coding: utf-8 -*-
"""SSOT 口径棘轮 —— 同名不同义的重复实现，涉及文件数只减不增。

依据 docs/specs/spec-bo-generalization-p8-2026-12-12.md §9.8（P12-2）：
  1. 本地布尔真值助手（`_as_bool` / `_truthy`）文件数 <= 基线；
     新代码须走 meta.core.coercion.as_bool（严格档 `1/true/yes/y`）；
     若确需 `on` / `enabled`，应在 coercion 显式新增宽松档并在此登记，而不是再复制一份。
  2. 直接 `datetime.now().isoformat()`（微秒级）文件数 <= 基线；
     新代码须走 coercion.now_str（秒级 `YYYY-MM-DD HH:MM:SS`）或 now_iso。
  3. 本地 JSON 解析助手（`_loads` / `_json_obj` 等）文件数 <= 基线；
     新代码须走 coercion.as_json(text, default) 并显式传回落值。

为什么是棘轮而不是批量替换：三类本地实现的 token 集 / 时间格式 / 回落值
各不相同（语义分叉），批量替换会改行为；故只冻结现状、禁止新增。

基线文件：meta/tests/ssot_convention_baseline.json。
"""
import json
import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
BASELINE_PATH = Path(__file__).resolve().parent / 'ssot_convention_baseline.json'

_BOOL_RE = re.compile(r'^\s*def (_as_bool|_truthy)\(', re.M)
_NOW_RE = re.compile(r'datetime\.now\(\)\.isoformat\(\)')
_JSON_RE = re.compile(
    r'^\s*def _(loads|json_payload|json_obj|json_object|json_value|json_load'
    r'|json_loads|safe_json\w*)\(', re.M)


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


def _files_matching(pattern):
    base = ROOT / 'meta' / 'services'
    return sorted(
        p.relative_to(ROOT).as_posix()
        for p in base.rglob('*.py')
        if '__pycache__' not in p.parts
        and pattern.search(p.read_text(encoding='utf-8')))


def test_local_bool_helper_ratchet():
    baseline = _load_baseline()
    actual = _files_matching(_BOOL_RE)
    limit = baseline['local_bool_helper_files']
    added = sorted(set(actual) - set(baseline['local_bool_helper_list']))
    assert len(actual) <= limit, (
        'meta/services 新增了本地布尔归一实现：{0} > {1}。'
        '请改用 meta.core.coercion.as_bool；若需 on/enabled，'
        '应在 coercion 显式增档并更新本基线。新增文件：{2}'.format(
            len(actual), limit, added))
    _shrink(local_bool_helper_files=len(actual), local_bool_helper_list=actual)


def test_now_isoformat_ratchet():
    baseline = _load_baseline()
    actual = _files_matching(_NOW_RE)
    limit = baseline['now_isoformat_files']
    added = sorted(set(actual) - set(baseline['now_isoformat_list']))
    assert len(actual) <= limit, (
        'meta/services 新增了微秒级时间戳 datetime.now().isoformat()：{0} > {1}。'
        '请改用 meta.core.coercion.now_str / now_iso（秒级），'
        '并确认下游解析格式。新增文件：{2}'.format(len(actual), limit, added))
    _shrink(now_isoformat_files=len(actual), now_isoformat_list=actual)


def test_local_json_loader_ratchet():
    baseline = _load_baseline()
    actual = _files_matching(_JSON_RE)
    limit = baseline['local_json_loader_files']
    added = sorted(set(actual) - set(baseline['local_json_loader_list']))
    assert len(actual) <= limit, (
        'meta/services 新增了本地 JSON 解析助手：{0} > {1}。'
        '请改用 meta.core.coercion.as_json(text, default) 并显式传回落值。'
        '新增文件：{2}'.format(len(actual), limit, added))
    _shrink(local_json_loader_files=len(actual), local_json_loader_list=actual)