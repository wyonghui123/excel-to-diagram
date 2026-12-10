# -*- coding: utf-8 -*-
"""执行模式枚举（工单 / 外包单据共用的 L0 常量）。

L3（work_order_service）与 L4（outsourcing_guard_service）都需要该枚举；
放在 core 共享，避免 L3 → L4 跨层依赖（分层守卫要求 L3↔L4 零边）。
"""

EXECUTION_MODES = ('internal', 'supplier', 'mixed')