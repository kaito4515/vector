"""Native Windows WASAPI loopback system audio capture using pure Python ctypes.

Zero external dependencies (uses built-in ole32.dll + Windows Core Audio COM interfaces).
Captures desktop playback audio (games, videos, calls, music) as 16-bit PCM bytes,
with automatic silence padding during quiet intervals to stay in sync with video.
"""

from __future__ import annotations

import array
from collections import deque
import ctypes
from ctypes import wintypes
import struct
import threading
import time
from typing import List, Optional, Tuple


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]

    @classmethod
    def from_str(cls, s: str) -> "_GUID":
        h = s.strip("{}").replace("-", "")
        d1 = int(h[0:8], 16)
        d2 = int(h[8:12], 16)
        d3 = int(h[12:16], 16)
        d4 = (ctypes.c_ubyte * 8)(*[int(h[16 + i * 2 : 18 + i * 2], 16) for i in range(8)])
        return cls(d1, d2, d3, d4)


class _WAVEFORMATEX(ctypes.Structure):
    _fields_ = [
        ("wFormatTag", wintypes.WORD),
        ("nChannels", wintypes.WORD),
        ("nSamplesPerSec", wintypes.DWORD),
        ("nAvgBytesPerSec", wintypes.DWORD),
        ("nBlockAlign", wintypes.WORD),
        ("wBitsPerSample", wintypes.WORD),
        ("cbSize", wintypes.WORD),
    ]


class _WAVEFORMATEXTENSIBLE(ctypes.Structure):
    _fields_ = [
        ("Format", _WAVEFORMATEX),
        ("wValidBitsPerSample", wintypes.WORD),
        ("dwChannelMask", wintypes.DWORD),
        ("SubFormat", _GUID),
    ]


# Core Audio COM GUIDs
CLSID_MMDeviceEnumerator = _GUID.from_str("BCDE0395-E52F-467C-8E3D-C4579291692E")
IID_IMMDeviceEnumerator = _GUID.from_str("A95664D2-9614-4F35-A746-DE8DB63617E6")
IID_IAudioClient = _GUID.from_str("1CB9AD4C-DBFA-4c32-B178-C2F568A703B2")
IID_IAudioCaptureClient = _GUID.from_str("C8ADBD64-E71E-48a0-A4DE-185C395CD317")
KSDATAFORMAT_SUBTYPE_IEEE_FLOAT = _GUID.from_str("00000003-0000-0010-8000-00aa00389b71")
KSDATAFORMAT_SUBTYPE_PCM = _GUID.from_str("00000001-0000-0010-8000-00aa00389b71")

CLSCTX_ALL = 0x17
AUDCLNT_SHAREMODE_SHARED = 0
AUDCLNT_STREAMFLAGS_LOOPBACK = 0x00020000
AUDCLNT_BUFFERFLAGS_SILENT = 0x2


def _vtable_fn(com_ptr: ctypes.c_void_p, index: int, restype, *argtypes):
    vtbl = ctypes.cast(com_ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    fn_type = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)
    return fn_type(vtbl[index])


def _com_release(ptr: ctypes.c_void_p) -> None:
    if ptr and ptr.value:
        try:
            _vtable_fn(ptr, 2, ctypes.c_ulong)(ptr)
        except Exception:
            pass


def _guids_equal(a: _GUID, b: _GUID) -> bool:
    return ctypes.string_at(ctypes.byref(a), 16) == ctypes.string_at(ctypes.byref(b), 16)


_SILENCE_STEREO_1S = bytes(48000 * 4)


def _f32_to_s16(v: float) -> int:
    if v != v:  # NaN check (faster than math.isnan)
        return 0
    if v >= 1.0:
        return 32767
    if v <= -1.0:
        return -32767
    return int(v * 32767.0)


def _convert_to_stereo_s16(
    raw: bytes,
    n_frames: int,
    src_channels: int,
    bits_per_sample: int,
    is_float: bool,
) -> bytes:
    """Convert WASAPI mix-format buffer (typically 32-bit float stereo/multi) into 16-bit signed stereo PCM."""
    if n_frames <= 0 or not raw or src_channels <= 0 or bits_per_sample <= 0:
        return b""

    bytes_per_sample = bits_per_sample // 8
    if bytes_per_sample <= 0:
        return b""
    max_frames = len(raw) // (src_channels * bytes_per_sample)
    n_frames = min(n_frames, max_frames)
    if n_frames <= 0:
        return b""

    if is_float and bits_per_sample == 32:
        floats = array.array("f")
        floats.frombytes(memoryview(raw)[: n_frames * src_channels * 4])
        if src_channels == 2:
            return array.array("h", (_f32_to_s16(v) for v in floats)).tobytes()
        if src_channels > 2:
            out = array.array("h", [0] * (n_frames * 2))
            left = floats[0::src_channels]
            right = floats[1::src_channels]
            out[0::2] = array.array("h", (_f32_to_s16(v) for v in left))
            out[1::2] = array.array("h", (_f32_to_s16(v) for v in right))
            return out.tobytes()
        mono = array.array("h", (_f32_to_s16(v) for v in floats))
        out = array.array("h", [0] * (n_frames * 2))
        out[0::2] = mono
        out[1::2] = mono
        return out.tobytes()

    if (not is_float) and bits_per_sample == 16:
        if src_channels == 2:
            return raw[: n_frames * 4]
        shorts = array.array("h")
        shorts.frombytes(memoryview(raw)[: n_frames * src_channels * 2])
        out = array.array("h", [0] * (n_frames * 2))
        if src_channels == 1:
            out[0::2] = shorts
            out[1::2] = shorts
        else:
            out[0::2] = shorts[0::src_channels]
            out[1::2] = shorts[1::src_channels]
        return out.tobytes()

    # Fallback: return silence of exact length
    byte_len = n_frames * 4
    return _SILENCE_STEREO_1S[:byte_len] if byte_len <= len(_SILENCE_STEREO_1S) else bytes(byte_len)


class LoopbackAudioRecorder:
    """Captures desktop system audio in a background thread into 16-bit stereo PCM.

    Supports both bounded one-shot recordings (max_seconds=None) and rolling ring-buffer
    capture (max_seconds=60) for Instant Replay playback.
    """

    def __init__(self, max_seconds: Optional[float] = None) -> None:
        self.max_seconds = float(max_seconds) if max_seconds is not None else None
        self.sample_rate: int = 48000
        self.channels: int = 2
        self._lock = threading.Lock()
        # Each chunk is (monotonic_ts, pcm_s16_stereo_bytes)
        self._chunks: deque[Tuple[float, bytes]] = deque()
        self._stop_event = threading.Event()
        self._ready_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.available: bool = False
        self.last_error: str = ""

    def start(self, wait_ready_sec: float = 1.5) -> bool:
        if self._thread is not None and self._thread.is_alive():
            return self.available
        self._stop_event.clear()
        self._ready_event.clear()
        self._thread = threading.Thread(target=self._loop, name="VectorAudioLoopback", daemon=True)
        self._thread.start()
        self._ready_event.wait(timeout=max(0.1, float(wait_ready_sec)))
        return self.available

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive() and not self._stop_event.is_set() and self.available

    def stop(self, clear_buffer: bool = False) -> None:
        self._stop_event.set()
        t = self._thread
        if t is not None and t.is_alive():
            t.join(timeout=1.5)
        self._thread = None
        if clear_buffer:
            self.clear()

    def ram_bytes(self) -> int:
        with self._lock:
            return sum(len(b) for _, b in self._chunks)

    def extract_pcm(self, since_ts: Optional[float] = None, end_ts: Optional[float] = None) -> Tuple[bytes, int, int]:
        """Alias for get_pcm(since_ts, end_ts) returning (pcm_s16_stereo_bytes, sample_rate, channels)."""
        return self.get_pcm(since_ts=since_ts, end_ts=end_ts)

    def get_pcm(self, since_ts: Optional[float] = None, end_ts: Optional[float] = None) -> Tuple[bytes, int, int]:
        """Return (pcm_s16_stereo_bytes, sample_rate, channels) for the requested time window."""
        with self._lock:
            sr = self.sample_rate
            ch = self.channels
            if since_ts is None:
                selected = [b for _, b in self._chunks]
            else:
                selected = [
                    b for ts, b in self._chunks
                    if ts >= since_ts and (end_ts is None or ts <= end_ts + 0.15)
                ]
        return b"".join(selected), sr, ch

    def clear(self) -> None:
        with self._lock:
            self._chunks.clear()

    def _append_chunk(self, ts: float, pcm: bytes) -> None:
        if not pcm:
            return
        with self._lock:
            self._chunks.append((ts, pcm))
            if self.max_seconds is not None:
                cutoff = ts - (self.max_seconds + 2.0)
                while self._chunks and self._chunks[0][0] < cutoff:
                    self._chunks.popleft()

    def _loop(self) -> None:
        ole32 = ctypes.windll.ole32
        ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, wintypes.DWORD]
        ole32.CoInitializeEx.restype = ctypes.c_long
        ole32.CoCreateInstance.argtypes = [
            ctypes.POINTER(_GUID),
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(_GUID),
            ctypes.POINTER(ctypes.c_void_p),
        ]
        ole32.CoCreateInstance.restype = ctypes.c_long
        ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]

        co_hr = ole32.CoInitializeEx(None, 0x0)  # COINIT_MULTITHREADED
        co_inited = co_hr in (0, 1)

        enumerator = ctypes.c_void_p()
        device = ctypes.c_void_p()
        audio_client = ctypes.c_void_p()
        capture_client = ctypes.c_void_p()
        wfx_ptr = ctypes.c_void_p()
        started = False

        try:
            hr = ole32.CoCreateInstance(
                ctypes.byref(CLSID_MMDeviceEnumerator),
                None,
                CLSCTX_ALL,
                ctypes.byref(IID_IMMDeviceEnumerator),
                ctypes.byref(enumerator),
            )
            if hr < 0 or not enumerator.value:
                self.last_error = f"CoCreateInstance(MMDeviceEnumerator) failed (0x{hr & 0xFFFFFFFF:08X})"
                self._ready_event.set()
                return

            # IMMDeviceEnumerator::GetDefaultAudioEndpoint (vtable index 4)
            # eRender = 0, eConsole = 0
            hr = _vtable_fn(
                enumerator, 4, ctypes.c_long,
                ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)
            )(enumerator, 0, 0, ctypes.byref(device))
            if hr < 0 or not device.value:
                self.last_error = f"No default audio output device (0x{hr & 0xFFFFFFFF:08X})"
                self._ready_event.set()
                return

            # IMMDevice::Activate (vtable index 3)
            hr = _vtable_fn(
                device, 3, ctypes.c_long,
                ctypes.POINTER(_GUID), wintypes.DWORD, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)
            )(device, ctypes.byref(IID_IAudioClient), CLSCTX_ALL, None, ctypes.byref(audio_client))
            if hr < 0 or not audio_client.value:
                self.last_error = f"IMMDevice.Activate(IAudioClient) failed (0x{hr & 0xFFFFFFFF:08X})"
                self._ready_event.set()
                return

            # IAudioClient::GetMixFormat (vtable index 8)
            hr = _vtable_fn(
                audio_client, 8, ctypes.c_long, ctypes.POINTER(ctypes.c_void_p)
            )(audio_client, ctypes.byref(wfx_ptr))
            if hr < 0 or not wfx_ptr.value:
                self.last_error = f"IAudioClient.GetMixFormat failed (0x{hr & 0xFFFFFFFF:08X})"
                self._ready_event.set()
                return

            wfx = ctypes.cast(wfx_ptr, ctypes.POINTER(_WAVEFORMATEX)).contents
            src_sr = int(wfx.nSamplesPerSec)
            src_ch = int(wfx.nChannels)
            src_bits = int(wfx.wBitsPerSample)
            fmt_tag = int(wfx.wFormatTag)
            is_float = fmt_tag == 3  # WAVE_FORMAT_IEEE_FLOAT
            if fmt_tag == 0xFFFE:  # WAVE_FORMAT_EXTENSIBLE
                wfxe = ctypes.cast(wfx_ptr, ctypes.POINTER(_WAVEFORMATEXTENSIBLE)).contents
                is_float = _guids_equal(wfxe.SubFormat, KSDATAFORMAT_SUBTYPE_IEEE_FLOAT)

            self.sample_rate = src_sr if src_sr in (44100, 48000) else 48000
            self.channels = 2

            # IAudioClient::Initialize (vtable index 3)
            # Buffer duration: 200ms = 2_000_000 (100ns units)
            hr = _vtable_fn(
                audio_client, 3, ctypes.c_long,
                ctypes.c_int, wintypes.DWORD, ctypes.c_int64, ctypes.c_int64, ctypes.c_void_p, ctypes.c_void_p
            )(
                audio_client,
                AUDCLNT_SHAREMODE_SHARED,
                AUDCLNT_STREAMFLAGS_LOOPBACK,
                2_000_000,
                0,
                wfx_ptr,
                None,
            )
            if hr < 0:
                self.last_error = f"IAudioClient.Initialize(LOOPBACK) failed (0x{hr & 0xFFFFFFFF:08X})"
                self._ready_event.set()
                return

            # IAudioClient::GetService (vtable index 14)
            hr = _vtable_fn(
                audio_client, 14, ctypes.c_long,
                ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p)
            )(audio_client, ctypes.byref(IID_IAudioCaptureClient), ctypes.byref(capture_client))
            if hr < 0 or not capture_client.value:
                self.last_error = f"IAudioClient.GetService(IAudioCaptureClient) failed (0x{hr & 0xFFFFFFFF:08X})"
                self._ready_event.set()
                return

            # IAudioClient::Start (vtable index 10)
            hr = _vtable_fn(audio_client, 10, ctypes.c_long)(audio_client)
            if hr < 0:
                self.last_error = f"IAudioClient.Start failed (0x{hr & 0xFFFFFFFF:08X})"
                self._ready_event.set()
                return
            started = True
            self.available = True
            self._ready_event.set()

            # IAudioCaptureClient vtable:
            # 3: GetBuffer(BYTE**, UINT32*, DWORD*, UINT64*, UINT64*)
            # 4: ReleaseBuffer(UINT32)
            # 5: GetNextPacketSize(UINT32*)
            get_next_pkt = _vtable_fn(capture_client, 5, ctypes.c_long, ctypes.POINTER(wintypes.UINT))
            get_buf = _vtable_fn(
                capture_client, 3, ctypes.c_long,
                ctypes.POINTER(ctypes.c_void_p),
                ctypes.POINTER(wintypes.UINT),
                ctypes.POINTER(wintypes.DWORD),
                ctypes.c_void_p,
                ctypes.c_void_p,
            )
            rel_buf = _vtable_fn(capture_client, 4, ctypes.c_long, wintypes.UINT)

            bytes_per_src_frame = src_ch * (src_bits // 8)
            last_audio_ts = time.perf_counter()

            while not self._stop_event.is_set():
                pkt_frames = wintypes.UINT(0)
                if get_next_pkt(capture_client, ctypes.byref(pkt_frames)) < 0:
                    break

                got_any = False
                while pkt_frames.value > 0 and not self._stop_event.is_set():
                    got_any = True
                    p_data = ctypes.c_void_p()
                    num_frames = wintypes.UINT(0)
                    flags = wintypes.DWORD(0)
                    hr_g = get_buf(
                        capture_client,
                        ctypes.byref(p_data),
                        ctypes.byref(num_frames),
                        ctypes.byref(flags),
                        None,
                        None,
                    )
                    if hr_g < 0:
                        break
                    try:
                        nf = int(num_frames.value)
                        now = time.perf_counter()
                        if nf > 0:
                            if (flags.value & AUDCLNT_BUFFERFLAGS_SILENT) or not p_data.value:
                                blen = nf * 4
                                pcm = _SILENCE_STEREO_1S[:blen] if blen <= len(_SILENCE_STEREO_1S) else bytes(blen)
                            else:
                                raw = ctypes.string_at(p_data.value, nf * bytes_per_src_frame)
                                pcm = _convert_to_stereo_s16(raw, nf, src_ch, src_bits, is_float)
                            self._append_chunk(now, pcm)
                            last_audio_ts = now
                    finally:
                        rel_buf(capture_client, num_frames.value)

                    pkt_frames = wintypes.UINT(0)
                    if get_next_pkt(capture_client, ctypes.byref(pkt_frames)) < 0:
                        break

                # WASAPI loopback emits no packets during complete silence; pad silence smoothly to stay in sync
                if not got_any:
                    now = time.perf_counter()
                    gap = now - last_audio_ts
                    if gap >= 0.04:
                        sil_frames = min(int(round(gap * self.sample_rate)), self.sample_rate // 2)
                        if sil_frames > 0:
                            blen = sil_frames * 4
                            self._append_chunk(
                                now,
                                _SILENCE_STEREO_1S[:blen] if blen <= len(_SILENCE_STEREO_1S) else bytes(blen),
                            )
                            last_audio_ts += sil_frames / float(self.sample_rate)
                    self._stop_event.wait(0.015)
        except Exception as exc:
            self.last_error = str(exc)
            self._ready_event.set()
        finally:
            self.available = False
            if started and audio_client.value:
                try:
                    # IAudioClient::Stop (vtable index 11)
                    _vtable_fn(audio_client, 11, ctypes.c_long)(audio_client)
                except Exception:
                    pass
            if wfx_ptr.value:
                try:
                    ole32.CoTaskMemFree(wfx_ptr)
                except Exception:
                    pass
            _com_release(capture_client)
            _com_release(audio_client)
            _com_release(device)
            _com_release(enumerator)
            if co_inited:
                ole32.CoUninitialize()


# Backwards-compatible alias used by win32_utils.record_screen and ReplayBuffer
SystemAudioLoopback = LoopbackAudioRecorder
