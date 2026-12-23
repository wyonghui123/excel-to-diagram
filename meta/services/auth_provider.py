# -*- coding: utf-8 -*-
"""
认证提供者

支持本地认证和SSO集成（预留）
"""

import hashlib
import os
import re
import json
import secrets
from abc import ABC, abstractmethod
from typing import Optional, Dict, Any, List, Tuple
from dataclasses import dataclass, field

from meta.core.tenant_sql_guard import apply_tenant_scope, has_tenant_column


def _generate_salt(length: int = 16) -> str:
    return secrets.token_hex(length)


def _hash_password_pbdkdf2(password: str, salt: str = None, iterations: int = 100000) -> str:
    """使用 PBKDF2-SHA256 哈希密码（OWASP 推荐）"""
    if salt is None:
        salt = _generate_salt(16)
    stored = "PBKDF2${0}${1}${2}".format(
        iterations,
        salt,
        hashlib.pbkdf2_hmac('sha256', password.encode('utf-8'), salt.encode('utf-8'), iterations).hex()
    )
    return stored


def _verify_password(password: str, password_hash: str) -> bool:
    """验证密码 — 支持 PBKDF2（新版）和 SHA-256（旧版迁移）"""
    if not password_hash:
        return False
    if password_hash.startswith("PBKDF2$"):
        try:
            parts = password_hash.split("$")
            iterations = int(parts[1])
            salt = parts[2]
            stored_hash = parts[3]
            computed = hashlib.pbkdf2_hmac('sha256', password.encode('utf-8'), salt.encode('utf-8'), iterations).hex()
            return secrets.compare_digest(computed, stored_hash)
        except Exception:
            return False
    else:
        legacy_hash = hashlib.sha256(password.encode('utf-8')).hexdigest()
        return secrets.compare_digest(legacy_hash, password_hash)


PASSWORD_MIN_LENGTH = 8
PASSWORD_HISTORY_SIZE = 3


def validate_password_strength(password: str) -> Tuple[bool, str]:
    """
    校验密码复杂度

    规则:
    - 长度 >= 8 位
    - 必须包含字母
    - 必须包含数字

    Returns:
        (is_valid, error_message)
    """
    if len(password) < PASSWORD_MIN_LENGTH:
        return False, f"密码长度不能少于{PASSWORD_MIN_LENGTH}位"
    if not re.search(r'[a-zA-Z]', password):
        return False, "密码必须包含字母"
    if not re.search(r'\d', password):
        return False, "密码必须包含数字"
    return True, ""


def check_password_history(new_password: str, password_history_json: Optional[str]) -> Tuple[bool, str]:
    """
    检查新密码是否与历史密码重复

    Args:
        new_password: 新密码（明文）
        password_history_json: 历史密码 hash 列表的 JSON 字符串

    Returns:
        (is_ok, error_message)
    """
    if not password_history_json:
        return True, ""
    try:
        history_hashes = json.loads(password_history_json)
    except (json.JSONDecodeError, TypeError):
        return True, ""
    for old_hash in history_hashes:
        if _verify_password(new_password, old_hash):
            return False, f"新密码不能与最近{PASSWORD_HISTORY_SIZE}次使用的密码相同"
    return True, ""


def update_password_history(new_password_hash: str, password_history_json: Optional[str]) -> str:
    """
    更新密码历史记录，保留最近 N 个 hash

    Args:
        new_password_hash: 新密码的 hash
        password_history_json: 当前历史记录 JSON

    Returns:
        更新后的 JSON 字符串
    """
    if password_history_json:
        try:
            history = json.loads(password_history_json)
        except (json.JSONDecodeError, TypeError):
            history = []
    else:
        history = []
    history.append(new_password_hash)
    if len(history) > PASSWORD_HISTORY_SIZE:
        history = history[-PASSWORD_HISTORY_SIZE:]
    return json.dumps(history)


@dataclass
class UserInfo:
    user_id: int
    username: str
    display_name: str
    email: str
    roles: List[str] = field(default_factory=list)
    permissions: List[str] = field(default_factory=list)
    token_version: int = 0


class AuthProvider(ABC):
    @abstractmethod
    def authenticate(self, credentials: Dict[str, Any]) -> Optional[UserInfo]:
        pass

    @abstractmethod
    def get_user_by_id(self, user_id: int) -> Optional[UserInfo]:
        pass


class LocalAuthProvider(AuthProvider):
    def __init__(self, data_source):
        self.ds = data_source

    def authenticate(self, credentials: Dict[str, Any]) -> Optional[UserInfo]:
        username = credentials.get('username')
        password = credentials.get('password')

        if not username or not password:
            return None

        # 用户名为全局唯一，但写入按「用户所属租户」收口（登录时尚无租户上下文）
        has_tenant = has_tenant_column(self.ds, 'users')
        columns = 'id, username, email, password_hash, display_name, status'
        if has_tenant:
            columns += ', tenant_id'
        cursor = self.ds.execute(
            "SELECT {0} FROM users WHERE username = ?".format(columns),
            [username]
        )
        row = cursor.fetchone()
        if not row:
            return None

        user = {'id': row[0], 'username': row[1], 'email': row[2], 'password_hash': row[3], 'display_name': row[4], 'status': row[5], 'token_version': 0}
        if has_tenant:
            user['tenant_id'] = row[6]

        if user.get('status') != 'active':
            return None

        if not self._verify_password(password, user['password_hash']):
            return None

        if not (user['password_hash'] or '').startswith('PBKDF2$'):
            self._upgrade_password_hash(user['id'], password,
                                        user.get('tenant_id'))

        sql, params = apply_tenant_scope(
            "UPDATE users SET last_login_at = CURRENT_TIMESTAMP WHERE id = ?",
            [user['id']], 'users', tenant_id=user.get('tenant_id'),
            data_source=self.ds)
        self.ds.execute(sql, params)

        roles = self._get_user_permission_sets(user['id'])
        permissions = self._get_user_permissions(user['id'])

        return UserInfo(
            user_id=user['id'],
            username=user['username'],
            display_name=user.get('display_name') or user['username'],
            email=user.get('email') or '',
            roles=roles,
            permissions=permissions,
            token_version=user.get('token_version', 0)
        )

    def get_user_by_id(self, user_id: int) -> Optional[UserInfo]:
        cursor = self.ds.execute(
            "SELECT id, username, email, display_name, status FROM users WHERE id = ?",
            [user_id]
        )
        row = cursor.fetchone()
        if not row:
            return None

        user = {'id': row[0], 'username': row[1], 'email': row[2], 'display_name': row[3], 'status': row[4], 'token_version': 0}

        if user.get('status') != 'active':
            return None

        roles = self._get_user_permission_sets(user['id'])
        permissions = self._get_user_permissions(user['id'])

        return UserInfo(
            user_id=user['id'],
            username=user['username'],
            display_name=user.get('display_name') or user['username'],
            email=user.get('email') or '',
            roles=roles,
            permissions=permissions,
            token_version=user.get('token_version', 0)
        )

    def _verify_password(self, password: str, password_hash: str) -> bool:
        return _verify_password(password, password_hash)

    def _upgrade_password_hash(self, user_id: int, password: str,
                               tenant_id: Optional[int] = None) -> None:
        """首次登录时将旧 SHA-256 密码升级为 PBKDF2"""
        new_hash = _hash_password_pbdkdf2(password)
        sql, params = apply_tenant_scope(
            "UPDATE users SET password_hash = ? WHERE id = ?",
            [new_hash, user_id], 'users', tenant_id=tenant_id,
            data_source=self.ds)
        self.ds.execute(sql, params)

    def _get_user_effective_org_ids(self, user_id: int) -> List[int]:
        """用户的有效组织 ID 集合 = 任职 org ∪ 祖先链（支撑父组织挂权限集 → 子成员继承）"""
        from meta.core.org_scope import effective_org_ids
        return effective_org_ids(self.ds, user_id)

    def _get_user_permission_sets(self, user_id: int) -> List[Dict]:
        # [P0-2a] PERMISSION_RESOLVER_MODE=new 时统一走 permission_grant_resolver；
        # legacy / shadow 保留原实现（shadow 额外记录与解析器的差异）。
        from meta.core.permission_flags import get_resolver_mode
        if get_resolver_mode() == 'new':
            from meta.core.permission_grant_resolver import resolve_permission_set_ids
            set_ids = resolve_permission_set_ids(self.ds, user_id)
            if not set_ids:
                return []
            placeholders = ','.join('?' * len(set_ids))
            cursor = self.ds.execute(
                f"SELECT id, code, name FROM permission_sets "
                f"WHERE id IN ({placeholders}) ORDER BY id",
                set_ids,
            )
            return [{'id': row[0], 'code': row[1], 'name': row[2]}
                    for row in cursor.fetchall()]

        # [FIX 2026-09-17] 同时考虑直接用户授权 (user_permission_sets) 与组织授权 (org_permission_sets),
        # 之前只走 org_permission_sets 导致 admin 的 user_permission_sets=admin → permission_set=admin → '*'
        # 完全失效, /audit/meta/actions 等需要 '*' 的端点全部 403。
        org_ids = self._get_user_effective_org_ids(user_id)
        union_clauses = ["EXISTS (SELECT 1 FROM user_permission_sets WHERE user_id = ? AND permission_set_id = r.id)"]
        params: list = [user_id]
        if org_ids:
            org_placeholders = ','.join('?' * len(org_ids))
            union_clauses.append(f"EXISTS (SELECT 1 FROM org_permission_sets WHERE permission_set_id = r.id AND org_id IN ({org_placeholders}))")
            params.extend(org_ids)
        where_exists = ' OR '.join(union_clauses)
        cursor = self.ds.execute(
            f"""SELECT r.id, r.code, r.name FROM permission_sets r
               WHERE {where_exists}""",
            params
        )
        roles = []
        seen = set()
        for row in cursor.fetchall():
            permission_set_id = row[0] if isinstance(row, (list, tuple)) else row['id']
            if permission_set_id in seen:
                continue
            seen.add(permission_set_id)
            if isinstance(row, (list, tuple)):
                roles.append({
                    'id': row[0],
                    'code': row[1],
                    'name': row[2],
                })
            else:
                roles.append({
                    'id': row['id'],
                    'code': row['code'],
                    'name': row['name'],
                })
        from meta.core.permission_grant_resolver import shadow_compare
        shadow_compare('auth_provider', self.ds, user_id, [r['id'] for r in roles])
        return roles

    def _get_user_permissions(self, user_id: int) -> List[str]:
        # [P0-2a] new 模式由解析后的权限集单次 JOIN 得出权限码。
        from meta.core.permission_flags import get_resolver_mode
        if get_resolver_mode() == 'new':
            from meta.core.permission_grant_resolver import resolve_permission_codes
            return resolve_permission_codes(self.ds, user_id)

        # [FIX 2026-09-17] 同上, 用户直接授权 + 组织授权两条路径都要并入, 才能拿到 '*' 通配。
        org_ids = self._get_user_effective_org_ids(user_id)
        union_clauses = ["EXISTS (SELECT 1 FROM user_permission_sets WHERE user_id = ? AND permission_set_id = rp.permission_set_id)"]
        params: list = [user_id]
        if org_ids:
            org_placeholders = ','.join('?' * len(org_ids))
            union_clauses.append(f"EXISTS (SELECT 1 FROM org_permission_sets WHERE permission_set_id = rp.permission_set_id AND org_id IN ({org_placeholders}))")
            params.extend(org_ids)
        where_exists = ' OR '.join(union_clauses)
        cursor = self.ds.execute(
            f"""SELECT DISTINCT p.code FROM permissions p
               JOIN permission_set_permissions rp ON p.id = rp.permission_id
               WHERE {where_exists}""",
            params
        )
        return [row[0] if isinstance(row, (list, tuple)) else row['code'] for row in cursor.fetchall()]


class SSOAuthProvider(AuthProvider):
    def __init__(self, data_source, sso_config=None):
        self.ds = data_source
        self.sso_config = sso_config or {}

    def authenticate(self, credentials: Dict[str, Any]) -> Optional[UserInfo]:
        return None

    def get_user_by_id(self, user_id: int) -> Optional[UserInfo]:
        return None
