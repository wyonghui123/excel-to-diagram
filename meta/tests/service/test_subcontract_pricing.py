# -*- coding: utf-8 -*-
"""委外加工费取价（spec §15.7）测试；种子在 shared/subcontract_fixtures。"""

import pytest

from meta.services.subcontract_pricing_service import SubcontractPricingService
from meta.tests.shared.subcontract_fixtures import (
    SERVICE_ITEM_ID, SUPPLIER_ID, build_pricing,
)


def test_hit_supplier_specific_rate():
    conn, ds, ids = build_pricing()
    try:
        result = SubcontractPricingService(ds).resolve(
            SUPPLIER_ID, SERVICE_ITEM_ID, 'good', on_date='2026-11-28')
        assert result['matched'] is True
        assert result['unit_price'] == pytest.approx(8.5)
        assert result['rate_record_id'] == ids['good_id']
        assert result['defect_type'] == 'good'
        assert result['fallback'] is False
        assert result['currency'] == 'CNY'
    finally:
        conn.close()


def test_defect_type_falls_back_to_good():
    conn, ds, ids = build_pricing()
    try:
        result = SubcontractPricingService(ds).resolve(
            SUPPLIER_ID, SERVICE_ITEM_ID, 'process_defect',
            on_date='2026-11-28')
        assert result['matched'] is True
        assert result['defect_type'] == 'good'
        assert result['fallback'] is True
        assert result['unit_price'] == pytest.approx(8.5)
    finally:
        conn.close()


def test_rework_without_rate_is_zero():
    conn, ds, _ = build_pricing()
    try:
        result = SubcontractPricingService(ds).resolve(
            SUPPLIER_ID, SERVICE_ITEM_ID, 'good',
            on_date='2026-11-28', is_rework=True)
        assert result['matched'] is False
        assert result['unit_price'] == 0.0
    finally:
        conn.close()


def test_out_of_window_rate_not_matched():
    conn, ds, _ = build_pricing(valid_to='2020-01-01')
    try:
        result = SubcontractPricingService(ds).resolve(
            SUPPLIER_ID, SERVICE_ITEM_ID, 'good', on_date='2026-11-28')
        assert result['matched'] is False
        assert result['unit_price'] is None
    finally:
        conn.close()


def test_other_supplier_not_matched():
    conn, ds, _ = build_pricing()
    try:
        result = SubcontractPricingService(ds).resolve(
            9999, SERVICE_ITEM_ID, 'good', on_date='2026-11-28')
        assert result['matched'] is False
        assert result['unit_price'] is None
    finally:
        conn.close()
