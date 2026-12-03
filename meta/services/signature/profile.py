# -*- coding: utf-8 -*-
"""签署场景档案（SignatureProfile）：YAML 唯一真源 + fail-fast 校验。

口径（spec §5.1 / plan M2）：
- 场景的参与方、文件、认证下限、辖区 / 部署约束全部由
  ``meta/config/signature_profiles/*.yaml`` 描述，代码只做枚举一致性校验。
- 与 ``document_extraction/profile.py`` 同构（fail-fast），但**不抽公共基类**：
  两域字段差异大，抽象只会引入条件分支。
- 载入失败直接抛 ``ProfileError``，不静默回退，避免配置漂移被掩盖。
"""

import os
from dataclasses import dataclass
from typing import Dict, Iterator, List, Tuple

import yaml

from meta.services.signature import constants as C

PROFILE_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    'config', 'signature_profiles')

_TOP_KEYS = {
    'version', 'scene', 'business_object', 'jurisdiction', 'deployment',
    'require_approved', 'auth_level', 'expiry_days', 'evidence',
    'participants', 'documents',
}
_PARTICIPANT_KEYS = {'role', 'party_type', 'order_no', 'auth_level'}
_DOCUMENT_KEYS = {'source', 'attachment_role'}
_DOCUMENT_SOURCES = ('bo_attachment', 'generated')
#: 场景允许的部署约束（比 provider.deployment 多一个 ``any``）
DEPLOYMENTS = ('any', 'cloud', 'private')
_EVIDENCE_MODES = ('required', 'optional')


class ProfileError(Exception):
    """场景档案非法（启动/首次使用时 fail-fast）。"""


@dataclass(frozen=True)
class ParticipantSpec:
    role: str
    party_type: str
    order_no: int
    auth_level: str


@dataclass(frozen=True)
class DocumentSpec:
    source: str
    attachment_role: str


@dataclass(frozen=True)
class SignatureProfile:
    scene: str
    version: int
    business_object: str
    jurisdiction: str
    deployment: str
    require_approved: bool
    auth_level: str
    expiry_days: int
    evidence: str
    participants: Tuple[ParticipantSpec, ...]
    documents: Tuple[DocumentSpec, ...]

    def signers(self) -> Tuple[ParticipantSpec, ...]:
        return tuple(p for p in self.participants if p.role == 'signer')


_cache: Dict[str, SignatureProfile] = {}
_scanned = False


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise ProfileError(message)


def _as_str(value, name: str) -> str:
    _require(isinstance(value, str) and value.strip(), '%s 必须是非空字符串' % name)
    return value


def _bo_registered(name: str) -> bool:
    """``business_object`` 必须已登记 BO 注册表。

    元数据尚未加载（空注册表）时不阻断：签署服务首次调用时模型已加载，
    此处主要拦截"模型已加载但场景写错"的配置漂移。
    """
    try:
        from meta.core.models import registry
    except Exception:  # 元数据模块不可用的运行期（脚本 / 单测）降级为通过
        return True
    try:
        if registry.get(name) is not None:
            return True
        return not registry.list_objects()
    except Exception:
        return True


def _parse_participants(raw, scene_auth: str, source: str) -> Tuple[ParticipantSpec, ...]:
    _require(isinstance(raw, list) and raw, '%s.participants 必须是非空列表' % source)
    specs = []
    for item in raw:
        _require(isinstance(item, dict), '%s.participants 每项必须是映射' % source)
        unknown = set(item) - _PARTICIPANT_KEYS
        _require(not unknown,
                 '%s.participants 存在未识别键: %s' % (source, sorted(unknown)))
        role = item.get('role')
        _require(role in C.PARTICIPANT_ROLES,
                 '%s.participants.role 非法: %r' % (source, role))
        party_type = item.get('party_type')
        _require(party_type in C.PARTY_TYPES,
                 '%s.participants.party_type 非法: %r' % (source, party_type))
        auth = item.get('auth_level')
        _require(auth in C.AUTH_LEVEL_RANK,
                 '%s.participants.auth_level 非法: %r' % (source, auth))
        _require(C.auth_level_at_least(auth, scene_auth),
                 '%s 参与方认证等级 %s 低于场景要求 %s'
                 % (source, auth, scene_auth))
        order_no = item.get('order_no')
        _require(isinstance(order_no, int) and order_no > 0,
                 '%s.participants.order_no 必须是正整数' % source)
        specs.append(ParticipantSpec(role=role, party_type=party_type,
                                     order_no=order_no, auth_level=auth))

    _require(any(spec.role == 'signer' for spec in specs),
             '%s 至少需要一个 signer' % source)
    orders = sorted(spec.order_no for spec in specs)
    _require(orders == list(range(1, len(orders) + 1)),
             '%s order_no 必须从 1 连续，实际: %s' % (source, orders))
    return tuple(specs)


def _parse_documents(raw, source: str) -> Tuple[DocumentSpec, ...]:
    _require(isinstance(raw, list) and raw, '%s.documents 必须是非空列表' % source)
    specs = []
    for item in raw:
        _require(isinstance(item, dict), '%s.documents 每项必须是映射' % source)
        unknown = set(item) - _DOCUMENT_KEYS
        _require(not unknown,
                 '%s.documents 存在未识别键: %s' % (source, sorted(unknown)))
        doc_source = item.get('source')
        _require(doc_source in _DOCUMENT_SOURCES,
                 '%s.documents.source 非法: %r' % (source, doc_source))
        role = _as_str(item.get('attachment_role'),
                       '%s.documents.attachment_role' % source)
        specs.append(DocumentSpec(source=doc_source, attachment_role=role))
    return tuple(specs)


def _parse(raw, source: str) -> SignatureProfile:
    _require(isinstance(raw, dict), '%s 顶层必须是映射' % source)
    unknown = set(raw) - _TOP_KEYS
    _require(not unknown, '%s 存在未识别键: %s' % (source, sorted(unknown)))
    missing = _TOP_KEYS - set(raw)
    _require(not missing, '%s 缺少必需键: %s' % (source, sorted(missing)))

    version = raw['version']
    _require(isinstance(version, int) and version > 0, 'version 必须是正整数')

    scene = _as_str(raw['scene'], 'scene')
    business_object = _as_str(raw['business_object'], 'business_object')
    _require(_bo_registered(business_object),
             '%s business_object 未登记 BO 注册表: %s' % (source, business_object))

    jurisdiction = raw['jurisdiction']
    _require(jurisdiction in C.REGIONS,
             '%s jurisdiction 非法: %r' % (source, jurisdiction))

    deployment = raw['deployment']
    _require(deployment in DEPLOYMENTS,
             '%s deployment 非法: %r（允许 %s）'
             % (source, deployment, list(DEPLOYMENTS)))

    require_approved = raw['require_approved']
    _require(isinstance(require_approved, bool),
             '%s require_approved 必须是布尔值' % source)

    auth_level = raw['auth_level']
    _require(auth_level in C.AUTH_LEVEL_RANK,
             '%s auth_level 非法: %r' % (source, auth_level))

    expiry_days = raw['expiry_days']
    _require(isinstance(expiry_days, int) and expiry_days > 0,
             '%s expiry_days 必须是正整数' % source)

    evidence = raw['evidence']
    _require(evidence in _EVIDENCE_MODES,
             '%s evidence 非法: %r' % (source, evidence))

    participants = _parse_participants(raw['participants'], auth_level, source)
    documents = _parse_documents(raw['documents'], source)

    return SignatureProfile(
        scene=scene,
        version=version,
        business_object=business_object,
        jurisdiction=jurisdiction,
        deployment=deployment,
        require_approved=require_approved,
        auth_level=auth_level,
        expiry_days=expiry_days,
        evidence=evidence,
        participants=participants,
        documents=documents,
    )


def load_profile(path: str) -> SignatureProfile:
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
        _require(prof.scene not in _cache, 'scene 重复声明: %s' % prof.scene)
        _cache[prof.scene] = prof
    _require(_cache, '未发现任何签署场景档案: %s' % PROFILE_DIR)
    _scanned = True


def get_profile(scene: str) -> SignatureProfile:
    _scan()
    prof = _cache.get(scene)
    if prof is None:
        raise ProfileError('未注册的签署场景: %s' % scene)
    return prof


def iter_profiles() -> Iterator[SignatureProfile]:
    _scan()
    for prof in _cache.values():
        yield prof


def load_all() -> List[SignatureProfile]:
    """全部场景档案（供 ``GET /api/v1/signature/scenes`` 派生下拉）。"""
    return list(iter_profiles())


def clear_cache() -> None:
    global _scanned
    _cache.clear()
    _scanned = False