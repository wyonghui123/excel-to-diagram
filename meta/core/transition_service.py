# -*- coding: utf-8 -*-
"""[P3-2b 2026-11-23] 状态迁移执行服务（guard → CAS → effect）。

声明来源：BO YAML 顶层 `transitions:`（由 meta/core/transition_engine.py 解析）。
本模块只做三件事，顺序固定：

  ① guard   —— 校验 (from_state, action) 在声明中存在；对象未声明 transitions 时
               **fail-closed**（抛 E_TRANSITION_NOT_ALLOWED），仅治理配置
               `state_machine.allow_undeclared_transitions` 登记且未过期的对象
               保留迁移期 fail-open（允许调用方显式给定 to_state）。
  ② CAS     —— `UPDATE ... SET status=to WHERE id=? AND status=from`；
               rowcount=0 视为并发冲突，抛 TransitionConflict（不静默覆盖）。
  ③ effect  —— 按调用方顺序执行副作用（同事务；异常由调用方事务回滚）。

不负责：权限、取号、审计、事件投递 —— 这些属于 Kernel / 领域层。
表名与列名只能来自代码常量，禁止拼接用户输入。
"""
from __future__ import annotations

import logging
import re
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, Optional, Sequence

from meta.core import yaml_compat as yaml
from meta.core.transition_engine import (
    Transition,
    load_transitions,
    select_transition,
)
from meta.core.coercion import now_str

logger = logging.getLogger(__name__)

CODE_TRANSITION_NOT_ALLOWED = 'E_TRANSITION_NOT_ALLOWED'
CODE_STATE_CONFLICT = 'E_STATE_CONFLICT'
CODE_RECORD_NOT_FOUND = 'E_RECORD_NOT_FOUND'
#: [P4-5a] 行版本不匹配（乐观锁冲突）
CODE_VERSION_CONFLICT = 'E_VERSION_CONFLICT'
#: 列名白名单：版本列只能来自声明，仍做一次形状校验（禁止拼接）
_COLUMN_PATTERN = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*$')


class TransitionConflict(RuntimeError):
    """迁移被拒：边未声明 / 目标缺失 / CAS 冲突。"""

    def __init__(self, message: str, *, code: str = CODE_TRANSITION_NOT_ALLOWED,
                 action: str = '', from_state: Any = '', to_state: Any = ''):
        super().__init__(message)
        self.code = code
        self.action = action
        self.from_state = '' if from_state is None else str(from_state)
        self.to_state = '' if to_state is None else str(to_state)


# [DTBO §13.20.1 M-E2 2026-12-27] 迁移期 fail-open 白名单缓存（按配置文件 mtime 失效）
_ALLOW_UNDECLARED_CACHE: Dict[str, Any] = {'mtime': None, 'objects': frozenset()}
_GOVERNANCE_REL = ('meta', 'config', 'domain_tx_bo_governance.yaml')


def _undeclared_fail_open_allowed(object_type: str) -> bool:
    """未声明 transitions 的对象是否允许 fail-open（迁移期兼容白名单）。

    唯一真源：治理配置 `state_machine.allow_undeclared_transitions`（带审批字段，
    过期条目视为关闭）。配置缺失 / 不可读 → 空集合（全部 fail-closed）。
    """
    path = Path(__file__).resolve().parents[2].joinpath(*_GOVERNANCE_REL)
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return False
    if _ALLOW_UNDECLARED_CACHE['mtime'] != mtime:
        allowed = set()
        try:
            raw = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
            block = (raw.get('state_machine') or {}).get(
                'allow_undeclared_transitions') or []
            today = datetime.now().strftime('%Y-%m-%d')
            for entry in block:
                if not isinstance(entry, dict):
                    continue
                obj = str(entry.get('object') or '').strip()
                expires = str(entry.get('expires_on') or '').strip()
                if obj and expires and expires >= today:
                    allowed.add(obj)
        except Exception:  # noqa: BLE001 - 配置不可读按空集合处理（fail-closed）
            allowed = set()
        _ALLOW_UNDECLARED_CACHE['mtime'] = mtime
        _ALLOW_UNDECLARED_CACHE['objects'] = frozenset(allowed)
    return object_type in _ALLOW_UNDECLARED_CACHE['objects']


class TransitionService:
    """按声明执行一次状态迁移（调用方负责事务边界）。"""

    def __init__(self, data_source, object_type: str, table: str,
                 *, status_column: str = 'status',
                 updated_at_column: Optional[str] = 'updated_at',
                 transitions: Optional[Sequence[Transition]] = None):
        self.data_source = data_source
        self.object_type = object_type
        self.table = table
        self.status_column = status_column
        self.updated_at_column = updated_at_column
        self._declared = transitions

    def _transitions(self) -> Sequence[Transition]:
        if self._declared is None:
            self._declared = load_transitions().get(self.object_type) or ()
        return self._declared

    def _axis_transitions(self) -> Sequence[Transition]:
        """[供应商生命周期] 只保留与本次执行列一致的状态轴声明。"""
        return tuple(
            item for item in self._transitions()
            if getattr(item, 'state_field', 'status') == self.status_column
        )

    @property
    def declarations(self) -> Sequence[Transition]:
        """已加载的迁移声明（供调用方读取 applies_when 所需列）。"""
        return self._transitions()

    def resolve(self, action: str, from_state: Any,
                record: Optional[Any] = None) -> Optional[Transition]:
        """返回命中的迁移声明；对象未声明 transitions 时默认拒绝（fail-closed）。

        [DTBO §13.20.1 M-E2 2026-12-27] 未声明 transitions 且未登记治理白名单
        `state_machine.allow_undeclared_transitions` 的对象 → 抛
        E_TRANSITION_NOT_ALLOWED；白名单内对象仍返回 None（调用方须显式给定 to_state）。
        [P4-5c] 声明了 `applies_when` 的对象必须传入记录上下文；多条变体
        同时命中抛 E_TRANSITION_AMBIGUOUS（选择逻辑只在 select_transition 一处）。
        """
        transitions = self._axis_transitions()
        if not transitions:
            if _undeclared_fail_open_allowed(self.object_type):
                return None
            raise TransitionConflict(
                '{0} 未声明 transitions，禁止状态变更（需在 YAML 声明 transitions）'.format(
                    self.object_type),
                action=action, from_state=from_state)
        transition = select_transition(
            self.object_type, from_state, action, record, transitions)
        if transition is None:
            raise TransitionConflict(
                '{0} 当前状态 {1} 不允许执行 {2}'.format(
                    self.object_type, from_state, action),
                action=action, from_state=from_state)
        return transition

    def apply(self, action: str, record_id: Any, *, from_state: Any,
              to_state: Optional[str] = None,
              extra_sets: Optional[Dict[str, Any]] = None,
              effects: Iterable[Callable[[], Any]] = (),
              expected_version: Any = None,
              version_column: Optional[str] = None,
              record: Optional[Any] = None,
              audit: bool = True,
              reason_code: Optional[str] = None) -> Dict[str, Any]:
        """执行 guard → CAS → effects；返回本次迁移结果（不含业务数据）。

        `extra_sets` 用于状态同一事务内必须一起落库的字段（如 posted_by /
        posted_at）；列名同样只能来自代码常量。`record` 为已读记录快照，
        供 `applies_when` 变体选择使用。
        `audit=False` 只允许迁移/种子脚本显式关闭（默认按对象 audit 声明写入）。
        """
        transition = self.resolve(action, from_state, record)
        # [P4-0] 目标状态只来自声明；调用方显式传入且与声明不一致时立即拒绝，
        # 避免出现「绕过 transitions 的第二处真源」。
        declared = str(transition.to_state or '') if transition else ''
        if to_state and declared and str(to_state) != declared:
            raise TransitionConflict(
                '动作 {0} 声明目标状态为 {1}，调用方指定 {2}'.format(
                    action, declared, to_state),
                action=action, from_state=from_state, to_state=to_state)
        target = declared or str(to_state or '')
        if not target:
            raise TransitionConflict(
                '动作 {0} 未声明目标状态（transitions 缺失）'.format(action),
                action=action, from_state=from_state)

        sets = ['{0} = ?'.format(self.status_column)]
        params: list = [target]
        extra = dict(extra_sets or {})
        if self.updated_at_column:
            sets.append('{0} = ?'.format(self.updated_at_column))
            if self.updated_at_column in extra:
                params.append(extra.pop(self.updated_at_column))
            else:
                params.append(now_str())
        for column, value in extra.items():
            if column == self.status_column:
                continue
            sets.append('{0} = ?'.format(column))
            params.append(value)

        # [P4-5a] 行版本：声明了版本列时自增；调用方给出期望值时追加 CAS 条件
        version_cas = expected_version is not None
        if version_column:
            if not _COLUMN_PATTERN.match(version_column):
                raise TransitionConflict(
                    '版本列名非法: {0!r}'.format(version_column),
                    code=CODE_VERSION_CONFLICT, action=action)
            sets.append('{0} = COALESCE({0}, 0) + 1'.format(version_column))

        where = 'id = ? AND {0} = ?'.format(self.status_column)
        params.extend([record_id, from_state])
        if version_cas:
            where += ' AND {0} = ?'.format(version_column)
            params.append(expected_version)

        # [DTBO §13.20.1 M-E3 2026-12-27] 状态列写入守卫上下文：唯一放行的状态列写路径
        from meta.core.status_write_guard import transition_write_scope
        with transition_write_scope():
            cursor = self.data_source.execute(
                'UPDATE {0} SET {1} WHERE {2}'.format(
                    self.table, ', '.join(sets), where),
                params)
        if int(getattr(cursor, 'rowcount', 0) or 0) == 0:
            if version_cas:
                raise TransitionConflict(
                    '{0} 行版本已变更，无法执行 {1}（期望版本 {2}）'.format(
                        self.object_type, action, expected_version),
                    code=CODE_VERSION_CONFLICT, action=action,
                    from_state=from_state, to_state=target)
            raise TransitionConflict(
                '{0} 状态已变更，无法执行 {1}（期望 {2} → {3}）'.format(
                    self.object_type, action, from_state, target),
                code=CODE_STATE_CONFLICT, action=action,
                from_state=from_state, to_state=target)

        for effect in effects or ():
            effect()

        # [P3-3] 状态变更统一投递：领域动作绕过 Kernel，按契约直接同事务入 outbox；
        # 无契约（legacy / 应用未声明 events）时零查询跳过。
        from meta.core.bo_status_event import emit_transition_event

        emit_transition_event(self.data_source, self.object_type, self.table,
                              record_id, from_state, target)

        # [P4-5b] 字段级历史：业务提交后 best-effort 写审计（跨库不承诺原子）
        if audit:
            self._write_field_audit(action, record_id, from_state, target,
                                    extra_sets, record, reason_code)

        logger.info('[transition] %s.%s id=%s %s -> %s',
                    self.object_type, action, record_id, from_state, target)
        result = {
            'object_type': self.object_type,
            'id': record_id,
            'action': action,
            'from_state': '' if from_state is None else str(from_state),
            'to_state': target,
        }
        if version_cas:
            try:
                result['new_version'] = int(expected_version) + 1
            except (TypeError, ValueError):
                pass
        return result

    def _write_field_audit(self, action: str, record_id: Any, from_state: Any,
                           to_state: str, extra_sets: Optional[Dict[str, Any]],
                           record: Optional[Any],
                           reason_code: Optional[str]) -> None:
        """按对象 `audit.update.*` 声明写状态列 + extra_fields 的字段级审计。

        唯一写入点（R2）：apply_state 只编排、MetaRepository 只管非状态字段。
        审计库与业务库可能分离（R1），失败只告警，不回滚业务事务。
        对象未注册 / 未开启审计 → 静默跳过。
        """
        try:
            from meta.core import audit_field_policy
            from meta.core.action_constants import CRUD_UPDATE
            from meta.core.yaml_loader import get_meta_object
            meta = get_meta_object(self.object_type)
        except Exception:  # noqa: BLE001 - 元数据未加载视为未声明审计
            return

        tracking = audit_field_policy.resolve_tracking(meta, CRUD_UPDATE)
        if not tracking.enabled:
            return

        old_row = dict(record or {})
        old_row.setdefault(self.status_column, from_state)
        new_values = {self.status_column: to_state}
        new_values.update(extra_sets or {})
        changes = audit_field_policy.select_changes(tracking, old_row, new_values)
        if not changes:
            return

        try:
            from meta.core.datasource import resolve_audit_data_source
            from meta.core.audit_service import AuditService

            service = AuditService(resolve_audit_data_source(self.data_source))
            change_set_id = uuid.uuid4().hex
            for field_name, (old_value, new_value) in changes.items():
                service.log(self.object_type, record_id, CRUD_UPDATE,
                            field_name=field_name,
                            old_value=old_value, new_value=new_value,
                            change_set_id=change_set_id,
                            reason_code=reason_code)
        except Exception as exc:  # noqa: BLE001 - 审计失败不得回滚业务
            logger.warning('[transition] 字段审计写入失败 %s.%s id=%s: %s',
                           self.object_type, action, record_id, exc)


__all__ = [
    'CODE_RECORD_NOT_FOUND', 'CODE_STATE_CONFLICT', 'CODE_TRANSITION_NOT_ALLOWED',
    'TransitionConflict', 'TransitionService',
]
