# -*- coding: utf-8 -*-
"""AI-L8 发布列车 feature flag 运行时服务（独立轻量覆盖表 owner）。

边界（spec-layered-config-delivery-ai-coding §14.6）：
  · 词表/状态校验归 ``meta/core/release_train_contract.py``；
  · 默认关闭、fail-closed：未登记 flag / 非法状态 / 表不可用一律拒绝或按关闭处理；
  · 覆盖表 ``feature_flag_overrides`` DDL 由 v631 迁移拥有（runtime-managed）；
  · 不存储/求值任何脚本、表达式或租户上传代码。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

from meta.core import feature_flags
from meta.core import release_train_contract as rt

AUDIT_OBJECT_TYPE = 'feature_flag_override'


class ReleaseFlagError(RuntimeError):
    """发布列车 feature flag 服务错误（携带稳定错误码）。"""

    def __init__(self, code: str, message: str):
        super().__init__('[%s] %s' % (code, message))
        self.code = code
        self.message = message


def _now() -> str:
    return datetime.now().isoformat(timespec='seconds')


def _meta_db():
    from meta.core.datasource import get_data_source
    from meta.core.db_path import get_meta_db_path
    return get_data_source('sqlite', database=get_meta_db_path())


class ReleaseFlagService:
    """feature_flag_overrides 读写与生效状态解析（fail-closed）。"""

    def __init__(self, data_source=None):
        self._ds = data_source

    @property
    def ds(self):
        if self._ds is None:
            self._ds = _meta_db()
        return self._ds

    def _validate(self, flag_name: Any, state: Any = None) -> Dict[str, Any]:
        try:
            return rt.validate_feature_flag(flag_name, state)
        except rt.ReleaseTrainError as exc:
            raise ReleaseFlagError(exc.code, exc.message) from exc

    def list_flags(self) -> List[Dict[str, Any]]:
        overrides = feature_flags.load_feature_flag_overrides(self.ds)
        items: List[Dict[str, Any]] = []
        for name in rt.RELEASE_FEATURE_FLAGS:
            definition = rt.RELEASE_FEATURE_FLAGS[name]
            items.append({
                'flag_name': name,
                'default': bool(definition.get('default', False)),
                'state': str(overrides.get(name) or ''),
                'override': str(overrides.get(name) or '') or None,
                'effective': feature_flags.resolve_release_flag(
                    name, overrides=overrides),
                'description': str(definition.get('description') or ''),
                # 版本不在此复制字面量：读取平台版本唯一 owner
                'min_core_version': rt.current_core_version(),
            })
        return items

    def get_override(self, flag_name: Any) -> Optional[Dict[str, Any]]:
        validated = self._validate(flag_name)
        rows = self.ds.query(
            'SELECT * FROM {0} WHERE flag_name = ? ORDER BY id DESC LIMIT 1'
            .format(rt.FEATURE_FLAG_TABLE), (validated['flag_name'],))
        if not rows:
            return None
        return dict(rows[0])

    def effective(self, flag_name: Any, *,
                  env: Optional[Dict[str, str]] = None) -> bool:
        validated = self._validate(flag_name)
        overrides = feature_flags.load_feature_flag_overrides(self.ds)
        return feature_flags.resolve_release_flag(
            validated['flag_name'], overrides=overrides, env=env)

    def set_override(self, flag_name: Any, state: Any, *,
                     updated_by: str = 'system',
                     reason: str = '') -> Dict[str, Any]:
        validated = self._validate(flag_name, state)
        now = _now()
        name = validated['flag_name']
        existing = self.get_override(name)
        with self.ds.transaction():
            if existing is None:
                self.ds.execute(
                    'INSERT INTO {0} (flag_name, state, updated_by, reason, '
                    'updated_at) VALUES (?, ?, ?, ?, ?)'.format(
                        rt.FEATURE_FLAG_TABLE),
                    (name, validated['state'], str(updated_by or 'system'),
                     str(reason or ''), now))
            else:
                self.ds.execute(
                    'UPDATE {0} SET state = ?, updated_by = ?, reason = ?, '
                    'updated_at = ? WHERE id = ?'.format(rt.FEATURE_FLAG_TABLE),
                    (validated['state'], str(updated_by or 'system'),
                     str(reason or ''), now, existing['id']))
        record = self.get_override(name)
        return {'flag_name': name, 'state': validated['state'],
                'record': record, 'created': existing is None}

    def clear_override(self, flag_name: Any) -> Dict[str, Any]:
        validated = self._validate(flag_name)
        name = validated['flag_name']
        with self.ds.transaction():
            self.ds.execute(
                'DELETE FROM {0} WHERE flag_name = ?'.format(
                    rt.FEATURE_FLAG_TABLE), (name,))
        return {'flag_name': name, 'cleared': True,
                'effective': self.effective(name)}


def get_release_flag_service() -> ReleaseFlagService:
    return ReleaseFlagService()
