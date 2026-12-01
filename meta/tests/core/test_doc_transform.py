"""CAP-39 单据字段搬运内核单测。"""

import pytest

from meta.core.doc_transform import TransformError, transform


class QuoteError(Exception):
    def __init__(self, field):
        super().__init__('缺少 %s' % field)
        self.field = field


def test_按白名单同名搬运():
    src = {'a': 1, 'b': 2, 'c': 3}
    assert transform(src, ('a', 'c')) == {'a': 1, 'c': 3}


def test_来源缺失的键保留为None():
    assert transform({'a': 1}, ('a', 'b')) == {'a': 1, 'b': None}


def test_默认值仅在缺失或为None时生效():
    src = {'a': None, 'b': 0}
    data = transform(src, ('a', 'b'), defaults={'a': 'x', 'b': 'y', 'c': 'z'})
    assert data == {'a': 'x', 'b': 0, 'c': 'z'}


def test_派生字段在默认值之后覆盖之前():
    src = {'convert_qty': None, 'qty': 5}
    data = transform(
        src, ('qty',),
        defaults={'qty': 1},
        derived={'qty': lambda row: row.get('convert_qty', row.get('qty'))},
        overrides={'qty': 9},
    )
    assert data['qty'] == 9


def test_派生字段可读取来源():
    src = {'convert_qty': 7, 'qty': 5}
    data = transform(
        src, (),
        derived={'qty': lambda row: row.get('convert_qty', row.get('qty'))})
    assert data == {'qty': 7}


def test_drop_none过滤空值():
    src = {'a': 1, 'b': None, 'c': ''}
    assert transform(src, ('a', 'b', 'c'), drop_none=True) == {'a': 1, 'c': ''}


def test_必填缺失抛TransformError并带字段名():
    with pytest.raises(TransformError) as exc:
        transform({'a': ''}, ('a',), required=('a',))
    assert exc.value.field == 'a'
    assert exc.value.rule == 'DOC_TRANSFORM_INVALID'


def test_空白字符串视为缺失():
    with pytest.raises(TransformError):
        transform({'a': '   '}, ('a',), required=('a',))


def test_error_factory转换调用方错误类型():
    with pytest.raises(QuoteError) as exc:
        transform({}, (), required=('customer_account_id',),
                  error_factory=QuoteError)
    assert exc.value.field == 'customer_account_id'


def test_映射支持字典形式的目标字段别名():
    src = {'customer': 1, 'amount': 2}
    assert transform(src, {'customer_account_id': 'customer',
                           'gross': lambda row: row['amount'] * 2}) == {
        'customer_account_id': 1, 'gross': 4}


def test_不修改来源字典():
    src = {'a': 1}
    transform(src, ('a',), overrides={'a': 2})
    assert src == {'a': 1}