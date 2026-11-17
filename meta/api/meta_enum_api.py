# -*- coding: utf-8 -*-
"""统一元数据端点（B2-1）

把前端散落的枚举/标签表收敛到后端单一来源：

- GET /api/v2/meta/enums/<name>               枚举下发（meta/schemas/*.yaml 或后端常量）
- GET /api/v2/meta/permission-matrix-schema   权限矩阵分组 schema
- GET /api/v2/meta/permission-meta            权限配置元数据（复用 /bo/permission_dimension/meta）

说明：
- 枚举来源优先级：显式 yaml 字段 → 后端常量 → 404 ENUM_NOT_FOUND（不返回前端猜测值）
- `permission_level` 目前是后端常量（data_permission.yaml 只有描述，无 enum_values）；
  `manage` 枚举归一本轮不处理（见 D-1 / TODO-1）。
"""

import logging
from typing import Any, Dict, List, Optional

from flask import Blueprint, current_app, request

from meta.api._response_contract import error_response, ok
from meta.api.auth_api import login_required
from meta.api.permission_dimension_api import (
    _ACTION_LABELS,
    _RESOURCE_TYPE_LABELS,
    _build_action_hints,
    _build_resource_action_matrix,
    _build_resource_hierarchy,
    _load_schema_yaml,
    _matrix_action_columns,
    get_permission_meta,
)
# [2026-11-17 单一真源] 静态枚举的 value 集合取自服务层常量，
#   本模块只维护「value → 展示文案/颜色」，避免服务端状态增删后前端下拉漂移。
from meta.core.job_run_store import (
    RUN_SOURCES as _JOB_RUN_SOURCES,
    RUN_STATUSES as _JOB_RUN_STATUSES,
    TRIGGER_TYPES as _TRIGGER_TYPES,
)
from meta.services.print_repository import (
    RUN_STATUSES as _PRINT_RUN_STATUSES,
    RUN_TRIGGERS as _PRINT_TRIGGERS,
    TEMPLATE_STATUSES as _PRINT_TEMPLATE_STATUSES,
    WATERMARKS as _PRINT_WATERMARKS,
)

logger = logging.getLogger(__name__)

meta_enum_bp = Blueprint("meta_enum", __name__, url_prefix="/api/v2/meta")

# ==================== 权限等级（后端唯一来源） ====================
# 注意：当前授权引擎只使用 none/read/write/admin；manage 为历史枚举，
# 归一工作见 TODO-1（D-1 本轮跳过）。
PERMISSION_LEVELS: List[Dict[str, Any]] = [
    {"value": "none", "label": "无权限", "level": 0},
    {"value": "read", "label": "只读", "level": 1},
    {"value": "write", "label": "可编辑", "level": 2},
    {"value": "admin", "label": "完全管理", "level": 3},
]

# ==================== 动作分组 schema（原前端 permissionConstants.ts） ====================
ACTION_GROUP_SCHEMA: Dict[str, Any] = {
    "group_labels": {"view": "查看", "edit": "编辑", "manage": "管理"},
    "group_i18n_keys": {
        "view": "permission.group.view",
        "edit": "permission.group.edit",
        "manage": "permission.group.manage",
    },
    "group_dependencies": {"manage": ["edit"], "edit": ["view"], "view": []},
    "group_actions_map": {
        "view": ["read", "list"],
        "edit": ["read", "list", "create", "update"],
        "manage": ["read", "list", "create", "update", "delete"],
    },
    "standalone_actions": {
        "export": {"label": "导出", "description": "独立权限，不隐含 read"},
        "import": {"label": "导入", "description": "独立权限，不隐含 create"},
        "assign": {"label": "分配", "description": "关联操作（成员管理）"},
        "unassign": {"label": "取消分配", "description": "关联操作（成员管理）"},
        "associate": {"label": "关联", "description": "关联操作（关系建立）"},
        "dissociate": {"label": "取消关联", "description": "关联操作（关系解除）"},
        "grant": {"label": "授权", "description": "关联操作（权限授予）"},
        "revoke": {"label": "撤销", "description": "关联操作（权限撤销）"},
    },
}

# ==================== yaml 枚举来源 ====================
# name -> (schema 文件, 字段 id)；字段必须带 enum_values
ENUM_SOURCES: Dict[str, tuple] = {
    "audit_action": ("audit_log.yaml", "action"),
    "task_status": ("project_task.yaml", "status"),
    "task_priority": ("project_task.yaml", "priority"),
    "engineering_change_status": ("engineering_change.yaml", "status"),
    "engineering_change_type": ("engineering_change.yaml", "change_type"),
    "change_request_status": ("change_request.yaml", "status"),
}

# ==================== 静态枚举（无 yaml 声明的展示型枚举） ====================
# [UI-Downshift 批次二] 原散落在前端常量表，统一由后端下发；color 复用 _ENUM_COLOR_VALUES 白名单。
# [2026-11-17] value 集合以服务层常量为真源：服务端新增/删除状态时本表只补文案，
#   不会出现「前端下拉有值、服务端不接受」或「服务端有值、前端下拉缺失」。


def _enum_items(
    labels: Dict[str, str],
    allowed_values: Optional[Any] = None,
    colors: Optional[Dict[str, str]] = None,
) -> List[Dict[str, Any]]:
    """按 labels 顺序生成枚举项；allowed_values 给定时以它为值集合真源。

    - allowed_values 中存在但 labels 未覆盖 → 以原值兜底下发 + warning（不阻断）
    - labels 中存在但 allowed_values 不接受 → 跳过 + warning（防止脏选项）
    """
    colors = colors or {}
    allowed = set(allowed_values) if allowed_values is not None else set(labels)
    missing = sorted(allowed - set(labels))
    stale = sorted(set(labels) - allowed)
    if missing:
        logger.warning("[meta/enums] 缺少展示文案的枚举值: %s（按原值下发）", missing)
    if stale:
        logger.warning("[meta/enums] 服务端不接受的枚举值: %s（已跳过）", stale)

    items: List[Dict[str, Any]] = []
    for value, label in labels.items():
        if value not in allowed:
            continue
        item: Dict[str, Any] = {"value": value, "label": label}
        if value in colors:
            item["color"] = colors[value]
        items.append(item)
    for value in missing:
        items.append({"value": value, "label": value})
    return items


_JOB_STATUS_LABELS = {"active": "启用", "paused": "暂停"}
_JOB_STATUS_COLORS = {"active": "success", "paused": "warning"}

_JOB_RUN_STATUS_LABELS = {
    "pending": "排队中",
    "claimed": "已领取",
    "running": "运行中",
    "retrying": "重试中",
    "succeeded": "成功",
    "failed": "失败",
    "cancelled": "已取消",
    "skipped": "已跳过",
    "dead": "已终结",
}
_JOB_RUN_STATUS_COLORS = {
    "pending": "info",
    "claimed": "info",
    "running": "primary",
    "retrying": "warning",
    "succeeded": "success",
    "failed": "danger",
    "cancelled": "info",
    "skipped": "warning",
    "dead": "danger",
}

_TRIGGER_TYPE_LABELS = {"cron": "定时", "interval": "周期", "once": "一次性"}

_RUN_SOURCE_LABELS = {
    "manual": "手动",
    "import": "导入",
    "cron": "定时",
    "interval": "周期",
    "once": "一次性",
    "scheduled": "计划",
}

_PRINT_RUN_STATUS_LABELS = {"running": "进行中", "succeeded": "成功", "failed": "失败"}
_PRINT_RUN_STATUS_COLORS = {"running": "info", "succeeded": "success", "failed": "danger"}

_PRINT_TRIGGER_LABELS = {
    "preview": "预览",
    "print": "打印",
    "download": "下载",
    "batch": "批量",
    "reprint": "重打",
}

_PRINT_WATERMARK_LABELS = {
    "NONE": "无",
    "PREVIEW": "预览",
    "DRAFT": "草稿",
    "REPRINT": "重打",
}

_PRINT_TEMPLATE_STATUS_LABELS = {
    "draft": "草稿",
    "active": "生效",
    "archived": "已归档",
    "stale": "已过期",
}
_PRINT_TEMPLATE_STATUS_COLORS = {
    "draft": "warning",
    "active": "success",
    "archived": "info",
    "stale": "danger",
}

STATIC_ENUMS: Dict[str, List[Dict[str, Any]]] = {
    "job_status": _enum_items(_JOB_STATUS_LABELS, _JOB_STATUS_LABELS.keys(), _JOB_STATUS_COLORS),
    "job_run_status": _enum_items(
        _JOB_RUN_STATUS_LABELS, _JOB_RUN_STATUSES, _JOB_RUN_STATUS_COLORS
    ),
    "trigger_type": _enum_items(_TRIGGER_TYPE_LABELS, _TRIGGER_TYPES),
    "run_source": _enum_items(_RUN_SOURCE_LABELS, _JOB_RUN_SOURCES),
    "print_run_status": _enum_items(
        _PRINT_RUN_STATUS_LABELS, _PRINT_RUN_STATUSES, _PRINT_RUN_STATUS_COLORS
    ),
    "print_trigger": _enum_items(_PRINT_TRIGGER_LABELS, _PRINT_TRIGGERS),
    "print_watermark": _enum_items(_PRINT_WATERMARK_LABELS, _PRINT_WATERMARKS),
    "print_template_status": _enum_items(
        _PRINT_TEMPLATE_STATUS_LABELS,
        _PRINT_TEMPLATE_STATUSES,
        _PRINT_TEMPLATE_STATUS_COLORS,
    ),
    "diff_line_type": [
        {"value": "add", "label": "新增", "color": "success"},
        {"value": "modify", "label": "修改", "color": "primary"},
        {"value": "remove", "label": "移除", "color": "danger"},
    ],
}

# ==================== 权限矩阵 UI 文案（原 permissionConstants.ts 常量表） ====================
UI_LABELS: Dict[str, Any] = {
    "source": {
        "auto": "跟随菜单",
        "include": "单独授予",
        "exclude": "排除",
        "none": "",
        # 矩阵来源明细中的派生来源（后端 sources_detail 下发）
        "derived": "派生",
        "owner_auto": "Owner",
    },
    "section_titles": {
        "actionGroups": "功能权限",
        "detailedPermissions": "详细权限",
        "dataScope": "数据约束",
        "dataScopeHint": "建议为此菜单配置",
    },
    "badge": {
        "capability": "权限",
        "hasDataScope": "有数据范围",
        "denied": "禁止",
    },
}


def _find_field(doc: Any, field_id: str) -> Optional[Dict[str, Any]]:
    """递归查找 yaml 中 id == field_id 的字段定义"""
    if isinstance(doc, dict):
        if doc.get("id") == field_id:
            return doc
        for value in doc.values():
            found = _find_field(value, field_id)
            if found:
                return found
    elif isinstance(doc, list):
        for item in doc:
            found = _find_field(item, field_id)
            if found:
                return found
    return None


def _normalize_enum_values(enum_values: List[Any]) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    for item in enum_values or []:
        if isinstance(item, str):
            items.append({"value": item, "label": item})
            continue
        if not isinstance(item, dict):
            continue
        value = item.get("value", item.get("id"))
        if value is None:
            continue
        entry: Dict[str, Any] = {
            "value": value,
            "label": item.get("label") or item.get("display_name") or value,
        }
        for extra in ("color", "category", "description"):
            if item.get(extra) is not None:
                entry[extra] = item[extra]
        items.append(entry)
    return items


def _load_yaml_enum(filename: str, field_id: str) -> Optional[List[Dict[str, Any]]]:
    doc = _load_schema_yaml(filename)
    field = _find_field(doc, field_id)
    if not field:
        logger.warning("[meta/enums] %s 中未找到字段 %s", filename, field_id)
        return None
    enum_values = field.get("enum_values")
    if not enum_values and field.get("enum_type_id"):
        logger.warning(
            "[meta/enums] %s.%s 使用 enum_type_id=%s，请使用 enum/options 端点",
            filename,
            field_id,
            field.get("enum_type_id"),
        )
        return None
    return _normalize_enum_values(enum_values or [])


def _load_hierarchy_levels() -> List[Dict[str, Any]]:
    """层级枚举：来自 hierarchies.yaml 的 levels（SSOT）"""
    doc = _load_schema_yaml("hierarchies.yaml")
    hierarchies = doc.get("hierarchies", []) if isinstance(doc, dict) else []
    if not hierarchies:
        return []
    target = next((h for h in hierarchies if h.get("id") == "biz_hierarchy"), hierarchies[0])
    items: List[Dict[str, Any]] = []
    for level in target.get("levels", []) or []:
        obj = level.get("object")
        if not obj:
            continue
        items.append(
            {
                "value": obj,
                "label": level.get("display_name") or obj,
                "level": int(level.get("level", len(items))) + 1,
                "parent": level.get("parent_object"),
            }
        )
    return items


def resolve_enum(name: str) -> Optional[List[Dict[str, Any]]]:
    """解析枚举；未知枚举返回 None（fail-closed，不猜）"""
    if name == "permission_level":
        return [dict(item) for item in PERMISSION_LEVELS]
    if name == "hierarchy_level":
        return _load_hierarchy_levels()
    if name in STATIC_ENUMS:
        return [dict(item) for item in STATIC_ENUMS[name]]
    source = ENUM_SOURCES.get(name)
    if source:
        return _load_yaml_enum(*source)
    return None


_ENUM_COLOR_VALUES = {"success", "warning", "danger", "info", "primary"}


def _sanitize_enum_items(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """[T13-1 2026-11-13] 过滤非法 color：不在约定集合内直接丢弃键，不下发未知颜色。"""
    result: List[Dict[str, Any]] = []
    for item in items or []:
        entry = dict(item)
        color = entry.get("color")
        if color is not None and color not in _ENUM_COLOR_VALUES:
            entry.pop("color", None)
        result.append(entry)
    return result


@meta_enum_bp.route("/enums/batch", methods=["GET"])
@login_required
def get_enums_batch():
    """[T13-1 2026-11-13] 批量枚举下发：?names=a,b,c → {a: [items], b: [items]}。

    - 缺 names 参数 → 空对象 {}
    - 未知 name 跳过（不返回 500，也不塞空数组以外的猜测值）
    - 每项沿用单个枚举的 extra 机制（color / category / description），非法 color 丢弃
    """
    raw = request.args.get("names", "") or ""
    names = [n.strip() for n in raw.split(",") if n.strip()]
    result: Dict[str, List[Dict[str, Any]]] = {}
    for name in names:
        try:
            items = resolve_enum(name)
        except Exception as exc:  # noqa: BLE001 —— 单个枚举失败不影响其余
            logger.error("[meta/enums] batch 下发 %s 失败: %s", name, exc)
            continue
        if not items:
            continue
        result[name] = _sanitize_enum_items(items)
    return ok(result)


@meta_enum_bp.route("/enums/<name>", methods=["GET"])
@login_required
def get_enum(name: str):
    try:
        items = resolve_enum(name)
        if items is None:
            return error_response(f"ENUM_NOT_FOUND: {name}", status=404)
        return ok({"name": name, "items": items})
    except Exception as exc:  # noqa: BLE001
        logger.error("[meta/enums] 下发 %s 失败: %s", name, exc)
        return error_response("EVAL_FAILED: enum resolve failed", status=500)


@meta_enum_bp.route("/permission-matrix-schema", methods=["GET"])
@login_required
def get_permission_matrix_schema():
    try:
        payload = dict(ACTION_GROUP_SCHEMA)
        payload.update(
            {
                "action_labels": dict(_ACTION_LABELS),
                "resource_labels": dict(_RESOURCE_TYPE_LABELS),
                "action_columns": _matrix_action_columns(),
                "resource_action_matrix": _build_resource_action_matrix(),
                "action_hints": _build_action_hints(),
                "resource_hierarchy": _build_resource_hierarchy(),
                # [UI-Downshift 批次二] 权限矩阵 UI 文案（原前端 permissionConstants.ts 常量表）
                "ui_labels": dict(UI_LABELS),
            }
        )
        return ok(payload)
    except Exception as exc:  # noqa: BLE001
        logger.error("[meta/permission-matrix-schema] 构建失败: %s", exc)
        return error_response("EVAL_FAILED: matrix schema build failed", status=500)


SELECTION_DEFAULT_LIMIT = 5000
SELECTION_HARD_LIMIT = 100000


@meta_enum_bp.route("/selection-limit", methods=["GET"])
@login_required
def get_selection_limit():
    """[B2-5] 选择数量上限由后端配置下发（忽略 URL 覆盖）。"""
    raw = current_app.config.get("MAX_SELECTION_LIMIT", SELECTION_DEFAULT_LIMIT)
    try:
        limit = int(raw)
    except (TypeError, ValueError):
        limit = SELECTION_DEFAULT_LIMIT
    limit = max(1, min(SELECTION_HARD_LIMIT, limit))

    raw_threshold = current_app.config.get("SELECTION_WARNING_THRESHOLD", 0.8)
    try:
        threshold = float(raw_threshold)
    except (TypeError, ValueError):
        threshold = 0.8

    return ok({
        "max_count": limit,
        "warning_threshold": threshold,
        "hard_limit": SELECTION_HARD_LIMIT,
    })


@meta_enum_bp.route("/permission-meta", methods=["GET"])
@login_required
def get_meta_permission_meta():
    """别名：与 /bo/permission_dimension/meta 共用同一实现（单一来源）"""
    return get_permission_meta()