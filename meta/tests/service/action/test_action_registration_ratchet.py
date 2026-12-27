# -*- coding: utf-8 -*-
"""[P2-M1 2026-11-22] 动作注册文件棘轮：只减不增。

迁移目标是把 `bo_action_registrations.py` 里的动作注册块搬进 YAML 声明。
为防止后续再把注册块补回 Python（声明优先会让它被静默覆盖），
用行数与 `registry.register(` 调用数两条基线做单向棘轮。
"""
import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

TARGET = Path(__file__).resolve().parents[3] / 'services' / 'bo_action_registrations.py'

#: M1 迁移后的基线；后续每迁一批只允许下调。
#: M2 全量收口（M1 9 + B1 22 + B2 18 + B3 27 + B4 15 + B5 10）实测：834 行 / 26 次 register。
#: DTBO-13 批 A（4 个 Function 动作迁至 platform_actions.yaml）后：751 行 / 22 次 register。
#: DTBO-13 批 B（enum_type CRUD 3 + allocation 2 迁至 platform_actions.yaml）后：611 行 / 17 次 register。
#: DTBO-13 批 C（audit 2 + subscription 1 + version 1 + amount.recalc 1）后：501 行 / 12 次 register。
#: DTBO-13 批 D（项目结构基线 2 + doc_flow 2）后：373 行 / 8 次 register（余下 8 个 auth/crud 入基线）。
#: DTBO-13 续批 6A–6C（auth/profile/crud 8 个迁至 platform_actions.yaml）后：80 行 / 0 次 register。
MAX_LINES = 80
MAX_REGISTERS = 0


def test_registration_file_line_count_only_shrinks():
    lines = TARGET.read_text(encoding='utf-8').splitlines()
    assert len(lines) <= MAX_LINES, (
        'bo_action_registrations.py 行数 {0} 超过基线 {1}；'
        '新增动作应写入 BO YAML 的 action_runtime 声明'.format(len(lines), MAX_LINES))


def test_registration_call_count_only_shrinks():
    text = TARGET.read_text(encoding='utf-8')
    calls = re.findall(r'registry\.register\(', text)
    assert len(calls) <= MAX_REGISTERS, (
        'registry.register( 调用 {0} 个超过基线 {1}；'
        '新增动作应写入 BO YAML 的 action_runtime 声明'.format(len(calls), MAX_REGISTERS))
