# -*- coding: utf-8 -*-
"""事件信封契约（PTOM M2 T2-01）。

轻量校验：新事件账/新 writer 调用 `validate_event_envelope()`，
检查统一信封字段 + 事件名登记（`event_names.ALL_EVENTS` 或 `apps/*/app.yaml`
的 `events.publish`）。不改老表列、不做 DDL。
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Optional

import yaml

from meta.core import event_names

DEFAULT_REQUIRED_FIELDS = (
    'event_name', 'occurred_at', 'actor', 'subject_type',
    'subject_id', 'trace_id', 'idempotency_key', 'payload',
)


class EventEnvelopeError(ValueError):
    """事件信封缺失字段、事件名未登记或字段格式非法。"""


def _project_root(root: Optional[Path] = None) -> Path:
    if root is not None:
        return Path(root)
    return Path(__file__).resolve().parents[2]


def registered_app_events(root: Optional[Path] = None) -> set:
    """读取 `apps/*/app.yaml` 中 `events.publish` 登记的事件名。"""
    base = _project_root(root)
    names = set()
    apps_dir = base / 'apps'
    if not apps_dir.is_dir():
        return names
    for cfg_path in sorted(apps_dir.glob('*/app.yaml')):
        try:
            raw = yaml.safe_load(cfg_path.read_text(encoding='utf-8')) or {}
        except Exception:  # noqa: BLE001 - 坏 app.yaml 由其他门禁报错
            continue
        events = raw.get('events') if isinstance(raw, dict) else None
        publish = (events or {}).get('publish') if isinstance(events, dict) else None
        items = publish if isinstance(publish, list) else (
            [publish] if isinstance(publish, dict) else [])
        for item in items:
            name = item.get('name') if isinstance(item, dict) else item
            if isinstance(name, str) and name.strip():
                names.add(name.strip())
    return names


def known_event_names(root: Optional[Path] = None) -> set:
    return set(event_names.ALL_EVENTS) | registered_app_events(root)


def _is_present(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, tuple, dict, set)):
        return len(value) > 0
    return True


def _is_iso_datetime(value: Any) -> bool:
    if not isinstance(value, str) or not value.strip():
        return False
    text = value.strip()
    if text.endswith('Z'):
        text = text[:-1] + '+00:00'
    try:
        datetime.fromisoformat(text)
    except ValueError:
        return False
    return True


def attach_envelope(
    payload: Any,
    *,
    event_name: str,
    occurred_at: str,
    actor: str = '',
    subject_type: str = '',
    subject_id: Any = '',
    trace_id: str = '',
    idempotency_key: str = '',
) -> dict:
    """把统一信封字段映射进事件 payload 副本（T2-09：不改老表列、不覆盖已有键）。"""
    out = dict(payload) if isinstance(payload, dict) else {}
    envelope = {
        'event_name': event_name,
        'occurred_at': occurred_at,
        'actor': actor or '',
        'subject_type': subject_type or '',
        'subject_id': '' if subject_id in (None, '') else str(subject_id),
        'trace_id': trace_id or '',
        'idempotency_key': idempotency_key or '',
    }
    for key, value in envelope.items():
        if out.get(key) in (None, ''):
            out[key] = value
    return out


def validate_event_envelope(
    payload: Any,
    event_name: str,
    required_fields: Optional[Iterable[str]] = None,
    *,
    root: Optional[Path] = None,
) -> dict:
    """校验事件信封；通过返回 payload，非法抛 `EventEnvelopeError`。

    Args:
        payload: 事件载荷（dict），需含统一信封字段。
        event_name: 事件名（需格式合法且已登记）。
        required_fields: 需要的信封字段，默认 8 个统一字段。
        root: 可选项目根（单测注入临时 apps 目录）。
    """
    if not isinstance(event_name, str) or not event_name.strip():
        raise EventEnvelopeError('event_name 不能为空')
    try:
        event_names.validate_event_name(event_name)
    except event_names.EventNameError as exc:
        raise EventEnvelopeError(str(exc)) from exc
    if event_name not in known_event_names(root):
        raise EventEnvelopeError(
            "事件名未登记：%r（需在 event_names.ALL_EVENTS 或 apps/*/app.yaml "
            'events.publish 声明）' % event_name)
    if not isinstance(payload, dict):
        raise EventEnvelopeError('事件信封必须是 dict，实际为 %s'
                                 % type(payload).__name__)
    fields = list(required_fields) if required_fields is not None \
        else list(DEFAULT_REQUIRED_FIELDS)
    missing = [field for field in fields if not _is_present(payload.get(field))]
    if missing:
        raise EventEnvelopeError('事件信封缺字段：%s' % ', '.join(missing))
    if 'event_name' in payload and payload.get('event_name') != event_name:
        raise EventEnvelopeError(
            'event_name 不一致：参数 %r vs payload %r'
            % (event_name, payload.get('event_name')))
    if 'occurred_at' in fields and not _is_iso_datetime(payload.get('occurred_at')):
        raise EventEnvelopeError(
            'occurred_at 非 ISO-8601 时间：%r' % (payload.get('occurred_at'),))
    if 'subject_id' in fields and not isinstance(payload.get('subject_id'), str):
        raise EventEnvelopeError('subject_id 必须为字符串')
    if 'trace_id' in fields and not isinstance(payload.get('trace_id'), str):
        raise EventEnvelopeError('trace_id 必须为字符串')
    return payload
