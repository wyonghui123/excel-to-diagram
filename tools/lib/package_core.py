# -*- coding: utf-8 -*-
"""[2026-12-17 A7] 部署包构建核心（build-deploy-package.sh/.ps1 共用）。

唯一入口:
  python -m tools.lib.package_core build [--topology PATH] [--env ENV] ...

职责: 文件收集与路径映射、版本命名（deploy-v<UTC yyyymmdd_HHMMSS>_<seq3>）、
PG 标记校验、MANIFEST.sha256 + release_manifest.json 生成、zip 打包。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shutil
import socket
import subprocess
import sys
import time
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

_ROOT = Path(__file__).resolve().parents[2]
if str(Path(__file__).resolve().parent.parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lib.release_manifest import (  # noqa: E402
    MANIFEST_NAME,
    PG_MARKER_NAME,
    RELEASE_META_NAME,
    build_manifest,
    verify_manifest,
)

_IGNORE_DIR_NAMES = {'__pycache__', '.pytest_cache', '.git', 'node_modules'}
_IGNORE_SUFFIXES = ('.pyc', '.pyo', '.tmp', '.swp')
_SKIP_BACKEND_NAMES = {'.env', '.env.local', '.env.production'}


class PackageError(RuntimeError):
    pass


@dataclass
class BuildResult:
    version: str
    stage_dir: Path
    zip_path: Path
    manifest_sha256: str
    file_count: int
    size_bytes: int = 0
    warnings: List[str] = field(default_factory=list)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def _copy_tree_filtered(src: Path, dst: Path, *, skip_names=()) -> None:
    """递归复制目录，排除缓存/临时/敏感文件。"""
    if not src.is_dir():
        return
    for p in sorted(src.rglob('*')):
        rel = p.relative_to(src)
        if any(part in _IGNORE_DIR_NAMES for part in rel.parts):
            continue
        if p.is_dir():
            continue
        if p.name in skip_names or p.name in _SKIP_BACKEND_NAMES:
            continue
        if p.name.endswith(_IGNORE_SUFFIXES):
            continue
        target = dst / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(p, target)


def _git(repo: Path, args: List[str], default: str = 'unknown') -> str:
    try:
        r = subprocess.run(['git', *args], cwd=str(repo), capture_output=True,
                           text=True, encoding='utf-8', timeout=15)
        if r.returncode == 0:
            return r.stdout.strip() or default
    except Exception:
        pass
    return default


def deploy_version(now: Optional[datetime] = None, seq: int = 1) -> str:
    """生成规范版本号: deploy-v<UTC yyyymmdd_HHMMSS>_<seq3>。"""
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    return f'deploy-v{now.astimezone(timezone.utc).strftime("%Y%m%d_%H%M%S")}_{seq:03d}'


def next_version(output_dir: Path, now: Optional[datetime] = None) -> str:
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    stamp = now.astimezone(timezone.utc).strftime('%Y%m%d_%H%M%S')
    prefix = f'deploy-v{stamp}_'
    seq = 1
    if output_dir.is_dir():
        for p in output_dir.iterdir():
            name = p.name[:-4] if p.name.endswith('.zip') else p.name
            if name.startswith(prefix):
                tail = name[len(prefix):]
                if tail.isdigit():
                    seq = max(seq, int(tail) + 1)
    return f'{prefix}{seq:03d}'


def normalize_version(version: str) -> str:
    v = version.strip()
    if not v:
        return v
    return v if v.startswith('deploy-v') else f'deploy-v{v}'


def load_topology_facts(topology_path: Path, env_name: Optional[str] = None) -> Dict:
    """读取拓扑真源（仅用于打包元数据/端口派生，不硬编码环境事实）。"""
    try:
        import yaml
    except ImportError as e:  # pragma: no cover
        raise PackageError(f'需要 PyYAML 读取拓扑: {e}')
    if not topology_path.is_file():
        raise PackageError(f'拓扑文件不存在: {topology_path}')
    data = yaml.safe_load(topology_path.read_text(encoding='utf-8')) or {}
    envs = {k: v for k, v in data.items()
            if isinstance(v, dict) and ('deploy_root' in v or 'services' in v)}
    if not envs:
        raise PackageError(f'拓扑中未找到部署环境: {topology_path}')
    if env_name:
        if env_name not in envs:
            raise PackageError(f'拓扑中不存在环境 {env_name!r}（可选: {sorted(envs)}）')
        name = env_name
    else:
        name = 'staging' if 'staging' in envs else sorted(envs)[0]
    env = envs[name]
    services = env.get('services') or {}
    ports = {}
    for svc, cfg in services.items():
        if isinstance(cfg, dict) and 'port' in cfg:
            ports[svc] = cfg['port']
    return {
        'env': name,
        'backend': env.get('backend', 'unknown'),
        'ports': ports,
        'deploy_root': env.get('deploy_root', ''),
    }


def _run_pg_verifier(repo: Path, marker_out: Path, python_bin: str) -> Dict:
    script = repo / 'tools' / 'verify_release_pg_artifacts.py'
    if not script.is_file():
        raise PackageError(f'缺少 PG 校验脚本: {script}')
    marker_out.parent.mkdir(parents=True, exist_ok=True)
    r = subprocess.run(
        [python_bin, str(script), '--output', str(marker_out)],
        cwd=str(repo), capture_output=True, text=True, encoding='utf-8', errors='replace',
    )
    if r.returncode != 0 or not marker_out.is_file():
        tail = '\n'.join((r.stdout or '').strip().splitlines()[-12:] + (r.stderr or '').strip().splitlines()[-8:])
        raise PackageError(f'PG 产物校验失败 (exit={r.returncode}):\n{tail}')
    try:
        marker = json.loads(marker_out.read_text(encoding='utf-8'))
    except Exception as e:
        raise PackageError(f'PG 标记无法解析: {e}')
    if marker.get('ok') is not True:
        raise PackageError(f"PG 标记 ok != true: {marker.get('errors')}")
    return marker


def _copy_frontend(repo: Path, stage: Path, *, skip_frontend: bool, rebuild_frontend: bool) -> None:
    dist = repo / 'dist'
    if rebuild_frontend and shutil.which('npm'):
        r = subprocess.run(['npm', 'run', 'build'], cwd=str(repo))
        if r.returncode != 0:
            raise PackageError('前端构建失败 (npm run build)')
    if not dist.is_dir():
        if skip_frontend:
            return
        raise PackageError(f'前端产物目录不存在: {dist}（先构建前端或使用 --skip-frontend）')
    target = stage / 'frontend_dist_files'
    _copy_tree_filtered(dist, target)
    # 兼容旧布局: frontend/server.py
    server_py = repo / 'server.py'
    if server_py.is_file():
        fe_dir = stage / 'frontend'
        fe_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(server_py, fe_dir / 'server.py')
        target.mkdir(parents=True, exist_ok=True)
        shutil.copy2(server_py, target / 'server.py')


def _copy_backend(repo: Path, stage: Path) -> None:
    backend = stage / 'backend'
    backend.mkdir(parents=True, exist_ok=True)
    # 元数据/schema/规则
    _copy_tree_filtered(repo / 'meta', backend)
    # 顶层 Python 模块
    for p in sorted(repo.glob('*.py')):
        if p.name.endswith(_IGNORE_SUFFIXES):
            continue
        shutil.copy2(p, backend / p.name)
    for req in ('requirements.txt', 'requirements.lock'):
        if (repo / req).is_file():
            shutil.copy2(repo / req, backend / req)
    for extra in ('telemetry', 'rls', 'apps'):
        if (repo / extra).is_dir():
            _copy_tree_filtered(repo / extra, backend / extra)
    # migrations（存在则复制；不再静默跳过）
    mig = repo / 'migrations'
    if not mig.is_dir():
        mig = repo / 'meta' / 'migrations'
    if mig.is_dir():
        _copy_tree_filtered(mig, stage / 'migrations')
    else:
        (stage / 'migrations').mkdir(parents=True, exist_ok=True)


def _copy_scripts_and_config(repo: Path, stage: Path) -> None:
    scripts = repo / 'scripts'
    if scripts.is_dir():
        _copy_tree_filtered(scripts, stage / 'scripts')
    cfg = repo / 'config'
    if cfg.is_dir():
        _copy_tree_filtered(cfg, stage / 'config')


def _write_manifest_text(stage: Path, *, version: str, built_at: str, commit: str,
                         branch: str, source: str, builder: str,
                         topo_facts: Dict) -> str:
    ports = topo_facts.get('ports') or {}
    port_txt = ', '.join(f'{k}={v}' for k, v in sorted(ports.items())) or '(见拓扑)'
    lines = [
        f'version: {version}',
        f'built_at: {built_at}',
        f'source: {source}',
        f'commit: {commit}',
        f'branch: {branch}',
        f'builder: {builder}',
        f'topology_env: {topo_facts.get("env", "")}',
        f'db_backend: {topo_facts.get("backend", "unknown")}',
        f'service_ports: {port_txt}',
        'integrity: see MANIFEST.sha256 (unique digest source)',
        'layout: backend/ frontend_dist_files/ frontend/ migrations/ scripts/ config/',
    ]
    text = '\n'.join(lines) + '\n'
    (stage / 'MANIFEST').write_text(text, encoding='utf-8', newline='\n')
    return text


def _zip_stage(stage: Path, version: str, zip_path: Path) -> None:
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = zip_path.with_suffix('.zip.tmp')
    if tmp.exists():
        tmp.unlink()
    files = sorted(p for p in stage.rglob('*') if p.is_file())
    with zipfile.ZipFile(tmp, 'w', compression=zipfile.ZIP_DEFLATED) as zf:
        for p in files:
            rel = p.relative_to(stage).as_posix()
            zf.write(p, arcname=f'{version}/{rel}')
    os.replace(tmp, zip_path)


def build_package(
    repo_root: Path,
    *,
    version: Optional[str] = None,
    output_dir: Optional[Path] = None,
    build_root: Optional[Path] = None,
    topology_path: Optional[Path] = None,
    env_name: Optional[str] = None,
    skip_frontend: bool = False,
    rebuild_frontend: bool = False,
    source: str = 'local',
    ci_run_id: Optional[str] = None,
    commit: Optional[str] = None,
    branch: Optional[str] = None,
    builder: Optional[str] = None,
    python_bin: Optional[str] = None,
    what_if: bool = False,
) -> BuildResult:
    repo_root = Path(repo_root).resolve()
    output_dir = Path(output_dir) if output_dir else repo_root
    build_root = Path(build_root) if build_root else repo_root / 'build'
    topology_path = Path(topology_path) if topology_path else repo_root / 'tools' / 'config' / 'deploy_topology.yaml'
    python_bin = python_bin or sys.executable
    warnings: List[str] = []

    topo_facts = load_topology_facts(topology_path, env_name)
    version = normalize_version(version) if version else next_version(output_dir)
    zip_path = output_dir / f'{version}.zip'
    stage = build_root / version
    if what_if:
        return BuildResult(version, stage, zip_path, '', 0, warnings=warnings)

    if stage.exists():
        shutil.rmtree(stage)
    build_root.mkdir(parents=True, exist_ok=True)
    stage.mkdir(parents=True, exist_ok=True)

    _run_pg_verifier(repo_root, stage / PG_MARKER_NAME, python_bin)
    _copy_frontend(repo_root, stage, skip_frontend=skip_frontend, rebuild_frontend=rebuild_frontend)
    _copy_backend(repo_root, stage)
    _copy_scripts_and_config(repo_root, stage)

    built_at = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    commit = commit or os.environ.get('GITHUB_SHA') or _git(repo_root, ['rev-parse', 'HEAD'])
    branch = branch or os.environ.get('GITHUB_REF_NAME') or _git(repo_root, ['rev-parse', '--abbrev-ref', 'HEAD'])
    ci_run_id = ci_run_id or (
        f"{os.environ.get('GITHUB_RUN_ID', '')}.{os.environ.get('GITHUB_RUN_ATTEMPT', '')}"
        if os.environ.get('GITHUB_RUN_ID') else None
    )
    builder = builder or f"{os.environ.get('USER') or os.environ.get('USERNAME') or 'unknown'}@{socket.gethostname()} ({platform.system()})"

    _write_manifest_text(stage, version=version, built_at=built_at, commit=commit,
                         branch=branch, source=source, builder=builder, topo_facts=topo_facts)

    manifest_text = build_manifest(stage)
    manifest_path = stage / MANIFEST_NAME
    manifest_path.write_text(manifest_text, encoding='utf-8', newline='\n')
    manifest_sha = _sha256_file(manifest_path)
    manifest_entries = [ln for ln in manifest_text.splitlines() if ln.strip()]
    size_bytes = sum(p.stat().st_size for p in stage.rglob('*') if p.is_file())

    release_meta = {
        'schema_version': 1,
        'version': version,
        'built_at': built_at,
        'build': {
            'source': source,
            'commit': commit,
            'branch': branch,
            'ci_run_id': ci_run_id,
            'builder': builder,
            'built_at': built_at,
        },
        'artifact': {
            'manifest_sha256': manifest_sha,
            'file_count': len(manifest_entries),
            'size_bytes': size_bytes,
        },
        'compat': {
            'db_backend': topo_facts.get('backend', 'unknown'),
            'min_schema_version': None,
            'migration_phase': 'phase-a',
        },
    }
    (stage / RELEASE_META_NAME).write_text(
        json.dumps(release_meta, ensure_ascii=False, indent=2, sort_keys=True) + '\n',
        encoding='utf-8', newline='\n',
    )

    # 构建后自检（唯一校验依据）
    violations = verify_manifest(stage, require_pg_marker=True)
    if violations:
        raise PackageError('MANIFEST 自检失败:\n' + '\n'.join(f'  - {v}' for v in violations))

    _zip_stage(stage, version, zip_path)
    readme = output_dir / f'DEPLOY-README-{version}.txt'
    readme.write_text(
        f'版本: {version}\n'
        f'构建时间: {built_at}\ncommit: {commit}\n'
        f'校验: python -m tools.lib.release_manifest verify {zip_path.name}\n'
        '拓扑/环境事实查询: python -m tools.lib.deploy_topology show <env>\n'
        '部署与回滚: 见 docs/OPS_MANUAL.md\n',
        encoding='utf-8', newline='\n',
    )
    return BuildResult(version, stage, zip_path, manifest_sha, len(manifest_entries),
                       size_bytes=size_bytes, warnings=warnings)


def _build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog='python -m tools.lib.package_core',
                                 description='部署包构建核心（唯一实现）')
    sub = ap.add_subparsers(dest='cmd', required=True)
    bp = sub.add_parser('build', help='构建部署包')
    bp.add_argument('--repo-root', default=str(_ROOT))
    bp.add_argument('--output-dir', default=None, help='zip/README 输出目录（默认仓库根）')
    bp.add_argument('--build-root', default=None, help='暂存目录（默认 <repo>/build）')
    bp.add_argument('--version', default=None, help='deploy-v<UTC yyyymmdd_HHMMSS>_<seq3>')
    bp.add_argument('--topology', default=None, help='拓扑 YAML 路径')
    bp.add_argument('--env', dest='env_name', default=None, help='拓扑环境名（读取端口/路径）')
    bp.add_argument('--skip-frontend', action='store_true')
    bp.add_argument('--rebuild-frontend', action='store_true')
    bp.add_argument('--skip-python-deps', action='store_true',
                    help='兼容旧脚本参数（当前默认不联网安装依赖）')
    bp.add_argument('--source', default='local', choices=['local', 'ci'])
    bp.add_argument('--ci-run-id', default=None)
    bp.add_argument('--commit', default=None)
    bp.add_argument('--branch', default=None)
    bp.add_argument('--builder', default=None)
    bp.add_argument('--python', dest='python_bin', default=None)
    bp.add_argument('--what-if', '--dry-run', dest='what_if', action='store_true')
    return ap


def main(argv=None) -> int:
    args = _build_parser().parse_args(argv)
    if args.cmd != 'build':
        return 2
    try:
        res = build_package(
            Path(args.repo_root),
            version=args.version,
            output_dir=Path(args.output_dir) if args.output_dir else None,
            build_root=Path(args.build_root) if args.build_root else None,
            topology_path=Path(args.topology) if args.topology else None,
            env_name=args.env_name,
            skip_frontend=args.skip_frontend,
            rebuild_frontend=args.rebuild_frontend,
            source=args.source,
            ci_run_id=args.ci_run_id,
            commit=args.commit,
            branch=args.branch,
            builder=args.builder,
            python_bin=args.python_bin,
            what_if=args.what_if,
        )
    except PackageError as e:
        print(f'[ABORT] {e}', file=sys.stderr)
        return 1
    if args.what_if:
        print(f'[WHAT-IF] version={res.version}')
        print(f'[WHAT-IF] stage={res.stage_dir}')
        print(f'[WHAT-IF] zip={res.zip_path}')
        return 0
    print(f'[OK] version={res.version}')
    print(f'[OK] stage={res.stage_dir}')
    print(f'[OK] zip={res.zip_path}')
    print(f'[OK] file_count={res.file_count} manifest_sha256={res.manifest_sha256}')
    for w in res.warnings:
        print(f'[WARN] {w}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
