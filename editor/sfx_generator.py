"""
Editor PRO - Modulo de Efeitos Sonoros (SFX) e Trilha Ambiente Editorial.
Gera biblioteca WAV livre de direitos autorais com sintese limpa via NumPy/SciPy.
"""
from pathlib import Path
import numpy as np
from scipy.io import wavfile
from scipy.signal import butter, lfilter


SR = 48000


def _save_wav(path: Path, samples: np.ndarray):
    samples = np.clip(samples, -0.98, 0.98)
    pcm = (samples * 32767.0).astype(np.int16)
    wavfile.write(str(path), SR, pcm)


def _bandpass(sig, low, high, order=3):
    nyq = 0.5 * SR
    b, a = butter(order, [max(0.001, low / nyq), min(0.99, high / nyq)], btype="band")
    return lfilter(b, a, sig)


def _lowpass(sig, cutoff, order=3):
    nyq = 0.5 * SR
    b, a = butter(order, min(0.99, cutoff / nyq), btype="low")
    return lfilter(b, a, sig)


def make_whoosh(path: Path):
    """Smooth cinematic air whoosh (0.34s)."""
    dur = 0.34
    t = np.linspace(0, dur, int(SR * dur), endpoint=False)
    rng = np.random.default_rng(42)
    noise = rng.normal(0, 1, len(t))
    # Envelope: smooth swell and airy tail
    env = np.sin(np.pi * (t / dur) ** 0.85) ** 1.7
    # Blend two filtered bands for lush stereo-like warmth
    low_band = _bandpass(noise, 180, 900)
    mid_band = _bandpass(noise, 700, 2800)
    sweep_weight = np.exp(-((t - 0.14) / 0.08) ** 2)
    sig = (low_band * 0.65 + mid_band * 0.45 * sweep_weight) * env
    # Subtle pitch rise undertone
    sub = np.sin(2 * np.pi * (95 + 110 * (t / dur)) * t) * env * 0.18
    sig = sig + sub
    sig = sig / (np.max(np.abs(sig)) + 1e-6) * 0.82
    _save_wav(path, sig)


def make_pop(path: Path):
    """Crisp editorial UI bubble pop (0.11s)."""
    dur = 0.11
    t = np.linspace(0, dur, int(SR * dur), endpoint=False)
    # Fast pitch sweep upward like Apple/iOS UI pop
    freq = 260 + 520 * (1 - np.exp(-t * 38))
    phase = 2 * np.pi * np.cumsum(freq) / SR
    env = np.exp(-t * 42) * (1 - np.exp(-t * 450))
    sig = np.sin(phase) * env + 0.25 * np.sin(2 * phase) * np.exp(-t * 60)
    sig = sig / (np.max(np.abs(sig)) + 1e-6) * 0.78
    _save_wav(path, sig)


def make_click(path: Path):
    """Subtle tactile UI click (0.045s)."""
    dur = 0.045
    t = np.linspace(0, dur, int(SR * dur), endpoint=False)
    rng = np.random.default_rng(7)
    transient = _bandpass(rng.normal(0, 1, len(t)), 1400, 5200) * np.exp(-t * 160)
    body = np.sin(2 * np.pi * 1150 * t) * np.exp(-t * 120) * 0.55
    sig = transient * 0.7 + body
    sig = sig / (np.max(np.abs(sig)) + 1e-6) * 0.72
    _save_wav(path, sig)


def make_ding(path: Path):
    """Warm luxury bell chime for insights & CTA (0.75s)."""
    dur = 0.75
    t = np.linspace(0, dur, int(SR * dur), endpoint=False)
    # Warm major 9th glass harmonic chime
    freqs = [880.0, 1318.5, 1760.0, 2637.0]
    amps = [0.55, 0.30, 0.18, 0.08]
    decays = [4.5, 6.0, 8.5, 12.0]
    sig = np.zeros_like(t)
    attack = 1 - np.exp(-t * 350)
    for f, a, d in zip(freqs, amps, decays):
        sig += a * np.sin(2 * np.pi * f * t) * np.exp(-t * d) * attack
    sig = sig / (np.max(np.abs(sig)) + 1e-6) * 0.72
    _save_wav(path, sig)


def make_thud(path: Path):
    """Deep cinematic sub-impact for bold hook / myth-bust (0.38s)."""
    dur = 0.38
    t = np.linspace(0, dur, int(SR * dur), endpoint=False)
    # Pitch drop 135Hz -> 42Hz
    freq = 42 + 95 * np.exp(-t * 18)
    phase = 2 * np.pi * np.cumsum(freq) / SR
    env = np.exp(-t * 8.5) * (1 - np.exp(-t * 320))
    sub = np.sin(phase) * env
    rng = np.random.default_rng(99)
    punch = _lowpass(rng.normal(0, 1, len(t)), 420) * np.exp(-t * 55) * 0.35
    sig = sub + punch
    sig = sig / (np.max(np.abs(sig)) + 1e-6) * 0.88
    _save_wav(path, sig)


def make_ambient_bed(path: Path, duration: float = 120.0):
    """
    Subtle warm editorial lo-fi ambient pad (luxury perfume / documentary vibe).
    Very gentle harmonic progression so it sits seamlessly beneath voice.
    """
    t = np.linspace(0, duration, int(SR * duration), endpoint=False)
    # Slow 8-second chord cycle: Dm9 -> Bbmaj7 -> Gm7 -> A7sus4 (warm, refined, dark luxury)
    chords = [
        [146.83, 220.00, 261.63, 329.63],  # Dm7/9
        [116.54, 174.61, 220.00, 293.66],  # Bbmaj7
        [98.00, 174.61, 233.08, 293.66],   # Gm7
        [110.00, 164.81, 220.00, 293.66],  # A7sus4
    ]
    bar_sec = 6.0
    sig = np.zeros_like(t)
    for bar_idx in range(int(np.ceil(duration / bar_sec))):
        c = chords[bar_idx % len(chords)]
        start_i = int(bar_idx * bar_sec * SR)
        end_i = min(len(t), int((bar_idx + 1) * bar_sec * SR))
        if start_i >= len(t):
            break
        lt = np.linspace(0, (end_i - start_i) / SR, end_i - start_i, endpoint=False)
        # Soft crossfade envelope for each chord
        fade = np.minimum(1.0, lt / 1.4) * np.minimum(1.0, ((end_i - start_i) / SR - lt) / 1.4)
        chord_wave = np.zeros_like(lt)
        for idx_f, f in enumerate(c):
            detune = 1.0 + 0.002 * np.sin(2 * np.pi * 0.15 * lt + idx_f)
            chord_wave += (0.28 / (1 + 0.25 * idx_f)) * np.sin(2 * np.pi * f * detune * lt)
            chord_wave += 0.06 * np.sin(2 * np.pi * (f * 2.0) * lt)
        # Subtle slow breathing LFO
        lfo = 0.85 + 0.15 * np.sin(2 * np.pi * 0.25 * lt)
        sig[start_i:end_i] += chord_wave * fade * lfo

    sig = _lowpass(sig, 750, order=2)
    sig = sig / (np.max(np.abs(sig)) + 1e-6) * 0.45
    _save_wav(path, sig)


def make_slash_myth(path: Path):
    """Crisp diagonal marker slash + mid-punch + warm sub-thud for MITO stamp (0.42s, phone-speaker clear!)."""
    dur = 0.42
    t = np.linspace(0, dur, int(SR * dur), endpoint=False)
    rng = np.random.default_rng(137)
    # 1) Sharp fast marker/blade slash (0.00s -> 0.17s) - super audible on phone speakers!
    slash_env = np.where(t < 0.19, np.sin(np.pi * np.clip(t / 0.19, 0, 1) ** 0.7) ** 1.3, 0.0)
    slash_air = _bandpass(rng.normal(0, 1, len(t)), 1100, 4400) * slash_env * 0.72
    # 2) Stamp impact click/snap at 0.05s
    t_imp = np.maximum(0.0, t - 0.04)
    m_imp = (t >= 0.04).astype(np.float64)
    snap = _bandpass(rng.normal(0, 1, len(t)), 400, 2600) * np.exp(-t_imp * 34) * m_imp * 0.65
    # 3) Deep cinematic thud body (170Hz -> 55Hz)
    freq = 55 + 120 * np.exp(-t_imp * 20)
    phase = 2 * np.pi * np.cumsum(freq) / SR
    sub = np.sin(phase) * np.exp(-t_imp * 8.5) * (1 - np.exp(-t_imp * 280)) * m_imp * 0.85
    sig = slash_air + snap + sub
    sig = sig / (np.max(np.abs(sig)) + 1e-6) * 0.92
    _save_wav(path, sig)


def make_typing_macbook(path: Path):
    """
    Real analog MacBook/laptop keyboard recording (CC0 Wikimedia Commons) resampled cleanly to 48kHz,
    with fallback to clean acoustic scissor-switch synthesis if source recording isn't present.
    """
    real_src = Path(r"C:\Users\davir\.gemini\antigravity\scratch\la-vie-en-parfum-editor\assets\sfx\type.wav")
    if real_src.is_file():
        sr_in, data = wavfile.read(str(real_src))
        if data.dtype == np.int16:
            x = data.astype(np.float32) / 32768.0
        elif data.dtype == np.int32:
            x = data.astype(np.float32) / 2147483648.0
        else:
            x = data.astype(np.float32)
        if x.ndim > 1:
            x = x.mean(axis=1)
        if sr_in != SR and len(x) > 10:
            n_out = int(round(len(x) * SR / sr_in))
            x = np.interp(np.linspace(0, 1, n_out), np.linspace(0, 1, len(x)), x).astype(np.float32)
        # Keep crisp 1.25s burst (tile seamlessly if source is shorter) so sound never ends before last letter
        target_n = int(SR * 1.25)
        if len(x) < target_n and len(x) > 0:
            reps = int(np.ceil(target_n / len(x)))
            x = np.tile(x, reps)
        x = x[:target_n].copy()
        n_f = min(int(SR * 0.08), len(x) // 4)
        if n_f > 1:
            x[-n_f:] *= np.linspace(1.0, 0.0, n_f, dtype=np.float32)
        x = x / (np.max(np.abs(x)) + 1e-6) * 0.86
        _save_wav(path, x)
        return

    # Clean fallback if real recording is absent (1.25s)
    dur = 1.25
    n = int(SR * dur)
    sig = np.zeros(n, dtype=np.float64)
    rng = np.random.default_rng(2026)
    taps = [0.02, 0.09, 0.17, 0.24, 0.33, 0.41, 0.50, 0.57, 0.66, 0.74, 0.82, 0.91, 0.99, 1.07, 1.15, 1.21]
    for off in taps:
        i0 = int(off * SR)
        m = min(int(0.032 * SR), n - i0)
        if m <= 0:
            continue
        tk = np.linspace(0, m / SR, m, endpoint=False)
        tap = _bandpass(rng.normal(0, 1, m), 1600, 5400) * np.exp(-tk * 220) * 0.7
        thock = np.sin(2 * np.pi * (380 + rng.uniform(-35, 35)) * tk) * np.exp(-tk * 160) * 0.4
        sig[i0 : i0 + m] += tap + thock
    sig = sig / (np.max(np.abs(sig)) + 1e-6) * 0.82
    _save_wav(path, sig)


def make_accent_hit(path: Path):
    """Warm modern documentary accent swell (muted velvet pluck + soft air breath, zero cheesy bell, 0.34s)."""
    dur = 0.34
    t = np.linspace(0, dur, int(SR * dur), endpoint=False)
    rng = np.random.default_rng(512)
    attack = 1 - np.exp(-t * 240)
    # Warm low-mid velvet harmonic body (D4 + A4, mellow decay)
    body = (
        0.65 * np.sin(2 * np.pi * 293.66 * t) * np.exp(-t * 11.5)
        + 0.38 * np.sin(2 * np.pi * 440.00 * t) * np.exp(-t * 15.0)
        + 0.22 * np.sin(2 * np.pi * 146.83 * t) * np.exp(-t * 9.5)
    ) * attack
    # Subtle soft breathy transient (gives crisp studio focus without harshness)
    air_env = np.sin(np.pi * np.clip(t / 0.16, 0, 1) ** 0.7) ** 1.6
    air = _bandpass(rng.normal(0, 1, len(t)), 700, 2200) * np.where(t < 0.16, air_env, 0.0) * 0.26
    sig = _lowpass(body + air, 3400, order=2)
    sig = sig / (np.max(np.abs(sig)) + 1e-6) * 0.84
    _save_wav(path, sig)


def make_btn_glow(path: Path):
    """Crisp Apple-like tactile button light-up chime (clean double harmonic pop, 0.20s)."""
    dur = 0.20
    t = np.linspace(0, dur, int(SR * dur), endpoint=False)
    attack = 1 - np.exp(-t * 420)
    # Crisp rising tactile pop + warm glassy 5th tail
    f_pop = 380 + 360 * (1 - np.exp(-t * 48))
    p_pop = 2 * np.pi * np.cumsum(f_pop) / SR
    pop_body = np.sin(p_pop) * np.exp(-t * 36) * 0.75
    shimmer = (
        0.45 * np.sin(2 * np.pi * 659.25 * t) * np.exp(-t * 18)
        + 0.28 * np.sin(2 * np.pi * 987.77 * t) * np.exp(-t * 24)
    ) * attack
    sig = (pop_body + shimmer) * attack
    sig = sig / (np.max(np.abs(sig)) + 1e-6) * 0.82
    _save_wav(path, sig)


def ensure_sfx_library(sfx_dir: Path):
    sfx_dir.mkdir(parents=True, exist_ok=True)
    builders = {
        "whoosh.wav": make_whoosh,
        "pop.wav": make_pop,
        "click.wav": make_click,
        "ding.wav": make_ding,
        "thud.wav": make_thud,
        "slash_myth.wav": make_slash_myth,
        "typing_macbook.wav": make_typing_macbook,
        "accent_hit.wav": make_accent_hit,
        "btn_glow.wav": make_btn_glow,
        "ambient_bed.wav": make_ambient_bed,
    }
    for fname, fn in builders.items():
        fpath = sfx_dir / fname
        if not fpath.exists():
            print(f"[SFX] Gerando {fname}...")
            fn(fpath)
    return sfx_dir


if __name__ == "__main__":
    out = Path(__file__).parent / "assets" / "sfx"
    ensure_sfx_library(out)
    print(f"[SFX] Biblioteca pronta em {out}")
