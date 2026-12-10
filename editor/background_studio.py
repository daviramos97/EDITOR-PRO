"""
Editor PRO - Modulo 2B: Cenario Virtual de Estudio com IA Local (Robust Video Matting ONNX)
Recorte temporal sem flicker (preserva cabelo/barba) + desfoque optico f/1.4 + light-wrap realista.
"""
import subprocess
import time
from pathlib import Path
import numpy as np
import onnxruntime as ort
from PIL import Image, ImageEnhance, ImageFilter


DEFAULT_RVM_MODEL = Path(r"C:\Users\davir\EditorPRO_Engine\models\rvm_mobilenetv3_fp32.onnx")


def prepare_studio_backdrop(
    bg_image_path: Path,
    width: int = 1080,
    height: int = 1920,
    blur_radius: float = 13.0,
    crop_top_frac: float = 0.04,
    crop_bottom_frac: float = 0.72,
    brightness: float = 0.90,
) -> tuple[np.ndarray, np.ndarray]:
    """
    Prepara o cenario de estudio com perspectiva de camera 50mm f/1.4:
    - Recorta a regiao das estantes/paredes (evita piso flutuando atras dos ombros)
    - Aplica desfoque optico suave (bokeh realista, tira cara de IA)
    - Retorna (bg_float_01, bg_lightwrap_float_01) em (H, W, 3).
    """
    img = Image.open(bg_image_path).convert("RGB")
    iw, ih = img.size

    # Crop vertical wall/shelf region preserving 9:16 aspect ratio
    y0 = int(ih * crop_top_frac)
    y1 = int(ih * crop_bottom_frac)
    crop_h = max(64, y1 - y0)
    target_ar = width / height
    crop_w = min(iw, int(round(crop_h * target_ar)))
    x0 = (iw - crop_w) // 2
    cropped = img.crop((x0, y0, x0 + crop_w, y0 + crop_h))
    resized = cropped.resize((width, height), Image.Resampling.LANCZOS)

    # Subtle exposure & warmth balance so foreground subject pops naturally
    resized = ImageEnhance.Brightness(resized).enhance(brightness)
    resized = ImageEnhance.Contrast(resized).enhance(1.04)
    resized = ImageEnhance.Color(resized).enhance(0.94)

    # Realistic optical depth-of-field bokeh (50mm f/1.4 look)
    bg_bokeh = resized.filter(ImageFilter.GaussianBlur(radius=blur_radius))
    # Heavy blur copy for subtle edge light-wrap
    bg_wrap = resized.filter(ImageFilter.GaussianBlur(radius=42))

    bg_np = np.asarray(bg_bokeh, dtype=np.float32) / 255.0
    wrap_np = np.asarray(bg_wrap, dtype=np.float32) / 255.0
    return bg_np, wrap_np


def apply_virtual_background(
    input_video: Path,
    output_video: Path,
    bg_image_path: Path,
    style: dict,
    model_path: Path = DEFAULT_RVM_MODEL,
) -> Path:
    """
    Substitui o fundo do video cortado pelo cenario virtual usando RVM (temporal ONNX)
    com light-wrap suave e micro-granulacao optica para integracao natural.
    """
    if not model_path.exists():
        raise FileNotFoundError(f"Modelo RVM nao encontrado em: {model_path}")

    W = int(style["canvas"]["width"])
    H = int(style["canvas"]["height"])
    fps = int(style["canvas"]["fps"])
    vb_cfg = style.get("virtual_background", {})
    blur_radius = float(vb_cfg.get("blur_radius", 13.0))
    crop_top = float(vb_cfg.get("crop_top_frac", 0.04))
    crop_bottom = float(vb_cfg.get("crop_bottom_frac", 0.72))
    brightness = float(vb_cfg.get("brightness", 0.90))
    light_wrap_strength = float(vb_cfg.get("light_wrap", 0.16))

    print(f"[StudioBG] Preparando cenario optico ({bg_image_path.name}, bokeh r={blur_radius})...")
    bg_np, wrap_np = prepare_studio_backdrop(
        bg_image_path, W, H,
        blur_radius=blur_radius,
        crop_top_frac=crop_top,
        crop_bottom_frac=crop_bottom,
        brightness=brightness,
    )

    # Setup ONNX Runtime CPU session with multi-threading
    so = ort.SessionOptions()
    so.intra_op_num_threads = 8
    so.inter_op_num_threads = 2
    so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    sess = ort.InferenceSession(str(model_path), sess_options=so, providers=["CPUExecutionProvider"])

    # Process RVM at fast 360x640 (1/3 linear res -> ~3x faster on CPU with identical smooth bokeh matte!)
    in_w, in_h = W // 3, H // 3
    rec = [np.zeros([1, 1, 1, 1], dtype=np.float32) for _ in range(4)]
    downsample_ratio = np.array([0.5], dtype=np.float32)

    # Probe frame count for progress display
    dur_str = subprocess.check_output([
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", str(input_video)
    ], text=True).strip()
    est_frames = max(1, int(round(float(dur_str) * fps)))

    # FFmpeg decoder (raw RGB24) and encoder (ultrafast intermediate)
    dec_cmd = [
        "ffmpeg", "-v", "error", "-i", str(input_video),
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-"
    ]
    enc_cmd = [
        "ffmpeg", "-y", "-v", "error",
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(fps), "-i", "-",
        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "15", "-pix_fmt", "yuv420p",
        "-an", str(output_video),
    ]

    dec = subprocess.Popen(dec_cmd, stdout=subprocess.PIPE)
    enc = subprocess.Popen(enc_cmd, stdin=subprocess.PIPE)

    frame_bytes = W * H * 3
    rng = np.random.default_rng(1234)
    t0 = time.time()
    count = 0

    print(f"[StudioBG] Aplicando recorte neural RVM (~{est_frames} frames)...")
    try:
        while True:
            raw = dec.stdout.read(frame_bytes)
            if len(raw) < frame_bytes:
                break
            frame_u8 = np.frombuffer(raw, dtype=np.uint8).reshape((H, W, 3))
            # Downsample 3x cleanly via fast box-averaging for RVM input
            small = frame_u8.reshape(in_h, 3, in_w, 3, 3).mean(axis=(1, 3)).astype(np.float32) / 255.0
            src_tensor = np.transpose(small, (2, 0, 1))[None, ...]  # (1, 3, in_h, in_w)

            fgr_t, pha_t, *rec = sess.run(
                None,
                {
                    "src": src_tensor,
                    "r1i": rec[0],
                    "r2i": rec[1],
                    "r3i": rec[2],
                    "r4i": rec[3],
                    "downsample_ratio": downsample_ratio,
                },
            )

            # Upscale smooth alpha matte & de-spilled foreground prediction to full 1080x1920
            pha_small = np.clip(pha_t[0, 0], 0.0, 1.0)
            pha_img = Image.fromarray((pha_small * 255.0).astype(np.uint8), mode="L")
            pha_full = np.asarray(pha_img.resize((W, H), Image.Resampling.BILINEAR), dtype=np.float32) / 255.0

            # Gentle alpha refinement: clean background floor noise (<0.05 -> 0) and solidify core (>0.92 -> 1)
            pha_full = np.clip((pha_full - 0.04) / 0.88, 0.0, 1.0)
            a = pha_full[..., None]

            # Use RVM's de-spilled foreground color along soft hair/beard edges to eliminate beige wall fringe!
            fgr_small = np.clip(np.transpose(fgr_t[0], (1, 2, 0)), 0.0, 1.0)
            fgr_img = Image.fromarray((fgr_small * 255.0).astype(np.uint8), mode="RGB")
            fgr_despill = np.asarray(fgr_img.resize((W, H), Image.Resampling.BILINEAR), dtype=np.float32) / 255.0

            fg_orig = frame_u8.astype(np.float32) / 255.0
            # Core keeps 100% original crisp video; edges blend de-spilled RVM color
            core_weight = np.clip((a - 0.55) / 0.35, 0.0, 1.0)
            fg_clean = fg_orig * core_weight + fgr_despill * (1.0 - core_weight)

            # Subtle warm light-wrap around subject silhouette so edges integrate naturally into the studio
            edge_halo = 4.0 * a * (1.0 - a)
            fg_wrapped = fg_clean * (1.0 - light_wrap_strength * edge_halo) + wrap_np * (light_wrap_strength * edge_halo)

            comp = fg_wrapped * a + bg_np * (1.0 - a)

            # Ultra-subtle unified camera sensor grain (prevents plastic/AI separation)
            grain = rng.normal(0.0, 0.006, (H // 2, W // 2, 1)).astype(np.float32)
            grain = np.repeat(np.repeat(grain, 2, axis=0), 2, axis=1)
            comp = np.clip(comp + grain, 0.0, 1.0)

            enc.stdin.write((comp * 255.0).astype(np.uint8).tobytes())
            count += 1
            if count % 150 == 0:
                elapsed = time.time() - t0
                print(f"[StudioBG] {count}/{est_frames} frames ({count/elapsed:.1f} fps)", flush=True)
    finally:
        dec.stdout.close()
        enc.stdin.close()
        dec.wait()
        enc.wait()

    elapsed = time.time() - t0
    print(f"[StudioBG] Cenario aplicado em {count} frames ({elapsed:.1f}s, {count/max(0.1,elapsed):.1f} fps) -> {output_video.name}")
    return output_video
