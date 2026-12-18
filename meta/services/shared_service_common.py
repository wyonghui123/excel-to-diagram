# -*- coding: utf-8 -*-
"""通用共享服务中心（SSC）公共错误与配置读取。

依据: docs/specs/spec-shared-service-center-object-model-2026-10-31.md §8
口径:
  · 域 Adapter 声明位于 BO YAML 顶层 `shared_service:`（不改元数据解析器，
    本模块按文件读取并缓存）；
  · 所有 SSC 服务接收平台 DataSource，不提交事务（由调用方控制）；
  · 共享中心内核不写域业务状态字段（域状态只由域 Service 迁移）。
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, List, Optional

from meta.core.domain_error import DomainError

SCHEMA_DIR = Path(__file__).resolve().parents[1] / 'schemas'
_PROFILE_CACHE: Dict[str, Any] = {}

VALID_REQUEST_MODES = ('service_request', 'business_document')
VALID_REQUEST_KINDS = ('service', 'inquiry', 'exception')
VALID_ASSIGN_POLICIES = (
    'direct', 'claim', 'round_robin', 'skill_based', 'capacity_skill', 'ai_routed')
VALID_AGREEMENT_LEVELS = ('SLA', 'OLA', 'UC')

TASK_TERMINAL_STATUSES = ('done', 'failed', 'cancelled', 'skipped', 'dead')
TASK_ACTIVE_STATUSES = (
    'pending', 'ready', 'claimed', 'in_progress', 'blocked', 'waiting_approval')

CATALOG_TABLE = 'service_catalog_items'
QUEUE_TABLE = 'assignment_groups'
REQUEST_TABLE = 'service_requests'
TASK_TABLE = 'tasks'
MILESTONE_TABLE = 'sla_milestones'
EVENT_TABLE = 'service_events'


class SharedServiceError(DomainError):
    """通用共享服务中心业务错误（缺省 422，权限类 403）。"""

    default_http_status = 422


def fail(code: str, message: str, http_status: Optional[int] = None,
         data: Any = None):
    raise SharedServiceError(code, message, http_status, data)


def _yaml_loader():
    import yaml
    return getattr(yaml, 'CSafeLoader', yaml.SafeLoader)


def get_shared_service_profile(object_type: str) -> Dict[str, Any]:
    """读取指定对象 YAML 的 `shared_service:` 声明；未声明返回空 dict。"""
    key = str(object_type or '')
    if not key:
        return {}
    path = SCHEMA_DIR / ('%s.yaml' % key)
    if not path.exists():
        return {}
    try:
        mtime = path.stat().st_mtime
    except OSError:
        mtime = 0
    cached = _PROFILE_CACHE.get(key)
    if cached and cached[0] == mtime:
        return dict(cached[1])
    try:
        import yaml
        with open(path, 'r', encoding='utf-8') as handle:
            data = yaml.load(handle, Loader=_yaml_loader()) or {}
        profile = data.get('shared_service') or {}
        if not isinstance(profile, dict):
            profile = {}
    except Exception:  # noqa: BLE001 - 配置损坏按未声明处理
        profile = {}
    _PROFILE_CACHE[key] = (mtime, dict(profile))
    return dict(profile)


def is_shared_service_enabled(object_type: str) -> bool:
    profile = get_shared_service_profile(object_type)
    return bool(profile.get('enabled'))


def clear_profile_cache() -> None:
    _PROFILE_CACHE.clear()


def parse_json_value(value: Any, default: Any = None) -> Any:
    if value in (None, ''):
        return default
    if isinstance(value, (dict, list)):
        return value
    try:
        import json
        return json.loads(value)
    except (TypeError, ValueError):
        return default


def parse_skills(value: Any) -> List[str]:
    """技能集合解析：JSON 数组 / 逗号分隔字符串 / 列表。"""
    if value in (None, ''):
        return []
    if isinstance(value, str):
        parsed = parse_json_value(value, None)
        if isinstance(parsed, list):
            return [str(item).strip() for item in parsed if str(item).strip()]
        return [part.strip() for part in value.split(',') if part.strip()]
    if isinstance(value, (list, tuple, set)):
        return [str(item).strip() for item in value if str(item).strip()]
    return []


__all__ = [
    'CATALOG_TABLE', 'EVENT_TABLE', 'MILESTONE_TABLE', 'QUEUE_TABLE',
    'REQUEST_TABLE', 'SCHEMA_DIR', 'SharedServiceError', 'TASK_ACTIVE_STATUSES',
    'TASK_TABLE', 'TASK_TERMINAL_STATUSES', 'VALID_AGREEMENT_LEVELS',
    'VALID_ASSIGN_POLICIES', 'VALID_REQUEST_KINDS', 'VALID_REQUEST_MODES',
    'clear_profile_cache', 'fail', 'get_shared_service_profile',
    'is_shared_service_enabled', 'parse_json_value', 'parse_skills',
]
