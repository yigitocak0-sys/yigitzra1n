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

ROOT_PLISTS = [
    str(CAPTURE / "J171/CameraSetup.plist"),
    str(PANORAMA / "J171/firebreak-Configuration.plist"),
    str(THERMAL / "J171AP-Info.plist"),
    str(VIRTUAL_AUDIO),
    str(CELLULAR),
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


def _name_device(device: dict) -> None:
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


def _capture_formats(device):
    streams = device.get("MultiStream", {})
    for key in ("FigCaptureStreamFormats", "AVCaptureDeviceFormats"):
        entries = streams.get(key, [])
        if isinstance(entries, dict):
            entries = entries.values()
        for entry in entries or ():
            if isinstance(entry, dict):
                yield entry


def convert_avcapture_plist(src_path: str, dst_path: str):
    config = _load(src_path)
    devices = config.get("AVCaptureDevices", [])
    for index, device in enumerate(devices):
        if index in (0, 3):
            device["stillImageNoiseReductionAndFusionScheme"] = 2
        if index == 2 and len(devices) > 3:
            device["PortraitEffectsMatteMainImageDownscalingFactor"] = 2
            formats = device.get("MultiStream", {}).get("AVCaptureDeviceFormats")
            if isinstance(formats, dict) and isinstance(formats.get("12MP"), dict):
                formats["12MP"].pop("StereoFusionSupported", None)
        _name_device(device)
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
    convert_avcapture_plist(source / session, target / session)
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


def patch_loctable_iphone(path: str):
    table = _load(path)
    additions = {k.removesuffix("~ipad"): _iphone_strings(v) for k, v in table.items()
                 if k.endswith("~ipad") and k.removesuffix("~ipad") not in table}
    table.update(additions)
    changed = bool(additions)
    for locale in table.values():
        if isinstance(locale, dict) and "CURRENT_DATA_PERIOD" in locale and "CURRENT_CALL_PERIOD" not in locale:
            locale["CURRENT_CALL_PERIOD"] = locale["CURRENT_DATA_PERIOD"]
            changed = True
    if changed:
        _save(path, table)


def patch_virtual_audio_flags(path) -> None:
    flags = _load(path)
    _remove(flags, ("siri_ducking_for_speaker", "siri_recording_flexibility"))
    _save(path, flags, plistlib.FMT_XML)


def stage_thermal(root15, root18, se2, stage, model: str) -> None:
    if model not in MODELS:
        raise ValueError(f"Unsupported thermal model {model}")
    template = Path(se2) / THERMAL / "D79AP-Info.plist"
    if not template.is_file():
        template = Path(root18) / THERMAL / "J171AP-Info.plist"
    config = _load(template)
    relative = THERMAL / f"{model}AP-Info.plist"
    original = Path(root15) / relative
    threshold = "UPOMitigationsThresholdWRa"
    if original.is_file():
        value = _load(original).get("contextualClampParams", {}).get(threshold)
        if value is not None:
            clamp = config.setdefault("contextualClampParams", {})
            battery = clamp.setdefault("batteryParams", {})
            battery.setdefault(threshold, {})["-1"] = value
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
