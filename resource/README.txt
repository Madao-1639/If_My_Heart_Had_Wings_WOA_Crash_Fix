《在这苍穹展翅》Steam 版 崩溃修复（WOA / 平板姿态窗口启动）  v1.0.0

修复 Steam 版《If My Heart Had Wings》（AppID 326480，AdvHD 1.72c 引擎）在 Windows on ARM（WOA）与 Windows 11 平板姿态下触发的原生引擎崩溃：

  1. 预加载越界导致内存耗尽崩溃
     跨场景预加载时，引擎会拿上一个场景的旧 PNA 图层表去查新场景里更大的图层号，
     越界读到未初始化的图层大小并当成约 1.9GB 去申请内存；下一次申请内存失败后，
     引擎把空缓冲区交给 fread，弹出 0xc0000417 应用程序错误。
     在 Windows on ARM（WOA 11）上这个未初始化值更稳定地落在大地址，
     所以更容易触发。

  2. 窗口模式启动立刻崩溃（0x0041D162 写入 0x00000004）
     在 Windows 11 平板姿态（系统自动把新窗口最大化）下，以窗口模式启动时，
     窗口创建过程中就会派发最大化消息，此时 Direct3D 渲染器还未初始化，
     引擎对空指针写入导致 0xC000041D 崩溃。全屏启动不会触发此问题。

安装步骤
  1. 关闭游戏。
  2. 把本包里的 AdvHDLang.dll 与 zh-CN 文件夹复制进游戏根目录，覆盖同名文件。
  3. 启动游戏。上述崩溃都会被绕过；正常进入游戏后最大化切全屏等功能保持不变。

  游戏目录默认为 <Steam 库>/steamapps/common/If My Heart Had Wings/
  找不到时：Steam 库里右键游戏 → 管理 → 浏览本地文件。

卸载与恢复
  Steam 库中右键游戏 → 属性 → 已安装文件 → 验证游戏文件完整性。
  本补丁覆盖的两个 DLL 都在校验范围内，验证后会被换回官方版本。
  如果使用非 Steam 渠道，请务必在覆盖前自行备份原文件。

会被修改的文件
  AdvHDLang.dll          根目录 · 语言资源 DLL · 替换件
  zh-CN\AdvHDLang.dll    简体中文语言包 · 替换件
  README.txt             本说明

  除这两个文件外不改动任何东西：不碰 AdvHD.exe、不碰游戏数据归档
  （*.arc、RIO/*.ws2 等）、不写注册表、不动存档和成就。

与其他补丁共存
  与本作的内容还原补丁完全独立、互不冲突，可同时安装，安装顺序不限。
  本补丁只修改 AdvHDLang.dll 的执行入口并在内存中对宿主引擎打运行时热补丁，
  不修改语言资源内容。

其他说明
  - 本补丁只修复原生引擎崩溃，不修改游戏内容，也不包含任何游戏本体文件。
  - 只适用于 Steam 版 AppID 326480（AdvHD 1.72c）。若引擎形态不符，补丁会静默
    不生效，不会破坏游戏文件。
  - 个别杀毒软件可能提示修改了 DLL：它确实在游戏启动时对宿主引擎打了内存热补丁。
    不放心可不安装，代价是窗口模式或部分预加载场景仍可能崩溃。

================================================================

If My Heart Had Wings (Steam) — Crash Fix (WOA / tablet-posture windowed launch)  v1.0.0

Fixes native engine crashes in the Steam release of If My Heart Had Wings
(AppID 326480, AdvHD 1.72c) on Windows on ARM (WOA) and Windows 11 tablet posture:

  1. Out-of-bounds preload layer causes OOM -> fread(NULL) -> 0xc0000417
     During cross-scene preloading, the engine reuses a stale PNA layer table
     (e.g. 49 layers) with layer indices from the next scene (57, 68). The
     out-of-range lookup leaves an uninitialized stack value as the layer size,
     which on Windows on ARM (WOA 11) is a ~1.9 GB ntdll address. The
     first allocation consumes ~1.9 GB, the next one fails, and the engine passes
     a NULL buffer to fread, raising 0xc0000417.

  2. Windowed launch crashes immediately (0x0041D162 writing 0x00000004)
     In Windows 11 tablet posture the system maximizes the newly created window
     inside CreateWindowExW and synchronously dispatches WM_SIZE(SIZE_MAXIMIZED)
     before the Direct3D renderer pointer is initialized. The engine then writes
     through a NULL pointer and raises 0xC000041D. Fullscreen launch does not
     trigger this.

Installation
  1. Close the game.
  2. Copy AdvHDLang.dll and the zh-CN folder from this package into the game root,
     overwriting the existing files.
  3. Launch the game. The crashes above are bypassed; maximizing to fullscreen after
     entering the game continues to work normally.

  The game root is usually <Steam library>/steamapps/common/If My Heart Had Wings/
  If not found: right-click the game in Steam -> Manage -> Browse local files.

Uninstalling
  Right-click the game in Steam -> Properties -> Installed Files ->
  Verify integrity of game files. Both DLLs this patch overwrites are within the
  verification scope and will be restored to the official versions.
  For non-Steam copies, back up the original DLLs before overwriting.

Files
  AdvHDLang.dll          game root · language resource DLL · replacement
  zh-CN\AdvHDLang.dll    Simplified Chinese language pack · replacement
  README.txt             this file

  Nothing else is changed: no AdvHD.exe, no game archives (*.arc, RIO/*.ws2),
  no registry writes, no save files or achievements.

Coexistence with other patches
  Fully independent of this game's content restoration patch; both can be
  installed together in any order. This patch only adds an entry stub to
  AdvHDLang.dll and applies runtime hotfixes to the host engine in memory;
  it does not change language resources.

Notes
  - This patch only fixes native engine crashes. It does not change game content
    and contains no game files.
  - For the Steam release AppID 326480 (AdvHD 1.72c) only. If the engine shape
    does not match, the patch silently does nothing and cannot corrupt the game.
  - Some antivirus software may flag the modified DLL: it does apply in-memory
    hotfixes to the host engine at launch. If you would rather not install it,
    simply skip it — windowed launch or certain preload scenes may still crash.
