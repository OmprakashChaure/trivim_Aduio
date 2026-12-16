"""Windows audio endpoints, through PortAudio's WASAPI support."""
from __future__ import annotations

import threading
import winreg
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal, Protocol

import pyaudiowpatch as pyaudio

Source = Literal["microphone", "system"]
LOOPBACK_SUFFIX = " [Loopback]"

# PortAudio keeps one state for the whole process and crashes it when two threads set up, list, open or close at once.
_portaudio = threading.RLock()


class CaptureError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(code)
        self.code = code
        self.message = message


MICROPHONE_CONSENT = r"SOFTWARE\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone"
PERMISSION_ADVICE = (
    "Windows is set to keep desktop apps from using the microphone. Open Windows Settings, then Privacy > Microphone "
    "(Windows 11: Privacy & security > Microphone), turn on microphone access and \"Let desktop apps access your microphone\", then try again."
)


def microphone_blocked() -> bool:
    """Whether a Windows privacy switch is off. Windows reports this only as a general failure, or as silence."""
    for root, key in (
        (winreg.HKEY_LOCAL_MACHINE, MICROPHONE_CONSENT), (winreg.HKEY_CURRENT_USER, MICROPHONE_CONSENT),
        (winreg.HKEY_CURRENT_USER, MICROPHONE_CONSENT + r"\NonPackaged"),
    ):
        try:
            with winreg.OpenKey(root, key) as opened:
                if winreg.QueryValueEx(opened, "Value")[0] == "Deny":
                    return True
        except OSError:
            continue  # Never set, which means allowed.
    return False


@dataclass(frozen=True, slots=True)
class AudioDevice:
    """`id` is the Windows name: PortAudio's own numbers change when devices come and go."""

    id: str
    source: Source
    is_default: bool
    index: int
    channels: int
    sample_rate: int


class InputStream(Protocol):
    device: AudioDevice

    def start(self) -> None: ...

    def stop(self) -> None: ...

    def close(self) -> None: ...

    def is_active(self) -> bool: ...


class AudioSystem(Protocol):
    """Opened, used and closed by one thread. Audio arrives on a thread of its own."""

    def devices(self) -> list[AudioDevice]: ...

    def open(self, device: AudioDevice, on_audio: Callable[[bytes], None]) -> InputStream: ...

    def close(self) -> None: ...


class _WasapiStream:
    def __init__(self, stream: pyaudio.Stream, device: AudioDevice):
        self._stream = stream
        self.device = device

    def start(self) -> None:
        with _portaudio:
            self._stream.start_stream()

    def stop(self) -> None:
        try:
            with _portaudio:
                self._stream.stop_stream()
        except OSError:
            pass  # An unplugged device cannot be stopped.

    def close(self) -> None:
        try:
            with _portaudio:
                self._stream.close()
        except OSError:
            pass

    def is_active(self) -> bool:
        try:
            return self._stream.is_active()
        except OSError:
            return False


class WindowsAudio:
    def __init__(self) -> None:
        with _portaudio:
            self._audio = pyaudio.PyAudio()

    def devices(self) -> list[AudioDevice]:
        try:
            with _portaudio:
                wasapi = self._audio.get_host_api_info_by_type(pyaudio.paWASAPI)
                every = [self._audio.get_device_info_by_index(i) for i in range(self._audio.get_device_count())]
        except OSError:
            return []
        default_input = wasapi["defaultInputDevice"]
        default_output = next((d["name"] for d in every if d["index"] == wasapi["defaultOutputDevice"]), None)
        found = []
        for device in every:
            if device["hostApi"] != wasapi["index"] or not device["maxInputChannels"]:
                continue
            loopback = device.get("isLoopbackDevice", False)
            name = device["name"].removesuffix(LOOPBACK_SUFFIX) if loopback else device["name"]
            found.append(AudioDevice(
                id=name, source="system" if loopback else "microphone",
                is_default=name == default_output if loopback else device["index"] == default_input,
                index=device["index"], channels=device["maxInputChannels"], sample_rate=int(device["defaultSampleRate"]),
            ))
        return found

    def open(self, device: AudioDevice, on_audio: Callable[[bytes], None]) -> InputStream:
        def received(data, _frames, _times, _status):
            on_audio(data)
            return None, pyaudio.paContinue

        try:
            with _portaudio:
                stream = self._audio.open(
                    format=pyaudio.paInt16, channels=device.channels, rate=device.sample_rate, input=True, input_device_index=device.index,
                    # Let WASAPI choose its callback buffer; a forced size can fail when the stream starts.
                    frames_per_buffer=0, start=False, stream_callback=received,
                )
        except (OSError, ValueError):
            raise open_error(device) from None
        return _WasapiStream(stream, device)

    def close(self) -> None:
        with _portaudio:
            self._audio.terminate()


def open_error(device: AudioDevice) -> CaptureError:
    if device.source == "microphone" and microphone_blocked():
        return CaptureError("MICROPHONE_BLOCKED", PERMISSION_ADVICE)
    return CaptureError("CAPTURE_DEVICE_FAILED", f"{device.id} could not be opened. Another program may be using it exclusively. Close it, or choose another device.")


def silence_advice(device: AudioDevice) -> str:
    """What to check when a device delivers audio with nothing in it."""
    if device.source == "system":
        return f"No sound was playing through {device.id}. Choose the output device the sound really comes out of."
    if microphone_blocked():
        return PERMISSION_ADVICE
    # A socket only senses that something is plugged in, so Windows lists a microphone even when no voice can reach it.
    return (f"No sound is coming from {device.id}. Check that it is not muted and that its level is turned up in Windows sound settings. "
            "A headset with one plug for sound and microphone needs a combined headset socket or a splitter adapter: in a separate "
            "microphone socket Windows lists it, but no voice arrives. Or choose another microphone.")


def choose(devices: list[AudioDevice], source: Source, wanted: str | None) -> AudioDevice:
    """Pick the named device, or the Windows default when none is named."""
    available = [device for device in devices if device.source == source]
    kind = "microphone" if source == "microphone" else "output device"
    if wanted:
        for device in available:
            if device.id == wanted:
                return device
        raise CaptureError("CAPTURE_DEVICE_MISSING", f"{wanted} is not connected. Choose another {kind}.")
    if not available:
        raise CaptureError("CAPTURE_DEVICE_MISSING", f"Windows reports no {kind}. Connect one and try again.")
    return next((device for device in available if device.is_default), available[0])
