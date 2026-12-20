#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""[2026-12-17 A2] 发布门禁单点模块（spec-ops §3.4 / §3.5 / §3.7 / O2 / O4）。

职责:
  - 审批门禁 fail-closed: 缺少审批/密钥环境变量时抛 ReleaseGateError(exit_code=2)，
    调用方统一 `sys.exit(e.exit_code)`，禁止 WARN 后继续。
  - 12-Factor 密钥: 只从环境变量读取，仓库内不保存真实值。
  - 统一发布记录: append-only JSON Lines，写入 `<paths.state_root>/release_history.jsonl`。

本模块不读取拓扑文件，也不依赖 staging_round，仅提供纯函数 + 远端追加辅助。
"""
from __future__ import annotations

import base64
import json
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional

# 统一发布记录字段（spec §3.5 schema, A4 补齐 id/previous_version/db_* 等）
RECORD_FIELDS = (
    "id",
    "schema_version",
    "env",
    "action",
    "version",
    "previous_version",
    "commit",
    "artifact_sha256",
    "operator",
    "approval",
    "db_backend",
    "db_forward_only",
    "migration_phase",
    "health",
    "result",
    "started_at",
    "finished_at",
    "notes",
)

# 发布记录中常见的 result 取值（仅作文档/提醒，不做强校验）
RESULT_DEPLOYED = "DEPLOYED"
RESULT_FAILED = "FAILED"
RESULT_ROLLED_BACK = "ROLLED_BACK"
RESULT_PENDING_VERIFY = "PENDING_VERIFY"
RESULT_SUCCESS = "success"
SUCCESS_RESULTS = (RESULT_DEPLOYED, RESULT_SUCCESS)

APPROVAL_ENV_VARS = {
    "prod-deploy": "APPROVED_DEPLOY",
    "prod-rollback": "APPROVED_ROLLBACK",
    "migrate": "APPROVED_MIGRATION",
    # [2026-12-19 AI-L9] 分层包/配置/种子动作审批门禁（spec §11.3，fail-closed）
    "package-install": "APPROVED_PACKAGE_INSTALL",
    "package-upgrade": "APPROVED_PACKAGE_UPGRADE",
    "config-apply": "APPROVED_CONFIG_APPLY",
    "config-revert": "APPROVED_CONFIG_REVERT",
    "seed-apply": "APPROVED_SEED_APPLY",
}

_EXIT_CODE = 2


class ReleaseGateError(RuntimeError):
    """门禁失败（fail-closed）。调用方必须按 exit_code 非零退出。"""

    exit_code = _EXIT_CODE

    def __init__(
        self,
        message: str,
        *,
        action: Optional[str] = None,
        env_var: Optional[str] = None,
        missing: Optional[Iterable[str]] = None,
    ) -> None:
        super().__init__(message)
        self.action = action
        self.env_var = env_var
        self.missing = list(missing or [])


def require_approval(
    action: str,
    env_var: str,
    env: Optional[Dict[str, str]] = None,
) -> bool:
    """审批门禁：必须显式设置 `<env_var>=1`，否则抛 ReleaseGateError。

    `--confirm` 只表达"已评审、非 dry-run"，不替代本函数。
    """
    env = os.environ if env is None else env
    value = str(env.get(env_var, "")).strip()
    if value != "1":
        raise ReleaseGateError(
            f"[{action}] 缺少审批环境变量 {env_var}=1（fail-closed，禁止 WARN 后继续）。"
            f" 审批方式: 经评审确认后设置 {env_var}=1 再重跑 "
            f"(PowerShell: $env:{env_var}='1'; bash: {env_var}=1 ...)。"
            f"--confirm 不替代审批变量。",
            action=action,
            env_var=env_var,
        )
    return True


def env_approval_granted(
    action: str,
    env: Optional[Dict[str, str]] = None,
) -> bool:
    """纯检查动作对应的审批环境变量是否为 `1`（不抛异常、fail-closed）。

    仅用于收敛层判断 break-glass / 旧 env 审批是否已授予；
    不替代 `require_approval` 的 fail-closed 语义，未知 action 返回 False。
    """
    env_var = APPROVAL_ENV_VARS.get(action)
    if not env_var:
        return False
    env = os.environ if env is None else env
    return str(env.get(env_var, "")).strip() == "1"


def require_secrets(
    names: Iterable[str],
    action: str = "",
    env: Optional[Dict[str, str]] = None,
    hint: str = "",
) -> Dict[str, str]:
    """密钥/凭据 preflight：任一环境变量缺失或为空即抛 ReleaseGateError。

    返回 name -> value 字典（仅供调用方使用，不得打印/落盘）。
    """
    env = os.environ if env is None else env
    names = list(names)
    missing = [n for n in names if not str(env.get(n, "")).strip()]
    if missing:
        prefix = f"[{action}] " if action else ""
        suffix = f" {hint}" if hint else ""
        raise ReleaseGateError(
            f"{prefix}缺少必需的环境变量: {', '.join(missing)}。"
            f" 请通过部署主机受控 env 文件或运行时环境注入（12-Factor，仓库禁止明文）。{suffix}",
            action=action or None,
            missing=missing,
        )
    return {n: str(env.get(n)) for n in names}


def operator(env: Optional[Dict[str, str]] = None) -> str:
    """发布操作人标识（用于审计记录）。"""
    env = os.environ if env is None else env
    for key in ("RELEASE_OPERATOR", "USER", "USERNAME", "LOGNAME"):
        value = str(env.get(key, "")).strip()
        if value:
            return value
    return "unknown"


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def approval_record(
    *,
    deploy: bool = False,
    rollback: bool = False,
    migration: Optional[bool] = None,
) -> Dict[str, Any]:
    """生成统一的 approval 字段（spec §3.5 schema）。"""
    return {"deploy": bool(deploy), "rollback": bool(rollback), "migration": migration}


def new_record(
    env_name: str,
    action: str,
    *,
    version: Optional[str] = None,
    previous_version: Optional[str] = None,
    commit: Optional[str] = None,
    artifact_sha256: Optional[str] = None,
    operator_name: Optional[str] = None,
    approval: Optional[Dict[str, Any]] = None,
    db_backend: Optional[str] = None,
    db_forward_only: bool = False,
    migration_phase: Optional[str] = None,
    health: Optional[Dict[str, Any]] = None,
    result: str = RESULT_PENDING_VERIFY,
    started_at: Optional[str] = None,
    finished_at: Optional[str] = None,
    notes: str = "",
    record_id: Optional[str] = None,
    extra: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """构造一条统一发布记录（APPEND-ONLY，字段顺序固定）。"""
    rec: Dict[str, Any] = {
        "id": record_id or str(uuid.uuid4()),
        "schema_version": 1,
        "env": env_name,
        "action": action,
        "version": version,
        "previous_version": previous_version,
        "commit": commit,
        "artifact_sha256": artifact_sha256,
        "operator": operator_name if operator_name is not None else operator(),
        "approval": approval if approval is not None else approval_record(),
        "db_backend": db_backend,
        "db_forward_only": bool(db_forward_only),
        "migration_phase": migration_phase or "none",
        "health": health,
        "result": result,
        "started_at": started_at or utc_now(),
        "finished_at": finished_at,
        "notes": notes or "",
    }
    if extra:
        for k, v in extra.items():
            if k not in rec:
                rec[k] = v
    return rec


def parse_release_records(text: str) -> List[Dict[str, Any]]:
    """解析 JSON Lines 发布记录（容错跳过空行/损坏行）。"""
    out: List[Dict[str, Any]] = []
    for line in (text or "").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except (ValueError, TypeError):
            continue
        if isinstance(obj, dict):
            out.append(obj)
    return out


def latest_success_record(
    records: Iterable[Dict[str, Any]],
    *,
    env_name: Optional[str] = None,
    actions: Iterable[str] = ("prod-deploy", "deploy"),
) -> Optional[Dict[str, Any]]:
    """返回最近一条 result=success（含 DEPLOYED）的部署记录；无则 None。"""
    action_set = set(actions)
    for rec in reversed(list(records)):
        if env_name is not None and rec.get("env") != env_name:
            continue
        if rec.get("action") not in action_set:
            continue
        if str(rec.get("result", "")) in SUCCESS_RESULTS:
            return rec
    return None


def append_release_record(record: Dict[str, Any], path: str | Path) -> Dict[str, Any]:
    """本地 append-only 写一条 JSON Line（目录不存在则创建）。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(record, ensure_ascii=False, sort_keys=False)
    with target.open("a", encoding="utf-8") as f:
        f.write(line + "\n")
    return record


def remote_append_release_record(
    record: Dict[str, Any],
    remote_path: str,
    exec_fn: Callable[..., Dict[str, Any]],
    timeout: int = 20,
) -> Dict[str, Any]:
    """在远端 append-only 追加一条 JSON Line（经网关 remote_exec）。

    remote_path 来自拓扑 `<paths.state_root>/release_history.jsonl`。
    使用 base64 传输，避免 shell/gateway 引号与中文转义问题。
    """
    line = json.dumps(record, ensure_ascii=False) + "\n"
    b64 = base64.b64encode(line.encode("utf-8")).decode("ascii")
    remote_dir = remote_path.rsplit("/", 1)[0] if "/" in remote_path else "."
    py = (
        "import base64;"
        f"open({remote_path!r},'ab').write(base64.b64decode('{b64}'))"
    )
    cmd = f'mkdir -p {remote_dir}; python3 -c "{py}"'
    return exec_fn(cmd, timeout=timeout)


def load_release_records(path: str | Path) -> List[Dict[str, Any]]:
    """读取本地发布记录（容错跳过损坏行），用于测试/审计展示。"""
    target = Path(path)
    if not target.exists():
        return []
    out: List[Dict[str, Any]] = []
    for line in target.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except Exception:
            continue
        if isinstance(obj, dict):
            out.append(obj)
    return out
