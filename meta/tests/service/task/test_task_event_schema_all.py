# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 主键断言用 PRAGMA table_info，经兼容连接翻译为 PG information_schema；文件内其余夹具已用 compat 连接
"""任务事件账 / 步骤动作三态 / 幂等键（action_type / event_schema / idempotency）。

ALLOW_RAW_SQL：平台内部表（task_events / task_worklogs / task_idempotency）暂无 Factory；
按仓库既有惯例走 raw SQL escape hatch。

覆盖目标：
  A. 步骤动作三态（approve / auto / notify，spec §9.4 / §9.8 M5-4）
     - auto：自动通过，不产生人工待办，直接推进（末阶段则走完）
     - notify：知会/抄送，进收件箱只读，不投票、不计入会签分母
     - approve：现行为不变（人工决策）
  B. 任务事件账 schema（A3，TASK_EVENT + WORKLOG）
     1. 两表 MetaObject 结构（含 OCED 对象关联列）
     2. 幂等建表 + legacy 不破坏 + 主键
     3. 「每次迁移 = 一条 TASK_EVENT + 一条 WORKLOG」配对不变量
     4. append-only（无 update / delete API）
     5. 非法迁移不落脏事件（借 A2 状态机校验）
  C. 任务幂等键（A6，唯一算法 + 重放无副作用）
     1. 键算法唯一口径：{run}:{task}:{attempt}、adhoc 回退、cron {action}:{window}
     2. 非法键拒绝：空组件、含分隔符、attempt 越界
     3. 去重账表：幂等建表 + legacy 不破坏 + 唯一索引
     4. claim 首次 True / 重放 False；complete + get 往返
     5. run_idempotent 只执行一次、重放返回首次结果、抛异常可安全重试
"""
import json
import os

import pytest

os.environ.setdefault('ALLOW_RAW_SQL', '1')

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

from meta.core.task_event_schema import (
    EVENT_TYPES,
    TASK_EVENT_TABLE,
    WORKLOG_ENTRY_TYPES,
    WORKLOG_TABLE,
    ensure_task_event_tables,
    get_task_event_meta_objects,
    list_task_worklogs,
    record_task_event,
    record_transition,
    record_worklog,
    task_duration_from_worklogs,
    task_event_tables_exist,
)
from meta.core.task_idempotency import (
    ADHOC_RUN,
    IdempotencyKeyError,
    SCOPES,
    STATUSES,
    TABLE,
    build_cron_idem_key,
    build_idem_key,
    claim_idempotent,
    complete_idempotent,
    ensure_idempotency_table,
    get_idempotent,
    idempotency_table_exists,
    run_idempotent,
)
from meta.core.task_state_machine import TaskTransitionError
from meta.services import approval_task_service as svc
from meta.services.task_stage import (
    advance_stage,
    resolve_stage,
    settle_auto,
    stage_action,
)

FAKE_META = {
    'table': 'purchase_order',
    'title_field': None,
    'id_key': 'id',
    'title_prefix': '采购单',
    'app_id': 'test-app',
    'decision_actions': {'approve': {'action_id': 'noop'},
                         'reject': {'action_id': 'noop'}},
}


def _prepare_event_schema(source):
    """任务/事件/SLA/参与/幂等表 + 两张 legacy 表（模板只建一次）。"""
    from meta.core.task_idempotency import ensure_idempotency_table
    from meta.core.task_participation import ensure_participation_tables
    from meta.core.task_sla import ensure_sla_tables
    from meta.core.task_schema import ensure_task_tables

    source.execute(
        "CREATE TABLE IF NOT EXISTS a3_legacy (id INTEGER PRIMARY KEY, name TEXT)"
    )
    source.execute(
        "CREATE TABLE IF NOT EXISTS a6_legacy (id INTEGER PRIMARY KEY, name TEXT)"
    )
    ensure_task_tables(source)
    ensure_task_event_tables(source)
    ensure_sla_tables(source)
    ensure_participation_tables(source)
    ensure_idempotency_table(source)


@pytest.fixture(scope="module")
def _event_schema_db_template(tmp_path_factory):
    from meta.tests.shared.db_schema import build_sqlite_template
    return build_sqlite_template(
        tmp_path_factory, "task_event_schema_tpl", _prepare_event_schema)


@pytest.fixture()
def ds(tmp_path, _event_schema_db_template):
    """独立临时库（复制模板，用例间仍完全隔离）。"""
    from meta.tests.shared.db_schema import copy_sqlite_template
    return copy_sqlite_template(
        _event_schema_db_template, tmp_path / 'p1_event.db')


@pytest.fixture()
def meta(monkeypatch):
    monkeypatch.setattr(svc, 'get_approval_meta', lambda _obj: dict(FAKE_META))
    return FAKE_META


# ─────────────────────────────────────────────────────────────────────────────
# A. 步骤动作三态（action_type）
# ─────────────────────────────────────────────────────────────────────────────

def _step(stage, step, action, *, approver_type='user', ref='', **extra):
    row = {'stage_no': stage, 'step_no': step, 'action_type': action,
           'approver_type': approver_type, 'approver_ref': ref}
    row.update(extra)
    return row


def _snapshot(*steps, policy_code='P-ACT'):
    return {'policy_code': policy_code, 'task_type': 'approval',
            'steps': list(steps)}


def _insert_task(ds, task_id, snapshot, *, type_='work_order', stage=1,
                 candidates=(), config=None):
    now = '2026-11-15T09:00:00'
    columns = ['id', 'title', 'type', 'status', 'priority', 'executor_type',
               'assign_policy', 'executor_candidates', 'executor_config',
               'inputs', 'created_by', 'created_at', 'updated_at', 'stage_no']
    values = [task_id, '任务', type_, 'waiting_approval', 'P1', 'human',
              'claim', json.dumps(list(candidates)), json.dumps(config or {}),
              json.dumps({'policy_snapshot': snapshot}), 'alice', now, now, stage]
    ds.execute(
        'INSERT INTO tasks ({0}) VALUES ({1})'.format(
            ', '.join(columns), ', '.join(['?'] * len(columns))),
        values)
    return task_id


def _row(ds, task_id):
    rows = ds.execute('SELECT * FROM tasks WHERE id = ?', (task_id,)).fetchall()
    assert rows, task_id
    return dict(zip([d[0] for d in ds.execute(
        'SELECT * FROM tasks WHERE id = ?', (task_id,)).description], rows[0]))


def _config(ds, task_id):
    return json.loads(_row(ds, task_id)['executor_config'])


def _participations(ds, task_id):
    rows = ds.execute(
        'SELECT participant, role, outcome FROM task_participations '
        'WHERE task_id = ? ORDER BY id', (task_id,)).fetchall()
    return {(r[0], r[1]): r[2] for r in rows}


def test_stage_action_aggregates_three_states():
    snapshot = {
        'steps': [
            _step(1, 1, 'auto'),
            _step(2, 1, 'notify', ref='carol'),
            _step(3, 1, 'approve', ref='bob'),
            _step(3, 2, 'notify', ref='carol'),
            _step(4, 1, 'auto'),
            _step(4, 2, 'auto'),
        ],
    }
    assert stage_action(snapshot, 1) == 'auto'
    assert stage_action(snapshot, 2) == 'notify'
    assert stage_action(snapshot, 3) == 'approve'
    assert stage_action(snapshot, 4) == 'auto'
    # 未知 / 缺失动作按 approve 兜底
    assert stage_action({'steps': [{'stage_no': 9, 'step_no': 1,
                                    'action_type': 'weird'}]}, 9) == 'approve'
    assert stage_action({'steps': []}, 1) == 'approve'


def test_resolve_stage_splits_notify_from_voting(ds):
    snapshot = _snapshot(_step(1, 1, 'approve', ref='bob'),
                         _step(1, 2, 'notify', ref='carol'),
                         _step(1, 3, 'auto'))
    stage = resolve_stage(snapshot, 1, {'data_source': ds})
    assert stage['action'] == 'approve'
    assert stage['candidates'] == ['bob']
    assert stage['notify'] == ['carol']
    assert {e.get('step_no') for e in stage['explain']} == {1, 2, 3}


def test_create_task_skips_auto_stage(ds, meta):
    snapshot = _snapshot(_step(1, 1, 'auto'),
                         _step(2, 1, 'approve', ref='bob'))
    task_id = svc.ApprovalTaskService(ds).create_task(
        'purchase_order', 'PO-1', policy_snapshot=snapshot, actor='alice')

    assert task_id
    row = _row(ds, task_id)
    assert row['status'] == 'waiting_approval'
    assert int(row['stage_no']) == 2
    assert json.loads(row['executor_candidates']) == ['bob']
    config = _config(ds, task_id)
    assert config['action_type'] == 'approve'
    assert _participations(ds, task_id) == {('bob', 'required'): 'pending'}


def test_advance_skips_intermediate_auto_stage(ds):
    snapshot = _snapshot(_step(1, 1, 'approve', ref='bob'),
                         _step(2, 1, 'auto'),
                         _step(3, 1, 'approve', ref='carol'))
    _insert_task(ds, 'T-AUTO', snapshot, candidates=['bob'])

    result = advance_stage(ds, {'id': 'T-AUTO'}, actor='bob')

    assert result['status'] == 'stage_advanced'
    assert result['stage_no'] == 3
    assert result['candidates'] == ['carol']
    assert int(_row(ds, 'T-AUTO')['stage_no']) == 3


def test_last_auto_stage_completes_without_effect(ds):
    snapshot = _snapshot(_step(1, 1, 'auto'))
    _insert_task(ds, 'T-DONE', snapshot, type_='work_order')

    result = settle_auto(ds, 'T-DONE')

    assert result['status'] == 'completed'
    assert result['auto_completed'] is True
    assert _row(ds, 'T-DONE')['status'] == 'done'


def test_create_task_seeds_notify_rows(ds, meta):
    snapshot = _snapshot(_step(1, 1, 'approve', ref='bob'),
                         _step(1, 2, 'notify', ref='carol'))
    task_id = svc.ApprovalTaskService(ds).create_task(
        'purchase_order', 'PO-2', policy_snapshot=snapshot, actor='alice')

    config = _config(ds, task_id)
    assert config['action_type'] == 'approve'
    assert config['notify_candidates'] == ['carol']
    # 知会行 pending 但不计入会签分母
    assert _participations(ds, task_id) == {
        ('bob', 'required'): 'pending',
        ('carol', 'notify'): 'pending',
    }
    assert json.loads(_row(ds, task_id)['executor_candidates']) == ['bob']


def test_notify_participant_cannot_vote(ds):
    from meta.services.task_participation import (
        ParticipationConflictError,
        decide_with_participation,
    )
    from meta.core.task_participation import seed_participants

    snapshot = _snapshot(_step(1, 1, 'approve', ref='bob'),
                         _step(1, 2, 'notify', ref='carol'))
    _insert_task(ds, 'T-NOTIFY', snapshot, candidates=['bob'])
    seed_participants(ds, 'T-NOTIFY', ['bob'], role='required')
    seed_participants(ds, 'T-NOTIFY', ['carol'], role='notify')

    with pytest.raises(ParticipationConflictError):
        decide_with_participation(ds, 'T-NOTIFY', decision='approve',
                                  actor='carol')


def test_notify_only_stage_does_not_block_completion(ds):
    snapshot = _snapshot(_step(1, 1, 'notify', ref='carol'))
    _insert_task(ds, 'T-CC', snapshot, type_='work_order')

    result = settle_auto(ds, 'T-CC')

    assert result['status'] == 'completed'
    assert _row(ds, 'T-CC')['status'] == 'done'


# ─────────────────────────────────────────────────────────────────────────────
# B. 事件账 schema（event_schema）
# ─────────────────────────────────────────────────────────────────────────────

def _columns(ds, table):
    from meta.migrations._migration_schema import table_columns
    return list(table_columns(ds, table))


def _count(ds, table):
    return ds.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


class TestMetaObjects:
    """两表 MetaObject 结构"""

    def test_two_objects_with_expected_table_names(self):
        """TC-TEV-001: 恰两张表 task_events / task_worklogs"""
        objs = get_task_event_meta_objects()
        assert [o.table_name for o in objs] == [TASK_EVENT_TABLE, WORKLOG_TABLE]

    def test_event_type_value_set(self):
        """TC-TEV-002: 事件类型值域 = created/status_changed/hold/release/legacy_execution/measurement_reversed"""
        # 词表真源 = ptom_governance.event_vocab.task_event（10 值，含
        # confirm/production_report/exception_report/asset_confirm 扩展期四值）
        assert EVENT_TYPES == (
            "created", "status_changed", "hold", "release", "legacy_execution",
            "measurement_reversed", "confirm", "production_report",
            "exception_report", "asset_confirm",
        )
        assert set(WORKLOG_ENTRY_TYPES) == {
            "transition", "bo_call", "agent_tool", "heartbeat", "note"}

    def test_task_event_has_oced_object_refs(self):
        """TC-TEV-003: TASK_EVENT 携带 OCED 对象关联列（§16.4）"""
        obj = get_task_event_meta_objects()[0]
        cols = {f.db_column for f in obj.fields}
        for required in ("task_id", "workflow_run_id", "doc_ref", "line_refs",
                         "agent_session_id", "trace_id", "actor", "event_type",
                         "from_status", "to_status", "occurred_at"):
            assert required in cols, f"缺列 {required}"

    def test_worklog_has_audit_fields(self):
        """TC-TEV-004: WORKLOG 含 event_id 配对与输入输出哈希"""
        obj = get_task_event_meta_objects()[1]
        cols = {f.db_column for f in obj.fields}
        for required in ("task_id", "event_id", "entry_type", "summary",
                         "inputs_hash", "outputs_hash", "progress_pct", "occurred_at"):
            assert required in cols, f"缺列 {required}"

    def test_indexes_declared(self):
        """TC-TEV-005: 两表索引已声明"""
        ev, wl = get_task_event_meta_objects()
        assert {i.name for i in ev.indexes} == {
            "idx_task_events_task", "idx_task_events_run", "idx_task_events_type",
            "idx_task_events_doc", "idx_task_events_trace",
            "uq_task_events_confirm"}
        assert {i.name for i in wl.indexes} == {
            "idx_task_worklogs_task", "idx_task_worklogs_run", "idx_task_worklogs_event"}


class TestEnsureTables:
    """幂等建表"""

    def test_creates_both_tables(self, ds):
        """TC-TEV-010: 建表后两表存在"""
        ensure_task_event_tables(ds)
        assert task_event_tables_exist(ds) == {
            TASK_EVENT_TABLE: True, WORKLOG_TABLE: True}

    def test_idempotent_second_run(self, ds):
        """TC-TEV-011: 二次执行幂等，不报错、表仍在"""
        ensure_task_event_tables(ds)
        ensure_task_event_tables(ds)
        assert all(task_event_tables_exist(ds).values())

    def test_legacy_table_unchanged(self, ds):
        """TC-TEV-012: 既有表列不受影响"""
        before = _columns(ds, "a3_legacy")
        ensure_task_event_tables(ds)
        assert _columns(ds, "a3_legacy") == before

    def test_primary_key_on_id(self, ds):
        """TC-TEV-013: 两表主键均为 id"""
        ensure_task_event_tables(ds)
        for table in (TASK_EVENT_TABLE, WORKLOG_TABLE):
            pk = [r[1] for r in ds.execute(f"PRAGMA table_info({table})").fetchall() if r[5]]
            assert pk == ["id"]

    def test_event_has_no_status_column(self, ds):
        """TC-TEV-014: 事件账不改状态列（hold 事件化不改状态列之纪律）"""
        ensure_task_event_tables(ds)
        assert "status" not in _columns(ds, TASK_EVENT_TABLE)


class TestRecordTaskEvent:
    """单事件写入"""

    def test_record_created_event(self, ds):
        """TC-TEV-020: created 事件落账，字段一致"""
        ensure_task_event_tables(ds)
        with ds.transaction():
            eid = record_task_event(
                ds, task_id="t1", event_type="created", to_status="pending",
                actor="alice", actor_kind="human", doc_ref="SO-001",
                payload={"src": "manual"}, trace_id="tr-1")

        row = ds.execute(
            "SELECT task_id, event_type, to_status, actor, actor_kind, doc_ref, "
            "payload, trace_id FROM task_events WHERE id=?", (eid,)).fetchone()
        assert row[0] == "t1"
        assert row[1] == "created"
        assert row[2] == "pending"
        assert row[3] == "alice"
        assert row[4] == "human"
        assert row[5] == "SO-001"
        assert '"src"' in row[6]
        assert row[7] == "tr-1"

    def test_invalid_event_type_rejected(self, ds):
        """TC-TEV-021: 未知事件类型抛 ValueError"""
        ensure_task_event_tables(ds)
        with pytest.raises(ValueError):
            with ds.transaction():
                record_task_event(ds, task_id="t1", event_type="bogus")

    def test_hold_and_release_do_not_set_status(self, ds):
        """TC-TEV-022: hold / release 事件不填状态列（Q3 事件化）"""
        ensure_task_event_tables(ds)
        with ds.transaction():
            record_task_event(ds, task_id="t1", event_type="hold",
                              line_refs=[{"line_no": 10}], reason="等料")
            record_task_event(ds, task_id="t1", event_type="release", reason="料齐")
        rows = ds.execute(
            "SELECT event_type, from_status, to_status FROM task_events "
            "WHERE task_id='t1' ORDER BY created_at").fetchall()
        assert [r[0] for r in rows] == ["hold", "release"]
        assert all(r[1] is None and r[2] is None for r in rows)


class TestRecordTransition:
    """配对不变量：一事件 + 一 WORKLOG"""

    def test_writes_one_event_and_one_worklog(self, ds):
        """TC-TEV-030: 每次迁移恰写 1 事件 + 1 WORKLOG，且 worklog.event_id 指回事件"""
        ensure_task_event_tables(ds)
        with ds.transaction():
            event_id, worklog_id = record_transition(
                ds, task_id="t1", from_status="pending", to_status="ready",
                actor="scheduler", actor_kind="system", reason="依赖满足")

        assert _count(ds, TASK_EVENT_TABLE) == 1
        assert _count(ds, WORKLOG_TABLE) == 1

        ev = ds.execute(
            "SELECT event_type, from_status, to_status, actor FROM task_events "
            "WHERE id=?", (event_id,)).fetchone()
        assert ev == ("status_changed", "pending", "ready", "scheduler")

        wl = ds.execute(
            "SELECT event_id, entry_type, summary, actor_kind FROM task_worklogs "
            "WHERE id=?", (worklog_id,)).fetchone()
        assert wl[0] == event_id
        assert wl[1] == "transition"
        assert wl[2] == "pending → ready"
        assert wl[3] == "system"

    def test_multiple_transitions_pairwise(self, ds):
        """TC-TEV-031: N 次迁移 = N 事件 + N WORKLOG（一一配对）"""
        ensure_task_event_tables(ds)
        chain = [("pending", "ready"), ("ready", "claimed"), ("claimed", "in_progress")]
        with ds.transaction():
            for frm, to in chain:
                record_transition(ds, task_id="t1", from_status=frm, to_status=to)

        assert _count(ds, TASK_EVENT_TABLE) == 3
        assert _count(ds, WORKLOG_TABLE) == 3

    def test_illegal_transition_rejected_and_not_recorded(self, ds):
        """TC-TEV-032: 非法迁移抛错且不落脏事件"""
        ensure_task_event_tables(ds)
        before = _count(ds, TASK_EVENT_TABLE)
        with pytest.raises(TaskTransitionError):
            with ds.transaction():
                record_transition(ds, task_id="t1", from_status="pending", to_status="done")
        assert _count(ds, TASK_EVENT_TABLE) == before


class TestAppendOnly:
    """append-only 纪律"""

    def test_no_update_or_delete_api(self):
        """TC-TEV-040: 模块不暴露 update / delete 写 API"""
        import meta.core.task_event_schema as mod

        public = [n for n in dir(mod) if not n.startswith("_")]
        forbidden = [n for n in public
                     if any(k in n.lower() for k in ("update", "delete", "remove"))]
        assert forbidden == [], f"事件账不应暴露可变 API：{forbidden}"


class TestWorklogReadConsumer:
    """WORKLOG 只读消费（附录 C 选项 A：审计/执行记录查询入口）"""

    def test_list_task_worklogs_returns_parsed_rows(self, ds):
        """迁移配对 + 独立 worklog 均可按任务读取，detail JSON 已解析"""
        ensure_task_event_tables(ds)
        with ds.transaction():
            _, worklog_id = record_transition(
                ds, task_id="t-wl", from_status="pending", to_status="ready",
                actor="u1", actor_kind="human", detail={"k": "v"})
        note_id = record_worklog(
            ds, task_id="t-wl", entry_type="note", summary="审核意见",
            detail={"comment": "ok"}, actor="u2", actor_kind="human")

        rows = list_task_worklogs(ds, "t-wl")
        assert [r["id"] for r in rows] == [worklog_id, note_id]
        assert rows[0]["entry_type"] == "transition"
        assert rows[0]["detail"] == {"k": "v"}
        assert rows[0]["actor"] == "u1"
        assert rows[1]["entry_type"] == "note"
        assert rows[1]["detail"] == {"comment": "ok"}
        # 与事件账回链
        assert rows[0]["event_id"] and not rows[1]["event_id"]

    def test_list_task_worklogs_limit_and_validation(self, ds):
        """limit 截断 / 非法参数报错 / 其他任务隔离"""
        ensure_task_event_tables(ds)
        with ds.transaction():
            for i in range(3):
                record_transition(
                    ds, task_id="t-wl2", from_status="pending", to_status="ready")
        record_worklog(ds, task_id="t-other", summary="别的任务")

        assert len(list_task_worklogs(ds, "t-wl2", limit=2)) == 2
        assert len(list_task_worklogs(ds, "t-wl2")) == 3
        with pytest.raises(ValueError):
            list_task_worklogs(ds, "t-wl2", limit=0)
        with pytest.raises(ValueError):
            list_task_worklogs(ds, "")

    def test_task_duration_from_worklogs(self, ds):
        """claim→done 时长派生（idx_task_worklogs_task 注释口径）"""
        ensure_task_event_tables(ds)
        record_worklog(ds, task_id="t-dur", summary="start",
                       occurred_at="2026-12-26 10:00:00")
        record_worklog(ds, task_id="t-dur", summary="end",
                       occurred_at="2026-12-26 10:30:15.500")

        result = task_duration_from_worklogs(ds, "t-dur")
        assert result["count"] == 2
        assert result["first_at"] == "2026-12-26 10:00:00"
        assert result["duration_sec"] == 1815.5

    def test_task_duration_empty_returns_zero(self, ds):
        """无记录时 count=0 / 其余 None"""
        ensure_task_event_tables(ds)
        result = task_duration_from_worklogs(ds, "t-none")
        assert result == {"first_at": None, "last_at": None, "count": 0,
                          "duration_sec": None}


class TestConfirmAnchorIndex:
    """§10.2：确认/报工结果行幂等锚（部分唯一索引）"""

    def test_duplicate_confirm_event_rejected(self, ds):
        """P2-4-a：同任务同类型同 token 的第二条结果行被索引拒绝"""
        import sqlite3

        ensure_task_event_tables(ds)
        row = {"task_id": 1, "event_type": "confirm", "doc_ref": "tok-dup",
               "occurred_at": "2026-11-27 10:00:00"}
        with ds.transaction():
            ds.insert(TASK_EVENT_TABLE, dict(row, id='evt-confirm-1'))
        with pytest.raises(sqlite3.IntegrityError):
            with ds.transaction():
                ds.insert(TASK_EVENT_TABLE, dict(row, id='evt-confirm-2'))
        assert _count(ds, TASK_EVENT_TABLE) == 1

    def test_status_changed_events_not_constrained(self, ds):
        """§10.2 影响面：非 confirm/production_report 事件不受约束"""
        ensure_task_event_tables(ds)
        row = {"task_id": 1, "event_type": "status_changed",
               "doc_ref": "tok-x", "occurred_at": "2026-11-27 10:00:00"}
        with ds.transaction():
            ds.insert(TASK_EVENT_TABLE, dict(row, id='evt-status-1'))
        with ds.transaction():
            ds.insert(TASK_EVENT_TABLE, dict(row, id='evt-status-2'))
        assert _count(ds, TASK_EVENT_TABLE) == 2


class TestV384ConfirmAnchorMigration:
    """§10.2 / P2-4-b：v384 先清洗存量再建索引，重复执行幂等"""

    def test_migration_dedupes_and_is_idempotent(self, tmp_path):
        import importlib
        import sqlite3

        from meta.tests import test_db_support as _tds

        migration = importlib.import_module(
            "meta.migrations.v384__task_events_confirm_unique")
        conn = _tds.new_compat_conn('v384.db', tmp_path=tmp_path)
        try:
            conn.executescript("""
                CREATE TABLE task_events (
                    id VARCHAR(200) PRIMARY KEY,
                    task_id VARCHAR(200) NOT NULL,
                    event_type VARCHAR(200) NOT NULL DEFAULT 'status_changed',
                    doc_ref VARCHAR(200),
                    occurred_at DATETIME NOT NULL,
                    tenant_id INTEGER NOT NULL DEFAULT 1
                );
            """)
            for rid, etype in (('evt-confirm-1', 'confirm'),
                               ('evt-confirm-2', 'confirm'),
                               ('evt-status-1', 'status_changed'),
                               ('evt-status-2', 'status_changed')):
                conn.execute(
                    'INSERT INTO task_events (id, task_id, event_type, doc_ref, '
                    'occurred_at) VALUES (?, ?, ?, ?, ?)',
                    (rid, 1, etype, 'tok-dup', '2026-11-27 10:00:00'))
            conn.commit()

            assert migration.migrate_conn(conn) is True
            conn.commit()
            assert migration.migrate_conn(conn) is True
            conn.commit()
            assert migration.verify_conn(conn) is True
            assert conn.execute(
                "SELECT COUNT(*) FROM task_events WHERE event_type = 'confirm'"
            ).fetchone()[0] == 1
            assert conn.execute(
                "SELECT COUNT(*) FROM task_events WHERE event_type = 'status_changed'"
            ).fetchone()[0] == 2

            with pytest.raises(sqlite3.IntegrityError):
                conn.execute(
                    'INSERT INTO task_events (id, task_id, event_type, doc_ref, '
                    'occurred_at) VALUES (?, ?, ?, ?, ?)',
                    ('evt-confirm-3', 1, 'confirm', 'tok-dup',
                     '2026-11-27 10:00:00'))
            conn.rollback()
        finally:
            conn.close()


# ─────────────────────────────────────────────────────────────────────────────
# C. 幂等键（idempotency）
# ─────────────────────────────────────────────────────────────────────────────

def _indexes(ds, table):
    return [r[1] for r in ds.execute(f"PRAGMA index_list({table})").fetchall()]


class TestBuildIdemKey:
    """任务尝试幂等键 {run}:{task}:{attempt}"""

    def test_standard_key(self):
        """TC-TID-001: 标准格式 run:task:attempt"""
        assert build_idem_key("run-9", "task-7", 2) == "run-9:task-7:2"

    def test_adhoc_fallback_when_run_absent(self):
        """TC-TID-002: run 为空 → adhoc 占位（ad-hoc 跨系统回调口径）"""
        assert build_idem_key(None, "t1", 1) == f"{ADHOC_RUN}:t1:1"
        assert build_idem_key("", "t1", 1) == f"{ADHOC_RUN}:t1:1"
        assert build_idem_key("", "t1", 1) == "adhoc:t1:1"

    def test_attempt_must_be_positive_int(self):
        """TC-TID-003: attempt 从 1 起，非正/非整数拒绝"""
        for bad in (0, -1, "x", None):
            with pytest.raises(IdempotencyKeyError):
                build_idem_key("r", "t", bad)

    def test_task_id_required(self):
        """TC-TID-004: task_id 不能为空"""
        with pytest.raises(IdempotencyKeyError):
            build_idem_key("r", "", 1)

    def test_separator_in_components_rejected(self):
        """TC-TID-005: 组件含 ':' 会破坏键结构 → 拒绝"""
        with pytest.raises(IdempotencyKeyError):
            build_idem_key("r:1", "t", 1)
        with pytest.raises(IdempotencyKeyError):
            build_idem_key("r", "t:1", 1)

    def test_same_input_same_key(self):
        """TC-TID-006: 同输入必得同键（跨应用同算法才可对账）"""
        assert build_idem_key("r", "t", 3) == build_idem_key("r", "t", 3)


class TestBuildCronIdemKey:
    """cron 窗口幂等键 {action_id}:{time_window}"""

    def test_standard_key(self):
        """TC-TID-010: 标准格式 action:window（同周期重复触发去重）"""
        assert build_cron_idem_key("act-1", "2026-10-02T17:00") == \
            "act-1:2026-10-02T17:00"

    def test_empty_components_rejected(self):
        """TC-TID-011: action_id / time_window 均不得为空"""
        with pytest.raises(IdempotencyKeyError):
            build_cron_idem_key("", "2026-10-02T17:00")
        with pytest.raises(IdempotencyKeyError):
            build_cron_idem_key("act-1", "")

    def test_separator_in_action_rejected(self):
        """TC-TID-012: action_id 含 ':' 拒绝"""
        with pytest.raises(IdempotencyKeyError):
            build_cron_idem_key("act:1", "w")


class TestIdempotencyTable:
    """去重账表结构与建表"""

    def test_table_created_with_columns(self, ds):
        """TC-TID-020: 建表含 idem_key/status/result 等列"""
        cols = _columns(ds, TABLE)
        for expected in ("id", "idem_key", "scope", "task_id", "workflow_run_id",
                         "attempt", "status", "result", "created_at", "completed_at"):
            assert expected in cols, expected

    def test_unique_index_on_idem_key(self, ds):
        """TC-TID-021: idem_key 上有唯一索引（去重靠它，等价 INSERT OR IGNORE）"""
        names = _indexes(ds, TABLE)
        assert "uq_task_idem_key" in names

    def test_ensure_is_idempotent(self, ds):
        """TC-TID-022: 重复建表不报错、不破坏已有数据"""
        with ds.transaction():
            claim_idempotent(ds, "r:t:1")
        ensure_idempotency_table(ds)
        assert get_idempotent(ds, "r:t:1") is not None

    def test_legacy_table_preserved(self, ds):
        """TC-TID-023: 建表不破坏同库既有表"""
        from meta.migrations._migration_schema import has_table
        assert has_table(ds, 'a6_legacy')
        assert idempotency_table_exists(ds) is True

    def test_value_sets(self):
        """TC-TID-024: scope/status 值域锁定（M2-03 增 http：客户端幂等键）"""
        assert set(SCOPES) == {"task_attempt", "cron_window", "http"}
        assert set(STATUSES) == {"claimed", "completed", "failed"}


class TestClaimAndGet:
    """领取与回写"""

    def test_first_true_second_false(self, ds):
        """TC-TID-030: 首次领取 True，重复（重放）False"""
        with ds.transaction():
            assert claim_idempotent(ds, "r:t:1", scope="task_attempt",
                                    task_id="t", workflow_run_id="r", attempt=1) is True
            assert claim_idempotent(ds, "r:t:1", scope="task_attempt",
                                    task_id="t", workflow_run_id="r", attempt=1) is False

    def test_empty_key_rejected(self):
        """TC-TID-031: 空键拒绝"""
        with pytest.raises(IdempotencyKeyError):
            claim_idempotent(ds, "")

    def test_bad_scope_rejected(self):
        """TC-TID-032: 未知 scope 拒绝"""
        with pytest.raises(IdempotencyKeyError):
            claim_idempotent(ds, "r:t:1", scope="nope")

    def test_complete_then_get_roundtrip(self, ds):
        """TC-TID-033: 回写结果后可原样读回（含 JSON 解析）"""
        with ds.transaction():
            claim_idempotent(ds, "r:t:2", task_id="t", attempt=2)
            complete_idempotent(ds, "r:t:2", {"doc": "DOC-1", "n": 3})
        rec = get_idempotent(ds, "r:t:2")
        assert rec["status"] == "completed"
        assert rec["result"] == {"doc": "DOC-1", "n": 3}
        assert rec["task_id"] == "t"
        assert rec["attempt"] == 2
        assert rec["completed_at"]

    def test_get_missing_returns_none(self, ds):
        """TC-TID-034: 记录不存在返回 None"""
        assert get_idempotent(ds, "no-such-key") is None

    def test_complete_bad_status_rejected(self):
        """TC-TID-035: 非法 status 拒绝"""
        with pytest.raises(IdempotencyKeyError):
            complete_idempotent(ds, "r:t:1", status="weird")


class TestRunIdempotent:
    """run_idempotent：只执行一次 + 重放取首次结果 + 异常可重试"""

    def test_executes_once_and_replay_returns_first_result(self, ds):
        """TC-TID-040: 首次执行、重放不执行 fn 且返回首次结果"""
        calls = []

        def fn(inner_ds):
            calls.append(1)
            return {"doc": "DOC-9"}

        first = run_idempotent(ds, "r:t:1", fn, task_id="t", workflow_run_id="r",
                               attempt=1)
        second = run_idempotent(ds, "r:t:1", fn, task_id="t", workflow_run_id="r",
                                attempt=1)

        assert first["status"] == "executed"
        assert first["result"] == {"doc": "DOC-9"}
        assert second["status"] == "duplicate"
        assert second["result"] == {"doc": "DOC-9"}   # 重放返回首次结果
        assert len(calls) == 1                        # fn 未被二次调用

    def test_replay_of_unfinished_claim_returns_none_result(self, ds):
        """TC-TID-041: 已领取但未回写 → 重放不执行、结果为 None"""
        calls = []

        with ds.transaction():
            claim_idempotent(ds, "r:t:5", task_id="t", attempt=5)
        out = run_idempotent(ds, "r:t:5", lambda d: calls.append(1),
                             task_id="t", attempt=5)
        assert out["status"] == "duplicate"
        assert out["result"] is None
        assert calls == []

    def test_exception_rolls_back_key_and_can_retry(self, ds):
        """TC-TID-042: fn 抛异常 → 键随事务回滚 → 可安全重试"""
        def boom(inner_ds):
            raise RuntimeError("boom")

        with pytest.raises(RuntimeError):
            run_idempotent(ds, "r:t:6", boom, task_id="t", attempt=6)
        assert get_idempotent(ds, "r:t:6") is None   # 去重账未被污染

        out = run_idempotent(ds, "r:t:6", lambda d: "ok", task_id="t", attempt=6)
        assert out["status"] == "executed"
        assert out["result"] == "ok"

    def test_cron_window_scope(self, ds):
        """TC-TID-043: cron 窗口键同口径去重（§9.5）"""
        key = build_cron_idem_key("act-1", "2026-10-02T17:00")
        calls = []

        def fn(inner_ds):
            calls.append(1)
            return "ticked"

        run_idempotent(ds, key, fn, scope="cron_window")
        out = run_idempotent(ds, key, fn, scope="cron_window")
        assert out["status"] == "duplicate"
        assert out["result"] == "ticked"
        assert calls == [1]
        assert get_idempotent(ds, key)["scope"] == "cron_window"

    def test_different_attempt_keys_are_independent(self, ds):
        """TC-TID-044: 不同 attempt 是不同键，各自可执行一次（重试语义）"""
        calls = []
        for attempt in (1, 2):
            out = run_idempotent(ds, build_idem_key("r", "t", attempt),
                                 lambda d, a=attempt: calls.append(a) or a,
                                 task_id="t", workflow_run_id="r", attempt=attempt)
            assert out["status"] == "executed"
        assert calls == [1, 2]


def test_module_exposes_no_delete_api():
    """TC-TID-050: 去重账不被本模块删除（无 delete/drop API）"""
    import meta.core.task_idempotency as mod

    for forbidden in ("delete_idempotent", "drop_table", "clear_idempotency"):
        assert not hasattr(mod, forbidden), forbidden