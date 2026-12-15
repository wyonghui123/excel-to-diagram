#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""audit_hash_chain — 防篡改 hash 链（FR-014）的离线校验 / 补齐入口。

算法与字段口径的唯一真源在 ``meta/core/audit_hash.py``（写入端
``AuditService.log`` 也用它串链），本模块只保留运维职责：

  - ``backfill_chain(conn, start_id)``：把历史**未串链**（row_hash IS NULL）的行
    按 id 顺序补上 prev_hash / row_hash；
  - ``verify_chain(conn, start_id)``：校验链连续性与内容 hash，返回篡改列表。

注意（保留期清理）：``audit_retention_service`` 会删除过期旧行，链头被删后首行
的 prev_hash 不再等于链起点。``verify_chain(start_id=0)`` 以「首条已串链行的
stored prev_hash」为锚（trust-on-first-use），因此头部裁剪不会误报；中部断链
与内容篡改仍能检出。

CLI::

    python -m meta.services.audit_hash_chain verify [--start-id N]
    python -m meta.services.audit_hash_chain backfill [--start-id N]
"""
import argparse
import sqlite3
import sys
from pathlib import Path
from typing import Any, Dict, List

from meta.core.audit_hash import (  # noqa: F401  (HASH_FIELDS 保持对外可导入)
    HASH_FIELDS,
    ZERO_HASH,
    compute_row_hash,
    reset_chain_cache,
)
from meta.core.db_path import get_meta_db_path
from meta.core.repository_support import column_exists

AUDIT_TABLE = 'audit_logs'


def _assert_chain_columns(conn: sqlite3.Connection) -> None:
    """老库（v318 迁移前 / 极简 DDL）没有链列时给出可执行提示，而不是 "no such column"。"""
    missing = [name for name in ('prev_hash', 'row_hash')
               if not column_exists(conn, AUDIT_TABLE, name)]
    if missing:
        raise RuntimeError(
            f'{AUDIT_TABLE} 缺 {"/".join(missing)} 列：先跑 meta/migrations/v318 审计链迁移，'
            '或用新 DDL（meta/scripts/init_database.py）重建库后再 backfill/verify。')


def _last_hash_before(conn: sqlite3.Connection, start_id: int) -> str:
    """start_id 之前最近一条已串链行的 row_hash。"""
    cur = conn.execute(
        f"SELECT row_hash FROM {AUDIT_TABLE} WHERE id < ? AND row_hash IS NOT NULL "
        "ORDER BY id DESC LIMIT 1",
        (start_id,),
    )
    row = cur.fetchone()
    return (row[0] if row and row[0] else ZERO_HASH)


def _rechain_tail(conn: sqlite3.Connection, after_id: int, prev_hash: str,
                  batch: int = 500) -> int:
    """补链后把已串链尾部重新接到新链尾（仅在边界不连续时才重算）。

    历史 NULL 行位于首条已串链行之前时，该已串链行的 ``prev_hash`` 通常从链
    起点算起；前序行补链后会生成新的链尾 hash，此时必须把整个已串链尾部按
    顺序重算 ``prev_hash/row_hash``，否则 verify 会在边界报 ``prev_hash_mismatch``。
    边界已连续时不做任何改写（保留原有校验结果）。
    """
    cur = conn.execute(
        f"SELECT id, prev_hash FROM {AUDIT_TABLE} WHERE id > ? AND row_hash IS NOT NULL "
        "ORDER BY id ASC LIMIT 1",
        (after_id,),
    )
    first = cur.fetchone()
    if first is None or first[1] == prev_hash:
        return 0

    cur = conn.execute(
        f"SELECT id FROM {AUDIT_TABLE} WHERE id > ? AND row_hash IS NOT NULL ORDER BY id ASC",
        (after_id,),
    )
    tail_ids = [r[0] for r in cur.fetchall()]
    processed = 0
    for i in range(0, len(tail_ids), batch):
        ids = tail_ids[i:i + batch]
        placeholders = ','.join('?' for _ in ids)
        cur = conn.execute(
            f"SELECT {', '.join(HASH_FIELDS)}, id FROM {AUDIT_TABLE} "
            f"WHERE id IN ({placeholders}) ORDER BY id ASC",
            ids,
        )
        for row in cur.fetchall():
            rec_id = row[-1]
            record = {field: row[idx] for idx, field in enumerate(HASH_FIELDS)}
            row_prev = prev_hash
            prev_hash = compute_row_hash(prev_hash, record)
            conn.execute(
                f"UPDATE {AUDIT_TABLE} SET prev_hash=?, row_hash=? WHERE id=?",
                (row_prev, prev_hash, rec_id),
            )
            processed += 1
        conn.commit()
    return processed


def backfill_chain(conn: sqlite3.Connection, start_id: int = 0, batch: int = 500) -> int:
    """补齐未串链的历史行（只补第一条已串链行之前的空洞）。

    中部空洞（已串链行之后仍有 NULL 行）无法只补当前行——后续行的 prev_hash
    已经指向更早的哈希，补了反而制造断链。此类情况打印告警并跳过，交由人工
    决定是否全量重建。前序空洞补链后若已串链尾部边界不连续，会按顺序重算
    尾部 hash 保持整链连续。

    Returns:
        实际补链的行数
    """
    _assert_chain_columns(conn)
    cur = conn.execute(
        f"SELECT id FROM {AUDIT_TABLE} WHERE id >= ? AND row_hash IS NULL ORDER BY id ASC",
        (start_id,),
    )
    null_ids = [r[0] for r in cur.fetchall()]
    if not null_ids:
        return 0

    cur = conn.execute(
        f"SELECT MIN(id) FROM {AUDIT_TABLE} WHERE row_hash IS NOT NULL"
    )
    first_hashed = cur.fetchone()[0]

    fillable = [i for i in null_ids if first_hashed is None or i < first_hashed]
    skipped = len(null_ids) - len(fillable)
    if skipped:
        print(f"  [WARN] {skipped} 条空洞位于已串链行之后，本次跳过（需全量重建）")
    if not fillable:
        return 0

    prev_hash = _last_hash_before(conn, fillable[0])
    processed = 0
    for i in range(0, len(fillable), batch):
        ids = fillable[i:i + batch]
        placeholders = ','.join('?' for _ in ids)
        cur = conn.execute(
            f"SELECT {', '.join(HASH_FIELDS)}, id FROM {AUDIT_TABLE} "
            f"WHERE id IN ({placeholders}) ORDER BY id ASC",
            ids,
        )
        for row in cur.fetchall():
            rec_id = row[-1]
            record = {field: row[idx] for idx, field in enumerate(HASH_FIELDS)}
            row_prev = prev_hash
            prev_hash = compute_row_hash(prev_hash, record)
            conn.execute(
                f"UPDATE {AUDIT_TABLE} SET prev_hash=?, row_hash=? WHERE id=?",
                (row_prev, prev_hash, rec_id),
            )
            processed += 1
        conn.commit()
        print(f"  [BACKFILL] {processed}/{len(fillable)} done")
    if first_hashed is not None:
        _rechain_tail(conn, fillable[-1], prev_hash, batch=batch)
    reset_chain_cache()
    return processed


def verify_chain(conn: sqlite3.Connection, start_id: int = 0) -> List[Dict[str, Any]]:
    """校验 hash 链，返回篡改/断链记录（空列表表示通过）。

    规则：
      1. 跳过未串链行（row_hash IS NULL，历史遗留，交给 backfill）；
      2. 已串链行的 prev_hash 必须等于前一条已串链行的 row_hash；
      3. row_hash 必须等于 sha256(prev_hash + payload)。
    """
    _assert_chain_columns(conn)
    cur = conn.execute(
        f"SELECT id, prev_hash, row_hash, {', '.join(HASH_FIELDS)} FROM {AUDIT_TABLE} "
        "WHERE id >= ? ORDER BY id ASC",
        (start_id,),
    )
    rows = cur.fetchall()

    prev_hash = _last_hash_before(conn, start_id) if start_id > 0 else ZERO_HASH
    anchored = start_id > 0
    tampered: List[Dict[str, Any]] = []
    for row in rows:
        rec_id, stored_prev, stored_hash = row[0], row[1], row[2]
        if not stored_hash:
            continue  # 未串链的历史行：不算篡改，由 backfill 处理
        if not anchored:
            # 链头锚定：首条已串链行以自身 prev_hash 为起点（容忍保留期裁剪）
            prev_hash, anchored = stored_prev or ZERO_HASH, True
        record = {field: row[idx + 3] for idx, field in enumerate(HASH_FIELDS)}
        if stored_prev != prev_hash:
            tampered.append({
                'id': rec_id, 'type': 'prev_hash_mismatch',
                'expected': prev_hash, 'actual': stored_prev,
            })
            prev_hash = stored_hash
            continue
        computed = compute_row_hash(prev_hash, record)
        if stored_hash != computed:
            tampered.append({
                'id': rec_id, 'type': 'row_hash_mismatch',
                'expected': computed, 'actual': stored_hash,
            })
        prev_hash = stored_hash
    return tampered


def _connect() -> sqlite3.Connection:
    return sqlite3.connect(str(Path(get_meta_db_path())))


def main(argv: List[str] = None) -> int:
    parser = argparse.ArgumentParser(description='audit_logs hash chain 运维入口')
    parser.add_argument('command', choices=['verify', 'backfill'])
    parser.add_argument('--start-id', type=int, default=0)
    args = parser.parse_args(argv)

    conn = _connect()
    try:
        if args.command == 'backfill':
            print('=== backfill hash chain ===')
            n = backfill_chain(conn, start_id=args.start_id)
            print(f'  补齐 {n} 条')
            return 0

        print('=== verify hash chain ===')
        tampered = verify_chain(conn, start_id=args.start_id)
        if not tampered:
            print('  [OK] chain 完整无篡改')
            return 0
        print(f'  [ALERT] 检测到 {len(tampered)} 条异常:')
        for item in tampered[:20]:
            actual = (item['actual'] or '')[:16]
            print(f"    ID={item['id']} {item['type']}: "
                  f"expected={item['expected'][:16]}... actual={actual}...")
        return 1
    finally:
        conn.close()


if __name__ == '__main__':
    sys.exit(main())
