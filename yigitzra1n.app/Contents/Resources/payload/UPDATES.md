# yigitzra1n — Major Updates

[English](#english) · [Türkçe](#türkçe)

Short summary of every major `yigitzra1n` release since v1.0. For minor patch notes, see `README.md` under **Previous releases / Önceki sürümler**.

## English

- **v1.0.0 (2026-11-24):** First release (`4c79bc4`). Tethered iOS 16.7.16 (`20H392`) for **iPhone 6s TSMC (`N71mAP`)** only, macOS CLI.
- **v1.1–v1.26 (2026-11-24 to 2026-12-01):** Dropped the full Xcode requirement (CLT stub SDK + auto-updater), added **Samsung A9 (`N71AP`)** DeviceTree support, bundled **Sileo**, and fixed Camera and Calculator. `v1.26` ended v1.x with `updatev2`.
- **v2.0.0 (2026-12-01):** **Real SEP**, Mav13 Baseband, official Apple activation, sleep/wake and charging fixes, and default GitHub self-update.
- **v2.2.0–v2.3.1 (2026-12-02 to 2026-12-04):** `AppleD2255PMU` port (~3x faster boot, clean shutdown, quiet logo boot), first on-device **`yigitzra1n.app`** with Dynamic Island, Always On Display fixes, `.tendies` wallpapers, and `Health.app` groundwork.
- **v3.0–v3.1 (2026-12-04 to 2026-12-12):** **Linux `x86_64` support**, **macOS and Linux desktop GUI**, chat with crash log uploads, on-device OTA patches, full `Health.app`, `MobileNotes` crash fix, system-wide ElleKit, 3.5mm audio (`CS42L71`), and Homebrew-free macOS 11+ Universal builds.
- **v4.0–v4.0.1 (2026-12-12 to 2026-12-13):** **Cellular calls, SMS, and LTE**, 4-mic call audio, Siri mic fix, Jetsam tuning, Sileo/ElleKit auto-sign, and refreshed `Device` tab.
- **v5.0.0 (2026-12-23):** First **iPhone 7 Plus (`D111AP`) and experimental iPhone 7 (`D101AP`) iOS 18.7.12 (`22H390`)** support, Sileo/ElleKit, and desktop guide.
- **v5.3–v5.4.14 (2026-12-24 to 2026-12-29):** Working **Linux iPhone 7 / 7 Plus installs**, `palera1n` Stage 1 primary path, iPhone X gestures, Dynamic Island and Control Center fixes, Forum/Guide integration, masked Support ID, iPhone 6s USB charging fix (`v5.4.12`), and PosterBoard 3D alpha fix.
- **v6.0.0 (2026-12-29):** **iPhone 6s Plus (`N66AP`/`N66mAP`)**, **experimental Qualcomm iPhone 7 / 7 Plus (`D10AP`/`D11AP`)**, redesigned desktop GUI, cleaner USB/DFU detection, and USB-only SSH default.
- **v6.1.0–v6.2.3 (2026-12-30 to 2026-12-31):** Compass/Measure (`CoreMotion`), 6s Plus call/Siri audio, Linux **`turdusra1n` (`liteusb-linux`)** A10 backend, Qualcomm `extra 1` MMU fix (`.qc_relink_v3`), `pyimg4 <= 0.8.8` `complzss` fix, `udev v5`, `.install_done` marker, and cable replug SVG cue.
- **v7.0.0–v7.0.2 (2027-01-01):** **iOS 18.7.12 optimization pack** (`balanced` default, `disabled.plist` sync, watchdog and respring fixes), **experimental iOS 26.7.5 (Beta)** with direct iOS 18 → 26 upgrade, **redesigned `yigitzra1n.app`** with forum topic posting, and **2.2x faster Linux `prepare`**.
- **v7.5.0 (2027-01-02):** **iPhone 7 / 7 Plus call microphone (`D79` VPV5) & VoLTE/IMS** (intact SE 2 Carrier Bundles + one-step `yigitzra1n patch`), **iPhone 6s / 6s Plus active `J71`/`J72` Jetsam & `webinspectord` CPU fixes**, global `CoreMotion` removal, DFU/installer hardening, and device-specific What's New screen in `yigitzra1n.app`.

## Türkçe

v1.0 sürümünden bu yana çıkan ana `yigitzra1n` güncellemelerinin kısa özeti. Küçük yama notlarının tamamı `README.md` içindeki **Önceki sürümler** bölümündedir.

- **v1.0.0 (2026-11-24):** İlk sürüm (`4c79bc4`). Yalnızca **iPhone 6s TSMC (`N71mAP`)** için iOS 16.7.16 (`20H392`) tethered boot, macOS CLI.
- **v1.1–v1.26 (2026-11-24 – 2026-12-01):** Tam Xcode zorunluluğunu kaldırdım (CLT stub SDK + otomatik güncelleyici), **Samsung A9 (`N71AP`)** DeviceTree desteğini ve **Sileo** paketini ekledim, Kamera ve Hesap Makinesi hatalarını düzelttim. `v1.26` ile v1.x dönemini `updatev2` ile kapattım.
- **v2.0.0 (2026-12-01):** **Gerçek SEP**, Mav13 Baseband, resmi Apple aktivasyonu, uyku/uyanma ve şarj düzeltmeleri, varsayılan GitHub güncelleyici.
- **v2.2.0–v2.3.1 (2026-12-02 – 2026-12-04):** `AppleD2255PMU` geçişi (~3 kat hızlı boot, temiz kapanma, sade logolu açılış), ilk cihaz içi **`yigitzra1n.app`**, Dinamik Ada, Hep Açık Ekran düzeltmeleri, `.tendies` duvar kâğıtları ve `Health.app` temeli.
- **v3.0–v3.1 (2026-12-04 – 2026-12-12):** **Linux `x86_64` desteği**, **macOS ve Linux masaüstü arayüzü**, sohbet ve crash log gönderimi, cihaz içi OTA yamaları, tam `Health.app`, `MobileNotes` çökme düzeltmesi, sistem geneli ElleKit, 3.5mm ses (`CS42L71`) ve Homebrew gerektirmeyen macOS 11+ Universal derleme.
- **v4.0–v4.0.1 (2026-12-12 – 2026-12-13):** **Arama, SMS ve LTE mobil veri**, 4 mikrofonlu görüşme sesi, Siri mikrofon düzeltmesi, Jetsam ayarları, Sileo/ElleKit otomatik imzalama ve yenilenen `Device` sekmesi.
- **v5.0.0 (2026-12-23):** İlk **iPhone 7 Plus (`D111AP`) ve deneysel iPhone 7 (`D101AP`) iOS 18.7.12 (`22H390`)** desteği, Sileo/ElleKit ve masaüstü rehberi.
- **v5.3–v5.4.14 (2026-12-24 – 2026-12-29):** Çalışan **Linux iPhone 7 / 7 Plus kurulumu**, `palera1n` Stage 1 birincil yolu, iPhone X hareketleri, Dinamik Ada ve Denetim Merkezi düzeltmeleri, Forum/Rehber entegrasyonu, maskelenmiş Destek Kimliği, iPhone 6s USB şarj düzeltmesi (`v5.4.12`) ve PosterBoard 3D alpha düzeltmesi.
- **v6.0.0 (2026-12-29):** **iPhone 6s Plus (`N66AP`/`N66mAP`)**, **deneysel Qualcomm iPhone 7 / 7 Plus (`D10AP`/`D11AP`)**, yenilenen masaüstü arayüzü, çakışmayan USB/DFU algılama ve varsayılan USB-only SSH.
- **v6.1.0–v6.2.3 (2026-12-30 – 2026-12-31):** Pusula/Ölçüm (`CoreMotion`), 6s Plus arama/Siri sesi, Linux **`turdusra1n` (`liteusb-linux`)** A10 backend'i, Qualcomm `extra 1` MMU düzeltmesi (`.qc_relink_v3`), `pyimg4 <= 0.8.8` `complzss` düzeltmesi, `udev v5`, `.install_done` işareti ve kablo çıkar/tak SVG uyarısı.
- **v7.0.0–v7.0.2 (2027-01-01):** **iOS 18.7.12 optimizasyon paketi** (`balanced` varsayılan, `disabled.plist` eşitlemesi, zaman aşımı ve respring düzeltmeleri), **deneysel iOS 26.7.5 (Beta)** ve doğrudan iOS 18 → 26 yükseltme, forum konu açmalı **yeniden tasarlanan `yigitzra1n.app`** ve **2.2 kat hızlı Linux `prepare`**.
- **v7.5.0 (2027-01-02):** **iPhone 7 / 7 Plus arama mikrofonu (`D79` VPV5) ve VoLTE/IMS** (bozulmamış SE 2 Carrier Bundle'ları + tek tık `yigitzra1n patch`), **iPhone 6s / 6s Plus aktif `J71`/`J72` Jetsam ve `webinspectord` CPU düzeltmeleri**, genel `CoreMotion` kaldırma, DFU/kurulum sağlamlaştırması ve `yigitzra1n.app` içinde cihaza özel Yenilikler ekranı.
