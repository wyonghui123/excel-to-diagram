# -*- coding: utf-8 -*-
"""A7: release_manifest / package_core 单元测试。"""
import hashlib
import json
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / 'tools') not in sys.path:
    sys.path.insert(0, str(ROOT / 'tools'))

from lib import package_core  # noqa: E402
from lib import release_manifest as rm  # noqa: E402


def _make_valid_root(tmp_path: Path):
    root = tmp_path / 'pkg'
    (root / 'backend' / 'schemas').mkdir(parents=True)
    (root / 'config').mkdir()
    sql = root / 'backend' / 'schemas' / 'generated_schema_pg.sql'
    rls = root / 'backend' / 'schemas' / 'generated_rls.sql'
    sql.write_text('CREATE TABLE t(id int);\n', encoding='utf-8')
    rls.write_text('ALTER TABLE t ENABLE RLS;\n', encoding='utf-8')
    (root / 'config' / 'a.toml').write_text('k = 1\n', encoding='utf-8')
    marker = {
        'ok': True,
        'schema_pg_sha256': hashlib.sha256(sql.read_bytes()).hexdigest(),
        'rls_sha256': hashlib.sha256(rls.read_bytes()).hexdigest(),
    }
    (root / rm.PG_MARKER_NAME).write_text(json.dumps(marker), encoding='utf-8')
    manifest = rm.build_manifest(root)
    (root / rm.MANIFEST_NAME).write_text(manifest, encoding='utf-8', newline='\n')
    meta = {
        'schema_version': 1,
        'version': 'deploy-v20261217_000000_001',
        'artifact': {'manifest_sha256': hashlib.sha256((root / rm.MANIFEST_NAME).read_bytes()).hexdigest()},
    }
    (root / rm.RELEASE_META_NAME).write_text(json.dumps(meta), encoding='utf-8')
    return root


def test_build_manifest_deterministic_lf_and_sorted(tmp_path):
    root = tmp_path / 'r'
    (root / 'b').mkdir(parents=True)
    (root / 'a.txt').write_text('x', encoding='utf-8')
    (root / 'b' / 'c.txt').write_text('y', encoding='utf-8')
    (root / '__pycache__').mkdir()
    (root / '__pycache__' / 'z.pyc').write_text('bad', encoding='utf-8')
    (root / 'tmp.tmp').write_text('tmp', encoding='utf-8')
    m1 = rm.build_manifest(root)
    m2 = rm.build_manifest(root)
    assert m1 == m2
    assert '\r' not in m1
    paths = [ln.split('  ', 1)[1] for ln in m1.splitlines()]
    assert paths == sorted(paths)
    assert paths == ['a.txt', 'b/c.txt']


def test_verify_manifest_detects_tamper_missing_extra(tmp_path):
    root = _make_valid_root(tmp_path)
    assert rm.verify_manifest(root, require_pg_marker=True) == []

    (root / 'config' / 'a.toml').write_text('k = 2\n', encoding='utf-8')
    kinds = {v.kind for v in rm.verify_manifest(root)}
    assert 'mismatch' in kinds

    (root / 'config' / 'a.toml').unlink()
    kinds = {v.kind for v in rm.verify_manifest(root)}
    assert 'missing' in kinds

    (root / 'extra.txt').write_text('extra', encoding='utf-8')
    kinds = {v.kind for v in rm.verify_manifest(root)}
    assert 'extra' in kinds


def test_verify_manifest_missing_or_bad_manifest(tmp_path):
    root = tmp_path / 'empty'
    root.mkdir()
    assert rm.verify_manifest(root)[0].kind == 'manifest_missing'
    (root / rm.MANIFEST_NAME).write_text('bad-line\n', encoding='utf-8')
    assert any(v.kind == 'manifest_format' for v in rm.verify_manifest(root))


def test_pg_marker_digest_mismatch_detected(tmp_path):
    root = _make_valid_root(tmp_path)
    sql = root / 'backend' / 'schemas' / 'generated_schema_pg.sql'
    marker = json.loads((root / rm.PG_MARKER_NAME).read_text(encoding='utf-8'))
    marker['schema_pg_sha256'] = '0' * 64
    (root / rm.PG_MARKER_NAME).write_text(json.dumps(marker), encoding='utf-8')
    # 重新生成 manifest 保证只有 marker 摘要冲突
    (root / rm.MANIFEST_NAME).write_text(rm.build_manifest(root), encoding='utf-8', newline='\n')
    kinds = {v.kind for v in rm.verify_manifest(root)}
    assert 'pg_marker_mismatch' in kinds
    assert sql.exists()


def test_verify_manifest_release_meta_hash_mismatch(tmp_path):
    root = _make_valid_root(tmp_path)
    meta = json.loads((root / rm.RELEASE_META_NAME).read_text(encoding='utf-8'))
    meta['artifact']['manifest_sha256'] = 'f' * 64
    (root / rm.RELEASE_META_NAME).write_text(json.dumps(meta), encoding='utf-8')
    assert any(v.kind == 'meta_mismatch' for v in rm.verify_manifest(root))


def test_verify_zip_roundtrip_and_tamper(tmp_path):
    root = _make_valid_root(tmp_path)
    version = 'deploy-v20261217_000000_001'
    zpath = tmp_path / f'{version}.zip'
    with zipfile.ZipFile(zpath, 'w') as zf:
        for p in sorted(root.rglob('*')):
            if p.is_file():
                zf.write(p, f"{version}/{p.relative_to(root).as_posix()}")
    res = rm.verify_zip(zpath)
    assert res.ok, res.violations
    assert res.version == version

    bad = tmp_path / 'bad.zip'
    with zipfile.ZipFile(bad, 'w') as zf:
        zf.writestr(f'{version}/MANIFEST.sha256', (root / rm.MANIFEST_NAME).read_text(encoding='utf-8'))
        zf.writestr(f'{version}/config/a.toml', 'k = 999\n')
    res_bad = rm.verify_zip(bad)
    assert not res_bad.ok
    assert any(v.kind == 'mismatch' for v in res_bad.violations)


def test_verify_zip_rejects_path_traversal(tmp_path):
    z = tmp_path / 'evil.zip'
    with zipfile.ZipFile(z, 'w') as zf:
        zf.writestr('../evil.txt', 'x')
        zf.writestr('MANIFEST.sha256', '')
    assert not rm.verify_zip(z).ok


def test_release_manifest_cli(tmp_path):
    root = _make_valid_root(tmp_path)
    r = subprocess.run([sys.executable, '-m', 'tools.lib.release_manifest', 'verify', str(root)],
                       cwd=str(ROOT), capture_output=True, text=True, encoding='utf-8')
    assert r.returncode == 0, r.stdout + r.stderr
    assert '[OK]' in r.stdout
    (root / 'config' / 'a.toml').write_text('tampered\n', encoding='utf-8')
    r2 = subprocess.run([sys.executable, '-m', 'tools.lib.release_manifest', 'verify', str(root)],
                        cwd=str(ROOT), capture_output=True, text=True, encoding='utf-8')
    assert r2.returncode == 1


_FAKE_VERIFIER = r'''
import argparse, hashlib, json, sys
from pathlib import Path
ap = argparse.ArgumentParser()
ap.add_argument('--output', required=True)
a = ap.parse_args()
repo = Path(__file__).resolve().parents[1]
sql = repo / 'meta' / 'schemas' / 'generated_schema_pg.sql'
rls = repo / 'meta' / 'schemas' / 'generated_rls.sql'
if not sql.is_file():
    sys.exit('missing schema')
data = {'ok': True, 'schema_pg_sha256': hashlib.sha256(sql.read_bytes()).hexdigest(),
        'rls_sha256': hashlib.sha256(rls.read_bytes()).hexdigest() if rls.is_file() else None}
Path(a.output).write_text(json.dumps(data), encoding='utf-8')
'''


def _make_fake_repo(tmp_path: Path):
    repo = tmp_path / 'repo'
    (repo / 'tools' / 'config').mkdir(parents=True)
    (repo / 'tools' / 'verify_release_pg_artifacts.py').write_text(_FAKE_VERIFIER, encoding='utf-8')
    (repo / 'tools' / 'config' / 'deploy_topology.yaml').write_text(
        'staging:\n'
        '  deploy_root: /srv/staging/current\n'
        '  backend: sqlite\n'
        '  services:\n'
        '    frontend: {port: 13006}\n'
        '    backend: {port: 13010}\n',
        encoding='utf-8',
    )
    (repo / 'meta' / 'schemas').mkdir(parents=True)
    (repo / 'meta' / 'schemas' / 'generated_schema_pg.sql').write_text('CREATE TABLE x(id int);\n', encoding='utf-8')
    (repo / 'meta' / 'schemas' / 'generated_rls.sql').write_text('ALTER TABLE x ENABLE RLS;\n', encoding='utf-8')
    (repo / 'server.py').write_text('print("ok")\n', encoding='utf-8')
    (repo / 'scripts').mkdir()
    (repo / 'scripts' / 'run.sh').write_text('#!/bin/sh\necho ok\n', encoding='utf-8')
    (repo / 'config').mkdir()
    (repo / 'config' / 'app.toml').write_text('x = 1\n', encoding='utf-8')
    (repo / 'migrations').mkdir()
    (repo / 'migrations' / '001.sql').write_text('-- m\n', encoding='utf-8')
    return repo


def test_package_core_build_and_verify_roundtrip(tmp_path):
    repo = _make_fake_repo(tmp_path)
    out = tmp_path / 'out'
    out.mkdir()
    res = package_core.build_package(
        repo, output_dir=out, build_root=tmp_path / 'build', skip_frontend=True, env_name='staging',
        version='deploy-v20261217_101010_001', commit='abc123', branch='main', builder='tester',
        python_bin=sys.executable,
    )
    assert res.version == 'deploy-v20261217_101010_001'
    assert res.zip_path.is_file()
    assert res.stage_dir.is_dir()
    assert len(res.manifest_sha256) == 64
    meta = json.loads((res.stage_dir / rm.RELEASE_META_NAME).read_text(encoding='utf-8'))
    assert meta['build']['commit'] == 'abc123'
    assert meta['build']['source'] == 'local'
    assert meta['artifact']['manifest_sha256'] == res.manifest_sha256
    assert meta['compat']['db_backend'] == 'sqlite'
    assert (res.stage_dir / 'backend' / 'schemas' / 'generated_schema_pg.sql').is_file()
    assert (res.stage_dir / 'migrations' / '001.sql').is_file()
    assert rm.verify_manifest(res.stage_dir, require_pg_marker=True) == []
    zr = rm.verify_zip(res.zip_path)
    assert zr.ok, zr.violations
    mf_lines = (res.stage_dir / rm.MANIFEST_NAME).read_text(encoding='utf-8').splitlines()
    assert all(len(ln.split('  ', 1)[0]) == 64 for ln in mf_lines)
    # 拓扑派生端口进入 MANIFEST，不含硬编码
    mf = (res.stage_dir / 'MANIFEST').read_text(encoding='utf-8')
    assert 'backend=13010' in mf and 'frontend=13006' in mf


def test_package_core_seq3_and_pg_failure(tmp_path):
    repo = _make_fake_repo(tmp_path)
    out = tmp_path / 'out'
    out.mkdir()
    from datetime import datetime, timezone
    t = datetime(2026, 12, 17, 1, 2, 3, tzinfo=timezone.utc)
    v1 = package_core.next_version(out, now=t)
    assert v1 == 'deploy-v20261217_010203_001'
    (out / f'{v1}.zip').write_text('x', encoding='utf-8')
    assert package_core.next_version(out, now=t) == 'deploy-v20261217_010203_002'

    (repo / 'meta' / 'schemas' / 'generated_schema_pg.sql').unlink()
    with pytest.raises(package_core.PackageError):
        package_core.build_package(repo, output_dir=out, build_root=tmp_path / 'b2',
                                   skip_frontend=True, version='deploy-v20261217_010203_003',
                                   python_bin=sys.executable)
