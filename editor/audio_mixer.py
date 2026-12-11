"""
Editor PRO - Modulo 5: Masterizacao de Voz (-14 LUFS) + Mixagem de Trilha Ambiente + SFX.
"""
import json
import subprocess
from pathlib import Path
import numpy as np
from scipy.io import wavfile


SR = 48000
MUSIC_EXTS = {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac"}


def _find_music_track(music_dir: Path) -> Path | None:
    if not music_dir.exists():
        return None
    tracks = sorted(
        p for p in music_dir.iterdir()
        if p.is_file() and p.suffix.lower() in MUSIC_EXTS
    )
    return tracks[0] if tracks else None


def _prepare_music_bed(music_path: Path, duration_sec: float, work_dir: Path) -> np.ndarray | None:
    """Decodifica musica real em loop para 48kHz stereo normalizada (-18 LUFS)."""
    tmp_wav = work_dir / "_music_bed_48k.wav"
    res = subprocess.run(
        [
            "ffmpeg", "-y",
            "-stream_loop", "-1",
            "-i", str(music_path),
            "-t", f"{duration_sec:.3f}",
            "-af", "highpass=f=40,loudnorm=I=-18:TP=-2.0:LRA=9",
            "-ar", str(SR), "-ac", "2", "-c:a", "pcm_s16le",
            str(tmp_wav),
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    if res.returncode == 0 and tmp_wav.is_file():
        return _read_wav_float_stereo(tmp_wav)
    return None


def _compute_ducking_curve(voice: np.ndarray, music_idle_db: float = -15.0, music_talk_db: float = -24.0) -> np.ndarray:
    """Calcula curva suave de ducking: abaixa a musica durante a voz e sobe nos respiros."""
    mono = np.mean(np.abs(voice), axis=1)
    # Envelope em blocos de 50ms para eficiencia + interpolacao linear suave
    hop = int(0.05 * SR)
    n_blocks = max(1, int(np.ceil(len(mono) / hop)))
    block_rms = np.zeros(n_blocks, dtype=np.float32)
    for b in range(n_blocks):
        seg = mono[b * hop : (b + 1) * hop]
        if len(seg):
            block_rms[b] = float(np.sqrt(np.mean(seg * seg)))

    # Suavizacao de ataque rapido (~100ms) e retorno macio (~450ms)
    talking = np.clip((block_rms - 0.014) / 0.035, 0.0, 1.0)
    smooth = np.zeros_like(talking)
    cur = 0.0
    for i, val in enumerate(talking):
        alpha = 0.45 if val > cur else 0.10
        cur = cur + alpha * (val - cur)
        smooth[i] = cur

    idle_lin = db_to_lin(music_idle_db)
    talk_lin = db_to_lin(music_talk_db)
    block_gain = idle_lin + (talk_lin - idle_lin) * smooth

    x_blocks = np.linspace(0, len(voice) - 1, n_blocks)
    gain_curve = np.interp(np.arange(len(voice)), x_blocks, block_gain).astype(np.float32)
    return gain_curve[:, None]


def master_voice(raw_cut_wav: Path, mastered_wav: Path, target_lufs: float = -14.0):
    """
    Limpa ruido, adiciona presenca vocal editorial, comprime suavemente
    e normaliza para padrao Instagram Reels (-14 LUFS).
    """
    af = (
        "highpass=f=75,"
        "afftdn=nf=-24:tn=1,"
        "equalizer=f=180:t=q:w=1.2:g=1.8,"
        "equalizer=f=3200:t=q:w=1.4:g=2.6,"
        "equalizer=f=8500:t=q:w=1.0:g=1.5,"
        "acompressor=threshold=-20dB:ratio=3.2:attack=8:release=110:makeup=5,"
        f"loudnorm=I={target_lufs}:TP=-1.5:LRA=8"
    )
    subprocess.run([
        "ffmpeg", "-y", "-i", str(raw_cut_wav),
        "-af", af,
        "-ar", str(SR), "-ac", "2", "-c:a", "pcm_s16le",
        str(mastered_wav),
    ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _read_wav_float_stereo(path: Path) -> np.ndarray:
    sr, data = wavfile.read(str(path))
    if data.dtype == np.int16:
        arr = data.astype(np.float32) / 32768.0
    elif data.dtype == np.int32:
        arr = data.astype(np.float32) / 2147483648.0
    else:
        arr = data.astype(np.float32)
    if arr.ndim == 1:
        arr = np.stack([arr, arr], axis=1)
    return arr


def db_to_lin(db: float) -> float:
    return float(10.0 ** (db / 20.0))


def mix_final_audio(
    voice_raw_wav: Path,
    storyboard: dict,
    sfx_dir: Path,
    style: dict,
    work_dir: Path,
) -> Path:
    """
    Masteriza a voz e mixa com trilha ambiente discreta + todos os SFX no timestamp exato.
    """
    mastered_voice = work_dir / "voice_mastered.wav"
    final_mix_wav = work_dir / "audio_final_mix.wav"

    audio_cfg = style.get("audio", {})
    target_lufs = float(audio_cfg.get("target_lufs", -14.0))
    ambient_gain = db_to_lin(float(audio_cfg.get("ambient_gain_db", -25.0)))
    default_sfx_gain = db_to_lin(float(audio_cfg.get("sfx_gain_db", -9.0)))

    print("[AudioMixer] Masterizando voz para padrao Instagram (-14 LUFS)...")
    master_voice(voice_raw_wav, mastered_voice, target_lufs=target_lufs)

    voice = _read_wav_float_stereo(mastered_voice)
    total_samples = len(voice)
    mix = voice.copy()

    # Add real background music with automatic sidechain ducking (or fallback to ambient_bed.wav)
    music_dir = sfx_dir.parent / "music"
    music_track = _find_music_track(music_dir)
    bed_label = "trilha ambiente"

    if music_track:
        dur_sec = total_samples / float(SR)
        music = _prepare_music_bed(music_track, dur_sec, work_dir)
        if music is not None and len(music) > 0:
            if len(music) < total_samples:
                reps = int(np.ceil(total_samples / len(music)))
                music = np.tile(music, (reps, 1))
            music = music[:total_samples].copy()
            duck_gain = _compute_ducking_curve(
                voice,
                music_idle_db=float(audio_cfg.get("music_idle_db", -15.0)),
                music_talk_db=float(audio_cfg.get("music_talk_db", -24.0)),
            )
            fi = min(int(1.0 * SR), total_samples // 4)
            fo = min(int(1.8 * SR), total_samples // 3)
            if fi > 0:
                music[:fi] *= np.linspace(0.0, 1.0, fi)[:, None]
            if fo > 0:
                music[-fo:] *= np.linspace(1.0, 0.0, fo)[:, None]
            mix += music * duck_gain
            bed_label = f"música '{music_track.name}' (ducking auto)"
    else:
        bed_path = sfx_dir / "ambient_bed.wav"
        if bed_path.exists():
            bed = _read_wav_float_stereo(bed_path)
            if len(bed) < total_samples:
                reps = int(np.ceil(total_samples / len(bed)))
                bed = np.tile(bed, (reps, 1))
            bed = bed[:total_samples].copy()
            fi = min(int(1.2 * SR), total_samples // 4)
            fo = min(int(1.8 * SR), total_samples // 3)
            if fi > 0:
                bed[:fi] *= np.linspace(0.0, 1.0, fi)[:, None]
            if fo > 0:
                bed[-fo:] *= np.linspace(1.0, 0.0, fo)[:, None]
            mix += bed * ambient_gain

    # Overlay every SFX cue with frame-exact timing
    sfx_cues = storyboard.get("sfx", [])
    sfx_cache = {}
    placed = 0
    for cue in sfx_cues:
        name = cue.get("name", "pop")
        t_sec = float(cue.get("time", 0.0))
        gain_mult = float(cue.get("gain", 1.0))
        wav_file = sfx_dir / f"{name}.wav"
        if not wav_file.exists():
            continue
        if name not in sfx_cache:
            sfx_cache[name] = _read_wav_float_stereo(wav_file)
        clip = sfx_cache[name]
        start_idx = max(0, int(round(t_sec * SR)))
        end_idx = min(total_samples, start_idx + len(clip))
        if start_idx >= total_samples or end_idx <= start_idx:
            continue
        mix[start_idx:end_idx] += clip[: end_idx - start_idx] * (default_sfx_gain * gain_mult)
        placed += 1

    # Soft limiter to prevent any clipping
    peak = float(np.max(np.abs(mix)))
    if peak > 0.94:
        mix = np.tanh(mix / peak * 1.05) * 0.94

    pcm = (np.clip(mix, -0.98, 0.98) * 32767.0).astype(np.int16)
    wavfile.write(str(final_mix_wav), SR, pcm)
    print(f"[AudioMixer] Mixagem pronta: voz masterizada + {bed_label} + {placed} efeitos sonoros.")
    return final_mix_wav
