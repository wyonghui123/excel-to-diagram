# -*- coding: utf-8 -*-
"""
通知安全工具（spec P1-e / FR-8）

- 外部投递地址校验（SSRF 防护）：仅 http/https（可选放行飞书 IM scheme），
  拒绝 userinfo、环回/私网/链路本地/保留地址与元数据主机；域名解析后再校验 IP。
- 密钥脱敏：读取订阅时 `webhook_secret` 只回 `has_secret`。
"""

import ipaddress
import os
import socket
from typing import Tuple
from urllib.parse import urlsplit

ALLOWED_SCHEMES = ('http', 'https')
FEISHU_SCHEMES = ('feishu', 'lark')

#: 元数据/内部服务常见主机名（云厂商 metadata 端点）
BLOCKED_HOSTNAMES = frozenset({
    'localhost', 'metadata', 'metadata.google.internal', 'instance-data',
})
BLOCKED_SUFFIXES = ('.localhost', '.local', '.internal', '.home.arpa')


def allow_private_targets() -> bool:
    """内网部署/测试逃生口：仅显式设置 META_WEBHOOK_ALLOW_PRIVATE=1 时放行私网目标。"""
    return str(os.environ.get('META_WEBHOOK_ALLOW_PRIVATE', '')).strip().lower() in (
        '1', 'true', 'yes'
    )


def _is_blocked_ip(ip: ipaddress._BaseAddress) -> bool:
    return (ip.is_private or ip.is_loopback or ip.is_link_local
            or ip.is_multicast or ip.is_reserved or ip.is_unspecified)


def _resolve_ips(host: str):
    """解析域名；失败返回空列表（由投递阶段自然失败，不因临时 DNS 故障拒绝配置）。"""
    try:
        return [item[4][0] for item in socket.getaddrinfo(host, None)]
    except OSError:
        return []


def _check_host(host: str) -> Tuple[bool, str]:
    """校验主机名/IP 字面量（含域名解析结果），返回 (是否拦截, 原因)。"""
    name = (host or '').strip().strip('[]').lower().rstrip('.')
    if not name:
        return True, 'URL 缺少主机名'
    if allow_private_targets():
        return False, ''
    if name in BLOCKED_HOSTNAMES or any(name.endswith(s) for s in BLOCKED_SUFFIXES):
        return True, f'禁止投递到内部地址: {host}'

    candidates = []
    try:
        candidates.append(ipaddress.ip_address(name))
    except ValueError:
        for resolved in _resolve_ips(name):
            try:
                candidates.append(ipaddress.ip_address(resolved))
            except ValueError:
                continue

    for ip in candidates:
        if _is_blocked_ip(ip):
            return True, f'禁止投递到内部地址: {host}'
    return False, ''


def validate_outbound_url(url: str, allow_feishu: bool = False) -> Tuple[bool, str]:
    """校验外部投递地址。

    Args:
        url: 待校验地址
        allow_feishu: 允许 feishu:// / lark:// 飞书 IM 目标

    Returns:
        (ok, error)：ok 为 False 时 error 为面向调用方的错误文案。
    """
    if not isinstance(url, str) or not url.strip():
        return False, 'URL 不能为空'
    text = url.strip()
    scheme = text.split('://', 1)[0].lower() if '://' in text else ''
    if allow_feishu and scheme in FEISHU_SCHEMES:
        return True, ''
    if scheme not in ALLOWED_SCHEMES:
        return False, 'URL 仅支持 http/https 协议'

    try:
        parts = urlsplit(text)
    except ValueError:
        return False, 'URL 格式无效'
    if parts.username or parts.password:
        return False, 'URL 不允许包含用户名或密码'
    blocked, reason = _check_host(parts.hostname or '')
    return (not blocked), reason


def redact_subscription(row):
    """订阅读接口脱敏（FR-8）：移除 webhook_secret，改回 has_secret 布尔。"""
    if not isinstance(row, dict):
        return row
    redacted = dict(row)
    secret = redacted.pop('webhook_secret', '')
    redacted['has_secret'] = bool(secret)
    return redacted
