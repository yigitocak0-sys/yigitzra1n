#!/usr/bin/env python3
"""Programmatic plist transforms for yigitzra1n iOS 26.7.5 (23H250) A10 overlays.

Follows the architecture of targets/d111_ios18/tools/a10_overlay_plists.py.
Keeps stock thermal throttling ENABLED by default.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
import json
import os
from pathlib import Path
import plistlib
import shutil
import sys
from typing import Dict, List, Optional, Tuple

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

try:
    import a10_perf_opt_ios26 as perf_opt26  # type: ignore
except ImportError:
    perf_opt26 = None


MODELS = ("D101", "D111", "D10", "D11")
BOARD_TO_MODEL = {
    "d111ap": "D111",
    "d101ap": "D101",
    "d11ap": "D11",
    "d10ap": "D10",
}
LIBRARY = Path("System/Library")
FRAMEWORKS = LIBRARY / "PrivateFrameworks"
CAPTURE = FRAMEWORKS / "CMCapture.framework"
PANORAMA = FRAMEWORKS / "ACTFramework.framework"
THERMAL = LIBRARY / "ThermalMonitor"
TIMING = LIBRARY / "EventTimingProfiles"
DAEMONS = LIBRARY / "LaunchDaemons"
TIMING_KINDS = ("Default", "Pencil", "Touch")
VIRTUAL_AUDIO = LIBRARY / "FeatureFlags/Domain/VirtualAudio.plist"
MESSAGE_PROTECTION = LIBRARY / "FeatureFlags/Domain/MessageProtection.plist"
CELLULAR = FRAMEWORKS / "SettingsCellularUI.framework/Cellular.loctable"
BIOMETRICKIT_DAEMON = DAEMONS / "com.apple.biometrickitd.plist"

# Donor iPad product tags to search inside iPadOS 26.7.5 root.dmg (A12X J317/J320 + A10 J171/J172).
DONOR_CAMERA_TAGS = ("J317", "J320", "J171", "J172")
DONOR_PROFILE_TAGS = ("J317", "J320", "J171", "J172")
DONOR_THERMAL_TAGS = ("J317AP", "J320AP", "J171AP", "J172AP")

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


def _load(path) -> dict:
    with Path(path).open("rb") as stream:
        return plistlib.load(stream)


def _save(path, data, fmt=plistlib.FMT_BINARY) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(plistlib.dumps(data, fmt=fmt))


def _remove(mapping: dict, keys) -> None:
    for key in keys:
        mapping.pop(key, None)


def _find_first_file(root: Path, candidates) -> Optional[Path]:
    for rel in candidates:
        p = root / rel
        if p.is_file():
            return p
    return None


def _name_device(device: dict, allow_dual_fusion: bool = True) -> None:
    special = {3: "Back Telephoto Camera", 4: "Back Dual Camera"}.get(device.get("deviceType"))
    if special:
        device.update(uniqueName=special, baseCaptureDeviceUniqueName="Back Camera")
        device.setdefault("visionDataDeliverySupported", False)
        device.setdefault("stillImageNoiseReductionAndFusionScheme", 2)
        _remove(device, ("deviceType", "baseCaptureDeviceUniqueID", "synchronizedStreamUniqueIDs"))
        return
    position = {1: "Back Camera", 2: "Front Camera"}.get(device.get("position"))
    name = device.get("localizedName") or position
    if device.get("mediaType") == "soun":
        name = "Microphone"
    if name:
        device["uniqueName"] = name
    _remove(device, ("position", "modelID", "localizedName", "uniqueID"))


def _capture_formats(device: dict):
    streams = device.get("MultiStream", {})
    for key in ("FigCaptureStreamFormats", "AVCaptureDeviceFormats"):
        entries = streams.get(key, [])
        if isinstance(entries, dict):
            entries = entries.values()
        for entry in entries or ():
            if isinstance(entry, dict):
                yield entry


def convert_avcapture_plist(src_path: str, dst_path: str, dual_cam: Optional[bool] = None) -> None:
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
        is_front = is_video and dev_type not in (3, 4) and (
            position == 2
            or unique_id == "com.apple.avfoundation.avcapturedevice.built-in_video:1"
        )
        is_telephoto = is_video and dev_type == 3
        is_dual_virtual = is_video and dev_type == 4
        if has_dual:
            if is_rear_wide or is_front or is_dual_virtual:
                device["stillImageNoiseReductionAndFusionScheme"] = 2
            if is_telephoto:
                device["PortraitEffectsMatteMainImageDownscalingFactor"] = 2
                formats = device.get("MultiStream", {}).get("AVCaptureDeviceFormats")
                if isinstance(formats, dict) and isinstance(formats.get("12MP"), dict):
                    formats["12MP"].pop("StereoFusionSupported", None)
        else:
            if is_rear_wide or is_front:
                device["stillImageNoiseReductionAndFusionScheme"] = 2
            if is_rear_wide:
                device.setdefault("needsPhotoTNR", False)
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


def convert_camerasetup_plist(donor26_path: str, out_path: str, ios15_path: Optional[str],
                              dual_cam: bool = True) -> None:
    config = _load(donor26_path)
    original = _load(ios15_path) if ios15_path and Path(ios15_path).is_file() else {}
    hardware = original.get("TuningParameters", {})
    sensors = hardware.get("DefaultSensorIDs") or original.get("DefaultSensorIDs", {})
    tuning = config.get("TuningParameters", {})
    donors = tuning.get("DefaultSensorIDs", {})
    ports = {"PortTypeBack": "0x0303", "PortTypeFront": "0x0314"}
    if dual_cam:
        ports["PortTypeBackTelephoto"] = "0x0313"
    for port, default in ports.items():
        source = port[:-9] if port.endswith("Telephoto") else port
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


def stage_cameras(root15, root26, stage, model: str) -> Dict[str, bool]:
    result = {"avcapture": False, "camerasetup": False, "firebreak": False}
    if model not in MODELS:
        raise ValueError(f"Unsupported camera model {model}")
    root15_p = Path(root15)
    root26_p = Path(root26)
    stage_p = Path(stage)
    source = root15_p / CAPTURE / model
    target = stage_p / CAPTURE / model
    dual_cam = model in ("D111", "D11")

    av_src = source / "AVCaptureSession.plist"
    if av_src.is_file():
        convert_avcapture_plist(str(av_src), str(target / "AVCaptureSession.plist"), dual_cam=dual_cam)
        for alias in DONOR_CAMERA_TAGS:
            folder = target.parent / alias
            folder.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(target / "AVCaptureSession.plist", folder / "AVCaptureSession.plist")
        result["avcapture"] = True

    setup_donor = _find_first_file(
        root26_p, [CAPTURE / tag / "CameraSetup.plist" for tag in DONOR_CAMERA_TAGS]
    )
    if setup_donor is not None:
        setup_15 = source / "CameraSetup.plist"
        convert_camerasetup_plist(
            str(setup_donor),
            str(target / "CameraSetup.plist"),
            str(setup_15) if setup_15.is_file() else None,
            dual_cam=dual_cam,
        )
        result["camerasetup"] = True

    firebreak = _find_first_file(
        root26_p, [PANORAMA / tag / "firebreak-Configuration.plist" for tag in DONOR_CAMERA_TAGS]
    )
    if firebreak is not None:
        config = _load(firebreak)
        config.update(ACTFrameWidth=4032, ACTFrameHeight=3024, ACTPanoramaMaxWidth=16382)
        _save(stage_p / PANORAMA / model / firebreak.name, config)
        result["firebreak"] = True

    return result


def patch_haptics_plist(path: str) -> bool:
    p = Path(path)
    if not p.is_file():
        return False
    config = _load(p)
    events = config.get("Events")
    if not events or not isinstance(events, list):
        return False
    layers = events[0].get("Layers", [])
    locality = "DefaultWithFullStrength"
    if any(isinstance(item, dict) and item.get("Locality") == locality for item in layers):
        return False
    templates = {item.get("Name"): item for item in layers if isinstance(item, dict)}
    added = False
    for name, type_id in (
        ("FullGamut Sine Lookup", 93),
        ("FullGamut Sine Transient", 94),
        ("Default Taps", 104),
    ):
        if name not in templates:
            continue
        layer = deepcopy(templates[name])
        layer.update(Name=locality + " " + name.partition(" ")[2], Locality=locality, LayerTypeID=type_id)
        if name == "Default Taps":
            for item in (layer, *layer.get("Zones", [])):
                if isinstance(item, dict):
                    item.pop("LocalityGain", None)
        layers.append(layer)
        added = True
    if added:
        _save(p, config)
    return added


def _iphone_strings(value):
    if isinstance(value, str):
        return value.replace("iPad", "iPhone")
    if isinstance(value, dict):
        return {k: _iphone_strings(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_iphone_strings(v) for v in value]
    return value


def _collect_loctable_locales(table: dict) -> Dict[str, dict]:
    grouped: Dict[str, dict] = {}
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


def _merge_locale_variants(ipad_variants: Optional[dict], se2_variants: Optional[dict]) -> dict:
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


def patch_loctable_iphone(path: str, se2_path: Optional[str] = None) -> bool:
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


def stage_iphone_loctables(root26, se2, stage) -> Tuple[int, int, int]:
    merged_cnt = 0
    copied_cnt = 0
    asset_cnt = 0
    root26_p = Path(root26)
    se2_p = Path(se2)
    stage_p = Path(stage)

    for rel in (str(CELLULAR), *IPHONE_LOCTABLES):
        src26 = root26_p / rel
        src_se2 = se2_p / rel
        dst = stage_p / rel
        if not src26.is_file() and not src_se2.is_file():
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        if src26.is_file():
            shutil.copy2(src26, dst)
            if rel == str(CELLULAR):
                shutil.copy2(src26, Path(str(dst) + ".ipad"))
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


def patch_virtual_audio_flags(path) -> bool:
    p = Path(path)
    if not p.is_file():
        return False
    flags = _load(p)
    _remove(flags, ("siri_ducking_for_speaker", "siri_recording_flexibility"))
    _save(p, flags, plistlib.FMT_XML)
    return True


def patch_message_protection_flags(path) -> bool:
    """Disable Kyber1024 SEP feature flags unsupported on A10 SEP (prevents identityservicesd SIGTRAP)."""
    p = Path(path)
    if not p.is_file():
        return False
    flags = _load(p)
    for key in ("KyberInTheSEPRatchetingKeys", "KyberInTheSEPRegisteredKeys"):
        flags[key] = {"Enabled": False}
    _save(p, flags, plistlib.FMT_XML)
    return True


def patch_biometrickitd_mesa(root26, se2, stage) -> bool:
    """Stage biometrickitd LaunchDaemon plist configured for Touch ID (Mesa).

    Stages official SE 2 iOS 26.6.2 com.apple.biometrickitd.mesa.plist into
    Library/LaunchDaemons/ so launchd advertises com.apple.biometrickitd on
    A10 Mesa hardware (prevents SpringBoard/backboardd BiometricKit XPC deadlock).
    """
    mesa_rel = Path("System/Library/LaunchDaemons/com.apple.biometrickitd.mesa.plist")
    se2_mesa = Path(se2) / mesa_rel
    dst = Path(stage) / "Library/LaunchDaemons/com.apple.biometrickitd.mesa.plist"
    if se2_mesa.is_file():
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(se2_mesa, dst)
        dst.chmod(0o644)
        return True
    se2_p = Path(se2) / BIOMETRICKIT_DAEMON
    root26_p = Path(root26) / BIOMETRICKIT_DAEMON
    src = se2_p if se2_p.is_file() else (root26_p if root26_p.is_file() else None)
    if src is None:
        return False
    data = _load(src)
    events = data.get("LaunchEvents")
    if isinstance(events, dict):
        for k in list(events.keys()):
            if "pearl" in k.lower():
                events.pop(k, None)
    env = data.setdefault("EnvironmentVariables", {})
    if isinstance(env, dict):
        env.setdefault("BIOMETRICKIT_HARDWARE", "mesa")
    data["Disabled"] = False
    _save(dst, data, plistlib.FMT_BINARY)
    dst.chmod(0o644)
    return True


def stage_thermal(root15, root26, se2, stage, model: str, disable_throttling: bool = False) -> bool:
    """Stage stock-safe thermal profile for A10.

    Stock thermal throttling is ALWAYS kept ENABLED by default.
    """
    if model not in MODELS:
        raise ValueError(f"Unsupported thermal model {model}")
    if disable_throttling:
        raise ValueError("disable_thermal_throttling is disabled by policy; keep stock thermal throttling enabled.")
    relative = THERMAL / f"{model}AP-Info.plist"
    original = Path(root15) / relative
    se2_tpl = Path(se2) / THERMAL / "D79AP-Info.plist"
    donor_tpl = _find_first_file(
        Path(root26), [THERMAL / f"{tag}-Info.plist" for tag in DONOR_THERMAL_TAGS]
    )
    if se2_tpl.is_file():
        config = _load(se2_tpl)
    elif donor_tpl is not None:
        config = _load(donor_tpl)
    elif original.is_file():
        config = _load(original)
    else:
        return False

    # Preserve A10 UPOMitigationsThresholdWRa from iOS 15 profile if present, while keeping iOS 26 schema (dtBacklight=0).
    orig_upo = None
    if original.is_file():
        orig_upo = _load(original).get("contextualClampParams", {}).get("UPOMitigationsThresholdWRa")

    # Enforce stock-safe thermal clamping; never disable thermal throttling by default.
    config.pop("disable_thermal_throttling", None)
    threshold = "UPOMitigationsThresholdWRa"
    clamp = config.setdefault("contextualClampParams", {})
    upo_val = orig_upo if orig_upo is not None else clamp.get(threshold)
    if se2_tpl.is_file() and "batteryParams" not in clamp:
        bp_src = _load(se2_tpl).get("contextualClampParams", {}).get("batteryParams")
        if isinstance(bp_src, dict):
            bp = deepcopy(bp_src)
            if upo_val is not None:
                bp.setdefault(threshold, {})["-1"] = upo_val
            clamp["batteryParams"] = bp
    elif upo_val is not None:
        clamp.setdefault("batteryParams", {}).setdefault(threshold, {})["-1"] = upo_val

    dst = Path(stage) / relative
    _save(dst, config)
    dst.chmod(0o644)
    return True


def stage_profiles(root26, stage) -> Dict[str, int]:
    """Copy donor jetsamproperties and EventTimingProfiles to D101/D111/D10/D11."""
    counts = {"jetsam": 0, "event_timing": 0}
    root26_p = Path(root26)
    stage_p = Path(stage)

    jetsam_src = _find_first_file(
        root26_p, [DAEMONS / f"com.apple.jetsamproperties.{tag}.plist" for tag in DONOR_PROFILE_TAGS]
    )
    if jetsam_src is not None:
        folder = stage_p / DAEMONS
        folder.mkdir(parents=True, exist_ok=True)
        for model in MODELS:
            target = folder / f"com.apple.jetsamproperties.{model}.plist"
            if target.is_symlink():
                target.unlink()
            shutil.copy2(jetsam_src, target)
            target.chmod(0o644)
            counts["jetsam"] += 1

    for kind in TIMING_KINDS:
        src = _find_first_file(
            root26_p, [TIMING / f"{tag}.{kind}.plist" for tag in DONOR_PROFILE_TAGS]
        )
        if src is None:
            continue
        folder = stage_p / TIMING
        folder.mkdir(parents=True, exist_ok=True)
        for model in MODELS:
            target = folder / f"{model}.{kind}.plist"
            if target.is_symlink():
                target.unlink()
            shutil.copy2(src, target)
            target.chmod(0o644)
            counts["event_timing"] += 1
    return counts


def stage_all_plists(
    board: str,
    root26_mount: Path,
    ios15_dir: Path,
    se2_dir: Path,
    out_dir: Path,
    perf_profile: str = "balanced",
) -> Dict[str, object]:
    model = BOARD_TO_MODEL[board]
    out_dir.mkdir(parents=True, exist_ok=True)

    summary: Dict[str, object] = {
        "board": board,
        "model": model,
        "thermal_throttling": "stock_enabled",
        "perf_profile": perf_profile,
        "cameras": {},
        "profiles": {},
        "thermal_staged": False,
        "virtual_audio_flags": False,
        "message_protection_flags": False,
        "biometrickitd_mesa": False,
        "haptics_patched": False,
        "audio_tuning_links": [],
        "loctables": {},
        "perf_opt": {},
    }

    summary["cameras"] = stage_cameras(ios15_dir, root26_mount, out_dir, model)
    summary["profiles"] = stage_profiles(root26_mount, out_dir)
    summary["thermal_staged"] = stage_thermal(ios15_dir, root26_mount, se2_dir, out_dir, model)

    va_src = root26_mount / VIRTUAL_AUDIO
    if va_src.is_file():
        va_dst = out_dir / VIRTUAL_AUDIO
        va_dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(va_src, va_dst)
        summary["virtual_audio_flags"] = patch_virtual_audio_flags(va_dst)

    mp_src = root26_mount / MESSAGE_PROTECTION
    if mp_src.is_file():
        mp_dst = out_dir / MESSAGE_PROTECTION
        mp_dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(mp_src, mp_dst)
        summary["message_protection_flags"] = patch_message_protection_flags(mp_dst)

    summary["biometrickitd_mesa"] = patch_biometrickitd_mesa(root26_mount, se2_dir, out_dir)

    hapt_src = ios15_dir / f"Library/Audio/Tunings/{model}/Haptics/hapticengineconfig.plist"
    if hapt_src.is_file():
        hapt_dst = out_dir / f"Library/Audio/Tunings/{model}/Haptics/hapticengineconfig.plist"
        hapt_dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(hapt_src, hapt_dst)
        summary["haptics_patched"] = patch_haptics_plist(str(hapt_dst))

    generic_hapt_src = ios15_dir / "Library/Audio/Tunings/Generic/Haptics"
    generic_hapt_count = 0
    if generic_hapt_src.is_dir():
        generic_hapt_dst = out_dir / "Library/Audio/Tunings/Generic/Haptics"
        generic_hapt_dst.mkdir(parents=True, exist_ok=True)
        for item in sorted(generic_hapt_src.rglob("*")):
            if item.is_file():
                rel_h = item.relative_to(generic_hapt_src)
                dst_h = generic_hapt_dst / rel_h
                dst_h.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(item, dst_h)
                dst_h.chmod(0o644)
                generic_hapt_count += 1
    summary["generic_haptics_files"] = generic_hapt_count

    # Symlink donor iPad tuning folders (J317, J320, J171, J172) to board's real A10 tuning directory.
    tunings_root = out_dir / "Library/Audio/Tunings"
    tunings_root.mkdir(parents=True, exist_ok=True)
    tuning_links: List[str] = []
    for alias in DONOR_PROFILE_TAGS:
        lp = tunings_root / alias
        if lp.is_symlink() or lp.is_file():
            lp.unlink()
        elif lp.is_dir():
            shutil.rmtree(lp)
        os.symlink(model, lp)
        tuning_links.append(alias)
    summary["audio_tuning_links"] = tuning_links

    merged_cnt, copied_cnt, asset_cnt = stage_iphone_loctables(root26_mount, se2_dir, out_dir)
    summary["loctables"] = {
        "merged": merged_cnt,
        "copied": copied_cnt,
        "assets": asset_cnt,
    }

    if perf_opt26 is not None:
        summary["perf_opt"] = perf_opt26.apply_a10_perf_profile(
            board=board,
            root26_mount=root26_mount,
            stage_dir=out_dir,
            profile=perf_profile,
        )
    return summary


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(
        description="Programmatic plist transforms for iOS 26.7.5 (23H250) A10 overlays."
    )
    ap.add_argument("--board", default="d111ap", choices=sorted(BOARD_TO_MODEL.keys()))
    ap.add_argument("--root26-mount", required=True, type=Path, help="Mounted iPadOS 26.7.5 root.dmg")
    ap.add_argument("--ios15-dir", required=True, type=Path, help="Extracted iOS 15.8.8 files directory")
    ap.add_argument("--se2-dir", required=True, type=Path, help="Extracted SE 2 iOS 26.6.2 files directory")
    ap.add_argument("--out-dir", required=True, type=Path, help="Staging output directory")
    ap.add_argument("--perf-profile", default="balanced", choices=["balanced", "ultra", "stock"])
    args = ap.parse_args(argv)

    summary = stage_all_plists(
        board=args.board,
        root26_mount=args.root26_mount,
        ios15_dir=args.ios15_dir,
        se2_dir=args.se2_dir,
        out_dir=args.out_dir,
        perf_profile=args.perf_profile,
    )
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
