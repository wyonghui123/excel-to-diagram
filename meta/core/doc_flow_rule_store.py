# -*- coding: utf-8 -*-
"""[单据流 Phase 1 / CD-3] doc_flow_rule 规则注册表（运行时读写 owner）

职责:
- `doc_flow_rule` 物理表的建表兜底 + 启动期幂等 upsert + 租户覆盖读取
- [CD-3 2026-12-19] 元数据声明已收口到 `meta/schemas/doc_flow_rule.yaml`；
  本模块继续持有运行期 DDL 兜底与 status 生命周期/租户覆盖解析，
  元数据声明与运行契约的校验归口 `doc_conversion_contract`
- app.yaml 声明的是**能力**（source_bo/target_bo/pool/方向/约束/hook 列位）→ upsert 管理
- `status`（active/deprecated）是**运行态**（运维停新不禁旧）→ upsert 不覆盖，
  仅 set_rule_status 显式变更（spec §5.2：deprecated 拒新派生、不影响历史边）
- 租户覆盖：tenant_id=0 为平台默认规则；tenant_id>0 为租户覆盖（同 rule_id
  优先租户行，缺失时回退平台默认行）；平台/租户行唯一键 (tenant_id, rule_id)

对应方案: docs/superpowers/specs/2026-09-29-doc-flow-phase1-spec.md §5
          docs/superpowers/specs/2026-09-29-doc-flow-phase2-spec.md §4
          docs/specs/spec-rule-model-evolution-2026-12-18.md §15.15.4 (CD-3)
"""
from __future__ import annotations

import json
import logging
from typing import Any, Dict, List, Optional
from meta.core.coercion import now_iso

logger = logging.getLogger(__name__)

RULE_TABLE_DDL = """
CREATE TABLE IF NOT EXISTS doc_flow_rule (
    tenant_id       INTEGER NOT NULL DEFAULT 0,
    rule_id         TEXT NOT NULL,
    source_bo       TEXT NOT NULL,
    target_bo       TEXT NOT NULL,
    source_qty_field TEXT NOT NULL DEFAULT 'quantity',
    target_qty_field TEXT NOT NULL DEFAULT '',
    pool            TEXT NOT NULL DEFAULT 'default',
    direction       TEXT NOT NULL DEFAULT 'push',
    source_doc_type TEXT NOT NULL DEFAULT '',
    target_doc_type TEXT NOT NULL DEFAULT '',
    source_line_type TEXT NOT NULL DEFAULT '',
    target_line_type TEXT NOT NULL DEFAULT '',
    status          TEXT NOT NULL DEFAULT 'active',
    check_hook      TEXT,
    map_hook        TEXT,
    create_hook     TEXT,
    field_map       TEXT NOT NULL DEFAULT '{}',
    copied_fields   TEXT NOT NULL DEFAULT '[]',
    condition       TEXT NOT NULL DEFAULT '',
    transform       TEXT NOT NULL DEFAULT '{}',
    lookup_ref      TEXT NOT NULL DEFAULT '{}',
    split_key       TEXT NOT NULL DEFAULT '[]',
    merge_key       TEXT NOT NULL DEFAULT '[]',
    merge_strategy  TEXT NOT NULL DEFAULT 'sum',
    target_line_bo  TEXT NOT NULL DEFAULT '',
    head_fk_field   TEXT NOT NULL DEFAULT '',
    display_fields  TEXT NOT NULL DEFAULT '[]',
    selection_conditions TEXT NOT NULL DEFAULT '{}',
    sort_by         TEXT NOT NULL DEFAULT '[]',
    aggregation     TEXT NOT NULL DEFAULT '{}',
    form_services   TEXT NOT NULL DEFAULT '[]',
    base_version    TEXT NOT NULL DEFAULT '',
    base_hash       TEXT NOT NULL DEFAULT '',
    edge_kind       TEXT NOT NULL DEFAULT 'normal',
    reversal_anchor TEXT NOT NULL DEFAULT 'auto',
    idem_key_fields TEXT NOT NULL DEFAULT '[]',
    origin_ref_fields TEXT NOT NULL DEFAULT '{}',
    return_base_field TEXT NOT NULL DEFAULT '',
    created_at      TEXT,
    updated_at      TEXT,
    PRIMARY KEY (tenant_id, rule_id)
)
"""

RULE_TENANT_UNIQUE_INDEX_DDL = (
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_doc_flow_rule_tenant_rule "
    "ON doc_flow_rule(tenant_id, rule_id)"
)

# [Phase 2 §4.2 / CD-3] 存量部署的幂等加列清单（CREATE IF NOT EXISTS 不会给旧表加列）
# 约束：SQLite ALTER TABLE ADD COLUMN 只能追加带默认值的列（null 列除外）。
_ADDED_COLUMNS = (
    ("tenant_id", "INTEGER NOT NULL DEFAULT 0"),
    ("target_qty_field", "TEXT NOT NULL DEFAULT ''"),
    ("direction", "TEXT NOT NULL DEFAULT 'push'"),
    ("source_doc_type", "TEXT NOT NULL DEFAULT ''"),
    ("target_doc_type", "TEXT NOT NULL DEFAULT ''"),
    ("source_line_type", "TEXT NOT NULL DEFAULT ''"),
    ("target_line_type", "TEXT NOT NULL DEFAULT ''"),
    ("field_map", "TEXT NOT NULL DEFAULT '{}'"),
    ("copied_fields", "TEXT NOT NULL DEFAULT '[]'"),
    ("condition", "TEXT NOT NULL DEFAULT ''"),
    ("transform", "TEXT NOT NULL DEFAULT '{}'"),
    ("lookup_ref", "TEXT NOT NULL DEFAULT '{}'"),
    ("split_key", "TEXT NOT NULL DEFAULT '[]'"),
    ("merge_key", "TEXT NOT NULL DEFAULT '[]'"),
    ("merge_strategy", "TEXT NOT NULL DEFAULT 'sum'"),
    ("target_line_bo", "TEXT NOT NULL DEFAULT ''"),
    ("head_fk_field", "TEXT NOT NULL DEFAULT ''"),
    ("display_fields", "TEXT NOT NULL DEFAULT '[]'"),
    ("selection_conditions", "TEXT NOT NULL DEFAULT '{}'"),
    ("sort_by", "TEXT NOT NULL DEFAULT '[]'"),
    ("aggregation", "TEXT NOT NULL DEFAULT '{}'"),
    ("form_services", "TEXT NOT NULL DEFAULT '[]'"),
    ("base_version", "TEXT NOT NULL DEFAULT ''"),
    ("base_hash", "TEXT NOT NULL DEFAULT ''"),
    ("edge_kind", "TEXT NOT NULL DEFAULT 'normal'"),
    ("reversal_anchor", "TEXT NOT NULL DEFAULT 'auto'"),
    ("idem_key_fields", "TEXT NOT NULL DEFAULT '[]'"),
    ("origin_ref_fields", "TEXT NOT NULL DEFAULT '{}'"),
    ("return_base_field", "TEXT NOT NULL DEFAULT ''"),
)

# upsert 覆盖的"声明字段"（status 是运行态，tenant_id 是归属键，均不在更新列）
_UPSERT_DECL_FIELDS = (
    "source_bo", "target_bo", "source_qty_field", "target_qty_field", "pool",
    "direction", "source_doc_type", "target_doc_type",
    "source_line_type", "target_line_type",
    "check_hook", "map_hook", "create_hook",
    "field_map", "copied_fields", "condition", "transform", "lookup_ref",
    "split_key", "merge_key", "merge_strategy", "target_line_bo",
    "head_fk_field", "display_fields",
    "selection_conditions", "sort_by", "aggregation", "form_services",
    "base_version", "base_hash",
    "edge_kind", "reversal_anchor", "idem_key_fields", "origin_ref_fields",
    "return_base_field",
)

RULE_COLUMNS = ("tenant_id", "rule_id") + _UPSERT_DECL_FIELDS + (
    "status", "created_at", "updated_at",
)

_JSON_LIST_COLUMNS = (
    "copied_fields", "split_key", "merge_key", "display_fields", "sort_by",
    "form_services", "idem_key_fields",
)
_JSON_DICT_COLUMNS = (
    "field_map", "transform", "lookup_ref", "selection_conditions",
    "aggregation", "origin_ref_fields",
)

_PLATFORM_TENANT_ID = 0


def _parse_rule_row(row) -> Dict[str, Any]:
    rule = dict(zip(RULE_COLUMNS, row))
    for col in _JSON_DICT_COLUMNS:
        rule[col] = _loads(rule.get(col), {})
    for col in _JSON_LIST_COLUMNS:
        rule[col] = _loads(rule.get(col), [])
    for col in ("base_version", "base_hash", "return_base_field"):
        rule[col] = rule.get(col) or ""
    rule["edge_kind"] = rule.get("edge_kind") or "normal"
    rule["reversal_anchor"] = rule.get("reversal_anchor") or "auto"
    return rule


def _as_json_text(value: Any, default: str) -> str:
    """把声明值( dict/list )序列化为 JSON 文本；已是文本则原样保留。"""
    if value is None or value == "":
        return default
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _loads(text: Any, fallback: Any) -> Any:
    """解析 JSON 文本列；空/非法时回退默认值（不因运维误改崩启动）。"""
    if text is None or text == "":
        return fallback
    if isinstance(text, (dict, list)):
        return text
    try:
        return json.loads(text)
    except (ValueError, TypeError):
        logger.warning("[DocFlow] 规则 JSON 列解析失败，回退默认值: %r", text)
        return fallback


def _ensure_columns(data_source) -> None:
    """存量部署的幂等加列（SQLite: PRAGMA 探测 → ALTER TABLE ADD COLUMN）。"""
    rows = data_source.execute("PRAGMA table_info(doc_flow_rule)").fetchall()
    existing = {row[1] for row in rows}
    for col, ddl in _ADDED_COLUMNS:
        if col not in existing:
            data_source.execute(
                "ALTER TABLE doc_flow_rule ADD COLUMN {0} {1}".format(col, ddl)
            )


def ensure_doc_flow_rule_table(data_source) -> None:
    """在平台库建 doc_flow_rule 表（幂等，启动期调用）。

    建表后追加一次幂等列迁移：Phase 1 时期的旧表不会因 DDL 变更自动加列，
    故此处显式 ALTER（spec §4.2）。
    """
    data_source.execute(RULE_TABLE_DDL)
    _ensure_columns(data_source)
    data_source.execute(RULE_TENANT_UNIQUE_INDEX_DDL)
    # [M4 2026-11-16] 映射码表（lookup_ref 钩子的数据源）同库同入口幂等建表
    from meta.core.doc_flow_lookup_store import ensure_doc_flow_lookup_table
    ensure_doc_flow_lookup_table(data_source)
    # [L25 S4 2026-12-22] 规则版本表由 v673 迁移 DDL 拥有，此处幂等兜底
    from meta.migrations.v673__doc_flow_rule_revision import (
        ensure_table as ensure_revision_table,
    )
    ensure_revision_table(data_source)


def upsert_rules(data_source, rules: List[Dict[str, Any]]) -> int:
    """把应用声明的规则幂等写入平台库（启动期；先例 = _sync_app_permissions 范式）。

    - 已存在 → 只更新声明字段（**不覆盖 status**，见模块 docstring）
    - 新增 → status='active'，补 created_at

    Args:
        data_source: 平台库数据源
        rules: 规则字典列表，键 = RULE_COLUMNS 子集
               （rule_id/source_bo/target_bo 必填；
                source_qty_field/pool/check_hook/map_hook/create_hook 可选）

    Returns:
        处理的规则条数
    """
    now = now_iso()
    # 存量部署 / 手工建表可能缺 Phase 2 列（CREATE IF NOT EXISTS 不补列），
    # 写入前先幂等补齐，避免 "table doc_flow_rule has no column named condition"。
    if not data_source.execute("PRAGMA table_info(doc_flow_rule)").fetchall():
        ensure_doc_flow_rule_table(data_source)
    else:
        _ensure_columns(data_source)
        # 存量旧表可能只有 rule_id 主键（v215 时期）；补齐 (tenant_id, rule_id)
        # 唯一索引，否则下方 ON CONFLICT 无法匹配唯一约束。
        data_source.execute(RULE_TENANT_UNIQUE_INDEX_DDL)
    count = 0
    for rule in rules:
        rule_id = rule["rule_id"]
        try:
            tenant_id = int(rule.get("tenant_id") or 0)
        except (TypeError, ValueError):
            tenant_id = 0
        data_source.execute(
            """INSERT INTO doc_flow_rule
               (tenant_id, rule_id, source_bo, target_bo, source_qty_field,
                target_qty_field, pool, direction,
                source_doc_type, target_doc_type, source_line_type, target_line_type,
                check_hook, map_hook, create_hook,
                field_map, copied_fields, condition, transform, lookup_ref,
                split_key, merge_key, merge_strategy, target_line_bo,
                head_fk_field, display_fields,
                selection_conditions, sort_by, aggregation, form_services,
                base_version, base_hash,
                edge_kind, reversal_anchor, idem_key_fields, origin_ref_fields,
                return_base_field, status, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                       ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)
               ON CONFLICT(tenant_id, rule_id) DO UPDATE SET
                 source_bo = excluded.source_bo,
                 target_bo = excluded.target_bo,
                 source_qty_field = excluded.source_qty_field,
                 target_qty_field = excluded.target_qty_field,
                 pool = excluded.pool,
                 direction = excluded.direction,
                 source_doc_type = excluded.source_doc_type,
                 target_doc_type = excluded.target_doc_type,
                 source_line_type = excluded.source_line_type,
                 target_line_type = excluded.target_line_type,
                 check_hook = excluded.check_hook,
                 map_hook = excluded.map_hook,
                 create_hook = excluded.create_hook,
                 field_map = excluded.field_map,
                 copied_fields = excluded.copied_fields,
                 condition = excluded.condition,
                 transform = excluded.transform,
                 lookup_ref = excluded.lookup_ref,
                 split_key = excluded.split_key,
                 merge_key = excluded.merge_key,
                 merge_strategy = excluded.merge_strategy,
                 target_line_bo = excluded.target_line_bo,
                 head_fk_field = excluded.head_fk_field,
                 display_fields = excluded.display_fields,
                 selection_conditions = excluded.selection_conditions,
                 sort_by = excluded.sort_by,
                 aggregation = excluded.aggregation,
                 form_services = excluded.form_services,
                 base_version = excluded.base_version,
                 base_hash = excluded.base_hash,
                 edge_kind = excluded.edge_kind,
                 reversal_anchor = excluded.reversal_anchor,
                 idem_key_fields = excluded.idem_key_fields,
                 origin_ref_fields = excluded.origin_ref_fields,
                 return_base_field = excluded.return_base_field,
                 updated_at = excluded.updated_at""",
            (
                tenant_id,
                rule_id,
                rule.get("source_bo", ""),
                rule.get("target_bo", ""),
                rule.get("source_qty_field") or "quantity",
                rule.get("target_qty_field") or "",
                rule.get("pool") or "default",
                rule.get("direction") or "push",
                rule.get("source_doc_type") or "",
                rule.get("target_doc_type") or "",
                rule.get("source_line_type") or "",
                rule.get("target_line_type") or "",
                rule.get("check_hook") or None,
                rule.get("map_hook") or None,
                rule.get("create_hook") or None,
                _as_json_text(rule.get("field_map"), "{}"),
                _as_json_text(rule.get("copied_fields"), "[]"),
                rule.get("condition") or "",
                _as_json_text(rule.get("transform"), "{}"),
                _as_json_text(rule.get("lookup_ref"), "{}"),
                _as_json_text(rule.get("split_key"), "[]"),
                _as_json_text(rule.get("merge_key"), "[]"),
                rule.get("merge_strategy") or "sum",
                rule.get("target_line_bo") or "",
                rule.get("head_fk_field") or "",
                _as_json_text(rule.get("display_fields"), "[]"),
                _as_json_text(rule.get("selection_conditions"), "{}"),
                _as_json_text(rule.get("sort_by"), "[]"),
                _as_json_text(rule.get("aggregation"), "{}"),
                _as_json_text(rule.get("form_services"), "[]"),
                str(rule.get("base_version") or ""),
                str(rule.get("base_hash") or ""),
                rule.get("edge_kind") or "normal",
                rule.get("reversal_anchor") or "auto",
                _as_json_text(rule.get("idem_key_fields"), "[]"),
                _as_json_text(rule.get("origin_ref_fields"), "{}"),
                str(rule.get("return_base_field") or ""),
                now, now,
            ),
        )
        count += 1
    return count


def _effective_tenant(tenant_id: Optional[int]) -> int:
    if tenant_id is not None:
        return int(tenant_id)
    try:
        from meta.core.tenant_context import current_tenant_id
        return int(current_tenant_id())
    except Exception:  # noqa: BLE001
        return _PLATFORM_TENANT_ID


def get_rule(data_source, rule_id: str,
             tenant_id: Optional[int] = None) -> Optional[Dict[str, Any]]:
    """按 rule_id 读规则（CD-3：租户覆盖优先，缺失回退平台默认 tenant_id=0）。

    - `field_map` / `split_key` / `merge_key` 等 JSON 列解析为 Python 对象；
    - tenant_id 显式传入时按该租户解析；None 时按当前租户上下文解析，
      并始终允许回退平台默认行（tenant_id=0）。
    """
    tenant = _effective_tenant(tenant_id)
    rows = data_source.execute(
        "SELECT {0} FROM doc_flow_rule WHERE rule_id = ? "
        "AND tenant_id IN (?, ?) "
        "ORDER BY CASE WHEN tenant_id = ? THEN 0 ELSE 1 END LIMIT 1".format(
            ", ".join(RULE_COLUMNS)
        ),
        (rule_id, tenant, _PLATFORM_TENANT_ID, tenant),
    ).fetchall()
    if not rows:
        return None
    return _parse_rule_row(rows[0])


def list_rules(data_source, status: Optional[str] = None,
               tenant_id: Optional[int] = None) -> List[Dict[str, Any]]:
    """只读列出某租户生效的单据流规则（租户覆盖优先，同 rule_id 去重）。

    与 :func:`get_rule` 的字段解析口径一致（JSON 列转对象）。
    """
    tenant = _effective_tenant(tenant_id)
    rows = data_source.execute(
        "SELECT {0} FROM doc_flow_rule WHERE tenant_id IN (?, ?) "
        "ORDER BY rule_id, CASE WHEN tenant_id = ? THEN 0 ELSE 1 END".format(
            ", ".join(RULE_COLUMNS)
        ),
        (tenant, _PLATFORM_TENANT_ID, tenant),
    ).fetchall()
    seen = set()
    rules: List[Dict[str, Any]] = []
    for row in rows:
        rule = _parse_rule_row(row)
        rid = rule.get("rule_id")
        if rid in seen:
            continue
        seen.add(rid)
        if status and rule.get("status") != status:
            continue
        rules.append(rule)
    return rules


def get_scope_rule(data_source, rule_id: str,
                   tenant_id: int = 0) -> Optional[Dict[str, Any]]:
    """按精确租户作用域读规则行（tenant_id=0 平台 / >0 租户覆盖，不做回落）。"""
    rows = data_source.execute(
        "SELECT {0} FROM doc_flow_rule WHERE rule_id = ? AND tenant_id = ? "
        "LIMIT 1".format(", ".join(RULE_COLUMNS)),
        (str(rule_id), int(tenant_id)),
    ).fetchall()
    return _parse_rule_row(rows[0]) if rows else None


def set_rule_status(data_source, rule_id: str, status: str,
                    tenant_id: Optional[int] = None) -> bool:
    """显式变更规则运行态（active/deprecated）；返回是否命中规则行。

    - tenant_id 显式传入时只更新该租户行；
    - 未传时优先更新当前租户覆盖行，否则回退平台默认行（tenant_id=0）。
    deprecated 语义 = 停新不禁旧：新派生被拒，历史边查询不受影响（spec §8.8）。
    """
    if status not in ("active", "deprecated"):
        raise ValueError(f"非法规则状态: {status}（须为 active/deprecated）")
    now = now_iso()
    if tenant_id is not None:
        cursor = data_source.execute(
            "UPDATE doc_flow_rule SET status = ?, updated_at = ? "
            "WHERE rule_id = ? AND tenant_id = ?",
            (status, now, rule_id, int(tenant_id)),
        )
        return bool(getattr(cursor, "rowcount", 0))
    tenant = _effective_tenant(None)
    for target_tenant in (tenant, _PLATFORM_TENANT_ID):
        cursor = data_source.execute(
            "UPDATE doc_flow_rule SET status = ?, updated_at = ? "
            "WHERE rule_id = ? AND tenant_id = ?",
            (status, now, rule_id, target_tenant),
        )
        if getattr(cursor, "rowcount", 0):
            return True
    return False
