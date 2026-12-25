from __future__ import annotations

from copy import deepcopy
from pathlib import Path
import plistlib
import shutil


MODELS = ("D101", "D111")
LIBRARY = Path("System/Library")
FRAMEWORKS = LIBRARY / "PrivateFrameworks"
CAPTURE = FRAMEWORKS / "CMCapture.framework"
PANORAMA = FRAMEWORKS / "ACTFramework.framework"
THERMAL = LIBRARY / "ThermalMonitor"
TIMING = LIBRARY / "EventTimingProfiles"
DAEMONS = LIBRARY / "LaunchDaemons"
TIMING_KINDS = ("Default", "Pencil", "Touch")
JETSAM = DAEMONS / "com.apple.jetsamproperties.J171.plist"
VIRTUAL_AUDIO = LIBRARY / "FeatureFlags/Domain/VirtualAudio.plist"
CELLULAR = FRAMEWORKS / "SettingsCellularUI.framework/Cellular.loctable"

IPHONE_LOCTABLES = (
    "System/Library/PrivateFrameworks/SettingsCellularUI.framework/Aries.loctable",
    "System/Library/PrivateFrameworks/SettingsCellularUI.framework/VONR-D63.loctable",
    "System/Library/PreferenceBundles/CarrierSettings.bundle/Carrier.loctable",
    "System/Library/PrivateFrameworks/SIMSetupSupport.framework/Localizable.loctable",
    "Applications/SIMSetupUIService.app/Localizable.loctable",
    "System/Library/LocationBundles/Oos.bundle/InfoPlist.loctable",
    "System/Library/LocationBundles/WifiCalling.bundle/InfoPlist.loctable",
    "System/Library/LocationBundles/Wea.bundle/InfoPlist.loctable",
    "System/Library/PreferenceBundles/AirPortSettings.bundle/AirPort.loctable",
    "System/Library/PreferenceBundles/VPNPreferences.bundle/MobileVPN.loctable",
    "System/Library/PreferenceBundles/KeyboardSettings.bundle/Keyboard.loctable",
    "System/Library/PreferenceBundles/KeyboardSettings.bundle/Preferences_hwr.loctable",
    "System/Library/PreferenceBundles/AccountSettings/DAVSettings.bundle/DAVAdvancedSetup.loctable",
    "System/Library/PreferenceBundles/AccountSettings/LDAPSettings.bundle/LDAPAccountSetup.loctable",
    "System/Library/PrivateFrameworks/WirelessDiagnostics.framework/InfoPlist.loctable",
    "System/Library/PreferenceBundles/CallingLineIdRestrictionTelephonySettings.bundle/CallingLineIdRestriction.loctable",
    "System/Library/PrivateFrameworks/TelephonyPreferences.framework/SubscriptionLabel.loctable",
)

IPHONE_ASSETS = (
    "System/Library/PrivateFrameworks/SettingsCellularUI.framework/Assets.car",
    "System/Library/PrivateFrameworks/PreferencesUI.framework/Assets.car",
    "System/Library/PrivateFrameworks/Preferences.framework/Assets.car",
    "System/Library/PrivateFrameworks/TelephonyUI.framework/Assets.car",
)

ROOT_PLISTS = [
    str(CAPTURE / "J171/CameraSetup.plist"),
    str(PANORAMA / "J171/firebreak-Configuration.plist"),
    str(THERMAL / "J171AP-Info.plist"),
    str(VIRTUAL_AUDIO),
    str(CELLULAR),
    *IPHONE_LOCTABLES,
    str(JETSAM),
    *(str(TIMING / f"J171.{kind}.plist") for kind in TIMING_KINDS),
]


def _load(path) -> dict:
    with Path(path).open("rb") as stream:
        return plistlib.load(stream)


def _save(path, data, fmt=plistlib.FMT_BINARY) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(plistlib.dumps(data, fmt=fmt))


def _remove(mapping, keys) -> None:
    for key in keys:
        mapping.pop(key, None)


def _name_device(device: dict, allow_dual_fusion: bool = True) -> None:
    special = {3: "Back Telephoto Camera", 4: "Back Dual Camera"}.get(device.get("deviceType"))
    if special:
        device.update(uniqueName=special, baseCaptureDeviceUniqueName="Back Camera")
        device.setdefault("visionDataDeliverySupported", False)
        if allow_dual_fusion:
            device.setdefault("stillImageNoiseReductionAndFusionScheme", 2)
        elif device.get("stillImageNoiseReductionAndFusionScheme") == 2:
            device["stillImageNoiseReductionAndFusionScheme"] = 1
        _remove(device, ("deviceType", "baseCaptureDeviceUniqueID", "synchronizedStreamUniqueIDs"))
        return
    position = {1: "Back Camera", 2: "Front Camera"}.get(device.get("position"))
    name = device.get("localizedName") or position
    if device.get("mediaType") == "soun":
        name = "Microphone"
    if name:
        device["uniqueName"] = name
    _remove(device, ("position", "modelID", "localizedName", "uniqueID"))


def _capture_formats(device):
    streams = device.get("MultiStream", {})
    for key in ("FigCaptureStreamFormats", "AVCaptureDeviceFormats"):
        entries = streams.get(key, [])
        if isinstance(entries, dict):
            entries = entries.values()
        for entry in entries or ():
            if isinstance(entry, dict):
                yield entry


def convert_avcapture_plist(src_path: str, dst_path: str, dual_cam: bool | None = None):
    config = _load(src_path)
    devices = config.get("AVCaptureDevices", [])
    has_dual = dual_cam if dual_cam is not None else any(
        isinstance(d, dict) and d.get("deviceType") in (3, 4) for d in devices
    )
    for device in devices:
        if not isinstance(device, dict):
            continue
        media_type = device.get("mediaType")
        position = device.get("position")
        dev_type = device.get("deviceType")
        unique_id = device.get("uniqueID")
        is_video = (media_type == "vide") or (
            media_type is None and (position in (1, 2) or dev_type in (3, 4))
        )
        is_rear_wide = is_video and dev_type not in (3, 4) and (
            position == 1
            or unique_id == "com.apple.avfoundation.avcapturedevice.built-in_video:0"
        )
        is_telephoto = is_video and dev_type == 3
        is_dual_virtual = is_video and dev_type == 4
        if has_dual:
            if is_rear_wide or is_dual_virtual:
                device["stillImageNoiseReductionAndFusionScheme"] = 2
            if is_telephoto:
                device["PortraitEffectsMatteMainImageDownscalingFactor"] = 2
                formats = device.get("MultiStream", {}).get("AVCaptureDeviceFormats")
                if isinstance(formats, dict) and isinstance(formats.get("12MP"), dict):
                    formats["12MP"].pop("StereoFusionSupported", None)
        else:
            if is_rear_wide:
                scheme = device.get("stillImageNoiseReductionAndFusionScheme")
                if not isinstance(scheme, int) or scheme < 1 or scheme >= 2:
                    device["stillImageNoiseReductionAndFusionScheme"] = 1
                device.setdefault("needsPhotoTNR", False)
            elif device.get("stillImageNoiseReductionAndFusionScheme") == 2:
                device.pop("stillImageNoiseReductionAndFusionScheme", None)
            device.pop("StereoFusionSupported", None)
            for entry in _capture_formats(device):
                entry.pop("StereoFusionSupported", None)
        _name_device(device, allow_dual_fusion=has_dual)
        for entry in _capture_formats(device):
            for key in tuple(entry):
                if key.startswith("VideoStabilizationTypeOverride"):
                    del entry[key]
    _save(dst_path, config)


def _adapt_tuning(value) -> None:
    if isinstance(value, list):
        for item in value:
            _adapt_tuning(item)
    if not isinstance(value, dict):
        return
    _remove(value, (
        "FocusScanPositions", "FocusScanPeakPrediction", "MatrixFocus", "UseFocusNow",
        "StillInfinityPosition", "VideoInfinityPosition", "PeakTrackingVideoFocusSpeed",
    ))
    for child in value.values():
        _adapt_tuning(child)
    groups = value.get("GNRParameters")
    if isinstance(groups, dict):
        for group in groups.values():
            if isinstance(group, dict) and "SISParameters" in group and "OISParameters" not in group:
                group["OISParameters"] = deepcopy(group["SISParameters"])


def convert_camerasetup_plist(ipad18_path: str, out_path: str, ios15_path: str | None,
                              dual_cam: bool = True):
    config = _load(ipad18_path)
    original = _load(ios15_path) if ios15_path and Path(ios15_path).is_file() else {}
    hardware = original.get("TuningParameters", {})
    sensors = hardware.get("DefaultSensorIDs") or original.get("DefaultSensorIDs", {})
    tuning = config.get("TuningParameters", {})
    donors = tuning.get("DefaultSensorIDs", {})
    ports = {"PortTypeBack": "0x0303", "PortTypeFront": "0x0314"}
    if dual_cam:
        ports["PortTypeBackTelephoto"] = "0x0313"
    for port, default in ports.items():
        source = port.removesuffix("Telephoto")
        fallback = "0x9762" if source == "PortTypeFront" else "0x0229"
        source_id = donors.get(source, fallback)
        template = tuning.get(source, {}).get(source_id)
        if template is None:
            continue
        sensor_id = str(sensors.get(port, default))
        adjusted = deepcopy(template)
        _adapt_tuning(adjusted)
        if port == "PortTypeBackTelephoto":
            lens = hardware.get(port, {}).get(sensor_id, {})
            if "FocalLengthCharacterization" in lens:
                adjusted["FocalLengthCharacterization"] = deepcopy(lens["FocalLengthCharacterization"])
        tuning.setdefault(port, {})[sensor_id] = adjusted
        config.setdefault("DefaultSensorIDs", {})[port] = sensor_id
    _save(out_path, config)


def stage_cameras(root15, root18, stage, model: str) -> None:
    if model not in MODELS:
        raise ValueError(f"Unsupported camera model {model}")
    source = Path(root15) / CAPTURE / model
    donor = Path(root18) / CAPTURE / "J171"
    target = Path(stage) / CAPTURE / model
    session = "AVCaptureSession.plist"
    convert_avcapture_plist(source / session, target / session, dual_cam=(model == "D111"))
    for alias in ("J171", "J172"):
        folder = target.parent / alias
        folder.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(target / session, folder / session)
    setup = "CameraSetup.plist"
    convert_camerasetup_plist(donor / setup, target / setup, source / setup, dual_cam=model == "D111")
    firebreak = Path(root18) / PANORAMA / "J171/firebreak-Configuration.plist"
    if firebreak.is_file():
        config = _load(firebreak)
        config.update(ACTFrameWidth=4032, ACTFrameHeight=3024, ACTPanoramaMaxWidth=16382)
        _save(Path(stage) / PANORAMA / model / firebreak.name, config)


def patch_haptics_plist(path: str):
    config = _load(path)
    layers = config["Events"][0]["Layers"]
    locality = "DefaultWithFullStrength"
    if any(item.get("Locality") == locality for item in layers):
        return
    templates = {item.get("Name"): item for item in layers}
    for name, type_id in (("FullGamut Sine Lookup", 93), ("FullGamut Sine Transient", 94),
                          ("Default Taps", 104)):
        if name not in templates:
            continue
        layer = deepcopy(templates[name])
        layer.update(Name=locality + " " + name.partition(" ")[2], Locality=locality, LayerTypeID=type_id)
        if name == "Default Taps":
            for item in (layer, *layer.get("Zones", [])):
                if isinstance(item, dict):
                    item.pop("LocalityGain", None)
        layers.append(layer)
    _save(path, config)


def _iphone_strings(value):
    if isinstance(value, str):
        return value.replace("iPad", "iPhone")
    if isinstance(value, dict):
        return {k: _iphone_strings(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_iphone_strings(v) for v in value]
    return value


def _collect_loctable_locales(table: dict) -> dict[str, dict]:
    grouped: dict[str, dict] = {}
    for key, value in table.items():
        if not isinstance(key, str) or not isinstance(value, dict) or key.startswith("LocProvenance"):
            continue
        if "~" in key:
            base, suffix = key.split("~", 1)
        else:
            base, suffix = key, ""
        if not base:
            continue
        grouped.setdefault(base, {})[suffix] = value
    return grouped


def _merge_locale_variants(ipad_variants: dict | None, se2_variants: dict | None) -> dict:
    merged: dict = {}
    if se2_variants:
        se2_src = se2_variants.get("iphone")
        if se2_src is None:
            se2_src = se2_variants.get("")
        if se2_src is None:
            se2_src = se2_variants.get("ipad")
        if se2_src is not None:
            merged.update(_iphone_strings(deepcopy(se2_src)))
    if ipad_variants:
        if "" in ipad_variants:
            ipad_src = deepcopy(ipad_variants[""])
        elif "iphone" in ipad_variants:
            ipad_src = deepcopy(ipad_variants["iphone"])
        else:
            ipad_src = _iphone_strings(deepcopy(ipad_variants["ipad"]))
        merged.update(ipad_src)
    if "CURRENT_DATA_PERIOD" in merged and "CURRENT_CALL_PERIOD" not in merged:
        merged["CURRENT_CALL_PERIOD"] = merged["CURRENT_DATA_PERIOD"]
    return merged


def patch_loctable_iphone(path: str, se2_path: str | None = None) -> bool:
    target_path = Path(path)
    ipad_table = _load(target_path) if target_path.is_file() else {}
    if not isinstance(ipad_table, dict):
        ipad_table = {}
    se2_table = {}
    if se2_path and Path(se2_path).is_file():
        loaded = _load(se2_path)
        if isinstance(loaded, dict):
            se2_table = loaded
    if not ipad_table and not se2_table:
        return False

    out: dict = {}
    for key, value in ipad_table.items():
        if isinstance(key, str) and key.startswith("LocProvenance"):
            out[key] = deepcopy(value)
    for key, value in se2_table.items():
        if isinstance(key, str) and key.startswith("LocProvenance") and key not in out:
            out[key] = deepcopy(value)
    for key, value in ipad_table.items():
        if isinstance(key, str) and key.endswith("~ipad"):
            out[key] = deepcopy(value)

    ipad_locales = _collect_loctable_locales(ipad_table)
    se2_locales = _collect_loctable_locales(se2_table)
    all_bases = sorted(set(ipad_locales.keys()) | set(se2_locales.keys()))
    for base in all_bases:
        merged = _merge_locale_variants(ipad_locales.get(base), se2_locales.get(base))
        out[base] = deepcopy(merged)
        out[f"{base}~iphone"] = deepcopy(merged)

    changed = (out != ipad_table) or (not target_path.is_file())
    if changed:
        _save(target_path, out)
    return changed


def stage_iphone_loctables(root18, se2, stage) -> tuple[int, int, int]:
    merged_cnt = 0
    copied_cnt = 0
    asset_cnt = 0
    root18_p = Path(root18)
    se2_p = Path(se2)
    stage_p = Path(stage)

    for rel in (str(CELLULAR), *IPHONE_LOCTABLES):
        src18 = root18_p / rel
        src_se2 = se2_p / rel
        dst = stage_p / rel
        if not src18.is_file() and not src_se2.is_file():
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        if src18.is_file():
            shutil.copy2(src18, dst)
            if rel == str(CELLULAR):
                shutil.copy2(src18, Path(str(dst) + ".ipad"))
            patch_loctable_iphone(str(dst), str(src_se2) if src_se2.is_file() else None)
            dst.chmod(0o644)
            merged_cnt += 1
        else:
            shutil.copy2(src_se2, dst)
            patch_loctable_iphone(str(dst), None)
            dst.chmod(0o644)
            copied_cnt += 1

    for rel in IPHONE_ASSETS:
        src_se2 = se2_p / rel
        if not src_se2.is_file():
            continue
        dst = stage_p / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_se2, dst)
        dst.chmod(0o644)
        asset_cnt += 1

    return merged_cnt, copied_cnt, asset_cnt


def patch_virtual_audio_flags(path) -> None:
    flags = _load(path)
    _remove(flags, ("siri_ducking_for_speaker", "siri_recording_flexibility"))
    _save(path, flags, plistlib.FMT_XML)


def stage_thermal(root15, root18, se2, stage, model: str) -> None:
    if model not in MODELS:
        raise ValueError(f"Unsupported thermal model {model}")
    relative = THERMAL / f"{model}AP-Info.plist"
    original = Path(root15) / relative
    se2_tpl = Path(se2) / THERMAL / "D79AP-Info.plist"
    j171_tpl = Path(root18) / THERMAL / "J171AP-Info.plist"
    if original.is_file():
        config = _load(original)
    elif j171_tpl.is_file():
        config = _load(j171_tpl)
    else:
        config = _load(se2_tpl)
    threshold = "UPOMitigationsThresholdWRa"
    clamp = config.setdefault("contextualClampParams", {})
    upo_val = clamp.get(threshold)
    if se2_tpl.is_file() and "batteryParams" not in clamp:
        bp_src = _load(se2_tpl).get("contextualClampParams", {}).get("batteryParams")
        if isinstance(bp_src, dict):
            bp = deepcopy(bp_src)
            if upo_val is not None:
                bp.setdefault(threshold, {})["-1"] = upo_val
            clamp["batteryParams"] = bp
    elif upo_val is not None:
        clamp.setdefault("batteryParams", {}).setdefault(threshold, {})["-1"] = upo_val
    _save(Path(stage) / relative, config)


def stage_profiles(root18, stage) -> None:
    for relative in (JETSAM, *(TIMING / f"J171.{kind}.plist" for kind in TIMING_KINDS)):
        source = Path(root18) / relative
        if not source.is_file():
            continue
        folder = Path(stage) / relative.parent
        folder.mkdir(parents=True, exist_ok=True)
        for model in MODELS:
            target = folder / source.name.replace("J171", model)
            if target.is_symlink():
                target.unlink()
            shutil.copy2(source, target)
            target.chmod(0o644)
