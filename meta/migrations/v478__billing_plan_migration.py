"""v478 — 开票计划搬迁（T13 / S2 + S3 兼容视图）

依据:
  docs/specs/spec-oms-supply-chain-unified-architecture-2026-12-06.md
  §6.9（迁移 5 步：建表 → 复制计划 → 原 id 带入 → schedule_id 穿透 → 服务切读）
  §9.2 T13（S2 复制 + 对账；S3 切读写 + 只读兼容视图）

范围:
  · 把 sales_order_schedules(schedule_kind='billing') 全量复制到
    sales_order_billing_plans，**保留原 id**（customer_invoice_lines.schedule_id 不改值）；
  · 幂等：按 id / (tenant_id, order_line_id, plan_no) 判存在，重复执行只补缺；
  · sqlite_sequence 对齐到 MAX(id)，避免后续自增撞号；
  · 只读兼容视图 sales_order_schedules_billing_compat（S3 旧代码过渡一个版本）；
  · 不删除、不改写 sales_order_schedules 旧行（回退 flag 即可恢复旧行为）。

字段映射:
  · line_id            → order_line_id
  · schedule_no        → plan_no
  · promised_date      → due_date（空值兜底当天，满足 NOT NULL）
  · billing_percent / billing_fixed_amount → billing_basis 互斥判定 + 原值
  · billing_amount     = fixed_amount 或 percent/100 × sales_order_lines.net_amount
  · billing_status     none/partial/full → planned/planned/billed；status=cancelled → cancelled
  · billed_amount / created_at / updated_at / tenant_id 原值带入

回滚:
  · 仅当新表没有「旧表之外的新行」时允许；删除复制行并移除视图/触发器；
  · 表本身保留（v477 的空表状态）。

对账（verify）:
  · 旧 billing 行的 id 必须 100% 出现在新表；
  · 共同 id 的 billed_amount 恒等（容差 1e-4）；
  · 指向旧 billing 计划的 customer_invoice_lines.schedule_id 必须 100% 在新表可解析；
  · 视图与 3 个只读触发器存在。
"""
import sqlite3
from pathlib import Path

PLAN_TABLE = 'sales_order_billing_plans'
SCHEDULE_TABLE = 'sales_order_schedules'
INVOICE_LINE_TABLE = 'customer_invoice_lines'
COMPAT_VIEW = 'sales_order_schedules_billing_compat'
EPS = 0.0001

REQUIRED_COLUMNS = (
    'id', 'order_line_id', 'plan_no', 'milestone_code', 'billing_basis',
    'billing_percent', 'billing_fixed_amount', 'billing_amount', 'due_date',
    'billing_status', 'billed_amount', 'created_at', 'updated_at', 'tenant_id',
)

COPY_SQL = """
INSERT INTO sales_order_billing_plans
    (id, order_line_id, plan_no, milestone_code, billing_basis,
     billing_percent, billing_fixed_amount, billing_amount,
     due_date, billing_status, billed_amount,
     created_at, updated_at, tenant_id)
SELECT s.id,
       s.line_id,
       s.schedule_no,
       s.milestone_code,
       CASE WHEN COALESCE(s.billing_percent, 0) = 0
                 AND COALESCE(s.billing_fixed_amount, 0) > 0
            THEN 'fixed_amount' ELSE 'percent' END,
       s.billing_percent,
       s.billing_fixed_amount,
       CASE WHEN COALESCE(s.billing_percent, 0) = 0
                 AND COALESCE(s.billing_fixed_amount, 0) > 0
            THEN s.billing_fixed_amount
            ELSE ROUND(COALESCE(s.billing_percent, 0) / 100.0
                       * COALESCE(l.net_amount, 0), 4) END,
       COALESCE(NULLIF(s.promised_date, ''), date('now')),
       CASE WHEN s.status = 'cancelled' THEN 'cancelled'
            WHEN s.billing_status = 'full' THEN 'billed'
            ELSE 'planned' END,
       COALESCE(s.billed_amount, 0),
       COALESCE(NULLIF(s.created_at, ''), datetime('now')),
       COALESCE(NULLIF(s.updated_at, ''), NULLIF(s.created_at, ''), datetime('now')),
       COALESCE(s.tenant_id, 1)
  FROM sales_order_schedules s
  LEFT JOIN sales_order_lines l ON l.id = s.line_id
 WHERE s.schedule_kind = 'billing'
   AND s.line_id IS NOT NULL
   AND s.schedule_no IS NOT NULL
   AND NOT EXISTS (
        SELECT 1 FROM sales_order_billing_plans p
         WHERE p.id = s.id
            OR (p.tenant_id = COALESCE(s.tenant_id, 1)
                AND p.order_line_id = s.line_id
                AND p.plan_no = s.schedule_no))
"""

COMPAT_VIEW_SQL = """
CREATE VIEW IF NOT EXISTS sales_order_schedules_billing_compat AS
SELECT p.id,
       p.order_line_id AS line_id,
       l.order_id,
       p.plan_no AS schedule_no,
       'billing' AS schedule_kind,
       p.due_date AS promised_date,
       NULL AS promised_qty,
       p.milestone_code,
       p.billing_percent,
       p.billing_fixed_amount,
       p.billed_amount,
       CASE p.billing_status
            WHEN 'billed' THEN 'full'
            WHEN 'cancelled' THEN 'none'
            ELSE 'none' END AS billing_status,
       CASE p.billing_status
            WHEN 'cancelled' THEN 'cancelled'
            ELSE 'planned' END AS status,
       p.created_at,
       p.updated_at,
       p.tenant_id
  FROM sales_order_billing_plans p
  LEFT JOIN sales_order_lines l ON l.id = p.order_line_id
"""

COMPAT_TRIGGERS = (
    ('trg_billing_compat_no_insert', 'INSERT'),
    ('trg_billing_compat_no_update', 'UPDATE'),
    ('trg_billing_compat_no_delete', 'DELETE'),
)


def _trigger_sql(name: str, event: str) -> str:
    # 视图只能挂 INSTEAD OF 触发器；BEFORE 触发器建在视图上会报错。
    return (
        'CREATE TRIGGER IF NOT EXISTS %s INSTEAD OF %s ON %s '
        "BEGIN SELECT RAISE(ABORT, '%s is read-only'); END"
        % (name, event, COMPAT_VIEW, COMPAT_VIEW)
    )


def _table_exists(conn, name: str) -> bool:
    return conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None


def _view_exists(conn, name: str) -> bool:
    return conn.execute(
        "SELECT name FROM sqlite_master WHERE type='view' AND name=?", (name,)
    ).fetchone() is not None


def _trigger_exists(conn, name: str) -> bool:
    return conn.execute(
        "SELECT name FROM sqlite_master WHERE type='trigger' AND name=?",
        (name,)).fetchone() is not None


def _columns(conn, table: str) -> set:
    return {row[1] for row in conn.execute('PRAGMA table_info(%s)' % table)}


def _scalar(conn, sql: str, params=()):
    row = conn.execute(sql, params).fetchone()
    return row[0] if row else None


def _fix_sequence(conn) -> None:
    """显式写入历史 id 后，把 AUTOINCREMENT 序列推到 MAX(id)。"""
    if not _table_exists(conn, 'sqlite_sequence'):
        return
    max_id = _scalar(conn, 'SELECT COALESCE(MAX(id), 0) FROM %s' % PLAN_TABLE) or 0
    row = conn.execute(
        "SELECT seq FROM sqlite_sequence WHERE name=?", (PLAN_TABLE,)).fetchone()
    if row is None:
        if max_id:
            conn.execute(
                'INSERT INTO sqlite_sequence(name, seq) VALUES (?, ?)',
                (PLAN_TABLE, max_id))
    elif (row[0] or 0) < max_id:
        conn.execute(
            'UPDATE sqlite_sequence SET seq = ? WHERE name = ?',
            (max_id, PLAN_TABLE))


def _copy_rows(conn) -> int:
    before = _scalar(conn, 'SELECT COUNT(*) FROM %s' % PLAN_TABLE) or 0
    conn.execute(COPY_SQL)
    after = _scalar(conn, 'SELECT COUNT(*) FROM %s' % PLAN_TABLE) or 0
    return after - before


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v478] DB 不存在: %s' % db_path)
        return False

    print('[v478] 开始: 开票计划搬迁（S2 复制，保留原 id）')
    conn = sqlite3.connect(str(db_path))
    try:
        if not _table_exists(conn, PLAN_TABLE):
            print('[v478] 缺表 %s（请先执行 v477）' % PLAN_TABLE)
            return False
        have = _columns(conn, PLAN_TABLE)
        missing = [col for col in REQUIRED_COLUMNS if col not in have]
        if missing:
            print('[v478] 表结构不完整，缺列: %s' % ', '.join(missing))
            return False

        old_total = _scalar(
            conn,
            "SELECT COUNT(*) FROM sales_order_schedules WHERE schedule_kind='billing'"
        ) or 0
        eligible = _scalar(
            conn,
            "SELECT COUNT(*) FROM sales_order_schedules "
            "WHERE schedule_kind='billing' AND line_id IS NOT NULL "
            "AND schedule_no IS NOT NULL") or 0
        copied = _copy_rows(conn)
        _fix_sequence(conn)
        conn.execute(COMPAT_VIEW_SQL)
        for name, event in COMPAT_TRIGGERS:
            conn.execute(_trigger_sql(name, event))
        conn.commit()

        new_total = _scalar(conn, 'SELECT COUNT(*) FROM %s' % PLAN_TABLE) or 0
        print('  - 旧表 billing 行: %d（可搬迁 %d，跳过空 line_id/plan_no %d）'
              % (old_total, eligible, old_total - eligible))
        print('  - 本次复制: %d；新表累计: %d' % (copied, new_total))
        print('[v478] 迁移提交完成（flag oms_split_billing 仍为 off）')
        return True
    except Exception as exc:
        conn.rollback()
        print('[v478] migrate 失败: %s' % exc)
        raise
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v478 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path))
    try:
        problems = []
        if not _table_exists(conn, PLAN_TABLE):
            print('[v478 verify] FAIL: 缺表 %s' % PLAN_TABLE)
            return False
        have = _columns(conn, PLAN_TABLE)
        problems.extend('缺列 %s.%s' % (PLAN_TABLE, col)
                        for col in REQUIRED_COLUMNS if col not in have)
        if problems:
            print('[v478 verify] FAIL: %s' % '; '.join(problems))
            return False

        old_total = _scalar(
            conn,
            "SELECT COUNT(*) FROM sales_order_schedules WHERE schedule_kind='billing'"
        ) or 0
        eligible = _scalar(
            conn,
            "SELECT COUNT(*) FROM sales_order_schedules "
            "WHERE schedule_kind='billing' AND line_id IS NOT NULL "
            "AND schedule_no IS NOT NULL") or 0
        missing_ids = _scalar(
            conn,
            "SELECT COUNT(*) FROM sales_order_schedules s "
            "WHERE s.schedule_kind='billing' AND s.line_id IS NOT NULL "
            "  AND s.schedule_no IS NOT NULL "
            "  AND NOT EXISTS (SELECT 1 FROM %s p WHERE p.id = s.id)"
            % PLAN_TABLE) or 0
        if missing_ids:
            problems.append('旧 billing 行未复制: %d' % missing_ids)

        billed_diff = _scalar(
            conn,
            "SELECT COUNT(*) FROM sales_order_schedules s "
            "JOIN %s p ON p.id = s.id "
            "WHERE s.schedule_kind='billing' "
            "  AND ABS(COALESCE(s.billed_amount, 0) - COALESCE(p.billed_amount, 0)) > %s"
            % (PLAN_TABLE, EPS)) or 0
        if billed_diff:
            problems.append('billed_amount 不恒等: %d 行' % billed_diff)

        invoice_refs = 0
        unresolved = 0
        if _table_exists(conn, INVOICE_LINE_TABLE):
            invoice_refs = _scalar(
                conn,
                "SELECT COUNT(*) FROM %s cl "
                "WHERE cl.schedule_id IS NOT NULL "
                "  AND EXISTS (SELECT 1 FROM sales_order_schedules s "
                "              WHERE s.id = cl.schedule_id "
                "                AND s.schedule_kind='billing')" % INVOICE_LINE_TABLE
            ) or 0
            unresolved = _scalar(
                conn,
                "SELECT COUNT(*) FROM %s cl "
                "WHERE cl.schedule_id IS NOT NULL "
                "  AND EXISTS (SELECT 1 FROM sales_order_schedules s "
                "              WHERE s.id = cl.schedule_id "
                "                AND s.schedule_kind='billing') "
                "  AND NOT EXISTS (SELECT 1 FROM %s p WHERE p.id = cl.schedule_id)"
                % (INVOICE_LINE_TABLE, PLAN_TABLE)) or 0
            if unresolved:
                problems.append('发票行 schedule_id 无法解析: %d' % unresolved)

        if not _view_exists(conn, COMPAT_VIEW):
            problems.append('缺兼容视图 %s' % COMPAT_VIEW)
        for name, _event in COMPAT_TRIGGERS:
            if not _trigger_exists(conn, name):
                problems.append('缺只读触发器 %s' % name)

        if problems:
            print('[v478 verify] FAIL: %s' % '; '.join(problems))
            return False

        new_total = _scalar(conn, 'SELECT COUNT(*) FROM %s' % PLAN_TABLE) or 0
        print('[v478 verify] OK: 旧 billing %d 行 → 新表 %d 行（可搬迁 %d，未复制 0）'
              % (old_total, new_total, eligible))
        print('  - billed_amount 恒等；发票行 schedule_id 解析 %d/%d'
              % (invoice_refs - unresolved, invoice_refs))
        print('  - 兼容视图 + 3 个只读触发器就位')
        return True
    finally:
        conn.close()


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v478 rollback] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path))
    try:
        if not _table_exists(conn, PLAN_TABLE):
            print('[v478 rollback] 新表不存在，无需回滚')
            return True
        new_only = _scalar(
            conn,
            "SELECT COUNT(*) FROM %s p "
            "WHERE NOT EXISTS (SELECT 1 FROM sales_order_schedules s "
            "                  WHERE s.id = p.id AND s.schedule_kind='billing')"
            % PLAN_TABLE) or 0
        if new_only:
            print('[v478 rollback] 存在 %d 行旧表之外的新数据，拒绝删除（先切回 flag off 并迁移）'
                  % new_only)
            conn.rollback()
            return False
        for name, _event in COMPAT_TRIGGERS:
            conn.execute('DROP TRIGGER IF EXISTS %s' % name)
        if _view_exists(conn, COMPAT_VIEW):
            conn.execute('DROP VIEW %s' % COMPAT_VIEW)
        deleted = conn.execute(
            "DELETE FROM %s WHERE id IN (SELECT id FROM sales_order_schedules "
            "WHERE schedule_kind='billing')" % PLAN_TABLE).rowcount
        conn.commit()
        print('[v478 rollback] 完成：删除复制行 %d，保留空表（v477 状态）' % deleted)
        return True
    except Exception as exc:
        conn.rollback()
        print('[v478 rollback] 失败: %s' % exc)
        raise
    finally:
        conn.close()