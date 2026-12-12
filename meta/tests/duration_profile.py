# -*- coding: utf-8 -*-
"""测试耗时画像加载（唯一真源）。

两份画像共用同一解析口径，供两处消费者读取：

- ``meta/tests/conftest.py``：``--slow`` 车道判定（阈值 / 覆盖度策略在该文件）
- ``scripts/test_entry.py``：``--chunk`` 分批的耗时权重

画像文件：

- ``test_temp/test_durations.json`` — 运行时产物，每轮 sessionfinish 落盘
- ``meta/tests/duration_baseline.json`` — 仓内基线，干净检出 / CI 首次跑的兜底

统一口径：键按相对路径正斜杠化、只认正数秒、排除 ``meta/tests/performance/``
（它走 ``--perf`` 独立车道，混进画像只会白占 slow 名额）。
两份消费者原先各写一份解析实现，其中 test_entry 漏了 performance/ 排除，
导致同一份画像在两处得到不同结论。
"""
from __future__ import annotations

import json
from pathlib import Path

RUNTIME_PROFILE_REL = 'test_temp/test_durations.json'
BASELINE_PROFILE_REL = 'meta/tests/duration_baseline.json'
#: 独立车道目录，不参与 slow 判定与分批权重
EXCLUDED_PREFIX = 'meta/tests/performance/'


def load_profile(path) -> dict:
    """读取一份耗时画像，返回 ``{相对路径: 秒}``；缺失/损坏返回空字典。"""
    try:
        with open(path, 'r', encoding='utf-8') as handle:
            data = json.load(handle)
    except Exception:
        return {}
    raw = data.get('files', data) if isinstance(data, dict) else {}
    if not isinstance(raw, dict):
        return {}
    profile = {}
    for key, value in raw.items():
        if not isinstance(value, (int, float)) or value <= 0:
            continue
        rel = str(key).replace('\\', '/')
        if rel.startswith(EXCLUDED_PREFIX):
            continue
        profile[rel] = float(value)
    return profile


def load_project_profiles(project_root):
    """返回 ``(baseline, runtime)`` 两份画像（路径口径见模块 docstring）。"""
    root = Path(project_root)
    return (
        load_profile(root / BASELINE_PROFILE_REL),
        load_profile(root / RUNTIME_PROFILE_REL),
    )