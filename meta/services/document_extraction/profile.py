# -*- coding: utf-8 -*-
"""文档抽取档案（DocumentProfile）：YAML 唯一真源 + fail-fast 校验。

口径（plan P1）：
- 通道 / 别名 / 必填 / 辖区 / 票种 / 草稿目标全部由 `meta/config/document_profiles/*.yaml`
  描述，代码只保留与平台枚举的一致性校验。
- 载入失败直接抛 ``ProfileError``（不静默回退），避免配置漂移被掩盖。
"""

import os
from dataclasses import dataclass
from typing import Dict, Iterator, List, Tuple

import yaml

from meta.services.document_extraction import constants as C

PROFILE_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    'config', 'document_profiles')

_TOP_KEYS = {
    'version', 'doc_type', 'attachment_categories', 'channels',
    'jurisdictions', 'subtypes', 'required_fields', 'field_dictionary',
    'draft_target',
}
_FIELD_KEYS = {'value_type', 'aliases'}
_SECTIONS = ('header', 'line')


class ProfileError(Exception):
    """档案配置非法（启动/首次使用时 fail-fast）。"""


@dataclass(frozen=True)
class FieldSpec:
    key: str
    section: str
    value_type: str
    aliases: Tuple[str, ...] = ()


@dataclass(frozen=True)
class DraftTarget:
    bo: str
    adapter: str


@dataclass(frozen=True)
class DocumentProfile:
    doc_type: str
    version: int
    attachment_categories: Tuple[str, ...]
    channels: Tuple[str, ...]
    jurisdictions: Tuple[str, ...]
    subtypes: Tuple[str, ...]
    required_fields: Tuple[str, ...]
    field_dictionary: Dict[str, FieldSpec]
    draft_target: DraftTarget

    def fields_for(self, section: str) -> List[FieldSpec]:
        return [spec for spec in self.field_dictionary.values()
                if spec.section == section]

    def aliases_for(self, section: str) -> Dict[str, Tuple[str, ...]]:
        return {spec.key: spec.aliases for spec in self.fields_for(section)}


_cache: Dict[str, DocumentProfile] = {}
_scanned = False


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise ProfileError(message)


def _as_tuple(value, name: str) -> Tuple[str, ...]:
    _require(isinstance(value, (list, tuple)) and value,
             '%s 必须是非空列表' % name)
    for item in value:
        _require(isinstance(item, str) and item,
                 '%s 只允许非空字符串' % name)
    return tuple(value)


def _parse_field(key: str, section: str, raw) -> FieldSpec:
    _require(isinstance(raw, dict), '字段 %s 必须是映射' % key)
    unknown = set(raw) - _FIELD_KEYS
    _require(not unknown, '字段 %s 存在未识别键: %s' % (key, sorted(unknown)))
    value_type = raw.get('value_type')
    _require(value_type in C.VALUE_TYPES,
             '字段 %s.value_type 非法: %r' % (key, value_type))
    aliases = _as_tuple(raw.get('aliases') or [], '字段 %s.aliases' % key)
    _require(key in C.FIELD_KEYS, '字段 %s 不在 constants.FIELD_KEYS 内' % key)
    _require(key in (C.HEADER_FIELD_KEYS if section == 'header'
                     else C.LINE_FIELD_KEYS),
             '字段 %s 不属于 %s 段' % (key, section))
    return FieldSpec(key=key, section=section, value_type=value_type,
                     aliases=aliases)


def _parse(raw, source: str) -> DocumentProfile:
    _require(isinstance(raw, dict), '%s 顶层必须是映射' % source)
    unknown = set(raw) - _TOP_KEYS
    _require(not unknown, '%s 存在未识别键: %s' % (source, sorted(unknown)))
    missing = _TOP_KEYS - set(raw)
    _require(not missing, '%s 缺少必需键: %s' % (source, sorted(missing)))

    doc_type = raw['doc_type']
    _require(doc_type in C.DOC_TYPES, 'doc_type 非法: %r' % (doc_type,))

    attachment_categories = _as_tuple(
        raw['attachment_categories'], 'attachment_categories')
    _require(set(attachment_categories) <= set(C.EXTRACTION_ATTACHMENT_CATEGORIES),
             'attachment_categories 超出白名单: %s'
             % sorted(set(attachment_categories) - set(C.EXTRACTION_ATTACHMENT_CATEGORIES)))

    channels = _as_tuple(raw['channels'], 'channels')
    _require(set(channels) <= set(C.CHANNELS),
             'channels 非法: %s' % sorted(set(channels) - set(C.CHANNELS)))

    jurisdictions = _as_tuple(raw['jurisdictions'], 'jurisdictions')
    _require(set(jurisdictions) <= set(C.SUPPORTED_JURISDICTIONS),
             'jurisdictions 非法: %s'
             % sorted(set(jurisdictions) - set(C.SUPPORTED_JURISDICTIONS)))

    subtypes = _as_tuple(raw['subtypes'], 'subtypes')
    _require(set(subtypes) <= set(C.DOC_SUBTYPES),
             'subtypes 非法: %s' % sorted(set(subtypes) - set(C.DOC_SUBTYPES)))

    field_dict_raw = raw['field_dictionary']
    _require(isinstance(field_dict_raw, dict) and field_dict_raw,
             'field_dictionary 必须是非空映射')
    unknown_sections = set(field_dict_raw) - set(_SECTIONS)
    _require(not unknown_sections,
             'field_dictionary 存在未识别段: %s' % sorted(unknown_sections))

    fields: Dict[str, FieldSpec] = {}
    for section in _SECTIONS:
        section_raw = field_dict_raw.get(section) or {}
        _require(isinstance(section_raw, dict),
                 'field_dictionary.%s 必须是映射' % section)
        for key, spec_raw in section_raw.items():
            _require(key not in fields, '字段 %s 重复定义' % key)
            fields[key] = _parse_field(key, section, spec_raw)

    required_fields = _as_tuple(raw['required_fields'], 'required_fields')
    for key in required_fields:
        _require(key in fields, 'required_fields 含未定义字段: %s' % key)

    target_raw = raw['draft_target']
    _require(isinstance(target_raw, dict), 'draft_target 必须是映射')
    unknown_target = set(target_raw) - {'bo', 'adapter'}
    _require(not unknown_target,
             'draft_target 存在未识别键: %s' % sorted(unknown_target))
    _require(target_raw.get('bo') == doc_type,
             'draft_target.bo 必须等于 doc_type: %r' % target_raw.get('bo'))
    adapter = target_raw.get('adapter')
    _require(isinstance(adapter, str) and adapter,
             'draft_target.adapter 必须是非空字符串')

    version = raw['version']
    _require(isinstance(version, int) and version > 0,
             'version 必须是正整数')

    return DocumentProfile(
        doc_type=doc_type,
        version=version,
        attachment_categories=attachment_categories,
        channels=channels,
        jurisdictions=jurisdictions,
        subtypes=subtypes,
        required_fields=required_fields,
        field_dictionary=fields,
        draft_target=DraftTarget(bo=target_raw['bo'], adapter=adapter),
    )


def load_profile(path: str) -> DocumentProfile:
    """从单个 YAML 文件加载并校验。"""
    if not os.path.isfile(path):
        raise ProfileError('档案文件不存在: %s' % path)
    with open(path, 'r', encoding='utf-8') as fp:
        try:
            raw = yaml.safe_load(fp)
        except yaml.YAMLError as exc:
            raise ProfileError('档案 YAML 解析失败 %s: %s' % (path, exc)) from exc
    return _parse(raw, os.path.basename(path))


def _scan() -> None:
    global _scanned
    if _scanned:
        return
    _require(os.path.isdir(PROFILE_DIR), '档案目录不存在: %s' % PROFILE_DIR)
    for name in sorted(os.listdir(PROFILE_DIR)):
        if not name.endswith(('.yaml', '.yml')):
            continue
        prof = load_profile(os.path.join(PROFILE_DIR, name))
        _require(prof.doc_type not in _cache,
                 'doc_type 重复声明: %s' % prof.doc_type)
        _cache[prof.doc_type] = prof
    _require(_cache, '未发现任何文档抽取档案: %s' % PROFILE_DIR)
    _scanned = True


def get_profile(doc_type: str) -> DocumentProfile:
    _scan()
    prof = _cache.get(doc_type)
    if prof is None:
        raise ProfileError('未注册的 doc_type: %s' % doc_type)
    return prof


def iter_profiles() -> Iterator[DocumentProfile]:
    _scan()
    for prof in _cache.values():
        yield prof


def clear_cache() -> None:
    global _scanned
    _cache.clear()
    _scanned = False


def default_profile() -> DocumentProfile:
    return get_profile(C.DOC_TYPE_VENDOR_INVOICE)