# -*- coding: utf-8 -*-
"""[P4-2 2026-11-23] effects 声明加载器测试（spec §5 G4）。"""
import pytest

from meta.core import effects_loader


def test_real_config_declares_event_as_implemented_and_enforced():
    effects = effects_loader.load_effects()
    assert 'event' in effects
    assert effects['event'].implemented is True
    assert effects['event'].enforced is True


def test_declared_names_include_benchmark_effects():
    names = effects_loader.declared_names()
    assert {'event', 'audit', 'doc_flow', 'numbering'} <= names


def test_unknown_effect_is_not_enforced():
    assert effects_loader.is_enforced('not_declared') is False
    assert effects_loader.is_implemented('not_declared') is False


def test_config_requires_boolean_columns(tmp_path):
    path = tmp_path / 'effects.yaml'
    path.write_text(
        'version: 1\neffects:\n  - name: event\n    implemented: "yes"\n'
        '    enforced: true\n', encoding='utf-8')
    with pytest.raises(effects_loader.EffectDeclarationError):
        effects_loader.load_effects(path)


def test_config_rejects_duplicate_effect(tmp_path):
    path = tmp_path / 'effects.yaml'
    path.write_text(
        'version: 1\neffects:\n'
        '  - name: event\n    implemented: true\n    enforced: true\n'
        '  - name: event\n    implemented: false\n    enforced: false\n',
        encoding='utf-8')
    with pytest.raises(effects_loader.EffectDeclarationError):
        effects_loader.load_effects(path)
