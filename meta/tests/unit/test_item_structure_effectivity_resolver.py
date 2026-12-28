# -*- coding: utf-8 -*-
"""effectivity 统一解析器单测（纯函数 + 数据源注入解析器）。

依据: docs/specs/spec-plm-config-effectivity-mbom-recon-2026-12-06.md
      FR-D5-01 ~ FR-D5-05 / §9.5 测试策略
覆盖: 日期闭区间边界、非日期区间 trim/数值/字典序、同类型 OR 与多类型 AND、
      变型表达式、上下文缺失/未命中、R19 区间重叠、R20 歧义、
      结构头多版本歧义、子表缺失 fail-open、resolve_structure 汇总。
"""
import pytest

from meta.services.item_structure_effectivity_resolver import (
    CODE_AMBIGUOUS,
    CODE_CONTEXT_INVALID,
    CODE_RANGE_OVERLAP,
    CODE_VERSION_AMBIGUOUS,
    EFFECTIVITY_TYPES,
    REASON_CONTEXT_MISSING,
    REASON_DATE_GATE_FAILED,
    REASON_IN_DATE_WINDOW,
    REASON_NO_MATCHING_WINDOW,
    REASON_OUT_DATE_WINDOW,
    EffectivityError,
    EffectivityResolver,
    check_component_ambiguity,
    context_has_non_date,
    covers,
    evaluate_line_effectivity,
    filter_effective_lines,
    normalize_as_of,
    normalize_context,
    normalize_range_bounds,
    normalize_variant_expr,
    range_contains,
    ranges_overlap,
    validate_line_effectivity_rows,
    variant_matches,
)

pytestmark = pytest.mark.unit

AS_OF = '2026-06-01'


# ─────────────────────────────────────────────────────────────────────────────
# 纯函数：日期闸门
# ─────────────────────────────────────────────────────────────────────────────

class TestDateGate:

    def test_covers_closed_interval_boundaries(self):
        assert covers('2026-01-01', '2026-01-01', '2026-01-31') is True
        assert covers('2026-01-31', '2026-01-01', '2026-01-31') is True
        assert covers('2025-12-31', '2026-01-01', '2026-01-31') is False
        assert covers('2026-02-01', '2026-01-01', '2026-01-31') is False

    def test_covers_open_bounds_and_datetime_truncation(self):
        assert covers(AS_OF, None, None) is True
        assert covers(AS_OF, '2026-01-01 08:00:00', None) is True
        assert covers(AS_OF, None, '2026-06-01 23:59:59') is True
        assert covers(None, '2026-01-01', '2026-01-31') is True

    def test_normalize_as_of(self):
        assert normalize_as_of('2026-06-01') == '2026-06-01'
        assert normalize_as_of('2026-06-01 12:00:00') == '2026-06-01'
        assert normalize_as_of(None, default_today=False) == ''
        with pytest.raises(EffectivityError) as exc:
            normalize_as_of('2026/06/01')
        assert exc.value.code == CODE_CONTEXT_INVALID
        assert exc.value.field_name == 'as_of'
        with pytest.raises(EffectivityError):
            normalize_as_of('2026-02-30')


# ─────────────────────────────────────────────────────────────────────────────
# 纯函数：非日期区间比较
# ─────────────────────────────────────────────────────────────────────────────

class TestRangeCompare:

    def test_trim_and_numeric_compare(self):
        assert range_contains(' 10 ', '2', '100') is True
        assert range_contains('9', '10', '20') is False  # 数值比较，非字典序
        assert range_contains('0010', '9', '11') is True
        assert range_contains('10', '9', '10') is True
        assert range_contains(' 5 ', '5', None) is True  # 空终点无上限
        assert range_contains('', '1', '9') is False
        assert range_contains('5', None, '9') is False

    def test_case_insensitive_lexicographic_compare(self):
        assert range_contains('B', 'a', 'c') is True
        assert range_contains(' c ', 'A', 'C') is True
        assert range_contains('d', 'a', 'c') is False

    def test_normalize_range_bounds(self):
        assert normalize_range_bounds('serial', ' 1 ', ' 10 ') == ('1', '10')
        assert normalize_range_bounds('variant', None, None) == ('', '')
        with pytest.raises(EffectivityError) as exc:
            normalize_range_bounds('serial', '', '10')
        assert exc.value.code == CODE_CONTEXT_INVALID
        assert exc.value.field_name == 'range_from'
        with pytest.raises(EffectivityError):
            normalize_range_bounds('serial', '10', '9')
        with pytest.raises(EffectivityError):
            normalize_range_bounds('lot', 'z', 'a')

    def test_ranges_overlap_closed_and_unbounded(self):
        assert ranges_overlap('1', '5', '4', '9') is True
        assert ranges_overlap('1', '5', '5', '9') is True  # 闭区间端点相交
        assert ranges_overlap('1', '4', '5', '9') is False
        assert ranges_overlap('1', '', '10', '20') is True
        assert ranges_overlap('1', '10', '20', '30') is False
        # 数值口径: [1,9] 与 [10,20] 不重叠（字典序会误判相交）
        assert ranges_overlap('1', '9', '10', '20') is False
        assert ranges_overlap('', '5', '1', '9') is False


# ─────────────────────────────────────────────────────────────────────────────
# 纯函数：变型表达式与上下文
# ─────────────────────────────────────────────────────────────────────────────

class TestVariantAndContext:

    def test_variant_expr_and_matching(self):
        expr = '{"color": ["red", "blue"], "size": "L"}'
        assert normalize_variant_expr(expr) == {
            'color': ['red', 'blue'], 'size': ['L']}
        assert variant_matches(expr, {'color': 'red', 'size': 'L'}) is True
        assert variant_matches(expr, {'color': 'red', 'size': 'S'}) is False
        assert variant_matches(expr, {'color': 'green', 'size': 'L'}) is False
        assert variant_matches(expr, {'color': 'red'}) is False
        assert variant_matches(None, {}) is True
        assert variant_matches(expr, {}) is False
        with pytest.raises(EffectivityError) as exc:
            normalize_variant_expr('not-json')
        assert exc.value.code == CODE_CONTEXT_INVALID
        assert exc.value.field_name == 'variant_expr'

    def test_normalize_context_explicit_as_of_precedence(self):
        context = normalize_context(
            {'as_of': '2025-01-01', 'serial_no': ' S1 ', 'unknown': 'x'},
            as_of='2026-06-01')
        assert context['as_of'] == '2026-06-01'
        assert context['serial_no'] == 'S1'
        assert 'unknown' not in context
        assert context_has_non_date(context) is True
        assert context_has_non_date(normalize_context({}, as_of=AS_OF)) is False

    @pytest.mark.parametrize(
        'payload',
        [
            {'effectivity_context': 'bad'},
            {'effectivity_context': {'serial_no': {'a': 1}}},
            {'effectivity_context': {'variant_values': ['x']}},
            {'effectivity_context': {'variant_values': {'color': {'x': 1}}}},
            {'as_of': 'bad-date'},
        ],
        ids=['ctx-not-map', 'scalar-dict', 'variant-list', 'variant-nested-dict',
             'bad-as-of'],
    )
    def test_normalize_context_rejects_invalid_input(self, payload):
        with pytest.raises(EffectivityError) as exc:
            normalize_context(payload.get('effectivity_context'),
                              as_of=payload.get('as_of'))
        assert exc.value.code == CODE_CONTEXT_INVALID


# ─────────────────────────────────────────────────────────────────────────────
# 单行判定
# ─────────────────────────────────────────────────────────────────────────────

def _line(**overrides):
    line = {
        'id': 1, 'line_no': 1, 'structure_id': 10, 'component_item_id': 5,
        'operation_seq': 10, 'substitute_group_code': None,
        'valid_from': '2020-01-01', 'valid_to': None,
    }
    line.update(overrides)
    return line


def _eff(effectivity_type, range_from=None, range_to=None,
         variant_expr=None, **overrides):
    row = {
        'id': 100, 'line_id': 1, 'effectivity_type': effectivity_type,
        'range_from': range_from, 'range_to': range_to,
        'variant_expr': variant_expr, 'seq': 1,
    }
    row.update(overrides)
    return row


class TestEvaluateLine:

    def test_date_gate_failure_emits_warning(self):
        result = evaluate_line_effectivity(
            _line(valid_to='2025-12-31'), [], {'as_of': AS_OF})
        assert result['included'] is False
        assert result['reason_code'] == REASON_DATE_GATE_FAILED
        assert result['matched_window'] is None
        assert result['warnings'][0]['code'] == REASON_OUT_DATE_WINDOW

    def test_no_effectivity_rows_keeps_date_only_behavior(self):
        result = evaluate_line_effectivity(_line(), [], {'as_of': AS_OF})
        assert result['included'] is True
        assert result['reason_code'] == REASON_IN_DATE_WINDOW
        assert result['matched_window']['effectivity'] == []

    def test_serial_match_and_trim(self):
        rows = [_eff('serial', '100', '200')]
        result = evaluate_line_effectivity(
            _line(), rows, {'as_of': AS_OF, 'serial_no': ' 150 '})
        assert result['included'] is True
        assert result['reason_code'] == REASON_IN_DATE_WINDOW
        assert len(result['matched_window']['effectivity']) == 1

    def test_serial_numeric_boundaries(self):
        rows = [_eff('serial', '9', '10')]
        assert evaluate_line_effectivity(
            _line(), rows, {'as_of': AS_OF, 'serial_no': '10'})['included'] is True
        assert evaluate_line_effectivity(
            _line(), rows, {'as_of': AS_OF, 'serial_no': '2'})['included'] is False

    def test_context_missing_excludes_with_warning(self):
        rows = [_eff('serial', '100', '200')]
        result = evaluate_line_effectivity(_line(), rows, {'as_of': AS_OF})
        assert result['included'] is False
        assert result['reason_code'] == REASON_CONTEXT_MISSING
        warning = result['warnings'][0]
        assert warning['code'] == REASON_CONTEXT_MISSING
        assert warning['field'] == 'serial_no'
        assert warning['effectivity_type'] == 'serial'

    def test_context_value_not_in_window(self):
        rows = [_eff('lot', 'L10', 'L20')]
        result = evaluate_line_effectivity(
            _line(), rows, {'as_of': AS_OF, 'lot_no': 'L99'})
        assert result['included'] is False
        assert result['reason_code'] == REASON_NO_MATCHING_WINDOW
        assert result['warnings'] == []

    def test_same_type_multiple_windows_are_or(self):
        rows = [_eff('serial', '1', '5', id=101),
                _eff('serial', '10', '20', id=102)]
        result = evaluate_line_effectivity(
            _line(), rows, {'as_of': AS_OF, 'serial_no': '15'})
        assert result['included'] is True
        matched = result['matched_window']['effectivity']
        assert [m['id'] for m in matched] == [102]

    def test_multi_type_is_and(self):
        rows = [_eff('serial', '1', '10', id=101),
                _eff('lot', 'L1', 'L5', id=102)]
        both = evaluate_line_effectivity(
            _line(), rows, {'as_of': AS_OF, 'serial_no': '5', 'lot_no': 'L3'})
        assert both['included'] is True
        assert {m['id'] for m in both['matched_window']['effectivity']} == {101, 102}

        lot_miss = evaluate_line_effectivity(
            _line(), rows, {'as_of': AS_OF, 'serial_no': '5', 'lot_no': 'L9'})
        assert lot_miss['included'] is False
        assert lot_miss['reason_code'] == REASON_NO_MATCHING_WINDOW

        serial_missing = evaluate_line_effectivity(
            _line(), rows, {'as_of': AS_OF, 'lot_no': 'L3'})
        assert serial_missing['included'] is False
        assert serial_missing['reason_code'] == REASON_CONTEXT_MISSING

    def test_variant_match_and_missing_context(self):
        rows = [_eff('variant', variant_expr='{"color": ["red", "blue"], "size": "L"}')]
        hit = evaluate_line_effectivity(
            _line(), rows, {'as_of': AS_OF,
                            'variant_values': {'color': 'blue', 'size': 'L'}})
        assert hit['included'] is True
        miss = evaluate_line_effectivity(
            _line(), rows, {'as_of': AS_OF,
                            'variant_values': {'color': 'blue', 'size': 'S'}})
        assert miss['included'] is False
        assert miss['reason_code'] == REASON_NO_MATCHING_WINDOW
        missing = evaluate_line_effectivity(
            _line(), rows, {'as_of': AS_OF})
        assert missing['included'] is False
        assert missing['reason_code'] == REASON_CONTEXT_MISSING
        assert missing['warnings'][0]['field'] == 'variant_values'

    def test_r19_overlap_raises(self):
        rows = [_eff('serial', '1', '10', id=101),
                _eff('serial', '5', '15', id=102)]
        with pytest.raises(EffectivityError) as exc:
            evaluate_line_effectivity(
                _line(), rows, {'as_of': AS_OF, 'serial_no': '7'})
        assert exc.value.code == CODE_RANGE_OVERLAP
        assert exc.value.details['row_ids'] == [101, 102]

    def test_validate_rows_rejects_unknown_type_and_bad_range(self):
        with pytest.raises(EffectivityError) as exc:
            validate_line_effectivity_rows([_eff('unknown', '1', '2')], line_id=1)
        assert exc.value.code == CODE_CONTEXT_INVALID
        assert exc.value.field_name == 'effectivity_type'
        with pytest.raises(EffectivityError) as exc:
            validate_line_effectivity_rows([_eff('serial', '', '2')], line_id=1)
        assert exc.value.field_name == 'range_from'

    def test_effectivity_types_match_spec(self):
        assert EFFECTIVITY_TYPES == ('serial', 'msn', 'block', 'lot', 'variant')


# ─────────────────────────────────────────────────────────────────────────────
# R20 歧义
# ─────────────────────────────────────────────────────────────────────────────

class TestAmbiguity:

    def _lines(self):
        return [_line(id=1, line_no=1), _line(id=2, line_no=2)]

    def _evaluated(self):
        return {
            1: {'included': True, 'reason_code': REASON_IN_DATE_WINDOW},
            2: {'included': True, 'reason_code': REASON_IN_DATE_WINDOW},
        }

    def test_date_only_context_keeps_legacy_duplicates_allowed(self):
        check_component_ambiguity(
            self._lines(), self._evaluated(), {}, {'as_of': AS_OF})

    def test_non_date_context_duplicate_hits_raise(self):
        with pytest.raises(EffectivityError) as exc:
            check_component_ambiguity(
                self._lines(), self._evaluated(), {},
                {'as_of': AS_OF, 'serial_no': 'S1'})
        assert exc.value.code == CODE_AMBIGUOUS
        assert exc.value.details['line_ids'] == [1, 2]
        assert len(exc.value.details['candidates']) == 2

    def test_date_only_with_effectivity_rows_duplicate_hits_raise(self):
        with pytest.raises(EffectivityError) as exc:
            check_component_ambiguity(
                self._lines(), self._evaluated(),
                {1: [_eff('serial', '1', '9')], 2: []}, {'as_of': AS_OF})
        assert exc.value.code == CODE_AMBIGUOUS

    def test_different_match_key_not_ambiguous(self):
        lines = [self._lines()[0], _line(id=2, line_no=2, operation_seq=20)]
        check_component_ambiguity(
            lines, self._evaluated(), {},
            {'as_of': AS_OF, 'serial_no': 'S1'})

    def test_excluded_lines_not_grouped(self):
        evaluated = {1: {'included': False, 'reason_code': REASON_NO_MATCHING_WINDOW},
                     2: {'included': True, 'reason_code': REASON_IN_DATE_WINDOW}}
        check_component_ambiguity(
            self._lines(), evaluated, {},
            {'as_of': AS_OF, 'serial_no': 'S1'})


# ─────────────────────────────────────────────────────────────────────────────
# 数据源注入解析器
# ─────────────────────────────────────────────────────────────────────────────

class _FakeDS:
    def __init__(self, structures=None, lines=None, effectivities=None,
                 fail_effectivity=False):
        self.structures = list(structures or [])
        self.lines = list(lines or [])
        self.effectivities = list(effectivities or [])
        self.fail_effectivity = fail_effectivity
        self.calls = []

    def query(self, sql, params=None):
        self.calls.append((sql, list(params or [])))
        params = list(params or [])
        if 'item_structure_line_effectivities' in sql:
            if self.fail_effectivity:
                raise RuntimeError('no such table')
            wanted = {p for p in params}
            return [dict(r) for r in self.effectivities
                    if r.get('line_id') in wanted]
        if 'FROM item_structures' in sql:
            if 'AND usage' in sql:
                item_id, usage, alt = params[:3]
                rows = [dict(r) for r in self.structures
                        if r.get('item_id') == item_id
                        and r.get('usage') == usage
                        and r.get('alternative_no') == alt
                        and r.get('status') == 'active']
                rows.sort(key=lambda r: (str(r.get('valid_from') or ''),
                                         r.get('id') or 0), reverse=True)
                return rows
            if 'WHERE id' in sql:
                return [dict(r) for r in self.structures
                        if r.get('id') == params[0]]
            return [dict(r) for r in self.structures]
        if 'FROM item_structure_lines' in sql:
            return [dict(r) for r in self.lines
                    if r.get('structure_id') == params[0]]
        raise RuntimeError('unexpected sql: %s' % sql)


def _fixture_ds():
    structures = [
        {'id': 10, 'item_id': 1, 'usage': 'production', 'alternative_no': 1,
         'revision': 'A', 'status': 'active', 'valid_from': '2026-01-01',
         'valid_to': None},
        {'id': 11, 'item_id': 1, 'usage': 'production', 'alternative_no': 1,
         'revision': 'B', 'status': 'active', 'valid_from': '2025-01-01',
         'valid_to': '2025-12-31'},
    ]
    lines = [
        {'id': 1, 'structure_id': 10, 'line_no': 1, 'component_item_id': 5,
         'valid_from': '2020-01-01', 'valid_to': None},
        {'id': 2, 'structure_id': 10, 'line_no': 2, 'component_item_id': 6,
         'valid_from': '2020-01-01', 'valid_to': None},
    ]
    effectivities = [
        {'id': 101, 'line_id': 1, 'effectivity_type': 'serial',
         'range_from': '1', 'range_to': '100', 'variant_expr': None, 'seq': 1},
    ]
    return _FakeDS(structures, lines, effectivities)


class TestEffectivityResolver:

    def test_fetch_effectivity_rows_groups_and_caches(self):
        ds = _fixture_ds()
        resolver = EffectivityResolver(ds)
        first = resolver.fetch_effectivity_rows([1, 2])
        assert [r['id'] for r in first[1]] == [101]
        assert first[2] == []
        calls_after_first = len(ds.calls)
        second = resolver.fetch_effectivity_rows([1, 2])
        assert second == first
        assert len(ds.calls) == calls_after_first  # 请求级缓存命中

    def test_fetch_effectivity_rows_fail_open(self):
        ds = _fixture_ds()
        ds.fail_effectivity = True
        resolver = EffectivityResolver(ds)
        assert resolver.fetch_effectivity_rows([1, 2]) == {1: [], 2: []}

    def test_evaluate_lines_context_missing_vs_present(self):
        resolver = EffectivityResolver(_fixture_ds())
        without = resolver.evaluate_lines(
            [{'id': 1, 'line_no': 1, 'component_item_id': 5},
             {'id': 2, 'line_no': 2, 'component_item_id': 6}],
            {'as_of': AS_OF})
        by_id = {row['line_id']: row for row in without['lines']}
        assert by_id[1]['included'] is False
        assert by_id[1]['reason_code'] == REASON_CONTEXT_MISSING
        assert by_id[2]['included'] is True

        with_ctx = resolver.evaluate_lines(
            [{'id': 1, 'line_no': 1, 'component_item_id': 5},
             {'id': 2, 'line_no': 2, 'component_item_id': 6}],
            {'as_of': AS_OF, 'serial_no': '50'})
        assert all(row['included'] for row in with_ctx['lines'])

    def test_find_active_structure_picks_covering_version(self):
        resolver = EffectivityResolver(_fixture_ds())
        assert resolver.find_active_structure(1, 'production', 1, AS_OF)['id'] == 10
        old = resolver.find_active_structure(1, 'production', 1, '2025-06-01')
        assert old['id'] == 11
        assert resolver.find_active_structure(1, 'production', 1, '2024-01-01') is None

    def test_find_active_structure_overlap_raises_version_ambiguous(self):
        ds = _fixture_ds()
        ds.structures.append({
            'id': 12, 'item_id': 1, 'usage': 'production', 'alternative_no': 1,
            'revision': 'C', 'status': 'active', 'valid_from': '2026-01-01',
            'valid_to': None})
        resolver = EffectivityResolver(ds)
        with pytest.raises(EffectivityError) as exc:
            resolver.find_active_structure(1, 'production', 1, AS_OF)
        assert exc.value.code == CODE_VERSION_AMBIGUOUS
        assert exc.value.field_name == 'structure_id'

    def test_resolve_structure_by_id_summary(self):
        resolver = EffectivityResolver(_fixture_ds())
        result = resolver.resolve_structure(structure_id=10, as_of=AS_OF)
        assert result['structure_id'] == 10
        assert result['as_of'] == AS_OF
        assert result['line_count'] == 2
        assert result['included_count'] == 1
        assert result['excluded_count'] == 1

        with_ctx = resolver.resolve_structure(
            structure_id=10, as_of=AS_OF,
            effectivity_context={'serial_no': '50'})
        assert with_ctx['included_count'] == 2

    def test_resolve_structure_by_item_and_errors(self):
        resolver = EffectivityResolver(_fixture_ds())
        result = resolver.resolve_structure(
            item_id=1, usage='production', as_of='2025-06-01')
        assert result['structure_id'] == 11
        assert result['line_count'] == 0

        with pytest.raises(EffectivityError) as exc:
            resolver.resolve_structure(item_id=1, as_of=AS_OF)
        assert exc.value.code == CODE_CONTEXT_INVALID
        assert exc.value.field_name == 'usage'

        with pytest.raises(EffectivityError) as exc:
            resolver.resolve_structure(item_id=1, usage='production',
                                       as_of='2024-01-01')
        assert exc.value.code == 'item_structure_no_active_version'

        with pytest.raises(EffectivityError) as exc:
            resolver.resolve_structure(structure_id=999)
        assert exc.value.code == 'item_structure_not_found'

        with pytest.raises(EffectivityError) as exc:
            resolver.resolve_structure()
        assert exc.value.code == CODE_CONTEXT_INVALID

    def test_filter_effective_lines(self):
        context = normalize_context({'serial_no': '50'}, AS_OF)
        lines = [{'id': 1}, {'id': 2}]
        effectivity_by_line = {1: [_eff('serial', '1', '100')], 2: []}
        kept = filter_effective_lines(lines, effectivity_by_line, context)
        assert [line['id'] for line in kept] == [1, 2]

        missing_ctx = normalize_context({}, AS_OF)
        kept = filter_effective_lines(lines, effectivity_by_line, missing_ctx)
        assert [line['id'] for line in kept] == [2]
