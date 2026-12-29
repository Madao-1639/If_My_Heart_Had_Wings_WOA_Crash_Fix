# 崩溃修复原理与技术档案

> 面向维护者。玩家说明见 `resource/README.txt`，项目简介见 `README.md` / `README_en.md`。
> 本文只写当前结论与机制，不写排查过程；所有地址均来自 Steam 版 `AdvHD.exe`（1.72c，AppID 326480）脱壳件 `tmp/AdvHD_unpacked.exe` 的独立复核，基址 `0x400000`。

---

## 1. 缺陷一：PNA 预加载器图层越界读取未初始化栈变量

### 现象

进入特定场景（如 `HUT_002.ws2 @ 0x73f9` 附近的跨句预加载）时，进程内存迅速膨胀约 1.9 GB；随后弹出 `AdvHD.exe - 应用程序错误`，异常码 `0xc0000417`，故障地址位于 `ucrtbase.dll`（ARM64 仿真区，实际是 UCRT 的 `fread` 参数校验失败）。第二次分配内存失败往往紧接着发生。

### 根因链

1. 预加载器 `sub_0047f880` 在遇到同一槽位（`st02`）的第二次 `0x34` 指令时，先在 `map1` 查到旧槽记录（例如 49 层的 `ST_ASA_02M.PNA`）并跳过更新；随后脚本内的 `0x39 st02 [68, 57, 0]` 仍沿用了旧 PNA 的 49 层表。
2. 当前在屏 PNA 分支（`0x47ff00` 循环）对图层 `57`、`68` 调用 `GetLayerOffset`（`sub_004c2900`，stdcall `ret 8`）。`sub_004c2900` 在越界时返回 `0` 且**不写出参** `[ebp-0xf8]`，调用方忽略返回值。
3. 紧随其后的条件判断检查的正是“图层号是否在表内”：

```asm
0x47ff4a  lea eax, [ebp-0xf8]
0x47ff50  mov ecx, esi
0x47ff52  push eax
0x47ff53  push edx                 ; layer_id
0x47ff54  call 0x4c2900            ; GetLayerOffset(layer_id, &offset)
0x47ff59  cmp edi, [esi+0x40]      ; 3b 7e 40  图层号 vs 图层数
0x47ff5c  jge 0x47ff76             ; 7d 18    越界仍去读未初始化值
0x47ff5e  mov ecx, [esi+0x44]      ; 8b 4e 44
0x47ff61  test ecx, ecx            ; 85 c9
0x47ff63  je 0x47ff76              ; 74 11    空表仍去读未初始化值
0x47ff65  lea eax, [edi+edi*2]
0x47ff68  add eax, eax
0x47ff6a  mov eax, [ecx+eax*8+0x28] ; 取该图层大小
0x47ff6e  mov [ebp-0xd8], eax      ; 写出参到栈变量
0x47ff74  jmp 0x47ff7c
0x47ff76  mov eax, [ebp-0xd8]      ; 未初始化栈变量
0x47ff7c  ... 拼栈参 ...
0x47ff9f  call dword ptr [eax+0x1c]
0x47ffb0  call 0x444900            ; 入队
0x47ffb5  ... 循环指针 += 0x10，计数 -= 1，继续 0x47ff00
```

4. 在 WOA 11（x86 经 xtajit 仿真）下，`[ebp-0xd8]` 的残留值稳定为 `SysWOW64\ntdll.dll` 中的地址 `0x76d72288`（约 1.90 GB）。该值被当作图层大小传给 `0x444900` 入队。随后缓冲管理对象构造 `sub_00402640` 执行 `malloc(size + 0x1f)`；对图层 57 申请 `0x76d73000` 字节（落于 `0x7ffff000`）成功吃掉约 1.9 GB，到图层 68 时下一次 `malloc` 返回 `NULL`。
5. `sub_00402640` 在分配失败时把对象字段 `[buf_obj+8] = 0`。调用者 `0x443f38..0x443f48`：

```asm
0x443f38  mov ecx, [edi+0x44]
0x443f3b  push esi
0x443f3c  push 1
0x443f3e  push ecx
0x443f40  mov [edi+0x48], eax
0x443f42  mov [edi+0x4c], ecx
0x443f45  push dword ptr [eax+0x8]  ; NULL
0x443f48  call dword ptr [0x54e5d4] ; fread(NULL, ...)
```

`fread` 收到 `NULL` 缓冲区，UCRT 触发 `0xc0000417`。

### 修法

把 `0x47ff5c` 的 `jge` 和 `0x47ff63` 的 `je` 都改为直接跳到循环继续点 `0x47ffb5`；越界或空表时跳过本图层的入队，不再读取未初始化的 `[ebp-0xd8]`。

```text
0x47ff5c: 7d 18  →  7d 57    ; jge 0x47ff5c+2+0x57 = 0x47ffb5
0x47ff63: 74 11  →  74 50    ; je  0x47ff63+2+0x50 = 0x47ffb5
```

栈平衡与寄存器副作用复核：

- 条件判断之前的 `push eax; push edx; call 0x4c2900` 由被调方 `ret 8` 清理，栈已平衡；两条跳转之前没有存活的临时栈项。
- 跳过的是“取数并 `push` 4 个参数、`call [eax+0x1c]`、`call 0x444900`”整段，不产生栈残留。
- 落点 `0x47ffb5` 执行 `mov eax,[ebp-0xb0]; add eax,0x10; sub [ebp-0xac],1; mov [ebp-0xb0],eax; jnz 0x47ff00`，循环顶部会重新从栈变量装载 `eax/ecx/edx/esi/edi`，不依赖被跳过路径的寄存器值。
- `0x47ffb5` 处是 `mov eax, [ebp-0xb0]` 的合法指令边界（独立特征 `8b 85 50 ff ff ff 83 c0 10 83 ad 54 ff ff ff 01 89 85 50 ff ff ff 0f 85` 唯一命中该地址）。

### 定位特征（不写死 RVA）

```text
主特征 35 字节（0x47ff59 起）：
  3b 7e 40 7d 18 8b 4e 44 85 c9 74 11 8d 04 7f 03 c0
  8b 44 c1 28 89 85 28 ff ff ff eb 06 8b 85 28 ff ff ff
继续点特征 24 字节（0x47ffb5 起）：
  8b 85 50 ff ff ff 83 c0 10 83 ad 54 ff ff ff 01
  89 85 50 ff ff ff 0f 85
```

桩在 `.text` 内逐字节扫描，要求各自恰好命中 1 次；主特征命中后再检查 `hit + 0x5c` 处是否匹配继续点特征，且两字节原值必须为 `0x18` / `0x11`。任一条件不符则本项不做任何写入。

### 另一分支与 `fread` 空指针的复核结论

- `0x47fe31..0x47feb4`（新建临时 PNA 分支）同样调用 `sub_004c2900` / `sub_004c2960` 并忽略返回值，若图层越界也会读到未初始化的 `[ebp-0xf4]` / `[ebp-0xf0]`。该分支不属于本次崩溃现场（崩在 `0x47ff48..0x47ffb5` 的当前在屏 PNA 分支），且用简单条件跳转无法安全旁路（没有现成的循环继续点）；在根因处跳过越界图层后，触发 1.9 GB 分配再 OOM 的路径已消失。v1.0 不修改该分支，保持最小补丁；若后续上游脚本能稳定让它命中越界，应另行用跳板加显式返回值检查加固。
- `0x443f45` 的 `fread(NULL)` 是 OOM 的结果而非独立根因；给这里加空指针判断需要在 `0x443f45` / `0x443f48` 附近放置跳板并重排 3~6 字节指令，改动面明显大于根因修复，且会掩盖内存耗尽问题。v1.0 不加这道防线，由 Bug 1 根因修复消除 OOM。

---

## 2. 缺陷二：窗口创建期 `ToggleFullscreen` 空指针写入

### 现象

在 Windows 11 平板姿态（无实体键盘，系统自动最大化新窗口）下，用启动设置选择“窗口模式启动”时，游戏窗口刚出现即报错：

```text
0x000000000041D162 指令引用了 0x0000000000000004 内存。该内存不能为 written。
```

退出码 `0xC000041D`。全屏模式启动不会触发；进入游戏后切窗口/最大化也不触发。

### 根因链

1. 窗口模式初始化路径在 `0x4189ef` 写入 `[0x58cd24] = 1`（窗口模式标记），随后 `0x418a60` 调用 `CreateWindowExW`，窗口样式为 `0x12cf0000`（`WS_VISIBLE | WS_OVERLAPPEDWINDOW`）。
2. `CreateWindowExW` 返回后（`0x418ac2` 之后），`0x418ac3` 调用 `0x41b820`，其中 `0x41b4a2` 才写入全局 Direct3D 渲染器指针 `[0x587b6c] = esi`。
3. Windows 11 平板姿态在 `CreateWindowExW` 内部就把新建窗口最大化，并同步派发 `WM_WINDOWPOSCHANGED → WM_SIZE`，`wParam = SIZE_MAXIMIZED = 2`。
4. `WM_SIZE` 处理位于 `0x4196bb`：`0x4196fe` 执行 `cmp edi, 2`，`0x419701` 执行 `je 0x419445`；后者在 `0x419445` 压栈窗口句柄并在 `0x419446` 调用 `ToggleFullscreen`（`0x41cdf0`）。
5. `ToggleFullscreen` 内部：

```asm
0x41d143  mov edx, [ebp+esi*8-0xac]
0x41d14a  mov eax, [ebp+esi*8-0xb0]
0x41d151  mov ecx, ds:[0x587b6c]      ; 8b 0d 6c 7b 58 00，此时仍为 0
0x41d157  mov ds:[0x58cd24], esi
0x41d15d  xor esi, 1
0x41d160  push esi
0x41d161  push ecx
0x41d162  mov [ecx+4], eax            ; 89 41 04 -> 写 [0x00000004]
0x41d165  mov [ecx+8], edx
```

### 修法：宿主 `.text` 尾部 17 字节跳板

不修改 `ToggleFullscreen` 函数体，也不让 `AdvHDLang.dll` 里的代码长期驻留；在宿主 `.text` 的 `VirtualSize` 末端到页边界之间的零填充区写入一段 17 字节跳板，并改写调用点 `0x419446` 的 `call rel32`。

宿主 `text` 布局（脱壳件）：

```text
.text  VirtualAddress = 0x1000
       VirtualSize    = 0x14c57f  -> 结束 VA 0x54d57f
       SizeOfRawData  = 0x14c600  -> 映射到 VA 0x54d600
       页边界         = 0x54e000  -> 下一节 .rdata 从此开始
尾部零填充区        = [0x54d57f, 0x54e000)（其中 0x54d600..0x54e000 为加载器零填充）
跳板位置            = 0x54dfe0（页边界前 32 字节；写入前核对 32 字节全零）
```

跳板机器码（17 字节，全部相对跳转，唯一立即数是运行时从 `0x41d151` 指令操作数读出的 `g_pRenderer` 绝对地址）：

```asm
0x54dfe0  A1 6C 7B 58 00       mov eax, ds:[0x587b6c]   ; g_pRenderer
0x54dfe5  85 C0                test eax, eax
0x54dfe7  74 05                jz 0x54dfee             ; 未初始化 -> 直接 ret 4
0x54dfe9  E9 02 EE EC FF       jmp 0x41cdf0            ; 已初始化 -> 原 ToggleFullscreen
0x54dfee  C2 04 00             ret 4                   ; stdcall 清理 call 压入的参数
```

调用点改写：

```text
0x419445: 56                     push esi
0x419446: E8 A5 39 00 00         call 0x41cdf0
   改为:  E8 95 4B 13 00         call 0x54dfe0
```

（`0x54dfe0 - (0x419446 + 5) = 0x134b95`，小端 `95 4b 13 00`。）

行为说明：

- 窗口创建期间 `[0x587b6c] == 0`，跳板 `ret 4` 直接返回，跳过这次伪造的 `WM_SIZE(SIZE_MAXIMIZED)` 切换，不触碰任何全局标志。
- `CreateWindowExW` 返回、`0x41b4a2` 初始化渲染器之后，用户再最大化窗口或走菜单/热键路径（另一调用点 `0x419a6f`）时 `[0x587b6c]` 非空，跳板 `jmp 0x41cdf0` 走完整原函数，正常全屏功能不变。
- 跳板与改写都位于 `AdvHD.exe` 映像内。引擎对 `AdvHDLang.dll` 是否调用 `FreeLibrary` 不再影响修复：本 DLL 只在 `DllMain` 加载回调中扫描并写入一次，之后不需要保持映射。

### 定位特征（不写死 RVA）

```text
g_pRenderer 指令特征 28 字节（0x41d151 起；偏移 2..5 为绝对地址操作数）：
  8b 0d 6c 7b 58 00 89 35 24 cd 58 00 83 f6 01 56 51
  89 41 04 89 51 08 e8 d3 4d ff ff
调用点特征 23 字节（0x419445 起；偏移 1 为 E8，偏移 2..5 为 rel32）：
  56 e8 a5 39 00 00 c7 05 14 7b 58 00 01 00 00 00
  33 c0 e9 de 08 00 00
被调函数入口形态（12 字节，0x41cdf0）：
  53 8b dc 83 ec 08 83 e4 f8 83 c4 04
```

校验规则：两个特征在 `.text` 内各必须唯一命中；`g_pRenderer` 地址直接从命中指令偏移 `+2` 的 32 位操作数读出并检查落在宿主映像内且 4 字节对齐；调用目标由调用点 `+6 + rel32` 计算并校验其入口前 12 字节等于 `ToggleFullscreen` 形态；尾部 32 字节必须全零；任一项不符则不写跳板也不改调用点。

---

## 3. 实现机制

### 载体：`AdvHDLang.dll` 追加 `.stub` 节

- 引擎启动时会加载语言资源 `AdvHDLang.dll`；原件是纯资源 DLL：`AddressOfEntryPoint = 0`，没有 `DllMain`，没有 `.reloc` 节。
- `tool/pehot.py` 做 PE 手术：headers 增长一个节头大小，原有节文件数据整体后移（节的 `VirtualAddress` 全部不变，资源树无需修补），末尾追加 `.stub` 节，写入定版桩，`AddressOfEntryPoint` 指向 `.stub` 起始。
- 原有 `.rdata` / `.rsrc` 逐字节不变，`LoadStringW` 读取的全部资源字符串与原版完全一致。
- 两份原件不同（根目录 `AdvHDLang.dll` 6,144 B，`zh-CN/AdvHDLang.dll` 3,072 B），分别手术；产物分别为 9,728 B 与 6,656 B。

### `DllMain` 纪律与桩执行流程

| 约束 | 实现 |
|---|---|
| `DllMain` 内禁止 `VirtualProtect` 改宿主页 | 只用 PEB 找到 `kernel32!WriteProcessMemory`，由它处理目标页保护 |
| `DllMain` 内禁止 `CreateFileA` / `CreateThread` | 不落盘、不建线程，全部同步内存操作 |
| 追加节运行时为 `PAGE_EXECUTE_WRITECOPY` | 不写自身节，只写宿主 `.text` 页 |
| 代码必须零重定位 | `-fno-pic -fno-tree-vectorize -fno-reorder-blocks-and-partition -fno-stack-protector -fno-asynchronous-unwind-tables`，编译后 `.text` 重定位数必须为 0 |
| 导出名比较 | 逐字符立即数 + NUL，不使用字符串字面量（否则引入 `.rdata` 重定位） |
| `AddressOfNameOrdinals` | 按 u16 读取，索引前检查 `idx < NumberOfFunctions` |
| 失效安全 | 每项特征独立：命中数 != 1 或任一校验字节不符则该项不写，另一项仍可独立生效 |

桩的执行顺序：

```text
reason != DLL_PROCESS_ATTACH(1) -> 返回 1
fs:[0x30] -> PEB -> [PEB+0x08] = 宿主 ImageBaseAddress
PEB->Ldr(+0x0C)->InInitOrder(+0x1C) 走 2 步 -> kernel32!DllBase
解析导出表 -> WriteProcessMemory
解析宿主节表 -> .text [VirtualAddress, VirtualAddress + VirtualSize)
扫描 Bug1 主特征 + 继续点特征 -> 两处 1 字节写入（第二处失败回滚第一处）
扫描 Bug2 g_pRenderer / 调用点特征 -> 校验 -> 写 17 字节跳板 -> 写 call rel32（失败回滚跳板为零）
返回 1
```

### 补丁写入细节

- Bug 1：两次 `WriteProcessMemory(..., 1 字节)`，只有 `written == 1` 才算成功；第二处失败时把第一处写回原值 `0x18`。
- Bug 2：先写 17 字节跳板，再写调用点 4 字节 rel32；`written` 必须分别等于 17 / 4。若调用点写入失败，把跳板 17 字节清零保持原行为。
- 所有写入只使用宿主基址 + 运行时扫描得到的 RVA 计算 VA，桩内没有任何写死的宿主 RVA 或函数绝对地址。

### 零重定位编译参数与产物

```text
-O2 -fno-reorder-blocks-and-partition -fno-tree-vectorize -fno-pic
-fno-stack-protector -fno-asynchronous-unwind-tables
```

`tool/build_stub.py` 调用 32 位 MinGW（`i686-w64-mingw32-gcc`）编译 `tool/src/advhdlang_woa_crash_fix.c`，通过 COFF 解析提取 `stub_dllmain` 所在 `.text`：节重定位数必须为 0，入口符号偏移必须为 0（保证 PE 手术 `entry_offset = 0` 精确落在桩入口）。当前定版桩大小 2,624 B，`.text` 重定位数 0。

---

## 4. 离线验证

`tool/hostsim.py` 不需要 Win32 或外部反汇编器：按 PE 映像规则把 `tmp/AdvHD_unpacked.exe` 节按 RVA 映射（`VirtualSize` 之后到页边界为零填充），复现桩的四组特征扫描、补丁写入与跳板编码检查。`script/check.py` 在 `tmp/AdvHD_unpacked.exe` 存在时自动调用它。

当前宿主的验证结果：

| 项目 | 结果 |
|---|---|
| Bug1 主特征 | 唯一命中 VA `0x47ff59` |
| Bug1 循环继续点 | 唯一命中 VA `0x47ffb5` |
| Bug2 `g_pRenderer` 指令 | 唯一命中 VA `0x41d151`，操作数 `0x587b6c` |
| Bug2 调用点 | 唯一命中 VA `0x419445`，call `0x419446 -> 0x41cdf0` |
| Bug1 改写 | `0x47ff5c: 7d 57 -> 0x47ffb5`；`0x47ff63: 74 50 -> 0x47ffb5` |
| Bug2 跳板 | VA `0x54dfe0`，17 字节，位于零填充区 `[0x54d57f, 0x54e000)` |
| Bug2 跳板字节 | `a1 6c 7b 58 00 85 c0 74 05 e9 02 ee ec ff c2 04 00` |
| Bug2 改写后调用 | `0x419446: E8 95 4b 13 00 -> call 0x54dfe0` |
| 幂等模拟 | 第二次执行时 Bug1 主特征与 Bug2 调用点特征均已不命中，不再改写 |

另外用同一份 C 源编译进临时 32 位测试宿主，在 `0x400000` 映射脱壳件后直接调用 `patch_host()` 以假 `WriteProcessMemory` 回写验证，得到的补丁字节与上表完全一致（`7d 57` / `74 50`、跳板 `a1 6c 7b 58 00 85 c0 74 05 e9 02 ee ec ff c2 04 00`、调用目标 `0x54dfe0`）。

---

## 5. 构建与闸门

```text
resource/original/{,zh-CN/}AdvHDLang.dll   原件（构建输入，只读）
resource/advhdlang_stub.bin                定版桩（2624 B 零重定位机器码）
resource/README.txt                        随包分发的玩家说明
tool/pehot.py                              PE 手术：追加代码节 + 设入口点
tool/src/advhdlang_woa_crash_fix.c         桩源码（全部实现约束与特征）
tool/build_stub.py                         重新编译定版桩并校验零重定位
tool/hostsim.py                            宿主脱壳件离线扫描/补丁/跳板验证
script/build.py                            原件 + 桩 -> dist/，构建后自动跑闸门
script/check.py                            内容面闸门（7 项）
script/package.py                          跑闸门 -> 打 ZIP -> 解压回读逐字节比对
```

### 闸门七项（`script/check.py`）

1. 部件齐全：两份 DLL 与 `README.txt` 存在且原件存在。
2. 入口落位：`AddressOfEntryPoint == .stub.VirtualAddress`。
3. 原有节零改动：全部原有节的 `VirtualAddress` / `VirtualSize` / `SizeOfRawData` / 数据逐字节不变，节数 +1，且 `pehot.verify()` 通过。
4. 桩与定版件一致：`.stub` 的 `VirtualSize` 与内容等于 `resource/advhdlang_stub.bin`。
5. 桩内含四组扫描特征：逐字节比较链完整（`80 /7 ib` 立即数比较序列）。
6. 桩内含补丁 API：`WriteProcessMemory` 逐字符比较链完整，且含跳板 `85 c0 74 05` 编码。
7. 宿主离线验证（存在 `tmp/AdvHD_unpacked.exe` 时）：特征唯一命中、跳转落点、跳板编码与幂等。

### 负向用例（已在临时目录验证会被拦住）

| 注入的坏产物 | 触发项 |
|---|---|
| 篡改 `.rsrc` 一个字节 | 3 |
| 篡改 `.rdata` 一个字节 | 3 |
| `.stub` 清空 / 换成空壳 | 4/5/6（`.stub` 不一致与特征缺失） |
| 入口点改到 `.stub` 之外 | 2 |
| 缺失 `zh-CN/AdvHDLang.dll` | 1 |
| `README.txt` 截断成空壳 | README 检查 |

---

## 6. 发布形态与兼容边界

ZIP 内结构与游戏目录一致，解压后全选拖入游戏根目录覆盖即可：

```text
AdvHDLang.dll
zh-CN/AdvHDLang.dll
README.txt
```

- 覆盖的两个 DLL 在 Steam 校验范围内，验证完整性即可还原官方件；非 Steam 渠道需自行备份原件。
- 只适用于 Steam AppID 326480（AdvHD 1.72c）的上述形态；特征不匹配时静默不生效，不会误写。
- 与内容还原补丁完全独立：本补丁不改 `*.arc` / `RIO/*.ws2`、不改 `AdvHD.exe`、不写注册表、不动存档；资源树字节不变。
- 本补丁聚焦 AdvHD 1.72c 的原生引擎崩溃修复，不修改游戏剧情与资源内容。
- 已知边界：`0x47fe31..` 临时 PNA 分支与 `0x443f45` 的 `fread` 空指针未单独加固（见 §1 复核结论）；`AdvHDLang.dll` 是否被引擎 `FreeLibrary` 不影响本修法（跳板在宿主 `.text` 内，本 DLL 只在 `DllMain` 使用一次）。
