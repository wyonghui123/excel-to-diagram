# -*- coding: utf-8 -*-
"""签署请求「可用动作」派生（单一事实）。

口径（plan-signature-ui-impl S1 §2.2）:
- 按钮文案 / 是否二次确认 / 样式 / 管理员专属，只在后端 ``ACTION_META`` 声明。
- 是否出现某动作，只由 ``REQUEST_TRANSITIONS`` + ``origin`` + 服务商能力 +
  证据包存在性派生；前端只渲染 ``allowed_actions``，禁止 ``if (status === ...)``。
- 本模块不写库、不改状态，只做判定。
"""

from typing import Any, Dict, List, Optional

from meta.core.metadata_resolver import MetadataResolver
from meta.services.signature import constants as C
from meta.services.signature import service as signature_service

TABLE_EVIDENCE = MetadataResolver.table_name('signature_evidence_bundle',
                                             'signature_evidence_bundles')

#: 动作展示元数据（顺序即前端渲染顺序）
ACTION_META: Dict[str, Dict[str, Any]] = {
    'submit': {'label': '提交', 'confirm': False, 'style': 'primary'},
    'cancel': {'label': '撤回', 'confirm': True, 'style': 'danger'},
    'fail': {'label': '置为失败', 'confirm': True, 'style': 'danger',
             'prompt': {'field': 'reason', 'label': '失败原因',
                        'required': True,
                        'placeholder': '说明失败原因（必填，将写入事件链）'}},
    'remind': {'label': '催办', 'confirm': False, 'style': 'default'},
    'evidence': {'label': '生成证据包', 'confirm': False, 'style': 'default'},
    'download_evidence': {'label': '下载证据包', 'confirm': False, 'style': 'default'},
    'rebuild': {'label': '重建状态', 'confirm': True, 'style': 'danger',
                'admin_only': True},
}


#: 签署页（token 免登录）动作展示元数据。与请求级 ``ACTION_META`` 同源同风格，
#: 供 GET /api/v1/signature/sign/<token> 直接下发，前端不复制动作文案 / 条件。
SIGN_ACTION_META: Dict[str, Dict[str, Any]] = {
    'sign': {'label': '签署', 'confirm': True, 'style': 'primary'},
    'approve': {'label': '同意', 'confirm': True, 'style': 'primary'},
    'decline': {'label': '拒签', 'confirm': False, 'style': 'danger'},
}


def sign_actions(task: Dict[str, Any], request_status: Optional[str] = None) -> List[Dict[str, Any]]:
    """签署页可用动作：任务未终结且请求仍进行中 = 主动作（sign/approve）+ 拒签。

    ``request_status`` 用于拦截「同批其他参与方已拒签 / 请求已撤回 / 已过期」的情况，
    避免剩余任务页面仍展示可点击按钮（提交时后端会返回冲突）。
    """
    if not task or task.get('status') in C.TASK_TERMINAL:
        return []
    if request_status is not None and request_status not in C.ACTIVE_REQUEST_STATUSES:
        return []
    primary = task.get('action')
    # 抄送（view）任务只读，不下发任何动作（含拒签）。
    if primary not in ('sign', 'approve'):
        return []
    return [
        {'id': primary, **SIGN_ACTION_META[primary]},
        {'id': 'decline', **SIGN_ACTION_META['decline']},
    ]


def _action(name: str, **extra) -> Dict[str, Any]:
    meta = dict(ACTION_META[name])
    meta.update(extra)
    meta['id'] = name
    return meta


def _ready_bundle_id(ds, request_id: int, tenant_id: int):
    """最新一份 ready 证据包 ID；无则 None。"""
    rows = ds.find(TABLE_EVIDENCE, {
        'request_id': request_id,
        'tenant_id': tenant_id,
        'status': 'ready',
    }, order_by='id DESC', limit=1)
    return rows[0]['id'] if rows else None


def allowed_actions(ds, request, *, tenant_id: int,
                    is_admin: bool = False,
                    can_fail: bool = False) -> List[Dict[str, Any]]:
    """按状态转移表 + 来源 + 服务商能力 + 证据包存在性派生可用动作。

    ``can_fail`` 由 API 用权限码 ``signature_request:fail`` 计算后传入，
    本模块不依赖 Flask 上下文；是否可置失败只看转移表是否含 ``failed``。
    """
    status = request.get('status')
    origin = request.get('origin')
    actions: List[Dict[str, Any]] = []

    # 外部托管请求只同步结果：平台不得发起 / 撤回 / 催办 / 生成证据包
    if origin != 'external':
        transitions = C.REQUEST_TRANSITIONS.get(status, frozenset())
        if 'pending' in transitions:
            actions.append(_action('submit'))
        if 'cancelled' in transitions:
            actions.append(_action('cancel'))
        if 'failed' in transitions and can_fail:
            actions.append(_action('fail'))
        if status in C.ACTIVE_REQUEST_STATUSES:
            caps = signature_service.provider_capabilities(
                ds, request.get('provider_id'), tenant_id)
            if 'remind' in caps:
                actions.append(_action('remind'))
        if status in C.REQUEST_TERMINAL:
            actions.append(_action('evidence'))
        if is_admin:
            actions.append(_action('rebuild'))

    bundle_id = _ready_bundle_id(ds, request['id'], tenant_id)
    if bundle_id:
        actions.append(_action('download_evidence', bundle_id=bundle_id))
    return actions


def inject_actions(ds, rows, *, tenant_id: int, is_admin: bool = False,
                   can_fail: bool = False) -> List[Dict[str, Any]]:
    """为请求行批量注入 ``allowed_actions``（列表场景）。"""
    for row in rows:
        row['allowed_actions'] = allowed_actions(
            ds, row, tenant_id=tenant_id, is_admin=is_admin,
            can_fail=can_fail)
    return rows