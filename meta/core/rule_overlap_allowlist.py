# -*- coding: utf-8 -*-
"""唯一重叠历史例外 allowlist（spec-rule-model §13.4 / M7a）。

规则：仅 ``suspect`` / ``unknown`` 可豁免；``exact`` 永不豁免；条目必须含
非空 ``reason`` / ``owner`` / ``expires_on``，过期后重新阻断且不静默消失。
"""
from __future__ import annotations

import json
import os
from datetime import date
from pathlib import Path
from typing import Any, Dict, Mapping, Optional

DEFAULT_ALLOWLIST_PATH = (
    Path(__file__).resolve().parents[1] / 'config' / 'rule_overlap_allowlist.json'
)


class OverlapAllowlistError(ValueError):
    """allowlist 文件/条目结构非法（必须显式报错，不得静默忽略）。"""


def allowlist_path(path: Optional[Path] = None) -> Path:
    if path is not None:
        return Path(path)
    env_path = str(os.environ.get('RULE_OVERLAP_ALLOWLIST_PATH') or '').strip()
    return Path(env_path) if env_path else DEFAULT_ALLOWLIST_PATH


def _parse_expires_on(value: Any) -> date:
    text = str(value or '').strip()
    if not text:
        raise OverlapAllowlistError('expires_on 不能为空')
    try:
        return date.fromisoformat(text[:10])
    except ValueError as exc:
        raise OverlapAllowlistError('expires_on 必须是 YYYY-MM-DD: %r' % value) from exc


def load_overlap_allowlist(
        path: Optional[Path] = None) -> Dict[str, Dict[str, str]]:
    """读取并校验 allowlist；文件不存在=空表，非法条目抛异常。"""
    target = allowlist_path(path)
    if not target.exists():
        return {}
    try:
        raw = json.loads(target.read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        raise OverlapAllowlistError('allowlist 读取/解析失败: %s' % exc) from exc
    pairs = raw.get('pairs') if isinstance(raw, Mapping) else None
    if not isinstance(pairs, Mapping):
        raise OverlapAllowlistError('allowlist 顶层必须包含 pairs 对象')
    result: Dict[str, Dict[str, str]] = {}
    for key, entry in pairs.items():
        pair_key = str(key or '').strip()
        if not pair_key:
            raise OverlapAllowlistError('allowlist pair key 不能为空')
        if not isinstance(entry, Mapping):
            raise OverlapAllowlistError(
                'allowlist 条目必须是对象: %s' % pair_key)
        reason = str(entry.get('reason') or '').strip()
        owner = str(entry.get('owner') or '').strip()
        expires_on = str(entry.get('expires_on') or '').strip()
        if not reason or not owner or not expires_on:
            raise OverlapAllowlistError(
                'allowlist 条目缺少 reason/owner/expires_on: %s' % pair_key)
        parsed = _parse_expires_on(expires_on)
        result[pair_key] = {
            'reason': reason,
            'owner': owner,
            'expires_on': parsed.isoformat(),
        }
    return result


def allowlist_verdict(
        pair_key: str,
        level: str,
        allowlist: Optional[Mapping[str, Mapping[str, Any]]] = None,
        *,
        today: Optional[date] = None) -> Dict[str, Any]:
    """返回 {'status': none|waived|expired|not_applicable, 'entry': ...}。"""
    if level == 'exact':
        return {'status': 'not_applicable'}
    entry = (allowlist or {}).get(pair_key)
    if not entry:
        return {'status': 'none'}
    try:
        expires_on = _parse_expires_on(entry.get('expires_on'))
    except OverlapAllowlistError:
        return {'status': 'expired', 'entry': dict(entry)}
    current = today or date.today()
    if current > expires_on:
        return {'status': 'expired', 'entry': dict(entry)}
    return {'status': 'waived', 'entry': dict(entry)}


def bo_rule_pair_key(object_id: str, key_a: str, key_b: str) -> str:
    """BO 规则对稳定 key（两键按字典序排序）。"""
    def full(key: str) -> str:
        text = str(key or '')
        prefix = str(object_id or '')
        if prefix and not text.startswith(prefix + '.'):
            return '%s.%s' % (prefix, text)
        return text
    tokens = sorted([full(key_a), full(key_b)])
    return 'bo_yaml:' + '|'.join(tokens)


def decision_table_pair_key(table_code: str, seq_a: Any, seq_b: Any) -> str:
    """决策表行对稳定 key（按 seq 排序，避免使用易变 row id）。"""
    tokens = sorted(['seq:%s' % seq_a, 'seq:%s' % seq_b])
    return 'decision_table:%s:%s' % (
        str(table_code or ''), '|'.join(tokens))
