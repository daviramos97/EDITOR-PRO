"""Local web interface server for Editor PRO (La vie en Parfum).

Runs on http://127.0.0.1:8765 and orchestrates editor/pipeline.py as an
isolated subprocess without altering any engine logic.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import threading
import time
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
BRAND_DIR = EDITOR_DIR / "assets" / "brand"
PIPELINE_PY = EDITOR_DIR / "pipeline.py"

ALLOWED_EXTS = {".mp4", ".mov", ".m4v", ".mkv", ".avi", ".webm"}
HOST = "127.0.0.1"
PORT = int(os.environ.get("EDITOR_PRO_PORT", "8765"))

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 4 * 1024 * 1024 * 1024  # 4 GB

_job_lock = threading.Lock()
_job: dict[str, Any] = {
    "state": "idle",  # idle | running | done | error
    "stage": "",
    "percent": 0,
    "input_name": "",
    "output_name": "",
    "started_at": 0.0,
    "finished_at": 0.0,
    "error": "",
    "log_tail": deque(maxlen=60),
}


def sanitize_filename(name: str) -> str:
    """Keep accents/spaces readable while stripping unsafe path characters."""
    base = Path(name).name.strip()
    base = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", base)
    return base or "video.mp4"


def unique_destination(directory: Path, filename: str) -> Path:
    """Never overwrite an existing file in Vídeo bruto/; append _2, _3, ..."""
    directory.mkdir(parents=True, exist_ok=True)
    clean = sanitize_filename(filename)
    candidate = directory / clean
    if not candidate.exists():
        return candidate
    stem = candidate.stem
    suffix = candidate.suffix
    idx = 2
    while True:
        alt = directory / f"{stem}_{idx}{suffix}"
        if not alt.exists():
            return alt
        idx += 1


def _parse_progress(line: str, current_pct: int, current_stage: str) -> tuple[int, str]:
    """Map pipeline.py stdout lines to friendly Portuguese stage labels and %."""
    low = line.lower()

    if "[1/5]" in line or "transcri" in low:
        return max(current_pct, 10), "Transcrevendo áudio e removendo pausas..."
    if "speech regions" in low or "palavras transcritas" in low:
        return max(current_pct, 20), "Analisando ritmo de fala e retakes..."
    if "[2/5]" in line or "storyboard" in low or "diretor" in low:
        return max(current_pct, 28), "Planejando cenas e zooms dinâmicos..."
    if "[3/5]" in line or "video_cutter" in low or "cortando vídeo" in low or "montando vídeo base" in low:
        return max(current_pct, 40), "Aplicando cortes secos e zooms estilo Reels..."
    if "[4/5]" in line or "renderizando gráficos" in low or "render_motion" in low:
        return max(current_pct, 52), "Renderizando gráficos, slides e legendas..."
    if "progresso:" in low or "frames" in low:
        m = re.search(r"(\d{1,3})\s*%", line)
        if m:
            render_pct = min(100, max(0, int(m.group(1))))
            mapped = 54 + int(render_pct * 0.34)  # 54% -> 88%
            return max(current_pct, mapped), f"Renderizando vídeo ({render_pct}%)..."
    if "[5/5]" in line or "mixando" in low or "audio_mixer" in low or "lufs" in low:
        return max(current_pct, 92), "Finalizando áudio (-14 LUFS) e exportando..."
    if "vídeo pronto" in low or "concluído" in low or "pipeline concluído" in low:
        return max(current_pct, 98), "Concluindo arquivo final..."

    return current_pct, current_stage


def _cleanup_staging() -> None:
    """Remove previews temporarios antigos para nao ocupar espaco em disco."""
    if not OUT_DIR.exists():
        return
    for p in OUT_DIR.glob("*.mp4"):
        try:
            p.unlink(missing_ok=True)
        except Exception:
            pass


def _run_pipeline_worker(input_path: Path, expected_output: Path) -> None:
    cmd = [
        sys.executable, "-u", str(PIPELINE_PY),
        str(input_path), "--force", "--output-dir", str(OUT_DIR),
    ]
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
                pct, stage = _parse_progress(line, _job["percent"], _job["stage"])
                _job["percent"] = pct
                _job["stage"] = stage

        ret = proc.wait()
        with _job_lock:
            _job["finished_at"] = time.time()
            if ret == 0 and expected_output.exists():
                _job["state"] = "done"
                _job["percent"] = 100
                _job["stage"] = "Vídeo pronto!"
                _job["output_name"] = expected_output.name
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
                "elapsed_sec": round(elapsed, 1),
                "error": _job["error"],
                "log_tail": list(_job["log_tail"]),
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

    with _job_lock:
        _job["state"] = "running"
        _job["stage"] = "Iniciando motor de edição..."
        _job["percent"] = 5
        _job["input_name"] = dest_path.name
        _job["output_name"] = expected_out.name
        _job["started_at"] = time.time()
        _job["finished_at"] = 0.0
        _job["error"] = ""
        _job["log_tail"] = deque(maxlen=60)
        if reused_existing:
            _job["log_tail"].append(f"Reutilizando bruto existente: Vídeo bruto/{dest_path.name} (sem cópia)")
        else:
            _job["log_tail"].append(f"Arquivo salvo em: Vídeo bruto/{dest_path.name}")

    worker = threading.Thread(
        target=_run_pipeline_worker,
        args=(dest_path, expected_out),
        daemon=True,
    )
    worker.start()

    return jsonify(
        {
            "ok": True,
            "input_name": dest_path.name,
            "output_name": expected_out.name,
        }
    )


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
        _job["output_name"] = ""
        _job["started_at"] = 0.0
        _job["finished_at"] = 0.0
        _job["error"] = ""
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
