# -*- coding: utf-8 -*-
"""[P3-1 2026-11-23] 用户上下文注入复制体棘轮：只减不增。

`_set_user_context` 的完整实现应收敛到 `action_kernel.inject_user_context`；
本测试锁住「尚未迁移的完整复制体数量」，防止新代码继续复制旧写法。
迁移一个就把上限下调一个。
"""
import re
from pathlib import Path

SERVICES = Path(__file__).resolve().parents[1] / 'services'

#: 允许保留的完整复制体上限（已改为 delegate 的文件不计入）
MAX_LOCAL_IMPLEMENTATIONS = 0

_FUNCTION = re.compile(
    r'def _set_user_context\([^)]*\)[^\n]*:\n((?:[ \t]+.*(?:\n|$)|\n)*)')


def _local_implementations():
    names = []
    for path in sorted(SERVICES.glob('*.py')):
        text = path.read_text(encoding='utf-8')
        match = _FUNCTION.search(text)
        if not match:
            continue
        if 'inject_user_context()' in match.group(1):
            continue
        names.append(path.name)
    return names


def test_context_injection_copies_do_not_increase():
    names = _local_implementations()
    assert len(names) <= MAX_LOCAL_IMPLEMENTATIONS, (
        '新增了 _set_user_context 完整复制体（{0} > {1}）：{2}；'
        '请改用 action_kernel.inject_user_context'.format(
            len(names), MAX_LOCAL_IMPLEMENTATIONS, ', '.join(names)))
