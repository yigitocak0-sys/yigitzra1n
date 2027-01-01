import SwiftUI

struct HomeView: View {
    @EnvironmentObject var state: AppState
    @AppStorage("yg_theme_mode") private var themeRaw: String = YGThemeMode.system.rawValue

    var body: some View {
        NavigationStack {
            VStack(spacing: 0) {
                YGBrandHeader(
                    status: state.status,
                    isLoading: state.isLoading,
                    compact: false
                ) {
                    state.refreshStatus(force: true)
                }
                .padding(.horizontal, 16)
                .padding(.top, 2)
                .padding(.bottom, 6)
                .background(Color(uiColor: .systemGroupedBackground))

                List {
                    if let err = state.errorMessage {
                        Section {
                            Label(err, systemImage: "exclamationmark.triangle.fill")
                                .foregroundColor(.red)
                                .font(.footnote)
                        }
                    }

                    if let banner = state.infoBanner {
                        Section {
                            Label(banner, systemImage: "checkmark.circle.fill")
                                .foregroundColor(.primary)
                                .font(.footnote)
                        }
                    }

                    Section(YGText.t("Ayarlar ve Araçlar", "Settings & Tools")) {
                        NavigationLink {
                            PerformanceView()
                        } label: {
                            Label(YGText.t("Performans", "Performance"), systemImage: "speedometer")
                        }

                        NavigationLink {
                            AnimationsView()
                        } label: {
                            Label(YGText.t("Animasyon", "Animations"), systemImage: "rectangle.on.rectangle")
                        }

                        NavigationLink {
                            FeaturesView()
                        } label: {
                            Label(YGText.t("Özellikler", "Features"), systemImage: "slider.horizontal.3")
                        }

                        NavigationLink {
                            WallpapersView()
                        } label: {
                            Label(YGText.t("Duvar Kâğıtları", "Wallpapers"), systemImage: "photo.stack")
                        }

                        NavigationLink {
                            MyDataView()
                        } label: {
                            Label(YGText.t("Verilerim", "My Data"), systemImage: "hand.raised")
                        }
                    }

                    Section(YGText.t("Görünüm", "Appearance")) {
                        ForEach(YGThemeMode.allCases) { mode in
                            Button {
                                YGHaptics.impact(.light)
                                themeRaw = mode.rawValue
                            } label: {
                                HStack {
                                    Text(mode.label)
                                        .foregroundColor(.primary)
                                    Spacer()
                                    if themeRaw == mode.rawValue {
                                        Image(systemName: "checkmark")
                                            .font(.subheadline.weight(.semibold))
                                            .foregroundColor(.primary)
                                    }
                                }
                                .contentShape(Rectangle())
                            }
                            .buttonStyle(.plain)
                        }
                    }

                    Section {
                        YGOwnerFooter()
                    }
                }
                .listStyle(.insetGrouped)
                .refreshable {
                    state.refreshStatus(force: true)
                }
            }
            .background(Color(uiColor: .systemGroupedBackground))
            .navigationTitle("")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar(.hidden, for: .navigationBar)
        }
    }
}
