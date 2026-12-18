# -*- coding: utf-8 -*-
"""EX-01~EX-08 测试共用小工具（非 pytest 自动收集）。"""
from __future__ import annotations

import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

from meta.services import expense_service as svc
from meta.tests.shared.expense_test_env import (
    build_env,
    category,
    seed_employee,
    set_manager,
)

ACTOR_EMP = {'user_id': 1, 'employee_id': 21}
ACTOR_MGR = {'user_id': 2, 'employee_id': 22}
ACTOR_AUDIT = {'user_id': 3, 'employee_id': 23}


def make_env(tmp_path):
    return build_env(tmp_path)


def seed_actors(ds):
    seed_employee(ds, employee_id=22, name='经理', user_id=2, party_id=102)
    seed_employee(ds, employee_id=23, name='审计员', user_id=3, party_id=103)


def create_claim(ds, **header):
    cat = category(ds, 'PER_DIEM')
    data = {
        'requester_employee_id': 21, 'org_id': 9, 'currency_id': 1,
        'title': '报销测试',
    }
    data.update(header)
    lines = [{
        'expense_category_id': cat['id'], 'expense_date': '2026-12-10',
        'description': '差旅补贴', 'original_amount': 300,
        'funding_source': 'employee_personal',
    }]
    claim = svc.create_claim(ds, data, lines=lines, actor=ACTOR_EMP)
    ds.commit()
    return claim
