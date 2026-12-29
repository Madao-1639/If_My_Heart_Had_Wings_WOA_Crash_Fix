[简体中文](README.md) | English

# If My Heart Had Wings — Native Engine Crash Fix (WOA / tablet windowed launch)

Fixes **native engine crashes** in the Steam release of [If My Heart Had Wings](https://store.steampowered.com/app/326480/) (AppID 326480, AdvHD 1.72c) on Windows on ARM (WOA) and Windows 11 tablet posture.

> For owners of a legitimately purchased copy only. Contains no game files.

![Banner](https://shared.steamstatic.com/store_item_assets/steam/apps/326480/library_hero.jpg?t=1573643772)

---

## What it looks like

### Crash 1: cross-scene preload runs out of memory → `0xc0000417`

While preloading across scenes (e.g. near `HUT_002.ws2`), the engine looks up layer indices of the new scene in the stale PNA layer table of an older slot. When a layer index is out of range, the lookup does not write an output layer size, but the engine still takes the uninitialized stack remnant as the size and allocates that much memory. On WOA 11 this remnant is reliably an address inside `ntdll.dll` (~1.9 GB): the first allocation consumes ~1.9 GB, the next allocation fails and returns NULL, the engine passes NULL to `fread`, and Windows shows the `AdvHD.exe - Application Error` dialog (`0xc0000417`).

### Crash 2: windowed launch crashes immediately (`0x0041D162` writing `0x00000004`)

In Windows 11 tablet posture, the system maximizes the newly created window inside `CreateWindowExW` and synchronously dispatches the maximize message before `CreateWindowExW` returns. At that moment the Direct3D renderer pointer is still uninitialized; the engine reacts to the maximize message by toggling fullscreen and writes through a NULL pointer:

```text
0x000000000041D162 referenced memory at 0x0000000000000004. The memory could not be written.
```

Exit code `0xC000041D`. Fullscreen launch does not trigger this.

## Installation

Download `IMHHW_WOA_CrashFix_vX.X.X.zip` from [Releases](../../releases), then:

1. You get `AdvHDLang.dll`, a `zh-CN` folder and `README.txt`
2. Select **both** `AdvHDLang.dll` and the `zh-CN` folder, drag them into the game root, and choose **overwrite** when prompted

The game root is typically `<Steam library>\steamapps\common\If My Heart Had Wings`. Right-click the game in Steam → Manage → Browse local files. Launch the game afterwards.

## Uninstalling

Both DLLs this patch overwrites are within Steam's verification scope, so restoring them only takes:

1. Right-click the game in Steam → Properties
2. Installed Files → Verify integrity of game files

For non-Steam copies, back up the original DLLs before overwriting.

## Files modified

| File | Notes |
|---|---|
| `AdvHDLang.dll` | the game's language resource file (English / generic) |
| `zh-CN/AdvHDLang.dll` | the game's language resource file (Simplified Chinese) |

Nothing else is changed: no `AdvHD.exe`, no game archives (`*.arc`, `RIO/*.ws2`), no registry writes, no save files, no achievements. The language resource strings themselves are byte-for-byte unchanged.

## Coexistence with other patches

Fully independent of this game's **content restoration patch**; install both in **any order**. This patch only adds a load entry to `AdvHDLang.dll` and applies runtime hotfixes to the host engine in memory.

---

## How it is fixed

The host `AdvHD.exe` is not modified: the engine loads `AdvHDLang.dll` (a language resource DLL) itself, and the patch applies in-memory hotfixes from its `DllMain`.

1. **Out-of-bounds preload**: the bounds check at `0x47ff5c` and the empty-table check at `0x47ff63` are redirected to the loop continuation point `0x47ffb5`, so out-of-range layers are no longer enqueued and the uninitialized size is no longer used to allocate ~1.9 GB.
2. **Renderer NULL pointer during window creation**: a 17-byte trampoline is written into the unused zero-filled tail of `AdvHD.exe`'s `.text` page; the call at `0x419446` is redirected to check the renderer pointer `[0x587b6c]` first: when NULL it performs `ret 4` and skips this spurious toggle; once initialized it jumps to the original `ToggleFullscreen`, so normal maximize-to-fullscreen still works. The trampoline lives inside the host exe, so it does not depend on `AdvHDLang.dll` staying loaded.

Before writing, the stub **scans the host `.text` by feature bytes and verifies byte-for-byte**; each feature must hit exactly once, and the `g_pRenderer` absolute address is read from the matched instruction operand (no hard-coded RVAs). Any mismatch (e.g. another engine version) leaves that item untouched, degrading silently without double-patching.

## Engine version background

The Steam release of this game uses AdvHD **1.72c**. These defects come from out-of-bounds reads and initialization order in that engine version; the patch matches this exact code shape and is not intended for other versions or games.

## Building

Requires Python 3.10+. Recompiling the stub additionally requires MinGW-w64 (i686, `i686-w64-mingw32-gcc`).

```bash
python script/build.py      # originals + pinned stub -> dist/, then runs the gate
python script/package.py    # gate -> build ZIP -> extract and byte-compare
```

Rebuild the pinned stub:

```bash
python tool/build_stub.py   # compile source -> verify relocations == 0 -> resource/advhdlang_stub.bin
```

## Layout

```
resource/original/{,zh-CN/}AdvHDLang.dll   original files (build inputs, read-only)
resource/advhdlang_stub.bin                pinned stub (2624 B relocation-free machine code)
resource/README.txt                        end-user notes, shipped in the ZIP
tool/pehot.py                              PE surgery: append code section + set entry point
tool/src/advhdlang_woa_crash_fix.c         stub source (comments carry all constraints and signatures)
tool/build_stub.py                         compile stub and verify zero relocations
tool/hostsim.py                            offline host-image scan/patch/trampoline verification
script/{build,check,package}.py            build / gate / package
```

The gate `script/check.py` runs seven content-level checks (original sections, entry point, pinned stub, four scan signatures, `WriteProcessMemory` API, `README.txt`, offline host verification) and has been verified against negative cases. See [docs/technical-notes.md](docs/technical-notes.md) for details.
