# -*- coding: utf-8 -*-
"""项目 360 只读聚合（项目侧 P1 · AC-03）

定位:
  `project` 是商务层归集对象，金额事实仍只存在 sales_order / sales_order_line /
  sales_order_schedule 三处（I1：项目只留 budget_amount）。本服务只做**只读投影**，
  不复制、不重算、不回写任何金额。

为什么不用 `child_sections` 全部覆盖:
  `AssociationSection` 按子对象 schema 的 `hierarchy.parent_field` 反查父键，
  该字段单一值 —— sales_order 的父键是 project_id（P1 新增），可直接内联；
  但 sales_order_line / sales_order_schedule 的父键仍是 order_id（订单页签不能破坏），
  故行 / 计划行的项目归集走本接口，由前端只读展示。

口径:
  · sales_orders            按 sales_orders.project_id
  · sales_order_lines       按 sales_order_lines.project_id
  · sales_order_schedules   按 sales_order_schedules.project_id
  · work_orders             按 work_orders.project_id（P2 B1 新增列）
  · shipments               按 shipments.project_id（G6 新增列）
"""

import re
from typing import Any, Dict, List, Optional

from meta.core.feature_flags import is_enabled
from meta.core.tenant_sql_guard import apply_tenant_scope, tenant_condition

# T13b：billing 期次切新表后，本投影需按 flag 合并两个来源
SPLIT_BILLING_FLAG = 'oms_split_billing'

_LIMIT_PLACEHOLDER = re.compile(r'LIMIT\s+\?', re.IGNORECASE)

PROJECT_SQL = (
    "SELECT id, project_no, name, project_type_id, status, org_id, "
    "customer_account_id, manager_user_id, start_date, end_date, "
    "budget_amount, currency_id FROM projects WHERE id = ?"
)

PROJECT_COLUMNS = (
    'id', 'project_no', 'name', 'project_type_id', 'status', 'org_id',
    'customer_account_id', 'manager_user_id', 'start_date', 'end_date',
    'budget_amount', 'currency_id',
)

SECTION_SPECS = {
    'sales_orders': {
        'table': 'sales_orders',
        'sql': (
            "SELECT id, order_no, order_date, status, customer_account_id, "
            "currency_id, net_amount FROM sales_orders WHERE project_id = ? "
            "ORDER BY order_date DESC, id DESC LIMIT ?"
        ),
        'columns': ('id', 'order_no', 'order_date', 'status',
                    'customer_account_id', 'currency_id', 'net_amount'),
    },
    'sales_order_lines': {
        'table': 'sales_order_lines',
        'sql': (
            "SELECT id, order_id, line_no, item_id, qty, uom_id, unit_price, "
            "net_amount, status FROM sales_order_lines WHERE project_id = ? "
            "ORDER BY order_id, line_no LIMIT ?"
        ),
        'columns': ('id', 'order_id', 'line_no', 'item_id', 'qty', 'uom_id',
                    'unit_price', 'net_amount', 'status'),
    },
    'sales_order_schedules': {
        'table': 'sales_order_schedules',
        'sql': (
            "SELECT id, order_id, line_id, schedule_no, schedule_kind, "
            "promised_date, promised_qty, billing_percent, "
            "billing_fixed_amount, "
            "status FROM sales_order_schedules WHERE project_id = ? "
            "ORDER BY promised_date, id LIMIT ?"
        ),
        # billing_amount 在 sales_order_schedule.yaml 中是 computed（db_column: null），
        # 不落库；本接口只透传 billing_percent / billing_fixed_amount（二选一），
        # 金额由调用方派生，规则与 customer_invoice_service._schedule_period_amount
        # 一致：固定金额优先，否则 行净额 × 比例（不重算）
        'columns': ('id', 'order_id', 'line_id', 'schedule_no', 'schedule_kind',
                    'promised_date', 'promised_qty', 'billing_percent',
                    'billing_fixed_amount', 'status'),
    },
    'work_orders': {
        'table': 'work_orders',
        'sql': (
            "SELECT id, work_order_no, order_type, status, severity, "
            "schedule_id, opened_at, resolved_at FROM work_orders "
            "WHERE project_id = ? ORDER BY opened_at DESC, id DESC LIMIT ?"
        ),
        'columns': ('id', 'work_order_no', 'order_type', 'status', 'severity',
                    'schedule_id', 'opened_at', 'resolved_at'),
    },
    'shipments': {
        'table': 'shipments',
        'sql': (
            "SELECT id, delivery_no, order_id, status, planned_ship_date, "
            "actual_ship_date, tracking_no FROM shipments "
            "WHERE project_id = ? ORDER BY planned_ship_date DESC, id DESC LIMIT ?"
        ),
        'columns': ('id', 'delivery_no', 'order_id', 'status',
                    'planned_ship_date', 'actual_ship_date', 'tracking_no'),
    },
}


class ProjectNotFound(Exception):
    """项目不存在（API 层映射 404）。"""


class ProjectOverviewService:
    """按项目 id 汇总销售侧单据、工单与交货单的只读投影。"""

    def __init__(self, data_source):
        self.ds = data_source

    def _fetch(self, table: str, sql: str, params: tuple) -> List[Any]:
        """单表只读查询追加租户谓词（列探针 fail-open）。

        ``apply_tenant_scope`` 把租户谓词插在 LIMIT 之前、租户参数却追加在参数
        列表末尾，与 ``LIMIT ?`` 冲突；这里先把 limit 落成字面量（调用方已做
        int 归一化），保证「WHERE 参数 → 租户参数」的顺序一致。
        """
        params = list(params)
        if params and _LIMIT_PLACEHOLDER.search(sql):
            sql = _LIMIT_PLACEHOLDER.sub(
                'LIMIT {0}'.format(int(params.pop())), sql, count=1)
        sql, params = apply_tenant_scope(
            sql, params, table, data_source=self.ds)
        return self.ds.execute(sql, params).fetchall()

    def _split_billing_section(self, project_id: int,
                               limit: int) -> Dict[str, Any]:
        """flag on：旧表仅取非 billing 行，billing 期次从新表经订单行归集。

        新表只挂 ``order_line_id``，项目归集依赖 ``sales_order_lines.project_id``
        （兼容视图没有 project_id，不能直接替换单表查询）。
        """
        old_cond, old_params = tenant_condition(
            'sales_order_schedules', self.ds, column_prefix='s.')
        plan_cond, plan_params = tenant_condition(
            'sales_order_billing_plans', self.ds, column_prefix='p.')
        line_cond, line_params = tenant_condition(
            'sales_order_lines', self.ds, column_prefix='l.')
        old_extra = (' AND ' + old_cond) if old_cond else ''
        plan_extra = ''.join(
            ' AND ' + cond for cond in (plan_cond, line_cond) if cond)

        source = (
            "SELECT s.id, s.order_id, s.line_id, s.schedule_no, "
            "s.schedule_kind, s.promised_date, s.promised_qty, "
            "s.billing_percent, s.billing_fixed_amount, s.status "
            "FROM sales_order_schedules s "
            "WHERE s.project_id = ? AND s.schedule_kind <> 'billing'"
            + old_extra +
            " UNION ALL "
            "SELECT p.id, l.order_id, p.order_line_id, p.plan_no, 'billing', "
            "p.due_date, NULL, p.billing_percent, p.billing_fixed_amount, "
            "CASE p.billing_status WHEN 'cancelled' THEN 'cancelled' "
            "ELSE 'planned' END "
            "FROM sales_order_billing_plans p "
            "JOIN sales_order_lines l ON l.id = p.order_line_id "
            "WHERE l.project_id = ?" + plan_extra
        )
        base_params = ([project_id] + old_params + [project_id]
                       + plan_params + line_params)

        columns = SECTION_SPECS['sales_order_schedules']['columns']
        rows = self.ds.execute(
            "SELECT * FROM (" + source + ") ORDER BY promised_date, id LIMIT ?",
            base_params + [limit],
        ).fetchall()
        total_row = self.ds.execute(
            "SELECT COUNT(*) FROM (" + source + ")", base_params).fetchone()
        return {
            'items': [dict(zip(columns, row)) for row in rows],
            'total': int(total_row[0]) if total_row else 0,
        }

    def overview(self, project_id: int, limit: int = 20) -> Dict[str, Any]:
        limit = max(1, min(int(limit or 20), 100))

        rows = self._fetch('projects', PROJECT_SQL, (int(project_id),))
        if not rows:
            raise ProjectNotFound(project_id)
        project = dict(zip(PROJECT_COLUMNS, rows[0]))

        sections: Dict[str, Any] = {}
        for key, spec in SECTION_SPECS.items():
            if key == 'sales_order_schedules' and is_enabled(SPLIT_BILLING_FLAG):
                sections[key] = self._split_billing_section(
                    int(project_id), limit)
                continue
            items = [
                dict(zip(spec['columns'], row))
                for row in self._fetch(
                    spec['table'], spec['sql'], (int(project_id), limit))
            ]
            total_rows = self._fetch(
                spec['table'],
                "SELECT COUNT(*) FROM {0} WHERE project_id = ?".format(spec['table']),
                (int(project_id),),
            )
            sections[key] = {
                'items': items,
                'total': int(total_rows[0][0]) if total_rows else 0,
            }

        return {
            'project': project,
            'sales_orders': sections['sales_orders'],
            'sales_order_lines': sections['sales_order_lines'],
            'sales_order_schedules': sections['sales_order_schedules'],
            'work_orders': sections['work_orders'],
            'shipments': sections['shipments'],
            'readonly': True,
        }
