# -*- coding: utf-8 -*-
"""
Action 执行器 - 基于元模型定义执行 CRUD 操作

支持：
- 自动从 MetaObject 生成 SQL
- 基于 DataSource 抽象执行
- 参数绑定和类型转换
- 返回结果封装
- 规则自动执行（校验、计算、触发等）
- 审计日志自动记录
"""

from typing import List, Dict, Any, Optional, Type, Set
from datetime import datetime
import uuid
import json
import logging
import secrets
import string

logger = logging.getLogger(__name__)

from meta.core.models import MetaObject, MetaField, MetaAction, ActionType, FieldType, RuleTrigger, ObjectType, ValidationSeverity
from meta.core.datasource import DataSource
from meta.core.query_builder import QueryBuilder
from meta.core.rule_executor import RuleEngine, RuleExecutionReport
from meta.core.exceptions import ConcurrentModificationError
from meta.services.hierarchy_validation_service import validate_update, validate_delete
# [M2 文档版本] FR-003/004/005/006：版本记录（唯一写入口）+ 修订闸门
# [跨层收敛 B5 2026-12-03] revision_service / revision_guard 改由组合根注册的 hook 解析
from meta.core.hook_registry import get_hook
from meta.core.revision_errors import RevisionError
from meta.core.metadata_driven_validator import MetadataDrivenValidator
from meta.core.validation_messages import ValidationMessageRegistry
# [PII 2026-12-07] 写路径统一计算密文/哈希/末四位（子规格 D-PII-04）
from meta.core.pii_field_guard import PiiFieldGuard, PiiGuardError
# [DTBO-17 D2 2026-12-26] 伪变量单一实现在 meta.core.pseudo_variables；
# 此处再导出保持历史导入路径（from meta.core.action_executor import
# PseudoVariableResolver）与 isinstance 语义不变。
from meta.core.pseudo_variables import PseudoVariableResolver
# [FIX v1.2.20 2026-06-20] 写路径 dim scope 校验: 防止 ManageService 绕过 BOFramework 拦截器链
# 根因: ManageService 直接持有 ActionExecutor, 不走 BOFramework.execute() → 写操作无权限检查
# 修复: 在 _do_create/_do_update/_do_delete 入口显式调用 WriteScopeInterceptor.before_action()
# 注意: 这里故意不在模块顶层 import WriteScopeInterceptor, 避免
#   action_executor ↔ interceptors.write_scope_interceptor ↔ interceptors.__init__
#   ↔ persistence_interceptor ↔ action_executor 循环导入
# 所有拦截器符号在 _check_write_scope 内部 lazy import
from meta.core.action_context import ActionContext


def _first_rule_failure_message(report: RuleExecutionReport, fallback: str) -> str:
    """取规则报告中首个 ERROR 级别失败结果的业务消息，回落 fallback

    [FIX 2026-10-28 T4.4-B] 原写路径一律返回 "Before update validation failed"，
    导致 StateTransition 前置条件（reference_restrict）的 restrict_on.message
    无法到达前端（前端只能显示「停用失败」）。这里把具体拒绝原因透出。
    """
    for r in getattr(report, 'results', None) or []:
        if not r.success and r.severity == ValidationSeverity.ERROR and r.message:
            return r.message
    return fallback


def _current_actor() -> Optional[Dict[str, Any]]:
    """当前操作者（Flask g.current_user）；无请求上下文时返回 None"""
    try:
        from flask import g
        current_user = getattr(g, 'current_user', None)
        if isinstance(current_user, dict):
            return current_user
    except (ImportError, RuntimeError):
        pass
    return None


def _document_posting_entry(meta_object, before: Optional[Dict[str, Any]],
                            after: Dict[str, Any]) -> bool:
    """[S7.3 2026-11-06] 本次更新是否「跨入」对象声明的 posting_state。

    posting_state 只由 document_profile 声明；未声明对象恒为 False（零影响）。
    """
    profile = getattr(meta_object, 'document_profile', None)
    if profile is None or not profile.posting_state:
        return False
    state_field = profile.state_field or 'status'
    new_state = str((after or {}).get(state_field) or '')
    old_state = str((before or {}).get(state_field) or '')
    return new_state == profile.posting_state and old_state != profile.posting_state


# [FIX v1.2.18 2026-06-20] 用 lambda 延迟计算, 避免模块加载时 KeyError 触发 fallback 返回 raw template
# 原代码: ValidationMessageRegistry.get(...) 在 import 时执行, params 不完整时 KeyError,
# 导致 "{target_name} '{value}' 不存在（字段：{field_name}）" 字面量返回给前端
# [FIX v1.2.18b] factory 现在接受 (meta, field_id, field_value, target_meta, target_field)
def _make_fk_message(target_meta, field_id, field_value):
    """生成 FK 错误消息, 含具体的 target 对象名 + 字段名"""
    target_name = (target_meta.name if target_meta else None) or "关联对象"
    field_name = field_id  # 默认用 id
    try:
        from meta import get_meta_object
        meta = get_meta_object(field_id) or target_meta
        if meta:
            target_name = meta.name
    except Exception:
        pass
    return ValidationMessageRegistry.get(
        "validation.field.fk_not_found",
        target_name=target_name,
        value=str(field_value) if field_value is not None else "",
        field_name=field_id
    )


def _resolve_field_display_name(meta, field_id):
    """把 DB 列名翻译成字段的业务中文名 (semantics.meaning), 兜底字段 id/name"""
    if meta and field_id:
        try:
            field = meta.get_field(field_id)
            if field is not None:
                meaning = getattr(getattr(field, 'semantics', None), 'meaning', None)
                return meaning or getattr(field, 'name', None) or field_id
        except Exception:
            pass
    return field_id


def _make_required_message(meta, field_id=None, field_value=None):
    """生成 NOT NULL 错误消息"""
    return ValidationMessageRegistry.get(
        "validation.field.required",
        field_name=_resolve_field_display_name(meta, field_id) or "字段",
    )


def _make_unique_message(meta, field_id=None, field_value=None):
    """生成 UNIQUE 错误消息"""
    return ValidationMessageRegistry.get(
        "validation.field.unique",
        field_name=_resolve_field_display_name(meta, field_id) or "值",
    )


ERROR_MESSAGE_MAP = {
    "NOT NULL constraint failed": _make_required_message,
    "UNIQUE constraint failed": _make_unique_message,
    "FOREIGN KEY constraint failed": _make_fk_message,
    "CHECK constraint failed": lambda meta: "不满足校验条件",
    "INTEGER CONSTRAINT failed": lambda meta: "数值类型错误",
}


def translate_error_message(error_str: str, meta_object: MetaObject, data: Optional[Dict[str, Any]] = None) -> str:
    """将数据库错误消息转换为业务友好消息
    
    Args:
        error_str: 原始错误消息
        meta_object: 元模型对象
        data: [NEW v1.2.18] 正在保存的记录数据, 用于提取 FK 引用的具体值
        
    Returns:
        业务友好的错误消息
    """
    if not error_str:
        return "操作失败"
    
    error_lower = error_str.lower()
    
    for db_error, biz_message_factory in ERROR_MESSAGE_MAP.items():
        if db_error.lower() in error_lower:
            match = re.search(r'([a-z_]+)\.(code|id|name)', error_str, re.IGNORECASE)
            field_id = match.group(1) if match else None
            # [FIX v1.2.18c] 从 data 提取 FK 引用的具体值
            field_value = None
            target_meta = None
            target_field_name = None
            # [FIX v1.2.18e] SQLite FK 错误不包含字段名, 用启发式找最可能的 FK 字段
            if not field_id and data:
                # 找 type=int 但 value=非数字 的字段 (说明 FK 解析失败)
                for k, v in data.items():
                    if k.endswith('_id') and v is not None and not str(v).isdigit():
                        field_id = k
                        field_value = v
                        break
            if field_id and meta_object:
                field = meta_object.get_field(field_id)
                if field:
                    target_meta_name = None
                    try:
                        target_meta_name = (field.semantics and getattr(field.semantics, 'reference_object_type', None)) or field_id
                    except Exception:
                        pass
                    if target_meta_name:
                        from meta import get_meta_object
                        target_meta = get_meta_object(target_meta_name)
                    # [FIX v1.2.18c] field 的中文名
                    target_field_name = (field.semantics and getattr(field.semantics, 'meaning', None)) or field.name or field.id
                    # [FIX v1.2.18c] 从 data 中取 FK 引用的实际值
                    # FK 字段通常是 target_object_id, 也可能是 target_object_code
                    if field_value is None and data:
                        for cand_key in [field.id, f"{field.id}_id", f"{field.id}_code", field.id.replace('_id', '_code')]:
                            if cand_key in data and data[cand_key] is not None:
                                field_value = data[cand_key]
                                break
            if db_error.lower() == "foreign key constraint failed":
                # [FIX v1.2.18c] 调用 _make_fk_message 时传 target_meta + field_value + target_field_name
                try:
                    if target_field_name:
                        return _make_fk_message_with_field(target_meta, field_id, field_value, target_field_name)
                    return biz_message_factory(target_meta, field_id, field_value)
                except (KeyError, TypeError):
                    return biz_message_factory(meta_object, field_id or "关联字段", field_value)
            else:
                try:
                    return biz_message_factory(meta_object, field_id, field_value)
                except (KeyError, TypeError):
                    return biz_message_factory(meta_object)
    
    return error_str


def _make_fk_message_with_field(target_meta, field_id, field_value, field_name):
    """生成 FK 错误消息 (含具体的 target 对象名 + 字段中文名 + 值)"""
    target_name = (target_meta.name if target_meta else None) or "关联对象"
    return ValidationMessageRegistry.get(
        "validation.field.fk_not_found",
        target_name=target_name,
        value=str(field_value) if field_value is not None else "",
        field_name=field_name or field_id or "关联字段"
    )


import re


class AuditLogger:
    """审计日志记录器"""
    
    AUDIT_TABLE = "audit_logs"
    
    def __init__(self, data_source: DataSource, enabled: bool = True,
                 audit_data_source: DataSource = None):
        self.ds = data_source
        # [§6.5.3 P0] 审计读写恒走平台库（APP_DB_ROUTING 关闭时等同业务库）。
        # 应用库里没有 audit_logs / users —— 跟随业务库会静默写失败、读不到。
        from meta.core.datasource import resolve_audit_data_source
        self.audit_ds = audit_data_source or resolve_audit_data_source(data_source)
        self.enabled = enabled
        self._current_user: Dict[str, Any] = {}
        self._agent_context: Dict[str, Any] = {}
    
    def set_user(self, user_id: Any = None, user_name: str = "", 
                 ip_address: str = "", user_agent: str = "") -> None:
        """设置当前用户信息"""
        self._current_user = {
            "user_id": user_id,
            "user_name": user_name,
            "ip_address": ip_address,
            "user_agent": user_agent,
        }
    
    def set_agent_context(self, agent_id: str = None, agent_session_id: str = None,
                          tool_call_id: str = None, agent_reasoning: str = None) -> None:
        """设置 Agent 上下文信息"""
        self._agent_context = {
            "agent_id": agent_id,
            "agent_session_id": agent_session_id,
            "tool_call_id": tool_call_id,
            "agent_reasoning": agent_reasoning,
        }
    
    def log(self, object_type: str, object_id: Any, action: str,
            field_name: str = "", old_value: Any = None, new_value: Any = None,
            extra_data: Dict[str, Any] = None,
            trace_id: str = None, transaction_id: str = None,
            parent_object_type: str = None, parent_object_id: Any = None,
            user_id: Any = None, user_name: str = None,
            ip_address: str = None, user_agent: str = None,
            change_set_id: str = None, reason_code: str = None) -> bool:
        if not self.enabled:
            return True

        try:
            # 优先使用调用方显式传入的 user 信息（覆盖 _current_user）
            effective_user_id = user_id if user_id is not None else self._current_user.get("user_id")
            effective_user_name = user_name if user_name else (self._current_user.get("user_name") or "system")
            effective_ip = ip_address if ip_address is not None else self._current_user.get("ip_address", "")
            effective_ua = user_agent if user_agent is not None else self._current_user.get("user_agent", "")

            # [v3.18 FR-006] 标准化 user_name (display_name (username) 格式)
            from meta.core.audit_constants import normalize_user_name
            # 从 users 表查 display_name (如果 user_id 有)
            display_name = None
            if effective_user_id:
                try:
                    # [§6.5.3 P0] users 是平台表 —— 恒从审计(平台)库查
                    rows = self.audit_ds.execute(
                        "SELECT display_name, username FROM users WHERE id = ?",
                        (effective_user_id,),
                    ).fetchall()
                    if rows:
                        display_name = rows[0][0] or None
                        # 用真实 username 覆盖 effective_user_name (避免是 "admin" 这种纯 username)
                        actual_username = rows[0][1]
                        if actual_username:
                            effective_user_name = normalize_user_name(display_name, actual_username)
                except Exception:
                    pass
            else:
                # 无 user_id, 用传入的 user_name 推断
                if effective_user_name and " (" not in effective_user_name and effective_user_name != "system":
                    # 已是 username, 没法 derive display_name
                    pass

            # [v3.18 FR-003/004/005/013] 委托给 AuditService.log() 自动 derive + 写 outcome/retention
            from meta.core.audit_service import AuditService
            # [v3.18 FR-005] 从 action 自动 derive outcome
            from meta.core.audit_constants import derive_outcome_from_action
            outcome = derive_outcome_from_action(action)

            # [v3.18] agent 上下文走 extra_data (AuditService.log 不直接接)
            if self._agent_context and any(self._agent_context.values()):
                extra_data = dict(extra_data or {})
                for k in ('agent_id', 'agent_session_id', 'tool_call_id', 'agent_reasoning'):
                    v = self._agent_context.get(k)
                    if v is not None:
                        extra_data[k] = v

            audit_svc = AuditService(self.audit_ds)
            return audit_svc.log(
                object_type=object_type,
                object_id=object_id,
                action=action,
                field_name=field_name,
                old_value=self._serialize_value(old_value),
                new_value=self._serialize_value(new_value),
                extra_data=extra_data,
                trace_id=trace_id,
                transaction_id=transaction_id,
                parent_object_type=parent_object_type,
                parent_object_id=parent_object_id,
                user_id=effective_user_id,
                user_name=effective_user_name,
                ip_address=effective_ip,
                user_agent=effective_ua,
                outcome=outcome,  # 自动 derive (success/blocked/failure/retry)
                change_set_id=change_set_id,
                reason_code=reason_code,
            )
        except Exception as e:
            logger.error("AuditLogger failed to log: %s", str(e))
            return False

    def log_create(self, object_type: str, object_id: Any, data: Dict[str, Any],
                   trace_id: str = None, transaction_id: str = None,
                   parent_object_type: str = None, parent_object_id: Any = None,
                   user_id: Any = None, user_name: str = None,
                   ip_address: str = None, user_agent: str = None,
                   change_set_id: str = None, reason_code: str = None) -> bool:
        result = self.log(
            object_type=object_type,
            object_id=object_id,
            action="CREATE",
            extra_data={"data": data},
            trace_id=trace_id,
            transaction_id=transaction_id,
            parent_object_type=parent_object_type,
            parent_object_id=parent_object_id,
            user_id=user_id,
            user_name=user_name,
            ip_address=ip_address,
            user_agent=user_agent,
            change_set_id=change_set_id,
            reason_code=reason_code,
        )
        for key, value in data.items():
            if key in ("updated_at", "updated_by", "id", "created_at", "created_by",
                       "updated_date", "created_date", "version", "password_hash",
                       "token", "secret", "tenant_id", "is_system"):
                continue
            result = self.log(
                object_type=object_type,
                object_id=object_id,
                action="CREATE",
                field_name=key,
                new_value=value,
                trace_id=trace_id,
                transaction_id=transaction_id,
                parent_object_type=parent_object_type,
                parent_object_id=parent_object_id,
                user_id=user_id,
                user_name=user_name,
                ip_address=ip_address,
                user_agent=user_agent,
                change_set_id=change_set_id,
                reason_code=reason_code,
            ) and result
        return result

    def log_update(self, object_type: str, object_id: Any,
                   old_data: Dict[str, Any], new_data: Dict[str, Any],
                   trace_id: str = None, transaction_id: str = None,
                   parent_object_type: str = None, parent_object_id: Any = None,
                   user_id: Any = None, user_name: str = None,
                   ip_address: str = None, user_agent: str = None,
                   change_set_id: str = None, reason_code: str = None,
                   exclude_fields: Optional[Set[str]] = None) -> bool:
        changes = self._detect_changes(old_data, new_data)

        for field_name, (old_val, new_val) in changes.items():
            if exclude_fields and field_name in exclude_fields:
                continue
            self.log(
                object_type=object_type,
                object_id=object_id,
                action="UPDATE",
                field_name=field_name,
                old_value=old_val,
                new_value=new_val,
                trace_id=trace_id,
                transaction_id=transaction_id,
                parent_object_type=parent_object_type,
                parent_object_id=parent_object_id,
                user_id=user_id,
                user_name=user_name,
                ip_address=ip_address,
                user_agent=user_agent,
                change_set_id=change_set_id,
                reason_code=reason_code,
            )

        return True

    def log_delete(self, object_type: str, object_id: Any, data: Dict[str, Any],
                   trace_id: str = None, transaction_id: str = None,
                   parent_object_type: str = None, parent_object_id: Any = None,
                   user_id: Any = None, user_name: str = None,
                   ip_address: str = None, user_agent: str = None,
                   change_set_id: str = None, reason_code: str = None) -> bool:
        return self.log(
            object_type=object_type,
            object_id=object_id,
            action="DELETE",
            extra_data={"deleted_data": data},
            trace_id=trace_id,
            transaction_id=transaction_id,
            parent_object_type=parent_object_type,
            parent_object_id=parent_object_id,
            user_id=user_id,
            user_name=user_name,
            ip_address=ip_address,
            user_agent=user_agent,
            change_set_id=change_set_id,
            reason_code=reason_code,
        )
    
    def _detect_changes(self, old_data: Dict[str, Any], new_data: Dict[str, Any]) -> Dict[str, tuple]:
        """检测变更的字段
        
        只比较 new_data 中实际存在的字段，
        避免将未提交的字段误判为"变为空"。
        """
        changes = {}
        
        for key in new_data.keys():
            if key in ["updated_at", "updated_by", "id", "created_at", "created_by"]:
                continue
            
            old_val = old_data.get(key)
            new_val = new_data.get(key)
            
            if old_val != new_val:
                changes[key] = (old_val, new_val)
        
        return changes
    
    def _serialize_value(self, value: Any) -> str:
        """序列化值"""
        if value is None:
            return ""
        if isinstance(value, (dict, list)):
            return json.dumps(value, ensure_ascii=False)
        return str(value)


class ActionResult:
    """Action 执行结果"""

    def __init__(self, success: bool = True, data: Any = None,
                 message: str = "", error: str = "", errors: list = None,
                 status_code: int = None, code: str = ""):
        # [FR-004 2026-11-14] 统一错误码字段 code；error 保留为历史兼容别名
        self.success = success
        self.data = data
        self.message = message
        self.error = error or code
        self.code = code or error
        self.errors = errors or []
        self.status_code = status_code
        self.affected_rows = 0
        self.last_insert_id = None
        self.rule_report: Optional[RuleExecutionReport] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "success": self.success,
            "data": self.data,
            "message": self.message,
            "error": self.error,
            "code": self.code,
            "errors": self.errors,
            "status_code": self.status_code,
            "affected_rows": self.affected_rows,
            "last_insert_id": self.last_insert_id,
        }

    @classmethod
    def ok(cls, data: Any = None, message: str = "") -> "ActionResult":
        return cls(success=True, data=data, message=message)

    @classmethod
    def fail(cls, error: str = "", message: str = "", errors: list = None,
             status_code: int = None, code: str = "") -> "ActionResult":
        # [FR-004 2026-11-14] 优先 code；error 作为历史别名继续可用
        return cls(success=False, error=error, code=code, message=message,
                   errors=errors, status_code=status_code)

class _FunnelAbort(Exception):
    """[M3] 漏斗内部信号：某一步返回失败，需要回滚外层事务并沿用其 ActionResult"""

    def __init__(self, result: "ActionResult"):
        super().__init__(getattr(result, 'message', '') or '')
        self.result = result


class ActionExecutor:
    """
    Action 执行器
    
    根据元模型定义自动执行 CRUD 操作，并自动执行相关规则。
    支持审计日志自动记录。
    集成冗余字段一致性保障（WriteGuard + CascadeGuard）。
    """
    
    def __init__(self, data_source: DataSource, rule_engine: Optional[RuleEngine] = None,
                 audit_enabled: bool = True):
        self.ds = data_source
        # [FIX 2026-10-28 T4.4-B] 必须把 data_source 注入 RuleEngine：
        # 生产写路径 PersistenceInterceptor._get_registry -> ActionRegistry(data_source)
        # 不传 rule_engine ⇒ 这里走缺省分支。若用 RuleEngine()（data_source=None），
        # RuleContext.data_source 为 None，StateTransitionExecutor 的
        # preconditions[reference_restrict] 会让 ReferenceRestrictChecker.check(None, ...)
        # 在 data_source.execute 抛 AttributeError，被 checker 的 except 吞成 warning
        # 后返回空违规列表 ⇒ 停用/删除的强依赖检查静默失效（实测 item 2 停用放行）。
        self.rule_engine = rule_engine or RuleEngine(data_source)
        self.audit_logger = AuditLogger(data_source, enabled=audit_enabled)
        self._pseudo_resolver = PseudoVariableResolver(self.audit_logger._current_user)
        self._request_context: Dict[str, Any] = {}
        
        from meta.core.consistency_guard import WriteGuard, CascadeGuard, ComputedFieldHandler
        from meta.core.redundancy_registry import redundancy_registry
        from meta.core.field_permission_checker import get_field_permission_checker
        self._write_guard = WriteGuard(data_source, redundancy_registry)
        self._cascade_guard = CascadeGuard(data_source, redundancy_registry)
        self._computed_field_handler = ComputedFieldHandler(data_source)
        # [PII 2026-12-07] 无状态守卫，按 YAML semantics.pii 计算 PII 三件套
        self._pii_guard = PiiFieldGuard()
        self._field_perm_checker = get_field_permission_checker()
        self._validator = MetadataDrivenValidator(data_source)

    def set_request_context(self, context: Dict[str, Any]) -> None:
        self._request_context = context or {}

    def get_request_context(self) -> Dict[str, Any]:
        return self._request_context
    
    def set_audit_user(self, user_id: Any = None, user_name: str = "",
                       ip_address: str = "", user_agent: str = "") -> None:
        self.audit_logger.set_user(user_id, user_name, ip_address, user_agent)
        self._pseudo_resolver._user_context = self.audit_logger._current_user

    def set_agent_context(self, agent_id: str = None, agent_session_id: str = None,
                          tool_call_id: str = None, agent_reasoning: str = None) -> None:
        self.audit_logger.set_agent_context(agent_id, agent_session_id, tool_call_id, agent_reasoning)
    
    def enable_audit(self, enabled: bool = True) -> None:
        """启用/禁用审计日志"""
        self.audit_logger.enabled = enabled

    # ------------------------------------------------------------------
    # [规则模型 T-11 2026-10-03] 属性确定（默认值）规则接入
    # ------------------------------------------------------------------

    def _resolve_change_source(self) -> str:
        """判定本次保存的变更来源（对标 Oracle EBS System vs User Changes）

        - 存在已登录用户 → ``user_input``
        - 无登录用户（批处理 / Agent / 系统任务）→ ``system``

        该值供 ``MetaDefaultRule.apply_on`` 过滤；未显式设置用户时视为系统。
        """
        user = getattr(self.audit_logger, '_current_user', None) or {}
        if user.get('user_id') or user.get('user_name'):
            return 'user_input'
        return 'system'

    def _current_user_context(self) -> Dict[str, Any]:
        """[DTBO-17 D2 2026-12-26] pseudo 取值用用户上下文。

        审计用户优先（与 change_source / 审计日志同源），缺省回退
        ``meta.core.user_context.current_user()``（后台线程等场景）。
        """
        user = getattr(self.audit_logger, '_current_user', None) or {}
        if user.get('user_id') or user.get('user_name'):
            return user
        try:
            from meta.core.user_context import current_user as _cu
            return _cu() or {}
        except Exception:  # noqa: BLE001 - 无请求上下文时兜底为空
            return {}

    @staticmethod
    def _log_default_rules(meta_object: MetaObject, logs, mode: str = "create") -> None:
        """记录属性确定规则判定日志（FR-010，一期仅写日志，不落库）

        仅对「命中」或「有跳过原因」的条目记录，避免空跑噪声。
        """
        if not logs:
            return
        for entry in logs:
            logger.info(
                "[DefaultRule] obj=%s mode=%s seq=%s rule=%s target=%s hit=%s "
                "skip=%s value=%r overwritten=%s factors=%s",
                meta_object.id, mode, entry.seq, entry.rule_id, entry.target_field,
                entry.hit, entry.skip_reason or "-", entry.value,
                entry.overwritten, entry.factor_snapshot,
            )

    def dry_run_defaults(self, meta_object: MetaObject, data: Dict[str, Any],
                         original_data: Optional[Dict[str, Any]] = None,
                         change_source: Optional[str] = None) -> Dict[str, Any]:
        """[规则模型 二期 2026-10-03] 属性确定规则 dry-run 预演（不落库）

        与真实保存走**同一条** ``apply_defaults`` 链路（同排序 / 同首个命中 /
        同覆盖语义 / 同 ``change_source`` 判定），差别仅在：
        - 在 ``data`` 的**浅拷贝**上求值，绝不写库；
        - 返回逐条判定日志（``DefaultLogEntry.to_dict()``），供在线配置"试算"展示。

        v1 边界（对齐"先只做日志"）：只覆盖 DEFAULT 规则段，
        **不含**必填校验 / 计算 / 冗余守卫 —— 它们在真实保存链路的更外层。

        Returns:
            ``{"success", "change_source", "data", "auto_filled_fields", "logs"}``
        """
        draft = dict(data or {})
        if change_source is None:
            change_source = self._resolve_change_source()

        try:
            resolved, logs = self.rule_engine.apply_defaults(
                meta_object, draft, original_data=original_data,
                change_source=change_source,
            )
        except Exception as e:  # 预演失败不得影响调用方
            logger.warning("[DefaultRule] dry-run failed: obj=%s err=%s",
                           meta_object.id, e)
            return {
                "success": False,
                "change_source": change_source,
                "data": dict(data or {}),
                "auto_filled_fields": [],
                "logs": [],
                "error": str(e),
            }

        self._log_default_rules(meta_object, logs, mode="dry_run")

        # 获胜条目 = 命中且真正写入了值；其余为 not_first_match 等跳过项
        auto_filled = [e.target_field for e in logs
                       if e.hit and e.value is not None and not e.skip_reason]
        return {
            "success": True,
            "change_source": change_source,
            "data": resolved,
            "auto_filled_fields": auto_filled,
            "logs": [e.to_dict() for e in logs],
        }

    def _get_field_business_name(self, meta_object: MetaObject, field_id: str) -> str:
        """获取字段的业务名称"""
        field = meta_object.get_field(field_id)
        if field:
            return field.semantics.meaning or field.name or field_id
        return field_id

    def _get_business_key_fields(self, meta_object: MetaObject) -> List[MetaField]:
        """获取对象的业务键字段列表（支持组合键；canonical 优先 / legacy 兜底）。"""
        if hasattr(meta_object, 'get_business_key_fields'):
            return meta_object.get_business_key_fields()
        bk_fields = []
        for field in meta_object.fields:
            if getattr(field.semantics, 'business_key', False):
                is_virtual = field.storage.value == 'virtual' or getattr(field.semantics, 'virtual', False)
                if not is_virtual:
                    bk_fields.append(field)
        return bk_fields

    def _validate_business_key_uniqueness(self, meta_object: MetaObject, data: Dict[str, Any], 
                                          exclude_id: Any = None) -> Optional[str]:
        """按身份解析器的唯一键组逐组校验（与 MetadataDrivenValidator 同口径）。

        键组来源与支配消解见 meta/core/business_key_resolver.py；本方法只负责
        拼查询与返回文案，不再自行决定「哪些字段构成业务键」。
        """
        from meta.core.business_key_resolver import (
            group_predicate_matches,
            group_predicate_sql,
            resolve_unique_keys,
        )

        for group in resolve_unique_keys(meta_object):
            if not group_predicate_matches(group, data):
                continue
            bk_values = []
            for field_id in group.field_ids:
                bk_field = meta_object.get_field(field_id)
                if bk_field is None:
                    bk_values = []
                    break
                value = data.get(field_id)
                if value is None or str(value).strip() == "":
                    bk_values = []
                    break
                bk_values.append((bk_field, str(value).strip()))
            if not bk_values:
                continue

            where_clauses = []
            params = []
            for bk_field, bk_value in bk_values:
                where_clauses.append(f"{bk_field.db_column} = ?")
                params.append(bk_value)

            # [SYMBOL] 关键修复：添加版本隔离条件
            has_version_id = any(f.id == 'version_id' for f in meta_object.fields)
            version_id_value = data.get('version_id')
            if has_version_id and version_id_value is not None:
                where_clauses.append("version_id = ?")
                params.append(version_id_value)
            predicate_sql, predicate_params = group_predicate_sql(meta_object, group)
            if predicate_sql:
                where_clauses.append(predicate_sql)
                params.extend(predicate_params)
            # [B1-4 2026-12-23] 租户隔离 + fail-closed（异常上抛 → 保存失败）
            from meta.core.tenant_sql_guard import tenant_condition
            t_clause, t_params = tenant_condition(
                meta_object.table_name, self.ds)
            if t_clause:
                where_clauses.append(t_clause)
                params.extend(t_params)
            query = f"SELECT id FROM {meta_object.table_name} WHERE {' AND '.join(where_clauses)}"
            if exclude_id:
                query += " AND id != ?"
                params.append(exclude_id)

            cursor = self.ds.execute(query, tuple(params))
            if cursor.fetchone():
                bk_field_names = "、".join([f.name for f, v in bk_values])
                bk_value_str = " + ".join([v for f, v in bk_values])
                # [NEW v1.2.13 2026-06-19] 单字段时不显示"组合"
                if len(bk_values) == 1:
                    return ValidationMessageRegistry.get(
                        "validation.object.business_key_single",
                        field_name=bk_values[0][0].name,
                        value=bk_values[0][1])
                return ValidationMessageRegistry.get(
                    "validation.object.business_key_composite",
                    field_names=bk_field_names, values=bk_value_str)

        return None

    def _find_by_key(self, object_type: str, key_field: str, key_value: Any,
                     version_id: Optional[int] = None) -> Optional[Dict[str, Any]]:
        """根据关键字段查找记录

        Args:
            object_type: 对象类型
            key_field: 关键字段名
            key_value: 关键字段值
            version_id: 版本ID，如果指定则只在该版本内查找

        Returns:
            记录字典或 None
        """
        from meta import get_meta_object

        try:
            target_obj = get_meta_object(object_type)
            if not target_obj:
                return None

            query = f"SELECT * FROM {target_obj.table_name} WHERE {key_field} = ?"
            params = [key_value]

            has_version_id = any(f.id == 'version_id' for f in target_obj.fields)
            if has_version_id and version_id is not None:
                query += " AND version_id = ?"
                params.append(version_id)

            query += " LIMIT 1"

            cursor = self.ds.execute(query, tuple(params))
            row = cursor.fetchone()
            if row:
                columns = [desc[0] for desc in cursor.description]
                return dict(zip(columns, row))
        except Exception as e:
            import logging
            logging.getLogger(__name__).warning(f"_find_by_key failed: {e}")

        return None

    def _pre_resolve_foreign_keys(self, meta_object: MetaObject,
                                  params: Dict[str, Any]) -> None:
        """[FIX v1.2.35 2026-06-21] 预解析 FK，把解析后的值写回 params

        之前 _check_write_scope 在 _resolve_foreign_keys 之前调用，
        导致 params 中没有 sub_domain_id 等 FK 字段，
        _get_targets 返回空列表，跳过权限检查。

        此方法在 _check_write_scope 之前调用，确保 params 中包含 FK 字段。
        解析失败时不抛异常（让后续 _resolve_foreign_keys 抛出准确错误）。

        [FIX v1.2.36 2026-06-21] 支持多态 FK (resolve_to_field)
          annotation.target_id 使用 resolve_to_field: target_type (非 resolve_to_object)
          需要从 params.target_type 动态确定目标表，再用 params.target_code 查 id
        """
        for field in meta_object.fields:
            resolve_from = getattr(field.semantics, 'resolve_from_field', None)
            resolve_to_object = getattr(field.semantics, 'resolve_to_object', None)
            resolve_to_field = getattr(field.semantics, 'resolve_to_field', None)

            if not resolve_from:
                continue
            if not resolve_to_object and not resolve_to_field:
                continue

            current_value = params.get(field.id)
            if current_value is not None and current_value != '':
                continue  # 已有值，不需要解析

            source_value = params.get(resolve_from)
            if not source_value:
                continue  # 无源值，跳过

            version_id = params.get('version_id')
            try:
                if resolve_to_field:
                    # 多态 FK: 从 params 中获取目标类型
                    dynamic_type = params.get(resolve_to_field)
                    if not dynamic_type:
                        continue
                    # 处理 "code - name" 格式
                    if isinstance(dynamic_type, str) and ' - ' in dynamic_type:
                        dynamic_type = dynamic_type.split(' - ')[0].strip()
                    parent_record = self._find_by_key(
                        dynamic_type, 'code', source_value, version_id
                    )
                    if parent_record:
                        params[field.id] = parent_record.get('id')
                        logger.info(
                            f"[PreResolveFK] {meta_object.id}.{field.id}: "
                            f"从 {resolve_from}='{source_value}' (type={dynamic_type}) "
                            f"预解析到 {parent_record.get('id')}"
                        )
                else:
                    # 静态 FK
                    parent_record = self._find_by_key(
                        resolve_to_object, 'code', source_value, version_id
                    )
                    if parent_record:
                        params[field.id] = parent_record.get('id')
                        logger.info(
                            f"[PreResolveFK] {meta_object.id}.{field.id}: "
                            f"从 {resolve_from}='{source_value}' 预解析到 {parent_record.get('id')}"
                        )
            except Exception as e:
                logger.debug(f"[PreResolveFK] failed for {field.id}: {e}")

    def _resolve_foreign_keys(self, meta_object: MetaObject, data: Dict[str, Any],
                               original_params: Dict[str, Any] = None) -> Dict[str, Any]:
        """解析外键：从业务键自动解析到技术ID

        参考 SAP @ObjectModel.foreignKey.association 注解

        Args:
            meta_object: 元模型对象
            data: 数据字典（已处理的数据）
            original_params: 原始参数（包含虚拟字段）

        Returns:
            解析后的数据字典

        Raises:
            ValueError: 如果父对象不存在
        """
        import logging
        logger = logging.getLogger(__name__)

        if original_params is None:
            original_params = data

        for field in meta_object.fields:
            resolve_from = getattr(field.semantics, 'resolve_from_field', None)
            resolve_to = getattr(field.semantics, 'resolve_to_object', None)

            if resolve_from and resolve_to:
                current_value = data.get(field.id) or data.get(field.db_column)
                source_value = original_params.get(resolve_from)

                if (current_value is None or current_value == '') and source_value:
                    logger.info(f"[FK Resolve] {meta_object.id}.{field.id}: "
                               f"从 {resolve_from}='{source_value}' 解析到 {resolve_to}")

                    version_id = original_params.get('version_id') or data.get('version_id')
                    parent_record = self._find_by_key(
                        resolve_to, 'code', source_value, version_id
                    )

                    if parent_record:
                        data[field.db_column] = parent_record.get('id')
                        logger.info(f"[FK Resolve] 成功: {field.db_column}={parent_record.get('id')}")
                    else:
                        from meta import get_meta_object
                        ref_obj = get_meta_object(resolve_to)
                        obj_name = ref_obj.name if ref_obj else resolve_to
                        raise ValueError(
                            f"父对象 {obj_name} 的业务键 '{source_value}' 不存在。"
                            f"请先创建 {obj_name} 或检查业务键是否正确。"
                        )

        return data

    def _validate_before_create(self, meta_object: MetaObject, data: Dict[str, Any]) -> Optional[ActionResult]:
        """在创建前进行元数据层校验（基于业务规则，而非数据库约束）

        校验层次（参考 SAP One Model）：
        1. 技术层校验 - required（数据库 NOT NULL）
        2. 业务层校验 - mandatory（@mandatory）
        3. 业务键校验 - business_key（@ObjectModel.businessKey，隐含必填）
        4. 唯一性校验 - unique/business_key 唯一性
        5. 格式校验 - pattern（正则匹配）
        6. 长度校验 - max_length
        7. 枚举校验 - enum_values
        8. FK存在性校验

        Returns:
            如果校验失败返回 ActionResult，否则返回 None
        """
        details = self._validator.validate_create(meta_object, data)
        if details:
            return ActionResult.fail(
                error="VALIDATION_FAILED",
                message="; ".join(d.message for d in details),
                errors=[d.to_dict() for d in details]
            )
        return None

    def _check_person_duplicate(self, object_id: str,
                                data: Dict[str, Any]) -> Optional[ActionResult]:
        """[P0-4 §3.6 2026-12-07] 建 employee / external_worker 前人员查重。

        强匹配（同证件已挂到其它 party）时阻断创建，避免同一自然人重复建人；
        其它对象 / 无证件 / 仅弱匹配都放行。
        """
        try:
            from meta.services.employee_compliance_service import (
                check_create_person_duplicate,
            )
        except Exception:
            return None
        duplicate = check_create_person_duplicate(self.ds, object_id, data)
        if not duplicate:
            return None
        return ActionResult.fail(
            error=duplicate['code'],
            message=duplicate['message'],
            errors=[{
                'field': 'person_id',
                'code': duplicate['code'],
                'message': duplicate['message'],
            }],
        )

    #: [P1 §11.2 2026-12-07] 工作条件字段：变更后需自动生成分类复核待办
    _CLASSIFICATION_CONDITION_FIELDS = {
        'external_worker': frozenset({
            'worker_category', 'engagement_id', 'work_location_id',
            'start_date', 'end_date',
        }),
        'engagement': frozenset({
            'engagement_type', 'start_date', 'end_date', 'location_id',
            'billing_model', 'budget_amount', 'currency_code',
        }),
    }

    def _trigger_classification_review(self, object_id: str, record_id: Any,
                                       original_data: Optional[Dict[str, Any]],
                                       data: Dict[str, Any],
                                       cr_ctx: Optional[Dict[str, Any]] = None) -> None:
        """[P1 §11.2 2026-12-07] 工作条件变更后自动生成分类复核待办。

        best-effort：复核任务生成失败不阻断主保存（与创建期查重同为 fail-open）。
        仅当条件字段真实变化时触发；幂等由服务层（在途任务检查）保证。
        """
        condition_fields = self._CLASSIFICATION_CONDITION_FIELDS.get(object_id)
        if not condition_fields or not original_data:
            return
        changed = sorted(
            field for field in condition_fields
            if field in data
            and (original_data.get(field) or '') != (data.get(field) or '')
        )
        if not changed:
            return
        actor = (cr_ctx or {}).get('user')
        if not actor:
            current = _current_actor() or {}
            actor = (current.get('username') or current.get('name')
                     or current.get('id'))
        requested_by = str(actor) if actor not in (None, '') else 'system'
        try:
            from meta.services.external_worker_classification_service import (
                handle_work_condition_change,
            )
            if object_id == 'external_worker':
                handle_work_condition_change(
                    self.ds, external_worker_id=record_id,
                    changed_fields=changed, requested_by=requested_by)
            else:
                handle_work_condition_change(
                    self.ds, engagement_id=record_id,
                    changed_fields=changed, requested_by=requested_by)
        except Exception:
            return

    def _check_unique_constraint(self, meta_object: MetaObject, field: MetaField, field_value: Any) -> bool:
        """检查唯一性约束是否冲突

        Args:
            meta_object: 元数据对象
            field: 字段定义
            field_value: 字段值

        Returns:
            如果存在冲突返回 True，否则返回 False
        """
        try:
            query = f"SELECT COUNT(*) as cnt FROM {meta_object.table_name} WHERE {field.db_column} = ?"
            cursor = self.ds.execute(query, (field_value,))
            row = cursor.fetchone()
            return row[0] > 0 if row else False
        except Exception:
            return False

    def _validate_before_update(self, meta_object: MetaObject, data: Dict[str, Any],
                                 original_data: Optional[Dict[str, Any]] = None,
                                 exclude_id: Any = None) -> Optional[ActionResult]:
        """在更新前进行元数据层校验

        与 _validate_before_create 对称，覆盖：
        1. required 字段被清空校验
        2. mandatory 字段被清空校验
        3. business_key 字段被清空校验
        4. unique 字段冲突校验（排除自身）
        5. pattern 格式校验
        6. max_length 长度校验
        7. enum_values 枚举值校验
        8. FK 存在性校验
        9. business_key 组合唯一性（排除自身）
        10. indexes 复合唯一索引（排除自身）

        Returns:
            如果校验失败返回 ActionResult，否则返回 None
        """
        details = self._validator.validate_update(meta_object, data, original_data, exclude_id)
        if details:
            return ActionResult.fail(
                error="VALIDATION_FAILED",
                message="; ".join(d.message for d in details),
                errors=[d.to_dict() for d in details]
            )
        return None
    
    def execute(self, meta_object: MetaObject, action_id: str, 
                params: Optional[Dict[str, Any]] = None,
                skip_rules: bool = False) -> ActionResult:
        """
        执行指定的 Action
        
        Args:
            meta_object: 元模型对象
            action_id: Action ID (如 crud_create, crud_read)
            params: 参数字典
            skip_rules: 是否跳过规则执行
            
        Returns:
            ActionResult 执行结果
        """
        resolved_id = action_id
        if not meta_object.get_action(action_id) and action_id.startswith('crud_'):
            suffix = action_id[5:]
            alt_id = "{0}_{1}".format(meta_object.id, suffix)
            if meta_object.get_action(alt_id):
                resolved_id = alt_id

        action = meta_object.get_action(resolved_id)
        if not action:
            return ActionResult.fail(
                error="ACTION_NOT_FOUND",
                message="Action '{0}' not found in '{1}'".format(action_id, meta_object.id)
            )
        
        if not meta_object.persistent:
            return ActionResult.fail(
                error="OBJECT_NOT_PERSISTENT",
                message="Object '{0}' is not persistent".format(meta_object.id)
            )
        
        params = params or {}
        
        if action.action_type == ActionType.CRUD:
            return self._execute_crud(meta_object, action, params, skip_rules)
        elif action.action_type == ActionType.BATCH:
            return self._execute_batch(meta_object, action, params, skip_rules)
        elif action.action_type == ActionType.BUSINESS:
            return self._execute_business(meta_object, action, params)
        else:
            return ActionResult.fail(
                error="UNSUPPORTED_ACTION_TYPE",
                message="Action type '{0}' is not supported".format(action.action_type.value)
            )
    
    def _execute_crud(self, meta_object: MetaObject, action: MetaAction, 
                      params: Dict[str, Any], skip_rules: bool = False) -> ActionResult:
        """执行 CRUD Action"""
        method = action.method.upper()

        # [F1 write_anchor 2026-10-11] 视图面写转发（v1 ManageService / v2 BOFramework 两条
        # 写链路在 ActionExecutor 层收敛，护栏与转发都在此实现）：
        #   - 有 write_anchor 的视图面：写以锚对象身份继续执行（校验/规则/审计/写库全按锚）
        #   - 无 write_anchor 的视图面：READ_ONLY_VIEW 拒（原护栏语义不变）
        if method in ("POST", "PUT", "DELETE") and getattr(meta_object, 'object_type', None) == ObjectType.VIEW:
            target, denied = self._resolve_view_write_target(meta_object)
            if denied:
                return denied
            meta_object = target

        if method == "POST":
            return self._do_create(meta_object, params, skip_rules)
        elif method == "GET":
            if "id" in params:
                return self._do_read(meta_object, params)
            else:
                return self._do_list(meta_object, params)
        elif method == "PUT":
            return self._do_update(meta_object, params, skip_rules)
        elif method == "DELETE":
            return self._do_delete(meta_object, params, skip_rules)
        else:
            return ActionResult.fail(
                error="UNSUPPORTED_METHOD",
                message="HTTP method '{0}' is not supported".format(method)
            )

    def _resolve_view_write_target(self, meta_object: MetaObject):
        """[F1 write_anchor 2026-10-11] 解析视图面的写转发目标。

        Returns:
            (target_obj, None): 转发目标（锚对象），调用方以锚身份继续执行
            (None, ActionResult): 拒绝（无锚只读 / 锚缺失）
        """
        anchor_id = getattr(meta_object, 'write_anchor', '') or ''
        if not anchor_id:
            return None, ActionResult.fail(
                error="READ_ONLY_VIEW",
                message="视图对象 '{0}' 为只读，不支持写入操作".format(meta_object.id),
            )
        from meta.core.models import resolve_write_anchor
        anchor = resolve_write_anchor(meta_object)
        if anchor is None:
            return None, ActionResult.fail(
                error="WRITE_ANCHOR_NOT_FOUND",
                message="视图对象 '{0}' 的写锚 '{1}' 不存在".format(meta_object.id, anchor_id),
            )
        return anchor, None

    # [FIX v1.2.19 2026-06-20] 写路径 dim scope 校验
    # ManageService 直接调 ActionExecutor, 绕过 BOFramework 拦截器链,
    # 导致 import / annotation API 等路径的写操作无数据权限检查。
    # 此方法在 _do_create/_do_update/_do_delete 入口显式调用 WriteScopeInterceptor,
    # 复用 BOFramework 路径已有的 5 步校验 (admin/owner/dim_scope/visibility/fk_scope)。
    _write_scope_interceptor = None  # 类级单例, 避免每次 new
    _owner_chain_interceptor = None  # [FIX BUG-V010 2026-06-26] 类级单例, 同 ctx 跑 owner chain

    def _check_write_scope(self, meta_object: MetaObject, action: str,
                           params: Dict[str, Any]) -> Optional[ActionResult]:
        """写路径 dim scope 校验 (复用 WriteScopeInterceptor)

        Returns:
            None: 校验通过 (或非写操作/admin/无用户上下文)
            ActionResult: 校验失败 (含 403/422 错误)
        """
        # 仅校验写操作
        if action not in ('crud_create', 'crud_update', 'crud_delete'):
            return None

        # 获取当前用户: 优先 flask.g.current_user, fallback thread-local (import 子线程)
        # [FIX 2026-11-12] 仅在 request context 内读 flask.g：串行/并行测试里前序用例
        #   可能泄漏一个 app context 并把 g.current_user 留在栈上，此时读到的是**别人的**
        #   用户；非 admin 会触发 P35 深度校验，进而访问 current_app 抛
        #   "Working outside of application context"。request 之外 g 语义无效，直接跳过。
        user_info = None
        try:
            from flask import g, has_request_context
            if has_request_context():
                user_info = getattr(g, 'current_user', None)
        except (ImportError, RuntimeError):
            pass

        if not user_info:
            # import 子线程: flask.g 不可用, 用 query_service thread-local
            try:
                from meta.core.user_context import thread_user as _get_thread_user
                user_info = _get_thread_user()
            except Exception:
                user_info = None

        if not user_info:
            # 无用户上下文 (如系统初始化/单元测试) → 跳过, 不阻断
            logger.warning(f"[ActionExecutor DEBUG] user_info is None, skipping P35 interceptor. action={action}, object={meta_object.id}, params_keys={list(params.keys()) if params else []}")
            return None

        user_id = user_info.get('user_id') or user_info.get('id')
        if not user_id:
            return None

        # admin 跳过 (复用 is_admin)
        try:
            from meta.core.user_context import is_admin
            if is_admin(user_info):
                return None
        except Exception:
            pass

        # 构造 ActionContext 并调用 WriteScopeInterceptor.before_action
        # [FIX v1.2.20 2026-06-20] lazy import 拦截器符号, 避免循环导入
        # [FIX BUG-V010 2026-06-26] 同步跑 OwnerChainInterceptor, 让 ctx 有 _owner_chain_match
        try:
            from meta.core.interceptors.write_scope_interceptor import (
                WriteScopeInterceptor as _WSI,
                WriteScopeDenied as _WSD,
                ScopeViolationError as _SVE,
            )
            from meta.core.interceptors.owner_chain_interceptor import (
                OwnerChainInterceptor as _OCI,
            )

            if ActionExecutor._write_scope_interceptor is None:
                ActionExecutor._write_scope_interceptor = _WSI()
            if ActionExecutor._owner_chain_interceptor is None:
                ActionExecutor._owner_chain_interceptor = _OCI()

            # [FIX v1.2.20 2026-06-20] 把完整 user_info 传入 context
            # WriteScopeInterceptor 会在 flask.g 不可用 (worker thread) 时 fallback 读此字段
            ctx = ActionContext(
                meta_object=meta_object,
                action=action,
                params=params,
                data_source=self.ds,
                user_id=user_id,
                tenant_id=user_info.get('tenant_id'),
                user_name=user_info.get('username') or user_info.get('display_name'),
                ip_address=user_info.get('ip_address'),
                user_info=user_info,
            )
            # [FIX BUG-V010 2026-06-26] 先跑 OwnerChainInterceptor 设置 _owner_chain_match
            # 这样 WriteScopeInterceptor 的 owner_match check 才会命中
            ActionExecutor._owner_chain_interceptor.before_action(ctx)
            ActionExecutor._write_scope_interceptor.before_action(ctx)
        except _WSD as e:
            logger.warning(
                "[WriteScope] DENY action=%s object=%s id=%s user=%s: %s",
                action, meta_object.id, params.get('id'), user_id, e
            )
            return ActionResult.fail(
                error="WRITE_SCOPE_DENIED",
                message=str(e),
                status_code=403,
            )
        except _SVE as e:
            logger.warning(
                "[WriteScope] FK scope violation action=%s object=%s user=%s: %s",
                action, meta_object.id, user_id, e
            )
            return ActionResult.fail(
                error="WRITE_SCOPE_VIOLATION",
                message=str(e),
                status_code=422,
            )
        except Exception as e:
            # [FIX v1.2.20 2026-06-20] 拦截器内部异常: 默认拒绝 + 记录 ERROR (安全优先)
            # 之前设计是"放行" (log + return None), 但这导致 RuntimeError 被吞, 越权写入
            # 现在: 失败时拒绝, 触发完整 system self-test 才能重新放行
            logger.error(
                "[WriteScope] check failed (DENY for safety): action=%s object=%s user=%s err=%s",
                action, meta_object.id, user_id, e,
                exc_info=True,
            )
            return ActionResult.fail(
                error="WRITE_SCOPE_CHECK_FAILED",
                message="写权限检查内部失败, 拒绝写入以保护数据 (请查看后端日志)",
                status_code=500,
            )

        return None

    def _check_deletability(self, meta_object: MetaObject, record: Dict[str, Any]) -> bool:
        if not meta_object.deletability or not meta_object.deletability.condition:
            return True
        # [FIX BUG-V011 2026-06-26] 如果 schema 中所有 child 关联都是 cascade_delete=true
        # 跳过 deletability.condition 检查, 让 cascade_service 真正执行级联删除
        if self._all_children_cascade_delete(meta_object):
            logger.debug(
                f'[BUG-V011] skip _check_deletability for {meta_object.id} '
                f'- all children are cascade_delete=true'
            )
            return True
        from meta.core.condition_evaluator import ConditionEvaluator
        evaluator = ConditionEvaluator()
        return evaluator.evaluate(meta_object.deletability.condition, context={"self": record})

    def _all_children_cascade_delete(self, meta_object) -> bool:
        """[FIX BUG-V011 2026-06-26] 检查 meta_object 的所有 child 关联是否都是 cascade_delete=true.

        读 schema (yaml) 的 associations, 检查每条关联的 cascade_delete.
        支持两种 association 元素类型:
        - dict (yaml 原始 list 格式)
        - AssociationDefinition dataclass (metadata_resolver 转换后)
        """
        try:
            assocs = getattr(meta_object, 'associations', None) or []
            if isinstance(assocs, dict):
                assocs = list(assocs.values())

            def _get_assoc_field(a, field, default=None):
                """[FIX BUG-V011] 兼容 dict 和 dataclass 两种格式"""
                if isinstance(a, dict):
                    return a.get(field, default)
                return getattr(a, field, default)

            composition_children = [
                a for a in assocs
                if _get_assoc_field(a, 'type') == 'composition'
            ]
            if not composition_children:
                return True
            return all(
                _get_assoc_field(a, 'cascade_delete', False)
                for a in composition_children
            )
        except Exception as e:
            logger.debug(f'[BUG-V011] _all_children_cascade_delete check failed: {e}')
            return False  # 失败时保守: 不跳过

    def _check_addability(self, meta_object: MetaObject, data: Dict[str, Any]) -> Optional[str]:
        if not meta_object.addability or not meta_object.addability.condition:
            return None
        from meta.core.condition_evaluator import ConditionEvaluator
        evaluator = ConditionEvaluator()
        parent_data = self._resolve_parent_context_for_addability(meta_object, data)
        context = {"self": data, "parent": parent_data}
        can_add, msg = evaluator.evaluate_with_message(
            meta_object.addability.condition,
            meta_object.addability.message or ValidationMessageRegistry.get(
                "validation.object.addability_denied",
                message="当前条件不允许新增"
            ),
            context=context,
        )
        if not can_add:
            return msg
        return None

    def _resolve_parent_context_for_addability(self, meta_object: MetaObject, data: Dict[str, Any]) -> Dict[str, Any]:
        parent_object = getattr(meta_object, 'parent_object', None)
        if not parent_object:
            return {}
        hierarchy = getattr(meta_object, 'hierarchy', None)
        if not hierarchy:
            return {}
        parent_field = hierarchy.get('parent_field')
        if not parent_field:
            return {}
        parent_id = data.get(parent_field)
        if parent_id is None:
            return {}
        try:
            from meta import get_meta_object
            parent_meta = get_meta_object(parent_object)
            if parent_meta:
                parent_record = self.ds.find_by_id(parent_meta.table_name, parent_id)
                if parent_record:
                    return parent_record
        except Exception:
            pass
        return {}

    def _check_reverse_fk_references(self, meta_object: MetaObject, id_value: Any) -> List[str]:
        """检查是否有其他实体的 FK 字段引用了待删除记录"""
        from meta.core.models import registry as _model_registry
        errors = []
        all_objects = list(_model_registry.get_all().values())

        for other_obj in all_objects:
            if other_obj.id == meta_object.id:
                continue
            for f in other_obj.fields:
                resolve_to = getattr(f.semantics, 'resolve_to_object', None)
                parent_key = getattr(f.semantics, 'parent_key', False)
                target_object = resolve_to or (self._infer_fk_target(f) if parent_key else None)
                if target_object != meta_object.id:
                    continue

                cascade_delete = False
                if hasattr(other_obj, 'relations'):
                    for rel in other_obj.relations:
                        if isinstance(rel, dict):
                            if rel.get('target') == meta_object.id and rel.get('cascade_delete', False):
                                cascade_delete = True
                                break

                if cascade_delete:
                    continue

                try:
                    query = f"SELECT COUNT(*) FROM {other_obj.table_name} WHERE {f.db_column} = ?"
                    cursor = self.ds.execute(query, (id_value,))
                    row = cursor.fetchone()
                    count = row[0] if row else 0
                    if count > 0:
                        child_name = other_obj.name or other_obj.id
                        field_name = f.name or f.id
                        # 尝试从 other_obj 解析更友好的字段名
                        for of in other_obj.fields:
                            if getattr(of, 'db_column', None) == f.id or of.id == f.id:
                                field_name = of.name or f.name or f.id
                                break
                        errors.append(
                            ValidationMessageRegistry.get("validation.object.restrict_on_delete",
                                                           child_name=child_name,
                                                           field_name=field_name,
                                                           count=count)
                        )
                except Exception:
                    pass
        return errors

    def _infer_fk_target(self, field: MetaField) -> Optional[str]:
        field_id = field.id
        if field_id.endswith('_id'):
            candidate = field_id[:-3]
            from meta import get_meta_object
            if get_meta_object(candidate):
                return candidate
        return None

    def _check_deletion_policy_restrict(self, meta_object: MetaObject, id_value: Any) -> List[str]:
        """检查 deletion_policy.restrict_on 规则（委托 ReferenceRestrictChecker）

        保留方法名与签名，供既有调用方 / 测试使用；实现已收口为唯一一份：
        与 `DeletionService.check_restrict_rules`、状态转换前置检查共用同一 Checker。
        """
        from meta.core.reference_restrict_checker import ReferenceRestrictChecker
        return ReferenceRestrictChecker.check(self.ds, meta_object, id_value)

    def _cleanup_m2m_tables(self, meta_object: MetaObject, id_value: Any):
        """删除记录时自动清理 M2M 中间表中的关联行

        [FIX 2026-06-10] 级联删除前先 SELECT 待删行，每条删除记录一条 DISSOCIATE 审计日志。
        修复 bug：删除 org 时，org_members / org_permission_sets 等中间表被级联清空，
        但 audit_logs 表无任何记录，导致审计链断裂。

        注：meta_object.associations 是 dict[str, AssociationDefinition]，
        不是 list[dict]，要按 key 取值再读字段。
        """
        import sys
        associations = getattr(meta_object, 'associations', None)
        if not associations:
            return
        for assoc_name, assoc in associations.items():
            # 支持 dict 与 dataclass 两种形态
            if isinstance(assoc, dict):
                _get = lambda k, default=None: assoc.get(k, default)
            else:
                _get = lambda k, default=None: getattr(assoc, k, default)

            through = _get('through')
            if not through:
                continue
            source_key = _get('source_key')
            target_key = _get('target_key')
            target_type = _get('target_type') or _get('target_entity')
            assoc_label = _get('name') or assoc_name or through
            if not source_key:
                continue
            try:
                from meta.core.tenant_sql_guard import (
                    apply_tenant_scope, has_tenant_column,
                )

                # 1) 先 SELECT 待删的 target IDs（用于写审计）
                pending_targets: list = []
                if target_key:
                    try:
                        select_sql = (
                            f"SELECT {target_key} FROM {through} WHERE {source_key} = ?")
                        select_params = [id_value]
                        if has_tenant_column(self.ds, through):
                            select_sql, select_params = apply_tenant_scope(
                                select_sql, select_params, through, data_source=self.ds,
                            )
                        select_cursor = self.ds.execute(select_sql, tuple(select_params))
                        pending_targets = [row[0] for row in select_cursor.fetchall()]
                    except Exception as sel_err:
                        logger.warning(f"[M2M Cleanup] Failed to pre-select from {through}: {sel_err}")

                # 2) 执行级联删除（[租户模型 P2] 带租户谓词，防跨租户误删）
                delete_sql = f"DELETE FROM {through} WHERE {source_key} = ?"
                delete_params = [id_value]
                if has_tenant_column(self.ds, through):
                    delete_sql, delete_params = apply_tenant_scope(
                        delete_sql, delete_params, through, data_source=self.ds,
                    )
                self.ds.execute(delete_sql, tuple(delete_params))
                logger.info(
                    f"[M2M Cleanup] Deleted {len(pending_targets)} rows from {through} "
                    f"where {source_key}={id_value}"
                )

                # 3) 每条删除写一条 DISSOCIATE 审计日志（object_type=父对象）
                for tgt_id in pending_targets:
                    try:
                        self.audit_logger.log(
                            object_type=meta_object.id,
                            object_id=id_value,
                            action='DISSOCIATE',
                            field_name=str(assoc_label),
                            old_value={'target_type': target_type, 'target_id': tgt_id}
                                if target_type else {'target_id': tgt_id},
                            new_value=None,
                            parent_object_type=target_type,
                            parent_object_id=tgt_id,
                            extra_data={
                                'cascade_reason': f'{meta_object.id}#{id_value} deletion',
                                'through_table': through,
                            },
                        )
                    except Exception as audit_err:
                        logger.warning(
                            f"[M2M Cleanup] Failed to write DISSOCIATE audit for "
                            f"{meta_object.id}#{id_value} -/-> {target_type}#{tgt_id}: {audit_err}"
                        )
            except Exception as e:
                logger.warning(f"[M2M Cleanup] Failed to clean {through}: {e}")

    def _cascade_pre_delete_role(self, permission_set_id: int) -> None:
        """[FIX BUG-V061 2026-07-12] 角色删除前先清空所有引用此角色的中间表.

        [L13.1 fix 2026-07-13] 补全 audit_logs: 每个级联删除都写 DISSOCIATE 审计
        之前只有 permission_set_permissions 写 (且仅 26/28), permission_set_menu_permissions / permission_set_dimension_scopes
        完全没审计. 现在所有 7 张表都审计, 配合 audit_recovery.py 可 100% 恢复.

        已知会被引用的表 (本地 DB 验证):
        - permission_set_permissions          (角色-权限 M2M)
        - permission_set_menu_permissions     (角色-菜单 M2M)  -- 不是 role_menus
        - permission_rules          (角色级条件权限 1:N)
        - permission_set_data_permissions     (角色级数据权限 1:N)
        - permission_set_dimension_scopes     (角色级维度范围 1:N)
        - user_permission_sets                (角色-用户 M2M)
        - org_permission_sets               (角色-用户组 M2M, DB FK 已 ON DELETE CASCADE)
        """
        CASCADE_TABLES_FOR_ROLE = [
            ('permission_set_permissions', 'permission_id'),
            ('permission_set_menu_permissions', 'menu_id'),
            ('permission_rules', 'rule_id'),
            ('permission_set_data_permissions', 'data_permission_id'),
            ('permission_set_dimension_scopes', 'scope_id'),
            ('user_permission_sets', 'user_id'),
            # org_permission_sets: DB 已 ON DELETE CASCADE, 不必手动删除
        ]
        for table, target_col in CASCADE_TABLES_FOR_ROLE:
            try:
                # [L13.1] 先 SELECT 出所有要删除的 row (记录 target_id 用于 audit)
                try:
                    sel_cursor = self.ds.execute(
                        f"SELECT {target_col} FROM {table} WHERE permission_set_id = ?", (permission_set_id,)
                    )
                    target_ids = [row[0] for row in sel_cursor.fetchall()] if hasattr(sel_cursor, 'fetchall') else []
                except Exception:
                    target_ids = []

                cursor = self.ds.execute(
                    f"DELETE FROM {table} WHERE permission_set_id = ?", (permission_set_id,)
                )
                deleted = cursor.rowcount if hasattr(cursor, 'rowcount') else None
                logger.info(
                    f"[BUG-V061] cascade role_delete: deleted permission_set_id={permission_set_id} from {table} "
                    f"(rowcount={deleted})"
                )

                # [L13.1] 写 audit DISSOCIATE 记录 (每条关联 1 行)
                if target_ids and hasattr(self, 'audit_logger') and self.audit_logger and self.audit_logger.enabled:
                    from flask import has_request_context, g as _g
                    user_id = None
                    user_name = None
                    if has_request_context():
                        user_id = getattr(_g, 'current_user_id', None) or getattr(_g, 'user_id', None)
                        user_name = getattr(_g, 'current_user_name', None) or getattr(_g, 'user_name', None)
                    for tid in target_ids:
                        try:
                            self.audit_logger.log(
                                object_type='role',
                                object_id=permission_set_id,
                                action='DISSOCIATE',
                                field_name=target_col,
                                old_value=json.dumps({"target_type": target_col.replace('_id', ''), "target_id": tid}),
                                extra_data={
                                    "cascade_reason": f"role#{permission_set_id} deletion",
                                    "through_table": table,
                                    "fk_column": "permission_set_id",
                                },
                                user_id=user_id,
                                user_name=user_name,
                            )
                        except Exception as audit_err:
                            logger.warning(f"[L13.1] audit log failed for {table} role#{permission_set_id} -> {tid}: {audit_err}")
            except Exception as e:
                logger.warning(
                    f"[BUG-V061] Failed to clean {table} for permission_set_id={permission_set_id}: {e}"
                )

    def _resolve_parent_info(self, meta_object: MetaObject, data: Dict[str, Any]) -> tuple:
        """解析对象的父对象信息 (parent_object_type, parent_object_id)

        解析策略 (按优先级):
        1) 标准的 hierarchy.parent_object + hierarchy.parent_field (普通父子对象, 如 sub_domain.domain_id)
        2) [FIX 2026-06-14] 多态关联 (polymorphic association): data 中同时存在
           target_type + target_id 字段 (如 annotation 备注, 关联到任意对象 domain/sub_domain/...)
           这种情况下, 父对象类型由 data.target_type 动态决定.
        3) 都没匹配: 返回 (None, None) — 顶级对象 (如 user/role)
        """
        parent_object_type = meta_object.parent_object
        if parent_object_type and meta_object.hierarchy:
            parent_field = meta_object.hierarchy.get('parent_field')
            if parent_field:
                parent_id = data.get(parent_field)
                if parent_id is not None:
                    return (parent_object_type, parent_id)

        # [FIX 2026-06-14] 多态关联 (polymorphic association) fallback:
        # 检测 data 中是否有 target_type + target_id 字段 (例如 annotation 备注)
        # 如果有, 返回 (data['target_type'], data['target_id']) 作为 parent.
        # 这样 domain/子领域/关系详情页的"操作日志" tab 就能看到关联的备注变更记录.
        if data and 'target_type' in data and 'target_id' in data:
            target_type = data.get('target_type')
            target_id = data.get('target_id')
            if target_type and target_id is not None:
                return (target_type, target_id)

        return (None, None)

    def _do_create(self, meta_object: MetaObject, params: Dict[str, Any],
                   skip_rules: bool = False) -> ActionResult:
        """执行创建操作"""
        logger.info(f"[ActionExecutor] _do_create START: object={meta_object.id}, "
                    f"params={PiiFieldGuard.sanitize_for_log(meta_object, params)}")

        # [FIX v1.2.35 2026-06-21] 预解析 FK，确保 params 中包含 sub_domain_id 等 FK 字段
        # 之前 _check_write_scope 在 _resolve_foreign_keys 之前调用，
        # 导致 params 中没有 FK 字段，_get_targets 返回空列表，跳过权限检查
        self._pre_resolve_foreign_keys(meta_object, params)

        # [FIX v1.2.19 2026-06-20] 写路径 dim scope 校验 (防止 ManageService 绕过拦截器链)
        scope_error = self._check_write_scope(meta_object, 'crud_create', params)
        if scope_error:
            return scope_error

        fields = meta_object.get_persistent_fields()
        data = self._prepare_data(fields, params, for_create=True)

        if data is None:
            return ActionResult.fail(
                error="INVALID_DATA",
                message="Failed to prepare data for create"
            )

        # [PII 2026-12-07] 虚拟明文 → 密文/哈希/末四位；客户端直写服务端计算列即拒绝
        try:
            data = self._pii_guard.prepare_create(meta_object, params, data)
        except PiiGuardError as exc:
            return ActionResult.fail(
                error=exc.code, message=exc.message, status_code=exc.status_code)

        # [FIX 2026-06-08] user 对象特殊处理 password 字段（virtual: true）
        # 因为 password 字段在 user.yaml 里 semantics.virtual=true，get_persistent_fields()
        # 会跳过它，所以 _prepare_data 不会把 params['password'] 写入 data['password_hash']。
        # 必须在这里手动处理：1) 若 admin 传了 password 则哈希后写入；2) 否则自动生成
        _generated_temp_password = None
        _admin_password = None
        if meta_object.id == 'user':
            from meta.services.auth_provider import _hash_password_pbdkdf2
            _admin_password = params.get('password', '').strip() if params.get('password') else ''
            try:
                if _admin_password:
                    # admin 显式填了密码：用 admin 填的密码
                    if len(_admin_password) < 6:
                        return ActionResult.fail(
                            error="PASSWORD_TOO_SHORT",
                            message="密码长度不能少于 6 位"
                        )
                    data['password_hash'] = _hash_password_pbdkdf2(_admin_password)
                    logger.info(
                        f"[ActionExecutor] Using admin-provided password for user create"
                    )
                elif not data.get('password_hash'):
                    # admin 没填：自动生成 12 位强随机密码
                    alphabet = string.ascii_letters + string.digits + "!@#$%^&*"
                    _generated_temp_password = ''.join(
                        secrets.choice(alphabet) for _ in range(12)
                    )
                    data['password_hash'] = _hash_password_pbdkdf2(_generated_temp_password)
                    logger.info(
                        f"[ActionExecutor] Auto-generated temp password for user "
                        f"create (length=12)"
                    )
                # 首次登录强制改密（仅在自动生成或未设时）
                if _generated_temp_password and not data.get('must_change_password'):
                    data['must_change_password'] = 1
            except Exception as _e:
                logger.error(f"[ActionExecutor] Failed to process user password: {_e}")
                # 失败则继续由后端流程兜底

        try:
            data = self._resolve_foreign_keys(meta_object, data, params)
        except ValueError as e:
            return ActionResult.fail(
                error="FOREIGN_KEY_RESOLUTION_FAILED",
                message=str(e)
            )

        # [P0-4 §3.6 2026-12-07] 建 employee / external_worker 前人员查重：
        # 同证件已挂到其它 party 时阻断，避免同一自然人重复建人（应复用已有人员建档）。
        duplicate = self._check_person_duplicate(meta_object.id, data)
        if duplicate:
            return duplicate

        data = self._write_guard.on_before_save(meta_object.id, data)
        data = self._computed_field_handler.on_before_save(meta_object.id, data)
        # 创建期派生（origin_key 幂等键 / 快照金额等）：只创建触发，更新不覆盖
        data = self._computed_field_handler.on_before_create(meta_object.id, data)

        if not skip_rules:
            addability_msg = self._check_addability(meta_object, data)
            if addability_msg:
                return ActionResult.fail(
                    error="ADDABILITY_DENIED",
                    message=addability_msg
                )

            validation_result = self._validate_before_create(meta_object, data)
            logger.info(f"[ActionExecutor] validation_result: {validation_result}")
            if validation_result:
                logger.info(f"[ActionExecutor] Validation FAILED, returning error: {validation_result.message}")
                return validation_result

            report = self.rule_engine.execute_rules(
                meta_object, RuleTrigger.BEFORE_CREATE, data
            )
            if not report.success:
                result = ActionResult.fail(
                    error="VALIDATION_FAILED",
                    message="Before create validation failed"
                )
                result.rule_report = report
                return result

            # [规则模型 T-11 2026-10-03] 属性确定（默认值）规则：先于 BEFORE_SAVE 校验执行，
            # 使校验能看到被自动带出的值。默认值规则不存在时为纯透传（零行为变更）。
            # [DTBO-17 D1 2026-12-26] create 挂载点显式传 BEFORE_CREATE：声明
            # triggers=[before_create] 的规则此前永不执行（恒按 BEFORE_SAVE 过滤）。
            data, default_logs = self.rule_engine.apply_defaults(
                meta_object, data,
                trigger=RuleTrigger.BEFORE_CREATE,
                change_source=self._resolve_change_source(),
                user_context=self._current_user_context(),
            )
            self._log_default_rules(meta_object, default_logs, mode="create")

            report = self.rule_engine.execute_rules(
                meta_object, RuleTrigger.BEFORE_SAVE, data
            )
            if not report.success:
                result = ActionResult.fail(
                    error="VALIDATION_FAILED",
                    message="Before save validation failed"
                )
                result.rule_report = report
                return result

            data = self.rule_engine.compute(meta_object, data)
        
        data = self._compute_hierarchy_path(meta_object, data, params)
        
        try:
            with self.ds.transaction():
                last_id = self.ds.insert(meta_object.table_name, data)
                
                if meta_object.get_hierarchy_path_field():
                    self.ds.update(meta_object.table_name, last_id, {
                        meta_object.get_hierarchy_path_field().db_column: str(last_id)
                    })
                    data["id"] = last_id
                    data = self._compute_hierarchy_path(meta_object, data, params)
                    self.ds.update(meta_object.table_name, last_id, {
                        meta_object.get_hierarchy_path_field().db_column: data[meta_object.get_hierarchy_path_field().db_column]
                    })
                
                if not skip_rules:
                    data["id"] = last_id
                    self.rule_engine.execute_rules(
                        meta_object, RuleTrigger.AFTER_CREATE, data
                    )
                    self.rule_engine.execute_rules(
                        meta_object, RuleTrigger.AFTER_SAVE, data
                    )
            
            parent_type, parent_id = self._resolve_parent_info(meta_object, data)
            def _audit_create(trace_id=None, transaction_id=None, user_id=None, user_name=None, ip_address=None, user_agent=None,
                              change_set_id=None, reason_code=None, exclude_fields=None):
                return self.audit_logger.log_create(
                    object_type=meta_object.id,
                    object_id=last_id,
                    data=data,
                    trace_id=trace_id,
                    transaction_id=transaction_id,
                    parent_object_type=parent_type,
                    parent_object_id=parent_id,
                    user_id=user_id,
                    user_name=user_name,
                    ip_address=ip_address,
                    user_agent=user_agent,
                    change_set_id=change_set_id,
                    reason_code=reason_code,
                )
            self._write_audit_log_v2(_audit_create)

            self._trigger_aggregate_refresh(meta_object.id, last_id, "created")

            result_data = {"id": last_id}
            # [NEW] 2026-06-08: 若为 user 自动生成了临时密码，返回明文供 admin 告知用户
            if _generated_temp_password is not None:
                result_data["generated_temp_password"] = _generated_temp_password
                result_data["must_change_password"] = True

            result = ActionResult.ok(
                data=result_data,
                message="{0} created successfully".format(meta_object.name)
            )
            result.last_insert_id = last_id
            result.affected_rows = 1
            return result
        except Exception as e:
            import traceback
            raw_error = str(e)
            logger.error(f"[_do_create] RAW ERROR: {raw_error}")
            logger.error(f"[_do_create] TRACEBACK: {traceback.format_exc()}")
            logger.error(f"[_do_create] table={meta_object.table_name}, data keys={list(data.keys()) if data else 'None'}")
            # [FIX v1.2.18d] 打印 FK 相关字段的值, 调试用
            if data and 'FOREIGN KEY' in raw_error:
                logger.error(f"[_do_create] FK values: {[(k, v) for k, v in data.items() if 'id' in k.lower() or 'code' in k.lower()]}")
            return ActionResult.fail(
                error="CREATE_FAILED",
                # [FIX v1.2.18c] 传 data 让 translate_error_message 能提取 FK 引用的具体值
                message=translate_error_message(raw_error, meta_object, data)
            )
    
    def _do_read(self, meta_object: MetaObject, params: Dict[str, Any]) -> ActionResult:
        """执行读取单条操作"""
        id_value = params.get("id")
        if id_value is None:
            return ActionResult.fail(
                error="MISSING_ID",
                message="Parameter 'id' is required"
            )
        
        try:
            record = self.ds.find_by_id(meta_object.table_name, id_value)
            if record:
                record = self._enrich_read_record(meta_object, record)
                return ActionResult.ok(data=record)
            else:
                return ActionResult.fail(
                    error="NOT_FOUND",
                    message="{0} with id={1} not found".format(meta_object.name, id_value)
                )
        except Exception as e:
            return ActionResult.fail(
                error="READ_FAILED",
                message=str(e)
            )

    def _enrich_read_record(self, meta_object, record):
        """SSOT: 单条读取时从 audit_logs 补全虚拟字段（updated_at 等）"""
        from meta.core.models import FieldStorage

        if not record:
            return record

        virtual_fields = []
        for f in meta_object.fields:
            storage = getattr(f, 'storage', None)
            deriv_obj = getattr(f, 'derive_from_object', '')
            if storage == FieldStorage.VIRTUAL and deriv_obj == 'audit_logs':
                virtual_fields.append(f)

        if not virtual_fields:
            return record

        object_id = str(record.get('id'))
        object_type = meta_object.id

        for vf in virtual_fields:
            field_id = vf.id
            try:
                # [§6.5.3 P0] v_audit_all 是平台库视图 —— 恒从审计库读
                rows = self.audit_logger.audit_ds.query(
                    "SELECT MAX(created_at_epoch) as max_epoch, MAX(created_at) as max_iso "
                    "FROM v_audit_all WHERE object_type = ? AND object_id = ? "
                    "AND action IN ('CREATE', 'UPDATE')",
                    [object_type, object_id]
                )
                if rows and rows[0]:
                    row = rows[0]
                    epoch_val = row.get('max_epoch')
                    iso_val = row.get('max_iso')
                    if epoch_val is not None:
                        from datetime import datetime
                        dt = datetime.fromtimestamp(epoch_val / 1000.0)
                        record[field_id] = dt.isoformat()
                    elif iso_val is not None:
                        record[field_id] = iso_val
            except Exception:
                pass

            if field_id not in record or record.get(field_id) is None:
                record[field_id] = record.get('created_at')

        return record

    def _do_list(self, meta_object: MetaObject, params: Dict[str, Any]) -> ActionResult:
        """执行列表查询操作"""
        # 提取特殊参数
        order_by = params.get("_order_by")
        limit = params.get("_limit")
        offset = params.get("_offset")

        import os
        try:
            with open(r'D:\filework\excel-to-diagram\logs\_dbg_do_list.log', 'a', encoding='utf-8') as f:
                f.write(f"\n=== _do_list obj={meta_object.id} table={meta_object.table_name} params_keys={list(params.keys())} ===\n")
                # 看 context.extra
                try:
                    from flask import g
                    extra = getattr(g, 'context_extra', None) or {}
                    f.write(f"  g.context_extra={extra}\n")
                except Exception as e:
                    f.write(f"  g.context_extra err: {e}\n")
        except Exception:
            pass

        logger.info(f"[_do_list] order_by={order_by}, limit={limit}, offset={offset}")

        # 构建过滤条件（排除特殊参数）
        filters = {}
        special_params = ["_order_by", "_limit", "_offset", "page", "page_size"]
        for key, value in params.items():
            if key not in special_params:
                # 检查是否是元数据字段
                field = meta_object.get_field(key)
                if field:
                    filters[field.db_column] = value
                    logger.info(f"[_do_list] filter: {field.db_column} = {value}")

        logger.info(f"[_do_list] final filters: {filters}")

        # [FIX 2026-06-11] 检测 order_by 是否引用虚拟字段 (storage=VIRTUAL / computed)
        # 虚拟字段不在 DB 中, ds.find 会静默 fallback 到默认排序.
        # 这条路径委托给 QueryService.search(), 它正确处理 count_relations / count_children 等子查询排序.
        # 注: v3.18 之后 crud_query 实际走 persistence_interceptor._do_list, 此处保留作为 fallback 路径.
        if order_by:
            from meta.core.models import FieldStorage
            bare = order_by.lstrip('-')
            order_field = meta_object.get_field(bare)
            is_virtual = False
            if order_field:
                storage = getattr(order_field, 'storage', None)
                if storage == FieldStorage.VIRTUAL or getattr(order_field, 'computed', False):
                    is_virtual = True
            if is_virtual:
                logger.info(f"[_do_list] Virtual field order detected: {order_by}, routing to QueryService.search()")
                try:
                    from meta.services.query_service import QueryService, SearchRequest, QueryCondition
                    qs = QueryService(self.ds)
                    page = (int(offset or 0) // int(limit or 20)) + 1 if limit else 1
                    page_size = int(limit or 20)
                    conditions = []
                    for col, val in filters.items():
                        conditions.append(QueryCondition(field=col, operator='eq', value=val))
                    req = SearchRequest(
                        object_type=meta_object.id,
                        conditions=conditions,
                        order_by=order_by,
                        page=page,
                        page_size=page_size,
                        skip_count=False,
                    )
                    result = qs.search(req)
                    logger.info(f"[_do_list] QueryService.search returned {len(result.data)} rows, total={result.total}")
                    if result.data:
                        try:
                            from meta.core.enrichment_engine import EnrichmentEngine
                            result.data = EnrichmentEngine.for_data_source(self.ds).enrich_fk_display_names(meta_object, result.data)
                        except Exception as e:
                            logger.warning(f"[_do_list] enrich_fk_display_names failed: {e}")
                    return ActionResult.ok(data=result.data)
                except Exception as e:
                    logger.error(f"[_do_list] QueryService.search routing failed: {e}, falling back to ds.find")

        try:
            records = self.ds.find(
                meta_object.table_name,
                filters=filters,
                order_by=order_by,
                limit=limit
            )

            logger.info(f"[_do_list] ds.find returned {len(records)} records")

            # 如果有offset，手动切片
            if offset and records:
                records = records[offset:]
                logger.info(f"[_do_list] after offset={offset}: {len(records)} records")

            try:
                with open(r'D:\filework\excel-to-diagram\logs\_dbg_do_list.log', 'a', encoding='utf-8') as f:
                    f.write(f"  ds.find returned {len(records)} records, filters={filters}\n")
            except Exception:
                pass

            return ActionResult.ok(data=records)
        except Exception as e:
            logger.error(f"[_do_list] Error: {e}")
            return ActionResult.fail(
                error="LIST_FAILED",
                message=str(e)
            )
    
    def _do_update(self, meta_object: MetaObject, params: Dict[str, Any],
                    skip_rules: bool = False,
                    change_request_ctx: Optional[Dict[str, Any]] = None) -> ActionResult:
        """执行更新操作

        change_request_ctx: [M3] 变更申请生效上下文（可选）——
            {change_request_id, reason_code, change_set_id, user}。
            仅供 `update_via_change_request` 透传，普通 PUT 路径为 None，行为零变化。
        """
        # [FIX v1.2.35 2026-06-21] 预解析 FK，确保 params 中包含 FK 字段
        self._pre_resolve_foreign_keys(meta_object, params)

        # [FIX v1.2.19 2026-06-20] 写路径 dim scope 校验 (防止 ManageService 绕过拦截器链)
        scope_error = self._check_write_scope(meta_object, 'crud_update', params)
        if scope_error:
            return scope_error

        id_value = params.get("id")
        if id_value is None:
            return ActionResult.fail(
                error="MISSING_ID",
                message="Parameter 'id' is required"
            )

        # [M2 D4] 变更集 ID 前移到入口：同一次保存的版本记录与审计行共享同一 change_set_id
        # [M3] 变更申请生效路径由调用方带同一个 change_set_id，保证 revision / 审计 / 申请同组
        cr_ctx = change_request_ctx or {}
        change_set_id = (cr_ctx.get('change_set_id')
                         or f"cs_{uuid.uuid4().hex[:16]}")

        fields = meta_object.get_persistent_fields()
        data = self._prepare_data(fields, params, for_update=True)

        # [PII 2026-12-07] 先算 PII 三件套再判空：仅提交虚拟明文字段也是有效更新
        try:
            data = self._pii_guard.prepare_update(meta_object, params, data)
        except PiiGuardError as exc:
            return ActionResult.fail(
                error=exc.code, message=exc.message, status_code=exc.status_code)

        if not data:
            return ActionResult.fail(
                error="NO_DATA_TO_UPDATE",
                message="No valid fields to update"
            )

        try:
            data = self._resolve_foreign_keys(meta_object, data, params)
        except ValueError as e:
            return ActionResult.fail(
                error="FOREIGN_KEY_RESOLUTION_FAILED",
                message=str(e)
            )
        
        data = self._write_guard.on_before_save(meta_object.id, data)
        data = self._computed_field_handler.on_before_save(meta_object.id, data)

        original_data = None
        try:
            original_data = self.ds.find_by_id(meta_object.table_name, id_value)
        except:
            pass

        # [跨层收敛 B5] 修订端口延迟解析（实现由组合根注册）
        revision_service = get_hook('revision.service')
        RevisionGuard = get_hook('revision.guard')

        # [M4] 行写路径：行对象自身无 revision_policy 时，按父单据 policy 归属版本
        owner = None
        revision_policy = getattr(meta_object, 'revision_policy', None)
        if (revision_policy is None or not revision_policy.enabled) and original_data:
            from meta.core.models import registry as _registry
            owner = revision_service.resolve_owner(
                self.ds, _registry.all(), meta_object.id, original_data)
            if owner is not None:
                revision_policy = owner.policy

        # [M1] 变更策略校验（reason_code 必填 / audit 排除字段）
        # 必须在 ds.update 之前拦截，保证被拒时既不落库也不写审计。
        reason_code = None
        exclude_fields = None
        if revision_policy is not None and revision_policy.enabled:
            reason_code = (params.get('reason_code')
                           or cr_ctx.get('reason_code') or '').strip() or None
            changed_fields = {
                k for k, v in data.items()
                if (original_data or {}).get(k) != v
            }
            missing = revision_policy.reason_fields_hit(changed_fields)
            if missing and not reason_code:
                return ActionResult.fail(
                    error="REASON_CODE_REQUIRED",
                    message="以下字段变更必须提供原因码: %s" % ", ".join(missing),
                )
            exclude_fields = revision_policy.audit_excluded_fields() or None

        # [M2] 版本跟踪前提：策略开启 + 版本归属行已有 revision_no 列
        # （存量库/测试库无该列时自动降级）；[M4] 行写路径以父单据的 revision_no 为准
        if owner is not None:
            gate_record = owner.gate_record or {}
            revision_tracking = bool(
                revision_policy is not None and revision_policy.enabled
                and 'revision_no' in gate_record
            )
            expected_revision = gate_record.get('revision_no') if revision_tracking else None
        else:
            revision_tracking = bool(
                revision_policy is not None and revision_policy.enabled
                and original_data and 'revision_no' in original_data
            )
            expected_revision = original_data.get('revision_no') if revision_tracking else None

        # [M2 FR-006] 修订闸门：状态 / editable_when / 履约分档；不通过则既不落库也不写审计
        # [M3] 变更申请生效路径放行 partial（fulfilled/voided 仍拒）
        # [M4] 行写路径闸门取值用父单据记录 + 行类型分档字段清单
        if revision_tracking:
            guard_changed = revision_service.content_changed({
                k for k, v in data.items()
                if k != 'revision_no' and (original_data or {}).get(k) != v
            })
            try:
                RevisionGuard().check(
                    meta_object, original_data,
                    changed_fields=guard_changed,
                    via_change_request=bool(cr_ctx.get('change_request_id')),
                    policy=revision_policy,
                    line_fields=(owner.line_fields if owner is not None else None),
                    gate_record=(owner.gate_record if owner is not None else None),
                )
            except RevisionError as e:
                return ActionResult.fail(error=e.code, message=e.message)

        if original_data:
            hierarchy_result = validate_update(
                meta_object.id, original_data, data, self.ds
            )
            if not hierarchy_result.valid:
                return ActionResult.fail(
                    error=hierarchy_result.error_code,
                    message=hierarchy_result.message
                )
        
        if not skip_rules:
            merged_data = dict(original_data) if original_data else {}
            merged_data.update(data)
            validation_result = self._validate_before_update(
                meta_object, merged_data, original_data, exclude_id=id_value
            )
            if validation_result:
                return validation_result
            
            report = self.rule_engine.execute_rules(
                meta_object, RuleTrigger.BEFORE_UPDATE, data, original_data
            )
            if not report.success:
                result = ActionResult.fail(
                    error="VALIDATION_FAILED",
                    message=_first_rule_failure_message(
                        report, "Before update validation failed")
                )
                result.rule_report = report
                return result

            # [规则模型 T-11 2026-10-03] 属性确定（默认值）规则：先于 BEFORE_SAVE 校验执行
            # [DTBO-17 D1 2026-12-26] update 挂载点显式传 BEFORE_UPDATE：声明
            # triggers=[before_update] 的规则此前永不执行（恒按 BEFORE_SAVE 过滤）。
            data, default_logs = self.rule_engine.apply_defaults(
                meta_object, data, original_data=original_data,
                trigger=RuleTrigger.BEFORE_UPDATE,
                change_source=self._resolve_change_source(),
                user_context=self._current_user_context(),
            )
            self._log_default_rules(meta_object, default_logs, mode="update")

            report = self.rule_engine.execute_rules(
                meta_object, RuleTrigger.BEFORE_SAVE, data, original_data
            )
            if not report.success:
                result = ActionResult.fail(
                    error="VALIDATION_FAILED",
                    message=_first_rule_failure_message(
                        report, "Before save validation failed")
                )
                result.rule_report = report
                return result

            data = self.rule_engine.compute(meta_object, data, original_data)
        
        try:
            version = params.get('version')
            with self.ds.transaction():
                # [M2] FR-012：状态 / 履约派生字段变更不产生版本，也不推进 revision_no
                content_candidates = {
                    k for k, v in data.items()
                    if k != 'revision_no' and original_data.get(k) != v
                } if original_data else set()
                tracked_change = bool(revision_tracking) and bool(
                    revision_service.content_changed(content_candidates)
                )
                # [S7.3 2026-11-06] 进入 posting_state 时即使无内容变更也强制留快照（G15）。
                posting_entry = bool(revision_tracking) and bool(original_data) and \
                    _document_posting_entry(meta_object, original_data, data)
                new_revision_no = None

                # [M4] 同一 change_set 内已写过版本 ⇒ 复用该版本号（父单据只 +1）
                existing_revision = None
                if tracked_change and change_set_id:
                    existing_revision = revision_service.find_revision_by_change_set(
                        self.ds,
                        owner.object_type if owner is not None else meta_object.id,
                        owner.object_id if owner is not None else id_value,
                        change_set_id,
                    )

                if tracked_change and owner is not None:
                    # [M4] 行写路径：版本号推进到父单据，行本身无 revision_no
                    if existing_revision is not None:
                        new_revision_no = int(existing_revision.get('revision_no') or 0)
                        self.ds.update(meta_object.table_name, id_value, data)
                    else:
                        new_revision_no = int(expected_revision or 1) + 1
                        if not revision_service.update_with_revision(
                            self.ds, owner.object.table_name, owner.object_id,
                            {'revision_no': new_revision_no},
                            expected_revision=expected_revision,
                        ):
                            raise RevisionError(
                                'REVISION_CONFLICT',
                                '单据已被他人修改（期望版本 %s）' % expected_revision,
                            )
                        self.ds.update(meta_object.table_name, id_value, data)
                elif tracked_change or posting_entry:
                    # FR-010（M2 等价实现）：UPDATE ... WHERE id=? AND revision_no=?
                    if existing_revision is not None:
                        new_revision_no = int(existing_revision.get('revision_no') or 0)
                        self.ds.update(meta_object.table_name, id_value, data)
                    else:
                        new_revision_no = int(expected_revision or 1) + 1
                        update_data = dict(data)
                        update_data['revision_no'] = new_revision_no
                        if not revision_service.update_with_revision(
                            self.ds, meta_object.table_name, id_value,
                            update_data, expected_revision=expected_revision,
                        ):
                            raise RevisionError(
                                'REVISION_CONFLICT',
                                '单据已被他人修改（期望版本 %s）' % expected_revision,
                            )
                        data = update_data
                elif version is not None and hasattr(self.ds, 'update_with_version'):
                    self.ds.update_with_version(
                        meta_object.table_name, id_value, data,
                        expected_version=version
                    )
                else:
                    self.ds.update(meta_object.table_name, id_value, data)
                
                if not skip_rules:
                    data["id"] = id_value
                    self.rule_engine.execute_rules(
                        meta_object, RuleTrigger.AFTER_UPDATE, data, original_data
                    )
                    self.rule_engine.execute_rules(
                        meta_object, RuleTrigger.AFTER_SAVE, data, original_data
                    )
                
                if original_data:
                    changed_fields = {
                        k: v for k, v in data.items()
                        if original_data.get(k) != v
                    }
                    if changed_fields:
                        self._cascade_guard.on_after_update(
                            meta_object.id, id_value, changed_fields
                        )
                        self._trigger_aggregate_refresh(meta_object.id, id_value, "updated")

                # [M2 FR-004] 版本记录：整单快照取更新后状态，与业务写入同事务
                if tracked_change or posting_entry:
                    content_fields = revision_service.content_changed({
                        k for k, v in data.items()
                        if k != 'revision_no' and original_data.get(k) != v
                    })
                    _after_row = None
                    if content_fields or posting_entry:
                        _after_row = self.ds.find_by_id(
                            meta_object.table_name, id_value) or {}
                    if content_fields:
                        snapshot = None
                        if owner is not None:
                            snapshot = revision_service.collect_snapshot(
                                self.ds, owner.object, owner.object_id)
                        revision_service.record(
                            self.ds, meta_object, id_value,
                            before=original_data,
                            after=self.ds.find_by_id(meta_object.table_name, id_value) or {},
                            changed_fields=content_fields,
                            revision_no=new_revision_no,
                            reason_code=reason_code,
                            change_set_id=change_set_id,
                            user=cr_ctx.get('user') or _current_actor(),
                            change_request_id=cr_ctx.get('change_request_id'),
                            owner_object_type=(owner.object_type if owner is not None else None),
                            owner_object_id=(owner.object_id if owner is not None else None),
                            line_key=(owner.line_key if owner is not None else None),
                            snapshot=snapshot,
                        )
                    elif posting_entry:
                        # [S7.3 2026-11-06] 过账时点强制快照：无内容变更也要留一条版本
                        # （回答「过账瞬间长什么样」），changed_fields 为空 = 只写版本行。
                        revision_service.record(
                            self.ds, meta_object, id_value,
                            before=original_data,
                            after=_after_row or {},
                            changed_fields=[],
                            revision_no=new_revision_no,
                            reason_code='POST',
                            change_set_id=change_set_id,
                            user=cr_ctx.get('user') or _current_actor(),
                            change_request_id=cr_ctx.get('change_request_id'),
                            owner_object_type=(owner.object_type if owner is not None else None),
                            owner_object_id=(owner.object_id if owner is not None else None),
                            line_key=(owner.line_key if owner is not None else None),
                            forced=True,
                        )

                # [M3 D4] 变更申请提交钩子：draft→submitted 时校验行内容 + 建审批任务，
                # 与状态写入同事务（失败整体回滚，不出现「已提交但无审批任务」）；
                # 其余对象零开销（不 import、不调用）。
                if meta_object.id == 'change_request' and original_data:
                    before_status = original_data.get('status')
                    after_status = data.get('status')
                    if before_status == 'draft' and after_status == 'submitted':
                        _cr = get_hook('change.request_service')
                        after_status_change = _cr.after_status_change
                        after_row = dict(original_data)
                        after_row.update(data)
                        after_status_change(
                            self.ds, original_data, after_row,
                            {
                                'actor': cr_ctx.get('user') or _current_actor(),
                                'user': cr_ctx.get('user') or _current_actor(),
                                'change_set_id': change_set_id,
                            },
                        )
            
            if original_data:
                parent_type, parent_id = self._resolve_parent_info(meta_object, original_data)
                self._write_audit_log_v2(
                    lambda trace_id=None, transaction_id=None, user_id=None, user_name=None, ip_address=None, user_agent=None, change_set_id=None, reason_code=None, exclude_fields=None: self.audit_logger.log_update(
                        object_type=meta_object.id,
                        object_id=id_value,
                        old_data=original_data,
                        new_data=data,
                        trace_id=trace_id,
                        transaction_id=transaction_id,
                        parent_object_type=parent_type,
                        parent_object_id=parent_id,
                        user_id=user_id,
                        user_name=user_name,
                        ip_address=ip_address,
                        user_agent=user_agent,
                        change_set_id=change_set_id,
                        reason_code=reason_code,
                        exclude_fields=exclude_fields
                    ),
                    reason_code=reason_code,
                    exclude_fields=exclude_fields,
                    change_set_id=change_set_id,
                )
            
            updated_data = self.ds.find_by_id(meta_object.table_name, id_value)

            # [P1 §11.2 2026-12-07] 工作条件变更 → 自动生成分类复核待办（失败不阻断保存）
            self._trigger_classification_review(
                meta_object.id, id_value, original_data, data, cr_ctx)

            result = ActionResult.ok(
                data=updated_data,
                message="{0} updated successfully".format(meta_object.name)
            )
            result.affected_rows = 1
            return result
        except ConcurrentModificationError as e:
            return ActionResult.fail(
                error="CONCURRENT_MODIFICATION",
                message=str(e)
            )
        except RevisionError as e:
            # [M2] 乐观锁冲突 / 修订闸门拦截：错误码直接透传给前端
            return ActionResult.fail(error=e.code, message=e.message)
        except Exception as e:
            # [M3] 变更申请提交钩子抛出的业务码（INVALID_CHANGE_FIELD / ...）直接透传，
            # 事务已因异常整体回滚（状态未落库、审批任务未创建）
            if e.__class__.__name__ == 'ChangeRequestError':
                return ActionResult.fail(
                    error=getattr(e, 'code', 'CHANGE_REQUEST_INVALID'),
                    message=getattr(e, 'message', str(e)),
                )
            return ActionResult.fail(
                error="UPDATE_FAILED",
                message=translate_error_message(str(e), meta_object)
            )
    
    def update_via_change_request(
        self,
        object_type: str,
        object_id: Any,
        payload: Dict[str, Any],
        expected_revision: Optional[int] = None,
        change_request_id: Optional[int] = None,
        reason_code: Optional[str] = None,
        change_set_id: Optional[str] = None,
        user: Any = None,
        line_object_type: Optional[str] = None,
    ) -> ActionResult:
        """[M3 D5] 变更申请生效的唯一写入口：复用 `_do_update` 漏斗。

        与普通 PUT 的差别只有两点：
          ① `RevisionGuard.check(..., via_change_request=True)`（partial 放行）；
          ② 版本记录 / 审计带上 `change_request_id` 与同一个 `change_set_id`。
        不新写第二条写目标表的 SQL 路径（guard / 乐观锁 / 版本 / 审计仍在 _do_update）。

        payload:
          扁平 dict = 头字段（key 可为 field id 或 db_column）；
          或 {'header': {...}, 'lines': {line_id: {...}}}（line_id 为目标行主键）。

        expected_revision: 提交时冻结的目标 revision_no，不匹配直接返回
          `REVISION_CONFLICT`（不写任何版本）。

        Returns: ActionResult；成功时附 `change_set_id` / `change_request_id`。
        """
        from meta.core.models import registry

        meta_object = registry.get(object_type)
        if meta_object is None:
            return ActionResult.fail(
                error="OBJECT_NOT_FOUND",
                message="未知对象类型: %s" % object_type,
            )

        header_payload, line_payloads = self._split_change_payload(payload)
        line_object = None
        if line_payloads:
            line_object = self._resolve_line_object(object_type, line_object_type)
            if line_object is None:
                return ActionResult.fail(
                    error="LINE_OBJECT_NOT_FOUND",
                    message="无法定位 %s 的行对象，请显式传 line_object_type" % object_type,
                )

        original = self.ds.find_by_id(meta_object.table_name, object_id)
        if not original:
            return ActionResult.fail(
                error="NOT_FOUND",
                message="记录不存在: %s#%s" % (object_type, object_id),
            )
        if expected_revision is not None \
                and original.get('revision_no') != expected_revision:
            return ActionResult.fail(
                error="REVISION_CONFLICT",
                message="单据已被他人修改（期望版本 %s，当前 %s）" % (
                    expected_revision, original.get('revision_no')),
                status_code=409,
            )

        # 行存在性预检：必须在事务前完成，避免事务中途 return 造成部分提交
        for line_id in sorted(line_payloads, key=str):
            if not self.ds.find_by_id(line_object.table_name, line_id):
                return ActionResult.fail(
                    error="LINE_NOT_FOUND",
                    message="目标行不存在: %s#%s" % (line_object.id, line_id),
                    status_code=400,
                )

        ctx = {
            'change_request_id': change_request_id,
            'reason_code': reason_code,
            'change_set_id': change_set_id or f"cs_{uuid.uuid4().hex[:16]}",
            'user': user,
        }

        try:
            with self.ds.transaction():
                for line_id in sorted(line_payloads, key=str):
                    line_result = self._do_update(
                        line_object, {'id': line_id, **line_payloads[line_id]},
                        change_request_ctx=ctx,
                    )
                    if not line_result.success:
                        raise _FunnelAbort(line_result)

                # [M3 T5] 仅行级变更的申请（header_payload 为空）跳过抬头写入，
                # 否则 `_do_update` 会以 `NO_DATA_TO_UPDATE` 让整次生效失败。
                if header_payload:
                    header_result = self._do_update(
                        meta_object, {'id': object_id, **header_payload},
                        change_request_ctx=ctx,
                    )
                    if not header_result.success:
                        raise _FunnelAbort(header_result)
                else:
                    # [M4] 行级变更会推进父单据 revision_no，回执必须取落库后的当前行
                    current = self.ds.find_by_id(meta_object.table_name, object_id) or original
                    header_result = ActionResult.ok(
                        data=current,
                        message="{0} unchanged (line-only change request)".format(
                            meta_object.name),
                    )
                    header_result.affected_rows = 0
        except _FunnelAbort as abort:
            return abort.result

        header_result.change_set_id = ctx['change_set_id']
        header_result.change_request_id = change_request_id
        return header_result

    @staticmethod
    def _split_change_payload(payload: Dict[str, Any]):
        """把生效 payload 拆成 (头字段 dict, {line_id: 行字段 dict})"""
        payload = payload or {}
        if 'header' in payload or 'lines' in payload:
            header = dict(payload.get('header') or {})
            lines = {k: dict(v or {}) for k, v in (payload.get('lines') or {}).items()}
            return header, lines
        return dict(payload), {}

    @staticmethod
    def _resolve_line_object(header_object_type: str, line_object_type=None):
        """定位头对象的行对象（显式指定优先；否则仅当唯一子对象时自动推断）"""
        from meta.core.models import registry

        if line_object_type:
            return registry.get(line_object_type)
        children = [
            obj for obj in registry.all()
            if getattr(obj, 'parent_object', '') == header_object_type
        ]
        return children[0] if len(children) == 1 else None

    def _write_delete_blocked_audit(
        self,
        meta_object: MetaObject,
        id_value: Any,
        original_data: Optional[Dict[str, Any]],
        action_label: str,
        error_code: str,
        message: str,
    ) -> None:
        """[FIX 2026-06-12] 记录"删除被拒/失败"审计, 让审计链完整可追溯。

        当 delete 被 FK / restrict_on / deletability / 业务规则拦截, 或 SQL 异常时,
        写一条 action=DELETE_BLOCKED|DELETE_FAILED 审计, 保留原 record snapshot + 失败原因,
        便于排查"为什么没有 DELETE 审计"。

        审计失败不影响业务失败结果, 最多 warning 日志。
        """
        if not original_data:
            return
        try:
            parent_type, parent_id = self._resolve_parent_info(meta_object, original_data)
            self._write_audit_log_v2(
                lambda trace_id=None, transaction_id=None, user_id=None, user_name=None, ip_address=None, user_agent=None, change_set_id=None, reason_code=None, exclude_fields=None: self.audit_logger.log(
                    object_type=meta_object.id,
                    object_id=id_value,
                    action=action_label,
                    extra_data={
                        "blocked": True,
                        "error_code": error_code,
                        "message": message,
                        "record_snapshot": original_data,
                    },
                    trace_id=trace_id,
                    transaction_id=transaction_id,
                    parent_object_type=parent_type,
                    parent_object_id=parent_id,
                    user_id=user_id,
                    user_name=user_name,
                    ip_address=ip_address,
                    user_agent=user_agent,
                    change_set_id=change_set_id,
                    reason_code=reason_code,
                )
            )
        except Exception as audit_err:
            logger.warning(
                "[Audit] Failed to write delete-blocked audit: %s", audit_err
            )

    def _do_delete(self, meta_object: MetaObject, params: Dict[str, Any],
                   skip_rules: bool = False) -> ActionResult:
        """执行删除操作"""
        # [FIX v1.2.19 2026-06-20] 写路径 dim scope 校验 (防止 ManageService 绕过拦截器链)
        scope_error = self._check_write_scope(meta_object, 'crud_delete', params)
        if scope_error:
            return scope_error

        id_value = params.get("id")
        if id_value is None:
            return ActionResult.fail(
                error="MISSING_ID",
                message="Parameter 'id' is required"
            )

        original_data = None
        try:
            original_data = self.ds.find_by_id(meta_object.table_name, id_value)
        except:
            pass

        if not original_data:
            obj_display = meta_object.name or meta_object.id
            return ActionResult.fail(
                error="NOT_FOUND",
                message=f"记录不存在: {obj_display}"
            )

        if original_data:
            # [FIX BUG-V011 2026-06-26] 如果 schema 中所有 child 关联都是 cascade_delete=true
            # 跳过 hierarchy_result 检查, 让 cascade_service 真正执行级联删除
            # 案例: SDLKFJL (product 335) 含 1 个 version, 旧代码报"存在 1 个子元素"
            #       实际 product.yaml associations[].cascade_delete: true 应级联
            if self._all_children_cascade_delete(meta_object):
                logger.debug(
                    f'[BUG-V011] skip validate_delete for {meta_object.id}({id_value}) '
                    f'- all children are cascade_delete=true'
                )
            else:
                hierarchy_result = validate_delete(
                    meta_object.id, id_value, self.ds
                )
                if not hierarchy_result.valid:
                    self._write_delete_blocked_audit(
                        meta_object, id_value, original_data,
                        action_label="DELETE_BLOCKED",
                        error_code=hierarchy_result.error_code or "HIERARCHY_BLOCKED",
                        message=hierarchy_result.message,
                    )
                    return ActionResult.fail(
                        error=hierarchy_result.error_code,
                        message=hierarchy_result.message
                    )

        if not skip_rules and original_data:
            if not self._check_deletability(meta_object, original_data):
                msg = getattr(meta_object.deletability, 'message', None) or '该记录不可删除'
                self._write_delete_blocked_audit(
                    meta_object, id_value, original_data,
                    action_label="DELETE_BLOCKED",
                    error_code="CANNOT_DELETE",
                    message=msg,
                )
                return ActionResult.fail(
                    error="CANNOT_DELETE",
                    message=msg
                )

            # [FIX BUG-V061 2026-07-12] 角色删除支持级联清理子表
            # 背景: _check_reverse_fk_references 只能从 other_obj.relations[] (且为 dict) 读
            #       cascade_delete, 但 role 引用表 (permission_set_permissions / permission_set_menu_permissions /
            #       permission_rules / permission_set_data_permissions / permission_set_dimension_scopes)
            #       schema 中均无 relations 节, 导致删除角色永远卡在 FK check.
            # 修复: role 删除前先清空所有引用此 role 的中间表, 再走 FK check.
            # [v138 2026-10-30] 权限双轨收口：删除对象从 'role' 改为 'permission_set'
            # （role.yaml 已退役，级联清理目标表本来就是 permission_set_*）
            if meta_object.id in ('permission_set', 'role'):
                self._cascade_pre_delete_role(id_value)

            ref_errors = self._check_reverse_fk_references(meta_object, id_value)
            if ref_errors:
                self._write_delete_blocked_audit(
                    meta_object, id_value, original_data,
                    action_label="DELETE_BLOCKED",
                    error_code="REFERENTIAL_INTEGRITY",
                    message="; ".join(ref_errors),
                )
                return ActionResult.fail(
                    error="REFERENTIAL_INTEGRITY",
                    message="; ".join(ref_errors)
                )

            restrict_errors = self._check_deletion_policy_restrict(meta_object, id_value)
            if restrict_errors:
                self._write_delete_blocked_audit(
                    meta_object, id_value, original_data,
                    action_label="DELETE_BLOCKED",
                    error_code="RESTRICT_ON_DELETE",
                    message="; ".join(restrict_errors),
                )
                return ActionResult.fail(
                    error="RESTRICT_ON_DELETE",
                    message="; ".join(restrict_errors)
                )

            report = self.rule_engine.execute_rules(
                meta_object, RuleTrigger.BEFORE_DELETE, original_data
            )
            if not report.success:
                self._write_delete_blocked_audit(
                    meta_object, id_value, original_data,
                    action_label="DELETE_BLOCKED",
                    error_code="VALIDATION_FAILED",
                    message="Before delete validation failed",
                )
                result = ActionResult.fail(
                    error="VALIDATION_FAILED",
                    message="Before delete validation failed"
                )
                result.rule_report = report
                return result

        try:
            self._cleanup_m2m_tables(meta_object, id_value)
            # [FIX BUG-V014 2026-06-26] 同步调用 CascadeInterceptor.before_action
            # 旧问题: manage_service.batch_delete → executor.execute(meta_obj, "crud_delete")
            #         走 _do_delete 路径, 绕过了 BOFramework 拦截器链.
            #         当 product.yaml associations[].cascade_delete=true 时,
            #         _do_delete 直接 SQL DELETE → FK constraint failed
            #         (实际需要先 DELETE versions WHERE product_id=?)
            # 修复: 直接构造 ActionContext 同步跑 CascadeInterceptor, 让 batch_delete 也能级联.
            # 与 BOFramework 路径行为一致 (CascadeInterceptor.priority=48).
            try:
                from meta.core.action_context import ActionContext
                from meta.core.interceptors.cascade_interceptor import CascadeInterceptor
                from meta.core.interceptors.audit_interceptor import AuditInterceptor

                # [L11.3 fix 2026-07-13] DELETE 二次确认 — 防止 AI/用户误删关键实体
                # 必须带 X-Confirm-Delete: <uuid> header, 二次确认才能继续
                # 设计: 不强制 (向后兼容), 但要求危险操作显式 confirm
                # 触发条件: (1) object_type 是 P0 关键实体 (role/user/org/permission)
                #          (2) 关联引用 > 0 (会触发级联)
                #          (3) 用户没传 X-Confirm-Delete header
                from flask import request as _flask_req
                _critical_types = ('role', 'user', 'org', 'permission', 'product')
                if meta_object.object_name in _critical_types:
                    _confirm = _flask_req.headers.get('X-Confirm-Delete', '').strip()
                    if not _confirm:
                        # 自动生成 confirm token 写入 audit_log
                        import uuid as _uuid
                        _token = str(_uuid.uuid4())
                        # 检查级联引用数
                        _ref_count = 0
                        try:
                            from meta.core.sql_connection_pool import get_conn
                            with get_conn() as _conn:
                                _cur = _conn.cursor()
                                # 简化: 只查 permission_set_permissions
                                if meta_object.object_name == 'role':
                                    _cur.execute("SELECT COUNT(*) FROM permission_set_permissions WHERE permission_set_id = ?", (id_value,))
                                    _ref_count = _cur.fetchone()[0]
                        except Exception:
                            pass
                        if _ref_count > 0:
                            return self._json(409, {
                                "error": f"confirm required for {meta_object.object_name}#{id_value} deletion ({_ref_count} references)",
                                "confirm_required": True,
                                "confirm_token": _token,
                                "hint": f"retry with header: X-Confirm-Delete: {_token}",
                                "object_type": meta_object.object_name,
                                "object_id": id_value,
                                "cascade_ref_count": _ref_count,
                            })

                # 构造 CascadeInterceptor 需要的最小 ctx
                cascade_ctx = ActionContext(
                    meta_object=meta_object,
                    action='crud_delete',
                    params={'id': id_value},
                    data_source=self.ds,
                    old_data=original_data,
                    tenant_id=(original_data or {}).get('tenant_id'),
                )
                # [BUG-V014] 同步运行 before_action:
                # 1. 清理 annotations (target_type/object_id)
                # 2. 清理 association 关联表
                # 3. 递归级联删除 composition children
                CascadeInterceptor().before_action(cascade_ctx)
                logger.info(
                    f'[BUG-V014] CascadeInterceptor.before_action executed for '
                    f'{meta_object.id}({id_value})'
                )
            except Exception as cascade_err:
                logger.warning(f'[BUG-V014] CascadeInterceptor failed (continue): {cascade_err}')

            with self.ds.transaction():
                if meta_object.soft_delete:
                    delete_field = meta_object.soft_delete_field
                    delete_data = {delete_field: meta_object.soft_delete_value}

                    if hasattr(self.ds, 'update'):
                        self.ds.update(meta_object.table_name, id_value, delete_data)

                    if not skip_rules and original_data:
                        original_data[delete_field] = meta_object.soft_delete_value
                        self.rule_engine.execute_rules(
                            meta_object, RuleTrigger.AFTER_DELETE, original_data
                        )
                else:
                    try:
                        cursor = self.ds.execute(
                            f"DELETE FROM {meta_object.table_name} WHERE id = ?",
                            (id_value,)
                        )
                        if cursor is not None:
                            rowcount = getattr(cursor, 'rowcount', None)
                            if rowcount is not None and rowcount == 0:
                                obj_display = meta_object.name or meta_object.id
                                return ActionResult.fail(
                                    error="NOT_FOUND",
                                    message=f"记录不存在: {obj_display}"
                                )
                    except Exception as e:
                        # [FIX 2026-06-12] SQL DELETE 失败（典型：FK 违反）必须冒泡，
                        # 不能 silently 吞错 → 之前 bug：函数继续走 AFTER_DELETE + 审计 +
                        # 返回 ActionResult.ok，前端看到"成功"但记录未删（"没有成功，也没有报错"）
                        logger.warning(f"[_do_delete] DELETE execution error: {e}")
                        # [FIX 2026-10-31] 之前直接把原始 SQLite 报错透出给用户
                        # ("删除失败（数据库约束）: FOREIGN KEY constraint failed")。
                        # 注意: 不能复用 translate_error_message —— 它面向"引用字段不存在"
                        # (写入场景), 删除场景下语义错误。这里给出删除语义的友好提示,
                        # 保留"数据库约束"关键词供既有断言/日志检索使用。
                        obj_label = meta_object.name or meta_object.id
                        friendly_message = (
                            f"删除失败（数据库约束）: {obj_label} 仍被其他对象引用，无法删除"
                        )
                        self._write_delete_blocked_audit(
                            meta_object, id_value, original_data,
                            action_label="DELETE_FAILED",
                            error_code="DELETE_FAILED",
                            message=friendly_message,
                        )
                        return ActionResult.fail(
                            error="DELETE_FAILED",
                            message=friendly_message,
                        )

                    if not skip_rules and original_data:
                        self.rule_engine.execute_rules(
                            meta_object, RuleTrigger.AFTER_DELETE, original_data
                        )

            if original_data:
                parent_type, parent_id = self._resolve_parent_info(meta_object, original_data)
                self._write_audit_log_v2(
                    lambda trace_id=None, transaction_id=None, user_id=None, user_name=None, ip_address=None, user_agent=None, change_set_id=None, reason_code=None, exclude_fields=None: self.audit_logger.log_delete(
                        object_type=meta_object.id,
                        object_id=id_value,
                        data=original_data,
                        trace_id=trace_id,
                        transaction_id=transaction_id,
                        parent_object_type=parent_type,
                        parent_object_id=parent_id,
                        user_id=user_id,
                        user_name=user_name,
                        ip_address=ip_address,
                        user_agent=user_agent,
                        change_set_id=change_set_id,
                        reason_code=reason_code
                    )
                )
                self._trigger_aggregate_refresh(meta_object.id, id_value, "deleted")

            result = ActionResult.ok(
                message="{0} deleted successfully".format(meta_object.name)
            )
            result.affected_rows = 1
            return result
        except Exception as e:
            self._write_delete_blocked_audit(
                meta_object, id_value, original_data,
                action_label="DELETE_FAILED",
                error_code="DELETE_FAILED",
                message=translate_error_message(str(e), meta_object),
            )
            return ActionResult.fail(
                error="DELETE_FAILED",
                message=translate_error_message(str(e), meta_object)
            )
    
    def _execute_batch(self, meta_object: MetaObject, action: MetaAction,
                       params: Dict[str, Any], skip_rules: bool = False) -> ActionResult:
        """执行批量操作"""
        action_name = action.id.lower()
        
        if "import" in action_name or "batch" in action_name:
            return self._do_batch_insert(meta_object, params)
        elif "export" in action_name:
            return self._do_export(meta_object, params)
        else:
            return ActionResult.fail(
                error="UNSUPPORTED_BATCH_ACTION",
                message="Batch action '{0}' is not supported".format(action.id)
            )
    
    def _write_audit_log_v2(self, audit_fn, reason_code=None, exclude_fields=None,
                            change_set_id=None):
        """V2 审计日志写入 — 参考 SAP V2 Update 模式

        业务事务提交后，审计日志通过 AsyncAuditWriter 异步写入。
        审计写入失败不影响业务结果，仅记录 warning 日志。
        自动从 Flask g 对象获取 trace_id / transaction_id / 用户上下文。

        测试环境下完全跳过审计日志写入（避免 audit_logs 表缺失导致的测试失败）。

        [FIX 2026-09-06 审计断链] 原判断 TESTING=true，但 .env 常置 TESTING=true（开发环境
        也生效），导致 ActionExecutor 路径（导入/管理动作/运维）的审计在开发环境被静默跳过。
        改为仅在 pytest 环境跳过；非 pytest 下 AsyncAuditWriter.submit 在 worker 未启动时
        会自动降级同步写入，不丢日志。
        """
        try:
            import os
            # [审计测试 escape hatch] pytest 默认跳过审计写入（避免 audit_logs 表缺失的测试失败）。
            # 但审计测试（test_audit_interceptor_unified.py 等）需要验证"审计确实写入"，
            # 用 AUDIT_WRITE_IN_PYTEST=1 覆盖短路，让审计日志真正落库。
            if os.environ.get('PYTEST_CURRENT_TEST') is not None \
                    and os.environ.get('AUDIT_WRITE_IN_PYTEST') != '1':
                logger.debug("[AuditLog] Skipping audit log write in pytest mode")
                return

            # [M1] 业务「一次保存」语义的变更集 ID：每次审计写入动作生成一个，
            # 同一次保存扇出的多条审计行共享同一 change_set_id。
            # 与 transaction_id（事务级归组）解耦，不能放在 AuditLogger 实例属性上
            # （异步 worker 线程会串号）。
            # [M2 D4] 调用方（_do_update）可传入入口生成的 ID，使版本记录与审计行同组。
            if not change_set_id:
                change_set_id = f"cs_{uuid.uuid4().hex[:16]}"

            trace_id = None
            transaction_id = None
            user_id = None
            user_name = None
            ip_address = None
            user_agent = None
            try:
                from flask import g, request
                trace_id = getattr(g, 'trace_id', None)
                transaction_id = getattr(g, 'transaction_id', None)
                # [FIX 2026-06-19] 业务人员看不到完整操作的根因: 62% 日志无 tx/trace
                # 这里自动生成, 即使 Flask g context 没有也能让所有 audit_log 归组
                if not transaction_id:
                    transaction_id = f"tx_{uuid.uuid4().hex[:16]}"
                    try:
                        g.transaction_id = transaction_id
                    except Exception:
                        pass
                if not trace_id:
                    trace_id = f"tr_{uuid.uuid4().hex[:16]}"
                    try:
                        g.trace_id = trace_id
                    except Exception:
                        pass
                # [FIX Bug3 2026-06-09] 显式从 g.current_user 读取用户信息，
                # 避免异步执行时 audit_logger._current_user 已被重置/被覆盖
                current_user = getattr(g, 'current_user', None)
                if isinstance(current_user, dict):
                    user_id = current_user.get('user_id') or current_user.get('id')
                    user_name = current_user.get('display_name') or current_user.get('username')
                try:
                    if request is not None:
                        ip_address = request.headers.get('X-Forwarded-For', request.remote_addr)
                        if ip_address and ',' in ip_address:
                            ip_address = ip_address.split(',')[0].strip()
                        user_agent = request.headers.get('User-Agent', '')
                except RuntimeError:
                    pass
            except (ImportError, RuntimeError):
                pass

            from meta.core.async_audit_writer import async_audit_writer, AUDIT_ASYNC_ENABLED
            # [FIX 2026-06-18] 事务期间强制同步写入:
            # 当 self.ds.in_transaction=True 时, 不能用 async_audit_writer.
            # 原因: async_audit_writer 用 worker thread + 独立 SQLite 连接
            # 写 audit_logs, 这部分写入不在主事务范围内, 主事务 rollback
            # 时 audit log 不会跟着回滚, 导致业务回滚但审计仍然存在
            # (例如用户报告: TEST111 + 2 个同名 version, 失败时第 1 个
            # version 的 audit log 仍然落库, 不符合 all-or-nothing).
            # 事务内直接同步调用 audit_fn, 让 audit insert 加入当前
            # 事务, 共享 commit/rollback 生命周期.
            # [§6.5.3 P0] 事务判断与包装都用**审计库**：审计可能落在平台库, 而业务
            # 事务在应用库 —— 用业务库的 in_transaction 判断会误判"已在事务中"。
            audit_ds = self.audit_logger.audit_ds
            in_txn = False
            try:
                in_txn = bool(getattr(audit_ds, 'in_transaction', False))
            except Exception:
                in_txn = False
            if in_txn:
                logger.debug(
                    "[AuditLog] In transaction, writing audit synchronously "
                    "(txn_id=%s) to ensure atomicity with business data",
                    transaction_id,
                )
                try:
                    audit_fn(
                        trace_id=trace_id,
                        transaction_id=transaction_id,
                        user_id=user_id,
                        user_name=user_name,
                        ip_address=ip_address,
                        user_agent=user_agent,
                        change_set_id=change_set_id,
                        reason_code=reason_code,
                        exclude_fields=exclude_fields,
                    )
                except Exception as e:
                    logger.warning(
                        "[AuditLog] sync write inside transaction failed (will NOT fail business): %s",
                        str(e),
                    )
            elif AUDIT_ASYNC_ENABLED and async_audit_writer._ds is not None:
                # [租户模型 P2] 在请求线程捕获租户，worker 线程据此恢复上下文
                from meta.core.tenant_context import current_tenant_id

                async_audit_writer.submit(
                    audit_fn,
                    trace_id=trace_id,
                    transaction_id=transaction_id,
                    user_id=user_id,
                    user_name=user_name,
                    ip_address=ip_address,
                    user_agent=user_agent,
                    change_set_id=change_set_id,
                    reason_code=reason_code,
                    exclude_fields=exclude_fields,
                    tenant_id=current_tenant_id(),
                )
            else:
                with audit_ds.transaction():
                    audit_fn(
                        trace_id=trace_id,
                        transaction_id=transaction_id,
                        user_id=user_id,
                        user_name=user_name,
                        ip_address=ip_address,
                        user_agent=user_agent,
                        change_set_id=change_set_id,
                        reason_code=reason_code,
                        exclude_fields=exclude_fields,
                    )
        except Exception as e:
            logger.warning("Audit log V2 write failed: %s", str(e))
    
    def _do_batch_insert(self, meta_object: MetaObject, 
                         params: Dict[str, Any]) -> ActionResult:
        """批量插入"""
        data_list = params.get("data", params.get("items", []))
        
        if not data_list:
            return ActionResult.fail(
                error="NO_DATA",
                message="No data provided for batch insert"
            )
        
        fields = meta_object.get_persistent_fields()
        prepared_list = []
        
        for item in data_list:
            data = self._prepare_data(fields, item, for_create=True)
            if data:
                prepared_list.append(data)
        
        if not prepared_list:
            return ActionResult.fail(
                error="NO_VALID_DATA",
                message="No valid data to insert"
            )
        
        try:
            count = self.ds.batch_insert(meta_object.table_name, prepared_list)
            result = ActionResult.ok(
                data={"inserted_count": count},
                message="Successfully inserted {0} records".format(count)
            )
            result.affected_rows = count
            
            self._write_audit_log_v2(
                lambda trace_id=None, transaction_id=None, user_id=None, user_name=None, ip_address=None, user_agent=None, change_set_id=None, reason_code=None, exclude_fields=None: self.audit_logger.log_create(
                    object_type=meta_object.id,
                    object_id=0,
                    data={'batch_inserted_count': count, 'object_type': meta_object.id},
                    trace_id=trace_id,
                    transaction_id=transaction_id,
                    user_id=user_id,
                    user_name=user_name,
                    ip_address=ip_address,
                    user_agent=user_agent,
                    change_set_id=change_set_id,
                    reason_code=reason_code
                )
            )
            
            return result
        except Exception as e:
            return ActionResult.fail(
                error="BATCH_INSERT_FAILED",
                message=str(e)
            )
    
    def _do_export(self, meta_object: MetaObject, 
                   params: Dict[str, Any]) -> ActionResult:
        """导出数据"""
        filters = dict(params.get("filters") or {})

        # [租户模型 P2] 导出与列表同口径：租户域表强制按当前租户过滤，
        # 避免通过 action 导出跨租户数据（覆盖调用方传入的 tenant_id）。
        try:
            from meta.core.tenant_context import current_tenant_id, is_enforce_enabled
            from meta.core.tenant_sql_guard import has_tenant_column
            from meta.core.tenancy import is_tenant_scoped

            table = meta_object.table_name
            if is_enforce_enabled() and is_tenant_scoped(table) and has_tenant_column(self.ds, table):
                filters['tenant_id'] = current_tenant_id()
        except Exception:  # noqa: BLE001 - 探针失败不阻断导出
            logger.debug('[ActionExecutor._do_export] tenant 过滤跳过 table=%s',
                         getattr(meta_object, 'table_name', None))

        try:
            records = self.ds.find(meta_object.table_name, filters=filters)
            return ActionResult.ok(
                data=records,
                message="Exported {0} records".format(len(records))
            )
        except Exception as e:
            return ActionResult.fail(
                error="EXPORT_FAILED",
                message=str(e)
            )
    
    def _execute_business(self, meta_object: MetaObject, action: MetaAction,
                          params: Dict[str, Any]) -> ActionResult:
        """执行业务操作 - 支持声明式 behavior 配置"""
        if action.behavior:
            return self._execute_declarative_business(meta_object, action, params)

        return ActionResult.fail(
            error="BUSINESS_ACTION_NOT_IMPLEMENTED",
            message="Business action '{0}' needs custom implementation".format(action.id)
        )

    def _execute_declarative_business(self, meta_object: MetaObject,
                                       action: MetaAction,
                                       params: Dict[str, Any]) -> ActionResult:
        """执行声明式业务操作"""
        from meta.core.condition_evaluator import ConditionEvaluator

        if action.behavior.precondition:
            pc = action.behavior.precondition
            record_id = params.get("id")
            record = {}
            if record_id:
                try:
                    record = self.ds.find_by_id(meta_object.table_name, record_id) or {}
                except Exception:
                    pass

            context = {"self": record, "parameters": params}
            evaluator = ConditionEvaluator()
            can_execute, msg = evaluator.evaluate_with_message(
                pc.condition,
                pc.message or "前置条件不满足",
                context=context,
            )
            if not can_execute:
                return ActionResult.fail(
                    error="PRECONDITION_FAILED",
                    message=msg,
                )

        if not action.behavior.effects:
            return ActionResult.ok(
                data=params,
                message="Action '{0}' executed (no effects)".format(action.id),
            )

        record_id = params.get("id")
        if not record_id:
            return ActionResult.fail(
                error="MISSING_ID",
                message="Business action requires 'id' parameter",
            )

        record = None
        try:
            record = self.ds.find_by_id(meta_object.table_name, record_id)
        except Exception:
            pass

        if not record:
            return ActionResult.fail(
                error="NOT_FOUND",
                message="{0} with id={1} not found".format(meta_object.name, record_id),
            )

        for effect in action.behavior.effects:
            if effect.type == "set_fields":
                result = self._apply_set_fields_effect(
                    meta_object, record, record_id, effect, params
                )
                if not result.success:
                    return result
                record = result.data or record
            elif effect.type == "trigger":
                if effect.handler:
                    try:
                        handler_func = self._resolve_handler(effect.handler)
                        if handler_func:
                            handler_func(meta_object, record, params, self.ds)
                    except Exception as e:
                        logger.warning("Handler '%s' failed: %s", effect.handler, e)

        updated_record = None
        try:
            updated_record = self.ds.find_by_id(meta_object.table_name, record_id)
        except Exception:
            pass

        return ActionResult.ok(
            data=updated_record or record,
            message="Action '{0}' executed successfully".format(action.id),
        )

    def _apply_set_fields_effect(self, meta_object: MetaObject,
                                  record: Dict[str, Any],
                                  record_id: Any,
                                  effect: "ActionEffect",
                                  params: Dict[str, Any]) -> ActionResult:
        """应用 set_fields 效果

        [FIX 2026-06-12] 审计合规修复:
        - 之前: self.ds.update(table, id, data) → 走 raw SQL, 绕过 audit_logs
        - 现在: 通过 BOFramework.update() 走完整拦截器链
          (PermissionInterceptor → DataPermissionInterceptor → CascadeInterceptor →
           AuditInterceptor → BusinessLogInterceptor → PersistenceInterceptor →
           ActionRegistry.update → ActionExecutor.execute('crud_update') →
           ActionExecutor._do_update → _write_audit_log_v2 → audit_logs 表)

        这样 business action 的 set_fields 效果也能产生 audit log,
        比如 set_current action 把 is_current=true 写到自己身上也会有审计记录。

        - 同时, audit_aspect 的 auto_fill (created_by/updated_by) 也会被填充
        - 兜底: 如果 BOFramework.update() 失败 (例如 bo_framework 不可用), 回退到 raw SQL
          (保留旧行为, 不阻塞 action 流程)
        """
        update_data = {}
        for field_name, field_value in effect.fields.items():
            resolved_value = self._resolve_field_value(field_value, record, params)
            field = meta_object.get_field(field_name)
            db_col = field.db_column if field else field_name
            update_data[db_col] = resolved_value

        if not update_data:
            return ActionResult.ok(data=record)

        # 1) 优先走 BOFramework.update() 触发 audit log
        try:
            from meta.core.bo_framework import bo_framework as _bo

            # 同步 user context (从 Flask g.current_user / executor._request_context)
            self._sync_user_context_for_business_action()

            bo_result = _bo.update(meta_object.id, record_id, update_data)
            if bo_result and bo_result.success:
                # 用更新后的 record (bo_result.data 包含新值) 刷新本地 record
                if isinstance(bo_result.data, dict):
                    record.update(bo_result.data)
                else:
                    record.update(update_data)
                return ActionResult.ok(
                    data=record,
                    message=bo_result.message or "set_fields effect applied via BO framework",
                )
            else:
                # BO framework 失败 (例如权限被拒) - 不再静默回退到 raw SQL, 因为
                # 那会导致 audit 不一致 (raw SQL 没 audit log, 但业务上字段已写？)
                # 实际上 _bo.update() 在 permission denied 时也会 fail 不写, 所以失败
                # 是合理的, 应当冒泡
                logger.warning(
                    f"[set_fields_effect] BOFramework.update failed for "
                    f"{meta_object.id}#{record_id}: {bo_result.message if bo_result else 'No result'}"
                )
                return ActionResult.fail(
                    error=bo_result.error if bo_result else "SET_FIELDS_FAILED",
                    message=bo_result.message if bo_result else "BO framework update failed",
                )
        except Exception as e:
            # [FIX 2026-06-12] BO framework 不可用 / 异常时, 不再 fallback raw SQL
            # (raw SQL 会让 audit 与业务不一致). 直接报错让 caller 处理.
            # 唯一例外: 当 bo_framework 真的 import 失败 (例如单元测试环境),
            # 才走 raw SQL 兜底, 保持向后兼容.
            error_msg = str(e)
            is_bootstrap_failure = (
                'ImportError' in error_msg
                or 'cannot import' in error_msg
                or 'bo_framework' in error_msg
                or isinstance(e, ImportError)
            )
            if is_bootstrap_failure:
                logger.warning(
                    f"[set_fields_effect] BOFramework not available ({e}), "
                    f"falling back to raw SQL (no audit log)"
                )
                try:
                    self.ds.update(meta_object.table_name, record_id, update_data)
                    record.update(update_data)
                    return ActionResult.ok(data=record)
                except Exception as inner_e:
                    return ActionResult.fail(
                        error="SET_FIELDS_FAILED",
                        message=str(inner_e),
                    )
            # 其他异常 (运行时错误) 应当冒泡
            return ActionResult.fail(
                error="SET_FIELDS_FAILED",
                message=f"BOFramework.update raised: {e}",
            )

    def _sync_user_context_for_business_action(self) -> None:
        """[FIX 2026-06-12] business action 调 BOFramework.update() 前同步 user context.

        ActionExecutor 自己的 audit_logger._current_user 是独立的属性, 跟 BOFramework
        _user_context 无关。set_current action 处理过程中, audit_logger 可能没设 user,
        导致 BOFramework.update() 内部的 audit log 写时 user_id/user_name 为空。

        同步策略:
          1) 从 Flask g.current_user (auth_middleware 已设) 拿 user_id/user_name/ip
          2) 写到 bo_framework._user_context (走 set_user_context)
          3) 找到 PersistenceInterceptor._registry.executor, 调 set_audit_user()
             (同时写 audit_logger._current_user + _pseudo_resolver._user_context)
        """
        try:
            from flask import g, request
            from meta.core.bo_framework import bo_framework as _bo
            from meta.core.user_context import current_user as get_current_user

            current_user = (
                get_current_user()
                or getattr(g, 'current_user', None)
                or self._request_context.get('user')
                or {}
            )
            if not current_user:
                return

            user_id = current_user.get('user_id') or current_user.get('id')
            display = current_user.get('display_name') or ''
            username = current_user.get('username') or ''
            # [FIX 2026-06-19 D.2 v3] 优先用 display_name, 不要拼接 "display (username)"
            # 之前 "Admin (admin)" 业务人员看不懂, 现在统一只用 display_name
            user_name = display or username or ''
            try:
                ip_address = request.remote_addr
            except RuntimeError:
                ip_address = ''
            try:
                user_agent = request.headers.get('User-Agent', '')
            except RuntimeError:
                user_agent = ''

            _bo.set_user_context(
                user_id=user_id,
                user_name=user_name,
                ip_address=ip_address,
                tenant_id=current_user.get('tenant_id'),
            )

            for interceptor in getattr(_bo, 'interceptors', []) or []:
                cls_name = interceptor.__class__.__name__
                if cls_name != 'PersistenceInterceptor':
                    continue
                registry = getattr(interceptor, '_registry', None)
                if registry is None:
                    continue
                executor = getattr(registry, 'executor', None)
                if executor is None:
                    continue
                if hasattr(executor, 'set_audit_user'):
                    executor.set_audit_user(
                        user_id=user_id,
                        user_name=user_name,
                        ip_address=ip_address,
                        user_agent=user_agent,
                    )
                break
        except Exception as e:
            logger.debug(f"[set_fields_effect] User context sync skipped: {e}")

    def _resolve_field_value(self, expression: Any, record: Dict[str, Any],
                              params: Dict[str, Any]) -> Any:
        """解析字段值表达式，支持伪变量"""
        if not isinstance(expression, str):
            return expression

        if expression == "$now":
            return datetime.now().isoformat()
        elif expression == "$user.id":
            return self._pseudo_resolver._user_context.get("user_id", "")
        elif expression == "$user.name":
            return self._pseudo_resolver._user_context.get("user_name", "")
        elif expression == "$uuid":
            import uuid
            return str(uuid.uuid4())
        elif expression.startswith("$parameters."):
            param_name = expression[len("$parameters."):]
            return params.get(param_name, expression)
        elif expression.startswith("$self."):
            field_name = expression[len("$self."):]
            return record.get(field_name, expression)
        else:
            return expression

    def _resolve_handler(self, handler_path: str):
        """解析 handler 函数路径"""
        try:
            parts = handler_path.rsplit(".", 1)
            if len(parts) == 2:
                module_path, func_name = parts
                import importlib
                module = importlib.import_module(module_path)
                return getattr(module, func_name, None)
        except Exception:
            pass
        return None
    
    def _compute_hierarchy_path(self, meta_object: MetaObject, data: Dict[str, Any], 
                                 params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """
        计算层级路径
        
        如果对象有层级路径字段，自动计算并填充
        """
        hierarchy_field = meta_object.get_hierarchy_path_field()
        if not hierarchy_field:
            return data
        
        separator = hierarchy_field.hierarchy_separator or "/"
        params = params or {}
        
        path_parts = []
        
        if meta_object.parent_object:
            parent_id_field = "{0}_id".format(meta_object.parent_object)
            parent_id = data.get(parent_id_field) or params.get(parent_id_field)
            
            if parent_id:
                try:
                    from meta import get_meta_object
                    parent_meta = get_meta_object(meta_object.parent_object)
                    if parent_meta:
                        parent_record = self.ds.find_by_id(parent_meta.table_name, parent_id)
                        if parent_record:
                            parent_path_field = parent_meta.get_hierarchy_path_field()
                            if parent_path_field and parent_path_field.db_column in parent_record:
                                path_parts.append(parent_record[parent_path_field.db_column])
                            else:
                                path_parts.append(str(parent_id))
                except:
                    path_parts.append(str(parent_id))
        
        obj_id = data.get("id") or data.get("name", "")
        if obj_id:
            path_parts.append(str(obj_id))
        
        if path_parts:
            data[hierarchy_field.db_column] = separator.join(path_parts)
        
        depth_field = None
        for f in meta_object.fields:
            if f.id == "hierarchy_depth":
                depth_field = f
                break
        
        if depth_field:
            data[depth_field.db_column] = len(path_parts) - 1 if path_parts else 0
        
        return data
    
    def _prepare_data(self, fields: List[MetaField], params: Dict[str, Any],
                      for_create: bool = False, for_update: bool = False) -> Optional[Dict[str, Any]]:
        data = {}

        for field in fields:
            if field.id == "id" and for_create:
                continue

            readonly_always = hasattr(field, 'semantics') and field.semantics.readonly_always

            if for_update and readonly_always:
                continue

            # [P0-8a B1 2026-11-23] 创建口与更新口同规则：只读字段不接受调用方传值，
            # 防止绕过服务直接写入投影字段（如 equipment.lifecycle_status）。
            # 例外：parent_key / context_field 是创建期由上下文提供的结构字段
            # （如 domain.version_id），创建后同样不可改；若一并剥离，层级对象会缺必填父键。
            if for_create and readonly_always and not (
                    getattr(field.semantics, 'parent_key', False)
                    or getattr(field.semantics, 'context_field', False)):
                if field.default is not None:
                    data[field.db_column] = field.default
                continue

            if for_update and hasattr(field, 'permission') and field.permission and not field.permission.writable:
                continue

            if field.id in params:
                value = self._convert_value(params[field.id], field)
                data[field.db_column] = value
            elif for_create and field.default is not None:
                data[field.db_column] = field.default

        if for_create or for_update:
            for field in fields:
                auto_fill = field.semantics.auto_fill if hasattr(field.semantics, 'auto_fill') else {}
                if auto_fill:
                    if for_create and 'on_create' in auto_fill:
                        value = self._pseudo_resolver.resolve(auto_fill['on_create'])
                        data[field.db_column] = value
                    elif for_update and 'on_update' in auto_fill:
                        value = self._pseudo_resolver.resolve(auto_fill['on_update'])
                        data[field.db_column] = value
                else:
                    if for_create and field.id == 'created_at' and field.db_column not in data:
                        data[field.db_column] = datetime.now().isoformat()
                    # updated_at 不再物理存储：SSOT 从 audit_logs 实时计算
                    # (aspects.yaml: storage=virtual, materialization.strategy=virtual)

            if for_create and self._request_context:
                for field in fields:
                    if (hasattr(field, 'semantics') and field.semantics.context_field
                            and field.db_column not in data and field.id in self._request_context):
                        data[field.db_column] = self._convert_value(
                            self._request_context[field.id], field
                        )

        return data if data else None
    
    def _convert_value(self, value: Any, field: MetaField) -> Any:
        """类型转换"""
        if value is None:
            return None
        
        try:
            if field.field_type == FieldType.INTEGER:
                return int(value)
            elif field.field_type == FieldType.FLOAT:
                return float(value)
            elif field.field_type == FieldType.BOOLEAN:
                if isinstance(value, str):
                    return value.lower() in ("true", "1", "yes")
                return bool(value)
            elif field.field_type == FieldType.DATETIME:
                if isinstance(value, str):
                    return value
                elif isinstance(value, datetime):
                    return value.isoformat()
            return value
        except (ValueError, TypeError):
            return value
    
    def _trigger_aggregate_refresh(self, object_type: str, object_id: Any, event_type: str):
        """触发聚合刷新（非阻塞，失败仅记录日志）"""
        try:
            from meta.core.aggregate_manager import get_aggregate_manager
            from meta.core.aggregate_refresh_handler import AggregateRefreshHandler
            
            manager = get_aggregate_manager()
            if not manager:
                return
            
            handler = AggregateRefreshHandler(manager)
            handler.on_data_changed(object_type, object_id, event_type)
        except Exception as e:
            logger.debug(
                "Aggregate refresh skipped: object_type=%s, object_id=%s, error=%s",
                object_type, object_id, str(e)
            )


class ActionRegistry:
    """
    Action 注册表 - 管理所有 Action 执行器
    """
    
    def __init__(self, data_source: DataSource, rule_engine=None):
        self.ds = data_source
        self.executor = ActionExecutor(data_source, rule_engine)
        self._custom_handlers: Dict[str, callable] = {}
    
    def register_handler(self, action_key: str, handler: callable) -> None:
        """
        注册自定义 Action 处理器
        
        Args:
            action_key: 格式为 "object_id:action_id"，如 "product:custom_action"
            handler: 处理函数，签名为 (meta_object, action, params) -> ActionResult
        """
        self._custom_handlers[action_key] = handler
    
    def execute(self, meta_object: MetaObject, action_id: str,
                params: Optional[Dict[str, Any]] = None,
                skip_rules: bool = False) -> ActionResult:
        """执行 Action，支持自定义处理器"""
        action_key = "{0}:{1}".format(meta_object.id, action_id)
        
        if action_key in self._custom_handlers:
            action = meta_object.get_action(action_id)
            if action:
                return self._custom_handlers[action_key](meta_object, action, params or {})
        
        resolved_id = action_id
        if not meta_object.get_action(action_id) and action_id.startswith('crud_'):
            suffix = action_id[5:]
            alt_id = "{0}_{1}".format(meta_object.id, suffix)
            if meta_object.get_action(alt_id):
                resolved_id = alt_id
        
        return self.executor.execute(meta_object, resolved_id, params, skip_rules)
    
    def create(self, meta_object: MetaObject, data: Dict[str, Any]) -> ActionResult:
        """便捷方法：创建记录"""
        return self.execute(meta_object, "crud_create", data)
    
    def read(self, meta_object: MetaObject, id_value: Any) -> ActionResult:
        """便捷方法：读取单条"""
        return self.execute(meta_object, "crud_read", {"id": id_value})
    
    def list(self, meta_object: MetaObject, filters: Optional[Dict[str, Any]] = None) -> ActionResult:
        """便捷方法：列表查询"""
        return self.execute(meta_object, "crud_list", filters or {})
    
    def update(self, meta_object: MetaObject, id_value: Any, data: Dict[str, Any]) -> ActionResult:
        """便捷方法：更新记录"""
        params = {"id": id_value}
        params.update(data)
        return self.execute(meta_object, "crud_update", params)
    
    def delete(self, meta_object: MetaObject, id_value: Any) -> ActionResult:
        """便捷方法：删除记录"""
        return self.execute(meta_object, "crud_delete", {"id": id_value})
    
    def query(self, meta_object: MetaObject) -> QueryBuilder:
        """
        创建 QueryBuilder 进行灵活查询
        
        Returns:
            QueryBuilder 实例
            
        示例:
            results = registry.query(product) \\
                .where_like('name', '%供应链%') \\
                .where_eq('is_active', True) \\
                .order_by('created_at', 'desc') \\
                .page(1, 20) \\
                .execute()
        """
        return QueryBuilder(self.ds, meta_object)
    
    def execute_query(self, meta_object: MetaObject, query_id: str,
                      params: Optional[Dict[str, Any]] = None) -> ActionResult:
        """
        执行元模型中定义的查询模板
        
        Args:
            meta_object: 元模型对象
            query_id: 查询模板ID
            params: 参数值
            
        Returns:
            ActionResult
        """
        query_def = meta_object.get_query(query_id)
        if not query_def:
            return ActionResult.fail(
                error="QUERY_NOT_FOUND",
                message="Query '{0}' not found in '{1}'".format(query_id, meta_object.id)
            )
        
        try:
            builder = QueryBuilder(self.ds, meta_object).from_query(query_def, params)
            results = builder.execute()
            return ActionResult.ok(
                data=results,
                message="Query executed successfully"
            )
        except Exception as e:
            return ActionResult.fail(
                error="QUERY_FAILED",
                message=str(e)
            )
    
    def paginate(self, meta_object: MetaObject, page: int = 1, 
                 page_size: int = 20, filters: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """
        分页查询便捷方法
        
        Args:
            meta_object: 元模型对象
            page: 页码（从1开始）
            page_size: 每页数量
            filters: 过滤条件
            
        Returns:
            分页结果
        """
        builder = QueryBuilder(self.ds, meta_object)
        
        if filters:
            for field, value in filters.items():
                if field.startswith("_"):
                    continue
                builder.where_eq(field, value)
        
        return builder.paginate(page, page_size)
