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
PERFUMES_CATALOG_PATH = EDITOR_DIR / "perfumes_catalogo.json"
LIBRARY_ROOT = PROJECT_ROOT / "Biblioteca Visual"
NOTES_DIR = LIBRARY_ROOT / "notas"
PERFUMES_DIR = LIBRARY_ROOT / "perfumes"
VIDEOS_DIR = LIBRARY_ROOT / "videos"
PEXELS_KEY_PATH = Path(r"C:\Users\davir\EditorPRO_Engine\pexels_key.json")
PIXABAY_KEY_PATH = Path(r"C:\Users\davir\EditorPRO_Engine\pixabay_key.json")
GOOGLE_SEARCH_KEY_PATH = Path(r"C:\Users\davir\EditorPRO_Engine\google_search_key.json")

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
    VIDEOS_DIR.mkdir(parents=True, exist_ok=True)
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


def _load_pixabay_key() -> str:
    env_k = os.environ.get("PIXABAY_API_KEY", "").strip()
    if env_k:
        return env_k
    if PIXABAY_KEY_PATH.is_file():
        try:
            data = json.loads(PIXABAY_KEY_PATH.read_text(encoding="utf-8"))
            return str(data.get("api_key") or "").strip()
        except Exception:
            pass
    return ""


def _load_google_search_config() -> tuple[str, str]:
    env_k = os.environ.get("GOOGLE_SEARCH_API_KEY", "").strip()
    env_cx = os.environ.get("GOOGLE_SEARCH_CX", "").strip()
    if env_k and env_cx:
        return env_k, env_cx
    if GOOGLE_SEARCH_KEY_PATH.is_file():
        try:
            data = json.loads(GOOGLE_SEARCH_KEY_PATH.read_text(encoding="utf-8"))
            k = str(data.get("api_key") or "").strip()
            cx = str(data.get("cx") or "").strip()
            if k and cx:
                return k, cx
        except Exception:
            pass
    return "", ""


def _search_google_images(query: str, api_key: str, cx: str, limit: int = 8) -> list[dict[str, str]]:
    """Busca oficial no Google Imagens via Google Custom Search JSON API (100 buscas/dia gratis)."""
    params = urllib.parse.urlencode({
        "key": api_key,
        "cx": cx,
        "q": query,
        "searchType": "image",
        "num": str(min(10, max(1, limit))),
        "safe": "active",
        "imgSize": "large",
    })
    url = f"https://www.googleapis.com/customsearch/v1?{params}"
    data = _http_get_json(url, timeout=8)
    out: list[dict[str, str]] = []
    for item in data.get("items") or []:
        link = item.get("link")
        if not link:
            continue
        thumb = ((item.get("image") or {}).get("thumbnailLink")) or link
        out.append({
            "url": str(link),
            "thumb": str(thumb),
            "title": str(item.get("title") or query)[:60],
            "source": "Google",
        })
        if len(out) >= limit:
            break
    return out


def _search_pixabay_video_url(query: str, api_key: str) -> str | None:
    """Busca video B-Roll real em HD na Pixabay Videos API verificando relevancia real nas tags."""
    generic_words = {
        "wood", "bark", "texture", "fruit", "citrus", "root", "leaves", "flower", "flowers",
        "resin", "pieces", "close", "up", "fresh", "dried", "green", "red", "white", "dark",
        "bottle", "perfume", "oil", "branch", "plant", "herb", "spice", "beans", "pods", "nuts",
    }
    tokens = [t for t in re.sub(r"[^a-zA-Z\s]", " ", query).split() if len(t) >= 3]
    key_tokens = [t.lower() for t in tokens if t.lower() not in generic_words]
    if not key_tokens:
        key_tokens = [t.lower() for t in tokens[:2]]

    candidates = []
    if len(key_tokens) >= 2:
        candidates.append(" ".join(key_tokens[:2]))
    if key_tokens:
        candidates.append(key_tokens[0])
    if len(key_tokens) >= 2:
        candidates.append(key_tokens[-1])

    seen = set()
    for q in candidates:
        if not q or q in seen:
            continue
        seen.add(q)
        params = urllib.parse.urlencode({
            "key": api_key,
            "q": q[:95],
            "video_type": "film",
            "safesearch": "true",
            "per_page": "6",
        })
        url = f"https://pixabay.com/api/videos/?{params}"
        try:
            data = _http_get_json(url, timeout=8)
        except Exception:
            continue
        for hit in data.get("hits") or []:
            tags_low = (hit.get("tags") or "").lower()
            # Exige que pelo menos 1 palavra-chave real da nota esteja nas tags do video!
            if key_tokens and not any(kt in tags_low for kt in key_tokens):
                continue
            vids = hit.get("videos") or {}
            for tier in ("medium", "small", "large"):
                info = vids.get(tier) or {}
                u = info.get("url")
                if u:
                    return str(u)
    return None


def resolve_note_video(slug: str, query: str) -> Path | None:
    """Retorna video B-Roll local em Biblioteca Visual/videos/ ou baixa da Pixabay e normaliza para 1080x1920@24fps."""
    ensure_library_folders()
    dest_mp4 = VIDEOS_DIR / f"{slug}.mp4"
    if dest_mp4.is_file() and dest_mp4.stat().st_size > 20_000:
        return dest_mp4

    px_key = _load_pixabay_key()
    if not px_key:
        return None

    vid_url = _search_pixabay_video_url(query, px_key)
    if not vid_url:
        return None

    tmp_path = None
    try:
        raw = _download_bytes(vid_url, timeout=20)
        with tempfile.NamedTemporaryFile(delete=False, suffix=".mp4") as tmp:
            tmp.write(raw)
            tmp_path = Path(tmp.name)

        # Normaliza para 1080x1920 @ 24fps, max 5.0s, sem audio (-an), contraste editorial
        cmd = [
            "ffmpeg", "-y",
            "-i", str(tmp_path),
            "-t", "5.0",
            "-vf", "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,fps=24,eq=contrast=1.05:brightness=-0.04:saturation=1.06",
            "-c:v", "libx264", "-preset", "fast", "-crf", "20", "-pix_fmt", "yuv420p",
            "-an",
            str(dest_mp4),
        ]
        res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=45)
        if res.returncode == 0 and dest_mp4.is_file() and dest_mp4.stat().st_size > 20_000:
            print(f"[BibliotecaVisual] + Video B-Roll HD (Pixabay): videos/{dest_mp4.name}", flush=True)
            return dest_mp4
    except Exception as exc:
        print(f"[BibliotecaVisual] Aviso video B-Roll '{slug}': {exc}", flush=True)
    finally:
        if tmp_path:
            try:
                tmp_path.unlink(missing_ok=True)
            except Exception:
                pass
    return None


def _search_pixabay_images(query: str, api_key: str, limit: int = 8, vertical: bool = False) -> list[dict[str, str]]:
    """Busca fotos editoriais HD gratuitas na Pixabay API."""
    params = urllib.parse.urlencode({
        "key": api_key,
        "q": query[:95],
        "image_type": "photo",
        "orientation": "vertical" if vertical else "all",
        "safesearch": "true",
        "per_page": str(min(20, max(3, limit + 2))),
    })
    url = f"https://pixabay.com/api/?{params}"
    data = _http_get_json(url, timeout=8)
    out: list[dict[str, str]] = []
    for hit in data.get("hits") or []:
        img_u = hit.get("largeImageURL") or hit.get("webformatURL")
        thumb_u = hit.get("webformatURL") or hit.get("previewURL") or img_u
        if not img_u:
            continue
        out.append({
            "url": str(img_u),
            "thumb": str(thumb_u),
            "title": str(hit.get("tags") or query)[:60],
            "source": "Pixabay",
        })
        if len(out) >= limit:
            break
    return out



def resolve_note_video(slug: str, query: str) -> Path | None:
    """Retorna video B-Roll local em Biblioteca Visual/videos/ ou baixa da Pixabay e normaliza para 1080x1920@24fps."""
    ensure_library_folders()
    dest_mp4 = VIDEOS_DIR / f"{slug}.mp4"
    if dest_mp4.is_file() and dest_mp4.stat().st_size > 20_000:
        return dest_mp4

    px_key = _load_pixabay_key()
    if not px_key:
        return None

    vid_url = _search_pixabay_video_url(query, px_key)
    if not vid_url:
        return None

    tmp_path = None
    try:
        raw = _download_bytes(vid_url, timeout=20)
        with tempfile.NamedTemporaryFile(delete=False, suffix=".mp4") as tmp:
            tmp.write(raw)
            tmp_path = Path(tmp.name)

        # Normaliza para 1080x1920 @ 24fps, max 5.0s, sem audio (-an), contraste editorial
        cmd = [
            "ffmpeg", "-y",
            "-i", str(tmp_path),
            "-t", "5.0",
            "-vf", "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,fps=24,eq=contrast=1.05:brightness=-0.04:saturation=1.06",
            "-c:v", "libx264", "-preset", "fast", "-crf", "20", "-pix_fmt", "yuv420p",
            "-an",
            str(dest_mp4),
        ]
        res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=45)
        if res.returncode == 0 and dest_mp4.is_file() and dest_mp4.stat().st_size > 20_000:
            print(f"[BibliotecaVisual] + Video B-Roll HD (Pixabay): videos/{dest_mp4.name}", flush=True)
            return dest_mp4
    except Exception as exc:
        print(f"[BibliotecaVisual] Aviso video B-Roll '{slug}': {exc}", flush=True)
    finally:
        if tmp_path:
            try:
                tmp_path.unlink(missing_ok=True)
            except Exception:
                pass
    return None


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


def _search_openverse_images(query: str, limit: int = 8) -> list[dict[str, str]]:
    """Busca fotos reais na Openverse API (gratuita, sem chave, sem CAPTCHA)."""
    params = urllib.parse.urlencode({
        "q": query,
        "page_size": str(min(12, limit + 4)),
        "mature": "false",
    })
    url = f"https://api.openverse.org/v1/images/?{params}"
    data = _http_get_json(url, timeout=8)
    out: list[dict[str, str]] = []
    for item in data.get("results") or []:
        img_u = item.get("url")
        thumb_u = item.get("thumbnail") or img_u
        if not img_u:
            continue
        w = int(item.get("width") or 0)
        h = int(item.get("height") or 0)
        if w and h and (w < 220 or h < 220):
            continue
        out.append({
            "url": str(img_u),
            "thumb": str(thumb_u),
            "title": str(item.get("title") or query)[:60],
            "source": "Openverse",
        })
        if len(out) >= limit:
            break
    return out



def resolve_note_video(slug: str, query: str) -> Path | None:
    """Retorna video B-Roll local em Biblioteca Visual/videos/ ou baixa da Pixabay e normaliza para 1080x1920@24fps."""
    ensure_library_folders()
    dest_mp4 = VIDEOS_DIR / f"{slug}.mp4"
    if dest_mp4.is_file() and dest_mp4.stat().st_size > 20_000:
        return dest_mp4

    px_key = _load_pixabay_key()
    if not px_key:
        return None

    vid_url = _search_pixabay_video_url(query, px_key)
    if not vid_url:
        return None

    tmp_path = None
    try:
        raw = _download_bytes(vid_url, timeout=20)
        with tempfile.NamedTemporaryFile(delete=False, suffix=".mp4") as tmp:
            tmp.write(raw)
            tmp_path = Path(tmp.name)

        # Normaliza para 1080x1920 @ 24fps, max 5.0s, sem audio (-an), contraste editorial
        cmd = [
            "ffmpeg", "-y",
            "-i", str(tmp_path),
            "-t", "5.0",
            "-vf", "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,fps=24,eq=contrast=1.05:brightness=-0.04:saturation=1.06",
            "-c:v", "libx264", "-preset", "fast", "-crf", "20", "-pix_fmt", "yuv420p",
            "-an",
            str(dest_mp4),
        ]
        res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=45)
        if res.returncode == 0 and dest_mp4.is_file() and dest_mp4.stat().st_size > 20_000:
            print(f"[BibliotecaVisual] + Video B-Roll HD (Pixabay): videos/{dest_mp4.name}", flush=True)
            return dest_mp4
    except Exception as exc:
        print(f"[BibliotecaVisual] Aviso video B-Roll '{slug}': {exc}", flush=True)
    finally:
        if tmp_path:
            try:
                tmp_path.unlink(missing_ok=True)
            except Exception:
                pass
    return None


def search_online_images(query: str, limit: int = 8) -> list[dict[str, str]]:
    """Retorna multiplas opcoes de fotos reais (Google Imagens -> Pixabay -> Wikipedia/Openverse/Wikimedia)."""
    results: list[dict[str, str]] = []
    seen_urls: set[str] = set()

    def _add(url: str, thumb: str, title: str, source: str):
        if not url or url in seen_urls or len(results) >= limit:
            return
        seen_urls.add(url)
        results.append({"url": url, "thumb": thumb or url, "title": title[:60], "source": source})

    # 0A. Google Imagens Oficial (se configurado)
    g_key, g_cx = _load_google_search_config()
    if g_key and g_cx:
        try:
            for it in _search_google_images(query, g_key, g_cx, limit=limit):
                _add(it["url"], it["thumb"], it["title"], it["source"])
        except Exception:
            pass

    # 0B. Pixabay HD (se configurado)
    if len(results) < limit:
        px_key = _load_pixabay_key()
        if px_key:
            try:
                for it in _search_pixabay_images(query, px_key, limit=limit - len(results)):
                    _add(it["url"], it["thumb"], it["title"], it["source"])
            except Exception:
                pass

    # 1. Wikipedia PageImage (curada)
    if len(results) < limit:
        try:
            wp = _search_wikipedia_pageimage_url(query)
            if wp:
                _add(wp, wp, query, "Wikipedia")
        except Exception:
            pass

    # 2. Openverse (fotos reais variadas, sem chave)
    try:
        for it in _search_openverse_images(query, limit=limit):
            _add(it["url"], it["thumb"], it["title"], it["source"])
    except Exception:
        pass

    # 3. Wikimedia Commons (multiplos resultados - tenta query cheia e depois versao mais ampla)
    if len(results) < limit:
        wm_queries = [query]
        short_q = re.sub(r"\b(perfume|bottle|fragrance)\b", "", query, flags=re.I).strip()
        if short_q and short_q.lower() != query.lower():
            wm_queries.append(short_q)
        toks = short_q.split() if short_q else query.split()
        if len(toks) > 1:
            wm_queries.append(toks[-1])

        bad = ("map", "logo", "icon", "diagram", "structure", "chemical", "molecule", "flag", "stamp", "drawing")
        for wq in wm_queries:
            if len(results) >= limit:
                break
            try:
                params = urllib.parse.urlencode({
                    "action": "query",
                    "generator": "search",
                    "gsrsearch": f"{wq} filetype:bitmap",
                    "gsrnamespace": "6",
                    "gsrlimit": "10",
                    "prop": "imageinfo",
                    "iiprop": "url|mime|size",
                    "iiurlwidth": "800",
                    "format": "json",
                })
                data = _http_get_json(f"https://commons.wikimedia.org/w/api.php?{params}", timeout=8)
                pages = (data.get("query") or {}).get("pages") or {}
                for page in sorted(pages.values(), key=lambda p: p.get("index", 999)):
                    title = (page.get("title") or "").replace("File:", "")
                    if any(b in title.lower() for b in bad):
                        continue
                    infos = page.get("imageinfo") or []
                    if not infos:
                        continue
                    info = infos[0]
                    if (info.get("mime") or "").lower() not in ("image/jpeg", "image/png", "image/webp"):
                        continue
                    w, h = int(info.get("width") or 0), int(info.get("height") or 0)
                    if w < 220 or h < 220:
                        continue
                    u = str(info.get("thumburl") or info.get("url") or "")
                    _add(u, u, title, "Wikimedia")
            except Exception:
                pass

    return results


def download_and_save_url(url: str, dest_jpg: Path, portrait: bool = True) -> bool:
    """Baixa uma imagem de URL escolhida pelo usuario e normaliza via FFmpeg."""
    raw = _download_bytes(url, timeout=12)
    if portrait:
        return _normalize_to_portrait_jpg(raw, dest_jpg, width=1080, height=1920)
    return _normalize_to_portrait_jpg(raw, dest_jpg, width=640, height=640)


def resolve_note_image(slug: str, query: str, kind: str = "note") -> Path | None:
    """Retorna imagem local existente ou baixa e salva em cache permanente em Biblioteca Visual/.
    - Perfumes: usa Google Imagens oficial (se configurado) -> salva em Biblioteca Visual/perfumes/.
    - Notas: usa Pixabay -> Google Imagens -> Pexels -> Wikipedia -> Openverse -> Wikimedia.
    """
    ensure_library_folders()
    target_dir = PERFUMES_DIR if kind == "perfume" else NOTES_DIR
    existing = _find_local_asset(target_dir, slug)
    if existing:
        return existing

    dest_jpg = target_dir / f"{slug}.jpg"
    img_url = None
    source_name = ""

    g_key, g_cx = _load_google_search_config()
    px_key = _load_pixabay_key()

    # Perfumes comerciais: SOMENTE Google Imagens oficial (nunca foto aleatoria da Wikipedia!)
    if kind == "perfume":
        if not (g_key and g_cx):
            return None
        try:
            g_hits = _search_google_images(query, g_key, g_cx, limit=3)
            for gh in g_hits:
                try:
                    raw = _download_bytes(gh["url"], timeout=10)
                    if _normalize_to_portrait_jpg(raw, dest_jpg, width=640, height=640):
                        print(f"[BibliotecaVisual] + Baixada (Google): perfumes/{dest_jpg.name}", flush=True)
                        return dest_jpg
                except Exception:
                    continue
        except Exception as exc:
            print(f"[BibliotecaVisual] Aviso Google perfume '{slug}': {exc}", flush=True)
        return None

    # Notas olfativas: 1) Pixabay HD (editorial, limpa) -> 2) Google Imagens -> 3) Pexels -> 4) Wikipedia/Openverse/Wikimedia
    if px_key and not img_url:
        try:
            px_hits = _search_pixabay_images(query, px_key, limit=2, vertical=True)
            if not px_hits:
                px_hits = _search_pixabay_images(query, px_key, limit=2, vertical=False)
            if px_hits:
                img_url = px_hits[0]["url"]
                source_name = "Pixabay"
        except Exception:
            img_url = None

    if g_key and g_cx and not img_url:
        try:
            g_hits = _search_google_images(query, g_key, g_cx, limit=2)
            if g_hits:
                img_url = g_hits[0]["url"]
                source_name = "Google"
        except Exception:
            img_url = None

    # 1. Tenta Pexels se o usuario configurou uma chave gratuita
    pexels_key = _load_pexels_key()
    if pexels_key:
        try:
            img_url = _search_pexels_image_url(query, pexels_key)
            if img_url:
                source_name = "Pexels"
        except Exception:
            img_url = None

    # 2. Wikipedia PageImages API (foto principal curada do artigo)
    if not img_url:
        try:
            img_url = _search_wikipedia_pageimage_url(query)
            if img_url:
                source_name = "Wikipedia"
        except Exception:
            img_url = None

    # 3. Openverse API (otimo para frascos de perfume e ingredientes)
    if not img_url:
        try:
            ov = _search_openverse_images(query, limit=2)
            if ov:
                img_url = ov[0]["url"]
                source_name = "Openverse"
        except Exception:
            img_url = None

    # 4. Fallback: Wikimedia Commons API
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
        w, h = (640, 640) if kind == "perfume" else (1080, 1920)
        if _normalize_to_portrait_jpg(raw, dest_jpg, width=w, height=h):
            print(f"[BibliotecaVisual] + Baixada ({source_name}): {target_dir.name}/{dest_jpg.name}", flush=True)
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

    # 2. Catalogo oficial de grandes perfumes designer (masculinos e femininos)
    if PERFUMES_CATALOG_PATH.is_file():
        pdata = json.loads(PERFUMES_CATALOG_PATH.read_text(encoding="utf-8"))
        for item in pdata.get("perfumes", []):
            entry = {
                "slug": item["slug"],
                "label": str(item["label"]).upper(),
                "category": item.get("brand", "PERFUME").upper(),
                "query": item.get("query", f"{item['label']} perfume bottle"),
                "kind": "perfume",
                "local_path": None,
            }
            for al in item.get("aliases", [item["label"]]):
                norm = normalize_text(al)
                if not norm:
                    continue
                alias_map[norm] = entry
                max_ngram = max(max_ngram, len(norm.split()))

    # 3. Perfumes manuais adicionados pelo usuario em Biblioteca Visual/perfumes/ (prioridade maxima!)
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
                "label": pretty.upper(),
                "category": "PERFUME",
                "query": pretty,
                "kind": "perfume",
                "local_path": p,
            }
            max_ngram = max(max_ngram, len(norm.split()))

    return alias_map, min(max_ngram, 5)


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

            # Perfumes designer: sempre aparecem em card lateral (direita/esquerda) por 2.0s com nome em CAIXA ALTA!
            # Notas olfativas: respeitam graficos split e entram em fullscreen_slow / Triptych nas cenas livres.
            sc = _scene_at(t_start)
            sc_mode = (sc or {}).get("mode", "full")
            tpl = (sc or {}).get("template", "none")
            is_perfume = matched_entry["kind"] == "perfume"
            item_display_mode = "side_alternating" if is_perfume else position_mode
            item_dur = 2.0 if is_perfume else popup_dur

            if is_perfume:
                allowed = tpl != "cta_outro"
            elif position_mode == "fullscreen_slow":
                allowed = (sc_mode == "full") and (tpl in ("none", "generic_full_pill"))
            else:
                allowed = tpl not in ("cta_outro", "notes_showcase")

            if allowed and (t_start - last_seen.get(slug, -999.0) >= min_gap_same):
                img_path = matched_entry["local_path"] or resolve_note_image(slug, matched_entry["query"], kind=matched_entry["kind"])
                if img_path and img_path.is_file():
                    sc_end = float((sc or {}).get("end", duration))
                    max_end = min(duration - 0.15, sc_end - 0.04) if item_display_mode == "fullscreen_slow" else (duration - 0.15)
                    t_end = round(min(max_end, t_start + item_dur), 3)
                    if t_end - t_start >= 0.70:
                        hits.append({
                            "slug": slug,
                            "label": str(matched_entry["label"]).upper(),
                            "category": matched_entry["category"],
                            "kind": matched_entry["kind"],
                            "image_path": str(img_path.resolve()),
                            "display_mode": item_display_mode,
                            "kb_from": kb_from,
                            "kb_to": kb_to,
                            "start": round(t_start, 3),
                            "end": t_end,
                        })
                        last_seen[slug] = t_start
            i += max(1, matched_len)
        else:
            i += 1

    # No modo fullscreen_slow, agrupa sequencias rapidas de 2-3 NOTAS (gap <= 1.85s) em Triptych/Diptych editorial!
    # Perfumes (kind == 'perfume') ficam sempre em card lateral alternando direita/esquerda por 2.0s.
    if position_mode == "fullscreen_slow" and hits:
        cluster_gap = float(cfg.get("triptych_gap_sec", 1.85))
        grouped: list[dict[str, Any]] = []
        perfume_idx = 0
        idx = 0
        while idx < len(hits):
            if hits[idx].get("kind") == "perfume":
                pf = dict(hits[idx])
                pf["side"] = "right" if (perfume_idx % 2 == 0) else "left"
                perfume_idx += 1
                grouped.append(pf)
                idx += 1
                continue

            cluster = [hits[idx]]
            sc_cur = _scene_at(hits[idx]["start"])
            sc_end_cur = float((sc_cur or {}).get("end", duration))
            j = idx + 1
            while j < len(hits) and len(cluster) < 3 and hits[j].get("kind") != "perfume":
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
                single = dict(cluster[0])
                # Para notas individuais em tela cheia, tenta promover para Video B-Roll real do Pixabay!
                if single.get("kind") == "note" and single.get("display_mode") == "fullscreen_slow":
                    q_vid = alias_map.get(normalize_text(single["label"]), {}).get("query", single["label"])
                    vid_p = resolve_note_video(single["slug"], q_vid)
                    if vid_p and vid_p.is_file():
                        single["display_mode"] = "broll_video"
                        single["video_path"] = str(vid_p.resolve())
                grouped.append(single)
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
