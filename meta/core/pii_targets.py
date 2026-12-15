# -*- coding: utf-8 -*-
"""PII 可揭示目标派生层（单一事实源 = YAML ``semantics.pii``）。

依据: docs/specs/spec-pii-metadata-driven-targets-2026-12-08.md §3

口径:
  · 揭示目标不再由代码清单声明：遍历注册表，从字段 ``semantics.pii`` 派生；
  · 揭示键（API 的 ``field`` 参数）：加密字段取 ``plain_field``，非加密掩码字段取字段 id；
  · 物理列取 ``db_column``（两者可不同，如 IBAN：键 ``iban_plain`` / 列 ``iban``）；
  · 别名兼容历史口径：字段 id 与物理列名都可作为 ``field`` 入参；
  · 权限码优先级：字段 ``pii.reveal_permission`` > 对象 ``semantics.pii.reveal_permission``
    > ``<object>:decrypt``；
  · ``pii.revealable: false`` 表示永久脱敏字段：不派生目标、不建权限码、不可揭示；
  · L4 对象 = 该对象所有派生目标 level 均为 L4（且至少一个），不再手写对象名集合；
  · ``conditional_on`` 声明「仅当该布尔列为真时才是高敏」，由调用方按行判断。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Optional, Tuple

from meta.core.models import registry

#: 未声明 ``reveal_permission`` 时的默认权限码后缀（单段式，v249 口径）
DEFAULT_REVEAL_PERMISSION_SUFFIX = 'decrypt'


@dataclass(frozen=True)
class PiiTarget:
    """一个可揭示字段的派生结果（不可变，便于缓存与测试快照）。"""
    object_type: str
    field: str
    table: str
    column: str
    level: str
    encrypted: bool
    permission: str
    conditional_on: str
    aliases: Tuple[str, ...]

    def to_dict(self) -> Dict[str, Any]:
        """兼容旧 ``resolve_target`` 返回结构，并补充派生信息。"""
        return {
            'table': self.table,
            'column': self.column,
            'level': self.level,
            'encrypted': self.encrypted,
            'permission': self.permission,
            'conditional_on': self.conditional_on,
        }


_cache_key: Optional[Tuple[Any, ...]] = None
_cache: Dict[str, Dict[str, PiiTarget]] = {}


def reset_cache() -> None:
    """清空派生缓存（测试 / 热重载后调用）。"""
    global _cache_key, _cache
    _cache_key = None
    _cache = {}


def _pii_of(semantics: Any) -> Dict[str, Any]:
    pii = getattr(semantics, 'pii', None) if semantics is not None else None
    return dict(pii) if isinstance(pii, dict) else {}


def _is_virtual(semantics: Any) -> bool:
    return bool(getattr(semantics, 'virtual', False)) if semantics is not None else False


def _truthy(value: Any) -> bool:
    """布尔语义兼容 1/true/yes（与旧 ``_is_sensitive`` 同口径）。"""
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    return str(value).strip().lower() in ('1', 'true', 'yes', 'y', 't')


def _as_text(value: Any) -> str:
    return str(value or '').strip()


def _is_revealable(pii: Dict[str, Any]) -> bool:
    """字段是否可揭示：未声明 ``revealable`` 默认可揭示，显式 false 变体视为永久脱敏。"""
    if 'revealable' not in pii:
        return True
    value = pii.get('revealable')
    if isinstance(value, bool):
        return value
    if value is None:
        return True
    return str(value).strip().lower() not in (
        '0', 'false', 'no', 'n', 'f', '')


def _build_targets() -> Dict[str, Dict[str, PiiTarget]]:
    result: Dict[str, Dict[str, PiiTarget]] = {}
    for meta_object in registry.all():
        object_type = _as_text(getattr(meta_object, 'id', ''))
        table = _as_text(getattr(meta_object, 'table_name', ''))
        if not object_type or not table:
            continue
        object_pii = _pii_of(getattr(meta_object, 'semantics', None))
        object_permission = _as_text(object_pii.get('reveal_permission'))

        fields_map: Dict[str, PiiTarget] = {}
        for meta_field in (getattr(meta_object, 'fields', None) or []):
            semantics = getattr(meta_field, 'semantics', None)
            if _is_virtual(semantics):
                continue
            pii = _pii_of(semantics)
            if not pii or not _is_revealable(pii):
                continue

            field_id = _as_text(getattr(meta_field, 'id', ''))
            if not field_id:
                continue
            column = _as_text(getattr(meta_field, 'db_column', '') or field_id)
            encrypted = bool(pii.get('encrypted'))

            plain_field = _as_text(pii.get('plain_field'))
            if plain_field and plain_field.lower() in ('true', 'false'):
                # 虚拟明文字段上的 `plain_field: true` 是标记位，不是键名
                plain_field = ''

            key = plain_field if (encrypted and plain_field) else field_id
            level = _as_text(pii.get('level'))
            if not level:
                level = 'L4' if not encrypted else 'L3'
            permission = (_as_text(pii.get('reveal_permission'))
                          or object_permission
                          or '%s:%s' % (object_type, DEFAULT_REVEAL_PERMISSION_SUFFIX))

            aliases = tuple(sorted({field_id, column} - {key}))
            fields_map[key] = PiiTarget(
                object_type=object_type,
                field=key,
                table=table,
                column=column,
                level=level,
                encrypted=encrypted,
                permission=permission,
                conditional_on=_as_text(pii.get('conditional_on')),
                aliases=aliases,
            )
        if fields_map:
            result[object_type] = fields_map
    return result


def get_targets() -> Dict[str, Dict[str, PiiTarget]]:
    """返回全部派生目标（带缓存，随注册表版本 / 实例失效）。"""
    global _cache_key, _cache
    key = (id(registry), registry.get_version())
    if _cache_key != key:
        _cache = _build_targets()
        _cache_key = key
    return _cache


def resolve_target(object_type: Any, field: Any) -> Optional[Dict[str, Any]]:
    """解析揭示目标；非法/未声明对象或字段返回 None。

    返回 ``{'table', 'column', 'level', 'encrypted', 'permission', 'conditional_on'}``。
    ``encrypted=False`` 表示该列未做列加密，授权后直接返回原值。
    """
    targets = get_targets().get(_as_text(object_type))
    if not targets:
        return None

    name = _as_text(field)
    target = targets.get(name)
    if target is None:
        for candidate in targets.values():
            if name in candidate.aliases:
                target = candidate
                break
    if target is None:
        return None
    return target.to_dict()


def is_l4_object(object_type: Any) -> bool:
    """对象是否需要 L4 双人授权：所有派生目标 level 均为 L4。"""
    targets = get_targets().get(_as_text(object_type))
    if not targets:
        return False
    return all(target.level == 'L4' for target in targets.values())


def is_conditional_hit(target: Dict[str, Any], row: Optional[Dict[str, Any]]) -> bool:
    """条件揭示判定：未声明 ``conditional_on`` 恒为真；声明时按行布尔列判断。"""
    condition = _as_text((target or {}).get('conditional_on'))
    if not condition:
        return True
    return _truthy((row or {}).get(condition))