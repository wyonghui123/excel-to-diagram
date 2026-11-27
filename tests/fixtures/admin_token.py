# -*- coding: utf-8 -*-
"""
公共测试 fixtures (v3.9)
============================

提供测试常用的工具函数:
- get_admin_token(): 登录获取 admin cookie
- call_action(): 调 BO Action 通用方法
- reset_db(): 重置测试数据
"""
import http.client
import json
import os
import sqlite3
from typing import Any, Dict, Optional, Tuple

BASE_HOST = os.environ.get('TEST_HOST', 'localhost')
# DB 路径: tests/fixtures 在子目录, 需向上 2 级
_HERE = os.path.dirname(os.path.abspath(__file__))
_PROJECT_ROOT = os.path.dirname(os.path.dirname(_HERE))


def _ports_json_backend() -> str:
    """读 scripts/ports.json 的 backend（端口唯一真源），失败才退回 3010。"""
    try:
        import json
        p = os.path.join(_PROJECT_ROOT, 'scripts', 'ports.json')
        with open(p, 'r', encoding='utf-8') as f:
            return str(json.load(f)['backend'])
    except Exception:
        return '3010'


# 端口优先级: TEST_PORT → AGENT_PORT (agent_bootstrap 设置) → scripts/ports.json(backend)
BASE_PORT = int(os.environ.get('TEST_PORT')
                or os.environ.get('AGENT_PORT')
                or _ports_json_backend())
DB_PATH = os.path.join(_PROJECT_ROOT, 'meta', 'architecture.db')


def get_admin_cookie() -> str:
    """获取 admin 登录 cookie

    优先走 dev-login (无需密码, 不受 live 库密码/history 变化影响);
    失败再回退到账号密码登录。
    """
    cookie = _dev_login_cookie()
    if cookie:
        return cookie

    # 回退: 账号密码登录
    # 先解锁 admin (避免 6+ 失败被锁)
    _unlock_admin_if_needed()

    conn = http.client.HTTPConnection(BASE_HOST, BASE_PORT, timeout=10)
    body = json.dumps({'username': 'admin', 'password': 'admin123'})
    conn.request('POST', '/api/v2/action/user.authenticate', body=body,
                 headers={'Content-Type': 'application/json',
                           'Content-Length': str(len(body))})
    r = conn.getresponse()
    data = r.read().decode()
    r.read()  # consume
    set_cookie = r.getheader('Set-Cookie')
    conn.close()
    if not set_cookie:
        raise RuntimeError(f'Login failed: {data}')
    return set_cookie.split(';')[0]  # auth_token=xxx


def _dev_login_cookie() -> Optional[str]:
    """GET /api/v1/auth/dev-login 拿 cookie; 不可用时返回 None"""
    try:
        conn = http.client.HTTPConnection(BASE_HOST, BASE_PORT, timeout=10)
        conn.request('GET', '/api/v1/auth/dev-login?username=admin',
                     headers={'Content-Type': 'application/json'})
        r = conn.getresponse()
        r.read()
        set_cookies = r.headers.get_all('Set-Cookie') or []
        conn.close()
        if r.status != 200:
            return None
        for sc in set_cookies:
            if sc.startswith('auth_token='):
                return sc.split(';')[0]
        return None
    except Exception:
        return None


def _unlock_admin_if_needed():
    """若 admin 被锁, 自动解锁"""
    conn = sqlite3.connect(DB_PATH, timeout=5)
    try:
        status = conn.execute("SELECT status FROM users WHERE username = 'admin'").fetchone()
        if status and status[0] != 'active':
            conn.execute("UPDATE users SET status = 'active' WHERE username = 'admin'")
            conn.commit()
    finally:
        conn.close()


def call_action(action_id: str, body: Optional[Dict] = None, cookie: Optional[str] = None,
                  method: str = 'POST') -> Tuple[int, Dict]:
    """通用 Action 调用"""
    if cookie is None:
        cookie = get_admin_cookie()
    conn = http.client.HTTPConnection(BASE_HOST, BASE_PORT, timeout=15)
    body_bytes = json.dumps(body or {}).encode('utf-8')
    headers = {
        'Content-Type': 'application/json',
        'Content-Length': str(len(body_bytes)),
        'Cookie': cookie,
    }
    conn.request(method, f'/api/v2/action/{action_id}', body=body_bytes, headers=headers)
    r = conn.getresponse()
    data = json.loads(r.read().decode())
    conn.close()
    return r.status, data


def check_db_integrity() -> str:
    """检查 DB 完整性"""
    conn = sqlite3.connect(DB_PATH, timeout=5)
    try:
        result = conn.execute('PRAGMA integrity_check').fetchone()[0]
        return result
    finally:
        conn.close()


def reset_subflow_metrics():
    """清空 subflow metrics"""
    try:
        from meta.services.subflow_metrics import SubflowMetrics
        SubflowMetrics.reset()
    except Exception:
        pass
