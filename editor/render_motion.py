"""
Editor PRO - Modulo 4: Motor de Motion Graphics + Legendas (HTML5/CSS/SVG via Chrome Headless)
Com cache inteligente de frames (pula screenshots redundantes quando o quadro esta estatico -> 3-4x mais rapido!).
"""
import concurrent.futures
import json
import os
import subprocess
import time
from pathlib import Path
from playwright.sync_api import sync_playwright


def find_browser_executable() -> str | None:
    candidates = [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ]
    for p in candidates:
        if os.path.exists(p):
            return p
    return None


def _render_worker(args: tuple) -> tuple[str, int, int]:
    (
        worker_id,
        frame_start,
        frame_end,
        fps,
        width,
        height,
        template_url,
        storyboard_json_str,
        brand_json_str,
        base_video_str,
        out_chunk_str,
        browser_exe,
    ) = args

    t_start = frame_start / fps
    num_frames = frame_end - frame_start
    dur_chunk = num_frames / fps

    ffmpeg_cmd = [
        "ffmpeg", "-y",
        "-ss", f"{t_start:.6f}", "-t", f"{dur_chunk:.6f}", "-i", base_video_str,
        "-f", "image2pipe", "-vcodec", "png", "-framerate", str(fps), "-i", "-",
        "-filter_complex", "[0:v][1:v]overlay=0:0:shortest=1:format=auto[out]",
        "-map", "[out]",
        "-c:v", "libx264", "-preset", "fast", "-crf", "21",
        "-maxrate", "9M", "-bufsize", "18M",
        "-pix_fmt", "yuv420p",
        "-r", str(fps),
        "-an",
        out_chunk_str,
    ]

    rendered_count = 0
    cached_count = 0
    err_log = Path(out_chunk_str).with_suffix(".ffmpeg.log")
    with open(err_log, "wb") as err_f:
        proc = subprocess.Popen(
            ffmpeg_cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=err_f,
        )

        with sync_playwright() as p:
            launch_kwargs = {
                "headless": True,
                "args": [
                    "--disable-gpu-sandbox",
                    "--no-sandbox",
                    "--disable-dev-shm-usage",
                    "--font-render-hinting=none",
                ],
            }
            if browser_exe:
                launch_kwargs["executable_path"] = browser_exe
            browser = p.chromium.launch(**launch_kwargs)
            context = browser.new_context(
                viewport={"width": width, "height": height},
                device_scale_factor=1,
            )
            page = context.new_page()
            page.goto(template_url, wait_until="networkidle", timeout=30000)
            page.evaluate("async () => { await document.fonts.ready; }")
            page.evaluate(
                "([sb, br]) => window.initStoryboard(JSON.parse(sb), JSON.parse(br))",
                [storyboard_json_str, brand_json_str],
            )

            last_key = None
            last_png = None
            for idx in range(num_frames):
                f_idx = frame_start + idx
                t_sec = f_idx / fps
                state_key = page.evaluate("(t) => window.renderFrame(t)", t_sec)
                if state_key is not None and state_key == last_key and last_png is not None:
                    proc.stdin.write(last_png)
                    cached_count += 1
                else:
                    png_bytes = page.screenshot(type="png", omit_background=True, animations="allow")
                    proc.stdin.write(png_bytes)
                    last_key = state_key
                    last_png = png_bytes
                    rendered_count += 1
                if (idx + 1) % 100 == 0:
                    print(f"[Worker {worker_id}] {idx + 1}/{num_frames} frames (render={rendered_count}, cache={cached_count})", flush=True)

            browser.close()

        proc.stdin.close()
        proc.wait()

    if proc.returncode != 0:
        err_txt = err_log.read_text(encoding="utf-8", errors="ignore")[-1200:]
        raise RuntimeError(f"Worker {worker_id} FFmpeg error:\n{err_txt}")
    return out_chunk_str, rendered_count, cached_count


def render_and_composite(
    base_video_path: Path,
    audio_mix_path: Path,
    storyboard: dict,
    style: dict,
    template_path: Path,
    work_dir: Path,
    output_mp4: Path,
    workers: int = 4,
):
    fps = int(style["canvas"]["fps"])
    width = int(style["canvas"]["width"])
    height = int(style["canvas"]["height"])
    total_dur = float(storyboard["duration"])
    total_frames = max(1, int(round(total_dur * fps)))

    browser_exe = find_browser_executable()
    if not browser_exe:
        raise RuntimeError("Nenhum navegador Chrome ou Edge encontrado para renderizar motion graphics.")

    editor_dir = template_path.resolve().parent
    brand_cfg = style.get("brand", {})
    brand_urls = {
        "name": brand_cfg.get("name", "La vie en Parfum"),
        "torre_url": (editor_dir / brand_cfg.get("torre_png", "assets/brand/torre.png")).resolve().as_uri(),
        "logo_url": (editor_dir / brand_cfg.get("logo_oficial_png", "assets/brand/logo_oficial.png")).resolve().as_uri(),
    }

    template_url = template_path.resolve().as_uri()

    # Converte caminhos locais de visual_popups (simples e triptych_slow) para URIs file:///
    sb_render = dict(storyboard)
    if storyboard.get("visual_popups"):
        resolved_popups = []
        for pop in storyboard["visual_popups"]:
            item = dict(pop)
            if item.get("items"):
                sub_items = []
                for sub in item["items"]:
                    sub_copy = dict(sub)
                    sp_path = sub_copy.get("image_path")
                    if sp_path and Path(sp_path).is_file():
                        sub_copy["image_url"] = Path(sp_path).resolve().as_uri()
                        sub_items.append(sub_copy)
                if sub_items:
                    item["items"] = sub_items
                    resolved_popups.append(item)
            elif item.get("display_mode") == "broll_video" and item.get("video_path") and Path(item["video_path"]).is_file():
                resolved_popups.append(item)
            else:
                img_p = item.get("image_path")
                if img_p and Path(img_p).is_file():
                    item["image_url"] = Path(img_p).resolve().as_uri()
                    resolved_popups.append(item)
        sb_render["visual_popups"] = resolved_popups

    sb_str = json.dumps(sb_render, ensure_ascii=False)
    brand_str = json.dumps(brand_urls, ensure_ascii=False)

    workers = max(1, min(workers, total_frames // 30 + 1))
    chunk_size = (total_frames + workers - 1) // workers
    tasks = []
    chunks_dir = work_dir / "render_chunks"
    chunks_dir.mkdir(parents=True, exist_ok=True)

    for w_id in range(workers):
        f0 = w_id * chunk_size
        f1 = min(total_frames, f0 + chunk_size)
        if f0 >= f1:
            break
        chunk_file = chunks_dir / f"chunk_{w_id:02d}.mp4"
        tasks.append((
            w_id, f0, f1, fps, width, height,
            template_url, sb_str, brand_str, str(base_video_path), str(chunk_file), browser_exe
        ))

    t0 = time.time()
    print(f"[MotionRenderer] Renderizando {total_frames} frames ({total_dur:.2f}s @ {fps}fps) com {len(tasks)} workers Chrome + cache inteligente...")
    chunk_outputs = []
    tot_r, tot_c = 0, 0
    with concurrent.futures.ProcessPoolExecutor(max_workers=len(tasks)) as pool:
        for out_path_str, rc, cc in pool.map(_render_worker, tasks):
            chunk_outputs.append(out_path_str)
            tot_r += rc
            tot_c += cc
            print(f"[MotionRenderer] Bloco concluido: {Path(out_path_str).name} (render={rc}, cache={cc})")

    concat_txt = chunks_dir / "concat.txt"
    lines = [f"file '{Path(c).resolve().as_posix()}'" for c in chunk_outputs]
    concat_txt.write_text("\n".join(lines), encoding="utf-8")

    output_mp4.parent.mkdir(parents=True, exist_ok=True)
    print(f"[MotionRenderer] Finalizando MP4 pronto para Instagram: {output_mp4.name}...")
    subprocess.run([
        "ffmpeg", "-y",
        "-f", "concat", "-safe", "0", "-i", str(concat_txt),
        "-i", str(audio_mix_path),
        "-map", "0:v:0", "-map", "1:a:0",
        "-c:v", "copy",
        "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
        "-movflags", "+faststart",
        "-shortest",
        str(output_mp4),
    ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    elapsed = time.time() - t0
    pct_saved = (tot_c / max(1, tot_r + tot_c)) * 100.0
    print(f"[MotionRenderer] Pronto em {elapsed:.1f}s (cache economizou {pct_saved:.0f}% dos screenshots!) -> {output_mp4}")
    return output_mp4
