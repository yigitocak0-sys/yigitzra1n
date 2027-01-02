import SwiftUI
import UIKit

struct WhatsNewFeatureItem: Identifiable {
    let id: String
    let symbol: String
    let title: String
    let detail: String
}

struct WhatsNewView: View {
    static let targetVersion = "7.5.0"
    static let lockDurationSeconds = 5

    static func shouldPresent(appVersion: String, seenVersion: String) -> Bool {
        appVersion.hasPrefix("7.5") && !seenVersion.hasPrefix("7.5")
    }

    let onContinue: () -> Void

    @State private var remainingSeconds: Int = WhatsNewView.lockDurationSeconds

    private static let cachedAppIcon: UIImage? = {
        for name in ["AppIcon1024x1024", "AppIcon60x60@3x", "AppIcon60x60@2x"] {
            if let path = Bundle.main.path(forResource: name, ofType: "png"),
               let img = UIImage(contentsOfFile: path) {
                return img
            }
        }
        return nil
    }()

    private var deviceSubtitle: String {
        if DevicePlatform.isIos26 {
            return "\(DevicePlatform.defaultDisplayName) · iOS 26.7.5 (Beta)"
        }
        if DevicePlatform.isA10Hardware {
            return "\(DevicePlatform.defaultDisplayName) · iOS 18.7.12"
        }
        return "\(DevicePlatform.defaultDisplayName) · iOS 16.7.16"
    }

    private var features: [WhatsNewFeatureItem] {
        if DevicePlatform.isIos26 {
            return [
                WhatsNewFeatureItem(
                    id: "ios26_stability",
                    symbol: "wrench.and.screwdriver",
                    title: YGText.t("iOS 26 Beta Altyapı Güncellemeleri", "iOS 26 Beta Pipeline Fixes"),
                    detail: YGText.t(
                        "Delta repack güvenliği, bellek koruması ve iOS 18/26 OTA ayrımı yenilendi. Günlük kullanım için iOS 18.7.12 önerilir.",
                        "Hardened delta repack safety, memory checks, and iOS 18/26 OTA isolation. iOS 18.7.12 remains recommended for daily use."
                    )
                ),
                WhatsNewFeatureItem(
                    id: "ios26_app",
                    symbol: "arrow.down.circle",
                    title: YGText.t("Uygulama ve Tema İyileştirmeleri", "App & Theme Polish"),
                    detail: YGText.t(
                        "Açık tema buton kontrastı, ağ hata mesajları ve forum bağlantı akışı düzeltildi.",
                        "Improved Light Mode button contrast, network error handling, and forum token refresh."
                    )
                )
            ]
        }

        if DevicePlatform.isA10Hardware {
            return [
                WhatsNewFeatureItem(
                    id: "a10_mic",
                    symbol: "mic.fill",
                    title: YGText.t("Arama Mikrofonu Düzeltildi", "Call Microphone Fixed"),
                    detail: YGText.t(
                        "libAudioDSP için D79 yaması ve VPV5 ses tabloları eklendi; sesli aramalarda karşıya ses artık net gidiyor.",
                        "Added D79 libAudioDSP patching and VPV5 voice tunings so outgoing call microphone audio works clearly."
                    )
                ),
                WhatsNewFeatureItem(
                    id: "a10_volte",
                    symbol: "antenna.radiowaves.left.and.right",
                    title: YGText.t("VoLTE ve IMS Desteği", "VoLTE & IMS Support"),
                    detail: YGText.t(
                        "Stok SE 2 operatör paketleri bozulmadan korundu ve D79 eşlemesiyle aramalarda 4G/VoLTE bağlantısı açıldı.",
                        "Preserved untouched SE 2 Carrier Bundles with D79 cellular mapping to enable VoLTE during voice calls."
                    )
                ),
                WhatsNewFeatureItem(
                    id: "a10_compat",
                    symbol: "checkmark.shield",
                    title: YGText.t("Uygulama Uyumu ve Kararlılık", "App Compatibility & Stability"),
                    detail: YGText.t(
                        "Genel CoreMotion filtresi kaldırıldı, balanced profil derlemesi onarıldı ve Sileo doğrulaması sağlamlaştırıldı.",
                        "Removed the global CoreMotion filter for third-party apps, fixed the balanced profile build, and hardened Sileo verification."
                    )
                ),
                WhatsNewFeatureItem(
                    id: "a10_patch",
                    symbol: "laptopcomputer.and.iphone",
                    title: YGText.t("Veri Silmeden Tek Tık Patch", "One-Step Desktop Patch"),
                    detail: YGText.t(
                        "VoLTE ve arama sesini yeniden kurmadan almak için bilgisayarda yigitzra1n patch (veya Masaüstü Patch) çalıştır.",
                        "Run yigitzra1n patch (or Desktop App Patch) from your computer to install VoLTE and call audio without erasing data."
                    )
                )
            ]
        }

        return [
            WhatsNewFeatureItem(
                id: "a9_jetsam",
                symbol: "memorychip",
                title: YGText.t("Gerçek Jetsam Kararlılığı", "Real Jetsam Stability"),
                detail: YGText.t(
                    "launchd'nin okuduğu aktif J71/J72 bellek tabloları yamalandı; Kişiler, Fotoğraflar ve kilit ekranı poster çökmeleri azaltıldı.",
                    "Patched the active J71/J72 Jetsam plists that launchd loads, raising limits for Contacts, Photos, and lock screen posters."
                )
            ),
            WhatsNewFeatureItem(
                id: "a9_cpu",
                symbol: "cpu",
                title: YGText.t("Daha Düşük Arka Plan CPU", "Lower Background CPU"),
                detail: YGText.t(
                    "Arka planda sürekli yeniden başlayıp işlemci yakan webinspectord ve proximitycontrold servisleri durduruldu.",
                    "Stopped crash-looping webinspectord and proximitycontrold daemons that drained CPU and flooded system logs."
                )
            ),
            WhatsNewFeatureItem(
                id: "a9_ota",
                symbol: "arrow.down.circle",
                title: YGText.t("Anlaşılır OTA ve Güvenli Güncelleme", "Clearer OTA & Safer Updates"),
                detail: YGText.t(
                    "Güncelleme ekranı sade TR/EN açıklamalarla yenilendi; açık tema kontrastı ve Sileo geri alma koruması güçlendirildi.",
                    "Updated the OTA screen with plain TR/EN summaries, improved Light Mode contrast, and protected Sileo rollback permissions."
                )
            )
        ]
    }

    private var continueButtonTitle: String {
        if remainingSeconds > 0 {
            return YGText.t("Devam Et (\(remainingSeconds))", "Continue (\(remainingSeconds))")
        }
        return YGText.t("Devam Et", "Continue")
    }

    var body: some View {
        VStack(spacing: 0) {
            ScrollView(showsIndicators: false) {
                VStack(spacing: 0) {
                    VStack(spacing: 14) {
                        if let icon = Self.cachedAppIcon {
                            Image(uiImage: icon)
                                .resizable()
                                .interpolation(.high)
                                .aspectRatio(contentMode: .fit)
                                .frame(width: 58, height: 58)
                                .clipShape(RoundedRectangle(cornerRadius: 13, style: .continuous))
                                .overlay(
                                    RoundedRectangle(cornerRadius: 13, style: .continuous)
                                        .stroke(Color(uiColor: .separator), lineWidth: 0.5)
                                )
                        }

                        Text(YGText.t("yigitzra1n 7.5.0 ile\nNeler Yeni?", "What's New in\nyigitzra1n 7.5.0"))
                            .font(.system(size: 30, weight: .bold))
                            .multilineTextAlignment(.center)
                            .foregroundColor(.primary)
                            .fixedSize(horizontal: false, vertical: true)

                        Text(deviceSubtitle)
                            .font(.subheadline)
                            .foregroundColor(.secondary)
                    }
                    .padding(.top, 36)
                    .padding(.bottom, 32)
                    .padding(.horizontal, 24)

                    VStack(alignment: .leading, spacing: 24) {
                        ForEach(features) { item in
                            HStack(alignment: .top, spacing: 16) {
                                Image(systemName: item.symbol)
                                    .font(.system(size: 25, weight: .medium))
                                    .foregroundColor(.primary)
                                    .frame(width: 36, alignment: .center)
                                    .padding(.top, 2)
                                    .accessibilityHidden(true)

                                VStack(alignment: .leading, spacing: 3) {
                                    Text(item.title)
                                        .font(.subheadline.weight(.semibold))
                                        .foregroundColor(.primary)
                                        .fixedSize(horizontal: false, vertical: true)

                                    Text(item.detail)
                                        .font(.subheadline)
                                        .foregroundColor(.secondary)
                                        .fixedSize(horizontal: false, vertical: true)
                                }
                            }
                            .frame(maxWidth: .infinity, alignment: .leading)
                        }
                    }
                    .padding(.horizontal, 28)
                    .padding(.bottom, 28)
                }
            }

            VStack(spacing: 10) {
                Divider()

                Button {
                    guard remainingSeconds == 0 else { return }
                    YGHaptics.impact(.light)
                    onContinue()
                } label: {
                    Text(continueButtonTitle)
                        .font(.body.weight(.semibold))
                        .monospacedDigit()
                        .foregroundColor(remainingSeconds > 0 ? .secondary : YGTheme.onPrimary)
                        .frame(maxWidth: .infinity)
                        .padding(.vertical, 15)
                        .background(
                            RoundedRectangle(cornerRadius: 14, style: .continuous)
                                .fill(remainingSeconds > 0 ? Color(uiColor: .secondarySystemFill) : YGTheme.primary)
                        )
                }
                .buttonStyle(.plain)
                .disabled(remainingSeconds > 0)
                .animation(.easeInOut(duration: 0.2), value: remainingSeconds == 0)
                .padding(.horizontal, 24)
                .padding(.top, 8)
                .padding(.bottom, 20)
            }
            .background(Color(uiColor: .systemBackground))
        }
        .background(Color(uiColor: .systemBackground).ignoresSafeArea())
        .interactiveDismissDisabled(true)
        .task {
            while remainingSeconds > 0 && !Task.isCancelled {
                try? await Task.sleep(nanoseconds: 1_000_000_000)
                if Task.isCancelled { break }
                await MainActor.run {
                    if remainingSeconds > 0 {
                        remainingSeconds -= 1
                    }
                }
            }
        }
    }
}
