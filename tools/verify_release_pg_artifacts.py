# -*- coding: utf-8 -*-
"""发布流水线 PG 产物链校验（P1-1）。

发布前强制校验（缺一不发布）:
1. ``meta/schemas/generated_schema_pg.sql`` 存在且非空；
2. 与元模型快照无漂移：
   ``python -m meta.tools.sync_schema --check --against snapshot --source postgresql``；
3. 部署拓扑校验通过：``python tools/validate_deploy_topology.py``；
4. 校验通过后写出通过标记 JSON（含产物 sha256），供打包脚本/发布审计取证。

用法:
    python tools/verify_release_pg_artifacts.py
    python tools/verify_release_pg_artifacts.py --output build/PG_ARTIFACTS_VERIFIED.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

REPO_ROOT = Path(__file__).resolve().parents[1]
PG_SCHEMA_ARTIFACT = REPO_ROOT / 'meta' / 'schemas' / 'generated_schema_pg.sql'
PG_RLS_ARTIFACT = REPO_ROOT / 'meta' / 'schemas' / 'generated_rls.sql'
DEFAULT_MARKER = REPO_ROOT / 'build' / 'PG_ARTIFACTS_VERIFIED.json'


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, 'rb') as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def _run(cmd: List[str]) -> Dict[str, Any]:
    proc = subprocess.run(
        cmd,
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        encoding='utf-8',
        errors='replace',
    )
    return {
        'cmd': cmd,
        'returncode': proc.returncode,
        'stdout': (proc.stdout or '')[-2000:],
        'stderr': (proc.stderr or '')[-2000:],
    }


def verify() -> Dict[str, Any]:
    errors: List[str] = []
    checks: Dict[str, Any] = {}

    # 1) 产物存在且非空
    if not PG_SCHEMA_ARTIFACT.is_file():
        errors.append(f'缺少 PG 产物: {PG_SCHEMA_ARTIFACT.relative_to(REPO_ROOT)}')
    elif PG_SCHEMA_ARTIFACT.stat().st_size == 0:
        errors.append(f'PG 产物为空: {PG_SCHEMA_ARTIFACT.relative_to(REPO_ROOT)}')
    checks['artifact_exists'] = {
        'path': str(PG_SCHEMA_ARTIFACT.relative_to(REPO_ROOT)).replace('\\', '/'),
        'ok': not errors,
    }

    # 2) 快照漂移检查（SQLite / PG 两条生成链都要无漂移）
    drift_sqlite = _run([sys.executable, '-m', 'meta.tools.sync_schema',
                         '--check', '--against', 'snapshot'])
    checks['schema_drift_sqlite'] = {'ok': drift_sqlite['returncode'] == 0}
    if drift_sqlite['returncode'] != 0:
        errors.append('generated_schema.sql 快照漂移（先运行 sync_schema --generate）')
        checks['schema_drift_sqlite']['output'] = (
            drift_sqlite['stdout'] + drift_sqlite['stderr']).strip()[-1000:]

    drift_pg = _run([sys.executable, '-m', 'meta.tools.sync_schema',
                     '--check', '--against', 'snapshot', '--source', 'postgresql'])
    checks['schema_drift_pg'] = {'ok': drift_pg['returncode'] == 0}
    if drift_pg['returncode'] != 0:
        errors.append('generated_schema_pg.sql 快照漂移（先运行 sync_schema --generate）')
        checks['schema_drift_pg']['output'] = (
            drift_pg['stdout'] + drift_pg['stderr']).strip()[-1000:]

    # 3) 部署拓扑校验
    topology = _run([sys.executable, str(REPO_ROOT / 'tools' / 'validate_deploy_topology.py')])
    checks['deploy_topology'] = {'ok': topology['returncode'] == 0}
    if topology['returncode'] != 0:
        errors.append('deploy_topology.yaml 校验失败')
        checks['deploy_topology']['output'] = (
            topology['stdout'] + topology['stderr']).strip()[-1000:]

    marker: Dict[str, Any] = {
        'ok': not errors,
        'verified_at': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
        'schema_pg_sha256': _sha256(PG_SCHEMA_ARTIFACT) if PG_SCHEMA_ARTIFACT.is_file() else None,
        'rls_sha256': _sha256(PG_RLS_ARTIFACT) if PG_RLS_ARTIFACT.is_file() else None,
        'checks': checks,
        'errors': errors,
    }
    return marker


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='发布前 PG 产物链校验 (P1-1)')
    parser.add_argument('--output', default=str(DEFAULT_MARKER),
                        help='通过标记输出路径（仅校验通过时写入）')
    args = parser.parse_args(argv)

    marker = verify()
    output = Path(args.output)
    if marker['ok']:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(marker, ensure_ascii=False, indent=2) + '\n',
                          encoding='utf-8')
        print('[OK] PG 发布产物校验通过: %s' % output)
        print('     schema_pg_sha256=%s' % marker['schema_pg_sha256'])
        return 0

    for err in marker['errors']:
        print('[FAIL] %s' % err, file=sys.stderr)
    for name, item in marker['checks'].items():
        if not item.get('ok') and item.get('output'):
            print('  --- %s ---' % name, file=sys.stderr)
            print(item['output'], file=sys.stderr)
    return 1


if __name__ == '__main__':
    sys.exit(main())
