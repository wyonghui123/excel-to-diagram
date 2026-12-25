# -*- coding: utf-8 -*-
"""[C3 2026-11-21] DocumentLifecycleService — 单据确认的固定 9 步管线（L2）。

背景（spec-platform-modeling-capability-2026-11-21 §5.1）：
  8 个领域 service 各自把「加载 → 校验 → 守卫 → 计算 → 过账 → 迁移 → 写边 →
  冻结 → 审计」重写了一遍。本模块把顺序与失败口径收敛到平台，领域层只保留
  4 个钩子（validate / compute / posting_params / qty_basis），不再复制流程。

纪律：
  · 每步只调用**既有能力**：datasource.find*、document_profile_service、
    rule_executor、state_machine_guard、posting_primitives、
    inventory_posting_service、computation_service、doc_flow_registry、
    audit_service —— 不新增业务语义；
  · 任一步失败立即返回 `LifecycleResult(success=False, step, error_code)`；
  · 只新增入口，不替换任何现有单据的确认路径（迁移见 TP-13）。

用法（领域层）::

    result = DocumentLifecycleService(ds).confirm(
        'customer_consignment_consumption', header_id,
        hooks=LifecycleHooks(qty_basis=lambda line: line['qty'] - line['returned_qty']),
        actor='u1001')
    if not result.success:
        raise BusinessError(result.error_code, result.message)
"""
from __future__ import annotations

import re
from contextlib import nullcontext
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence

from meta.core.exceptions import StateMachineViolationError
from meta.core.models import registry
from meta.core.posting_primitives import (
    PostingContext,
    PostingPrimitiveError,
    build_entries,
)
from meta.core.state_machine_guard import check_declared_state_transition
from meta.core.coercion import as_text

# 9 步名称（对外契约，测试与调用方按此判断失败位置）
STEP_LOAD = 'load'
STEP_VALIDATE = 'validate'
STEP_GUARD = 'guard'
STEP_COMPUTE = 'compute'
STEP_POST = 'post'
STEP_TRANSITION = 'transition'
STEP_EDGES = 'edges'
STEP_SNAPSHOT = 'snapshot'
STEP_AUDIT = 'audit'
STEPS = (STEP_LOAD, STEP_VALIDATE, STEP_GUARD, STEP_COMPUTE, STEP_POST,
         STEP_TRANSITION, STEP_EDGES, STEP_SNAPSHOT, STEP_AUDIT)

_PLACEHOLDER_RE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z0-9_]+)*)\}")


def _level_of(issue: Any) -> str:
    """把钩子/规则返回的问题对象归一化为 ERROR / WARN。"""
    if isinstance(issue, Mapping):
        level = issue.get('level') or issue.get('severity') or ''
    else:
        level = getattr(issue, 'level', None) or getattr(issue, 'severity', '')
    value = as_text(getattr(level, 'value', level)).lower()
    return 'ERROR' if value in ('error', 'fatal', 'critical') else 'WARN'


def _message_of(issue: Any) -> str:
    if isinstance(issue, Mapping):
        return as_text(issue.get('message') or issue)
    return as_text(getattr(issue, 'message', '') or issue)


def _domain_code(exc: Exception, default: str) -> str:
    """领域异常的错误码透传：优先 `rule` / `code` 属性，缺省回落到通用码。"""
    code = getattr(exc, 'rule', None) or getattr(exc, 'code', None)
    return as_text(code) or default


@dataclass
class LifecycleHooks:
    """领域层可插拔点（全部可选；缺省 = 平台默认口径）。"""

    #: (header, lines) -> 问题列表（str / dict / DeclarationIssue / RuleResult）
    validate: Optional[Callable[[Dict[str, Any], List[Dict[str, Any]]], Any]] = None
    #: (header, lines) -> None，可就地回写 header / lines
    compute: Optional[Callable[[Dict[str, Any], List[Dict[str, Any]]], None]] = None
    #: (header, lines) -> dict，合并进过账原语的 params
    posting_params: Optional[Callable[[Dict[str, Any], List[Dict[str, Any]]],
                                      Mapping[str, Any]]] = None
    #: (line) -> float，写边时的领域数量口径
    qty_basis: Optional[Callable[[Mapping[str, Any]], float]] = None
    #: (header, lines, params) -> dict，在管线托管事务内执行领域过账；
    #: 提供时替代声明式 `doc_effect.posting`，返回值进 `LifecycleResult.posting`
    post: Optional[Callable[[Dict[str, Any], List[Dict[str, Any]],
                             Mapping[str, Any]], Mapping[str, Any]]] = None


@dataclass
class LifecycleResult:
    """统一返回：失败时 step / error_code 指明断点，成功时携带各步产物。"""

    success: bool
    step: str
    error_code: str = ''
    message: str = ''
    #: 失败时的原始领域异常（供调用方按类型透传，如 InventoryError）
    cause: Any = None
    header: Dict[str, Any] = field(default_factory=dict)
    lines: List[Dict[str, Any]] = field(default_factory=list)
    issues: List[Any] = field(default_factory=list)
    entries: List[Dict[str, Any]] = field(default_factory=list)
    posting: Dict[str, Any] = field(default_factory=dict)
    snapshot: Dict[str, Any] = field(default_factory=dict)
    pools: List[str] = field(default_factory=list)
    edge_rules: List[str] = field(default_factory=list)
    quantities: List[float] = field(default_factory=list)
    audit_written: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            'success': self.success,
            'step': self.step,
            'error_code': self.error_code,
            'message': self.message,
        }


class ConfirmationStateError(Exception):
    """[DTBO-11] 确认动作的状态前提不成立（缺省异常类型）。"""

    def __init__(self, message: str, current: str = '') -> None:
        super().__init__(message)
        self.current = current


@dataclass(frozen=True)
class ConfirmationOutcome:
    """[DTBO-11] 确认结果：`row` 为读取时快照，`work` 为领域钩子返回值。"""

    row: Mapping[str, Any]
    work: Any = None
    replayed: bool = False
    payload: Dict[str, Any] = field(default_factory=dict)


@dataclass
class ConfirmationSpec:
    """[DTBO-11] 旧确认骨架参数 → DocumentLifecycleService 统一管线规格。

    `Confirmation` 仅做参数/返回适配，步骤顺序由 `run_confirmation` 单点执行。
    """

    record_id: Any
    to_status: str
    load: Callable[[], Mapping[str, Any]]
    status_field: str = 'status'
    from_status: Optional[Sequence[str]] = None
    replay: Optional[Callable[[Mapping[str, Any]], Dict[str, Any]]] = None
    precheck: Optional[Callable[[Mapping[str, Any]], Any]] = None
    work: Optional[Callable[[Mapping[str, Any], Any], Any]] = None
    apply_status: Optional[Callable[[Mapping[str, Any], Any], None]] = None
    after_write: Optional[Callable[[Mapping[str, Any], Any], None]] = None
    after_commit: Optional[Callable[[Mapping[str, Any], Any], None]] = None
    object_type: Optional[str] = None
    table: Optional[str] = None
    action: str = 'post'
    extra_sets: Optional[Mapping[str, Any]] = None
    error: Optional[Callable[[str, str], Exception]] = None
    conflict_error: Optional[Callable[[Exception, str], Exception]] = None


class _StepFailure(Exception):
    """步内失败：携带断点步骤与错误码，供 confirm 统一转成 LifecycleResult。"""

    def __init__(self, step: str, code: str, message: str):
        self.step = step
        self.code = code
        super().__init__(message)


class DocumentLifecycleService:
    """按固定 9 步执行单据确认；能力实例可注入（缺省按需构造）。"""

    def __init__(self, data_source: Any, platform_data_source: Any = None, *,
                 rule_engine: Any = None,
                 posting_service: Any = None,
                 audit_service: Any = None,
                 doc_flow_service: Any = None):
        self.ds = data_source
        self.platform_ds = platform_data_source
        self._rule_engine = rule_engine
        self._posting_service = posting_service
        self._audit_service = audit_service
        self._doc_flow_service = doc_flow_service

    # ── 入口 ───────────────────────────────────────────────────────────
    def confirm(self, bo: str, header_id: Any, *,
                hooks: Optional[LifecycleHooks] = None,
                actor: str = '', trace_id: str = '') -> LifecycleResult:
        hooks = hooks or LifecycleHooks()
        result = LifecycleResult(success=False, step=STEP_LOAD)
        try:
            obj, profile, header, lines = self._load(bo, header_id, result)
            original_header = dict(header)

            # [TP-13] 2–9 步由管线托管事务：任一步失败整体回滚，
            # header 保持原状态、库存不出现半截扣减。
            with self._transaction():
                self._validate(obj, header, lines, hooks, result)
                self._guard(obj, profile, header, actor, trace_id, result)
                self._compute(obj, header, lines, hooks, result)
                self._post(obj, header, lines, hooks, actor, result)
                self._transition(obj, profile, header, original_header,
                                 header_id, actor, trace_id, result)
                self._write_edges(bo, lines, hooks, result)
                self._snapshot(profile, header, result)
                self._audit(bo, header_id, actor, trace_id, result)
        except _StepFailure as failure:
            result.success = False
            result.step = failure.step
            result.error_code = failure.code
            result.message = str(failure)
            return result
        result.success = True
        result.step = STEP_AUDIT
        result.error_code = ''
        result.message = 'ok'
        return result

    # ── [DTBO-11] 旧确认骨架统一入口 ────────────────────────────────────
    def run_confirmation(self, spec: ConfirmationSpec) -> ConfirmationOutcome:
        """统一管线执行一次旧确认骨架请求（Confirmation 门面唯一委托目标）。

        与 9 步同名位置对应：load→状态闸门；validate=precheck（事务外）；
        post=work；transition=apply_status 或声明的 CAS；audit 位=after_write
        （事务内）；after_commit 在提交后。异常原样传播，由 `_transaction` 回滚。
        """
        error = spec.error or (
            lambda message, current: ConfirmationStateError(message, current))
        # 1 load + 状态闸门（幂等回放 / from_status 前置）
        row = spec.load()
        current = as_text(row.get(spec.status_field))
        if current == spec.to_status:
            if spec.replay is None:
                raise error(
                    '单据已是状态 {0}，不能重复确认'.format(spec.to_status),
                    current)
            return ConfirmationOutcome(
                row=row, replayed=True, payload=dict(spec.replay(row)))
        if spec.from_status is not None and current not in spec.from_status:
            raise error(
                '当前状态 {0} 不允许该动作（只接受 {1}）'.format(
                    current or '空', '/'.join(spec.from_status)),
                current)

        # 2 validate：事务外预检，返回值作为后续步骤 context
        context = spec.precheck(row) if spec.precheck else None
        result: Any = None
        with self._transaction():
            # 5 post：领域写入（库存/批次/状态机外的领域事实）
            result = spec.work(row, context) if spec.work else None
            # 6 transition：状态写入（领域自定义或声明的 TransitionService CAS）
            if spec.apply_status is not None:
                spec.apply_status(row, context)
            elif spec.object_type and spec.table:
                self._confirmation_transition(spec, current, error)
            # 9 after_write：事务内、状态写完之后
            if spec.after_write is not None:
                spec.after_write(row, result)
        # 提交后副作用（审计/事件；失败不回滚已提交业务事实）
        if spec.after_commit is not None:
            spec.after_commit(row, result)
        return ConfirmationOutcome(row=row, work=result)

    def _confirmation_transition(self, spec: ConfirmationSpec, current: str,
                                 error: Callable[[str, str], Exception]) -> None:
        """缺省 CAS：TransitionService.apply（guard → from_state 校验 → 更新）。"""
        from meta.core.transition_service import TransitionConflict, TransitionService

        try:
            TransitionService(self.ds, spec.object_type, spec.table).apply(
                spec.action, spec.record_id, from_state=current,
                to_state=spec.to_status,
                extra_sets=dict(spec.extra_sets or {}))
        except TransitionConflict as exc:
            if spec.conflict_error is not None:
                raise spec.conflict_error(exc, current) from exc
            raise error(str(exc), current) from exc

    # ── 1 load ─────────────────────────────────────────────────────────
    def _load(self, bo: str, header_id: Any, result: LifecycleResult):
        obj = registry.get(bo)
        if obj is None:
            raise _StepFailure(STEP_LOAD, 'LOAD_UNKNOWN_BO',
                               '业务对象 {0!r} 未注册'.format(bo))
        from meta.services.document_profile_service import require_profile
        try:
            profile = require_profile(bo)
        except Exception as exc:  # noqa: BLE001 - 未声明 document: 段
            raise _StepFailure(STEP_LOAD, 'LOAD_NO_PROFILE', str(exc)) from exc

        table = as_text(getattr(obj, 'table_name', '')) or bo
        header = self.ds.find_by_id(table, header_id)
        if not header:
            raise _StepFailure(STEP_LOAD, 'LOAD_NOT_FOUND',
                               '{0}#{1} 不存在'.format(bo, header_id))
        lines: List[Dict[str, Any]] = []
        if profile.line_object:
            line_obj = registry.get(profile.line_object)
            line_table = as_text(getattr(line_obj, 'table_name', '')) \
                or profile.line_object
            parent_field = profile.line_parent_field or '{0}_id'.format(bo)
            lines = list(self.ds.find(
                line_table, {parent_field: header_id}) or [])
            sequence = profile.line_sequence_field
            if sequence:
                lines.sort(key=lambda row: (row.get(sequence) is None,
                                            row.get(sequence)))
        result.header = dict(header)
        result.lines = [dict(line) for line in lines]
        return obj, profile, dict(header), [dict(line) for line in lines]

    # ── 2 validate ─────────────────────────────────────────────────────
    def _validate(self, obj: Any, header: Dict[str, Any],
                  lines: List[Dict[str, Any]], hooks: LifecycleHooks,
                  result: LifecycleResult) -> None:
        issues: List[Any] = []
        if hooks.validate is not None:
            try:
                issues.extend(hooks.validate(header, lines) or [])
            except Exception as exc:  # noqa: BLE001 - 领域校验自身异常
                raise _StepFailure(
                    STEP_VALIDATE, _domain_code(exc, 'VALIDATE_ERROR'),
                    _message_of(exc)) from exc

        engine = self._engine()
        if engine is not None and getattr(obj, 'rules', None):
            try:
                from meta.core.models import RuleTrigger
                report = engine.execute_rules(
                    obj, RuleTrigger.BEFORE_UPDATE, dict(header))
            except Exception as exc:  # noqa: BLE001 - 规则引擎异常
                raise _StepFailure(STEP_VALIDATE, 'VALIDATE_ENGINE_ERROR',
                                   str(exc)) from exc
            for rule_result in getattr(report, 'results', []) or []:
                if not getattr(rule_result, 'success', True):
                    issues.append(rule_result)

        result.issues = issues
        blocking = [issue for issue in issues if _level_of(issue) == 'ERROR']
        if blocking:
            raise _StepFailure(
                STEP_VALIDATE, 'VALIDATION_FAILED',
                '; '.join(_message_of(issue) for issue in blocking[:5]))

    # ── 3 guard ────────────────────────────────────────────────────────
    def _guard(self, obj: Any, profile: Any, header: Dict[str, Any],
               actor: str, trace_id: str, result: LifecycleResult) -> None:
        target = self._target_state(profile)
        state_field = as_text(getattr(profile, 'state_field', ''))
        if not target or not state_field:
            return
        current = header.get(state_field)
        if as_text(current) == as_text(target):
            return
        try:
            check_declared_state_transition(
                obj, dict(header), {state_field: target},
                trace_id=trace_id, actor=actor)
        except StateMachineViolationError as exc:
            raise _StepFailure(STEP_GUARD, 'GUARD_REJECTED', str(exc)) from exc

    # ── 4 compute ──────────────────────────────────────────────────────
    def _compute(self, obj: Any, header: Dict[str, Any],
                 lines: List[Dict[str, Any]], hooks: LifecycleHooks,
                 result: LifecycleResult) -> None:
        if hooks.compute is not None:
            try:
                hooks.compute(header, lines)
            except Exception as exc:  # noqa: BLE001 - 领域公式异常
                raise _StepFailure(
                    STEP_COMPUTE, _domain_code(exc, 'COMPUTE_ERROR'),
                    _message_of(exc)) from exc
        try:
            from meta.services.computation_service import computation_service
            columns = computation_service.collect_computed_columns(obj)
            if columns:
                computation_service.compute_batch(
                    self.ds, obj.id, [header], columns)
        except Exception as exc:  # noqa: BLE001 - 声明式计算异常
            raise _StepFailure(STEP_COMPUTE, 'COMPUTE_DECLARATION_ERROR',
                               str(exc)) from exc
        result.header = dict(header)
        result.lines = [dict(line) for line in lines]

    # ── 5 post ─────────────────────────────────────────────────────────
    def _post(self, obj: Any, header: Dict[str, Any],
              lines: List[Dict[str, Any]], hooks: LifecycleHooks,
              actor: str, result: LifecycleResult) -> None:
        params: Dict[str, Any] = {'actor': actor}
        if hooks.posting_params is not None:
            try:
                params.update(dict(hooks.posting_params(header, lines) or {}))
            except Exception as exc:  # noqa: BLE001 - 科目映射参数异常
                raise _StepFailure(
                    STEP_POST, _domain_code(exc, 'POSTING_PARAMS_ERROR'),
                    _message_of(exc)) from exc

        # [TP-13] 第 5 钩子：领域过账在管线事务内执行，替代声明式 posting。
        if hooks.post is not None:
            try:
                result.posting = dict(hooks.post(header, lines, params) or {})
            except Exception as exc:  # noqa: BLE001 - 库存/批次/科目等过账异常
                result.cause = exc
                raise _StepFailure(
                    STEP_POST, _domain_code(exc, 'POSTING_FAILED'),
                    _message_of(exc)) from exc
            return

        doc_effect = getattr(obj, 'doc_effect', None) or {}
        posting_decl = doc_effect.get('posting') if isinstance(
            doc_effect, Mapping) else None
        if not posting_decl:
            return
        try:
            entries = build_entries(
                posting_decl,
                PostingContext(bo=obj.id, header=dict(header),
                               lines=list(lines), params=params))
        except PostingPrimitiveError as exc:
            raise _StepFailure(STEP_POST, 'POSTING_DECLARATION_ERROR',
                               str(exc)) from exc
        result.entries = entries
        if not entries:
            return

        service = self._posting()
        if service is None:
            raise _StepFailure(STEP_POST, 'POSTING_UNAVAILABLE',
                               '声明了 posting 但未注入 inventory_posting_service')
        source = {
            'source_doc_type': obj.id,
            'source_doc_id': header.get('id'),
            'source_event_key': self._event_key(posting_decl, header, obj.id),
        }
        try:
            result.posting = service.post_entries(entries, source) or {}
        except Exception as exc:  # noqa: BLE001 - 过账失败（库存/批次/开关）
            raise _StepFailure(STEP_POST, _domain_code(exc, 'POSTING_FAILED'),
                               _message_of(exc)) from exc

    # ── 6 transition ───────────────────────────────────────────────────
    def _transition(self, obj: Any, profile: Any, header: Dict[str, Any],
                    original: Dict[str, Any], header_id: Any, actor: str,
                    trace_id: str, result: LifecycleResult) -> Dict[str, Any]:
        state_field = as_text(getattr(profile, 'state_field', ''))
        target = self._target_state(profile)
        changes = {key: value for key, value in header.items()
                   if key in original and original.get(key) != value}
        if target and state_field and as_text(header.get(state_field)) != target:
            changes[state_field] = target
        if not changes:
            return changes
        table = as_text(getattr(obj, 'table_name', '')) or obj.id
        if not self.ds.update(table, header_id, changes):
            raise _StepFailure(STEP_TRANSITION, 'TRANSITION_WRITE_FAILED',
                               '{0}#{1} 状态/计算字段回写失败'.format(obj.id,
                                                                    header_id))
        result.header = dict(header)
        return changes

    # ── 7 edges ────────────────────────────────────────────────────────
    def _write_edges(self, bo: str, lines: List[Dict[str, Any]],
                     hooks: LifecycleHooks, result: LifecycleResult) -> None:
        """解析 `doc_flow.pools` 并带出领域数量口径。

        边的物理写入沿用各单据既有的 `doc_flow_attach.attach_edge` 调用点
        （TP-13 首个寄售单据迁移时接入），本步不重复造写边逻辑。
        """
        from meta.core.doc_flow_registry import get_pools
        result.pools = list(get_pools(bo))
        if hooks.qty_basis is not None:
            try:
                result.quantities = [float(hooks.qty_basis(line))
                                     for line in lines]
            except Exception as exc:  # noqa: BLE001 - 数量口径异常
                raise _StepFailure(STEP_EDGES, 'EDGES_QTY_ERROR',
                                   str(exc)) from exc
        if result.pools and self._doc_flow_service is not None:
            try:
                rules = self._doc_flow_service.list_rules(source_bo=bo) or []
            except Exception as exc:  # noqa: BLE001 - 规则表不可读
                raise _StepFailure(STEP_EDGES, 'EDGES_RULE_ERROR',
                                   str(exc)) from exc
            result.edge_rules = [
                as_text(rule.get('rule_id') or rule.get('id'))
                for rule in rules if isinstance(rule, Mapping)]

    # ── 8 snapshot ─────────────────────────────────────────────────────
    def _snapshot(self, profile: Any, header: Dict[str, Any],
                  result: LifecycleResult) -> None:
        result.snapshot = {
            name: header.get(name)
            for name in (getattr(profile, 'snapshot_fields', None) or [])
        }

    # ── 9 audit ────────────────────────────────────────────────────────
    def _audit(self, bo: str, header_id: Any, actor: str, trace_id: str,
               result: LifecycleResult) -> None:
        service = self._audit_capability()
        if service is None:
            return
        try:
            result.audit_written = bool(service.log(
                object_type=bo, object_id=header_id, action='confirm',
                user_name=actor or None, trace_id=trace_id or None,
                log_category='document',
                new_data={'step': STEP_AUDIT,
                          'entries': len(result.entries)}))
        except Exception as exc:  # noqa: BLE001 - 审计失败不掩盖业务结果
            raise _StepFailure(STEP_AUDIT, 'AUDIT_FAILED', str(exc)) from exc

    # ── 内部工具 ───────────────────────────────────────────────────────
    def _transaction(self):
        """管线托管事务；数据源无 transaction 能力时退化为无事务。"""
        transaction = getattr(self.ds, 'transaction', None)
        if callable(transaction):
            return transaction()
        return nullcontext()

    @staticmethod
    def _target_state(profile: Any) -> str:
        return as_text(getattr(profile, 'posting_state', ''))

    def _engine(self) -> Any:
        if self._rule_engine is None:
            try:
                from meta.core.rule_executor import RuleEngine
                self._rule_engine = RuleEngine(self.ds)
            except Exception:  # noqa: BLE001 - 规则引擎不可用则不跑声明式校验
                return None
        return self._rule_engine

    def _posting(self) -> Any:
        if self._posting_service is None:
            try:
                from meta.core.hook_registry import get_hook
                self._posting_service = get_hook('posting.ledger')(self.ds)
            except Exception:  # noqa: BLE001 - 无库存能力（如纯服务类单据）
                return None
        return self._posting_service

    def _audit_capability(self) -> Any:
        if self._audit_service is None:
            try:
                from meta.core.audit_service import AuditService
                self._audit_service = AuditService(self.ds)
            except Exception:  # noqa: BLE001 - 审计不可用
                return None
        return self._audit_service

    @staticmethod
    def _event_key(posting_decl: Mapping[str, Any], header: Mapping[str, Any],
                   bo: str) -> str:
        template = as_text(posting_decl.get('event_key'))

        def replace(match: re.Match) -> str:
            value: Any = header
            for part in match.group(1).split('.'):
                if isinstance(value, Mapping) and part in value:
                    value = value[part]
                else:
                    return match.group(0)
            return '' if value is None else str(value)

        resolved = _PLACEHOLDER_RE.sub(replace, template) if template else ''
        if '{' in resolved:
            return '{0}:{1}:confirm'.format(bo, header.get('id'))
        return resolved or '{0}:{1}:confirm'.format(bo, header.get('id'))
