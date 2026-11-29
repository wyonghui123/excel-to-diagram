# -*- coding: utf-8 -*-
"""规则判定轨迹写入（fail-open）。

唯一真源:
  - 表结构 = ``meta/schemas/rule_trace.yaml`` → ``generated_schema.sql``（表 ``rule_traces``）；
  - 规则键 = ``meta/core/rule_keys.py`` 生成；
  - 违规码 = ``meta/core/asset_rule_codes.py`` 常量；
  - 参数码 = ``meta/core/asset_rule_params.py`` 常量。

不变量:
  - **fail-open**：任何异常（缺表 / 缺列 / 连接不可用）只记 debug 日志，绝不向上抛，
    也绝不影响被测业务事务；
  - 无 ``trace_id`` 或 ``rule_key`` 时直接跳过，避免写入无追溯价值的行；
  - 写入体量由环境变量 ``RULE_TRACE_MODE`` 控制：``full``（默认，全量）/
    ``block_only``（只落 block 判定）/ ``off``（全关）。
"""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime
from typing import Any, Mapping, Optional

from meta.core.asset_rule_codes import RULES

logger = logging.getLogger(__name__)

TABLE = 'rule_traces'

#: 判定结果（与 rule_trace.yaml 的 decision 枚举一致）
DECISIONS = ('allow', 'block', 'override', 'skip')

#: ``RULES.severity`` → ``rule_traces.decision`` 的唯一映射（值域不同，必须经此转换）
SEVERITY_DECISIONS = {'block': 'block', 'warn': 'override', 'info': 'allow'}


def decision_for(severity: Any) -> str:
    """severity → decision；未知 severity 直接抛错（配置错误不得静默降级）。"""
    try:
        return SEVERITY_DECISIONS[severity]
    except KeyError:
        raise ValueError('未知 severity: %r' % (severity,))

#: trace 写入模式（环境变量 RULE_TRACE_MODE）
TRACE_MODES = ('full', 'block_only', 'off')


def _mode() -> str:
    """读取写入模式；非法值回退 full。

    每次读环境变量：模块级缓存会让 monkeypatch / 动态切换失效，trace 调用频率低，
    开销可忽略。
    """
    value = (os.getenv('RULE_TRACE_MODE') or 'full').strip().lower()
    return value if value in TRACE_MODES else 'full'


def _text(value: Any, limit: int) -> Optional[str]:
    if value is None:
        return None
    text = str(value)
    return text[:limit]


def _int_or_none(value: Any) -> Optional[int]:
    if value is None or value == '':
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def trace_rule(data_source: Any, *, trace_id: Any, rule_key: Any,
               object_type: Any = 'work_order', object_id: Any = None,
               decision: str = 'skip', violation_code: Any = None,
               parameter_code: Any = None, parameter_value: Any = None,
               inputs: Optional[Mapping[str, Any]] = None,
               message: Any = '', actor: Any = None) -> Optional[Any]:
    """写一条规则判定轨迹；失败静默返回 None。

    返回插入行 ID（数据源不支持时可能为 None），仅供测试断言使用。
    """
    mode = _mode()
    if mode == 'off' or (mode == 'block_only' and decision != 'block'):
        return None
    try:
        if data_source is None or not trace_id or not rule_key:
            return None
        payload = {
            'trace_id': _text(trace_id, 64),
            'rule_key': _text(rule_key, 120),
            'violation_code': _text(violation_code, 60),
            'object_type': _text(object_type, 60) or '',
            'object_id': _int_or_none(object_id),
            'decision': decision if decision in DECISIONS else 'skip',
            'parameter_code': _text(parameter_code, 80),
            'parameter_value': _text(parameter_value, 200),
            'inputs_json': (json.dumps(dict(inputs), ensure_ascii=False,
                                       default=str)
                            if inputs is not None else None),
            'message': _text(message, 500),
            'actor': _text(actor, 64),
            'created_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
        }
        return data_source.insert(TABLE, payload)
    except Exception as error:  # noqa: BLE001 - fail-open，轨迹不得影响业务
        logger.debug('[rule_trace] 写入失败（忽略）: %s', error)
        return None


def trace_code(data_source: Any, *, code: Any, trace_id: Any,
               object_type: Any = 'work_order', object_id: Any = None,
               violation_code: Any = None, parameter_code: Any = None,
               parameter_value: Any = None,
               inputs: Optional[Mapping[str, Any]] = None,
               message: Any = '', actor: Any = None,
               blocked: bool = False) -> Optional[Any]:
    """按规则码写轨迹的唯一入口：rule_key / severity 均取自 ``RULES``。

    未登记的规则码直接 KeyError（先登记再使用）；``decision`` 由 severity 经
    ``decision_for`` 推导，服务层不得再手写 decision 字面量。

    ``blocked=True`` 用于「已被拦截」的判定：容差类规则按运行时模式
    （warn / block）切换，`severity` 无法静态表达本次实际决策，由调用方声明。
    """
    meta = RULES[code]
    decision = 'block' if blocked else decision_for(meta.get('severity'))
    return trace_rule(
        data_source, trace_id=trace_id, rule_key=meta['rule_key'],
        object_type=object_type, object_id=object_id,
        decision=decision,
        violation_code=code if violation_code is None else violation_code,
        parameter_code=parameter_code, parameter_value=parameter_value,
        inputs=inputs, message=meta.get('message', '') if message == '' else message,
        actor=actor)


def trace_blocked(data_source: Any, *, code: Any, trace_id: Any,
                  object_type: Any = 'work_order', object_id: Any = None,
                  parameter_code: Any = None, parameter_value: Any = None,
                  inputs: Optional[Mapping[str, Any]] = None,
                  message: Any = '') -> Optional[Any]:
    """block 判定的事务外补写入口（服务层统一调用，禁止各写同一模板）。

    与 ``trace_code(..., blocked=True)`` 的差别只在**入口约定**：
      - 未登记规则码静默跳过，服务层不必先查 ``RULES``；
      - fail-open 由 ``trace_rule`` 兜底，本函数不再包一层 try/except。

    ``object_type`` / ``object_id`` / ``inputs`` 的取值口径仍由调用方负责：
    各域错误对象结构不同（``trace_payload`` vs ``details``），强行统一会把
    差异藏进默认值。
    """
    if code not in RULES:
        return None
    return trace_code(
        data_source, code=code, trace_id=trace_id, object_type=object_type,
        object_id=object_id, parameter_code=parameter_code,
        parameter_value=parameter_value, inputs=inputs, message=message,
        blocked=True)


def trace_error(data_source: Any, *, error: Any, trace_id: Any,
                object_type: Any, object_id: Any = None,
                object_id_key: Any = None) -> Optional[Any]:
    """按业务错误对象补写 block 轨迹（运输域统一入口）。

    ``error`` 需具备 ``code`` / ``details``；``details`` 中的
    ``parameter_code`` / ``parameter_value`` 会被摘出，其余作为 ``inputs``。
    ``object_id`` 为空且给了 ``object_id_key`` 时，从 ``details[object_id_key]`` 取。
    """
    details = dict(getattr(error, 'details', None) or {})
    parameter_code = details.pop('parameter_code', None)
    parameter_value = details.pop('parameter_value', None)
    if object_id is None and object_id_key is not None:
        object_id = details.get(object_id_key)
    return trace_blocked(
        data_source, code=getattr(error, 'code', None), trace_id=trace_id,
        object_type=object_type, object_id=object_id,
        parameter_code=parameter_code, parameter_value=parameter_value,
        inputs=details or None)
