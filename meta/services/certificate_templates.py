# -*- coding: utf-8 -*-
"""证明类文档模板默认种子（P1-K18 / Q8：模板真源 = 平台 print_templates）。

依据: docs/specs/spec-hcm-self-service-portal-p1-2026-12-10.md §5.1 / tasks T13

口径:
  · 本模块只保留**默认种子**：首装把模板写进 ``print_templates``
    （``bo_code='person_document'``、``type_code=person_document_type.code``），
    走 ``print_template_service`` 的 draft → publish，代码内不再按类型分派模板；
  · 模板键 = ``{person_document_type.template_code}.{language}``，即 print_templates.code；
  · 模板正文用 ``print_renderer.render_template`` 语法（``{{ cert.* }}``），
    变量白名单来自 ``person_document.yaml`` 的 ``print_templates.extra_variables``；
  · ``<!DOCTYPE html>`` 与 A4 骨架由 ``print_renderer.build_document`` 统一组装；
  · ``qr_svg`` 声明为 html 类型变量，渲染时原样输出（服务端生成的内联 SVG）。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

#: 证明正文样式（模板级 CSS，落 print_templates.css，不在代码里二次拼装）
CERTIFICATE_CSS = """
.certificate { font-family: "Songti SC", "SimSun", serif; line-height: 1.9; }
.certificate h1 { text-align: center; font-size: 22pt; letter-spacing: 4px; }
.certificate .issuer { text-align: right; margin-top: 36px; }
.certificate .issue-date, .certificate .document-no { font-size: 10pt; }
.certificate .verify { margin-top: 24px; text-align: center; font-size: 9pt; }
.certificate .verify svg { width: 96px; height: 96px; }
"""

_BODIES: Dict[str, str] = {
    'employment_certificate.v1.zh': (
        '<section class="certificate">'
        '<h1>在职证明</h1>'
        '<p>兹证明 <strong>{{ cert.employee_name }}</strong>（工号：{{ cert.employee_no }}）'
        '自 {{ cert.hire_date }} 起在我司任职，现任 {{ cert.position }} 职务。</p>'
        '<p>本证明仅用于{{ cert.purpose_label }}，不作其他用途。</p>'
        '<p>特此证明。</p>'
        '<p class="issuer">{{ cert.issuer_name }}</p>'
        '<p class="issue-date">签发日期：{{ cert.issue_date }}</p>'
        '<p class="document-no">证明编号：{{ cert.document_no }}</p>'
        '<div class="verify">{{ cert.qr_svg }}'
        '<p>核验码：{{ cert.verify_code }}</p>'
        '<p>核验地址：{{ cert.verify_url }}</p></div>'
        '</section>'
    ),
    'employment_certificate.v1.en': (
        '<section class="certificate">'
        '<h1>Certificate of Employment</h1>'
        '<p>This is to certify that <strong>{{ cert.employee_name }}</strong> '
        '(Employee No. {{ cert.employee_no }}) has been employed by us since '
        '{{ cert.hire_date }} and currently holds the position of {{ cert.position }}.</p>'
        '<p>This certificate is issued solely for {{ cert.purpose_label }}.</p>'
        '<p class="issuer">{{ cert.issuer_name }}</p>'
        '<p class="issue-date">Issued on {{ cert.issue_date }}</p>'
        '<p class="document-no">Document No. {{ cert.document_no }}</p>'
        '<div class="verify">{{ cert.qr_svg }}'
        '<p>Verification code: {{ cert.verify_code }}</p>'
        '<p>Verify at: {{ cert.verify_url }}</p></div>'
        '</section>'
    ),
    'income_certificate.v1.zh': (
        '<section class="certificate">'
        '<h1>收入证明</h1>'
        '<p>兹证明 <strong>{{ cert.employee_name }}</strong>（工号：{{ cert.employee_no }}）'
        '自 {{ cert.hire_date }} 起在我司任职，现任 {{ cert.position }} 职务。</p>'
        '<p>其在 {{ cert.period_start }} 至 {{ cert.period_end }} 期间'
        '（共 {{ cert.months }} 个月）'
        '月均应发收入为 {{ cert.currency }} {{ cert.monthly_taxable_amount }}。</p>'
        '<p>本证明仅用于{{ cert.purpose_label }}，不作其他用途。</p>'
        '<p class="issuer">{{ cert.issuer_name }}</p>'
        '<p class="issue-date">签发日期：{{ cert.issue_date }}</p>'
        '<p class="document-no">证明编号：{{ cert.document_no }}</p>'
        '<div class="verify">{{ cert.qr_svg }}'
        '<p>核验码：{{ cert.verify_code }}</p>'
        '<p>核验地址：{{ cert.verify_url }}</p></div>'
        '</section>'
    ),
    'income_certificate.v1.en': (
        '<section class="certificate">'
        '<h1>Certificate of Income</h1>'
        '<p>This is to certify that <strong>{{ cert.employee_name }}</strong> '
        '(Employee No. {{ cert.employee_no }}) has been employed by us since '
        '{{ cert.hire_date }} and currently holds the position of {{ cert.position }}.</p>'
        '<p>For the period {{ cert.period_start }} to {{ cert.period_end }} '
        '({{ cert.months }} months), the average monthly gross income was '
        '{{ cert.currency }} {{ cert.monthly_taxable_amount }}.</p>'
        '<p>This certificate is issued solely for {{ cert.purpose_label }}.</p>'
        '<p class="issuer">{{ cert.issuer_name }}</p>'
        '<p class="issue-date">Issued on {{ cert.issue_date }}</p>'
        '<p class="document-no">Document No. {{ cert.document_no }}</p>'
        '<div class="verify">{{ cert.qr_svg }}'
        '<p>Verification code: {{ cert.verify_code }}</p>'
        '<p>Verify at: {{ cert.verify_url }}</p></div>'
        '</section>'
    ),
    'exit_certificate.v1.zh': (
        '<section class="certificate">'
        '<h1>离职证明</h1>'
        '<p>兹证明 <strong>{{ cert.employee_name }}</strong>（工号：{{ cert.employee_no }}）'
        '于 {{ cert.hire_date }} 入职我司，曾任 {{ cert.position }} 职务，'
        '并于 {{ cert.termination_date }} 与我司解除劳动关系。</p>'
        '<p>本证明仅用于{{ cert.purpose_label }}，不作其他用途。</p>'
        '<p class="issuer">{{ cert.issuer_name }}</p>'
        '<p class="issue-date">签发日期：{{ cert.issue_date }}</p>'
        '<p class="document-no">证明编号：{{ cert.document_no }}</p>'
        '<div class="verify">{{ cert.qr_svg }}'
        '<p>核验码：{{ cert.verify_code }}</p>'
        '<p>核验地址：{{ cert.verify_url }}</p></div>'
        '</section>'
    ),
    'exit_certificate.v1.en': (
        '<section class="certificate">'
        '<h1>Certificate of Termination</h1>'
        '<p>This is to certify that <strong>{{ cert.employee_name }}</strong> '
        '(Employee No. {{ cert.employee_no }}) joined us on {{ cert.hire_date }}, '
        'last held the position of {{ cert.position }}, and left the company on '
        '{{ cert.termination_date }}.</p>'
        '<p>This certificate is issued solely for {{ cert.purpose_label }}.</p>'
        '<p class="issuer">{{ cert.issuer_name }}</p>'
        '<p class="issue-date">Issued on {{ cert.issue_date }}</p>'
        '<p class="document-no">Document No. {{ cert.document_no }}</p>'
        '<div class="verify">{{ cert.qr_svg }}'
        '<p>Verification code: {{ cert.verify_code }}</p>'
        '<p>Verify at: {{ cert.verify_url }}</p></div>'
        '</section>'
    ),
}

#: 模板 code → person_document_type.code（type_code 与模板 code 前缀一致，但不做代码分派）
_TYPE_CODE: Dict[str, str] = {
    'employment_certificate.v1.zh': 'employment_certificate',
    'employment_certificate.v1.en': 'employment_certificate',
    'income_certificate.v1.zh': 'income_certificate',
    'income_certificate.v1.en': 'income_certificate',
    'exit_certificate.v1.zh': 'exit_certificate',
    'exit_certificate.v1.en': 'exit_certificate',
}

_NAME_SUFFIX: Dict[str, str] = {'zh': '中文', 'en': '英文'}

_TYPE_NAME: Dict[str, str] = {
    'employment_certificate': '在职证明',
    'income_certificate': '收入证明',
    'exit_certificate': '离职证明',
}

#: 默认种子清单（只用于首装；模板文案改动走平台 draft→publish→version）
DEFAULT_TEMPLATES: List[Dict[str, Any]] = [
    {
        'code': code,
        'type_code': _TYPE_CODE[code],
        'name': '%s（%s）' % (_TYPE_NAME[_TYPE_CODE[code]],
                            _NAME_SUFFIX[code.rsplit('.', 1)[-1]]),
        'html': body,
        'css': CERTIFICATE_CSS,
    }
    for code, body in _BODIES.items()
]


def ensure_default_templates(ds: Any = None) -> int:
    """首装种子：缺失的证明模板按 draft → publish 写入 system scope（幂等）。

    - 已存在同 (bo_code, type_code, code) 模板即跳过，不覆盖租户改动；
    - 只经平台模板服务落库（净化 / 白名单校验 / 版本 / 发布），不直写 SQL；
    - 返回新建条数。事务归属调用方（启动装配 / 测试夹具）。

    ``ds`` 传入时顺带初始化 print_repository（生产即平台库，测试为隔离库）。
    """
    from meta.services import print_repository as repo
    from meta.services import print_template_service as template_service

    if ds is not None:
        repo.init_print_repository(ds)

    created = 0
    for seed in DEFAULT_TEMPLATES:
        found = repo.find_template('person_document', seed['type_code'], seed['code'])
        if found:
            continue
        draft = template_service.create_draft(
            'person_document', seed['code'], seed['name'], seed['html'],
            css=seed['css'], type_code=seed['type_code'])
        template_service.publish_template(int(draft['template']['id']))
        created += 1
    return created


def template_code_for(template_code: str, language: str) -> str:
    """拼装模板 code（``{template_code}.{language}``），与种子键保持一致。"""
    return '%s.%s' % (template_code, language or 'zh')


__all__ = ['CERTIFICATE_CSS', 'DEFAULT_TEMPLATES', 'ensure_default_templates',
           'template_code_for']