# -*- coding: utf-8 -*-
"""客户信用管理（P0）：实时敞口派生 · 检查快照 · 特批闭环。

依据: docs/specs/spec-customer-credit-realtime-exposure-2026-12-18.md
模块划分:
  · common.py          领域错误 / Decimal 四舍五入 / 表探测 / 时间工具
  · settings.py        控制参数读取与校验（credit.enforcement_mode 等）
  · fingerprint.py     compute_source_fingerprint v1 唯一指纹函数 + 单据加载
  · profile_service.py 信用档案作用域派生 / 校验 / 解析 / 删除保护
  · exposure_service.py 单一 SQL/CTE 实时敞口计算（含动作投影）
  · check_service.py   决策矩阵 / 检查日志 / 规则评估 / 特批匹配与消费
  · release_service.py 特批申请 / 撤销 / 审批回写 / 消费 / 有效性校验
  · release_actions.py action_runtime handlers（create/cancel/approve/reject）
"""
