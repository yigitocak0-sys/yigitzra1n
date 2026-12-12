# yigitzra1n v4.0

**iOS 16.7.16 for iPhone 6s — macOS & Linux (`x86_64`) Desktop App + CLI, Baseband.**

> [English](#whats-new-in-v40) · [Türkçe](#türkçe)

I built yigitzra1n to install and tethered-boot iOS 16.7.16 on the 4.7-inch iPhone 6s, which Apple dropped after iOS 15.

It runs on macOS (Apple Silicon and Intel, macOS 11+) and Linux (`x86_64`), with both a desktop app and a terminal CLI. I bake all the patches into the system image while you prepare it, so once the phone boots, you set it up and activate it just like a regular iPhone.

## What's new in v4.0

- With the yigitzra1n 4.0 patches, cellular calls, SMS, 4G/LTE mobile data, and Personal Hotspot all work together natively.
- I fixed the call microphone volume and echo cancellation, so people can hear you clearly at normal distance instead of having to talk right into the mic.
- I fixed Siri and Keyboard Dictation on the built-in microphones. AirPods already worked before, and now the phone's own mics work too.
- I tuned the 2 GB RAM memory limits so lock screen extensions and background system services stop getting killed randomly.
- I automated signing and setup for Sileo apps and ElleKit tweaks, so apps like Filza and your tweaks install and open properly.
- I redesigned both the on-device `yigitzra1n.app` and the desktop app, added a new **Device** tab for live battery health and hardware info, and made upgrading from v3 to v4 safer.

## What works

- Real Secure Enclave: passcode, Keychain, iCloud, App Store, and official Apple activation.
- Full cellular: voice calls, SMS, 4G/LTE mobile data, Personal Hotspot, call waiting, and call forwarding.
- Siri and Keyboard Dictation on both the built-in microphones and Bluetooth/AirPods.
- Fast boot, clean shutdown without panics, accurate hardware clock, and a fix for thermal throttling.
- Wi-Fi, Bluetooth, 3.5mm headphone jack, camera, display, touch, speakers, microphones, Taptic Engine, battery charging and percentage, location services, and the Health app.
- My on-device `yigitzra1n.app` (Dynamic Island, Always On Display, Photos and persistent wallpapers, live battery/device stats, OTA updates, and a built-in chat with me), plus Sileo and OpenSSH pre-installed.

## What doesn't work

- No untethered boot. Every time the phone powers off completely, you need to boot it from your Mac or Linux PC.
- Only the 4.7-inch iPhone 6s is supported right now. iPhone 6s Plus and iPhone SE (1st gen) are not supported.
- Touch ID does not work.

## Before you start

- **macOS:** Any Apple Silicon or Intel Mac on macOS 11+ with Xcode Command Line Tools (`xcode-select --install`). You don't need Homebrew anymore; I bundle the required tools inside the release.
- **Linux (`x86_64`):** Ubuntu 24.04+ / 26.04 (or a Debian/Arch/Fedora distro with `glibc >= 2.38`). Missing packages and USB permissions are installed automatically on first run.
- **Cable:** Use a USB-A to Lightning cable. Direct USB-C to Lightning cables often get stuck during A9 DFU.
- **iOS version:** Your iPhone 6s must be on stock **iOS 15.8.8** before installing. If you're on yigitzra1n 1.25, restore back to 15.8.8 first.
- **Storage:** At least 30 GB of free space.
- **Backup:** Installing wipes the phone. Back up your data first so you can restore it once iOS 16 boots.

## How to install

### 1. Download and open

Grab **`yigitzra1n-v4.0.zip`** from [GitHub Releases](https://github.com/yigitocak0-sys/yigitzra1n/releases) (includes both the macOS and Linux desktop apps plus the CLI), or clone the repo:

**macOS:**
```bash
git clone https://github.com/yigitocak0-sys/yigitzra1n.git
cd yigitzra1n
xattr -dr com.apple.quarantine .
./yigitzra1n.sh doctor
```
If you prefer the GUI, run `xattr -dr com.apple.quarantine .` on the extracted folder and open **`yigitzra1n.app`**. On first launch it copies itself to `~/Library/Application Support/yigitzra1n` and creates a shortcut in `/Applications`.

**Linux (`x86_64`):**
Run **`./yigitzra1n-gui`** for the desktop app (it installs itself into `~/.local/share/yigitzra1n` and adds a menu entry), or use the CLI. Missing packages and USB `udev` rules are handled automatically, or you can install them manually on Ubuntu/Debian:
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

> On first run, `./yigitzra1n.sh` also adds a global `yigitzra1n` command, so you can run `yigitzra1n boot` from anywhere.

### 2. Prepare the image

Click **Prepare** in the desktop app, or run:

```bash
./yigitzra1n.sh prepare
```

This downloads the 3 stock Apple IPSWs (or reuses them if you already put them in `ipsw/`), builds the helper tools, and creates the patched iOS 16.7.16 image. On macOS it asks for `sudo` once to mount the image; on Linux it runs without `sudo`.

### 3. Install to your iPhone 6s

Make sure your phone is on iOS 15.8.8, plug it in, and click **Install** in the desktop app or run:

```bash
./yigitzra1n.sh install
```

Follow the 3 short DFU prompts on screen:
1. **STEP 1/3:** Captures your device-specific block.
2. **STEP 2/3:** Flashes iOS 16.7.16, real SEP, and baseband.
3. **STEP 3/3:** Saves your boot block for future boots.

> If DFU gets stuck on `Checkmate?` or `Sending pongo image` for more than 5 seconds, unplug the cable for 1 second and plug it back in.

When it finishes, press `Enter` to boot into iOS 16.7.16, then go through the normal iPhone setup screen.

### 4. Booting after a shutdown

Whenever the phone fully shuts down, put it into DFU mode and click **Boot** in the desktop app, or run:

```bash
./yigitzra1n.sh boot
```

- Clean logo boot is the default.
- Show verbose boot text: `./yigitzra1n.sh boot --verbose`
- Boot with a read-only sealed SSV snapshot: `./yigitzra1n.sh boot --sealed-ssv`

## Updating from an older version

If you're already on yigitzra1n v3.x, you don't need to wipe your phone. Open **`yigitzra1n.app`** on the phone, go to the **Updates** tab, update the app first, and apply the v4.0 patches. Once it finishes, reboot via DFU + **Boot** from your computer so the new patches take effect.

You can also update over USB from your computer (works for v2.x too):

```bash
./yigitzra1n.sh update
./yigitzra1n.sh patch
./yigitzra1n.sh install-app
```

## Other useful commands

- `./yigitzra1n.sh patch` — Apply or update system patches over USB (`--force`, `--rebuild`, `--restore`).
- `./yigitzra1n.sh install-app` — Install or update `yigitzra1n.app` over USB.
- `./yigitzra1n.sh export-block` — Back up your device boot block *(good idea to keep a copy)*.
- `./yigitzra1n.sh import-block <file.bin>` — Restore a saved boot block.
- `./yigitzra1n.sh sideload <app.ipa>` — Sideload `.ipa` files over USB (`--list`, `--uninstall <id>`).
- `./yigitzra1n.sh panic-check` / `panic-send` — Pull panic logs to your computer or send them to me.
- `./yigitzra1n.sh ssh-ramdisk` — Boot the recovery SSH RamDisk (`root@127.0.0.1 -p 2222`, password: `alpine`).
- `./yigitzra1n.sh message "your message" [--name handle]` — Send me a message or bug report directly (`messages` shows your chat history).
- `./yigitzra1n.sh clean` — Deletes the local `build/` folder (keeps your IPSWs and doesn't touch the phone).

## Going back to iOS 15.8.8

Restoring straight to 15.8.8 in Finder or iTunes while iOS 16 is installed fails with **Error 9**. Run this first to reset the partition:

```bash
./yigitzra1n.sh uninstall
```

When it drops into Recovery mode, restore stock iOS 15.8.8 cleanly using Finder/iTunes (`Option + Restore`) or `idevicerestore`.

## Note & Contact

Use this at your own risk and always back up your data first. If you run into a bug or want to reach me, you can message me directly from the app or find me here:

- **Instagram:** `@ygtxzra1n`
- **X (Twitter):** `@springboard_app`

## Credits

I didn't build all of this from scratch. Big thanks to everyone whose tools, exploits, and testing made it possible:

- **Yusuf Aker** ([TikTok: @yusuftech.ipsw](https://www.tiktok.com/@yusuftech.ipsw)) for testing on a real Samsung A9 device, dumping logs/keys, and helping get Samsung A9 working.
- **drift0x / plusra1n** ([GitHub: drift0x/plusra1n](https://github.com/drift0x/plusra1n)) for the PMU transplant reference.
- **checkm8:** [axi0mX](https://github.com/axi0mX)
- **blackbird:** Pangu Team & [littlelailo](https://github.com/littlelailo)
- **PongoOS & checkra1n:** checkra1n team
- **turdus_merula / SEP racer / KPF:** `sep.lol` (`kok3shidoll`, `Clarity`, `Mineek`, and contributors)
- **Tools:** `libimobiledevice` (`idevicerestore`, `libirecovery`, `libtatsu`), `img4`, `iBootpatch2`, `Kernel64Patcher`
- **Bootstrap & Package Manager:** Procursus & Sileo

---

<a id="türkçe"></a>
# Türkçe

**iPhone 6s için iOS 16.7.16 — macOS ve Linux (`x86_64`) Masaüstü Uygulaması + CLI, Baseband.**

iPhone 6s'e Apple'ın iOS 15'ten sonra desteğini kestiği iOS 16.7.16'yı kurup tethered şekilde açabilmek için yigitzra1n'i yazdım.

Hem macOS (Apple Silicon ve Intel, macOS 11+) hem de Linux (`x86_64`) üzerinde çalışıyor; masaüstü uygulamasını da terminal komutlarını da kullanabilirsin. Tüm yamaları imajı hazırlarken sisteme baştan gömüyorum, telefon açıldığında normal bir iPhone gibi kurup geçiyorsun.

## v4.0 ile neler yeni?

- yigitzra1n 4.0 yamaları sayesinde arama, SMS, 4G/LTE internet ve Kişisel Erişim Noktası bir arada doğal şekilde çalışıyor.
- Aramalardaki kısık mikrofon sesini ve yankı sorununu çözdüm; artık mikrofonun dibine girmeden normal mesafeden rahatça konuşabiliyorsun.
- Dahili mikrofonla Siri ve Klavye Dikte sorununu düzelttim. Daha önce sadece AirPods ile çalışıyordu, artık telefonun kendi mikrofonuyla da çalışıyor.
- 2 GB RAM bellek limitlerini elden geçirdim; kilit ekranı ve arka plandaki sistem servisleri artık durduk yere kapanmıyor.
- Sileo'dan kurulan Filza gibi uygulamaların ve ElleKit tweak'lerinin imzalama ve kurulum sorunlarını otomatik hale getirdim; kurduğun gibi açılıp çalışıyorlar.
- Hem telefondaki `yigitzra1n.app` uygulamasının hem de masaüstü uygulamasının arayüzünü yeniledim. Canlı pil sağlığı ve donanım bilgilerini gösteren yeni bir **Device** sekmesi ekledim, v3'ten v4'e güncelleme sürecini de çok daha güvenli hale getirdim.

## Ne çalışıyor?

- Gerçek Secure Enclave: parola, Keychain, iCloud, App Store ve resmi Apple aktivasyonu.
- Tam hücresel: sesli arama, SMS, 4G/LTE mobil veri, Kişisel Erişim Noktası, arama bekletme ve yönlendirme.
- Hem dahili mikrofonlarda hem Bluetooth/AirPods ile Siri ve Klavye Dikte.
- Hızlı açılış, panik olmadan temiz kapanma, doğru donanım saati ve ısınma kaynaklı performans kısma düzeltmesi.
- Wi-Fi, Bluetooth, 3.5 mm kulaklık jakı, kamera, ekran, dokunmatik, hoparlör, mikrofonlar, Taptic Engine, pil yüzdesi/şarj, konum servisleri ve Sağlık uygulaması.
- Kendi yazdığım `yigitzra1n.app` (Dinamik Ada, Hep Açık Ekran, Fotoğraflar ve kalıcı duvar kağıtları, canlı pil/donanım bilgileri, cihaz içi güncelleme ve benimle doğrudan sohbet), ayrıca Sileo ve OpenSSH hazır kurulu geliyor.

## Ne çalışmıyor?

- Bilgisayarsız boot yok. Telefon tamamen kapandığında Mac veya Linux bilgisayarından açman gerekiyor.
- Şu an sadece 4.7 inç iPhone 6s destekliyorum. iPhone 6s Plus ve iPhone SE (1. nesil) desteklenmiyor.
- Touch ID çalışmıyor.

## Başlamadan önce

- **macOS:** macOS 11+ yüklü herhangi bir Apple Silicon veya Intel Mac ve Xcode Command Line Tools (`xcode-select --install`). Artık Homebrew kurmana gerek yok; gerekli araçları paketin içine koydum.
- **Linux (`x86_64`):** Ubuntu 24.04+ / 26.04 (veya `glibc >= 2.38` kullanan Debian/Arch/Fedora dağıtımı). Eksik paketleri ve USB izinlerini ilk çalıştırmada kendisi hallediyor.
- **Kablo:** USB-A -> Lightning kablo kullan. Doğrudan USB-C -> Lightning kablolar A9 DFU aşamasında sıkça takılıyor.
- **iOS sürümü:** Kurulumdan önce iPhone 6s mutlaka stok **iOS 15.8.8** sürümünde olmalı. yigitzra1n 1.25 kullanıyorsan önce 15.8.8'e dön.
- **Boş alan:** En az 30 GB boş disk alanı.
- **Yedek:** Kurulum telefonu sıfırlıyor. Önemli verilerini yedekle; iOS 16 açılınca yedeğini geri yükleyebilirsin.

## Kurulum

### 1. İndir ve aç

[GitHub Releases](https://github.com/yigitocak0-sys/yigitzra1n/releases) sayfasından hem macOS hem Linux uygulamasını içeren **`yigitzra1n-v4.0.zip`** dosyasını indir veya repoyu klonla:

**macOS:**
```bash
git clone https://github.com/yigitocak0-sys/yigitzra1n.git
cd yigitzra1n
xattr -dr com.apple.quarantine .
./yigitzra1n.sh doctor
```
Masaüstü uygulamasını kullanacaksan çıkardığın klasörde `xattr -dr com.apple.quarantine .` çalıştırıp **`yigitzra1n.app`** uygulamasına çift tıkla. İlk açılışta kendini `~/Library/Application Support/yigitzra1n` içine kopyalayıp `/Applications` altına kısayol ekler.

**Linux (`x86_64`):**
Masaüstü uygulaması için **`./yigitzra1n-gui`** dosyasını çalıştır (kendini `~/.local/share/yigitzra1n` içine kurup uygulama menüsüne ekler) ya da doğrudan terminalden devam et. Eksik paketler ve USB `udev` kuralları otomatik kurulur; Ubuntu/Debian'da elle kurmak istersen:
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

> `./yigitzra1n.sh` ilk çalıştırmada sisteme global `yigitzra1n` komutunu da ekler; sonra istediğin klasörden `yigitzra1n boot` yazabilirsin.

### 2. Sistem imajını hazırla

Masaüstü uygulamasında **Prepare** butonuna bas veya terminalden çalıştır:

```bash
./yigitzra1n.sh prepare
```

3 stok Apple IPSW dosyasını indirir (önceden `ipsw/` klasörüne koyduysan tekrar indirmez), gerekli araçları derler ve yamalı iOS 16.7.16 imajını hazırlar. macOS'ta imajı bağlamak için bir kez `sudo` ister; Linux'ta `sudo` istemeden çalışır.

### 3. Cihaza kur

Telefon iOS 15.8.8'deyken kablo ile bağla ve masaüstü uygulamasında **Install** butonuna bas ya da terminalden çalıştır:

```bash
./yigitzra1n.sh install
```

Ekrandaki 3 kısa DFU adımını takip et:
1. **STEP 1/3:** Cihazına özel bloğu alır.
2. **STEP 2/3:** Yamalı iOS 16.7.16'yı, gerçek SEP'i ve baseband'ı kurar.
3. **STEP 3/3:** Sonraki açılışlar için boot bloğunu kaydeder.

> DFU aşamasında `Checkmate?` veya `Sending pongo image` yazısında 5 saniyeden fazla takılırsa kabloyu 1 saniyeliğine çıkarıp geri tak.

Kurulum bitince `Enter` tuşuna basıp iOS 16.7.16'yı aç, sonra normal bir iPhone gibi kurulum ekranını tamamla.

### 4. Telefon kapanınca tekrar açma

Telefon tamamen kapandığında DFU moduna alıp masaüstü uygulamasında **Boot** butonuna bas veya şunu çalıştır:

```bash
./yigitzra1n.sh boot
```

- Varsayılan açılış temiz logolu moddadır.
- Açılış yazılarını görmek için: `./yigitzra1n.sh boot --verbose`
- Salt-okunur mühürlü SSV ile açmak için: `./yigitzra1n.sh boot --sealed-ssv`

## Eski sürümden yükseltme

Zaten yigitzra1n v3.x kullanıyorsan telefonu sıfırlamana gerek yok. Telefondaki **`yigitzra1n.app`** içinde **Updates** sekmesine gir, önce uygulamayı güncelle, sonra v4.0 yamalarını uygula. Bitince yamaların devreye girmesi için bilgisayardan DFU + **Boot** ile telefonu yeniden başlat.

İstersen bilgisayardan USB üzerinden de güncelleyebilirsin (v2.x kurulumları da bu yolla geçebilir):

```bash
./yigitzra1n.sh update
./yigitzra1n.sh patch
./yigitzra1n.sh install-app
```

## Diğer işine yarayacak komutlar

- `./yigitzra1n.sh patch` — Sistem yamalarını USB üzerinden uygular veya günceller (`--force`, `--rebuild`, `--restore`).
- `./yigitzra1n.sh install-app` — `yigitzra1n.app` uygulamasını USB üzerinden kurar veya günceller.
- `./yigitzra1n.sh export-block` — Cihazına özel boot bloğunu yedekler *(bir kopyasını saklaman iyi olur)*.
- `./yigitzra1n.sh import-block <dosya.bin>` — Yedeklediğin boot bloğunu geri yükler.
- `./yigitzra1n.sh sideload <uygulama.ipa>` — USB üzerinden doğrudan `.ipa` kurar (`--list`, `--uninstall <id>`).
- `./yigitzra1n.sh panic-check` / `panic-send` — Panic loglarını bilgisayarına çeker veya doğrudan bana gönderir.
- `./yigitzra1n.sh ssh-ramdisk` — Kurtarma amaçlı SSH RamDisk açar (`root@127.0.0.1 -p 2222`, şifre: `alpine`).
- `./yigitzra1n.sh message "mesajın" [--name ad]` — Doğrudan bana mesaj veya hata bildirimi yollar (`messages` tüm sohbet geçmişini açar).
- `./yigitzra1n.sh clean` — Bilgisayarındaki `build/` klasörünü temizler (IPSW'lere ve telefona dokunmaz).

## iOS 15.8.8'e geri dönüş

iOS 16 kurulu haldeyken doğrudan Finder veya iTunes ile 15.8.8 yüklemeye kalkarsan **Error 9** alırsın. Önce bölümü sıfırla:

```bash
./yigitzra1n.sh uninstall
```

Telefon Recovery moduna düştüğünde Finder/iTunes (`Option + Restore`) veya `idevicerestore` ile stok iOS 15.8.8'i temizce geri yükleyebilirsin.

## Not & İletişim

Tüm sorumluluk sana ait; başlamadan önce mutlaka yedeğini al. Bir hataya denk gelirsen ya da sormak istediğin bir şey olursa doğrudan uygulamanın içindeki **Messages** kısmından ya da buradan bana ulaşabilirsin:

- **Instagram:** `@ygtxzra1n`
- **X (Twitter):** `@springboard_app`

## Teşekkürler

Bunun tamamını sıfırdan tek başıma yapmadım; arka plandaki araçları, açıkları ve test yükünü sırtlayan herkese çok teşekkürler:

- **Yusuf Aker** ([TikTok: @yusuftech.ipsw](https://www.tiktok.com/@yusuftech.ipsw)) — Gerçek Samsung A9 cihazında sabırla test yaptığı, log/anahtar çıkardığı ve Samsung A9 desteğinin oturmasına yardım ettiği için.
- **drift0x / plusra1n** ([GitHub: drift0x/plusra1n](https://github.com/drift0x/plusra1n)) — PMU nakli referansı için.
- **checkm8:** [axi0mX](https://github.com/axi0mX)
- **blackbird:** Pangu Team & [littlelailo](https://github.com/littlelailo)
- **PongoOS & checkra1n:** checkra1n ekibi
- **turdus_merula / SEP racer / KPF:** `sep.lol` (`kok3shidoll`, `Clarity`, `Mineek` ve emeği geçenler)
- **Araçlar:** `libimobiledevice` (`idevicerestore`, `libirecovery`, `libtatsu`), `img4`, `iBootpatch2`, `Kernel64Patcher`
- **Bootstrap & Paket Yöneticisi:** Procursus & Sileo
