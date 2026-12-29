# -*- coding: utf-8 -*-
"""发布件闸门。内容面校验，任何一项不过就拒绝交付。

校验对象：`dist/`（发布结构）或 `--dist <目录>` 指定的临时目录。

七项检查：
  1. 部件齐全       —— 两份 DLL + README.txt 都在，原有件也在
  2. 入口落位       —— AddressOfEntryPoint 必须等于 .stub 起始 VA
  3. 原有节零改动   —— 与原件比，所有原有节的 VA / 大小 / 内容逐字节相同
  4. 桩与定版件一致 —— .stub 的 VirtualSize 与内容必须等于 resource/advhdlang_stub.bin
  5. 桩内含四组扫描特征 —— Bug1 主特征、Bug1 继续点、g_pRenderer、调用点
  6. 桩内含补丁 API —— 有 WriteProcessMemory 的逐字符比较指令
  7. 宿主离线验证   —— 若 tmp/AdvHD_unpacked.exe 存在，跑 tool/hostsim.py 验证
                        唯一命中、补丁落点、跳板编码与幂等

用法:
    python script/check.py                 # 检查 dist/
    python script/check.py --dist          # 同上（build.py 调用）
    python script/check.py --dist <目录>   # 检查指定目录（负向用例用）
"""
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tool import pehot, hostsim  # noqa: E402

DEFAULT_TARGET = BASE / 'dist'
ORIG_DIR = BASE / 'resource' / 'original'
STUB = BASE / 'resource' / 'advhdlang_stub.bin'
HOST = BASE / 'tmp' / 'AdvHD_unpacked.exe'

PAIRS = ['AdvHDLang.dll', 'zh-CN/AdvHDLang.dll']

#: 与桩源码一致的扫描特征（用于校验定版桩里确实有这些立即数比较）。
STUB_SIGNATURES = [
    ('Bug1 主特征', hostsim.SIG_B1),
    ('Bug1循环继续点', hostsim.SIG_B1CONT),
    ('Bug2 g_pRenderer', hostsim.SIG_GP),
    ('Bug2 调用点', hostsim.SIG_CALL),
]


def sections(data):
    p = pehot.PEInfo(data)
    return p, {s['name']: s for s in p.sections}


def parse_cmp8(stub, i):
    """解析 `80 /7 ib` 形态的 cmp r/m8, imm8（mod=00/01，无 SIB）。

    → (disp, imm, instr_len) 或 None。
    """
    if i + 2 >= len(stub) or stub[i] != 0x80:
        return None
    modrm = stub[i + 1]
    mod = (modrm >> 6) & 3
    reg = (modrm >> 3) & 7
    rm = modrm & 7
    if reg != 7 or rm == 4:          # 只接受 cmp /7，且不处理 SIB
        return None
    if mod == 0:
        if rm == 5:
            return None
        disp = 0
        j = i + 2
    elif mod == 1:
        disp = stub[i + 2]
        j = i + 3
    else:
        return None
    if j >= len(stub):
        return None
    return disp, stub[j], j + 1 - i


def match_byte_compares(stub, seq):
    """在机器码里找编译器展开的逐字节立即数比较链。

    GCC 会把 `p[0]==c0 && p[1]==c1 && ...` 展开为一串
      `80 /7 ib`（cmp r/m8, imm8）指令，中间夹着短跳转。
    这里扫描连续且位移递增的 cmp 链，允许相邻 cmp 之间最多 8 字节的跳转。
    """
    n = len(seq)
    if n == 0:
        return True
    for start in range(len(stub)):
        first = parse_cmp8(stub, start)
        if not first or first[0] != 0 or first[1] != seq[0]:
            continue
        m = 1
        i = start + first[2]
        while m < n:
            found = False
            for j in range(i, min(len(stub), i + 8)):
                got = parse_cmp8(stub, j)
                if got and got[0] == m and got[1] == seq[m]:
                    m += 1
                    i = j + got[2]
                    found = True
                    break
            if not found:
                break
        if m == n:
            return True
    return False


def check_one(rel, pinned, target_dir):
    problems = []
    dist_path = target_dir / rel
    orig_path = ORIG_DIR / rel

    if not dist_path.exists():
        return ['%s: 产物不存在' % rel]
    if not orig_path.exists():
        return ['%s: 原件不存在' % rel]

    after = dist_path.read_bytes()
    orig = orig_path.read_bytes()
    pa, sa = sections(after)
    po, so = sections(orig)

    # 1 + 2. 部件与入口
    if '.stub' not in sa:
        return ['%s: 缺少 .stub 节' % rel]
    stub_sec = sa['.stub']
    if pa.entry != stub_sec['vaddr']:
        problems.append('%s: 入口 0x%x 不在 .stub 起始 0x%x（入口偏移必须为 0）'
                        % (rel, pa.entry, stub_sec['vaddr']))
    if pinned is not None and not (
            stub_sec['vaddr'] <= pa.entry < stub_sec['vaddr'] + len(pinned)):
        problems.append('%s: 入口 0x%x 越出定版桩范围 [0x%x, 0x%x)'
                        % (rel, pa.entry, stub_sec['vaddr'],
                           stub_sec['vaddr'] + len(pinned)))

    # 3. 原有节零改动（全部原有节都查，不只 .rsrc）
    if pa.nsec != po.nsec + 1:
        problems.append('%s: 节数 %d -> %d（应 +1）' % (rel, po.nsec, pa.nsec))
    for s0 in po.sections:
        s1 = next((x for x in pa.sections if x['name'] == s0['name']), None)
        if s1 is None:
            problems.append('%s: 原有节 %s 丢失' % (rel, s0['name']))
            continue
        if s1['vaddr'] != s0['vaddr']:
            problems.append('%s: %s VirtualAddress 变了 (0x%x -> 0x%x)'
                            % (rel, s0['name'], s0['vaddr'], s1['vaddr']))
        if s1['vsize'] != s0['vsize']:
            problems.append('%s: %s VirtualSize 变了 (0x%x -> 0x%x)'
                            % (rel, s0['name'], s0['vsize'], s1['vsize']))
        if s1['rsize'] != s0['rsize']:
            problems.append('%s: %s SizeOfRawData 变了 (0x%x -> 0x%x)'
                            % (rel, s0['name'], s0['rsize'], s1['rsize']))
        n = min(s0['rsize'], s1['rsize'])
        da = after[s1['raddr']:s1['raddr'] + n]
        do = orig[s0['raddr']:s0['raddr'] + n]
        if da != do:
            first = next((i for i in range(n) if da[i] != do[i]), None)
            problems.append('%s: %s 内容被改（首个差异 @+0x%x）'
                            % (rel, s0['name'], first))

    # pehot 手术不变量
    for p in pehot.verify(orig, after, len(pinned) if pinned else 0):
        problems.append('%s: pehot.verify: %s' % (rel, p))

    # 4. 桩与定版件一致
    stub_bytes = after[stub_sec['raddr']:stub_sec['raddr'] + stub_sec['rsize']]
    if pinned is None:
        problems.append('%s: 定版桩文件缺失' % rel)
    else:
        if stub_sec['vsize'] != len(pinned):
            problems.append('%s: .stub VirtualSize 0x%x != 定版桩 0x%x'
                            % (rel, stub_sec['vsize'], len(pinned)))
        elif stub_bytes[:len(pinned)] != pinned:
            first = next((i for i in range(len(pinned))
                          if stub_bytes[i] != pinned[i]), None)
            problems.append('%s: .stub 与定版桩不一致（首个差异 @+0x%x）'
                            % (rel, first))
        if len(stub_bytes) < len(pinned):
            problems.append('%s: .stub 原始数据过短（0x%x < 0x%x）'
                            % (rel, len(stub_bytes), len(pinned)))

    # 5. 桩内含四组扫描特征
    if pinned is not None:
        for name, sig in STUB_SIGNATURES:
            if not match_byte_compares(stub_bytes, sig):
                problems.append('%s: .stub 缺少 %s 的逐字节比较链' % (rel, name))
        if b'\x85\xc0\x74\x05' not in stub_bytes:
            problems.append('%s: .stub 缺少跳板 test/jz 编码' % rel)

        # 6. 桩含补丁 API 名逐字符比较
        if not match_byte_compares(stub_bytes, b'WriteProcessMemory\0'):
            problems.append('%s: .stub 缺少 "WriteProcessMemory" 比较链' % rel)

    return problems


def check_readme(target_dir):
    problems = []
    readme = target_dir / 'README.txt'
    if not readme.exists():
        problems.append('README.txt 缺失（发布包必须带玩家说明）')
        return problems
    if readme.stat().st_size < 1200:
        problems.append('README.txt 过短（%d B），疑似空壳' % readme.stat().st_size)
        return problems
    try:
        text = readme.read_text(encoding='utf-8')
    except UnicodeDecodeError:
        return ['README.txt 不是合法 UTF-8']
    for token in ('AdvHDLang.dll', 'zh-CN', 'README.txt'):
        if token not in text:
            problems.append('README.txt 缺少关键条目: %s' % token)
    if '验证游戏文件完整性' not in text or 'Verify integrity of game files' not in text:
        problems.append('README.txt 缺少中英双语还原说明')
    return problems


def parse_args(argv):
    target = DEFAULT_TARGET
    i = 0
    while i < len(argv):
        if argv[i] == '--dist':
            if i + 1 < len(argv) and not argv[i + 1].startswith('--'):
                target = Path(argv[i + 1])
                i += 2
            else:
                target = DEFAULT_TARGET
                i += 1
        else:
            raise SystemExit('未知参数: %s' % argv[i])
    return target


def main(argv=None):
    target_dir = parse_args(sys.argv[1:] if argv is None else argv)
    if not target_dir.exists():
        print('目录不存在: %s（先跑 script/build.py）' % target_dir)
        return 1

    pinned = STUB.read_bytes() if STUB.exists() else None
    problems = []
    for rel in PAIRS:
        problems += check_one(rel, pinned, target_dir)
    problems += check_readme(target_dir)

    # 7. 宿主离线验证（tmp 被 gitignore；缺失时跳过，不阻止无 tmp 的离线构建）
    host_lines = []
    if HOST.exists():
        hp, host_lines = hostsim.verify_image(HOST)
        problems += [('hostsim: ' + x) for x in hp]
    else:
        host_lines.append('缺少 %s，跳过宿主离线验证'
                          % HOST.relative_to(BASE))

    if problems:
        print('闸门失败：')
        for p in problems:
            print('  -', p)
        return 1

    print('闸门通过（%d 份产物 + README.txt）' % len(PAIRS))
    for rel in PAIRS:
        d = (target_dir / rel).read_bytes()
        p, s = sections(d)
        print('  %-22s %5d B  entry=0x%x  .stub=0x%x'
              % (rel, len(d), p.entry, s['.stub']['vsize']))
    if host_lines:
        print('宿主离线验证:')
        for line in host_lines:
            print('  ' + line)
    return 0


if __name__ == '__main__':
    sys.exit(main())
