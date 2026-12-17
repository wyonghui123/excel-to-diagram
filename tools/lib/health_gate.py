#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""[2026-12-17 A2] 部署后健康门控单点模块（spec-ops §3.6）。

- 常量唯一出处: HEALTH_GATE_MAX_ATTEMPTS / HEALTH_GATE_INTERVAL_S
- 探针清单来源: 拓扑 `health_check.checks`（经 DeployTarget.health_checks()）
- 覆盖优先级: 环境变量 > 拓扑 `health_check.gate` > 模块常量
- 判定语义: 连续 max_attempts 次中任一次所有探针都通过 => passed；否则失败。
  "部署命令返回 0" 不等于成功。
"""
from __future__ import annotations

import os
import time
import urllib.error
import urllib.request
from typing import Any, Callable, Dict, List, Optional

HEALTH_GATE_MAX_ATTEMPTS = 5
HEALTH_GATE_INTERVAL_S = 10


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """不跟随重定向，直接回传 3xx 状态码（便于按 expected_status 判定）。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        return None


def _as_int(value: Any, default: int) -> int:
    try:
        n = int(value)
        return n if n > 0 else default
    except (TypeError, ValueError):
        return default


def _as_float(value: Any, default: float) -> float:
    try:
        n = float(value)
        return n if n >= 0 else default
    except (TypeError, ValueError):
        return default


def resolve_gate_config(
    target: Optional[Any] = None,
    env: Optional[Dict[str, str]] = None,
) -> Dict[str, float]:
    """解析门控参数（env > 拓扑 health_check.gate > 模块常量）。"""
    env = os.environ if env is None else env
    gate = getattr(target, "health_gate", None) or {}
    max_attempts = _as_int(gate.get("max_attempts"), HEALTH_GATE_MAX_ATTEMPTS)
    interval_s = _as_float(gate.get("interval_s"), float(HEALTH_GATE_INTERVAL_S))
    if str(env.get("HEALTH_GATE_MAX_ATTEMPTS", "")).strip():
        max_attempts = _as_int(env.get("HEALTH_GATE_MAX_ATTEMPTS"), max_attempts)
    if str(env.get("HEALTH_GATE_INTERVAL_S", "")).strip():
        interval_s = _as_float(env.get("HEALTH_GATE_INTERVAL_S"), interval_s)
    return {"max_attempts": max_attempts, "interval_s": interval_s}


def default_probe(check: Dict[str, Any]) -> Dict[str, Any]:
    """默认探针: 直接 HTTP GET，不跟随重定向。"""
    name = check.get("name")
    url = str(check.get("url") or "")
    expected = [int(x) for x in (check.get("expected_status") or [200])]
    timeout_s = float(check.get("timeout_s") or 5)
    if not url:
        return {"name": name, "url": url, "status": None, "ok": False,
                "error": "missing url"}
    opener = urllib.request.build_opener(_NoRedirect())
    req = urllib.request.Request(url, method="GET")
    try:
        with opener.open(req, timeout=timeout_s) as resp:
            status = int(resp.status)
    except urllib.error.HTTPError as e:
        status = int(e.code)
    except Exception as e:  # 连接失败/超时等
        return {"name": name, "url": url, "status": None, "ok": False,
                "error": str(e)[:200]}
    return {"name": name, "url": url, "status": status, "ok": status in expected}


def run_health_gate(
    target: Any,
    *,
    probe_fn: Optional[Callable[[Dict[str, Any]], Dict[str, Any]]] = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    max_attempts: Optional[int] = None,
    interval_s: Optional[float] = None,
    log_fn: Callable[[str], None] = print,
    env: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """执行健康门控。

    返回: {"passed": bool, "attempts": int, "checks": [探针结果...],
           "max_attempts": int, "interval_s": float, "error": str?}
    """
    checks: List[Dict[str, Any]] = list(target.health_checks())
    cfg = resolve_gate_config(target, env=env)
    n = int(max_attempts) if max_attempts else int(cfg["max_attempts"])
    itv = float(interval_s) if interval_s is not None else float(cfg["interval_s"])
    if not checks:
        return {
            "passed": False,
            "attempts": 0,
            "checks": [],
            "max_attempts": n,
            "interval_s": itv,
            "error": "no health_check.checks declared in topology",
        }
    probe = probe_fn or default_probe
    last: List[Dict[str, Any]] = []
    for attempt in range(1, n + 1):
        results: List[Dict[str, Any]] = []
        for c in checks:
            try:
                r = probe(c)
            except Exception as e:
                r = {"status": None, "ok": False, "error": str(e)[:200]}
            if not isinstance(r, dict):
                r = {"status": None, "ok": False, "error": "invalid probe result"}
            norm = {
                "name": r.get("name", c.get("name")),
                "url": r.get("url", c.get("url")),
                "status": r.get("status"),
                "ok": bool(r.get("ok")),
            }
            if r.get("error"):
                norm["error"] = r["error"]
            results.append(norm)
        last = results
        if all(r["ok"] for r in results):
            return {
                "passed": True,
                "attempts": attempt,
                "checks": results,
                "max_attempts": n,
                "interval_s": itv,
            }
        summary = ", ".join(
            f"{r['name']}={r['status']}" + ("(ok)" if r["ok"] else "(FAIL)")
            for r in results
        )
        log_fn(f"[health-gate] attempt {attempt}/{n} failed: {summary}")
        if attempt < n and itv > 0:
            sleep_fn(itv)
    return {
        "passed": False,
        "attempts": n,
        "checks": last,
        "max_attempts": n,
        "interval_s": itv,
    }
