# -*- coding: utf-8 -*-
"""证明类文档模板（P1-K18：P1 为代码内静态模板）。

依据: docs/specs/spec-hcm-self-service-portal-p1-2026-12-10.md §5.1

口径:
  · 只存文案与字段占位，不建模板表、不做在线编辑（DB 模板留 P2）；
  · 模板键 = ``{person_document_type.template_code}.{language}``；
  · ``body_html`` 只返回文档正文片段，``<!DOCTYPE html>`` 由
    ``print_renderer.build_document`` 统一组装；
  · 文本值统一 HTML 转义；``qr_svg`` 是可信的内联 SVG，原样注入。
"""
from __future__ import annotations

import html
from typing import Any, Dict, Mapping

TEMPLATES: Dict[str, str] = {
    'employment_certificate.v1.zh': (
        '<section class="certificate">'
        '<h1>在职证明</h1>'
        '<p>兹证明 <strong>{employee_name}</strong>（工号：{employee_no}）'
        '自 {hire_date} 起在我司任职，现任 {position} 职务。</p>'
        '<p>本证明仅用于{purpose_label}，不作其他用途。</p>'
        '<p>特此证明。</p>'
        '<p class="issuer">{issuer_name}</p>'
        '<p class="issue-date">签发日期：{issue_date}</p>'
        '<p class="document-no">证明编号：{document_no}</p>'
        '<div class="verify">{qr_svg}'
        '<p>核验码：{verify_code}</p>'
        '<p>核验地址：{verify_url}</p></div>'
        '</section>'
    ),
    'employment_certificate.v1.en': (
        '<section class="certificate">'
        '<h1>Certificate of Employment</h1>'
        '<p>This is to certify that <strong>{employee_name}</strong> '
        '(Employee No. {employee_no}) has been employed by us since '
        '{hire_date} and currently holds the position of {position}.</p>'
        '<p>This certificate is issued solely for {purpose_label}.</p>'
        '<p class="issuer">{issuer_name}</p>'
        '<p class="issue-date">Issued on {issue_date}</p>'
        '<p class="document-no">Document No. {document_no}</p>'
        '<div class="verify">{qr_svg}'
        '<p>Verification code: {verify_code}</p>'
        '<p>Verify at: {verify_url}</p></div>'
        '</section>'
    ),
    'income_certificate.v1.zh': (
        '<section class="certificate">'
        '<h1>收入证明</h1>'
        '<p>兹证明 <strong>{employee_name}</strong>（工号：{employee_no}）'
        '自 {hire_date} 起在我司任职，现任 {position} 职务。</p>'
        '<p>其在 {period_start} 至 {period_end} 期间（共 {months} 个月）'
        '月均应发收入为 {currency} {monthly_taxable_amount}。</p>'
        '<p>本证明仅用于{purpose_label}，不作其他用途。</p>'
        '<p class="issuer">{issuer_name}</p>'
        '<p class="issue-date">签发日期：{issue_date}</p>'
        '<p class="document-no">证明编号：{document_no}</p>'
        '<div class="verify">{qr_svg}'
        '<p>核验码：{verify_code}</p>'
        '<p>核验地址：{verify_url}</p></div>'
        '</section>'
    ),
    'income_certificate.v1.en': (
        '<section class="certificate">'
        '<h1>Certificate of Income</h1>'
        '<p>This is to certify that <strong>{employee_name}</strong> '
        '(Employee No. {employee_no}) has been employed by us since '
        '{hire_date} and currently holds the position of {position}.</p>'
        '<p>For the period {period_start} to {period_end} ({months} months), '
        'the average monthly gross income was '
        '{currency} {monthly_taxable_amount}.</p>'
        '<p>This certificate is issued solely for {purpose_label}.</p>'
        '<p class="issuer">{issuer_name}</p>'
        '<p class="issue-date">Issued on {issue_date}</p>'
        '<p class="document-no">Document No. {document_no}</p>'
        '<div class="verify">{qr_svg}'
        '<p>Verification code: {verify_code}</p>'
        '<p>Verify at: {verify_url}</p></div>'
        '</section>'
    ),
    'exit_certificate.v1.zh': (
        '<section class="certificate">'
        '<h1>离职证明</h1>'
        '<p>兹证明 <strong>{employee_name}</strong>（工号：{employee_no}）'
        '于 {hire_date} 入职我司，曾任 {position} 职务，'
        '并于 {termination_date} 与我司解除劳动关系。</p>'
        '<p>本证明仅用于{purpose_label}，不作其他用途。</p>'
        '<p class="issuer">{issuer_name}</p>'
        '<p class="issue-date">签发日期：{issue_date}</p>'
        '<p class="document-no">证明编号：{document_no}</p>'
        '<div class="verify">{qr_svg}'
        '<p>核验码：{verify_code}</p>'
        '<p>核验地址：{verify_url}</p></div>'
        '</section>'
    ),
    'exit_certificate.v1.en': (
        '<section class="certificate">'
        '<h1>Certificate of Termination</h1>'
        '<p>This is to certify that <strong>{employee_name}</strong> '
        '(Employee No. {employee_no}) joined us on {hire_date}, '
        'last held the position of {position}, and left the company on '
        '{termination_date}.</p>'
        '<p>This certificate is issued solely for {purpose_label}.</p>'
        '<p class="issuer">{issuer_name}</p>'
        '<p class="issue-date">Issued on {issue_date}</p>'
        '<p class="document-no">Document No. {document_no}</p>'
        '<div class="verify">{qr_svg}'
        '<p>Verification code: {verify_code}</p>'
        '<p>Verify at: {verify_url}</p></div>'
        '</section>'
    ),
}


def render_body(resolved: str, values: Mapping[str, Any]) -> str:
    """按 ``{template_code}.{language}`` 渲染正文片段（未找到模板抛 KeyError）。"""
    template = TEMPLATES.get(resolved)
    if template is None:
        raise KeyError('证明模板未注册: %s' % resolved)
    safe = {key: '' if value is None else html.escape(str(value))
            for key, value in values.items()}
    # 内联 SVG 由 document_qr 生成，已是可信标记，不能再转义
    safe['qr_svg'] = str(values.get('qr_svg') or '')
    return template.format(**safe)


__all__ = ['TEMPLATES', 'render_body']