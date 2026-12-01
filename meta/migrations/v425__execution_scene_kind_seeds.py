# -*- coding: utf-8 -*-
"""v425 —— 作业内核场景包 kind_code 配置补齐（FR-008 / FR-010）。

依据: docs/specs/spec-platform-layering-execution-kernel-2026-12-01.md
  · FR-008：建任务时校验 doc_ref_type ∈ allowed_doc_ref_types
  · FR-010 / M2.1：确认五场景 kind_code 均有配置（只加配置，不改 Python 分支）
  · M2.3：场景包只允许新增 task_kind_profile 配置，出现新内核分支即评审拒绝

内容:
  1. 补齐五场景中缺失的三类 kind_code（v371 已覆盖 wms_pick / wms_putaway）:
       mes_report（生产报工）、vas_build（VAS 加工）、delivery_pod（交付签收）。
  2. 审计修正: wms_putaway 实际上架来源含入库配送单（transport F1 卸货→上架），
     在 allowed_doc_ref_types 追加 'delivery'，避免服务端校验误杀既有链路。

幂等: 按 (tenant_id=1, kind) 判重；wms_putaway 只在缺失时追加，不重复拼接。
回滚: 仅删除本迁移新增的三行，并把 wms_putaway 的 'delivery' 移除（不动其他行）。
"""
import sqlite3
import sys
from pathlib import Path

MIGRATION_NAME = 'v425__execution_scene_kind_seeds'

PROFILE_TABLE = 'task_kind_profiles'

#: 五场景 kind_code（M2.1 审计口径；v371 + 本迁移共同覆盖）
CANONICAL_KINDS = ('wms_pick', 'wms_putaway', 'mes_report',
                   'vas_build', 'delivery_pod')

#: 本迁移新增的三类 profile
#: (kind, label, category, is_wt_required, transaction_profile, stock_mode,
#:  allowed_doc_ref_types, allowed_group_types, result_profile, phase, enabled)
NEW_PROFILES = (
    ('mes_report', '生产报工', 'process', 0, 'wo_pair', 'any',
     'work_order_operation', 'production_dispatch', 'operation_qty', 'P2', 1),
    ('vas_build', 'VAS 加工', 'process', 0, 'effect_driven', 'any',
     'work_order_operation', 'vas_batch', 'operation_qty', 'P1', 1),
    ('delivery_pod', '交付签收', 'verify', 0, 'none', 'any',
     'delivery', 'service_dispatch', 'acceptance_result', 'P1', 1),
)

#: 上架作业允许来源追加项（审计修正）
PUTAWAY_KIND = 'wms_putaway'
PUTAWAY_ADD_DOC_REF = 'delivery'


def _bootstrap() -> None:
    root = Path(__file__).resolve().parents[2]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))


def _table_exists(conn, name) -> bool:
    return conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None


def _split_doc_refs(raw) -> list:
    return [part.strip() for part in str(raw or '').split(',') if part.strip()]


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v425] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=60)
    try:
        if not _table_exists(conn, PROFILE_TABLE):
            print('[v425] %s 不存在，请先执行 schema 同步' % PROFILE_TABLE)
            return False
        conn.execute('BEGIN IMMEDIATE')

        # 1. 补齐三类场景 kind_code
        for row in NEW_PROFILES:
            (kind, label, category, is_wt, profile, stock_mode,
             doc_refs, groups, result, phase, enabled) = row
            if conn.execute(
                    'SELECT 1 FROM %s WHERE tenant_id = 1 AND kind = ?'
                    % PROFILE_TABLE, (kind,)).fetchone():
                continue
            conn.execute(
                'INSERT INTO %s (kind, label, category, '
                'is_warehouse_task_required, transaction_profile, stock_mode, '
                'allowed_doc_ref_types, allowed_group_types, result_profile, '
                'phase, is_enabled, created_at, tenant_id) '
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'), 1)"
                % PROFILE_TABLE,
                (kind, label, category, is_wt, profile, stock_mode,
                 doc_refs, groups, result, phase, enabled))
            print('    - [NEW] 作业类型 profile %s' % kind)

        # 2. 审计修正上架来源（追加 delivery，幂等）
        hit = conn.execute(
            'SELECT allowed_doc_ref_types FROM %s '
            'WHERE tenant_id = 1 AND kind = ?' % PROFILE_TABLE,
            (PUTAWAY_KIND,)).fetchone()
        if hit is not None:
            doc_refs = _split_doc_refs(hit[0])
            if PUTAWAY_ADD_DOC_REF not in doc_refs:
                doc_refs.append(PUTAWAY_ADD_DOC_REF)
                conn.execute(
                    'UPDATE %s SET allowed_doc_ref_types = ? '
                    'WHERE tenant_id = 1 AND kind = ?' % PROFILE_TABLE,
                    (','.join(doc_refs), PUTAWAY_KIND))
                print('    - [UPDATE] %s.allowed_doc_ref_types += %s'
                      % (PUTAWAY_KIND, PUTAWAY_ADD_DOC_REF))

        conn.commit()
        print('[v425] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v425] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v425 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        ok = True
        if not _table_exists(conn, PROFILE_TABLE):
            print('[v425 verify] FAIL: %s 缺失' % PROFILE_TABLE)
            return False
        actual = {r[0] for r in conn.execute(
            'SELECT kind FROM %s WHERE tenant_id = 1' % PROFILE_TABLE)}
        missing = [kind for kind in CANONICAL_KINDS if kind not in actual]
        if missing:
            print('[v425 verify] FAIL: 五场景 kind 缺失 %s' % missing)
            ok = False
        hit = conn.execute(
            'SELECT allowed_doc_ref_types FROM %s '
            'WHERE tenant_id = 1 AND kind = ?' % PROFILE_TABLE,
            (PUTAWAY_KIND,)).fetchone()
        if hit is not None and PUTAWAY_ADD_DOC_REF not in _split_doc_refs(hit[0]):
            print('[v425 verify] FAIL: %s 未允许 %s'
                  % (PUTAWAY_KIND, PUTAWAY_ADD_DOC_REF))
            ok = False
        print('[v425 verify]', 'PASS' if ok else 'FAIL')
        return ok
    finally:
        conn.close()


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        if not _table_exists(conn, PROFILE_TABLE):
            return True
        conn.execute('BEGIN IMMEDIATE')
        for row in NEW_PROFILES:
            conn.execute(
                'DELETE FROM %s WHERE tenant_id = 1 AND kind = ?'
                % PROFILE_TABLE, (row[0],))
        hit = conn.execute(
            'SELECT allowed_doc_ref_types FROM %s '
            'WHERE tenant_id = 1 AND kind = ?' % PROFILE_TABLE,
            (PUTAWAY_KIND,)).fetchone()
        if hit is not None:
            doc_refs = [t for t in _split_doc_refs(hit[0])
                        if t != PUTAWAY_ADD_DOC_REF]
            conn.execute(
                'UPDATE %s SET allowed_doc_ref_types = ? '
                'WHERE tenant_id = 1 AND kind = ?' % PROFILE_TABLE,
                (','.join(doc_refs), PUTAWAY_KIND))
        conn.commit()
        print('[v425] 回滚完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v425] 回滚失败: %s' % exc)
        return False
    finally:
        conn.close()