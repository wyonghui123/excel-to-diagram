# -*- coding: utf-8 -*-
"""party 治理域服务 —— intra_trade 受控放行解析

依据: docs/superpowers/specs/2026-10-04-f1-governance-domain-design.md
      §6（内部交易例外放行）/ §7.2-6（验收项）/ §9.2（步 2 收口方案）

语义钉死（§6）：
  1. 门禁两把：**功能码**（内部交易 / 内部开票，任一）× **单据上下文**
     （用户对单据组织域的可见性）——缺一不放行；
  2. 读取形态：按 `party_id` **直读**（detail 粒度），**不进入 archive 列表**
     —— 对外档案"恒排除 source='org'"语义不受影响；
  3. 审计留痕（放行解析行为）；
  4. 边界（P3 纪律）：放行的是"对 `source=org` 表示的引用解析"，
     不是"source=org 记录进入档案"。

**当前状态：已接线**（§9.2 步 2 收口）——门禁、按 `party_id` 直读解析、
审计三段齐备；读取为 detail 粒度，不进入 archive 列表。
"""

import logging
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)


class IntraTradeGateError(PermissionError):
    """intra_trade 门禁未通过（缺功能码 或 单据上下文组织域不可见）—— 缺一不放行。"""


class PartyScopeService:
    """party 治理域的服务入口（步 2 仅含 intra_trade 放行位）。"""

    #: 门禁一：功能码（内部交易 / 内部开票，任一满足即可）
    #: [桩] 占位码 —— F2+IV 接入时按实际注册的功能权限码校准
    FUNCTION_KEYS = ('internal_trade:read', 'internal_invoice:read')

    #: party 唯一写锚表（detail 直读，不走 archive 读面）
    PARTY_TABLE = 'parties'

    def __init__(self, data_source):
        self.ds = data_source

    # ---------- 公开入口 ----------

    def resolve_party_for_intra_trade(
        self,
        party_id: int,
        *,
        user_id: int,
        doc_context: Optional[Dict[str, Any]] = None,
    ):
        """内部交易链路：对 `source=org` 表示的受控放行解析（§6）。

        门禁两把缺一不放行；双门禁通过后按 `party_id` **直读**（detail 粒度，
        不进入 archive 列表）解析 `source=org` 记录，解析成功后写审计留痕。

        Args:
            party_id: 目标身份记录 ID（内部交易对手侧的 `source=org` 表示）
            user_id: 发起用户
            doc_context: 单据上下文（至少含 `org_id` —— 单据组织域；
                可选 `function_type` —— 组织域可见性按该功能口径计算）

        Returns:
            dict: `party_id` / `code` / `name` / `party_type` / `source` / `org_id`

        Raises:
            IntraTradeGateError: 功能码 或 单据上下文门禁未通过（不放行、不审计）
            LookupError: 双门禁通过但目标不存在或非 `source=org` 组织表示
        """
        if not self._has_function_key(user_id):
            raise IntraTradeGateError('缺少内部交易/内部开票功能权限')

        context = doc_context or {}
        target_org_id = context.get('org_id')
        if not self._context_visible(
                user_id, target_org_id,
                function_type=context.get('function_type')):
            raise IntraTradeGateError('单据上下文组织域不可见')

        party = self._resolve_party(party_id)
        self._audit(party_id, user_id, context)
        return party

    # ---------- 解析体 ----------

    def _resolve_party(self, party_id: int) -> Dict[str, Any]:
        """按 `party_id` 直读 `source=org` 记录（detail 粒度，不进 archive 列表）。

        目标不存在、或不是内部组织表示（`source != 'org'`）→ 拒绝放行。
        """
        row = self.ds.find_by_id(self.PARTY_TABLE, party_id)
        if not row:
            raise LookupError(f'party 不存在: {party_id}')
        if str(row.get('source') or '') != 'org':
            raise LookupError(
                f'party 非内部组织表示（source != org），不允许 intra_trade 放行: {party_id}')

        org_id = row.get('org_id')
        return {
            'party_id': int(row.get('id', party_id)),
            'code': row.get('code'),
            'name': row.get('name'),
            'party_type': row.get('party_type'),
            'source': 'org',
            'org_id': int(org_id) if org_id is not None else None,
        }

    # ---------- 门禁（可覆写，便于 F2 接线与单测注入） ----------

    def _has_function_key(self, user_id: int) -> bool:
        """门禁一：功能码（内部交易 / 内部开票）。

        权限查询异常 → fail-closed（视为无权限）。
        """
        from meta.services.permission_service import PermissionService

        svc = PermissionService(self.ds)
        for code in self.FUNCTION_KEYS:
            try:
                if svc.has_permission(user_id, code):
                    return True
            except Exception as e:  # 表缺失 / 查询异常 → fail-closed
                logger.warning(
                    f'[intra_trade] 功能码检查失败 user={user_id} code={code}: {e}')
        return False

    def _context_visible(
        self,
        user_id: int,
        target_org_id: Any,
        *,
        function_type: Optional[str] = None,
    ) -> bool:
        """门禁二：单据上下文 —— 用户对单据组织域的可见性。

        复用 `OrgScopeService.visible_org_ids_for_function()`：`None` 表示
        不受组织域限制（全量可见），否则目标组织域必须落在可见集合内。
        查询异常 / 目标为空 / 目标非法 → fail-closed。
        """
        if target_org_id is None:
            return False
        from meta.services.org_scope_service import OrgScopeService

        try:
            visible = OrgScopeService(self.ds).visible_org_ids_for_function(
                user_id, function_type)
            if visible is None:
                return True
            return int(target_org_id) in visible
        except Exception as e:
            logger.warning(
                f'[intra_trade] 单据上下文组织域检查失败 user={user_id} '
                f'org={target_org_id} function={function_type}: {e}')
            return False

    # ---------- 审计留痕 ----------

    def _audit(self, party_id: int, user_id: int, doc_context) -> None:
        """放行解析行为留痕（§6-3）。

        表缺失 / 写入失败**不阻断**（门禁已过、放行不因审计失败而回退），仅告警。
        覆写本方法可注入测试收集器。
        """
        try:
            self.ds.insert('audit_logs', {
                'object_type': 'party',
                'object_id': int(party_id),
                'action': 'intra_trade_resolve',
                'status': 'success',
            })
        except Exception as e:
            logger.warning(f'[intra_trade] 审计留痕失败 party={party_id}: {e}')