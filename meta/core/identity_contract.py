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
from meta.core.declaration_schema import DeclarationError, DeclarationIssue, ERROR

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
    for section in ('declaration', 'resolver', 'tenancy',
                    'legacy_baselines', 'review', 'gate'):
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
    for waiver in payload['review'].get('waivers') or []:
        if not isinstance(waiver, Mapping):
            raise IdentityPolicyError('身份策略 review.waivers 项必须是映射: {0}'.format(where))
        token = waiver.get('token')
        if token and token not in tokens:
            raise IdentityPolicyError(
                '身份策略 waiver 引用未注册 token {0!r}: {1}'.format(token, where))
        if not str(waiver.get('object') or '').strip():
            raise IdentityPolicyError('身份策略 waiver 缺少 object: {0}'.format(where))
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


def alternative_key_declarations(target: Any) -> List[Dict[str, Any]]:
    """alternative_keys 声明（原始顺序，primary 标记保留）。"""
    raw = target.get('alternative_keys') if isinstance(target, Mapping) \
        else getattr(target, 'alternative_keys', None)
    result: List[Dict[str, Any]] = []
    for key in list(raw or []):
        if isinstance(key, Mapping):
            result.append({
                'id': str(key.get('id') or ''),
                'fields': [str(item) for item in (key.get('fields') or [])],
                'unique': bool(key.get('unique', True)),
                'lookup': bool(key.get('lookup', False)),
                'primary': bool(key.get('primary', False)),
            })
        else:
            result.append({
                'id': str(getattr(key, 'id', '') or ''),
                'fields': [str(item) for item in (getattr(key, 'fields', None) or [])],
                'unique': bool(getattr(key, 'unique', True)),
                'lookup': bool(getattr(key, 'lookup', False)),
                'primary': bool(getattr(key, 'primary', False)),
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
    return {
        'canonical': list(canonical),
        'field_legacy': list(legacy_fields),
        'alternative_keys': alternatives,
        'conflict_key': list(conflict),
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


def _dedupe_groups(groups: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    deduped: List[Dict[str, Any]] = []
    positions: Dict[Tuple[str, ...], int] = {}
    for group in groups:
        field_ids = tuple(group['fields'])
        position = positions.get(field_ids)
        if position is None:
            positions[field_ids] = len(deduped)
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
        dominated = any(
            own < set(other['fields'])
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
    raw = semantics.get('business_key')
    if raw is None or raw is False or raw == '' or raw == [] or raw == ():
        return []

    oid = str(target.get('id') or '')
    table = str(target.get('table_name') or oid or '')

    def _issue(path: str, message: str, suggestion: str = '') -> DeclarationIssue:
        return DeclarationIssue(
            level=ERROR, path=path, message=message, key='business_key',
            suggestion=suggestion, source=source)

    if not isinstance(raw, list) or not raw or not all(
            isinstance(item, str) and item.strip() for item in raw):
        return [_issue(
            'semantics.business_key.shape',
            '表 %s 的 semantics.business_key 声明形状非法'
            '（应为非空字段 id 列表，实际: %r）' % (table, raw),
            '改为非空 list[str]，如 business_key: [code]')]

    columns = [item.strip() for item in raw]
    field_map = _field_map(target)
    issues: List[DeclarationIssue] = []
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


def load_ddl_unique_index(root: Optional[Path] = None
                          ) -> Tuple[Optional[Dict[str, List[str]]], Optional[set]]:
    """解析 generated_schema.sql 的唯一约束（内联 UNIQUE + CREATE UNIQUE INDEX）。"""
    base = Path(root) if root is not None else DEFAULT_ROOT
    path = base / 'meta' / 'schemas' / 'generated_schema.sql'
    if not path.is_file():
        return None, None
    text = path.read_text(encoding='utf-8')
    try:
        from meta.core import schema_generator
    except Exception:  # noqa: BLE001
        return None, None
    unique_blobs: Dict[str, List[str]] = {}
    ddl_tables = set()
    for table, body in schema_generator.iter_create_table_blocks(text):
        name = table.lower()
        ddl_tables.add(name)
        for part in schema_generator.split_top_level(body):
            match = _INLINE_UNIQUE_RE.match(part.strip())
            if match:
                unique_blobs.setdefault(name, []).append(match.group(1).lower())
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
        unique_blobs.setdefault(table, []).append(text[start:pos - 1].lower())
    return unique_blobs, ddl_tables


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
        tokens = [tok for tok in re.findall(r'[a-z_][a-z0-9_]*', blob)
                  if tok != 'tenant_id']
        if sorted(tokens) == sorted(need):
            return True
    return False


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


def _eval_ddl_backing(ctx: Mapping[str, Any]) -> Dict[str, Any]:
    canonical = ctx['declared']['canonical']
    if ctx.get('is_view') or ctx['tenancy'] != 'tenant' or not canonical:
        return _result(STATUS_NA, '视图/非租户表或未声明 canonical')
    blobs_all = ctx.get('ddl_blobs')
    if blobs_all is None:
        return _result(STATUS_GAP, 'generated_schema.sql 缺失，无法确认租户内唯一约束')
    table = str(ctx['table'] or '').lower()
    ddl_tables = ctx.get('ddl_tables') or set()
    if table not in ddl_tables:
        return _result(STATUS_GAP, '表 {0} 不在 generated_schema.sql'.format(table))
    blobs = blobs_all.get(table, [])
    covered = has_tenant_unique(blobs, canonical)
    exact = _tenant_unique_exact(blobs, canonical) if covered else False
    if not covered:
        return _result(
            STATUS_GAP,
            'canonical=[{0}] 无含 tenant_id 的 DDL 唯一约束支撑'.format(
                ','.join(canonical)))
    return _result(
        STATUS_PASS,
        'DDL 租户内唯一覆盖 canonical=[{0}]（{1}）'.format(
            ','.join(canonical), 'exact' if exact else 'superset'),
        exact=exact)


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
    return _result(STATUS_PASS, 'tenancy={0}（形状校验；DDL 唯一={1}）'.format(
        ctx['tenancy'], 'required' if ctx['tenancy'] == 'tenant' else 'not_applicable'))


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
}

# 描述符集中绑定 token → 评估器
model.register_token_evaluators(_TOKEN_EVALUATORS)


# ── 审视模型（投影 + 审视：--review / --gate 共用同一结果）───────────────────

def _tenancy_kind(doc: Mapping[str, Any]) -> str:
    raw = str(doc.get('tenancy') or 'tenant').strip().lower()
    if raw in ('platform', 'shared'):
        return raw
    if raw == 'exempt':
        return 'exempt'
    if raw == 'tenant':
        return 'tenant'
    return raw


def _is_table_doc(doc: Mapping[str, Any]) -> bool:
    return bool(doc.get('table_name')) and not bool(doc.get('is_view'))


def _is_view_doc(doc: Mapping[str, Any]) -> bool:
    # 与 MDL-06 同口径：object_type=view（视图无索引；view_definition 字段非判断依据）
    return str(doc.get('object_type') or '').strip().lower() == 'view'


def _required_applicability(doc: Mapping[str, Any], category: str,
                            policy: Mapping[str, Any]) -> bool:
    applicability = ((policy.get('review') or {}).get('applicability') or {})
    required = applicability.get('required') or {}
    not_required = set(applicability.get('not_required_categories') or [])
    if category in not_required:
        return False
    has_profile = isinstance(doc.get('master_data_profile'), Mapping)
    if has_profile and required.get('has_master_data_profile'):
        return True
    return category in set(required.get('categories') or [])


def _waiver_for(object_id: str, table: str, token: str,
                policy: Mapping[str, Any]) -> Optional[Mapping[str, Any]]:
    for waiver in ((policy.get('review') or {}).get('waivers') or []):
        if not isinstance(waiver, Mapping):
            continue
        if waiver.get('token') != token:
            continue
        target = str(waiver.get('object') or '')
        if target and target in (object_id, table):
            return waiver
    return None


def evaluate_object(rel: str, doc: Mapping[str, Any], *,
                    policy: Mapping[str, Any],
                    baseline_sections: Optional[Mapping[str, Any]] = None,
                    ddl_blobs: Optional[Mapping[str, List[str]]] = None,
                    ddl_tables: Optional[set] = None) -> Dict[str, Any]:
    """对单个对象计算 declarations / groups / checks / status / evidence。"""
    oid = str(doc.get('id') or '')
    table = str(doc.get('table_name') or '')
    tenancy = _tenancy_kind(doc)
    category = str((doc.get('semantics') or {}).get('category') or '') \
        if isinstance(doc.get('semantics'), Mapping) else ''
    profile = declaration_profile(doc)
    groups_all = resolve_identity_groups(doc, policy=policy)
    groups_unique = resolve_identity_groups(doc, unique_only=True, policy=policy)
    shape_issues = validate_canonical_declaration(doc, source=rel)
    required = _required_applicability(doc, category, policy)
    is_view = _is_view_doc(doc)

    ctx: Dict[str, Any] = {
        'rel': rel,
        'doc': doc,
        'object_id': oid,
        'table': table,
        'tenancy': tenancy,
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
        'policy': policy,
    }

    checks: List[Dict[str, Any]] = []
    for token in model.EVIDENCE_TOKENS:
        evaluator = model.TOKEN_EVALUATORS.get(token)
        if evaluator is None:
            raise IdentityPolicyError('token {0} 未绑定评估器'.format(token))
        result = evaluator(ctx)
        if result['status'] == STATUS_GAP:
            waiver = _waiver_for(oid, table, token, policy)
            if waiver is not None:
                result = dict(result)
                result['status'] = STATUS_WAIVED
                result['detail'] = '{0} [waived: {1}]'.format(
                    result.get('detail', ''), waiver.get('reason') or '')
                result['waiver_reason'] = waiver.get('reason') or ''
        entry = {'token': token, 'status': result['status'],
                 'detail': result.get('detail', '')}
        for extra_key in ('exact', 'registered'):
            if extra_key in result:
                entry[extra_key] = result[extra_key]
        checks.append(entry)

    gate_cfg = policy.get('gate') or {}
    error_tokens = set(gate_cfg.get('error_tokens') or [])
    if is_view or not _is_table_doc(doc):
        overall = STATUS_NA
        applicability = {'required': False, 'reason': 'view_or_non_table'}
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
        applicability = {
            'required': bool(required),
            'reason': 'master_data_profile' if (
                required and isinstance(doc.get('master_data_profile'), Mapping))
            else ('category' if required else 'optional'),
        }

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
    ddl_blobs, ddl_tables = load_ddl_unique_index(base)

    objects: List[Dict[str, Any]] = []
    live_legacy: Dict[str, List[str]] = {'field_only': [], 'legacy_mirror': []}
    for rel, doc in iter_schema_documents(base):
        record = evaluate_object(
            rel, doc, policy=policy,
            baseline_sections=baseline.get('sections'),
            ddl_blobs=ddl_blobs, ddl_tables=ddl_tables)
        objects.append(record)
        if (record['legacy_class'] in live_legacy
                and record['tenancy'] == 'tenant'
                and _is_table_doc(doc) and not record['is_view']):
            live_legacy[record['legacy_class']].append(rel)

    ratchet_issues = check_legacy_ratchet(live_legacy, baseline, policy)

    # 汇总
    tenant_non_view = [
        item for item in objects
        if item['tenancy'] == 'tenant' and not item['is_view'] and item['table']]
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
    summary = {
        'objects': len(objects),
        'declarations': declarations_counts,
        'statuses': status_counts,
        'token_statuses': token_status,
        'by_category': by_category,
        'by_domain': by_domain,
        'legacy': legacy_summary,
        'consistency': {
            'pass': token_status.get('identity.consistency', {}).get(STATUS_PASS, 0),
            'gap': len(consistency_gaps),
            'waived': token_status.get('identity.consistency', {}).get(STATUS_WAIVED, 0),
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
        'consistency_gaps': consistency_gaps,
        'bm6': {
            'spec_ref': 'docs/specs/spec-tenant-bo-generalization-2026-12-24.md §9/§10',
            'tokens': list(model.EVIDENCE_TOKENS),
            'N2_identity_coverage': {
                'objects_reviewed': len(objects),
                'canonical_declared': declarations_counts['canonical_declared'],
                'consistency_pass': len(tenant_non_view) - len(consistency_gaps),
                'consistency_gap': len(consistency_gaps),
            },
            'N3_legacy_convergence': legacy_summary,
        },
    }


def evaluate_gate(root: Optional[Path] = None, *,
                  today: Optional[_dt.date] = None) -> Dict[str, Any]:
    """门禁判定：策略/基线元数据 + legacy ratchet + error_tokens gap。"""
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
