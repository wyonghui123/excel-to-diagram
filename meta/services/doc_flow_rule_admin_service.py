# -*- coding: utf-8 -*-
"""DocFlow 规则/码表管理服务（L25 S4-02 / S4-03）。

职责:
  · 规则生命周期：draft 保存/更新 → publish（完整校验 + 同事务写 revision/effective）
    → deprecate（停用）→ rollback（复制旧快照生成新版本）；版本号并发控制 expected_version 409；
  · 查询：有效规则详情（版本号/来源）、revision 列表/详情/快照/diff；
  · 码表管理：查看/整表替换租户或平台码表行/删除租户覆盖回落平台；
  · 审计：发布/停用/回滚/码表变更写既有 audit_logs（复用 audit_service.write_business_audit）；
  · 权限：管理操作断言 doc_flow_rule:manage / doc_flow_lookup:manage（服务层防绕过）。
"""
from __future__ import annotations

import hashlib
import json
from contextlib import contextmanager
from typing import Any, Dict, List, Optional, Tuple

from meta.core import doc_flow_lookup_store as lookup_store
from meta.core import doc_flow_rule_revision_store as revision_store
from meta.core import doc_flow_rule_store as rule_store
from meta.core.coercion import now_iso
from meta.core.doc_conversion_contract import (
    RULE_DECLARATION_FIELDS,
    normalize_rule_declaration,
    rule_content_hash,
    validate_rule_definition,
)
from meta.core.tenant_context import explicit_tenant_id
from meta.services.doc_flow_permissions import (
    LOOKUP_MANAGE_PERMISSION,
    LOOKUP_READ_PERMISSION,
    RULE_MANAGE_PERMISSION,
    RULE_READ_PERMISSION,
    check_service_any_permission,
    check_service_permission,
    current_user_info,
    is_platform_admin,
)
from meta.services.doc_flow_service import DocFlowServiceError

_AUDIT_RULE_TYPE = 'doc_flow_rule'
_AUDIT_LOOKUP_TYPE = 'doc_flow_lookup'


@contextmanager
def _transaction(data_source):
    txn = getattr(data_source, 'transaction', None)
    if callable(txn):
        with txn():
            yield
        return
    try:
        yield
        commit = getattr(data_source, 'commit', None)
        if callable(commit):
            commit()
    except Exception:
        rollback = getattr(data_source, 'rollback', None)
        if callable(rollback):
            rollback()
        raise


def _as_tenant(tenant_id: Optional[int]) -> int:
    if tenant_id is not None:
        try:
            return int(tenant_id)
        except (TypeError, ValueError):
            return 0
    try:
        explicit = explicit_tenant_id()
    except Exception:  # noqa: BLE001
        explicit = None
    return int(explicit) if explicit is not None else 0


def _actor_name(actor: Any = None) -> str:
    if actor not in (None, ''):
        return str(actor)
    user = current_user_info() or {}
    return str(user.get('username') or user.get('user_name')
               or user.get('user_id') or 'system')


def _hash_text(value: Any) -> str:
    if value in (None, ''):
        return ''
    text = value if isinstance(value, str) else json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def _rows_hash(rows: List[Dict[str, Any]]) -> str:
    normalized = sorted(
        (
            str(row.get('source_value') or ''),
            str(row.get('target_value') or ''),
            str(row.get('description') or ''),
            int(row.get('is_active') if row.get('is_active') is not None else 1),
        )
        for row in (rows or [])
    )
    return _hash_text(json.dumps(normalized, ensure_ascii=False))


def _conflict(message: str, details: Optional[Dict[str, Any]] = None):
    return DocFlowServiceError(
        'DOC_FLOW_RULE_VERSION_CONFLICT', message, 409, details=details)


def _check_expected_version(expected_version: Any, head_version: int) -> None:
    if expected_version is None:
        return
    try:
        expected = int(expected_version)
    except (TypeError, ValueError):
        raise DocFlowServiceError(
            'DOC_FLOW_RULE_INVALID', 'expected_version 必须是整数', 400)
    if expected != int(head_version):
        raise _conflict(
            '规则版本冲突: expected_version=%s 当前=%s'
            % (expected, head_version),
            {'expected_version': expected, 'current_version': int(head_version)})


class DocFlowRuleAdminService:
    def __init__(self, platform_ds):
        self.platform_ds = platform_ds
        # 运行期兜底：版本表由 v673 迁移建表；测试/旧库未跑迁移时幂等补齐
        try:
            from meta.migrations.v673__doc_flow_rule_revision import (
                ensure_table as _ensure_revision_table,
            )
            _ensure_revision_table(platform_ds)
        except Exception:  # noqa: BLE001 - PG 或受限连接交由迁移负责
            pass

    # ------------------------------------------------------------------ 审计
    def _audit(self, action: str, resource_type: str, resource_id: str, *,
               tenant_id: int, actor: Any = None, before_hash: str = '',
               after_hash: str = '', revision: Optional[int] = None,
               package_ref: Optional[str] = None,
               extra: Optional[Dict[str, Any]] = None) -> None:
        payload = {
            'actor': _actor_name(actor),
            'tenant_id': int(tenant_id),
            'resource_type': resource_type,
            'resource_id': resource_id,
            'action': action,
            'before_hash': before_hash or '',
            'after_hash': after_hash or '',
            'revision': revision,
            'package_ref': package_ref or None,
        }
        if extra:
            payload.update(extra)
        if not self._audit_table_exists():
            return
        try:
            from meta.core.audit_service import write_business_audit
            write_business_audit(
                self.platform_ds, resource_type, resource_id, action,
                user_id=payload['actor'], extra=payload)
        except Exception:  # noqa: BLE001 - 审计失败不阻断业务（遵循既有审计口径）
            pass

    def _audit_table_exists(self) -> bool:
        try:
            rows = self.platform_ds.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' "
                "AND name='audit_logs' LIMIT 1").fetchall()
            return bool(rows)
        except Exception:  # noqa: BLE001 - 非 sqlite 连接交给写入端尝试
            return True

    # ------------------------------------------------------------------ 内部
    def _validate(self, rule: Dict[str, Any], tenant_id: int, *,
                  allow_duplicate: bool = False) -> None:
        issues = validate_rule_definition(
            rule, data_source=self.platform_ds, tenant_id=tenant_id,
            check_schema=True)
        if allow_duplicate:
            issues = [item for item in issues
                      if item.get('code') != 'DOC_FLOW_RULE_DUPLICATE']
        if issues:
            first = issues[0]
            raise DocFlowServiceError(
                'DOC_FLOW_RULE_INVALID',
                first.get('message') or '规则校验失败', 400,
                details={'issues': issues})

    def _require_revision(self, tenant_id: int, rule_id: str,
                          version_no: Optional[int] = None,
                          *, status: Optional[str] = None) -> Dict[str, Any]:
        if version_no is not None:
            revision = revision_store.get_revision(
                self.platform_ds, rule_id, int(version_no), tenant_id)
            if revision is None:
                raise DocFlowServiceError(
                    'DOC_FLOW_RULE_NOT_FOUND',
                    '规则版本不存在: %s@v%s' % (rule_id, version_no), 404)
            return revision
        revision = revision_store.latest_revision(
            self.platform_ds, rule_id, tenant_id, status=status)
        if revision is None:
            raise DocFlowServiceError(
                'DOC_FLOW_RULE_NOT_FOUND',
                '规则版本不存在: %s（tenant=%s）' % (rule_id, tenant_id), 404)
        return revision

    def _write_effective(self, tenant_id: int, snapshot: Dict[str, Any],
                         *, status: str = 'active',
                         activate: bool = True) -> None:
        payload = dict(snapshot)
        payload['tenant_id'] = int(tenant_id)
        rule_store.upsert_rules(self.platform_ds, [payload])
        if activate:
            rule_store.set_rule_status(
                self.platform_ds, str(snapshot.get('rule_id') or ''),
                status, tenant_id=int(tenant_id))

    def _effective_hash(self, tenant_id: int, rule_id: str) -> str:
        existing = rule_store.get_scope_rule(
            self.platform_ds, rule_id, int(tenant_id))
        return rule_content_hash(existing) if existing else ''

    # ------------------------------------------------------------------ 草稿
    def save_draft(self, rule: Dict[str, Any], *, rule_id: Optional[str] = None,
                   tenant_id: Optional[int] = None, actor: Any = None,
                   expected_version: Any = None,
                   change_summary: str = '',
                   based_on_version: Optional[int] = None) -> Dict[str, Any]:
        check_service_permission(RULE_MANAGE_PERMISSION)
        tenant = _as_tenant(tenant_id)
        payload = dict(rule or {})
        rid = str(rule_id or payload.get('rule_id') or '').strip()
        if not rid:
            raise DocFlowServiceError(
                'DOC_FLOW_RULE_INVALID', '缺少 rule_id', 400)
        payload['rule_id'] = rid
        snapshot = normalize_rule_declaration(payload)

        head = revision_store.max_version_no(self.platform_ds, rid, tenant)
        _check_expected_version(expected_version, head)
        latest_draft = revision_store.latest_revision(
            self.platform_ds, rid, tenant, status='draft')
        actor_name = _actor_name(actor)
        with _transaction(self.platform_ds):
            if latest_draft is not None and latest_draft['version_no'] == head:
                revision_store.update_revision_draft(
                    self.platform_ds, latest_draft['id'],
                    snapshot=snapshot,
                    change_summary=change_summary or latest_draft.get(
                        'change_summary'),
                    based_on_version=(
                        based_on_version if based_on_version is not None
                        else latest_draft.get('based_on_version')))
                version = latest_draft['version_no']
                status = 'draft'
                revision_id = latest_draft['id']
                based = (based_on_version if based_on_version is not None
                         else latest_draft.get('based_on_version'))
            else:
                version = head + 1
                if based_on_version is None:
                    latest_pub = revision_store.latest_revision(
                        self.platform_ds, rid, tenant, status='published')
                    based = latest_pub['version_no'] if latest_pub else None
                else:
                    based = int(based_on_version)
                revision_id = revision_store.insert_revision(
                    self.platform_ds, tenant_id=tenant, rule_id=rid,
                    version_no=version, status='draft', snapshot=snapshot,
                    change_summary=change_summary, created_by=actor_name,
                    based_on_version=based)
                status = 'draft'
        return {
            'rule_id': rid, 'tenant_id': tenant, 'version_no': version,
            'status': status, 'revision_id': revision_id,
            'based_on_version': based,
            'change_summary': change_summary or '',
            'snapshot': snapshot,
            'snapshot_hash': rule_content_hash(snapshot),
        }

    def update_draft(self, rule_id: str, rule: Dict[str, Any], *,
                     tenant_id: Optional[int] = None, actor: Any = None,
                     expected_version: Any = None,
                     change_summary: str = '',
                     based_on_version: Optional[int] = None) -> Dict[str, Any]:
        return self.save_draft(
            rule, rule_id=rule_id, tenant_id=tenant_id, actor=actor,
            expected_version=expected_version, change_summary=change_summary,
            based_on_version=based_on_version)

    # ------------------------------------------------------------------ 发布
    def _commit_publish(self, tenant_id: int, rule_id: str,
                        snapshot: Dict[str, Any], *, actor: Any = None,
                        action: str = 'publish',
                        change_summary: str = '',
                        based_on_version: Optional[int] = None,
                        package_ref: Optional[str] = None,
                        existing_revision: Optional[Dict[str, Any]] = None,
                        version_no: Optional[int] = None,
                        activate: bool = True,
                        allow_duplicate: bool = False) -> Dict[str, Any]:
        self._validate(snapshot, tenant_id, allow_duplicate=allow_duplicate)
        snapshot = dict(snapshot)
        # [L25 S7-06] 租户覆盖发布时记录平台基线版本/哈希（未显式提供才自动填）
        if int(tenant_id) > 0:
            platform_rule = rule_store.get_scope_rule(
                self.platform_ds, rule_id, 0)
            platform_head = revision_store.max_version_no(
                self.platform_ds, rule_id, 0) or 0
            platform_hash = (
                rule_content_hash(normalize_rule_declaration(platform_rule))
                if platform_rule else '')
            if not snapshot.get('base_version'):
                snapshot['base_version'] = platform_head
            if not snapshot.get('base_hash'):
                snapshot['base_hash'] = platform_hash
        before_hash = self._effective_hash(tenant_id, rule_id)
        after_hash = rule_content_hash(snapshot)
        actor_name = _actor_name(actor)
        now = now_iso()
        with _transaction(self.platform_ds):
            if existing_revision is not None:
                revision_id = int(existing_revision['id'])
                version = int(existing_revision['version_no'])
                revision_store.mark_published(
                    self.platform_ds, revision_id,
                    published_by=actor_name, published_at=now)
            else:
                head = revision_store.max_version_no(
                    self.platform_ds, rule_id, tenant_id)
                if version_no is None:
                    version = head + 1
                else:
                    version = int(version_no)
                    if version <= head and revision_store.get_revision(
                            self.platform_ds, rule_id, version,
                            tenant_id) is not None:
                        raise _conflict(
                            '规则版本已存在: %s@v%s' % (rule_id, version))
                try:
                    revision_id = revision_store.insert_revision(
                        self.platform_ds, tenant_id=int(tenant_id),
                        rule_id=rule_id, version_no=version,
                        status='published', snapshot=snapshot,
                        change_summary=change_summary or (
                            'published via %s' % action),
                        created_by=actor_name, published_by=actor_name,
                        published_at=now,
                        based_on_version=based_on_version)
                except Exception as exc:  # noqa: BLE001 - 唯一键并发冲突
                    if 'unique' in str(exc).lower() or 'duplicate' in str(exc).lower():
                        raise _conflict(
                            '规则版本并发冲突: %s@v%s' % (rule_id, version))
                    raise
            revision_store.archive_published_except(
                self.platform_ds, tenant_id, rule_id, revision_id)
            self._write_effective(
                tenant_id, snapshot, status='active', activate=activate)
            self._audit(
                action, _AUDIT_RULE_TYPE, rule_id,
                tenant_id=tenant_id, actor=actor_name,
                before_hash=before_hash, after_hash=after_hash,
                revision=version, package_ref=package_ref,
                extra={'change_summary': change_summary or ''})
        result = dict(snapshot)
        result.update({
            'tenant_id': int(tenant_id), 'status': 'active',
            'version_no': version, 'revision_id': revision_id,
            'based_on_version': based_on_version,
            'snapshot_hash': after_hash,
        })
        return result

    def publish_definition(self, rule: Dict[str, Any], *,
                           tenant_id: Optional[int] = None,
                           actor: Any = None,
                           expected_version: Any = None,
                           change_summary: str = '',
                           based_on_version: Optional[int] = None,
                           package_ref: Optional[str] = None,
                           action: str = 'publish',
                           activate: bool = True,
                           allow_duplicate: bool = False) -> Dict[str, Any]:
        """直接发布完整规则定义为新版本（seed / 配置包 / 初始化用）。"""
        check_service_permission(RULE_MANAGE_PERMISSION)
        tenant = _as_tenant(tenant_id)
        payload = dict(rule or {})
        rid = str(payload.get('rule_id') or '').strip()
        if not rid:
            raise DocFlowServiceError(
                'DOC_FLOW_RULE_INVALID', '缺少 rule_id', 400)
        payload['rule_id'] = rid
        snapshot = normalize_rule_declaration(payload)
        head = revision_store.max_version_no(self.platform_ds, rid, tenant)
        _check_expected_version(expected_version, head)
        return self._commit_publish(
            tenant, rid, snapshot, actor=actor, action=action,
            change_summary=change_summary,
            based_on_version=based_on_version, package_ref=package_ref,
            activate=activate, allow_duplicate=allow_duplicate)

    def publish(self, rule_id: str, *, tenant_id: Optional[int] = None,
                version_no: Optional[int] = None, actor: Any = None,
                expected_version: Any = None,
                change_summary: str = '',
                package_ref: Optional[str] = None) -> Dict[str, Any]:
        check_service_permission(RULE_MANAGE_PERMISSION)
        tenant = _as_tenant(tenant_id)
        rid = str(rule_id or '').strip()
        head = revision_store.max_version_no(self.platform_ds, rid, tenant)
        _check_expected_version(expected_version, head)
        if version_no is not None:
            revision = self._require_revision(
                tenant, rid, version_no=int(version_no))
            if revision.get('status') != 'draft':
                raise DocFlowServiceError(
                    'DOC_FLOW_RULE_INVALID',
                    '仅 draft 版本可发布（当前 %s）' % revision.get('status'), 400)
        else:
            revision = revision_store.latest_revision(
                self.platform_ds, rid, tenant, status='draft')
            if revision is None:
                raise DocFlowServiceError(
                    'DOC_FLOW_RULE_NOT_FOUND',
                    '未找到草稿版本: %s（tenant=%s）' % (rid, tenant), 404)
        snapshot = revision.get('snapshot') or {}
        return self._commit_publish(
            tenant, rid, snapshot, actor=actor, action='publish',
            change_summary=change_summary or revision.get('change_summary') or '',
            based_on_version=revision.get('based_on_version'),
            package_ref=package_ref, existing_revision=revision)

    # ------------------------------------------------------------------ 停用
    def deprecate(self, rule_id: str, *, tenant_id: Optional[int] = None,
                  actor: Any = None, expected_version: Any = None,
                  change_summary: str = '',
                  package_ref: Optional[str] = None) -> Dict[str, Any]:
        check_service_permission(RULE_MANAGE_PERMISSION)
        tenant = _as_tenant(tenant_id)
        rid = str(rule_id or '').strip()
        head = revision_store.max_version_no(self.platform_ds, rid, tenant)
        _check_expected_version(expected_version, head)
        rule = rule_store.get_scope_rule(self.platform_ds, rid, tenant)
        if rule is None:
            raise DocFlowServiceError(
                'DOC_FLOW_RULE_NOT_FOUND',
                '规则不存在: %s（tenant=%s）' % (rid, tenant), 404)
        if rule.get('status') != 'active':
            raise DocFlowServiceError(
                'DOC_FLOW_RULE_NOT_ACTIVE',
                '规则当前状态为 %s，不可停用' % rule.get('status'), 409)
        before_hash = rule_content_hash(rule)
        actor_name = _actor_name(actor)
        with _transaction(self.platform_ds):
            rule_store.set_rule_status(
                self.platform_ds, rid, 'deprecated', tenant_id=tenant)
            revisions = revision_store.list_revisions(
                self.platform_ds, rid, tenant, status='published')
            for item in revisions:
                self.platform_ds.execute(
                    "UPDATE doc_flow_rule_revision SET status = 'archived' "
                    "WHERE id = ?", (int(item['id']),))
            self._audit(
                'deprecate', _AUDIT_RULE_TYPE, rid,
                tenant_id=tenant, actor=actor_name,
                before_hash=before_hash, after_hash=before_hash,
                revision=head or None, package_ref=package_ref,
                extra={'change_summary': change_summary or '',
                       'status': 'deprecated'})
        return {
            'rule_id': rid, 'tenant_id': tenant, 'status': 'deprecated',
            'version_no': head, 'snapshot_hash': before_hash,
        }

    # ------------------------------------------------------------------ 回滚
    def rollback(self, rule_id: str, version_no: int, *,
                 tenant_id: Optional[int] = None, actor: Any = None,
                 expected_version: Any = None,
                 change_summary: str = '',
                 package_ref: Optional[str] = None) -> Dict[str, Any]:
        check_service_permission(RULE_MANAGE_PERMISSION)
        tenant = _as_tenant(tenant_id)
        rid = str(rule_id or '').strip()
        head = revision_store.max_version_no(self.platform_ds, rid, tenant)
        _check_expected_version(expected_version, head)
        target = self._require_revision(tenant, rid, version_no=int(version_no))
        snapshot = normalize_rule_declaration(target.get('snapshot') or {})
        return self._commit_publish(
            tenant, rid, snapshot, actor=actor, action='rollback',
            change_summary=change_summary or (
                'rollback to v%s' % int(version_no)),
            based_on_version=int(version_no), package_ref=package_ref)

    # ------------------------------------------------------------------ 查询
    def get_detail(self, rule_id: str, *,
                   tenant_id: Optional[int] = None) -> Dict[str, Any]:
        check_service_any_permission(
            [RULE_MANAGE_PERMISSION, RULE_READ_PERMISSION])
        tenant = _as_tenant(tenant_id)
        rid = str(rule_id or '').strip()
        rule = rule_store.get_rule(
            self.platform_ds, rid, tenant_id=tenant)
        if rule is None:
            raise DocFlowServiceError(
                'DOC_FLOW_RULE_NOT_FOUND',
                '单据流规则不存在: %s' % rid, 404)
        exact = rule_store.get_scope_rule(self.platform_ds, rid, tenant)
        if tenant > 0 and exact is not None:
            source = 'tenant_override'
            scope_tenant = tenant
        elif exact is not None and tenant == 0:
            source = 'platform'
            scope_tenant = 0
        else:
            source = 'platform'
            scope_tenant = 0
        latest = revision_store.latest_revision(
            self.platform_ds, rid, scope_tenant)
        published = revision_store.latest_revision(
            self.platform_ds, rid, scope_tenant, status='published')
        version_no = (published or latest or {}).get('version_no')
        platform_rule = rule_store.get_scope_rule(self.platform_ds, rid, 0)
        return {
            'rule': rule,
            'source': source,
            'scope_tenant_id': scope_tenant,
            'version_no': version_no,
            'status': rule.get('status'),
            'updated_at': rule.get('updated_at'),
            'snapshot_hash': rule_content_hash(rule),
            'base': self.base_metadata(tenant, rule),
            # [S7-06] 租户覆盖时附带平台基线只读快照（继承/覆盖视图数据源）
            'baseline_rule': (
                normalize_rule_declaration(platform_rule)
                if source == 'tenant_override' and platform_rule else None),
            'available_hooks': self._available_hooks(tenant),
        }

    @staticmethod
    def _available_hooks(tenant_id: int) -> Dict[str, List[Dict[str, Any]]]:
        """[S7-07] 扩展 hook 仅返回代码注册表可选项（供 UI 选择）。"""
        try:
            from meta.core.doc_flow_runtime_hooks import list_hook_options
            return list_hook_options(tenant_id=tenant_id)
        except Exception:  # noqa: BLE001 - 注册表不可用时 UI 降级为空列表
            return {'check': [], 'map': [], 'create': []}

    def diff_baseline(self, rule_id: str, *,
                      tenant_id: Optional[int] = None) -> Dict[str, Any]:
        """[S7-06] 平台基线 vs 当前租户覆盖只读 diff（不自动覆盖）。"""
        check_service_any_permission(
            [RULE_MANAGE_PERMISSION, RULE_READ_PERMISSION])
        tenant = _as_tenant(tenant_id)
        rid = str(rule_id or '').strip()
        platform_rule = rule_store.get_scope_rule(self.platform_ds, rid, 0)
        override_rule = (
            rule_store.get_scope_rule(self.platform_ds, rid, tenant)
            if tenant > 0 else None)
        effective_rule = override_rule or platform_rule
        left_snap = (normalize_rule_declaration(platform_rule)
                     if platform_rule else {})
        right_snap = (normalize_rule_declaration(effective_rule)
                      if effective_rule else {})
        changes = []
        for field in RULE_DECLARATION_FIELDS:
            before = left_snap.get(field)
            after = right_snap.get(field)
            if before != after:
                changes.append({
                    'field': field, 'before': before, 'after': after})
        base = self.base_metadata(tenant, effective_rule or platform_rule or {})
        return {
            'rule_id': rid,
            'tenant_id': tenant,
            'source': ('tenant_override' if override_rule is not None
                       else ('platform' if platform_rule else 'missing')),
            'from_version': base.get('base_version'),
            'platform_version': base.get('platform_version'),
            'to_version': base.get('platform_version')
                          if override_rule is None else None,
            'from_hash': rule_content_hash(left_snap),
            'to_hash': rule_content_hash(right_snap),
            'stale': base.get('stale'),
            'reason': base.get('reason'),
            'changes': changes,
            'total': len(changes),
        }

    def base_metadata(self, tenant_id: int,
                      rule: Dict[str, Any]) -> Dict[str, Any]:
        """[S7-06] 基线版本/哈希与过期判定（平台基线变更后租户覆盖标记 stale）。"""
        rid = str(rule.get('rule_id') or '')
        base_version = rule.get('base_version')
        base_hash = str(rule.get('base_hash') or '')
        platform_rule = rule_store.get_scope_rule(self.platform_ds, rid, 0)
        current_version = revision_store.max_version_no(
            self.platform_ds, rid, 0) or 0
        current_hash = (
            rule_content_hash(normalize_rule_declaration(platform_rule))
            if platform_rule else '')
        stale = bool(int(tenant_id) > 0 and base_hash and current_hash
                     and base_hash != current_hash)
        return {
            'base_version': base_version,
            'base_hash': base_hash,
            'platform_version': current_version,
            'platform_hash': current_hash,
            'stale': stale,
            'reason': ('平台基线已更新，租户覆盖需复核' if stale else ''),
        }

    def copy_draft(self, rule_id: str, *, new_rule_id: Optional[str] = None,
                   source_version_no: Optional[int] = None,
                   tenant_id: Optional[int] = None, actor: Any = None,
                   change_summary: str = '') -> Dict[str, Any]:
        """[S7-06] 复制指定版本/当前生效版本为新草稿（可另起 rule_id）。"""
        check_service_permission(RULE_MANAGE_PERMISSION)
        tenant = _as_tenant(tenant_id)
        rid = str(rule_id or '').strip()
        if source_version_no is not None:
            revision = self._require_revision(
                tenant, rid, version_no=int(source_version_no))
            snapshot = normalize_rule_declaration(revision.get('snapshot') or {})
            based_on = int(source_version_no)
        else:
            rule = rule_store.get_scope_rule(self.platform_ds, rid, tenant)
            if rule is None:
                raise DocFlowServiceError(
                    'DOC_FLOW_RULE_NOT_FOUND', '规则不存在: %s' % rid, 404)
            snapshot = normalize_rule_declaration(rule)
            based_on = revision_store.max_version_no(
                self.platform_ds, rid, tenant) or None
        target_id = str(new_rule_id or rid).strip()
        snapshot['rule_id'] = target_id
        result = self.save_draft(
            snapshot, rule_id=target_id, tenant_id=tenant, actor=actor,
            change_summary=change_summary or ('copy from %s' % rid),
            based_on_version=based_on)
        result['copied_from'] = rid
        result['source_version_no'] = based_on
        return result

    def export_rule_xml(self, rule_id: str,
                        version_no: Optional[int] = None, *,
                        tenant_id: Optional[int] = None) -> str:
        """[S7-06] 规则快照 XML 视图（只读导出/交换）。"""
        snapshot = self.snapshot(rule_id, version_no=version_no,
                                 tenant_id=tenant_id)
        import xml.etree.ElementTree as ET
        root = ET.Element('docFlowRule', {
            'ruleId': str(snapshot.get('rule_id') or ''),
            'tenantId': str(snapshot.get('tenant_id') or 0),
            'version': str(snapshot.get('version_no') or ''),
            'status': str(snapshot.get('status') or ''),
            'snapshotHash': str(snapshot.get('snapshot_hash') or ''),
        })

        def _emit(parent, tag, value):
            if isinstance(value, dict):
                child = ET.SubElement(parent, tag, {'type': 'dict'})
                for k in sorted(value.keys()):
                    _emit(child, str(k), value[k])
            elif isinstance(value, (list, tuple)):
                child = ET.SubElement(parent, tag, {'type': 'list'})
                for item in value:
                    _emit(child, 'item', item)
            elif value is None:
                ET.SubElement(parent, tag, {'type': 'null'})
            elif isinstance(value, bool):
                ET.SubElement(parent, tag, {'type': 'bool'}).text = (
                    'true' if value else 'false')
            elif isinstance(value, (int, float)):
                ET.SubElement(parent, tag, {'type': 'number'}).text = str(value)
            else:
                ET.SubElement(parent, tag).text = str(value)

        for key in sorted((snapshot.get('snapshot') or {}).keys()):
            _emit(root, str(key), (snapshot.get('snapshot') or {})[key])
        return ET.tostring(root, encoding='unicode')

    def list_revisions(self, rule_id: str, *,
                       tenant_id: Optional[int] = None,
                       include_snapshot: bool = False) -> Dict[str, Any]:
        check_service_permission(RULE_MANAGE_PERMISSION)
        tenant = _as_tenant(tenant_id)
        rid = str(rule_id or '').strip()
        revisions = revision_store.list_revisions(
            self.platform_ds, rid, tenant)
        items = []
        for item in revisions:
            entry = {
                'rule_id': item['rule_id'],
                'tenant_id': item['tenant_id'],
                'version_no': item['version_no'],
                'status': item['status'],
                'change_summary': item.get('change_summary'),
                'created_by': item.get('created_by'),
                'created_at': item.get('created_at'),
                'published_by': item.get('published_by'),
                'published_at': item.get('published_at'),
                'based_on_version': item.get('based_on_version'),
                'snapshot_hash': rule_content_hash(item.get('snapshot') or {}),
                'base_version': (item.get('snapshot') or {}).get('base_version'),
                'base_hash': (item.get('snapshot') or {}).get('base_hash'),
            }
            if include_snapshot:
                entry['snapshot'] = item.get('snapshot') or {}
            items.append(entry)
        return {'rule_id': rid, 'tenant_id': tenant,
                'revisions': items, 'total': len(items)}

    def get_revision(self, rule_id: str, version_no: int, *,
                     tenant_id: Optional[int] = None) -> Dict[str, Any]:
        check_service_permission(RULE_MANAGE_PERMISSION)
        tenant = _as_tenant(tenant_id)
        rid = str(rule_id or '').strip()
        revision = self._require_revision(tenant, rid, version_no=int(version_no))
        snapshot = normalize_rule_declaration(revision.get('snapshot') or {})
        result = dict(revision)
        result['snapshot'] = snapshot
        result['snapshot_hash'] = rule_content_hash(snapshot)
        return result

    def snapshot(self, rule_id: str, version_no: Optional[int] = None, *,
                 tenant_id: Optional[int] = None) -> Dict[str, Any]:
        check_service_permission(RULE_MANAGE_PERMISSION)
        tenant = _as_tenant(tenant_id)
        rid = str(rule_id or '').strip()
        revision = self._require_revision(tenant, rid, version_no=version_no)
        snapshot = normalize_rule_declaration(revision.get('snapshot') or {})
        return {
            'rule_id': rid, 'tenant_id': tenant,
            'version_no': revision['version_no'],
            'status': revision['status'],
            'snapshot': snapshot,
            'snapshot_hash': rule_content_hash(snapshot),
        }

    def diff(self, rule_id: str, from_version: int, to_version: int, *,
             tenant_id: Optional[int] = None) -> Dict[str, Any]:
        check_service_permission(RULE_MANAGE_PERMISSION)
        tenant = _as_tenant(tenant_id)
        rid = str(rule_id or '').strip()
        left = self._require_revision(tenant, rid, version_no=int(from_version))
        right = self._require_revision(tenant, rid, version_no=int(to_version))
        left_snap = normalize_rule_declaration(left.get('snapshot') or {})
        right_snap = normalize_rule_declaration(right.get('snapshot') or {})
        changes = []
        for field in RULE_DECLARATION_FIELDS:
            before = left_snap.get(field)
            after = right_snap.get(field)
            if before != after:
                changes.append({
                    'field': field, 'before': before, 'after': after})
        return {
            'rule_id': rid, 'tenant_id': tenant,
            'from_version': int(from_version),
            'to_version': int(to_version),
            'from_hash': rule_content_hash(left_snap),
            'to_hash': rule_content_hash(right_snap),
            'changes': changes,
            'total': len(changes),
        }

    # ------------------------------------------------------------------ 码表
    def list_lookups(self, *, tenant_id: Optional[int] = None,
                     effective: bool = False) -> Dict[str, Any]:
        check_service_any_permission(
            [LOOKUP_MANAGE_PERMISSION, RULE_MANAGE_PERMISSION,
             LOOKUP_READ_PERMISSION, RULE_READ_PERMISSION])
        tenant = _as_tenant(tenant_id)
        codes = lookup_store.list_lookup_codes(self.platform_ds, tenant_id=tenant)
        if effective:
            items = [{
                'lookup_code': code,
                'values': lookup_store.get_lookup_map(
                    self.platform_ds, code, tenant_id=tenant),
            } for code in codes]
            return {'tenant_id': tenant, 'effective': True,
                    'items': items, 'total': len(items)}
        rows = [row for row in lookup_store.list_lookup_values(self.platform_ds)
                if int(row.get('tenant_id') or 0) in (0, tenant)]
        return {'tenant_id': tenant, 'effective': False,
                'codes': codes, 'items': rows, 'total': len(rows)}

    def get_lookup(self, lookup_code: str, *,
                   tenant_id: Optional[int] = None,
                   effective: bool = False) -> Dict[str, Any]:
        check_service_any_permission(
            [LOOKUP_MANAGE_PERMISSION, RULE_MANAGE_PERMISSION,
             LOOKUP_READ_PERMISSION, RULE_READ_PERMISSION])
        tenant = _as_tenant(tenant_id)
        code = str(lookup_code or '').strip()
        if not code:
            raise DocFlowServiceError(
                'DOC_FLOW_LOOKUP_MISSING', '缺少 lookup_code', 400)
        rows = [row for row in lookup_store.list_lookup_values(
            self.platform_ds, lookup_code=code)
            if int(row.get('tenant_id') or 0) in (0, tenant)]
        if not rows:
            raise DocFlowServiceError(
                'DOC_FLOW_LOOKUP_MISSING',
                '码表不存在: %s' % code, 404,
                details={'lookup_code': code})
        result = {
            'lookup_code': code, 'tenant_id': tenant,
            'items': rows,
            'platform_items': [r for r in rows if int(r['tenant_id']) == 0],
            'tenant_items': [r for r in rows if int(r['tenant_id']) == tenant],
        }
        if effective:
            result['values'] = lookup_store.get_lookup_map(
                self.platform_ds, code, tenant_id=tenant)
        return result

    def replace_lookup(self, lookup_code: str, rows: List[Dict[str, Any]], *,
                       tenant_id: Optional[int] = None, actor: Any = None) -> Dict[str, Any]:
        check_service_permission(LOOKUP_MANAGE_PERMISSION)
        tenant = _as_tenant(tenant_id)
        code = str(lookup_code or '').strip()
        if not code:
            raise DocFlowServiceError(
                'DOC_FLOW_LOOKUP_MISSING', '缺少 lookup_code', 400)
        if rows is None:
            rows = []
        if not isinstance(rows, list):
            raise DocFlowServiceError(
                'DOC_FLOW_RULE_INVALID', 'rows 必须是数组', 400)
        before_rows = [row for row in lookup_store.list_lookup_values(
            self.platform_ds, lookup_code=code)
            if int(row.get('tenant_id') or 0) == tenant]
        before_hash = _rows_hash(before_rows)
        actor_name = _actor_name(actor)
        with _transaction(self.platform_ds):
            try:
                written = lookup_store.replace_lookup_code(
                    self.platform_ds, code, rows, tenant_id=tenant)
            except ValueError as exc:
                raise DocFlowServiceError(
                    'DOC_FLOW_RULE_INVALID', str(exc), 400)
            after_rows = [row for row in lookup_store.list_lookup_values(
                self.platform_ds, lookup_code=code)
                if int(row.get('tenant_id') or 0) == tenant]
            after_hash = _rows_hash(after_rows)
            self._audit(
                'lookup_replace', _AUDIT_LOOKUP_TYPE, code,
                tenant_id=tenant, actor=actor_name,
                before_hash=before_hash, after_hash=after_hash,
                extra={'lookup_code': code, 'rows': written})
        return {
            'lookup_code': code, 'tenant_id': tenant, 'written': written,
            'before_hash': before_hash, 'after_hash': after_hash,
            'items': lookup_store.list_lookup_values(
                self.platform_ds, lookup_code=code, tenant_id=tenant),
        }

    def delete_lookup(self, lookup_code: str, *,
                      tenant_id: Optional[int] = None,
                      actor: Any = None) -> Dict[str, Any]:
        check_service_permission(LOOKUP_MANAGE_PERMISSION)
        tenant = _as_tenant(tenant_id)
        code = str(lookup_code or '').strip()
        if not code:
            raise DocFlowServiceError(
                'DOC_FLOW_LOOKUP_MISSING', '缺少 lookup_code', 400)
        if tenant == 0:
            user = current_user_info()
            if user is not None and not is_platform_admin(user):
                raise DocFlowServiceError(
                    'DOC_FLOW_FORBIDDEN',
                    '平台码表仅平台管理员可删除', 403,
                    details={'required_permission': LOOKUP_MANAGE_PERMISSION})
        before_rows = [row for row in lookup_store.list_lookup_values(
            self.platform_ds, lookup_code=code)
            if int(row.get('tenant_id') or 0) == tenant]
        before_hash = _rows_hash(before_rows)
        actor_name = _actor_name(actor)
        deleted = 0
        with _transaction(self.platform_ds):
            cursor = self.platform_ds.execute(
                "DELETE FROM doc_flow_lookup WHERE tenant_id = ? "
                "AND lookup_code = ?", (tenant, code))
            deleted = int(getattr(cursor, 'rowcount', 0) or 0)
            if deleted:
                self._audit(
                    'lookup_delete', _AUDIT_LOOKUP_TYPE, code,
                    tenant_id=tenant, actor=actor_name,
                    before_hash=before_hash, after_hash='',
                    extra={'lookup_code': code, 'deleted': deleted})
        return {
            'lookup_code': code, 'tenant_id': tenant,
            'deleted': deleted,
            'effective': lookup_store.get_lookup_map(
                self.platform_ds, code, tenant_id=tenant),
        }
