# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 守卫测试只含 SQL 关键字用于扫描器正反例，不执行任何 SQL
"""T2-04 事件写入入口守卫（G2）：task_events 直插清零 + 账本配置单源。"""
from pathlib import Path

from meta.governance import runtime
from meta.tools import ptom_gate

_ROOT = Path(__file__).resolve().parents[3]


def test_task_events_direct_writes_are_zero_in_services():
    writes = ptom_gate.scan_event_direct_writes(_ROOT)
    offenders = {rel: sorted(tables) for rel, tables in writes.items()
                 if 'task_events' in tables}
    assert offenders == {}, offenders


def test_event_ledgers_task_events_only_writer_is_task_event_schema():
    cfg = runtime.load_yaml_file(
        _ROOT / 'meta/config/ptom_governance.yaml')
    ledger = cfg['event_ledgers']['task_events']
    assert ledger['append_only'] is True
    assert ledger['id_strategy'] == 'string_uuid'
    assert ledger['scan_service_direct_writes'] is True
    assert ledger['writers'] == ['meta/core/task_event_schema.py']
    # 事件词表与 record_task_event 白名单单源一致
    from meta.core.task_event_schema import EVENT_TYPES
    assert set(cfg['event_vocab']['task_event']) == set(EVENT_TYPES)


def test_scanner_detects_direct_insert_but_ignores_record_task_event(tmp_path):
    svc = tmp_path / 'meta' / 'services'
    svc.mkdir(parents=True)
    (svc / 'bad.py').write_text(
        "def f(ds):\n"
        "    ds.insert('task_events', {'id': 'x'})\n",
        encoding='utf-8')
    (svc / 'good.py').write_text(
        "from meta.core.task_event_schema import record_task_event\n"
        "def f(ds):\n"
        "    return record_task_event(ds, task_id='t', event_type='created')\n",
        encoding='utf-8')
    writes = ptom_gate.scan_event_direct_writes(tmp_path)
    assert writes == {'meta/services/bad.py': {'task_events'}}
