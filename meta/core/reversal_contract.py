# -*- coding: utf-8 -*-
"""[DTBO-05 2026-12-24] 冲销档位单一读取 / 校验契约。

唯一真源 = 各 BO YAML 声明：

- ``doc_effect.reversal``（dict）中：
  - 编排字段：``from_states`` / ``to_state`` / ``idempotent_states`` /
    ``order`` / ``create_document`` / ``write_audit_fields``；
  - 档位字段：``mode`` / ``commitment`` / ``close_guard`` /
    ``reason_required`` / ``edges``。
- 对 ``doc_effect.reversal: false``（显式委派父单）但仍需档位分派元数据的
  对象，档位字段声明在 ``doc_effect.reversal_profile``（同构映射）。

plan 分派（``reverse_document`` / ``reverse_document_edges``）与 execute 路径
共用本读取器；禁止在调用方自持档位表 / 字面量。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from meta.core import yaml_compat as yaml

MODE_RED_REVERSE = 'red_reverse'
MODE_RED_INK = 'red_ink'
MODE_COUNTER = 'counter'

VALID_MODES = frozenset({MODE_RED_REVERSE, MODE_RED_INK, MODE_COUNTER})
VALID_COMMITMENTS = frozenset({'no_revert', 'release_remaining'})
PROFILE_FIELDS: Tuple[str, ...] = (
    'mode', 'commitment', 'close_guard', 'reason_required', 'edges',
)

_DEFAULT_SCHEMA_DIR = Path(__file__).resolve().parents[1] / 'schemas'
_CACHE: Dict[str, Dict[str, Dict[str, Any]]] = {}


def clear_cache() -> None:
    """清空档位缓存（测试/工具在改写 schema 后调用）。"""
    _CACHE.clear()


def _resolve_dir(schema_dir: Any = None) -> Path:
    return Path(schema_dir).resolve() if schema_dir else _DEFAULT_SCHEMA_DIR


def _compile_profile(raw: Mapping[str, Any], object_id: str) -> Dict[str, Any]:
    edges = []
    for item in raw.get('edges') or []:
        if isinstance(item, Mapping):
            edges.append({
                'rule_id': str(item.get('rule_id') or ''),
                'source_bo': str(item.get('source_bo') or ''),
            })
        elif isinstance(item, (list, tuple)) and len(item) >= 2:
            edges.append({'rule_id': str(item[0] or ''), 'source_bo': str(item[1] or '')})
    return {
        'mode': str(raw.get('mode') or ''),
        'commitment': str(raw.get('commitment') or ''),
        'close_guard': raw.get('close_guard'),
        'reason_required': raw.get('reason_required'),
        'edges': tuple(edges),
    }


def _profile_of_raw(oid: str, raw: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
    doc_effect = raw.get('doc_effect')
    if not isinstance(doc_effect, Mapping):
        return None
    block = doc_effect.get('reversal_profile')
    if isinstance(block, Mapping) and 'mode' in block:
        return _compile_profile(block, oid)
    reversal = doc_effect.get('reversal')
    if isinstance(reversal, Mapping) and 'mode' in reversal:
        return _compile_profile(reversal, oid)
    return None


def _load_profiles(schema_dir: Any = None) -> Dict[str, Dict[str, Any]]:
    base = _resolve_dir(schema_dir)
    key = str(base)
    if key in _CACHE:
        return _CACHE[key]
    profiles: Dict[str, Dict[str, Any]] = {}
    if base.is_dir():
        for path in sorted(base.glob('*.yaml'), key=lambda p: p.name):
            if path.name.startswith('_'):
                continue
            try:
                raw = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
            except Exception:  # noqa: BLE001 - schema 解析错误由 yaml_loader 报
                continue
            if not isinstance(raw, Mapping) or not raw.get('id'):
                continue
            oid = str(raw['id'])
            profile = _profile_of_raw(oid, raw)
            if profile is not None:
                profiles[oid] = profile
    _CACHE[key] = profiles
    return profiles


def get_all_profiles(schema_dir: Any = None) -> Dict[str, Dict[str, Any]]:
    """返回全部已声明档位（副本；edges 为 dict 元组，与旧档位表同形）。"""
    profiles = _load_profiles(schema_dir)
    return {
        name: {**profile, 'edges': tuple(dict(edge) for edge in profile.get('edges') or ())}
        for name, profile in profiles.items()
    }


def get_profile(document_type: str, schema_dir: Any = None) -> Optional[Dict[str, Any]]:
    """按对象 id 取冲销档位；未声明返回 None（不抛异常，由调用方决定语义）。"""
    profile = _load_profiles(schema_dir).get(str(document_type))
    if profile is None:
        return None
    return {**profile, 'edges': tuple(dict(edge) for edge in profile.get('edges') or ())}


def requires_reason(document_type: str, schema_dir: Any = None) -> bool:
    """冲销是否必填原因（未声明档位按 False）。"""
    profile = get_profile(document_type, schema_dir)
    return bool(profile.get('reason_required')) if profile else False


def close_guard_enabled(document_type: str, schema_dir: Any = None) -> bool:
    """关单守卫是否启用（未声明档位按 False）。"""
    profile = get_profile(document_type, schema_dir)
    return bool(profile.get('close_guard')) if profile else False


def reversal_declaration(schema: Any) -> Dict[str, Any]:
    """从 schema（对象或 dict）取 ``doc_effect.reversal`` 声明（execute 唯一读取入口）。"""
    doc_effect = schema.get('doc_effect') if isinstance(schema, Mapping) else getattr(
        schema, 'doc_effect', None)
    if not isinstance(doc_effect, Mapping):
        return {}
    reversal = doc_effect.get('reversal')
    if isinstance(reversal, Mapping):
        return dict(reversal)
    return {}


def profile_block_of(schema: Any) -> Dict[str, Any]:
    """取 ``doc_effect.reversal_profile`` 声明块（delegated 对象档位元数据）。"""
    doc_effect = schema.get('doc_effect') if isinstance(schema, Mapping) else getattr(
        schema, 'doc_effect', None)
    if not isinstance(doc_effect, Mapping):
        return {}
    block = doc_effect.get('reversal_profile')
    return dict(block) if isinstance(block, Mapping) else {}


def validate_profile_fields(name: str, profile: Any,
                            allowed_rule_ids: Optional[Sequence[str]] = None) -> List[str]:
    """校验单档位结构；返回问题描述列表（空 = 通过）。"""
    problems: List[str] = []
    if not isinstance(profile, Mapping):
        return ['{0}: 档位必须是 dict'.format(name)]
    if profile.get('mode') not in VALID_MODES:
        problems.append('{0}: mode={1!r} 未登记在 VALID_MODES'.format(
            name, profile.get('mode')))
    if profile.get('commitment') not in VALID_COMMITMENTS:
        problems.append('{0}: commitment={1!r} 未登记在 VALID_COMMITMENTS'.format(
            name, profile.get('commitment')))
    for flag in ('close_guard', 'reason_required'):
        if not isinstance(profile.get(flag), bool):
            problems.append('{0}: {1} 必须是 bool'.format(name, flag))
    edges = profile.get('edges')
    if edges is None:
        problems.append('{0}: edges 未声明（可为空列表）'.format(name))
        return problems
    if not isinstance(edges, (tuple, list)):
        problems.append('{0}: edges 必须是 tuple/list'.format(name))
        return problems
    allowed = set(allowed_rule_ids) if allowed_rule_ids is not None else None
    for index, edge in enumerate(edges):
        if not isinstance(edge, Mapping):
            problems.append('{0}: edges[{1}] 必须是 dict'.format(name, index))
            continue
        for key in ('rule_id', 'source_bo'):
            if not str(edge.get(key) or ''):
                problems.append('{0}: edges[{1}] 缺 {2}'.format(name, index, key))
        rule_id = str(edge.get('rule_id') or '')
        if allowed is not None and rule_id and rule_id not in allowed:
            problems.append(
                '{0}: edges[{1}].rule_id={2!r} 不在转单规则目录'.format(
                    name, index, rule_id))
    return problems


def validate_all_profiles(profiles: Optional[Mapping[str, Any]] = None,
                          schema_dir: Any = None,
                          allowed_rule_ids: Optional[Sequence[str]] = None
                          ) -> List[str]:
    """校验全部档位（缺省读取 schema 声明）；返回问题列表。"""
    table = profiles if profiles is not None else _load_profiles(schema_dir)
    problems: List[str] = []
    for name in sorted(table):
        problems.extend(validate_profile_fields(name, table[name], allowed_rule_ids))
    return problems
