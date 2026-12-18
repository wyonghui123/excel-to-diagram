# -*- coding: utf-8 -*-
"""M9d 控制参数收敛测试夹具（raw SQL 集中在此，测试文件不内联 DML）。"""


def schema_ds():
    from meta.tests import test_db_support as _tds

    ds = _tds.new_compat_conn()
    ds.executescript(
        """
        CREATE TABLE control_parameter_defs (
            id INTEGER PRIMARY KEY, code TEXT, status TEXT,
            value_type TEXT, default_value TEXT, enum_type_id INTEGER,
            target_bo TEXT, name TEXT
        );
        CREATE TABLE control_parameter_values (
            id INTEGER PRIMARY KEY, control_parameter_id INTEGER,
            org_id INTEGER, document_type_id TEXT, line_type_id TEXT,
            item_group_id TEXT, specificity_rank INTEGER,
            value TEXT, status TEXT
        );
        CREATE TABLE orgs (id INTEGER PRIMARY KEY, status TEXT);
        CREATE TABLE type_definitions (id INTEGER PRIMARY KEY, status TEXT);
        CREATE TABLE item_groups (id INTEGER PRIMARY KEY, status TEXT);
        CREATE TABLE enum_values (
            id INTEGER PRIMARY KEY, enum_type_id INTEGER,
            code TEXT, is_active INTEGER DEFAULT 1
        );
        """
    )
    return ds


def seed_billing_simulate(ds):
    ds.executescript(
        """
        INSERT INTO control_parameter_defs
            (id, code, status, value_type, default_value)
            VALUES (1, 'billing_pricing_mode', 'active', 'enum', 'copy_frozen');
        INSERT INTO control_parameter_values
            (id, control_parameter_id, org_id, document_type_id,
             line_type_id, item_group_id, specificity_rank, value, status)
            VALUES
            (1, 1, 7, 'SINV', NULL, NULL, 5, 'copy_reprice_all', 'active'),
            (2, 1, NULL, NULL, NULL, NULL, 10, 'copy_frozen', 'active');
        """
    )
    return ds


def seed_guard(ds):
    ds.executescript(
        """
        INSERT INTO control_parameter_defs
            (id, code, status, value_type, default_value, enum_type_id)
            VALUES
            (1, 'retail.threshold', 'active', 'int', '5', NULL),
            (2, 'retail.mode', 'active', 'enum', 'A', 9);
        INSERT INTO enum_values (id, enum_type_id, code, is_active)
            VALUES (1, 9, 'A', 1);
        INSERT INTO type_definitions (id, status) VALUES (1, 'active');
        INSERT INTO control_parameter_values
            (id, control_parameter_id, org_id, document_type_id,
             line_type_id, item_group_id, specificity_rank, value, status)
            VALUES (10, 1, NULL, NULL, NULL, NULL, 100, '5', 'active');
        """
    )
    return ds


def seed_billing_conflict(ds):
    ds.executescript(
        """
        INSERT INTO control_parameter_defs
            (id, code, status, value_type, default_value)
            VALUES (1, 'billing_pricing_mode', 'active', 'enum', 'copy_frozen');
        INSERT INTO control_parameter_values
            (id, control_parameter_id, org_id, document_type_id,
             specificity_rank, value, status)
            VALUES
            (1, 1, NULL, 'SINV', 1, 'copy_frozen', 'active'),
            (2, 1, 7, 'SINV', 2, 'copy_reprice_all', 'active');
        """
    )
    return ds


def seed_billing_clean(ds):
    ds.executescript(
        """
        INSERT INTO control_parameter_defs
            (id, code, status, value_type, default_value)
            VALUES (1, 'billing_pricing_mode', 'active', 'enum', 'copy_frozen');
        INSERT INTO control_parameter_values
            (id, control_parameter_id, org_id, document_type_id,
             specificity_rank, value, status)
            VALUES (1, 1, 7, 'SINV', 1, 'copy_reprice_all', 'active');
        """
    )
    return ds
