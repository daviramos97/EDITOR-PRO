"""
Editor PRO - Orquestrador Principal (Pipeline Completo).
Uso:
  python pipeline.py                      -> processa todos os videos novos em 'Video bruto/'
  python pipeline.py "caminho/video.mov"  -> processa um video especifico
  python pipeline.py --force              -> reprocessa mesmo se ja existir em 'Video pronto/'
"""
import argparse
import json
import os
import sys
import time
from pathlib import Path

# Add editor folder to path
EDITOR_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = EDITOR_DIR.parent
sys.path.insert(0, str(EDITOR_DIR))

from sfx_generator import ensure_sfx_library
from transcribe_and_cut import run as run_transcribe_cut
from storyboard_planner import load_or_create_storyboard
from video_cutter import build_cut_raw_video, build_framed_base_video
from background_studio import apply_virtual_background
from audio_mixer import mix_final_audio
from render_motion import render_and_composite
from cover_generator import generate_cover_image


VIDEO_EXTS = {".mp4", ".mov", ".m4v", ".mkv", ".avi", ".webm"}


def find_folder(root: Path, candidates: list[str]) -> Path:
    for name in candidates:
        p = root / name
        if p.exists():
            return p
    return root / candidates[0]


def process_single_video(
    video_path: Path,
    output_dir: Path,
    style_path: Path,
    work_root: Path,
    model_size: str = "small",
    workers: int = 4,
    force: bool = False,
    context_hint: str = "",
    preset: str = "explicativo",
    plan_only: bool = False,
    render_only: bool = False,
):
    stem = video_path.stem
    out_mp4 = output_dir / f"{stem}_PRONTO.mp4"
    if out_mp4.exists() and not force and not plan_only and not render_only:
        print(f"[Editor PRO] Ja existe: {out_mp4.name} (use --force para reprocessar)")
        return out_mp4

    t0 = time.time()
    print("=" * 64)
    mode_tag = " [PLANO]" if plan_only else (" [RENDER]" if render_only else "")
    print(f"[Editor PRO]{mode_tag} Iniciando edicao: {video_path.name}")
    print("=" * 64)

    style = json.loads(style_path.read_text(encoding="utf-8"))
    work_dir = work_root / stem
    work_dir.mkdir(parents=True, exist_ok=True)

    # 1. Ensure SFX library
    sfx_dir = ensure_sfx_library(EDITOR_DIR / "assets" / "sfx")

    # 2 & 3. Transcribe + Storyboard (or load approved plan in --render-only)
    if render_only:
        cut_path = work_dir / "transcript_cut_locked.json"
        if not cut_path.exists():
            cut_path = work_dir / "transcript_cut.json"
        sb_path = work_dir / "storyboard.json"
        if not cut_path.exists() or not sb_path.exists():
            raise RuntimeError("Plano ainda nao foi gerado para --render-only.")
        cut_data = json.loads(cut_path.read_text(encoding="utf-8"))
        storyboard = json.loads(sb_path.read_text(encoding="utf-8"))
        print(f"[Editor PRO] Carregado roteiro aprovado ({len(storyboard.get('scenes', []))} cenas).", flush=True)
    else:
        os.environ["HF_HUB_DISABLE_SYMLINKS_WARNING"] = "1"
        cut_data = run_transcribe_cut(
            str(video_path),
            str(style_path),
            str(work_dir),
            model_size=model_size,
            context_hint=context_hint,
        )
        storyboard = load_or_create_storyboard(
            cut_data, style, work_dir,
            context_hint=context_hint,
            ignore_custom=(force or plan_only),
            preset=preset,
        )

    if plan_only:
        print(f"\n[Editor PRO] PLANO PRONTO PARA REVISAO em {time.time() - t0:.1f}s!", flush=True)
        return work_dir / "storyboard.json"

    # 4. Cut raw video & audio + Optional Virtual Studio Background + 3-shot dynamic framing
    cut_video_path = build_cut_raw_video(video_path, cut_data, work_dir, style)
    vb_cfg = style.get("virtual_background", {})
    if vb_cfg.get("enabled", False):
        bg_img = EDITOR_DIR / vb_cfg.get("image", "assets/cenarios/opcao3_estudio_noturno.jpg")
        if bg_img.exists():
            studio_video_path = work_dir / "cut_studio.mp4"
            cut_video_path = apply_virtual_background(cut_video_path, studio_video_path, bg_img, style)
        else:
            print(f"[StudioBG] Aviso: imagem de cenario nao encontrada ({bg_img}), mantendo fundo original.")
    framed_video_path = build_framed_base_video(cut_video_path, storyboard, work_dir, style)

    # 5. Master voice (-14 LUFS) + Mix ambient bed + SFX
    voice_raw_wav = work_dir / "voice_cut_raw.wav"
    audio_mix_path = mix_final_audio(voice_raw_wav, storyboard, sfx_dir, style, work_dir)

    # 6. Render HTML5/CSS/SVG motion graphics + captions & export Instagram Reels MP4
    template_path = EDITOR_DIR / "stage_template.html"
    render_and_composite(
        base_video_path=framed_video_path,
        audio_mix_path=audio_mix_path,
        storyboard=storyboard,
        style=style,
        template_path=template_path,
        work_dir=work_dir,
        output_mp4=out_mp4,
        workers=workers,
    )

    # 7. Generate Instagram Feed Cover (1080x1920 with 4:5 safe zone)
    out_cover = output_dir / f"{stem}_CAPA.jpg"
    generate_cover_image(
        base_video_path=cut_video_path,
        storyboard=storyboard,
        style=style,
        work_dir=work_dir,
        output_jpg=out_cover,
    )

    print(f"\n[Editor PRO] CONCLUIDO em {time.time() - t0:.1f}s!")
    print(f"[Editor PRO] Video pronto para Instagram: {out_mp4}\n")
    return out_mp4


def main():
    parser = argparse.ArgumentParser(description="Editor PRO - Edicao Automatica de Reels")
    parser.add_argument("video", nargs="?", default=None, help="Video especifico (opcional)")
    parser.add_argument("--force", action="store_true", help="Reprocessar videos ja prontos")
    parser.add_argument("--model", default="small", help="Modelo Whisper (tiny/base/small/medium)")
    parser.add_argument("--workers", type=int, default=6, help="Workers paralelos Chrome")
    parser.add_argument("--output-dir", default=None, help="Pasta de saida opcional (padrao: Video pronto/)")
    parser.add_argument("--context", default="", help="Contexto opcional do video/perfume para Whisper e Diretor IA")
    parser.add_argument("--preset", default="explicativo", choices=["explicativo", "review", "storytelling"], help="Preset de formato visual")
    parser.add_argument("--plan-only", action="store_true", help="Gera apenas transcricao e storyboard.json para revisao")
    parser.add_argument("--render-only", action="store_true", help="Renderiza usando storyboard.json ja aprovado")
    args = parser.parse_args()

    raw_dir = find_folder(PROJECT_ROOT, ["Vídeo bruto", "Video bruto"])
    out_dir = Path(args.output_dir) if args.output_dir else find_folder(PROJECT_ROOT, ["Vídeo pronto", "Video pronto"])
    out_dir.mkdir(parents=True, exist_ok=True)

    style_path = EDITOR_DIR / "estilo.json"
    work_root = Path(r"C:\Users\davir\EditorPRO_Engine\work")
    work_root.mkdir(parents=True, exist_ok=True)

    if args.video:
        targets = [Path(args.video)]
    else:
        targets = sorted(
            p for p in raw_dir.iterdir()
            if p.is_file() and p.suffix.lower() in VIDEO_EXTS
        )

    if not targets:
        print(f"[Editor PRO] Nenhum video encontrado em: {raw_dir}")
        return

    for vid in targets:
        process_single_video(
            video_path=vid,
            output_dir=out_dir,
            style_path=style_path,
            work_root=work_root,
            model_size=args.model,
            workers=args.workers,
            force=args.force,
            context_hint=args.context,
            preset=args.preset,
            plan_only=args.plan_only,
            render_only=args.render_only,
        )


if __name__ == "__main__":
    main()
