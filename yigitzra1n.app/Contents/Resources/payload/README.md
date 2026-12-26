# yigitzra1n v5.4.6

**iOS 16.7.16 for iPhone 6s and iOS 18.7.12 for iPhone 7 Plus & iPhone 7 (Experimental) — Desktop App + CLI, Real SEP, Baseband, Sileo, and `yigitzra1n.app`.**

> [English](#whats-new-in-v546) · [Türkçe](#türkçe)

I built yigitzra1n to install and tethered-boot newer iOS releases on devices Apple dropped after iOS 15:
- **iPhone 6s (`N71` Samsung & `N71m` TSMC · A9):** iOS **16.7.16** (`20H392`) on macOS (Apple Silicon & Intel) and Linux (`x86_64`).
- **iPhone 7 Plus Intel (`D111AP` · `iPhone9,4` · A10):** iOS **18.7.12** (`22H390`) on macOS (Apple Silicon & Intel) and Linux (`x86_64`).
- **iPhone 7 Intel (`D101AP` · `iPhone9,3` · A10 · Experimental):** iOS **18.7.12** (`22H390`) on macOS and Linux (`x86_64`) — build-verified on host, not yet tested on physical iPhone 7 hardware.

All system patches, hardware drivers, Procursus, Sileo, ElleKit, and `yigitzra1n.app` are built into the image during `prepare`.

## What's new in v5.4.6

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

- **iPhone 7 Plus (`D111AP`) & Experimental iPhone 7 (`D101AP`) iOS 18.7.12 support (macOS & Linux `x86_64`):** Same `prepare -> install -> boot` workflow, Guided DFU, desktop app, and CLI as iPhone 6s, with real SEP + Touch ID, Intel baseband, camera, Dynamic Island, and pre-installed Sileo/Procursus/ElleKit/`yigitzra1n.app`.

## Supported devices

| Device | Model / Board | Target ID | Target iOS | Host OS | SEP & Baseband | Touch ID | Status |
|---|---|---|---|---|---|---|---|
| **iPhone 6s** (4.7", A9 · Samsung & TSMC) | `iPhone8,1` · `N71` / `N71m` | `n71_ios16` | iOS 16.7.16 (`20H392`) | macOS 11+ & Linux `x86_64` | Yes | No | Tested |
| **iPhone 7 Plus** (5.5", A10 Intel) | `iPhone9,4` · `D111AP` | `d111_ios18` | iOS 18.7.12 (`22H390`) | macOS 11+ & Linux `x86_64` | Yes | Yes | Tested |
| **iPhone 7** (4.7", A10 Intel) | `iPhone9,3` · `D101AP` | `d101_ios18` | iOS 18.7.12 (`22H390`) | macOS 11+ & Linux `x86_64` | Yes | Yes | **Experimental** (untested on hardware) |

> Only **Intel** iPhone 7 / 7 Plus models (`iPhone9,3` / `iPhone9,4`, BDID `0x0c` / `0x0e`) are supported. Qualcomm models (`iPhone9,1` / `iPhone9,2`) are not supported.

## What works

- **Real Secure Enclave:** Passcode, Keychain, iCloud, App Store, and official Apple activation (plus Touch ID on iPhone 7 / 7 Plus).
- **Cellular & connectivity:** Voice calls, SMS, 4G/LTE mobile data, Personal Hotspot, Wi-Fi, Bluetooth, and Location Services.
- **Audio, sensors & power:** Speakers, microphones, Siri/Dictation, Taptic Engine, camera & flash, battery percentage/charging, clean shutdown, and thermal management.
- **On-device `yigitzra1n.app`:** Dynamic Island & Dynamic Split status bar, Always On Display (iOS 16), live battery/device stats, OTA updates, and built-in chat with me.

## What doesn't work

- No untethered boot. Whenever the phone powers off completely, you must tethered-boot it from a computer via DFU.
- Touch ID does not work on iPhone 6s (`n71_ios16`).
- Qualcomm iPhone 7 / 7 Plus (`iPhone9,1` / `iPhone9,2`), iPhone 6s Plus, and iPhone SE (1st gen) are not supported.
- `d101_ios18` (iPhone 7 Intel) is experimental and has not been tested on a physical iPhone 7 yet.

## Before you start

- **macOS:** macOS 11+ (Apple Silicon or Intel) with Xcode Command Line Tools (`xcode-select --install`). For iPhone 7 / 7 Plus, also install `brew install blacktop/tap/ipsw`.
- **Linux (`x86_64`):** Ubuntu 24.04+ / 26.04 (or Debian/Arch/Fedora with `glibc >= 2.38`). Supports all targets; `doctor` and `install` offer to configure `usbmuxd` and `udev` rules automatically if missing.
- **Cable:** Use a **USB-A to Lightning** cable. Direct USB-C to Lightning cables often stall in A9/A10 DFU.
- **Base iOS:** Your device must be on clean stock **iOS 15.8.8** (`19H422`) before running `install`.
- **Storage & Backup:** At least 30 GB of free disk space on your computer. Installing erases user data — back up first.

## How to install

### 1. Download and check dependencies

Download **`yigitzra1n-v5.4.6.zip`** from [GitHub Releases](https://github.com/yigitocak0-sys/yigitzra1n/releases), or clone the repo:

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

> On first run, `./yigitzra1n.sh` installs a global `yigitzra1n` command so you can run `yigitzra1n boot` from anywhere. Pass `--target n71_ios16`, `--target d111_ios18`, or `--target d101_ios18` to override automatic USB detection.

### 2. Prepare the image

Click **Prepare** in the desktop app, or run:

```bash
./yigitzra1n.sh prepare
```

- **iPhone 6s:** Downloads the 3 stock Apple IPSWs and builds the patched iOS 16.7.16 RootFS, kernel, DeviceTree, and RamDisk.
- **iPhone 7 Plus / iPhone 7 (Experimental):** Fetches the required Apple firmware files, builds the A10 iOS 18.7.12 kernelcache, SEP, DeviceTree, LLB, dylibs, `yigitzra1n.app`, Procursus/Sileo/ElleKit overlay, and installer ramdisks.

### 3. Install to your iPhone

Make sure your phone is on clean stock **iOS 15.8.8**, connect it via USB-A, and click **Install** or run:

```bash
./yigitzra1n.sh install
```

- **iPhone 6s (`POWER + HOME`):** Follow the 3 Guided DFU prompts to capture your A9 boot block and install iOS 16.7.16.
- **iPhone 7 Plus / iPhone 7 (`POWER + VOLUME DOWN`):** Follows 2 Guided DFU steps:
  1. **Step 1/2 (Preboot Bootstrap):** Captures the device's 15.8.8 `apticket.der`, signs the A10 boot bundle, and stages Preboot.
  2. **Step 2/2 (Install & APFS Split):** Streams iOS 18.7.12 + overlay over USB, links Intel baseband/FactoryData, runs the APFS Data+User split, and reboots. (If interrupted after Step 1, re-running `install` resumes directly at Step 2.)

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

- `./yigitzra1n.sh patch` — Apply or update iPhone 6s system patches over USB (`--force`, `--rebuild`, `--restore`).
- `./yigitzra1n.sh install-app` — Install or update `yigitzra1n.app` over USB SSH.
- `./yigitzra1n.sh export-block` / `import-block <file.bin>` — Back up or restore your iPhone 6s A9 boot block.
- `./yigitzra1n.sh sideload <app.ipa>` — Sideload `.ipa` files over USB (`--list`, `--uninstall <id>`).
- `./yigitzra1n.sh panic-check` / `panic-send` — Pull panic logs or send them to me.
- `./yigitzra1n.sh ssh-ramdisk` — Boot the maintenance SSH RamDisk (iPhone 6s).
- `./yigitzra1n.sh uninstall` — Reset the APFS container so stock iOS 15.8.8 restores without Error 9.
- `./yigitzra1n.sh message "your message" [--name handle]` — Send a message or bug report (`messages` shows replies).
- `./yigitzra1n.sh clean [--target n71_ios16|d111_ios18|d101_ios18]` — Clean local `build/` artifacts (keeps downloaded IPSWs and saved boot blocks/bundles).

## Note & Contact

Use this at your own risk and always back up your data first. Reach me via the in-app **Messages** tab or:

- **Instagram:** `@ygtxzra1n`
- **X (Twitter):** `@springboard_app`

## Credits

- **Yusuf Aker** ([TikTok: @yusuftech.ipsw](https://www.tiktok.com/@yusuftech.ipsw)) for real Samsung A9 testing and log/key verification.
- **drift0x / plusra1n** ([GitHub: drift0x/plusra1n](https://github.com/drift0x/plusra1n)) for the PMU transplant reference.
- **A10 iOS 18 Port Research References:** [amy-and-nicole/iphone-7-7p-ios-18](https://github.com/amy-and-nicole/iphone-7-7p-ios-18), [asdfugil](https://github.com/asdfugil) (`openra1n`, `iBootpatch2`), [crystall1nedev](https://github.com/crystall1nedev) (SSV/SEP research), and [khanhduytran0](https://github.com/khanhduytran0).
- **checkm8:** [axi0mX](https://github.com/axi0mX)
- **blackbird:** Pangu Team & [littlelailo](https://github.com/littlelailo)
- **PongoOS & checkra1n:** checkra1n team
- **turdus_merula / SEP racer / KPF:** `sep.lol` (`kok3shidoll`, `Clarity`, `Mineek`, and contributors)
- **Tools:** `libimobiledevice` (`idevicerestore`, `libirecovery`, `libtatsu`), `img4`, `iBootpatch2`, `Kernel64Patcher`, `ipsw`
- **Bootstrap & Package Manager:** Procursus, Sileo & ElleKit

---

<a id="türkçe"></a>
# Türkçe

**iPhone 6s için iOS 16.7.16, iPhone 7 Plus ve iPhone 7 (Deneysel) için iOS 18.7.12 — Masaüstü Uygulaması + CLI, Gerçek SEP, Baseband, Sileo ve `yigitzra1n.app`.**

Apple'ın iOS 15'ten sonra desteğini kestiği cihazlara güncel iOS sürümlerini kurup tethered şekilde açabilmek için yigitzra1n'i yazdım:
- **iPhone 6s (`N71` Samsung ve `N71m` TSMC · A9):** macOS (Apple Silicon ve Intel) ile Linux (`x86_64`) üzerinde **iOS 16.7.16** (`20H392`).
- **iPhone 7 Plus Intel (`D111AP` · `iPhone9,4` · A10):** macOS (Apple Silicon ve Intel) ile Linux (`x86_64`) üzerinde **iOS 18.7.12** (`22H390`).
- **iPhone 7 Intel (`D101AP` · `iPhone9,3` · A10 · Deneysel):** macOS ve Linux (`x86_64`) üzerinde **iOS 18.7.12** (`22H390`) — bilgisayarda derleme doğrulandı, fiziksel iPhone 7 cihazında henüz test edilmedi.

Tüm sistem yamaları, donanım sürücüleri, Procursus, Sileo, ElleKit ve `yigitzra1n.app` `prepare` aşamasında imaja gömülür.

## v5.4.6 ile neler yeni?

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

- **iPhone 7 Plus (`D111AP`) ve Deneysel iPhone 7 (`D101AP`) iOS 18.7.12 desteği (macOS & Linux `x86_64`):** iPhone 6s ile aynı `prepare -> install -> boot`, Guided DFU ve masaüstü uygulama akışı; gerçek SEP + Touch ID, Intel baseband, kamera, Dinamik Ada ve gömülü Sileo/Procursus/ElleKit/`yigitzra1n.app`.

## Desteklenen cihazlar

| Cihaz | Model / Board | Hedef ID | Hedef iOS | Bilgisayar | SEP & Baseband | Touch ID | Durum |
|---|---|---|---|---|---|---|---|
| **iPhone 6s** (4.7", A9 · Samsung & TSMC) | `iPhone8,1` · `N71` / `N71m` | `n71_ios16` | iOS 16.7.16 (`20H392`) | macOS 11+ & Linux `x86_64` | Evet | Hayır | Test edildi |
| **iPhone 7 Plus** (5.5", A10 Intel) | `iPhone9,4` · `D111AP` | `d111_ios18` | iOS 18.7.12 (`22H390`) | macOS 11+ & Linux `x86_64` | Evet | Evet | Test edildi |
| **iPhone 7** (4.7", A10 Intel) | `iPhone9,3` · `D101AP` | `d101_ios18` | iOS 18.7.12 (`22H390`) | macOS 11+ & Linux `x86_64` | Evet | Evet | **Deneysel** (cihazda test edilmedi) |

> Yalnızca **Intel** modemli iPhone 7 / 7 Plus modelleri (`iPhone9,3` / `iPhone9,4`, BDID `0x0c` / `0x0e`) desteklenir. Qualcomm modeller (`iPhone9,1` / `iPhone9,2`) desteklenmez.

## Ne çalışıyor?

- **Gerçek Secure Enclave:** Parola, Keychain, iCloud, App Store ve resmi Apple aktivasyonu (iPhone 7 / 7 Plus'ta Touch ID dahil).
- **Hücresel ve bağlantı:** Sesli arama, SMS, 4G/LTE mobil veri, Kişisel Erişim Noktası, Wi-Fi, Bluetooth ve Konum Servisleri.
- **Ses, sensörler ve güç:** Hoparlörler, mikrofonlar, Siri/Dikte, Taptic Engine, kamera ve flaş, pil yüzdesi/şarj, temiz kapanma ve termal yönetim.
- **Cihaz içi `yigitzra1n.app`:** Dinamik Ada ve Dynamic Split durum çubuğu, Hep Açık Ekran (iOS 16), canlı pil/donanım bilgileri, OTA güncellemeler ve benimle doğrudan sohbet.

## Ne çalışmıyor?

- Bilgisayarsız boot yok. Telefon tamamen kapandığında bilgisayardan DFU + `Boot` ile açman gerekir.
- iPhone 6s (`n71_ios16`) üzerinde Touch ID çalışmıyor.
- Qualcomm iPhone 7 / 7 Plus (`iPhone9,1` / `iPhone9,2`), iPhone 6s Plus ve iPhone SE (1. nesil) desteklenmiyor.
- `d101_ios18` (iPhone 7 Intel) deneyseldir ve henüz fiziksel bir iPhone 7 üzerinde denenmemiştir.

## Başlamadan önce

- **macOS:** macOS 11+ (Apple Silicon veya Intel) ve Xcode Command Line Tools (`xcode-select --install`). iPhone 7 / 7 Plus için ek olarak `brew install blacktop/tap/ipsw`.
- **Linux (`x86_64`):** Ubuntu 24.04+ / 26.04 (veya `glibc >= 2.38` dağıtımları). Tüm hedefler desteklenir; `usbmuxd` ve `udev` kuralları eksikse `doctor` ve `install` sırasında otomatik kurulum sorulur.
- **Kablo:** **USB-A -> Lightning** kablo kullan. Doğrudan USB-C -> Lightning kablolar A9/A10 DFU aşamasında sık takılıyor.
- **Başlangıç iOS sürümü:** Kurulumdan önce telefon mutlaka temiz stok **iOS 15.8.8** (`19H422`) sürümünde olmalı.
- **Boş alan ve yedek:** Bilgisayarda en az 30 GB boş alan olsun. Kurulum kullanıcı verilerini siler — önce yedeğini al.

## Kurulum

### 1. İndir ve ortamı kontrol et

[GitHub Releases](https://github.com/yigitocak0-sys/yigitzra1n/releases) sayfasından **`yigitzra1n-v5.4.6.zip`** dosyasını indir veya repoyu klonla:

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

> `./yigitzra1n.sh` ilk çalıştırmada global `yigitzra1n` komutunu ekler; sonra istediğin yerden `yigitzra1n boot` yazabilirsin. Otomatik USB algılamayı geçersiz kılmak istersen `--target n71_ios16`, `--target d111_ios18` veya `--target d101_ios18` kullanabilirsin.

### 2. Sistem imajını hazırla

Masaüstü uygulamasında **Prepare** butonuna bas veya terminalden çalıştır:

```bash
./yigitzra1n.sh prepare
```

- **iPhone 6s:** 3 stok Apple IPSW'sini indirip yamalı iOS 16.7.16 RootFS, kernel, DeviceTree ve RamDisk imajlarını üretir.
- **iPhone 7 Plus / iPhone 7 (Deneysel):** Gerekli Apple firmware parçalarını indirir; A10 iOS 18.7.12 kernelcache, SEP, DeviceTree, LLB, dylib'ler, `yigitzra1n.app`, Procursus/Sileo/ElleKit overlay ve kurulum ramdisk'lerini derler.

### 3. Cihaza kur

Telefon temiz stok **iOS 15.8.8** sürümündeyken USB-A ile bağla ve **Install** butonuna bas ya da çalıştır:

```bash
./yigitzra1n.sh install
```

- **iPhone 6s (`POWER + HOME`):** Ekrandaki 3 Guided DFU adımıyla A9 boot bloğunu alıp iOS 16.7.16'yı kurar.
- **iPhone 7 Plus / iPhone 7 (`POWER + VOLUME DOWN`):** 2 Guided DFU adımıyla ilerler:
  1. **Adım 1/2 (Preboot Bootstrap):** Cihazın 15.8.8 `apticket.der` biletini alır, A10 boot paketini imzalayıp Preboot'a yazar.
  2. **Adım 2/2 (Kurulum ve APFS Split):** USB üzerinden iOS 18.7.12 + overlay'i yükler, Intel baseband/FactoryData bağlantılarını kurar, APFS Data+User bölümünü ayırıp yeniden başlatır. (Adım 1'den sonra kesilirse tekrar `install` çalıştırmak doğrudan Adım 2'den devam eder.)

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

- `./yigitzra1n.sh patch` — iPhone 6s sistem yamalarını USB üzerinden uygular veya günceller (`--force`, `--rebuild`, `--restore`).
- `./yigitzra1n.sh install-app` — `yigitzra1n.app` uygulamasını USB SSH üzerinden kurar veya günceller.
- `./yigitzra1n.sh export-block` / `import-block <dosya.bin>` — iPhone 6s boot bloğunu yedekler veya geri yükler.
- `./yigitzra1n.sh sideload <uygulama.ipa>` — USB üzerinden doğrudan `.ipa` kurar (`--list`, `--uninstall <id>`).
- `./yigitzra1n.sh panic-check` / `panic-send` — Panic loglarını bilgisayarına çeker veya bana gönderir.
- `./yigitzra1n.sh ssh-ramdisk` — Kurtarma amaçlı SSH RamDisk açar (iPhone 6s).
- `./yigitzra1n.sh uninstall` — Stok iOS 15.8.8'in Error 9 olmadan kurulması için APFS bölümünü sıfırlar.
- `./yigitzra1n.sh message "mesajın" [--name ad]` — Doğrudan bana mesaj veya hata bildirimi yollar (`messages` yanıtları gösterir).
- `./yigitzra1n.sh clean [--target n71_ios16|d111_ios18|d101_ios18]` — Yerel `build/` çıktılarını temizler (IPSW'lere ve kayıtlı boot bloklarına/paketlerine dokunmaz).

## Not & İletişim

Tüm sorumluluk sana ait; başlamadan önce mutlaka yedeğini al. Uygulamadaki **Messages** sekmesinden veya buradan bana ulaşabilirsin:

- **Instagram:** `@ygtxzra1n`
- **X (Twitter):** `@springboard_app`

## Teşekkürler

- **Yusuf Aker** ([TikTok: @yusuftech.ipsw](https://www.tiktok.com/@yusuftech.ipsw)) — Gerçek Samsung A9 cihazında test, log ve anahtar doğrulaması için.
- **drift0x / plusra1n** ([GitHub: drift0x/plusra1n](https://github.com/drift0x/plusra1n)) — PMU nakli referansı için.
- **A10 iOS 18 Port Araştırma Referansları:** [amy-and-nicole/iphone-7-7p-ios-18](https://github.com/amy-and-nicole/iphone-7-7p-ios-18), [asdfugil](https://github.com/asdfugil) (`openra1n`, `iBootpatch2`), [crystall1nedev](https://github.com/crystall1nedev) (SSV/SEP araştırması) ve [khanhduytran0](https://github.com/khanhduytran0).
- **checkm8:** [axi0mX](https://github.com/axi0mX)
- **blackbird:** Pangu Team & [littlelailo](https://github.com/littlelailo)
- **PongoOS & checkra1n:** checkra1n ekibi
- **turdus_merula / SEP racer / KPF:** `sep.lol` (`kok3shidoll`, `Clarity`, `Mineek` ve emeği geçenler)
- **Araçlar:** `libimobiledevice` (`idevicerestore`, `libirecovery`, `libtatsu`), `img4`, `iBootpatch2`, `Kernel64Patcher`, `ipsw`
- **Bootstrap & Paket Yöneticisi:** Procursus, Sileo ve ElleKit
