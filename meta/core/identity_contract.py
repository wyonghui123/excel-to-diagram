# -*- coding: utf-8 -*-
"""身份契约访问 / 校验 / 评估单点（identity contract）。

[identity-contract W0 2026-12-24] 依据 docs/specs/spec-tenant-bo-generalization-2026-12-24.md §10.1。

职责（唯一写点）：
  · 唯一 accessor：canonical_business_key / legacy_field_business_key /
    alternative_key_declarations / conflict_key_fields / declared_identity_groups；
  · 唯一 validator：validate_canonical_declaration（loader / MDL-06 共用，返回 DeclarationIssue）；
  · 唯一身份组编译：resolve_identity_groups（resolver 按 policy 消费，不另写一套）；
  · legacy baseline 载入与 stale 校验；
  · 证据 token 评估器（审视/门禁只按 policy 选取调用，不写对象 id 分支）。

约束：
  · 不直接调用工具层；策略/路径从 identity_meta_model 取；
  · 只在「身份声明」语义内解析，不实现运行期业务规则。
"""
from __future__ import annotations

import datetime as _dt
import json
import re
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, List, Mapping, Optional, Sequence, Tuple

from meta.core import yaml_compat as yaml
from meta.core import identity_meta_model as model
from meta.core import tenancy as tenancy_core
from meta.core.declaration_schema import (
    DeclarationError,
    DeclarationIssue,
    ERROR,
    normalize_alternative_predicate,
)
from meta.core.tenancy import resolve_object_tenancy
from meta.core.backend_contracts import (
    BACKEND_SQLITE,
    schema_snapshot_file,
    schema_snapshot_name,
)

#: 身份组来源（与 business_key_resolver 兼容；运行时 resolver 由此 re-export）
SOURCE_ALTERNATIVE = 'alternative_key'
SOURCE_BUSINESS = 'business_key'
SOURCE_CONFLICT = 'conflict_key'

#: 审视/门禁状态枚举（与 policy review.statuses 同口径）
STATUS_PASS = 'pass'
STATUS_GAP = 'gap'
STATUS_WAIVED = 'waived'
STATUS_NA = 'not_applicable'

#: 仓库默认根（policy / baseline / schema 解析基准）
DEFAULT_ROOT = Path(__file__).resolve().parents[2]

_ABSENT_CANONICAL_VALUES = (None, '', (), [], False)


class IdentityPolicyError(ValueError):
    """身份策略缺失 / 版本不受支持 / 结构非法（fail-closed）。"""


class IdentityDeclarationError(DeclarationError):
    """身份声明非法（loader fail-closed 抛出；复用 DeclarationError 体系）。"""

    def __init__(self, issues: Sequence[DeclarationIssue]):
        self.issues = tuple(issues)
        lines = [
            '[IDENTITY] {0}: {1}'.format(item.source, item.message)
            for item in self.issues
        ]
        ValueError.__init__(
            self,
            '身份声明非法（{0} 项）：\n{1}'.format(len(self.issues), '\n'.join(lines)),
        )


# ── 策略加载（版本唯一真源 = policy；未知版本 fail-closed）───────────────────

_POLICY_CACHE: Dict[str, Tuple[Any, Dict[str, Any]]] = {}


def policy_path(root: Optional[Path] = None) -> Path:
    base = Path(root) if root is not None else DEFAULT_ROOT
    candidate = base / model.POLICY_PATH
    if candidate.is_file():
        return candidate
    return DEFAULT_ROOT / model.POLICY_PATH


def validate_policy(payload: Any, source: str = '') -> Dict[str, Any]:
    """校验策略结构与版本（fail-closed）。"""
    where = source or model.POLICY_PATH
    if not isinstance(payload, Mapping):
        raise IdentityPolicyError('身份策略必须是映射: {0}'.format(where))
    version = payload.get('version')
    if version not in model.SUPPORTED_POLICY_VERSIONS:
        raise IdentityPolicyError(
            '身份策略版本不受支持: {0!r}（支持 {1}；{2}）'.format(
                version, sorted(model.SUPPORTED_POLICY_VERSIONS), where))
    for section in ('declaration', 'resolver', 'ddl_backing', 'conflict_key',
                    'uniqueness', 'legacy_baselines', 'review', 'gate'):
        if not isinstance(payload.get(section), Mapping):
            raise IdentityPolicyError(
                '身份策略缺少映射段 {0}: {1}'.format(section, where))
    tokens = set(model.EVIDENCE_TOKENS)
    gate = payload['gate']
    for key in ('error_tokens', 'warn_tokens'):
        for token in gate.get(key) or []:
            if token not in tokens:
                raise IdentityPolicyError(
                    '身份策略 gate.{0} 引用未注册 token {1!r}: {2}'.format(
                        key, token, where))
    tenancy_states = set(tenancy_core.load_tenancy_policy()['states'])
    ddl_backing = payload['ddl_backing']
    if set(ddl_backing) != tenancy_states:
        raise IdentityPolicyError(
            '身份策略 ddl_backing 键必须与 tenancy_policy.states 一致: {0} vs {1}（{2}）'.format(
                sorted(ddl_backing), sorted(tenancy_states), where))
    for state, rule in ddl_backing.items():
        if not isinstance(rule, Mapping):
            raise IdentityPolicyError(
                '身份策略 ddl_backing.{0} 必须是映射: {1}'.format(state, where))
        match = rule.get('match')
        if not isinstance(rule.get('required'), bool) or match not in (
                'exact', 'exact_or_prefix', 'superset_prefix'):
            raise IdentityPolicyError(
                '身份策略 ddl_backing.{0}.match 非法: {1!r}（{2}）'.format(
                    state, match, where))
        if match != 'exact' and not rule.get('prefix_columns'):
            raise IdentityPolicyError(
                '身份策略 ddl_backing.{0} 缺少 prefix_columns: {1}'.format(state, where))
    binding_cfg = (payload['declaration'] or {}).get('identity_binding')
    if not isinstance(binding_cfg, Mapping):
        raise IdentityPolicyError(
            '身份策略 declaration.identity_binding 必须是映射: {0}'.format(where))
    binding_values = [str(item).lower() for item in (binding_cfg.get('values') or [])]
    if not binding_values or 'ddl' not in binding_values:
        raise IdentityPolicyError(
            '身份策略 declaration.identity_binding.values 必须非空且包含 ddl: {0}'.format(where))
    for key in ('field_key', 'reason_key'):
        if not str(binding_cfg.get(key) or '').strip():
            raise IdentityPolicyError(
                '身份策略 declaration.identity_binding 缺少 {0}: {1}'.format(key, where))
    conflict_cfg = payload['conflict_key']
    if not isinstance(conflict_cfg.get('must_differ_from_canonical'), bool):
        raise IdentityPolicyError(
            '身份策略 conflict_key.must_differ_from_canonical 必须是布尔: {0}'.format(where))
    uniqueness_cfg = payload['uniqueness']
    scope_priority = uniqueness_cfg.get('scope_priority') or []
    if not isinstance(scope_priority, list) or not set(scope_priority) <= tenancy_states:
        raise IdentityPolicyError(
            '身份策略 uniqueness.scope_priority 必须是 tenancy_policy.states 子集: {0}'.format(
                where))
    baseline_cfg = uniqueness_cfg.get('baseline')
    if not isinstance(baseline_cfg, Mapping) or not str(
            baseline_cfg.get('file') or '').strip():
        raise IdentityPolicyError(
            '身份策略 uniqueness.baseline 缺少 file: {0}'.format(where))
    overlap_token = ((uniqueness_cfg.get('hint_rules') or {}).get('overlap_token'))
    if overlap_token and overlap_token not in tokens:
        raise IdentityPolicyError(
            '身份策略 uniqueness.hint_rules.overlap_token 引用未注册 token: {0}'.format(where))
    review_cfg = payload['review']
    if review_cfg.get('waivers'):
        raise IdentityPolicyError(
            '身份策略 review.waivers 已移除（对象级例外统一在 identity_exceptions.yaml）: {0}'.format(
                where))
    exceptions_cfg = review_cfg.get('exceptions')
    if not isinstance(exceptions_cfg, Mapping) or not str(
            exceptions_cfg.get('file') or '').strip():
        raise IdentityPolicyError(
            '身份策略 review.exceptions 缺少 file: {0}'.format(where))
    applicability = review_cfg.get('applicability')
    if not isinstance(applicability, Mapping) or not {'tenant', 'non_tenant'} <= set(applicability):
        raise IdentityPolicyError(
            '身份策略 review.applicability 必须声明 tenant/non_tenant 段: {0}'.format(where))
    resolver = payload['resolver']
    if resolver.get('legacy_field_fallback') not in ('only_without_canonical', 'never', 'always'):
        raise IdentityPolicyError(
            '身份策略 resolver.legacy_field_fallback 非法: {0!r}'.format(
                resolver.get('legacy_field_fallback')))
    if resolver.get('domination') not in ('subset_drops', 'none'):
        raise IdentityPolicyError(
            '身份策略 resolver.domination 非法: {0!r}'.format(resolver.get('domination')))
    return dict(payload)


def load_policy(root: Optional[Path] = None) -> Dict[str, Any]:
    """加载并校验身份策略（按文件签名缓存）。"""
    path = policy_path(root)
    try:
        stat = path.stat()
        sig = (str(path), stat.st_mtime_ns, stat.st_size)
    except OSError as exc:
        raise IdentityPolicyError('身份策略不可读 {0}: {1}'.format(path, exc))
    cached = _POLICY_CACHE.get('default')
    if cached is not None and cached[0] == sig:
        return cached[1]
    try:
        payload = yaml.safe_load(path.read_text(encoding='utf-8'))
    except Exception as exc:  # noqa: BLE001
        raise IdentityPolicyError('身份策略 YAML 解析失败 {0}: {1}'.format(path, exc))
    validated = validate_policy(payload, str(path))
    _POLICY_CACHE['default'] = (sig, validated)
    return validated


# ── schema 文档加载（审视工具唯一入口：不直接读裸 YAML）──────────────────────

def iter_schema_documents(root: Optional[Path] = None
                          ) -> Iterator[Tuple[str, Dict[str, Any]]]:
    """遍历元对象 schema 文档（相对 root 的路径 + 文档映射）。模板 `_*.yaml` 跳过。"""
    base = Path(root) if root is not None else DEFAULT_ROOT
    directory = base / 'meta' / 'schemas'
    if not directory.is_dir():
        return
    for path in sorted(directory.glob('*.yaml')):
        if path.name.startswith('_'):
            continue
        try:
            data = yaml.safe_load(path.read_text(encoding='utf-8'))
        except Exception:  # noqa: BLE001
            continue
        if not isinstance(data, Mapping) or not data.get('id'):
            continue
        yield path.relative_to(base).as_posix(), dict(data)


# ── 唯一 accessor（兼容 raw dict 与 MetaObject）──────────────────────────────

def _semantics_of(target: Any) -> Any:
    if isinstance(target, Mapping):
        return target.get('semantics')
    return getattr(target, 'semantics', None)


def _semantics_value(target: Any, key: str) -> Any:
    sem = _semantics_of(target)
    if isinstance(sem, Mapping):
        return sem.get(key)
    if sem is None:
        return None
    return getattr(sem, key, None)


def _field_items(target: Any) -> List[Any]:
    if isinstance(target, Mapping):
        return list(target.get('fields') or [])
    return list(getattr(target, 'fields', None) or [])


def _field_id(field: Any) -> str:
    if isinstance(field, str):
        return field.strip()
    if isinstance(field, Mapping):
        return str(field.get('id') or '').strip()
    return str(getattr(field, 'id', '') or '').strip()


def _field_virtual(field: Any) -> bool:
    if isinstance(field, str):
        return False
    if isinstance(field, Mapping):
        sem = field.get('semantics') if isinstance(field.get('semantics'), Mapping) else {}
        return str(field.get('storage') or '') == 'virtual' or sem.get('virtual') is True
    storage = getattr(field, 'storage', None)
    storage_val = getattr(storage, 'value', storage)
    sem = getattr(field, 'semantics', None)
    return str(storage_val or '') == 'virtual' or bool(getattr(sem, 'virtual', False))


def field_is_business_key(field: Any) -> bool:
    """legacy 字段级 business_key 标志（仅显式 True 视为声明）。"""
    if isinstance(field, str):
        return False
    if isinstance(field, Mapping):
        sem = field.get('semantics') if isinstance(field.get('semantics'), Mapping) else {}
        return sem.get('business_key') is True or field.get('business_key') is True
    sem = getattr(field, 'semantics', None)
    return getattr(sem, 'business_key', False) is True


def _field_map(target: Any) -> Dict[str, Any]:
    result: Dict[str, Any] = {}
    for field in _field_items(target):
        fid = _field_id(field)
        if fid:
            result[fid] = field
    return result


def _field_db_column(field: Any, fid: str) -> str:
    if isinstance(field, Mapping):
        return str(field.get('db_column') or fid or '')
    return str(getattr(field, 'db_column', '') or fid or '')


def _candidate_db_columns(field_map: Mapping[str, Any],
                          field_ids: Sequence[str]) -> List[str]:
    return [
        _field_db_column(field_map.get(fid), fid)
        for fid in field_ids
    ]


def canonical_business_key(target: Any) -> Tuple[str, ...]:
    """canonical 顶层身份声明（唯一 accessor）；缺失/非法形状返回空元组。"""
    raw = _semantics_value(target, model.PATHS['canonical'][1])
    if isinstance(raw, (list, tuple)) and raw and all(
            isinstance(item, str) and item.strip() for item in raw):
        return tuple(item.strip() for item in raw)
    return ()


def legacy_field_business_key(target: Any) -> Tuple[str, ...]:
    """legacy 字段级 business_key 字段集合（持久化字段，保持声明顺序）。"""
    ids: List[str] = []
    for field in _field_items(target):
        if isinstance(field, str) or not field_is_business_key(field):
            continue
        if _field_virtual(field):
            continue
        fid = _field_id(field)
        if fid:
            ids.append(fid)
    return tuple(ids)


def _predicate_text(predicate: Optional[Mapping[str, Any]]) -> Optional[str]:
    """声明式 predicate → 规范化文本（与 DDL WHERE 规范化文本同口径比对）。"""
    if not predicate:
        return None
    field = str(predicate.get('field') or '').strip().lower()
    if 'is_null' in predicate:
        return '{0} is {1}null'.format(field, '' if predicate.get('is_null') else 'not ')
    value = predicate.get('equals')
    if isinstance(value, int) and not isinstance(value, bool):
        return '{0} = {1}'.format(field, value)
    return "{0} = '{1}'".format(field, str(value).strip().lower())


def identity_binding(target: Any, policy: Optional[Mapping[str, Any]] = None
                     ) -> Dict[str, Any]:
    """identity_binding 声明 accessor（策略路径/取值驱动；缺省 ddl）。"""
    cfg = policy if policy is not None else load_policy()
    binding_cfg = (((cfg.get('declaration') or {}).get('identity_binding')) or {})
    field_key = str(binding_cfg.get('field_key') or 'identity_binding')
    reason_key = str(binding_cfg.get('reason_key') or 'identity_binding_reason')
    values = [str(item).lower() for item in (binding_cfg.get('values') or ['ddl'])]
    raw = _semantics_value(target, field_key)
    mode = str(raw).strip().lower() if isinstance(raw, str) and raw.strip() else 'ddl'
    raw_reason = _semantics_value(target, reason_key)
    reason = str(raw_reason).strip() if isinstance(raw_reason, str) else ''
    return {
        'mode': mode,
        'reason': reason,
        'allowed': values,
        'field_key': field_key,
        'reason_key': reason_key,
    }


def alternative_key_declarations(target: Any) -> List[Dict[str, Any]]:
    """alternative_keys 声明（原始顺序，primary / predicate 标记保留）。"""
    raw = target.get('alternative_keys') if isinstance(target, Mapping) \
        else getattr(target, 'alternative_keys', None)
    result: List[Dict[str, Any]] = []
    for key in list(raw or []):
        if isinstance(key, Mapping):
            predicate, _err = normalize_alternative_predicate(key.get('predicate'))
            result.append({
                'id': str(key.get('id') or ''),
                'fields': [str(item) for item in (key.get('fields') or [])],
                'unique': bool(key.get('unique', True)),
                'lookup': bool(key.get('lookup', False)),
                'primary': bool(key.get('primary', False)),
                'predicate': predicate,
            })
        else:
            raw_pred = getattr(key, 'predicate', None)
            if isinstance(raw_pred, Mapping):
                predicate, _err = normalize_alternative_predicate(raw_pred)
            elif raw_pred is not None:
                predicate = dict(raw_pred)
            else:
                predicate = None
            result.append({
                'id': str(getattr(key, 'id', '') or ''),
                'fields': [str(item) for item in (getattr(key, 'fields', None) or [])],
                'unique': bool(getattr(key, 'unique', True)),
                'lookup': bool(getattr(key, 'lookup', False)),
                'primary': bool(getattr(key, 'primary', False)),
                'predicate': predicate,
            })
    return result


def conflict_key_fields(target: Any) -> Tuple[str, ...]:
    """import_export.conflict_key 字段（仅导入策略，不进入身份组）。"""
    if isinstance(target, Mapping):
        ie = target.get('import_export')
        raw = ie.get('conflict_key') if isinstance(ie, Mapping) else ''
    else:
        ie = getattr(target, 'import_export', None)
        raw = getattr(ie, 'conflict_key', '') if ie is not None else ''
    if not raw or not isinstance(raw, str):
        return ()
    normalized = raw.replace('，', ',')
    return tuple(part.strip() for part in normalized.split(',') if part.strip())


def declaration_profile(target: Any) -> Dict[str, Any]:
    """对象身份声明画像（accessor 聚合；不含运行期裁决）。"""
    canonical = canonical_business_key(target)
    legacy_fields = legacy_field_business_key(target)
    alternatives = alternative_key_declarations(target)
    conflict = conflict_key_fields(target)
    binding = identity_binding(target)
    return {
        'canonical': list(canonical),
        'field_legacy': list(legacy_fields),
        'alternative_keys': alternatives,
        'conflict_key': list(conflict),
        'identity_binding': binding['mode'],
        'identity_binding_reason': binding['reason'],
    }


def business_key_field_ids(target: Any) -> Tuple[str, ...]:
    """业务键字段 id（单一 accessor）：canonical 顶层优先，无 canonical 时 legacy 兜底。

    [W6 2026-12-24] 字段级 ``business_key`` 标记清零后，所有消费方（展示键/必填校验/
    导入导出列序等）统一经本函数读取业务键字段集合，不再直读字段级布尔标记。
    """
    canonical = canonical_business_key(target)
    if canonical:
        return canonical
    return legacy_field_business_key(target)


def identity_field_ids(target: Any) -> Tuple[str, ...]:
    """全部身份组字段 id（alt + canonical，legacy 仅无 canonical 时兜底；排除 conflict）。

    用于「身份键字段已有唯一约束，无需再派生普通索引」等按身份组集合判断的场景
    （如 index_rule_engine 的 display_name 索引抑制）；与业务键 accessor 分离：
    业务键只代表对象主身份，alt 键属于查询/唯一替代键。
    """
    ids: List[str] = []
    for spec in declared_identity_groups(target):
        for field_id in spec.get('fields') or ():
            if field_id not in ids:
                ids.append(field_id)
    return tuple(ids)


# ── 身份组编译（policy 驱动；resolver 唯一输入）──────────────────────────────

def _normalize_fields(field_map: Mapping[str, Any],
                      field_ids: Sequence[Any]) -> Optional[Tuple[str, ...]]:
    normalized: List[str] = []
    for raw in field_ids:
        if not isinstance(raw, str) or not raw.strip():
            return None
        fid = raw.strip()
        field = field_map.get(fid)
        if field is None or _field_virtual(field):
            return None
        normalized.append(fid)
    return tuple(normalized) if normalized else None


def _group_predicate_key(group: Mapping[str, Any]) -> Optional[str]:
    predicate = group.get('predicate')
    if not isinstance(predicate, Mapping):
        return None
    return _predicate_text(predicate)


def _dedupe_groups(groups: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    deduped: List[Dict[str, Any]] = []
    positions: Dict[Any, int] = {}
    for group in groups:
        field_ids = tuple(group['fields'])
        key = (field_ids, _group_predicate_key(group))
        position = positions.get(key)
        if position is None:
            positions[key] = len(deduped)
            deduped.append(group)
            continue
        existing = deduped[position]
        if (group['unique'] and not existing['unique']) or (
                group['lookup'] and not existing['lookup']):
            alternative = next(
                (g for g in (existing, group) if g['source'] == SOURCE_ALTERNATIVE), None)
            if alternative is not None and alternative['lookup']:
                source, key_id = alternative['source'], alternative['key_id']
            elif group['unique'] and not existing['unique']:
                source, key_id = group['source'], group['key_id']
            else:
                source, key_id = existing['source'], existing['key_id']
            merged = dict(existing)
            merged.update({
                'source': source,
                'key_id': key_id,
                'unique': existing['unique'] or group['unique'],
                'lookup': existing['lookup'] or group['lookup'],
            })
            deduped[position] = merged
    return deduped


def declared_group_specs(target: Any, policy: Optional[Dict[str, Any]] = None
                         ) -> List[Dict[str, Any]]:
    """按策略产出身份组声明（未支配消解；已同元组去重）。

    规则（policy.resolver）：
      · source_order 包含 alternative_keys / canonical_business_key；
      · legacy 字段级仅在无 canonical 时兜底（only_without_canonical）；
      · import_export.conflict_key 退出身份组（仅 import_conflict_key 显式 API）。
    """
    cfg = policy if policy is not None else load_policy()
    resolver = cfg.get('resolver') or {}
    source_order = list(resolver.get('source_order') or [])
    excluded = set(resolver.get('excluded_sources') or [])
    fallback = resolver.get('legacy_field_fallback') or 'only_without_canonical'
    field_map = _field_map(target)
    canonical_ids = canonical_business_key(target)
    groups: List[Dict[str, Any]] = []

    if 'alternative_keys' in source_order and 'alternative_keys' not in excluded:
        items = alternative_key_declarations(target)
        items.sort(key=lambda item: 0 if item['primary'] else 1)
        for item in items:
            field_ids = _normalize_fields(field_map, item['fields'])
            if field_ids is None:
                continue
            groups.append({
                'source': SOURCE_ALTERNATIVE,
                'key_id': item['id'],
                'fields': field_ids,
                'unique': item['unique'],
                'lookup': item['lookup'],
                'predicate': item.get('predicate'),
            })

    canonical_group = _normalize_fields(field_map, canonical_ids) if canonical_ids else None
    if 'canonical_business_key' in source_order and canonical_group:
        groups.append({
            'source': SOURCE_BUSINESS,
            'key_id': SOURCE_BUSINESS,
            'fields': canonical_group,
            'unique': True,
            'lookup': False,
        })

    include_legacy = (
        fallback == 'always'
        or (fallback == 'only_without_canonical' and not canonical_ids)
    )
    legacy_source = resolver.get('legacy_field_source') or 'legacy_field_business_key'
    if include_legacy and 'legacy_field_business_key' not in excluded:
        legacy_ids = _normalize_fields(
            field_map, legacy_field_business_key(target))
        if legacy_ids:
            groups.append({
                'source': SOURCE_BUSINESS,
                'key_id': SOURCE_BUSINESS,
                'fields': legacy_ids,
                'unique': True,
                'lookup': False,
            })
    return _dedupe_groups(groups)


def declared_identity_groups(target: Any, policy: Optional[Dict[str, Any]] = None
                             ) -> List[Dict[str, Any]]:
    """accessor：对象全部声明的身份组（同 declared_group_specs）。"""
    return declared_group_specs(target, policy=policy)


def resolve_identity_groups(target: Any, *, unique_only: bool = False,
                            policy: Optional[Dict[str, Any]] = None
                            ) -> List[Dict[str, Any]]:
    """按策略解析身份组（unique_only 时过滤 unique 并做支配消解）。"""
    cfg = policy if policy is not None else load_policy()
    groups = declared_group_specs(target, policy=cfg)
    if not unique_only:
        return groups
    unique_groups = [group for group in groups if group['unique']]
    domination = (cfg.get('resolver') or {}).get('domination') or 'subset_drops'
    if domination != 'subset_drops':
        return unique_groups
    result: List[Dict[str, Any]] = []
    for group in unique_groups:
        own = set(group['fields'])
        own_pred = _group_predicate_key(group)
        dominated = any(
            own < set(other['fields'])
            and _group_predicate_key(other) == own_pred
            for other in unique_groups if other is not group
        )
        if not dominated:
            result.append(group)
    return result


# ── 唯一 validator（loader / MDL-06 共用）────────────────────────────────────

def validate_canonical_declaration(target: Any, source: str = ''
                                   ) -> List[DeclarationIssue]:
    """canonical 顶层 semantics.business_key 形状/字段校验（fail-closed）。

    显式空声明（null / '' / [] / false）视为「未声明」（存量 0 迁移口径）。
    """
    if not isinstance(target, Mapping) or 'id' not in target:
        return []
    semantics = target.get('semantics')
    if not isinstance(semantics, Mapping):
        return []

    oid = str(target.get('id') or '')
    table = str(target.get('table_name') or oid or '')

    def _issue(path: str, message: str, suggestion: str = '') -> DeclarationIssue:
        return DeclarationIssue(
            level=ERROR, path=path, message=message, key='business_key',
            suggestion=suggestion, source=source)

    issues: List[DeclarationIssue] = []
    binding = identity_binding(target)
    binding_path = 'semantics.{0}'.format(binding['field_key'])
    if binding['mode'] not in binding['allowed']:
        issues.append(_issue(
            binding_path,
            '表 %s 的 %s=%r 非法（允许 %s）' % (
                table, binding_path, binding['mode'],
                '/'.join(binding['allowed'])),
            '改为 {} 之一'.format('/'.join(binding['allowed']))))
    elif binding['mode'] != 'ddl':
        reason_path = 'semantics.{0}'.format(binding['reason_key'])
        if not binding['reason']:
            issues.append(_issue(
                reason_path,
                '表 %s 声明 identity_binding=%s 但缺少 %s' % (
                    table, binding['mode'], reason_path),
                '补充服务层/无自然键的唯一性理由'))
        if semantics.get('business_key') not in (None, False, '', [], ()):
            issues.append(_issue(
                'semantics.business_key.shape',
                '表 %s 声明 identity_binding=%s 时不得同时声明 semantics.business_key'
                % (table, binding['mode']),
                '移除 canonical，避免身份声明双重口径'))
        if any(isinstance(item, Mapping) and item.get('unique', True)
               for item in (target.get('alternative_keys') or [])):
            issues.append(_issue(
                'alternative_keys',
                '表 %s 声明 identity_binding=%s 时不得声明 alternative_keys 唯一组'
                % (table, binding['mode']),
                '服务层承载唯一性时不要伪造静态唯一组'))

    raw = semantics.get('business_key')
    if raw is None or raw is False or raw == '' or raw == [] or raw == ():
        return issues

    if not isinstance(raw, list) or not raw or not all(
            isinstance(item, str) and item.strip() for item in raw):
        issues.append(_issue(
            'semantics.business_key.shape',
            '表 %s 的 semantics.business_key 声明形状非法'
            '（应为非空字段 id 列表，实际: %r）' % (table, raw),
            '改为非空 list[str]，如 business_key: [code]'))
        return issues

    columns = [item.strip() for item in raw]
    field_map = _field_map(target)
    missing = [col for col in columns if col not in field_map]
    if missing:
        issues.append(_issue(
            'semantics.business_key.missing-field',
            '表 %s 的 semantics.business_key 引用了不存在的字段: %s'
            % (table, ','.join(missing)),
            '改为已声明的持久化字段 id'))
    virtual = [col for col in columns
               if col in field_map and _field_virtual(field_map[col])]
    if virtual:
        issues.append(_issue(
            'semantics.business_key.virtual-field',
            '表 %s 的 semantics.business_key 引用了 virtual 字段: %s'
            % (table, ','.join(virtual)),
            '业务键只能声明持久化字段，virtual 字段不参与唯一约束'))
    if 'tenant_id' in columns:
        issues.append(_issue(
            'semantics.business_key.tenant-id',
            '表 %s 的 semantics.business_key 不应包含 tenant_id（租户作用域为隐式维度）'
            % table,
            '移除 tenant_id，只保留业务身份字段'))
    return issues


# ── DDL 唯一约束索引（MDL-06 / review 共用）─────────────────────────────────

_UNIQUE_INDEX_RE = re.compile(
    r'CREATE\s+UNIQUE\s+INDEX(?:\s+IF\s+NOT\s+EXISTS)?\s+"?([A-Za-z_]\w*)"?\s+'
    r'ON\s+"?([A-Za-z_]\w*)"?\s*\(',
    re.IGNORECASE,
)
_INLINE_UNIQUE_RE = re.compile(
    r'^(?:CONSTRAINT\s+\w+\s+)?UNIQUE\s*\(([^)]*)\)', re.IGNORECASE)
_INLINE_PRIMARY_RE = re.compile(
    r'^(?:CONSTRAINT\s+\w+\s+)?PRIMARY\s+KEY\s*\(([^)]*)\)', re.IGNORECASE)
_TABLE_CONSTRAINT_RE = re.compile(
    r'^(?:CONSTRAINT|FOREIGN|CHECK|UNIQUE|PRIMARY)\b', re.IGNORECASE)
_COLUMN_DEF_RE = re.compile(
    r'^\s*["\'`\[]?([A-Za-z_][A-Za-z0-9_]*)["\'`\]]?\s+')
_COLUMN_UNIQUE_RE = re.compile(r'\b(UNIQUE|PRIMARY\s+KEY)\b', re.IGNORECASE)


def _parse_ddl_columns(raw: str) -> List[str]:
    return [tok.lower() for tok in re.findall(r'[A-Za-z_][A-Za-z0-9_]*', raw or '')]


def _normalize_ddl_predicate(raw: str) -> Optional[str]:
    text = re.split(r'--', raw or '')[0]
    text = re.sub(r'\s+', ' ', text.strip().lower())
    return text or None


def load_ddl_unique_constraints(root: Optional[Path] = None
                                ) -> Tuple[Optional[Dict[str, List[Dict[str, Any]]]], Optional[set]]:
    """解析 generated_schema.sql 的唯一约束背书（含 partial index predicate）。

    覆盖：内联 UNIQUE(...)、内联 PRIMARY KEY(...)、列级 UNIQUE/PRIMARY KEY、
    CREATE UNIQUE INDEX（含 WHERE 谓词；主键/复合主键视同身份唯一性 backing）。
    返回 ``({table: [{columns, predicate, kind, name?}]}, ddl_tables)``。
    """
    base = Path(root) if root is not None else DEFAULT_ROOT
    path = schema_snapshot_file(BACKEND_SQLITE, root=base)
    if not path.is_file():
        return None, None
    text = path.read_text(encoding='utf-8')
    try:
        from meta.core import schema_generator
    except Exception:  # noqa: BLE001
        return None, None
    entries: Dict[str, List[Dict[str, Any]]] = {}
    ddl_tables = set()
    for table, body in schema_generator.iter_create_table_blocks(text):
        name = table.lower()
        ddl_tables.add(name)
        for part in schema_generator.split_top_level(body):
            stripped = part.strip()
            match = _INLINE_UNIQUE_RE.match(stripped)
            if match:
                entries.setdefault(name, []).append({
                    'columns': _parse_ddl_columns(match.group(1)),
                    'predicate': None, 'kind': 'inline_unique'})
                continue
            match = _INLINE_PRIMARY_RE.match(stripped)
            if match:
                entries.setdefault(name, []).append({
                    'columns': _parse_ddl_columns(match.group(1)),
                    'predicate': None, 'kind': 'inline_primary'})
                continue
            if _TABLE_CONSTRAINT_RE.match(stripped):
                continue
            col_match = _COLUMN_DEF_RE.match(stripped)
            if col_match and _COLUMN_UNIQUE_RE.search(stripped):
                entries.setdefault(name, []).append({
                    'columns': [col_match.group(1).lower()],
                    'predicate': None, 'kind': 'column_unique'})
    for match in _UNIQUE_INDEX_RE.finditer(text):
        index_name, table = match.group(1), match.group(2).lower()
        ddl_tables.add(table)
        start = match.end()
        depth, pos = 1, start
        while pos < len(text) and depth:
            if text[pos] == '(':
                depth += 1
            elif text[pos] == ')':
                depth -= 1
            pos += 1
        inner = text[start:pos - 1]
        rest = text[pos:]
        pred_match = re.match(r'\s*WHERE\s+([^;\n\r]+)', rest, re.IGNORECASE)
        predicate = _normalize_ddl_predicate(pred_match.group(1)) if pred_match else None
        entries.setdefault(table, []).append({
            'columns': _parse_ddl_columns(inner),
            'predicate': predicate, 'kind': 'unique_index',
            'name': index_name.lower(),
        })
    return entries, ddl_tables


def _entries_to_blobs(entries: Mapping[str, List[Dict[str, Any]]]) -> Dict[str, List[str]]:
    return {
        table: [', '.join(item.get('columns') or []) for item in items]
        for table, items in entries.items()
    }


def load_ddl_unique_index(root: Optional[Path] = None
                          ) -> Tuple[Optional[Dict[str, List[str]]], Optional[set]]:
    """兼容视图：返回 ``({table: [列串]}, ddl_tables)``（唯一索引仅列集）。"""
    entries, ddl_tables = load_ddl_unique_constraints(root)
    if entries is None:
        return None, None
    return _entries_to_blobs(entries), ddl_tables


def identity_entry_matches(entries: Sequence[Mapping[str, Any]],
                           columns: Sequence[str],
                           predicate: Optional[Mapping[str, Any]], *,
                           match: str, prefix_columns: Sequence[str] = ()
                           ) -> str:
    """声明身份（列集 + predicate）与 DDL 唯一背书条目匹配。"""
    need = sorted(str(col).lower() for col in columns)
    expected_pred = _predicate_text(predicate)
    prefixes = [str(col).lower() for col in prefix_columns]
    for entry in entries or ():
        if (entry.get('predicate') or None) != expected_pred:
            continue
        tokens = list(entry.get('columns') or [])
        sorted_tokens = sorted(tokens)
        if sorted_tokens == need:
            return 'exact'
        if match == 'exact_or_prefix' and prefixes:
            if sorted_tokens == sorted(need + prefixes):
                return 'prefix'
        if match == 'superset_prefix' and prefixes:
            if all(p in tokens for p in prefixes) and all(c in tokens for c in need):
                return 'prefix'
    return ''


def _blob_tokens(blob: str) -> List[str]:
    return [tok for tok in re.findall(r'[a-z_][a-z0-9_]*', blob)]


def has_tenant_unique(blobs: Sequence[str], columns: Sequence[str]) -> bool:
    """唯一约束集合中是否存在含 tenant_id 且覆盖全部键列的约束。"""
    need = [str(col).lower() for col in columns]
    for blob in blobs:
        if 'tenant_id' not in blob:
            continue
        if all(re.search(r'\b%s\b' % re.escape(col), blob) for col in need):
            return True
    return False


def _tenant_unique_exact(blobs: Sequence[str], columns: Sequence[str]) -> bool:
    need = [str(col).lower() for col in columns]
    for blob in blobs:
        if 'tenant_id' not in blob:
            continue
        tokens = [tok for tok in _blob_tokens(blob) if tok != 'tenant_id']
        if sorted(tokens) == sorted(need):
            return True
    return False


def unique_scope_match(blobs: Sequence[str], columns: Sequence[str],
                       *, match: str, prefix_columns: Sequence[str] = ()
                       ) -> str:
    """非租户 DDL 背书匹配：返回 ``exact`` / ``prefix`` / ``''``（不匹配）。

    · exact：唯一约束列集（忽略顺序）与声明列集完全相等；
    · exact_or_prefix：exact 或声明列集 ∪ prefix_columns 完全相等；
    · superset_prefix：含 prefix 列且覆盖声明列集（覆盖即可，不要求严格等列）。
    """
    need = [str(col).lower() for col in columns]
    sorted_need = sorted(need)
    prefixes = [str(col).lower() for col in prefix_columns]
    for blob in blobs:
        tokens = _blob_tokens(blob)
        sorted_tokens = sorted(tokens)
        if sorted_tokens == sorted_need:
            return 'exact'
        if match == 'exact_or_prefix' and prefixes:
            if sorted_tokens == sorted(sorted_need + prefixes):
                return 'prefix'
        if match == 'superset_prefix' and prefixes:
            if all(p in tokens for p in prefixes) and all(
                    re.search(r'\b%s\b' % re.escape(col), blob) for col in need):
                return 'prefix'
    return ''


# ── legacy baseline 载入与校验（只减不增）────────────────────────────────────

def legacy_baseline_path(root: Optional[Path] = None,
                         policy: Optional[Dict[str, Any]] = None) -> Path:
    cfg = policy if policy is not None else load_policy(root)
    rel = (cfg.get('legacy_baselines') or {}).get(
        'file') or 'meta/schemas/.identity_legacy_baseline.json'
    base = Path(root) if root is not None else DEFAULT_ROOT
    return base / rel


def _parse_date(value: Any) -> Optional[_dt.date]:
    if isinstance(value, _dt.date):
        return value
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return _dt.date.fromisoformat(value.strip())
    except ValueError:
        return None


def load_legacy_baseline(root: Optional[Path] = None, *,
                         policy: Optional[Dict[str, Any]] = None,
                         today: Optional[_dt.date] = None,
                         require_file: Optional[bool] = None,
                         ) -> Tuple[Dict[str, Any], List[DeclarationIssue]]:
    """载入 legacy baseline（field_only / legacy_mirror）并校验元数据。

    返回 ``(baseline, issues)``；baseline = ``{present, file, sections, raw}``。
    ``sections`` 的值为规范化 rel 路径列表。
    """
    cfg = policy if policy is not None else load_policy(root)
    cfg_baseline = cfg.get('legacy_baselines') or {}
    base = Path(root) if root is not None else DEFAULT_ROOT
    rel_file = str(cfg_baseline.get('file')
                   or 'meta/schemas/.identity_legacy_baseline.json')
    path = base / rel_file
    sections_cfg = list(cfg_baseline.get('sections') or [])
    required_meta = list(cfg_baseline.get('required_meta') or [])
    baseline = {'present': False, 'file': rel_file, 'sections': {}, 'raw': None}
    issues: List[DeclarationIssue] = []

    if require_file is None:
        require_file = base.resolve() == DEFAULT_ROOT.resolve()

    def _issue(message: str, path_key: str = '') -> DeclarationIssue:
        return DeclarationIssue(
            level=ERROR, path=path_key or rel_file, message=message,
            key='identity_legacy_baseline', suggestion='', source=rel_file)

    if not path.is_file():
        if require_file:
            issues.append(_issue(
                'legacy baseline 缺失：{0}（须登记 field_only/legacy_mirror 并带审批元数据）'
                .format(rel_file)))
        return baseline, issues

    try:
        payload = json.loads(path.read_text(encoding='utf-8'))
    except Exception as exc:  # noqa: BLE001
        issues.append(_issue('legacy baseline 无法解析（{0}）'.format(exc)))
        return baseline, issues
    if not isinstance(payload, Mapping):
        issues.append(_issue('legacy baseline 顶层必须是对象'))
        return baseline, issues

    baseline['present'] = True
    baseline['raw'] = payload
    if payload.get('version') != 1:
        issues.append(_issue(
            'legacy baseline version 必须为 1（实际 {0!r}）'.format(payload.get('version')),
            'version'))
    today = today or _dt.date.today()
    for key in required_meta:
        value = payload.get(key)
        if not isinstance(value, str) or not value.strip():
            issues.append(_issue(
                'legacy baseline 缺少必需元数据 {0}'.format(key), str(key)))
    expires = payload.get('expires_on')
    if expires is not None:
        parsed = _parse_date(expires)
        if parsed is None:
            issues.append(_issue(
                'legacy baseline expires_on 不是 ISO 日期（YYYY-MM-DD）: {0!r}'.format(expires),
                'expires_on'))
        elif parsed < today:
            issues.append(_issue(
                'legacy baseline 已过期（expires_on={0} < {1}）'.format(
                    parsed.isoformat(), today.isoformat()), 'expires_on'))

    raw_sections = payload.get('sections')
    if not isinstance(raw_sections, Mapping):
        issues.append(_issue('legacy baseline 缺少 sections 映射', 'sections'))
        raw_sections = {}
    for key in raw_sections:
        if key not in sections_cfg:
            issues.append(_issue(
                'legacy baseline 含未登记 section {0!r}（允许: {1}）'.format(
                    key, ', '.join(sections_cfg)), 'sections'))
    normalized: Dict[str, List[str]] = {}
    for section in sections_cfg:
        entries = raw_sections.get(section) or []
        if not isinstance(entries, list) or any(
                not isinstance(item, str) or not item.strip() for item in entries):
            issues.append(_issue(
                'legacy baseline sections.{0} 必须是非空字符串列表'.format(section),
                'sections.{0}'.format(section)))
            entries = []
        rels = []
        for item in entries:
            rel_path = item.strip().replace('\\', '/')
            if rel_path in rels:
                issues.append(_issue(
                    'legacy baseline sections.{0} 重复条目 {1}'.format(section, rel_path),
                    'sections.{0}'.format(section)))
                continue
            rels.append(rel_path)
        normalized[section] = rels
    baseline['sections'] = normalized
    return baseline, issues


def legacy_classification(declared: Mapping[str, Any]) -> str:
    """legacy 分类：field_only / legacy_mirror / ''。"""
    canonical = bool(declared.get('canonical'))
    field = bool(declared.get('field_legacy'))
    alt = bool(declared.get('alternative_keys'))
    conflict = bool(declared.get('conflict_key'))
    if canonical and field:
        return 'legacy_mirror'
    if field and not canonical and not alt and not conflict:
        return 'field_only'
    return ''


def check_legacy_ratchet(live: Mapping[str, Sequence[str]],
                         baseline: Mapping[str, Any],
                         policy: Optional[Dict[str, Any]] = None
                         ) -> List[DeclarationIssue]:
    """legacy baseline 只减不增：新增未登记失败、失效条目 stale 失败。"""
    cfg = policy if policy is not None else load_policy()
    sections = list((cfg.get('legacy_baselines') or {}).get('sections') or [])
    rel_file = str(baseline.get('file') or '')
    registered = baseline.get('sections') or {}
    issues: List[DeclarationIssue] = []

    def _issue(message: str, path_key: str = '') -> DeclarationIssue:
        return DeclarationIssue(
            level=ERROR, path=path_key or rel_file, message=message,
            key='identity_legacy_baseline', suggestion='', source=rel_file)

    for section in sections:
        live_set = set(live.get(section) or ())
        base_set = set(registered.get(section) or ())
        for rel in sorted(live_set - base_set):
            issues.append(_issue(
                '{0} 新增 legacy 条目未登记基线：{1}（只减不增，禁止新增 field-only/镜像）'
                .format(section, rel), 'sections.{0}'.format(section)))
        for rel in sorted(base_set - live_set):
            issues.append(_issue(
                '{0} 基线条目已失效（stale）：{1} 已不再是该 legacy 分类或已移除'
                .format(section, rel), 'sections.{0}'.format(section)))
    return issues


# ── 对象级例外注册表（元数据事实；通用校验 fail-closed）─────────────────────

def _path_value(doc: Mapping[str, Any], key: str) -> Any:
    current: Any = doc
    for part in model.PATHS[key]:
        if isinstance(current, Mapping):
            current = current.get(part)
        else:
            current = getattr(current, part, None)
        if current is None:
            return None
    return current


def view_base_binding(doc: Any, doc_index: Optional[Mapping[str, Any]] = None
                      ) -> Dict[str, Any]:
    """视图别名基对象绑定校验（base_object 优先；base_table 为纯表视图）。

    返回 ``{'status': pass/gap, 'detail': str, 'base': str}``；仅校验声明事实，
    不复制视图字段真相。`doc_index` 提供时校验 base_object 全局存在且 table_name 一致。
    """
    if not tenancy_core.is_view_object(doc):
        return {'status': STATUS_NA, 'detail': '非视图对象', 'base': ''}
    base_object = str(_path_value(doc, 'base_object') or '').strip()
    base_table = str(_path_value(doc, 'base_table') or '').strip()
    if base_object:
        if doc_index is None:
            return {'status': STATUS_PASS, 'detail': 'base_object={0}'.format(base_object),
                    'base': base_object}
        target = doc_index.get(base_object)
        if target is None:
            return {'status': STATUS_GAP,
                    'detail': 'base_object={0} 不存在'.format(base_object),
                    'base': base_object}
        own_table = str(_path_value(doc, 'table_name') or '')
        target_table = str(_path_value(target, 'table_name') or '')
        if own_table and target_table and own_table != target_table:
            return {'status': STATUS_GAP,
                    'detail': 'base_object={0} 的 table_name={1} 与视图 table_name={2} 不一致'.format(
                        base_object, target_table, own_table),
                    'base': base_object}
        return {'status': STATUS_PASS, 'detail': 'base_object={0}'.format(base_object),
                'base': base_object}
    if base_table:
        return {'status': STATUS_PASS, 'detail': 'base_table={0}'.format(base_table),
                'base': base_table}
    return {'status': STATUS_GAP,
            'detail': 'view_alias 未绑定 base_object/base_table',
            'base': ''}


def identity_exceptions_path(root: Optional[Path] = None,
                             policy: Optional[Dict[str, Any]] = None) -> Path:
    cfg = policy if policy is not None else load_policy(root)
    rel = ((cfg.get('review') or {}).get('exceptions') or {}).get(
        'file') or 'meta/config/identity_exceptions.yaml'
    base = Path(root) if root is not None else DEFAULT_ROOT
    return base / rel


def load_identity_exceptions(root: Optional[Path] = None, *,
                             policy: Optional[Dict[str, Any]] = None,
                             today: Optional[_dt.date] = None,
                             require_file: Optional[bool] = None,
                             ) -> Tuple[List[Dict[str, Any]], List[DeclarationIssue]]:
    """载入并校验对象级例外注册表；缺元数据/未知 rule/object/tenancy/过期均 fail-closed。"""
    cfg = policy if policy is not None else load_policy(root)
    base = Path(root) if root is not None else DEFAULT_ROOT
    rel_file = ((cfg.get('review') or {}).get('exceptions') or {}).get(
        'file') or 'meta/config/identity_exceptions.yaml'
    path = base / rel_file
    required_meta = list(((cfg.get('review') or {}).get('exceptions') or {}).get(
        'required_meta') or [])
    tokens = set(model.EVIDENCE_TOKENS)
    tenancy_states = set(tenancy_core.load_tenancy_policy(base)['states'])
    issues: List[DeclarationIssue] = []

    def _issue(message: str, path_key: str = '') -> DeclarationIssue:
        return DeclarationIssue(
            level=ERROR, path=path_key or rel_file, message=message,
            key='identity_exceptions', suggestion='', source=rel_file)

    if require_file is None:
        require_file = base.resolve() == DEFAULT_ROOT.resolve()
    if not path.is_file():
        if require_file:
            issues.append(_issue('对象级例外注册表缺失：{0}'.format(rel_file)))
        return [], issues
    try:
        payload = yaml.safe_load(path.read_text(encoding='utf-8'))
    except Exception as exc:  # noqa: BLE001
        issues.append(_issue('对象级例外注册表无法解析（{0}）'.format(exc)))
        return [], issues
    if not isinstance(payload, Mapping):
        issues.append(_issue('对象级例外注册表顶层必须是对象'))
        return [], issues
    if payload.get('version') != 1:
        issues.append(_issue(
            '对象级例外注册表 version 必须为 1（实际 {0!r}）'.format(payload.get('version')),
            'version'))
    raw_entries = payload.get('exceptions') or []
    if not isinstance(raw_entries, list):
        issues.append(_issue('exceptions 必须是列表', 'exceptions'))
        return [], issues
    check_day = today or _dt.date.today()
    normalized: List[Dict[str, Any]] = []
    seen = set()
    for idx, entry in enumerate(raw_entries):
        if not isinstance(entry, Mapping):
            issues.append(_issue('exceptions[{0}] 必须是映射'.format(idx)))
            continue
        rule = str(entry.get('rule') or '').strip()
        tenancy = str(entry.get('tenancy') or '').strip().lower()
        obj = str(entry.get('object') or '').strip()
        if not rule or rule not in tokens:
            issues.append(_issue('例外[{0}] 未知 rule: {1!r}'.format(idx, rule)))
        if not tenancy or tenancy not in tenancy_states:
            issues.append(_issue('例外[{0}] 未知 tenancy: {1!r}'.format(idx, tenancy)))
        if not obj:
            issues.append(_issue('例外[{0}] 缺少 object'.format(idx)))
        for key in required_meta:
            if not str(entry.get(key) or '').strip():
                issues.append(_issue('例外[{0}]（{1}）缺少必需元数据 {2}'.format(
                    idx, obj or rule, key)))
        expires = entry.get('expires_on')
        parsed = _parse_date(expires)
        if parsed is None:
            issues.append(_issue('例外[{0}]（{1}）expires_on 不是 ISO 日期: {2!r}'.format(
                idx, obj, expires)))
        elif parsed < check_day:
            issues.append(_issue('例外[{0}]（{1}）已过期（expires_on={2} < {3}）'.format(
                idx, obj, parsed.isoformat(), check_day.isoformat())))
        pair = (rule, obj)
        if pair in seen:
            issues.append(_issue('例外重复 (rule={0}, object={1})'.format(rule, obj)))
            continue
        seen.add(pair)
        normalized.append({
            'rule': rule,
            'tenancy': tenancy,
            'object': obj,
            'reason': str(entry.get('reason') or ''),
            'owner': str(entry.get('owner') or ''),
            'decision_ref': str(entry.get('decision_ref') or ''),
            'expires_on': str(expires or ''),
        })
    return normalized, issues


def _exception_for(exceptions: Sequence[Mapping[str, Any]], object_id: str,
                   table: str, tenancy: str, token: str
                   ) -> Optional[Mapping[str, Any]]:
    for entry in exceptions or ():
        if entry.get('rule') != token:
            continue
        if entry.get('tenancy') != tenancy:
            continue
        target = str(entry.get('object') or '')
        if target and target in (object_id, table):
            return entry
    return None


def validate_exception_staleness(exceptions: Sequence[Mapping[str, Any]],
                                 objects: Sequence[Mapping[str, Any]],
                                 policy: Mapping[str, Any]
                                 ) -> List[DeclarationIssue]:
    """stale 校验：对象不存在、tenancy 不一致、或该规则已 pass/NA（例外未被需要）均 fail。"""
    rel_file = ((policy.get('review') or {}).get('exceptions') or {}).get(
        'file') or 'meta/config/identity_exceptions.yaml'
    issues: List[DeclarationIssue] = []

    def _issue(message: str) -> DeclarationIssue:
        return DeclarationIssue(
            level=ERROR, path=rel_file, message=message,
            key='identity_exceptions', suggestion='', source=rel_file)

    for entry in exceptions or ():
        target = str(entry.get('object') or '')
        matches = [item for item in objects
                   if target in (item.get('object'), item.get('table'))]
        if not matches:
            issues.append(_issue(
                '例外 stale：对象不存在 {0}（rule={1}）'.format(target, entry.get('rule'))))
            continue
        item = next((obj for obj in matches if obj.get('object') == target), matches[0])
        if item.get('tenancy') != entry.get('tenancy'):
            issues.append(_issue(
                '例外 tenancy 不一致：{0} 登记 {1} 实际 {2}'.format(
                    target, entry.get('tenancy'), item.get('tenancy'))))
            continue
        check = next((c for c in item.get('checks') or []
                      if c.get('token') == entry.get('rule')), None)
        if check is None or check.get('status') != STATUS_WAIVED:
            issues.append(_issue(
                '例外 stale：{0} 的 {1} 无需豁免（当前 {2}）'.format(
                    target, entry.get('rule'),
                    check.get('status') if check else 'missing')))
    return issues


# ── 证据 token 评估器（纯函数，按 ctx 求值）──────────────────────────────────

def _result(status: str, detail: str = '', **extra: Any) -> Dict[str, Any]:
    payload: Dict[str, Any] = {'status': status, 'detail': detail}
    payload.update(extra)
    return payload


def _eval_canonical_shape(ctx: Mapping[str, Any]) -> Dict[str, Any]:
    issues = ctx.get('shape_issues') or []
    if issues:
        return _result(STATUS_GAP, '；'.join(issue.message for issue in issues),
                       issues=[issue.message for issue in issues])
    canonical = ctx['declared']['canonical']
    if canonical:
        return _result(STATUS_PASS, 'canonical=[' + ', '.join(canonical) + ']')
    return _result(STATUS_NA, '未声明 canonical')


def _eval_canonical_declared(ctx: Mapping[str, Any]) -> Dict[str, Any]:
    declared = ctx['declared']
    binding = declared.get('identity_binding') or 'ddl'
    if binding != 'ddl':
        return _result(
            STATUS_PASS,
            'identity_binding={0}（{1}）'.format(
                binding, declared.get('identity_binding_reason') or ''))
    if declared['canonical']:
        return _result(STATUS_PASS, 'canonical 顶层声明')
    has_any = any(declared[key] for key in
                  ('field_legacy', 'alternative_keys', 'conflict_key'))
    if ctx.get('applicability_required') and not has_any:
        return _result(STATUS_GAP, '需审视对象缺少身份声明（canonical/alt/field 均无）')
    return _result(STATUS_NA, '未声明 canonical')


def _eval_alt_keys(ctx: Mapping[str, Any]) -> Dict[str, Any]:
    alternatives = ctx['declared']['alternative_keys']
    if not alternatives:
        return _result(STATUS_NA, '未声明 alternative_keys')
    detail = '; '.join(
        '{0}:{1}'.format(item['id'], ','.join(item['fields']))
        for item in alternatives)
    return _result(STATUS_PASS, detail)


def _eval_field_legacy(ctx: Mapping[str, Any]) -> Dict[str, Any]:
    declared = ctx['declared']
    fields = declared['field_legacy']
    if not fields:
        return _result(STATUS_NA, '无字段级 business_key')
    if declared['canonical']:
        return _result(STATUS_NA, '字段级与 canonical 并存（见 legacy_mirror）')
    return _result(STATUS_GAP,
                   '仅字段级 legacy 兜底：' + ','.join(fields))


def _eval_conflict_excluded(ctx: Mapping[str, Any]) -> Dict[str, Any]:
    conflict = ctx['declared']['conflict_key']
    if not conflict:
        return _result(STATUS_NA, '无 import_export.conflict_key')
    groups = ctx.get('groups_all') or []
    leaked = [group for group in groups if group['source'] == SOURCE_CONFLICT]
    if leaked:
        return _result(STATUS_GAP, 'conflict_key 仍出现在身份组（应仅导入策略）')
    return _result(STATUS_PASS,
                   'conflict_key={0} 仅导入策略（import_conflict_key），已退出身份组'
                   .format(','.join(conflict)))


def _eval_resolver_groups(ctx: Mapping[str, Any]) -> Dict[str, Any]:
    groups = ctx.get('groups_all') or []
    if not groups:
        return _result(STATUS_NA, '无 identity 组')
    detail = '; '.join(
        '{0}:{1}{2}'.format(
            group['source'], ','.join(group['fields']),
            '' if group['unique'] else '(non-unique)')
        for group in groups)
    return _result(STATUS_PASS, detail,
                   unique_groups=[list(group['fields'])
                                  for group in ctx.get('groups_unique') or []])


def _eval_consistency(ctx: Mapping[str, Any]) -> Dict[str, Any]:
    declared = ctx['declared']
    problems: List[str] = []
    if ctx.get('shape_issues'):
        problems.append('canonical 形状非法，无法裁决一致性')
    canonical = declared['canonical']
    if canonical and not ctx.get('shape_issues'):
        unique_sets = [tuple(group['fields'])
                       for group in (ctx.get('groups_unique') or [])]
        if tuple(canonical) not in unique_sets:
            problems.append(
                'canonical=[{0}] 未落入 resolver 唯一组 {1}'.format(
                    ','.join(canonical),
                    [list(item) for item in unique_sets]))
    has_any = any(declared[key] for key in
                  ('canonical', 'field_legacy', 'alternative_keys', 'conflict_key'))
    if declared['conflict_key'] and not (
            declared['canonical'] or declared['field_legacy']
            or declared['alternative_keys']):
        problems.append('conflict-only：import_export.conflict_key 不得作为身份来源')
    if problems:
        return _result(STATUS_GAP, '；'.join(problems))
    if not has_any:
        return _result(STATUS_NA, '无身份声明（行/辅表）')
    return _result(STATUS_PASS, 'canonical 与 resolver 唯一组一致')


def _identity_candidates(ctx: Mapping[str, Any]) -> List[Dict[str, Any]]:
    """DDL 背书候选身份：canonical + 唯一 alternative_keys 组（含 predicate）。"""
    declared = ctx['declared']
    candidates: List[Dict[str, Any]] = []
    seen = set()
    canonical = tuple(declared.get('canonical') or ())
    if canonical:
        key = (canonical, None)
        seen.add(key)
        candidates.append({
            'fields': canonical, 'predicate': None, 'source': 'canonical'})
    for group in ctx.get('groups_unique') or []:
        fields = tuple(group.get('fields') or ())
        predicate = group.get('predicate')
        pred_key = _group_predicate_key(group)
        key = (fields, pred_key)
        if fields and key not in seen:
            seen.add(key)
            candidates.append({
                'fields': fields,
                'predicate': predicate,
                'source': str(group.get('source') or ''),
            })
    return candidates


def _eval_ddl_backing(ctx: Mapping[str, Any]) -> Dict[str, Any]:
    policy = ctx.get('policy') or {}
    tenancy = ctx['tenancy']
    if ctx.get('is_view') or ctx.get('object_kind') != 'bo_table':
        return _result(STATUS_NA, '视图/元配置对象不适用 DDL 背书')
    binding = ctx['declared'].get('identity_binding') or 'ddl'
    if binding != 'ddl':
        return _result(
            STATUS_NA,
            'identity_binding={0}（服务层唯一性，不要求 DDL 唯一索引）'.format(binding))
    rule = ((policy.get('ddl_backing') or {}).get(tenancy) or {})
    if not rule.get('required'):
        return _result(STATUS_NA, 'tenancy={0} 未要求 DDL 唯一背书'.format(tenancy))

    if tenancy == 'tenant':
        # 租户 DDL 背书只看显式身份声明（canonical + alternative_keys），
        # 不把 legacy 字段回退或 conflict_key 当作身份要求。
        candidates = [
            item for item in _identity_candidates(ctx)
            if item.get('source') in ('canonical', SOURCE_ALTERNATIVE)]
        if not candidates:
            return _result(STATUS_NA, '未声明 canonical/alternative_keys')
        table = str(ctx['table'] or '').lower()
        field_map = _field_map(ctx.get('doc') or {})
        entries_all = ctx.get('ddl_entries')
        if entries_all is None:
            blobs_all = ctx.get('ddl_blobs')
            if blobs_all is None:
                return _result(
                    STATUS_GAP,
                    '%s 缺失，无法确认租户内唯一约束'
                    % schema_snapshot_name(BACKEND_SQLITE))
            ddl_tables = ctx.get('ddl_tables') or set()
            if table not in ddl_tables:
                return _result(
                    STATUS_GAP,
                    '表 {0} 不在 {1}'.format(
                        table, schema_snapshot_name(BACKEND_SQLITE)))
            blobs = blobs_all.get(table, [])
            first = candidates[0]
            cols = _candidate_db_columns(field_map, first['fields'])
            covered = has_tenant_unique(blobs, cols)
            exact = _tenant_unique_exact(blobs, cols) if covered else False
            if not covered:
                return _result(
                    STATUS_GAP,
                    '声明身份 [{0}] 无含 tenant_id 的 DDL 唯一约束支撑'.format(
                        ','.join(first['fields'])))
            return _result(
                STATUS_PASS,
                'DDL 租户内唯一覆盖 [{0}]（{1}）'.format(
                    ','.join(first['fields']), 'exact' if exact else 'superset'),
                exact=exact)
        ddl_tables = ctx.get('ddl_tables') or set()
        if table not in ddl_tables:
            return _result(
                STATUS_GAP,
                '表 {0} 不在 {1}'.format(
                    table, schema_snapshot_name(BACKEND_SQLITE)))
        entries = entries_all.get(table, [])
        for candidate in candidates:
            cols = _candidate_db_columns(field_map, candidate['fields'])
            need = sorted(col.lower() for col in cols)
            pred_text = _predicate_text(candidate.get('predicate'))
            for entry in entries:
                if (entry.get('predicate') or None) != pred_text:
                    continue
                tokens = {str(col).lower() for col in (entry.get('columns') or [])}
                if 'tenant_id' in tokens and set(need) <= tokens:
                    exact = sorted(tokens - {'tenant_id'}) == need
                    detail = 'DDL 租户内唯一覆盖 [{0}]{1}（{2}）'.format(
                        ','.join(candidate['fields']),
                        ' predicate=' + str(pred_text) if pred_text else '',
                        'exact' if exact else 'superset')
                    return _result(STATUS_PASS, detail, exact=exact)
        return _result(
            STATUS_GAP,
            '声明身份 [{0}] 无含 tenant_id 的 DDL 唯一约束支撑（entries={1}）'.format(
                ' | '.join(','.join(c['fields']) for c in candidates),
                entries or '无'))

    candidates = _identity_candidates(ctx)
    if not candidates:
        return _result(STATUS_NA, '未声明 canonical/alternative_keys')
    blobs_all = ctx.get('ddl_blobs')
    if blobs_all is None:
        return _result(
            STATUS_GAP,
            '%s 缺失，无法确认 DDL 唯一背书'
            % schema_snapshot_name(BACKEND_SQLITE))
    table = str(ctx['table'] or '').lower()
    ddl_tables = ctx.get('ddl_tables') or set()
    if table not in ddl_tables:
        try:
            from meta.core.schema_generator import RUNTIME_MANAGED_TABLES
        except Exception:  # noqa: BLE001
            RUNTIME_MANAGED_TABLES = frozenset()
        if table in RUNTIME_MANAGED_TABLES:
            return _result(
                STATUS_NA,
                '表 {0} 为 runtime_managed（DDL 由迁移链拥有，不在 {1} 快照）'.format(
                    table, schema_snapshot_name(BACKEND_SQLITE)),
                runtime_managed=True)
        return _result(
            STATUS_GAP,
            '表 {0} 不在 {1}'.format(
                table, schema_snapshot_name(BACKEND_SQLITE)))
    entries_all = ctx.get('ddl_entries')
    match_mode = str(rule.get('match') or 'exact')
    prefix_columns = list(rule.get('prefix_columns') or [])
    if entries_all is not None:
        entries = entries_all.get(table, [])
        for candidate in candidates:
            scope = identity_entry_matches(
                entries, candidate['fields'], candidate.get('predicate'),
                match=match_mode, prefix_columns=prefix_columns)
            if scope:
                tenant_scoped = scope == 'prefix'
                predicate = candidate.get('predicate')
                detail = 'DDL 唯一约束覆盖 [{0}]{1}（{2}）'.format(
                    ','.join(candidate['fields']),
                    ' predicate=' + str(_predicate_text(predicate)) if predicate else '',
                    'tenant_id 前缀' if tenant_scoped else 'exact')
                return _result(
                    STATUS_PASS, detail, exact=(scope == 'exact'),
                    tenant_scoped_unique=tenant_scoped, match=match_mode)
        return _result(
            STATUS_GAP,
            '声明身份 [{0}] 无 {1} DDL 唯一约束背书（DDL entries={2}）'.format(
                ' | '.join(','.join(c['fields']) for c in candidates),
                match_mode, entries or '无'))
    blobs = blobs_all.get(table, [])
    for candidate in candidates:
        scope = unique_scope_match(
            blobs, candidate['fields'], match=match_mode, prefix_columns=prefix_columns)
        if scope:
            tenant_scoped = scope == 'prefix'
            detail = 'DDL 唯一约束覆盖 [{0}]（{1}）'.format(
                ','.join(candidate['fields']),
                'tenant_id 前缀' if tenant_scoped else 'exact')
            return _result(
                STATUS_PASS, detail, exact=(scope == 'exact'),
                tenant_scoped_unique=tenant_scoped, match=match_mode)
    return _result(
        STATUS_GAP,
        '声明身份 [{0}] 无 {1} DDL 唯一约束背书（DDL uniques={2}）'.format(
            ' | '.join(','.join(c['fields']) for c in candidates),
            match_mode, blobs or '无'))


def _eval_legacy_mirror(ctx: Mapping[str, Any]) -> Dict[str, Any]:
    declared = ctx['declared']
    if not (declared['canonical'] and declared['field_legacy']):
        return _result(STATUS_NA, '非 top+field 镜像')
    baseline_sections = ctx.get('baseline_sections') or {}
    registered = ctx['rel'] in set(baseline_sections.get('legacy_mirror') or ())
    if ctx['tenancy'] != 'tenant':
        detail = 'canonical 与字段级镜像并存（非租户表，不纳入 legacy_mirror 基线）'
    else:
        detail = 'canonical 与字段级镜像并存（{0}）'.format(
            '已登记 legacy_mirror 基线' if registered else '未登记基线')
    return _result(STATUS_GAP, detail, registered=registered)


def _eval_tenancy(ctx: Mapping[str, Any]) -> Dict[str, Any]:
    policy = ctx.get('policy') or {}
    tenancy = ctx['tenancy']
    if ctx.get('is_view') and tenancy != 'tenant':
        non_tenant_cfg = ((policy.get('review') or {}).get('applicability') or {}).get(
            'non_tenant') or {}
        if non_tenant_cfg.get('view_requires_base'):
            binding = view_base_binding(ctx.get('doc'), ctx.get('doc_index'))
            if binding['status'] == STATUS_GAP:
                return _result(STATUS_GAP, '{0}；tenancy={1}'.format(
                    binding['detail'], tenancy))
            return _result(STATUS_PASS, 'tenancy={0}（{1}）'.format(
                tenancy, binding['detail']))
    rule = ((policy.get('ddl_backing') or {}).get(tenancy) or {})
    ddl_desc = str(rule.get('match') or 'not_applicable') \
        if rule.get('required') else 'not_applicable'
    return _result(STATUS_PASS, 'tenancy={0}（形状校验；DDL 唯一={1}）'.format(
        tenancy, ddl_desc))


def _is_field_unique(field: Any) -> bool:
    if isinstance(field, Mapping):
        if field.get('unique') is True:
            return True
        sem = field.get('semantics')
        return isinstance(sem, Mapping) and sem.get('unique') is True
    if getattr(field, 'unique', False) is True:
        return True
    sem = getattr(field, 'semantics', None)
    return getattr(sem, 'unique', False) is True


def _eval_conflict_duplicate(ctx: Mapping[str, Any]) -> Dict[str, Any]:
    declared = ctx['declared']
    conflict = declared['conflict_key']
    if not conflict:
        return _result(STATUS_NA, '无 import_export.conflict_key')
    policy = ctx.get('policy') or {}
    cfg = policy.get('conflict_key') or {}
    field_map = _field_map(ctx.get('doc') or {})
    missing = [fid for fid in conflict if fid not in field_map]
    if missing:
        return _result(STATUS_GAP,
                       'conflict_key 引用不存在字段: {0}'.format(','.join(missing)))
    canonical = declared.get('canonical') or []
    if canonical and cfg.get('must_differ_from_canonical', True):
        if sorted(conflict) == sorted(canonical):
            return _result(
                STATUS_GAP,
                'conflict_key 与 canonical 列集合完全重复: {0}'.format(','.join(conflict)))
    return _result(STATUS_PASS, 'conflict_key 与 canonical 不重复')


def _eval_duplicate_uniqueness(ctx: Mapping[str, Any]) -> Dict[str, Any]:
    """[tenant-bo M5] 基于 UniqueConstraintPlan 的重复唯一性判定（fail-closed）。

    field.unique / 显式唯一索引若与唯一身份组精确对应，统一为 plan 的 DDL 落点 hint
    （resolved_hints，不构成第二身份语义）；非精确对应且未入基线的残余冲突 → GAP。
    """
    if ctx.get('is_view') or ctx.get('object_kind') != 'bo_table':
        return _result(STATUS_NA, '视图/元配置对象不适用')
    from meta.core.unique_constraint_plan import build_unique_plan, duplicate_baseline

    policy = ctx.get('policy') or {}
    plan = build_unique_plan(
        ctx.get('doc'), policy=policy, tenancy=ctx.get('tenancy'))
    if not plan['constraints']:
        return _result(STATUS_NA, '无身份唯一组，跳过重复唯一性审计')
    conflicts = list(plan.get('conflicts') or [])
    baseline, issues = duplicate_baseline(
        ctx.get('root'), policy=policy, today=ctx.get('today'))
    live_keys = set()
    for item in conflicts:
        if item.get('kind') == 'field_unique':
            live_keys.add('{0}::field_unique::{1}'.format(
                plan.get('object'), item.get('field')))
        else:
            live_keys.add('{0}::unique_index::{1}'.format(
                plan.get('object'), ','.join(item.get('fields') or [])))
    unbaselined = sorted(live_keys - baseline)
    resolved_field = sum(
        1 for item in plan.get('resolved_hints') or [] if item.get('kind') == 'field_unique')
    resolved_index = sum(
        1 for item in plan.get('resolved_hints') or [] if item.get('kind') == 'unique_index')
    field_total = resolved_field + sum(
        1 for item in conflicts if item.get('kind') == 'field_unique')
    index_total = resolved_index + sum(
        1 for item in conflicts if item.get('kind') == 'unique_index')
    extras = {
        'field_unique_overlap': field_total,
        'index_overlap': index_total,
        'hint_landing': plan.get('overlap_hint_count', 0),
        'duplicate_uniqueness': len(unbaselined),
    }
    if issues:
        return _result(STATUS_GAP, 'duplicate_uniqueness 基线错误: {0}'.format(
            '; '.join(issues)), **extras)
    if unbaselined:
        return _result(
            STATUS_GAP,
            '重复唯一性残余冲突（未入基线）: {0}'.format(', '.join(unbaselined)),
            **extras)
    return _result(
        STATUS_PASS,
        'hint_landing={0}（field_unique={1} unique_index={2}）; '
        'duplicate_uniqueness=0'.format(
            plan.get('overlap_hint_count', 0), resolved_field, resolved_index),
        **extras)


def _eval_unique_plan(ctx: Mapping[str, Any]) -> Dict[str, Any]:
    """[tenant-bo M5] identity.unique_plan：plan 身份唯一约束 ↔ DDL 对账（只读投影）。"""
    if ctx.get('is_view') or ctx.get('object_kind') != 'bo_table':
        return _result(STATUS_NA, '视图/元配置对象不适用')
    from meta.core.unique_constraint_plan import build_unique_plan, parity_gaps

    policy = ctx.get('policy') or {}
    plan = build_unique_plan(
        ctx.get('doc'), policy=policy, tenancy=ctx.get('tenancy'))
    if not plan['constraints']:
        return _result(STATUS_NA, '无身份唯一约束计划')
    gaps = parity_gaps(
        plan, ctx.get('ddl_entries'), ctx.get('ddl_tables'), policy)
    extras = {
        'planned_constraints': len(plan['constraints']),
        'parity_gap_count': len(gaps),
    }
    if gaps:
        exc = _exception_for(
            ctx.get('exceptions'), ctx.get('object_id'), ctx.get('table'),
            ctx.get('tenancy'), 'identity.ddl_backing')
        if exc is not None:
            return _result(
                STATUS_PASS,
                'plan parity 由 identity.ddl_backing 例外覆盖（{0}）'.format(
                    exc.get('reason') or ''), **extras)
        return _result(
            STATUS_GAP,
            'plan ↔ DDL parity 不一致: {0}'.format(
                '; '.join(item.get('detail', '') for item in gaps[:3])),
            **extras)
    return _result(
        STATUS_PASS,
        'plan constraints={0} parity_gap=0'.format(len(plan['constraints'])),
        **extras)


_TOKEN_EVALUATORS = {
    'identity.canonical_shape': _eval_canonical_shape,
    'identity.canonical_declared': _eval_canonical_declared,
    'identity.alt_keys': _eval_alt_keys,
    'identity.field_legacy': _eval_field_legacy,
    'identity.conflict_excluded': _eval_conflict_excluded,
    'identity.resolver_groups': _eval_resolver_groups,
    'identity.consistency': _eval_consistency,
    'identity.ddl_backing': _eval_ddl_backing,
    'identity.legacy_mirror': _eval_legacy_mirror,
    'identity.tenancy': _eval_tenancy,
    'identity.conflict_duplicate': _eval_conflict_duplicate,
    'identity.duplicate_uniqueness': _eval_duplicate_uniqueness,
    'identity.unique_plan': _eval_unique_plan,
}

# 描述符集中绑定 token → 评估器
model.register_token_evaluators(_TOKEN_EVALUATORS)


# ── 审视模型（投影 + 审视：--review / --gate 共用同一结果）───────────────────

def _is_table_doc(doc: Mapping[str, Any]) -> bool:
    return bool(doc.get('table_name')) and not tenancy_core.is_view_object(doc)


def _is_view_doc(doc: Mapping[str, Any]) -> bool:
    # 与 MDL-06 同口径：object_type=view 或 is_view=true（视图无索引）
    return tenancy_core.is_view_object(doc)


def _required_applicability(doc: Mapping[str, Any], category: str,
                            policy: Mapping[str, Any], tenancy: str,
                            object_kind: str) -> bool:
    """适用性由 policy.review.applicability + tenancy/object_kind 驱动（无硬编码分支）。"""
    applicability = ((policy.get('review') or {}).get('applicability') or {})
    binding = identity_binding(doc, policy)['mode']
    if binding != 'ddl':
        return False
    if tenancy == 'tenant':
        cfg = applicability.get('tenant') or {}
        required = cfg.get('required') or {}
        not_required = set(cfg.get('not_required_categories') or [])
        if category in not_required:
            return False
        has_profile = isinstance(doc.get('master_data_profile'), Mapping)
        if has_profile and required.get('has_master_data_profile'):
            return True
        return category in set(required.get('categories') or [])
    cfg = applicability.get('non_tenant') or {}
    if not cfg.get('enabled'):
        return False
    if object_kind in set(cfg.get('exclude_object_kinds') or []):
        return False
    if category in set(cfg.get('exclude_categories') or []):
        return False
    return bool(cfg.get('require_identity'))


def evaluate_object(rel: str, doc: Mapping[str, Any], *,
                    policy: Mapping[str, Any],
                    baseline_sections: Optional[Mapping[str, Any]] = None,
                    ddl_blobs: Optional[Mapping[str, List[str]]] = None,
                    ddl_tables: Optional[set] = None,
                    ddl_entries: Optional[Mapping[str, List[Dict[str, Any]]]] = None,
                    exceptions: Optional[Sequence[Mapping[str, Any]]] = None,
                    doc_index: Optional[Mapping[str, Any]] = None,
                    root: Optional[Path] = None, today: Optional[_dt.date] = None
                    ) -> Dict[str, Any]:
    """对单个对象计算 declarations / groups / checks / status / evidence。"""
    oid = str(doc.get('id') or '')
    table = str(doc.get('table_name') or '')
    tenancy = resolve_object_tenancy(doc)
    object_kind = tenancy_core.derive_object_kind(doc)
    category = str((doc.get('semantics') or {}).get('category') or '') \
        if isinstance(doc.get('semantics'), Mapping) else ''
    profile = declaration_profile(doc)
    groups_all = resolve_identity_groups(doc, policy=policy)
    groups_unique = resolve_identity_groups(doc, unique_only=True, policy=policy)
    shape_issues = validate_canonical_declaration(doc, source=rel)
    required = _required_applicability(doc, category, policy, tenancy, object_kind)
    is_view = _is_view_doc(doc)

    ctx: Dict[str, Any] = {
        'rel': rel,
        'doc': doc,
        'object_id': oid,
        'table': table,
        'tenancy': tenancy,
        'object_kind': object_kind,
        'is_view': is_view,
        'category': category,
        'declared': profile,
        'groups_all': groups_all,
        'groups_unique': groups_unique,
        'shape_issues': shape_issues,
        'applicability_required': required,
        'baseline_sections': dict(baseline_sections or {}),
        'ddl_blobs': ddl_blobs,
        'ddl_tables': ddl_tables or set(),
        'ddl_entries': ddl_entries,
        'policy': policy,
        'doc_index': doc_index,
        'exceptions': exceptions or [],
        'root': root,
        'today': today,
    }

    checks: List[Dict[str, Any]] = []
    for token in model.EVIDENCE_TOKENS:
        evaluator = model.TOKEN_EVALUATORS.get(token)
        if evaluator is None:
            raise IdentityPolicyError('token {0} 未绑定评估器'.format(token))
        result = evaluator(ctx)
        if result['status'] == STATUS_GAP and exceptions:
            exc = _exception_for(exceptions, oid, table, tenancy, token)
            if exc is not None:
                result = dict(result)
                result['status'] = STATUS_WAIVED
                result['detail'] = '{0} [waived: {1}; owner={2}; expires_on={3}]'.format(
                    result.get('detail', ''), exc.get('reason') or '',
                    exc.get('owner') or '', exc.get('expires_on') or '')
                result['exception'] = dict(exc)
        entry = {'token': token, 'status': result['status'],
                 'detail': result.get('detail', '')}
        for extra_key, extra_value in result.items():
            if extra_key in ('status', 'detail'):
                continue
            entry[extra_key] = extra_value
        checks.append(entry)

    gate_cfg = policy.get('gate') or {}
    error_tokens = set(gate_cfg.get('error_tokens') or [])
    if object_kind == 'meta_config':
        overall = STATUS_NA
        applicability = {'required': False, 'reason': 'meta_config'}
    elif is_view or not _is_table_doc(doc):
        overall = STATUS_NA
        applicability = {'required': False, 'reason': 'view_alias' if is_view else 'non_table'}
    else:
        gate_gap = any(
            check['status'] == STATUS_GAP and check['token'] in error_tokens
            for check in checks)
        any_waived = any(check['status'] == STATUS_WAIVED for check in checks)
        if gate_gap:
            overall = STATUS_GAP
        elif any_waived:
            overall = STATUS_WAIVED
        else:
            overall = STATUS_PASS
        if tenancy == 'tenant':
            reason = 'master_data_profile' if (
                required and isinstance(doc.get('master_data_profile'), Mapping)) \
                else ('category' if required else 'optional')
        else:
            reason = 'non_tenant_identity' if required else 'non_tenant_baseline'
        applicability = {'required': bool(required), 'reason': reason}

    fired_tokens = [check['token'] for check in checks
                    if check['status'] in (STATUS_PASS, STATUS_GAP, STATUS_WAIVED)]
    domain = ''
    profile_block = doc.get('master_data_profile')
    if isinstance(profile_block, Mapping):
        domain = str(profile_block.get('domain') or '')
    return {
        'object': oid,
        'table': table,
        'file': rel,
        'tenancy': tenancy,
        'object_kind': object_kind,
        'category': category,
        'domain': domain,
        'is_view': is_view,
        'applicability': applicability,
        'declarations': profile,
        'resolver_groups': groups_all,
        'resolver_unique_groups': groups_unique,
        'legacy_class': legacy_classification(profile),
        'checks': checks,
        'status': overall,
        'evidence_tokens': fired_tokens,
    }


def build_review(root: Optional[Path] = None, *,
                 today: Optional[_dt.date] = None) -> Dict[str, Any]:
    """构建审视投影（默认只读、不落文件；输出供 --review/--gate/BM-6 引用）。"""
    base = Path(root) if root is not None else DEFAULT_ROOT
    policy = load_policy(base)
    baseline, baseline_issues = load_legacy_baseline(
        base, policy=policy, today=today)
    exceptions, exception_issues = load_identity_exceptions(
        base, policy=policy, today=today)
    ddl_entries, ddl_tables = load_ddl_unique_constraints(base)
    ddl_blobs = (_entries_to_blobs(ddl_entries)
                 if ddl_entries is not None else None)
    doc_list = list(iter_schema_documents(base))
    doc_by_rel = {rel: doc for rel, doc in doc_list}
    doc_index = {str(doc.get('id')): doc for _rel, doc in doc_list if doc.get('id')}

    objects: List[Dict[str, Any]] = []
    live_legacy: Dict[str, List[str]] = {'field_only': [], 'legacy_mirror': []}
    for rel, doc in doc_list:
        record = evaluate_object(
            rel, doc, policy=policy,
            baseline_sections=baseline.get('sections'),
            ddl_blobs=ddl_blobs, ddl_tables=ddl_tables,
            ddl_entries=ddl_entries,
            exceptions=exceptions, doc_index=doc_index,
            root=base, today=today)
        objects.append(record)
        if (record['legacy_class'] in live_legacy
                and record['tenancy'] == 'tenant'
                and _is_table_doc(doc) and not record['is_view']):
            live_legacy[record['legacy_class']].append(rel)

    ratchet_issues = check_legacy_ratchet(live_legacy, baseline, policy)
    exception_issues = list(exception_issues) + validate_exception_staleness(
        exceptions, objects, policy)

    def _baseline_table(item: Mapping[str, Any]) -> bool:
        """覆盖口径：tenant 保持 §11 精确表集合（546）；非租户按 object_kind=bo_table。"""
        if not item.get('table'):
            return False
        if item['tenancy'] == 'tenant':
            doc = doc_by_rel.get(item['file']) or {}
            return str(doc.get('object_type') or '').strip().lower() != 'view'
        return item.get('object_kind') == 'bo_table'

    # 汇总（tenant 视角基线保持 §11 口径不变）
    tenant_non_view = [
        item for item in objects
        if item['tenancy'] == 'tenant' and _baseline_table(item)]
    declarations_counts = {
        'tenant_non_view_tables': len(tenant_non_view),
        'canonical_declared': 0,
        'top_only': 0,
        'legacy_mirror': 0,
        'field_only': 0,
        'alt_only': 0,
        'conflict_only': 0,
        'no_declaration': 0,
        'combinations': {},
    }
    for item in tenant_non_view:
        declared = item['declarations']
        canonical = bool(declared['canonical'])
        field = bool(declared['field_legacy'])
        alt = bool(declared['alternative_keys'])
        conflict = bool(declared['conflict_key'])
        service_bound = (declared.get('identity_binding') or 'ddl') != 'ddl'
        key_parts = []
        if canonical:
            key_parts.append('canonical')
            declarations_counts['canonical_declared'] += 1
        if field:
            key_parts.append('field')
        if alt:
            key_parts.append('alt')
        if conflict:
            key_parts.append('ck')
        if service_bound:
            key_parts.append('binding')
        combo = '+'.join(key_parts) if key_parts else 'none'
        combos = declarations_counts['combinations']
        combos[combo] = combos.get(combo, 0) + 1
        if not key_parts:
            declarations_counts['no_declaration'] += 1
        elif canonical and not field and not alt and not conflict:
            declarations_counts['top_only'] += 1
        if canonical and field:
            declarations_counts['legacy_mirror'] += 1
        if field and not canonical and not alt and not conflict:
            declarations_counts['field_only'] += 1
        if alt and not canonical and not field and not conflict:
            declarations_counts['alt_only'] += 1
        if conflict and not canonical and not field and not alt:
            declarations_counts['conflict_only'] += 1

    status_counts: Dict[str, int] = {}
    token_status: Dict[str, Dict[str, int]] = {}
    by_category: Dict[str, Dict[str, int]] = {}
    by_domain: Dict[str, Dict[str, int]] = {}
    for item in objects:
        status_counts[item['status']] = status_counts.get(item['status'], 0) + 1
        cat = item['category'] or 'unknown'
        by_category.setdefault(cat, {})[item['status']] = \
            by_category.setdefault(cat, {}).get(item['status'], 0) + 1
        dom = item['domain'] or 'unassigned'
        by_domain.setdefault(dom, {})[item['status']] = \
            by_domain.setdefault(dom, {}).get(item['status'], 0) + 1
        for check in item['checks']:
            bucket = token_status.setdefault(check['token'], {})
            bucket[check['status']] = bucket.get(check['status'], 0) + 1

    consistency_gaps = [
        {'object': item['object'], 'file': item['file'],
         'detail': next(c['detail'] for c in item['checks']
                        if c['token'] == 'identity.consistency')}
        for item in objects
        if any(c['token'] == 'identity.consistency' and c['status'] == STATUS_GAP
               for c in item['checks'])
    ]
    baseline_sections = baseline.get('sections') or {}
    legacy_summary = {
        'field_only_remaining': len(live_legacy['field_only']),
        'legacy_mirror_remaining': len(live_legacy['legacy_mirror']),
        'baseline_field_only': len(baseline_sections.get('field_only') or []),
        'baseline_legacy_mirror': len(baseline_sections.get('legacy_mirror') or []),
        'baseline_present': bool(baseline.get('present')),
        'ratchet_issues': len(ratchet_issues),
    }

    # ── N4：平台/非租户层身份覆盖（按 tenancy 分桶 + 无声明/视图别名 ratchet）──
    tenancy_policy = tenancy_core.load_tenancy_policy(base)
    states = list(tenancy_policy['states'])
    non_tenant_cfg = (((policy.get('review') or {}).get('applicability') or {})
                      .get('non_tenant') or {})

    def _check_gap(item: Mapping[str, Any], token: str) -> bool:
        return any(c['token'] == token and c['status'] == STATUS_GAP
                   for c in item['checks'])

    def _identity_exception_waived(item: Mapping[str, Any]) -> bool:
        return any(c['token'] == 'identity.canonical_declared'
                   and c['status'] == STATUS_WAIVED for c in item['checks'])

    excluded_categories = set(non_tenant_cfg.get('exclude_categories') or [])
    by_tenancy: Dict[str, Dict[str, Any]] = {}
    for state in states:
        state_objs = [item for item in objects if item['tenancy'] == state]
        state_tables = [item for item in state_objs if _baseline_table(item)]
        identity_declared = [
            item for item in state_tables
            if item['declarations']['canonical']
            or item['declarations']['alternative_keys']
            or (item['declarations'].get('identity_binding') or 'ddl') != 'ddl']
        no_decl_raw = [
            item for item in state_tables
            if not (state != 'tenant' and item.get('category') in excluded_categories)
            and not (item['declarations']['canonical']
                     or item['declarations']['alternative_keys']
                     or item['declarations']['field_legacy']
                     or (item['declarations'].get('identity_binding') or 'ddl') != 'ddl')]
        no_decl_objs = [item for item in no_decl_raw
                        if not _identity_exception_waived(item)]
        state_statuses: Dict[str, int] = {}
        for item in state_objs:
            state_statuses[item['status']] = state_statuses.get(item['status'], 0) + 1
        by_tenancy[state] = {
            'objects': len(state_objs),
            'non_view_tables': len(state_tables),
            'canonical_declared': sum(
                1 for item in state_tables if item['declarations']['canonical']),
            'identity_declared': len(identity_declared),
            'no_declaration': len(no_decl_objs),
            'no_declaration_waived': len(no_decl_raw) - len(no_decl_objs),
            'no_declaration_objects': [item['object'] for item in no_decl_objs],
            'consistency_gap': sum(
                1 for item in state_objs if _check_gap(item, 'identity.consistency')),
            'ddl_backing_gap': sum(
                1 for item in state_objs if _check_gap(item, 'identity.ddl_backing')),
            'statuses': state_statuses,
        }

    non_tenant_tables = [
        item for item in objects
        if item['tenancy'] != 'tenant' and item['object_kind'] == 'bo_table'
        and item['table']]
    non_tenant_declared = [
        item for item in non_tenant_tables
        if item['declarations']['canonical'] or item['declarations']['alternative_keys']
        or (item['declarations'].get('identity_binding') or 'ddl') != 'ddl']
    non_tenant_no_decl_raw = [
        item for item in non_tenant_tables
        if item.get('category') not in excluded_categories
        and not (item['declarations']['canonical']
                 or item['declarations']['alternative_keys']
                 or item['declarations']['field_legacy']
                 or (item['declarations'].get('identity_binding') or 'ddl') != 'ddl')]
    non_tenant_no_decl = [item for item in non_tenant_no_decl_raw
                          if not _identity_exception_waived(item)]
    non_tenant_no_decl_waived = [
        item for item in non_tenant_no_decl_raw
        if _identity_exception_waived(item)]
    non_tenant_views = [
        item for item in objects
        if item['tenancy'] != 'tenant' and item['is_view']]
    view_alias_detail = []
    view_without_base = []
    for item in non_tenant_views:
        binding = view_base_binding(doc_by_rel.get(item['file'], {}), doc_index)
        view_alias_detail.append({
            'object': item['object'], 'table': item['table'],
            'status': binding['status'], 'detail': binding['detail'],
            'base': binding.get('base') or '',
        })
        if binding['status'] == STATUS_GAP:
            view_without_base.append(item['object'])

    baseline_no_decl = int(non_tenant_cfg.get('no_declaration_baseline') or 0)
    baseline_view = int(non_tenant_cfg.get('view_alias_baseline') or 0)
    non_tenant_ratchet_issues: List[DeclarationIssue] = []
    if len(non_tenant_no_decl) > baseline_no_decl:
        non_tenant_ratchet_issues.append(DeclarationIssue(
            level=ERROR, path=model.POLICY_PATH,
            message='非租户无身份声明对象超出基线（{0} > {1}；只减不增）: {2}'.format(
                len(non_tenant_no_decl), baseline_no_decl,
                [item['object'] for item in non_tenant_no_decl]),
            key='identity_no_declaration_ratchet', suggestion='',
            source=model.POLICY_PATH))
    if len(view_without_base) > baseline_view:
        non_tenant_ratchet_issues.append(DeclarationIssue(
            level=ERROR, path=model.POLICY_PATH,
            message='非租户视图别名缺基对象绑定超出基线（{0} > {1}；只减不增）: {2}'.format(
                len(view_without_base), baseline_view, view_without_base),
            key='identity_view_alias_ratchet', suggestion='',
            source=model.POLICY_PATH))

    active_exceptions: List[Dict[str, Any]] = []
    seen_exc = set()
    for item in objects:
        for check in item['checks']:
            if check['status'] == STATUS_WAIVED and check.get('exception'):
                exc = check['exception']
                key = (exc.get('rule'), exc.get('object'))
                if key in seen_exc:
                    continue
                seen_exc.add(key)
                active_exceptions.append(dict(exc))

    n5 = {
        'planned_constraints': sum(
            int(c.get('planned_constraints') or 0)
            for item in objects for c in item['checks']
            if c['token'] == 'identity.unique_plan'),
        'parity_gap': sum(
            1 for item in objects for c in item['checks']
            if c['token'] == 'identity.unique_plan' and c['status'] == STATUS_GAP),
        'parity_waived': sum(
            1 for item in objects for c in item['checks']
            if c['token'] == 'identity.unique_plan' and c['status'] == STATUS_WAIVED),
        'hint_landing': sum(
            int(c.get('hint_landing') or 0)
            for item in objects for c in item['checks']
            if c['token'] == 'identity.duplicate_uniqueness'),
        'duplicate_uniqueness_gap': sum(
            1 for item in objects for c in item['checks']
            if c['token'] == 'identity.duplicate_uniqueness' and c['status'] == STATUS_GAP),
        'duplicate_uniqueness_total': sum(
            int(c.get('duplicate_uniqueness') or 0)
            for item in objects for c in item['checks']
            if c['token'] == 'identity.duplicate_uniqueness'),
    }

    n4 = {
        'by_tenancy': by_tenancy,
        'non_view_tables_reviewed': sum(
            bucket['non_view_tables'] for bucket in by_tenancy.values()),
        'view_aliases_reviewed': len(non_tenant_views),
        'view_aliases': view_alias_detail,
        'view_alias_without_base': len(view_without_base),
        'view_alias_baseline': baseline_view,
        'meta_config_not_applicable': sum(
            1 for item in objects
            if item['object_kind'] == 'meta_config' and not item['table']),
        'no_declaration': {
            'count': len(non_tenant_no_decl),
            'total_without_identity': len(non_tenant_no_decl_raw),
            'waived_by_exception': len(non_tenant_no_decl_waived),
            'baseline': baseline_no_decl,
            'objects': [item['object'] for item in non_tenant_no_decl],
            'waived_objects': [item['object'] for item in non_tenant_no_decl_waived],
            'by_tenancy': {
                state: sum(1 for item in non_tenant_no_decl if item['tenancy'] == state)
                for state in states if state != 'tenant'
            },
        },
        'declared_objects': len(non_tenant_declared),
        'consistency_gap': sum(
            1 for item in non_tenant_declared if _check_gap(item, 'identity.consistency')),
        'ddl_backing_gap': sum(
            1 for item in non_tenant_declared if _check_gap(item, 'identity.ddl_backing')),
        'active_exceptions': active_exceptions,
        'exception_issues': len(exception_issues),
    }

    summary = {
        'objects': len(objects),
        'declarations': declarations_counts,
        'statuses': status_counts,
        'token_statuses': token_status,
        'by_category': by_category,
        'by_domain': by_domain,
        'by_tenancy': by_tenancy,
        'legacy': legacy_summary,
        'consistency': {
            'pass': token_status.get('identity.consistency', {}).get(STATUS_PASS, 0),
            'gap': len(consistency_gaps),
            'waived': token_status.get('identity.consistency', {}).get(STATUS_WAIVED, 0),
        },
        'exceptions': {
            'active': len(active_exceptions),
            'issues': len(exception_issues),
        },
    }
    baseline_info = {
        'file': baseline.get('file'),
        'present': bool(baseline.get('present')),
        'sections': {key: list(values)
                     for key, values in baseline_sections.items()},
        'issues': [issue.message for issue in baseline_issues],
    }
    return {
        'policy_version': policy.get('version'),
        'root': str(base),
        'policy_file': model.POLICY_PATH,
        'objects': objects,
        'summary': summary,
        'baseline': baseline_info,
        'ratchet_issues': [issue.message for issue in ratchet_issues],
        'non_tenant_ratchet_issues': [issue.message for issue in non_tenant_ratchet_issues],
        'exception_issues': [issue.message for issue in exception_issues],
        'consistency_gaps': consistency_gaps,
        'bm6': {
            'spec_ref': 'docs/specs/spec-tenant-bo-generalization-2026-12-24.md §9/§10/§12',
            'tokens': list(model.EVIDENCE_TOKENS),
            'N2_identity_coverage': {
                'objects_reviewed': len(objects),
                'canonical_declared': declarations_counts['canonical_declared'],
                'consistency_pass': len(tenant_non_view) - len(consistency_gaps),
                'consistency_gap': len(consistency_gaps),
            },
            'N3_legacy_convergence': legacy_summary,
            'N4_platform_identity': n4,
            'N5_unique_plan': n5,
        },
    }


def evaluate_gate(root: Optional[Path] = None, *,
                  today: Optional[_dt.date] = None) -> Dict[str, Any]:
    """门禁判定：策略/基线/例外元数据 + legacy/非租户 ratchet + error_tokens gap。"""
    base = Path(root) if root is not None else DEFAULT_ROOT
    try:
        review = build_review(base, today=today)
    except IdentityPolicyError as exc:
        return {'ok': False, 'errors': [
            {'kind': 'policy', 'message': str(exc)}], 'summary': {}}
    policy = load_policy(base)
    error_tokens = set((policy.get('gate') or {}).get('error_tokens') or [])
    errors: List[Dict[str, Any]] = []
    for message in review['baseline'].get('issues') or []:
        errors.append({'kind': 'baseline_meta', 'message': message})
    for message in review.get('ratchet_issues') or []:
        errors.append({'kind': 'legacy_ratchet', 'message': message})
    for message in review.get('non_tenant_ratchet_issues') or []:
        errors.append({'kind': 'non_tenant_ratchet', 'message': message})
    for message in review.get('exception_issues') or []:
        errors.append({'kind': 'exception_meta', 'message': message})
    for item in review['objects']:
        for check in item['checks']:
            if check['token'] in error_tokens and check['status'] == STATUS_GAP:
                errors.append({
                    'kind': 'identity_gap',
                    'object': item['object'],
                    'file': item['file'],
                    'token': check['token'],
                    'message': check.get('detail', ''),
                })
    return {
        'ok': not errors,
        'errors': errors,
        'summary': review['summary'],
        'bm6': review['bm6'],
    }
