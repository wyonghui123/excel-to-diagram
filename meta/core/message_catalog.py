# -*- coding: utf-8 -*-
"""消息目录：加载 / 校验 / 渲染（spec §8.1，唯一真源）。

`meta/messages/message_catalog.yaml` 是消息定义（消息号 / E-W-I-S 类型 / 文案 /
Token / 组件）的唯一真源；本模块只负责把它读成只读对象并校验引用完整性。

用法：
    from meta.core.message_catalog import render_message, get_catalog
    render_message('VAL-0001', field_name='名称')

CI：
    python meta/core/message_catalog.py --check
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from meta.core import yaml_compat as yaml

CATALOG_PATH = Path(__file__).resolve().parent.parent / 'messages' / 'message_catalog.yaml'

MESSAGE_TYPES = ('E', 'W', 'I', 'S')
MESSAGE_KINDS = ('feedback', 'processing', 'confirmation', 'info')
DISPOSITIONS = ('block', 'warn_ack', 'info', 'success', 'abort')
SOURCES = ('validation', 'rule', 'import', 'integration', 'system', 'action')
PERSIST_MODES = ('always', 'batch', 'never')

_CODE_RE = re.compile(r'^[A-Z]{2,6}-\d{4}$')
_TOKEN_RE = re.compile(r'\{(\w+)\}')

DEFAULT_LOCALE = 'zh-CN'

#: 无 message_code 的校验错误按 rule 兜底（BO 与 ValidationDetail 共用，勿各自维护）
RULE_MESSAGE_CODES = {
    'required': 'VAL-0001',
    'conditional_required': 'VAL-0001',
}
DEFAULT_VALIDATION_CODE = 'VAL-0002'


def fallback_code_for_rule(rule: str) -> str:
    """返回 rule 对应的兜底消息号；未知 rule 归到 VAL-0002，空 rule 返回空串。"""
    rule = str(rule or '').strip()
    if not rule:
        return ''
    return RULE_MESSAGE_CODES.get(rule, DEFAULT_VALIDATION_CODE)


@dataclass(frozen=True)
class MessageDefinition:
    code: str
    type: str
    kind: str
    disposition: str
    source: str
    persist: str
    text: Dict[str, str]
    tokens: List[str] = field(default_factory=list)
    components: Dict[str, Any] = field(default_factory=dict)
    error_code: Optional[str] = None
    expires_in_days: Optional[int] = None
    deprecated: bool = False
    #: P1-g：该消息是否需要接收人处理（为 true 时收件箱消息派生待办任务）
    action_required: bool = False

    @classmethod
    def from_dict(cls, raw: Dict[str, Any]) -> 'MessageDefinition':
        return cls(
            code=str(raw.get('code') or '').strip(),
            type=str(raw.get('type') or '').strip().upper(),
            kind=str(raw.get('kind') or 'feedback').strip(),
            disposition=str(raw.get('disposition') or 'info').strip(),
            source=str(raw.get('source') or '').strip(),
            persist=str(raw.get('persist') or 'always').strip(),
            text=dict(raw.get('text') or {}),
            tokens=list(raw.get('tokens') or []),
            components=dict(raw.get('components') or {}),
            error_code=raw.get('error_code'),
            expires_in_days=raw.get('expires_in_days'),
            deprecated=bool(raw.get('deprecated')),
            action_required=bool(raw.get('action_required')),
        )


class MessageCatalog:
    """只读消息目录。"""

    def __init__(self, messages: Dict[str, MessageDefinition], classes: Dict[str, str]):
        self._messages = messages
        self.classes = classes

    def get(self, code: str) -> Optional[MessageDefinition]:
        return self._messages.get(code)

    def all(self) -> List[MessageDefinition]:
        return list(self._messages.values())

    def render(self, code: str, locale: str = DEFAULT_LOCALE, **params: Any) -> str:
        definition = self._messages.get(code)
        if definition is None:
            raise KeyError('message code not found: %s' % code)
        template = definition.text.get(locale) or definition.text.get(DEFAULT_LOCALE)
        if not template:
            raise KeyError('message %s 缺少 %s 文案' % (code, locale))
        missing = [token for token in _TOKEN_RE.findall(template)
                   if token not in params]
        if missing:
            raise ValueError('message %s 缺少渲染参数: %s' % (code, ', '.join(missing)))
        return template.format(**params)


_CATALOG_CACHE: Optional[MessageCatalog] = None


def load_catalog(path: Optional[Path] = None) -> MessageCatalog:
    catalog_path = Path(path) if path else CATALOG_PATH
    with catalog_path.open('r', encoding='utf-8') as handle:
        data = yaml.safe_load(handle) or {}
    messages: Dict[str, MessageDefinition] = {}
    for raw in data.get('messages') or []:
        definition = MessageDefinition.from_dict(raw)
        messages[definition.code] = definition
    return MessageCatalog(messages, dict(data.get('classes') or {}))


def get_catalog() -> MessageCatalog:
    global _CATALOG_CACHE
    if _CATALOG_CACHE is None:
        _CATALOG_CACHE = load_catalog()
    return _CATALOG_CACHE


def reload_catalog(path: Optional[Path] = None) -> MessageCatalog:
    global _CATALOG_CACHE
    _CATALOG_CACHE = load_catalog(path)
    return _CATALOG_CACHE


def render_message(code: str, locale: str = DEFAULT_LOCALE, **params: Any) -> str:
    return get_catalog().render(code, locale=locale, **params)


def message_to_contract(definition: MessageDefinition, **params: Any) -> Dict[str, Any]:
    """渲染为统一 Message DTO（FR-14）。"""
    return {
        'message_code': definition.code,
        'message_type': definition.type,
        'message_kind': definition.kind,
        'disposition': definition.disposition,
        'error_code': definition.error_code,
        'source': definition.source,
        'text': get_catalog().render(definition.code, **params),
        'params': dict(params),
    }


# --------------------------------------------------------------------- 校验
def validate_catalog(catalog: Optional[MessageCatalog] = None) -> List[str]:
    """校验目录定义与 error_codes 引用，返回错误列表（空 = 通过）。"""
    catalog = catalog or get_catalog()
    errors: List[str] = []

    try:
        from meta.core.error_codes import ErrorCode
        known_codes = {item.value for item in ErrorCode}
    except Exception as exc:  # noqa: BLE001 - 校验器不因导入失败而崩溃
        errors.append('无法加载 error_codes: %s' % exc)
        known_codes = set()

    seen = set()
    for definition in catalog.all():
        code = definition.code
        if not _CODE_RE.match(code):
            errors.append('%s: code 格式应为 <CLASS>-<NNNN>' % code)
        if code in seen:
            errors.append('%s: code 重复' % code)
        seen.add(code)

        if definition.type not in MESSAGE_TYPES:
            errors.append('%s: type 必须是 E/W/I/S' % code)
        if definition.kind not in MESSAGE_KINDS:
            errors.append('%s: kind 非法 (%s)' % (code, definition.kind))
        if definition.disposition not in DISPOSITIONS:
            errors.append('%s: disposition 非法 (%s)' % (code, definition.disposition))
        if definition.persist not in PERSIST_MODES:
            errors.append('%s: persist 非法 (%s)' % (code, definition.persist))
        if definition.source not in SOURCES:
            errors.append('%s: source 非法 (%s)' % (code, definition.source))

        if definition.disposition == 'block' and definition.type != 'E':
            errors.append('%s: disposition=block 只能配 type=E' % code)
        if definition.disposition == 'warn_ack' and definition.type != 'W':
            errors.append('%s: disposition=warn_ack 只能配 type=W' % code)
        if definition.kind == 'processing' and definition.type != 'I':
            errors.append('%s: kind=processing 只能配 type=I' % code)
        if definition.kind == 'confirmation' and definition.type != 'S':
            errors.append('%s: kind=confirmation 只能配 type=S' % code)

        if definition.error_code and definition.error_code not in known_codes:
            errors.append('%s: error_code 未在 error_codes.py 中定义 (%s)'
                          % (code, definition.error_code))

        if DEFAULT_LOCALE not in definition.text:
            errors.append('%s: 缺少 %s 文案' % (code, DEFAULT_LOCALE))
        declared = set(definition.tokens or [])
        for locale, template in definition.text.items():
            placeholders = set(_TOKEN_RE.findall(template or ''))
            missing = placeholders - declared
            if missing:
                errors.append('%s[%s]: 未声明的占位符 %s'
                              % (code, locale, ', '.join(sorted(missing))))

    return errors


def main(argv: Optional[List[str]] = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    catalog = get_catalog()
    if '--check' in argv:
        errors = validate_catalog(catalog)
        if errors:
            print('[message_catalog] FAIL: %d 个问题' % len(errors))
            for error in errors:
                print('  - ' + error)
            return 1
        print('[message_catalog] OK: %d 条消息' % len(catalog.all()))
        return 0
    print('[message_catalog] 共 %d 条消息，使用 --check 校验' % len(catalog.all()))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
