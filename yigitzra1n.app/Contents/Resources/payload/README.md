# yigitzra1n v4.0

**iOS 16.7.16 for iPhone 6s — Full Cellular Calls, SMS, 4G/LTE & Personal Hotspot, Siri & Dictation Built-In Mic, 2 GB RAM Jetsam Tuning, Real SEP, AppleD2255PMU & On-Device `yigitzra1n.app`**

> [English](#whats-new-in-v40) · [Türkçe](#türkçe)

yigitzra1n v4.0 is an open-source tool that installs and tethered-boots iOS 16.7.16 on the 4.7-inch iPhone 6s, which Apple officially dropped after iOS 15.

It runs on both **macOS (Apple Silicon & Intel)** and **Linux (`x86_64`)**, with a native cross-platform desktop GUI (`yigitzra1n.app` on macOS, `yigitzra1n-gui` on Linux) alongside the full terminal CLI. You get real SEP, real `AppleD2255PMU`, working cellular voice calls, SMS, 4G/LTE data & Personal Hotspot, built-in mic Siri & Keyboard Dictation, 3.5mm headphone audio, official Apple activation, and the native on-device `yigitzra1n.app`. All patches are baked straight into the RootFS and kernelcache during image preparation, so you set it up like a regular iPhone.

## What's New in v4.0

- **Full Cellular Voice Calls, SMS, 4G/LTE & Personal Hotspot (`libn71m_bbvoice.dylib`):** Hybrid `Mav13` (`D20` voice/SMS + `J128` LTE bearer) capabilities patch in `CommCenter` plus clean iOS 16.7.16 carrier bundle integration — making cellular calls, SMS, 4G/LTE mobile data, and Personal Hotspot work together natively.
- **4-Mic Call Audio & VoiceProcessorV4 Gain Fix (`libn71m_vpfix.dylib`):** Enables native `VoiceProcessorV4` 4-microphone beamforming, proper uplink gain, and echo cancellation in `mediaserverd` with `d20-*` VPV4/AU tunings so callers hear you clearly without holding the mic to your mouth.
- **Built-In Mic Siri & Keyboard Dictation Fix (`VirtualAudio.plugin`):** Single-instruction `VirtualAudio` patch enabling `CS42L71` codec microphone power (`'iend'`) for `VirtualAudioDevice_SpeechDetection` (`vspd`), fixing built-in mic Siri and Keyboard Dictation with zero idle battery drain.
- **2 GB RAM Jetsam Stability Tuning:** Raises overly tight per-process Jetsam limits (`TrustedPeersHelper`, lock screen poster extensions, `accessoryupdaterd`, `CommCenter`, `mediaserverd`, `corespeechd`) to eliminate repeated background/lock-screen kills.
- **v3 -> v4 OTA Upgrade Protection & Live Device Tab:** `yigitzra1n.app` now verifies binary-level patch state on disk, requires updating/restarting the app before applying newer OTA patch actions, and includes a dedicated **Device** tab with live IOKit battery health, cycle count, temperature, and power rail telemetry.
- **Full Sileo App & ElleKit Tweak Support (`DPkg::Post-Invoke`):** Automatically fixes FAT / non-adhoc / missing-DER-entitlement Sileo apps (such as Filza) and tweak `.dylib`s on install, registers them via `uicache`, and activates ElleKit tweak injection automatically.

## What works

- **Real Secure Enclave (SEP):** Passcode, Keychain, App Store, iCloud, and official Apple services run on real SEP.
- **Full Cellular (Baseband):** Voice calls (with 4-mic VoiceProcessorV4 echo cancellation), SMS, 4G/LTE mobile data, Personal Hotspot, call forwarding/waiting, and official Apple activation all work.
- **Siri & Keyboard Dictation:** Works on both built-in microphones and Bluetooth/AirPods.
- **Real PMU & Hardware RTC (`AppleD2255PMU`):** ~3x faster boot, clean shutdown without `Halt/Restart Timed Out` panics, accurate hardware clock from boot, and ThermalMonitor throttling relief.
- **Native `yigitzra1n.app`:** On-device Dynamic Island, Always On Display (with LCD Flipbook fix), Photos & persistent `.tendies` wallpaper collections, live hardware & battery health panel, OTA system patches, automatic self-updates, and two-way chat with the developer.
- **Hardware & Apps:** Wi-Fi, Bluetooth, 3.5mm headphone jack, camera, display, touch, speaker, microphones, Taptic Engine, battery percentage/charging, location services, and `Health.app` all work.
- **Pre-installed offline:** `yigitzra1n.app`, Sileo, OpenSSH, and all system patches are embedded during setup.

## What doesn't work & known issues

- **No untethered boot:** yigitzra1n is tethered. Every time the phone fully powers off, you need to boot it from your Mac or Linux PC using the desktop app or `yigitzra1n boot`.
- **4.7-inch iPhone 6s only:** iPhone 6s Plus and iPhone SE (1st gen) are not supported.
- **Touch ID does not work.**

## Requirements

- **Computer:**
  - **macOS:** Any Apple Silicon or Intel Mac with Xcode Command Line Tools (`xcode-select --install`) and Homebrew (or install the required CLI tools manually).
  - **Linux (`x86_64`):** Ubuntu 24.04+ / 26.04 (or Debian-based distro with `glibc >= 2.38`), `usbmuxd`, and the packages listed below.
- **Cable:** Use a USB-A to Lightning cable. Direct USB-C to Lightning cables often cause issues during A9 DFU.
- **Device version:** Your iPhone 6s must be on **stock iOS 15.8.8** before installing. If you're currently on yigitzra1n 1.25, restore back to 15.8.8 first.
- **Storage:** At least 30 GB of free disk space.
- **Backup:** Installation wipes all data on the device. Back up anything important — you can restore your backup once you're on iOS 16.

## Installation Guide

### 1. Prepare your environment

Download the latest **`yigitzra1n-v4.0.zip`** from [GitHub Releases](https://github.com/yigitocak0-sys/yigitzra1n/releases) (contains both the macOS & Linux desktop apps and the CLI), or clone the repository:

**macOS:**
```bash
git clone https://github.com/yigitocak0-sys/yigitzra1n.git
cd yigitzra1n
xattr -dr com.apple.quarantine .
brew install libirecovery libimobiledevice libusbmuxd zstd
brew install hudochenkov/sshpass/sshpass
./yigitzra1n.sh doctor
```
- **Desktop GUI (macOS):** Open **`yigitzra1n.app`** (after `xattr -dr com.apple.quarantine .`). On first launch it installs itself into `~/Library/Application Support/yigitzra1n` and creates a shortcut at `/Applications/yigitzra1n.app`. Missing Homebrew and required formulas are also offered for automatic installation on first `prepare` / `install`.

**Linux (`x86_64`, Ubuntu/Debian/Mint, Arch, Fedora):**
Missing packages (`apt`, `pacman`, `dnf`) and non-root USB `udev` rules (`/etc/udev/rules.d/99-yigitzra1n.rules`) are installed automatically on first `prepare` / `install` / `boot`. If you prefer installing them manually:
```bash
git clone https://github.com/yigitocak0-sys/yigitzra1n.git
cd yigitzra1n
sudo apt update && sudo apt install -y \
  curl tar unzip binutils python3 python3-venv clang lld llvm zstd \
  libimobiledevice-utils libusbmuxd-tools usbmuxd libirecovery-1.0-dev \
  irecovery sshpass hfsprogs libusb-1.0-0-dev libssl-dev \
  zlib1g-dev libjson-c5 libplist-2.0-4 libwebkit2gtk-4.1-0 zenity
sudo apt install -y 7zip || sudo apt install -y p7zip-full
./yigitzra1n.sh doctor
```
- **Desktop GUI (Linux):** Run **`./yigitzra1n-gui`**. On first launch it installs itself into `~/.local/share/yigitzra1n` and registers an application menu entry (`yigitzra1n`).

To allow non-root USB access in DFU, Recovery, and PongoOS modes on Linux, add a one-time `udev` rule:
```bash
sudo tee /etc/udev/rules.d/99-yigitzra1n.rules >/dev/null <<'EOF'
SUBSYSTEM=="usb", ATTR{idVendor}=="05ac", ATTR{idProduct}=="1227", MODE="0666"
SUBSYSTEM=="usb", ATTR{idVendor}=="05ac", ATTR{idProduct}=="1281", MODE="0666"
SUBSYSTEM=="usb", ATTR{idVendor}=="05ac", ATTR{idProduct}=="4141", MODE="0666"
EOF
sudo udevadm control --reload-rules && sudo udevadm trigger
```

> On first run, `./yigitzra1n.sh` also installs a global `yigitzra1n` command, so you can run `yigitzra1n boot` from anywhere later.

### 2. Build the system image (`prepare`)

Click **Run Prepare** in the desktop app, or run:

```bash
./yigitzra1n.sh prepare
```

This downloads the 3 stock Apple IPSWs (or reuses them if you already placed them in `ipsw/`), compiles the helper binaries, and builds the patched iOS 16.7.16 RootFS. On macOS it asks for `sudo` once for RootFS mounting; on Linux it builds the APFS RootFS completely in user-space without `sudo`.

### 3. Install to the device (`install`)

Make sure your phone is on iOS 15.8.8, plug it in, and click **Start Install** in the desktop app or run:

```bash
./yigitzra1n.sh install
```

The tool walks you through 3 short guided DFU steps:
1. **STEP 1/3:** Captures your device-specific SHC block.
2. **STEP 2/3:** Flashes hybrid iOS 16.7.16, real SEP, and baseband to NAND.
3. **STEP 3/3:** Saves your device-specific `pteblock` for future boots.

> If DFU gets stuck on `Checkmate?` or `Sending pongo image` for more than 5 seconds, unplug the Lightning cable for 1 second and plug it back in.

When installation finishes, hit `Enter` at **"Boot into iOS 16.7.16 now?"**. Once it boots, go through the normal iOS setup screen and activate with Apple like any regular iPhone.

### 4. Booting after a shutdown (`boot`)

Whenever the phone powers off completely, put it into DFU mode and click **Boot iOS 16** in the desktop app or run:

```bash
./yigitzra1n.sh boot
```

- Clean logo boot (no verbose kernel text) is the default.
- Show verbose kernel boot text: `./yigitzra1n.sh boot --verbose`
- Boot with a read-only sealed SSV snapshot: `./yigitzra1n.sh boot --sealed-ssv`

### Upgrading an existing v2.x device (`patch` & `install-app`)

If you already installed yigitzra1n v2.0–v2.3.1, you don't need to wipe or reinstall to get all v3.0 system patches (`AppleD2255PMU` + Site5 kernel fix, ThermalMonitor relief, Sileo/`dpkg` + `libkrw0-tfp0`, updated launcher, and the new Photos wallpaper fix) or the updated `yigitzra1n.app`. Update the tool, plug in your booted iOS 16 iPhone 6s over USB, and run:

```bash
./yigitzra1n.sh update
./yigitzra1n.sh patch
./yigitzra1n.sh install-app
```

- `patch` checks `/usr/local/share/yigitzra1n/patches.json` on the phone and selectively updates only outdated/missing patch components over USB SSH (keeping Preboot and `.orig` backups). Pass `--force` to reapply all components, `--rebuild` to force a fresh local rebuild, or `--restore` to revert backups.
- `install-app` installs or updates `yigitzra1n.app`, `libyigitzra1n_sb.dylib` (weak-injected into SpringBoard with backup), `ios16_sshd_launcher` v7, host-synced anonymous message ID, and ThermalMonitor relief.

## Other Commands

- `./yigitzra1n.sh patch` — Version-gated USB SSH patcher (PMU/Site5 kernel, DeviceTree, Thermal, Sileo/dpkg, launcher & Photos wallpaper fix; `--force`, `--rebuild`, `--restore`).
- `./yigitzra1n.sh install-app` — Install or update `yigitzra1n.app` and the SpringBoard companion tweak over USB SSH.
- `./yigitzra1n.sh export-block` — Back up your device-specific boot block *(recommended)*.
- `./yigitzra1n.sh import-block <file.bin>` — Restore a backed-up boot block.
- `./yigitzra1n.sh sideload <app.ipa>` — Sideload `.ipa` files directly over USB (`--list`, `--uninstall <id>`).
- `./yigitzra1n.sh panic-check` / `panic-send` — Pull device panic logs to your computer or send them to the developer.
- `./yigitzra1n.sh ssh-ramdisk` — Boot the maintenance SSH RamDisk (`root@127.0.0.1 -p 2222`, password: `alpine`).
- `./yigitzra1n.sh message "your message" [--name handle]` — Send a message or bug report directly to the developer (`messages` opens your full chat thread).
- `./yigitzra1n.sh clean` — Deletes `build/` on your computer (keeps your IPSWs and doesn't touch the phone).

## Returning to Stock iOS 15.8.8

Restoring straight to 15.8.8 in Finder/iTunes while iOS 16 is installed will fail with **Error 9**. Reset the APFS container first:

```bash
./yigitzra1n.sh uninstall
```

Once it finishes and reboots into Recovery mode, restore stock iOS 15.8.8 cleanly using Finder/iTunes (`Option + Restore`) or `idevicerestore`.

## Disclaimer & Contact

Use at your own risk — always back up your data first.

- **Instagram:** `@ygtxzra1n`
- **X (Twitter):** `@springboard_app`

## Credits & Special Thanks

This project didn't happen in isolation — huge thanks to the researchers, developers, and testers behind the exploits, tools, and testing work:

- **Yusuf Aker** ([TikTok: @yusuftech.ipsw](https://www.tiktok.com/@yusuftech.ipsw)) — Thanks for testing on a real Samsung A9 device, dumping logs/keys, and directly pushing Samsung A9 support forward.
- **drift0x / plusra1n** ([GitHub: drift0x/plusra1n](https://github.com/drift0x/plusra1n)) — Thanks for the `AppleD2255PMU` kernel transplant reference.
- **checkm8 BootROM Exploit:** [axi0mX](https://github.com/axi0mX)
- **blackbird SEPROM Exploit:** Pangu Team & [littlelailo](https://github.com/littlelailo)
- **PongoOS & checkra1n:** checkra1n team
- **turdus_merula / SEP racer / KPF:** `sep.lol` (`kok3shidoll`, `Clarity`, `Mineek`, and contributors)
- **Device & Patch Tools:** `libimobiledevice` (`idevicerestore`, `libirecovery`, `libtatsu`), `img4`, `iBootpatch2`, `Kernel64Patcher`
- **Bootstrap & Package Manager:** Procursus & Sileo

---

<a id="türkçe"></a>
# Türkçe

**iPhone 6s için iOS 16.7.16 — Sesli Arama, SMS, 4G/LTE & Kişisel Erişim Noktası, Dahili Mikrofonla Siri & Dikte, 2 GB RAM Jetsam İyileştirmesi, Gerçek SEP, AppleD2255PMU ve Cihaz İçi `yigitzra1n.app`**

yigitzra1n v4.0, resmi olarak iOS 15'te kalan 4.7 inç iPhone 6s cihazınıza iOS 16.7.16 kurup tethered şekilde açmanızı sağlayan açık kaynaklı bir araçtır.

Hem **macOS (Apple Silicon & Intel)** hem de **Linux (`x86_64`)** üzerinde, tam terminal CLI deneyiminin yanında birebir aynı yerel masaüstü uygulamasıyla (`yigitzra1n.app` / `yigitzra1n-gui`) çalışır. Gerçek SEP, gerçek `AppleD2255PMU`, çalışan sesli arama, SMS, 4G/LTE mobil veri ve Kişisel Erişim Noktası, dahili mikrofonla çalışan Siri ve Klavye Dikte, 3.5 mm kulaklık çıkışı, resmi Apple aktivasyonu ve yerel `yigitzra1n.app` uygulaması gelir. Tüm yamalar daha imaj hazırlanırken RootFS ve çekirdeğe baştan gömülü şekilde gelir; telefonu sıradan bir iPhone gibi kurarsınız.

## v4.0 ile Neler Yeni?

- **Tam Hücresel Sesli Arama, SMS, 4G/LTE ve Kişisel Erişim Noktası (`libn71m_bbvoice.dylib`):** `CommCenter` içinde hibrit `Mav13` (`D20` ses/SMS + `J128` LTE taşıyıcı) yetenek yaması ve temiz iOS 16.7.16 operatör paketi entegrasyonu sayesinde arama, SMS, 4G/LTE internet ve Kişisel Erişim Noktası bir arada doğal şekilde çalışır.
- **4 Mikrofonlu Arama Sesi ve VoiceProcessorV4 Kazanç Düzeltmesi (`libn71m_vpfix.dylib`):** `mediaserverd` içinde `VoiceProcessorV4` ve `d20-*` VPV4/AU tuning dosyalarını etkinleştirerek normal konuşma mesafesinde net mikrofon kazancı ve yankı engelleme sağlar.
- **Dahili Mikrofonla Siri ve Klavye Dikte Düzeltmesi (`VirtualAudio.plugin`):** Tek komutluk `VirtualAudio` yamasıyla `CS42L71` kodek mikrofon gücünü (`'iend'`) `vspd` (SpeechDetection) yolunda da etkinleştirir; boşta sıfır pil tüketimiyle dahili mikrofonda Siri ve Klavye Dikte çalışır.
- **2 GB RAM Jetsam Stabilite Ayarı:** `TrustedPeersHelper`, kilit ekranı duvar kağıdı eklentileri, `accessoryupdaterd`, `CommCenter`, `mediaserverd` ve `corespeechd` için dar `per-process-limit` eşiklerini yükselterek gereksiz sonlandırmaları önler.
- **v3 -> v4 OTA Yükseltme Koruması ve Canlı Cihaz/Pil Sekmesi:** `yigitzra1n.app` diskteki gerçek yama durumunu doğrular, yeni OTA aksiyonlarından önce uygulamanın güncellenip yeniden başlatılmasını zorunlu kılar ve ayrı **Device** sekmesinde canlı IOKit batarya sağlığı, döngü sayısı, sıcaklık ve voltaj/akım bilgilerini gösterir.
- **Tam Sileo Uygulama ve ElleKit Tweak Desteği (`DPkg::Post-Invoke`):** Sileo'dan kurulan Filza gibi uygulamaların ve tweak `.dylib`'lerinin FAT / non-adhoc / DER entitlement sorunlarını kurulum anında otomatik düzeltir, `uicache` ile kaydeder ve ElleKit enjeksiyonunu otomatik etkinleştirir.

## Ne çalışıyor?

- **Gerçek Secure Enclave (SEP):** Parola, Keychain, App Store, iCloud ve resmi Apple servisleri gerçek SEP ile çalışıyor.
- **Tam Hücresel (Baseband):** Sesli arama (4 mikrofonlu VoiceProcessorV4 yankı engelleme ile), SMS, 4G/LTE mobil veri, Kişisel Erişim Noktası, arama bekletme/yönlendirme ve resmi Apple aktivasyonu çalışıyor.
- **Siri ve Klavye Dikte:** Hem dahili mikrofonlarda hem AirPods/Bluetooth kulaklıklarda çalışıyor.
- **Gerçek PMU ve Donanımsal RTC (`AppleD2255PMU`):** ~3 kat daha hızlı açılış, `Halt/Restart Timed Out` paniği olmadan temiz kapanma, açılıştan itibaren doğru donanım saati ve termal kısma düzeltmesi.
- **Yerel `yigitzra1n.app`:** Cihaz içi Dinamik Ada, Hep Açık Ekran (LCD Flipbook yaması), Fotoğraflar ve kalıcı `.tendies` duvar kağıdı koleksiyonları, canlı donanım ve pil sağlığı paneli, cihaz içi OTA yamaları, otomatik uygulama güncellemesi ve geliştiriciyle iki yönlü sohbet.
- **Donanım ve Uygulamalar:** Wi-Fi, Bluetooth, 3.5 mm kulaklık jakı, kamera, ekran, dokunmatik, hoparlör, mikrofonlar, Taptic Engine, pil yüzdesi/şarj, konum servisleri ve Sağlık (`Health.app`) çalışıyor.
- **Offline gömülü gelenler:** `yigitzra1n.app`, Sileo, OpenSSH ve tüm sistem yamaları kurulum imajına baştan işleniyor.

## Çalışmayanlar ve bilinen sorunlar

- **Bilgisayarsız boot yok:** yigitzra1n tethered çalışır. Telefon tamamen kapanıp açıldığında Mac veya Linux bilgisayarınızdan masaüstü uygulaması ya da `yigitzra1n boot` ile açmanız gerekir.
- **Sadece 4.7 inç iPhone 6s:** iPhone 6s Plus ve iPhone SE (1. nesil) desteklenmiyor.
- **Touch ID çalışmıyor.**

## Gereksinimler

- **Bilgisayar:**
  - **macOS:** Apple Silicon veya Intel bir Mac, Xcode Command Line Tools (`xcode-select --install`) ve Homebrew (veya gerekli paketleri elle kurabilirsiniz).
  - **Linux (`x86_64`):** Ubuntu 24.04+ / 26.04 (veya `glibc >= 2.38` tabanlı Debian dağıtımı), `usbmuxd` ve aşağıdaki paketler.
- **Kablo:** USB-A -> Lightning kablo kullanın. Doğrudan USB-C -> Lightning kablolar A9 DFU aşamasında sıkça sorun çıkarıyor.
- **Cihaz sürümü:** iPhone 6s kurulumdan önce mutlaka **stok iOS 15.8.8** sürümünde olmalı. Eğer yigitzra1n 1.25 kullanıyorsanız önce cihazı 15.8.8'e geri düşürün.
- **Disk:** En az 30 GB boş alan.
- **Yedek:** Kurulum sırasında cihazdaki tüm veriler silinir. Önemli verilerinizi yedekleyin; iOS 16 açıldıktan sonra yedeğinizi geri kurabilirsiniz.

## Kurulum Rehberi

### 1. Ortamı hazırlayın

[GitHub Releases](https://github.com/yigitocak0-sys/yigitzra1n/releases) sayfasından hem macOS hem Linux uygulamasını içeren **`yigitzra1n-v4.0.zip`** paketini indirin veya depoyu klonlayın:

**macOS:**
```bash
git clone https://github.com/yigitocak0-sys/yigitzra1n.git
cd yigitzra1n
xattr -dr com.apple.quarantine .
brew install libirecovery libimobiledevice libusbmuxd zstd
brew install hudochenkov/sshpass/sshpass
./yigitzra1n.sh doctor
```
- **Masaüstü GUI (macOS):** `xattr -dr com.apple.quarantine .` sonrası **`yigitzra1n.app`** uygulamasına çift tıklayın. İlk açılışta kendini `~/Library/Application Support/yigitzra1n` içine kurar ve `/Applications/yigitzra1n.app` kısayolunu ekler. Eksik Homebrew ve gerekli paketler de ilk `prepare` / `install` sırasında otomatik kurulum olarak sunulur.

**Linux (`x86_64`, Ubuntu/Debian/Mint, Arch, Fedora):**
Eksik paketler (`apt`, `pacman`, `dnf`) ve `sudo`'suz USB erişimi için `udev` kuralları (`/etc/udev/rules.d/99-yigitzra1n.rules`) ilk `prepare` / `install` / `boot` sırasında otomatik kurulur. Elle kurmak isterseniz:
```bash
git clone https://github.com/yigitocak0-sys/yigitzra1n.git
cd yigitzra1n
sudo apt update && sudo apt install -y \
  curl tar unzip binutils python3 python3-venv clang lld llvm zstd \
  libimobiledevice-utils libusbmuxd-tools usbmuxd libirecovery-1.0-dev \
  irecovery sshpass hfsprogs libusb-1.0-0-dev libssl-dev \
  zlib1g-dev libjson-c5 libplist-2.0-4 libwebkit2gtk-4.1-0 zenity
sudo apt install -y 7zip || sudo apt install -y p7zip-full
./yigitzra1n.sh doctor
```
- **Masaüstü GUI (Linux):** **`./yigitzra1n-gui`** dosyasını çalıştırın. İlk açılışta kendini `~/.local/share/yigitzra1n` içine kurar ve uygulama menüsüne (`yigitzra1n`) ekler.

Linux'ta DFU, Recovery ve PongoOS modlarına `sudo` olmadan USB erişimi için tek seferlik `udev` kuralı ekleyin:
```bash
sudo tee /etc/udev/rules.d/99-yigitzra1n.rules >/dev/null <<'EOF'
SUBSYSTEM=="usb", ATTR{idVendor}=="05ac", ATTR{idProduct}=="1227", MODE="0666"
SUBSYSTEM=="usb", ATTR{idVendor}=="05ac", ATTR{idProduct}=="1281", MODE="0666"
SUBSYSTEM=="usb", ATTR{idVendor}=="05ac", ATTR{idProduct}=="4141", MODE="0666"
EOF
sudo udevadm control --reload-rules && sudo udevadm trigger
```

> `./yigitzra1n.sh` ilk çalıştırmada sisteme global `yigitzra1n` komutunu da ekler. Sonrasında istediğiniz klasörden doğrudan `yigitzra1n boot` yazabilirsiniz.

### 2. Sistem imajını hazırlayın (`prepare`)

Masaüstü uygulamasında **Run Prepare** butonuna basın veya terminalden çalıştırın:

```bash
./yigitzra1n.sh prepare
```

Bu adım 3 stok Apple IPSW dosyasını indirir (önceden `ipsw/` içine koyduysanız tekrar indirmez), gerekli araçları derler ve iOS 16.7.16 RootFS'ini tüm yamalarla birlikte hazırlar. macOS'ta RootFS bağlama için bir kez `sudo` ister; Linux'ta APFS RootFS tamamen kullanıcı alanında `sudo` istemeden oluşturulur.

### 3. Cihaza kurun (`install`)

Telefonun iOS 15.8.8'de olduğundan emin olun, kablo ile bağlayın ve masaüstü uygulamasında **Start Install** diyerek veya terminalden başlatın:

```bash
./yigitzra1n.sh install
```

Araç sizi ekrandaki geri sayımla 3 kısa DFU adımından geçirir:
1. **STEP 1/3:** Cihazınıza özel SHC bloğunu alır.
2. **STEP 2/3:** Yamalı iOS 16.7.16'yı, gerçek SEP'i ve baseband'ı NAND'a yazar.
3. **STEP 3/3:** Sonraki açılışlar için cihazınıza özel `pteblock` dosyasını kaydeder.

> DFU aşamasında `Checkmate?` veya `Sending pongo image` yazısında 5 saniyeden fazla takılırsa kabloyu 1 saniyeliğine çıkarıp geri takın.

Kurulum bitince **"Boot into iOS 16.7.16 now?"** sorusuna `Enter` deyin. Telefon açıldığında normal bir iPhone gibi kurulum ekranını geçip Apple aktivasyonunu yapın.

### 4. Telefon kapanınca tekrar açma (`boot`)

Telefon tamamen kapandığında DFU moduna alıp masaüstü uygulamasında **Boot iOS 16** butonuna basın veya şu komutu çalıştırın:

```bash
./yigitzra1n.sh boot
```

- Varsayılan açılış temiz logolu / sessiz moddadır (kernel yazıları gizli).
- Açılıştaki sistem yazılarını görmek için: `./yigitzra1n.sh boot --verbose`
- Salt-okunur mühürlü SSV ile açmak için: `./yigitzra1n.sh boot --sealed-ssv`

### Mevcut v2.x kurulumunu yükseltme (`patch` & `install-app`)

Telefonunuzda zaten yigitzra1n v2.0–v2.3.1 kuruluysa güncel tüm v3.0 sistem yamalarını (`AppleD2255PMU` + Site5 çekirdek düzeltmesi, termal kısma, Sileo/`dpkg` + `libkrw0-tfp0`, güncel launcher ve yeni Fotoğraflar duvar kağıdı düzeltmesi) ve `yigitzra1n.app` uygulamasını almak için sıfırdan kurulum yapmanıza gerek yok. Aracı güncelleyip açık iOS 16 cihazınızı USB ile bağlayın ve çalıştırın:

```bash
./yigitzra1n.sh update
./yigitzra1n.sh patch
./yigitzra1n.sh install-app
```

- `patch` cihazdaki `/usr/local/share/yigitzra1n/patches.json` dosyasını kontrol eder ve yalnızca sürümü eski veya eksik yamaları USB SSH üzerinden günceller (Preboot ve `.orig` yedeklerini koruyarak). Tüm yamaları zorla yeniden uygulamak için `--force`, yerel imajı baştan derlemek için `--rebuild`, yedeklere dönmek için `--restore` kullanabilirsiniz.
- `install-app` `yigitzra1n.app` uygulamasını, `libyigitzra1n_sb.dylib` yamasını (SpringBoard weak injection + yedek), `ios16_sshd_launcher` v7'yi, bilgisayar ile eşitlenmiş anonim mesaj kimliğini ve termal düzeltmeyi tek komutla kurar/günceller.

## Diğer Komutlar

- `./yigitzra1n.sh patch` — Sürüm takipli USB SSH yamacı (PMU/Site5 çekirdek, DeviceTree, termal, Sileo/dpkg, launcher ve Fotoğraflar duvar kağıdı düzeltmesi; `--force`, `--rebuild`, `--restore`).
- `./yigitzra1n.sh install-app` — Mevcut iOS 16 cihazına USB SSH üzerinden `yigitzra1n.app` ve SpringBoard yamasını kurar/günceller.
- `./yigitzra1n.sh export-block` — Cihazınıza özel boot bloğunu yedekler *(yedeğini almanız iyi olur)*.
- `./yigitzra1n.sh import-block <dosya.bin>` — Yedeklediğiniz boot bloğunu geri yükler.
- `./yigitzra1n.sh sideload <uygulama.ipa>` — USB üzerinden doğrudan `.ipa` kurar (`--list`, `--uninstall <id>`).
- `./yigitzra1n.sh panic-check` / `panic-send` — Cihazdaki panic loglarını bilgisayarınıza çeker veya geliştiriciye gönderir.
- `./yigitzra1n.sh ssh-ramdisk` — Kurtarma amaçlı SSH RamDisk açar (`root@127.0.0.1 -p 2222`, şifre: `alpine`).
- `./yigitzra1n.sh message "mesajınız" [--name ad]` — Doğrudan geliştiriciye mesaj / hata bildirimi yollar (`messages` tüm sohbet geçmişini gösterir).
- `./yigitzra1n.sh clean` — Bilgisayarınızdaki `build/` klasörünü temizler (IPSW'lere ve telefona dokunmaz).

## iOS 15.8.8'e Geri Dönüş

iOS 16 kurulu haldeyken doğrudan Finder/iTunes ile 15.8.8 yüklemeye çalışırsanız **Error 9** alırsınız. Önce APFS konteynerini sıfırlamanız gerekir:

```bash
./yigitzra1n.sh uninstall
```

İşlem bitip telefon Recovery moduna düştüğünde Finder/iTunes (`Option + Restore`) veya `idevicerestore` ile stok iOS 15.8.8 IPSW'sini temizce geri yükleyebilirsiniz.

## Sorumluluk Reddi & İletişim

Tüm sorumluluk kullanıcıya aittir; işleme başlamadan önce verilerinizi yedekleyin.

- **Instagram:** `@ygtxzra1n`
- **X (Twitter):** `@springboard_app`

## Teşekkürler

Bu proje tek başına çıkmadı; arka plandaki açıkları, araçları ve test yükünü sırtlayan insanlara kocaman teşekkürler:

- **Yusuf Aker** ([TikTok: @yusuftech.ipsw](https://www.tiktok.com/@yusuftech.ipsw)) — Sabırla gerçek Samsung A9 cihazında test yaptığı, log/anahtar çıkarıp Samsung desteğinin ilerlemesine doğrudan omuz verdiği için teşekkürler.
- **drift0x / plusra1n** ([GitHub: drift0x/plusra1n](https://github.com/drift0x/plusra1n)) — `AppleD2255PMU` çekirdek nakli referansı için teşekkürler.
- **checkm8 BootROM Açığı:** [axi0mX](https://github.com/axi0mX)
- **blackbird SEPROM Açığı:** Pangu Team & [littlelailo](https://github.com/littlelailo)
- **PongoOS & checkra1n:** checkra1n ekibi
- **turdus_merula / SEP racer / KPF:** `sep.lol` (`kok3shidoll`, `Clarity`, `Mineek` ve emeği geçenler)
- **Cihaz ve Yama Araçları:** `libimobiledevice` (`idevicerestore`, `libirecovery`, `libtatsu`), `img4`, `iBootpatch2`, `Kernel64Patcher`
- **Bootstrap & Paket Yöneticisi:** Procursus & Sileo
