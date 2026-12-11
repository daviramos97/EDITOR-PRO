"""
Editor PRO - Biblioteca Visual de Perfumaria & Resolvedor de Imagens Sob Demanda.

Fluxo escalavel:
1. Detecta notas/elementos citados na transcricao (palavra-por-palavra com timestamps exatos),
   alem de frascos colocados manualmente em 'Biblioteca Visual/perfumes/'.
2. Prioridade maxima para arquivos locais em 'Biblioteca Visual/notas/' e 'Biblioteca Visual/perfumes/'.
3. Se o elemento ainda nao existir localmente, busca automaticamente em alta resolucao:
   - Pexels API (opcional, se existir C:/Users/davir/EditorPRO_Engine/pexels_key.json)
   - Wikimedia Commons API (padrao, 100% gratuita, sem chave de API e sem bloqueio)
4. Normaliza para 512x512 JPG limpo via FFmpeg e salva em cache permanente na pasta local.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import unicodedata
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

EDITOR_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = EDITOR_DIR.parent
CATALOG_PATH = EDITOR_DIR / "perfumaria_catalogo.json"
LIBRARY_ROOT = PROJECT_ROOT / "Biblioteca Visual"
NOTES_DIR = LIBRARY_ROOT / "notas"
PERFUMES_DIR = LIBRARY_ROOT / "perfumes"
PEXELS_KEY_PATH = Path(r"C:\Users\davir\EditorPRO_Engine\pexels_key.json")

IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".webp")
USER_AGENT = "EditorPRO-LaVieEnParfum/2.0 (local-desktop-video-editor)"


def normalize_text(text: str) -> str:
    """Remove acentos, pontuacao e converte para minusculas."""
    s = unicodedata.normalize("NFKD", text or "")
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = re.sub(r"[^a-zA-Z0-9\s]", " ", s).lower()
    return re.sub(r"\s+", " ", s).strip()


def ensure_library_folders() -> tuple[Path, Path]:
    NOTES_DIR.mkdir(parents=True, exist_ok=True)
    PERFUMES_DIR.mkdir(parents=True, exist_ok=True)
    return NOTES_DIR, PERFUMES_DIR


def _find_local_asset(folder: Path, slug: str) -> Path | None:
    if not folder.exists():
        return None
    for ext in IMAGE_EXTS:
        p = folder / f"{slug}{ext}"
        if p.is_file() and p.stat().st_size > 1024:
            return p
    return None


def _load_pexels_key() -> str:
    env_k = os.environ.get("PEXELS_API_KEY", "").strip()
    if env_k:
        return env_k
    if PEXELS_KEY_PATH.is_file():
        try:
            data = json.loads(PEXELS_KEY_PATH.read_text(encoding="utf-8"))
            return str(data.get("api_key") or "").strip()
        except Exception:
            pass
    return ""


def _http_get_json(url: str, headers: dict[str, str] | None = None, timeout: int = 8) -> dict[str, Any]:
    hdrs = {"User-Agent": USER_AGENT}
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, headers=hdrs)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def _download_bytes(url: str, timeout: int = 10) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def _search_pexels_image_url(query: str, api_key: str) -> str | None:
    qs = urllib.parse.urlencode({"query": query, "per_page": 3, "orientation": "square"})
    url = f"https://api.pexels.com/v1/search?{qs}"
    data = _http_get_json(url, headers={"Authorization": api_key}, timeout=8)
    photos = data.get("photos") or []
    for ph in photos:
        src = ph.get("src") or {}
        u = src.get("medium") or src.get("large") or src.get("original")
        if u:
            return str(u)
    return None


def _search_wikipedia_pageimage_url(query: str) -> str | None:
    """Busca a imagem principal curada do artigo da Wikipedia (muito mais precisa que busca livre)."""
    params = urllib.parse.urlencode({
        "action": "query",
        "generator": "search",
        "gsrsearch": query,
        "gsrlimit": "5",
        "prop": "pageimages",
        "piprop": "thumbnail",
        "pithumbsize": "1280",
        "format": "json",
    })
    url = f"https://en.wikipedia.org/w/api.php?{params}"
    data = _http_get_json(url, timeout=8)
    pages = (data.get("query") or {}).get("pages") or {}
    if not pages:
        return None

    bad_tokens = (
        "map", "logo", "icon", "diagram", "structure", "chemical",
        "molecule", "coat_of_arms", "flag", "stamp", "drawing", "illustration", ".svg",
    )
    ranked = sorted(pages.values(), key=lambda p: p.get("index", 999))
    for page in ranked:
        thumb = (page.get("thumbnail") or {}).get("source")
        if not thumb:
            continue
        low = thumb.lower()
        if any(bt in low for bt in bad_tokens):
            continue
        w = int((page.get("thumbnail") or {}).get("width") or 0)
        h = int((page.get("thumbnail") or {}).get("height") or 0)
        if w < 200 or h < 200:
            continue
        if max(w / max(1, h), h / max(1, w)) > 2.4:
            continue
        return str(thumb)
    return None


def _search_wikimedia_image_url(query: str) -> str | None:
    """Busca foto real em alta resolucao na Wikimedia Commons API (sem chave, sem bloqueio)."""
    tokens = query.split()
    candidates = [query]
    if len(tokens) > 2:
        candidates.append(" ".join(tokens[:2]))
        candidates.append(" ".join(tokens[-2:]))
    if len(tokens) > 1:
        candidates.append(tokens[-1])

    seen = set()
    bad_tokens = (
        "map", "logo", "icon", "diagram", "structure", "chemical",
        "molecule", "coat_of_arms", "flag", "stamp", "drawing", "illustration",
    )

    for q in candidates:
        if not q or q in seen:
            continue
        seen.add(q)
        params = urllib.parse.urlencode({
            "action": "query",
            "generator": "search",
            "gsrsearch": f"{q} filetype:bitmap",
            "gsrnamespace": "6",  # File: namespace
            "gsrlimit": "8",
            "prop": "imageinfo",
            "iiprop": "url|mime|size",
            "iiurlwidth": "1280",
            "format": "json",
        })
        url = f"https://commons.wikimedia.org/w/api.php?{params}"
        data = _http_get_json(url, timeout=8)
        pages = (data.get("query") or {}).get("pages") or {}
        if not pages:
            continue

        ranked = sorted(pages.values(), key=lambda p: p.get("index", 999))
        for page in ranked:
            title = (page.get("title") or "").lower()
            if any(bt in title for bt in bad_tokens):
                continue
            infos = page.get("imageinfo") or []
            if not infos:
                continue
            info = infos[0]
            mime = (info.get("mime") or "").lower()
            if mime not in ("image/jpeg", "image/png", "image/webp"):
                continue
            w = int(info.get("width") or 0)
            h = int(info.get("height") or 0)
            if w < 220 or h < 220:
                continue
            ratio = max(w / max(1, h), h / max(1, w))
            if ratio > 2.4:
                continue
            thumb = info.get("thumburl") or info.get("url")
            if thumb:
                return str(thumb)
    return None


def _normalize_to_portrait_jpg(raw_bytes: bytes, dest_jpg: Path, width: int = 1080, height: int = 1920) -> bool:
    """Converte e recorta centralmente para 1080x1920 JPG HD limpo usando FFmpeg (ideal para B-Roll fullscreen)."""
    dest_jpg.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(delete=False, suffix=".img") as tmp:
        tmp.write(raw_bytes)
        tmp_path = Path(tmp.name)
    try:
        cmd = [
            "ffmpeg", "-y",
            "-i", str(tmp_path),
            "-vf", f"scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height}",
            "-frames:v", "1",
            "-q:v", "3",
            str(dest_jpg),
        ]
        res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15)
        return res.returncode == 0 and dest_jpg.is_file() and dest_jpg.stat().st_size > 1024
    except Exception:
        return False
    finally:
        try:
            tmp_path.unlink(missing_ok=True)
        except Exception:
            pass


def resolve_note_image(slug: str, query: str) -> Path | None:
    """Retorna imagem local existente ou baixa e salva em cache permanente."""
    ensure_library_folders()
    existing = _find_local_asset(NOTES_DIR, slug)
    if existing:
        return existing

    dest_jpg = NOTES_DIR / f"{slug}.jpg"
    img_url = None
    source_name = ""

    # 1. Tenta Pexels se o usuario configurou uma chave gratuita
    pexels_key = _load_pexels_key()
    if pexels_key:
        try:
            img_url = _search_pexels_image_url(query, pexels_key)
            if img_url:
                source_name = "Pexels"
        except Exception:
            img_url = None

    # 2. Wikipedia PageImages API (foto principal curada do artigo - gratuita, sem chave)
    if not img_url:
        try:
            img_url = _search_wikipedia_pageimage_url(query)
            if img_url:
                source_name = "Wikipedia"
        except Exception:
            img_url = None

    # 3. Fallback: Wikimedia Commons API (gratuita, sem chave)
    if not img_url:
        try:
            img_url = _search_wikimedia_image_url(query)
            if img_url:
                source_name = "Wikimedia"
        except Exception:
            img_url = None

    if not img_url:
        return None

    try:
        raw = _download_bytes(img_url, timeout=10)
        if _normalize_to_portrait_jpg(raw, dest_jpg, width=1080, height=1920):
            print(f"[BibliotecaVisual] + Baixada HD ({source_name}): {dest_jpg.name}", flush=True)
            return dest_jpg
    except Exception as exc:
        print(f"[BibliotecaVisual] Aviso: falha ao baixar '{slug}': {exc}", flush=True)
    return None


def _build_alias_index() -> tuple[dict[str, dict[str, Any]], int]:
    """Carrega catalogo de notas + arquivos manuais em Biblioteca Visual/perfumes/."""
    ensure_library_folders()
    alias_map: dict[str, dict[str, Any]] = {}
    max_ngram = 1

    # 1. Catalogo oficial de notas
    if CATALOG_PATH.is_file():
        data = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
        for item in data.get("notes", []):
            entry = {
                "slug": item["slug"],
                "label": item["label"],
                "category": item.get("category", "Nota Olfativa"),
                "query": item.get("query", item["label"]),
                "kind": "note",
                "local_path": None,
            }
            for al in item.get("aliases", [item["label"]]):
                norm = normalize_text(al)
                if not norm:
                    continue
                alias_map[norm] = entry
                max_ngram = max(max_ngram, len(norm.split()))

    # 2. Perfumes manuais adicionados pelo usuario em Biblioteca Visual/perfumes/
    if PERFUMES_DIR.exists():
        for p in PERFUMES_DIR.iterdir():
            if not p.is_file() or p.suffix.lower() not in IMAGE_EXTS:
                continue
            pretty = re.sub(r"[_-]+", " ", p.stem).strip()
            norm = normalize_text(pretty)
            if not norm:
                continue
            alias_map[norm] = {
                "slug": p.stem,
                "label": pretty.title(),
                "category": "Perfume",
                "query": pretty,
                "kind": "perfume",
                "local_path": p,
            }
            max_ngram = max(max_ngram, len(norm.split()))

    return alias_map, min(max_ngram, 4)


def detect_and_resolve_popups(
    words: list[dict[str, Any]],
    scenes: list[dict[str, Any]],
    style: dict[str, Any],
    duration: float,
) -> list[dict[str, Any]]:
    """
    Detecta mencoes a elementos de perfumaria na fala e retorna a lista de visual_popups
    pronta para o storyboard, ja com caminhos locais resolvidos e sem sobreposicao.
    """
    cfg = style.get("visual_popups", {})
    if not cfg.get("enabled", True):
        return []
    if not words:
        return []

    popup_dur = float(cfg.get("duration_sec", 2.6))
    min_gap_same = float(cfg.get("min_gap_same_item_sec", 10.0))
    position_mode = str(cfg.get("position", "fullscreen_slow"))
    kb_from = float(cfg.get("ken_burns_from", 1.02))
    kb_to = float(cfg.get("ken_burns_to", 1.12))

    alias_map, max_ngram = _build_alias_index()
    if not alias_map:
        return []

    # Normaliza palavras da transcricao preservando indices e timestamps
    norm_words = [normalize_text(w.get("norm") or w.get("word") or "") for w in words]

    def _scene_at(t: float) -> dict[str, Any] | None:
        for sc in scenes:
            if sc.get("start", 0) <= t < sc.get("end", 0):
                return sc
        return None

    hits: list[dict[str, Any]] = []
    last_seen: dict[str, float] = {}
    i = 0
    n = len(words)
    while i < n:
        matched_entry = None
        matched_len = 0
        for span in range(min(max_ngram, n - i), 0, -1):
            phrase = " ".join(norm_words[i : i + span]).strip()
            if phrase in alias_map:
                matched_entry = alias_map[phrase]
                matched_len = span
                break

        if matched_entry:
            t_start = max(0.0, float(words[i]["start"]) - 0.06)
            slug = matched_entry["slug"]

            # Opcao A: graficos ricos (split) e cenas-chave sempre tem prioridade!
            # No modo fullscreen_slow, o B-Roll entra apenas nas cenas livres (mode=='full' e template 'none'/'generic_full_pill').
            sc = _scene_at(t_start)
            sc_mode = (sc or {}).get("mode", "full")
            tpl = (sc or {}).get("template", "none")
            if position_mode == "fullscreen_slow":
                allowed = (sc_mode == "full") and (tpl in ("none", "generic_full_pill"))
            else:
                allowed = tpl not in ("cta_outro", "notes_showcase")

            if allowed and (t_start - last_seen.get(slug, -999.0) >= min_gap_same):
                img_path = matched_entry["local_path"] or resolve_note_image(slug, matched_entry["query"])
                if img_path and img_path.is_file():
                    sc_end = float((sc or {}).get("end", duration))
                    max_end = min(duration - 0.15, sc_end - 0.04) if position_mode == "fullscreen_slow" else (duration - 0.15)
                    t_end = round(min(max_end, t_start + popup_dur), 3)
                    if t_end - t_start >= 0.70:
                        hits.append({
                            "slug": slug,
                            "label": matched_entry["label"],
                            "category": matched_entry["category"],
                            "kind": matched_entry["kind"],
                            "image_path": str(img_path.resolve()),
                            "display_mode": position_mode,
                            "kb_from": kb_from,
                            "kb_to": kb_to,
                            "start": round(t_start, 3),
                            "end": t_end,
                        })
                        last_seen[slug] = t_start
            i += max(1, matched_len)
        else:
            i += 1

    # No modo fullscreen_slow, agrupa sequencias rapidas de 2-3 notas (gap <= 1.85s) em Triptych/Diptych editorial!
    if position_mode == "fullscreen_slow" and hits:
        cluster_gap = float(cfg.get("triptych_gap_sec", 1.85))
        grouped: list[dict[str, Any]] = []
        idx = 0
        while idx < len(hits):
            cluster = [hits[idx]]
            sc_cur = _scene_at(hits[idx]["start"])
            sc_end_cur = float((sc_cur or {}).get("end", duration))
            j = idx + 1
            while j < len(hits) and len(cluster) < 3:
                gap = hits[j]["start"] - cluster[-1]["start"]
                if gap <= cluster_gap and hits[j]["start"] < sc_end_cur - 0.35:
                    cluster.append(hits[j])
                    j += 1
                else:
                    break

            if len(cluster) >= 2:
                g_start = cluster[0]["start"]
                last_s = cluster[-1]["start"]
                max_end = min(duration - 0.15, sc_end_cur - 0.04)
                g_end = round(min(max_end, max(last_s + 2.25, g_start + 3.0)), 3)
                items = []
                for it in cluster:
                    items.append({
                        "slug": it["slug"],
                        "label": it["label"],
                        "category": it["category"],
                        "image_path": it["image_path"],
                        "reveal_at": round(max(0.0, it["start"] - g_start), 3),
                    })
                grouped.append({
                    "slug": "_".join(it["slug"] for it in cluster),
                    "label": " • ".join(it["label"] for it in cluster),
                    "category": cluster[0]["category"],
                    "kind": "triptych",
                    "display_mode": "triptych_slow",
                    "kb_from": kb_from,
                    "kb_to": round(min(kb_to, 1.11), 2),
                    "start": round(g_start, 3),
                    "end": g_end,
                    "items": items,
                })
            else:
                grouped.append(cluster[0])
            idx = j

        # Garante zero sobreposicao entre blocos consecutivos
        for k in range(len(grouped) - 1):
            nxt_start = grouped[k + 1]["start"]
            if grouped[k]["end"] > nxt_start - 0.08:
                grouped[k]["end"] = round(max(grouped[k]["start"] + 0.9, nxt_start - 0.08), 3)
        hits = [h for h in grouped if (h["end"] - h["start"]) >= 0.70]
    else:
        # Ajusta janelas em sequencias rapidas no modo lateral
        for idx in range(len(hits)):
            if idx + 1 < len(hits):
                next_start = hits[idx + 1]["start"]
                if hits[idx]["end"] > next_start - 0.06:
                    hits[idx]["end"] = round(max(hits[idx]["start"] + 0.55, next_start - 0.06), 3)
            if position_mode == "side_alternating":
                hits[idx]["side"] = "right" if (idx % 2 == 0) else "left"
            else:
                hits[idx]["side"] = "center"

    if hits:
        labels = ", ".join(
            f"Triptych({h['label']})" if h.get("display_mode") == "triptych_slow" else h["label"]
            for h in hits
        )
        print(f"[BibliotecaVisual] {len(hits)} bloco(s) visuais sincronizados: {labels}", flush=True)
    return hits
