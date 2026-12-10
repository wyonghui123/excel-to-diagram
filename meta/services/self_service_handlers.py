"""员工自助申请处理器（P1）。

依据: docs/specs/spec-hcm-self-service-portal-p1-2026-12-10.md §2.2
      docs/specs/tasks-hcm-self-service-portal-p1-2026-12-10.md T5
定位: 目录项 code → 履约绑定（变更目标 / 文档类型）+ 可用性谓词。
      handler 只做「绑定 + 可用性」：类型属性（前缀 / 有效期 / 模板）一律读
      person_document_type 注册表（K19），字段校验走 payload_schema（K20）。

口径:
  ① 白名单是**业务配置**（员工允许自助修改的字段），来自本文件；
     字段是否存在 / 是否可写 / 类型如何，一律读 `get_meta_object`（禁止硬编码）。
  ② 明细表不存旧值、掩码值与类型（K12）；更新类履约 = 结束旧生效行 + 插入新生效行。
  ③ 生效日由履约层传入（= max(审批通过日, 请求期望日)），处理器不自行取日期。
  ④ 幂等键 = (request_line_id, seq)，由调用方在事务内保证只执行一次。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any, Dict, Mapping, Optional, Tuple

from meta.core.metadata_resolver import MetadataResolver
from meta.core.tenant_sql_guard import apply_tenant_scope

#: 档案变更 P1 白名单：target_object → {动作 → 允许字段}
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

#: 表名静态可解析（L1 护栏）：MetadataResolver 声明优先，否则回退字面量。
_CONTACT_TABLE = MetadataResolver.table_name('person_contact', 'person_contacts')
_DEPENDENT_TABLE = MetadataResolver.table_name('dependent', 'dependents')

_TARGET_TABLES = {
    'person_contact': _CONTACT_TABLE,
    'dependent': _DEPENDENT_TABLE,
}


@dataclass(frozen=True)
class HandlerSpec:
    """目录项履约契约：绑定 + 可用性。"""

    catalog_code: str
    #: target_object → {动作 → 允许字段}；空 = 非变更类
    change_targets: Mapping[str, Mapping[str, Tuple[str, ...]]] = field(
        default_factory=dict)
    #: 非空 = 产证明；指向 person_document_type.code（类型属性只来自注册表）
    document_type_code: str = ''
    #: 收入证明：依赖外部收入数据源端口，未接入即目录不可用（P1-K13）
    requires_income_provider: bool = False

    def allowed_fields(self, target_object: str, action: str) -> Tuple[str, ...]:
        return tuple(self.change_targets.get(target_object, {}).get(action, ()))

    def required_on_create(self, target_object: str) -> Tuple[str, ...]:
        return tuple(
            self.change_targets.get(target_object, {}).get(
                'required_on_create', ()))

    def is_available(self, ds, ctx) -> bool:
        """可用性谓词：证明类要求类型注册 / 启用 / 开放自助；其余恒可用。"""
        if self.requires_income_provider:
            from meta.services.income_statement_provider import (
                get_income_provider)

            if not get_income_provider(ds).is_available():
                return False
        if not self.document_type_code:
            return True
        from meta.services.person_document_type_registry import (
            is_document_type_usable)

        return is_document_type_usable(ds, self.document_type_code)


HANDLERS: Dict[str, HandlerSpec] = {
    'HR_PROFILE_CHANGE': HandlerSpec('HR_PROFILE_CHANGE', PROFILE_CHANGE_TARGETS),
    'HR_EMPLOYMENT_CERT': HandlerSpec(
        'HR_EMPLOYMENT_CERT', {}, 'employment_certificate'),
    'HR_INCOME_CERT': HandlerSpec(
        'HR_INCOME_CERT', {}, 'income_certificate',
        requires_income_provider=True),
    'HR_EXIT_CERT': HandlerSpec(
        'HR_EXIT_CERT', {}, 'exit_certificate'),
    'HR_QUALIFICATION_RENEWAL': HandlerSpec('HR_QUALIFICATION_RENEWAL'),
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


def _end_effective(ds, target_object: str, target_id: int, end: str) -> None:
    """结束旧生效行（表名走模块常量，保证静态可解析）。"""
    if target_object == 'person_contact':
        ds.update(_CONTACT_TABLE, target_id, {'effective_end_date': end})
    else:
        ds.update(_DEPENDENT_TABLE, target_id, {'effective_end_date': end})


def _insert_effective(ds, target_object: str, row: Dict[str, Any]) -> None:
    """插入新生效行（表名走模块常量，保证静态可解析）。"""
    if target_object == 'person_contact':
        ds.insert(_CONTACT_TABLE, row)
    else:
        ds.insert(_DEPENDENT_TABLE, row)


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
            _end_effective(ds, target_object, target_id, end)
            row = {name: old.get(name) for name in columns}
            row.update(patch)
            row['effective_start_date'] = start
            row['effective_end_date'] = None
            if target_object == 'person_contact':
                # 自助修改后需 HR 重新核验
                row['is_verified'] = 0
            _insert_effective(ds, target_object, row)
            written += 1

    for target_object, rows in creates.items():
        columns = _EFFECTIVE_COLUMNS[target_object]
        for data in rows:
            row = {name: data.get(name) for name in columns if name in data}
            row['person_id'] = person_id
            row['effective_start_date'] = start
            row['effective_end_date'] = None
            if target_object == 'person_contact':
                row['is_verified'] = 0
            _insert_effective(ds, target_object, row)
            written += 1
    return {'target_rows_written': written}