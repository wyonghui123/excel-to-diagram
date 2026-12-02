# -*- coding: utf-8 -*-
"""审批轴状态字面量的单一来源（CAP-07 / D-SU-18）。

背景:
  报价 / 订单 / 合同的拦截器与守卫原本各自定义 `APPROVAL_*` 常量，
  任一处口径漂移都会让「提交 / 撤回 / 决策」判定分叉。此处只放字面量与
  放行集合，不放任何流程逻辑。

约定:
  - 审批轴与业务状态 status 正交，事实源是 tasks(type=approval)；
    单据上的 approval_status 只是缓存。
  - withdrawn（提交人撤回）区别于 not_required（本就免审批），
    用于保住「曾进入审批」这一事实。
  - submitted 属业务状态，因与审批判定总是成对出现，一并收敛避免各写一份。
"""

APPROVAL_NOT_REQUIRED = 'not_required'
APPROVAL_PENDING = 'pending'
APPROVAL_APPROVED = 'approved'
APPROVAL_REJECTED = 'rejected'
APPROVAL_WITHDRAWN = 'withdrawn'

STATUS_SUBMITTED = 'submitted'

#: 「审批已通过或无需审批」的放行集合（确认 / 接受 / 生效类闸门共用）
APPROVAL_ACTIVE_ALLOWED = (APPROVAL_NOT_REQUIRED, APPROVAL_APPROVED)