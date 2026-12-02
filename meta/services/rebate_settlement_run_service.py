# -*- coding: utf-8 -*-
"""
返利结算运行动作 handler（W0 声明骨架）
=======================================

对应 `meta/schemas/rebate_settlement_run.yaml` 的 `action_runtime` 声明；
W0 只保证声明可加载、可注册，实际挑单/加锁/生成结算单按执行方案 W3 实现。

处理器约定：`(params, context) -> {'success', 'data', 'message'}`。
"""
from typing import Any, Dict


def _pending(label: str) -> Dict[str, Any]:
    return {
        'success': False,
        'data': None,
        'message': '{0} 尚未实现（W0 元数据骨架）'.format(label),
    }


def check_handler(params: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
    """只读挑单与试算，不写业务表。"""
    return _pending('结算运行检查')


def post_handler(params: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
    """挑单、加锁、生成结算单（created → posted）。"""
    return _pending('结算运行过账')


def retry_handler(params: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
    """重试失败运行（failed → created）。"""
    return _pending('结算运行重试')