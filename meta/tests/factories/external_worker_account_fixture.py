# -*- coding: utf-8 -*-
"""外部人员账号开通（P0-5）测试夹具。

按仓库约定：测试文件只写 DDL，DML 统一集中在本 factory，规避
``meta/tests/conftest.py`` 的 raw-SQL 守卫。
"""


def seed_party(conn, party_id=11, name=None, party_type='person',
               status='active', tenant_id=1):
    name = name or '张外部'
    conn.execute(
        'INSERT INTO parties (id, code, name, party_type, status, tenant_id) '
        'VALUES (?, ?, ?, ?, ?, ?)',
        [party_id, 'PTY-%s' % party_id, name, party_type, status, tenant_id])
    conn.commit()


def seed_person_profile(conn, profile_id=21, party_id=11,
                        email='worker@example.com', tenant_id=1):
    conn.execute(
        'INSERT INTO person_profiles (id, party_id, email, tenant_id) '
        'VALUES (?, ?, ?, ?)',
        [profile_id, party_id, email, tenant_id])
    conn.commit()


def seed_person_contact(conn, contact_id=41, person_id=11,
                        contact_type='email', value='contact@example.com',
                        is_primary=1, tenant_id=1):
    conn.execute(
        'INSERT INTO person_contacts '
        '(id, person_id, contact_type, value, is_primary, '
        'effective_start_date, tenant_id) '
        'VALUES (?, ?, ?, ?, ?, ?, ?)',
        [contact_id, person_id, contact_type, value, is_primary,
         '2026-01-01', tenant_id])
    conn.commit()


def seed_external_worker(conn, worker_id=31, person_id=11,
                         external_worker_no='EW-0001',
                         worker_category='contractor', status='active',
                         user_id=None, tenant_id=1):
    conn.execute(
        'INSERT INTO external_workers '
        '(id, person_id, external_worker_no, worker_category, status, '
        'user_id, tenant_id) '
        'VALUES (?, ?, ?, ?, ?, ?, ?)',
        [worker_id, person_id, external_worker_no, worker_category, status,
         user_id, tenant_id])
    conn.commit()


def seed_user(conn, user_id=71, username='existing-user',
              email='existing@example.com', display_name=None,
              party_id=None, status='active', tenant_id=1):
    display_name = display_name or '已存在用户'
    conn.execute(
        'INSERT INTO users (id, username, email, display_name, party_id, '
        'password_hash, status, must_change_password, token_version, '
        'tenant_id) VALUES (?, ?, ?, ?, ?, ?, ?, 0, 0, ?)',
        [user_id, username, email, display_name, party_id,
         'PBKDF2$100000$salt$hash', status, tenant_id])
    conn.commit()


def seed_permission_set(conn, permission_set_id=81, code='external_worker',
                        name=None, is_system=1, is_active=1):
    name = name or '外部人员'
    conn.execute(
        'INSERT INTO permission_sets (id, code, name, description, '
        'is_system, is_active) VALUES (?, ?, ?, ?, ?, ?)',
        [permission_set_id, code, name, '', is_system, is_active])
    conn.commit()


# ── 离场守卫种子（资产 / 权限 / 工时） ──────────────────────────────────

def seed_worker_asset(conn, asset_id=101, external_worker_id=31,
                      equipment_id=201, status='assigned',
                      returned_at=None, tenant_id=1):
    conn.execute(
        'INSERT INTO external_worker_assets '
        '(id, external_worker_id, equipment_id, issued_at, returned_at, '
        'status, tenant_id) VALUES (?, ?, ?, ?, ?, ?, ?)',
        [asset_id, external_worker_id, equipment_id, '2026-01-01',
         returned_at, status, tenant_id])
    conn.commit()


def seed_security_access(conn, access_id=111, external_worker_id=31,
                         access_no='ACC-0001', access_type='site',
                         status='active', revoked_at=None, tenant_id=1):
    conn.execute(
        'INSERT INTO security_accesses '
        '(id, access_no, external_worker_id, access_type, granted_at, '
        'revoked_at, status, tenant_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
        [access_id, access_no, external_worker_id, access_type, '2026-01-01',
         revoked_at, status, tenant_id])
    conn.commit()


def seed_work_order(conn, work_order_id=121, external_worker_id=31,
                    work_order_no='WO-0001', status='active',
                    engagement_id=131, tenant_id=1):
    conn.execute(
        'INSERT INTO external_work_orders '
        '(id, engagement_id, work_order_no, external_worker_id, status, '
        'tenant_id) VALUES (?, ?, ?, ?, ?, ?)',
        [work_order_id, engagement_id, work_order_no, external_worker_id,
         status, tenant_id])
    conn.commit()


def seed_timesheet(conn, timesheet_id=141, external_work_order_id=121,
                   timesheet_no='TS-0001', status='submitted',
                   total_hours=8, tenant_id=1):
    conn.execute(
        'INSERT INTO timesheets '
        '(id, timesheet_no, external_work_order_id, period_start, period_end, '
        'status, total_hours, tenant_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
        [timesheet_id, timesheet_no, external_work_order_id, '2026-01-01',
         '2026-01-07', status, total_hours, tenant_id])
    conn.commit()


# ── 离场守卫种子（资产 / 权限 / 工时） ──────────────────────────────────

def seed_worker_asset(conn, asset_id=101, external_worker_id=31,
                      equipment_id=201, status='assigned',
                      returned_at=None, tenant_id=1):
    conn.execute(
        'INSERT INTO external_worker_assets '
        '(id, external_worker_id, equipment_id, issued_at, returned_at, '
        'status, tenant_id) VALUES (?, ?, ?, ?, ?, ?, ?)',
        [asset_id, external_worker_id, equipment_id, '2026-01-01',
         returned_at, status, tenant_id])
    conn.commit()


def seed_security_access(conn, access_id=111, external_worker_id=31,
                         access_no='ACC-0001', access_type='site',
                         status='active', revoked_at=None, tenant_id=1):
    conn.execute(
        'INSERT INTO security_accesses '
        '(id, access_no, external_worker_id, access_type, granted_at, '
        'revoked_at, status, tenant_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
        [access_id, access_no, external_worker_id, access_type, '2026-01-01',
         revoked_at, status, tenant_id])
    conn.commit()


def seed_work_order(conn, work_order_id=121, external_worker_id=31,
                    work_order_no='WO-0001', status='active',
                    engagement_id=131, tenant_id=1):
    conn.execute(
        'INSERT INTO external_work_orders '
        '(id, engagement_id, work_order_no, external_worker_id, status, '
        'tenant_id) VALUES (?, ?, ?, ?, ?, ?)',
        [work_order_id, engagement_id, work_order_no, external_worker_id,
         status, tenant_id])
    conn.commit()


def seed_timesheet(conn, timesheet_id=141, external_work_order_id=121,
                   timesheet_no='TS-0001', status='submitted',
                   total_hours=8, tenant_id=1):
    conn.execute(
        'INSERT INTO timesheets '
        '(id, timesheet_no, external_work_order_id, period_start, period_end, '
        'status, total_hours, tenant_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
        [timesheet_id, timesheet_no, external_work_order_id, '2026-01-01',
         '2026-01-07', status, total_hours, tenant_id])
    conn.commit()


# ── 场景改写（DML 集中于此，测试文件只调用） ────────────────────────────

def set_worker_category(conn, worker_id=31, worker_category='gig'):
    conn.execute(
        'UPDATE external_workers SET worker_category = ? WHERE id = ?',
        [worker_category, worker_id])
    conn.commit()


def set_party_type(conn, party_id=11, party_type='organization'):
    conn.execute(
        'UPDATE parties SET party_type = ? WHERE id = ?',
        [party_type, party_id])
    conn.commit()


def set_party_status(conn, party_id=11, status='inactive'):
    conn.execute(
        'UPDATE parties SET status = ? WHERE id = ?', [status, party_id])
    conn.commit()


def set_timesheet_status(conn, timesheet_id=141, status='approved'):
    conn.execute(
        'UPDATE timesheets SET status = ? WHERE id = ?',
        [status, timesheet_id])
    conn.commit()


def set_timesheet_status(conn, timesheet_id=141, status='approved'):
    conn.execute(
        'UPDATE timesheets SET status = ? WHERE id = ?',
        [status, timesheet_id])
    conn.commit()


def clear_person_profiles(conn):
    conn.execute('DELETE FROM person_profiles')
    conn.commit()


def clear_person_contacts(conn):
    conn.execute('DELETE FROM person_contacts')
    conn.commit()


def clear_parties(conn):
    conn.execute('DELETE FROM parties')
    conn.commit()