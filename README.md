简体中文 | [English](README_en.md)

# 在这苍穹展翅 - 原生引擎崩溃修复（WOA / 平板窗口启动）

修复 Steam 版[《If My Heart Had Wings》](https://store.steampowered.com/app/326480/)（AppID 326480，AdvHD 1.72c 引擎）在 Windows on ARM（WOA）与 Windows 11 平板姿态下触发的**原生引擎崩溃**。

> 本补丁仅供已购买正版游戏的用户使用，不包含任何游戏本体文件。

![Banner](https://shared.steamstatic.com/store_item_assets/steam/apps/326480/library_hero.jpg?t=1573643772)

---

## 问题表现

### 崩溃一：跨场景预加载时内存耗尽 → `0xc0000417`

进入部分场景（如 `HUT_002.ws2` 附近的跨句预加载）时，引擎会拿旧槽位的 PNA 图层表去查新场景的图层号。图层号越界后，越界查询不会写出图层大小，引擎却继续把栈上没有初始化的残留值当成大小去申请内存。在 WOA 11 上这个残留值稳定是 `ntdll.dll` 里的地址（约 1.9 GB）：第一次申请吃掉约 1.9 GB 内存，下一次申请失败返回空指针，引擎把空指针交给 `fread`，于是弹出 `AdvHD.exe - 应用程序错误`（`0xc0000417`）。

### 崩溃二：窗口模式启动立刻崩溃（`0x0041D162` 写入 `0x00000004`）

在 Windows 11 平板姿态下，系统会在窗口创建过程中自动最大化新窗口，并在 `CreateWindowExW` 返回之前同步派发最大化消息。此时 Direct3D 渲染器指针尚未初始化；引擎响应最大化消息去切换全屏，对空指针写入，弹出：

```text
0x000000000041D162 指令引用了 0x0000000000000004 内存。该内存不能为 written。
```

退出码 `0xC000041D`。全屏启动不会触发这个问题。

## 安装

从 [Releases](../../releases) 下载 `IMHHW_WOA_CrashFix_vX.X.X.zip`，解压后：

1. 你会看到 `AdvHDLang.dll`、`zh-CN` 文件夹和 `README.txt`
2. 把 `AdvHDLang.dll` 与 `zh-CN` 文件夹**全选**，拖进游戏根目录，提示覆盖时选**覆盖**

游戏根目录一般位于 `<Steam 库>\steamapps\common\If My Heart Had Wings`。Steam 库里右键游戏 → 管理 → 浏览本地文件 可直接打开。安装完成即可启动游戏。

## 卸载与恢复

本补丁覆盖的两个 DLL 都在 Steam 的校验范围内，因此还原只需要：

1. Steam 库中右键游戏 → 属性
2. 已安装文件 → 验证游戏文件完整性

非 Steam 渠道请务必在覆盖前自行备份原件。

## 会被修改的文件

| 文件 | 说明 |
|---|---|
| `AdvHDLang.dll` | 游戏的语言资源文件（英文／通用） |
| `zh-CN/AdvHDLang.dll` | 游戏的语言资源文件（简体中文） |

除这两个文件外**不改动任何东西**：不碰 `AdvHD.exe`、不碰游戏数据归档（`*.arc`、`RIO/*.ws2` 等）、不写注册表、不动存档和成就。语言资源字符串本身逐字节不变。

## 与其他补丁共存

与本作的**内容还原补丁完全独立、互不冲突**，可同时安装，**顺序不限**。本补丁只改 `AdvHDLang.dll` 的加载入口并在内存中对宿主引擎打运行时热补丁。

---

## 修复方式

宿主 `AdvHD.exe` 不被改动：引擎自己会加载 `AdvHDLang.dll`（语言资源 DLL），补丁在它的 `DllMain` 里完成内存热修。

1. **预加载越界**：把 `0x47ff5c` 的越界判断和 `0x47ff63` 的空表判断改为直接跳到循环继续点 `0x47ffb5`，越界图层不再入队，未初始化的大小不再被拿去申请 1.9 GB 内存。
2. **窗口启动期空指针**：在 `AdvHD.exe` 的 `.text` 尾部空闲零填充区写入 17 字节跳板；把 `0x419446` 的调用改为先检查渲染器指针 `[0x587b6c]`：为空时直接 `ret 4` 跳过这次伪造的切换，已初始化时跳回原 `ToggleFullscreen`，正常最大化切全屏功能不受影响。跳板位于宿主 exe 内，不依赖 `AdvHDLang.dll` 一直留在内存里。

改写前**在宿主 `.text` 中按特征字节扫描并逐字节校验**，每组特征必须恰好命中 1 次；`g_pRenderer` 的绝对地址从命中指令的操作数里读出，**不写死 RVA**。任何一项不符（例如其他引擎版本）该项就什么都不改，安全退化，也不会二次破坏。

## 引擎版本背景

本作 Steam 版使用 AdvHD **1.72c**。上述缺陷均来自该版本引擎自身的越界读取与初始化顺序问题；补丁只针对这套形态做精确特征校验，不适用于其他版本或其他游戏。

## 构建

依赖 Python 3.10+；重新编译桩另需 MinGW-w64（i686，`i686-w64-mingw32-gcc`）。

```bash
python script/build.py      # 原件 + 定版桩 → dist/，构建后自动跑闸门
python script/package.py    # 跑闸门 → 打 ZIP → 解压回读逐字节比对
```

重新生成定版桩：

```bash
python tool/build_stub.py   # 编译源码 → 校验零重定位 → resource/advhdlang_stub.bin
```

## 工程结构

```
resource/original/{,zh-CN/}AdvHDLang.dll   原件（构建输入，只读）
resource/advhdlang_stub.bin                定版桩（2624 B 零重定位机器码）
resource/README.txt                        随包分发的用户说明
tool/pehot.py                              PE 手术：追加代码节 + 设入口点
tool/src/advhdlang_woa_crash_fix.c         桩源码（注释含全部实现约束与特征）
tool/build_stub.py                         编译桩并校验零重定位
tool/hostsim.py                            宿主脱壳件离线扫描/补丁/跳板验证
script/{build,check,package}.py            构建 / 闸门 / 打包
```

闸门 `script/check.py` 做七项内容面校验（两份 DLL 原有节、入口点、桩一致性、四组扫描特征、`WriteProcessMemory` API、`README.txt`、宿主离线验证），已用负向用例验证会被拦住。详见 [docs/technical-notes.md](docs/technical-notes.md)。
