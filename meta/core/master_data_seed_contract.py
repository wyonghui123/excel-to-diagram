# -*- coding: utf-8 -*-
"""主数据种子（L4）独立契约与 dry-run 规划器（AI-L4 / §9 决策 3）。

边界：
- 种子与 Customizing Package 分轨：扩展包 manifest 只允许携带种子引用
  （``seed_code/version/hash/scope``），不得内嵌数据行；种子 component kind
  不得进入配置包 component 集合；
- 本模块只提供纯契约校验与零写入 dry-run 规划（insert / update / skip /
  preserve / manual_merge + 行级错误）；不建运行时表/API/账本（由 AI-L9/CD-4
  按门禁落地独立 L4 seed 作业与账本隔离）。
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

from meta.core.rule_package import parse_version

SEED_CODE_PATTERN = re.compile(r'^[a-z][a-z0-9_.-]{0,63}$')
SEED_HASH_PATTERN = re.compile(r'^[0-9a-f]{64}$')

SEED_MANIFEST_FIELDS: Tuple[str, ...] = (
    'seed_code', 'version', 'business_object', 'scope',
    'conflict_strategy', 'business_key_fields',
)
#: 包 manifest 中的种子引用字段（§9 决策 3：只引用不内嵌行）
SEED_REF_FIELDS: Tuple[str, ...] = ('seed_code', 'version', 'hash', 'scope')
DEFAULT_SEED_CONFLICT_STRATEGY = 'preserve'
SEED_CONFLICT_STRATEGIES: Tuple[str, ...] = (
    'preserve', 'skip', 'update', 'manual_merge',
)
SEED_ROW_ACTIONS: Tuple[str, ...] = (
    'insert', 'update', 'skip', 'preserve', 'manual_merge',
)
#: 主数据种子专属 component 标识；不得出现在 Customizing Package component 中
SEED_COMPONENT_KINDS: Tuple[str, ...] = ('master_data_seed', 'seed_template')
SEED_LEDGER_KIND = 'master_data_seed'

#: 独立 L4 种子账本（与 package_deployments 分账本；DDL 由 v629 迁移拥有）
SEED_LEDGER_TABLE = 'seed_deployments'
SEED_LEDGER_STATUSES: Tuple[str, ...] = (
    'applied', 'failed', 'partial', 'reverted',
)
SEED_LEDGER_REQUIRED_FIELDS: Tuple[str, ...] = (
    'tenant_id', 'env', 'seed_code', 'version', 'seed_sha256',
    'plan_hash', 'status', 'applied_by',
)

SEED_CONTRACT_INVALID = 'SEED_CONTRACT_INVALID'
SEED_REF_INVALID = 'SEED_REF_INVALID'
SEED_ROW_INVALID = 'SEED_ROW_INVALID'
SEED_IN_CONFIG_PACKAGE = 'SEED_IN_CONFIG_PACKAGE'
SEED_LEDGER_INVALID = 'SEED_LEDGER_INVALID'
SEED_ERROR_CODES: Tuple[str, ...] = (
    SEED_CONTRACT_INVALID,
    SEED_REF_INVALID,
    SEED_ROW_INVALID,
    SEED_IN_CONFIG_PACKAGE,
    SEED_LEDGER_INVALID,
)


class SeedContractError(ValueError):
    """种子契约错误（携带稳定错误码）。"""

    def __init__(self, code: str, message: str):
        super().__init__('[%s] %s' % (code, message))
        self.code = code
        self.message = message


def _fail(code: str, message: str) -> SeedContractError:
    return SeedContractError(code, message)


def _non_empty_text(value: Any) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _value_text(value: Any) -> str:
    if value is None:
        return ''
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, (Mapping, list, tuple)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    return str(value).strip()


def _row_key(row: Mapping[str, Any], key_fields: Tuple[str, ...]) -> Tuple[str, ...]:
    return tuple(_value_text(row.get(field)) for field in key_fields)


def validate_seed_manifest(manifest: Mapping[str, Any]) -> Dict[str, Any]:
    """校验 seed manifest 并返回规范化副本（缺失/非法 fail-closed）。"""
    if not isinstance(manifest, Mapping):
        raise _fail(SEED_CONTRACT_INVALID, 'seed manifest 必须是对象')
    seed_code = _non_empty_text(manifest.get('seed_code'))
    if not seed_code or not SEED_CODE_PATTERN.match(seed_code):
        raise _fail(
            SEED_CONTRACT_INVALID,
            'seed_code 非法: %r' % (manifest.get('seed_code'),))
    version = _non_empty_text(manifest.get('version'))
    if not version:
        raise _fail(SEED_CONTRACT_INVALID, 'version 不能为空')
    try:
        parse_version(version)
    except ValueError as exc:
        raise _fail(SEED_CONTRACT_INVALID, str(exc)) from exc
    business_object = _non_empty_text(manifest.get('business_object'))
    if not business_object:
        raise _fail(SEED_CONTRACT_INVALID, 'business_object 不能为空')
    scope = manifest.get('scope')
    if scope in (None, '', (), [], {}):
        raise _fail(SEED_CONTRACT_INVALID, 'scope 不能为空')
    strategy = _non_empty_text(
        manifest.get('conflict_strategy')) or DEFAULT_SEED_CONFLICT_STRATEGY
    if strategy not in SEED_CONFLICT_STRATEGIES:
        raise _fail(
            SEED_CONTRACT_INVALID,
            'conflict_strategy 必须为 %s: %r'
            % ('/'.join(SEED_CONFLICT_STRATEGIES), strategy))
    key_fields = manifest.get('business_key_fields')
    if isinstance(key_fields, str):
        key_fields = (key_fields,)
    if not isinstance(key_fields, (list, tuple)) or not key_fields:
        raise _fail(
            SEED_CONTRACT_INVALID, 'business_key_fields 必须为非空字段列表')
    normalized_keys: List[str] = []
    for field in key_fields:
        text = _non_empty_text(field)
        if not text:
            raise _fail(SEED_CONTRACT_INVALID, 'business_key_fields 含空字段')
        if text in normalized_keys:
            raise _fail(
                SEED_CONTRACT_INVALID,
                'business_key_fields 重复: %s' % text)
        normalized_keys.append(text)
    columns = manifest.get('columns')
    normalized_columns: Optional[Tuple[str, ...]] = None
    if columns is not None:
        if isinstance(columns, str):
            columns = (columns,)
        if not isinstance(columns, (list, tuple)):
            raise _fail(SEED_CONTRACT_INVALID, 'columns 必须为字段列表')
        normalized_columns = tuple(
            text for text in (_non_empty_text(item) for item in columns) if text)
        if not normalized_columns:
            raise _fail(SEED_CONTRACT_INVALID, 'columns 不能为空列表')
    result: Dict[str, Any] = {
        'seed_code': seed_code,
        'version': version,
        'business_object': business_object,
        'scope': scope,
        'conflict_strategy': strategy,
        'business_key_fields': tuple(normalized_keys),
    }
    if normalized_columns is not None:
        result['columns'] = normalized_columns
    if manifest.get('hash') not in (None, ''):
        result['hash'] = str(manifest.get('hash'))
    return result


def validate_seed_ref(ref: Mapping[str, Any]) -> Dict[str, Any]:
    """校验扩展包 manifest 中的种子引用（只引用，不内嵌 rows/配置行）。"""
    if not isinstance(ref, Mapping):
        raise _fail(SEED_REF_INVALID, 'seed_ref 必须是对象')
    if 'rows' in ref or 'records' in ref or 'data' in ref:
        raise _fail(
            SEED_REF_INVALID,
            '种子引用不得内嵌数据行（rows/records/data）；只能通过 seed_code 引用')
    seed_code = _non_empty_text(ref.get('seed_code'))
    if not seed_code or not SEED_CODE_PATTERN.match(seed_code):
        raise _fail(
            SEED_REF_INVALID,
            'seed_ref.seed_code 非法: %r' % (ref.get('seed_code'),))
    version = _non_empty_text(ref.get('version'))
    if not version:
        raise _fail(SEED_REF_INVALID, 'seed_ref.version 不能为空')
    try:
        parse_version(version)
    except ValueError as exc:
        raise _fail(SEED_REF_INVALID, str(exc)) from exc
    digest = _non_empty_text(ref.get('hash'))
    if not digest or not SEED_HASH_PATTERN.match(digest):
        raise _fail(
            SEED_REF_INVALID,
            'seed_ref.hash 必须为 64 位小写 sha256 十六进制: %r'
            % (ref.get('hash'),))
    scope = ref.get('scope')
    if scope in (None, '', (), [], {}):
        raise _fail(SEED_REF_INVALID, 'seed_ref.scope 不能为空')
    return {
        'seed_code': seed_code,
        'version': version,
        'hash': digest,
        'scope': scope,
    }


def validate_config_package_seed_isolation(
        component_kinds: Iterable[Any],
        package_payload: Optional[Mapping[str, Any]] = None) -> bool:
    """断言种子不进入 Customizing Package（component 与内嵌行均拒绝）。"""
    for raw_kind in component_kinds or ():
        kind = _non_empty_text(raw_kind) or ''
        if kind in SEED_COMPONENT_KINDS:
            raise _fail(
                SEED_IN_CONFIG_PACKAGE,
                '主数据种子不得作为 Customizing Package component: %s' % kind)
    if isinstance(package_payload, Mapping):
        for forbidden in ('master_data_seed_refs', 'seed_rows',
                          'seed_template', 'seed_data'):
            if forbidden in package_payload:
                raise _fail(
                    SEED_IN_CONFIG_PACKAGE,
                    'Customizing Package 不得携带 %s（种子走独立 L4 轨）'
                    % forbidden)
    return True


def validate_seed_deployment_record(record: Mapping[str, Any]) -> Dict[str, Any]:
    """校验独立 seed_deployments 账本记录契约（纯校验，不写库）。"""
    if not isinstance(record, Mapping):
        raise _fail(SEED_LEDGER_INVALID, '种子账本记录必须是对象')
    missing = [
        field for field in SEED_LEDGER_REQUIRED_FIELDS
        if record.get(field) in (None, '')
        and not (field == 'tenant_id' and record.get(field) == 0)
    ]
    if missing:
        raise _fail(
            SEED_LEDGER_INVALID,
            '种子账本记录缺少必填字段: %s' % ','.join(missing))
    for field in ('seed_sha256', 'plan_hash'):
        value = str(record.get(field))
        if not SEED_HASH_PATTERN.match(value):
            raise _fail(
                SEED_LEDGER_INVALID,
                '%s 必须为 64 位小写 sha256: %r' % (field, value))
    status = str(record.get('status'))
    if status not in SEED_LEDGER_STATUSES:
        raise _fail(
            SEED_LEDGER_INVALID,
            'status 非法: %r（合法: %s）'
            % (status, '/'.join(SEED_LEDGER_STATUSES)))
    return dict(record)


def plan_seed_import(
        manifest: Mapping[str, Any],
        rows: Iterable[Mapping[str, Any]],
        existing_rows: Iterable[Mapping[str, Any]] = (),
        *,
        dry_run: bool = True) -> Dict[str, Any]:
    """零写入 dry-run 规划：行级校验 + 冲突策略 + 幂等 skip。

    返回结构与后续运行时导入服务共用；本函数不写任何数据。
    """
    validated = validate_seed_manifest(manifest)
    key_fields = validated['business_key_fields']
    columns = tuple(validated.get('columns') or ())
    row_list = list(rows or ())
    existing_index: Dict[Tuple[str, ...], Mapping[str, Any]] = {}
    for existing in existing_rows or ():
        if not isinstance(existing, Mapping):
            continue
        key = _row_key(existing, key_fields)
        if any(part == '' for part in key):
            continue
        existing_index.setdefault(key, existing)

    plan: List[Dict[str, Any]] = []
    errors: List[Dict[str, Any]] = []
    seen_keys = set()
    for index, row in enumerate(row_list):
        row_no = index + 1
        if not isinstance(row, Mapping):
            errors.append({
                'row_no': row_no, 'code': SEED_ROW_INVALID,
                'message': '种子行必须为对象',
            })
            continue
        if columns:
            unknown = [key for key in row if key not in columns]
            if unknown:
                errors.append({
                    'row_no': row_no, 'code': SEED_ROW_INVALID,
                    'message': '种子行含未知列: %s' % ','.join(sorted(unknown)),
                    'fields': sorted(unknown),
                })
                continue
        missing = [field for field in key_fields
                   if _value_text(row.get(field)) == '']
        if missing:
            errors.append({
                'row_no': row_no, 'code': SEED_ROW_INVALID,
                'message': '缺少业务键字段: %s' % ','.join(missing),
                'fields': missing,
            })
            continue
        key = _row_key(row, key_fields)
        if key in seen_keys:
            errors.append({
                'row_no': row_no, 'code': SEED_ROW_INVALID,
                'message': '业务键在导入文件内重复: %s' % (key,),
                'key': list(key),
            })
            continue
        seen_keys.add(key)
        existing = existing_index.get(key)
        if existing is None:
            action = 'insert'
            changed_fields: Tuple[str, ...] = ()
        else:
            compare_columns = columns or tuple(
                sorted(set(row) | set(existing)))
            changed_fields = tuple(
                field for field in compare_columns
                if _value_text(row.get(field)) != _value_text(existing.get(field)))
            action = 'skip' if not changed_fields else validated['conflict_strategy']
        plan.append({
            'row_no': row_no,
            'key': key,
            'action': action,
            'changed_fields': changed_fields,
        })

    counts = {action: 0 for action in SEED_ROW_ACTIONS}
    for item in plan:
        counts[item['action']] += 1
    return {
        'seed_code': validated['seed_code'],
        'business_object': validated['business_object'],
        'conflict_strategy': validated['conflict_strategy'],
        'dry_run': bool(dry_run),
        'applied': False,
        'write_count': 0,
        'plan': plan,
        'errors': errors,
        'summary': {
            'total': len(row_list),
            'planned': len(plan),
            'error_count': len(errors),
            **counts,
        },
    }


__all__ = [
    'SEED_MANIFEST_FIELDS',
    'SEED_REF_FIELDS',
    'DEFAULT_SEED_CONFLICT_STRATEGY',
    'SEED_CONFLICT_STRATEGIES',
    'SEED_ROW_ACTIONS',
    'SEED_COMPONENT_KINDS',
    'SEED_LEDGER_KIND',
    'SEED_LEDGER_TABLE',
    'SEED_LEDGER_STATUSES',
    'SEED_LEDGER_REQUIRED_FIELDS',
    'SEED_ERROR_CODES',
    'SEED_CONTRACT_INVALID',
    'SEED_REF_INVALID',
    'SEED_ROW_INVALID',
    'SEED_IN_CONFIG_PACKAGE',
    'SEED_LEDGER_INVALID',
    'SeedContractError',
    'validate_seed_manifest',
    'validate_seed_ref',
    'validate_config_package_seed_isolation',
    'validate_seed_deployment_record',
    'plan_seed_import',
]
