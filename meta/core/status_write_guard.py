# -*- coding: utf-8 -*-
"""[DTBO §13.20.1 M-E3 2026-12-27] 状态列写入守卫（状态列写入口单轨化）。

规则：对「已声明 transitions 的 BO」表执行 `UPDATE <表> SET ... <state_field> = ...`
时，必须处于 `transition_write_scope()`（`TransitionService.apply` 内）上下文；
否则视为绕过 `apply_state` 直写状态列：

- `status_write.mode: enforce` → 抛 `StatusWriteBypassError`（code=E_STATUS_WRITE_BYPASS）
- `status_write.mode: warn`    → 只记录告警（存量豁免收敛前默认）
- `status_write.mode: off`     → 关闭

豁免：治理配置 `status_write.exemptions`（表级，带 owner/reason/expires_on/
approved_by/decision_ref，过期条目视为无效）。配置唯一真源：
`meta/config/domain_tx_bo_governance.yaml`。

不命中（放行）：非 UPDATE 语句、表未声明 transitions、SET 子句未触及 state_field、
上下文内、豁免表。
"""
from __future__ import annotations

import contextvars
import logging
import re
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional

from meta.core import yaml_compat as yaml

logger = logging.getLogger(__name__)

CODE_STATUS_WRITE_BYPASS = 'E_STATUS_WRITE_BYPASS'

#: 治理配置路径（测试可替换）
_GOVERNANCE_PATH = (Path(__file__).resolve().parents[2]
                    / 'meta' / 'config' / 'domain_tx_bo_governance.yaml')

#: 已观察到的绕过记录（warn 模式/审计用，上限 200 条）
_OBSERVED: list = []
_OBSERVED_LIMIT = 200


class StatusWriteBypassError(RuntimeError):
    """绕过 apply_state 直接写状态列被拒。"""

    def __init__(self, message: str, *, table: str = '', field: str = ''):
        super().__init__(message)
        self.code = CODE_STATUS_WRITE_BYPASS
        self.table = table
        self.field = field


_IN_TRANSITION_WRITE: contextvars.ContextVar = contextvars.ContextVar(
    'dtbo_in_transition_write', default=False)


@contextmanager
def transition_write_scope():
    """标记「当前处于 apply_state / TransitionService.apply 状态写入上下文」。"""
    token = _IN_TRANSITION_WRITE.set(True)
    try:
        yield
    finally:
        _IN_TRANSITION_WRITE.reset(token)


def in_transition_write_scope() -> bool:
    return bool(_IN_TRANSITION_WRITE.get())


#: UPDATE <表> SET <...> [WHERE ...]（SET 子句限长避免跨语句误吞）
_UPDATE_RE = re.compile(
    r'^\s*UPDATE\s+[`"\[]?([A-Za-z_]\w*)[`"\]]?\s+SET\s+([\s\S]{0,600}?)(?:\bWHERE\b|;|$)',
    re.IGNORECASE)

#: 表名 → 状态字段名 缓存
_STATE_FIELDS_CACHE: Optional[Dict[str, str]] = None
#: 配置缓存：{'mtime': ..., 'value': {'mode': str, 'exempt_tables': frozenset}}
_CONFIG_CACHE: Dict[str, Any] = {'mtime': None, 'value': None}


def _load_state_fields() -> Dict[str, str]:
    """从 meta/schemas/*.yaml 构建 表名(小写) → state_field（仅 transitions 非空的对象）。"""
    global _STATE_FIELDS_CACHE
    if _STATE_FIELDS_CACHE is not None:
        return _STATE_FIELDS_CACHE
    result: Dict[str, str] = {}
    schemas_dir = Path(__file__).resolve().parents[1] / 'schemas'
    try:
        paths = sorted(schemas_dir.glob('*.yaml'))
    except OSError:
        paths = []
    for path in paths:
        try:
            raw = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
        except Exception:  # noqa: BLE001 - 单文件坏不阻断守卫
            continue
        if not isinstance(raw, dict) or not raw.get('id'):
            continue
        if not raw.get('transitions'):
            continue
        table = str(raw.get('table_name') or '').strip().lower()
        if not table:
            continue
        document = raw.get('document') or {}
        state_field = str((document.get('state_field') if isinstance(document, dict)
                           else '') or 'status').strip() or 'status'
        result[table] = state_field
    _STATE_FIELDS_CACHE = result
    return result


def _load_config() -> Dict[str, Any]:
    """读取治理配置 status_write 段（按 mtime 缓存；缺失/坏 → off）。"""
    empty = {'mode': 'off', 'exempt_tables': frozenset()}
    try:
        mtime = _GOVERNANCE_PATH.stat().st_mtime
    except OSError:
        return empty
    if _CONFIG_CACHE['mtime'] == mtime and _CONFIG_CACHE['value'] is not None:
        return _CONFIG_CACHE['value']
    value = dict(empty)
    try:
        raw = yaml.safe_load(_GOVERNANCE_PATH.read_text(encoding='utf-8')) or {}
        block = raw.get('status_write') if isinstance(raw, dict) else None
        if isinstance(block, dict):
            mode = str(block.get('mode') or 'off').strip().lower()
            if mode not in ('enforce', 'warn', 'off'):
                mode = 'enforce'
            today = datetime.now().strftime('%Y-%m-%d')
            exempt = set()
            for entry in block.get('exemptions') or []:
                if not isinstance(entry, dict):
                    continue
                table = str(entry.get('table') or '').strip().lower()
                expires = str(entry.get('expires_on') or '').strip()
                if table and expires and expires >= today:
                    exempt.add(table)
            value = {'mode': mode, 'exempt_tables': frozenset(exempt)}
    except Exception:  # noqa: BLE001 - 配置不可读按 off 处理（不阻断业务）
        value = dict(empty)
    _CONFIG_CACHE['mtime'] = mtime
    _CONFIG_CACHE['value'] = value
    return value


def _reset_caches() -> None:
    """测试辅助：清空状态字段/配置缓存。"""
    global _STATE_FIELDS_CACHE
    _STATE_FIELDS_CACHE = None
    _CONFIG_CACHE['mtime'] = None
    _CONFIG_CACHE['value'] = None
    _OBSERVED.clear()


def observe_bypasses() -> list:
    """返回 warn 模式下观察到的绕过记录（测试/巡检用）。"""
    return list(_OBSERVED)


def check_status_write(command: Optional[str]) -> None:
    """执行前校验：对已声明 transitions 的 BO 状态列直写做拦截（见模块 docstring）。"""
    if not command or not isinstance(command, str):
        return
    if _IN_TRANSITION_WRITE.get():
        return
    stripped = command.lstrip()
    if len(stripped) < 6 or stripped[:6].upper() != 'UPDATE':
        return
    cfg = _load_config()
    mode = cfg['mode']
    if mode == 'off':
        return
    matched = _UPDATE_RE.match(command)
    if not matched:
        return
    table = matched.group(1).lower()
    state_field = _load_state_fields().get(table)
    if not state_field:
        return
    set_clause = matched.group(2)
    if not re.search(r'(?<![\w])[`"\[]?%s[`"\]]?\s*=' % re.escape(state_field),
                     set_clause, re.IGNORECASE):
        return
    if table in cfg['exempt_tables']:
        return
    message = (
        '绕过 apply_state 直接写状态列被拒：UPDATE %s SET ... %s（须经 apply_state / '
        'TransitionService.apply；如需保留请在 meta/config/domain_tx_bo_governance.yaml '
        'status_write.exemptions 登记，带 owner/reason/expires_on）' % (table, state_field))
    if mode == 'warn':
        if len(_OBSERVED) < _OBSERVED_LIMIT:
            _OBSERVED.append({'table': table, 'field': state_field,
                              'sql': stripped[:200]})
        logger.warning('[status-write-guard] %s', message)
        return
    raise StatusWriteBypassError(message, table=table, field=state_field)
