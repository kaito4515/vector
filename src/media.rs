//! Native Windows WASAPI loopback audio capture + Media Foundation H.264/AAC MP4 recorder
//! and rolling RAM ReplayBuffer for `/record` and `/replay`.

use crate::win32::capture_screen_bgra;
use std::collections::VecDeque;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};

use windows::core::PCWSTR;
use windows::Win32::Media::Audio::{
    eConsole, eRender, IAudioCaptureClient, IAudioClient, IMMDeviceEnumerator, MMDeviceEnumerator,
    AUDCLNT_BUFFERFLAGS_SILENT, AUDCLNT_SHAREMODE_SHARED, AUDCLNT_STREAMFLAGS_LOOPBACK,
    WAVEFORMATEX,
};
use windows::Win32::Media::MediaFoundation::{
    IMFAttributes, IMFMediaBuffer, IMFMediaType, IMFSample, IMFSinkWriter, MFAudioFormat_AAC,
    MFAudioFormat_PCM, MFCreateAttributes, MFCreateMediaType, MFCreateMemoryBuffer,
    MFCreateSample, MFCreateSinkWriterFromURL, MFMediaType_Audio, MFMediaType_Video, MFShutdown,
    MFStartup, MFVideoFormat_H264, MFVideoFormat_RGB32, MFVideoInterlace_Progressive,
    MF_MT_ALL_SAMPLES_INDEPENDENT, MF_MT_AUDIO_AVG_BYTES_PER_SECOND, MF_MT_AUDIO_BITS_PER_SAMPLE,
    MF_MT_AUDIO_NUM_CHANNELS, MF_MT_AUDIO_SAMPLES_PER_SECOND, MF_MT_AVG_BITRATE,
    MF_MT_FRAME_RATE, MF_MT_FRAME_SIZE, MF_MT_INTERLACE_MODE, MF_MT_MAJOR_TYPE,
    MF_MT_PIXEL_ASPECT_RATIO, MF_MT_SUBTYPE, MF_READWRITE_ENABLE_HARDWARE_TRANSFORMS,
    MFSTARTUP_FULL, MF_VERSION,
};
use windows::Win32::System::Com::{
    CoCreateInstance, CoInitializeEx, CoTaskMemFree, CoUninitialize, CLSCTX_ALL,
    COINIT_MULTITHREADED,
};

#[derive(Clone)]
pub struct ReplayFrame {
    pub timestamp: Instant,
    pub width: u32,
    pub height: u32,
    pub bgra: Vec<u8>,
}

/// Captures system desktop audio via WASAPI loopback as stereo 48kHz 16-bit PCM.
pub struct WasapiLoopbackCapture {
    stop: Arc<AtomicBool>,
    samples: Arc<Mutex<Vec<u8>>>,
    sample_rate: Arc<Mutex<u32>>,
    channels: Arc<Mutex<u16>>,
    handle: Option<thread::JoinHandle<()>>,
}

impl WasapiLoopbackCapture {
    pub fn start() -> Self {
        let stop = Arc::new(AtomicBool::new(false));
        let samples = Arc::new(Mutex::new(Vec::<u8>::new()));
        let sample_rate = Arc::new(Mutex::new(48000u32));
        let channels = Arc::new(Mutex::new(2u16));

        let stop_c = stop.clone();
        let samples_c = samples.clone();
        let sr_c = sample_rate.clone();
        let ch_c = channels.clone();

        let handle = thread::spawn(move || {
            unsafe {
                let _ = CoInitializeEx(None, COINIT_MULTITHREADED);
                let _ = capture_wasapi_loop(&stop_c, &samples_c, &sr_c, &ch_c);
                CoUninitialize();
            }
        });

        Self {
            stop,
            samples,
            sample_rate,
            channels,
            handle: Some(handle),
        }
    }

    pub fn stop_and_take(mut self) -> (Vec<u8>, u32, u16) {
        self.stop.store(true, Ordering::SeqCst);
        if let Some(h) = self.handle.take() {
            let _ = h.join();
        }
        let pcm = self.samples.lock().map(|g| g.clone()).unwrap_or_default();
        let sr = *self.sample_rate.lock().unwrap_or_else(|e| e.into_inner());
        let ch = *self.channels.lock().unwrap_or_else(|e| e.into_inner());
        (pcm, sr, ch)
    }
}

unsafe fn capture_wasapi_loop(
    stop: &AtomicBool,
    out_pcm: &Mutex<Vec<u8>>,
    out_sr: &Mutex<u32>,
    out_ch: &Mutex<u16>,
) -> windows::core::Result<()> {
    let enumerator: IMMDeviceEnumerator =
        CoCreateInstance(&MMDeviceEnumerator, None, CLSCTX_ALL)?;
    let device = enumerator.GetDefaultAudioEndpoint(eRender, eConsole)?;
    let audio_client: IAudioClient = device.Activate(CLSCTX_ALL, None)?;
    let mix_ptr: *mut WAVEFORMATEX = audio_client.GetMixFormat()?;
    if mix_ptr.is_null() {
        return Ok(());
    }
    let fmt = *mix_ptr;
    let src_channels = fmt.nChannels.max(1);
    let src_sr = fmt.nSamplesPerSec.max(8000);
    let src_bits = fmt.wBitsPerSample;
    let is_float = fmt.wFormatTag == 3 || (fmt.wFormatTag == 0xFFFE && src_bits == 32);

    if let Ok(mut g) = out_sr.lock() {
        *g = src_sr;
    }
    if let Ok(mut g) = out_ch.lock() {
        *g = 2; // normalize to stereo i16 PCM
    }

    let init_res = audio_client.Initialize(
        AUDCLNT_SHAREMODE_SHARED,
        AUDCLNT_STREAMFLAGS_LOOPBACK,
        10_000_000, // 1s buffer
        0,
        mix_ptr,
        None,
    );
    CoTaskMemFree(Some(mix_ptr.cast()));
    init_res?;

    let capture_client: IAudioCaptureClient = audio_client.GetService()?;
    audio_client.Start()?;

    while !stop.load(Ordering::SeqCst) {
        thread::sleep(Duration::from_millis(12));
        loop {
            let packet_len = capture_client.GetNextPacketSize().unwrap_or(0);
            if packet_len == 0 {
                break;
            }
            let mut data_ptr = std::ptr::null_mut();
            let mut num_frames = 0u32;
            let mut flags = 0u32;
            if capture_client
                .GetBuffer(&mut data_ptr, &mut num_frames, &mut flags, None, None)
                .is_err()
            {
                break;
            }

            let frames = num_frames as usize;
            let mut chunk_pcm = Vec::with_capacity(frames * 4);
            if (flags & (AUDCLNT_BUFFERFLAGS_SILENT.0 as u32)) != 0 || data_ptr.is_null() {
                chunk_pcm.resize(frames * 4, 0u8);
            } else if is_float && src_bits == 32 {
                let floats = std::slice::from_raw_parts(
                    data_ptr as *const f32,
                    frames * (src_channels as usize),
                );
                for f in 0..frames {
                    let base = f * (src_channels as usize);
                    let l = floats[base];
                    let r = if src_channels >= 2 { floats[base + 1] } else { l };
                    let li = if l.is_finite() {
                        (l.clamp(-1.0, 1.0) * 32767.0) as i16
                    } else {
                        0
                    };
                    let ri = if r.is_finite() {
                        (r.clamp(-1.0, 1.0) * 32767.0) as i16
                    } else {
                        0
                    };
                    chunk_pcm.extend_from_slice(&li.to_le_bytes());
                    chunk_pcm.extend_from_slice(&ri.to_le_bytes());
                }
            } else if src_bits == 16 {
                let ints = std::slice::from_raw_parts(
                    data_ptr as *const i16,
                    frames * (src_channels as usize),
                );
                for f in 0..frames {
                    let base = f * (src_channels as usize);
                    let l = ints[base];
                    let r = if src_channels >= 2 { ints[base + 1] } else { l };
                    chunk_pcm.extend_from_slice(&l.to_le_bytes());
                    chunk_pcm.extend_from_slice(&r.to_le_bytes());
                }
            }

            let _ = capture_client.ReleaseBuffer(num_frames);

            if !chunk_pcm.is_empty() {
                if let Ok(mut g) = out_pcm.lock() {
                    // Cap at ~25 MB (~2+ minutes stereo 48kHz)
                    if g.len() < 25 * 1024 * 1024 {
                        g.extend_from_slice(&chunk_pcm);
                    }
                }
            }
        }
    }

    let _ = audio_client.Stop();
    Ok(())
}

fn pack_u64(hi: u32, lo: u32) -> u64 {
    ((hi as u64) << 32) | (lo as u64)
}

/// Encode BGRA frames (+ optional stereo 16-bit PCM audio) into an H.264 + AAC `.mp4` via Windows Media Foundation.
pub fn encode_mp4_h264(
    output_path: &Path,
    width: u32,
    height: u32,
    fps: u32,
    frames_bgra: &[Vec<u8>],
    audio_pcm: Option<(&[u8], u32, u16)>,
) -> Result<PathBuf, String> {
    if frames_bgra.is_empty() {
        return Err("No frames to encode.".into());
    }
    if let Some(parent) = output_path.parent() {
        let _ = std::fs::create_dir_all(parent);
    }
    let w = (width & !1).max(2);
    let h = (height & !1).max(2);
    let fps = fps.clamp(1, 30);

    unsafe {
        let _ = CoInitializeEx(None, COINIT_MULTITHREADED);
        MFStartup(MF_VERSION, MFSTARTUP_FULL).map_err(|e| format!("MFStartup error: {e}"))?;

        let encode_res = (|| -> Result<(), String> {
            let mut attrs: Option<IMFAttributes> = None;
            MFCreateAttributes(&mut attrs, 1).map_err(|e| e.to_string())?;
            if let Some(ref a) = attrs {
                let _ = a.SetUINT32(&MF_READWRITE_ENABLE_HARDWARE_TRANSFORMS, 1);
            }
            let wide_path = crate::win32::to_wide(&output_path.to_string_lossy());
            let writer: IMFSinkWriter =
                MFCreateSinkWriterFromURL(PCWSTR(wide_path.as_ptr()), None, attrs.as_ref())
                    .map_err(|e| format!("SinkWriter creation failed: {e}"))?;

            // Output video stream: H.264
            let out_vtype: IMFMediaType = MFCreateMediaType().map_err(|e| e.to_string())?;
            out_vtype.SetGUID(&MF_MT_MAJOR_TYPE, &MFMediaType_Video).map_err(|e| e.to_string())?;
            out_vtype.SetGUID(&MF_MT_SUBTYPE, &MFVideoFormat_H264).map_err(|e| e.to_string())?;
            out_vtype.SetUINT32(&MF_MT_AVG_BITRATE, 4_000_000).map_err(|e| e.to_string())?;
            out_vtype.SetUINT32(&MF_MT_INTERLACE_MODE, MFVideoInterlace_Progressive.0 as u32).map_err(|e| e.to_string())?;
            out_vtype.SetUINT64(&MF_MT_FRAME_SIZE, pack_u64(w, h)).map_err(|e| e.to_string())?;
            out_vtype.SetUINT64(&MF_MT_FRAME_RATE, pack_u64(fps, 1)).map_err(|e| e.to_string())?;
            out_vtype.SetUINT64(&MF_MT_PIXEL_ASPECT_RATIO, pack_u64(1, 1)).map_err(|e| e.to_string())?;
            let v_stream = writer.AddStream(&out_vtype).map_err(|e| format!("Add video stream failed: {e}"))?;

            // Input video stream: RGB32 (BGRA)
            let in_vtype: IMFMediaType = MFCreateMediaType().map_err(|e| e.to_string())?;
            in_vtype.SetGUID(&MF_MT_MAJOR_TYPE, &MFMediaType_Video).map_err(|e| e.to_string())?;
            in_vtype.SetGUID(&MF_MT_SUBTYPE, &MFVideoFormat_RGB32).map_err(|e| e.to_string())?;
            in_vtype.SetUINT32(&MF_MT_INTERLACE_MODE, MFVideoInterlace_Progressive.0 as u32).map_err(|e| e.to_string())?;
            in_vtype.SetUINT64(&MF_MT_FRAME_SIZE, pack_u64(w, h)).map_err(|e| e.to_string())?;
            in_vtype.SetUINT64(&MF_MT_FRAME_RATE, pack_u64(fps, 1)).map_err(|e| e.to_string())?;
            in_vtype.SetUINT64(&MF_MT_PIXEL_ASPECT_RATIO, pack_u64(1, 1)).map_err(|e| e.to_string())?;
            writer.SetInputMediaType(v_stream, &in_vtype, None).map_err(|e| format!("Set video input failed: {e}"))?;

            // Optional AAC audio stream
            let mut a_stream: Option<u32> = None;
            if let Some((pcm, sr, ch)) = audio_pcm {
                if !pcm.is_empty() && (sr == 44100 || sr == 48000) {
                    if let Ok(out_atype) = MFCreateMediaType() {
                        let _ = out_atype.SetGUID(&MF_MT_MAJOR_TYPE, &MFMediaType_Audio);
                        let _ = out_atype.SetGUID(&MF_MT_SUBTYPE, &MFAudioFormat_AAC);
                        let _ = out_atype.SetUINT32(&MF_MT_AUDIO_BITS_PER_SAMPLE, 16);
                        let _ = out_atype.SetUINT32(&MF_MT_AUDIO_SAMPLES_PER_SECOND, sr);
                        let _ = out_atype.SetUINT32(&MF_MT_AUDIO_NUM_CHANNELS, ch as u32);
                        let _ = out_atype.SetUINT32(&MF_MT_AUDIO_AVG_BYTES_PER_SECOND, 16000);
                        if let Ok(idx) = writer.AddStream(&out_atype) {
                            if let Ok(in_atype) = MFCreateMediaType() {
                                let _ = in_atype.SetGUID(&MF_MT_MAJOR_TYPE, &MFMediaType_Audio);
                                let _ = in_atype.SetGUID(&MF_MT_SUBTYPE, &MFAudioFormat_PCM);
                                let _ = in_atype.SetUINT32(&MF_MT_AUDIO_BITS_PER_SAMPLE, 16);
                                let _ = in_atype.SetUINT32(&MF_MT_AUDIO_SAMPLES_PER_SECOND, sr);
                                let _ = in_atype.SetUINT32(&MF_MT_AUDIO_NUM_CHANNELS, ch as u32);
                                let _ = in_atype.SetUINT32(&MF_MT_ALL_SAMPLES_INDEPENDENT, 1);
                                if writer.SetInputMediaType(idx, &in_atype, None).is_ok() {
                                    a_stream = Some(idx);
                                }
                            }
                        }
                    }
                }
            }

            writer.BeginWriting().map_err(|e| format!("BeginWriting failed: {e}"))?;

            let frame_dur_hns: i64 = 10_000_000 / (fps as i64);
            let stride = (w as usize) * 4;
            let frame_bytes = stride * (h as usize);

            // Write video frames (flip bottom-up for MF RGB32 convention)
            for (i, bgra) in frames_bgra.iter().enumerate() {
                if bgra.len() < frame_bytes {
                    continue;
                }
                let buf: IMFMediaBuffer = MFCreateMemoryBuffer(frame_bytes as u32).map_err(|e| e.to_string())?;
                let mut dst_ptr = std::ptr::null_mut();
                buf.Lock(&mut dst_ptr, None, None).map_err(|e| e.to_string())?;
                let dst = std::slice::from_raw_parts_mut(dst_ptr, frame_bytes);
                let src_stride = (width as usize) * 4;
                for row in 0..(h as usize) {
                    let src_row = (h as usize - 1 - row) * src_stride;
                    let dst_row = row * stride;
                    if src_row + stride <= bgra.len() {
                        dst[dst_row..dst_row + stride].copy_from_slice(&bgra[src_row..src_row + stride]);
                    }
                }
                let _ = buf.Unlock();
                let _ = buf.SetCurrentLength(frame_bytes as u32);

                let sample: IMFSample = MFCreateSample().map_err(|e| e.to_string())?;
                sample.AddBuffer(&buf).map_err(|e| e.to_string())?;
                sample.SetSampleTime((i as i64) * frame_dur_hns).map_err(|e| e.to_string())?;
                sample.SetSampleDuration(frame_dur_hns).map_err(|e| e.to_string())?;
                writer.WriteSample(v_stream, &sample).map_err(|e| format!("WriteSample video failed: {e}"))?;
            }

            // Write PCM audio chunks
            if let (Some(ai), Some((pcm, sr, ch))) = (a_stream, audio_pcm) {
                let bytes_per_sec = (sr as usize) * (ch as usize) * 2;
                let chunk_bytes = (bytes_per_sec / 10).max(4) & !3; // ~100ms aligned
                let mut offset = 0usize;
                let mut pts_hns = 0i64;
                while offset < pcm.len() {
                    let end = (offset + chunk_bytes).min(pcm.len());
                    let slice = &pcm[offset..end];
                    let dur_hns = ((slice.len() as i64) * 10_000_000) / (bytes_per_sec as i64).max(1);
                    if let Ok(buf) = MFCreateMemoryBuffer(slice.len() as u32) {
                        let mut ptr = std::ptr::null_mut();
                        if buf.Lock(&mut ptr, None, None).is_ok() {
                            std::ptr::copy_nonoverlapping(slice.as_ptr(), ptr, slice.len());
                            let _ = buf.Unlock();
                            let _ = buf.SetCurrentLength(slice.len() as u32);
                            if let Ok(sample) = MFCreateSample() {
                                let _ = sample.AddBuffer(&buf);
                                let _ = sample.SetSampleTime(pts_hns);
                                let _ = sample.SetSampleDuration(dur_hns);
                                let _ = writer.WriteSample(ai, &sample);
                            }
                        }
                    }
                    pts_hns += dur_hns;
                    offset = end;
                }
            }

            writer.Finalize().map_err(|e| format!("Finalize MP4 failed: {e}"))?;
            Ok(())
        })();

        let _ = MFShutdown();
        CoUninitialize();
        encode_res?;
    }
    Ok(output_path.to_path_buf())
}

/// Record the screen (+ WASAPI system audio) for `duration_secs` at `fps` into an H.264+AAC MP4.
pub fn record_screen_mp4(
    output_path: &Path,
    duration_secs: u32,
    fps: u32,
    cancel: &AtomicBool,
    on_progress: &dyn Fn(&str),
) -> Result<PathBuf, String> {
    let dur = duration_secs.clamp(1, 120);
    let fps = fps.clamp(1, 24);
    let interval = Duration::from_secs_f64(1.0 / fps as f64);

    let audio = WasapiLoopbackCapture::start();
    let mut frames = Vec::new();
    let mut width = 0u32;
    let mut height = 0u32;

    let t0 = Instant::now();
    on_progress(&format!("Recording screen ({dur}s @ {fps} FPS + system audio)..."));
    while t0.elapsed() < Duration::from_secs(dur as u64) {
        if cancel.load(Ordering::SeqCst) {
            break;
        }
        let f_start = Instant::now();
        if let Ok((w, h, bgra)) = capture_screen_bgra() {
            if width == 0 {
                width = w;
                height = h;
            }
            if w == width && h == height {
                frames.push(bgra);
            }
        }
        if let Some(rem) = interval.checked_sub(f_start.elapsed()) {
            thread::sleep(rem);
        }
    }

    let (pcm, sr, ch) = audio.stop_and_take();
    if frames.is_empty() {
        return Err("Recording cancelled or no frames captured.".into());
    }
    on_progress("Encoding H.264 + AAC MP4...");
    let audio_arg = if pcm.is_empty() {
        None
    } else {
        Some((pcm.as_slice(), sr, ch))
    };
    encode_mp4_h264(output_path, width, height, fps, &frames, audio_arg)
}

/// Lightweight rolling RAM Replay Buffer for instant `/replay <seconds>` clip saving.
pub struct ReplayBuffer {
    running: Arc<AtomicBool>,
    frames: Arc<Mutex<VecDeque<ReplayFrame>>>,
    fps: u32,
}

impl ReplayBuffer {
    pub fn start(max_seconds: u32, fps: u32) -> Self {
        let fps = fps.clamp(2, 15);
        let max_frames = (max_seconds.clamp(5, 60) * fps) as usize;
        let running = Arc::new(AtomicBool::new(true));
        let frames = Arc::new(Mutex::new(VecDeque::<ReplayFrame>::with_capacity(max_frames.min(360))));

        let run_c = running.clone();
        let frames_c = frames.clone();
        thread::spawn(move || {
            let interval = Duration::from_secs_f64(1.0 / fps as f64);
            while run_c.load(Ordering::SeqCst) {
                let t0 = Instant::now();
                if let Ok((w, h, bgra)) = capture_screen_bgra() {
                    if let Ok(mut g) = frames_c.lock() {
                        // Cap total RAM around ~180 MB (or max_frames)
                        while g.len() >= max_frames.min(180) {
                            g.pop_front();
                        }
                        g.push_back(ReplayFrame {
                            timestamp: Instant::now(),
                            width: w,
                            height: h,
                            bgra,
                        });
                    }
                }
                if let Some(rem) = interval.checked_sub(t0.elapsed()) {
                    thread::sleep(rem);
                }
            }
        });

        Self {
            running,
            frames,
            fps,
        }
    }

    pub fn stop(&self) {
        self.running.store(false, Ordering::SeqCst);
        if let Ok(mut g) = self.frames.lock() {
            g.clear();
        }
    }

    pub fn save_last_seconds(&self, seconds: u32, output_path: &Path) -> Result<PathBuf, String> {
        let cutoff = Instant::now() - Duration::from_secs(seconds.clamp(1, 60) as u64);
        let snapshot: Vec<ReplayFrame> = {
            let g = self.frames.lock().map_err(|_| "Replay buffer lock error".to_string())?;
            g.iter().filter(|f| f.timestamp >= cutoff).cloned().collect()
        };
        let first = snapshot
            .first()
            .ok_or("Replay buffer is empty — give it a few seconds to capture frames.")?;
        let (w, h) = (first.width, first.height);
        let raw_frames: Vec<Vec<u8>> = snapshot
            .into_iter()
            .filter(|f| f.width == w && f.height == h)
            .map(|f| f.bgra)
            .collect();
        encode_mp4_h264(output_path, w, h, self.fps, &raw_frames, None)
    }
}
