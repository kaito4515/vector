"""Native Windows Media Foundation H.264 (.mp4) encoder using pure Python ctypes.

Zero external dependencies (uses built-in mfplat.dll, mfreadwrite.dll, gdiplus.dll, ole32.dll).
Encodes JPEG frames (from ReplayBuffer or record_screen) into universally playable H.264 MP4 files.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from pathlib import Path
import struct
from typing import List, Tuple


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


# Media Foundation GUIDs
MF_VERSION = 0x00020070
MFSTARTUP_LITE = 0x1

MF_MT_MAJOR_TYPE = _GUID.from_str("48eba18e-f8c9-4687-bf11-0a74c9f96a8f")
MF_MT_SUBTYPE = _GUID.from_str("f7e34c9a-42e8-4714-b74b-cb29d72c35e5")
MF_MT_AVG_BITRATE = _GUID.from_str("20332624-fb0d-4d9e-bd0d-cbf6786c102e")
MF_MT_INTERLACE_MODE = _GUID.from_str("e2724bb8-e676-4806-b4b2-a8d6efb44ccd")
MF_MT_FRAME_SIZE = _GUID.from_str("1652c33d-d6b2-4012-b834-72030849a37d")
MF_MT_FRAME_RATE = _GUID.from_str("c459a2e8-3d2c-4e44-b132-fee5156c7bb0")
MF_MT_PIXEL_ASPECT_RATIO = _GUID.from_str("c6376a1e-8d0a-4027-be45-6d9a0ad39bb6")
MF_MT_DEFAULT_STRIDE = _GUID.from_str("644b4e48-1e02-4516-b0eb-c01ca9d49ac6")

MFMediaType_Video = _GUID.from_str("73646976-0000-0010-8000-00aa00389b71")
MFVideoFormat_H264 = _GUID.from_str("34363248-0000-0010-8000-00aa00389b71")
MFVideoFormat_RGB32 = _GUID.from_str("00000016-0000-0010-8000-00aa00389b71")

MFMediaType_Audio = _GUID.from_str("73647561-0000-0010-8000-00aa00389b71")
MFAudioFormat_AAC = _GUID.from_str("00001610-0000-0010-8000-00aa00389b71")
MFAudioFormat_PCM = _GUID.from_str("00000001-0000-0010-8000-00aa00389b71")
MF_MT_AUDIO_NUM_CHANNELS = _GUID.from_str("37e48bf5-645e-4c5b-89de-ada9e29b696a")
MF_MT_AUDIO_SAMPLES_PER_SECOND = _GUID.from_str("5faeeae7-0290-4c31-9e8a-c534f68d9dba")
MF_MT_AUDIO_AVG_BYTES_PER_SECOND = _GUID.from_str("1aab75c8-cfef-451c-ab95-ac034b8e1731")
MF_MT_AUDIO_BLOCK_ALIGNMENT = _GUID.from_str("322de230-9eeb-43bd-ab7a-ff412251541d")
MF_MT_AUDIO_BITS_PER_SAMPLE = _GUID.from_str("f2deb57f-40fa-4764-aa33-ed4f2d1ff669")
MF_MT_AAC_PAYLOAD_TYPE = _GUID.from_str("bfbabe79-7434-4d1c-94f0-72a3b9e17188")
MF_MT_AAC_AUDIO_PROFILE_LEVEL_INDICATION = _GUID.from_str("7632f0e6-9538-4d61-acda-ea29c8c14456")

MF_READWRITE_ENABLE_HARDWARE_TRANSFORMS = _GUID.from_str("a634a91c-822b-41b9-a494-4de4643612b0")
MF_SINK_WRITER_DISABLE_THROTTLING = _GUID.from_str("08b845d8-2b74-4afe-9d53-be16d2d5ae4f")


def _pack_u64_pair(high: int, low: int) -> int:
    return ((int(high) & 0xFFFFFFFF) << 32) | (int(low) & 0xFFFFFFFF)


_RELEASE_FN_TYPE = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)


def _vtable_fn(com_ptr: ctypes.c_void_p, index: int, restype, *argtypes):
    vtbl_ptr = ctypes.cast(com_ptr, ctypes.POINTER(ctypes.c_void_p))[0]
    if not vtbl_ptr:
        raise RuntimeError("Null COM vtable pointer.")
    fn_addr = ctypes.cast(vtbl_ptr, ctypes.POINTER(ctypes.c_void_p))[index]
    return ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(fn_addr)


def _com_release(ptr: ctypes.c_void_p) -> None:
    if ptr and ptr.value:
        try:
            vtbl_ptr = ctypes.cast(ptr, ctypes.POINTER(ctypes.c_void_p))[0]
            if vtbl_ptr:
                fn = _RELEASE_FN_TYPE(ctypes.cast(vtbl_ptr, ctypes.POINTER(ctypes.c_void_p))[2])
                fn(ptr)
        except Exception:
            pass


# GDI+ structures for decoding JPEG bytes -> 32-bit BGRA pixels in memory
class _GdiplusStartupInput(ctypes.Structure):
    _fields_ = [
        ("GdiplusVersion", ctypes.c_uint32),
        ("DebugEventCallback", ctypes.c_void_p),
        ("SuppressBackgroundThread", wintypes.BOOL),
        ("SuppressExternalCodecs", wintypes.BOOL),
    ]


class _GpRect(ctypes.Structure):
    _fields_ = [
        ("X", ctypes.c_int),
        ("Y", ctypes.c_int),
        ("Width", ctypes.c_int),
        ("Height", ctypes.c_int),
    ]


class _BitmapData(ctypes.Structure):
    _fields_ = [
        ("Width", ctypes.c_uint),
        ("Height", ctypes.c_uint),
        ("Stride", ctypes.c_int),
        ("PixelFormat", ctypes.c_int),
        ("Scan0", ctypes.c_void_p),
        ("Reserved", ctypes.c_void_p),
    ]


_PIXEL_FORMAT_32BPP_ARGB = 0x26200A
_IMAGE_LOCK_MODE_READ = 1


def _decode_jpeg_to_rgb32(
    gdiplus,
    ole32,
    kernel32,
    jpg_bytes: bytes,
    target_w: int,
    target_h: int,
) -> bytes | None:
    """Decode JPEG bytes in memory to bottom-up or top-down RGB32 (BGRA) buffer of (target_w x target_h)."""
    size = len(jpg_bytes)
    hglobal = kernel32.GlobalAlloc(0x0002, size)  # GMEM_MOVEABLE
    if not hglobal:
        return None
    ptr = kernel32.GlobalLock(hglobal)
    if not ptr:
        kernel32.GlobalFree(hglobal)
        return None
    ctypes.memmove(ptr, jpg_bytes, size)
    kernel32.GlobalUnlock(hglobal)

    istream = ctypes.c_void_p()
    hr = ole32.CreateStreamOnHGlobal(hglobal, True, ctypes.byref(istream))
    if hr != 0 or not istream.value:
        kernel32.GlobalFree(hglobal)
        return None

    gp_bmp = ctypes.c_void_p()
    try:
        st = gdiplus.GdipCreateBitmapFromStream(istream, ctypes.byref(gp_bmp))
        if st != 0 or not gp_bmp.value:
            return None
        w = ctypes.c_uint(0)
        h = ctypes.c_uint(0)
        gdiplus.GdipGetImageWidth(gp_bmp, ctypes.byref(w))
        gdiplus.GdipGetImageHeight(gp_bmp, ctypes.byref(h))
        if w.value == 0 or h.value == 0:
            return None

        src_bmp = gp_bmp
        scaled_bmp = ctypes.c_void_p()
        if w.value != target_w or h.value != target_h:
            st2 = gdiplus.GdipCreateBitmapFromScan0(
                target_w, target_h, 0, _PIXEL_FORMAT_32BPP_ARGB, None, ctypes.byref(scaled_bmp)
            )
            if st2 != 0 or not scaled_bmp.value:
                return None
            gfx = ctypes.c_void_p()
            if gdiplus.GdipGetImageGraphicsContext(scaled_bmp, ctypes.byref(gfx)) != 0 or not gfx.value:
                gdiplus.GdipDisposeImage(scaled_bmp)
                return None
            try:
                gdiplus.GdipDrawImageRectI(gfx, gp_bmp, 0, 0, target_w, target_h)
            finally:
                gdiplus.GdipDeleteGraphics(gfx)
            src_bmp = scaled_bmp

        rect = _GpRect(0, 0, target_w, target_h)
        bdata = _BitmapData()
        st_lock = gdiplus.GdipBitmapLockBits(
            src_bmp, ctypes.byref(rect), _IMAGE_LOCK_MODE_READ, _PIXEL_FORMAT_32BPP_ARGB, ctypes.byref(bdata)
        )
        if st_lock != 0 or not bdata.Scan0:
            if scaled_bmp.value:
                gdiplus.GdipDisposeImage(scaled_bmp)
            return None
        try:
            row_bytes = target_w * 4
            stride = bdata.Stride
            if stride == row_bytes:
                raw = ctypes.string_at(bdata.Scan0, row_bytes * target_h)
            else:
                out = bytearray(row_bytes * target_h)
                base = int(bdata.Scan0)
                for y in range(target_h):
                    src_addr = base + y * stride
                    out[y * row_bytes : (y + 1) * row_bytes] = ctypes.string_at(src_addr, row_bytes)
                raw = bytes(out)
            return raw
        finally:
            gdiplus.GdipBitmapUnlockBits(src_bmp, ctypes.byref(bdata))
            if scaled_bmp.value:
                gdiplus.GdipDisposeImage(scaled_bmp)
    finally:
        if gp_bmp.value:
            gdiplus.GdipDisposeImage(gp_bmp)
        _com_release(istream)


def encode_jpegs_to_mp4(
    output_path: Path,
    jpeg_frames: List[bytes],
    width: int,
    height: int,
    fps: int,
    bitrate: int = 3_500_000,
    audio_pcm: bytes | None = None,
    audio_sample_rate: int = 48000,
    audio_channels: int = 2,
) -> Path:
    """Encode in-memory JPEG frames (+ optional 16-bit PCM system audio) into an H.264/AAC .mp4 file."""
    if not jpeg_frames:
        raise RuntimeError("No frames to encode.")

    # H.264 requires even width & height
    enc_w = max(16, int(width) & ~1)
    enc_h = max(16, int(height) & ~1)
    fps = max(1, min(60, int(fps)))
    mp4_path = output_path.with_suffix(".mp4")
    mp4_path.parent.mkdir(parents=True, exist_ok=True)

    ole32 = ctypes.windll.ole32
    kernel32 = ctypes.windll.kernel32
    gdiplus = ctypes.windll.gdiplus
    mfplat = ctypes.windll.mfplat
    mfreadwrite = ctypes.windll.mfreadwrite

    # Configure ctypes signatures
    kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = ctypes.c_void_p
    kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalUnlock.restype = wintypes.BOOL
    kernel32.GlobalFree.argtypes = [ctypes.c_void_p]
    kernel32.GlobalFree.restype = ctypes.c_void_p

    ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    ole32.CoInitializeEx.restype = ctypes.c_long
    ole32.CoUninitialize.argtypes = []
    ole32.CoUninitialize.restype = None
    ole32.CreateStreamOnHGlobal.argtypes = [ctypes.c_void_p, wintypes.BOOL, ctypes.POINTER(ctypes.c_void_p)]
    ole32.CreateStreamOnHGlobal.restype = ctypes.c_long

    gdiplus.GdiplusStartup.argtypes = [ctypes.POINTER(ctypes.c_ulonglong), ctypes.c_void_p, ctypes.c_void_p]
    gdiplus.GdiplusStartup.restype = ctypes.c_int
    gdiplus.GdiplusShutdown.argtypes = [ctypes.c_ulonglong]
    gdiplus.GdiplusShutdown.restype = None
    gdiplus.GdipCreateBitmapFromStream.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
    gdiplus.GdipCreateBitmapFromStream.restype = ctypes.c_int
    gdiplus.GdipGetImageWidth.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint)]
    gdiplus.GdipGetImageWidth.restype = ctypes.c_int
    gdiplus.GdipGetImageHeight.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint)]
    gdiplus.GdipGetImageHeight.restype = ctypes.c_int
    gdiplus.GdipCreateBitmapFromScan0.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
    gdiplus.GdipCreateBitmapFromScan0.restype = ctypes.c_int
    gdiplus.GdipGetImageGraphicsContext.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
    gdiplus.GdipGetImageGraphicsContext.restype = ctypes.c_int
    gdiplus.GdipDrawImageRectI.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int]
    gdiplus.GdipDrawImageRectI.restype = ctypes.c_int
    gdiplus.GdipDeleteGraphics.argtypes = [ctypes.c_void_p]
    gdiplus.GdipDeleteGraphics.restype = ctypes.c_int
    gdiplus.GdipBitmapLockBits.argtypes = [ctypes.c_void_p, ctypes.POINTER(_GpRect), ctypes.c_uint, ctypes.c_int, ctypes.POINTER(_BitmapData)]
    gdiplus.GdipBitmapLockBits.restype = ctypes.c_int
    gdiplus.GdipBitmapUnlockBits.argtypes = [ctypes.c_void_p, ctypes.POINTER(_BitmapData)]
    gdiplus.GdipBitmapUnlockBits.restype = ctypes.c_int
    gdiplus.GdipDisposeImage.argtypes = [ctypes.c_void_p]
    gdiplus.GdipDisposeImage.restype = ctypes.c_int

    mfplat.MFStartup.argtypes = [wintypes.ULONG, wintypes.DWORD]
    mfplat.MFStartup.restype = ctypes.c_long
    mfplat.MFShutdown.argtypes = []
    mfplat.MFShutdown.restype = ctypes.c_long
    mfplat.MFCreateMediaType.argtypes = [ctypes.POINTER(ctypes.c_void_p)]
    mfplat.MFCreateMediaType.restype = ctypes.c_long
    mfplat.MFCreateSample.argtypes = [ctypes.POINTER(ctypes.c_void_p)]
    mfplat.MFCreateSample.restype = ctypes.c_long
    mfplat.MFCreateMemoryBuffer.argtypes = [wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p)]
    mfplat.MFCreateMemoryBuffer.restype = ctypes.c_long
    mfplat.MFCreateAttributes.argtypes = [ctypes.POINTER(ctypes.c_void_p), wintypes.UINT]
    mfplat.MFCreateAttributes.restype = ctypes.c_long
    mfreadwrite.MFCreateSinkWriterFromURL.argtypes = [
        wintypes.LPCWSTR,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_void_p),
    ]
    mfreadwrite.MFCreateSinkWriterFromURL.restype = ctypes.c_long

    co_hr = ole32.CoInitializeEx(None, 0x0)  # COINIT_MULTITHREADED
    co_inited = co_hr in (0, 1)

    gp_token = ctypes.c_ulonglong(0)
    gp_si = _GdiplusStartupInput(1, None, False, False)
    if gdiplus.GdiplusStartup(ctypes.byref(gp_token), ctypes.byref(gp_si), None) != 0:
        if co_inited:
            ole32.CoUninitialize()
        raise RuntimeError("Failed to initialize GDI+ for MP4 encoding.")

    mf_started = False
    attrs = ctypes.c_void_p()
    writer = ctypes.c_void_p()
    out_type = ctypes.c_void_p()
    in_type = ctypes.c_void_p()
    aud_out_type = ctypes.c_void_p()
    aud_in_type = ctypes.c_void_p()
    has_audio = False
    audio_stream_idx = wintypes.DWORD(0)

    try:
        hr = mfplat.MFStartup(MF_VERSION, MFSTARTUP_LITE)
        if hr < 0:
            raise RuntimeError(f"MFStartup failed (0x{hr & 0xFFFFFFFF:08X})")
        mf_started = True

        # IMFAttributes vtable indices:
        # 21: SetUINT32(REFGUID, UINT32)
        # 22: SetUINT64(REFGUID, UINT64)
        # 24: SetGUID(REFGUID, REFGUID)
        if mfplat.MFCreateAttributes(ctypes.byref(attrs), 2) >= 0 and attrs.value:
            set_u32_a = _vtable_fn(attrs, 21, ctypes.c_long, ctypes.POINTER(_GUID), wintypes.UINT)
            set_u32_a(attrs, ctypes.byref(MF_READWRITE_ENABLE_HARDWARE_TRANSFORMS), 1)
            set_u32_a(attrs, ctypes.byref(MF_SINK_WRITER_DISABLE_THROTTLING), 1)

        hr = mfreadwrite.MFCreateSinkWriterFromURL(str(mp4_path), None, attrs if attrs.value else None, ctypes.byref(writer))
        if hr < 0 or not writer.value:
            raise RuntimeError(f"MFCreateSinkWriterFromURL failed (0x{hr & 0xFFFFFFFF:08X})")

        # Configure Output Media Type (H.264)
        hr = mfplat.MFCreateMediaType(ctypes.byref(out_type))
        if hr < 0:
            raise RuntimeError(f"MFCreateMediaType(out) failed (0x{hr & 0xFFFFFFFF:08X})")
        o_set_u32 = _vtable_fn(out_type, 21, ctypes.c_long, ctypes.POINTER(_GUID), wintypes.UINT)
        o_set_u64 = _vtable_fn(out_type, 22, ctypes.c_long, ctypes.POINTER(_GUID), ctypes.c_uint64)
        o_set_guid = _vtable_fn(out_type, 24, ctypes.c_long, ctypes.POINTER(_GUID), ctypes.POINTER(_GUID))

        o_set_guid(out_type, ctypes.byref(MF_MT_MAJOR_TYPE), ctypes.byref(MFMediaType_Video))
        o_set_guid(out_type, ctypes.byref(MF_MT_SUBTYPE), ctypes.byref(MFVideoFormat_H264))
        o_set_u32(out_type, ctypes.byref(MF_MT_AVG_BITRATE), bitrate)
        o_set_u32(out_type, ctypes.byref(MF_MT_INTERLACE_MODE), 2)  # MFVideoInterlace_Progressive
        o_set_u64(out_type, ctypes.byref(MF_MT_FRAME_SIZE), _pack_u64_pair(enc_w, enc_h))
        o_set_u64(out_type, ctypes.byref(MF_MT_FRAME_RATE), _pack_u64_pair(fps, 1))
        o_set_u64(out_type, ctypes.byref(MF_MT_PIXEL_ASPECT_RATIO), _pack_u64_pair(1, 1))

        # IMFSinkWriter vtable:
        # 3: AddStream(IMFMediaType*, DWORD*)
        # 4: SetInputMediaType(DWORD, IMFMediaType*, IMFAttributes*)
        # 5: BeginWriting()
        # 6: WriteSample(DWORD, IMFSample*)
        # 11: Finalize()
        stream_idx = wintypes.DWORD(0)
        hr = _vtable_fn(writer, 3, ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD))(
            writer, out_type, ctypes.byref(stream_idx)
        )
        if hr < 0:
            raise RuntimeError(f"IMFSinkWriter.AddStream failed (0x{hr & 0xFFFFFFFF:08X})")

        # Configure Input Media Type (RGB32 top-down)
        hr = mfplat.MFCreateMediaType(ctypes.byref(in_type))
        if hr < 0:
            raise RuntimeError(f"MFCreateMediaType(in) failed (0x{hr & 0xFFFFFFFF:08X})")
        i_set_u32 = _vtable_fn(in_type, 21, ctypes.c_long, ctypes.POINTER(_GUID), wintypes.UINT)
        i_set_u64 = _vtable_fn(in_type, 22, ctypes.c_long, ctypes.POINTER(_GUID), ctypes.c_uint64)
        i_set_guid = _vtable_fn(in_type, 24, ctypes.c_long, ctypes.POINTER(_GUID), ctypes.POINTER(_GUID))

        i_set_guid(in_type, ctypes.byref(MF_MT_MAJOR_TYPE), ctypes.byref(MFMediaType_Video))
        i_set_guid(in_type, ctypes.byref(MF_MT_SUBTYPE), ctypes.byref(MFVideoFormat_RGB32))
        i_set_u32(in_type, ctypes.byref(MF_MT_INTERLACE_MODE), 2)
        i_set_u64(in_type, ctypes.byref(MF_MT_FRAME_SIZE), _pack_u64_pair(enc_w, enc_h))
        i_set_u64(in_type, ctypes.byref(MF_MT_FRAME_RATE), _pack_u64_pair(fps, 1))
        i_set_u64(in_type, ctypes.byref(MF_MT_PIXEL_ASPECT_RATIO), _pack_u64_pair(1, 1))
        # Positive default stride = top-down RGB32 matching GdiplusLockBits
        i_set_u32(in_type, ctypes.byref(MF_MT_DEFAULT_STRIDE), enc_w * 4)

        hr = _vtable_fn(writer, 4, ctypes.c_long, wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p)(
            writer, stream_idx.value, in_type, None
        )
        if hr < 0:
            raise RuntimeError(f"IMFSinkWriter.SetInputMediaType failed (0x{hr & 0xFFFFFFFF:08X})")

        # Optional AAC audio stream (48kHz / 44.1kHz stereo 16-bit PCM -> 128kbps AAC)
        if audio_pcm and len(audio_pcm) >= 4096 and audio_sample_rate in (44100, 48000) and audio_channels in (1, 2):
            try:
                if mfplat.MFCreateMediaType(ctypes.byref(aud_out_type)) >= 0 and aud_out_type.value:
                    ao_u32 = _vtable_fn(aud_out_type, 21, ctypes.c_long, ctypes.POINTER(_GUID), wintypes.UINT)
                    ao_guid = _vtable_fn(aud_out_type, 24, ctypes.c_long, ctypes.POINTER(_GUID), ctypes.POINTER(_GUID))
                    ao_guid(aud_out_type, ctypes.byref(MF_MT_MAJOR_TYPE), ctypes.byref(MFMediaType_Audio))
                    ao_guid(aud_out_type, ctypes.byref(MF_MT_SUBTYPE), ctypes.byref(MFAudioFormat_AAC))
                    ao_u32(aud_out_type, ctypes.byref(MF_MT_AUDIO_BITS_PER_SAMPLE), 16)
                    ao_u32(aud_out_type, ctypes.byref(MF_MT_AUDIO_NUM_CHANNELS), audio_channels)
                    ao_u32(aud_out_type, ctypes.byref(MF_MT_AUDIO_SAMPLES_PER_SECOND), audio_sample_rate)
                    ao_u32(aud_out_type, ctypes.byref(MF_MT_AUDIO_AVG_BYTES_PER_SECOND), 16000)  # 128 kbps
                    ao_u32(aud_out_type, ctypes.byref(MF_MT_AAC_PAYLOAD_TYPE), 0)
                    ao_u32(aud_out_type, ctypes.byref(MF_MT_AAC_AUDIO_PROFILE_LEVEL_INDICATION), 0x29)

                    hr_as = _vtable_fn(writer, 3, ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD))(
                        writer, aud_out_type, ctypes.byref(audio_stream_idx)
                    )
                    if hr_as >= 0 and mfplat.MFCreateMediaType(ctypes.byref(aud_in_type)) >= 0 and aud_in_type.value:
                        ai_u32 = _vtable_fn(aud_in_type, 21, ctypes.c_long, ctypes.POINTER(_GUID), wintypes.UINT)
                        ai_guid = _vtable_fn(aud_in_type, 24, ctypes.c_long, ctypes.POINTER(_GUID), ctypes.POINTER(_GUID))
                        block_align = audio_channels * 2
                        ai_guid(aud_in_type, ctypes.byref(MF_MT_MAJOR_TYPE), ctypes.byref(MFMediaType_Audio))
                        ai_guid(aud_in_type, ctypes.byref(MF_MT_SUBTYPE), ctypes.byref(MFAudioFormat_PCM))
                        ai_u32(aud_in_type, ctypes.byref(MF_MT_AUDIO_BITS_PER_SAMPLE), 16)
                        ai_u32(aud_in_type, ctypes.byref(MF_MT_AUDIO_NUM_CHANNELS), audio_channels)
                        ai_u32(aud_in_type, ctypes.byref(MF_MT_AUDIO_SAMPLES_PER_SECOND), audio_sample_rate)
                        ai_u32(aud_in_type, ctypes.byref(MF_MT_AUDIO_BLOCK_ALIGNMENT), block_align)
                        ai_u32(aud_in_type, ctypes.byref(MF_MT_AUDIO_AVG_BYTES_PER_SECOND), audio_sample_rate * block_align)

                        hr_ai = _vtable_fn(writer, 4, ctypes.c_long, wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p)(
                            writer, audio_stream_idx.value, aud_in_type, None
                        )
                        if hr_ai >= 0:
                            has_audio = True
            except Exception:
                has_audio = False

        hr = _vtable_fn(writer, 5, ctypes.c_long)(writer)
        if hr < 0:
            raise RuntimeError(f"IMFSinkWriter.BeginWriting failed (0x{hr & 0xFFFFFFFF:08X})")

        write_sample_fn = _vtable_fn(writer, 6, ctypes.c_long, wintypes.DWORD, ctypes.c_void_p)
        frame_dur_100ns = int(round(10_000_000 / float(fps)))
        expected_bytes = enc_w * enc_h * 4
        written = 0

        for idx, jpg in enumerate(jpeg_frames):
            rgb32 = _decode_jpeg_to_rgb32(gdiplus, ole32, kernel32, jpg, enc_w, enc_h)
            if not rgb32 or len(rgb32) < expected_bytes:
                continue

            buf = ctypes.c_void_p()
            sample = ctypes.c_void_p()
            try:
                if mfplat.MFCreateMemoryBuffer(expected_bytes, ctypes.byref(buf)) < 0 or not buf.value:
                    continue
                # IMFMediaBuffer vtable: 3=Lock, 4=Unlock, 6=SetCurrentLength
                p_data = ctypes.c_void_p()
                hr_lock = _vtable_fn(
                    buf, 3, ctypes.c_long,
                    ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(wintypes.DWORD)
                )(buf, ctypes.byref(p_data), None, None)
                if hr_lock < 0 or not p_data.value:
                    continue
                try:
                    ctypes.memmove(p_data, rgb32, expected_bytes)
                finally:
                    _vtable_fn(buf, 4, ctypes.c_long)(buf)
                _vtable_fn(buf, 6, ctypes.c_long, wintypes.DWORD)(buf, expected_bytes)

                if mfplat.MFCreateSample(ctypes.byref(sample)) < 0 or not sample.value:
                    continue
                # IMFSample vtable (inherits IMFAttributes: 0..32 -> 33 total):
                # 36: SetSampleTime(LONGLONG)
                # 38: SetSampleDuration(LONGLONG)
                # 42: AddBuffer(IMFMediaBuffer*)
                _vtable_fn(sample, 42, ctypes.c_long, ctypes.c_void_p)(sample, buf)
                _vtable_fn(sample, 36, ctypes.c_long, ctypes.c_int64)(sample, written * frame_dur_100ns)
                _vtable_fn(sample, 38, ctypes.c_long, ctypes.c_int64)(sample, frame_dur_100ns)

                hr_ws = write_sample_fn(writer, stream_idx.value, sample)
                if hr_ws >= 0:
                    written += 1
            finally:
                _com_release(sample)
                _com_release(buf)

        if written == 0:
            raise RuntimeError("No frames were written to MP4.")

        # Write AAC audio samples trimmed/padded to match total video duration
        if has_audio and audio_pcm:
            block_align = audio_channels * 2
            video_dur_sec = written / float(fps)
            max_audio_bytes = int(round(video_dur_sec * audio_sample_rate)) * block_align
            trimmed_pcm = audio_pcm[:max_audio_bytes]
            if len(trimmed_pcm) < max_audio_bytes:
                trimmed_pcm += bytes(max_audio_bytes - len(trimmed_pcm))
            chunk_frames = 1024
            chunk_bytes = chunk_frames * block_align
            total_samples_written = 0
            offset = 0
            while offset < len(trimmed_pcm):
                chunk = trimmed_pcm[offset : offset + chunk_bytes]
                n_frames = len(chunk) // block_align
                if n_frames <= 0:
                    break
                actual_len = n_frames * block_align
                abuf = ctypes.c_void_p()
                asample = ctypes.c_void_p()
                try:
                    if mfplat.MFCreateMemoryBuffer(actual_len, ctypes.byref(abuf)) >= 0 and abuf.value:
                        p_aud = ctypes.c_void_p()
                        if _vtable_fn(
                            abuf, 3, ctypes.c_long,
                            ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(wintypes.DWORD)
                        )(abuf, ctypes.byref(p_aud), None, None) >= 0 and p_aud.value:
                            try:
                                ctypes.memmove(p_aud, chunk, actual_len)
                            finally:
                                _vtable_fn(abuf, 4, ctypes.c_long)(abuf)
                            _vtable_fn(abuf, 6, ctypes.c_long, wintypes.DWORD)(abuf, actual_len)
                            if mfplat.MFCreateSample(ctypes.byref(asample)) >= 0 and asample.value:
                                ts_100ns = (total_samples_written * 10_000_000) // audio_sample_rate
                                dur_100ns = (n_frames * 10_000_000) // audio_sample_rate
                                _vtable_fn(asample, 42, ctypes.c_long, ctypes.c_void_p)(asample, abuf)
                                _vtable_fn(asample, 36, ctypes.c_long, ctypes.c_int64)(asample, ts_100ns)
                                _vtable_fn(asample, 38, ctypes.c_long, ctypes.c_int64)(asample, dur_100ns)
                                write_sample_fn(writer, audio_stream_idx.value, asample)
                                total_samples_written += n_frames
                finally:
                    _com_release(asample)
                    _com_release(abuf)
                offset += actual_len

        hr = _vtable_fn(writer, 11, ctypes.c_long)(writer)
        if hr < 0:
            raise RuntimeError(f"IMFSinkWriter.Finalize failed (0x{hr & 0xFFFFFFFF:08X})")

        finalized = True
        return mp4_path
    finally:
        _com_release(aud_in_type)
        _com_release(aud_out_type)
        _com_release(in_type)
        _com_release(out_type)
        _com_release(writer)
        _com_release(attrs)
        if not locals().get("finalized"):
            try:
                if mp4_path.exists():
                    mp4_path.unlink()
            except OSError:
                pass
        if mf_started:
            mfplat.MFShutdown()
        gdiplus.GdiplusShutdown(gp_token)
        if co_inited:
            ole32.CoUninitialize()
