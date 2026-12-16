# -*- coding: utf-8 -*-
"""Config 轨适配器（spec FR-004 / M3-01 ~ M3-05）。

只编排既有能力，不新建安装器 / 调度器 / 批次表:
  · `read_package_manifest` / `load_manifest` 取包与目录元数据；
  · `app_dependency.validate_dependencies` 做平台版本 + BO / 规则依赖校验；
  · `app_installer.install_app` 承担解包、备份与 `installed_apps` 登记；
  · `app_deployments`（v292）是配置轨唯一事实表；
  · `ArtifactStore` 落 compare 工件。

事实口径（§9.3.5）:
  · 一次 release = 同一 `release_id` 的多行聚合，不设可变汇总列；
  · "当前已部署版本" = `status='applied'` 中 `applied_at` 最大的一行；
  · apply 失败时本批已成功行改 `status='partial'`，失败应用不写
    `applied` 行（FR-016：Config 轨禁止 partial 被上报为成功）。
"""

import hashlib
import json
import logging
import shutil
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import errors
from .artifacts import ArtifactStore
from .errors import MigrationError
from .protocol import MigrationPlan, MigrationStep, StepResult, VerificationReport
from meta.core.coercion import now_iso

logger = logging.getLogger(__name__)

_TABLE = 'app_deployments'

STATUS_APPLIED = 'applied'
STATUS_PARTIAL = 'partial'
STATUS_ROLLED_BACK = 'rolled_back'

_APPLIED_STATUSES = (STATUS_APPLIED,)

_DEPLOYMENT_COLUMNS = (
    'release_id', 'scope', 'app_id', 'version', 'package_sha256', 'env',
    'status', 'previous_version', 'rollback_ref', 'plan_hash',
    'applied_at', 'created_at', 'tenant_id',
)

_SELECT_DEPLOYMENTS = (
    'SELECT id, release_id, scope, app_id, version, package_sha256, env, '
    'status, previous_version, rollback_ref, plan_hash, applied_at '
    'FROM %s WHERE tenant_id = ? AND env = ? ORDER BY applied_at, id' % _TABLE
)


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, 'rb') as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


class _PackageView:
    """`validate_dependencies` 需要的 manifest 最小视图（不落盘、不解包）。"""

    def __init__(self, app_id, version, min_version, max_version,
                 requires, rules):
        self.app_id = app_id
        self.version = version
        self.platform_min_version = min_version
        self.platform_max_version = max_version
        self.requires = requires
        self.doc_flow_rules = rules


class ConfigAdapter:
    """应用配置（.bip release）迁移适配器。"""

    kind = 'config'

    def __init__(self, data_source, artifact_store=None, installer=None):
        self.data_source = data_source
        self._artifacts = artifact_store
        #: 测试注入点：与 `install_app` 同签名的可调用对象。
        self._installer = installer

    # ── 惰性依赖 ──────────────────────────────────────────────────────────
    @property
    def artifact_store(self) -> ArtifactStore:
        if self._artifacts is None:
            self._artifacts = ArtifactStore()
        return self._artifacts

    @staticmethod
    def _tenant() -> Any:
        try:
            from meta.core.tenant_context import current_tenant_id

            return current_tenant_id() or 0
        except Exception:  # noqa: BLE001 - 无租户上下文按 0 归档
            return 0

    @staticmethod
    def _options(params: dict) -> dict:
        options = (params or {}).get('options') or {}
        return options if isinstance(options, dict) else {}

    @staticmethod
    def _plan_options(plan: MigrationPlan) -> dict:
        for step in plan.steps or []:
            options = (step.params or {}).get('options')
            if isinstance(options, dict):
                return dict(options)
        return {}

    @staticmethod
    def _scope(plan: MigrationPlan, options: dict) -> str:
        return str(options.get('scope') or plan.target or 'default').strip() or 'default'

    @staticmethod
    def _env(options: dict) -> str:
        return str(options.get('env') or 'default').strip() or 'default'

    def _run_key(self, plan: MigrationPlan) -> str:
        from .kernel import compute_plan_hash

        digest = plan.plan_hash or compute_plan_hash(plan)
        return 'config-%s' % digest[:16]

    @staticmethod
    def _apps_root(options: dict) -> Path:
        raw = options.get('apps_root')
        if raw:
            return Path(str(raw)).expanduser().resolve()
        from meta.core.app_loader import get_apps_root

        return get_apps_root()

    @staticmethod
    def _as_list(value) -> List[str]:
        if isinstance(value, str):
            return [value]
        return list(value or [])

    @classmethod
    def _release_paths(cls, options: dict) -> List[str]:
        return [str(item) for item in cls._as_list(options.get('releases'))
                if str(item).strip()]

    # ── 包元数据（只读） ──────────────────────────────────────────────────
    def _descriptor(self, bip_path: Path, package_manifest: dict) -> dict:
        """从 .bip 内 app.yaml 读取依赖声明（不解包、不写盘）。"""
        from meta.core.app_loader import (
            MANIFEST_FILENAME,
            _parse_doc_flow,
            _parse_requires,
        )
        from meta.core.yaml_compat import safe_load

        app_id = str(package_manifest.get('app_id') or '')
        try:
            with zipfile.ZipFile(bip_path) as archive:
                raw_all = safe_load(
                    archive.read(MANIFEST_FILENAME).decode('utf-8'))
        except Exception as exc:  # noqa: BLE001 - 包损坏统一收敛
            raise MigrationError(
                errors.APPLY_FAILED,
                '读取包描述符失败: %s（%s）' % (bip_path, exc))

        raw = (raw_all or {}).get('app') if isinstance(raw_all, dict) else None
        raw = raw if isinstance(raw, dict) else {}

        dependencies: List[Dict[str, Any]] = []
        for item in raw.get('dependencies') or []:
            if isinstance(item, dict):
                dep = str(item.get('app') or '').strip()
                optional = item.get('optional') is True
            else:
                dep = str(item or '').strip()
                optional = False
            if dep:
                dependencies.append({'app': dep, 'optional': optional})

        try:
            requires = _parse_requires(raw)
            _enabled, rules = _parse_doc_flow(raw, app_id)
        except Exception as exc:  # noqa: BLE001 - AppManifestError
            raise MigrationError(
                errors.APPLY_FAILED, '包描述符非法: %s（%s）' % (app_id, exc))

        platform = package_manifest.get('platform') or {}
        return {
            'min_version': str(platform.get('min_version') or ''),
            'max_version': str(platform.get('max_version') or ''),
            'requires': requires,
            'doc_flow_rules': rules,
            'dependencies': dependencies,
        }

    def _read_packages(self, releases: List[str]) -> List[dict]:
        from meta.core.app_package import read_package_manifest

        packages: List[dict] = []
        seen = {}
        for raw_path in releases:
            bip_path = Path(raw_path)
            if not bip_path.is_file():
                raise MigrationError(
                    errors.APPLY_FAILED, '应用包不存在: %s' % bip_path)
            try:
                package_manifest = read_package_manifest(bip_path)
            except Exception as exc:  # noqa: BLE001 - 非法 zip / 格式版本
                raise MigrationError(
                    errors.APPLY_FAILED, '读取应用包失败: %s（%s）' % (bip_path, exc))
            app_id = str(package_manifest.get('app_id') or '').strip()
            version = str(package_manifest.get('version') or '').strip()
            if not app_id or not version:
                raise MigrationError(
                    errors.APPLY_FAILED,
                    '应用包缺少 app_id/version: %s' % bip_path)
            if app_id in seen:
                raise MigrationError(
                    errors.APPLY_FAILED,
                    '同一批次重复应用 %s（%s 与 %s）'
                    % (app_id, seen[app_id], bip_path))
            seen[app_id] = str(bip_path)
            packages.append({
                'bip': str(bip_path),
                'app_id': app_id,
                'version': version,
                'package_sha256': _file_sha256(bip_path),
                'bo_ids': [str(item) for item in
                           (package_manifest.get('bo_ids') or [])],
                'descriptor': self._descriptor(bip_path, package_manifest),
            })
        return packages

    def _step_packages(self, plan: MigrationPlan) -> List[dict]:
        """从 step.params 还原包元数据（compare 用；失败降级为空声明）。"""
        from meta.core.app_package import read_package_manifest

        packages = []
        for step in plan.steps or []:
            params = step.params or {}
            bip_path = Path(str(params.get('bip') or ''))
            package = {
                'bip': str(bip_path),
                'app_id': str(step.object),
                'version': str(params.get('version') or ''),
                'package_sha256': str(params.get('package_sha256') or ''),
                'bo_ids': [],
                'descriptor': {
                    'requires': None, 'doc_flow_rules': [],
                    'dependencies': [], 'min_version': '', 'max_version': '',
                },
            }
            if bip_path.is_file():
                try:
                    manifest = read_package_manifest(bip_path)
                    package['bo_ids'] = [
                        str(item) for item in (manifest.get('bo_ids') or [])]
                    package['descriptor'] = self._descriptor(bip_path, manifest)
                except Exception:  # noqa: BLE001 - compare 降级为无声明
                    logger.warning('[migration] compare 读取包失败: %s', bip_path)
            packages.append(package)
        return packages

    # ── 事实表读取（fail-open） ───────────────────────────────────────────
    def _has_table(self) -> bool:
        try:
            cursor = self.data_source.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
                (_TABLE,))
            return cursor.fetchone() is not None
        except Exception:  # noqa: BLE001 - 非 sqlite / 不可读一律视为空
            return False

    def _deployment_rows(self, env: str) -> List[dict]:
        if not self._has_table():
            return []
        cursor = self.data_source.execute(
            _SELECT_DEPLOYMENTS, (self._tenant(), env))
        keys = [item[0] for item in cursor.description]
        return [dict(zip(keys, row)) for row in cursor.fetchall()]

    def _installed_records(self) -> Dict[str, dict]:
        try:
            cursor = self.data_source.execute(
                'SELECT app_id, version, bo_ids FROM installed_apps')
        except Exception:  # noqa: BLE001 - 表缺失视为未安装
            return {}
        records = {}
        for app_id, version, raw_bo_ids in cursor.fetchall():
            try:
                bo_ids = json.loads(raw_bo_ids or '[]')
            except (TypeError, ValueError):
                bo_ids = []
            records[str(app_id)] = {
                'version': str(version or ''),
                'bo_ids': [str(item) for item in bo_ids],
            }
        return records

    @staticmethod
    def _latest_applied(rows: List[dict]) -> Dict[str, dict]:
        latest: Dict[str, dict] = {}
        for row in rows:
            if row.get('status') not in _APPLIED_STATUSES:
                continue
            latest[str(row.get('app_id') or '')] = row
        return latest

    # ── 依赖（复用 app_dependency） ───────────────────────────────────────
    def _installed_dependencies(self, apps_root: Path):
        """已装应用可用集合（与 install_app 安装期校验口径一致）。"""
        from meta.core.app_dependency import collect_declared_ids
        from meta.core.app_loader import load_manifest

        bo_ids = set()
        rule_ids = set()
        installed = self._installed_records()
        for record in installed.values():
            bo_ids.update(record.get('bo_ids') or [])

        manifests = []
        for app_id in installed:
            app_dir = apps_root / app_id
            if (app_dir / 'app.yaml').is_file():
                try:
                    manifests.append(load_manifest(app_dir))
                except Exception:  # noqa: BLE001 - 已装目录损坏不影响 preflight
                    logger.warning('[migration] 已装应用 manifest 读取失败: %s', app_id)
        if manifests:
            try:
                declared, rules = collect_declared_ids(manifests)
            except Exception:  # noqa: BLE001 - 与安装期一致：读不到则降级
                logger.warning('[migration] 已装应用声明汇总失败（降级）',
                               exc_info=True)
                declared, rules = set(), set()
            bo_ids |= declared
            rule_ids |= rules
        return bo_ids, rule_ids

    @staticmethod
    def _package_view(package: dict) -> _PackageView:
        descriptor = package['descriptor']
        return _PackageView(
            app_id=package['app_id'], version=package['version'],
            min_version=descriptor.get('min_version') or '',
            max_version=descriptor.get('max_version') or '',
            requires=descriptor.get('requires'),
            rules=descriptor.get('doc_flow_rules') or [],
        )

    def _available_dependencies(self, packages: List[dict],
                                apps_root: Path):
        """已装集合 ∪ 本批全部包声明（compare 报告口径）。"""
        bo_ids, rule_ids = self._installed_dependencies(apps_root)
        for package in packages:
            bo_ids.update(package.get('bo_ids') or [])
            for rule in package['descriptor'].get('doc_flow_rules') or []:
                rule_ids.add(rule.rule_id)
        return bo_ids, rule_ids

    def _validate_dependencies(self, packages: List[dict], apps_root: Path,
                               order: List[str]) -> None:
        """按安装顺序逐个校验：可用集合随前序应用成功安装而增长。

        与 `app_installer._install_dependency_findings` 同口径，避免
        preflight 放行、真正安装时又被拒。
        """
        from meta.core.app_dependency import validate_dependencies

        bo_ids, rule_ids = self._installed_dependencies(apps_root)
        by_id = {package['app_id']: package for package in packages}
        for app_id in order:
            package = by_id[app_id]
            findings = validate_dependencies(
                self._package_view(package),
                available_bo_ids=bo_ids, available_rule_ids=rule_ids,
                own_bo_ids=package.get('bo_ids') or [])
            if findings:
                raise MigrationError(
                    errors.DEPENDENCY_MISSING,
                    "应用 '%s' 依赖校验失败: %s" % (
                        app_id,
                        '; '.join('[%s] %s' % (item.code, item.detail)
                                  for item in findings)))
            bo_ids.update(package.get('bo_ids') or [])
            for rule in package['descriptor'].get('doc_flow_rules') or []:
                rule_ids.add(rule.rule_id)

    @staticmethod
    def _topo_order(packages: List[dict],
                    installed_ids: set) -> List[str]:
        by_id = {package['app_id']: package for package in packages}
        deps = {}
        for package in packages:
            declared = package['descriptor'].get('dependencies') or []
            for item in declared:
                if (item['app'] not in by_id
                        and item['app'] not in installed_ids
                        and not item.get('optional')):
                    raise MigrationError(
                        errors.DEPENDENCY_MISSING,
                        "应用 '%s' 依赖的应用 '%s' 既不在本批次也未安装"
                        % (package['app_id'], item['app']))
            deps[package['app_id']] = [
                item['app'] for item in declared if item['app'] in by_id]

        order: List[str] = []
        state: Dict[str, int] = {}

        def visit(app_id: str, stack: List[str]) -> None:
            if state.get(app_id) == 2:
                return
            if state.get(app_id) == 1:
                raise MigrationError(
                    errors.DEPENDENCY_MISSING,
                    '应用依赖存在环: %s' % ' -> '.join(stack + [app_id]))
            state[app_id] = 1
            for dep in deps.get(app_id) or []:
                visit(dep, stack + [app_id])
            state[app_id] = 2
            order.append(app_id)

        for package in packages:
            visit(package['app_id'], [])
        return order

    # ── 目标 diff ─────────────────────────────────────────────────────────
    def _decide(self, package: dict, deployments: List[dict],
                installed: Dict[str, dict]):
        app_id = package['app_id']
        exact = any(
            row.get('app_id') == app_id
            and row.get('version') == package['version']
            and row.get('package_sha256') == package['package_sha256']
            and row.get('status') in _APPLIED_STATUSES
            for row in deployments)
        if exact:
            return 'noop', '', '同版本同包已部署'

        latest = self._latest_applied(deployments).get(app_id)
        if latest:
            previous = str(latest.get('version') or '')
            return 'upgrade', previous, '已部署 %s，升级/换包' % (previous or '?')
        if app_id in installed:
            previous = str(installed[app_id].get('version') or '')
            return 'upgrade', previous, '安装登记为 %s，升级/换包' % (previous or '?')
        return 'install', '', '目标端未安装'

    # ── 计划（只读） ──────────────────────────────────────────────────────
    @staticmethod
    def _raise_if_cancelled(ctx) -> None:
        """FR-010：安装/回滚按 app 粒度响应协作式取消。"""
        event = getattr(ctx, 'cancel_event', None)
        if event is not None and event.is_set():
            from .kernel import _Cancelled

            raise _Cancelled()

    @staticmethod
    def _restore_after_failure(apps_root, app_id: str,
                               had_target: bool, backups_before) -> None:
        """FR-004：安装失败不留半安装目录。

        有本次新增备份 → 删除半成品并复原旧版本；首次安装失败 → 直接清理半成品。
        复原失败只告警，由 rollback / 人工接管。
        """
        root = Path(apps_root)
        target_dir = root / app_id
        candidates = []
        try:
            candidates = sorted(
                (p for p in (root / '_backup').glob('%s-*' % app_id)
                 if p.is_dir() and p.name not in backups_before),
                key=lambda p: p.stat().st_mtime, reverse=True)
        except OSError:
            candidates = []
        try:
            if candidates:
                if target_dir.exists():
                    shutil.rmtree(target_dir, ignore_errors=True)
                shutil.move(str(candidates[0]), str(target_dir))
                logger.warning('[migration] 已复原 %s 的上一版本目录', app_id)
            elif not had_target and target_dir.exists():
                shutil.rmtree(target_dir, ignore_errors=True)
                logger.warning('[migration] 已清理 %s 的半安装目录', app_id)
        except OSError as exc:  # noqa: BLE001 - 复原失败交 rollback
            logger.warning('[migration] 失败后复原 %s 未完成: %s', app_id, exc)

    def plan(self, ctx, params: dict) -> MigrationPlan:
        options = self._options(params)
        scope = str(options.get('scope')
                    or (params or {}).get('target') or 'default').strip()
        scope = scope or 'default'
        env = self._env(options)
        releases = self._release_paths(options)
        if not releases:
            raise MigrationError(
                errors.APPLY_FAILED, '缺少 options.releases（.bip 包路径列表）')

        packages = self._read_packages(releases)
        apps_root = self._apps_root(options)

        installed = self._installed_records()
        deployments = self._deployment_rows(env)
        order = self._topo_order(packages, set(installed))
        self._validate_dependencies(packages, apps_root, order)

        step_options = {
            'scope': scope,
            'env': env,
            'apps_root': str(apps_root),
            'force': options.get('force', True) is not False,
            'previous_releases': self._as_list(
                options.get('previous_releases')),
            'compare_report': options.get('compare_report'),
            'allow_drift': options.get('allow_drift') is True,
        }

        by_id = {package['app_id']: package for package in packages}
        steps: List[MigrationStep] = []
        for app_id in order:
            package = by_id[app_id]
            action, previous, reason = self._decide(
                package, deployments, installed)
            depends_on = [
                item['app']
                for item in package['descriptor'].get('dependencies') or []
                if item['app'] in by_id]
            steps.append(MigrationStep(
                object=app_id,
                action=action,
                depends_on=depends_on,
                reason=reason,
                params={
                    'bip': package['bip'],
                    'version': package['version'],
                    'package_sha256': package['package_sha256'],
                    'previous_version': previous,
                    'options': dict(step_options),
                },
            ))

        return MigrationPlan(kind=self.kind, target=scope, steps=steps,
                             created_at=now_iso())

    # ── 预演（Config 轨用 compare） ───────────────────────────────────────
    def simulate(self, ctx, plan: MigrationPlan) -> VerificationReport:
        raise MigrationError(
            errors.MODE_NOT_ALLOWED,
            'config 轨不支持 simulate（请使用 compare 生成目标 diff）')

    # ── compare（显式目标对账） ───────────────────────────────────────────
    @staticmethod
    def _dir_version(app_dir: Path) -> str:
        try:
            from meta.core.app_loader import load_manifest

            if (app_dir / 'app.yaml').is_file():
                return str(load_manifest(app_dir).version or '')
        except Exception:  # noqa: BLE001 - 目录损坏按"无版本"处理
            return ''
        return ''

    def compare(self, ctx, plan: MigrationPlan) -> VerificationReport:
        options = self._plan_options(plan)
        scope = self._scope(plan, options)
        env = self._env(options)
        apps_root = self._apps_root(options)
        deployments = self._deployment_rows(env)
        latest = self._latest_applied(deployments)
        installed = self._installed_records()
        packages = self._step_packages(plan)
        available_bo, _rules = self._available_dependencies(
            packages, apps_root)
        packages_by_id = {item['app_id']: item for item in packages}

        entries: List[Dict[str, Any]] = []
        mismatches: List[Dict[str, Any]] = []
        for step in plan.steps or []:
            app_id = str(step.object)
            params = step.params or {}
            target_version = str(params.get('version') or '')
            app_dir = apps_root / app_id
            app_dir_exists = app_dir.is_dir()
            dir_version = self._dir_version(app_dir)
            row = latest.get(app_id) or {}
            installed_version = str(
                row.get('version')
                or installed.get(app_id, {}).get('version')
                or dir_version or '')

            missing_bo: List[str] = []
            package = packages_by_id.get(app_id) or {}
            requires = (package.get('descriptor') or {}).get('requires')
            own_bo = set(package.get('bo_ids') or [])
            for bo_id in getattr(requires, 'bo', None) or []:
                if bo_id not in available_bo and bo_id not in own_bo:
                    missing_bo.append(bo_id)

            reasons: List[str] = []
            if missing_bo:
                reasons.append('缺少 BO: %s' % ', '.join(missing_bo))
            if step.action == 'install':
                if app_dir_exists:
                    reasons.append('目标端已存在未登记的应用目录')
            else:
                if not app_dir_exists:
                    reasons.append('应用目录缺失')
                # 升级时旧版本目录属正常预期，只有既非目标也非登记版本才算漂移。
                if (dir_version and dir_version != target_version
                        and dir_version != installed_version):
                    reasons.append('目录版本 %s 既非目标 %s 也非登记 %s'
                                   % (dir_version, target_version,
                                      installed_version or '?'))
            if step.action == 'noop' and dir_version != target_version:
                reasons.append('目录版本 %s ≠ 目标 %s'
                               % (dir_version or '?', target_version))
            if installed_version and dir_version and installed_version != dir_version:
                reasons.append('登记版本 %s ≠ 目录 %s'
                               % (installed_version, dir_version))

            failed = bool(reasons)
            entries.append({
                'object': app_id,
                'app_id': app_id,
                'action': step.action,
                'installed_version': installed_version,
                'target_version': target_version,
                'app_dir_exists': app_dir_exists,
                'missing_bo': missing_bo,
                'total': 1,
                'ok': 0 if failed else 1,
                'failed': 1 if failed else 0,
                'skipped': 0,
            })
            if failed:
                mismatches.append({
                    'app_id': app_id,
                    'expected': target_version,
                    'actual': dir_version or installed_version,
                    'code': errors.TARGET_DRIFT,
                    'reason': '；'.join(reasons),
                })

        report = VerificationReport(
            ok=not mismatches,
            checked=len(entries),
            by_object=entries,
            mismatches=mismatches,
            partial=False,
        )
        self.artifact_store.write(
            self._tenant(), self._run_key(plan), 'compare.json', {
                'ok': report.ok,
                'scope': scope,
                'env': env,
                'checked': report.checked,
                'apps': entries,
                'mismatches': mismatches,
                'created_at': now_iso(),
            })
        return report

    # ── apply ─────────────────────────────────────────────────────────────
    def _compare_payload(self, plan: MigrationPlan, options: dict) -> dict:
        raw = options.get('compare_report')
        if isinstance(raw, dict):
            return raw
        if raw:
            path = Path(str(raw))
            if not path.is_file():
                raise MigrationError(
                    errors.COMPARE_REQUIRED,
                    'compare 报告不存在: %s' % path)
            try:
                data = json.loads(path.read_text(encoding='utf-8'))
            except (OSError, ValueError) as exc:
                raise MigrationError(
                    errors.COMPARE_REQUIRED, 'compare 报告不可读: %s' % exc)
            return data if isinstance(data, dict) else {}

        data = self.artifact_store.read(
            self._tenant(), self._run_key(plan), 'compare.json')
        if not isinstance(data, dict):
            raise MigrationError(
                errors.COMPARE_REQUIRED,
                'apply 前必须先执行 compare（未找到 compare.json 工件）')
        return data

    def _install(self, bip_path: str, apps_root: Path, force: bool) -> dict:
        installer = self._installer
        if installer is None:
            from meta.core.app_installer import install_app as installer
        return installer(
            bip_path=Path(bip_path), apps_root=apps_root,
            data_source=self.data_source, force=force)

    def _write_deployment(self, record: dict) -> None:
        columns = ', '.join(_DEPLOYMENT_COLUMNS)
        placeholders = ', '.join('?' for _ in _DEPLOYMENT_COLUMNS)
        values = tuple(record.get(column) for column in _DEPLOYMENT_COLUMNS)
        self.data_source.execute(
            'INSERT OR REPLACE INTO %s (%s) VALUES (%s)'
            % (_TABLE, columns, placeholders), values)

    def _mark_release_partial(self, release_id: str, env: str) -> None:
        self.data_source.execute(
            "UPDATE %s SET status = ? WHERE release_id = ? AND tenant_id = ? "
            "AND env = ? AND status = ?" % _TABLE,
            (STATUS_PARTIAL, release_id, self._tenant(), env,
             STATUS_APPLIED))

    @staticmethod
    def _release_id(plan: MigrationPlan, env: str) -> str:
        from .kernel import compute_plan_hash

        digest = plan.plan_hash or compute_plan_hash(plan)
        seed = '%s|%s' % (digest, env or 'default')
        return 'REL-' + hashlib.sha256(seed.encode('utf-8')).hexdigest()[:12]

    def apply(self, ctx, plan: MigrationPlan) -> List[StepResult]:
        options = self._plan_options(plan)
        env = self._env(options)
        scope = self._scope(plan, options)
        apps_root = self._apps_root(options)
        force = options.get('force', True) is not False
        compare = self._compare_payload(plan, options)
        if compare.get('ok') is False and options.get('allow_drift') is not True:
            raise MigrationError(
                errors.TARGET_DRIFT,
                'compare 报告存在漂移，apply 已拒绝（可用 allow_drift=True 放行）')

        release_id = self._release_id(plan, env)
        tenant_id = self._tenant()
        deployments = self._deployment_rows(env)
        now = now_iso()
        results: List[StepResult] = []

        for step in plan.steps or []:
            self._raise_if_cancelled(ctx)
            params = step.params or {}
            app_id = str(step.object)
            concentrated = any(
                row.get('app_id') == app_id
                and row.get('version') == params.get('version')
                and row.get('package_sha256') == params.get('package_sha256')
                and row.get('status') in _APPLIED_STATUSES
                for row in deployments)
            if step.action == 'noop' or concentrated:
                results.append(StepResult(
                    step=step, ok=True, affected=0, message='已部署，跳过'))
                continue

            target_dir = Path(apps_root) / app_id
            had_target = target_dir.is_dir()
            backups_before = {
                p.name for p in (Path(apps_root) / '_backup').glob('%s-*' % app_id)
                if p.is_dir()
            }
            try:
                record = self._install(params.get('bip'), apps_root, force)
            except Exception as exc:  # noqa: BLE001 - 统一收敛为 APPLY_FAILED
                logger.warning('[migration] config apply 失败 app=%s: %s',
                               app_id, exc, exc_info=True)
                self._restore_after_failure(
                    apps_root, app_id, had_target, backups_before)
                try:
                    self._mark_release_partial(release_id, env)
                except Exception:  # noqa: BLE001 - 标记失败不掩盖原始错误
                    logger.warning('[migration] partial 标记失败 release=%s',
                                   release_id, exc_info=True)
                raise MigrationError(
                    errors.APPLY_FAILED,
                    "应用 '%s' 安装失败: %s" % (app_id, exc))

            backup = str((record or {}).get('backup_path') or '')
            self._write_deployment({
                'release_id': release_id,
                'scope': json.dumps(
                    {'scope': scope, 'apps': [app_id], 'objects': []},
                    ensure_ascii=False),
                'app_id': app_id,
                'version': params.get('version') or '',
                'package_sha256': params.get('package_sha256') or '',
                'env': env,
                'status': STATUS_APPLIED,
                'previous_version': params.get('previous_version') or '',
                'rollback_ref': backup or params.get('previous_version') or '',
                'plan_hash': plan.plan_hash or '',
                'applied_at': now,
                'created_at': now,
                'tenant_id': tenant_id,
            })
            results.append(StepResult(
                step=step, ok=True, affected=1,
                message='已安装 %s' % (params.get('version') or '')))

        return results

    # ── verify ────────────────────────────────────────────────────────────
    def verify(self, ctx, plan: MigrationPlan) -> VerificationReport:
        options = self._plan_options(plan)
        env = self._env(options)
        apps_root = self._apps_root(options)
        latest = self._latest_applied(self._deployment_rows(env))

        by_object = []
        mismatches: List[Dict[str, Any]] = []
        for step in plan.steps or []:
            app_id = str(step.object)
            row = latest.get(app_id)
            expected = str((row or {}).get('version')
                           or (step.params or {}).get('version') or '')
            actual = self._dir_version(apps_root / app_id)
            failed = False
            reason = ''
            if not row:
                failed = True
                reason = '缺少 applied 登记'
            elif not (apps_root / app_id).is_dir():
                failed = True
                reason = '应用目录缺失'
            elif actual != expected:
                failed = True
                reason = '登记版本 %s ≠ 目录 %s' % (expected, actual or '?')

            by_object.append({
                'object': app_id,
                'total': 1,
                'ok': 0 if failed else 1,
                'failed': 1 if failed else 0,
                'skipped': 0,
            })
            if failed:
                mismatches.append({
                    'app_id': app_id,
                    'expected': expected,
                    'actual': actual,
                    'code': errors.TARGET_DRIFT,
                    'reason': reason,
                })

        return VerificationReport(
            ok=not mismatches, checked=len(by_object),
            by_object=by_object, mismatches=mismatches, partial=False)

    # ── rollback ──────────────────────────────────────────────────────────
    @staticmethod
    def _restore_from_backup(backup_ref: str, target_dir: Path) -> bool:
        backup = Path(backup_ref)
        # 备份一定是 install_app 返回的绝对目录；避免把历史版本号误当路径。
        if not backup.is_absolute() or not backup.is_dir():
            return False
        backup_parent = target_dir.parent / '_backup'
        if target_dir.exists():
            stamp = datetime.now().strftime('%Y%m%d_%H%M%S')
            aside = backup_parent / ('%s-rollback-%s'
                                     % (target_dir.name, stamp))
            backup_parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(target_dir), str(aside))
        target_dir.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(backup), str(target_dir))
        return True

    def _find_previous_bip(self, app_id: str, version: str,
                           current_bip: str,
                           previous_releases: List[str]) -> Optional[Path]:
        from meta.core.app_package import read_package_manifest

        def matches(path: Path) -> bool:
            if not path.is_file():
                return False
            try:
                manifest = read_package_manifest(path)
            except Exception:  # noqa: BLE001 - 非包文件直接跳过
                return False
            return (str(manifest.get('app_id') or '') == app_id
                    and str(manifest.get('version') or '') == version)

        for item in previous_releases or []:
            path = Path(str(item))
            if matches(path):
                return path
        if current_bip:
            for candidate in sorted(Path(current_bip).parent.glob('*.bip')):
                if matches(candidate):
                    return candidate
        return None

    def _audit_rollback(self, ctx, rows: List[dict], env: str) -> None:
        try:
            from meta.core.action_executor import AuditLogger

            AuditLogger(self.data_source).log(
                'migration_run', str(getattr(ctx, 'run_id', 'rollback')),
                'rollback',
                new_value=json.dumps(rows, ensure_ascii=False,
                                     sort_keys=True, default=str)[:4000],
                user_name='migration.config.rollback',
                extra_data={'tenant_id': self._tenant(), 'env': env})
        except Exception:  # noqa: BLE001 - 审计失败只告警
            logger.warning('[migration] rollback 审计写入失败（不影响结果）',
                           exc_info=True)

    def rollback(self, ctx, plan: MigrationPlan) -> List[StepResult]:
        options = self._plan_options(plan)
        env = self._env(options)
        apps_root = self._apps_root(options)
        previous_releases = self._as_list(options.get('previous_releases'))
        latest = self._latest_applied(self._deployment_rows(env))
        steps_by_app = {str(step.object): step for step in plan.steps or []}

        ordered = sorted(
            (app_id for app_id in steps_by_app if app_id in latest),
            key=lambda app_id: (latest[app_id].get('applied_at') or '',
                                latest[app_id].get('id') or 0),
            reverse=True)

        results: List[StepResult] = []
        rolled_back: List[dict] = []
        for app_id in ordered:
            self._raise_if_cancelled(ctx)
            step = steps_by_app[app_id]
            row = latest[app_id]
            params = step.params or {}
            target_dir = apps_root / app_id
            previous_version = str(row.get('previous_version') or '')
            rollback_ref = str(row.get('rollback_ref') or '')
            current_version = str(row.get('version') or '')
            ok = False
            message = ''

            try:
                restored = bool(rollback_ref) and self._restore_from_backup(
                    rollback_ref, target_dir)
            except Exception as exc:  # noqa: BLE001 - 单 app 失败不中断
                logger.warning('[migration] rollback 复原目录失败 app=%s: %s',
                               app_id, exc)
                restored = False

            if restored:
                ok = True
                message = '已从备份复原目录'
            elif previous_version and not previous_version.startswith('/'):
                bip_path = self._find_previous_bip(
                    app_id, previous_version,
                    str(params.get('bip') or ''), previous_releases)
                if bip_path is not None:
                    try:
                        self._install(str(bip_path), apps_root, True)
                        ok = True
                        message = '已重装 %s' % previous_version
                    except Exception as exc:  # noqa: BLE001 - 单 app 失败不中断
                        logger.warning('[migration] rollback 重装失败 app=%s: %s',
                                       app_id, exc)
                        message = '重装失败: %s' % exc

            if not ok:
                results.append(StepResult(
                    step=step, ok=False, affected=0,
                    error_code=errors.ROLLBACK_UNAVAILABLE,
                    message='没有可回滚的备份或旧版本包'))
                continue

            try:
                from meta.core.tenant_sql_guard import apply_tenant_scope
                rollback_sql, rollback_params = apply_tenant_scope(
                    "UPDATE %s SET status = ?, rollback_ref = ? WHERE id = ?"
                    % _TABLE,
                    (STATUS_ROLLED_BACK, current_version, row.get('id')),
                    _TABLE, data_source=self.data_source)
                self.data_source.execute(rollback_sql, rollback_params)
            except Exception as exc:  # noqa: BLE001 - 登记失败按回滚失败上报
                logger.warning('[migration] rollback 登记失败 app=%s: %s',
                               app_id, exc)
                results.append(StepResult(
                    step=step, ok=False, affected=0,
                    error_code=errors.ROLLBACK_UNAVAILABLE,
                    message='目录已复原但登记失败: %s' % exc))
                continue

            rolled_back.append({
                'app_id': app_id, 'env': env,
                'release_id': row.get('release_id'),
                'version': current_version,
                'previous_version': previous_version,
            })
            results.append(StepResult(
                step=step, ok=True, affected=1, message=message))

        if rolled_back:
            self._audit_rollback(ctx, rolled_back, env)
        if not results:
            results.append(StepResult(
                step='rollback', ok=True, affected=0,
                message='无可回滚的部署'))
        return results
