"""
Editor PRO - Gerador Automático de Capa (Thumbnail) para Feed do Instagram (1080x1920).

Projetado com área segura central 4:5 (y=285..1635px) para que o título, o subtítulo
e a assinatura 'La vie en Parfum' fiquem perfeitamente enquadrados tanto no grid do Feed
quanto na aba de Reels, sem jamais cobrir o rosto do apresentador.
"""
from __future__ import annotations

import html
import os
import subprocess
from pathlib import Path
from playwright.sync_api import sync_playwright

from render_motion import find_browser_executable


def _pick_sharpest_frame(base_video_path: Path, work_dir: Path, duration: float) -> Path:
    """Extrai 4 frames candidatos no início do vídeo e escolhe o mais nítido (maior entropia JPEG)."""
    cand_dir = work_dir / "_cover_frames"
    cand_dir.mkdir(parents=True, exist_ok=True)

    max_t = max(0.4, min(duration - 0.3, 4.5))
    times = [round(max_t * f, 2) for f in (0.12, 0.30, 0.55, 0.80)]
    best_path: Path | None = None
    best_size = -1

    for idx, t in enumerate(times):
        out_jpg = cand_dir / f"cand_{idx}.jpg"
        res = subprocess.run(
            [
                "ffmpeg", "-y",
                "-ss", f"{t:.2f}",
                "-i", str(base_video_path),
                "-vf", "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920",
                "-frames:v", "1",
                "-q:v", "2",
                str(out_jpg),
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        if res.returncode == 0 and out_jpg.is_file():
            sz = out_jpg.stat().st_size
            if sz > best_size:
                best_size = sz
                best_path = out_jpg

    if not best_path:
        raise RuntimeError("Não foi possível extrair frame para a capa.")
    return best_path


def _extract_cover_text(storyboard: dict, fallback_title: str) -> tuple[str, str]:
    """Puxa o gancho principal do storyboard (já revisado pelo usuário) para a capa."""
    scenes = storyboard.get("scenes") or []
    for tpl in ("hook_impact", "myth_bust", "generic_full_pill", "generic_split_card"):
        for sc in scenes:
            if sc.get("template") == tpl and (sc.get("headline") or "").strip():
                head = str(sc.get("headline") or "").strip()
                sub = str(sc.get("subheadline") or "").strip()
                return head[:42], sub[:58]
    return fallback_title[:42].upper(), ""


def generate_cover_image(
    base_video_path: Path,
    storyboard: dict,
    style: dict,
    work_dir: Path,
    output_jpg: Path,
) -> Path | None:
    """Gera capa editorial 1080x1920 (área segura 4:5) e salva em output_jpg."""
    try:
        duration = float(storyboard.get("duration") or 10.0)
        frame_jpg = _pick_sharpest_frame(base_video_path, work_dir, duration)

        fallback_title = output_jpg.stem.replace("_CAPA", "").replace("_", " ").strip() or "LA VIE EN PARFUM"
        headline, subheadline = _extract_cover_text(storyboard, fallback_title)

        editor_dir = Path(__file__).resolve().parent
        brand_cfg = style.get("brand", {})
        brand_name = brand_cfg.get("name", "La vie en Parfum")
        torre_path = (editor_dir / brand_cfg.get("torre_png", "assets/brand/torre.png")).resolve()
        torre_uri = torre_path.as_uri() if torre_path.is_file() else ""
        frame_uri = frame_jpg.resolve().as_uri()

        # Ajusta fonte conforme tamanho do título para caber sempre em 2 linhas dentro da área segura 4:5
        h_len = len(headline)
        head_size = 104 if h_len <= 16 else (88 if h_len <= 24 else 74)

        cover_html = f"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="UTF-8" />
<link rel="preconnect" href="https://fonts.googleapis.com" />
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin />
<link href="https://fonts.googleapis.com/css2?family=Anton&family=Instrument+Serif:ital@0;1&family=Inter:wght@500;700;800&display=swap" rel="stylesheet" />
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  html, body {{ width: 1080px; height: 1920px; overflow: hidden; background: #0B0A0B; }}
  .stage {{
    position: relative;
    width: 1080px;
    height: 1920px;
    overflow: hidden;
  }}
  .photo {{
    position: absolute;
    inset: 0;
    width: 100%;
    height: 100%;
    object-fit: cover;
    transform: scale(1.03);
    filter: contrast(1.08) saturate(1.05) brightness(0.92);
  }}
  .vignette {{
    position: absolute;
    inset: 0;
    background:
      linear-gradient(180deg,
        rgba(11, 10, 11, 0.36) 0%,
        rgba(11, 10, 11, 0.04) 18%,
        rgba(11, 10, 11, 0.00) 48%,
        rgba(11, 10, 11, 0.72) 72%,
        rgba(11, 10, 11, 0.95) 100%),
      radial-gradient(ellipse 85% 42% at 50% 80%, rgba(135, 8, 18, 0.32), transparent 72%);
  }}
  /* Zona segura 4:5 do Feed do Instagram: y = 285px .. 1635px — 100% do rosto livre! */
  .title-block {{
    position: absolute;
    bottom: 335px;
    left: 64px;
    right: 64px;
    display: flex;
    flex-direction: column;
    align-items: center;
    text-align: center;
  }}
  .brand-pill {{
    display: inline-flex;
    align-items: center;
    justify-content: center;
    gap: 10px;
    margin-bottom: 18px;
  }}
  .brand-pill img {{
    height: 62px;
    width: auto;
    filter: brightness(0) invert(1) drop-shadow(0 4px 16px rgba(0, 0, 0, 0.85));
    opacity: 0.95;
  }}
  .brand-pill span {{
    font-family: 'Instrument Serif', Georgia, serif;
    font-style: italic;
    font-size: 38px;
    color: #F4EDE5;
    letter-spacing: 0.01em;
    text-shadow: 0 4px 20px rgba(0, 0, 0, 0.95);
  }}
  .accent-bar {{
    width: 96px;
    height: 6px;
    border-radius: 999px;
    background: linear-gradient(90deg, #870812, #C22937, #F4EDE5);
    box-shadow: 0 0 22px rgba(194, 41, 55, 0.85);
    margin-bottom: 22px;
  }}
  .headline {{
    font-family: 'Anton', 'Inter', sans-serif;
    font-size: {head_size}px;
    line-height: 1.03;
    letter-spacing: 0.025em;
    text-transform: uppercase;
    color: #FFFFFF;
    text-shadow:
      0 10px 34px rgba(0, 0, 0, 0.94),
      0 3px 10px rgba(0, 0, 0, 0.98);
    max-width: 940px;
  }}
  .subheadline {{
    margin-top: 18px;
    font-family: 'Instrument Serif', Georgia, serif;
    font-style: italic;
    font-size: 48px;
    line-height: 1.15;
    color: #F4EDE5;
    text-shadow: 0 6px 24px rgba(0, 0, 0, 0.95);
    max-width: 880px;
  }}
</style>
</head>
<body>
  <div class="stage">
    <img class="photo" src="{frame_uri}" />
    <div class="vignette"></div>
    <div class="title-block">
      <div class="brand-pill">
        {f'<img src="{torre_uri}" />' if torre_uri else ''}
        <span>{html.escape(brand_name)}</span>
      </div>
      <div class="accent-bar"></div>
      <div class="headline">{html.escape(headline)}</div>
      {f'<div class="subheadline">{html.escape(subheadline)}</div>' if subheadline else ''}
    </div>
  </div>
</body>
</html>
"""

        html_path = work_dir / "_cover_render.html"
        html_path.write_text(cover_html, encoding="utf-8")
        output_jpg.parent.mkdir(parents=True, exist_ok=True)

        browser_exe = find_browser_executable()
        with sync_playwright() as p:
            launch_kwargs = {
                "headless": True,
                "args": ["--no-sandbox", "--disable-dev-shm-usage", "--font-render-hinting=none"],
            }
            if browser_exe:
                launch_kwargs["executable_path"] = browser_exe
            browser = p.chromium.launch(**launch_kwargs)
            page = browser.new_page(viewport={"width": 1080, "height": 1920}, device_scale_factor=1)
            page.goto(html_path.resolve().as_uri(), wait_until="networkidle", timeout=20000)
            page.evaluate("async () => { await document.fonts.ready; }")
            page.wait_for_timeout(150)
            page.screenshot(path=str(output_jpg), type="jpeg", quality=92)
            browser.close()

        print(f"[CoverGenerator] Capa Feed 4:5 gerada -> {output_jpg.name}", flush=True)
        return output_jpg
    except Exception as exc:
        print(f"[CoverGenerator] Aviso: falha ao gerar capa ({exc})", flush=True)
        return None
