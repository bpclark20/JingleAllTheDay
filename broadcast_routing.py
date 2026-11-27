"""Broadcast-route knowledge shared by the Options and Audio Diagnostics UIs.

The in-app mixer (microphone + jingles) runs in the PortAudio engine on every
platform; what differs per platform is how a user creates the virtual device
that carries that mix into Discord/OBS (a PulseAudio/PipeWire null sink on
Linux, a VB-CABLE driver on Windows). Platform-specific guidance lives in
``virtual_device_guide()`` so another platform can be added in one place.
"""

from __future__ import annotations

import shutil
import sys
from dataclasses import dataclass, field

import sample_pad_audio_engine as _sp_engine_mod

_VIRTUAL_AUDIO_KEYWORDS = (
    "broadcast",
    "blackhole",
    "cable",
    "dante",
    "jack",
    "loopback",
    "monitor",
    "null",
    "sink",
    "soundflower",
    "vb-audio",
    "virtual",
    "voicemeeter",
)


def is_virtual_audio_device_name(name: str) -> bool:
    normalized = name.strip().casefold()
    if not normalized:
        return False
    if any(keyword in normalized for keyword in _VIRTUAL_AUDIO_KEYWORDS):
        return True

    # On Linux, Qt friendly labels for null sinks can be shortened or cleaned up
    # compared with the PortAudio device names. If a matching PortAudio output has
    # a corresponding .monitor input, treat it as a virtual sink.
    if sys.platform.startswith("linux") and _sp_engine_mod.is_available():
        try:
            devices = _sp_engine_mod.list_audio_devices()
        except Exception:
            devices = []
        candidate_names = {
            str(dev.get("name", "")).strip().casefold()
            for dev in devices
            if str(dev.get("name", "")).strip()
        }
        for candidate in candidate_names:
            if normalized not in candidate and candidate not in normalized:
                continue
            if f"{candidate}.monitor" in candidate_names:
                return True
            if candidate.endswith("broadcast") or candidate.endswith("sink"):
                return True
    return False


def format_audio_device_label(name: str) -> str:
    if is_virtual_audio_device_name(name):
        return f"[Virtual] {name}"
    return name


def broadcast_route_warnings(
    live_device: str,
    broadcast_device: str,
    mixer_enabled: bool,
    microphone_device: str = "",
) -> list[str]:
    live_device = live_device.strip()
    broadcast_device = broadcast_device.strip()
    warnings: list[str] = []
    if not mixer_enabled:
        warnings.append(
            "Mixer mode is off, so microphone audio will not be sent to the Broadcast Device until mixer mode is enabled."
        )
    if not broadcast_device:
        if live_device and not is_virtual_audio_device_name(live_device):
            warnings.append(
                "No Broadcast Device is selected. Microphone broadcast and mirrored main-window playback will follow the Live Device, which may not be suitable for Discord/OBS style capture unless it is a virtual sink."
            )
    else:
        if not is_virtual_audio_device_name(broadcast_device):
            warnings.append(
                "Broadcast Device does not look like a virtual or loopback device. Physical playback devices usually do not behave like isolated broadcast feeds."
            )
        if broadcast_device.casefold() == live_device.casefold():
            warnings.append(
                "Broadcast Device matches the Live Device, so local monitoring and broadcast routing are not isolated from each other."
            )
    if microphone_device.strip() and is_virtual_cable_return(microphone_device):
        warnings.append(
            "The mixer Microphone is set to a virtual cable's recording side. That feeds the broadcast mix back into itself; pick your real microphone instead."
        )
    warnings.append(
        "In Live mode, main library jingles and sample pads are mirrored to the Broadcast Device and mixed with the microphone; the Live Device stays your local monitor. Preview mode is never sent to the Broadcast Device. Use the Broadcast Mix window to balance microphone and jingle levels."
    )
    return warnings


# Windows has no built-in way to create a virtual audio device; VB-Audio's
# free VB-CABLE driver is the common choice. Its playback side is the
# "CABLE Input" device (what this app plays into) and its recording side is
# "CABLE Output" (what Discord/OBS listen to). Voicemeeter exposes the same
# pattern as "VoiceMeeter Input"/"VoiceMeeter Output".
_WINDOWS_CABLE_PLAYBACK_KEYS = ("cable input", "voicemeeter input", "voicemeeter vaio")
_WINDOWS_CABLE_RECORDING_KEYS = ("cable output", "voicemeeter output")
VB_CABLE_DOWNLOAD_URL = "https://vb-audio.com/Cable/"


def is_virtual_cable_return(name: str) -> bool:
    """True for a virtual cable's recording side (the end Discord should use)."""
    normalized = name.strip().casefold()
    return any(key in normalized for key in _WINDOWS_CABLE_RECORDING_KEYS)


def find_windows_virtual_cable(output_names: list[str]) -> str:
    """Return the first output that looks like a virtual cable's playback side."""
    for name in output_names:
        normalized = name.strip().casefold()
        if any(key in normalized for key in _WINDOWS_CABLE_PLAYBACK_KEYS):
            return name.strip()
    return ""


@dataclass(frozen=True)
class VirtualDeviceGuide:
    """How to create, inspect and remove broadcast devices on one platform."""

    title: str
    assistant_lines: list[str]
    workflow_notes: list[str] = field(default_factory=list)
    # Shell snippets offered on copy buttons; empty means no button.
    create_commands: str = ""
    delete_commands: str = ""
    list_commands: str = ""
    # (button label, URL) pairs opened with the desktop's URL handler.
    links: tuple[tuple[str, str], ...] = ()


_PACTL_CREATE_COMMANDS = (
    'pactl load-module module-null-sink sink_name=JingleBroadcast sink_properties=device.description="Jingle Broadcast"',
    'pactl load-module module-remap-source master=JingleBroadcast.monitor source_name=JingleMic source_properties=device.description="Jingle Mic"',
)
_PACTL_DELETE_COMMANDS = (
    "for id in $(pactl list short modules | awk '/module-remap-source/ && /source_name=JingleMic/ {print $1}'); do pactl unload-module \"$id\"; done",
    "for id in $(pactl list short modules | awk '/module-null-sink/ && /sink_name=JingleBroadcast/ {print $1}'); do pactl unload-module \"$id\"; done",
)
_PACTL_LIST_COMMANDS = (
    "pactl list short sinks",
    "pactl list short sources",
)


def _linux_guide() -> VirtualDeviceGuide:
    if shutil.which("pactl"):
        assistant_lines = [
            "Create both the broadcast sink and a Discord-friendly source:",
            *_PACTL_CREATE_COMMANDS,
            "List sinks and sources after creating them:",
            *_PACTL_LIST_COMMANDS,
            "In Discord, select Jingle Mic as the input device. In Audacity, Jingle Mic or JingleBroadcast.monitor should work.",
            "If Discord was already open, fully quit and reopen it after creating the new source so it refreshes its device list.",
            "Delete the devices later with the Copy Delete Broadcast Devices button in Audio Diagnostics.",
        ]
    else:
        assistant_lines = [
            "`pactl` was not found. Install PulseAudio/PipeWire user tools to create and inspect null sinks."
        ]
    return VirtualDeviceGuide(
        title="Linux Virtual Sink Assistant",
        assistant_lines=assistant_lines,
        workflow_notes=[
            "On Linux, create both the sink and the Jingle Mic remapped source, then select Jingle Mic in Discord or other chat apps.",
            "Audacity can usually record from either Jingle Mic or the raw JingleBroadcast.monitor source.",
        ],
        create_commands="\n".join(_PACTL_CREATE_COMMANDS),
        delete_commands="\n".join(_PACTL_DELETE_COMMANDS),
        list_commands="\n".join(_PACTL_LIST_COMMANDS),
    )


def _portaudio_output_names() -> list[str]:
    if not _sp_engine_mod.is_available():
        return []
    try:
        devices = _sp_engine_mod.list_audio_devices(channel_key="max_output_channels")
    except Exception:
        return []
    return [str(dev.get("name", "")).strip() for dev in devices if str(dev.get("name", "")).strip()]


def _windows_guide() -> VirtualDeviceGuide:
    cable = find_windows_virtual_cable(_portaudio_output_names())
    if cable:
        assistant_lines = [
            f"A virtual cable is installed: {cable}",
            "1. Options > Broadcast Device: choose CABLE Input (VB-Audio Virtual Cable). The Broadcast Mix window has a one-click button for this.",
            "2. Options > Live Device: choose your headphones/speakers so you still hear jingles locally.",
            "3. Options > Microphone: choose your real microphone (not CABLE Output), and turn on Mixer Mode.",
            "4. Discord > User Settings > Voice & Video > Input Device: choose CABLE Output (VB-Audio Virtual Cable).",
            "5. Open Broadcast Mix to balance the microphone against the jingles while watching the meters.",
        ]
    else:
        assistant_lines = [
            "No virtual cable was found. Windows needs a virtual audio driver to carry the mix into Discord/OBS:",
            f"1. Download and install VB-CABLE (free) from {VB_CABLE_DOWNLOAD_URL}, then run VBCABLE_Setup_x64.exe as administrator.",
            "2. Reboot, then reopen JingleAllTheDay and this report.",
            "3. Set Broadcast Device = CABLE Input, Live Device = your headphones, Microphone = your real mic, and enable Mixer Mode.",
            "4. In Discord, set Input Device = CABLE Output (VB-Audio Virtual Cable).",
        ]
    assistant_lines += [
        "Keep CABLE Input from being your Windows default playback device, or every system sound goes to Discord.",
        "If Discord was already open, restart it so it sees the new device. Consider turning off Discord's noise suppression, which can eat jingles.",
    ]
    return VirtualDeviceGuide(
        title="Windows Virtual Cable Assistant",
        assistant_lines=assistant_lines,
        workflow_notes=[
            "On Windows, the app plays the mic + jingle mix into CABLE Input; Discord or OBS records it from CABLE Output.",
            "In Discord, make sure Input Device is CABLE Output and not your real microphone, or you'll be heard twice.",
        ],
        list_commands="Get-CimInstance Win32_SoundDevice | Select-Object Name, Status",
        links=(
            ("Get VB-CABLE", VB_CABLE_DOWNLOAD_URL),
            ("Windows Sound Settings", "ms-settings:sound"),
        ),
    )


def virtual_device_guide() -> VirtualDeviceGuide | None:
    """Return setup guidance for this platform, or None if there is none yet."""
    if sys.platform.startswith("linux"):
        return _linux_guide()
    if sys.platform == "win32":
        return _windows_guide()
    return None


if __name__ == "__main__":
    print("This module is a helper and is not meant to be run directly.")
    print("Launch app.py to start JingleAllTheDay.")
    raise SystemExit(1)
