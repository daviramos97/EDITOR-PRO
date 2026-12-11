"""
Editor PRO - Modulo 2: Corte de Video, Enquadramento Dinamico (Full / Split / Overlay),
Zooms estilo Reels (mistura real de recorte seco 1.00x <-> 1.20x + aproximacao suave)
e Color Grading Editorial via FFmpeg.
"""
import json
import subprocess
from pathlib import Path


def probe_video(video_path: Path) -> dict:
    cmd = [
        "ffprobe", "-v", "error",
        "-select_streams", "v:0",
        "-show_entries", "stream=width,height,r_frame_rate:stream_side_data=rotation",
        "-of", "json",
        str(video_path),
    ]
    out = subprocess.check_output(cmd, text=True)
    info = json.loads(out)
    stream = info["streams"][0]
    w, h = int(stream["width"]), int(stream["height"])
    rot = 0
    for sd in stream.get("side_data_list", []):
        if "rotation" in sd:
            rot = abs(int(sd["rotation"]))
    if rot in (90, 270):
        w, h = h, w
    return {"width": w, "height": h, "rotation": rot}


def build_cut_raw_video(video_path: Path, cut_data: dict, work_dir: Path, style: dict) -> Path:
    """
    Corta pausas e erros do video bruto e produz intermediario rapido (-preset ultrafast)
    1080x1920 com grade editorial sutil e audio limpo sem cliques.
    """
    work_dir.mkdir(parents=True, exist_ok=True)
    cut_video_path = work_dir / "cut_clean.mp4"
    cut_audio_path = work_dir / "voice_cut_raw.wav"

    segs = cut_data["keep_segments"]
    fps = style["canvas"]["fps"]
    W = style["canvas"]["width"]
    H = style["canvas"]["height"]
    speed = max(0.5, min(2.0, float(style["canvas"].get("speed", 1.0))))
    grade = style.get("visual_grade", {})
    contrast = grade.get("contrast", 1.07)
    brightness = grade.get("brightness", 0.02)
    saturation = grade.get("saturation", 1.06)

    v_filters = []
    v_labels = []
    a_filters = []
    a_labels = []

    for i, seg in enumerate(segs):
        s0 = seg["raw_start"]
        s1 = seg["raw_end"]
        if abs(speed - 1.0) > 0.005:
            v_filters.append(f"[0:v]trim=start={s0:.3f}:end={s1:.3f},setpts=(PTS-STARTPTS)/{speed:.4f}[v{i}]")
        else:
            v_filters.append(f"[0:v]trim=start={s0:.3f}:end={s1:.3f},setpts=PTS-STARTPTS[v{i}]")
        v_labels.append(f"[v{i}]")

        dur = max(0.03, (s1 - s0) / speed)
        fade_d = min(0.006, dur / 4.0)
        fade_out_st = max(0.0, dur - fade_d)
        tempo_filter = f"atempo={speed:.4f}," if abs(speed - 1.0) > 0.005 else ""
        a_filters.append(
            f"[0:a]atrim=start={s0:.3f}:end={s1:.3f},asetpts=PTS-STARTPTS,"
            f"{tempo_filter}"
            f"afade=t=in:st=0:d={fade_d:.4f},afade=t=out:st={fade_out_st:.4f}:d={fade_d:.4f}[a{i}]"
        )
        a_labels.append(f"[a{i}]")

    n = len(segs)
    grade_chain = (
        f"scale={W}:{H}:force_original_aspect_ratio=increase,"
        f"crop={W}:{H},fps={fps},"
        f"eq=contrast={contrast}:brightness={brightness}:saturation={saturation},"
        f"unsharp=5:5:0.40:5:5:0.0"
    )
    v_graph = ";\n".join(v_filters) + f";\n{''.join(v_labels)}concat=n={n}:v=1:a=0,{grade_chain}[vout]"
    a_graph = ";\n".join(a_filters) + f";\n{''.join(a_labels)}concat=n={n}:v=0:a=1[aout]"

    v_script = work_dir / "cut_video.ffscript"
    a_script = work_dir / "cut_audio.ffscript"
    v_script.write_text(v_graph, encoding="utf-8")
    a_script.write_text(a_graph, encoding="utf-8")

    print(f"[VideoCutter] Cortando {n} trechos de video ({cut_data['cut_duration']:.2f}s)...")
    subprocess.run([
        "ffmpeg", "-y", "-i", str(video_path),
        "-/filter_complex", str(v_script),
        "-map", "[vout]",
        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "15", "-pix_fmt", "yuv420p",
        "-an", str(cut_video_path),
    ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    print("[VideoCutter] Cortando e suavizando audio da voz...")
    subprocess.run([
        "ffmpeg", "-y", "-i", str(video_path),
        "-/filter_complex", str(a_script),
        "-map", "[aout]",
        "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le",
        str(cut_audio_path),
    ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    return cut_video_path


def _load_speech_cut_points(work_dir: Path) -> list[float]:
    """Carrega os timestamps de corte natural da fala para alinhar os recortes de zoom."""
    for fname in ("transcript_cut_locked.json", "transcript_cut.json"):
        p = work_dir / fname
        if p.is_file():
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                return [float(s["cut_start"]) for s in data.get("keep_segments", []) if s.get("cut_start", 0) > 0.2]
            except Exception:
                pass
    return []


def _expand_full_scene_with_reels_zooms(
    sc: dict,
    t0: float,
    t1: float,
    speech_cuts: list[float],
    rz_cfg: dict,
    global_shot_idx: int,
) -> tuple[list[dict], int]:
    """
    Subdivide cenas 'full' longas em sub-blocos dinamicos (~2.2s, alinhados a quebras de fala),
    alternando com contraste real entre:
      - aproximacao gradual (push_in 1.00 -> 1.09)
      - recorte seco fechado (cut 1.20x)
      - recorte seco aberto (cut 1.00x)
      - afastamento suave (pull_out 1.12 -> 1.00)
    """
    punch = float(rz_cfg.get("punch_zoom", 1.20))
    push_from = float(rz_cfg.get("push_from", 1.00))
    push_to = float(rz_cfg.get("push_to", 1.09))
    interval = max(1.4, float(rz_cfg.get("subcut_interval_sec", 2.2)))

    seg_dur = t1 - t0
    base_mode = sc.get("zoom_mode", "cut")
    base_zoom = float(sc.get("zoom", 1.0))

    # Short scene (< interval + 0.6s): keep as 1 crisp shot, boosting punch-in cuts so contrast is real
    if seg_dur < interval + 0.6:
        shot = {"start": t0, "end": t1, "mode": "full"}
        if base_mode in ("push_in", "pull_out"):
            shot["zoom_mode"] = base_mode
            shot["zoom_from"] = float(sc.get("zoom_from", push_from if base_mode == "push_in" else push_to))
            shot["zoom_to"] = float(sc.get("zoom_to", push_to if base_mode == "push_in" else push_from))
        else:
            shot["zoom_mode"] = "cut"
            # Boost subtle storyboard punch-ins (1.08..1.16 -> >= 1.20x) so jump-cut is unmistakable
            shot["zoom"] = max(punch, base_zoom) if base_zoom >= 1.07 else 1.00
        return [shot], global_shot_idx + 1

    # Compute split points every ~interval seconds, snapped to nearest speech cut within +-0.55s
    splits = [t0]
    cur = t0 + interval
    while cur < t1 - 1.1:
        best = cur
        best_dist = 0.56
        for cp in speech_cuts:
            if (splits[-1] + 1.1) <= cp <= (t1 - 0.9):
                dist = abs(cp - cur)
                if dist < best_dist:
                    best_dist = dist
                    best = cp
        splits.append(round(best, 3))
        cur = best + interval
    splits.append(t1)

    # Reels zoom rhythm cycle: guarantees real visual contrast between consecutive sub-blocks
    cycle = [
        {"zoom_mode": "push_in", "zoom_from": push_from, "zoom_to": push_to},
        {"zoom_mode": "cut", "zoom": punch},
        {"zoom_mode": "cut", "zoom": 1.00},
        {"zoom_mode": "pull_out", "zoom_from": round(min(punch, 1.12), 2), "zoom_to": 1.00},
    ]

    # If the storyboard explicitly opened this scene with a strong cut punch-in (e.g. MITO stamp),
    # honor it on sub-block 0 and alternate out on sub-block 1!
    start_offset = 1 if (base_mode == "cut" and base_zoom >= 1.07) else (global_shot_idx % len(cycle))

    shots = []
    for k in range(len(splits) - 1):
        s0, s1 = splits[k], splits[k + 1]
        if s1 - s0 < 0.05:
            continue
        pattern = dict(cycle[(start_offset + k) % len(cycle)])
        pattern["start"] = s0
        pattern["end"] = s1
        pattern["mode"] = "full"
        shots.append(pattern)

    return shots, global_shot_idx + len(shots)


def build_framed_base_video(cut_video_path: Path, storyboard: dict, work_dir: Path, style: dict) -> Path:
    """
    Aplica enquadramento dinamico estilo Reels:
    - full: mistura automatica de recorte seco perceptivel (1.00x <-> 1.20x)
            e aproximacao/afastamento gradual (push_in / pull_out), alinhado aos cortes de fala.
    - split: minimo zoom possivel (1.00x largura nativa, sem distorcer bordas),
             janela arredondada alta (x=36..1044, y=740..1865, 1008x1125px).
    - overlay: rosto desfocado e escurecido para CTA final.
    """
    framed_path = work_dir / "base_framed.mp4"
    fps = style["canvas"]["fps"]
    W = style["canvas"]["width"]
    H = style["canvas"]["height"]
    bg_hex = style["colors"]["bg_dark"].lstrip("#")
    rz_cfg = style.get("reels_zoom", {})
    rz_enabled = bool(rz_cfg.get("enabled", True))
    face_anchor_y = float(rz_cfg.get("face_anchor_y", 0.24))

    scenes = storyboard["scenes"]
    total_dur = float(storyboard["duration"])
    speech_cuts = _load_speech_cut_points(work_dir) if rz_enabled else []

    # Expand scenes into concrete framing shots (with dynamic Reels sub-cuts on 'full' scenes)
    shots = []
    shot_idx = 0
    for i, sc in enumerate(scenes):
        t0 = float(sc["start"])
        t1 = float(sc["end"])
        if i == len(scenes) - 1:
            t1 = max(t1, total_dur)
        mode = sc.get("mode", "full")

        if mode == "full" and rz_enabled:
            sub_shots, shot_idx = _expand_full_scene_with_reels_zooms(
                sc, t0, t1, speech_cuts, rz_cfg, shot_idx
            )
            shots.extend(sub_shots)
        else:
            s_copy = dict(sc)
            s_copy["start"] = t0
            s_copy["end"] = t1
            shots.append(s_copy)

    filters = []
    labels = []
    for i, sc in enumerate(shots):
        t0 = float(sc["start"])
        t1 = float(sc["end"])
        seg_dur = max(0.05, t1 - t0)
        mode = sc.get("mode", "full")

        if mode == "split":
            crop_w = 1080
            crop_h = 1205
            crop_y = int(sc.get("split_crop_y", 190))
            crop_y = max(0, min(H - crop_h, crop_y))
            filters.append(
                f"color=c=0x{bg_hex}:s={W}x{H}:r={fps}:d={seg_dur:.3f}[bg{i}];"
                f"[0:v]trim=start={t0:.3f}:end={t1:.3f},setpts=PTS-STARTPTS,"
                f"crop={crop_w}:{crop_h}:0:{crop_y},"
                f"scale=1008:1125:flags=lanczos[fg{i}];"
                f"[bg{i}][fg{i}]overlay=x=36:y=740:shortest=1[s{i}]"
            )
        elif mode == "overlay":
            filters.append(
                f"[0:v]trim=start={t0:.3f}:end={t1:.3f},setpts=PTS-STARTPTS,"
                f"gblur=sigma=20,eq=brightness=-0.18:saturation=0.70[s{i}]"
            )
        else:
            zoom_mode = sc.get("zoom_mode", "cut")
            if zoom_mode in ("push_in", "pull_out"):
                z0 = float(sc.get("zoom_from", 1.00 if zoom_mode == "push_in" else 1.12))
                z1 = float(sc.get("zoom_to", 1.09 if zoom_mode == "push_in" else 1.00))
                dz = z1 - z0
                filters.append(
                    f"[0:v]trim=start={t0:.3f}:end={t1:.3f},setpts=PTS-STARTPTS,"
                    f"scale=w='trunc({W}*({z0:.4f}+({dz:.4f})*min(1,t/{seg_dur:.3f}))/2)*2':"
                    f"h='trunc({H}*({z0:.4f}+({dz:.4f})*min(1,t/{seg_dur:.3f}))/2)*2':eval=frame,"
                    f"crop={W}:{H}:'(iw-{W})/2':'(ih-{H})*{face_anchor_y:.2f}'[s{i}]"
                )
            else:
                zoom = float(sc.get("zoom", 1.0))
                if zoom > 1.005:
                    cw = int(round(W / zoom))
                    ch = int(round(H / zoom))
                    cx = (W - cw) // 2
                    cy = int((H - ch) * face_anchor_y)
                    filters.append(
                        f"[0:v]trim=start={t0:.3f}:end={t1:.3f},setpts=PTS-STARTPTS,"
                        f"crop={cw}:{ch}:{cx}:{cy},scale={W}:{H}:flags=lanczos[s{i}]"
                    )
                else:
                    filters.append(
                        f"[0:v]trim=start={t0:.3f}:end={t1:.3f},setpts=PTS-STARTPTS[s{i}]"
                    )
        labels.append(f"[s{i}]")

    graph = ";\n".join(filters) + f";\n{''.join(labels)}concat=n={len(shots)}:v=1:a=0,fps={fps}[vout]"
    f_script = work_dir / "frame_scenes.ffscript"
    f_script.write_text(graph, encoding="utf-8")

    print(f"[VideoCutter] Aplicando enquadramento + zooms Reels dinamicos ({len(scenes)} cenas -> {len(shots)} planos)...")
    subprocess.run([
        "ffmpeg", "-y", "-i", str(cut_video_path),
        "-/filter_complex", str(f_script),
        "-map", "[vout]",
        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "15", "-pix_fmt", "yuv420p",
        "-an", str(framed_path),
    ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    # Sobrepoe videos B-Roll reais em HD (display_mode == 'broll_video') com crossfade suave via FFmpeg!
    broll_vids = [
        p for p in (storyboard.get("visual_popups") or [])
        if p.get("display_mode") == "broll_video" and p.get("video_path") and Path(p["video_path"]).is_file()
    ]
    if broll_vids:
        broll_out = work_dir / "base_framed_broll.mp4"
        cmd = ["ffmpeg", "-y", "-i", str(framed_path)]
        bf_lines = []
        prev = "[0:v]"
        for k, bv in enumerate(broll_vids):
            cmd.extend(["-stream_loop", "-1", "-i", str(bv["video_path"])])
            st = float(bv["start"])
            en = float(bv["end"])
            dur = max(0.5, en - st)
            fd = min(0.22, dur / 4.0)
            in_idx = k + 1
            bf_lines.append(
                f"[{in_idx}:v]trim=duration={dur:.3f},setpts=PTS-STARTPTS,"
                f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},fps={fps},"
                f"format=yuva420p,"
                f"fade=t=in:st=0:d={fd:.3f}:alpha=1,"
                f"fade=t=out:st={max(0.0, dur - fd):.3f}:d={fd:.3f}:alpha=1,"
                f"setpts=PTS+{st:.3f}/TB[bv{k}]"
            )
            nxt = f"[bm{k}]"
            bf_lines.append(f"{prev}[bv{k}]overlay=0:0:enable='between(t,{st:.3f},{en:.3f})':eof_action=pass{nxt}")
            prev = nxt
        bf_script = work_dir / "broll_videos.ffscript"
        bf_script.write_text(";\n".join(bf_lines), encoding="utf-8")
        cmd.extend([
            "-/filter_complex", str(bf_script),
            "-map", prev,
            "-c:v", "libx264", "-preset", "ultrafast", "-crf", "15", "-pix_fmt", "yuv420p",
            "-an", str(broll_out),
        ])
        print(f"[VideoCutter] Compondo {len(broll_vids)} video(s) B-Roll HD com crossfade...", flush=True)
        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        framed_path = broll_out

    return framed_path
