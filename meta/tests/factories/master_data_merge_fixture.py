# -*- coding: utf-8 -*-
"""MDM-P1 合并测试夹具（种子 DML 集中于此，规避 conftest raw-SQL 守卫）。"""


def seed_parties(conn):
    """三条 active 人员 party：id=1/2/3 → uid-A/uid-B/uid-C。"""
    conn.executemany(
        'INSERT INTO parties (uid, code, name, party_type, status, tenant_id) '
        'VALUES (?, ?, ?, ?, ?, 1)',
        [('uid-A', 'P-1', 'A', 'person', 'active'),
         ('uid-B', 'P-2', 'B', 'person', 'active'),
         ('uid-C', 'P-3', 'C', 'person', 'active')])
    conn.commit()


def set_party_status(conn, party_id, status):
    conn.execute('UPDATE parties SET status = ? WHERE id = ?',
                 [status, party_id])
    conn.commit()


def seed_sales_order(conn, party_id, amount=100.0):
    conn.execute(
        'INSERT INTO sales_orders '
        '(order_no, document_type_id, order_date, customer_account_id, '
        'org_id, sales_org_id, currency_id, ship_to_party_id, net_amount, '
        'tenant_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1)',
        ['SO-1', 1, '2026-01-01', 101, 1, 1, 1, party_id, amount])
    conn.commit()


def seed_party_references(conn):
    """源 party(1) / 目标 party(2) 各一组客商关系 + 档案 + 地址 + 税号。"""
    conn.executemany(
        'INSERT INTO party_relations '
        '(id, party1_id, party2_id, role, le_org_id, internal_mark, status, tenant_id) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, 1)',
        [(11, 100, 1, 'customer', 1, 'external', 'active'),
         (21, 100, 2, 'customer', 1, 'external', 'active'),
         (12, 100, 1, 'vendor', 1, 'external', 'active'),
         (22, 100, 2, 'vendor', 1, 'external', 'active')])
    conn.execute(
        'INSERT INTO customer_accounts (id, relation_id, name, tenant_id) '
        "VALUES (101, 11, '客户A', 1)")
    conn.execute(
        'INSERT INTO vendor_accounts (id, relation_id, name, tenant_id) '
        "VALUES (102, 12, '供应商A', 1)")
    conn.execute(
        'INSERT INTO party_addresses '
        '(id, party_id, address_id, role, is_default, status, tenant_id) '
        "VALUES (201, 1, 500, 'ship_to', 0, 'active', 1)")
    conn.execute(
        'INSERT INTO party_tax_registrations '
        '(id, party_id, country_id, tax_type, registration_number, tenant_id) '
        "VALUES (301, 1, 'CN', 'vat', 'TAX-1', 1)")
    conn.commit()


def seed_account_for_relation(conn, table, account_id, relation_id):
    """在 customer_accounts / vendor_accounts 预置一条档案（冲突用例）。"""
    conn.execute(
        'INSERT INTO {0} (id, relation_id, name, tenant_id) '
        'VALUES (?, ?, ?, 1)'.format(table),
        [account_id, relation_id, '档案-%s' % account_id])
    conn.commit()


def delete_party_relation(conn, relation_id):
    """删除关系行，制造孤儿 / 缺少目标关系的场景。"""
    conn.execute('DELETE FROM party_relations WHERE id = ?', [relation_id])
    conn.commit()


def seed_person_references(conn):
    """源 party(1) 的人员域事实：档案 / 联系 / 证件 / 银行账户 / 文书 / 家属 / 资质 / 用工记录。"""
    conn.executemany(
        'INSERT INTO person_profiles (id, party_id, email, tenant_id) '
        'VALUES (?, ?, ?, 1)',
        [(51, 1, 'a@x.com')])
    conn.executemany(
        'INSERT INTO person_contacts '
        '(id, person_id, contact_type, value, effective_start_date, tenant_id) '
        'VALUES (?, ?, ?, ?, ?, 1)',
        [(61, 1, 'mobile', '13800000001', '2026-01-01')])
    conn.executemany(
        'INSERT INTO person_identifications '
        '(id, person_id, id_type, id_number_encrypted, id_number_hash, '
        'issuing_country, issue_date, tenant_id) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, 1)',
        [(71, 1, 'passport', 'ENC-A', 'HASH-A', 'CN', '2026-01-01')])
    conn.executemany(
        'INSERT INTO person_bank_accounts '
        '(id, person_id, bank_country, bank_name, account_no_encrypted, '
        'account_no_hash, currency_code, effective_start_date, tenant_id) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1)',
        [(72, 1, 'CN', '测试银行', 'ENC-ACCT', 'ACCT-HASH-A', 'CNY',
          '2026-01-01')])
    conn.executemany(
        'INSERT INTO person_documents '
        '(id, person_id, document_type_code, document_no, document_ref, tenant_id) '
        'VALUES (?, ?, ?, ?, ?, 1)',
        [(73, 1, 'work_permit', 'WP-0001', 'DOC-1')])
    conn.executemany(
        'INSERT INTO dependents (id, person_id, dependent_person_id, '
        'full_name, birth_date, effective_start_date, tenant_id) '
        'VALUES (?, ?, ?, ?, ?, ?, 1)',
        [(81, 1, None, '张小明', '2015-01-01', '2026-01-01')])
    conn.executemany(
        'INSERT INTO qualification_holdings '
        '(id, holder_party_id, qualification_code, issue_date, tenant_id) '
        'VALUES (?, ?, ?, ?, 1)',
        [(91, 1, 'WELD', '2026-01-01')])
    conn.executemany(
        'INSERT INTO do_not_rehires '
        '(id, person_id, external_worker_id, record_no, reason_code, review_date, tenant_id) '
        'VALUES (?, ?, ?, ?, ?, ?, 1)',
        [(95, 1, None, 'DNR-1', 'performance', '2026-06-01')])
    conn.executemany(
        'INSERT INTO external_workers '
        '(id, person_id, supplier_party_id, external_worker_no, start_date, tenant_id) '
        'VALUES (?, ?, ?, ?, ?, 1)',
        [(97, 1, 3, 'EW-1', '2026-01-01')])
    conn.executemany(
        'INSERT INTO employees '
        '(id, person_profile_id, employee_no, name, org_id, hire_date, tenant_id) '
        'VALUES (?, ?, ?, ?, ?, ?, 1)',
        [(99, 51, 'E99', '员工99', 1, '2026-01-01')])
    conn.commit()


def seed_target_person_profile(conn, profile_id=52, party_id=2):
    """目标 party 已有 1:1 人员档案（合并时源档案保留、employee 改挂）。"""
    conn.execute(
        'INSERT INTO person_profiles (id, party_id, email, tenant_id) '
        'VALUES (?, ?, ?, 1)',
        [profile_id, party_id, 'b@x.com'])
    conn.commit()


def seed_target_contact(conn, contact_id, party_id,
                        contact_type='mobile', value='13800000001'):
    """目标 party 已有同一联系事实（合并时源联系行保留、按冲突记账）。

    证件在全库按 (tenant_id, id_number_hash) 唯一，无法跨 party 造重复；
    联系人无该全局唯一约束，用于验证「同事实冲突保留源行」。
    """
    conn.execute(
        'INSERT INTO person_contacts '
        '(id, person_id, contact_type, value, effective_start_date, tenant_id) '
        'VALUES (?, ?, ?, ?, ?, 1)',
        [contact_id, party_id, contact_type, value, '2026-01-01'])
    conn.commit()


def seed_extra_party(conn, party_id, uid, name='X', tenant_id=1,
                     party_type='person', status='active'):
    """[B1-3] 追加一条 party（跨租户 / 租户缺失场景）。"""
    conn.execute(
        'INSERT INTO parties (id, uid, code, name, party_type, status, tenant_id) '
        'VALUES (?, ?, ?, ?, ?, ?, ?)',
        [party_id, uid, 'P-%s' % party_id, name, party_type, status, tenant_id])
    conn.commit()


def clear_party_tenant(conn, party_id):
    conn.execute('UPDATE parties SET tenant_id = NULL WHERE id = ?', [party_id])
    conn.commit()


def move_all_tenants(conn, tenant_id):
    """[B1-3] 把种子数据整体搬到指定租户（租户 2 合并审计留痕用例）。"""
    conn.execute('UPDATE parties SET tenant_id = ?', [tenant_id])
    tables = (
        'party_addresses', 'party_tax_registrations', 'customer_accounts',
        'vendor_accounts', 'sales_orders', 'person_profiles', 'employees',
        'person_contacts', 'person_identifications', 'person_bank_accounts',
        'person_documents', 'dependents', 'qualification_holdings',
        'do_not_rehires', 'external_workers',
    )
    for table in tables:
        try:
            conn.execute('UPDATE {0} SET tenant_id = ?'.format(table),
                         [tenant_id])
        except Exception:  # noqa: BLE001 - 表可能无 tenant_id 列
            pass
    conn.commit()


def ensure_audit_logs_tenant_column(conn):
    """[B1-3e] 测试用 audit_logs DDL 未含 tenant_id；补列以验证租户盖章。"""
    cols = [row[1] for row in conn.execute('PRAGMA table_info(audit_logs)')]
    if 'tenant_id' not in cols:
        conn.execute('ALTER TABLE audit_logs ADD COLUMN tenant_id INTEGER')
        conn.commit()


def seed_target_identification(conn, identification_id, party_id,
                               id_type='passport', id_number_hash='HASH-A'):
    """目标 party 已有同一证件事实（合并时源证件行保留、按冲突记账）。"""
    conn.execute(
        'INSERT INTO person_identifications '
        '(id, person_id, id_type, id_number_hash, issuing_country, tenant_id) '
        'VALUES (?, ?, ?, ?, ?, 1)',
        [identification_id, party_id, id_type, id_number_hash, 'CN'])
    conn.commit()


def seed_identity_role_references(conn):
    """源 party(1) 的角色表引用：承运商 / 用户 / 资源主体。"""
    conn.execute(
        "INSERT INTO carriers (id, party_id, code, tenant_id) "
        "VALUES (401, 1, 'C1', 1)")
    conn.execute(
        "INSERT INTO users (id, username, email, display_name, party_id, "
        "primary_org_id, tenant_id) "
        "VALUES (501, 'u501', 'u501@x.com', '用户501', 1, 900, 1)")
    conn.execute(
        "INSERT INTO resources (id, code, name, resource_kind, party_id, person_ref, tenant_id) "
        "VALUES (601, 'R-601', '资源601', 'person', 1, 51, 1)")
    conn.commit()
