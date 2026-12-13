# -*- coding: utf-8 -*-
"""工资条标准打印模板种子（B6 / T6）。

依据: docs/specs/spec-hcm-payroll-result-payslip-2026-12-13.md §4.3 / §6.7 / §7
职责:
  · 首装写一张 system scope 的工资条打印模板（`payslip` / `payslip`），
    并挂一条 system 默认绑定，使员工侧 PDF（print_document 不传 template_id）
    能命中正式版式；
  · 幂等：模板族已存在则不重建；绑定始终指向族内最新 active 版本；
  · 不覆盖租户改动：同族已有（租户/用户自建）绑定时只在版本漂移时对齐，
    不新增第二条同族绑定。

纪律:
  · 模板只做展示，不做薪资计算——金额全部来自发布快照（payslip / 明细行）；
  · 变量白名单由元数据派生，根字段经 `field_set=print_header` 收窄为
    「期间 + 三项汇总 + 币种」，工号来自明细子集合；身份证 / 银行卡等 PII
    字段不在工资条对象上，因此不可能进入白名单；
  · 已撤销（REVOKED）工资条由 print_service.NON_FORMAL_STATES 统一接管水印。
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from meta.services import print_repository as repo
from meta.services import print_template_service

logger = logging.getLogger(__name__)

PAYSLIP_BO = 'payslip'
PAYSLIP_TYPE = 'payslip'
PAYSLIP_TEMPLATE_CODE = 'payslip_standard'
PAYSLIP_TEMPLATE_NAME = '标准工资条'
PAYSLIP_FIELD_SET = 'print_header'
PAYSLIP_BINDING_PRIORITY = 100

#: 正式工资条版式：头部（周期/币种）+ 明细（工号/工资项/类别/数量/金额）+ 三项汇总。
#: 模板语言只支持一层循环，故明细表用扁平 `#each`（不嵌套 `#if`）。
PAYSLIP_TEMPLATE_HTML = """\
<div class="payslip">
  <div class="payslip-title">
    <h1>工资条</h1>
    <div class="payslip-period">{{ doc.period_code }}</div>
  </div>
  <table class="payslip-meta">
    <tbody>
      <tr>
        <th>工资期间</th><td>{{ doc.period_code }}</td>
        <th>币种</th><td>{{ doc.currency }}</td>
      </tr>
      <tr>
        <th>周期开始</th><td>{{ doc.period_start }}</td>
        <th>周期结束</th><td>{{ doc.period_end }}</td>
      </tr>
    </tbody>
  </table>
  <table class="payslip-items">
    <thead>
      <tr>
        <th>工号</th>
        <th>项目编码</th>
        <th>工资项</th>
        <th>类别</th>
        <th>数量</th>
        <th class="num">金额</th>
      </tr>
    </thead>
    <tbody>
      {{#each payroll_result_line}}
      <tr>
        <td>{{ payroll_result_line.employee_no }}</td>
        <td>{{ payroll_result_line.item_code }}</td>
        <td>{{ payroll_result_line.item_name }}</td>
        <td>{{ payroll_result_line.category }}</td>
        <td class="num">{{ payroll_result_line.quantity }}</td>
        <td class="num">{{ payroll_result_line.amount }}</td>
      </tr>
      {{/each}}
    </tbody>
  </table>
  <table class="payslip-summary">
    <tbody>
      <tr><th>应发合计</th><td class="num">{{ doc.gross_amount }}</td></tr>
      <tr><th>扣除合计</th><td class="num">{{ doc.deduction_amount }}</td></tr>
      <tr><th>实发合计</th><td class="num">{{ doc.net_amount }}</td></tr>
    </tbody>
  </table>
  <div class="payslip-foot">本工资条由系统按发布快照生成，金额以发布时点为准。</div>
</div>
"""

PAYSLIP_TEMPLATE_CSS = """\
.payslip { font-size: 12px; color: #222; }
.payslip-title { text-align: center; margin-bottom: 6mm; }
.payslip-title h1 { font-size: 20px; margin: 0 0 2mm; }
.payslip-period { font-size: 13px; color: #444; }
.payslip-meta, .payslip-items, .payslip-summary {
  width: 100%; border-collapse: collapse; margin-bottom: 5mm; }
.payslip-meta th, .payslip-meta td,
.payslip-items th, .payslip-items td,
.payslip-summary th, .payslip-summary td {
  border: 1px solid #bbb; padding: 4px 6px; text-align: left; }
.payslip-meta th, .payslip-summary th {
  background: #f3f3f3; font-weight: normal; width: 18%; }
.payslip-items thead th { background: #f3f3f3; font-weight: normal; }
.payslip-items .num, .payslip-summary .num { text-align: right; }
.payslip-summary { width: 50%; margin-left: auto; }
.payslip-foot { margin-top: 4mm; font-size: 11px; color: #888; }
"""


def _family_template() -> Optional[Dict[str, Any]]:
    """模板族当前最高版本（不存在返回 None）。"""
    return repo.find_template(PAYSLIP_BO, PAYSLIP_TYPE, PAYSLIP_TEMPLATE_CODE)


def _in_family(template_id: Any) -> bool:
    try:
        row = repo.get_template(int(template_id))
    except (TypeError, ValueError):
        return False
    if not row:
        return False
    return (row.get('code') == PAYSLIP_TEMPLATE_CODE
            and row.get('bo_code') == PAYSLIP_BO
            and (row.get('type_code') or '') == PAYSLIP_TYPE)


def _ensure_template() -> int:
    """模板族不存在时新建并发布；返回新建条数（0/1）。"""
    if _family_template() is not None:
        return 0
    created = print_template_service.create_draft(
        PAYSLIP_BO, PAYSLIP_TEMPLATE_CODE, PAYSLIP_TEMPLATE_NAME,
        PAYSLIP_TEMPLATE_HTML, css=PAYSLIP_TEMPLATE_CSS,
        type_code=PAYSLIP_TYPE, field_set=PAYSLIP_FIELD_SET,
        created_by='system')
    if created.get('errors'):
        # 版式与白名单不匹配属代码缺陷：不落半成品，直接失败由调用方告警。
        raise ValueError('工资条模板校验未通过: %s' % created['errors'])
    print_template_service.publish_template(int(created['template']['id']))
    return 1


def _ensure_binding(template: Dict[str, Any]) -> int:
    """确保 system 默认绑定指向该模板；返回新增/更新条数（0/1）。"""
    bindings: List[Dict[str, Any]] = repo.list_bindings(PAYSLIP_BO, PAYSLIP_TYPE)
    ours = [b for b in bindings if _in_family(b.get('template_id'))]
    data = {
        'template_id': int(template['id']),
        'scope_type': 'system',
        'scope_id': None,
        'condition_json': '{}',
        'priority': PAYSLIP_BINDING_PRIORITY,
        'is_default': 1,
        'is_active': 1,
    }
    if ours:
        current = ours[0]
        if (int(current['template_id']) == data['template_id']
                and int(current.get('is_default') or 0) == 1):
            return 0
        repo.update_binding(int(current['id']), data)
        return 1
    repo.insert_binding(dict(data, bo_code=PAYSLIP_BO, type_code=PAYSLIP_TYPE))
    return 1


def ensure_default_template(data_source: Optional[Any] = None) -> int:
    """首装/升级时的幂等种子；返回本次新增或对齐的条数（0 表示已就绪）。"""
    if data_source is not None:
        repo.init_print_repository(data_source)
    created = _ensure_template()
    template = _family_template()
    if template is None:
        return created
    if template.get('status') != 'active':
        # 族内最新版本非 active（draft/stale/archived）：可能是运营改版中，
        # 不擅自发布；打印侧会 fail-closed 提示模板不可用。
        logger.warning('[Payslip] 标准工资条模板最新版本状态为 %s，跳过绑定',
                       template.get('status'))
        return created
    return created + _ensure_binding(template)