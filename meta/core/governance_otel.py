# -*- coding: utf-8 -*-
"""治理可观测桥接（L23 23.18）：span/metric 写入既有 telemetry 设施与可选 OTel SDK。

约束：
  · 属性/指标命名 owner 仍是 ``tools/lib/package_delivery_ops.py``
    （governance_otel_attributes / governance_event_attributes /
    governance_metric_points），本模块不定义第二份属性词表；
  · 追踪后端复用既有 ``telemetry``（内存 ring buffer），不建第二追踪后端；
  · 若运行环境安装了 opentelemetry SDK，则同步导出真实 span/metric，
    未安装时静默走既有桥接；
  · 不接收 payload/密钥/prompt（由 owner 白名单过滤）。
"""
from __future__ import annotations

import json
import logging
import threading
from typing import Any, Dict, List, Mapping, Optional, Tuple

logger = logging.getLogger(__name__)

_LOCK = threading.Lock()
_SERIES: Dict[Tuple[str, str], float] = {}
_LAST_VALUE: Dict[str, float] = {}
_POINT_COUNT = 0


def _event_owner():
    from tools.lib import package_delivery_ops as ops
    return ops


def _telemetry_emit(event: Mapping[str, Any], attributes: Mapping[str, Any],
                    *, trace_id: Optional[str] = None,
                    span_name: Optional[str] = None,
                    status: str = 'ok') -> Optional[str]:
    """把治理事件写成既有 telemetry span（返回 trace_id）。"""
    try:
        from telemetry.tracing import Span, TraceContext
        from telemetry.storage import get_storage
    except Exception:  # noqa: BLE001 - telemetry 不可用时不阻断业务
        return trace_id
    try:
        event_name = str(
            event.get('event') or span_name or 'governance.operation')
        attrs = dict(attributes or {})
        if trace_id:
            attrs.setdefault('governance.trace_id', trace_id)
        current = TraceContext.current()
        if current is not None:
            span = Span.start(span_name or event_name, attributes=attrs)
            span.end(status=status,
                     error=str(event.get('error_code') or '') or None)
            return current.trace_id
        ctx = TraceContext.start(span_name or event_name)
        try:
            span = Span.start(span_name or event_name, attributes=attrs)
            span.end(status=status,
                     error=str(event.get('error_code') or '') or None)
            trace_id = ctx.trace_id
            get_storage().record(ctx)
            return trace_id
        finally:
            TraceContext._local.set(None)
    except Exception:  # noqa: BLE001 - 观测失败不阻断业务
        logger.debug('governance telemetry emit failed', exc_info=True)
        return trace_id


def _real_otel_emit(span_name: str, attributes: Mapping[str, Any],
                    metrics: List[Mapping[str, Any]], status: str) -> None:
    """可选真实 OTel SDK 导出（未安装则静默跳过，不新增依赖）。"""
    try:
        from opentelemetry import metrics as otel_metrics
        from opentelemetry import trace as otel_trace
    except Exception:  # noqa: BLE001 - 未安装 OTel SDK
        return
    try:
        tracer = otel_trace.get_tracer('governance')
        with tracer.start_as_current_span(span_name) as span:
            for key, value in attributes.items():
                if value is not None:
                    span.set_attribute(str(key), value)
            if status == 'error':
                span.set_status(otel_trace.StatusCode.ERROR)
        meter = otel_metrics.get_meter('governance')
        for point in metrics:
            counter = meter.create_counter(str(point.get('name')))
            counter.add(float(point.get('value') or 0),
                        {str(k): str(v) for k, v in (
                            point.get('attributes') or {}).items()})
    except Exception:  # noqa: BLE001 - 导出失败不阻断业务
        logger.debug('real OTel export failed', exc_info=True)


def record_governance_event(
    event: Mapping[str, Any],
    *,
    duration_ms: Any = None,
    status: Optional[str] = None,
    span_name: Optional[str] = None,
) -> Dict[str, Any]:
    """记录一条结构化治理事件（span + metric；返回 trace/属性/指标摘要）。"""
    global _POINT_COUNT
    if not isinstance(event, Mapping):
        return {'ok': False, 'error': 'event must be mapping'}
    payload = dict(event)
    if duration_ms is not None:
        payload.setdefault('duration_ms', duration_ms)
    try:
        ops = _event_owner()
        attributes = ops.governance_event_attributes(payload)
        metric_points = ops.governance_metric_points(payload)
    except Exception:  # noqa: BLE001 - owner 不可用时降级为空属性
        attributes, metric_points = {}, []
    span_status = str(
        status or ('error' if (
            str(payload.get('outcome') or '').lower() in
            ('failed', 'failure', 'error', 'denied', 'rejected')) else 'ok'))
    trace_id = _telemetry_emit(
        payload, attributes, trace_id=payload.get('trace_id'),
        span_name=span_name, status=span_status)
    if trace_id:
        attributes.setdefault('governance.trace_id', trace_id)
    event_name = str(
        payload.get('event') or span_name or 'governance.operation')
    with _LOCK:
        for point in metric_points:
            name = str(point.get('name') or '')
            value = float(point.get('value') or 0)
            labels = json.dumps(
                point.get('attributes') or {}, ensure_ascii=False,
                sort_keys=True)
            _SERIES[(name, labels)] = _SERIES.get((name, labels), 0.0) + value
            _LAST_VALUE[name] = value
            _POINT_COUNT += 1
    _real_otel_emit(event_name, attributes, metric_points, span_status)
    return {
        'ok': True,
        'event': event_name,
        'trace_id': trace_id,
        'attributes': dict(attributes),
        'metrics': [dict(item) for item in metric_points],
    }


def get_metrics_snapshot() -> Dict[str, Any]:
    """返回当前进程治理指标快照（供测试/只读健康摘要）。"""
    with _LOCK:
        counters: Dict[str, float] = {}
        series: List[Dict[str, Any]] = []
        for (name, labels), value in sorted(_SERIES.items()):
            counters[name] = counters.get(name, 0.0) + value
            try:
                parsed_labels = json.loads(labels)
            except Exception:  # noqa: BLE001
                parsed_labels = {}
            series.append({
                'name': name,
                'value': value,
                'labels': parsed_labels,
            })
        return {
            'counters': counters,
            'last_values': dict(_LAST_VALUE),
            'series': series,
            'point_count': _POINT_COUNT,
        }


def reset_metrics() -> None:
    """清空进程内治理指标（测试用）。"""
    global _POINT_COUNT
    with _LOCK:
        _SERIES.clear()
        _LAST_VALUE.clear()
        _POINT_COUNT = 0


def find_traces(**attribute_filters: Any) -> Dict[str, Any]:
    """按治理属性查询既有 telemetry 最近 trace（只读，用于 Agent run 自省）。

    仅匹配 span.attributes 中的 ``governance.*`` 白名单键；返回 trace_id 与
    该 trace 内匹配的 span 摘要，不返回 trace storage 中其它无关元数据。
    """
    try:
        from telemetry.storage import get_storage
    except Exception:  # noqa: BLE001
        return {'available': False, 'traces': [], 'trace_id': None}
    wanted = {
        ('governance.%s' % key if not str(key).startswith('governance.')
         else str(key)): value
        for key, value in attribute_filters.items()
        if value not in (None, '')
    }
    traces = get_storage().get_recent(limit=200)
    matched: List[Dict[str, Any]] = []
    for trace in traces:
        spans = trace.get('spans') or []
        hit_spans = []
        for span in spans:
            attrs = span.get('attributes') or {}
            if all(str(attrs.get(key)) == str(value)
                   for key, value in wanted.items()):
                hit_spans.append({
                    'name': span.get('name'),
                    'status': span.get('status'),
                    'duration_ms': span.get('duration_ms'),
                    'attributes': dict(attrs),
                })
        if hit_spans:
            matched.append({
                'trace_id': trace.get('trace_id'),
                'root_span_name': trace.get('root_span_name'),
                'duration_ms': trace.get('duration_ms'),
                'spans': hit_spans,
            })
    return {
        'available': True,
        'trace_id': matched[0]['trace_id'] if matched else None,
        'traces': matched[:10],
    }


__all__ = [
    'record_governance_event',
    'get_metrics_snapshot',
    'reset_metrics',
    'find_traces',
]
