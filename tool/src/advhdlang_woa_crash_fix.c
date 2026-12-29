/* AdvHDLang.dll 驻留桩 —— 修 Steam 版 IMHHW 1.72c 原生引擎崩溃
 *
 * 目标游戏：Steam AppID 326480《If My Heart Had Wings》AdvHD 1.72c（32 位）
 * 触发环境：Windows on ARM（WOA 11，x86 经 xtajit 仿真）及 Windows 11 平板姿态
 *
 * 本桩从 AdvHDLang.dll 的 DllMain（DLL_PROCESS_ATTACH）进入，对宿主执行内存热修：
 *
 * 1) PNA 预加载器越界图层跳过
 *    sub_0047f880 在 0x47ff59 处拿到旧槽 PNA 记录后，若图层号 >= PNA 图层数
 *    （GetLayerOffset 返回 0 且不写出参），原代码仍落到 0x47ff76 读取未初始化
 *    的栈变量 [ebp-0xd8] 作为大小并入队，WOA 上残留 ntdll 地址 ~1.9GB 导致
 *    malloc 吃掉 1.9GB 后下一次分配 OOM，随后 fread(NULL) 抛 0xc0000417。
 *    把 0x47ff5c 的 jge 与 0x47ff63 的 je 改为跳到循环继续点 0x47ffb5，
 *    即越界 / 空表时跳过本次入队（stack 平衡，无寄存器副作用）。
 *
 * 2) 窗口创建期 ToggleFullscreen 空指针防护
 *    窗口模式启动时 CreateWindowExW(WS_VISIBLE|WS_OVERLAPPEDWINDOW) 尚未返回，
 *    全局渲染器指针 [0x587b6c] 还未初始化（它在 0x41b4a2 才赋值）。Windows 11
 *    平板姿态在 CreateWindowExW 内部自动最大化并同步派发 WM_SIZE(SIZE_MAXIMIZED)，
 *    经 0x419701 -> 0x419445 调用 ToggleFullscreen(0x41cdf0)，在 0x41d162
 *    对 [g_pRenderer+4] 写入触发 0xc000041d。
 *    在宿主 .text 尾部页内零填充区写一段 17 字节跳板：
 *        mov eax, [g_pRenderer]   ; 绝对地址取自命中指令的操作数
 *        test eax, eax
 *        jz  ret4                 ; 未初始化 -> 直接返回，跳过本次切换
 *        jmp ToggleFullscreen     ; 已初始化 -> 走原函数，功能不变
 *        ret 4
 *    再把 0x419446 的 call rel32 改指向跳板。跳板在宿主映像内，即使本 DLL
 *    被 FreeLibrary 卸载也不受影响。
 *
 * 关键实现约束（同姊妹项目，均为实机踩出来的）：
 *   * DllMain 里不能用 VirtualProtect 改宿主页（实测必崩、加载器回滚）
 *     —— 改用 WriteProcessMemory，它内部自行处理页保护
 *   * CreateFileA / CreateThread 在 DllMain 里不可用（loader lock）
 *   * 追加节运行时是 PAGE_EXECUTE_WRITECOPY，直接写触发 COW 失败
 *   * 代码必须零重定位（原件无 .reloc 节）
 *   * 导出名比较必须逐字符 + NUL，不能按 4 字节分组
 *   * AddressOfNameOrdinals 是 u16 数组；索引前检查 idx < NumberOfFunctions
 *   * 不写死任何绝对 RVA：按逐字节特征在宿主 .text 中扫描，命中数必须为 1；
 *     任一校验字节不符或命中数 != 1 时该项什么都不改（安全退化）
 */
typedef unsigned int u32;
typedef unsigned short u16;
typedef unsigned char u8;
typedef void *handle_t;
typedef int (__stdcall *PFN)(void *, void *, const void *, u32, u32 *);

#define PROC_SELF ((void *)(long)-1)          /* GetCurrentProcess 伪句柄 */

/* PEB->Ldr->InInitOrder 走 2 步取 kernel32!DllBase。 */
static void *kmod(u32 *peb)
{
    u32 *ldr, *cur;
    int i;
    if (!peb) return 0;
    ldr = (u32 *)peb[0x0C / 4];
    if (!ldr) return 0;
    cur = (u32 *)ldr[0x1C / 4];
    if (!cur) return 0;
    for (i = 0; i < 2; ++i) cur = (u32 *)cur[0];
    if (!cur) return 0;
    return (void *)cur[2];
}

/* 纯立即数比较，避免任何 .rdata / 字符串字面量重定位。 */
static int is_wpm(const char *p)
{
    return p[0]=='W'&&p[1]=='r'&&p[2]=='i'&&p[3]=='t'&&p[4]=='e'&&p[5]=='P'&&
           p[6]=='r'&&p[7]=='o'&&p[8]=='c'&&p[9]=='e'&&p[10]=='s'&&p[11]=='s'&&
           p[12]=='M'&&p[13]=='e'&&p[14]=='m'&&p[15]=='o'&&p[16]=='r'&&p[17]=='y'&&
           p[18]==0;
}

static void *find_wpm(unsigned char *b)
{
    u32 lfan, er, *exp, nf, nn, *fn, *nm, j;
    const unsigned short *od;
    if (!b) return 0;
    lfan = *(u32 *)(b + 0x3C);
    if (lfan > 0x1000) return 0;
    er = *(u32 *)(b + lfan + 0x78);
    if (!er) return 0;
    exp = (u32 *)(b + er);
    nf = exp[5]; nn = exp[6];
    if (nn > 65536 || nf > 65536) return 0;
    fn = (u32 *)(b + exp[7]);
    nm = (u32 *)(b + exp[8]);
    od = (const unsigned short *)(b + exp[9]);
    for (j = 0; j < nn; ++j) {
        u32 o;
        if (!is_wpm((const char *)(b + nm[j]))) continue;
        o = od[j];
        if (o >= nf) return 0;
        return (void *)(b + fn[o]);
    }
    return 0;
}

/* ---- 宿主指令特征（逐字节，全部来自 AdvHD 1.72c 脱壳件实测） ---- */

/* Bug 1：0x47ff59 起 35 字节，含两处待改条件跳转与未初始化读取。 */
static int match_b1(const u8 *p)
{
    return p[0]==0x3b && p[1]==0x7e && p[2]==0x40 && p[3]==0x7d && p[4]==0x18 &&
           p[5]==0x8b && p[6]==0x4e && p[7]==0x44 && p[8]==0x85 && p[9]==0xc9 &&
           p[10]==0x74 && p[11]==0x11 && p[12]==0x8d && p[13]==0x04 && p[14]==0x7f &&
           p[15]==0x03 && p[16]==0xc0 && p[17]==0x8b && p[18]==0x44 && p[19]==0xc1 &&
           p[20]==0x28 && p[21]==0x89 && p[22]==0x85 && p[23]==0x28 && p[24]==0xff &&
           p[25]==0xff && p[26]==0xff && p[27]==0xeb && p[28]==0x06 && p[29]==0x8b &&
           p[30]==0x85 && p[31]==0x28 && p[32]==0xff && p[33]==0xff && p[34]==0xff;
}

/* Bug 1 循环继续点：0x47ffb5 起 24 字节，验证两个改写跳转的落点。 */
static int match_b1cont(const u8 *p)
{
    return p[0]==0x8b && p[1]==0x85 && p[2]==0x50 && p[3]==0xff && p[4]==0xff &&
           p[5]==0xff && p[6]==0x83 && p[7]==0xc0 && p[8]==0x10 && p[9]==0x83 &&
           p[10]==0xad && p[11]==0x54 && p[12]==0xff && p[13]==0xff && p[14]==0xff &&
           p[15]==0x01 && p[16]==0x89 && p[17]==0x85 && p[18]==0x50 && p[19]==0xff &&
           p[20]==0xff && p[21]==0xff && p[22]==0x0f && p[23]==0x85;
}

/* Bug 2 全局渲染器指针：0x41d151 起 28 字节。
 * 偏移 2..5 是 `mov ecx, ds:[g_pRenderer]` 的绝对地址操作数。 */
static int match_gp(const u8 *p)
{
    return p[0]==0x8b && p[1]==0x0d && p[2]==0x6c && p[3]==0x7b && p[4]==0x58 &&
           p[5]==0x00 && p[6]==0x89 && p[7]==0x35 && p[8]==0x24 && p[9]==0xcd &&
           p[10]==0x58 && p[11]==0x00 && p[12]==0x83 && p[13]==0xf6 && p[14]==0x01 &&
           p[15]==0x56 && p[16]==0x51 && p[17]==0x89 && p[18]==0x41 && p[19]==0x04 &&
           p[20]==0x89 && p[21]==0x51 && p[22]==0x08 && p[23]==0xe8 && p[24]==0xd3 &&
           p[25]==0x4d && p[26]==0xff && p[27]==0xff;
}

/* Bug 2 待改写调用点：0x419445 起 23 字节。
 * 偏移 1 是 call 操作码 E8，偏移 2..5 是其 rel32。 */
static int match_call(const u8 *p)
{
    return p[0]==0x56 && p[1]==0xe8 && p[2]==0xa5 && p[3]==0x39 && p[4]==0x00 &&
           p[5]==0x00 && p[6]==0xc7 && p[7]==0x05 && p[8]==0x14 && p[9]==0x7b &&
           p[10]==0x58 && p[11]==0x00 && p[12]==0x01 && p[13]==0x00 && p[14]==0x00 &&
           p[15]==0x00 && p[16]==0x33 && p[17]==0xc0 && p[18]==0xe9 && p[19]==0xde &&
           p[20]==0x08 && p[21]==0x00 && p[22]==0x00;
}

/* 三个独立扫描器：要求特征在 .text 的 [lo, hi) 内恰好命中 1 次。
 * 返回命中 RVA（相对宿主基址），失败返回 0。 */
static u32 scan_b1(u8 *h, u32 lo, u32 hi)
{
    u32 i, hits = 0, at = 0;
    if (hi < 35) return 0;
    for (i = lo; i + 35 <= hi; ++i) {
        if (match_b1(h + i)) {
            ++hits;
            if (hits == 1) at = i;
            else break;
        }
    }
    return hits == 1 ? at : 0;
}

static u32 scan_gp(u8 *h, u32 lo, u32 hi)
{
    u32 i, hits = 0, at = 0;
    if (hi < 28) return 0;
    for (i = lo; i + 28 <= hi; ++i) {
        if (match_gp(h + i)) {
            ++hits;
            if (hits == 1) at = i;
            else break;
        }
    }
    return hits == 1 ? at : 0;
}

static u32 scan_call(u8 *h, u32 lo, u32 hi)
{
    u32 i, hits = 0, at = 0;
    if (hi < 23) return 0;
    for (i = lo; i + 23 <= hi; ++i) {
        if (match_call(h + i)) {
            ++hits;
            if (hits == 1) at = i;
            else break;
        }
    }
    return hits == 1 ? at : 0;
}

/* WriteProcessMemory 包装：只有写入字节数完全相符才算成功。
 * 强制内联，避免编译器把辅助函数排到 .text 最前面而让入口点偏移 0 错位。 */
static __attribute__((always_inline)) inline int wr(PFN wpm, u32 va, const void *src, u32 n)
{
    u32 written = 0;
    if (!wpm) return 0;
    if (!wpm(PROC_SELF, (void *)(unsigned long)va, src, n, &written)) return 0;
    return written == n;
}


/* 对已解析的宿主映像执行两项补丁。独立成函数，便于离线测试直接喂入
 * 模拟映像与假 WriteProcessMemory。 */
static void patch_host(u8 *h, u32 base, PFN wpm)
{
    u32 lfan, nsec, sizeopt, sec, img, i;
    u32 tlo = 0, tvs = 0, text_end = 0, page_end;
    u32 b1, gp, cs;
    u32 va, callee, gpa, tramp;
    u32 p32;
    u8 nb;
    u8 tr[17], cb[4], zb[17];

    /* 宿主 PE 段表：找 .text，并取 SizeOfImage 做边界钳制。 */
    lfan = *(u32 *)(h + 0x3C);
    if (lfan > 0x1000) return;
    nsec = *(u16 *)(h + lfan + 6);
    sizeopt = *(u16 *)(h + lfan + 20);
    img = *(u32 *)(h + lfan + 24 + 56);
    sec = lfan + 24 + sizeopt;
    if (nsec == 0 || nsec > 96) return;
    for (i = 0; i < nsec; ++i) {
        u8 *s = h + sec + i * 40;
        if (s[0]=='.' && s[1]=='t' && s[2]=='e' && s[3]=='x' && s[4]=='t') {
            tlo = *(u32 *)(s + 12);              /* VirtualAddress */
            tvs = *(u32 *)(s + 8);               /* VirtualSize */
            break;
        }
    }
    if (!tlo || tvs == 0) return;
    text_end = tlo + tvs;
    if (text_end > img || text_end <= tlo) return;

    /* ================= Bug 1 ================= */
    b1 = scan_b1(h, tlo, text_end);
    if (b1) {
        /* 两个目标跳转都落到循环继续点，且该落点指令形态吻合才改。 */
        if (b1 + 0x5c + 24 <= text_end &&
            match_b1cont(h + b1 + 0x5c)) {
            va = base + b1;
            nb = 0x57;                           /* jge +0x57 -> b1+0x5c */
            if (wr(wpm, va + 4, &nb, 1)) {
                nb = 0x50;                       /* je  +0x50 -> b1+0x5c */
                if (!wr(wpm, va + 11, &nb, 1)) {
                    nb = 0x18;                   /* 第二处失败则回滚第一处 */
                    wr(wpm, va + 4, &nb, 1);
                }
            }
        }
    }

    /* ================= Bug 2 ================= */
    gp = scan_gp(h, tlo, text_end);
    cs = scan_call(h, tlo, text_end);
    if (gp && cs) {
        /* 全局指针 VA 取自命中指令的操作数，不写死 RVA。 */
        gpa = *(u32 *)(h + gp + 2);
        if (gpa >= base && gpa < base + img && (gpa & 3) == 0) {
            /* 调用目标 = 调用点之后 + rel32；校验其确为 ToggleFullscreen 入口。 */
            p32 = *(u32 *)(h + cs + 2);
            callee = base + cs + 6 + p32;
            if (callee >= base + tlo && callee + 12 <= base + text_end &&
                h[callee - base + 0]==0x53 && h[callee - base + 1]==0x8b &&
                h[callee - base + 2]==0xdc && h[callee - base + 3]==0x83 &&
                h[callee - base + 4]==0xec && h[callee - base + 5]==0x08 &&
                h[callee - base + 6]==0x83 && h[callee - base + 7]==0xe4 &&
                h[callee - base + 8]==0xf8 && h[callee - base + 9]==0x83 &&
                h[callee - base + 10]==0xc4 && h[callee - base + 11]==0x04) {
                /* 尾部页内零填充区：VirtualSize 末端到页边界，取最后 32 字节。 */
                page_end = (text_end + 0xFFF) & ~0xFFF;
                if (page_end > text_end && page_end <= img && page_end - text_end >= 32) {
                    tramp = page_end - 0x20;
                    i = 0;
                    while (i < 32 && h[tramp + i] == 0) ++i;
                    if (i == 32) {
                        /* 17 字节跳板：
                         *   A1 <gpa>        mov eax, [g_pRenderer]
                         *   85 C0           test eax, eax
                         *   74 05           jz  ret4
                         *   E9 <rel32>      jmp ToggleFullscreen
                         *   C2 04 00        ret 4
                         */
                        tr[0] = 0xA1;
                        tr[1] = (u8)(gpa & 0xFF);
                        tr[2] = (u8)((gpa >> 8) & 0xFF);
                        tr[3] = (u8)((gpa >> 16) & 0xFF);
                        tr[4] = (u8)((gpa >> 24) & 0xFF);
                        tr[5] = 0x85; tr[6] = 0xC0;
                        tr[7] = 0x74; tr[8] = 0x05;
                        tr[9] = 0xE9;
                        p32 = callee - (base + tramp + 14);
                        tr[10] = (u8)(p32 & 0xFF);
                        tr[11] = (u8)((p32 >> 8) & 0xFF);
                        tr[12] = (u8)((p32 >> 16) & 0xFF);
                        tr[13] = (u8)((p32 >> 24) & 0xFF);
                        tr[14] = 0xC2; tr[15] = 0x04; tr[16] = 0x00;

                        if (wr(wpm, base + tramp, tr, 17)) {
                            /* call 指令在 cs+1，下条指令在 cs+6。 */
                            p32 = (base + tramp) - (base + cs + 6);
                            cb[0] = (u8)(p32 & 0xFF);
                            cb[1] = (u8)((p32 >> 8) & 0xFF);
                            cb[2] = (u8)((p32 >> 16) & 0xFF);
                            cb[3] = (u8)((p32 >> 24) & 0xFF);
                            if (!wr(wpm, base + cs + 2, cb, 4)) {
                                /* 改调用点失败则清掉跳板，保持原行为。 */
                                for (i = 0; i < 17; ++i) zb[i] = 0;
                                wr(wpm, base + tramp, zb, 17);
                            }
                        }
                    }
                }
            }
        }
    }
}

__attribute__((stdcall)) int stub_dllmain(handle_t inst, u32 reason, void *reserved)
{
    u32 *peb;
    u8 *h;
    u32 base;
    PFN wpm;

    (void)inst; (void)reserved;
    if (reason != 1) return 1;

    __asm__ volatile ("movl %%fs:0x30, %0" : "=r"(peb));
    if (!peb) return 1;
    h = (u8 *)peb[0x08 / 4];                     /* ImageBaseAddress */
    if (!h) return 1;
    base = (u32)(unsigned long)h;
    wpm = (PFN)find_wpm((u8 *)kmod(peb));
    if (!wpm) return 1;

    patch_host(h, base, wpm);
    return 1;
}
