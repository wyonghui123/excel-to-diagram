# -*- coding: utf-8 -*-
"""AI-L8 发布列车 feature flag 运行时服务（独立轻量覆盖表 owner）。

边界（spec-layered-config-delivery-ai-coding §14.6）：
  · 词表/状态校验归 ``meta/core/release_train_contract.py``；
  · 默认关闭、fail-closed：未登记 flag / 非法状态 / 表不可用一律拒绝或按关闭处理；
  · 覆盖表 ``feature_flag_overrides`` DDL 由 v631 迁移拥有（runtime-managed）；
  · 不存储/求值任何脚本、表达式或租户上传代码。
"""
from __future__ import annotations

import os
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

    def _audit(self, action: str, flag_name: str, *,
               actor: Any = 'system', extra: Optional[Dict[str, Any]] = None
               ) -> None:
        try:
            from meta.core.audit_service import AuditService
            payload = {'flag_name': flag_name}
            payload.update(dict(extra or {}))
            AuditService(self.ds).log(
                object_type=AUDIT_OBJECT_TYPE,
                object_id=flag_name, action=action,
                user_id=str(actor or ''), user_name=str(actor or ''),
                extra_data=payload)
        except Exception:  # noqa: BLE001 - 审计失败不阻断主流程
            pass

    def set_override(self, flag_name: Any, state: Any, *,
                     updated_by: str = 'system',
                     reason: str = '',
                     idempotency_key: Optional[str] = None) -> Dict[str, Any]:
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
        self._audit('FLAG_OVERRIDE_SET', name, actor=updated_by, extra={
            'state': validated['state'],
            'previous_state': (existing or {}).get('state'),
            'reason': str(reason or '')[:200],
            'idempotency_key': str(idempotency_key or '')[:128],
        })
        record = self.get_override(name)
        return {'flag_name': name, 'state': validated['state'],
                'record': record, 'created': existing is None}

    def clear_override(self, flag_name: Any, *,
                       updated_by: str = 'system',
                       reason: str = '',
                       idempotency_key: Optional[str] = None) -> Dict[str, Any]:
        validated = self._validate(flag_name)
        name = validated['flag_name']
        existing = self.get_override(name)
        with self.ds.transaction():
            self.ds.execute(
                'DELETE FROM {0} WHERE flag_name = ?'.format(
                    rt.FEATURE_FLAG_TABLE), (name,))
        self._audit('FLAG_OVERRIDE_CLEARED', name, actor=updated_by, extra={
            'previous_state': (existing or {}).get('state'),
            'reason': str(reason or '')[:200],
            'idempotency_key': str(idempotency_key or '')[:128],
        })
        return {'flag_name': name, 'cleared': existing is not None,
                'effective': self.resolve_for_decision(name)['value']}

    def unified_view(self, *, env: Optional[Dict[str, str]] = None
                     ) -> Dict[str, Any]:
        """统一开关视图（L23 D 23.14）：派生自词表/覆盖/规则 owner，不另存配置。"""
        from datetime import datetime, timezone
        overrides = feature_flags.load_feature_flag_overrides(self.ds)
        try:
            rule_rows = self.list_targeting_rules()
        except Exception:  # noqa: BLE001 - 表不可用按无规则
            rule_rows = []
        rule_counts: Dict[str, int] = {}
        for row in rule_rows:
            name = str(row.get('flag_name') or '')
            rule_counts[name] = rule_counts.get(name, 0) + 1
        release_items: List[Dict[str, Any]] = []
        for name, definition in rt.RELEASE_FEATURE_FLAGS.items():
            decision = self.resolve_for_decision(name, env=env)
            release_items.append({
                'flag_name': name,
                'kind': 'release_flag',
                'owner': rt.RELEASE_TRAIN_OWNER,
                'default': bool(definition.get('default', False)),
                'override': (overrides.get(name) or None) or None,
                'targeting_rule_count': int(rule_counts.get(name, 0)),
                'effective': bool(decision.get('value')),
                'source': decision.get('source'),
                'reason_code': decision.get('reason_code'),
                'config_version': decision.get('config_version'),
                'consumers': list(
                    feature_flags.FLAG_CONSUMERS.get(name, ())),
                'lifecycle': {
                    'kind': 'release_train_flag',
                    'default_state': (
                        'on' if definition.get('default') else 'off'),
                },
                'rollback': 'PUT /flags/%s/override {state: off} 或 env %s=false'
                            % (name, name),
                'description': str(definition.get('description') or ''),
            })
        legacy_items: List[Dict[str, Any]] = []
        for name, default in feature_flags.DEFAULT_FLAGS.items():
            legacy_items.append({
                'flag_name': name,
                'kind': 'legacy_flag',
                'owner': 'meta/core/feature_flags.py',
                'default': bool(default),
                'effective': bool(feature_flags.is_enabled(name)),
                'source': 'env' if name in os.environ else 'default',
                'consumers': list(
                    feature_flags.FLAG_CONSUMERS.get(name, ())),
                'lifecycle': {
                    'kind': 'env_flag',
                    'default_state': 'on' if default else 'off',
                },
                'rollback': 'env %s=%s' % (
                    name, 'false' if default else 'true'),
            })
        return {
            'schema_version': '1.0',
            'generated_at': datetime.now(timezone.utc).isoformat(
                timespec='seconds'),
            'items': release_items + legacy_items,
            'release_flags': release_items,
            'legacy_flags': legacy_items,
            'total': len(release_items) + len(legacy_items),
        }

    # ---------------------------------------------------------- 定向规则（PR-1.3）
    def list_targeting_rules(
            self, flag_name: Optional[Any] = None) -> List[Dict[str, Any]]:
        if flag_name is not None:
            validated = self._validate(flag_name)
            rows = self.ds.query(
                'SELECT * FROM {0} WHERE flag_name = ? '
                'ORDER BY priority ASC, id ASC'.format(
                    feature_flags.TARGETING_TABLE),
                (validated['flag_name'],))
        else:
            rows = self.ds.query(
                'SELECT * FROM {0} ORDER BY flag_name ASC, priority ASC, id ASC'
                .format(feature_flags.TARGETING_TABLE))
        return [dict(row) for row in rows or ()]

    def set_targeting_rule(
            self, flag_name: Any, priority: Any, *,
            clauses: Any = None, segment_code: Optional[str] = None,
            variant: Optional[str] = None,
            rollout_percentage: Any = 0,
            enabled: bool = True,
            created_by: str = 'system',
            reason: str = '',
            idempotency_key: Optional[str] = None) -> Dict[str, Any]:
        """新增/更新定向规则（按 flag_name+priority 幂等 upsert；写审计）。"""
        import json
        validated = self._validate(flag_name)
        name = validated['flag_name']
        if isinstance(priority, bool) or not isinstance(priority, int) \
                or priority < 0:
            raise ReleaseFlagError('FLAG_TARGETING_INVALID', 'priority 必须为非负整数')
        if isinstance(rollout_percentage, bool) or not isinstance(
                rollout_percentage, int) or not (0 <= rollout_percentage <= 10000):
            raise ReleaseFlagError(
                'FLAG_TARGETING_INVALID', 'rollout_percentage 必须在 0–10000')
        clauses_list = clauses if clauses is not None else []
        if not isinstance(clauses_list, list):
            raise ReleaseFlagError('FLAG_TARGETING_INVALID', 'clauses 必须为数组')
        for clause in clauses_list:
            if not isinstance(clause, dict):
                raise ReleaseFlagError('FLAG_TARGETING_INVALID', 'clause 必须为对象')
            if set(clause) - {'field', 'op', 'value', 'values'}:
                raise ReleaseFlagError(
                    'FLAG_TARGETING_INVALID', 'clause 含非白名单键')
            field = str(clause.get('field') or '')
            op = str(clause.get('op') or '').lower()
            if not field or not field.replace('_', '').isalnum() \
                    or op not in ('eq', 'ne', 'in'):
                raise ReleaseFlagError(
                    'FLAG_TARGETING_INVALID', 'clause field/op 非法')
        now = _now()
        existing = self.ds.query(
            'SELECT id FROM {0} WHERE flag_name = ? AND priority = ?'.format(
                feature_flags.TARGETING_TABLE), (name, priority))
        payload = (
            int(priority), json.dumps(clauses_list, ensure_ascii=False),
            segment_code, variant, int(rollout_percentage),
            1 if enabled else 0,
        )
        with self.ds.transaction():
            if existing:
                self.ds.execute(
                    'UPDATE {0} SET clauses_json = ?, segment_code = ?, '
                    'variant = ?, rollout_percentage = ?, enabled = ?, '
                    'updated_at = ? WHERE id = ?'.format(
                        feature_flags.TARGETING_TABLE),
                    (payload[1], payload[2], payload[3], payload[4], payload[5],
                     now, existing[0]['id']))
                rule_id = existing[0]['id']
            else:
                self.ds.execute(
                    'INSERT INTO {0} (flag_name, priority, clauses_json, '
                    'segment_code, variant, rollout_percentage, enabled, '
                    'created_by, created_at, updated_at) '
                    'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)'.format(
                        feature_flags.TARGETING_TABLE),
                    (name, payload[0], payload[1], payload[2], payload[3],
                     payload[4], payload[5], str(created_by or 'system'),
                     now, now))
                rule_id = self.ds.query(
                    'SELECT id FROM {0} WHERE flag_name = ? AND priority = ?'
                    .format(feature_flags.TARGETING_TABLE),
                    (name, priority))[0]['id']
        try:
            from meta.core.audit_service import AuditService
            AuditService(self.ds).log(
                object_type='feature_flag_targeting_rule',
                object_id='%s:%s' % (name, priority),
                action='FLAG_TARGETING_SET',
                user_id=created_by, user_name=created_by,
                extra_data={'flag_name': name, 'priority': priority,
                            'rollout_percentage': int(rollout_percentage),
                            'enabled': bool(enabled),
                            'reason': str(reason or '')[:200],
                            'idempotency_key': str(
                                idempotency_key or '')[:128]})
        except Exception:  # noqa: BLE001 - 审计失败不阻断规则写入
            pass
        return {'id': rule_id, 'flag_name': name, 'priority': priority,
                'clauses': clauses_list,
                'rollout_percentage': int(rollout_percentage),
                'enabled': bool(enabled)}

    def clear_targeting_rule(self, flag_name: Any, priority: Any, *,
                             updated_by: str = 'system',
                             reason: str = '',
                             idempotency_key: Optional[str] = None
                             ) -> Dict[str, Any]:
        validated = self._validate(flag_name)
        name = validated['flag_name']
        with self.ds.transaction():
            self.ds.execute(
                'DELETE FROM {0} WHERE flag_name = ? AND priority = ?'.format(
                    feature_flags.TARGETING_TABLE), (name, int(priority)))
        self._audit('FLAG_TARGETING_CLEARED', name, actor=updated_by, extra={
            'priority': int(priority),
            'reason': str(reason or '')[:200],
            'idempotency_key': str(idempotency_key or '')[:128],
        })
        return {'flag_name': name, 'priority': int(priority), 'cleared': True}

    def resolve_for(self, flag_name: Any, *, tenant_id: Any = None,
                    ring_code: Optional[str] = None,
                    context: Optional[Dict[str, Any]] = None,
                    env: Optional[Dict[str, str]] = None) -> bool:
        """带上下文的 flag 解析（兼容包装；委托单一 decision）。"""
        return bool(self.resolve_for_decision(
            flag_name, tenant_id=tenant_id, ring_code=ring_code,
            context=context, env=env)['value'])

    def resolve_for_decision(
            self, flag_name: Any, *, tenant_id: Any = None,
            ring_code: Optional[str] = None,
            context: Optional[Dict[str, Any]] = None,
            subject_key: Any = None,
            env: Optional[Dict[str, str]] = None,
            config_version: Optional[str] = None,
            now: Any = None) -> Dict[str, Any]:
        """单一 decision 入口（理想/环境/定向/默认，fail-closed）。"""
        decision = feature_flags.resolve_release_flag_decision_for(
            str(flag_name or ''), tenant_id=tenant_id, ring_code=ring_code,
            context=context, subject_key=subject_key, env=env,
            data_source=self.ds, config_version=config_version, now=now)
        reason = str(decision.get('reason_code') or '')
        if reason in (
                feature_flags.FLAG_REASON_UNKNOWN,
                feature_flags.FLAG_REASON_ENV_INVALID,
                feature_flags.FLAG_REASON_OVERRIDE_INVALID,
                feature_flags.FLAG_REASON_TARGETING_INVALID,
                feature_flags.FLAG_REASON_TARGETING_UNRESOLVED,
                feature_flags.FLAG_REASON_EVALUATION_ERROR):
            try:
                from meta.core.governance_otel import record_governance_event
                record_governance_event({
                    'event': 'flag_evaluated',
                    'tenant_id': tenant_id,
                    'env': env.get('ENV') if isinstance(env, dict) else None,
                    'outcome': 'rejected',
                    'error_code': reason,
                })
            except Exception:  # noqa: BLE001 - 观测失败不阻断 flag 评估
                pass
        return decision


def get_release_flag_service() -> ReleaseFlagService:
    return ReleaseFlagService()
