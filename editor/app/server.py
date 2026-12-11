"""Local web interface server for Editor PRO (La vie en Parfum).

Runs on http://127.0.0.1:8765 and orchestrates editor/pipeline.py as an
isolated subprocess without altering any engine logic.
Supports optional pre-render storyboard review, context hint, and Instagram copy.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
import unicodedata
import webbrowser
from collections import deque
from pathlib import Path
from typing import Any

from flask import Flask, abort, jsonify, request, send_file, send_from_directory

APP_DIR = Path(__file__).resolve().parent
EDITOR_DIR = APP_DIR.parent
ROOT_DIR = EDITOR_DIR.parent
RAW_DIR = ROOT_DIR / "Vídeo bruto"
OUT_DIR = Path(r"C:\Users\davir\EditorPRO_Engine\staging")
WORK_ROOT = Path(r"C:\Users\davir\EditorPRO_Engine\work")
BRAND_DIR = EDITOR_DIR / "assets" / "brand"
LIBRARY_DIR = ROOT_DIR / "Biblioteca Visual"
PIPELINE_PY = EDITOR_DIR / "pipeline.py"

ALLOWED_EXTS = {".mp4", ".mov", ".m4v", ".mkv", ".avi", ".webm"}
ALLOWED_IMG_EXTS = {".jpg", ".jpeg", ".png", ".webp"}
HOST = "127.0.0.1"
PORT = int(os.environ.get("EDITOR_PRO_PORT", "8765"))

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 4 * 1024 * 1024 * 1024  # 4 GB

TEMPLATE_LABELS = {
    "hook_impact": "Gancho inicial",
    "brand_badge": "Selo da marca",
    "myth_bust": "Mito / Desconstrução",
    "science_vapor": "Gráfico: Pressão de Vapor",
    "comparison_bars": "Gráfico: Comparação",
    "notes_showcase": "Gráfico: Lista de Notas",
    "checklist_reveal": "Gráfico: Checklist",
    "quote_debunk": "Citação + Corte",
    "generic_split_card": "Slide Explicativo",
    "generic_full_pill": "Destaque em Tela Cheia",
    "cta_outro": "Fechamento CTA",
    "none": "Rosto + Zooms Reels",
}

_job_lock = threading.Lock()
_job: dict[str, Any] = {
    "state": "idle",  # idle | running | review | done | error
    "stage": "",
    "percent": 0,
    "input_name": "",
    "input_path": "",
    "work_dir": "",
    "context_hint": "",
    "preset": "explicativo",
    "output_name": "",
    "cover_name": "",
    "started_at": 0.0,
    "finished_at": 0.0,
    "error": "",
    "log_tail": deque(maxlen=60),
    "storyboard_summary": None,
    "instagram_copy": None,
}


def sanitize_filename(name: str) -> str:
    """Keep accents/spaces readable while stripping unsafe path characters."""
    base = Path(name).name.strip()
    base = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", base)
    return base or "video.mp4"


def _cleanup_staging() -> None:
    """Remove previews temporarios antigos (video + capa) para nao ocupar espaco em disco."""
    if not OUT_DIR.exists():
        return
    for pattern in ("*.mp4", "*.jpg", "*.png"):
        for p in OUT_DIR.glob(pattern):
            try:
                p.unlink(missing_ok=True)
            except Exception:
                pass


def _build_storyboard_summary(work_dir: Path) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    sb_path = work_dir / "storyboard.json"
    if not sb_path.is_file():
        return None, None
    try:
        sb = json.loads(sb_path.read_text(encoding="utf-8"))
    except Exception:
        return None, None

    scenes_out = []
    for idx, sc in enumerate(sb.get("scenes") or []):
        tpl = str(sc.get("template") or "none")
        headline = str(sc.get("headline") or sc.get("title") or sc.get("title_prefix") or sc.get("quote") or "").strip()
        sub = str(sc.get("subheadline") or sc.get("subtitle") or sc.get("description") or "").strip()
        editable = tpl in ("hook_impact", "myth_bust", "generic_full_pill", "generic_split_card", "cta_outro")
        scenes_out.append({
            "index": idx,
            "start": round(float(sc.get("start", 0.0)), 1),
            "end": round(float(sc.get("end", 0.0)), 1),
            "mode": sc.get("mode", "full"),
            "template": tpl,
            "type_label": TEMPLATE_LABELS.get(tpl, tpl),
            "headline": headline,
            "subheadline": sub,
            "editable": editable,
        })

    popups_out = []
    for p in sb.get("visual_popups") or []:
        popups_out.append({
            "start": round(float(p.get("start", 0.0)), 1),
            "end": round(float(p.get("end", 0.0)), 1),
            "label": str(p.get("label") or ""),
            "display_mode": str(p.get("display_mode") or "fullscreen_slow"),
        })

    ig_copy = sb.get("instagram_copy") if isinstance(sb.get("instagram_copy"), dict) else None
    summary = {
        "duration": round(float(sb.get("duration", 0.0)), 1),
        "scenes": scenes_out,
        "visual_popups": popups_out,
    }
    return summary, ig_copy


def _parse_progress(line: str, current_pct: int, current_stage: str, plan_only: bool = False) -> tuple[int, str]:
    low = line.lower()

    if plan_only:
        if "whisper" in low or "transcri" in low:
            return max(current_pct, 25), "Transcrevendo áudio com glossário de perfumaria..."
        if "consultando diretor" in low or "planejando roteiro" in low:
            return max(current_pct, 55), "Diretor de IA montando roteiro e legenda..."
        if "diretor" in low and "respondeu" in low:
            return max(current_pct, 82), "Sincronizando fotos B-Roll e Triptychs..."
        if "bibliotecavisual" in low:
            return max(current_pct, 90), "Preparando imagens editoriais da perfumaria..."
        if "plano pronto" in low:
            return 98, "Roteiro pronto para sua revisão!"
        return current_pct, current_stage

    if "[1/5]" in line or "transcri" in low:
        return max(current_pct, 10), "Transcrevendo áudio com glossário de perfumaria..."
    if "consultando diretor" in low or "storyboard" in low or "diretor" in low:
        return max(current_pct, 25), "Diretor de IA planejando cenas e gráficos..."
    if "bibliotecavisual" in low:
        return max(current_pct, 34), "Preparando fotos editoriais em alta resolução..."
    if "videocutter" in low or "cortando" in low or "enquadramento" in low:
        return max(current_pct, 44), "Aplicando cortes secos e zooms estilo Reels..."
    if "motionrenderer" in low or "renderizando" in low:
        return max(current_pct, 56), "Renderizando gráficos, Triptychs e legendas..."
    if "bloco concluido" in low:
        return min(88, max(current_pct + 5, 62)), "Renderizando blocos de vídeo em paralelo..."
    if "audiomixer" in low or "lufs" in low or "finalizando mp4" in low:
        return max(current_pct, 92), "Finalizando áudio (-14 LUFS) e exportando..."
    if "concluido em" in low or "video pronto" in low:
        return max(current_pct, 98), "Concluindo arquivo final..."

    return current_pct, current_stage


def _run_pipeline_worker(
    input_path: Path,
    expected_output: Path,
    work_dir: Path,
    context_hint: str = "",
    plan_only: bool = False,
    render_only: bool = False,
    preset: str = "explicativo",
) -> None:
    cmd = [
        sys.executable, "-u", str(PIPELINE_PY),
        str(input_path), "--force", "--output-dir", str(OUT_DIR),
        "--preset", preset if preset in ("explicativo", "review", "storytelling") else "explicativo",
    ]
    if context_hint.strip():
        cmd.extend(["--context", context_hint.strip()])
    if plan_only:
        cmd.append("--plan-only")
    elif render_only:
        cmd.append("--render-only")

    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUNBUFFERED"] = "1"

    try:
        proc = subprocess.Popen(
            cmd,
            cwd=str(ROOT_DIR),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
        )
        assert proc.stdout is not None
        for raw_line in proc.stdout:
            line = raw_line.rstrip("\r\n")
            if not line:
                continue
            with _job_lock:
                _job["log_tail"].append(line)
                pct, stage = _parse_progress(line, _job["percent"], _job["stage"], plan_only=plan_only)
                _job["percent"] = pct
                _job["stage"] = stage

        ret = proc.wait()
        summary, ig_copy = _build_storyboard_summary(work_dir)
        with _job_lock:
            _job["finished_at"] = time.time()
            _job["storyboard_summary"] = summary
            _job["instagram_copy"] = ig_copy
            if plan_only:
                if ret == 0 and summary is not None:
                    _job["state"] = "review"
                    _job["percent"] = 100
                    _job["stage"] = "Roteiro pronto para revisão"
                    _job["error"] = ""
                else:
                    _job["state"] = "error"
                    tail = "\n".join(list(_job["log_tail"])[-8:])
                    _job["error"] = f"Falha ao planejar roteiro (código {ret}).\n{tail}"
            else:
                if ret == 0 and expected_output.exists():
                    cover_candidate = OUT_DIR / f"{input_path.stem}_CAPA.jpg"
                    _job["state"] = "done"
                    _job["percent"] = 100
                    _job["stage"] = "Vídeo pronto!"
                    _job["output_name"] = expected_output.name
                    _job["cover_name"] = cover_candidate.name if cover_candidate.is_file() else ""
                    _job["error"] = ""
                else:
                    _job["state"] = "error"
                    tail = "\n".join(list(_job["log_tail"])[-8:])
                    _job["error"] = (
                        f"O motor encerrou com código {ret}.\n"
                        f"{tail if tail else 'Verifique o vídeo de entrada e tente novamente.'}"
                    )
    except Exception as exc:
        with _job_lock:
            _job["finished_at"] = time.time()
            _job["state"] = "error"
            _job["error"] = f"Erro interno ao executar o editor: {exc}"


@app.route("/")
def index():
    return send_file(APP_DIR / "index.html")


@app.route("/brand/<path:filename>")
def brand_asset(filename: str):
    if not BRAND_DIR.exists():
        abort(404)
    return send_from_directory(BRAND_DIR, filename)


@app.route("/status")
def status():
    with _job_lock:
        now = time.time()
        if _job["state"] == "running" and _job["started_at"]:
            elapsed = now - _job["started_at"]
        elif _job["started_at"] and _job["finished_at"]:
            elapsed = _job["finished_at"] - _job["started_at"]
        else:
            elapsed = 0.0

        return jsonify(
            {
                "state": _job["state"],
                "stage": _job["stage"],
                "percent": _job["percent"],
                "input_name": _job["input_name"],
                "output_name": _job["output_name"],
                "cover_name": _job["cover_name"],
                "context_hint": _job["context_hint"],
                "elapsed_sec": round(elapsed, 1),
                "error": _job["error"],
                "log_tail": list(_job["log_tail"]),
                "storyboard_summary": _job["storyboard_summary"],
                "instagram_copy": _job["instagram_copy"],
            }
        )


@app.route("/upload", methods=["POST"])
def upload():
    if "file" not in request.files:
        return jsonify({"ok": False, "error": "Nenhum arquivo enviado."}), 400

    file = request.files["file"]
    if not file or not file.filename:
        return jsonify({"ok": False, "error": "Selecione um arquivo de vídeo válido."}), 400

    ext = Path(file.filename).suffix.lower()
    if ext not in ALLOWED_EXTS:
        return (
            jsonify(
                {
                    "ok": False,
                    "error": f"Formato '{ext or 'desconhecido'}' não suportado. Use MP4, MOV ou M4V.",
                }
            ),
            400,
        )

    context_hint = (request.form.get("context") or "").strip()[:240]
    preset = (request.form.get("preset") or "explicativo").strip().lower()
    if preset not in ("explicativo", "review", "storytelling"):
        preset = "explicativo"
    review_mode = (request.form.get("review_mode") or "1").strip() != "0"

    with _job_lock:
        if _job["state"] == "running":
            return (
                jsonify(
                    {
                        "ok": False,
                        "error": "Já existe um vídeo sendo editado. Aguarde a conclusão.",
                    }
                ),
                409,
            )

    RAW_DIR.mkdir(parents=True, exist_ok=True)
    clean_name = sanitize_filename(file.filename)
    dest_path = RAW_DIR / clean_name
    reused_existing = dest_path.exists()
    if not reused_existing:
        try:
            file.save(str(dest_path))
        except Exception as exc:
            return jsonify({"ok": False, "error": f"Falha ao salvar o vídeo: {exc}"}), 500

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    _cleanup_staging()
    expected_out = OUT_DIR / f"{dest_path.stem}_PRONTO.mp4"
    work_dir = WORK_ROOT / dest_path.stem

    with _job_lock:
        _job["state"] = "running"
        _job["stage"] = "Planejando roteiro com IA..." if review_mode else "Iniciando motor de edição..."
        _job["percent"] = 8
        _job["input_name"] = dest_path.name
        _job["input_path"] = str(dest_path)
        _job["work_dir"] = str(work_dir)
        _job["context_hint"] = context_hint
        _job["preset"] = preset
        _job["output_name"] = expected_out.name
        _job["started_at"] = time.time()
        _job["finished_at"] = 0.0
        _job["error"] = ""
        _job["storyboard_summary"] = None
        _job["instagram_copy"] = None
        _job["log_tail"] = deque(maxlen=60)
        if reused_existing:
            _job["log_tail"].append(f"Reutilizando bruto existente: Vídeo bruto/{dest_path.name} (sem cópia)")
        else:
            _job["log_tail"].append(f"Arquivo salvo em: Vídeo bruto/{dest_path.name}")

    worker = threading.Thread(
        target=_run_pipeline_worker,
        args=(dest_path, expected_out, work_dir, context_hint, review_mode, False, preset),
        daemon=True,
    )
    worker.start()

    return jsonify(
        {
            "ok": True,
            "input_name": dest_path.name,
            "output_name": expected_out.name,
            "review_mode": review_mode,
        }
    )


@app.route("/render", methods=["POST"])
def start_render():
    """Aprova o roteiro (com eventuais edições de título) e inicia apenas a renderização."""
    payload = request.get_json(silent=True) or {}
    edits = payload.get("edits") or []

    with _job_lock:
        if _job["state"] != "review":
            return jsonify({"ok": False, "error": "Nenhum roteiro aguardando revisão."}), 409
        input_path = Path(_job["input_path"])
        work_dir = Path(_job["work_dir"])
        expected_out = OUT_DIR / _job["output_name"]
        context_hint = _job["context_hint"]

    sb_path = work_dir / "storyboard.json"
    if not sb_path.is_file():
        return jsonify({"ok": False, "error": "Arquivo storyboard.json não encontrado."}), 404

    if edits:
        try:
            sb = json.loads(sb_path.read_text(encoding="utf-8"))
            scenes = sb.get("scenes") or []
            for ed in edits:
                idx = ed.get("index")
                if isinstance(idx, int) and 0 <= idx < len(scenes):
                    if "headline" in ed:
                        scenes[idx]["headline"] = str(ed["headline"]).strip()
                    if "subheadline" in ed and "subheadline" in scenes[idx]:
                        scenes[idx]["subheadline"] = str(ed["subheadline"]).strip()
            sb_path.write_text(json.dumps(sb, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception as exc:
            return jsonify({"ok": False, "error": f"Falha ao salvar edições do roteiro: {exc}"}), 500

    with _job_lock:
        _job["state"] = "running"
        _job["stage"] = "Renderizando vídeo aprovado..."
        _job["percent"] = 38
        _job["started_at"] = time.time()
        _job["finished_at"] = 0.0
        _job["error"] = ""
        _job["log_tail"].append("Roteiro aprovado — iniciando renderização final...")

    worker = threading.Thread(
        target=_run_pipeline_worker,
        args=(input_path, expected_out, work_dir, context_hint, False, True),
        daemon=True,
    )
    worker.start()
    return jsonify({"ok": True})


@app.route("/replan", methods=["POST"])
def replan_storyboard():
    """Regera apenas o roteiro da IA reaproveitando a transcrição em cache (~20s)."""
    with _job_lock:
        if _job["state"] != "review":
            return jsonify({"ok": False, "error": "Nenhum roteiro em revisão."}), 409
        input_path = Path(_job["input_path"])
        work_dir = Path(_job["work_dir"])
        expected_out = OUT_DIR / _job["output_name"]
        context_hint = _job["context_hint"]
        _job["state"] = "running"
        _job["stage"] = "Gerando um novo roteiro com o Diretor de IA..."
        _job["percent"] = 35
        _job["started_at"] = time.time()
        _job["finished_at"] = 0.0
        _job["error"] = ""
        _job["log_tail"].append("Regerando storyboard com Gemini (reaproveitando áudio transcrito)...")

    worker = threading.Thread(
        target=_run_pipeline_worker,
        args=(input_path, expected_out, work_dir, context_hint, True, False),
        daemon=True,
    )
    worker.start()
    return jsonify({"ok": True})


def _safe_output_path(filename: str) -> Path:
    clean = Path(filename).name
    target = (OUT_DIR / clean).resolve()
    if target.parent != OUT_DIR.resolve() or not target.exists():
        abort(404)
    return target


@app.route("/video/<path:filename>")
def stream_video(filename: str):
    target = _safe_output_path(filename)
    return send_file(target, mimetype="video/mp4", conditional=True)


@app.route("/download/<path:filename>")
def download_video(filename: str):
    target = _safe_output_path(filename)
    return send_file(
        target,
        mimetype="video/mp4",
        as_attachment=True,
        download_name=target.name,
    )


@app.route("/cover/<path:filename>")
def serve_cover(filename: str):
    target = _safe_output_path(filename)
    return send_file(target, mimetype="image/jpeg")


@app.route("/download-cover/<path:filename>")
def download_cover(filename: str):
    target = _safe_output_path(filename)
    return send_file(
        target,
        mimetype="image/jpeg",
        as_attachment=True,
        download_name=target.name,
    )


def _slugify(name: str) -> str:
    s = unicodedata.normalize("NFKD", (name or "").strip())
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = re.sub(r"[^a-zA-Z0-9]+", "_", s.lower()).strip("_")
    return s[:64]


def _library_folder(kind: str) -> Path:
    if kind not in ("notas", "perfumes"):
        abort(400)
    folder = LIBRARY_DIR / kind
    folder.mkdir(parents=True, exist_ok=True)
    return folder


@app.route("/api/library")
def list_library():
    result: dict[str, list[dict[str, Any]]] = {"notas": [], "perfumes": []}
    for kind in ("notas", "perfumes"):
        folder = _library_folder(kind)
        items = []
        for p in sorted(folder.iterdir(), key=lambda x: x.name.lower()):
            if not p.is_file() or p.suffix.lower() not in ALLOWED_IMG_EXTS:
                continue
            label = re.sub(r"[_-]+", " ", p.stem).strip().title()
            items.append({
                "kind": kind,
                "slug": p.stem,
                "label": label,
                "filename": p.name,
                "size_kb": max(1, round(p.stat().st_size / 1024)),
                "url": f"/library/{kind}/{p.name}?v={int(p.stat().st_mtime)}",
            })
        result[kind] = items
    return jsonify({"ok": True, **result})


@app.route("/library/<kind>/<path:filename>")
def serve_library_image(kind: str, filename: str):
    folder = _library_folder(kind)
    clean = Path(filename).name
    target = (folder / clean).resolve()
    if target.parent != folder.resolve() or not target.is_file():
        abort(404)
    return send_file(target)


@app.route("/api/library/upload", methods=["POST"])
def upload_library_image():
    kind = (request.form.get("kind") or "notas").strip().lower()
    if kind not in ("notas", "perfumes"):
        return jsonify({"ok": False, "error": "Categoria inválida (use notas ou perfumes)."}), 400

    file = request.files.get("file")
    if not file or not file.filename:
        return jsonify({"ok": False, "error": "Selecione uma imagem JPG, PNG ou WebP."}), 400

    ext = Path(file.filename).suffix.lower()
    if ext not in ALLOWED_IMG_EXTS:
        return jsonify({"ok": False, "error": f"Formato '{ext}' não suportado. Use JPG, PNG ou WebP."}), 400

    raw_name = (request.form.get("name") or Path(file.filename).stem).strip()
    slug = _slugify(raw_name)
    if not slug:
        return jsonify({"ok": False, "error": "Informe um nome válido para o elemento."}), 400

    folder = _library_folder(kind)
    # Remove outras extensoes antigas do mesmo slug para nao haver duplicata
    for old_ext in ALLOWED_IMG_EXTS:
        old_p = folder / f"{slug}{old_ext}"
        if old_p.exists():
            try:
                old_p.unlink()
            except Exception:
                pass

    dest = folder / f"{slug}{ext}"
    try:
        file.save(str(dest))
    except Exception as exc:
        return jsonify({"ok": False, "error": f"Falha ao salvar imagem: {exc}"}), 500

    return jsonify({
        "ok": True,
        "kind": kind,
        "slug": slug,
        "filename": dest.name,
    })


@app.route("/api/library/<kind>/<path:filename>", methods=["DELETE"])
def delete_library_image(kind: str, filename: str):
    folder = _library_folder(kind)
    clean = Path(filename).name
    target = (folder / clean).resolve()
    if target.parent != folder.resolve() or not target.is_file():
        return jsonify({"ok": False, "error": "Arquivo não encontrado."}), 404
    try:
        target.unlink()
    except Exception as exc:
        return jsonify({"ok": False, "error": f"Não foi possível remover: {exc}"}), 500
    return jsonify({"ok": True})


@app.route("/api/library/search")
def search_library_online():
    q = (request.args.get("q") or "").strip()
    kind = (request.args.get("kind") or "notas").strip().lower()
    if not q:
        return jsonify({"ok": False, "error": "Informe um termo de busca."}), 400
    if str(EDITOR_DIR) not in sys.path:
        sys.path.insert(0, str(EDITOR_DIR))
    from asset_resolver import search_online_images

    query = f"{q} perfume bottle" if (kind == "perfumes" and "perfume" not in q.lower() and "bottle" not in q.lower()) else q
    items = search_online_images(query, limit=8)
    return jsonify({"ok": True, "query": query, "results": items})


@app.route("/api/library/select-url", methods=["POST"])
def select_library_url():
    payload = request.get_json(silent=True) or {}
    kind = (payload.get("kind") or "notas").strip().lower()
    name = (payload.get("name") or "").strip()
    img_url = (payload.get("url") or "").strip()
    if kind not in ("notas", "perfumes") or not name or not img_url.startswith(("http://", "https://")):
        return jsonify({"ok": False, "error": "Parâmetros inválidos para salvar imagem."}), 400

    slug = _slugify(name)
    if not slug:
        return jsonify({"ok": False, "error": "Nome inválido."}), 400

    folder = _library_folder(kind)
    for old_ext in ALLOWED_IMG_EXTS:
        old_p = folder / f"{slug}{old_ext}"
        if old_p.exists():
            try:
                old_p.unlink()
            except Exception:
                pass

    dest = folder / f"{slug}.jpg"
    if str(EDITOR_DIR) not in sys.path:
        sys.path.insert(0, str(EDITOR_DIR))
    from asset_resolver import download_and_save_url

    try:
        ok = download_and_save_url(img_url, dest, portrait=(kind == "notas"))
        if not ok:
            return jsonify({"ok": False, "error": "Não foi possível processar essa imagem. Tente outra opção."}), 400
    except Exception as exc:
        return jsonify({"ok": False, "error": f"Falha ao baixar imagem: {exc}"}), 500

    return jsonify({"ok": True, "kind": kind, "slug": slug, "filename": dest.name})


@app.route("/reset", methods=["POST"])
def reset():
    with _job_lock:
        if _job["state"] == "running":
            return jsonify({"ok": False, "error": "Edição em andamento."}), 409
        _cleanup_staging()
        _job["state"] = "idle"
        _job["stage"] = ""
        _job["percent"] = 0
        _job["input_name"] = ""
        _job["input_path"] = ""
        _job["work_dir"] = ""
        _job["context_hint"] = ""
        _job["output_name"] = ""
        _job["cover_name"] = ""
        _job["started_at"] = 0.0
        _job["finished_at"] = 0.0
        _job["error"] = ""
        _job["storyboard_summary"] = None
        _job["instagram_copy"] = None
        _job["log_tail"] = deque(maxlen=60)
    return jsonify({"ok": True})


def _open_browser_later(url: str) -> None:
    time.sleep(0.9)
    try:
        webbrowser.open(url)
    except Exception:
        pass


if __name__ == "__main__":
    url = f"http://{HOST}:{PORT}"
    print(f"Editor PRO — La vie en Parfum rodando em {url}", flush=True)
    if os.environ.get("EDITOR_PRO_NO_BROWSER") != "1":
        threading.Thread(target=_open_browser_later, args=(url,), daemon=True).start()
    app.run(host=HOST, port=PORT, debug=False, threaded=True, use_reloader=False)
