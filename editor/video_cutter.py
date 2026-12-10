"""
Editor PRO - Modulo 2: Corte de Video, Enquadramento Dinamico (Full / Split / Overlay),
Zooms estilo Reels (recorte in/out + aproximacao suave) e Color Grading Editorial via FFmpeg.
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


def build_framed_base_video(cut_video_path: Path, storyboard: dict, work_dir: Path, style: dict) -> Path:
    """
    Aplica enquadramento dinamico estilo Reels:
    - full: rosto inteiro com mistura de recorte (zoom_mode='cut': 1.00x / 1.12x / 1.16x)
            e aproximacao/afastamento suave (zoom_mode='push_in' / 'pull_out').
    - split: minimo zoom possivel (1.00x largura nativa, sem distorcer bordas),
             janela arredondada mais alta (x=36..1044, y=740..1865, 1008x1125px).
    - overlay: rosto desfocado e escurecido para CTA final.
    """
    framed_path = work_dir / "base_framed.mp4"
    fps = style["canvas"]["fps"]
    W = style["canvas"]["width"]
    H = style["canvas"]["height"]
    bg_hex = style["colors"]["bg_dark"].lstrip("#")

    scenes = storyboard["scenes"]
    total_dur = float(storyboard["duration"])

    filters = []
    labels = []
    for i, sc in enumerate(scenes):
        t0 = float(sc["start"])
        t1 = float(sc["end"])
        if i == len(scenes) - 1:
            t1 = max(t1, total_dur)
        seg_dur = max(0.05, t1 - t0)
        mode = sc.get("mode", "full")

        if mode == "split":
            # Minimum zoom (1.00x full width 1080px, taller 1080x1205 crop -> 1008x1125 window)
            # Zero horizontal zoom, preserves headroom, full face, beard, mic & shoulders cleanly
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
            # FULL mode: supports Reels jump-cut ("cut") AND smooth push-in / pull-out ("push_in"/"pull_out")
            zoom_mode = sc.get("zoom_mode", "cut")
            if zoom_mode in ("push_in", "pull_out"):
                z0 = float(sc.get("zoom_from", 1.00 if zoom_mode == "push_in" else 1.09))
                z1 = float(sc.get("zoom_to", 1.09 if zoom_mode == "push_in" else 1.00))
                dz = z1 - z0
                filters.append(
                    f"[0:v]trim=start={t0:.3f}:end={t1:.3f},setpts=PTS-STARTPTS,"
                    f"scale=w='trunc({W}*({z0:.4f}+({dz:.4f})*min(1,t/{seg_dur:.3f}))/2)*2':"
                    f"h='trunc({H}*({z0:.4f}+({dz:.4f})*min(1,t/{seg_dur:.3f}))/2)*2':eval=frame,"
                    f"crop={W}:{H}:'(iw-{W})/2':'(ih-{H})*0.36'[s{i}]"
                )
            else:
                zoom = float(sc.get("zoom", 1.0))
                if zoom > 1.005:
                    cw = int(round(W / zoom))
                    ch = int(round(H / zoom))
                    cx = (W - cw) // 2
                    cy = int((H - ch) * 0.36)
                    filters.append(
                        f"[0:v]trim=start={t0:.3f}:end={t1:.3f},setpts=PTS-STARTPTS,"
                        f"crop={cw}:{ch}:{cx}:{cy},scale={W}:{H}:flags=lanczos[s{i}]"
                    )
                else:
                    filters.append(
                        f"[0:v]trim=start={t0:.3f}:end={t1:.3f},setpts=PTS-STARTPTS[s{i}]"
                    )
        labels.append(f"[s{i}]")

    graph = ";\n".join(filters) + f";\n{''.join(labels)}concat=n={len(scenes)}:v=1:a=0,fps={fps}[vout]"
    f_script = work_dir / "frame_scenes.ffscript"
    f_script.write_text(graph, encoding="utf-8")

    print(f"[VideoCutter] Aplicando enquadramento + zooms Reels de {len(scenes)} cenas...")
    subprocess.run([
        "ffmpeg", "-y", "-i", str(cut_video_path),
        "-/filter_complex", str(f_script),
        "-map", "[vout]",
        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "15", "-pix_fmt", "yuv420p",
        "-an", str(framed_path),
    ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return framed_path
