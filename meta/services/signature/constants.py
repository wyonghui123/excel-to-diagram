# -*- coding: utf-8 -*-
"""电子签署平台常量（代码侧唯一枚举真源）。

口径（spec §3 / plan M1）：
- 本模块只放**平台中立**的枚举；厂商专有值由各 adapter 内部映射，不进这里。
- `meta/schemas/signature_*.yaml` 的 `ui.options` 必须与本模块保持 parity
  （由 `meta/tests/service/test_signature_model.py` 校验）。
- 状态机转移表是服务层守卫的唯一依据，禁止在业务代码里散写 if/elif。
"""

# ---------------------------------------------------------------- 请求与任务

REQUEST_STATUSES = (
    'draft',        # 草稿
    'pending',      # 待发送
    'in_progress',  # 签署中
    'completed',    # 已完成
    'declined',     # 已拒绝
    'expired',      # 已过期
    'cancelled',    # 已撤回
    'failed',       # 失败
)

#: 终态：一旦进入不再接受任何自动流转（撤回/拒绝/过期/完成/失败）
REQUEST_TERMINAL = frozenset({'completed', 'declined', 'expired', 'cancelled', 'failed'})

TASK_STATUSES = (
    'pending',   # 待发送
    'sent',      # 已发送
    'viewed',    # 已查看
    'signed',    # 已签署
    'declined',  # 已拒绝
    'expired',   # 已过期
    'skipped',   # 已跳过
)

TASK_TERMINAL = frozenset({'signed', 'declined', 'expired', 'skipped'})

REQUEST_TRANSITIONS = {
    'draft': frozenset({'pending', 'cancelled'}),
    # 回调可能乱序：pending 直接收到 completed/declined 也合法
    'pending': frozenset({'in_progress', 'completed', 'declined',
                          'cancelled', 'failed', 'expired'}),
    'in_progress': frozenset({'completed', 'declined', 'expired', 'cancelled', 'failed'}),
    'completed': frozenset(),
    'declined': frozenset(),
    'expired': frozenset(),
    'cancelled': frozenset(),
    'failed': frozenset(),
}

TASK_TRANSITIONS = {
    # 回调可能乱序：pending 直接收到 signed/declined 也合法
    'pending': frozenset({'sent', 'viewed', 'signed', 'declined',
                          'skipped', 'expired'}),
    'sent': frozenset({'viewed', 'signed', 'declined', 'expired'}),
    'viewed': frozenset({'signed', 'declined', 'expired'}),
    'signed': frozenset(),
    'declined': frozenset(),
    'expired': frozenset(),
    'skipped': frozenset(),
}

# ------------------------------------------------------------------ 参与方

PARTICIPANT_ROLES = ('signer', 'approver', 'witness', 'cc')
PARTY_TYPES = ('internal_user', 'supplier_contact', 'customer_contact', 'external_email')
TASK_ACTIONS = ('sign', 'approve', 'view')

# ------------------------------------------------------------------ 认证等级

#: 平台固化枚举（D-ES-06）；数值仅用于"不得低于"比较，不对外暴露
AUTH_LEVELS = ('none', 'sms', 'password', 'face', 'video', 'ca_cert')
AUTH_LEVEL_RANK = {
    'none': 0,
    'sms': 1,
    'password': 2,
    'face': 3,
    'video': 4,
    'ca_cert': 5,
}

# ------------------------------------------------------------------ 事件

EVENT_TYPES = (
    'request.created',
    'request.submitted',
    'task.sent',
    'task.viewed',
    'task.signed',
    'task.declined',
    'task.expired',
    'request.completed',
    'request.failed',
    'request.cancelled',
    'evidence.ready',
    'evidence.failed',
)

EVENT_SOURCES = ('platform', 'callback', 'poll', 'manual', 'external')

#: 事件 → 请求状态的简单映射；request.completed 由"全部任务已签"聚合判定
EVENT_REQUEST_STATUS = {
    'request.created': 'draft',
    'request.submitted': 'pending',
    'task.sent': 'in_progress',
    'task.viewed': 'in_progress',
    'task.signed': 'in_progress',
    'task.declined': 'declined',
    'task.expired': 'in_progress',
    'request.completed': 'completed',
    'request.failed': 'failed',
    'request.cancelled': 'cancelled',
}

#: 事件 → 任务状态的映射
EVENT_TASK_STATUS = {
    'task.sent': 'sent',
    'task.viewed': 'viewed',
    'task.signed': 'signed',
    'task.declined': 'declined',
    'task.expired': 'expired',
}

# ------------------------------------------------------------------ 服务商

#: 能力码（代码事实在 adapter.capabilities()；DB 只存租户启用子集，D-ES-13）
PROVIDER_CAPABILITIES = ('evidence', 'batch', 'remind', 'embedded', 'hosted_sign')

#: 合规声明（外购资质留痕）
COMPLIANCE_FLAGS = ('cn_ca', 'gm_algorithm', 'onsite_evidence', 'private_deploy')

REGIONS = ('CN', 'US', 'EU')
DEPLOYMENTS = ('cloud', 'private', 'hybrid')
ORIGINS = ('platform', 'external')

# ------------------------------------------------------------------ 其他对象

DOCUMENT_STATUSES = ('pending', 'signed', 'failed')
EVIDENCE_STATUSES = ('pending', 'generating', 'ready', 'failed')

#: 未终结请求（用于 D-ES-10 并发守卫）
ACTIVE_REQUEST_STATUSES = frozenset({'pending', 'in_progress'})


def is_request_transition_allowed(current, target):
    """请求状态是否允许 current → target。"""
    return target in REQUEST_TRANSITIONS.get(current, frozenset())


def is_task_transition_allowed(current, target):
    """任务状态是否允许 current → target。"""
    return target in TASK_TRANSITIONS.get(current, frozenset())


def auth_level_at_least(actual, required):
    """actual 认证等级是否不低于 required；未知值一律不满足。"""
    if actual not in AUTH_LEVEL_RANK or required not in AUTH_LEVEL_RANK:
        return False
    return AUTH_LEVEL_RANK[actual] >= AUTH_LEVEL_RANK[required]