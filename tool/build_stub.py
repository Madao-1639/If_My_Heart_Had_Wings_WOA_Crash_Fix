# -*- coding: utf-8 -*-
"""从桩源码重新编译 `resource/advhdlang_stub.bin`。

依赖 MinGW-w64（i686）的 `i686-w64-mingw32-gcc`。脚本会：
  1. 用固定零重定位参数编译 `tool/src/advhdlang_woa_crash_fix.c`
  2. 从 COFF 对象里取 `stub_dllmain` 所在 `.text`
  3. 硬校验：`.text` 重定位数必须为 0、入口符号偏移必须为 0
  4. 写入 `resource/advhdlang_stub.bin`（内容相同时跳过，幂等）

用法：
    python tool/build_stub.py
"""
import os
import shutil
import subprocess
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tool import pehot  # noqa: E402

SRC = BASE / 'tool' / 'src' / 'advhdlang_woa_crash_fix.c'
OUT = BASE / 'resource' / 'advhdlang_stub.bin'
TMPDIR = BASE / 'tmp' / 'stub_build'

#: 与姊妹项目一致的零重定位编译参数。
CFLAGS = [
    '-O2',
    '-fno-reorder-blocks-and-partition',
    '-fno-tree-vectorize',
    '-fno-pic',
    '-fno-stack-protector',
    '-fno-asynchronous-unwind-tables',
    '-Wall',
    '-Wextra',
]


def main():
    if not SRC.exists():
        raise SystemExit('缺少桩源码: %s' % SRC)
    gcc = os.environ.get('CC') or shutil.which('i686-w64-mingw32-gcc')
    if not gcc:
        raise SystemExit('找不到 i686-w64-mingw32-gcc（先接入 32 位 MinGW 工具链）')

    TMPDIR.mkdir(parents=True, exist_ok=True)
    obj = TMPDIR / 'stub.o'
    cmd = [gcc] + CFLAGS + ['-c', '-o', str(obj), str(SRC)]
    print('编译:', ' '.join(cmd))
    r = subprocess.run(cmd)
    if r.returncode != 0:
        raise SystemExit('编译失败')

    # extract_text 会拒绝 .text 含任何重定位的对象；同时返回符号偏移。
    text, val = pehot.extract_text(str(obj), 'stub_dllmain')
    if val != 0:
        raise SystemExit('stub_dllmain 不在 .text 起始处（偏移 0x%x）' % val)
    if len(text) == 0:
        raise SystemExit('提取到空桩')

    old = OUT.read_bytes() if OUT.exists() else None
    if old == text:
        print('定版桩未变化: %s（%d 字节）' % (OUT.relative_to(BASE), len(text)))
    else:
        OUT.write_bytes(text)
        print('写入定版桩: %s（%d 字节）' % (OUT.relative_to(BASE), len(text)))
    print('零重定位校验: 通过（.text 重定位数 = 0）')
    return 0


if __name__ == '__main__':
    sys.exit(main())
