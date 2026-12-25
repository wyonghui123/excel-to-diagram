# -*- coding: utf-8 -*-
"""[K2 2026-11-20] 平台级 Case 内核 — 类型配置装载与 lint（纯逻辑，不查库）。

依据: docs/specs/spec-platform-case-2026-11-19/spec.md §4.1（L1–L12）/ §11.1
分层纪律:
- 纯逻辑：不做 DB 读写、不发事件、不写审计；外部事实由调用方用回调注入。
- fail-closed：lint 违规统一抛 `CaseConfigError('CASE_TYPE_INVALID')`。
- 单一事实：动作元数据（名称/分组/数量模式/执行器键）只在执行器注册表；
  本模块只解析 `allowed_action_codes` 等引用，不复制动作定义。
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

# ─────────────────────────────────────────────────────────────────────────────
# 常量（spec 固定语义；业务可配置项一律来自 case_types 行）
# ─────────────────────────────────────────────────────────────────────────────

CASE_TYPE_INVALID = 'CASE_TYPE_INVALID'

#: §4.1 L1 业务域白名单
DOMAIN_WHITELIST: Tuple[str, ...] = (
    'quality', 'delivery', 'service', 'audit', 'compliance', 'maintenance',
    # [B6 2026-12-14] HR 工单域（case_type.domain 同步声明）
    'hr',
    # [Spec1-T6 2026-12-17] 交易域售后 / 全渠道售后（schema 同步声明）
    'ecommerce', 'omni',
    'generic')

SEVERITIES: Tuple[str, ...] = ('minor', 'major', 'critical')

LIABILITY_MODES: Tuple[str, ...] = ('none', 'optional', 'required')

LIABILITY_PARTY_TYPES: Tuple[str, ...] = (
    'supplier', 'customer', 'carrier', 'internal', 'insurer', 'none')

_CASE_TYPE_ACTIVE = 'active'
_CASE_TYPE_INACTIVE = 'inactive'
CASE_TYPE_STATUSES: Tuple[str, ...] = (_CASE_TYPE_ACTIVE, _CASE_TYPE_INACTIVE)

#: 内核保留动作：效果验证，不列入 allowed_action_codes，不受其限制（§5.6）
RESERVED_VERIFICATION_ACTION = 'effectiveness_verify'

#: 手工建案的来源对象类型（必须在 source_object_types 中显式声明）
MANUAL_SOURCE_OBJECT_TYPE = 'manual'

_BO_ID_PATTERN = re.compile(r'^[a-z][a-z0-9_]*$')
_ACTION_CODE_PATTERN = re.compile(r'^[a-z][a-z0-9_]*$')

#: JSON 列 → 期望的 Python 容器类型
_JSON_COLUMNS = (
    'source_object_types', 'stages', 'allowed_action_codes',
    'default_action_by_reason', 'liability_party_types',
    'approval_action_codes', 'approval_rules', 'config',
)


class CaseConfigError(Exception):
    """Case 类型配置非法（携带 `CASE_*` 错误码）。"""

    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__('{0}: {1}'.format(code, message))


def _get(source: Any, key: str, default: Any = None) -> Any:
    if source is None:
        return default
    if isinstance(source, Mapping):
        return source.get(key, default)
    return getattr(source, key, default)


def _as_str_tuple(value: Any, column: str) -> Tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return ()
        try:
            value = json.loads(text)
        except ValueError as exc:
            raise CaseConfigError(
                CASE_TYPE_INVALID,
                '{0} 不是合法 JSON 数组: {1!r}'.format(column, text)) from exc
    if isinstance(value, (list, tuple)):
        return tuple(str(item).strip() for item in value)
    raise CaseConfigError(
        CASE_TYPE_INVALID,
        '{0} 必须是字符串数组，实际 {1!r}'.format(column, value))


def _as_json_obj(value: Any, column: str) -> Dict[str, Any]:
    if value is None or value == '':
        return {}
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError as exc:
            raise CaseConfigError(
                CASE_TYPE_INVALID,
                '{0} 不是合法 JSON: {1!r}'.format(column, value)) from exc
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise CaseConfigError(
            CASE_TYPE_INVALID,
            '{0} 必须是 JSON 对象，实际 {1!r}'.format(column, value))
    return dict(value)


def _as_rule_tuple(value: Any, column: str) -> Tuple[Dict[str, Any], ...]:
    if value is None or value == '':
        return ()
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError as exc:
            raise CaseConfigError(
                CASE_TYPE_INVALID,
                '{0} 不是合法 JSON 数组: {1!r}'.format(column, value)) from exc
    if value is None:
        return ()
    if not isinstance(value, (list, tuple)):
        raise CaseConfigError(
            CASE_TYPE_INVALID,
            '{0} 必须是 JSON 数组，实际 {1!r}'.format(column, value))
    rules: List[Dict[str, Any]] = []
    for item in value:
        if not isinstance(item, Mapping):
            raise CaseConfigError(
                CASE_TYPE_INVALID,
                '{0} 元素必须是对象，实际 {1!r}'.format(column, item))
        rules.append(dict(item))
    return tuple(rules)


def _as_int(value: Any, column: str) -> Optional[int]:
    if value is None or value == '':
        return None
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise CaseConfigError(
            CASE_TYPE_INVALID,
            '{0} 必须是整数，实际 {1!r}'.format(column, value)) from exc


def _as_bool(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() not in ('', '0', 'false', 'no', 'off')
    return bool(value)


# ─────────────────────────────────────────────────────────────────────────────
# 配置对象
# ─────────────────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class CaseTypeConfig:
    """一条 `case_types` 行 → 类型配置（装载即 lint L1–L9）。"""

    id: Any = None
    tenant_id: int = 1
    code: str = ''
    name: str = ''
    domain: str = 'generic'
    source_object_types: Tuple[str, ...] = ()
    default_severity: str = 'minor'
    stages: Tuple[str, ...] = ()
    reason_enum_type_id: Optional[str] = None
    defect_enum_type_id: Optional[str] = None
    allowed_action_codes: Tuple[str, ...] = ()
    default_action_by_reason: Mapping[str, str] = field(default_factory=dict)
    liability_mode: str = 'optional'
    liability_party_types: Tuple[str, ...] = ()
    approval_action_codes: Tuple[str, ...] = ()
    approval_rules: Tuple[Mapping[str, Any], ...] = ()
    due_days: Optional[int] = None
    action_due_days: Optional[int] = None
    verification_days: Optional[int] = None
    close_requires_verification: bool = False
    close_evidence_required: bool = False
    close_code_required: bool = False
    allow_close_with_open_order: bool = False
    workflow_key: Optional[str] = None
    workflow_version: Optional[int] = None
    number_sequence_id: Optional[int] = None
    config: Mapping[str, Any] = field(default_factory=dict)
    status: str = 'active'
    sort_order: int = 100
    description: Optional[str] = None

    # ── 便捷访问 ──────────────────────────────────────────────────────────

    @property
    def initial_stage(self) -> str:
        return self.stages[0] if self.stages else ''

    @property
    def verification_stage(self) -> str:
        return self.stages[-1] if self.stages else ''

    @property
    def allowed_action_set(self) -> frozenset:
        return frozenset(self.allowed_action_codes)

    @property
    def is_active(self) -> bool:
        return self.status == 'active'

    def allows_source(self, source_object_type: str) -> bool:
        return str(source_object_type or '') in set(self.source_object_types)

    # ── 装载 ──────────────────────────────────────────────────────────────

    @classmethod
    def from_row(cls, row: Any) -> 'CaseTypeConfig':
        """解析一行（sqlite3.Row / dict / dataclass 均可）。

        非法 JSON / 类型直接抛 `CASE_TYPE_INVALID`；装载后执行 L1–L9 lint
        （L10–L12 需要 DB / 注册表事实，由服务层再次调用 `lint_config`）。
        """
        if row is None:
            raise CaseConfigError(CASE_TYPE_INVALID, 'case_types 行缺失')
        if isinstance(row, cls):
            return row

        cfg = cls(
            id=_get(row, 'id'),
            tenant_id=int(_get(row, 'tenant_id') or 1),
            code=str(_get(row, 'code') or '').strip(),
            name=str(_get(row, 'name') or '').strip(),
            domain=str(_get(row, 'domain') or 'generic').strip(),
            source_object_types=_as_str_tuple(
                _get(row, 'source_object_types'), 'source_object_types'),
            default_severity=str(_get(row, 'default_severity') or 'minor').strip(),
            stages=_as_str_tuple(_get(row, 'stages'), 'stages'),
            reason_enum_type_id=(_get(row, 'reason_enum_type_id') or None),
            defect_enum_type_id=(_get(row, 'defect_enum_type_id') or None),
            allowed_action_codes=_as_str_tuple(
                _get(row, 'allowed_action_codes'), 'allowed_action_codes'),
            default_action_by_reason={
                str(k): str(v) for k, v in _as_json_obj(
                    _get(row, 'default_action_by_reason'),
                    'default_action_by_reason').items()},
            liability_mode=str(_get(row, 'liability_mode') or 'optional').strip(),
            liability_party_types=_as_str_tuple(
                _get(row, 'liability_party_types'), 'liability_party_types'),
            approval_action_codes=_as_str_tuple(
                _get(row, 'approval_action_codes'), 'approval_action_codes'),
            approval_rules=_as_rule_tuple(
                _get(row, 'approval_rules'), 'approval_rules'),
            due_days=_as_int(_get(row, 'due_days'), 'due_days'),
            action_due_days=_as_int(_get(row, 'action_due_days'), 'action_due_days'),
            verification_days=_as_int(
                _get(row, 'verification_days'), 'verification_days'),
            close_requires_verification=_as_bool(
                _get(row, 'close_requires_verification')),
            close_evidence_required=_as_bool(
                _get(row, 'close_evidence_required')),
            close_code_required=_as_bool(
                _get(row, 'is_close_code_required')),
            allow_close_with_open_order=_as_bool(
                _get(row, 'allow_close_with_open_order')),
            workflow_key=(_get(row, 'workflow_key') or None),
            workflow_version=_as_int(
                _get(row, 'workflow_version'), 'workflow_version'),
            number_sequence_id=_as_int(
                _get(row, 'number_sequence_id'), 'number_sequence_id'),
            config=_as_json_obj(_get(row, 'config'), 'config'),
            status=str(_get(row, 'status') or 'active').strip(),
            sort_order=int(_get(row, 'sort_order') or 100),
            description=_get(row, 'description'),
        )
        lint_config(cfg)
        return cfg


# ─────────────────────────────────────────────────────────────────────────────
# 加载期 lint（spec §4.1 L1–L12）
# ─────────────────────────────────────────────────────────────────────────────

def lint_config(
    cfg: CaseTypeConfig,
    *,
    sequence_exists: Optional[Callable[[Any], bool]] = None,
    enum_type_exists: Optional[Callable[[str], bool]] = None,
    enum_value_exists: Optional[Callable[[str, str], bool]] = None,
    action_exists: Optional[Callable[[str], bool]] = None,
) -> List[str]:
    """校验类型配置；违规抛 `CASE_TYPE_INVALID`，返回警告列表。

    L10–L12 依赖 DB / 执行器注册表事实，通过回调注入；回调为 None 表示
    当前上下文无法判定，跳过该条（服务层必须传全量回调，保持 fail-closed）。
    """
    warnings: List[str] = []

    # ── 基础枚举（来自 case_types CHECK，尽早拦住手改数据）─────────────
    if cfg.default_severity not in SEVERITIES:
        _fail('default_severity={0!r} 非法（合法值: {1}）'.format(
            cfg.default_severity, list(SEVERITIES)))
    if cfg.liability_mode not in LIABILITY_MODES:
        _fail('liability_mode={0!r} 非法（合法值: {1}）'.format(
            cfg.liability_mode, list(LIABILITY_MODES)))
    if cfg.status not in CASE_TYPE_STATUSES:
        _fail('status={0!r} 非法（合法值: {1}）'.format(
            cfg.status, list(CASE_TYPE_STATUSES)))

    # ── L1 业务域白名单 ────────────────────────────────────────────────
    if cfg.domain not in DOMAIN_WHITELIST:
        _fail('L1 domain={0!r} 不在白名单 {1}'.format(
            cfg.domain, list(DOMAIN_WHITELIST)))

    # ── L2 来源对象类型非空且为合法 BO id ──────────────────────────────
    if not cfg.source_object_types:
        _fail('L2 source_object_types 不能为空')
    for bo_id in cfg.source_object_types:
        if not _BO_ID_PATTERN.match(bo_id):
            _fail('L2 source_object_types 含非法 BO id {0!r}'.format(bo_id))

    # ── L3 阶段：非空、无重复、首初始末验证 ────────────────────────────
    if len(cfg.stages) < 2:
        _fail('L3 stages 至少需要 2 个阶段（首=初始，末=验证），实际 {0}'.format(
            list(cfg.stages)))
    if len(set(cfg.stages)) != len(cfg.stages):
        _fail('L3 stages 存在重复: {0}'.format(list(cfg.stages)))
    if any(not stage for stage in cfg.stages):
        _fail('L3 stages 含空阶段名: {0}'.format(list(cfg.stages)))

    # ── L4 允许动作码：小写蛇形、不重复、不含内核保留动作 ──────────────
    if len(set(cfg.allowed_action_codes)) != len(cfg.allowed_action_codes):
        _fail('L4 allowed_action_codes 存在重复: {0}'.format(
            list(cfg.allowed_action_codes)))
    for code in cfg.allowed_action_codes:
        if not _ACTION_CODE_PATTERN.match(code):
            _fail('L4 allowed_action_codes 含非法动作码 {0!r}'.format(code))
    if RESERVED_VERIFICATION_ACTION in cfg.allowed_action_codes:
        _fail('L4 {0!r} 是内核保留动作，不得列入 allowed_action_codes'.format(
            RESERVED_VERIFICATION_ACTION))

    allowed = set(cfg.allowed_action_codes)

    # ── L5 原因默认动作：reason 取值合法、action 在允许集内 ─────────────
    for reason, code in cfg.default_action_by_reason.items():
        if cfg.reason_enum_type_id and enum_value_exists is not None \
                and not enum_value_exists(cfg.reason_enum_type_id, reason):
            _fail('L5 default_action_by_reason 原因码 {0!r} 不在枚举 {1} 内'.format(
                reason, cfg.reason_enum_type_id))
        if code not in allowed:
            _fail('L5 default_action_by_reason[{0!r}]={1!r} 不在 '
                  'allowed_action_codes 内'.format(reason, code))

    # ── L6 责任方 required 时类型非空 ──────────────────────────────────
    if cfg.liability_mode == 'required' and not cfg.liability_party_types:
        _fail('L6 liability_mode=required 要求 liability_party_types 非空')
    for party_type in cfg.liability_party_types:
        if party_type not in LIABILITY_PARTY_TYPES:
            _fail('L6 liability_party_types 含非法类型 {0!r}（合法值: {1}）'.format(
                party_type, list(LIABILITY_PARTY_TYPES)))

    # ── L7 审批动作必须在允许集内 ──────────────────────────────────────
    for code in cfg.approval_action_codes:
        if code not in allowed:
            _fail('L7 approval_action_codes 含未允许动作 {0!r}'.format(code))
    for rule in cfg.approval_rules:
        code = str(rule.get('action_code') or '').strip()
        if not code:
            _fail('L7 approval_rules 缺少 action_code: {0!r}'.format(rule))
        if code not in allowed:
            _fail('L7 approval_rules.action_code={0!r} 不在 '
                  'allowed_action_codes 内'.format(code))

        # ── L8 阈值非负 ────────────────────────────────────────────────
        for key in ('min_amount', 'min_qty'):
            if key not in rule or rule.get(key) is None:
                continue
            try:
                value = float(rule[key])
            except (TypeError, ValueError):
                _fail('L8 approval_rules.{0} 必须是数字，实际 {1!r}'.format(
                    key, rule[key]))
                continue
            if value < 0:
                _fail('L8 approval_rules.{0} 必须 ≥ 0，实际 {1}'.format(key, value))

    # ── L9 时限非负 ────────────────────────────────────────────────────
    for column in ('due_days', 'action_due_days', 'verification_days'):
        value = getattr(cfg, column)
        if value is not None and value < 0:
            _fail('L9 {0} 必须 ≥ 0，实际 {1}'.format(column, value))

    # ── L10 编号序列存在且启用 ─────────────────────────────────────────
    if cfg.number_sequence_id is not None and sequence_exists is not None \
            and not sequence_exists(cfg.number_sequence_id):
        _fail('L10 number_sequence_id={0} 不存在或未启用'.format(
            cfg.number_sequence_id))

    # ── L11 枚举类型存在 ───────────────────────────────────────────────
    for column in ('reason_enum_type_id', 'defect_enum_type_id'):
        enum_type_id = getattr(cfg, column)
        if enum_type_id and enum_type_exists is not None \
                and not enum_type_exists(enum_type_id):
            _fail('L11 {0}={1!r} 在 enum_types 中不存在'.format(
                column, enum_type_id))

    # ── L12 动作在执行器注册表中存在 ───────────────────────────────────
    if action_exists is not None:
        for code in sorted(allowed | set(cfg.default_action_by_reason.values())):
            if not action_exists(code):
                _fail('L12 动作 {0!r} 未在执行器注册表注册'.format(code))

    # ── L13 审批口径互斥：同一动作不得同时在清单与阈值规则中 ────────────
    threshold_codes = {str(rule.get('action_code') or '').strip()
                       for rule in cfg.approval_rules}
    overlap = sorted(set(cfg.approval_action_codes) & threshold_codes)
    if overlap:
        _fail('L13 动作 {0} 同时出现在 approval_action_codes 与 '
              'approval_rules（两套审批口径冲突）'.format(overlap))

    return warnings


def _fail(message: str) -> None:
    raise CaseConfigError(CASE_TYPE_INVALID, message)
