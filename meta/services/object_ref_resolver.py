# -*- coding: utf-8 -*-
"""多态对象引用解析（平台通用读模型）。

把 ``(object_type, object_id)`` 解析为前端可直接展示的引用 DTO，
供「关联对象」「任务上下文对象」「执行凭据」等通用分区复用，
避免前端维护 ``object_type -> 中文名`` 的硬编码映射。

返回形状::

    {
      "object_type": "case_line",
      "object_id": 12,
      "label": "案例行",
      "display_name": "CASE-001-1",
      "exists": True
    }
"""
from typing import Any, Dict

from meta.core.models import registry

#: 展示名最大长度，避免脏数据把详情接口刷爆
_MAX_DISPLAY_LEN = 200


def resolve_object_ref(data_source, object_type: str, object_id: Any, *,
                       display_hint: str = '') -> Dict[str, Any]:
    """解析对象引用。

    - 对象未注册 / 记录不存在：``exists=False``，仍返回对象类型标签，
      让前端能显示 ``未找到的 <对象类型> #<id>``，而不是空白。
    - ``display_hint`` 为调用方已持有的编号（如 source_doc_no），
      查询失败时作为兜底展示名。
    """
    object_type = str(object_type or '').strip()
    ref: Dict[str, Any] = {
        'object_type': object_type,
        'object_id': object_id,
        'label': object_type,
        'display_name': (display_hint or '') if display_hint else '',
        'exists': False,
    }
    if not object_type or object_id in (None, ''):
        return ref

    meta_obj = registry.get(object_type)
    if meta_obj is None:
        return ref

    ref['label'] = (_object_label(meta_obj) or object_type)
    table_name = getattr(meta_obj, 'table_name', '') or ''
    display_field = getattr(meta_obj, 'display_name_field', '') or 'id'
    if not table_name:
        return ref

    # table_name / display_field 均来自已注册元数据（受信），此处只补 id 参数
    sql = 'SELECT "%s" AS display_name FROM "%s" WHERE id = ? LIMIT 1' % (
        display_field, table_name)
    try:
        rows = data_source.query(sql, [object_id])
    except Exception:  # noqa: BLE001 - 解析失败不阻断详情页
        return ref

    if rows:
        ref['exists'] = True
        name = rows[0].get('display_name')
        if name not in (None, ''):
            ref['display_name'] = str(name)[:_MAX_DISPLAY_LEN]
    if not ref['display_name']:
        ref['display_name'] = str(object_id)
    return ref


def object_type_options(*, include: Any = None) -> list:
    """对象类型候选（下拉用），按元数据注册顺序返回。"""
    allowed = set(include) if include else None
    options = []
    for meta_obj in registry.all():
        name = getattr(meta_obj, 'name', '') or ''
        if not name or not getattr(meta_obj, 'table_name', ''):
            continue
        if allowed is not None and name not in allowed:
            continue
        options.append({'value': name, 'label': _object_label(meta_obj) or name})
    return options


def _object_label(meta_obj) -> str:
    """对象展示名：优先语义注解 meaning，其次技术名。"""
    semantics = getattr(meta_obj, 'semantics', None)
    return (getattr(semantics, 'meaning', '') or '') if semantics else ''
