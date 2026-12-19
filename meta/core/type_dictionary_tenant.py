# -*- coding: utf-8 -*-
"""[CD-2 2026-12-19] 类型字典（type_definitions）租户化 owner helper。

唯一 owner 职责：
  · 平台标准模板/基线（tenant_id = 0）与租户副本（tenant_id > 0）之间的幂等复制；
  · 同租户内引用归一：default_type_id / reversal_type_id 必须落在同租户同
    (scope_bo, level, code) 行；number_sequence_id 必须绑定同租户同 code 序列；
  · 向迁移 / 初始化 / 守卫服务提供同一套语义，禁止各处手写第二套复制逻辑。

设计口径（spec-rule-model-evolution §15.15.4 / CD-2）：
  · 一张 type_definitions 表承载全部租户；document_type / line_type 只是
    level 切片视图，不建第二套类型表；
  · 唯一键 = (tenant_id, scope_bo, level, code)；平台模板与租户字典可同码共存；
  · 复制只插缺省字段，不覆盖租户已改行（保留客户修改）；重复执行幂等；
  · 跨租户的主键引用不得保留：default_type_id / reversal_type_id 按同租户
    编码重映射，目标缺失则置 NULL；number_sequence_id 按同租户序列 code 重映射，
    缺失则置 NULL。
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

#: 平台标准模板/基线行的租户 ID（tenant_id = 0 为平台层，不可登录）
PLATFORM_TEMPLATE_TENANT_ID = 0

#: 跨租户复制时携带的业务列（排除主键 id / tenant_id / uid / 审计人列）
COPY_COLUMNS: Tuple[str, ...] = (
    "code", "name", "scope_bo", "level", "document_category", "document_role",
    "direction", "reversal_type_id", "is_default", "default_type_id",
    "number_sequence_id", "line_category", "delivery_relevant",
    "milestone_flow", "asn_required", "pod_required", "rejection_enabled",
    "carrier_required", "putaway_required", "transit_mode",
    "transit_location_id", "transit_org_id", "transit_overdue_days",
    "tolerance_qty", "tolerance_pct", "backorder_policy",
    "claim_window_days", "status", "description", "created_at",
)

#: 复制时先置空、第二阶段再按同租户编码重映射的引用列
_DEFERRED_REFS = ("default_type_id", "reversal_type_id", "number_sequence_id")

#: 逻辑键（唯一键去掉 tenant_id）
_LOGIC_KEY = ("scope_bo", "level", "code")


def _fetch_rows(data_source: Any, sql: str, params: Sequence[Any] = ()) -> List[Dict[str, Any]]:
    """执行 SELECT 并统一返回 dict 行（兼容 sqlite3.Connection / DataSource）。"""
    query = getattr(data_source, "query", None)
    if callable(query):
        try:
            rows = query(sql, list(params))
            if rows is not None:
                return [dict(row) if not isinstance(row, dict) else row for row in rows]
        except Exception:  # noqa: BLE001 - 回退 DB-API 路径
            pass
    cursor = data_source.execute(sql, tuple(params))
    rows = cursor.fetchall()
    if not rows:
        return []
    if isinstance(rows[0], dict):
        return [dict(row) for row in rows]
    description = getattr(cursor, "description", None) or ()
    columns = [item[0] for item in description]
    if not columns:
        return [dict(row) for row in rows]
    return [dict(zip(columns, row)) for row in rows]


def _exec(data_source: Any, sql: str, params: Sequence[Any] = ()) -> Any:
    return data_source.execute(sql, tuple(params))


def _table_columns(data_source: Any, table: str) -> set:
    """尽量探测物理列集合；非 SQLite / 无探测能力时回退 COPY_COLUMNS。"""
    try:
        rows = _fetch_rows(data_source, "PRAGMA table_info({0})".format(table))
        columns = {str(row.get("name")) for row in rows if row.get("name")}
        if columns:
            return columns
    except Exception:  # noqa: BLE001 - 非 SQLite / 最小桩数据源
        pass
    return set(COPY_COLUMNS)


def _number_sequence_exists(data_source: Any) -> bool:
    try:
        rows = _fetch_rows(
            data_source,
            "SELECT name FROM sqlite_master WHERE type='table' AND name='number_sequences'",
        )
        return bool(rows)
    except Exception:  # noqa: BLE001
        try:
            _fetch_rows(data_source, "SELECT 1 FROM number_sequences WHERE 1=0")
            return True
        except Exception:  # noqa: BLE001
            return False


def _sequence_code_map(data_source: Any, tenant_id: int) -> Dict[int, str]:
    """租户内 number_sequences: id -> code（跨租户重绑用）。"""
    if not _number_sequence_exists(data_source):
        return {}
    rows = _fetch_rows(
        data_source,
        "SELECT id, code FROM number_sequences WHERE tenant_id = ?",
        (tenant_id,),
    )
    return {int(row["id"]): str(row.get("code") or "") for row in rows}


def _sequence_id_by_code(data_source: Any, tenant_id: int) -> Dict[str, int]:
    return {code: seq_id for seq_id, code in _sequence_code_map(data_source, tenant_id).items() if code}


def _select_types(data_source: Any, tenant_id: int) -> List[Dict[str, Any]]:
    columns = _table_columns(data_source, "type_definitions")
    wanted = ["id", "tenant_id"] + [col for col in COPY_COLUMNS if col in columns]
    sql = "SELECT {0} FROM type_definitions WHERE tenant_id = ? ORDER BY id".format(
        ", ".join(wanted))
    return _fetch_rows(data_source, sql, (int(tenant_id),))


def _copy_row(data_source: Any, row: Dict[str, Any], target_tenant_id: int,
              columns: set) -> None:
    cols = ["tenant_id"] + [col for col in COPY_COLUMNS if col in columns and col in row]
    vals: List[Any] = [int(target_tenant_id)]
    for col in cols[1:]:
        if col in _DEFERRED_REFS:
            vals.append(None)
        else:
            vals.append(row.get(col))
    _exec(
        data_source,
        "INSERT INTO type_definitions ({0}) VALUES ({1})".format(
            ", ".join(cols), ", ".join("?" for _ in cols)),
        vals,
    )


def _index_by_logic_key(rows: Iterable[Dict[str, Any]]) -> Dict[Tuple[str, str, str], Dict[str, Any]]:
    mapping: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
    for row in rows:
        key = (str(row.get("scope_bo") or ""), str(row.get("level") or ""),
               str(row.get("code") or ""))
        mapping.setdefault(key, row)
    return mapping


def normalize_tenant_references(data_source: Any,
                                tenant_id: Optional[int] = None) -> Dict[str, int]:
    """同租户引用归一（迁移回填 / 复制后修复）。

    · default_type_id / reversal_type_id：跨租户或悬空时按同租户同
      (scope_bo, level, code) 重映射；目标不存在置 NULL；
    · number_sequence_id：跨租户或悬空时按同租户同 code 序列重映射；目标不存在置 NULL。

    ``tenant_id`` 为 None 时归一全部租户。返回 {'checked', 'repaired'}。
    """
    columns = _table_columns(data_source, "type_definitions")
    if tenant_id is None:
        rows = _fetch_rows(data_source, "SELECT id, tenant_id FROM type_definitions ORDER BY id")
        tenant_ids = sorted({int(row.get("tenant_id") or 0) for row in rows})
    else:
        tenant_ids = [int(tenant_id)]
    checked = 0
    repaired = 0
    for tid in tenant_ids:
        rows = _select_types(data_source, tid)
        by_id = {int(row["id"]): row for row in rows}
        by_key = _index_by_logic_key(rows)
        seq_by_id = _sequence_code_map(data_source, tid)
        seq_id_by_code = _sequence_id_by_code(data_source, tid)
        checked += len(rows)
        for row in rows:
            updates: Dict[str, Any] = {}
            for ref_col in ("default_type_id", "reversal_type_id"):
                ref_id = row.get(ref_col)
                if ref_id is None:
                    continue
                ref_row = by_id.get(int(ref_id))
                if ref_row is not None:
                    continue
                # 跨租户 / 悬空：先按同库任意租户行取编码，再在同租户重映射
                foreign_rows = _fetch_rows(
                    data_source,
                    "SELECT scope_bo, level, code FROM type_definitions WHERE id = ?",
                    (int(ref_id),),
                )
                mapped_id = None
                if foreign_rows:
                    foreign = foreign_rows[0]
                    key = (str(foreign.get("scope_bo") or ""),
                           str(foreign.get("level") or ""),
                           str(foreign.get("code") or ""))
                    target = by_key.get(key)
                    if target is not None and int(target["id"]) != int(row["id"]):
                        mapped_id = int(target["id"])
                updates[ref_col] = mapped_id
            seq_id = row.get("number_sequence_id")
            if seq_id is not None and int(seq_id) not in seq_by_id:
                foreign_seq = _fetch_rows(
                    data_source,
                    "SELECT code FROM number_sequences WHERE id = ?",
                    (int(seq_id),),
                ) if _number_sequence_exists(data_source) else []
                mapped_seq = None
                if foreign_seq:
                    code = str(foreign_seq[0].get("code") or "")
                    if code and code in seq_id_by_code:
                        mapped_seq = seq_id_by_code[code]
                updates["number_sequence_id"] = mapped_seq
            if updates:
                set_clause = ", ".join("{0} = ?".format(col) for col in updates)
                _exec(
                    data_source,
                    "UPDATE type_definitions SET {0} WHERE id = ? AND tenant_id = ?".format(
                        set_clause),
                    list(updates.values()) + [int(row["id"]), tid],
                )
                repaired += 1
    return {"checked": checked, "repaired": repaired}


def promote_platform_templates(data_source: Any,
                               source_tenant_id: int = 1) -> Dict[str, int]:
    """把来源租户的类型字典幂等提升为平台标准模板（tenant_id=0 基线）。

    - 同 (scope_bo, level, code) 已存在平台模板则跳过（不覆盖基线）；
    - 平台模板不绑定任何租户的 number_sequence_id（置 NULL），
      default_type_id / reversal_type_id 在平台层内按同编码重映射；
    - 重复调用幂等。返回 {'inserted', 'skipped', 'linked'}。
    """
    platform = PLATFORM_TEMPLATE_TENANT_ID
    columns = _table_columns(data_source, "type_definitions")
    source_rows = _select_types(data_source, int(source_tenant_id))
    source_rows = [dict(row, source_tenant_id=int(source_tenant_id)) for row in source_rows]
    platform_rows = _select_types(data_source, platform)
    platform_by_key = _index_by_logic_key(platform_rows)

    inserted = 0
    skipped = 0
    for row in source_rows:
        key = (str(row.get("scope_bo") or ""), str(row.get("level") or ""),
               str(row.get("code") or ""))
        if key in platform_by_key:
            skipped += 1
            continue
        _copy_row(data_source, row, platform, columns)
        inserted += 1

    # 第二轮：平台层内部重映射 default_type_id / reversal_type_id
    platform_rows = _select_types(data_source, platform)
    platform_by_key = _index_by_logic_key(platform_rows)
    platform_by_id = {int(row["id"]): row for row in platform_rows}
    # 来源行按编码映射到平台行（来源 id → 来源编码 → 平台行）
    target_by_source_id: Dict[int, Dict[str, Any]] = {}
    for row in source_rows:
        key = (str(row.get("scope_bo") or ""), str(row.get("level") or ""),
               str(row.get("code") or ""))
        target = platform_by_key.get(key)
        if target is not None:
            target_by_source_id[int(row["id"])] = target

    linked = 0
    for src in source_rows:
        target = target_by_source_id.get(int(src["id"]))
        if target is None:
            continue
        updates: Dict[str, Any] = {}
        for ref_col in ("default_type_id", "reversal_type_id"):
            src_ref = src.get(ref_col)
            if src_ref is None:
                continue
            mapped = target_by_source_id.get(int(src_ref))
            if mapped is not None and int(mapped["id"]) != int(target["id"]):
                updates[ref_col] = int(mapped["id"])
        if updates:
            set_clause = ", ".join("{0} = ?".format(col) for col in updates)
            _exec(
                data_source,
                "UPDATE type_definitions SET {0} WHERE id = ? AND tenant_id = ?".format(
                    set_clause),
                list(updates.values()) + [int(target["id"]), platform],
            )
            linked += 1
    return {"inserted": inserted, "skipped": skipped, "linked": linked}


def copy_platform_templates_to_tenant(
        data_source: Any,
        tenant_id: int,
        sequence_bindings: Optional[Dict[Tuple[str, str, str], str]] = None) -> Dict[str, int]:
    """租户开通/初始化：把平台标准模板（tenant_id=0）幂等复制到目标租户。

    - 目标租户已存在同 (scope_bo, level, code) 行时跳过（保留客户修改）；
    - default_type_id / reversal_type_id 重映射到目标租户同编码行；
    - number_sequence_id：优先用 sequence_bindings 按逻辑键映射到目标租户
      同 code 序列；未提供时尝试同 code 序列；目标序列缺失则置 NULL
      （绝不保留平台/其他租户的序列主键）；
    - 重复调用幂等。返回 {'inserted', 'skipped', 'linked'}。
    """
    target_tenant = int(tenant_id)
    if target_tenant <= 0:
        raise ValueError("目标租户必须 > 0（tenant_id=0 是平台模板层）")
    source_tenant = PLATFORM_TEMPLATE_TENANT_ID
    columns = _table_columns(data_source, "type_definitions")
    source_rows = _select_types(data_source, source_tenant)
    source_by_key = _index_by_logic_key(source_rows)
    target_rows = _select_types(data_source, target_tenant)
    target_by_key = _index_by_logic_key(target_rows)

    inserted = 0
    skipped = 0
    for row in source_rows:
        key = (str(row.get("scope_bo") or ""), str(row.get("level") or ""),
               str(row.get("code") or ""))
        if key in target_by_key:
            skipped += 1
            continue
        _copy_row(data_source, row, target_tenant, columns)
        inserted += 1

    # 第二轮：引用重映射（只处理本次/既有平台编码对应的目标行，不覆盖已存在的租户引用）
    target_rows = _select_types(data_source, target_tenant)
    target_by_key = _index_by_logic_key(target_rows)
    seq_id_by_code = _sequence_id_by_code(data_source, target_tenant)
    bindings = dict(sequence_bindings or {})
    linked = 0
    for key, src in source_by_key.items():
        target = target_by_key.get(key)
        if target is None:
            continue
        updates: Dict[str, Any] = {}
        for ref_col in ("default_type_id", "reversal_type_id"):
            src_ref = src.get(ref_col)
            if src_ref is None:
                continue
            src_ref_row = next(
                (row for row in source_rows if int(row["id"]) == int(src_ref)), None)
            if src_ref_row is None:
                continue
            ref_key = (str(src_ref_row.get("scope_bo") or ""),
                       str(src_ref_row.get("level") or ""),
                       str(src_ref_row.get("code") or ""))
            target_ref = target_by_key.get(ref_key)
            if target_ref is not None and int(target_ref["id"]) != int(target["id"]):
                updates[ref_col] = int(target_ref["id"])
        if "number_sequence_id" in columns and key in bindings:
            seq_code = bindings.get(key)
            if seq_code and seq_code in seq_id_by_code:
                updates["number_sequence_id"] = seq_id_by_code[seq_code]
            else:
                updates["number_sequence_id"] = None
        if updates:
            set_clause = ", ".join("{0} = ?".format(col) for col in updates)
            _exec(
                data_source,
                "UPDATE type_definitions SET {0} WHERE id = ? AND tenant_id = ?".format(
                    set_clause),
                list(updates.values()) + [int(target["id"]), target_tenant],
            )
            linked += 1
    return {"inserted": inserted, "skipped": skipped, "linked": linked}
