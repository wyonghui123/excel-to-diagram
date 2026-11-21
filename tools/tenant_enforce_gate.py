# -*- coding: utf-8 -*-
"""ADR-2 到期门禁：shadow 到期后默认模式必须切到 enforce。

背景：改写器默认值由 off 改为 shadow（2026-11-21），只是**补网**；长期停在
shadow 等于永远不生效。本门禁在截止日之后强制要求默认模式为 enforce。

用法：
    python tools/tenant_enforce_gate.py          # 未到期/已切换 → 0；逾期未切 → 1
    python tools/tenant_enforce_gate.py --show    # 只看状态
"""

from __future__ import annotations

import argparse
import datetime as dt
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

#: shadow 起点 2026-11-21 + 30 天（ADR-2）
DEADLINE = dt.date(2026, 12, 21)


def default_mode() -> str:
    """代码里的默认模式（不读进程环境变量，避免被临时变量掩盖）。"""
    source = (ROOT / 'meta' / 'core' / 'sql_adapters.py').read_text(encoding='utf-8')
    marker = "os.environ.get('TENANT_SQL_REWRITE'"
    idx = source.find(marker)
    if idx < 0:
        return 'unknown'
    tail = source[idx:idx + 120]
    return 'enforce' if "'enforce'" in tail.split(')')[0] else 'shadow'


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--show', action='store_true')
    parser.add_argument('--today', default=None, help='YYYY-MM-DD，便于测试')
    args = parser.parse_args()

    today = dt.date.fromisoformat(args.today) if args.today else dt.date.today()
    mode = default_mode()
    remaining = (DEADLINE - today).days
    print('[tenant_enforce_gate] today=%s deadline=%s remaining=%d default=%s env=%s'
          % (today, DEADLINE, remaining, mode, os.environ.get('TENANT_SQL_REWRITE', '(unset)')))

    if args.show:
        return 0
    if remaining < 0 and mode != 'enforce':
        print('[tenant_enforce_gate] FAIL: shadow 已逾期 %d 天，默认模式仍为 %s' % (-remaining, mode))
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
