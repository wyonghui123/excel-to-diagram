# -*- coding: utf-8 -*-
"""MDM-P1 合并测试夹具（种子 DML 集中于此，规避 conftest raw-SQL 守卫）。"""


def seed_parties(conn):
    """三条 active 人员 party：id=1/2/3 → uid-A/uid-B/uid-C。"""
    conn.executemany(
        'INSERT INTO parties (uid, name, party_type, status, tenant_id) '
        'VALUES (?, ?, ?, ?, 1)',
        [('uid-A', 'A', 'person', 'active'),
         ('uid-B', 'B', 'person', 'active'),
         ('uid-C', 'C', 'person', 'active')])
    conn.commit()


def set_party_status(conn, party_id, status):
    conn.execute('UPDATE parties SET status = ? WHERE id = ?',
                 [status, party_id])
    conn.commit()


def seed_sales_order(conn, party_id, amount=100.0):
    conn.execute('INSERT INTO sales_orders (party_id, amount) VALUES (?, ?)',
                 [party_id, amount])
    conn.commit()


def seed_party_references(conn):
    """源 party(1) / 目标 party(2) 各一组客商关系 + 档案 + 地址 + 税号。"""
    conn.executemany(
        'INSERT INTO party_relations '
        '(id, party1_id, party2_id, role, le_org_id, status, tenant_id) '
        'VALUES (?, ?, ?, ?, ?, ?, 1)',
        [(11, 100, 1, 'customer', 1, 'active'),
         (21, 100, 2, 'customer', 1, 'active'),
         (12, 100, 1, 'vendor', 1, 'active'),
         (22, 100, 2, 'vendor', 1, 'active')])
    conn.execute(
        'INSERT INTO customer_accounts (id, relation_id, tenant_id) '
        'VALUES (101, 11, 1)')
    conn.execute(
        'INSERT INTO vendor_accounts (id, relation_id, tenant_id) '
        'VALUES (102, 12, 1)')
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
        'INSERT INTO {0} (id, relation_id, tenant_id) VALUES (?, ?, 1)'.format(table),
        [account_id, relation_id])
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
        'INSERT INTO person_contacts (id, person_id, contact_type, value, tenant_id) '
        'VALUES (?, ?, ?, ?, 1)',
        [(61, 1, 'mobile', '13800000001')])
    conn.executemany(
        'INSERT INTO person_identifications '
        '(id, person_id, id_type, id_number_hash, issuing_country, tenant_id) '
        'VALUES (?, ?, ?, ?, ?, 1)',
        [(71, 1, 'passport', 'HASH-A', 'CN')])
    conn.executemany(
        'INSERT INTO person_bank_accounts (id, person_id, account_no_hash, tenant_id) '
        'VALUES (?, ?, ?, 1)',
        [(72, 1, 'ACCT-HASH-A')])
    conn.executemany(
        'INSERT INTO person_documents '
        '(id, person_id, document_type_code, document_no, tenant_id) '
        'VALUES (?, ?, ?, ?, 1)',
        [(73, 1, 'work_permit', 'WP-0001')])
    conn.executemany(
        'INSERT INTO dependents (id, person_id, dependent_person_id, '
        'full_name, birth_date, tenant_id) VALUES (?, ?, ?, ?, ?, 1)',
        [(81, 1, None, '张小明', '2015-01-01')])
    conn.executemany(
        'INSERT INTO qualification_holdings '
        '(id, holder_party_id, qualification_code, issue_date, tenant_id) '
        'VALUES (?, ?, ?, ?, 1)',
        [(91, 1, 'WELD', '2026-01-01')])
    conn.executemany(
        'INSERT INTO do_not_rehires (id, person_id, external_worker_id, tenant_id) '
        'VALUES (?, ?, ?, 1)',
        [(95, 1, None)])
    conn.executemany(
        'INSERT INTO external_workers (id, person_id, supplier_party_id, tenant_id) '
        'VALUES (?, ?, ?, 1)',
        [(97, 1, 3)])
    conn.executemany(
        'INSERT INTO employees (id, person_profile_id, tenant_id) '
        'VALUES (?, ?, 1)',
        [(99, 51)])
    conn.commit()


def seed_target_person_profile(conn, profile_id=52, party_id=2):
    """目标 party 已有 1:1 人员档案（合并时源档案保留、employee 改挂）。"""
    conn.execute(
        'INSERT INTO person_profiles (id, party_id, email, tenant_id) '
        'VALUES (?, ?, ?, 1)',
        [profile_id, party_id, 'b@x.com'])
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
        "INSERT INTO users (id, party_id, primary_org_id, tenant_id) "
        "VALUES (501, 1, 900, 1)")
    conn.execute(
        "INSERT INTO resources (id, resource_kind, party_id, person_ref, tenant_id) "
        "VALUES (601, 'person', 1, 51, 1)")
    conn.commit()
