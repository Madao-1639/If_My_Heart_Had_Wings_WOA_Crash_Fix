# -*- coding: utf-8 -*-
"""宿主离线验证：用脱壳件 `tmp/AdvHD_unpacked.exe` 的内存映像模拟桩的两项扫描与补丁。

不依赖 Win32 与外部反汇编器，全部按 PE 映像规则映射（节按 RVA 放置，VirtualSize
之后到页边界为加载器零填充），验证：
  * 四个特征序列在宿主 `.text` 内各恰好命中 1 次，命中 VA 为预期地址；
  * Bug 1 两处跳转改写后的目标精确落在 0x47ffb5 指令边界（与循环继续点特征吻合）；
  * Bug 2 全局指针操作数、调用目标、被调函数入口形态均吻合；
  * 17 字节跳板写在 `.text` 尾部页内零填充区，不覆盖任何已有代码/数据，
    jmp 目标与改写后的 call 目标算术精确；
  * 重复执行不会二次改动（幂等）。

供 `script/check.py` 调用，也可单跑：
    python tool/hostsim.py [tmp/AdvHD_unpacked.exe]
"""
import struct
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tool import pehot  # noqa: E402

IMAGE_BASE = 0x400000

# ---- 以下特征与 `tool/src/advhdlang_woa_crash_fix.c` 逐字节一致 ----
SIG_B1 = bytes.fromhex(
    '3b 7e 40 7d 18 8b 4e 44 85 c9 74 11 8d 04 7f 03 c0 '
    '8b 44 c1 28 89 85 28 ff ff ff eb 06 8b 85 28 ff ff ff')
SIG_B1CONT = bytes.fromhex(
    '8b 85 50 ff ff ff 83 c0 10 83 ad 54 ff ff ff 01 '
    '89 85 50 ff ff ff 0f 85')
SIG_GP = bytes.fromhex(
    '8b 0d 6c 7b 58 00 89 35 24 cd 58 00 83 f6 01 56 51 '
    '89 41 04 89 51 08 e8 d3 4d ff ff')
SIG_CALL = bytes.fromhex(
    '56 e8 a5 39 00 00 c7 05 14 7b 58 00 01 00 00 00 '
    '33 c0 e9 de 08 00 00')
CALLEE_PROLOGUE = bytes.fromhex('53 8b dc 83 ec 08 83 e4 f8 83 c4 04')

# ---- 1.72c 脱壳件预期落点（离线断言用，不是桩内写死的 RVA） ----
EXP_B1_RVA = 0x7ff59
EXP_B1CONT_RVA = 0x7ffb5
EXP_GP_RVA = 0x1d151
EXP_CALL_RVA = 0x19445
EXP_GPA = 0x587b6c
EXP_CALLEE_VA = 0x41cdf0
EXP_TRAMP_RVA = 0x14dfe0

#: Bug 1 改写后的两处相对位移。
B1_JGE_REL = 0x57
B1_JE_REL = 0x50


def load_image(path):
    """按已加载 PE 映像布局构造字节数组（保留节间与页内零填充）。"""
    data = Path(path).read_bytes()
    pe = pehot.PEInfo(data)
    mem = bytearray(pe.size_image)
    hdr = min(pe.size_headers, len(data))
    mem[:hdr] = data[:hdr]
    for s in pe.sections:
        if s['rsize'] and s['raddr'] < len(data):
            chunk = data[s['raddr']:s['raddr'] + s['rsize']]
            end = min(s['vaddr'] + len(chunk), len(mem))
            if end > s['vaddr']:
                mem[s['vaddr']:end] = chunk[:end - s['vaddr']]
    return mem, pe


def find_all(mem, sig, lo, hi):
    hits = []
    pos = lo
    while True:
        i = mem.find(sig, pos, hi)
        if i < 0:
            break
        hits.append(i)
        pos = i + 1
    return hits


def align_up(v, a):
    return (v + a - 1) // a * a


def verify_image(path):
    """→ (problems, lines)。problems 为空表示通过。"""
    problems = []
    lines = []
    mem, pe = load_image(path)
    secs = {s['name']: s for s in pe.sections}
    if '.text' not in secs:
        return ['宿主缺少 .text 节'], lines
    ts = secs['.text']
    lo = ts['vaddr']
    hi = ts['vaddr'] + ts['vsize']
    text_end = hi
    page_end = align_up(hi, 0x1000)
    lines.append('宿主: %s（%d 字节，base 0x%x，.text RVA 0x%x..0x%x）'
                 % (Path(path).name, len(mem), IMAGE_BASE, lo, hi))

    # ---- 特征唯一命中 ----
    expected = [
        ('Bug1 主特征', SIG_B1, EXP_B1_RVA),
        ('Bug1 循环继续点', SIG_B1CONT, EXP_B1CONT_RVA),
        ('Bug2 g_pRenderer 指令', SIG_GP, EXP_GP_RVA),
        ('Bug2 调用点', SIG_CALL, EXP_CALL_RVA),
    ]
    hits = {}
    for name, sig, exp in expected:
        got = find_all(mem, sig, lo, hi)
        if len(got) != 1:
            problems.append('%s 命中数 = %d（应为 1）' % (name, len(got)))
        elif got[0] != exp:
            problems.append('%s 命中 RVA 0x%x，预期 0x%x' % (name, got[0], exp))
        else:
            hits[name] = got[0]
            lines.append('%s: 唯一命中 VA 0x%x'
                         % (name, IMAGE_BASE + got[0]))

    if problems:
        return problems, lines

    b1 = hits['Bug1 主特征']
    cont = hits['Bug1 循环继续点']
    gp = hits['Bug2 g_pRenderer 指令']
    call = hits['Bug2 调用点']

    # ---- 模拟 Bug 1 ----
    m1 = bytearray(mem)
    if mem[b1 + 3] != 0x7D or mem[b1 + 10] != 0x74:
        problems.append('Bug1 待改位置操作码不符')
    if mem[b1 + 4] != 0x18 or mem[b1 + 11] != 0x11:
        problems.append('Bug1 原始相对位移不符')
    m1[b1 + 4] = B1_JGE_REL
    m1[b1 + 11] = B1_JE_REL
    # 解码两条近跳转并校验落点
    jge_va = IMAGE_BASE + b1 + 3
    je_va = IMAGE_BASE + b1 + 10
    jge_t = jge_va + 2 + struct.unpack_from('<b', m1, b1 + 4)[0]
    je_t = je_va + 2 + struct.unpack_from('<b', m1, b1 + 11)[0]
    exp_t = IMAGE_BASE + cont
    if jge_t != exp_t or je_t != exp_t:
        problems.append('Bug1 改写后跳转落点 0x%x / 0x%x，预期 0x%x'
                        % (jge_t, je_t, exp_t))
    if not (IMAGE_BASE + b1 + 0x5c == exp_t):
        problems.append('Bug1 循环继续点相对偏移不是 +0x5c')
    if m1[cont:cont + len(SIG_B1CONT)] != SIG_B1CONT:
        problems.append('Bug1 落点指令形态不符')
    if find_all(m1, SIG_B1, lo, hi):
        problems.append('Bug1 改写后原特征仍可命中')
    lines.append('Bug1 改写: jge 0x%x:+0x%x -> 0x%x；je 0x%x:+0x%x -> 0x%x'
                 % (jge_va, B1_JGE_REL, jge_t, je_va, B1_JE_REL, je_t))
    lines.append('Bug1 跳转落点为 0x%x 的 mov eax,[ebp-0xb0] 指令边界' % exp_t)

    # ---- 模拟 Bug 2 ----
    gpa = struct.unpack_from('<I', mem, gp + 2)[0]
    if gpa != EXP_GPA:
        problems.append('Bug2 g_pRenderer 操作数 0x%x，预期 0x%x' % (gpa, EXP_GPA))
    p32 = struct.unpack_from('<I', mem, call + 2)[0]
    callee = IMAGE_BASE + call + 6 + p32
    if callee != EXP_CALLEE_VA:
        problems.append('Bug2 call 目标 0x%x，预期 0x%x' % (callee, EXP_CALLEE_VA))
    cpr = mem[callee - IMAGE_BASE:callee - IMAGE_BASE + len(CALLEE_PROLOGUE)]
    if cpr != CALLEE_PROLOGUE:
        problems.append('Bug2 被调函数入口形态不符: %s' % cpr.hex(' '))
    if not (text_end <= page_end <= len(mem)):
        problems.append('Bug2 .text 页边界 0x%x 非法' % page_end)
    tramp_rva = page_end - 0x20
    if tramp_rva != EXP_TRAMP_RVA:
        problems.append('Bug2 跳板 RVA 0x%x，预期 0x%x' % (tramp_rva, EXP_TRAMP_RVA))
    if tramp_rva < text_end or tramp_rva + 17 > page_end:
        problems.append('Bug2 跳板越出 .text 尾部零填充区')
    if any(mem[tramp_rva:tramp_rva + 32]):
        problems.append('Bug2 跳板目标区存在非零字节（可能覆盖已有代码/数据）')
    tramp_va = IMAGE_BASE + tramp_rva

    tr = bytearray(17)
    tr[0] = 0xA1
    struct.pack_into('<I', tr, 1, gpa)
    tr[5:9] = b'\x85\xc0\x74\x05'      # test eax,eax ; jz rel8=+5 -> offset 14
    tr[9] = 0xE9
    struct.pack_into('<i', tr, 10, callee - (tramp_va + 14))
    tr[14:17] = b'\xc2\x04\x00'         # ret 4
    # 解码校验跳板
    if tr[0] != 0xA1 or struct.unpack_from('<I', tr, 1)[0] != gpa:
        problems.append('跳板 mov eax,[g_pRenderer] 编码错误')
    if tr[5:8] != b'\x85\xc0\x74' or tr[8] != 0x05 or tr[14] != 0xC2:
        problems.append('跳板空指针返回路径编码错误')
    j_rel = struct.unpack_from('<i', tr, 10)[0]
    if tramp_va + 14 + j_rel != callee:
        problems.append('跳板 jmp 目标 0x%x，预期 0x%x'
                        % (tramp_va + 14 + j_rel, callee))
    if tr[14:17] != b'\xc2\x04\x00':
        problems.append('跳板 ret 4 编码错误')

    m2 = bytearray(m1)
    m2[tramp_rva:tramp_rva + 17] = tr
    new_rel = tramp_va - (IMAGE_BASE + call + 6)
    struct.pack_into('<i', m2, call + 2, new_rel)
    call_va = IMAGE_BASE + call + 1
    patched_target = call_va + 5 + struct.unpack_from('<i', m2, call + 2)[0]
    if patched_target != tramp_va:
        problems.append('改写后 call 目标 0x%x，预期跳板 0x%x'
                        % (patched_target, tramp_va))
    if mem[call + 1] != 0xE8:
        problems.append('Bug2 调用点操作码不是 E8')
    if m2[call:call + len(SIG_CALL)] == SIG_CALL:
        problems.append('Bug2 改写后原调用点特征仍可命中')
    if len(find_all(m2, SIG_GP, lo, hi)) != 1:
        problems.append('Bug2 改写后 g_pRenderer 特征不再唯一')
    lines.append('Bug2 操作数: g_pRenderer VA = 0x%x' % gpa)
    lines.append('Bug2 调用点: call 0x%x -> 0x%x（入口形态吻合）' % (call_va, callee))
    lines.append('Bug2 跳板: VA 0x%x，17 字节，落于 .text 尾部零区 [0x%x,0x%x)'
                 % (tramp_va, IMAGE_BASE + text_end, IMAGE_BASE + page_end))
    lines.append('Bug2 跳板字节: %s' % tr.hex(' '))
    lines.append('Bug2 改写后 call 0x%x -> 0x%x' % (call_va, patched_target))

    # ---- 幂等：第二次执行不应再改任何字节 ----
    if not problems:
        # Bug1 主特征与 Bug2 调用点特征都已不存在，第二次扫描两项均跳过。
        if find_all(m2, SIG_B1, lo, hi) or find_all(m2, SIG_CALL, lo, hi):
            problems.append('幂等模拟失败：第二次仍会命中待改特征')
        if find_all(m2, SIG_B1CONT, lo, hi) != [cont] \
                or len(find_all(m2, SIG_GP, lo, hi)) != 1:
            problems.append('只读特征被意外破坏')

    return problems, lines


def main():
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else BASE / 'tmp' / 'AdvHD_unpacked.exe'
    if not path.exists():
        print('找不到宿主脱壳件: %s' % path)
        return 1
    problems, lines = verify_image(path)
    for line in lines:
        print('  ' + line)
    if problems:
        print('宿主离线验证失败：')
        for p in problems:
            print('  -', p)
        return 1
    print('宿主离线验证通过')
    return 0


if __name__ == '__main__':
    sys.exit(main())
