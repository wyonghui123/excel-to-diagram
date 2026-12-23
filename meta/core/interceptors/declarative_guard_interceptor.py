# -*- coding: utf-8 -*-
"""[C5 2026-11-21] 声明式守卫拦截器（TP-11）。

读取对象 YAML 的守卫声明并执行注册表实现，取代按对象写死的专用拦截器：

  · 对象级 ``guards``：``actions`` 指定作用动作，``when`` 可写
    ``action in ('crud_create', 'crud_update')``；
  · ``states[*].guards``：当前记录状态命中该状态时生效（读取 row_id 的状态字段）。

守卫只读：禁止写业务表。声明了未实现的守卫名由加载期
``declaration_refs.validate_guard_references`` fail-closed 拦截。
"""
import logging
from typing import Any, Dict, List, Mapping, Optional

from meta.core.exceptions import ValidationFailedError
from meta.core.guard_registry import (
    GUARDS,
    GuardContext,
    GuardNotImplemented,
    action_matches,
)
from meta.core.interceptors.base import Interceptor

logger = logging.getLogger(__name__)

#: 与客户寄售专用拦截器一致的优先级（早于供应商寄售 P49）
PRIORITY = 48


class DeclarativeGuardInterceptor(Interceptor):
    """按 YAML 声明执行守卫的统一拦截器。"""

    @property
    def priority(self) -> int:
        return PRIORITY

    def should_execute(self, context: 'Any') -> bool:
        obj = self._resolve_object(context)
        if obj is None:
            return False
        return bool(self._applicable_items(obj, context))

    def before_action(self, context: 'Any') -> None:
        obj = self._resolve_object(context)
        if obj is None:
            return
        items = self._applicable_items(obj, context)
        if not items:
            return
        base = GuardContext(
            object_id=str(getattr(obj, 'id', '') or ''),
            action=str(getattr(context, 'action', '') or ''),
            params=dict(getattr(context, 'params', None) or {}),
            old_data=dict(getattr(context, 'old_data', None) or {}),
            data_source=getattr(context, 'data_source', None),
            row_id=getattr(context, 'object_id', None),
            meta_object=obj,
        )
        for item in items:
            name = str(item.get('name') or '')
            func = GUARDS.get(name)
            if func is None:
                raise GuardNotImplemented(
                    '守卫 {0!r} 未实现（在 guard_registry.GUARDS 注册）'.format(name))
            result = func(base.with_declaration(item))
            if not result.ok:
                self._raise(result.message, result.field_name, result.rule)

    def after_action(self, context: 'Any') -> None:
        """守卫只在写前执行。"""
        return None

    # ---------------------------------------------------------------- 内部
    @staticmethod
    def _resolve_object(context: 'Any'):
        """优先用上下文里的 MetaObject；测试夹具只有 id 时查注册表。"""
        obj = getattr(context, 'meta_object', None)
        if obj is None:
            return None
        if hasattr(obj, 'guards') or hasattr(obj, 'states'):
            return obj
        try:
            from meta.core.models import registry
            return registry.get(str(getattr(obj, 'id', '') or ''))
        except Exception:  # noqa: BLE001 - 注册表不可用时跳过
            return None

    def _applicable_items(self, obj: 'Any', context: 'Any') -> List[Mapping]:
        action = str(getattr(context, 'action', '') or '')
        items: List[Mapping] = [
            item for item in (getattr(obj, 'guards', None) or [])
            if isinstance(item, Mapping) and action_matches(item, action)
        ]
        items.extend(self._state_guard_items(obj, context, action))
        # [REL-C-13 2026-12-23] application/约束关系自动绑定关系目标守卫；
        # 若已有针对同一 relation_id 的显式声明则去重，不重复执行。
        if action in ('crud_create', 'crud_update'):
            explicit = {
                str((item.get('params') or {}).get('relation_id') or '')
                for item in items
                if item.get('name') == 'relation_target_exists'
                and isinstance(item.get('params'), Mapping)
            }
            fields = list(getattr(obj, 'fields', None) or [])
            field_by_id = {str(getattr(f, 'id', '') or ''): f for f in fields}
            for relation in getattr(obj, 'relations', None) or ():
                if str(getattr(relation, 'enforcement', '') or 'database') \
                        == 'virtual':
                    continue
                source_field = str(getattr(relation, 'source_field', '') or '')
                source_meta = field_by_id.get(source_field)
                needs_guard = (
                    str(getattr(relation, 'enforcement', '') or 'database')
                    == 'application'
                    or getattr(relation, 'role_constraint', None)
                    or getattr(relation, 'target_constraint', None)
                    or (source_meta is not None
                        and getattr(source_meta, 'reference_profile', None)))
                relation_id = str(getattr(relation, 'id', '') or '')
                if not needs_guard or not relation_id or relation_id in explicit:
                    continue
                items.append({
                    'name': 'relation_target_exists',
                    'params': {'relation_id': relation_id},
                    'actions': ['crud_create', 'crud_update'],
                })
                explicit.add(relation_id)

            # [ITEM-LOC P0-4 2026-12-23] 元数据驱动通用守卫自动绑定
            names = {str(item.get('name') or '') for item in items}
            if any(getattr(f, 'allowed_when', None) for f in fields) \
                    and 'field_allowed_when' not in names:
                items.append({
                    'name': 'field_allowed_when',
                    'actions': ['crud_create', 'crud_update'],
                })
            try:
                from meta.core import location_domain as _ld
                rules = _ld.hierarchy_rules()
                parent_profile = str(rules.get('field_profile') or '')
                if parent_profile and 'hierarchy_parent_rules' not in names:
                    for f in fields:
                        ref = getattr(f, 'reference_profile', None)
                        if isinstance(ref, str) and ref == parent_profile:
                            items.append({
                                'name': 'hierarchy_parent_rules',
                                'actions': ['crud_create', 'crud_update'],
                            })
                            break
                for cname, cfg in sorted(
                        _ld.condition_profiles_for_object(
                            str(getattr(obj, 'id', '') or '')).items()):
                    if not isinstance(cfg, Mapping):
                        continue
                    if 'condition_profile' not in names:
                        items.append({
                            'name': 'condition_profile',
                            'actions': ['crud_create', 'crud_update'],
                        })
                        names.add('condition_profile')
                        break
            except Exception:  # noqa: BLE001 - 配置缺失不影响存量守卫
                pass
        return items

    @staticmethod
    def _state_field(obj: 'Any') -> str:
        profile = getattr(obj, 'document_profile', None)
        return str(getattr(profile, 'state_field', '') or 'status')

    def _state_guard_items(self, obj: 'Any', context: 'Any',
                           action: str) -> List[Mapping]:
        states = [state for state in (getattr(obj, 'states', None) or [])
                  if getattr(state, 'guards', None)]
        if not states:
            return []
        row_id = getattr(context, 'object_id', None)
        if row_id in (None, ''):
            return []  # 新建无当前状态
        data_source = getattr(context, 'data_source', None)
        if data_source is None:
            return []
        state_field = self._state_field(obj)
        table = str(getattr(obj, 'table_name', '') or '')
        if not table:
            return []
        try:
            rows = data_source.query(
                'SELECT "{0}" FROM "{1}" WHERE id = ?'.format(state_field, table),
                [row_id])
        except Exception:  # noqa: BLE001 - 夹具缺表：跳过状态守卫
            return []
        if not rows:
            return []
        current = str(rows[0].get(state_field) or '')
        items: List[Mapping] = []
        for state in states:
            if str(getattr(state, 'code', '')) != current:
                continue
            items.extend(
                item for item in (state.guards or [])
                if isinstance(item, Mapping) and action_matches(item, action))
        return items

    @staticmethod
    def _raise(message: str, field_name: str, rule: str) -> None:
        raise ValidationFailedError(
            message=message,
            details=[{
                'field_name': field_name,
                'rule': rule,
                'message': message,
                'i18n_key': '',
                'params': {},
            }],
        )
