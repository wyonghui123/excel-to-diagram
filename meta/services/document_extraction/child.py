# -*- coding: utf-8 -*-
"""抽取子进程入口（M2）。

只做一件事：从 stdin 读 JSON 参数 → 调解析引擎 → 把结果 JSON 打到 stdout。
不连数据库、不读写业务表；崩溃/超时由父进程（worker）兜底。
"""

import json
import sys

from meta.services.document_extraction import constants as C
from meta.services.document_extraction import engine
from meta.services.document_extraction.parsers import base

MAX_INPUT_BYTES = 1024 * 1024


def run(payload: dict) -> dict:
    try:
        result = engine.parse_file(
            payload.get('path'),
            payload.get('file_name') or '',
            ocr_enabled=payload.get('ocr_enabled'),
        )
        return {'ok': True, 'result': result.to_dict()}
    except base.ParseError as exc:
        return {'ok': False, 'error_code': exc.error_code,
                'error_message': exc.message}
    except Exception as exc:  # noqa: BLE001 - 子进程必须把异常转成错误码
        return {'ok': False, 'error_code': C.ERROR_ENGINE_CRASH,
                'error_message': repr(exc)}


def _emit(data: dict) -> None:
    """字节级输出 UTF-8：Windows 下 stdout 管道默认 GBK，print 会把中文编坏。"""
    sys.stdout.buffer.write(
        json.dumps(data, ensure_ascii=False, default=str).encode('utf-8'))
    sys.stdout.buffer.flush()


def main() -> int:
    raw = sys.stdin.buffer.read(MAX_INPUT_BYTES + 1)
    if len(raw) > MAX_INPUT_BYTES:
        payload = {}
    else:
        try:
            payload = json.loads(raw.decode('utf-8') or '{}')
        except ValueError:
            _emit({'ok': False,
                   'error_code': C.ERROR_ENGINE_CRASH,
                   'error_message': 'invalid child payload'})
            return 1

    _emit(run(payload))
    return 0


if __name__ == '__main__':
    sys.exit(main())