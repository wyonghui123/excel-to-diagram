# -*- coding: utf-8 -*-
"""M1 验收：employees → employment / assignment 回填（规格 §3.5 / §3.6 / C10）。

覆盖：
  - 默认 dry-run 零写入，报告可复现；
  - --apply 后按员工生成 employment / assignment，映射岗位、组织、法人；
  - 无岗位时用 security_org_id 唯一映射解析组织；解析不到只建 employment；
  - contractor 走 external_worker 不进入 employment（计数入 excluded）；
  - 离职员工映射为 ended，并写 service_end_date / assignment.effective_end_date；
  - 幂等：重复 apply 不新增行；
  - 双读校验报告员工缺口。
"""
from meta.jobs import backfill_employment_assignment as job
from meta.tests.factories import _hcm_helpers as h


def _make_ds():
    conn = h.connect()
    h.create_hcm_core_schema(conn, with_tenant=True)
    return conn


def _seed(conn):
    h.seed(conn, 'org_unit', [
        {'id': 1, 'code': 'HQ', 'name': '总部', 'legal_entity_id': 5,
         'security_org_id': 100, 'tenant_id': 1},
        {'id': 2, 'code': 'BR', 'name': '分部', 'legal_entity_id': 6,
         'security_org_id': 101, 'tenant_id': 1},
    ])
    h.seed(conn, 'position', [
        {'id': 10, 'code': 'POS-10', 'title': '后端工程师', 'org_unit_id': 1,
         'status': 'active', 'tenant_id': 1},
    ])
    h.seed(conn, 'person_profile', [
        {'id': 1, 'party_id': 1001},
        {'id': 2, 'party_id': 1002},
        {'id': 3, 'party_id': 1003},
        {'id': 5, 'party_id': 1005},
        {'id': 6, 'party_id': 1006},
    ])
    h.seed(conn, 'employees', [
        # 1: 有岗位 → employment + assignment（组织来自 position）
        {'id': 1, 'person_profile_id': 1, 'org_id': 100, 'position': '后端工程师',
         'position_id': 10, 'employment_type': 'full_time', 'status': 'active',
         'hire_date': '2026-01-05', 'tenant_id': 1},
        # 2: 无岗位，但 security_org_id 唯一映射到人事组织 2
        {'id': 2, 'person_profile_id': 2, 'org_id': 101, 'position': None,
         'position_id': None, 'employment_type': 'full_time', 'status': 'active',
         'hire_date': '2026-02-01', 'tenant_id': 1},
        # 3: 合同工 → external_worker，不进入 employment
        {'id': 3, 'person_profile_id': 3, 'org_id': 100, 'position': '外包',
         'position_id': 10, 'employment_type': 'contractor', 'status': 'active',
         'hire_date': '2026-03-01', 'tenant_id': 1},
        # 4: 缺 person_profile → 跳过
        {'id': 4, 'person_profile_id': 99, 'org_id': 100, 'position': None,
         'position_id': None, 'employment_type': 'full_time', 'status': 'active',
         'hire_date': '2026-03-15', 'tenant_id': 1},
        # 5: 组织无法解析 → 只建 employment，法人回退默认值
        {'id': 5, 'person_profile_id': 5, 'org_id': 999, 'position': None,
         'position_id': None, 'employment_type': 'fixed_term', 'status': 'active',
         'hire_date': '2026-04-01', 'tenant_id': 1},
    ])
    # 6: 离职 → ended + 结束日期（列集与上面不同，单独一批插入）
    h.seed(conn, 'employees', [
        {'id': 6, 'person_profile_id': 6, 'org_id': 100, 'position': '后端工程师',
         'position_id': 10, 'employment_type': 'full_time', 'status': 'terminated',
         'hire_date': '2025-01-01', 'termination_date': '2026-06-30', 'tenant_id': 1},
    ])


def _count(conn, table):
    return conn.execute('SELECT COUNT(*) FROM %s' % table).fetchone()[0]


def test_dry_run_reports_without_writing():
    conn = _make_ds()
    _seed(conn)

    report = job.run(conn, tenant=1, apply=False, default_legal_entity_id=9)

    assert report['apply'] is False
    assert report['total_employees'] == 6
    assert report['planned_employment'] == 4
    assert report['planned_assignment'] == 3
    assert report['excluded'] == {'external_worker_required': 1}
    assert report['skipped']['missing_person'] == 1
    assert report['skipped']['missing_org_unit'] == 1
    assert _count(conn, 'employment') == 0
    assert _count(conn, 'assignment') == 0


def test_apply_creates_employment_and_assignment():
    conn = _make_ds()
    _seed(conn)

    report = job.run(conn, tenant=1, apply=True, default_legal_entity_id=9)

    assert report['created_employment'] == 4
    assert report['created_assignment'] == 3
    assert _count(conn, 'employment') == 4
    assert _count(conn, 'assignment') == 3

    # employee 1：法人来自岗位归属组织；assignment 带岗位与旧职位名
    row = conn.execute(
        'SELECT legal_entity_id, status, employment_type FROM employment '
        'WHERE employee_id = 1').fetchone()
    assert row == (5, 'active', 'full_time')
    row = conn.execute(
        'SELECT org_unit_id, position_id, source, is_primary, legacy_position_title '
        'FROM assignment WHERE employment_id = ('
        'SELECT id FROM employment WHERE employee_id = 1)').fetchone()
    assert row == (1, 10, 'migration', 1, '后端工程师')

    # employee 2：组织来自 security_org_id 唯一映射
    row = conn.execute(
        'SELECT a.org_unit_id FROM assignment a '
        'JOIN employment e ON e.id = a.employment_id WHERE e.employee_id = 2'
    ).fetchone()
    assert row[0] == 2

    # employee 5：只建 employment，法人回退默认值
    row = conn.execute(
        'SELECT legal_entity_id FROM employment WHERE employee_id = 5').fetchone()
    assert row[0] == 9
    assert conn.execute(
        'SELECT COUNT(*) FROM assignment WHERE employment_id = ('
        'SELECT id FROM employment WHERE employee_id = 5)').fetchone()[0] == 0

    # employee 6：离职映射为 ended
    row = conn.execute(
        'SELECT status, service_end_date FROM employment WHERE employee_id = 6'
    ).fetchone()
    assert row == ('ended', '2026-06-30')
    row = conn.execute(
        'SELECT status, effective_end_date FROM assignment '
        'WHERE employment_id = (SELECT id FROM employment WHERE employee_id = 6)'
    ).fetchone()
    assert row == ('ended', '2026-06-30')


def test_apply_is_idempotent():
    conn = _make_ds()
    _seed(conn)

    job.run(conn, tenant=1, apply=True, default_legal_entity_id=9)
    report = job.run(conn, tenant=1, apply=True, default_legal_entity_id=9)

    assert report['created_employment'] == 0
    assert report['created_assignment'] == 0
    assert report['existing_employment'] == 4
    assert report['existing_assignment'] == 3
    assert _count(conn, 'employment') == 4
    assert _count(conn, 'assignment') == 3


def test_dual_read_reports_gaps():
    conn = _make_ds()
    _seed(conn)

    job.run(conn, tenant=1, apply=True, default_legal_entity_id=9)
    dual = job.run(conn, tenant=1, apply=False,
                   default_legal_entity_id=9)['dual_read']

    assert dual['employees'] == 6
    assert dual['employments'] == 4
    assert dual['assignments'] == 3
    # 合同工与缺 person_profile 的员工仍无 employment（预期缺口）
    assert dual['employees_without_employment'] == 2
    assert dual['employee_ids_without_employment'] == [3, 4]