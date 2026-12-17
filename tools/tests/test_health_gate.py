# -*- coding: utf-8 -*-
"""[2026-12-17 A10] 健康门控长期守卫（spec-ops §3.6 / A2）。

覆盖：常量单点/优先级/失败关闭 + 真实 mock HTTP server 四场景
（先坏后好、持续坏、超时、非期望状态码）。
"""
from __future__ import annotations

import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from lib.health_gate import (
    HEALTH_GATE_INTERVAL_S,
    HEALTH_GATE_MAX_ATTEMPTS,
    default_probe,
    resolve_gate_config,
    run_health_gate,
)

pytestmark = pytest.mark.unit


class _FakeTarget:
    def __init__(self, checks=None, gate=None):
        self._checks = checks if checks is not None else [
            {'name': 'backend', 'url': 'http://h:1/health', 'expected_status': [200], 'timeout_s': 1},
        ]
        self.health_gate = gate or {}

    def health_checks(self):
        return list(self._checks)


def test_health_gate_constants_single_source():
    assert HEALTH_GATE_MAX_ATTEMPTS == 5
    assert HEALTH_GATE_INTERVAL_S == 10


def test_resolve_gate_config_precedence():
    t = _FakeTarget(gate={'max_attempts': 3, 'interval_s': 2})
    assert resolve_gate_config(t, env={}) == {'max_attempts': 3, 'interval_s': 2.0}
    out = resolve_gate_config(t, env={'HEALTH_GATE_MAX_ATTEMPTS': '7',
                                      'HEALTH_GATE_INTERVAL_S': '0.5'})
    assert out == {'max_attempts': 7, 'interval_s': 0.5}
    assert resolve_gate_config(_FakeTarget(), env={}) == {
        'max_attempts': HEALTH_GATE_MAX_ATTEMPTS, 'interval_s': float(HEALTH_GATE_INTERVAL_S)}


def test_health_gate_passes_on_first_attempt():
    sleeps = []
    res = run_health_gate(
        _FakeTarget(),
        probe_fn=lambda c: {'name': c['name'], 'status': 200, 'ok': True},
        sleep_fn=sleeps.append, log_fn=lambda m: None, env={})
    assert res['passed'] is True
    assert res['attempts'] == 1
    assert sleeps == []


def test_health_gate_retries_then_succeeds():
    calls = {'n': 0}
    sleeps = []

    def probe(c):
        calls['n'] += 1
        ok = calls['n'] >= 3
        return {'name': c['name'], 'status': 200 if ok else 503, 'ok': ok}

    res = run_health_gate(
        _FakeTarget(), probe_fn=probe, sleep_fn=sleeps.append,
        log_fn=lambda m: None, max_attempts=5, interval_s=2, env={})
    assert res['passed'] is True
    assert res['attempts'] == 3
    assert sleeps == [2, 2]


def test_health_gate_fails_after_max_attempts():
    logs = []
    sleeps = []
    res = run_health_gate(
        _FakeTarget(),
        probe_fn=lambda c: {'name': c['name'], 'status': 500, 'ok': False},
        sleep_fn=sleeps.append, log_fn=logs.append, max_attempts=4, interval_s=1, env={})
    assert res['passed'] is False
    assert res['attempts'] == 4
    assert len(sleeps) == 3
    assert len(logs) == 4
    assert res['checks'][0]['status'] == 500


def test_health_gate_no_checks_fails_closed():
    res = run_health_gate(_FakeTarget(checks=[]), probe_fn=lambda c: {'ok': True},
                          sleep_fn=lambda s: None, log_fn=lambda m: None, env={})
    assert res['passed'] is False
    assert 'no health_check.checks' in res['error']


def test_health_gate_probe_exception_is_failure():
    def boom(c):
        raise RuntimeError('network down')

    res = run_health_gate(_FakeTarget(), probe_fn=boom, sleep_fn=lambda s: None,
                          log_fn=lambda m: None, max_attempts=2, interval_s=1, env={})
    assert res['passed'] is False
    assert res['checks'][0]['ok'] is False
    assert 'network down' in res['checks'][0]['error']


# ---------------------------- 真实 mock HTTP server 场景 ----------------------------
def _start_server(responder):
    """启动本地 mock HTTP server；responder() 返回 (status, delay_s) 或 None 表示慢响应。"""
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            item = responder()
            if item is None:
                time.sleep(0.5)
                item = (200, 0)
            status, delay = item
            if delay:
                time.sleep(delay)
            try:
                self.send_response(status)
                if status == 302:
                    self.send_header('Location', '/ok')
                self.end_headers()
                self.wfile.write(b'ok')
            except Exception:
                pass

        def log_message(self, fmt, *args):  # noqa: D401
            return

    srv = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    srv.daemon_threads = True
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    return srv, f'http://127.0.0.1:{srv.server_address[1]}/health'


def _target_for(url, timeout_s=1.0, expected=None):
    return _FakeTarget(checks=[{
        'name': 'backend', 'url': url,
        'expected_status': expected or [200], 'timeout_s': timeout_s,
    }])


def test_http_gate_recovers_after_initial_failures():
    state = {'n': 0}

    def responder():
        state['n'] += 1
        return (503, 0) if state['n'] <= 2 else (200, 0)

    srv, url = _start_server(responder)
    try:
        res = run_health_gate(
            _target_for(url), probe_fn=default_probe, sleep_fn=lambda s: None,
            log_fn=lambda m: None, max_attempts=4, interval_s=0, env={})
        assert res['passed'] is True
        assert res['attempts'] == 3
        assert res['checks'][0]['status'] == 200
    finally:
        srv.shutdown()
        srv.server_close()


def test_http_gate_persistent_failure():
    srv, url = _start_server(lambda: (503, 0))
    try:
        res = run_health_gate(
            _target_for(url), probe_fn=default_probe, sleep_fn=lambda s: None,
            log_fn=lambda m: None, max_attempts=3, interval_s=0, env={})
        assert res['passed'] is False
        assert res['attempts'] == 3
        assert res['checks'][0]['status'] == 503
        assert res['checks'][0]['ok'] is False
    finally:
        srv.shutdown()
        srv.server_close()


def test_http_gate_timeout_is_failure():
    srv, url = _start_server(lambda: None)  # 0.5s 慢响应 > 0.15s 超时
    try:
        res = run_health_gate(
            _target_for(url, timeout_s=0.15), probe_fn=default_probe,
            sleep_fn=lambda s: None, log_fn=lambda m: None,
            max_attempts=2, interval_s=0, env={})
        assert res['passed'] is False
        assert res['attempts'] == 2
        assert res['checks'][0]['status'] is None
        assert res['checks'][0]['ok'] is False
        assert res['checks'][0].get('error')
    finally:
        srv.shutdown()
        srv.server_close()


def test_http_gate_unexpected_status_not_redirected():
    srv, url = _start_server(lambda: (302, 0))
    try:
        res = run_health_gate(
            _target_for(url, expected=[200]), probe_fn=default_probe,
            sleep_fn=lambda s: None, log_fn=lambda m: None,
            max_attempts=2, interval_s=0, env={})
        assert res['passed'] is False
        assert res['checks'][0]['status'] == 302
        assert res['checks'][0]['ok'] is False
    finally:
        srv.shutdown()
        srv.server_close()
