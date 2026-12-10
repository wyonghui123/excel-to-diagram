"""员工自助申请处理器（P0）。

依据: docs/specs/spec-hcm-employee-self-service-portal-2026-12-09.md §4.2 / §10.6
      docs/specs/tasks-hcm-self-service-portal-2026-12-09.md T3b
定位: 目录项 code → 履约执行器的注册表。P0 只支持档案变更与在职证明两类。

口径:
  ① 白名单是**业务配置**（员工允许自助修改的字段），来自本文件；
     字段是否存在 / 是否可写 / 类型如何，一律读 `get_meta_object`（禁止硬编码）。
  ② 明细表不存旧值、掩码值与类型（K12）；更新类履约 = 结束旧生效行 + 插入新生效行。
  ③ 生效日由履约层传入（= max(审批通过日, 请求期望日)），处理器不自行取日期。
  ④ 幂等键 = (request_line_id, seq)，由调用方在事务内保证只执行一次。
"""

from __future__ import annotations

import html
import io
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any, Dict, Mapping, Optional, Tuple

from meta.core.tenant_sql_guard import apply_tenant_scope

#: 在职证明文档类型码（P0 平台无 person_document_type 码表，先登记常量）
DOC_TYPE_EMPLOYMENT_CERTIFICATE = 'employment_certificate'

#: 档案变更 P0 白名单：target_object → {动作 → 允许字段}
PROFILE_CHANGE_TARGETS: Dict[str, Dict[str, Tuple[str, ...]]] = {
    'person_contact': {
        'create': ('contact_type', 'value', 'country_code', 'is_primary'),
        'update': ('value', 'is_primary'),
        'required_on_create': ('contact_type', 'value'),
    },
    'dependent': {
        'create': (
            'full_name', 'relationship_code', 'birth_date', 'gender_code',
            'nationality_code', 'is_tax_dependent', 'is_benefit_eligible',
        ),
        'update': (
            'full_name', 'relationship_code', 'birth_date', 'gender_code',
            'nationality_code', 'is_tax_dependent', 'is_benefit_eligible',
        ),
        'required_on_create': ('full_name',),
    },
}

#: 生效行复制列（不含 id / tenant / 时间戳；由履约层重新赋生效区间）
_EFFECTIVE_COLUMNS: Dict[str, Tuple[str, ...]] = {
    'person_contact': (
        'person_id', 'contact_type', 'value', 'country_code', 'is_primary',
        'is_verified',
    ),
    'dependent': (
        'person_id', 'dependent_person_id', 'full_name', 'relationship_code',
        'birth_date', 'gender_code', 'nationality_code', 'is_tax_dependent',
        'is_benefit_eligible',
    ),
}

_TARGET_TABLES = {
    'person_contact': 'person_contacts',
    'dependent': 'dependents',
}


@dataclass(frozen=True)
class HandlerSpec:
    """目录项履约契约。"""

    catalog_code: str
    #: target_object → {动作 → 允许字段}；空 = 非变更类
    change_targets: Mapping[str, Mapping[str, Tuple[str, ...]]] = field(
        default_factory=dict)
    #: 非变更类履约产出的文档类型码（空 = 不产出文档）
    document_type_code: str = ''

    def allowed_fields(self, target_object: str, action: str) -> Tuple[str, ...]:
        return tuple(self.change_targets.get(target_object, {}).get(action, ()))

    def required_on_create(self, target_object: str) -> Tuple[str, ...]:
        return tuple(
            self.change_targets.get(target_object, {}).get(
                'required_on_create', ()))


HANDLERS: Dict[str, HandlerSpec] = {
    'HR_PROFILE_CHANGE': HandlerSpec('HR_PROFILE_CHANGE', PROFILE_CHANGE_TARGETS),
    'HR_EMPLOYMENT_CERT': HandlerSpec(
        'HR_EMPLOYMENT_CERT', {}, DOC_TYPE_EMPLOYMENT_CERTIFICATE),
}


def get_handler(catalog_code: str) -> Optional[HandlerSpec]:
    return HANDLERS.get(catalog_code)


def is_writable_field(object_id: str, field_name: str) -> bool:
    """字段存在且可写（元数据判定，非白名单判定）。"""
    from meta.core.yaml_loader import get_meta_object

    obj = get_meta_object(object_id)
    if obj is None:
        return False
    target = obj.get_field(field_name)
    if target is None:
        return False
    if field_name in ('id', 'created_at', 'updated_at'):
        return False
    semantics = getattr(target, 'semantics', None)
    ui = getattr(target, 'ui', None)
    if semantics is not None and (
            getattr(semantics, 'immutable', False)
            or getattr(semantics, 'readonly_always', False)):
        return False
    if ui is not None and (
            getattr(ui, 'readonly', False)
            or getattr(ui, 'editable', True) is False):
        return False
    return True


def _fail(message: str, code: str = 'SELF_SERVICE_INVALID_CHANGE',
          status_code: int = 422):
    # 延迟导入避免与主服务互相引用
    from meta.services.employee_self_service_service import SelfServiceError
    raise SelfServiceError(message, code=code, status_code=status_code)


def _fetch_one(ds, sql: str, params=None) -> Optional[Dict[str, Any]]:
    rows = ds.query(sql, list(params or []))
    return rows[0] if rows else None


def _scoped(ds, sql: str, params, table: str) -> Tuple[str, list]:
    return apply_tenant_scope(sql, params, table, data_source=ds)


# --------------------------------------------------------------- 履约执行器

def fulfill_profile_change(
        ds, person_id: int, changes: list, effective_date: date) -> Dict[str, Any]:
    """档案变更履约：结束旧生效行 + 插入新生效行；同一目标行只结尾一次。"""
    start = effective_date.isoformat()
    end = (effective_date - timedelta(days=1)).isoformat()

    updates: Dict[str, Dict[int, Dict[str, Any]]] = {}
    creates: Dict[str, list] = {}
    for item in changes:
        target_object = item['target_object']
        if item['change_action'] == 'update':
            updates.setdefault(target_object, {}).setdefault(
                int(item['target_id']), {})[item['field_name']] = item.get(
                    'new_value')
        else:
            creates.setdefault(target_object, []).append(item.get('new_value'))

    written = 0
    for target_object, by_id in updates.items():
        table = _TARGET_TABLES[target_object]
        columns = _EFFECTIVE_COLUMNS[target_object]
        for target_id, patch in by_id.items():
            sql, params = _scoped(
                ds,
                'SELECT %s FROM %s WHERE id = ? AND person_id = ?'
                % (', '.join(columns), table),
                [target_id, person_id],
                table,
            )
            old = _fetch_one(ds, sql, params)
            if old is None:
                _fail('变更目标不存在或不属于当前员工: %s#%s'
                      % (target_object, target_id),
                      'SELF_CHANGE_TARGET_NOT_FOUND', 404)
            ds.update(table, target_id, {'effective_end_date': end})
            row = {name: old.get(name) for name in columns}
            row.update(patch)
            row['effective_start_date'] = start
            row['effective_end_date'] = None
            if target_object == 'person_contact':
                # 自助修改后需 HR 重新核验
                row['is_verified'] = 0
            ds.insert(table, row)
            written += 1

    for target_object, rows in creates.items():
        table = _TARGET_TABLES[target_object]
        columns = _EFFECTIVE_COLUMNS[target_object]
        for data in rows:
            row = {name: data.get(name) for name in columns if name in data}
            row['person_id'] = person_id
            row['effective_start_date'] = start
            row['effective_end_date'] = None
            if target_object == 'person_contact':
                row['is_verified'] = 0
            ds.insert(table, row)
            written += 1
    return {'target_rows_written': written}


def _add_one_year(value: date) -> date:
    try:
        return value.replace(year=value.year + 1)
    except ValueError:  # 2 月 29 日
        return value.replace(year=value.year + 1, day=28)


def _render_certificate_html(request: Dict[str, Any],
                             employee_name: str, employee_no: str,
                             issued_on: date) -> bytes:
    body = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>在职证明</title></head><body>
<h1>在职证明</h1>
<p>兹证明 {name}（工号 {no}）目前在本单位在职，特此证明。</p>
<p>证明编号：{request_no}</p>
<p>开具日期：{issued}</p>
</body></html>""".format(
        name=html.escape(employee_name or ''),
        no=html.escape(employee_no or ''),
        request_no=html.escape(request.get('request_no') or ''),
        issued=issued_on.isoformat(),
    )
    return body.encode('utf-8')


def fulfill_employment_certificate(
        ds, request: Dict[str, Any], *,
        approved_at: date,
        employee_name: str = '',
        employee_no: str = '',
        storage=None) -> Dict[str, Any]:
    """在职证明履约：生成文书并写入 person_documents（document_ref = 存储 key）。"""
    from meta.services.attachment_storage import get_storage

    backend = storage or get_storage()
    content = _render_certificate_html(
        request, employee_name, employee_no, approved_at)
    blob = backend.save(io.BytesIO(content), max_bytes=2 * 1024 * 1024)
    person_id = request.get('requester_party_id')
    if not person_id:
        _fail('申请缺少请求人，无法开具证明',
              'SELF_CERT_MISSING_REQUESTER', 422)
    document_id = ds.insert('person_documents', {
        'person_id': person_id,
        'document_type_code': DOC_TYPE_EMPLOYMENT_CERTIFICATE,
        'document_no': 'EC-%s' % (request.get('request_no') or request['id']),
        'issue_date': approved_at.isoformat(),
        'expiry_date': _add_one_year(approved_at).isoformat(),
        'document_ref': blob.storage_key,
        'status': 'active',
        'is_sensitive': 0,
    })
    return {
        'document_id': document_id,
        'document_type_code': DOC_TYPE_EMPLOYMENT_CERTIFICATE,
        'document_ref': blob.storage_key,
    }