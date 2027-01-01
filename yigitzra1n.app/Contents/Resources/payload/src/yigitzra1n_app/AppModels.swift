import Foundation
import Darwin

let YIGITZRA1N_APP_VERSION: String = (Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String) ?? "7.0.0"
let YIGITZRA1N_BUILD_EPOCH: Double = (Bundle.main.object(forInfoDictionaryKey: "Yigitzra1nBuildEpoch") as? NSNumber)?.doubleValue ?? 0

enum DevicePlatform {
    private static func sysctlString(_ name: String) -> String {
        var sz: Int = 0
        guard sysctlbyname(name, nil, &sz, nil, 0) == 0, sz > 0, sz <= 256 else { return "" }
        var buf = [CChar](repeating: 0, count: sz)
        guard sysctlbyname(name, &buf, &sz, nil, 0) == 0 else { return "" }
        return String(cString: buf)
    }

    static let machine: String = sysctlString("hw.machine")
    static let board: String = sysctlString("hw.model")
    static let iosMajor: Int = ProcessInfo.processInfo.operatingSystemVersion.majorVersion
    static let isIos26: Bool = iosMajor >= 26

    static let isA10Ios18: Bool = {
        let b = board.lowercased()
        return iosMajor >= 18 || machine.hasPrefix("iPhone9,") || b.hasPrefix("d11") || b.hasPrefix("d10")
    }()

    static let isPlusA10: Bool = {
        let b = board.lowercased()
        return machine == "iPhone9,2" || machine == "iPhone9,4" || b.hasPrefix("d11")
    }()

    static let defaultDisplayName: String = {
        let b = board.lowercased()
        if machine == "iPhone9,2" || machine == "iPhone9,4" || b.hasPrefix("d11") { return "iPhone 7 Plus" }
        if machine == "iPhone9,1" || machine == "iPhone9,3" || b.hasPrefix("d10") { return "iPhone 7" }
        if machine == "iPhone8,4" || b.hasPrefix("n69") { return "iPhone SE" }
        if machine == "iPhone8,2" || b.hasPrefix("n66") { return "iPhone 6s Plus" }
        return iosMajor >= 18 ? "iPhone 7 Plus" : "iPhone 6s"
    }()
}

struct TweaksConfig: Codable, Equatable {
    var dynamicIslandSubtype: Int = 0
    var diInScreenshots: Bool = false
    var fixDiCorners: Bool = true
    var compactDi: Bool = false
    var homeSafeArea: Bool = false
    var statusBarStyle: String = ""
    var xGestures: Bool = false
    var tapToWake: Bool = false
    var alwaysOnDisplay: Bool = false
    var chargeLimit: Bool = false
    var bootChime: Bool = false
    var actionButton: Bool = false
    var stageManager: Bool = false
    var ipadApps: Bool = false
    var disableShutter: Bool = false
    var modelName: String = DevicePlatform.defaultDisplayName
    var origModelName: String = DevicePlatform.defaultDisplayName
    var lockscreenFootnote: String = ""
    var dontLockAfterRespring: Bool = false
    var dontDimOnAc: Bool = false
    var hideLowPowerAlerts: Bool = false
    var neverBreadcrumb: Bool = false
    var showBuildNumber: Bool = false
    var disableSecondsHand: Bool = false
    var metalHud: Bool = false
    var visualizeTouches: Bool = false
    var hideRespringLogo: Bool = false
    var disableOta: Bool = false
    var disableThermalThrottling: Bool = false
    var showRealCarrier: Bool = false

    enum CodingKeys: String, CodingKey {
        case dynamicIslandSubtype = "dynamic_island_subtype"
        case diInScreenshots = "di_in_screenshots"
        case fixDiCorners = "fix_di_corners"
        case compactDi = "compact_di"
        case homeSafeArea = "home_safe_area"
        case statusBarStyle = "status_bar_style"
        case xGestures = "x_gestures"
        case tapToWake = "tap_to_wake"
        case alwaysOnDisplay = "always_on_display"
        case chargeLimit = "charge_limit"
        case bootChime = "boot_chime"
        case actionButton = "action_button"
        case stageManager = "stage_manager"
        case ipadApps = "ipad_apps"
        case disableShutter = "disable_shutter"
        case modelName = "model_name"
        case origModelName = "orig_model_name"
        case lockscreenFootnote = "lockscreen_footnote"
        case dontLockAfterRespring = "dont_lock_after_respring"
        case dontDimOnAc = "dont_dim_on_ac"
        case hideLowPowerAlerts = "hide_low_power_alerts"
        case neverBreadcrumb = "never_breadcrumb"
        case showBuildNumber = "show_build_number"
        case disableSecondsHand = "disable_seconds_hand"
        case metalHud = "metal_hud"
        case visualizeTouches = "visualize_touches"
        case hideRespringLogo = "hide_respring_logo"
        case disableOta = "disable_ota"
        case disableThermalThrottling = "disable_thermal_throttling"
        case showRealCarrier = "show_real_carrier"
    }

    init() {}

    private static func flexBool(_ c: KeyedDecodingContainer<CodingKeys>, _ k: CodingKeys, _ def: Bool) -> Bool {
        if let b = try? c.decode(Bool.self, forKey: k) { return b }
        if let i = try? c.decode(Int.self, forKey: k) { return i != 0 }
        return def
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        dynamicIslandSubtype = (try? c.decode(Int.self, forKey: .dynamicIslandSubtype)) ?? 0
        diInScreenshots = Self.flexBool(c, .diInScreenshots, false)
        fixDiCorners = Self.flexBool(c, .fixDiCorners, true)
        compactDi = Self.flexBool(c, .compactDi, false)
        homeSafeArea = Self.flexBool(c, .homeSafeArea, false)
        statusBarStyle = (try? c.decode(String.self, forKey: .statusBarStyle)) ?? ""
        xGestures = Self.flexBool(c, .xGestures, false)
        tapToWake = Self.flexBool(c, .tapToWake, false)
        alwaysOnDisplay = Self.flexBool(c, .alwaysOnDisplay, false)
        chargeLimit = Self.flexBool(c, .chargeLimit, false)
        bootChime = Self.flexBool(c, .bootChime, false)
        actionButton = Self.flexBool(c, .actionButton, false)
        stageManager = Self.flexBool(c, .stageManager, false)
        ipadApps = Self.flexBool(c, .ipadApps, false)
        disableShutter = Self.flexBool(c, .disableShutter, false)
        modelName = (try? c.decode(String.self, forKey: .modelName)) ?? DevicePlatform.defaultDisplayName
        origModelName = (try? c.decode(String.self, forKey: .origModelName)) ?? DevicePlatform.defaultDisplayName
        lockscreenFootnote = (try? c.decode(String.self, forKey: .lockscreenFootnote)) ?? ""
        dontLockAfterRespring = Self.flexBool(c, .dontLockAfterRespring, false)
        dontDimOnAc = Self.flexBool(c, .dontDimOnAc, false)
        hideLowPowerAlerts = Self.flexBool(c, .hideLowPowerAlerts, false)
        neverBreadcrumb = Self.flexBool(c, .neverBreadcrumb, false)
        showBuildNumber = Self.flexBool(c, .showBuildNumber, false)
        disableSecondsHand = Self.flexBool(c, .disableSecondsHand, false)
        metalHud = Self.flexBool(c, .metalHud, false)
        visualizeTouches = Self.flexBool(c, .visualizeTouches, false)
        hideRespringLogo = Self.flexBool(c, .hideRespringLogo, false)
        disableOta = Self.flexBool(c, .disableOta, false)
        disableThermalThrottling = Self.flexBool(c, .disableThermalThrottling, false)
        showRealCarrier = Self.flexBool(c, .showRealCarrier, false)
    }
}

struct InstalledDescriptor: Codable, Identifiable, Equatable {
    var ext: String
    var uuid: String
    var sizeKb: Int

    var id: String { "\(ext)::\(uuid)" }

    var shortExt: String {
        if ext.contains("CollectionsPoster") { return "Collections" }
        if ext.contains("PhotosPosterProvider") { return "Photos" }
        if ext.contains("MercuryPoster") { return "Mercury" }
        return ext
    }

    enum CodingKeys: String, CodingKey {
        case ext
        case uuid
        case sizeKb = "size_kb"
    }
}

struct PosterBoardStatus: Codable, Equatable {
    var found: Bool = false
    var path: String = ""
    var collectionsCount: Int = 0
    var photosCount: Int = 0
    var mercuryCount: Int = 0
    var galleryCacheFiles: Int = 0
    var installedDescriptors: [InstalledDescriptor] = []

    var storeVersionLabel: String {
        let last = (path as NSString).lastPathComponent
        if !last.isEmpty, Int(last) != nil {
            return "v\(last)"
        }
        return DevicePlatform.isIos26 ? "iOS 26" : "Legacy"
    }

    enum CodingKeys: String, CodingKey {
        case found
        case path
        case collectionsCount = "collections_count"
        case photosCount = "photos_count"
        case mercuryCount = "mercury_count"
        case galleryCacheFiles = "gallery_cache_files"
        case installedDescriptors = "installed_descriptors"
    }
}

struct HardwareTelemetry: Codable, Equatable {
    var bbvoiceActive: Bool?
    var bbvoiceStatus: String?
    var vpfixActive: Bool?
    var siriMicActive: Bool?
    var jetsamTuned: Bool?
    var ellekitLoaded: Bool?
    var audiofixActive: Bool?
    var sbTweakActive: Bool?
    var motionArActive: Bool?
    var cycleCount: Int?
    var designCapacity: Int?
    var nominalCapacity: Int?
    var currentCapacity: Int?
    var temperatureC: Double?
    var voltageMv: Int?
    var instantAmperageMa: Int?
    var isCharging: Bool?
    var externalConnected: Bool?

    var batteryHealthPercent: Int? {
        guard let design = designCapacity, design > 0, let nom = nominalCapacity, nom > 0 else { return nil }
        return min(100, Int((Double(nom) / Double(design) * 100.0).rounded()))
    }

    enum CodingKeys: String, CodingKey {
        case bbvoiceActive = "bbvoice_active"
        case bbvoiceStatus = "bbvoice_status"
        case vpfixActive = "vpfix_active"
        case siriMicActive = "siri_mic_active"
        case jetsamTuned = "jetsam_tuned"
        case ellekitLoaded = "ellekit_loaded"
        case audiofixActive = "audiofix_active"
        case sbTweakActive = "sb_tweak_active"
        case motionArActive = "motion_ar_active"
        case cycleCount = "cycle_count"
        case designCapacity = "design_capacity"
        case nominalCapacity = "nominal_capacity"
        case currentCapacity = "current_capacity"
        case temperatureC = "temperature_c"
        case voltageMv = "voltage_mv"
        case instantAmperageMa = "instant_amperage_ma"
        case isCharging = "is_charging"
        case externalConnected = "external_connected"
    }
}

struct SSHSecurityStatus: Codable, Equatable {
    var wifiEnabled: Bool
    var defaultRootPassword: Bool
    var isKeyOnly: Bool
    var port: Int?

    init(wifiEnabled: Bool, defaultRootPassword: Bool, isKeyOnly: Bool, port: Int? = nil) {
        self.wifiEnabled = wifiEnabled
        self.defaultRootPassword = defaultRootPassword
        self.isKeyOnly = isKeyOnly
        self.port = port
    }

    private static func flexBool(_ c: KeyedDecodingContainer<CodingKeys>, _ k: CodingKeys, default def: Bool) -> Bool {
        if let b = try? c.decode(Bool.self, forKey: k) { return b }
        if let i = try? c.decode(Int.self, forKey: k) { return i != 0 }
        return def
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        wifiEnabled = Self.flexBool(c, .wifiEnabled, default: false)
        defaultRootPassword = Self.flexBool(c, .defaultRootPassword, default: false)
        isKeyOnly = Self.flexBool(c, .isKeyOnly, default: false)
        port = try? c.decode(Int.self, forKey: .port)
    }

    enum CodingKeys: String, CodingKey {
        case wifiEnabled = "wifi_enabled"
        case defaultRootPassword = "default_root_password"
        case isKeyOnly = "is_key_only"
        case port
    }
}

enum A10Profile: String, Codable {
    case stock, balanced, ultra
}

struct DeviceStatus: Codable {
    var a10Supported: Bool
    var a10Profile: A10Profile
    var a10ReducedBlur: Bool
    var ok: Bool
    var rootOk: Bool
    var board: String
    var productType: String
    var iosVersion: String
    var buildVersion: String
    var pmuActive: Bool
    var hasGestaltBackup: Bool
    var deviceClientId: String
    var tweaks: TweaksConfig
    var posterboard: PosterBoardStatus
    var installedPatches: [String: String]?
    var telemetry: HardwareTelemetry?
    var hasSim: Bool?
    var jbRemoved: Bool?
    var jbPresent: Bool?
    var binpackPresent: Bool?
    var sileoPresent: Bool?
    var jbStashReady: Bool?
    var ssh: SSHSecurityStatus?

    var deviceDisplayName: String {
        let b = board.lowercased()
        if productType == "iPhone9,2" || productType == "iPhone9,4" || b.hasPrefix("d11") {
            return "iPhone 7 Plus"
        }
        if productType == "iPhone9,1" || productType == "iPhone9,3" || b.hasPrefix("d10") {
            return "iPhone 7"
        }
        if productType == "iPhone8,4" || b.hasPrefix("n69") {
            return "iPhone SE"
        }
        if productType == "iPhone8,2" || b.hasPrefix("n66") {
            return "iPhone 6s Plus"
        }
        return "iPhone 6s"
    }

    var isIos26: Bool {
        iosVersion.hasPrefix("26.") || DevicePlatform.isIos26
    }

    var iosMajorLabel: String {
        if isIos26 { return "iOS 26" }
        if iosVersion.hasPrefix("18.") { return "iOS 18" }
        let parts = iosVersion.split(separator: ".")
        if let maj = parts.first { return "iOS \(maj)" }
        return "iOS \(DevicePlatform.iosMajor)"
    }

    var isA10Ios18: Bool {
        let b = board.lowercased()
        return isIos26 || iosVersion.hasPrefix("18.") || b.hasPrefix("d11") || b.hasPrefix("d10")
    }

    private static func flexOptBool(_ c: KeyedDecodingContainer<CodingKeys>, _ k: CodingKeys) -> Bool? {
        if let b = try? c.decode(Bool.self, forKey: k) { return b }
        if let i = try? c.decode(Int.self, forKey: k) { return i != 0 }
        return nil
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        ok = (try? c.decode(Bool.self, forKey: .ok)) ?? false
        rootOk = (try? c.decode(Bool.self, forKey: .rootOk)) ?? false
        board = (try? c.decode(String.self, forKey: .board)) ?? ""
        productType = (try? c.decode(String.self, forKey: .productType)) ?? ""
        iosVersion = (try? c.decode(String.self, forKey: .iosVersion)) ?? ""
        buildVersion = (try? c.decode(String.self, forKey: .buildVersion)) ?? ""
        pmuActive = (try? c.decode(Bool.self, forKey: .pmuActive)) ?? false
        hasGestaltBackup = (try? c.decode(Bool.self, forKey: .hasGestaltBackup)) ?? false
        deviceClientId = (try? c.decode(String.self, forKey: .deviceClientId)) ?? ""
        a10Supported = Self.flexOptBool(c, .a10Supported) ?? false
        a10Profile = (try? c.decode(A10Profile.self, forKey: .a10Profile)) ?? .stock
        a10ReducedBlur = a10Profile != .stock && (Self.flexOptBool(c, .a10ReducedBlur) ?? false)
        tweaks = (try? c.decode(TweaksConfig.self, forKey: .tweaks)) ?? TweaksConfig()
        posterboard = (try? c.decode(PosterBoardStatus.self, forKey: .posterboard)) ?? PosterBoardStatus(collectionsCount: 0, photosCount: 0, mercuryCount: 0, installedDescriptors: [])
        installedPatches = try? c.decode([String: String].self, forKey: .installedPatches)
        telemetry = try? c.decode(HardwareTelemetry.self, forKey: .telemetry)
        hasSim = Self.flexOptBool(c, .hasSim)
        jbRemoved = Self.flexOptBool(c, .jbRemoved)
        jbPresent = Self.flexOptBool(c, .jbPresent)
        binpackPresent = Self.flexOptBool(c, .binpackPresent)
        sileoPresent = Self.flexOptBool(c, .sileoPresent)
        jbStashReady = Self.flexOptBool(c, .jbStashReady)
        ssh = try? c.decode(SSHSecurityStatus.self, forKey: .ssh)
    }

    enum CodingKeys: String, CodingKey {
        case ok
        case rootOk = "root_ok"
        case board
        case productType = "product_type"
        case iosVersion = "ios_version"
        case buildVersion = "build_version"
        case pmuActive = "pmu_active"
        case hasGestaltBackup = "has_gestalt_backup"
        case deviceClientId = "device_client_id"
        case a10Supported = "a10_supported"
        case a10Profile = "a10_profile"
        case a10ReducedBlur = "a10_reduced_blur"
        case tweaks
        case posterboard
        case installedPatches = "installed_patches"
        case telemetry
        case hasSim = "has_sim"
        case jbRemoved = "jb_removed"
        case jbPresent = "jb_present"
        case binpackPresent = "binpack_present"
        case sileoPresent = "sileo_present"
        case jbStashReady = "jb_stash_ready"
        case ssh
    }
}

struct HelperResult: Codable {
    var ok: Bool
    var error: String?
    var unsafeContainer: Bool?
    var installedCount: Int?
    var containerApplied: Bool?

    enum CodingKeys: String, CodingKey {
        case ok
        case error
        case unsafeContainer = "unsafe_container"
        case installedCount = "installed_count"
        case containerApplied = "container_applied"
    }
}

struct GitHubAsset: Codable {
    var id: Int?
    var name: String
    var browserDownloadUrl: String
    var size: Int
    var updatedAt: String?

    enum CodingKeys: String, CodingKey {
        case id
        case name
        case browserDownloadUrl = "browser_download_url"
        case size
        case updatedAt = "updated_at"
    }
}

struct GitHubRelease: Codable, Identifiable {
    var id: Int
    var tagName: String
    var name: String?
    var body: String?
    var publishedAt: String?
    var assets: [GitHubAsset]

    enum CodingKeys: String, CodingKey {
        case id
        case tagName = "tag_name"
        case name
        case body
        case publishedAt = "published_at"
        case assets
    }
}

struct TelemetryMessage: Codable, Identifiable {
    var id: Int
    var ts: Int
    var context: String?
    var body: String?
    var reply: String?
    var replyTs: Int?
    var replyReadTs: Int?
    var senderName: String?

    enum CodingKeys: String, CodingKey {
        case id
        case ts
        case context
        case body
        case reply
        case replyTs = "reply_ts"
        case replyReadTs = "reply_read_ts"
        case senderName = "sender_name"
    }
}

struct ChatAttachment: Codable, Equatable {
    var id: Int
    var name: String
    var size: Int
}

struct ChatItem: Codable, Identifiable, Equatable {
    var uid: String
    var msgId: Int
    var sender: String
    var text: String
    var ts: Int
    var readTs: Int?
    var context: String?
    var senderName: String?
    var attachment: ChatAttachment?

    var id: String { uid }
    var isDev: Bool { sender == "dev" }

    enum CodingKeys: String, CodingKey {
        case uid
        case msgId = "msg_id"
        case sender
        case text
        case ts
        case readTs = "read_ts"
        case context
        case senderName = "sender_name"
        case attachment
    }
}

struct TelemetryMessagesResponse: Codable {
    var ok: Bool
    var messages: [TelemetryMessage]?
    var items: [ChatItem]?
    var unreadCount: Int?
    var displayName: String?

    enum CodingKeys: String, CodingKey {
        case ok
        case messages
        case items
        case unreadCount = "unread_count"
        case displayName = "display_name"
    }
}

struct CrashLogEntry: Codable, Identifiable, Equatable {
    var name: String
    var path: String
    var size: Int
    var mtime: Int
    var category: String

    var id: String { path }
}

struct CrashLogsResponse: Codable {
    var ok: Bool
    var logs: [CrashLogEntry]?
    var error: String?
}

struct ForumTopicItem: Codable, Identifiable, Equatable {
    var topicId: Int
    var url: String
    var title: String
    var category: String
    var device: String?
    var version: String?
    var isPrivate: Bool
    var replyCount: Int
    var created: String?
    var updated: String?

    var id: Int { topicId }

    enum CodingKeys: String, CodingKey {
        case topicId = "topic_id"
        case url
        case title
        case category
        case device
        case version
        case isPrivate = "private"
        case replyCount = "reply_count"
        case created
        case updated
    }
}

struct ForumTopicsResponse: Codable {
    var ok: Bool
    var topics: [ForumTopicItem]?
    var error: String?
    var message: String?
}

struct ForumTopicUploadFile: Identifiable, Equatable {
    var id = UUID()
    var name: String
    var contentType: String
    var data: Data
    var sourcePath: String? = nil
}

struct OtaPatchItem: Codable, Identifiable, Equatable {
    var id: String
    var version: String
    var title: String
    var summary: String
    var requiresRespring: Bool?
    var requiresReboot: Bool?

    enum CodingKeys: String, CodingKey {
        case id
        case version
        case title
        case summary
        case requiresRespring = "requires_respring"
        case requiresReboot = "requires_reboot"
    }
}

struct DesktopOnlyPatchItem: Codable, Identifiable, Equatable {
    var id: String
    var version: String
    var title: String
    var note: String
}

struct OtaManifest: Codable {
    var schema: Int?
    var yigitzra1nVersion: String?
    var archiveSha256: String?
    var patches: [OtaPatchItem]
    var desktopOnly: [DesktopOnlyPatchItem]?

    enum CodingKeys: String, CodingKey {
        case schema
        case yigitzra1nVersion = "yigitzra1n_version"
        case archiveSha256 = "archive_sha256"
        case patches
        case desktopOnly = "desktop_only"
    }
}

struct OtaApplyResult: Codable {
    var ok: Bool
    var error: String?
    var applied: [String]?
    var needsRespring: Bool?
    var needsReboot: Bool?
    var installedPatches: [String: String]?
    var warnings: [String]?

    enum CodingKeys: String, CodingKey {
        case ok
        case error
        case applied
        case needsRespring = "needs_respring"
        case needsReboot = "needs_reboot"
        case installedPatches = "installed_patches"
        case warnings
    }
}

struct BroadcastNotification: Codable, Identifiable, Equatable {
    var id: Int
    var ts: Int
    var title: String
    var body: String
    var targetType: String?

    enum CodingKeys: String, CodingKey {
        case id
        case ts
        case title
        case body
        case targetType = "target_type"
    }
}

struct BroadcastNotificationsResponse: Codable {
    var ok: Bool?
    var notifications: [BroadcastNotification]?
}
