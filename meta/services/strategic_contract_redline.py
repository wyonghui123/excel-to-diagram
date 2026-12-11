# -*- coding: utf-8 -*-
"""[v445 2026-12-03] 战略合同红线比对（P2）。

依据: docs/specs/spec-strategic-contract-2026-12-03.md v1.4 §4.3 / §8.10

语义:
  · `diff(base, target)` 用 difflib.SequenceMatcher 做字符级比对，输出
    差异片段、变更比例与偏离级别（none / minor / major）；
  · 阈值：无差异 → none；比例 <= 0.1 → minor；其余 → major；
  · `compare_versions` 按 clause_code 对比目标版本快照与上一 published 版本快照；
    新增/删除条款按整段变更处理（比例 1.0 → major）；
  · 无上一 published 版本时（首次发布）不产生偏离，保持 none。
"""

from __future__ import annotations

import difflib
from typing import Any, Dict, List, Optional

from meta.core.contract_errors import ContractError, ContractErrorCode
from meta.core.tenant_sql_guard import apply_tenant_scope

#: 偏离级别
LEVEL_NONE = 'none'
LEVEL_MINOR = 'minor'
LEVEL_MAJOR = 'major'

#: minor 上限兜底值（含）；运行期以控制参数 `contract.redline.minor_max_ratio` 为准
MINOR_MAX_RATIO = 0.1

#: 偏离阈值参数编码（domain=platform，播种见 v510 迁移）
PARAM_MINOR_MAX_RATIO = 'contract.redline.minor_max_ratio'

_LEVEL_RANK = {LEVEL_NONE: 0, LEVEL_MINOR: 1, LEVEL_MAJOR: 2}


def _minor_max_ratio(ds) -> float:
    """读取 minor 上限；缺表 / 非数字 / 越界（<=0 或 >1）→ 兜底 0.1。"""
    try:
        from meta.core.parameter_reader import read_parameter
        value = float(read_parameter(ds, PARAM_MINOR_MAX_RATIO, MINOR_MAX_RATIO))
    except Exception:  # noqa: BLE001 - 参数不可用不得阻断红线比对
        return MINOR_MAX_RATIO
    return value if 0 < value <= 1 else MINOR_MAX_RATIO


def _as_text(value: Any) -> str:
    return '' if value is None else str(value)


def _deviation_level(ratio: float,
                     minor_max_ratio: float = MINOR_MAX_RATIO) -> str:
    if ratio <= 0:
        return LEVEL_NONE
    if ratio <= minor_max_ratio:
        return LEVEL_MINOR
    return LEVEL_MAJOR


def diff(base_text: Any, target_text: Any,
         minor_max_ratio: float = MINOR_MAX_RATIO) -> Dict[str, Any]:
    """字符级比对，返回 {segments, change_ratio, deviation_level}。"""
    base = _as_text(base_text)
    target = _as_text(target_text)
    matcher = difflib.SequenceMatcher(None, base, target, autojunk=False)

    segments: List[Dict[str, str]] = []
    changed = 0
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag != 'equal':
            changed += max(i2 - i1, j2 - j1)
        segments.append({
            'op': tag,
            'base': base[i1:i2],
            'target': target[j1:j2],
        })

    total = max(len(base), len(target), 1)
    change_ratio = round(changed / float(total), 4)
    return {
        'segments': segments,
        'change_ratio': change_ratio,
        'deviation_level': _deviation_level(change_ratio, minor_max_ratio),
    }


def max_level(levels: List[str]) -> str:
    """返回一组级别中的最高级别。"""
    result = LEVEL_NONE
    for level in levels:
        if _LEVEL_RANK.get(level, 0) > _LEVEL_RANK[result]:
            result = level
    return result


def _load_version(ds, contract_id: Any,
                  version_id: Any) -> Dict[str, Any]:
    if version_id not in (None, ''):
        sql, params = apply_tenant_scope(
            'SELECT * FROM contract_versions WHERE id = ? AND contract_id = ?',
            [version_id, contract_id], 'contract_versions', data_source=ds)
        rows = ds.query(sql, params)
        if not rows:
            raise ContractError(
                ContractErrorCode.VERSION_NOT_FOUND,
                '版本不存在或不属于该合同: {0}'.format(version_id),
                {'contract_id': contract_id, 'version_id': version_id})
        return rows[0]

    sql, params = apply_tenant_scope(
        'SELECT * FROM contract_versions WHERE contract_id = ? '
        'ORDER BY version_no DESC LIMIT 1', [contract_id],
        'contract_versions', data_source=ds)
    rows = ds.query(sql, params)
    if not rows:
        raise ContractError(
            ContractErrorCode.VERSION_NOT_FOUND,
            '合同没有版本: {0}'.format(contract_id),
            {'contract_id': contract_id})
    return rows[0]


def _load_previous_published(ds, contract_id: Any,
                             version_id: Any) -> Optional[Dict[str, Any]]:
    sql, params = apply_tenant_scope(
        "SELECT * FROM contract_versions WHERE contract_id = ? "
        "AND status = 'published' AND id <> ? "
        "ORDER BY version_no DESC LIMIT 1", [contract_id, version_id],
        'contract_versions', data_source=ds)
    rows = ds.query(sql, params)
    return rows[0] if rows else None


def _load_snapshots(ds, version_id: Any) -> Dict[str, Dict[str, Any]]:
    sql, params = apply_tenant_scope(
        'SELECT clause_code, title, body_text, is_mandatory '
        'FROM contract_clause_snapshots WHERE version_id = ? '
        'ORDER BY clause_code', [version_id],
        'contract_clause_snapshots', data_source=ds)
    rows = ds.query(sql, params)
    return {str(row.get('clause_code')): dict(row) for row in rows or []}


def compare_versions(ds, contract_id: Any,
                     version_id: Any = None) -> Dict[str, Any]:
    """按 clause_code 对比目标版本快照与上一 published 版本快照。"""
    version = _load_version(ds, contract_id, version_id)
    previous = _load_previous_published(ds, contract_id, version.get('id'))
    target_map = _load_snapshots(ds, version.get('id'))
    base_map = _load_snapshots(ds, previous.get('id')) if previous else {}
    minor_max_ratio = _minor_max_ratio(ds)

    clauses: List[Dict[str, Any]] = []
    distribution = {LEVEL_NONE: 0, LEVEL_MINOR: 0, LEVEL_MAJOR: 0}
    counts = {'changed': 0, 'added': 0, 'removed': 0, 'unchanged': 0}

    for clause_code in sorted(set(base_map) | set(target_map)):
        base_row = base_map.get(clause_code) or {}
        target_row = target_map.get(clause_code) or {}
        base_text = _as_text(base_row.get('body_text'))
        target_text = _as_text(target_row.get('body_text'))
        if not previous:
            level = LEVEL_NONE
            ratio = 0.0
            segments: List[Dict[str, str]] = []
            op = 'unchanged' if clause_code in target_map else 'removed'
        else:
            result = diff(base_text, target_text, minor_max_ratio)
            level = result['deviation_level']
            ratio = result['change_ratio']
            segments = result['segments']
            has_base = clause_code in base_map
            has_target = clause_code in target_map
            if not has_base:
                op = 'added'
            elif not has_target:
                op = 'removed'
            elif ratio > 0:
                op = 'changed'
            else:
                op = 'unchanged'
        counts[op] = counts.get(op, 0) + 1
        distribution[level] = distribution.get(level, 0) + 1
        clauses.append({
            'clause_code': clause_code,
            'title': (target_row or base_row).get('title'),
            'op': op,
            'change_ratio': ratio,
            'deviation_level': level,
            'segments': segments,
        })

    return {
        'contract_id': contract_id,
        'version_id': version.get('id'),
        'version_no': version.get('version_no'),
        'previous_version_id': (previous or {}).get('id'),
        'previous_version_no': (previous or {}).get('version_no'),
        'clauses': clauses,
        'summary': {
            'clause_count': len(clauses),
            'changed_count': counts['changed'],
            'added_count': counts['added'],
            'removed_count': counts['removed'],
            'unchanged_count': counts['unchanged'],
            'deviation_distribution': distribution,
            'max_deviation_level': max_level(
                [row['deviation_level'] for row in clauses]),
        },
    }