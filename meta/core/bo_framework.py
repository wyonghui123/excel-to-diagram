# -*- coding: utf-8 -*-
import logging
import os
from typing import Any, Dict, List, Optional

from meta.core.action_context import ActionContext, ActionResult
from meta.core.interceptors.base import Interceptor
from meta.core.models import registry, resolve_write_anchor
from meta.core.datasource import get_data_source
from meta.core.action_constants import CRUD_CREATE, CRUD_UPDATE, CRUD_DELETE
from meta.core.table_name_validator import validate_table_name
from meta.core.association_engine import AssociationEngine
from meta.core.deep_insert_engine import DeepInsertEngine
from meta.core.display_name_service import DisplayNameService
from meta.core.ui_config.config_builder import UIConfigBuilder
from meta.core.ui_config.value_help_formatter import value_help_to_dict as _value_help_to_dict_impl

# [V007.15 L2] observability + state verification
from meta.core.sqlite_tx_state import get_tx_state, TxState
from meta.core.db_config_detector import get_runtime_config
from meta.core.observability import metrics_inc, OBS_COUNTERS, log_tx_event
from meta.core.db_path import get_meta_db_path
from meta.core.platform_flags import OFF, STRICT, tx_guard_mode

logger = logging.getLogger(__name__)

BO_INTERCEPTOR_MODE = os.environ.get('BO_INTERCEPTOR_MODE', 'sync')


def _error_to_message(error: Any) -> Optional[Dict[str, Any]]:
    """把拦截器 `ValidationDetail.to_dict()` 映射为统一 Message DTO（FR-14）。

    无 `message_code` 时按 `rule` 兜底：必填类 → VAL-0001，其余 → VAL-0002，
    保证 E 可追溯到消息目录；非 dict 且无 rule 时返回 None 由调用方跳过。
    """
    if not isinstance(error, dict):
        return None
    code = error.get('message_code') or ''
    rule = error.get('rule') or ''
    if not code:
        from meta.core.message_catalog import fallback_code_for_rule
        code = fallback_code_for_rule(rule)
    if not code:
        return None

    text = error.get('message') or ''
    params = dict(error.get('params') or {})
    if code in ('VAL-0001', 'VAL-0002'):
        params.setdefault(
            'field_name',
            error.get('field_name') or error.get('field_id') or '',
        )
    if code == 'VAL-0002':
        params.setdefault('reason', text)

    return {
        'message_code': code,
        'message_type': error.get('message_type') or 'E',
        'message_kind': error.get('message_kind') or 'feedback',
        'disposition': error.get('disposition') or 'block',
        'error_code': error.get('error_code') or 'data_invalid',
        'text': text,
        'params': params,
        'field_id': error.get('field_id') or None,
        'source': 'validation',
    }


class TransactionBoundaryError(RuntimeError):
    """写动作未在事务上下文执行（PLATFORM_TX_GUARD=strict）。"""


def _check_write_tx_scope(object_type: str, action: str, data_source) -> None:
    """[FR-002 / NFR-005] 写动作事务边界守卫。

    调用点只在 `bo_framework` 没有自动包裹事务时（如
    `DISABLE_AUTO_TRANSACTION=1` 或数据源无 `in_transaction`）：
    - 调用方已开事务 → 通过（事务归属由外层负责）
    - strict → 抛 `TransactionBoundaryError`
    - shadow（默认）→ 记 warning，不改变行为
    - off → 不动作
    """
    mode = tx_guard_mode()
    if mode == OFF:
        return
    if getattr(data_source, 'in_transaction', False):
        return
    message = (
        f"[TX-GUARD] 写动作 {object_type}:{action} 未在事务中执行"
        "（应经 bo_framework.transaction() 或 DataSource.transaction() 包裹）"
    )
    if mode == STRICT:
        raise TransactionBoundaryError(message)
    logger.warning(message)


class BOFramework:
    """
    统一业务对象框架

    提供统一的元数据驱动 BO 操作入口，自动触发拦截器链。

    增强:
    - 集成 AssociationEngine (元数据驱动关联)
    - 集成 ConstraintEngine (声明式约束校验)
    - 支持 associate/dissociate/query_associations
    - 支持 get_ui_config
    """

    def __init__(self, data_source=None):
        import os as _os
        # [DECORATIVE] v3.18 P0: 优先尊重 SQLITE_DB_PATH / ARCH_DB_PATH 环境变量
        # (test.py 创建的 snapshot DB 通过该环境变量指定, 之前被忽略)
        env_db_path = (
            _os.environ.get('SQLITE_DB_PATH')
            or _os.environ.get('ARCH_DB_PATH')
        )
        if env_db_path:
            default_db_path = env_db_path
        else:
            default_db_path = get_meta_db_path()
        self._data_source = data_source or get_data_source('sqlite', database=default_db_path)
        self._interceptors: List[Interceptor] = []
        self._user_context: Dict[str, Any] = {}
        self._association_engine = AssociationEngine()
        self._deep_insert_engine = DeepInsertEngine()
        self._action_handlers: Dict[str, Dict[str, Any]] = {}
        self._display_name_service = DisplayNameService(registry)
        self._ui_config_builder = UIConfigBuilder(
            self._display_name_service, BOFramework._infer_navigation,
            data_source=self._data_source)
        self._async_engine = None
        self._async_audit_writer = None

    @property
    def _ui_config_builder(self):
        # [P2 PG 兼容] 平台数据源可能被 create_app() 重绑（PG/多库），
        # 构建器持有的是装配期旧引用，读取时同步到当前数据源。
        builder = self.__ui_config_builder
        builder._data_source = self._data_source
        return builder

    @_ui_config_builder.setter
    def _ui_config_builder(self, builder):
        self.__ui_config_builder = builder

    @property
    def interceptors(self) -> List[Interceptor]:
        return self._interceptors

    def _ds(self):
        """[多产品平台 §6.5.3 改动 3] 请求级数据源解析。

        已绑定应用库（应用请求）→ 应用数据源；未绑定（平台请求 /
        `APP_DB_ROUTING=0`）→ 本实例的平台数据源。业务资源走这里，
        平台资源（用户/角色/权限/菜单/登录审计）由各自 API 显式持有平台库。
        """
        from meta.core.datasource import resolve_data_source
        return resolve_data_source(self._data_source)

    def register_interceptor(self, interceptor: Interceptor) -> 'BOFramework':
        self._interceptors.append(interceptor)
        self._interceptors.sort(key=lambda x: x.priority)
        logger.info(f"[BOFramework] Registered interceptor: {interceptor.name} (priority={interceptor.priority})")
        return self

    def _ensure_async_engine(self):
        if self._async_engine is not None:
            return
        if BO_INTERCEPTOR_MODE != 'async':
            return
        from meta.core.async_interceptor_engine import AsyncInterceptorEngine
        from meta.core.async_audit_writer import AsyncAuditWriter
        self._async_audit_writer = AsyncAuditWriter()
        self._async_audit_writer.set_data_source(self._data_source)
        self._async_engine = AsyncInterceptorEngine(
            self._interceptors,
            async_audit_writer=self._async_audit_writer
        )
        logger.info("[BOFramework] Async interceptor engine initialized")

    def set_user_context(self, user_id: int = None, user_name: str = None,
                         ip_address: str = None, trace_id: str = None,
                         tenant_id: int = None):
        # [租户模型 P2] tenant_id 由请求上下文解析（g → session → 默认 1），
        # 显式传入优先；解析失败不影响原有调用。
        if tenant_id is None:
            try:
                from meta.core.tenant_context import current_tenant_id

                tenant_id = current_tenant_id()
            except Exception:  # noqa: BLE001 - 无请求上下文时保持 None
                tenant_id = None
        self._user_context = {
            'user_id': user_id,
            'tenant_id': tenant_id,
            'user_name': user_name,
            'ip_address': ip_address,
            'trace_id': trace_id,
        }

    # [FIX 2026-06-12] alias: 测试代码 (test_action_executor_validation_integration.py) 调
    # set_audit_user(...) 但实现里只有 set_user_context. 保留两个方法名以兼容.
    def set_audit_user(self, user_id: int = None, user_name: str = None,
                       ip_address: str = None, trace_id: str = None):
        """set_audit_user: alias for set_user_context (兼容测试代码)"""
        self.set_user_context(
            user_id=user_id,
            user_name=user_name,
            ip_address=ip_address,
            trace_id=trace_id,
        )

    def execute(self, object_type: str, action: str, params: Dict[str, Any]) -> ActionResult:
        logger.debug("[BOFramework] execute START: object_type=%s, action=%s", object_type, action)
        
        meta_object = registry.get(object_type)
        if not meta_object:
            return ActionResult(success=False, message=f"Unknown object type: {object_type}")

        # [F1 write_anchor 2026-10-11] 视图面写转发（面=入口、锚=执行）：
        # 写动作在链首即以锚身份执行 ⇒ 拦截器链（校验/编码 key_template/权限/审计等）
        # 全部按锚处理；ActionExecutor 层另有护栏兜底（直调路径）
        if action in (CRUD_CREATE, CRUD_UPDATE, CRUD_DELETE):
            _anchor = resolve_write_anchor(meta_object)
            if _anchor is not None:
                logger.debug(
                    "[BOFramework] write_anchor: %s -> %s (action=%s)",
                    meta_object.id, _anchor.id, action,
                )
                meta_object = _anchor

        # [§6.5.3 改动 3] 请求级解析一次：应用请求 → 应用库，平台请求 → 平台库。
        # 后续 ActionContext / 事务 / 深插入均以它为准，保证同一次动作只碰一个库。
        ds = self._ds()
        context = ActionContext(
            meta_object=meta_object,
            action=action,
            params=params,
            data_source=ds,
            **self._user_context,
        )

        def _finish(result):
            # 事务提交/回滚之后再落消息（E 独立连接不与业务写事务抢锁，A24）
            self._record_result_messages(meta_object, action, params, context, result)
            return result

        try:
            if action in (CRUD_UPDATE, CRUD_DELETE):
                self._load_old_data(context)

            # [State Machine 2026-11-17] 通用更新路径状态迁移边校验：
            # 有 YAML state_transition 规则的对象自动启用；无规则回落 G7 任务状态机。
            if action == CRUD_UPDATE and isinstance(params, dict):
                from meta.core.state_machine_guard import (
                    BYPASS_KEY,
                    check_declared_state_transition,
                    resolve_guard_mode,
                )
                if BYPASS_KEY in params:
                    logger.warning(
                        '[BOFramework] ignore request-level %s (object=%s)',
                        BYPASS_KEY, meta_object.id,
                    )
                    params.pop(BYPASS_KEY, None)

                mode = resolve_guard_mode()
                if mode != 'off':
                    from meta.core.exceptions import StateMachineViolationError
                    internal_bypass = bool(
                        (context.extra or {}).get(BYPASS_KEY))
                    try:
                        check_declared_state_transition(
                            meta_object,
                            context.old_data,
                            params,
                            bypass=(mode == 'shadow' or internal_bypass),
                            trace_id=context.trace_id or '',
                            actor=context.user_name or context.user_id,
                        )
                    except StateMachineViolationError as e:
                        return _finish(ActionResult(
                            success=False,
                            message=str(e),
                            errors=e.details,
                            code=StateMachineViolationError.code,
                            status_code=400,
                        ))

            # [Constraint 双轨消除 2026-06-07]
            # 约束校验统一由 ConstraintValidationInterceptor(P42) 在拦截器链中执行，
            # 不再在 bo_framework.execute() 中重复调用 _constraint_engine。
            # 拦截器提供更丰富的错误格式（ValidationFailedError + i18n_key + ValidationDetail）。

            # [M5.2 2026-06-05] 拦截器链事务基线
            # 默认行为：CRUD/associate 动作自动包裹事务
            # 环境变量 DISABLE_AUTO_TRANSACTION=true 可关闭
            _DISABLE = os.environ.get('DISABLE_AUTO_TRANSACTION', '').lower() in ('1', 'true', 'yes')
            _AUTO_TXN_ACTIONS = (
                CRUD_CREATE, CRUD_UPDATE, CRUD_DELETE,
                'associate', 'dissociate',
                'assign', 'unassign',
                'batch_assign', 'batch_unassign',
            )
            _should_wrap = (
                not _DISABLE
                and action in _AUTO_TXN_ACTIONS
                and hasattr(ds, 'in_transaction')
                and not ds.in_transaction
            )

            # [FR-002 / NFR-005] 写动作未被自动包裹 → 事务边界守卫（默认 shadow 仅告警）
            if not _should_wrap and action in _AUTO_TXN_ACTIONS:
                _check_write_tx_scope(meta_object.id, action, ds)

            if _should_wrap:
                # 复用现有 bo_framework.transaction() context（生成 transaction_id）
                with self.transaction() as txn_ctx:
                    context.transaction_id = txn_ctx.transaction_id
                    self._dispatch_interceptors(context)
                    # 检查 result 标记事务失败 → 通过 flag 告知 __exit__ 走 rollback
                    if context.result and not context.result.success:
                        txn_ctx.set_outcome(success=False)
                # [审计延迟写入 2026-06-09]
                # 事务提交后，flush 缓存的审计记录
                self._flush_pending_audit_records(context)
                return _finish(context.result or ActionResult(success=True, message="Operation completed"))
            else:
                self._dispatch_interceptors(context)
                logger.debug("[BOFramework] execute END: result=%s", context.result)
                return _finish(context.result or ActionResult(success=True, message="Operation completed"))

        except Exception as e:
            from meta.core.exceptions import (
                FieldPolicyViolationError,
                StateMachineViolationError,
                ValidationFailedError,
            )
            if isinstance(e, StateMachineViolationError):
                logger.info(f"[BOFramework] State machine violation: {e}")
                return _finish(ActionResult(success=False, message=str(e),
                                           errors=e.details, status_code=400,
                                           code=StateMachineViolationError.code))
            if isinstance(e, FieldPolicyViolationError):
                logger.info(f"[BOFramework] FieldPolicy validation FAILED: {e}")
                return _finish(ActionResult(success=False, message=str(e),
                                           status_code=getattr(e, 'status_code', 400),
                                           code=getattr(e, 'code', 'FIELD_NOT_EDITABLE')))
            if isinstance(e, ValidationFailedError):
                logger.info(f"[BOFramework] Validation FAILED: {e}")
                return _finish(ActionResult(success=False, message=str(e), errors=e.details,
                                           code='action_validation_error', status_code=400))
            from meta.core.interceptors.permission_interceptor import PermissionDenied
            if isinstance(e, PermissionDenied):
                logger.info(f"[BOFramework] PermissionDenied: {e.detail}")
                return _finish(ActionResult(success=False, message=e.detail, status_code=403,
                                           code='action_permission_denied'))
            # [租户模型 P2] 跨租户读写 → 403 tenant_mismatch
            from meta.core.interceptors.tenant_isolation_interceptor import TenantMismatchError
            if isinstance(e, TenantMismatchError):
                logger.info(f"[BOFramework] TenantMismatchError: {e}")
                return _finish(ActionResult(success=False, message=str(e), status_code=403,
                                           code=TenantMismatchError.code))
            # [R0-2 2026-06-11] ComputationNotSupportedError 必须冒泡到 Flask errorhandler
            # 让其返回 422 + 统一错误格式. 不要被通用 except 吞掉转 400.
            from meta.core.computed_field_query import ComputationNotSupportedError
            if isinstance(e, ComputationNotSupportedError):
                logger.warning(f"[BOFramework] {e}")
                raise  # 让 bo_api errorhandler 接管 → 422
            logger.exception("[BOFramework] Error executing %s on %s", action, object_type)
            self._execute_error_interceptors(context, e)
            return _finish(ActionResult(
                success=False,
                message='操作执行失败，请稍后重试',
                code='action_handler_error',
                status_code=500,
            ))

    def _record_result_messages(self, meta_object, action, params, context, result):
        """把失败结果里的 E/W 落成 `message_occurrences`（spec §16.1，fail-open）。

        在事务提交/回滚之后调用；E 由记录器走独立连接，业务回滚后仍可追溯（A24）。
        记录失败只记 WARNING，不影响业务返回值。
        """
        errors = getattr(result, 'errors', None) if result is not None else None
        if not errors:
            return
        try:
            messages = [m for m in (_error_to_message(err) for err in errors) if m]
            if not messages:
                return
            from meta.core.hook_registry import get_hook

            MessageRecorder = get_hook('message.recorder').MessageRecorder

            ds = getattr(context, 'data_source', None) or self._ds()
            if ds is None:
                return
            old_data = getattr(context, 'old_data', None) or {}
            object_id = (
                (old_data.get('id') if isinstance(old_data, dict) else None)
                or (params or {}).get('id')
                or (params or {}).get('object_id')
            )

            def _do_record():
                MessageRecorder(ds).record(
                    messages,
                    transaction_id=getattr(context, 'transaction_id', None),
                    source='validation',
                    user_id=getattr(context, 'user_id', None),
                    object_type=getattr(meta_object, 'id', None),
                    object_id=object_id,
                )

            # [TEST-EFF 2026-12-11] 嵌套在外层事务里时（如 /deep 的内部 create），
            # 独立连接会被外层写锁阻塞：每条 E 消息付 SQLITE busy 5s 且落库失败。
            # 先挂起到外层 commit/rollback 之后再写，语义(回滚后仍可追溯)不变。
            if getattr(ds, 'in_transaction', False):
                defer = getattr(ds, 'defer_after_transaction', None)
                if callable(defer):
                    defer(_do_record)
                    return
            _do_record()
        except Exception as exc:  # noqa: BLE001 - 记录失败不得影响业务
            logger.warning('[BOFramework] message record failed: %s', exc)

    def _execute_interceptors_async(self, context: ActionContext):
        self._async_engine.execute_before(context)
        self._execute_core(context)
        self._async_engine.execute_after(context)

    def _dispatch_interceptors(self, context: ActionContext) -> None:
        """[M5.2 2026-06-05] 统一执行拦截器链（事务上下文内的 helper）。

        原逻辑从 execute() 抽出，供事务包裹路径和原路径共用。
        """
        self._ensure_async_engine()
        # [D14-05 2026-12-15] 行级敏感读面过滤：查询前注入隐含条件，返回前兜底剔除/拒绝
        from meta.core.row_visibility import (
            inject_query_condition, apply_read_result_filter,
        )
        inject_query_condition(context)
        if self._async_engine is not None:
            self._execute_interceptors_async(context)
        else:
            self._execute_before_interceptors(context)
            self._execute_core(context)
            self._execute_after_interceptors(context)
        apply_read_result_filter(context)

    def _load_old_data(self, context: ActionContext):
        if context.old_data is not None:
            return
        table_name = validate_table_name(context.meta_object.table_name)
        object_id = context.object_id
        if not object_id:
            return
        try:
            cursor = context.data_source.execute(
                f"SELECT * FROM {table_name} WHERE id = ?",
                [object_id]
            )
            row = cursor.fetchone()
            if row:
                if isinstance(row, dict):
                    context.old_data = row
                else:
                    cols = [desc[0] for desc in cursor.description]
                    context.old_data = dict(zip(cols, row))
        except Exception as e:
            logger.debug(f"[BOFramework] Failed to load old data: {e}")

    def _execute_before_interceptors(self, context: ActionContext):
        for interceptor in self._interceptors:
            if interceptor.should_execute(context):
                interceptor.before_action(context)

    def _execute_core(self, context: ActionContext):
        logger.debug(f"[BOFramework] _execute_core: action={context.action}, delegating to PersistenceInterceptor")

    def _execute_after_interceptors(self, context: ActionContext):
        for interceptor in reversed(self._interceptors):
            if interceptor.should_execute(context):
                interceptor.after_action(context)

    def _execute_error_interceptors(self, context: ActionContext, error: Exception):
        for interceptor in reversed(self._interceptors):
            try:
                interceptor.on_error(context, error)
            except Exception as e:
                logger.error(f"[BOFramework] Error in {interceptor.name}.on_error: {e}")

    def create(self, object_type: str, data: Dict[str, Any]) -> ActionResult:
        return self.execute(object_type, CRUD_CREATE, data)

    def read(self, object_type: str, id: int) -> ActionResult:
        return self.execute(object_type, 'crud_read', {'id': id})

    def update(self, object_type: str, id: int, data: Dict[str, Any]) -> ActionResult:
        params = {'id': id, **data}
        return self.execute(object_type, CRUD_UPDATE, params)

    def delete(self, object_type: str, id: int) -> ActionResult:
        return self.execute(object_type, CRUD_DELETE, {'id': id})

    def query(self, object_type: str, filters: Dict[str, Any] = None,
              page: int = 1, page_size: int = 20) -> ActionResult:
        params = {
            'filters': filters or {},
            'page': page,
            'page_size': page_size,
        }
        return self.execute(object_type, 'crud_query', params)

    def deep_insert(self, object_type: str, params: Dict[str, Any]) -> ActionResult:
        return self._deep_insert_engine.execute(object_type, params, self._ds())

    def register_action_handler(self, object_type: str, action_id: str, handler) -> 'BOFramework':
        if object_type not in self._action_handlers:
            self._action_handlers[object_type] = {}
        self._action_handlers[object_type][action_id] = handler
        logger.info(f"[BOFramework] Registered action handler: {object_type}.{action_id}")
        return self

    def get_action_handler(self, object_type: str, action_id: str):
        handlers = self._action_handlers.get(object_type, {})
        return handlers.get(action_id)

    def execute_action(self, object_type: str, action: str, params: Dict[str, Any]) -> ActionResult:
        return self.execute(object_type, action, params)

    def associate(self, src_type: str, src_id: int, tgt_type: str, tgt_id: int,
                  association_name: str = None, metadata: dict = None) -> ActionResult:
        logger.info(f"[BOFramework] associate: {src_type}:{src_id} -> {tgt_type}:{tgt_id} ({association_name})")
        params = {
            'src_id': src_id,
            'tgt_type': tgt_type,
            'tgt_id': tgt_id,
            'association_name': association_name,
            'metadata': metadata or {},
        }
        result = self.execute(src_type, 'associate', params)
        logger.info(f"[BOFramework] associate result: success={result.success}")
        return result

    def dissociate(self, src_type: str, src_id: int, tgt_type: str, tgt_id: int,
                   association_name: str = None) -> ActionResult:
        logger.info(f"[BOFramework] dissociate: {src_type}:{src_id} -/-> {tgt_type}:{tgt_id} ({association_name})")
        params = {
            'src_id': src_id,
            'tgt_type': tgt_type,
            'tgt_id': tgt_id,
            'association_name': association_name,
        }
        result = self.execute(src_type, 'dissociate', params)
        logger.info(f"[BOFramework] dissociate result: success={result.success}")
        return result

    def query_associations(self, src_type: str, src_id: int, association_name: str,
                           page: int = 1, page_size: int = 50, search: str = None,
                           filters: Optional[Dict[str, Any]] = None,
                           ordering: str = None, kind: str = None) -> ActionResult:
        params = {
            'src_id': src_id,
            'association_name': association_name,
            'page': page,
            'page_size': page_size,
            'search': search,
        }
        if filters:
            params['filters'] = dict(filters)
        if ordering:
            params['ordering'] = ordering
        if kind:
            # [R-MM-01 §3.3] 关联语义过滤，缺省不过滤
            params['kind'] = kind
        return self.execute(src_type, 'query_associations', params)

    def batch_query_associations(self, src_type: str, source_ids: List[int],
                                  association_name: str, page: int = 1,
                                  page_size: int = 20, search: str = None) -> ActionResult:
        params = {
            'source_ids': source_ids,
            'association_name': association_name,
            'page': page,
            'page_size': page_size,
            'search': search,
        }
        return self.execute(src_type, 'batch_query_associations', params)

    def retrieve_with_associations(self, object_type: str, obj_id: int,
                                  associations: List[str] = None,
                                  depth: int = 1) -> ActionResult:
        """[RESTORED from SPR-05] 深度获取对象 + 关联 (被 bo_api.py retrieve 路由调用)."""
        logger.info(f"[BOFramework] retrieve_with_associations: {object_type}:{obj_id}, associations={associations}, depth={depth}")

        if depth > 2:
            return ActionResult(success=False, message="深度限制为2，防止循环引用")

        result = self.read(object_type, obj_id)
        if not result.success:
            return result

        data = result.data.copy() if result.data else {}

        if associations and depth > 0:
            meta_obj = registry.get(object_type)
            if meta_obj:
                obj_associations = getattr(meta_obj, 'associations', {}) or {}
                for assoc_name in associations:
                    assoc_def = obj_associations.get(assoc_name) if isinstance(obj_associations, dict) else None
                    if assoc_def:
                        assoc_result = self.query_associations(
                            src_type=object_type,
                            src_id=obj_id,
                            association_name=assoc_name,
                            page=1,
                            page_size=100
                        )
                        if assoc_result.success:
                            data[f'_assoc_{assoc_name}'] = assoc_result.data

        return ActionResult(success=True, data=data, message="深度获取成功")

    def get_ui_config(self, object_type: str, view_name: str = None) -> dict:
        return self._ui_config_builder.build(object_type, view_name)

    def get_schema(self, object_type: str) -> dict:
        meta_obj = registry.get(object_type)
        if not meta_obj:
            return {}

        schema = {
            'object_type': meta_obj.id,
            'name': meta_obj.name,
            'table_name': getattr(meta_obj, 'table_name', ''),
            'description': getattr(meta_obj, 'description', ''),
            # [FIX BUG-V051.2 2026-07-10 dev agent] 暴露更多对象级字段
            'label': getattr(meta_obj, 'label', None) or meta_obj.name,
            'labels': getattr(meta_obj, 'labels', {}) or {},
            'display_name_field': getattr(meta_obj, 'display_name_field', None),
            'parent_object': getattr(meta_obj, 'parent_object', None) or '',
            'aspects': list(getattr(meta_obj, 'aspects', None) or []),
            'is_view': getattr(meta_obj, 'is_view', False),
            'persistent': getattr(meta_obj, 'persistent', True),
            'bo_category': str(meta_obj.bo_category) if getattr(meta_obj, 'bo_category', None) else None,
            'bo_sub_category': str(meta_obj.bo_sub_category) if getattr(meta_obj, 'bo_sub_category', None) else None,
            # [EM-P0-1 2026-12-18] 主数据治理画像（只读，与 bo_category 并列）
            'master_data_profile': self._make_json_safe(
                getattr(meta_obj, 'master_data_profile', None) or {}),
            'key_template': getattr(meta_obj, 'key_template', None) or {},
            'cascade_select': getattr(meta_obj, 'cascade_select', None) or [],
            'deletability': self._make_json_safe(getattr(meta_obj, 'deletability', None)) if getattr(meta_obj, 'deletability', None) else {},
            'addability': self._make_json_safe(getattr(meta_obj, 'addability', None)) if getattr(meta_obj, 'addability', None) else {},
        }
        ui_view_config = getattr(meta_obj, 'ui_view_config', None)
        # [C9 2026-11-21] detail 缺省时由对象声明派生（字段/控件/状态/动作），
        # 显式 detail 优先，不覆盖。
        from meta.core.ui_view_derivation import ensure_detail
        ui_config_dict = self._make_json_safe(ui_view_config) if ui_view_config else {}
        ui_config_dict = ensure_detail(ui_config_dict, meta_obj)
        if ui_config_dict:
            schema['ui_view_config'] = ui_config_dict
        ui_view_configs = getattr(meta_obj, 'ui_view_configs', None)
        if ui_view_configs:
            schema['ui_view_configs'] = self._make_json_safe(ui_view_configs)
        audit_cfg = getattr(meta_obj, 'audit', None)
        if audit_cfg:
            schema['audit_enabled'] = getattr(audit_cfg, 'enabled', True)

        fields_schema = []
        for f in meta_obj.fields:
            fs = {
                'id': f.id,
                'name': f.name,
                'type': str(f.field_type) if hasattr(f, 'field_type') else 'string',
                'required': getattr(f, 'required', False),
                'unique': getattr(f, 'unique', False),
                'description': getattr(f, 'description', ''),
                'computed': getattr(f, 'computed', False),
            }
            default = getattr(f, 'default', None)
            if default is not None:
                fs['default'] = default
            constraints = getattr(f, 'constraints', None)
            if constraints:
                fs['constraints'] = self._make_json_safe(constraints)
            value_help = getattr(f, 'value_help', None)
            if value_help:
                fs['value_help'] = self._make_json_safe(self._value_help_to_dict(value_help))
            enum_values = getattr(f, 'enum_values', None)
            if enum_values:
                fs['enum_values'] = self._make_json_safe(enum_values)
            enum_type = getattr(f, 'enum_type', None)
            if enum_type:
                fs['enum_type'] = enum_type
            ui = getattr(f, 'ui', None)
            if ui:
                fs['ui'] = self._make_json_safe(self._ui_to_dict(ui))
            semantics = getattr(f, 'semantics', None)
            if semantics:
                fs['semantics'] = self._make_json_safe(semantics)
            permission = getattr(f, 'permission', None)
            if permission:
                fs['permission'] = self._make_json_safe(permission)
            fields_schema.append(fs)
        schema['fields'] = fields_schema

        associations = getattr(meta_obj, 'associations', None)
        if associations:
            assoc_list = []
            if isinstance(associations, dict):
                for name, assoc in associations.items():
                    a = self._make_json_safe(assoc)
                    a['name'] = name
                    assoc_list.append(a)
            elif isinstance(associations, list):
                for assoc in associations:
                    a = self._make_json_safe(assoc)
                    assoc_list.append(a)
            schema['associations'] = assoc_list

        hierarchy = getattr(meta_obj, 'hierarchy', None)
        if hierarchy:
            schema['hierarchy'] = hierarchy

        authorization = getattr(meta_obj, 'authorization', None)
        if authorization:
            schema['authorization'] = self._make_json_safe(authorization)

        return schema

    def begin_transaction(self, isolation_level: str = 'READ_COMMITTED') -> str:
        import uuid
        transaction_id = str(uuid.uuid4())[:8]
        ds = self._ds()  # [§6.5.3 改动 3] 与 execute() 解析结果一致，避免跨库事务
        if hasattr(ds, 'begin_transaction'):
            ds.begin_transaction()
        logger.info(f"[BOFramework] Transaction started: {transaction_id}")
        return transaction_id

    def commit(self, transaction_id: str = None) -> bool:
        """
        [V007.15 L2] commit with state-aware defense + observability.

        Changes from v1:
        - try/finally ensures state reset on success AND failure
        - SQLite state verification after commit
        - Prometheus metrics + structured log
        """
        ds = self._ds()  # [§6.5.3 改动 3]
        # [P2 批 51] 非 SQLite 后端（PG 测试命名空间）不跑 SQLite 运行时配置检测，
        # 单例未初始化时按默认防御配置继续，避免 commit/rollback 抛 RuntimeError。
        try:
            config = get_runtime_config()
        except Exception:
            config = None
        use_explicit_rollback = True if config is None else config.use_explicit_conn_rollback
        success = True
        err_msg = None
        try:
            if hasattr(ds, 'commit'):
                ds.commit()
            logger.info(f"[BOFramework] Transaction committed: {transaction_id}")
        except Exception as e:
            err_msg = str(e)
            success = False
            logger.error(f"[BOFramework] Commit failed: {e}")
            metrics_inc('commit_failure')
            log_tx_event('commit', transaction_id, 'error', err_msg)
        finally:
            # [V007.15 L2 关键] 强制重置所有 in_transaction 标志
            try:
                if hasattr(ds, '_in_transaction'):
                    ds._in_transaction = False
                if hasattr(ds, '_write_queue') and ds._write_queue:
                    if hasattr(ds._write_queue, '_in_transaction'):
                        ds._write_queue._in_transaction = False
            except Exception as e:
                log_tx_event('commit', transaction_id, 'state_reset_error', str(e))
                success = False

            # [V007.15 L2] 显式调 conn.rollback() 强制重置 (防御性)
            if use_explicit_rollback:
                try:
                    if hasattr(ds, '_write_queue') and ds._write_queue:
                        wq = ds._write_queue
                        if hasattr(wq, '_write_conn') and wq._write_conn:
                            wq._write_conn.rollback()
                except Exception:
                    pass  # 可能在 tx 外, 不算 failure

            # [V007.15 L2 验证] 用 savepoint probe 验证 SQLite 实际状态
            if hasattr(ds, '_write_queue') and ds._write_queue:
                wq = ds._write_queue
                if hasattr(wq, '_write_conn') and wq._write_conn:
                    actual = get_tx_state(wq._write_conn)
                    if actual != TxState.NONE:
                        try:
                            wq._write_conn.execute("ROLLBACK")
                            log_tx_event('commit', transaction_id, 'forced_rollback', actual)
                            metrics_inc('forced_rollback_after_commit')
                        except Exception as e:
                            log_tx_event('commit', transaction_id, 'forced_rollback_error', str(e))

        if success:
            metrics_inc('commit_success')
            log_tx_event('commit', transaction_id, 'ok', None)
        return success

    def rollback(self, transaction_id: str = None) -> bool:
        """
        [V007.15 L2] rollback with state-aware defense + observability.
        """
        ds = self._ds()  # [§6.5.3 改动 3]
        try:
            config = get_runtime_config()
        except Exception:
            config = None
        use_explicit_rollback = True if config is None else config.use_explicit_conn_rollback
        success = True
        err_msg = None
        try:
            if hasattr(ds, 'rollback'):
                ds.rollback()
            logger.info(f"[BOFramework] Transaction rolled back: {transaction_id}")
        except Exception as e:
            err_msg = str(e)
            success = False
            logger.error(f"[BOFramework] Rollback failed: {e}")
            metrics_inc('rollback_failure')
            log_tx_event('rollback', transaction_id, 'error', err_msg)
        finally:
            # [V007.15 L2 关键] 强制重置所有 in_transaction 标志
            try:
                if hasattr(ds, '_in_transaction'):
                    ds._in_transaction = False
                if hasattr(ds, '_write_queue') and ds._write_queue:
                    if hasattr(ds._write_queue, '_in_transaction'):
                        ds._write_queue._in_transaction = False
            except Exception as e:
                log_tx_event('rollback', transaction_id, 'state_reset_error', str(e))
                success = False

            # [V007.15 L2] 显式 conn.rollback() 兜底
            if use_explicit_rollback:
                try:
                    if hasattr(ds, '_write_queue') and ds._write_queue:
                        wq = ds._write_queue
                        if hasattr(wq, '_write_conn') and wq._write_conn:
                            wq._write_conn.rollback()
                except Exception:
                    pass

            # [V007.15 L2 验证] savepoint probe
            if hasattr(ds, '_write_queue') and ds._write_queue:
                wq = ds._write_queue
                if hasattr(wq, '_write_conn') and wq._write_conn:
                    actual = get_tx_state(wq._write_conn)
                    if actual != TxState.NONE:
                        try:
                            wq._write_conn.execute("ROLLBACK")
                            log_tx_event('rollback', transaction_id, 'forced_rollback', actual)
                            metrics_inc('forced_rollback_after_rollback')
                        except Exception as e:
                            log_tx_event('rollback', transaction_id, 'forced_rollback_error', str(e))

        if success:
            metrics_inc('rollback_success')
            log_tx_event('rollback', transaction_id, 'ok', None)
        return success

    def transaction(self):
        return TransactionContext(self)

    def _flush_pending_audit_records(self, context) -> None:
        """[审计延迟写入 2026-06-09]
        事务提交后，flush 缓存的审计记录到数据库。

        [SPR-07 T-S09-02] 用 drain_pending_audits() 替代 getattr 私有访问, 同时获得原子性.

        [V007.15 L4.5 优化] 不再同步写 audit_logs, 而是入队到全局 AuditAsyncQueue
        - 1 个事务写多条 audit (vs 原来 1 条 1 个事务)
        - 失败不重试 (避免 retry 死循环)
        - 失败自动 fallback 到原同步路径
        """
        # [SPR-07 T-S09-02] drain_pending_audits() 原子获取并清空, 替代 getattr + clear 两步
        pending = context.drain_pending_audits()
        if not pending:
            return

        # [V007.15 L4.5] 入队到全局 audit_async_queue
        from meta.core.audit_async_queue import get_global_queue
        queue = get_global_queue()
        if queue is None:
            # 队列未初始化 (单测 / 早期启动), 走原同步路径; DS 解析见 for_business_context
            from meta.services.structured_logger import StructuredLogger
            structured_logger = StructuredLogger.for_business_context(context.data_source)
            flushed = 0
            for audit_params in pending:
                try:
                    structured_logger.log_business(**audit_params)
                    flushed += 1
                except Exception as e:
                    logger.error(
                        f"[BOFramework] Failed to flush audit record: {e}, "
                        f"action={audit_params.get('action')}, "
                        f"object_type={audit_params.get('object_type')}, "
                        f"object_id={audit_params.get('object_id')}"
                    )
            if flushed > 0:
                logger.info(
                    f"[BOFramework] Flushed {flushed}/{len(pending)} pending audit records "
                    f"after transaction commit (sync fallback)"
                )
            return

        # 批量入队 (O(1) per audit, 总 O(N))
        for audit_params in pending:
            queue.enqueue(audit_params)
        logger.debug(
            f"[BOFramework L4.5] Enqueued {len(pending)} audit records to async queue"
        )

    @staticmethod
    def _infer_navigation(assoc: dict):
        if assoc.get('navigation') is not None:
            return

        from meta.core.metadata_resolver import MetadataResolver

        assoc_type = assoc.get('type', 'many_to_many')
        enabled = MetadataResolver.is_navigation_enabled(assoc_type)

        target_entity = assoc.get('target_entity') or assoc.get('target_type') or ''
        icon = MetadataResolver.get_entity_icon(target_entity)

        label = (assoc.get('navigation', {}) or {}).get('label')
        if not label:
            label = assoc.get('label')
        if not label:
            label = assoc.get('name', '')

        readonly = assoc.get('readonly', False)

        assoc['navigation'] = {
            'enabled': enabled,
            'label': label,
            'icon': icon,
            'display_mode': 'list',
            'readonly': readonly,
        }

    @staticmethod
    def _make_json_safe(obj):
        if isinstance(obj, dict):
            return {k: BOFramework._make_json_safe(v) for k, v in obj.items()}
        elif isinstance(obj, list):
            return [BOFramework._make_json_safe(item) for item in obj]
        elif isinstance(obj, (str, int, float, bool)) or obj is None:
            return obj
        elif hasattr(obj, '__dict__'):
            return BOFramework._make_json_safe(obj.__dict__)
        else:
            return str(obj)

    def _value_help_to_dict(self, vh):
        return _value_help_to_dict_impl(vh)

    def _ui_to_dict(self, ui):
        if not ui:
            return {}
        d = {}
        for key in ['widget', 'visible', 'editable', 'readonly', 'hidden',
                    'hidden_in_detail', 'hidden_in_form', 'hidden_in_list',
                    'readonly_in_create', 'placeholder', 'order', 'width',
                    'relation', 'display_field', 'depends_on', 'cascade_group',
                    'cascade_level', 'lineItem', 'fieldGroup', 'importance']:
            val = getattr(ui, key, None)
            if val is not None and val != '' and val != False:
                d[key] = val
        return d


class TransactionContext:
    def __init__(self, bo_framework: BOFramework):
        self.bo_framework = bo_framework
        self.transaction_id = None
        # [SPR-03] 事务结果标志：默认 commit; 调用方通过 set_outcome(False) 触发 rollback
        self._should_commit = True
        # [V007.42 FR-006] 长事务检测: __enter__ 时记录开始时间
        self._start_time = None

    def __enter__(self):
        self.transaction_id = self.bo_framework.begin_transaction()
        # [V007.42 FR-006] 记录开始时间
        import time as _time
        self._start_time = _time.time()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        # [V007.42 FR-006] 长事务检测
        if self._start_time is not None:
            import time as _time
            duration = _time.time() - self._start_time
            if duration > 30:
                logger.warning(
                    "[V007.42] long transaction: %.1fs, txn=%s",
                    duration, self.transaction_id
                )
            if duration > 120:
                logger.error(
                    "[V007.42] very long transaction: %.1fs, txn=%s",
                    duration, self.transaction_id
                )
                try:
                    from meta.core.observability import metrics_inc
                    metrics_inc('long_transaction_total')
                except ImportError:
                    pass

        if exc_type is not None:
            # 异常路径：始终 rollback
            self.bo_framework.rollback(self.transaction_id)
            logger.error(f"[TransactionContext] Transaction rolled back due to error: {exc_val}")
            return False
        if not self._should_commit:
            # 业务标记失败：rollback
            self.bo_framework.rollback(self.transaction_id)
            logger.info("[TransactionContext] Transaction rolled back by set_outcome(success=False)")
            return False
        self.bo_framework.commit(self.transaction_id)
        return False

    def set_outcome(self, success: bool) -> None:
        """[SPR-03] 标记事务最终结果。success=False 时 __exit__ 走 rollback。"""
        self._should_commit = bool(success)


def get_bo_framework() -> BOFramework:
    """[V007.43 P0 BUG-FIX] 单例获取函数.

    背景: V007.41 P3 (commit 9d051f9) 引入 meta/api/intent_api.py:26 调用
          `from meta.core.bo_framework import get_bo_framework`,
          但当时没在 bo_framework.py 实现这个函数。
          V007.42 部署后 yonaa 启动 ImportError 导致 5001 backend 死亡。
    修法: 加这个函数返回全局单例 bo_framework。
    """
    return bo_framework


bo_framework = BOFramework()

