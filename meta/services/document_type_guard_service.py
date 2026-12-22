# -*- coding: utf-8 -*-
"""单据类型守卫（平台层规范 T-D20）。

所有声明 `document_type_id` 的业务单据头统一走这里，不再每张单据各写一套：

  · 创建时必填；
  · 只能是本单据归属域（`scope_bo` = 当前 BO）的 header 类型；
  · 类型必须 active；
  · 离开草稿后不可修改。

切面 `document_type_aspect`（meta/schemas/aspects.yaml）负责字段与 value_help；
本服务负责写入侧校验。二者合起来保证「加一张单据只需加一行 aspects」。
"""

import logging
from typing import Any, Dict, List, Optional, Tuple

from meta.core.message_registry import t
from meta.core.tenant_sql_guard import apply_tenant_scope
from meta.core.guard_support import is_blank

logger = logging.getLogger(__name__)

DOCUMENT_TYPE_FIELD = 'document_type_id'
LINE_TYPE_FIELD = 'line_type_id'
DEFAULT_TYPE_FIELD = 'default_type_id'
HEADER_LEVEL = 'header'
STATUS_ACTIVE = 'active'
STATUS_DRAFT = 'draft'

#: 引用类型字典的列名（用于删除保护扫描）
_TYPE_REFERENCE_FIELDS = (
    DOCUMENT_TYPE_FIELD,
    LINE_TYPE_FIELD,
    DEFAULT_TYPE_FIELD,
    'project_type_id',
)

#: 业务单据头的语义类别；单据类型维度表（控制参数取值 / 行类型分配）不属此类
BUSINESS_DOCUMENT_CATEGORY = 'business_document'

#: 单据类型切面名（声明即视为业务单据头）
DOCUMENT_TYPE_ASPECT = 'document_type_aspect'


def object_declares_document_type(meta_object: Any) -> bool:
    """对象是否声明了**自身**的单据类型（切面或本地字段均可）。

    `document_type_id` 同时出现在「把单据类型当维度」的配置表
    （control_parameter_value / line_type_assignment）里，那类对象不是业务单据头，
    其类型值属于别的单据域，不能按本对象归属域校验
    ⇒ 仅当对象声明 `document_type_aspect` 或语义类别为 business_document 才纳入守卫。
    """
    if meta_object is None:
        return False
    aspects = getattr(meta_object, 'aspects', None) or []
    semantics = getattr(meta_object, 'semantics', None)
    is_business_document = str(getattr(semantics, 'category', '') or '') == BUSINESS_DOCUMENT_CATEGORY
    if DOCUMENT_TYPE_ASPECT not in aspects and not is_business_document:
        return False
    for field in getattr(meta_object, 'fields', []) or []:
        if (getattr(field, 'db_column', None) or getattr(field, 'id', None)) == DOCUMENT_TYPE_FIELD:
            return True
    return False


def _object_display_name(object_type: str) -> str:
    try:
        from meta import get_meta_object
        meta = get_meta_object(object_type)
        name = getattr(meta, 'name', None) if meta else None
        return name or object_type
    except Exception:
        return object_type


def type_reference_tables() -> List[Tuple[str, str, str]]:
    """扫描注册表，返回所有引用类型字典的 (表名, 列名, 中文说明)。

    删除保护不再硬编码表名：新增单据只要声明 `document_type_id` / `line_type_id`
    就会自动纳入检查，避免「加了单据却忘了加保护」。
    """
    tables: List[Tuple[str, str, str]] = []
    try:
        from meta.core.models import registry
        for obj_id in registry.list_objects():
            meta = registry.get(obj_id)
            if meta is None or not getattr(meta, 'table_name', None):
                continue
            for field in getattr(meta, 'fields', []) or []:
                column = getattr(field, 'db_column', None) or getattr(field, 'id', None)
                if column in _TYPE_REFERENCE_FIELDS:
                    label = getattr(meta, 'name', None) or obj_id
                    tables.append((meta.table_name, column, label))
                    break
    except Exception as error:
        logger.warning('[document_type_guard] 扫描类型字典引用失败: %s', error)
    return tables


class DocumentTypeGuardService:
    """单据类型写入校验（创建必填 / 归属域 / 停用 / 离草稿冻结）。"""

    TABLE = 'type_definitions'

    def __init__(self, data_source):
        self._ds = data_source

    def validate(self, object_type: str, payload: Dict[str, Any],
                 old_data: Optional[Dict[str, Any]] = None,
                 is_create: bool = False) -> None:
        type_id = (payload or {}).get(DOCUMENT_TYPE_FIELD)
        if is_create:
            if is_blank(type_id):
                raise ValueError(t('validation.document_type.required'))
        else:
            if is_blank(type_id):
                return
            old_type = (old_data or {}).get(DOCUMENT_TYPE_FIELD)
            if not is_blank(old_type):
                if str(type_id) == str(old_type):
                    return
                current_status = (old_data or {}).get('status')
                if not is_blank(current_status) and str(current_status) != STATUS_DRAFT:
                    raise ValueError(t('validation.document_type.immutable_after_draft'))
        self._assert_type(object_type, type_id)

    def _assert_type(self, object_type: str, type_id: Any) -> None:
        # CD-2：type_definitions 已租户化；apply_tenant_scope 在同租户内解析类型
        sql, params = apply_tenant_scope(
            'SELECT id, scope_bo, level, status, tenant_id FROM {0} WHERE id = ?'.format(
                self.TABLE), [type_id], self.TABLE, data_source=self._ds)
        rows = self._ds.query(sql, params)
        if not rows:
            raise ValueError(t('validation.document_type.not_found'))
        row = rows[0]
        if str(row.get('scope_bo')) != str(object_type) \
                or str(row.get('level')) != HEADER_LEVEL:
            raise ValueError(
                t('validation.document_type.scope_mismatch',
                  object_name=_object_display_name(object_type)))
        if str(row.get('status')) != STATUS_ACTIVE:
            raise ValueError(t('validation.document_type.inactive'))
