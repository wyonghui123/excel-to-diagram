# -*- coding: utf-8 -*-
"""[MD-META-06 2026-12-23] 统一豁免载体读取与 owner/expiry 校验。

载体唯一：`meta/schemas/org_scope_exemptions.yaml`
  - ``exemptions[]``：org_scope 边界豁免（rule 默认 ORG_SCOPE）
  - ``metadata_exemptions[]``：L-M4/L-M5 等元数据规则的对象级豁免
字段级引用豁免仍走字段声明位 ``relation_exempt_reason`` + owner/expiry
（由 ``relation_contract`` 校验，台账由 ``ssot_lint`` 统一汇总）。
缺 ``owner`` / ``expiry``、理由为空、日期非法或已过期 → 校验失败（fail-closed）。
"""
from __future__ import annotations

import datetime
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple

from meta.core import yaml_compat

ROOT = Path(__file__).resolve().parents[2]
REGISTRY_REL = 'meta/schemas/org_scope_exemptions.yaml'


def registry_path(root: Optional[Path] = None) -> Path:
    base = Path(root) if root is not None else ROOT
    return base / REGISTRY_REL


def load_registry(root: Optional[Path] = None) -> Dict[str, Any]:
    path = registry_path(root)
    if not path.is_file():
        return {}
    try:
        raw = yaml_compat.safe_load(path.read_text(encoding='utf-8')) or {}
    except Exception:  # noqa: BLE001 - YAML 语法错误由 schema lint 统一报告
        return {}
    return raw if isinstance(raw, dict) else {}


def _validate_entry(entry: Any, carrier: str, index: int) -> List[str]:
    errors: List[str] = []
    if not isinstance(entry, Mapping):
        return ['%s[%d] 必须是映射' % (carrier, index)]
    label = '%s[%d](%s)' % (carrier, index, entry.get('object') or '?')
    if not str(entry.get('object') or '').strip():
        errors.append('%s 缺少 object' % label)
    if not str(entry.get('reason') or '').strip():
        errors.append('%s 缺少可读 reason' % label)
    owner = str(entry.get('owner') or '').strip()
    if not owner:
        errors.append('%s 缺少 owner' % label)
    expiry = entry.get('expiry')
    if not isinstance(expiry, str) or not expiry.strip():
        errors.append('%s 缺少 expiry（YYYY-MM-DD）' % label)
    else:
        try:
            expiry_date = datetime.date.fromisoformat(expiry.strip())
        except ValueError:
            errors.append('%s expiry 非法: %r' % (label, expiry))
        else:
            if expiry_date < datetime.date.today():
                errors.append('%s 豁免已过期: %s' % (label, expiry))
    return errors


def validate_registry(root: Optional[Path] = None) -> List[str]:
    raw = load_registry(root)
    errors: List[str] = []
    seen: set = set()
    for list_key in ('exemptions', 'metadata_exemptions'):
        entries = raw.get(list_key)
        if entries is None:
            continue
        if not isinstance(entries, list):
            errors.append('%s 必须是列表' % list_key)
            continue
        for index, entry in enumerate(entries):
            errors.extend(_validate_entry(entry, list_key, index))
            if not isinstance(entry, Mapping):
                continue
            rule = (str(entry.get('rule') or 'ORG_SCOPE')
                    if list_key == 'metadata_exemptions' else 'ORG_SCOPE')
            field = str(entry.get('field') or '') \
                if list_key == 'metadata_exemptions' else ''
            if list_key == 'metadata_exemptions':
                if not str(entry.get('rule') or '').strip():
                    errors.append('%s[%d] 缺少 rule' % (list_key, index))
                if not field:
                    errors.append('%s[%d] 缺少 field' % (list_key, index))
            key = (rule, str(entry.get('object') or ''), field)
            if key in seen:
                errors.append('%s 豁免重复登记: %s' % (list_key, key))
            seen.add(key)
    return errors


def metadata_exemptions(root: Optional[Path] = None
                        ) -> Dict[Tuple[str, str, str], Dict[str, Any]]:
    """返回 {(rule, object, field): entry}；只包含通过 owner/expiry 校验的条目。"""
    raw = load_registry(root)
    result: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
    for index, entry in enumerate(raw.get('metadata_exemptions') or ()):
        if _validate_entry(entry, 'metadata_exemptions', index):
            continue
        rule = str(entry.get('rule') or '').strip()
        obj = str(entry.get('object') or '').strip()
        field = str(entry.get('field') or '').strip()
        if rule and obj and field:
            result[(rule, obj, field)] = dict(entry)
    return result


def org_scope_exemptions(root: Optional[Path] = None) -> List[Dict[str, Any]]:
    raw = load_registry(root)
    result: List[Dict[str, Any]] = []
    for index, entry in enumerate(raw.get('exemptions') or ()):
        if not isinstance(entry, Mapping):
            continue
        item = dict(entry)
        item.setdefault('rule', 'ORG_SCOPE')
        result.append(item)
    return result
