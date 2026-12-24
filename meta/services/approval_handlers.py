# -*- coding: utf-8 -*-
"""[DTBO-07 M3 2026-12-25] 审批提交 / 撤回处理器兼容导出层。

唯一对象真源 = BO YAML ``approval`` 声明；处理器由
``meta.core.approval_handlers_factory`` 按声明派生（特殊撤回策略用
``approval.withdraw.strategy`` 枚举声明，按策略名分派，不按对象 id 分支）。

本模块不再持有对象字面量字典；``SUBMIT_HANDLERS`` / ``WITHDRAW_HANDLERS`` 经
模块级 ``__getattr__`` 惰性返回派生映射（兼容既有导入路径，入口不变）。
"""

from typing import Any


def __getattr__(name: str) -> Any:
    if name in ('SUBMIT_HANDLERS', 'WITHDRAW_HANDLERS'):
        from meta.core import approval_handlers_factory as factory
        if name == 'SUBMIT_HANDLERS':
            return factory.submit_handlers()
        return factory.withdraw_handlers()
    raise AttributeError('module %r has no attribute %r' % (__name__, name))
