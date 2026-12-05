# -*- coding: utf-8 -*-
"""采购发票三单匹配服务（W5）—— 门面。

实现已按职责拆分到 meta/services/vendor_invoice_match/ 子包；
本模块只做 re-export，保持导入路径与对外符号不变。
"""
from meta.services.vendor_invoice_match import *  # noqa: F401,F403
from meta.services.vendor_invoice_match import __all__  # noqa: F401
