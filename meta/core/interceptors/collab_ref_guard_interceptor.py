# -*- coding: utf-8 -*-
"""跨实例悬空引用写前守卫（S7.C）

依据: docs/specs/spec-tenant-model-2026-11-17/spec-cross-instance-collaboration-2026-11-21.md
      §12.20 悬空引用阻断

触发条件全部来自元数据（不硬编码对象清单）:
  · 对象 YAML ``doc_flow.require_resolved_refs: true``；
  · ``context.action`` 属于 ``object.transitions[].action``（确认 / 关闭等里程碑动作）。

命中 ``collab_ref.has_dangling`` → ``ValidationFailedError``（API 400，rule=dangling_ref），
动作不落库；读取路径与未声明对象零开销短路。
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, Set

from meta.core.collab_ref import has_dangling
from meta.core.interceptors.base import Interceptor

if TYPE_CHECKING:
    from meta.core.action_context import ActionContext

logger = logging.getLogger(__name__)


class CollabRefGuardInterceptor(Interceptor):
    """声明 ``require_resolved_refs`` 的对象在迁移动作前校验来源引用可解析。"""

    @property
    def priority(self) -> int:
        return 43

    def should_execute(self, context: 'ActionContext') -> bool:
        meta_object = getattr(context, 'meta_object', None)
        if meta_object is None:
            return False
        doc_flow = getattr(meta_object, 'doc_flow', None) or {}
        if not isinstance(doc_flow, dict) \
                or doc_flow.get('require_resolved_refs') is not True:
            return False
        return str(getattr(context, 'action', '') or '') in self._transition_actions(
            meta_object)

    def before_action(self, context: 'ActionContext') -> None:
        from meta.core.exceptions import ValidationFailedError

        meta_object = context.meta_object
        table = getattr(meta_object, 'table_name', '')
        object_id = getattr(context, 'object_id', None)
        if not table or object_id in (None, '', 0):
            return
        if not has_dangling(context.data_source, table, object_id):
            return

        raise ValidationFailedError(
            message='来源单据 uid 在本实例无法解析（悬空引用），不能执行该动作',
            details=[{
                'field_name': 'source_doc_no',
                'rule': 'dangling_ref',
                'message': 'source_doc_no 指向的 uid 在本地不存在',
                'i18n_key': '',
                'params': {},
            }],
        )

    def after_action(self, context: 'ActionContext') -> None:
        pass

    @staticmethod
    def _transition_actions(meta_object: Any) -> Set[str]:
        return {
            str(getattr(item, 'action', '') or '')
            for item in (getattr(meta_object, 'transitions', None) or [])
        } - {''}
