# -*- coding: utf-8 -*-
"""v516 —— 假勤台账批号核销（H11）。

依据: docs/specs/spec-hcm-attendance-leave-2026-12-10.md §12.10 H11

问题（无批号 ⇒ 无法回答「这笔扣的是哪一批」）：
  · 台账只有 GRANT / USE / EXPIRE 行，余额靠读时 SUM；到期只能按「当年授予总量 −
    已过期总量」估算，跨年多批（年度应计 + 结转 + 调整）时分不清哪批先到期；
  · 同一天同一员工/计划的两笔 GRANT（年度应计 + 结转）会撞 7 列幂等键。

做法:
  ① `absence_ledgers.batch_id`（0 = 池化/无批号）：
     - GRANT 行 `batch_id = 自身 id` —— **授予行即批号**，批次天然唯一；
     - USE / EXPIRE / ENCASH / REVERSE 行记录核销的批次；
  ② 幂等键追加 `batch_id`：一次请假按 FEFO 跨批核销可产生多行 USE 而不撞键；
  ③ 历史回填（确定性重放，按 employee/plan/effective_date/id 顺序）：
     - 消费行 FEFO 分配批次（expire_date 升序、无到期日排后；再按 effective_date、id）；
     - 单行跨批时拆分：原行保留首块，其余块克隆新行（数量、来源、备注逐字保留）；
     - REVERSE 按原申请已核销批次 **LIFO 回补**（取消请求只回补它扣过的批次）；
     - 跨批不足的部分记 `batch_id=0`（池化，保留 negative_limit 语义）；
  ④ 对账：每个批次剩余 ≥ 0、`batch_id>0` 必须指向真实 GRANT、逐员工/计划余额不变。

幂等: 加列前查 PRAGMA；回填条件 = 存在 `event_type='GRANT' AND batch_id=0` 的遗留行；
     索引 DROP/CREATE 可重复执行。
回滚: 删除新索引并重建旧 7 列索引；列按 SQLite 能力保留（batch_id 回填不可逆，无害）。
"""
import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v516__hcm_absence_ledger_batch'

TABLE = 'absence_ledgers'
INDEX = 'uq_absence_ledgers_source_event'
BATCH_INDEX = 'idx_absence_ledgers_batch'
OLD_INDEX_COLUMNS = ['tenant_id', 'source_type', 'source_id', 'event_type',
                     'employee_id', 'plan_id', 'effective_date']
NEW_INDEX_COLUMNS = OLD_INDEX_COLUMNS + ['batch_id']
CONSUME_TYPES = ('USE', 'EXPIRE', 'ENCASH', 'REVERSE')
_EPS = 1e-9

_UNIQUE_DDL = (
    'CREATE UNIQUE INDEX IF NOT EXISTS {0} ON {1} ({2})'.format(
        INDEX, TABLE, ', '.join(NEW_INDEX_COLUMNS)))

_COLUMNS_FOR_CLONE = (
    'tenant_id', 'employee_id', 'plan_id', 'event_type', 'quantity', 'unit',
    'effective_date', 'expire_date', 'source_type', 'source_id', 'batch_id',
    'remark', 'org_id')


def _has_table(conn, name):
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", [name]).fetchone())


def _columns(conn, table):
    return [row[1] for row in conn.execute('PRAGMA table_info(%s)' % table).fetchall()]


def _index_columns(conn, index):
    return [row[2] for row in conn.execute(
        'PRAGMA index_info(%s)' % index).fetchall()]


def _signed_totals(conn):
    """逐 (tenant, employee, plan) 的有符号余额快照，用于回填前后不变式校验。"""
    sql = (
        'SELECT tenant_id, employee_id, plan_id, '
        "COALESCE(SUM(CASE event_type WHEN 'GRANT' THEN quantity "
        "WHEN 'USE' THEN -quantity WHEN 'EXPIRE' THEN -quantity "
        "WHEN 'REVERSE' THEN -quantity WHEN 'ENCASH' THEN -quantity "
        'ELSE quantity END), 0) FROM %s GROUP BY tenant_id, employee_id, plan_id'
        % TABLE)
    return {(row[0], row[1], row[2]): round(float(row[3]), 4)
            for row in conn.execute(sql).fetchall()}


def _open_batches(conn, tenant_id, employee_id, plan_id, as_of):
    """FEFO 顺序的可用批次：到期日近的先核销，无到期日最后。"""
    sql = (
        'SELECT g.id, g.quantity - COALESCE(('
        '  SELECT SUM(l.quantity) FROM {0} l WHERE l.batch_id=g.id '
        "  AND l.event_type IN ('USE','EXPIRE','ENCASH','REVERSE')), 0) AS remaining "
        "FROM {0} g WHERE g.tenant_id=? AND g.employee_id=? AND g.plan_id=? "
        "AND g.event_type='GRANT' AND g.batch_id=g.id "
        'AND (g.effective_date IS NULL OR g.effective_date <= ?) '
        'ORDER BY g.expire_date IS NULL, g.expire_date, g.effective_date, g.id'
    ).format(TABLE)
    rows = conn.execute(sql, (tenant_id, employee_id, plan_id, as_of)).fetchall()
    return [(int(row[0]), float(row[1] or 0)) for row in rows
            if float(row[1] or 0) > _EPS]


def _allocate_fefo(conn, row, amount):
    """把 amount 按 FEFO 分配到批次；返回 [(batch_id, quantity)]，不足部分 batch_id=0。"""
    chunks = []
    left = round(float(amount), 4)
    for batch_id, remaining in _open_batches(
            conn, row['tenant_id'], row['employee_id'], row['plan_id'],
            row['effective_date']):
        if left <= _EPS:
            break
        take = round(min(remaining, left), 4)
        if take <= _EPS:
            continue
        chunks.append((batch_id, take))
        left = round(left - take, 4)
    if left > _EPS:
        chunks.append((0, left))
    return chunks


def _allocate_reverse(conn, row, amount):
    """REVERSE 回补原申请核销过的批次（LIFO：最后扣的先回补）。"""
    sql = (
        "SELECT batch_id, COALESCE(SUM(quantity), 0) AS used, MAX(id) AS last_id "
        "FROM {0} WHERE tenant_id=? AND source_type=? AND source_id=? "
        "AND event_type='USE' AND batch_id>0 GROUP BY batch_id ORDER BY last_id DESC"
    ).format(TABLE)
    used_rows = conn.execute(
        sql, (row['tenant_id'], row['source_type'], row['source_id'])).fetchall()
    if not used_rows:
        return [(0, round(float(amount), 4))]
    restored_rows = conn.execute(
        'SELECT batch_id, COALESCE(SUM(-quantity), 0) FROM {0} '
        "WHERE tenant_id=? AND source_type=? AND source_id=? "
        "AND event_type='REVERSE' AND batch_id>0 GROUP BY batch_id".format(TABLE),
        (row['tenant_id'], row['source_type'], row['source_id'])).fetchall()
    restored = {int(r[0]): float(r[1] or 0) for r in restored_rows}

    chunks = []
    left = round(float(amount), 4)
    for batch_id, used, _last_id in used_rows:
        if left <= _EPS:
            break
        delta = round(float(used or 0) - restored.get(int(batch_id), 0.0), 4)
        if delta <= _EPS:
            continue
        take = round(min(delta, left), 4)
        chunks.append((int(batch_id), take))
        left = round(left - take, 4)
    if left > _EPS:
        chunks.append((0, left))
    return chunks


def _apply_chunks(conn, row, chunks):
    """把分配结果写回台账：单块直接改 batch_id，多块拆分克隆行。

    REVERSE 的 quantity 为负（回补），拆分时必须保持符号，否则有符号余额会被改写。
    """
    sign = -1 if row['event_type'] == 'REVERSE' else 1
    first_batch, first_qty = chunks[0]
    if len(chunks) == 1:
        conn.execute('UPDATE %s SET batch_id=? WHERE id=?' % TABLE,
                     (first_batch, row['id']))
        return 0
    conn.execute('UPDATE %s SET batch_id=?, quantity=? WHERE id=?' % TABLE,
                 (first_batch, round(sign * first_qty, 4), row['id']))
    placeholders = ', '.join('?' for _ in _COLUMNS_FOR_CLONE)
    for batch_id, qty in chunks[1:]:
        values = []
        for column in _COLUMNS_FOR_CLONE:
            if column == 'batch_id':
                values.append(batch_id)
            elif column == 'quantity':
                values.append(round(sign * qty, 4))
            else:
                values.append(row[column])
        conn.execute('INSERT INTO %s (%s) VALUES (%s)'
                     % (TABLE, ', '.join(_COLUMNS_FOR_CLONE), placeholders), values)
    return len(chunks) - 1


def _backfill(conn):
    """GRANT 自批次 + 消费行 FEFO 重放（含拆分）。"""
    conn.execute("UPDATE %s SET batch_id=id WHERE event_type='GRANT'" % TABLE)
    rows = conn.execute(
        'SELECT id, {0} FROM {1} WHERE event_type IN '
        "('USE','EXPIRE','ENCASH','REVERSE') AND batch_id=0 "
        'ORDER BY employee_id, plan_id, effective_date, id'.format(
            ', '.join(_COLUMNS_FOR_CLONE), TABLE)).fetchall()
    split_count = 0
    for raw in rows:
        row = dict(zip(('id',) + _COLUMNS_FOR_CLONE, raw))
        amount = abs(float(row['quantity'] or 0))
        if amount <= _EPS:
            continue
        if row['event_type'] == 'REVERSE':
            chunks = _allocate_reverse(conn, row, amount)
        else:
            chunks = _allocate_fefo(conn, row, amount)
        split_count += _apply_chunks(conn, row, chunks)
    return len(rows), split_count


def _reconcile(conn):
    """对账：批次剩余 ≥ 0、batch_id 必须指向真实 GRANT。"""
    sql = (
        'SELECT g.id, g.quantity - COALESCE(('
        '  SELECT SUM(l.quantity) FROM {0} l WHERE l.batch_id=g.id '
        "  AND l.event_type IN ('USE','EXPIRE','ENCASH','REVERSE')), 0) AS remaining "
        "FROM {0} g WHERE g.event_type='GRANT'".format(TABLE))
    negative = [(row[0], round(float(row[1]), 4)) for row in conn.execute(sql)
                if float(row[1]) < -1e-6]
    if negative:
        raise RuntimeError('[v516] 批次剩余量为负，需人工裁决: %s' % negative[:5])
    orphan = conn.execute(
        'SELECT COUNT(*) FROM {0} l WHERE l.batch_id>0 AND NOT EXISTS '
        "(SELECT 1 FROM {0} g WHERE g.id=l.batch_id AND g.event_type='GRANT')"
        .format(TABLE)).fetchone()[0]
    if orphan:
        raise RuntimeError('[v516] batch_id 指向非 GRANT 行: %s 条' % orphan)


def migrate(db_path, skip_backup=False):
    # skip_backup: MigrationRunner 已统一备份，迁移内部不再重复备份
    path = Path(db_path)
    conn = sqlite3.connect(str(path), timeout=30)
    try:
        print('[v516] 开始: 台账批号核销')
        if not _has_table(conn, TABLE):
            print('[v516] [SKIP] %s 不存在' % TABLE)
            return True
        conn.execute('BEGIN')

        if 'batch_id' not in _columns(conn, TABLE):
            conn.execute('ALTER TABLE %s ADD COLUMN batch_id INTEGER NOT NULL DEFAULT 0'
                         % TABLE)
            print('[v516] + %s.batch_id' % TABLE)

        # 拆分行会与旧 7 列幂等键冲突，先撤旧键再回填
        conn.execute('DROP INDEX IF EXISTS %s' % INDEX)

        before = _signed_totals(conn)
        if conn.execute(
                "SELECT 1 FROM {0} WHERE event_type='GRANT' AND batch_id=0 LIMIT 1"
                .format(TABLE)).fetchone():
            total, split_count = _backfill(conn)
            print('[v516] 回填消费行 %s 条，拆分新增 %s 条' % (total, split_count))
        else:
            print('[v516] [SKIP] 无遗留消费行需回填')

        _reconcile(conn)
        after = _signed_totals(conn)
        if before != after:
            raise RuntimeError('[v516] 回填改变了余额，需人工裁决')

        conn.execute(_UNIQUE_DDL)
        conn.execute('CREATE INDEX IF NOT EXISTS %s ON %s(batch_id)'
                     % (BATCH_INDEX, TABLE))
        conn.commit()
        print('[v516] 完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


upgrade = migrate


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v516 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=10)
    try:
        if not _has_table(conn, TABLE):
            print('[v516 verify] [SKIP] %s 不存在' % TABLE)
            return True
        problems = []
        if 'batch_id' not in _columns(conn, TABLE):
            problems.append('%s 缺列 batch_id' % TABLE)
        else:
            if _index_columns(conn, INDEX) != NEW_INDEX_COLUMNS:
                problems.append('幂等键列不符: %s' % _index_columns(conn, INDEX))
            if not conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='index' AND name=?",
                    [BATCH_INDEX]).fetchone():
                problems.append('缺批次索引 %s' % BATCH_INDEX)
            try:
                _reconcile(conn)
            except RuntimeError as exc:
                problems.append(str(exc))
        if problems:
            print('[v516 verify] FAIL: ' + '; '.join(problems))
            return False
        print('[v516 verify] OK')
        return True
    finally:
        conn.close()


def rollback(db_path, skip_backup=False) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v516 rollback] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=30)
    try:
        if not _has_table(conn, TABLE):
            print('[v516 rollback] [SKIP] %s 不存在' % TABLE)
            return True
        conn.execute('BEGIN')
        conn.execute('DROP INDEX IF EXISTS %s' % INDEX)
        conn.execute('DROP INDEX IF EXISTS %s' % BATCH_INDEX)
        conn.execute('CREATE UNIQUE INDEX IF NOT EXISTS %s ON %s (%s)'
                     % (INDEX, TABLE, ', '.join(OLD_INDEX_COLUMNS)))
        conn.commit()
        print('[v516 rollback] 完成（batch_id 列保留）')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


downgrade = rollback