# -*- coding: utf-8 -*-
"""v518 —— 工单成本终算快照 + 在途日结对账作业登记（P0）。

依据:
  docs/specs/research-mto-fulfillment-fusion-2026-12-11.md §9（P0 实现契约）
  meta/schemas/work_order_cost.yaml / work_order_cost_snapshot.yaml（唯一真源）

内容:
  1. 从 yaml 重建 work_order_cost 视图（新增 finalized_total_amount /
     finalized_at / snapshot_id 三列，优先展示终算快照金额）；
  2. work_order_cost_snapshot 索引（幂等 IF NOT EXISTS，表未创建则 SKIP）；
  3. 回填：已终算（cost_finalized_at 非空）但无快照的工单，按视图同口径补一行；
  4. 作业登记：delivery_transit_reconcile_daily → delivery.transit_reconcile
     （status='paused'、trigger enabled=0，只建能力，不改现网调度）。

幂等: 视图定义一致则 [SKIP]；索引 IF NOT EXISTS；作业按 code 先查后插。
回滚: 视图可回到 v399 定义（含外协实际）；快照表只增不删（审计价值），
      作业定义删除即可，均无数据损失。
"""
import json
import sqlite3
import sys
from pathlib import Path

MIGRATION_NAME = 'v518__work_order_cost_snapshot_transit_reconcile'

VIEW_OBJECT_ID = 'work_order_cost'
VIEW_NAME = 'work_order_cost'
SNAPSHOT_TABLE = 'work_order_cost_snapshot'
JOB_TABLE = 'job_definitions'
TRIGGER_TABLE = 'job_triggers'

JOBS = (
    {
        'code': 'delivery_transit_reconcile_daily',
        'name': '在途日结对账（全量）',
        'description': '在途派生量与在途库位余额差异入 outbox 并建差异处理任务；'
                       '默认暂停，由运维启用',
        'action_id': 'delivery.transit_reconcile',
        'permission': '*',
        'cron': '0 1 * * *',
    },
)


def _bootstrap() -> None:
    root = Path(__file__).resolve().parents[2]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))


def _view_sql() -> str:
    """从声明生成 CREATE VIEW（不手抄 SQL）。"""
    _bootstrap()
    from meta.core.schema_generator import SchemaGenerator
    from meta.tools.sync_schema import get_all_meta_objects
    for obj in get_all_meta_objects():
        if getattr(obj, 'id', None) == VIEW_OBJECT_ID:
            return SchemaGenerator('sqlite').generate_create_table(obj)
    raise RuntimeError('声明缺对象: %s' % VIEW_OBJECT_ID)


def _normalize(sql: str) -> str:
    return ' '.join(sql.replace('IF NOT EXISTS', '').split()).strip()


def _has_table(conn: sqlite3.Connection, name: str) -> bool:
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        [name]).fetchone())


def _has_column(conn: sqlite3.Connection, table: str, column: str) -> bool:
    return any(row[1] == column
               for row in conn.execute('PRAGMA table_info(%s)' % table))


def _current_view_sql(conn: sqlite3.Connection) -> str:
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='view' AND name=?",
        (VIEW_NAME,)).fetchone()
    return row[0] if row and row[0] else ''


def _replace_view(conn: sqlite3.Connection, create_sql: str) -> None:
    conn.execute('DROP VIEW IF EXISTS %s' % VIEW_NAME)
    conn.execute(create_sql)


def _seed_indexes(conn: sqlite3.Connection) -> int:
    if not _has_table(conn, SNAPSHOT_TABLE):
        print('[v518] [SKIP] %s 未创建（先跑 sync_schema）' % SNAPSHOT_TABLE)
        return 0
    conn.execute(
        'CREATE UNIQUE INDEX IF NOT EXISTS uq_work_order_cost_snapshot_wo_time '
        'ON %s(work_order_id, finalized_at)' % SNAPSHOT_TABLE)
    conn.execute(
        'CREATE INDEX IF NOT EXISTS idx_work_order_cost_snapshot_tenant '
        'ON %s(tenant_id, finalized_at)' % SNAPSHOT_TABLE)
    return 2


def _backfill_snapshots(conn: sqlite3.Connection) -> int:
    """已终算但无快照的工单补一行（金额口径与视图一致）。"""
    if not (_has_table(conn, SNAPSHOT_TABLE)
            and _has_table(conn, 'work_orders')
            and _has_column(conn, 'work_orders', 'cost_finalized_at')):
        print('[v518] [SKIP] 快照回填（表/列未就绪）')
        return 0
    cursor = conn.execute(
        "INSERT INTO %s (work_order_id, material_actual_amount, "
        " labor_actual_amount, outsourced_actual_amount, "
        " overhead_actual_amount, total_actual_amount, source_hash, "
        " finalized_at, finalized_by, tenant_id, created_at) "
        "SELECT wo.id, "
        "       COALESCE(m.material_actual_amount, 0), 0, "
        "       COALESCE(o.outsourced_actual_amount, 0), 0, "
        "       COALESCE(m.material_actual_amount, 0) "
        "       + COALESCE(o.outsourced_actual_amount, 0), "
        "       'backfill:v518', wo.cost_finalized_at, wo.finalized_by, "
        "       wo.tenant_id, datetime('now') "
        "FROM work_orders wo "
        "LEFT JOIN (SELECT work_order_id, "
        "                  SUM(COALESCE(issue_cost_amount, 0)) "
        "                  AS material_actual_amount "
        "           FROM work_order_components GROUP BY work_order_id) m "
        "  ON m.work_order_id = wo.id "
        "LEFT JOIN (SELECT wop.work_order_id AS work_order_id, "
        "                  SUM(COALESCE(vil.net_amount, 0)) "
        "                  AS outsourced_actual_amount "
        "           FROM vendor_invoice_lines vil "
        "           LEFT JOIN receipt_lines rl ON rl.id = vil.receipt_line_id "
        "           JOIN purchase_order_lines pol "
        "             ON pol.id = COALESCE(vil.order_line_id, rl.order_line_id) "
        "           JOIN work_order_operations wop "
        "             ON wop.id = pol.work_order_operation_id "
        "           JOIN type_definitions td ON td.id = pol.line_type_id "
        "           WHERE td.scope_bo = 'purchase_order' AND td.level = 'line' "
        "           AND td.line_category = 'subcontract' "
        "           GROUP BY wop.work_order_id) o "
        "  ON o.work_order_id = wo.id "
        "WHERE wo.cost_finalized_at IS NOT NULL "
        "  AND NOT EXISTS (SELECT 1 FROM %s s WHERE s.work_order_id = wo.id)"
        % (SNAPSHOT_TABLE, SNAPSHOT_TABLE))
    return cursor.rowcount or 0


def _params_schema(action_id: str) -> str:
    return json.dumps({
        'type': 'object',
        'required': ['action_id'],
        'additionalProperties': False,
        'properties': {
            'action_id': {'type': 'string', 'const': action_id},
            'payload': {'type': 'object'},
            'permissions': {'type': 'array'},
        },
    }, ensure_ascii=False)


def _default_params(job: dict) -> str:
    return json.dumps({
        'action_id': job['action_id'],
        'payload': {'limit': 500},
        'permissions': [job['permission']],
    }, ensure_ascii=False)


def _seed_job(conn: sqlite3.Connection, job: dict):
    row = conn.execute('SELECT id FROM %s WHERE code=?' % JOB_TABLE,
                       [job['code']]).fetchone()
    if row:
        return row[0], False
    conn.execute(
        'INSERT INTO %s (code, name, description, executor_type, handler, '
        'params_schema, default_params, timeout_seconds, max_attempts, '
        'backoff_seconds, record_mode, status, created_at, updated_at) '
        "VALUES (?, ?, ?, 'python', 'bo_action', ?, ?, 300, 2, 60, "
        "'all', 'paused', datetime('now'), datetime('now'))" % JOB_TABLE,
        [job['code'], job['name'], job['description'],
         _params_schema(job['action_id']), _default_params(job)])
    return conn.execute('SELECT id FROM %s WHERE code=?' % JOB_TABLE,
                        [job['code']]).fetchone()[0], True


def _seed_trigger(conn: sqlite3.Connection, job_id, job: dict) -> bool:
    row = conn.execute(
        'SELECT 1 FROM %s WHERE job_id=? AND trigger_type=?' % TRIGGER_TABLE,
        [job_id, 'cron']).fetchone()
    if row:
        return False
    conn.execute(
        'INSERT INTO %s (job_id, trigger_type, cron_expr, enabled, '
        'next_run_at, created_at) '
        "VALUES (?, 'cron', ?, 0, NULL, datetime('now'))" % TRIGGER_TABLE,
        [job_id, job['cron']])
    return True


def migrate(db_path, skip_backup: bool = False) -> bool:
    # skip_backup: MigrationRunner 已统一备份，迁移内部不再重复整库备份
    path = Path(db_path)
    if not path.exists():
        print('[v518] DB 不存在: %s' % path)
        return False
    try:
        create_sql = _view_sql()
    except Exception as exc:  # noqa: BLE001
        print('[v518] 生成视图 SQL 失败: %s' % exc)
        return False

    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v518] 开始: 成本终算快照 + 在途对账作业')
        conn.execute('BEGIN IMMEDIATE')

        current = _current_view_sql(conn)
        if current and _normalize(current) == _normalize(create_sql):
            print('  - [SKIP] 视图 %s 已是最新' % VIEW_NAME)
        else:
            _replace_view(conn, create_sql)
            print('  - [REBUILD] 视图 %s' % VIEW_NAME)

        index_count = _seed_indexes(conn)
        print('  - 索引: %d' % index_count)

        backfilled = _backfill_snapshots(conn)
        print('  - 快照回填: %d 行' % backfilled)

        if _has_table(conn, JOB_TABLE) and _has_table(conn, TRIGGER_TABLE):
            for job in JOBS:
                job_id, created = _seed_job(conn, job)
                trigger_created = _seed_trigger(conn, job_id, job)
                print('  - %s %s（cron=%s, trigger=%s）' % (
                    '[NEW]' if created else '[SKIP]', job['code'],
                    job['cron'], 'new' if trigger_created else 'skip'))
        else:
            print('  - [SKIP] 作业表不存在，跳过登记')

        conn.commit()
        print('[v518] 完成')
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
        print('[v518 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=10)
    try:
        problems = []
        view_sql = _current_view_sql(conn)
        if 'finalized_total_amount' not in view_sql:
            problems.append('work_order_cost 视图缺 finalized_total_amount')
        if _has_table(conn, SNAPSHOT_TABLE) and not conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='index' "
                "AND name='uq_work_order_cost_snapshot_wo_time'").fetchone():
            problems.append('快照唯一索引缺失')
        if _has_table(conn, JOB_TABLE):
            row = conn.execute(
                'SELECT status FROM %s WHERE code=?' % JOB_TABLE,
                [JOBS[0]['code']]).fetchone()
            if not row:
                problems.append('%s(缺作业定义)' % JOBS[0]['code'])
            elif row[0] not in ('active', 'paused', 'disabled'):
                problems.append('作业状态非法: %s' % row[0])
        if problems:
            for problem in problems:
                print('[v518 verify] FAIL: %s' % problem)
            return False
        print('[v518 verify] OK')
        return True
    finally:
        conn.close()