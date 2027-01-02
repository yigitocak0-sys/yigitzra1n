# yigitzra1n v7.5.6

**iOS 16.7.16 for iPhone 6s & iPhone 6s Plus, iOS 18.7.12 and iOS 26.7.5 for iPhone 7 & iPhone 7 Plus — Desktop App + CLI, Real SEP, Baseband, Sileo, and `yigitzra1n.app`.**

> **Website, Install Guide & Forum:** [yigitzra1n.com](https://yigitzra1n.com) — for step-by-step guidance, community forum, and more about the project.
>
> [English](#whats-new-in-v756) · [Türkçe](#türkçe)

<p>
  <img src="docs/devices.jpg" alt="iPhone 6s running iOS 16.7.16 and iPhone 7 Plus running iOS 18.7.12 with yigitzra1n" height="330" />
  <img src="docs/ios26.jpg" alt="iPhone 7 Plus running iOS 26.7.5 (Beta) with yigitzra1n" height="330" />
</p>

Hi, I'm Yiğit Ocak. I built yigitzra1n to install and tethered-boot newer iOS releases on devices Apple dropped after iOS 15:
- **iPhone 6s (`N71` Samsung & `N71m` TSMC · A9):** iOS **16.7.16** (`20H392`) on macOS (Apple Silicon & Intel) and Linux (`x86_64`).
- **iPhone 6s Plus (`N66` Samsung & `N66m` TSMC · A9):** iOS **16.7.16** (`20H392`) on macOS (Apple Silicon & Intel) and Linux (`x86_64`).
- **iPhone 7 Plus Intel (`D111AP` · `iPhone9,4` · A10) & iPhone 7 Intel (`D101AP` · `iPhone9,3` · A10):** iOS **18.7.12** (`22H390`, *recommended for daily use*) and iOS **26.7.5** (`23H250`, **Beta**) on macOS (Apple Silicon & Intel) and Linux (`x86_64`).
- **iPhone 7 Plus Qualcomm (`D11AP` · `iPhone9,2` · A10) & iPhone 7 Qualcomm (`D10AP` · `iPhone9,1` · A10) *(Experimental)*:** iOS **18.7.12** (`22H390`) and iOS **26.7.5** (`23H250`, **Beta**) on macOS (Apple Silicon & Intel) and Linux (`x86_64`).

> **iOS 26 Beta notice:** iOS 26.7.5 support is currently **Beta** and has not finished full end-to-end clean Linux/Qualcomm install testing yet. **I recommend iOS 18.7.12** for daily use on iPhone 7 and 7 Plus.

All system patches, hardware drivers, Procursus, Sileo, ElleKit, and `yigitzra1n.app` are built into the image during `prepare`.

## What's new in v7.5.6

- Fixed A10 Guided DFU skipping the 2-second Recovery reboot trigger and re-signed stale iOS 26 LLB bundles from the live iOS 18 `im4m` during `upgrade` so patched LLB no longer drops into Recovery.
- Fixed the desktop GUI falsely showing `"On iOS 26"` in Recovery/DFU or on iOS 18, added a bold top step + percentage progress bar for installs and transfers, and replaced multi-process `ditto` sync in the macOS launcher to stop repeated removable-volume permission prompts.

## What's new in v7.5.5

- Fixed iOS 26 overlay build crashing with `NameError: TARGET_DIR` in `stage_procursus` and removed the global `com.apple.coremotion` filter from `libygr_motion_ar_26.plist`.
- Fixed `a10_sileo_fix` failing on missing `/var/jb/etc/master.passwd` by seeding it automatically from `/etc/master.passwd` before running `pwd_mkdb`.

## What's new in v7.5.4

- Fixed iOS 26 `prepare` failing on `AGXMetalA10` extraction after `rglob` picked the `DriverKit` cache instead of the main `com.apple.dyld` shared cache.

## What's new in v7.5.3

- Fixed `Apply All` OTA updates aborting on `a10_sileo_fix` by falling back to `/cores/binpack/usr/sbin/pwd_mkdb` and skipping Sileo repair with a warning when Jailbreak is hidden.
- Added `Mode=any` to `libygr_motion_ar.plist` (`a10_motion_ar_fix 1.1.1`) so ElleKit matches `ARKit` bundles and `Compass`/`Measure` independently.

## What's new in v7.5.2

- Fixed the `"Local forum token is missing or reset"` error after updates by storing forum device tokens in `yigitzra1n-helper` and syncing them during install and `patch`.

## What's new in v7.5.1

- Fixed App Store downloads blocked when the performance profile disabled `com.apple.adid` and `com.apple.amsengagementd`; existing v7.5.0 users should update `yigitzra1n.app` and reboot once.

## What's new in v7.5.0

- **iPhone 7 / 7 Plus call microphone fixed:** Patched `libAudioDSP` to `D79` with `d79` VPV5 tunings because iOS 18.7.12 dropped A10 audio tables.
- **iPhone 7 / 7 Plus VoLTE / IMS fixed:** Kept stock SE 2 Carrier Bundles intact and mapped Qualcomm to `D79` after bundle edits broke `SecKeyVerifySignature`.
- **One-step A10 `patch` command:** Added `yigitzra1n patch` (CLI and Desktop App) to push Carrier Bundles, call audio tunings, and dylibs over USB without erasing data.
- **App compatibility & A10 stability fixed:** Removed the global `CoreMotion` filter that triggered anti-jailbreak checks, fixed the broken `balanced` profile build bug, and disabled extra background bloat daemons.
- **iPhone 6s / 6s Plus Jetsam & CPU fixed:** Patched the active `J71`/`J72` Jetsam plists that `launchd` actually loads (`jetsam_stability 1.1`) and disabled crash-looping `webinspectord` (`webinspectord_fix 1.0`).
- **DFU, installer & download fixes:** Fixed Guided DFU loops, PongoOS timeouts, stale `YGRoot18` installs, transient `.aea` cache deletion, and macOS 11 `ditto` flags.
- **`yigitzra1n.app` & OTA polish:** Fixed Sileo `pwd_mkdb` verification (`#22`), separated iOS 26 and iOS 18 OTA catalogs, added a device-specific What's New screen and plain TR/EN update notes, and fixed Light Mode contrast.
- **Existing users:** iPhone 6s / 6s Plus users can update via `yigitzra1n.app` OTA; iPhone 7 / 7 Plus users should run **`yigitzra1n patch`** (or Desktop App **Patch**) to get VoLTE and call audio without reinstalling.

## What's new in v7.0.2

- Fixed the recurring `TypeError` in the desktop GUI status poll caused by removed chat DOM elements.
- Added automatic forum device-token renewal in `yigitzra1n.app` on expired `401`/`403` responses.

## What's new in v7.0.1

- Added direct forum topic posting inside `yigitzra1n.app` (`Messages` tab: public or private topics, photo and crash log attachments, topic list, and Telegram `@ygtxzra1n`).
- Added the iOS 26.7.5 (Beta) lock screen photo to `README.md`.

## What's new in v7.0.0

- **iOS 18.7.12 optimization pack:** Fresh installs ship with `balanced` enabled; switch between `stock`, `balanced`, and `ultra` in `yigitzra1n.app`. Fixed `disabled.plist` sync, `helper timed out`, and SpringBoard respring.
- **Redesigned `yigitzra1n.app`.**
- **iOS 26.7.5 (`23H250`, Beta) and direct upgrade:** Added isolated `*_ios26` targets (I still recommend iOS 18.7.12 for daily use) and `yigitzra1n upgrade` to move from iOS 18 without erasing `Data`.
- **Faster Linux `prepare`:** Cut the Linux iOS 26 build from `58m 45s` to `26m 18s` and added download percentages. Kept all v6.2.x fixes plus `.aea`/SFTP retries, macOS 11 CLT fix, and `boot --force`.
- **v6.2.3 users:** Run `Update` or `install-app`. No reinstall needed.

## Major updates

See [UPDATES.md](UPDATES.md) for the short list of major updates from **v1.0 (iPhone 6s TSMC only)** to **v7.5.6**. Detailed `v6.2.3`–`v6.0.6` notes are in [Previous releases](#previous-releases).

## What's new in v6.0

- **iPhone 6s Plus support (iOS 16.7.16):** Full support for both TSMC (`N66mAP`) and Samsung (`N66AP`) models on macOS and Linux.
- **Qualcomm iPhone 7 & 7 Plus *(Experimental)*:** Added iOS 18.7.12 support for `iPhone9,1` / `iPhone9,2` (untested on physical hardware).
- **Desktop App redesign & USB fix:** Cleaner UI, faster background USB/DFU detection that doesn't conflict with `irecovery`, and fixed Manual DFU timing.
- **SSH & Security:** Fresh installs keep `sshd` on USB localhost by default; added Wi-Fi SSH toggle and root password settings inside `yigitzra1n.app`.
- **Stability fixes:** Auto-recovery for stale A10 LLB bundles, PosterBoard dylib check on `patch`, and macOS `fetch_deps` mount fix.

## Supported devices

| Device | Model / Board | Target ID | Target iOS | Host OS | SEP & Baseband | Touch ID | Status |
|---|---|---|---|---|---|---|---|
| **iPhone 6s** (4.7", A9 · Samsung & TSMC) | `iPhone8,1` · `N71` / `N71m` | `n71_ios16` | iOS 16.7.16 (`20H392`) | macOS 11+ & Linux `x86_64` | Yes | No | Tested |
| **iPhone 6s Plus** (5.5", A9 · Samsung & TSMC) | `iPhone8,2` · `N66` / `N66m` | `n66_ios16` | iOS 16.7.16 (`20H392`) | macOS 11+ & Linux `x86_64` | Yes | No | Supported |
| **iPhone 7 Plus** (5.5", A10 Intel) | `iPhone9,4` · `D111AP` | `d111_ios18` | iOS 18.7.12 (`22H390`) | macOS 11+ & Linux `x86_64` | Yes | Yes | Tested |
| **iPhone 7** (4.7", A10 Intel) | `iPhone9,3` · `D101AP` | `d101_ios18` | iOS 18.7.12 (`22H390`) | macOS 11+ & Linux `x86_64` | Yes | Yes | Tested |
| **iPhone 7 Plus** (5.5", A10 Qualcomm) | `iPhone9,2` · `D11AP` | `d11_ios18` | iOS 18.7.12 (`22H390`) | macOS 11+ & Linux `x86_64` | Yes | Yes | Experimental |
| **iPhone 7** (4.7", A10 Qualcomm) | `iPhone9,1` · `D10AP` | `d10_ios18` | iOS 18.7.12 (`22H390`) | macOS 11+ & Linux `x86_64` | Yes | Yes | Experimental |
| **iPhone 7 Plus** (5.5", A10 Intel) | `iPhone9,4` · `D111AP` | `d111_ios26` | iOS 26.7.5 (`23H250`) | macOS 11+ & Linux `x86_64` | Yes | Yes | Beta |
| **iPhone 7** (4.7", A10 Intel) | `iPhone9,3` · `D101AP` | `d101_ios26` | iOS 26.7.5 (`23H250`) | macOS 11+ & Linux `x86_64` | Yes | Yes | Beta (Experimental) |
| **iPhone 7 Plus** (5.5", A10 Qualcomm) | `iPhone9,2` · `D11AP` | `d11_ios26` | iOS 26.7.5 (`23H250`) | macOS 11+ & Linux `x86_64` | Yes | Yes | Beta (Experimental) |
| **iPhone 7** (4.7", A10 Qualcomm) | `iPhone9,1` · `D10AP` | `d10_ios26` | iOS 26.7.5 (`23H250`) | macOS 11+ & Linux `x86_64` | Yes | Yes | Beta (Experimental) |

> Qualcomm iPhone 7 / 7 Plus targets (`iPhone9,1` / `iPhone9,2`, BDID `0x08` / `0x0a`) are **Experimental** — image, kernel, and overlay builds are verified, but live hardware testing on a physical Qualcomm device is still pending.

## What works

- **Real Secure Enclave:** Passcode, Keychain, iCloud, App Store, and official Apple activation (plus Touch ID on iPhone 7 / 7 Plus).
- **Cellular & connectivity:** Voice calls, VoLTE, SMS, 4G/LTE mobile data, Personal Hotspot, Wi-Fi, Bluetooth, and Location Services.
- **Audio, sensors & power:** Speakers, microphones, Siri/Dictation, Taptic Engine, camera & flash, battery percentage/charging, clean shutdown, and thermal management.
- **On-device `yigitzra1n.app`:** Dynamic Island & Dynamic Split status bar, Always On Display (iOS 16), SSH & Security controls (Wi-Fi SSH toggle & root password), live battery/device stats, OTA updates, and built-in chat with me.

## What doesn't work

- No untethered boot. Whenever the phone powers off completely, you must tethered-boot it from a computer via DFU.
- Touch ID does not work on iPhone 6s / 6s Plus (`n71_ios16` / `n66_ios16`).
- Qualcomm iPhone 7 / 7 Plus (`d10_*` / `d11_*`) support is experimental and untested on physical hardware.
- iOS 26.7.5 (`*_ios26`) is **Beta** (unstable; some features might not work). Clean Linux-built iOS 26 install and in-place 18 → 26 upgrade are still awaiting full end-to-end hardware verification; use **iOS 18.7.12** for daily use.
- iPhone SE (1st gen) is not supported.

## Before you start

- **macOS:** macOS 11+ (Apple Silicon or Intel) with Xcode Command Line Tools (`xcode-select --install`). For iPhone 7 / 7 Plus, also install `brew install blacktop/tap/ipsw`.
- **Linux (`x86_64`):** Ubuntu 24.04+ / 26.04 (or Debian/Arch/Fedora with `glibc >= 2.38`). Supports all targets; `doctor` and `install` offer to configure `usbmuxd` and `udev` rules automatically if missing.
- **Cable:** Use a **USB-A to Lightning** cable. Direct USB-C to Lightning cables often stall in A9/A10 DFU.
- **Base iOS:** Your device must be on clean stock **iOS 15.8.8** (`19H422`) before running `install`.
- **Storage & Backup:** At least 30 GB of free disk space on your computer. Installing erases user data — back up first.

## How to install

### 1. Download and check dependencies

Download **`yigitzra1n-v7.5.6.zip`** from [GitHub Releases](https://github.com/yigitocak0-sys/yigitzra1n/releases), or clone the repo:

**macOS:**
```bash
git clone https://github.com/yigitocak0-sys/yigitzra1n.git
cd yigitzra1n
xattr -dr com.apple.quarantine .
./yigitzra1n.sh doctor
```
For the desktop app, open **`yigitzra1n.app`**. On first launch it syncs itself to `~/Library/Application Support/yigitzra1n` and creates a shortcut in `/Applications`.

**Linux (`x86_64`):**
Run **`./yigitzra1n-gui`** for the desktop app, or use the CLI:
```bash
git clone https://github.com/yigitocak0-sys/yigitzra1n.git
cd yigitzra1n
./yigitzra1n.sh doctor
```

> On first run, `./yigitzra1n.sh` installs a global `yigitzra1n` command so you can run `yigitzra1n boot` from anywhere. Pass `--target n71_ios16`, `--target n66_ios16`, `--target d111_ios18`, `--target d101_ios18`, `--target d11_ios18`, or `--target d10_ios18` to override automatic USB detection.

### 2. Prepare the image

Click **Prepare** in the desktop app, or run:

```bash
./yigitzra1n.sh prepare
```

- **iPhone 6s / 6s Plus:** Downloads the required stock Apple IPSWs and builds the patched iOS 16.7.16 RootFS, kernel, DeviceTree, and RamDisk.
- **iPhone 7 Plus / iPhone 7 (Intel & Qualcomm):** Fetches the required Apple firmware files, builds the A10 iOS 18.7.12 kernelcache, SEP, DeviceTree, LLB, dylibs, `yigitzra1n.app`, Procursus/Sileo/ElleKit overlay, and installer ramdisks.

### 3. Install to your iPhone

Make sure your phone is on clean stock **iOS 15.8.8**, connect it via USB-A, and click **Install** or run:

```bash
./yigitzra1n.sh install
```

- **iPhone 6s / 6s Plus (`POWER + HOME`):** Follow the 3 Guided DFU prompts to capture your A9 boot block and install iOS 16.7.16.
- **iPhone 7 Plus / iPhone 7 (`POWER + VOLUME DOWN`):** Follows 2 Guided DFU steps:
  1. **Step 1/2 (Preboot Bootstrap):** Captures the device's 15.8.8 `apticket.der`, signs the A10 boot bundle, and stages Preboot.
  2. **Step 2/2 (Install & APFS Split):** Streams iOS 18.7.12 + overlay over USB, links baseband/FactoryData, runs the APFS Data+User split, and reboots. (If interrupted after Step 1, re-running `install` resumes directly at Step 2.)

> If DFU stalls on the Apple logo or stage handoff for more than 5 seconds, unplug the Lightning cable for 1 second and plug it back in.

### 4. Booting after a shutdown

Whenever the phone powers off completely, enter DFU mode and click **Boot** in the desktop app, or run:

```bash
./yigitzra1n.sh boot
```

- Clean `yigitzra1n` boot logo is the default.
- Verbose boot console: `./yigitzra1n.sh boot --verbose`
- Sealed SSV snapshot (iPhone 6s): `./yigitzra1n.sh boot --sealed-ssv`

## Other commands

- `./yigitzra1n.sh upgrade --target d111_ios26` — Upgrade an existing yigitzra1n A10 iOS 18.7.12 install to iOS 26.7.5 (Beta) while keeping `Data` and `User` volumes.
- `./yigitzra1n.sh patch` — Apply or update iPhone 6s system patches over USB (`--force`, `--rebuild`, `--restore`).
- `./yigitzra1n.sh install-app` — Install or update `yigitzra1n.app` over USB SSH.
- `./yigitzra1n.sh export-block` / `import-block <file.bin>` — Back up or restore your iPhone 6s A9 boot block.
- `./yigitzra1n.sh sideload <app.ipa>` — Sideload `.ipa` files over USB (`--list`, `--uninstall <id>`).
- `./yigitzra1n.sh panic-check` / `panic-send` — Pull panic logs or send them to me.
- `./yigitzra1n.sh ssh-ramdisk` — Boot the maintenance SSH RamDisk (iPhone 6s).
- `./yigitzra1n.sh uninstall` — Reset the APFS container so stock iOS 15.8.8 restores without Error 9.
- `./yigitzra1n.sh message "your message" [--name handle]` — Send a message or bug report (`messages` shows replies).
- `./yigitzra1n.sh clean [--target n71_ios16|n66_ios16|d111_ios18|d101_ios18|d11_ios18|d10_ios18]` — Clean local `build/` artifacts (keeps downloaded IPSWs and saved boot blocks/bundles).

## Note & Contact

Use this at your own risk and always back up your data first. Reach me via the in-app **Messages** tab or:

- **Instagram:** `@ygtxzra1n`
- **X (Twitter):** `@springboard_app`

## Previous releases

For the short list of major updates since v1.0, see [UPDATES.md](UPDATES.md).

### v6.2.3

- Fixed the desktop GUI showing `Install` as `Done` immediately after `prepare`, caused by `gui_bridge.py` checking `llb.img4` existence instead of a `.install_done` marker written after installation.
- Added a monochrome animated cable unplug/replug SVG prompt in the desktop GUI hero and DFU tab for USB/PongoOS re-enumeration stalls, replacing buried console-only text hints.

### v6.2.2

- Fixed A9 `prepare` `Kernel patch mismatch at 0x5a2948` errors on Python 3.8 and older `pyimg4 <= 0.8.8` environments, caused by decompressing the `0x180`-byte `complzss` header along with the LZSS stream.
- Fixed Linux udev version mismatch warnings and `v4`/`v5` rule ping-pong, caused by `00_check_env.sh` and `doctor.py` checking `yigitzra1n-udev-v4` while A10 `doctor` required `yigitzra1n-udev-v5`.

### v6.2.1

- Fixed Qualcomm iPhone 7 / 7 Plus (`d10_ios18` / `d11_ios18`) Stage 2 kernel panic (`Level 3 Translation Fault` on `extra 1`), caused by omitting `extra 1` from the `scratch` MMU mapping stub in `relink_qc_baseband_a10.py`.
- Fixed stale Qualcomm `kernelcachd` / `preboot.tar` reuse after kernelcache updates, caused by skipping `kc_sha256` verification in `_verify_boot_bundle` and automatic `.qc_relink_v3` rebuild checks during `install`/`boot`.

### v6.2.0

- Fixed Linux A10 (`iPhone 7 / 7 Plus`) USB DFU and checkm8 timeouts by switching Linux to the official `turdusra1n` (`liteusb-linux`) backend with automatic `openra1n`/`palera1n` fallback, caused by standard `libusb` timing failures on Intel xHCI hosts.
- Fixed Linux DFU interference during A10 boot by pausing conflicting services (`fwupd`, `ModemManager`, `usbmuxd`) and disabling USB autosuspend while running as root, caused by background host daemons claiming USB interfaces mid-exploit.
- Fixed invalid A10 TSS `im4m` ticket generation from DFU mode, caused by reading one-time SecureROM DFU nonces instead of limiting live `NONC` reads to Recovery mode.
- Fixed wasted LLB uploads after failed legacy `openra1n` runs on A10, caused by proceeding to `irecovery -f` without checking `openra1n` exit status and leak errors.
- Fixed unnecessary downloads during A10 `boot` and DNS failures on IPv6-broken networks, caused by running full `prepare` tool downloads on boot without IPv4 (`curl -4`) fallback or sibling cache reuse.

### v6.1.5

- Fixed Linux `libusb-1.0` detection on Fedora, RHEL, and immutable Silverblue/Kinoite hosts, caused by missing `/usr/lib64`, `pkg-config`, and `/sbin/ldconfig` checks in `00_check_env.sh`.
- Fixed `./yigitzra1n.sh patch` failing with an unsupported A9 target error on iPhone 7 / 7 Plus (`A10`), caused by missing A10 command dispatch in `yigitzra1n.sh`.
- Fixed A10 `Remove Jailbreak` / `Restore Jailbreak` breaking `yigitzra1n-helper` and leaving Sileo unlinked, caused by signaling `ios16_sshd_launcher` (the A10 GMR daemon) when its PID file was absent.
- Fixed A9 Preboot UUID detection picking a stale `active` directory without `sep-firmware.img4`, caused by accepting `/active` before checking firmware presence.
- Fixed missing `ygr_overlay_*.tar` errors during A10 `prepare`, caused by non-atomic archive writes in `a10_host.tar_create`.

### v6.1.4

- Fixed iPhone 7 / 7 Plus (`A10`) boot and Stage 2 install failure (`post_stage1_not_pwnd`), caused by requiring a `PWND` tag that `openra1n` does not emit in `irecovery` output.

### v6.1.3

- Fixed iPhone 6s Plus (`n66_ios16`) silent cellular call audio, greyed-out speaker button, and Siri/Dictation mic (`siri_mic_fix 1.1`), caused by missing enum-108 routing, mic, EANC, and device tables in `VirtualAudio.plugin`.
- Fixed `MobileGestalt.plist not accessible (errno=2)` in `yigitzra1n.app`, caused by a hardcoded SystemGroup path that missed UUID container directories.
- Fixed A10 Linux `BNCH != NONC` Recovery loop in `a10_boot.py`, caused by uploading LLB without a pwned DFU check and re-signing one-time random nonces.
- Fixed `panic-check` SSH listing failure on iOS 18, Arch/CachyOS `pacman zlib-ng-compat` conflict, `patch_pmu.py` 6s Plus board detection, macOS 12 `VirtualAudio`/`backboardd` entitlement extraction, and 0-byte `SpringBoard` guard in `install_yigitzra1n_app.py`.

### v6.1.2

- Fixed `a10_motion_ar_fix` OTA failure (`Disallowed OTA file path`), caused by missing `/private/var/jb/usr/lib/TweakInject/` entries in the helper allowlist.
- Fixed A10 `prepare` crash in `build_overlay_a10.py` and missing `shutil` import in `a10_boot.py`, caused by an undefined `TARGET_DIR` name and omitted module import.

### v6.1.1

- Fixed Compass and Measure on iPhone 7 / 7 Plus (iOS 18), caused by untranslated CoreMotion HID packets and missing Intel `D101AP`/`D111AP` AppleCV3D hardware entries (`a10_motion_ar_fix 1.0.0`).
- Fixed macOS 12 Monterey `verify_macho_sig.py` failure on `Camera.orig`, caused by binary-prefixed entitlement dumps from `codesign -d --xml`.
- Fixed stale Qualcomm A10 (`d10_ios18` / `d11_ios18`) kernelcache reuse during `prepare`, caused by missing rebuild checks when relinker scripts updated.
- Fixed premature A10 `rc=44` LLB quarantine on first Recovery hit, caused by quarantining before retrying `auto-boot=true`.
- Updated iPhone 7 (`D101`) camera OTA plist parity (`a10_d101_camera_fix 1.0.2`) and surfaced helper OTA warnings in `yigitzra1n.app`.

### v6.1.0

- Fixed `yigitzra1n-helper` timeouts on iOS 18, caused by synchronous `cfprefsd` XPC waits and throttled background GMR env (`a10_gmr_launcher 1.1.5` / `sshd_launcher 7.7`).
- Fixed Qualcomm A10 (`d10_ios18` / `d11_ios18`) Stage 2 boot failure, caused by space-padded `<true />` XML tags in `__PRELINK_INFO`.
- Fixed A10 `rc=44` stale LLB boot loop, caused by re-signing with a hardcoded generator instead of the device nonce.
- Fixed macOS 12 Monterey `verify_macho_sig.py` build failure, caused by missing DER entitlement generation during ad-hoc signing.
- Improved MobileGestalt backup diagnostics, A10 USB no-response detection, and `usb_ssh.py` support for 6s Plus and Qualcomm 7/7 Plus.

### v6.0.6

- Fixed A10 (`iPhone 7` / `7 Plus`) Stage 1 install boot (`a10_boot.py`) where detecting PongoOS USB was conflated with KPF/ramdisk preload (`pongo_present` vs `pongo_preloaded_stage1`), which could run `bootx` into stock iOS 15.8.8 instead of the Stage 1 ramdisk.
- Stage 1 now boots clean PongoOS (`palera1n -l -p`) and always uploads `checkra1n-kpf-pongo`, `palera1n_flags`, and the Stage 1 ramdisk deterministically before `bootx`.

### Earlier in v6.0.5

- Fixed `yigitzra1n.app` stalling on `Loading device info...` and `Updates` timing out by promoting `GMR` (`ios16_sshd_launcher`) and `yigitzra1n-helper` out of iOS background priority (`ProcessType = Interactive`, `LowPriorityIO = false`).
- Existing devices are patched automatically on update (`cmd_self_update` + `a10_gmr_launcher` `1.1.4` / `sshd_launcher` `7.6`), and future RootFS builds include the interactive LaunchDaemon keys by default.

### Earlier in v6.0.4

- Fixed `CommCenter` signing identity on iPhone 6s / 6s Plus back to stock `com.apple.coretelephony` with strict XML/DER entitlement verification.
- Made Carrier Bundle staging and patching safe and deterministic (removed the `iPad` fallback and blind `N66`/`N71` override deletion, added OTA rollback).
- Bumped `bbvoice_fix` to `1.1` with SHA-256 verification and accurate status reporting.

### Earlier in v6.0.3

- Fixed parallel `codesign` race condition on `Sileo.app` during macOS A10 `prepare` (`stage_procursus_debs.py`).
- Blocked A10 (`iPhone 7` / `7 Plus`) devices from entering the A9 `uninstall` / `ssh-ramdisk` path and added clearer DFU guidance.
- Added active Preboot `AppleSN2400Charger` kernel check for iPhone 6s charging updates and skipped HFS tool checks for `install-app` / `patch` on Linux.

### Earlier in v6.0.2

- Fixed 6s / 6s Plus `prepare` picking up iPhone 7 / 7 Plus (`_P3_`) 15.8.8 IPSWs when both are in the same folder.
- Added automatic stale LLB (`rc=44`) recovery during A10 `install` Stage 1/2.

### Earlier in v6.0.1

- Fixed a `NameError` in `scripts/self_update.py` that broke automatic updates on `v6.0.0`.

### Earlier in v5.4.14

- **Fixed iPhone 6s Lock Screen 3D / Collections wallpaper solid-black bug (`posterboard_alpha_fix` v1.0 & `libn71m_posterfix.dylib`):** Added `libn71m_posterfix.dylib` (weak-injected into `/Applications/PosterBoard.app/PosterBoard`) to preserve transparency (`setOpaque:NO`) on floating-layer snapshots, cleared stale cached floating `.atx` files, and shipped the fix in new RootFS builds, `yigitzra1n patch`, and on-device OTA updates.
- **Auto-synced `libyigitzra1n_sb.dylib` with `yigitzra1n.app` updates (iPhone 6s & iPhone 7 / 7 Plus):** Bundled `libyigitzra1n_sb.dylib` inside `yigitzra1n-app.zip` so `yigitzra1n-helper` updates `/usr/lib/libyigitzra1n_sb.dylib` automatically during app self-updates and `Apply & Respring`.
- **Eliminated double SpringBoard restarts after respring & first-boot reapply (`yigitzra1n-helper`):** Switched to single-pass `cfprefsd` + `SpringBoard` restart and added a `MobileGestalt` readiness guard in `cmd_boot_reapply`.

### Earlier in v5.4.13

- **Fixed Home + Power screenshots with `X Gestures` enabled (`sb_tweak` & `a10_sb_tweak` v5.4.13):** Remapped `SBClickGestureRecognizer` screenshot capture back to Home + Power (`[104, 101]`) when `X Gestures` is active while preserving SOS and long-press lock button behavior.
- **Added `yigitzra1n.com` Forum, My Data & Install Guide integration (Desktop GUI & iOS `yigitzra1n.app`):** Added the **Forum** tab, in-app account creation and signed `/v1/claim_link` portal login, **Guide ↗** shortcut, and `yigitzra1n.com ↗` link.
- **Masked Support ID by default (Desktop GUI & iOS `yigitzra1n.app`):** Hidden (`••••••••`) by default with an eye reveal toggle while `Copy` always copies the full ID.

### Earlier in v5.4.12

- **Fixed iPhone 6s wall adapter / USB-C PD / powerbank not charging (#23, `usb_charger_dt_fix` v1.0.0 & `pmu_kernel_dt` v2.6.0):** Legacy v2.0 DeviceTree overrides in `04_build_dtree.py` were still setting `no-pmu = 1` on `usb-complex` and `disable-charger-detect = 1` (while stripping `function-usb_500_100` and `function-dock_parent`) on `usb-device`. Once native `AppleSN2400Charger` replaced userspace I2C charging in v5.4.0, `AppleSynopsysOTGDevice` skipped USB charger detection completely whenever no USB Host was enumerating (leaving wall adapters at `0 mA` / `ExternalConnected = false` despite `5.15 V` on VBUS). Restored stock USB/charger DeviceTree wiring for both `N71mAP` (TSMC) and `N71AP` (Samsung), verified live on iPhone 6s with a wall adapter, and shipped the fix both for new builds / `yigitzra1n patch` and as a one-tap on-device OTA patch (`usb_charger_dt_fix`) in `yigitzra1n.app` (requires 1 DFU -> Boot cycle after applying).

### Earlier in v5.4.11

- **Fixed Easy DFU / Guided DFU auto-reboot on iPhone 7 / 7 Plus and exact 2s timing (`yigitzra1n.sh`, `gui_bridge.py`, `app.js`):** Removed the `is_a10` skip that prevented `irecovery -c reboot` from being sent in Recovery mode on A10 devices, moved the reboot trigger after `sleep_until(t_step1 + sec)` so it fires at the exact 2nd second (`t = 2.0 s`) instead of the 1st second (`t = 1.0 s`), and added the same 2s auto-reboot (`/api/dfu_reboot`) to the Desktop GUI's Manual DFU timer when a device is connected in Recovery mode.
- **Fixed iPhone 6s Camera.app iPad-style landscape UI rotation (#28, `camera_orientation_fix` v1.0.0):** Updated `libn71m_avgestalt.dylib` to return `NO` for `CAMCaptureCapabilities.isSplitScreenSupported` and lock `CAMViewfinderViewController` interface orientations to Portrait inside `com.apple.camera`, keeping the shutter bar fixed in landscape while preserving icon and EXIF rotation. Delivered both in new RootFS builds and as an on-device OTA patch.
- **Fixed iPhone 6s Always-On Display clock jump (`sb_tweak` v5.4.11):** Neutralized the un-animated `0.97x` OLED burn-in scale transform on `SBFLockScreenDateView` when `aod_lcd_fix` is active so the Lock Screen clock no longer teleports `+10 pt` down when entering/exiting AOD on LCD.
- **Fixed iPhone 7 (`D101AP`) `a10_d101_camera_fix` OTA detection (`v1.0.1`):** Extended `a10_d101_camera_needs_fix()` in `yigitzra1n-helper` to check both `Back Camera` and `Front Camera` across `D101`, `J171`, and `J172` `AVCaptureSession.plist` files so existing iPhone 7 installs do not falsely skip the OTA patch.

### Earlier in v5.4.10

- **Fixed iPhone 7 (`D101AP`, `iPhone9,3`) `cameracaptured` crash (`a10_d101_camera_fix` v1.0.0):** Single-camera iPhone 7 previously inherited `stillImageNoiseReductionAndFusionScheme = 1`, which made iOS 18 `CMCapture` instantiate legacy `BWSISNode` without `StillImageStabilization` keys and abort (`-[BWGraph addNode:error:]`). Set `stillImageNoiseReductionAndFusionScheme = 2` (matching single-camera A10 iPad 7 `J171` GNR) for both Back and Front cameras in `a10_overlay_plists.py` and shipped an on-device OTA fix (`fix_a10_d101_camera`) in `yigitzra1n-helper`.
- **iPhone 6s `yigitzra1n.app` instant startup & self-update auto-relaunch:** Eliminated cold startup stalls and Jetsam pressure on 6s (`0.18–0.32 s` helper status instead of `36 s` CoreTelephony XPC hang) by replacing full binary scans with 64 KB header reads, reading cached SIM state before `CTSIMSupportGetSIMStatus` (with a 1.5 s GCD timeout), serializing `HelperBridge`, and loading cached `DeviceStatus` immediately on launch. App self-updates now cleanly relaunch `yigitzra1n.app` via detached `uiopen`.
- **Fixed iPhone 6s `X Gestures` Lock Screen date/time collision & status bar icon scaling (`sb_tweak` v5.4.10):** Added `CSProminentLayoutController` 667pt layout spacing overrides so the Lock Screen date no longer collides with the clock when `X Gestures` is enabled, and switched `_UIStatusBarVisualProvider_DynamicSplit` on 6s to Apple's native `@2x` split icon sizes (`normalIconSize = 5`, `expandedIconSize = 11`) while clamping `updateDisplayItem:toDynamicallyHidden:scale:` to `1.0` so status bar icons never shrink randomly.
- **In-app dismissible notice banner (iOS & Desktop GUI):** Removed all OS/local push notifications and notification permission prompts; replaced them with a clean, dismissible (`×`) top notice bar in both `yigitzra1n.app` and the Desktop App.

### Earlier in v5.4.9

- **Fixed in-app status bar right-shift on iPhone 7 / 7 Plus (iOS 18.7.12) with Compact Dynamic Island:** When entering any app, SpringBoard's `SBMainSwitcherWindow` passed an asymmetric `avoidanceFrame` with an extra `26 pt` trailing reservation (`162.15 pt, w=119.6 pt` in `414 pt` space), pushing the signal/Wi-Fi/battery icons `+15 pt` toward the right edge while leaving the Home Screen centered. `libyigitzra1n_sb.dylib` now normalizes this asymmetric switcher `avoidanceFrame` cleanly inside SpringBoard (`avoidanceFrame` & `setAvoidanceFrame:`), preserving expanded Live Activities and injecting zero code into third-party apps.

### Earlier in v5.4.8

- **Unique per-device `client_id` on A10 (iPhone 7 / 7 Plus):** Fixed a privacy collision where A10 devices could share a model-derived `client_id` in Messages. `yigitzra1n-helper` now replaces quarantined shared IDs with a unique cryptographic random ID, and new A10 overlays stage the host's unique ID.
- **iPhone X Gestures (iPhone 6s iOS 16 & iPhone 7 / 7 Plus iOS 18):** Added an `iPhone X Gestures` toggle in `yigitzra1n.app` for native swipe-up navigation, App Switcher, bottom Home Bar, and top-right Control Center while keeping physical Home button & Touch ID working and preserving stock Home Screen proportions.
- **Dynamic Island, Lock Screen & Control Center fixes (#25):** Fixed iPhone 7 Plus Control Center Dynamic Split alignment and bottom grid overflow (`65/12`, `sideMargin=55`, compact header), refined Compact Dynamic Island proportions & HIG concentric icon padding (`6s: 84×32`, `7 Plus: 78×29`), added Lock Screen padlock package fallback (`lock@2x-812h.ca`) on 6s & 7 Plus, fixed 6s charging percentage clipping, and stabilized 6s status bar icon scaling.
- **Messaging upgrades (Desktop GUI & iOS app):** Added native macOS/Linux OS notifications, in-app reply banners, and unread badges on Desktop GUI; local notifications, tab badges, and top reply banners in `yigitzra1n.app` (single non-repeating permission prompt); plus one-click `yigitzra1n` diagnostic/console log and photo attachments in both apps.
- **Incomplete DSC guard:** Added a clear rebuild error in `build_health_support.py` instead of crashing with `struct.error` on truncated iPhone 8 caches.

### Earlier in v5.4.7

- **Fixed A10 `thermalmonitord` overheating / no-throttling bug (`a10_thermal_fix` v1.1.0):** `patch_thermalmonitord` in `a10_overlay_bins.py` previously pointed at `0x10009d0c8` (the `superclass` slot inside `__DATA,__objc_data`) instead of the `__DATA_CONST,__got` class slot (`0x100080068`), causing `thermalmonitord` to instantiate abstract `CommonProduct` (whose `updateAllThermalLoad:` is a no-op) rather than `tm1999e121298b648399d013196e64b976`, so CPU/GPU/backlight thermal mitigation never triggered. Fixed both in the A10 overlay builder and via in-place OTA (`patch_a10_thermalmonitord` in `yigitzra1n-helper`).
- **Fixed TrollStore Lite error 175 (`/usr/bin/ldid`):** Linked `/usr/bin/ldid` to `/cores/binpack/usr/bin/ldid` (or `/var/jb/usr/bin/ldid` when installed) in both A10 overlay builds and `yigitzra1n-helper` OTA actions (`a10_sileo_fix` v1.0.1, `fix_jb_apps`, `fix_newterm_login`).
- **Linux dependency fixes (Arch/CachyOS, Debian & Fedora):** Stopped `pacman -S` from failing when `libirecovery` is AUR-only (`pacman -Si` check + automatic `yay`/`paru` fallback and `openssl-3` / Fedora `openssl3-libs` checks for `libcrypto.so.3`), and skipped `mkfs.hfsplus`/`fsck.hfsplus` preflight checks during `boot`/`doctor`.
- **Automatic recovery for incomplete/corrupted IPSW downloads (`01_fetch_assets.sh`):** Verifies downloaded `.part` archives before moving them into place and automatically resumes or cleanly re-downloads truncated/corrupted `.ipsw` files instead of failing permanently with `File is not a zip file`.
- **A10 installer, LLB message, bootlogo, helper & GUI polish:** Added `reboot3(0)` + `syscall(SYS_reboot, 0)` fallback in A10 Stage 1 `OP_REBOOT`, fixed stale LLB error messages printing `--target d101ap` instead of `d101_ios18`, updated `ygr_a10_bootlogo.c` with clean bilinear scaling and `v_rowBytes` stride guard, replaced the static `client_id` fallback in `yigitzra1n-helper` with `arc4random_buf`, and stopped the desktop GUI device pill from freezing on stale `Normal` status while commands run.

### Earlier in v5.4.6

- **Fixed macOS A10 `libusb_exit` deadlock after `bootx` (`a10_boot.py`):** During `Install Step 1/2` (and any A10 `bootx` handoff), when the device re-enumerated on USB right as `PongoSession.close()` called `libusb_exit()`, macOS `libusb-1.0.dylib` could deadlock against its `org.libusb.device-hotplug` thread, hanging `a10_boot.py` forever before `ygr_a10_install.py` could start. Added `_safe_libusb_exit()` (daemon thread with 0.5 s timeout) and skipped `libusb_exit()` after `bootx`.
- **Increased `patch_pmu.py` device Preboot backup timeout:** Raised `timeout=30` to `timeout=180` for the on-device `cp` + `sync` backup step (`id=10510`).

### Earlier in v5.4.5

- **Password-verified `sudo` bridge for `nosuid` RootFS (iPhone 6s & 7/7 Plus):** Added `ygr_sudo_shim` and updated the `ios16_sshd_launcher` GMR root daemon (`v7_5_sudo_bridge`) so `sudo` works inside NewTerm on `nosuid` mounts (`sudo_bridge 1.0.0` / `a10_sudo_bridge 1.0.0` / `a10_gmr_launcher 1.1.3`). Uses built-in `CommonCrypto` SHA-512 crypt (`$6$`) verification against `master.passwd`, constant-time comparisons, 60 s / 5-attempt rate limiting, 5-min `tty`+`sid`+`ppid` timestamp cache, environment sanitization, and root passthrough to `sudo.real`.
- **Interactive PTY relay & `sudo su -` compatibility:** Added `openpty` raw PTY forwarding with `SIGWINCH` window-size sync and child `setsid`/`TIOCSCTTY` so `sudo -i` runs with full job control (no `cannot set terminal process group` warnings) and clean `Ctrl-C`, and mapped `sudo su` / `sudo su -` / `sudo su -c` to root shell execution to avoid iOS's unsupported `_setaudit_addr` session failure in Procursus `su`.

### Earlier in v5.4.4

- **NewTerm / terminal `"session ended"` permanent fix (iPhone 6s & 7/7 Plus):** Added `ygr_login_shim` (`setsid`, `TIOCSCTTY`, `tcsetpgrp`, and safe `LANG=C`/`LC_ALL=C` to avoid the unpatched `libreadline8 8.2.0-1` `readline82-001` `SIGSEGV` when `setlocale()` returns `NULL` for locales like `tr_TR.UTF-8` or `C.UTF-8`), delivered in both RootFS builds and OTA (`newterm_login_fix` / `a10_newterm_fix`).
- **App helper signing & root ownership safety:** Updated `fix_jb_apps_and_tweaks()` in `yigitzra1n-helper` to also ad-hoc/DER-sign helper executables at the root of `.app` bundles (such as `NewTermLoginHelper`), and added `chown 0:0` safety checks for system root directories in `06_build_rootfs.sh` and `fix_newterm_login`.
- **Fixed `a10_pipeline.py` `NameError`:** Fixed the `dst_out` typo introduced in `v5.4.3` inside `compile_a10_components()` (`id=10424`).

### Earlier in v5.4.3

- **Linux launcher downgrade & `sudo` protection:** Launching an older extracted `yigitzra1n-gui` no longer overwrites a newer `~/.local/share/yigitzra1n` install, `sudo` launches resolve `SUDO_USER` home properly (keeping `HOME` consistent for child processes), `migrate_data_dir_if_empty` no longer deletes destination directories on `opendir` errors, and signal/process-group cleanup prevents orphan child processes.
- **A10 boot & install reliability:** Stopped `a10_boot.py` from falling through to stage-3 after quarantining a stale LLB bundle, switched `p1-fakefs-rootdev` to use the discovered APFS `dev_prefix`, added `try/finally` unmounts in `ygr_a10_install.py`, prevented `direct <-> iproxy` ping-pong retries, added timeouts/cleanup to `curl` downloads, and guarded `ensure_ipsw_cli` against undersized archives.
- **A10 `userspace-reboot` backend guard & helper hardening:** Added `is_a10_ios18_host()` / `DevicePlatform.isA10Ios18` guards in `yigitzra1n-helper` and `HelperBridge.swift`, restored `ensure_rootfs_ro()` on error/exit paths, hardened `is_allowed_ota_dst`, and cleaned up pipe file descriptors on helper timeout.
- **Updater, UI & script hardening:** Fixed `gui/ui/app.js` path-based image sends and `askpass` Escape cancel handling, added safe tarball symlink/type checks and atomic commit writes in `self_update.py`, guarded `subprocess` timeouts across `scripts/`, fixed the `set -u` empty `brew_pkgs` bug in `00_check_env.sh`, and validated `$BUILD_DIR` before `cmd_clean`.

### Earlier in v5.4.2

- **iPhone 7 / 7 Plus CarPlay:** Added missing CarPlay system bundles and LaunchDaemons (`a10_carplay_fix` v1.0.0) so CarPlay Settings and `carkitd` work properly on iOS 18.7.12.
- **iPhone 7 / 7 Plus Remove / Restore Jailbreak & Wi-Fi safety:** Re-enabled Remove/Restore Jailbreak on A10 (`a10_gmr_launcher` v1.1.2, `yigitzra1n-helper` updates), patched ElleKit `pspawn.dylib` to skip `DriverKit` (`a10_ellekit_fix` v1.0.0), and hid `Userspace Reboot` on A10 because `BCM4355` Wi-Fi requires a kernel reset (use Tethered Boot from your computer after Remove/Restore).
- **Linux `prepare` & boot hardening:** Fixed missing `IOKit/IOReturn.h` in Linux iPhoneOS 15.6 SDK (`sn2400_charger_daemon.c` build error), added `mkfs.hfsplus` checks, guarded `usbmuxd` recovery timeouts, cleared broken A10 build symlinks, hardened Apple CDN/Procursus downloads, and quarantined stale A10 LLB bundles on nonce mismatch.
- **On-device `yigitzra1n.app` OTA reliability:** Increased helper timeout for `force-all` / OTA patch installs from 60s to 180s.

### Earlier in v5.4.1

- **iPhone 6s deep sleep (S2R) & charging:** Working A9 Suspend-to-RAM deep sleep with clean wake and reliable charging across sleep/wake cycles.
- **iPhone 6s video recording & CarPlay:** Fixed Camera video recording save failure and enabled CarPlay support.
- **iPhone 7 / 7 Plus Bluetooth audio:** Fixed Bluetooth headphones and speakers in `VirtualAudio` without `audiomxd` crashes.
- **iPhone 7 / 7 Plus overheating & thermal control:** Added missing `CarPlayHalogen.driver` (resolving the ~80% `audiomxd` CPU loop) and switched to native A10 `D101AP`/`D111AP` thermal profiles — also available via OTA in `yigitzra1n.app` (`a10_audio_fix` v1.1.0, `a10_thermal_fix` v1.0.0).
- **Desktop app & boot reliability:** Bounded window sizing and full-width layout on macOS & Linux, A10 stale-LLB nonce mismatch detection, Linux SDK build fix, and `yigitzra1n.app` UI/OTA improvements.

### Earlier in v5.0

- **iPhone 7 Plus (`D111AP`) & iPhone 7 (`D101AP`) iOS 18.7.12 support (macOS & Linux `x86_64`):** Same `prepare -> install -> boot` workflow, Guided DFU, desktop app, and CLI as iPhone 6s, with real SEP + Touch ID, Intel baseband, camera, Dynamic Island, and pre-installed Sileo/Procursus/ElleKit/`yigitzra1n.app`.

## Credits

- **Yusuf Aker** ([TikTok: @yusuftech.ipsw](https://www.tiktok.com/@yusuftech.ipsw)) for real Samsung A9 testing and log/key verification.
- **gmdz666** ([GitHub: gmdz666/yigitzra1n-n66ap](https://github.com/gmdz666/yigitzra1n-n66ap)) for iPhone 6s Plus (`n66ap`) port work and contributions.
- **drift0x / plusra1n** ([GitHub: drift0x/plusra1n](https://github.com/drift0x/plusra1n)) for the PMU transplant reference.
- **A10 iOS 18 Port Research References:** [amy-and-nicole/iphone-7-7p-ios-18](https://github.com/amy-and-nicole/iphone-7-7p-ios-18), [asdfugil](https://github.com/asdfugil) (`openra1n`, `iBootpatch2`), [crystall1nedev](https://github.com/crystall1nedev) (SSV/SEP research), and [khanhduytran0](https://github.com/khanhduytran0).
- **A10 / iOS 26 Research Inspiration:** I appreciate the prior community A10/iOS 26 research that inspired this direction; yigitzra1n implements its own dynamic clean-room pipeline, patches, and userspace components.
- **checkm8:** [axi0mX](https://github.com/axi0mX)
- **blackbird:** Pangu Team & [littlelailo](https://github.com/littlelailo)
- **PongoOS & checkra1n:** checkra1n team
- **turdus_merula / SEP racer / KPF:** `sep.lol` (`kok3shidoll`, `Clarity`, `Mineek`, and contributors)
- **Tools:** `libimobiledevice` (`idevicerestore`, `libirecovery`, `libtatsu`), `img4`, `iBootpatch2`, `Kernel64Patcher`, `ipsw`
- **Bootstrap & Package Manager:** Procursus, Sileo & ElleKit

---

<a id="türkçe"></a>
# Türkçe

**iPhone 6s ve iPhone 6s Plus için iOS 16.7.16, iPhone 7 ve iPhone 7 Plus için iOS 18.7.12 ve iOS 26.7.5 — Masaüstü Uygulaması + CLI, Gerçek SEP, Baseband, Sileo ve `yigitzra1n.app`.**

> **Web sitesi, Kurulum Rehberi ve Forum:** [yigitzra1n.com](https://yigitzra1n.com) — adım adım kurulum rehberi, topluluk forumu ve proje hakkında daha fazla bilgi için.

Selamlar, ben Yiğit Ocak. Apple'ın iOS 15'ten sonra desteğini kestiği cihazlara güncel iOS sürümlerini kurup tethered şekilde açabilmek için yigitzra1n'i yazdım:
- **iPhone 6s (`N71` Samsung ve `N71m` TSMC · A9):** macOS (Apple Silicon ve Intel) ile Linux (`x86_64`) üzerinde **iOS 16.7.16** (`20H392`).
- **iPhone 6s Plus (`N66` Samsung ve `N66m` TSMC · A9):** macOS (Apple Silicon ve Intel) ile Linux (`x86_64`) üzerinde **iOS 16.7.16** (`20H392`).
- **iPhone 7 Plus Intel (`D111AP` · `iPhone9,4` · A10) ve iPhone 7 Intel (`D101AP` · `iPhone9,3` · A10):** macOS (Apple Silicon ve Intel) ile Linux (`x86_64`) üzerinde **iOS 18.7.12** (`22H390`, *günlük kullanım için tavsiyemdir*) ve **iOS 26.7.5** (`23H250`, **Beta**).
- **iPhone 7 Plus Qualcomm (`D11AP` · `iPhone9,2` · A10) ve iPhone 7 Qualcomm (`D10AP` · `iPhone9,1` · A10) *(Deneysel)*:** macOS (Apple Silicon ve Intel) ile Linux (`x86_64`) üzerinde **iOS 18.7.12** (`22H390`) ve **iOS 26.7.5** (`23H250`, **Beta**).

> **iOS 26 Beta uyarısı:** iOS 26.7.5 desteği şu an **Beta** aşamasındadır ve Linux/Qualcomm üzerinde uçtan uca temiz kurulum testi henüz tamamlanmadı. **Günlük kullanım için iPhone 7 ve 7 Plus'ta iOS 18.7.12 tavsiyemdir.**

Tüm sistem yamaları, donanım sürücüleri, Procursus, Sileo, ElleKit ve `yigitzra1n.app` `prepare` aşamasında imaja gömülür.

## v7.5.6 ile neler yeni?

- A10 Guided DFU sırasında 2. saniye Recovery `reboot` tetiklemesinin atlanmasını ve `upgrade` sırasında eski iOS 26 `llb.img4` yerine güncel iOS 18 `im4m` ile yeniden imzalama eksikliğini düzelttim.
- Masaüstü arayüzde Recovery/DFU veya iOS 18'de yanlış `"On iOS 26"` görünmesini düzelttim, üstte kalın adım + yüzde yükleme çubuğu ekledim ve macOS başlatıcısındaki çoklu `ditto` çağrılarını kaldırarak tekrarlanan çıkarılabilir disk izin uyarılarını önledim.

## v7.5.5 ile neler yeni?

- iOS 26 overlay derlemesinde `stage_procursus` içindeki `NameError: TARGET_DIR` hatasını düzelttim ve `libygr_motion_ar_26.plist` içinden genel `com.apple.coremotion` filtresini kaldırdım.
- `a10_sileo_fix` sırasında `/var/jb/etc/master.passwd` eksikliğinden kaynaklanan hatayı, dosyayı `/etc/master.passwd` üzerinden otomatik oluşturarak düzelttim.

## v7.5.4 ile neler yeni?

- iOS 26 `prepare` aşamasında `rglob` aramasının ana `com.apple.dyld` yerine `DriverKit` önbelleğini seçmesi yüzünden bozulan `AGXMetalA10` çıkarımını düzelttim.

## v7.5.3 ile neler yeni?

- Toplu OTA güncellemesinde `a10_sileo_fix` hatasının tüm yamaları durdurmasını, `/cores/binpack/usr/sbin/pwd_mkdb` yedeğini kullanıp Jailbreak gizliyken uyarı ile atlayarak düzelttim.
- `libygr_motion_ar.plist` içine `Mode=any` (`a10_motion_ar_fix 1.1.1`) ekleyerek ElleKit'in `ARKit` paketlerini ve `Compass`/`Measure` uygulamalarını bağımsız eşlemesini sağladım.

## v7.5.2 ile neler yeni?

- Güncelleme sonrası oluşan `"Local forum token is missing or reset"` hatasını, forum cihaz token'ını `yigitzra1n-helper` içinde kalıcı tutup kurulum ve `patch` sırasında eşitleyerek düzelttim.

## v7.5.1 ile neler yeni?

- Performans profili `com.apple.adid` ve `com.apple.amsengagementd` servislerini kapattığı için duran App Store indirmelerini düzelttim; mevcut v7.5.0 kullanıcıları `yigitzra1n.app`'i güncelleyip bir kez yeniden boot etmeli.

## v7.5.0 ile neler yeni?

- **iPhone 7 / 7 Plus arama mikrofonunu düzelttim:** iOS 18.7.12'de A10 ses tabloları kalktığı için `libAudioDSP`'yi `D79` ve `d79` VPV5 dosyalarıyla yamaladım.
- **iPhone 7 / 7 Plus VoLTE / IMS sorununu düzelttim:** Bundle düzenlemeleri `SecKeyVerifySignature` doğrulamasını bozduğu için stok SE 2 Carrier Bundle'larını koruyup Qualcomm'u `D79` eşledim.
- **A10 için tek tık `patch` ekledim:** Mevcut iOS 18 kullanıcılarının veri silmeden Carrier Bundle, arama sesi ve güncel dylib'leri USB'den alması için `yigitzra1n patch` (CLI ve Masaüstü) ekledim.
- **Uygulama uyumluluğunu ve A10 kararlılığını düzelttim:** Anti-JB tetikleyen genel `CoreMotion` filtresini kaldırdım, bozuk `balanced` profil yazımını onardım ve ek arka plan servislerini kapattım.
- **iPhone 6s / 6s Plus Jetsam ve CPU sorununu düzelttim:** `launchd`'nin gerçekten okuduğu `J71`/`J72` Jetsam dosyalarını yamaladım (`jetsam_stability 1.1`) ve sürekli çöken `webinspectord` servisini kapattım (`webinspectord_fix 1.0`).
- **DFU, kurulum ve indirme hatalarını düzelttim:** Guided DFU döngülerini, PongoOS zaman aşımlarını, eski `YGRoot18` çakışmasını, geçici `.aea` önbellek silinmesini ve macOS 11 `ditto` bayraklarını düzelttim.
- **`yigitzra1n.app` ve OTA akışını iyileştirdim:** Sileo `pwd_mkdb` doğrulamasını (`#22`) düzelttim, iOS 26/18 OTA paketlerini ayırdım, cihaza özel Yenilikler ekranı ile anlaşılır TR/EN yama açıklamaları ekledim ve açık tema kontrastını düzelttim.
- **Mevcut kullanıcılar:** iPhone 6s / 6s Plus kullanıcıları `yigitzra1n.app` OTA üzerinden güncelleyebilir; iPhone 7 / 7 Plus kullanıcıları veri silmeden VoLTE ve arama sesi için **`yigitzra1n patch`** (veya Masaüstü **Patch**) çalıştırmalı.

## v7.0.2 ile neler yeni?

- Kaldırılan sohbet DOM öğeleri yüzünden masaüstü arayüzü durum yenilemesinde her 10 saniyede çıkan `TypeError` hatasını düzelttim.
- `yigitzra1n.app` içinde süresi dolan `401`/`403` forum cihaz token'ı için otomatik yenileme ekledim.

## v7.0.1 ile neler yeni?

- `yigitzra1n.app` içindeki `Mesajlar` sekmesine doğrudan forum konu açma eklendi (açık veya `Private`, fotoğraf ve crash log eki, konularım listesi ve Telegram `@ygtxzra1n`).
- `README.md` başına iOS 26.7.5 (Beta) kilit ekranı fotoğrafı eklendi.

## v7.0.0 ile neler yeni?

- **iOS 18.7.12 optimizasyon paketi:** Yeni kurulumlar `balanced` açık gelir; `yigitzra1n.app` içinden `stock`, `balanced` ve `ultra` seçilebilir. `disabled.plist` eşitlemesi, `helper timed out` ve SpringBoard respring düzeltildi.
- **Yeniden tasarlanan `yigitzra1n.app`.**
- **iOS 26.7.5 (`23H250`, Beta) ve doğrudan yükseltme:** İzole `*_ios26` hedefleri (günlük kullanım için iOS 18.7.12 önerimdir) ve `Data` bölümünü silmeden iOS 18'den geçiş için `yigitzra1n upgrade` eklendi.
- **Daha hızlı Linux `prepare`:** Linux iOS 26 derleme süresi `58m 45s` yerine `26m 18s` sürüyor; indirme yüzdesi eklendi. Tüm v6.2.x düzeltmeleri, `.aea`/SFTP yeniden denemesi, macOS 11 CLT düzeltmesi ve `boot --force` eklendi.
- **v6.2.3 kullanıcıları:** Yeniden kurmadan `Update` veya `install-app` çalıştırman yeterli.

## Ana güncellemeler

**v1.0 (yalnızca iPhone 6s TSMC)** sürümünden **v7.5.6** sürümüne kadar ana güncellemeler için [UPDATES.md](UPDATES.md#türkçe) dosyasına bakabilirsin. Ayrıntılı `v6.2.3`–`v6.0.6` notları [Önceki sürümler](#önceki-sürümler) bölümündedir.

## v6.0 ile neler yeni?

- **iPhone 6s Plus desteği (iOS 16.7.16):** Hem TSMC (`N66mAP`) hem Samsung (`N66AP`) modelleri için macOS ve Linux desteği.
- **Qualcomm iPhone 7 & 7 Plus *(Deneysel)*:** `iPhone9,1` / `iPhone9,2` için iOS 18.7.12 desteği eklendi (fiziksel cihazda henüz test edilmedi).
- **Yeni masaüstü arayüzü ve USB düzeltmesi:** Daha sade arayüz, arka planda `irecovery` ile çakışmayan hızlı USB/DFU algılama ve Manual DFU zamanlama düzeltmesi.
- **SSH ve Güvenlik:** Yeni kurulumlarda `sshd` varsayılan olarak USB üzerinden çalışır; `yigitzra1n.app` içine Wi-Fi SSH ve root parolası ayarları eklendi.
- **Kararlılık düzeltmeleri:** Eskiyen A10 LLB için otomatik yenileme, `patch` sırasında PosterBoard dylib kontrolü ve macOS `fetch_deps` mount düzeltmesi.

## Desteklenen cihazlar

| Cihaz | Model / Board | Hedef ID | Hedef iOS | Bilgisayar | SEP & Baseband | Touch ID | Durum |
|---|---|---|---|---|---|---|---|
| **iPhone 6s** (4.7", A9 · Samsung & TSMC) | `iPhone8,1` · `N71` / `N71m` | `n71_ios16` | iOS 16.7.16 (`20H392`) | macOS 11+ & Linux `x86_64` | Evet | Hayır | Test edildi |
| **iPhone 6s Plus** (5.5", A9 · Samsung & TSMC) | `iPhone8,2` · `N66` / `N66m` | `n66_ios16` | iOS 16.7.16 (`20H392`) | macOS 11+ & Linux `x86_64` | Evet | Hayır | Destekleniyor |
| **iPhone 7 Plus** (5.5", A10 Intel) | `iPhone9,4` · `D111AP` | `d111_ios18` | iOS 18.7.12 (`22H390`) | macOS 11+ & Linux `x86_64` | Evet | Evet | Test edildi |
| **iPhone 7** (4.7", A10 Intel) | `iPhone9,3` · `D101AP` | `d101_ios18` | iOS 18.7.12 (`22H390`) | macOS 11+ & Linux `x86_64` | Evet | Evet | Test edildi |
| **iPhone 7 Plus** (5.5", A10 Qualcomm) | `iPhone9,2` · `D11AP` | `d11_ios18` | iOS 18.7.12 (`22H390`) | macOS 11+ & Linux `x86_64` | Evet | Evet | Deneysel |
| **iPhone 7** (4.7", A10 Qualcomm) | `iPhone9,1` · `D10AP` | `d10_ios18` | iOS 18.7.12 (`22H390`) | macOS 11+ & Linux `x86_64` | Evet | Evet | Deneysel |
| **iPhone 7 Plus** (5.5", A10 Intel) | `iPhone9,4` · `D111AP` | `d111_ios26` | iOS 26.7.5 (`23H250`) | macOS 11+ & Linux `x86_64` | Evet | Evet | Beta |
| **iPhone 7** (4.7", A10 Intel) | `iPhone9,3` · `D101AP` | `d101_ios26` | iOS 26.7.5 (`23H250`) | macOS 11+ & Linux `x86_64` | Evet | Evet | Beta (Deneysel) |
| **iPhone 7 Plus** (5.5", A10 Qualcomm) | `iPhone9,2` · `D11AP` | `d11_ios26` | iOS 26.7.5 (`23H250`) | macOS 11+ & Linux `x86_64` | Evet | Evet | Beta (Deneysel) |
| **iPhone 7** (4.7", A10 Qualcomm) | `iPhone9,1` · `D10AP` | `d10_ios26` | iOS 26.7.5 (`23H250`) | macOS 11+ & Linux `x86_64` | Evet | Evet | Beta (Deneysel) |

> Qualcomm iPhone 7 / 7 Plus hedefleri (`iPhone9,1` / `iPhone9,2`, BDID `0x08` / `0x0a`) **Deneysel** durumdadır — imaj, kernel ve overlay derlemeleri doğrulandı ancak fiziksel Qualcomm donanımında canlı test henüz yapılmadı.

## Ne çalışıyor?

- **Gerçek Secure Enclave:** Parola, Keychain, iCloud, App Store ve resmi Apple aktivasyonu (iPhone 7 / 7 Plus'ta Touch ID dahil).
- **Hücresel ve bağlantı:** Sesli arama, VoLTE, SMS, 4G/LTE mobil veri, Kişisel Erişim Noktası, Wi-Fi, Bluetooth ve Konum Servisleri.
- **Ses, sensörler ve güç:** Hoparlörler, mikrofonlar, Siri/Dikte, Taptic Engine, kamera ve flaş, pil yüzdesi/şarj, temiz kapanma ve termal yönetim.
- **Cihaz içi `yigitzra1n.app`:** Dinamik Ada ve Dynamic Split durum çubuğu, Hep Açık Ekran (iOS 16), SSH & Güvenlik ayarları (Wi-Fi SSH ve root parolası), canlı pil/donanım bilgileri, OTA güncellemeler ve benimle doğrudan sohbet.

## Ne çalışmıyor?

- Bilgisayarsız boot yok. Telefon tamamen kapandığında bilgisayardan DFU + `Boot` ile açman gerekir.
- iPhone 6s / 6s Plus (`n71_ios16` / `n66_ios16`) üzerinde Touch ID çalışmıyor.
- Qualcomm iPhone 7 / 7 Plus (`d10_*` / `d11_*`) desteği deneyseldir ve fiziksel cihazda henüz test edilmedi.
- iOS 26.7.5 (`*_ios26`) **Beta** aşamasındadır (kararsız olabilir; bazı özellikler çalışmayabilir). Linux'ta üretilen iOS 26 imajlarıyla temiz kurulum ve 18 → 26 yükseltme canlı donanımda henüz uçtan uca doğrulanmadı; günlük kullanım için **iOS 18.7.12** tavsiyemdir.
- iPhone SE (1. nesil) desteklenmiyor.

## Başlamadan önce

- **macOS:** macOS 11+ (Apple Silicon veya Intel) ve Xcode Command Line Tools (`xcode-select --install`). iPhone 7 / 7 Plus için ek olarak `brew install blacktop/tap/ipsw`.
- **Linux (`x86_64`):** Ubuntu 24.04+ / 26.04 (veya `glibc >= 2.38` dağıtımları). Tüm hedefler desteklenir; `usbmuxd` ve `udev` kuralları eksikse `doctor` ve `install` sırasında otomatik kurulum sorulur.
- **Kablo:** **USB-A -> Lightning** kablo kullan. Doğrudan USB-C -> Lightning kablolar A9/A10 DFU aşamasında sık takılıyor.
- **Başlangıç iOS sürümü:** Kurulumdan önce telefon mutlaka temiz stok **iOS 15.8.8** (`19H422`) sürümünde olmalı.
- **Boş alan ve yedek:** Bilgisayarda en az 30 GB boş alan olsun. Kurulum kullanıcı verilerini siler — önce yedeğini al.

## Kurulum

### 1. İndir ve ortamı kontrol et

[GitHub Releases](https://github.com/yigitocak0-sys/yigitzra1n/releases) sayfasından **`yigitzra1n-v7.5.6.zip`** dosyasını indir veya repoyu klonla:

**macOS:**
```bash
git clone https://github.com/yigitocak0-sys/yigitzra1n.git
cd yigitzra1n
xattr -dr com.apple.quarantine .
./yigitzra1n.sh doctor
```
Masaüstü uygulaması için **`yigitzra1n.app`** uygulamasına çift tıkla; ilk açılışta kendini `~/Library/Application Support/yigitzra1n` içine eşitleyip `/Applications` altına kısayol oluşturur.

**Linux (`x86_64`):**
Masaüstü uygulaması için **`./yigitzra1n-gui`** çalıştır veya terminalden devam et:
```bash
git clone https://github.com/yigitocak0-sys/yigitzra1n.git
cd yigitzra1n
./yigitzra1n.sh doctor
```

> `./yigitzra1n.sh` ilk çalıştırmada global `yigitzra1n` komutunu ekler; sonra istediğin yerden `yigitzra1n boot` yazabilirsin. Otomatik USB algılamayı geçersiz kılmak istersen `--target n71_ios16`, `--target n66_ios16`, `--target d111_ios18`, `--target d101_ios18`, `--target d11_ios18` veya `--target d10_ios18` kullanabilirsin.

### 2. Sistem imajını hazırla

Masaüstü uygulamasında **Prepare** butonuna bas veya terminalden çalıştır:

```bash
./yigitzra1n.sh prepare
```

- **iPhone 6s / 6s Plus:** Gerekli stok Apple IPSW'lerini indirip yamalı iOS 16.7.16 RootFS, kernel, DeviceTree ve RamDisk imajlarını üretir.
- **iPhone 7 Plus / iPhone 7 (Intel ve Qualcomm):** Gerekli Apple firmware parçalarını indirir; A10 iOS 18.7.12 kernelcache, SEP, DeviceTree, LLB, dylib'ler, `yigitzra1n.app`, Procursus/Sileo/ElleKit overlay ve kurulum ramdisk'lerini derler.

### 3. Cihaza kur

Telefon temiz stok **iOS 15.8.8** sürümündeyken USB-A ile bağla ve **Install** butonuna bas ya da çalıştır:

```bash
./yigitzra1n.sh install
```

- **iPhone 6s / 6s Plus (`POWER + HOME`):** Ekrandaki 3 Guided DFU adımıyla A9 boot bloğunu alıp iOS 16.7.16'yı kurar.
- **iPhone 7 Plus / iPhone 7 (`POWER + VOLUME DOWN`):** 2 Guided DFU adımıyla ilerler:
  1. **Adım 1/2 (Preboot Bootstrap):** Cihazın 15.8.8 `apticket.der` biletini alır, A10 boot paketini imzalayıp Preboot'a yazar.
  2. **Adım 2/2 (Kurulum ve APFS Split):** USB üzerinden iOS 18.7.12 + overlay'i yükler, baseband/FactoryData bağlantılarını kurar, APFS Data+User bölümünü ayırıp yeniden başlatır. (Adım 1'den sonra kesilirse tekrar `install` çalıştırmak doğrudan Adım 2'den devam eder.)

> DFU aşamasında Apple logosunda veya geçişte 5 saniyeden fazla takılırsa Lightning kablosunu 1 saniyeliğine çıkarıp geri tak.

### 4. Telefon kapanınca tekrar açma

Telefon tamamen kapandığında DFU moduna alıp **Boot** butonuna bas veya şunu çalıştır:

```bash
./yigitzra1n.sh boot
```

- Varsayılan açılış temiz `yigitzra1n` logolu moddadır.
- Açılış yazılarını görmek için: `./yigitzra1n.sh boot --verbose`
- Salt-okunur mühürlü SSV ile açmak için (iPhone 6s): `./yigitzra1n.sh boot --sealed-ssv`

## Diğer komutlar

- `./yigitzra1n.sh upgrade --target d111_ios26` — Mevcut yigitzra1n A10 iOS 18.7.12 kurulumunu `Data` ve `User` bölümlerini koruyarak iOS 26.7.5 (Beta) sürümüne yükseltir.
- `./yigitzra1n.sh patch` — iPhone 6s sistem yamalarını USB üzerinden uygular veya günceller (`--force`, `--rebuild`, `--restore`).
- `./yigitzra1n.sh install-app` — `yigitzra1n.app` uygulamasını USB SSH üzerinden kurar veya günceller.
- `./yigitzra1n.sh export-block` / `import-block <dosya.bin>` — iPhone 6s boot bloğunu yedekler veya geri yükler.
- `./yigitzra1n.sh sideload <uygulama.ipa>` — USB üzerinden doğrudan `.ipa` kurar (`--list`, `--uninstall <id>`).
- `./yigitzra1n.sh panic-check` / `panic-send` — Panic loglarını bilgisayarına çeker veya bana gönderir.
- `./yigitzra1n.sh ssh-ramdisk` — Kurtarma amaçlı SSH RamDisk açar (iPhone 6s).
- `./yigitzra1n.sh uninstall` — Stok iOS 15.8.8'in Error 9 olmadan kurulması için APFS bölümünü sıfırlar.
- `./yigitzra1n.sh message "mesajın" [--name ad]` — Doğrudan bana mesaj veya hata bildirimi yollar (`messages` yanıtları gösterir).
- `./yigitzra1n.sh clean [--target n71_ios16|n66_ios16|d111_ios18|d101_ios18|d11_ios18|d10_ios18]` — Yerel `build/` çıktılarını temizler (IPSW'lere ve kayıtlı boot bloklarına/paketlerine dokunmaz).

## Not & İletişim

Tüm sorumluluk sana ait; başlamadan önce mutlaka yedeğini al. Uygulamadaki **Messages** sekmesinden veya buradan bana ulaşabilirsin:

- **Instagram:** `@ygtxzra1n`
- **X (Twitter):** `@springboard_app`

## Önceki sürümler

v1.0 sürümünden bu yana tüm ana güncellemeler için [UPDATES.md](UPDATES.md#türkçe) dosyasına bakabilirsin.

### v6.2.3

- Masaüstü uygulamasında `prepare` sonrasında `Install` adımının yanlışlıkla `Done` görünmesini düzelttim; `gui_bridge.py` kurulum sonrası yazılan `.install_done` işareti yerine `prepare` sırasında oluşan `llb.img4` dosyasını kontrol ediyordu.
- USB/PongoOS bekleme anları için masaüstü arayüzünün sağ üst boşluğuna ve DFU sekmesine monokrom animasyonlu kablo çıkar/tak SVG ipucu ekledim; daha önce bu uyarılar yalnızca log satırında kalıyordu.

### v6.2.2

- Python 3.8 ve eski `pyimg4 <= 0.8.8` ortamlarında A9 `prepare` sırasında oluşan `Kernel patch mismatch at 0x5a2948` hatasını düzelttim; `0x180` baytlık `complzss` başlığı atlanmadan LZSS akışına veriliyordu.
- Linux’taki sahte udev uyarılarını ve `v4`/`v5` kural çakışmasını düzelttim; `00_check_env.sh` ve `doctor.py` `yigitzra1n-udev-v4` ararken A10 `doctor` `yigitzra1n-udev-v5` bekliyordu.

### v6.2.1

- Qualcomm iPhone 7 / 7 Plus (`d10_ios18` / `d11_ios18`) Stage 2 kernel panic hatasını (`extra 1` üzerinde `Level 3 Translation Fault`) düzelttim; `relink_qc_baseband_a10.py` içindeki `scratch` MMU eşleme kodu `extra 1` segmentini eklemiyordu.
- Kernelcache güncellendiğinde eski Qualcomm `kernelcachd` / `preboot.tar` dosyalarının yeniden kullanılmasını düzelttim; `_verify_boot_bundle` içinde `kc_sha256` kontrolü ve `install`/`boot` sırasında otomatik `.qc_relink_v3` yenilemesi eksikti.

### v6.2.0

- Linux A10 (`iPhone 7 / 7 Plus`) USB DFU ve checkm8 zaman aşımlarını resmi `turdusra1n` (`liteusb-linux`) backend'i ve otomatik `openra1n`/`palera1n` geri dönüşüyle düzelttim; standart `libusb` Intel xHCI portlarında zamanlama hatası veriyordu.
- Linux A10 boot sırasında arka plan USB çakışmalarını root iken `fwupd`, `ModemManager`, `usbmuxd` servislerini geçici durdurup USB autosuspend kapatarak düzelttim; arka plan servisleri exploit ortasında USB arayüzünü kapıyordu.
- A10 DFU modunda hatalı TSS `im4m` bileti üretilmesini düzelttim; canlı `NONC` okuması Recovery moduyla sınırlanmadığı için tek kullanımlık SecureROM nonce'ları alınıyordu.
- Eski `openra1n` başarısız olduktan sonra boşuna LLB yüklenmesini düzelttim; `openra1n` çıkış kodu ve leak hatası kontrol edilmeden `irecovery -f` çalışıyordu.
- A10 `boot` sırasında gereksiz indirmeleri ve DNS hatalarını `boot_only` kipi, komşu önbellek kullanımı ve IPv4 (`curl -4`) geri dönüşüyle düzelttim; boot akışı tam prepare araçlarını indirip IPv4 denemesi yapmıyordu.

### v6.1.5

- Fedora, RHEL ve değişmez Silverblue/Kinoite sistemlerdeki Linux `libusb-1.0` algılama hatasını düzelttim; `00_check_env.sh` içinde `/usr/lib64`, `pkg-config` ve `/sbin/ldconfig` kontrolleri eksikti.
- iPhone 7 / 7 Plus (`A10`) üzerinde `./yigitzra1n.sh patch` komutunun A9 hatasıyla çökmesini düzelttim; `yigitzra1n.sh` içinde A10 için `patch` yönlendirmesi eksikti.
- A10 `Remove Jailbreak` / `Restore Jailbreak` sırasında `yigitzra1n-helper` bağlantısının kopmasını ve Sileo bağlantısının eksilmesini düzelttim; PID dosyası yokken A10 GMR daemon'ı olan `ios16_sshd_launcher` sonlandırılıyordu.
- A9 Preboot UUID tespitinde `sep-firmware.img4` içermeyen eski `active` dizininin seçilmesini düzelttim; firmware varlığı doğrulanmadan `/active` doğrudan kabul ediliyordu.
- A10 `prepare` sırasında eksik `ygr_overlay_*.tar` hatasını düzelttim; `a10_host.tar_create` arşivi atomik olmayan yolla yazıyordu.

### v6.1.4

- iPhone 7 / 7 Plus (`A10`) boot ve Stage 2 kurulum hatasını (`post_stage1_not_pwnd`) düzelttim; `openra1n` sonrası `irecovery` çıktısında olmayan `PWND` etiketi zorunlu tutuluyordu.

### v6.1.3

- iPhone 6s Plus (`n66_ios16`) hücresel arama ses/hoparlör pasifliği ve Siri/Dikte mikrofonunu düzelttim (`siri_mic_fix 1.1`); `VirtualAudio.plugin` içinde eksik enum-108 yönlendirme, mikrofon, EANC ve cihaz tabloları buna yol açıyordu.
- `yigitzra1n.app` içindeki `MobileGestalt.plist not accessible (errno=2)` hatasını düzelttim; sabit SystemGroup yolu UUID konteyner klasörlerini kaçırıyordu.
- A10 Linux `BNCH != NONC` Recovery döngüsünü düzelttim; `a10_boot.py` pwned DFU doğrulamadan LLB gönderip tek kullanımlık rastgele nonce'ları yeniden imzalıyordu.
- iOS 18 `panic-check` SSH listeleme hatasını, Arch/CachyOS `pacman zlib-ng-compat` çakışmasını, `patch_pmu.py` 6s Plus board tespitini, macOS 12 `VirtualAudio`/`backboardd` entitlement çıkarımını ve `install_yigitzra1n_app.py` boş `SpringBoard` okumasını düzelttim.

### v6.1.2

- `a10_motion_ar_fix` OTA kurulumundaki `Disallowed OTA file path` hatasını düzelttim; helper izin listesinde `/private/var/jb/usr/lib/TweakInject/` yolu eksikti.
- `build_overlay_a10.py` A10 `prepare` çökmesini ve `a10_boot.py` eksik `shutil` import'unu düzelttim; tanımsız `TARGET_DIR` adı ve unutulan modül import'u buna yol açıyordu.

### v6.1.1

- iPhone 7 / 7 Plus (iOS 18) üzerinde Pusula ve Ölçüm uygulamalarını düzelttim; çevrilmeyen CoreMotion HID paketleri ve eksik Intel `D101AP`/`D111AP` AppleCV3D tablo kayıtları buna yol açıyordu (`a10_motion_ar_fix 1.0.0`).
- macOS 12 Monterey üzerinde `Camera.orig` imza doğrulama hatasını düzelttim; `codesign -d --xml` çıktısındaki ikili ön ek buna sebep oluyordu.
- Qualcomm A10 (`d10_ios18` / `d11_ios18`) `prepare` adımında eski kernelcache'in korunmasını düzelttim; güncellenen relinker betiği yeniden derlemeyi tetiklemiyordu.
- A10 ilk Recovery girişinde erken `rc=44` LLB karantinasını düzelttim; `auto-boot=true` yeniden denemesinden önce dosya karantinaya alınıyordu.
- iPhone 7 (`D101`) kamera OTA plist eşitlemesini (`a10_d101_camera_fix 1.0.2`) güncelledim ve `yigitzra1n.app` içinde OTA uyarı gösterimini ekledim.

### v6.1.0

- iOS 18'de `yigitzra1n-helper` zaman aşımını düzelttim; senkron `cfprefsd` XPC beklemesi ve GMR arka plan ortamı buna yol açıyordu (`a10_gmr_launcher 1.1.5` / `sshd_launcher 7.7`).
- Qualcomm A10 (`d10_ios18` / `d11_ios18`) Stage 2 açılış hatasını düzelttim; `__PRELINK_INFO` içindeki boşluklu `<true />` etiketleri buna sebep oluyordu.
- A10 `rc=44` stale LLB döngüsünü düzelttim; cihaz nonce'u yerine sabit generator ile imzalama buna yol açıyordu.
- macOS 12 Monterey `verify_macho_sig.py` hatasını düzelttim; ad-hoc imzalamada eksik DER entitlement üretimi buna sebep oluyordu.
- MobileGestalt yedek hata mesajını, A10 USB yanıt ayrımını ve `usb_ssh.py` 6s Plus / Qualcomm 7 desteğini iyileştirdim.

### v6.0.6

- A10 (`iPhone 7` / `7 Plus`) Stage 1 kurulum boot'unda (`a10_boot.py`) PongoOS USB algılanmasını KPF/ramdisk önceden yüklenmiş gibi yorumlayan hatayı düzelttim (`pongo_present` ve `pongo_preloaded_stage1` ayrıldı).
- Stage 1 artık temiz PongoOS (`palera1n -l -p`) ile açılıp `checkra1n-kpf-pongo`, `palera1n_flags` ve Stage 1 ramdisk'ini `bootx` öncesinde her zaman deterministik olarak yüklüyor.

### v6.0.5 ile gelenler

- `GMR` (`ios16_sshd_launcher`) ve `yigitzra1n-helper` süreçleri iOS arka plan önceliğinden çıkarıldı (`ProcessType = Interactive`, `LowPriorityIO = false`) ve `Loading device info...` / `Updates` zaman aşımı düzeltildi.
- Mevcut cihazlar güncelleme sırasında otomatik yamalanır; sonraki tüm RootFS kurulumları bu ayarlarla doğrudan üretilir.

### v6.0.4 ile gelenler

- iPhone 6s / 6s Plus `CommCenter` imzalama kimliği stok `com.apple.coretelephony` değerine düzeltildi ve XML/DER entitlement doğrulaması eklendi.
- Carrier Bundle kopyalama ve yedekleme güvenilir hale getirildi (`iPad` fallback'i ve kör `N66`/`N71` override silme kaldırıldı, OTA rollback eklendi).
- `bbvoice_fix` `1.1` ile SHA-256 ve dürüst kurulum durumu raporlaması eklendi.

### v6.0.3 ile gelenler

- macOS A10 `prepare` sırasında `Sileo.app` üzerindeki paralel `codesign` yarış hatası düzeltildi (`stage_procursus_debs.py`).
- A10 (`iPhone 7` / `7 Plus`) cihazların A9 `uninstall` / `ssh-ramdisk` yoluna düşmesi engellendi ve DFU yönlendirmeleri netleştirildi.
- iPhone 6s şarj güncellemesine aktif Preboot `AppleSN2400Charger` kernel kontrolü eklendi; Linux'ta `install-app` / `patch` için gereksiz HFS araç kontrolü kaldırıldı.

### v6.0.2 ile gelenler

- Aynı klasörde iPhone 7 / 7 Plus (`_P3_`) 15.8.8 IPSW'si olduğunda 6s / 6s Plus `prepare` adımının yanlış IPSW seçmesi düzeltildi.
- A10 `install` Adım 1/2 sırasında eski LLB (`rc=44`) hatasında otomatik TSS yenileme eklendi.

### v6.0.1 ile gelenler

- `v6.0.0`'da otomatik güncellemeyi bozan `scripts/self_update.py` içindeki `NameError` hatası düzeltildi.

### v5.4.14 ile gelenler

- **iPhone 6s Kilit Ekranı 3D / KOLEKSİYONLAR duvar kağıdı siyah arka plan hatası düzeltildi (`posterboard_alpha_fix` v1.0 ve `libn71m_posterfix.dylib`):** `/Applications/PosterBoard.app/PosterBoard` içine `--weak` enjekte edilen `libn71m_posterfix.dylib` ile floating-layer snapshot'larında `setOpaque:NO` korundu, eski önbellek temizlendi ve yama yeni RootFS kurulumlarına, `yigitzra1n patch` komutuna ve cihaz içi OTA'ya eklendi.
- **`yigitzra1n.app` güncellemelerinde `libyigitzra1n_sb.dylib` otomatik eşitleniyor (iPhone 6s ve iPhone 7 / 7 Plus):** İmzalı `libyigitzra1n_sb.dylib` doğrudan `yigitzra1n-app.zip` içine gömüldü; `yigitzra1n-helper` hem güncellemede hem `Apply & Respring` sırasında otomatik eşitliyor.
- **Respring ve ilk açılışta çift SpringBoard yeniden başlatma sorunu giderildi (`yigitzra1n-helper`):** Tek geçişli `cfprefsd` + `SpringBoard` yeniden başlatmaya geçtim ve `cmd_boot_reapply` içine `MobileGestalt` hazır olma kontrolü ekledim.

### v5.4.13 ile gelenler

- **`X Gestures` açıkken Home + Güç tuşuyla ekran görüntüsü alma düzeltildi (`sb_tweak` ve `a10_sb_tweak` v5.4.13):** `SBClickGestureRecognizer` ekran görüntüsü tetikleyicisi `X Gestures` açıkken Home + Güç (`[104, 101]`) olarak yeniden eşlendi; SOS ve güç tuşu uzun basma davranışı korundu.
- **`yigitzra1n.com` Forum, Verilerim ve Kurulum Rehberi entegrasyonu (Masaüstü GUI ve iOS `yigitzra1n.app`):** Masaüstüne **Forum** sekmesi, uygulama içi hesap oluşturma, `/v1/claim_link` imzalı portal girişi, **Guide ↗** ve `yigitzra1n.com ↗` bağlantısı eklendi; iOS uygulamasına **Forum & My Data** ve **Guide** eklendi.
- **Destek ID varsayılan olarak gizlendi:** Sol panel, Messages ve Forum görünümlerinde `••••••••` şeklinde maskeli geliyor; göz simgesiyle açılıp kapanıyor.

### v5.4.12 ile gelenler

- **iPhone 6s duvar adaptörü / USB-C PD / powerbank şarj olmama sorunu düzeltildi (#23, `usb_charger_dt_fix` v1.0.0 ve `pmu_kernel_dt` v2.6.0):** `04_build_dtree.py` içinde v2.0'dan kalma satırlar normal iOS 16 DeviceTree'sine hâlâ `usb-complex/no-pmu = 1` ve `usb-device/disable-charger-detect = 1` yazıp `function-usb_500_100` ile `function-dock_parent` özelliklerini siliyordu. `v5.4.0` ile native `AppleSN2400Charger` devreye girince, USB Host olmayan duvar adaptörlerinde `AppleSynopsysOTGDevice` adaptör tespitini atlayıp VBUS'ta `5.15 V` olsa bile akımı `0 mA`'da kilitliyordu. Hem `N71mAP` (TSMC) hem `N71AP` (Samsung) için stok USB şarj DeviceTree bağlantıları geri getirildi, canlı iPhone 6s'te duvar adaptörüyle doğrulandı ve hem yeni kurulumlar / `yigitzra1n patch` hem de `yigitzra1n.app` içinden tek tık OTA yaması (`usb_charger_dt_fix`, kurulum sonrası 1 DFU -> Boot gerekir) olarak yayınlandı.

### v5.4.11 ile gelenler

- **Easy DFU / Guided DFU otomatik reboot (iPhone 7 / 7 Plus) ve 2. saniye zamanlaması düzeltildi (`yigitzra1n.sh`, `gui_bridge.py`, `app.js`):** A10 cihazlarda Recovery modundayken `irecovery -c reboot` gönderilmesini engelleyen `is_a10` atlaması kaldırıldı, reboot komutu `sleep_until` sonrasına alınarak 1. saniye yerine tam **2. saniyede** (`t = 2.0 sn`) ateşlenecek şekilde düzeltildi ve masaüstü arayüzünün Manual DFU sayacına da Recovery modunda 2. saniye otomatik reboot (`/api/dfu_reboot`) eklendi.
- **iPhone 6s Kamera uygulamasının iPad gibi yan dönmesi düzeltildi (#28, `camera_orientation_fix` v1.0.0):** `libn71m_avgestalt.dylib` içinde `com.apple.camera` için `CAMCaptureCapabilities.isSplitScreenSupported -> NO` ve `CAMViewfinderViewController` dikey kilidi eklendi; deklanşör çubuğu sabit kalırken ikonlar ve EXIF yönü doğru dönmeye devam eder. Hem yeni RootFS derlemelerinde hem cihaz içi OTA yaması olarak sunuluyor.
- **iPhone 6s AOD geçişinde saat ışınlanması düzeltildi (`sb_tweak` v5.4.11):** `aod_lcd_fix` açıkken `SBFLockScreenDateView setTransform:` üzerindeki animasyonsuz `0.97x` küçültme transform'u `1.0` değerine sabitlendi; AOD açılıp kapanırken saat artık zıplamıyor.
- **iPhone 7 (`D101AP`) `a10_d101_camera_fix` OTA algılama düzeltmesi (`v1.0.1`):** `yigitzra1n-helper` içindeki `a10_d101_camera_needs_fix()` artık `D101`, `J171` ve `J172` dosyalarının tümünde hem arka hem ön kamerayı kontrol ediyor.

### v5.4.10 ile gelenler

- **iPhone 7 (`D101AP`, `iPhone9,3`) `cameracaptured` çökmesi düzeltildi (`a10_d101_camera_fix` v1.0.0):** Tek kameralı iPhone 7'de `stillImageNoiseReductionAndFusionScheme = 1` kaldığı için iOS 18 `CMCapture` eski `BWSISNode` düğümünü oluşturmaya çalışıp `nil` düğüm hatasıyla çöküyordu (`-[BWGraph addNode:error:]`). Hem `a10_overlay_plists.py` içinde hem de cihaz içi OTA yamasında (`fix_a10_d101_camera`) arka ve ön kamera `stillImageNoiseReductionAndFusionScheme = 2` (tek kameralı A10 `J171` GNR) olarak ayarlandı.
- **iPhone 6s `yigitzra1n.app` hızlı açılış ve güncelleme sonrası otomatik yeniden açılma:** `CommCenter`/`mediaserverd` tam dosya taramaları 64 KB başlık okumasına indirildi, `read_has_sim()` önce önbellekli SIM dosyasını okuyacak (ve 1.5 sn zaman aşımı koyacak) şekilde düzeltildi (`36 sn -> 0.2 sn`), `HelperBridge` seri hale getirildi ve son cihaz durumu açılışta anında gösteriliyor. Uygulama içi güncellemeden sonra `yigitzra1n.app` arka planda `uiopen` ile otomatik tekrar açılıyor.
- **iPhone 6s `X Gestures` kilit ekranı tarih/saat çakışması ve status bar boyutu düzeltildi (`sb_tweak` v5.4.10):** 667pt ekranlarda `CSProminentLayoutController` tarih/saat üst boşlukları düzeltildi; 6s'te `_UIStatusBarVisualProvider_DynamicSplit` yerel `@2x` simge boyutuna (`normalIconSize = 5`, `expandedIconSize = 11`) çekildi ve `updateDisplayItem:toDynamicallyHidden:scale:` küçültmesi `1.0` değerine sabitlendi.
- **Uygulama içi üst not şeridi (iOS ve Masaüstü GUI):** Tüm push bildirim kodları ve bildirim izin istekleri kaldırıldı; yerine hem `yigitzra1n.app` hem de masaüstü uygulamasının en üstünde çarpıyla (`×`) kapatılabilen temiz not şeridi eklendi.

### v5.4.9 ile gelenler

- **iPhone 7 / 7 Plus (iOS 18.7.12) uygulama içi sağ status bar kayması düzeltildi:** Kompakt Dynamic Island açıkken herhangi bir uygulamaya girildiğinde SpringBoard'un `SBMainSwitcherWindow` penceresi asimetrik olarak sağa fazladan `26 pt` genişletilmiş `avoidanceFrame` (`162.15 pt, w=119.6 pt`) gönderdiği için sinyal/Wi-Fi/pil simgeleri `+15 pt` sağ kenara itiliyordu. `libyigitzra1n_sb.dylib` artık bu asimetrik switcher `avoidanceFrame` değerini yalnızca SpringBoard içinde normalize ediyor; genişleyen canlı etkinlikler korunuyor ve üçüncü parti uygulamalara hiçbir dylib enjekte edilmiyor.

### v5.4.8 ile gelenler

- **A10 cihaz başına benzersiz `client_id` düzeltmesi (iPhone 7 / 7 Plus):** Mesajlar bölümünde A10 cihazların aynı model kaynaklı `client_id` paylaşmasına yol açan çakışma giderildi. `yigitzra1n-helper` karantinadaki ortak ID'leri otomatik olarak rastgele benzersiz bir kimlikle değiştiriyor ve yeni A10 overlay kurulumları host ID'sini imaja yazıyor.
- **`iPhone X Gestures` (iPhone 6s iOS 16 ve iPhone 7 / 7 Plus iOS 18):** `yigitzra1n.app` içine yukarı kaydırma, uygulama değiştirici, alt Home Bar ve sağ üstten Denetim Merkezi açan `iPhone X Gestures` anahtarı eklendi; fiziksel Home tuşu, Touch ID ve stok ana ekran ikon oranları korunur.
- **Dynamic Island, Kilit Ekranı ve Denetim Merkezi düzeltmeleri (#25):** iPhone 7 Plus Denetim Merkezi durum çubuğu hizası ve alt karo taşması giderildi; kompakt ada oranları ve HIG eşmerkezli simge boşlukları (`6s: 84×32`, `7 Plus: 78×29`) yenilendi; 6s ve 7 Plus için eksik kilit ekranı kilit animasyonu (`lock@2x-812h.ca`) eklendi; 6s şarj yüzdesi kırpılması ve sağ durum çubuğu simge ölçeği düzeltildi.
- **Mesajlaşma yenilikleri (Masaüstü GUI ve iOS uygulaması):** Geliştirici cevapları için masaüstünde macOS/Linux sistem bildirimi + uygulama içi üst şerit + rozet, iOS `yigitzra1n.app` içinde yerel bildirim + sekme rozeti + üst şerit eklendi; her iki uygulamaya da fotoğrafın yanında tek tıkla `yigitzra1n` log dosyası gönderme özelliği eklendi.
- **Eksik DSC koruması:** `build_health_support.py` içinde yarım kalmış iPhone 8 `dyld_shared_cache` başlığında `struct.error` yerine net yeniden hazırlama uyarısı gösterilir.

### v5.4.7 ile gelenler

- **A10 `thermalmonitord` ısınma ve parlaklık/CPU kısmama hatası düzeltildi (`a10_thermal_fix` v1.1.0):** `a10_overlay_bins.py` içindeki `patch_thermalmonitord` yaması `__DATA_CONST,__got` sınıf girişi (`0x100080068`) yerine `__DATA,__objc_data` içindeki `superclass` slotuna (`0x10009d0c8`) baktığı için `thermalmonitord`, `tm1999e121298b648399d013196e64b976` yerine `updateAllThermalLoad:` metodu boş olan temel `CommonProduct` sınıfını yüklüyordu. Hem A10 overlay üreticisinde hem de cihaz içi OTA (`patch_a10_thermalmonitord`) ile düzeltildi.
- **TrollStore Lite `error 175` (`/usr/bin/ldid`) düzeltmesi:** A10 overlay'inde ve `yigitzra1n-helper` OTA adımlarında (`a10_sileo_fix` v1.0.1, `fix_jb_apps`, `fix_newterm_login`) `/usr/bin/ldid` bağlantısı `/cores/binpack/usr/bin/ldid` (veya varsa `/var/jb/usr/bin/ldid`) hedefine bağlandı.
- **Linux bağımlılık düzeltmeleri (Arch/CachyOS, Debian ve Fedora):** `libirecovery` resmi Arch deposunda olmadığında `pacman -S` işleminin tüm kurulumu iptal etmesi engellendi (`pacman -Si` kontrolü, AUR `yay`/`paru` ve `libcrypto.so.3` için `openssl-3`/`openssl3-libs` desteği eklendi); `boot`/`doctor` sırasında gereksiz `mkfs.hfsplus`/`fsck.hfsplus` kontrolü kaldırıldı.
- **Yarım kalmış/bozuk IPSW indirmeleri için otomatik kurtarma (`01_fetch_assets.sh`):** İndirilen `.part` dosyası taşınmadan önce ZIP doğrulamasından geçer; yarım/bozuk `.ipsw` bulunduğunda `File is not a zip file` hatasında takılmak yerine otomatik olarak kaldığı yerden tamamlar veya silip sıfırdan indirir.
- **A10 kurucu, LLB mesajı, bootlogo, helper ve GUI iyileştirmeleri:** A10 Aşama 1 `OP_REBOOT` içine `reboot3(0)` ve `syscall(SYS_reboot, 0)` eklendi, eski LLB hata mesajındaki `--target d101ap` yazımı `d101_ios18` yapıldı, `ygr_a10_bootlogo.c` `printf`'siz ve orantılı bilinear ölçekli hale getirildi, `yigitzra1n-helper` sabit `client_id` fallback'i `arc4random_buf` ile değiştirildi ve masaüstü arayüzünde işlem sürerken donan `Normal` cihaz etiketi giderildi.

### v5.4.6 ile gelenler

- **macOS A10 `bootx` sonrası `libusb_exit` deadlock düzeltmesi (`a10_boot.py`):** `Install Step 1/2` ve diğer A10 `bootx` geçişlerinde cihaz tam USB'ye geri gelirken `PongoSession.close()` içindeki `libusb_exit()` çağrısı, macOS `libusb-1.0.dylib` `org.libusb.device-hotplug` thread'iyle kilitlenip `a10_boot.py` sürecini asılı bırakıyordu. `_safe_libusb_exit()` (daemon thread + 0.5 sn zaman aşımı) eklendi ve `bootx` sonrasında `libusb_exit()` atlandı.
- **`patch_pmu.py` cihaz Preboot yedekleme zaman aşımı:** Cihaz içi `cp` + `sync` yedeği için `timeout=30` değeri `timeout=180` sn yapıldı (`id=10510`).

### v5.4.5 ile gelenler

- **`nosuid` RootFS için parola doğrulamalı `sudo` köprüsü (iPhone 6s ve 7/7 Plus):** `ygr_sudo_shim` eklendi ve `ios16_sshd_launcher` GMR root daemon'ı (`v7_5_sudo_bridge`) güncellendi (`sudo_bridge 1.0.0` / `a10_sudo_bridge 1.0.0` / `a10_gmr_launcher 1.1.3`). `master.passwd` üzerindeki `$6$` hash'lerini yerleşik `CommonCrypto` SHA-512 crypt ile doğrular; sabit zamanlı karşılaştırma, 60 sn / 5 hata kilidi, 5 dk `tty`+`sid`+`ppid` önbelleği, ortam değişkeni temizliği ve `root` için `sudo.real` geçişi içerir.
- **Etkileşimli PTY aktarımı ve `sudo su -` uyumluluğu:** `openpty` + `SIGWINCH` boyut aktarımı ve `setsid`/`TIOCSCTTY` desteğiyle `sudo -i` tam job control ve düzgün `Ctrl-C` ile çalışır (`cannot set terminal process group` uyarısı yok). Procursus `su` iOS'ta desteklenmeyen `_setaudit_addr` yüzünden oturum açamadığı için `sudo su`, `sudo su -` ve `sudo su -c` komutları doğrudan root shell olarak çalıştırılır.

### v5.4.4 ile gelenler

- **NewTerm / terminal `"session ended"` kalıcı düzeltmesi (iPhone 6s ve 7/7 Plus):** `ygr_login_shim` eklendi (`setsid`, `TIOCSCTTY`, `tcsetpgrp` ve `tr_TR.UTF-8`/`C.UTF-8` gibi dillerde `libreadline8 8.2.0-1` `readline82-001` `SIGSEGV` hatasını önleyen güvenli `LANG=C`/`LC_ALL=C`); hem RootFS derlemelerinde hem OTA'da (`newterm_login_fix` / `a10_newterm_fix`) sunuluyor.
- **Uygulama helper imzalama ve kök sahiplik güvencesi:** `yigitzra1n-helper` `fix_jb_apps_and_tweaks()` artık `.app` kök dizinindeki yardımcı çalıştırılabilir dosyaları (`NewTermLoginHelper` vb.) da `DER` ile imzalıyor; `06_build_rootfs.sh` ve `fix_newterm_login` içine sistem kök dizinleri için `chown 0:0` kontrolü eklendi.
- **`a10_pipeline.py` `NameError` düzeltmesi:** `v5.4.3` içinde `compile_a10_components()` satır `39`'daki `dst_out` yazım hatası giderildi (`id=10424`).

### v5.4.3 ile gelenler

- **Linux başlatıcı downgrade ve `sudo` koruması:** Eski bir klasörden açılan `yigitzra1n-gui` artık `~/.local/share/yigitzra1n` içindeki daha yeni sürümü ezmiyor; `sudo` ile açılsa da `SUDO_USER` ev dizini çözülüp alt süreçlere aktarılıyor, `opendir` hatasında `rm -rf` çalışmıyor ve süreç grubu temizliği yetim süreç bırakmıyor.
- **A10 boot ve kurulum güvenilirliği:** `a10_boot.py` eski LLB karantinasından sonra artık stage-3'e düşmüyor; `ygr_a10_install.py` sabit `disk1s` yerine algılanan `dev_prefix`'i kullanıyor, `/mnt6`/`/mnt8` için `try/finally` unmount ve `direct <-> iproxy` döngü koruması eklendi, `curl` zaman aşımı ve `.part` temizliği sertleştirildi.
- **A10 `userspace-reboot` backend kilidi ve helper sertleştirmesi:** `yigitzra1n-helper` ve `HelperBridge.swift` içinde A10 koruması eklendi, hata/çıkış yollarına `ensure_rootfs_ro()` konuldu, `is_allowed_ota_dst` symlink/yol kontrolü ve timeout pipe temizliği eklendi.
- **Güncelleyici, UI ve betik düzeltmeleri:** `gui/ui/app.js` içinde `path` görsel gönderimi ve `askpass` Esc iptali düzeltildi, `self_update.py` tarball symlink/tip kontrolü ve atomik yazma aldı, `scripts/` altındaki `subprocess` timeout'ları sarmalandı, `00_check_env.sh` `set -u` boş array hatası ve `cmd_clean` `$BUILD_DIR` doğrulaması düzeltildi.

### v5.4.2 ile gelenler

- **iPhone 7 / 7 Plus CarPlay:** Eksik CarPlay sistem paketleri ve LaunchDaemon'lar eklendi (`a10_carplay_fix` v1.0.0); iOS 18.7.12 üzerinde CarPlay ayarları ve `carkitd` çalışıyor.
- **iPhone 7 / 7 Plus Jailbreak Kaldırma / Geri Yükleme ve Wi-Fi güvenliği:** A10 için Remove/Restore Jailbreak yeniden açıldı (`a10_gmr_launcher` v1.1.2, `yigitzra1n-helper` güncellemeleri), ElleKit `pspawn.dylib` içinde `DriverKit` hariç tutuldu (`a10_ellekit_fix` v1.0.0) ve `BCM4355` Wi-Fi çekirdek sıfırlaması gerektirdiği için A10'da `Userspace Reboot` gizlendi (kaldırma/geri yükleme sonrasında bilgisayardan Tethered Boot kullan).
- **Linux `prepare` ve boot kararlılığı:** Linux iPhoneOS 15.6 SDK içindeki eksik `IOKit/IOReturn.h` sorunu giderildi (`sn2400_charger_daemon.c`), `mkfs.hfsplus` kontrolü eklendi, `usbmuxd` zaman aşımı korundu, kırık A10 symlink temizliği eklendi, Apple CDN/Procursus indirmeleri sertleştirildi ve nonce uyuşmazlığında eski LLB paketleri karantinaya alınıyor.
- **Cihaz içi `yigitzra1n.app` OTA kararlılığı:** `force-all` / OTA yama kurulumlarında helper zaman aşımı 60s yerine 180s yapıldı.

### v5.4.1 ile gelenler

- **iPhone 6s derin uyku (S2R) ve şarj:** A9 Suspend-to-RAM derin uyku, sorunsuz uyanma ve uyku/uyanma döngülerinde kararlı şarj desteği.
- **iPhone 6s video kaydı ve CarPlay:** Kamera video kaydetme hatası giderildi ve CarPlay desteği eklendi.
- **iPhone 7 / 7 Plus Bluetooth ses:** `VirtualAudio` yamasıyla Bluetooth kulaklık ve hoparlör sesi `audiomxd` çökmeden çalışıyor.
- **iPhone 7 / 7 Plus ısınma ve termal kontrol:** Eksik `CarPlayHalogen.driver` eklendi (`audiomxd` ~%80 CPU döngüsü giderildi) ve yerel A10 `D101AP`/`D111AP` termal profillerine geçildi — `yigitzra1n.app` içinden OTA olarak da yüklenebilir (`a10_audio_fix` v1.1.0, `a10_thermal_fix` v1.0.0).
- **Masaüstü uygulaması ve boot kararlılığı:** macOS ve Linux için pencere boyut sınırları ve tam genişlik düzeni, A10 eski LLB nonce uyuşmazlığı uyarısı, Linux SDK derleme düzeltmesi ve `yigitzra1n.app` arayüz/OTA iyileştirmeleri.

### v5.0 ile gelenler

- **iPhone 7 Plus (`D111AP`) ve iPhone 7 (`D101AP`) iOS 18.7.12 desteği (macOS & Linux `x86_64`):** iPhone 6s ile aynı `prepare -> install -> boot`, Guided DFU ve masaüstü uygulama akışı; gerçek SEP + Touch ID, Intel baseband, kamera, Dinamik Ada ve gömülü Sileo/Procursus/ElleKit/`yigitzra1n.app`.

## Teşekkürler

- **Yusuf Aker** ([TikTok: @yusuftech.ipsw](https://www.tiktok.com/@yusuftech.ipsw)) — Gerçek Samsung A9 cihazında test, log ve anahtar doğrulaması için.
- **gmdz666** ([GitHub: gmdz666/yigitzra1n-n66ap](https://github.com/gmdz666/yigitzra1n-n66ap)) — iPhone 6s Plus (`n66ap`) port çalışması ve katkıları için.
- **drift0x / plusra1n** ([GitHub: drift0x/plusra1n](https://github.com/drift0x/plusra1n)) — PMU nakli referansı için.
- **A10 iOS 18 Port Araştırma Referansları:** [amy-and-nicole/iphone-7-7p-ios-18](https://github.com/amy-and-nicole/iphone-7-7p-ios-18), [asdfugil](https://github.com/asdfugil) (`openra1n`, `iBootpatch2`), [crystall1nedev](https://github.com/crystall1nedev) (SSV/SEP araştırması) ve [khanhduytran0](https://github.com/khanhduytran0).
- **A10 / iOS 26 Araştırma İlhamı:** Bu yöne ilham veren önceki topluluk A10/iOS 26 araştırmalarına teşekkür ederim; yigitzra1n kendi dinamik clean-room pipeline, yama ve kullanıcı alanı bileşenlerini kullanır.
- **checkm8:** [axi0mX](https://github.com/axi0mX)
- **blackbird:** Pangu Team & [littlelailo](https://github.com/littlelailo)
- **PongoOS & checkra1n:** checkra1n ekibi
- **turdus_merula / SEP racer / KPF:** `sep.lol` (`kok3shidoll`, `Clarity`, `Mineek` ve emeği geçenler)
- **Araçlar:** `libimobiledevice` (`idevicerestore`, `libirecovery`, `libtatsu`), `img4`, `iBootpatch2`, `Kernel64Patcher`, `ipsw`
- **Bootstrap & Paket Yöneticisi:** Procursus, Sileo ve ElleKit
