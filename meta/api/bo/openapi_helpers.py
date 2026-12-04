# -*- coding: utf-8 -*-
"""OpenAPI schema/paths 生成辅助（T13 拆分）。"""

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# [DECORATIVE] [NEW] v1.2 / FR-2.2 / FR-2.3: OpenAPI 工具函数（被 FR-2.4 全量端点调用）
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

_TYPE_MAP = {
    'string': 'string', 'text': 'string', 'integer': 'integer',
    'float': 'number', 'boolean': 'boolean', 'date': 'string',
    'datetime': 'string', 'json': 'object',
}


def _map_field_type(field_type) -> str:
    """将内部字段类型映射为 OpenAPI/JSON Schema 类型（兼容 enum 和 str）"""
    # 兼容 FieldType enum（.value / .name）和 str
    if hasattr(field_type, 'value'):
        field_type = field_type.value
    return _TYPE_MAP.get(str(field_type), 'string')


def _generate_bo_schema(meta_object) -> dict:
    """
    [DECORATIVE] [NEW] v1.2 / FR-2.3: 将 MetaObject 转换为 OpenAPI components/schemas 子对象

    防御: 用 getattr(field, 'xxx', None) 处理字段可能缺失的属性
    """
    properties = {}
    required = []
    for field in meta_object.fields:
        # MetaField 用 .field_type（FieldType enum），不是 .type
        field_type = getattr(field, 'field_type', None) or getattr(field, 'type', None)
        prop = {"type": _map_field_type(field_type)}
        if getattr(field, 'description', None):
            prop["description"] = field.description
        if getattr(field, 'enum_values', None):
            # [DECORATIVE] [NEW] v1.2 / bug #4 fix: 兼容 enum_values 元素可能是 str 或 dict
            enum_list = []
            for v in field.enum_values:
                if isinstance(v, dict):
                    enum_list.append(v.get('value'))
                else:
                    enum_list.append(v)  # 兼容 str / int
            if enum_list:
                prop["enum"] = enum_list
        # ui 可能是 dict 或 UIAnnotation 对象
        ui = getattr(field, 'ui', None)
        if isinstance(ui, dict):
            relation = ui.get('relation')
            display_field = ui.get('display_field')
        else:
            relation = getattr(ui, 'relation', None) if ui else None
            display_field = getattr(ui, 'display_field', None) if ui else None
        if relation:
            prop["x-relation"] = relation
            prop["x-display-field"] = display_field
        properties[field.id] = prop
        if field.required:
            required.append(field.id)
    return {
        "type": "object",
        "properties": properties,
        "required": required or None,
    }


def _generate_bo_crud_paths(meta_objects) -> dict:
    """
    [DECORATIVE] [NEW] v1.2 / FR-2.2: 为每个 BO 类型生成 7 个标准 CRUD 端点的 OpenAPI path 描述

    端点:
    - GET    /api/v2/bo/{type}            列表
    - POST   /api/v2/bo/{type}            创建
    - GET    /api/v2/bo/{type}/{id}       详情
    - PUT    /api/v2/bo/{type}/{id}       更新
    - DELETE /api/v2/bo/{type}/{id}       删除
    - POST   /api/v2/bo/{type}/deep       深度插入
    - POST   /api/v2/bo/{type}/batch-delete  批量删除
    """
    paths = {}
    for obj in meta_objects:
        if not getattr(obj, 'table_name', None):
            continue
        type_name = obj.id
        base = f'/api/v2/bo/{type_name}'
        type_tag = f'BO/{type_name}'

        paths[base] = {
            'get': {
                'operationId': f'bo_{type_name}_list',
                'summary': f'查询 {getattr(obj, "display_name", None) or type_name} 列表',
                'tags': [type_tag],
                'parameters': [
                    {'name': 'page', 'in': 'query', 'schema': {'type': 'integer', 'default': 1}},
                    {'name': 'page_size', 'in': 'query', 'schema': {'type': 'integer', 'default': 20}},
                    {'name': 'order_by', 'in': 'query', 'schema': {'type': 'string'}},
                    {'name': 'search', 'in': 'query', 'schema': {'type': 'string'}},
                ],
                'responses': {
                    '200': {'description': '列表数据', 'content': {'application/json': {'schema': {'type': 'object', 'properties': {'items': {'type': 'array'}, 'total': {'type': 'integer'}}}}}}
                },
            },
            'post': {
                'operationId': f'bo_{type_name}_create',
                'summary': f'创建 {getattr(obj, "display_name", None) or type_name}',
                'tags': [type_tag],
                'requestBody': {
                    'content': {
                        'application/json': {
                            'schema': {'$ref': f'#/components/schemas/{type_name}'}
                        }
                    }
                },
                'responses': {
                    '201': {'description': '已创建'},
                    '400': {'description': '参数错误'},
                },
            },
        }
        paths[f'{base}/{{id}}'] = {
            'get': {
                'operationId': f'bo_{type_name}_get',
                'summary': f'获取 {type_name} 详情',
                'tags': [type_tag],
                'parameters': [{'name': 'id', 'in': 'path', 'required': True, 'schema': {'type': 'string'}}],
                'responses': {
                    '200': {'description': '详情数据', 'content': {'application/json': {'schema': {'$ref': f'#/components/schemas/{type_name}'}}}},
                    '404': {'description': '未找到'},
                },
            },
            'put': {
                'operationId': f'bo_{type_name}_update',
                'summary': f'更新 {type_name}',
                'tags': [type_tag],
                'parameters': [{'name': 'id', 'in': 'path', 'required': True, 'schema': {'type': 'string'}}],
                'requestBody': {
                    'content': {'application/json': {'schema': {'$ref': f'#/components/schemas/{type_name}'}}}
                },
                'responses': {
                    '200': {'description': '已更新'},
                    '400': {'description': '参数错误'},
                    '404': {'description': '未找到'},
                },
            },
            'delete': {
                'operationId': f'bo_{type_name}_delete',
                'summary': f'删除 {type_name}',
                'tags': [type_tag],
                'parameters': [{'name': 'id', 'in': 'path', 'required': True, 'schema': {'type': 'string'}}],
                'responses': {
                    '204': {'description': '已删除'},
                    '404': {'description': '未找到'},
                },
            },
        }
        paths[f'{base}/deep'] = {
            'post': {
                'operationId': f'bo_{type_name}_deep_create',
                'summary': f'深度插入 {type_name}',
                'tags': [type_tag],
                'requestBody': {
                    'content': {'application/json': {'schema': {'$ref': f'#/components/schemas/{type_name}'}}}
                },
                'responses': {
                    '201': {'description': '已深度插入'},
                },
            }
        }
        paths[f'{base}/batch-delete'] = {
            'post': {
                'operationId': f'bo_{type_name}_batch_delete',
                'summary': f'批量删除 {type_name}',
                'tags': [type_tag],
                'requestBody': {
                    'content': {'application/json': {'schema': {
                        'type': 'object',
                        'properties': {'ids': {'type': 'array', 'items': {'type': 'string'}}}
                    }}}
                },
                'responses': {
                    '200': {'description': '已批量删除'},
                },
            }
        }
    return paths


__all__ = [n for n in dir() if not n.startswith("__")]
