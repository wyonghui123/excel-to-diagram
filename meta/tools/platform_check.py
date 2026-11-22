# -*- coding: utf-8 -*-
"""[PLAT-01 2026-11-22] 平台检查统一入口。

把已有的检查机制组合成一条命令，**不新增检查逻辑**：

    schema —— meta/tools/declaration_gate.py（YAML 结构 + 键消费者）
    seeds  —— meta/core/seed_declaration.py（YAML seeds 声明 vs 库，只读）
    db     —— meta/core/bo_completeness.py（种子完备性，含豁免留痕）

另附带一项增量检查（P1-3）：
    订阅事件类型必须是 change_event_types.py 词表中的值，
    避免拼错字符串导致订阅静默失效。

用法：
    python -m meta.tools.platform_check --all
    python -m meta.tools.platform_check --schema --json
    python -m meta.tools.platform_check --seeds --db
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

ERROR = 'ERROR'
WARN = 'WARN'
MECHANISMS = ('schema', 'seeds', 'db', 'subscriptions')


def _issue(mechanism: str, level: str, bo: str, item: str,
           message: str, fix_hint: str = '') -> Dict[str, str]:
    return {
        'mechanism': mechanism,
        'level': level,
        'bo': bo,
        'item': item,
        'message': message,
        'fix_hint': fix_hint,
    }


# ── 数据库连接（只读用途，缺失时返回 None 而不是崩溃） ──

def _open_handle() -> Optional[sqlite3.Connection]:
    from meta.core.db_path import get_meta_db_path
    path = Path(get_meta_db_path())
    if not path.exists():
        return None
    return sqlite3.connect(str(path), timeout=10)


def _table_exists(handle, table: str) -> bool:
    row = handle.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
        (table,)).fetchone()
    return bool(row)


# ── 各机制适配器 ──

def collect_schema() -> List[Dict[str, str]]:
    """YAML 结构校验：直接复用 declaration_gate 的采集函数。"""
    from meta.tools import declaration_gate

    issues = [
        _issue('schema', ERROR, name, path, message)
        for name, path, message in declaration_gate.collect_errors()
    ]
    issues.extend(
        _issue('schema', ERROR, '<platform>', 'consumer', message)
        for message in declaration_gate.collect_consumer_errors()
    )
    return issues


def collect_seeds(handle) -> List[Dict[str, str]]:
    """YAML seeds 声明 vs 库（只读比对）。"""
    if handle is None:
        return [_issue('seeds', WARN, '<platform>', 'db',
                       '平台库不存在，跳过 seeds 比对')]
    from meta.core.seed_declaration import declared_issues

    return [
        _issue('seeds', i.level, i.bo, i.item, i.message, i.fix_hint)
        for i in declared_issues(handle)
    ]


def collect_db() -> List[Dict[str, str]]:
    """种子完备性（含豁免留痕校验）。"""
    from meta.core import bo_completeness

    try:
        issues = bo_completeness.check_all()
    except FileNotFoundError as exc:
        return [_issue('db', WARN, '<platform>', 'db', str(exc))]
    return [
        _issue('db', i.level, i.bo, i.item, i.message, i.fix_hint)
        for i in issues
    ]


def collect_subscriptions(handle) -> List[Dict[str, str]]:
    """[P1-3] 订阅事件类型必须命中词表（词表唯一源：change_event_types.py）。

    event_types 的解析复用派发器实现，避免出现第二套解析规则。
    空值不判定（保持既有「空=未订阅」语义）。
    """
    if handle is None or not _table_exists(handle, 'change_subscriptions'):
        return []

    from meta.core.change_event_types import (
        CANONICAL_EVENT_TYPES, EVENT_TYPE_LABELS, parse_subscription_types)

    known = set(CANONICAL_EVENT_TYPES) | set(EVENT_TYPE_LABELS)
    issues: List[Dict[str, str]] = []
    rows = handle.execute(
        'SELECT id, event_types FROM change_subscriptions').fetchall()
    for row in rows:
        sub_id = row[0]
        raw = row[1] if len(row) > 1 else None
        for item in parse_subscription_types(raw):
            if item not in known:
                issues.append(_issue(
                    'subscriptions', ERROR, str(sub_id), 'event_types',
                    '订阅了未登记的事件类型: {0!r}'.format(item),
                    '改为词表中的类型，或在 change_event_types.EVENT_TYPE_LABELS 登记扩展事件'))
    return issues


# ── 汇总 ──

def collect(mechanisms: Iterable[str] = MECHANISMS) -> List[Dict[str, str]]:
    selected = set(mechanisms)
    issues: List[Dict[str, str]] = []
    if 'schema' in selected:
        issues.extend(collect_schema())

    handle = None
    need_db = selected & {'seeds', 'db', 'subscriptions'}
    if need_db:
        handle = _open_handle()
    try:
        if 'seeds' in selected:
            issues.extend(collect_seeds(handle))
        if 'db' in selected:
            issues.extend(collect_db())
        if 'subscriptions' in selected:
            issues.extend(collect_subscriptions(handle))
    finally:
        if handle is not None:
            handle.close()
    return issues


def _parse_args(argv: Optional[List[str]]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description='平台检查统一入口')
    parser.add_argument('--schema', action='store_true', help='YAML 结构校验')
    parser.add_argument('--seeds', action='store_true', help='seeds 声明 vs 库')
    parser.add_argument('--db', action='store_true', help='种子完备性')
    parser.add_argument('--subscriptions', action='store_true', help='订阅事件类型校验')
    parser.add_argument('--all', action='store_true', help='等价于全部打开')
    parser.add_argument('--json', action='store_true', help='JSON 输出（CI 用）')
    return parser.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> int:
    args = _parse_args(argv)
    selected = [m for m in MECHANISMS if getattr(args, m)]
    if args.all or not selected:
        selected = list(MECHANISMS)

    issues = collect(selected)
    errors = [i for i in issues if i['level'] == ERROR]

    if args.json:
        print(json.dumps(
            {'selected': selected, 'issues': issues,
             'error_count': len(errors)},
            ensure_ascii=False, indent=2))
    else:
        for i in issues:
            print('{0} [{1}] {2} {3} | {4}'.format(
                i['level'], i['mechanism'], i['bo'], i['item'], i['message']))
            if i.get('fix_hint'):
                print('      修复: {0}'.format(i['fix_hint']))
        print('检查项: {0}；问题: {1}（ERROR {2}）'.format(
            ', '.join(selected), len(issues), len(errors)))
    return 1 if errors else 0


if __name__ == '__main__':
    sys.exit(main())
