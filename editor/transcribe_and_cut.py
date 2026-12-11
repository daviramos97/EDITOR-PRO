"""
Editor PRO - Modulo 1: Transcricao + Corte Inteligente Hibrido
(Waveform RMS Silence Detection + Whisper Retake/Mistake Removal).
Corta TODA pausa real > 0.22s na forma de onda e remove regravacoes ("corta", "errei", reinicios).
"""
import json
import re
import subprocess
import sys
import unicodedata
from pathlib import Path
import numpy as np
from scipy.io import wavfile
from faster_whisper import WhisperModel


def normalize_word(w: str) -> str:
    w = w.strip().lower()
    w = unicodedata.normalize("NFD", w)
    w = "".join(c for c in w if unicodedata.category(c) != "Mn")
    w = re.sub(r"[^a-z0-9]", "", w)
    return w


def extract_audio_for_whisper(video_path: Path, wav_path: Path):
    cmd = [
        "ffmpeg", "-y", "-i", str(video_path),
        "-vn", "-ac", "1", "-ar", "16000",
        "-af", "highpass=f=70,afftdn=nf=-25,acompressor=threshold=-24dB:ratio=3:attack=5:release=80:makeup=6,loudnorm=I=-16:TP=-1.5:LRA=9",
        str(wav_path),
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def detect_speech_intervals_rms(wav_path: Path, min_silence_sec: float = 0.22, pad_before: float = 0.06, pad_after: float = 0.08):
    """
    Analisa a energia RMS real do audio em janelas de 10ms para detectar
    exatamente onde ha fala vs silencio (mesmo pausas escondidas dentro de timestamps do Whisper).
    """
    sr, pcm = wavfile.read(str(wav_path))
    x = pcm.astype(np.float32) / 32768.0
    if x.ndim > 1:
        x = x.mean(axis=1)
    total_dur = len(x) / sr

    hop = int(sr * 0.01)  # 10ms
    win = int(sr * 0.025)  # 25ms
    n_frames = max(1, (len(x) - win) // hop + 1)
    rms = np.zeros(n_frames, dtype=np.float32)
    for i in range(n_frames):
        seg = x[i * hop : i * hop + win]
        rms[i] = np.sqrt(np.mean(seg * seg) + 1e-12)

    # Adaptive threshold: noise floor + fraction of active speech level
    p15 = float(np.percentile(rms, 15))
    p85 = float(np.percentile(rms, 85))
    thresh = max(p15 * 2.4, p85 * 0.14, 0.012)

    is_speech = rms > thresh

    # Morphological bridge: close tiny gaps < min_silence_sec
    min_sil_frames = int(round(min_silence_sec / 0.01))
    i = 0
    while i < n_frames:
        if not is_speech[i]:
            j = i
            while j < n_frames and not is_speech[j]:
                j += 1
            if (j - i) < min_sil_frames and i > 0 and j < n_frames:
                is_speech[i:j] = True
            i = j
        else:
            i += 1

    # Remove tiny noise blips < 70ms
    min_speech_frames = 7
    i = 0
    while i < n_frames:
        if is_speech[i]:
            j = i
            while j < n_frames and is_speech[j]:
                j += 1
            if (j - i) < min_speech_frames:
                is_speech[i:j] = False
            i = j
        else:
            i += 1

    # Extract padded intervals
    intervals = []
    i = 0
    while i < n_frames:
        if is_speech[i]:
            j = i
            while j < n_frames and is_speech[j]:
                j += 1
            s0 = max(0.0, i * 0.01 - pad_before)
            s1 = min(total_dur, j * 0.01 + pad_after)
            if intervals and s0 <= intervals[-1][1] + 0.02:
                intervals[-1] = (intervals[-1][0], max(intervals[-1][1], s1))
            else:
                intervals.append((round(s0, 3), round(s1, 3)))
            i = j
        else:
            i += 1

    return intervals, total_dur


def _build_whisper_prompt(context_hint: str = "") -> str:
    base = (
        "Fala galera, eu sou o Davi da La vie en Parfum. "
        "Perfumaria, fragrância, Eau de Parfum, Eau de Toilette, Extrait de Parfum, Parfum, "
        "fixação, projeção, sillage, drydown, pirâmide olfativa, notas de saída, coração e fundo, "
        "Ambroxan, bergamota, cedro, vetiver, couro, patchouli, oud, sândalo, baunilha, fava tonka, "
        "âmbar, almíscar, musk, olíbano, incenso, néroli, íris, jasmim, rosa damascena, lavanda, "
        "pimenta rosa, cardamomo, limão siciliano, abacaxi, composição molecular."
    )
    hint = (context_hint or "").strip()
    if hint:
        return f"Contexto do vídeo: {hint}. {base}"
    return base


def transcribe_video(video_path: Path, work_dir: Path, model_size: str = "medium", context_hint: str = ""):
    work_dir.mkdir(parents=True, exist_ok=True)
    wav_path = work_dir / "whisper_audio.wav"
    raw_json_path = work_dir / "transcript_raw.json"

    if not wav_path.exists():
        print(f"[Whisper] Extraindo e normalizando audio de {video_path.name}...")
        extract_audio_for_whisper(video_path, wav_path)

    if raw_json_path.exists():
        print(f"[Whisper] Usando transcricao em cache: {raw_json_path}")
        return json.loads(raw_json_path.read_text(encoding="utf-8")), wav_path

    print(f"[Whisper] Carregando modelo '{model_size}' (int8 CPU)...")
    model = WhisperModel(model_size, device="cpu", compute_type="int8", cpu_threads=8)

    print("[Whisper] Transcrevendo com timestamps palavra por palavra...")
    sr, pcm = wavfile.read(str(wav_path))
    audio_np = pcm.astype(np.float32) / 32768.0
    if audio_np.ndim > 1:
        audio_np = audio_np.mean(axis=1)

    segments, info = model.transcribe(
        audio_np,
        language="pt",
        word_timestamps=True,
        vad_filter=False,
        beam_size=5,
        condition_on_previous_text=True,
        initial_prompt=_build_whisper_prompt(context_hint),
    )

    words = []
    segs_out = []
    for seg in segments:
        segs_out.append({
            "start": round(seg.start, 3),
            "end": round(seg.end, 3),
            "text": seg.text.strip(),
        })
        if seg.words:
            for w in seg.words:
                txt = w.word.strip()
                if not txt:
                    continue
                if txt.startswith("-") and words:
                    words[-1]["word"] = words[-1]["word"] + txt
                    words[-1]["norm"] = normalize_word(words[-1]["word"])
                    words[-1]["end"] = round(w.end, 3)
                    continue
                words.append({
                    "word": txt,
                    "norm": normalize_word(txt),
                    "start": round(w.start, 3),
                    "end": round(w.end, 3),
                    "prob": round(w.probability, 3),
                })

    data = {
        "video": str(video_path),
        "duration": round(info.duration, 3),
        "language": info.language,
        "segments": segs_out,
        "words": words,
    }
    raw_json_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[Whisper] Concluido: {len(words)} palavras transcritas ({info.duration:.1f}s).")
    return data, wav_path


def _subtract_drop_ranges(intervals: list[tuple[float, float]], drops: list[tuple[float, float]]) -> list[tuple[float, float]]:
    cur = list(intervals)
    for ds, de in drops:
        nxt = []
        for s0, s1 in cur:
            if de <= s0 or ds >= s1:
                nxt.append((s0, s1))
            else:
                if s0 < ds - 0.04:
                    nxt.append((round(s0, 3), round(ds, 3)))
                if s1 > de + 0.04:
                    nxt.append((round(de, 3), round(s1, 3)))
        cur = nxt
    return [(s0, s1) for s0, s1 in cur if (s1 - s0) >= 0.08]


def compute_smart_cuts(raw_data: dict, wav_path: Path, style: dict, manual_drops: list | None = None):
    words = [dict(w) for w in raw_data["words"]]
    n = len(words)
    keep_word = [True] * n
    drop_ranges = list(manual_drops or [])

    cut_cfg = style.get("cutting", {})
    cut_cues = set(
        normalize_word(c)
        for c in cut_cfg.get("cut_cue_words", ["corta", "cortam", "cortar", "errei", "de novo", "refaz", "recomeça"])
    ) | {"corta", "cortam", "cortar", "errei"}
    min_silence = max(0.20, float(cut_cfg.get("min_silence_sec", 0.22)))
    pad_before = float(cut_cfg.get("pad_before_sec", 0.05))
    pad_after = float(cut_cfg.get("pad_after_sec", 0.07))

    # 0. Opening pre-roll auto-drop: if <= 20 warm-up words in the first 40s are followed
    # by a >= 5.0s dead silence (e.g. off-camera chatter/mic check before starting the real take),
    # drop the entire pre-roll automatically!
    for i in range(min(n - 1, 20)):
        if words[i]["end"] <= 40.0 and (words[i + 1]["start"] - words[i]["end"]) >= 5.0:
            for k in range(0, i + 1):
                keep_word[k] = False
            drop_ranges.append((0.0, max(0.0, words[i + 1]["start"] - 0.12)))
            print(f"[Corte] Pre-roll inicial removido (pausa de {words[i+1]['start']-words[i]['end']:.1f}s): 0.00s -> {words[i+1]['start']:.2f}s")
            break

    # 1. Detect spoken cut commands ("corta", "cortam", "errei") -> drop abandoned take + cue
    for i, w in enumerate(words):
        if not keep_word[i]:
            continue
        if w["norm"] in cut_cues:
            keep_word[i] = False
            next_norms = [words[j]["norm"] for j in range(i + 1, min(n, i + 6)) if words[j]["norm"]]
            matched_back = None
            if len(next_norms) >= 2:
                for k in range(i - 1, max(-1, i - 35), -1):
                    if k + 1 < i and words[k]["norm"] == next_norms[0] and words[k + 1]["norm"] == next_norms[1]:
                        matched_back = k
                        break
            start_drop = words[matched_back]["start"] if matched_back is not None else words[max(0, i - 1)]["start"]
            end_drop = words[i + 1]["start"] - 0.04 if (i + 1 < n) else w["end"]
            if matched_back is not None:
                for k in range(matched_back, i + 1):
                    keep_word[k] = False
            else:
                k = i - 1
                while k >= 0 and not (k < i - 1 and words[k]["word"].endswith((".", "?", "!"))):
                    keep_word[k] = False
                    start_drop = words[k]["start"]
                    k -= 1
            drop_ranges.append((max(0.0, start_drop - 0.05), max(w["end"], end_drop)))
            print(f"[Corte] Regravacao ('{w['word']}') em {w['start']:.2f}s: removendo {start_drop:.2f}s -> {end_drop:.2f}s")

    # 2. Detect 3-word phrase restarts after pause (even without verbal "corta")
    i = 0
    while i < n - 3:
        if not keep_word[i]:
            i += 1
            continue
        tri = [words[i]["norm"], words[i + 1]["norm"], words[i + 2]["norm"]]
        if all(tri):
            found = None
            for j in range(i + 3, min(n - 2, i + 26)):
                if keep_word[j] and [words[j]["norm"], words[j + 1]["norm"], words[j + 2]["norm"]] == tri:
                    found = j
                    break
            if found is not None and (words[found]["start"] - words[found - 1]["end"]) >= 0.35:
                for k in range(i, found):
                    keep_word[k] = False
                drop_ranges.append((max(0.0, words[i]["start"] - 0.05), words[found]["start"] - 0.04))
                print(f"[Corte] Reinicio de frase ('{' '.join(tri)}'): removendo {words[i]['start']:.2f}s -> {words[found]['start']:.2f}s")
                i = found
                continue
        i += 1

    # 3. Waveform RMS silence detection across the ENTIRE audio
    speech_intervals, raw_duration = detect_speech_intervals_rms(
        wav_path, min_silence_sec=min_silence, pad_before=pad_before, pad_after=pad_after
    )

    # 3B. Swallowed-retake guard: if Whisper stretched a single kept word >= 2.5s
    # across a >= 1.2s RMS silence (classic sign of an undetected false start + "corta" swallowed
    # inside one token!), drop all speech islands before the last >= 1.2s silence inside that window.
    for idx_w in range(n):
        if not keep_word[idx_w]:
            continue
        ws_w, we_w = words[idx_w]["start"], words[idx_w]["end"]
        if (we_w - ws_w) >= 2.5:
            # Include up to 2 short preceding words (start of the false-start sentence)
            win_start = ws_w
            back_k = idx_w - 1
            while back_k >= max(0, idx_w - 3) and keep_word[back_k] and (ws_w - words[back_k]["start"]) <= 2.2:
                if words[back_k]["word"].endswith((".", "?", "!")):
                    break
                win_start = words[back_k]["start"]
                back_k -= 1
            sub_ints = [iv for iv in speech_intervals if iv[1] > win_start - 0.1 and iv[0] < we_w]
            # Find the last long silence (>= 1.2s) between consecutive speech islands in this window
            split_at = None
            for m in range(len(sub_ints) - 1):
                if (sub_ints[m + 1][0] - sub_ints[m][1]) >= 1.2:
                    split_at = sub_ints[m + 1][0]
            if split_at is not None:
                drop_ranges.append((max(0.0, win_start - 0.15), split_at - 0.04))
                # Re-anchor the stretched word (and its sentence start) onto the clean retake island
                words[idx_w]["start"] = round(split_at, 3)
                for k_fix in range(back_k + 1, idx_w):
                    if keep_word[k_fix] and words[k_fix]["start"] < split_at:
                        words[k_fix]["start"] = round(split_at, 3)
                        words[k_fix]["end"] = round(split_at + 0.15, 3)
                print(f"[Corte] Regravacao engolida pelo Whisper ('{words[idx_w]['word']}'): removendo {win_start:.2f}s -> {split_at:.2f}s")

    # Also drop any speech intervals that fall entirely inside large silence-hesitation gaps
    # (e.g. a lone "é..." between two 1.5s pauses where Whisper produced no word at all)
    kept_words_list = [words[k] for k in range(n) if keep_word[k]]
    first_w_t = kept_words_list[0]["start"] if kept_words_list else 0.0
    last_w_t = kept_words_list[-1]["end"] if kept_words_list else raw_duration

    # Remove dropped retake ranges
    clean_intervals = _subtract_drop_ranges(speech_intervals, drop_ranges)

    # Filter out intervals completely outside spoken content or tiny orphaned hesitation blips
    # that have ZERO whisper words overlapping them (like a solo "é..." sigh between cedro and vetiver!)
    # Tail Speech Protection: preserve farewell speech ("valeu!", "seguir o perfil") up to 2.2s after last_w_t!
    final_intervals = []
    for s0, s1 in clean_intervals:
        if s1 < first_w_t - 0.25 or s0 > last_w_t + 2.20:
            continue
        is_tail_farewell = (s0 >= last_w_t - 0.15) and (s0 <= last_w_t + 2.20) and ((s1 - s0) >= 0.14)
        # Check if any kept Whisper word overlaps this interval (with generous margin for quiet words)
        overlaps_word = any(
            not (w["end"] < s0 - 0.10 or w["start"] > s1 + 0.10)
            for w in kept_words_list
        )
        # Keep interval if it overlaps a word, is part of the farewell tail, OR sits tightly next to speech
        near_word = any(
            min(abs(w["end"] - s0), abs(s1 - w["start"])) <= 0.65
            for w in kept_words_list
        )
        if overlaps_word or is_tail_farewell or (near_word and (s1 - s0) >= 0.20):
            final_intervals.append((s0, s1))
        else:
            print(f"[Corte] Bloco isolado/hesitacao sem fala util removido: {s0:.2f}s -> {s1:.2f}s")

    # Generous final breath (+0.75s raw ~= 0.58s at 1.3x) so "seguir o perfil" & "valeu!" NEVER clip!
    if final_intervals:
        s0_last, s1_last = final_intervals[-1]
        final_intervals[-1] = (s0_last, round(min(raw_duration, s1_last + 0.75), 3))

    # 4. Build keep_segments and remap EVERY kept word accurately onto the cut timeline (accounting for playback speed)
    speed = max(0.5, min(2.0, float(style.get("canvas", {}).get("speed", 1.0))))
    keep_segments = []
    cursor = 0.0
    for idx, (s0, s1) in enumerate(final_intervals):
        raw_dur = s1 - s0
        out_dur = round(raw_dur / speed, 3)
        keep_segments.append({
            "index": idx,
            "raw_start": s0,
            "raw_end": s1,
            "cut_start": round(cursor, 3),
            "cut_end": round(cursor + out_dur, 3),
            "duration": out_dur,
        })
        cursor = round(cursor + out_dur, 3)

    def raw_to_cut_time(raw_t: float) -> float:
        for seg in keep_segments:
            if seg["raw_start"] <= raw_t <= seg["raw_end"]:
                return round(seg["cut_start"] + (raw_t - seg["raw_start"]) / speed, 3)
            if raw_t < seg["raw_start"]:
                return seg["cut_start"]
        return cursor

    # Refine stretched Whisper word timestamps by intersecting them with actual active speech segments
    timeline_words = []
    for w in kept_words_list:
        # Find the segment where the END of the word (most reliable in Whisper!) lives
        ws_raw = w["start"]
        we_raw = w["end"]
        # If Whisper stretched a word > 0.75s across a silence, snap its start closer to its spoken tail
        if (we_raw - ws_raw) > 0.75:
            # Find the last keep_segment overlapping [ws_raw, we_raw]
            overlapping = [seg for seg in keep_segments if seg["raw_end"] > ws_raw and seg["raw_start"] < we_raw]
            if overlapping:
                last_seg = overlapping[-1]
                ws_raw = max(ws_raw, last_seg["raw_start"])
                we_raw = min(we_raw, last_seg["raw_end"])
        cs = raw_to_cut_time(ws_raw)
        ce = raw_to_cut_time(we_raw)
        if ce <= cs + 0.04:
            ce = min(cursor, round(cs + max(0.14, min(0.35, (w["end"] - w["start"]) * 0.5)), 3))
        timeline_words.append({
            "word": w["word"],
            "norm": w["norm"],
            "start": cs,
            "end": ce,
            "raw_start": w["start"],
            "raw_end": w["end"],
        })

    # Ensure strictly monotonic non-overlapping word start times
    for idx in range(1, len(timeline_words)):
        if timeline_words[idx]["start"] < timeline_words[idx - 1]["start"]:
            timeline_words[idx]["start"] = timeline_words[idx - 1]["start"]
        if timeline_words[idx]["end"] <= timeline_words[idx]["start"]:
            timeline_words[idx]["end"] = min(cursor, round(timeline_words[idx]["start"] + 0.14, 3))

    return {
        "video": raw_data["video"],
        "raw_duration": round(raw_duration, 3),
        "cut_duration": cursor,
        "time_saved": round(raw_duration - cursor, 3),
        "keep_segments": keep_segments,
        "words": timeline_words,
        "full_text": " ".join(w["word"] for w in timeline_words),
    }


def run(video_path_str: str, style_path_str: str, work_dir_str: str, model_size: str = "medium", context_hint: str = ""):
    video_path = Path(video_path_str)
    style = json.loads(Path(style_path_str).read_text(encoding="utf-8"))
    work_dir = Path(work_dir_str)
    locked_path = work_dir / "transcript_cut_locked.json"
    if locked_path.exists():
        print(f"[Corte] Usando cortes refinados: {locked_path}")
        return json.loads(locked_path.read_text(encoding="utf-8"))
    raw_data, wav_path = transcribe_video(video_path, work_dir, model_size=model_size, context_hint=context_hint)
    cut_data = compute_smart_cuts(raw_data, wav_path, style)
    cut_json_path = work_dir / "transcript_cut.json"
    cut_json_path.write_text(json.dumps(cut_data, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n[Resumo] Bruto: {cut_data['raw_duration']:.2f}s -> Cortado: {cut_data['cut_duration']:.2f}s (economizou {cut_data['time_saved']:.2f}s, {len(cut_data['keep_segments'])} cortes)")
    print(f"[Texto final] {cut_data['full_text']}\n")
    return cut_data


if __name__ == "__main__":
    if len(sys.argv) < 4:
        print("Uso: python transcribe_and_cut.py <video> <estilo.json> <work_dir> [model_size]")
        sys.exit(1)
    model_sz = sys.argv[4] if len(sys.argv) > 4 else "medium"
    run(sys.argv[1], sys.argv[2], sys.argv[3], model_sz)
