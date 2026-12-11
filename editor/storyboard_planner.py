"""
Editor PRO - Modulo 3: Gerador Inteligente de Storyboard (Gemini IA + Fallback Local)
+ Chunks de Legenda Palavra-por-Palavra.

100% adaptavel a QUALQUER assunto mantendo o DNA visual oficial do Editor PRO:
- Cards em tela cheia centralizados abaixo do rosto (nunca cobrindo o rosto)
- Cards minimalistas com digitacao analogica real (typing_macbook) + corte sonoro (slash_myth)
- Slides animados limpos e objetivos (sem cabecalhos redundantes)
- Destaques pontuais flutuantes na altura do peito (callouts + accent_hit)
- Fechamento minimalista com Torre branca + botoes Curtir e Seguir acendendo no tempo exato da fala
"""
import json
import os
import re
import time
import urllib.error
import urllib.request
from pathlib import Path

from asset_resolver import detect_and_resolve_popups


GEMINI_KEY_PATH = Path(r"C:\Users\davir\EditorPRO_Engine\gemini_key.json")
DEFAULT_GEMINI_MODELS = [
    "gemini-3.5-flash",
    "gemini-3.5-flash-lite",
    "gemini-flash-latest",
]

VALID_TEMPLATES = {
    "none",
    "hook_impact",
    "brand_badge",
    "myth_bust",
    "science_vapor",
    "comparison_bars",
    "notes_showcase",
    "quote_debunk",
    "checklist_reveal",
    "generic_full_pill",
    "generic_split_card",
    "cta_outro",
}

VALID_SFX = {
    "whoosh",
    "pop",
    "click",
    "thud",
    "slash_myth",
    "typing_macbook",
    "accent_hit",
    "btn_glow",
    "ding",
}

PRESET_GUIDES = {
    "explicativo": (
        "FORMATO ESCOLHIDO: EXPLICATIVO / DESCONSTRUÇÃO DE MITO. "
        "Equilibre ~55% full e ~45% split; abuse de gráficos claros (comparison_bars, science_vapor, checklist_reveal) "
        "e desconstrução visual (myth_bust) para ensinar com autoridade."
    ),
    "review": (
        "FORMATO ESCOLHIDO: REVIEW / RESENHA DE PERFUME. "
        "Priorize momentos limpos (mode: 'full', template: 'none') sempre que notas olfativas ou o nome do perfume forem citados "
        "(para acionar fotos em Triptych / B-Roll HD), use comparison_bars apenas para projeção/fixação/ocasião e evite texto excessivo."
    ),
    "storytelling": (
        "FORMATO ESCOLHIDO: STORYTELLING / CONVERSA ÍNTIMA. "
        "Mantenha ~80% em tela cheia no rosto do apresentador (template: 'none' com zooms dinâmicos Reels + B-Roll cinematográfico nas notas), "
        "usando no máximo 1 ou 2 cards sutis (generic_full_pill) nos clímax da história — zero sobrecarga de gráficos."
    ),
}

EMPHASIS_KEYWORDS = {
    "nao", "existe", "mito", "mentira", "verdade", "segredo", "erro",
    "nunca", "sempre", "gratis", "curtir", "seguir", "resultado",
    "dinheiro", "lucro", "tempo", "qualidade", "perfume", "fixador",
}


def build_caption_chunks(words: list, style: dict) -> list:
    cap_cfg = style.get("captions", {})
    max_words = int(cap_cfg.get("max_words_per_chunk", 3))
    max_chars = int(cap_cfg.get("max_chars_per_chunk", 22))

    chunks = []
    cur = []
    cur_chars = 0

    def flush():
        nonlocal cur, cur_chars
        if not cur:
            return
        chunks.append({
            "start": cur[0]["start"],
            "end": cur[-1]["end"],
            "words": [
                {
                    "word": w["word"],
                    "start": w["start"],
                    "end": w["end"],
                    "emphasis": (w.get("norm", "") in EMPHASIS_KEYWORDS) or len(w.get("norm", "")) >= 9,
                }
                for w in cur
            ],
        })
        cur = []
        cur_chars = 0

    for w in words:
        txt = w["word"]
        gap = (w["start"] - cur[-1]["end"]) if cur else 0.0
        ends_sentence = cur and (cur[-1]["word"].endswith((".", "?", "!", ":")))
        if cur and (
            len(cur) >= max_words
            or cur_chars + len(txt) + 1 > max_chars
            or gap > 0.28
            or ends_sentence
        ):
            flush()
        cur.append(w)
        cur_chars += len(txt) + (1 if len(cur) > 1 else 0)
        if txt.endswith((".", "?", "!")):
            flush()

    flush()
    return chunks


def _extract_sentences(words: list) -> list:
    sents = []
    cur = []
    for w in words:
        cur.append(w)
        if w["word"].endswith((".", "?", "!")) or len(cur) >= 15:
            sents.append({
                "start": cur[0]["start"],
                "end": cur[-1]["end"],
                "text": " ".join(x["word"] for x in cur),
                "words": list(cur),
            })
            cur = []
    if cur:
        sents.append({
            "start": cur[0]["start"],
            "end": cur[-1]["end"],
            "text": " ".join(x["word"] for x in cur),
            "words": list(cur),
        })
    return sents


def _pick_headline_pair(text: str):
    clean = re.sub(r"[.?!,:;\"']", "", text).strip()
    toks = clean.split()
    if len(toks) <= 4:
        return " ".join(toks[:2]), " ".join(toks[2:])
    return " ".join(toks[:4]), " ".join(toks[4:6])


# ==================== GEMINI AI DIRECTOR (100% TOPIC-AGNOSTIC) ====================

def _load_gemini_config() -> tuple[str, list[str]]:
    env_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if env_key:
        return env_key, list(DEFAULT_GEMINI_MODELS)
    if GEMINI_KEY_PATH.is_file():
        try:
            cfg = json.loads(GEMINI_KEY_PATH.read_text(encoding="utf-8"))
            key = str(cfg.get("api_key") or "").strip()
            models = cfg.get("models") or DEFAULT_GEMINI_MODELS
            if key:
                return key, list(models)
        except Exception:
            pass
    return "", list(DEFAULT_GEMINI_MODELS)


def _strip_json_fences(raw_text: str) -> str:
    t = (raw_text or "").strip()
    if t.startswith("```"):
        t = re.sub(r"^```[a-zA-Z0-9]*\s*", "", t)
        t = re.sub(r"\s*```$", "", t)
    m = re.search(r"\{.*\}", t, flags=re.S)
    return m.group(0) if m else t


def _call_gemini_json(prompt: str, api_key: str, models: list[str]) -> tuple[dict | None, str]:
    body = json.dumps({
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": 0.35,
            "responseMimeType": "application/json",
        },
    }).encode("utf-8")

    # Prioriza confiabilidade do Diretor de IA: timeout generoso (60s) + retries em 503/timeout
    for model in models:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
        for attempt in range(1, 4):
            req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
            t0 = time.time()
            try:
                print(f"[Storyboard IA] Consultando Diretor {model} (tentativa {attempt}/3)...", flush=True)
                with urllib.request.urlopen(req, timeout=60) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                cands = data.get("candidates") or []
                parts = ((cands[0].get("content") or {}).get("parts") or []) if cands else []
                txt = "".join(p.get("text", "") for p in parts)
                parsed = json.loads(_strip_json_fences(txt))
                if isinstance(parsed, dict) and parsed.get("scenes"):
                    print(f"[Storyboard IA] Diretor {model} respondeu em {time.time() - t0:.1f}s ({len(parsed['scenes'])} cenas).", flush=True)
                    return parsed, model
                print(f"[Storyboard IA] {model} retornou JSON sem cenas, tentando novamente...", flush=True)
            except urllib.error.HTTPError as he:
                print(f"[Storyboard IA] {model} HTTP {he.code} (tentativa {attempt}/3)...", flush=True)
                if he.code in (400, 401, 403):
                    return None, ""
                if he.code == 404:
                    break
                if attempt < 3:
                    time.sleep(2.0 * attempt)
            except Exception as exc:
                print(f"[Storyboard IA] {model} falhou ({exc}) na tentativa {attempt}/3...", flush=True)
                if attempt < 3:
                    time.sleep(2.0 * attempt)
    return None, ""


_SHORT_CONNECTORS = {
    "DE", "DO", "DA", "DOS", "DAS", "EM", "NO", "NA", "NOS", "NAS",
    "E", "OU", "A", "O", "AS", "OS", "COM", "SEM", "POR", "PRA", "PARA",
}


def _compact_highlight(text: str) -> str:
    """Garante texto de destaque SEMPRE EM CAIXA ALTA com 1-2 palavras (max 3 se houver preposicao)."""
    clean = re.sub(r"\s+", " ", (text or "").strip()).upper()
    if not clean:
        return ""
    toks = clean.split()
    if len(toks) <= 2:
        return " ".join(toks)
    # Permite 3 palavras se a 2a (ou 1a) for preposicao/conector curto (ex: "PODER DO CEDRO", "NÃO EXISTE FIXADOR")
    if len(toks) >= 3 and (toks[1] in _SHORT_CONNECTORS or toks[0] in _SHORT_CONNECTORS):
        return " ".join(toks[:3])
    # Se houver preposicao na 3a posicao, evita cortar deixando preposicao pendurada
    return " ".join(toks[:2])


def _sanitize_ai_storyboard(parsed: dict, words: list, total_dur: float, style: dict) -> dict | None:
    """Validates and normalizes Gemini output so rendering is 100% crash-proof and continuous."""
    # 1) Apply safe Whisper typo corrections to words before building captions
    clean_words = [dict(w) for w in words]
    fixes = parsed.get("word_fixes") or []
    if isinstance(fixes, list):
        for fx in fixes:
            if not isinstance(fx, dict):
                continue
            idx = fx.get("index")
            new_w = str(fx.get("word") or "").strip()
            if isinstance(idx, int) and 0 <= idx < len(clean_words) and new_w and len(new_w) <= 32:
                clean_words[idx]["word"] = new_w

    caption_chunks = build_caption_chunks(clean_words, style)

    # 2) Sanitize scenes & guarantee continuous coverage [0.0 -> total_dur]
    raw_scenes = parsed.get("scenes") or []
    scenes = []
    for sc in raw_scenes:
        if not isinstance(sc, dict):
            continue
        tpl = str(sc.get("template") or "none")
        if tpl not in VALID_TEMPLATES:
            tpl = "generic_full_pill"
        mode = str(sc.get("mode") or "full")
        if mode not in ("full", "split", "overlay"):
            mode = "full"
        if tpl in ("science_vapor", "comparison_bars", "notes_showcase", "generic_split_card"):
            mode = "split"
        elif tpl == "cta_outro":
            mode = "overlay"
        elif tpl in ("hook_impact", "brand_badge", "generic_full_pill", "none"):
            mode = "full"

        st = max(0.0, min(total_dur - 0.1, float(sc.get("start", 0.0))))
        en = max(st + 0.4, min(total_dur, float(sc.get("end", st + 2.5))))
        clean_sc = dict(sc)
        # Flatten if Gemini nested template fields under data/campos/props
        for subk in ("data", "campos", "props", "fields", "params"):
            if isinstance(clean_sc.get(subk), dict):
                sub = clean_sc.pop(subk)
                for k2, v2 in sub.items():
                    clean_sc.setdefault(k2, v2)
        clean_sc["start"] = round(st, 3)
        clean_sc["end"] = round(en, 3)
        clean_sc["template"] = tpl
        clean_sc["mode"] = mode
        if mode == "split":
            clean_sc.setdefault("split_crop_y", 115)
            # Keep split cards sleek & uncluttered by default
            clean_sc.setdefault("eyebrow", "")
        if tpl == "myth_bust":
            clean_sc.setdefault("eyebrow", "")
            clean_sc.setdefault("subheadline", "")
            if clean_sc.get("headline"):
                clean_sc["headline"] = _compact_highlight(str(clean_sc["headline"]))
        elif tpl == "generic_full_pill":
            if clean_sc.get("headline"):
                clean_sc["headline"] = _compact_highlight(str(clean_sc["headline"]))
        elif tpl == "hook_impact":
            # Excecao: o primeiro titulo pode ter mais palavras e subtitulo normalmente (apenas em CAIXA ALTA)
            if clean_sc.get("headline"):
                clean_sc["headline"] = str(clean_sc["headline"]).strip().upper()
        if tpl == "cta_outro":
            clean_sc.setdefault("headline", "Curtiu esse conteúdo?")
            clean_sc.setdefault("like_text", "Curtir")
            clean_sc.setdefault("follow_text", "Seguir")
            if clean_sc.get("like_at") is None or clean_sc.get("follow_at") is None:
                like_at = round((en - st) * 0.42, 3)
                follow_at = round((en - st) * 0.68, 3)
                for w in clean_words:
                    if st <= w["start"] <= en:
                        wn = w.get("norm", "")
                        if "curt" in wn:
                            like_at = round(max(0.15, w["start"] - st), 3)
                        elif "segu" in wn:
                            follow_at = round(max(like_at + 0.25, w["start"] - st), 3)
                clean_sc.setdefault("like_at", like_at)
                clean_sc.setdefault("follow_at", follow_at)
        scenes.append(clean_sc)

    if not scenes:
        return None

    scenes.sort(key=lambda s: s["start"])
    # Stitch seamlessly so there are zero gaps or overlaps
    scenes[0]["start"] = 0.0
    for i in range(1, len(scenes)):
        if scenes[i]["start"] < scenes[i - 1]["start"] + 0.35:
            scenes[i]["start"] = round(scenes[i - 1]["start"] + 0.35, 3)
        scenes[i - 1]["end"] = scenes[i]["start"]
    scenes[-1]["end"] = round(total_dur, 3)
    scenes = [s for s in scenes if (s["end"] - s["start"]) >= 0.30]
    if not scenes:
        return None
    scenes[0]["start"] = 0.0
    scenes[-1]["end"] = round(total_dur, 3)

    # 3) Sanitize floating chest callouts
    callouts = []
    for co in (parsed.get("callouts") or []):
        if not isinstance(co, dict):
            continue
        txt = str(co.get("text") or "").strip()
        if not txt or len(txt) > 36:
            continue
        st = max(0.0, min(total_dur - 0.5, float(co.get("start", 0.0))))
        en = max(st + 0.8, min(total_dur, float(co.get("end", st + 1.5))))
        callouts.append({
            "start": round(st, 3),
            "end": round(en, 3),
            "text": _compact_highlight(txt),
            "y_split": int(co.get("y_split", 1410)),
            "y_full": int(co.get("y_full", 1035)),
            "size": int(co.get("size", 76)),
        })

    # 4) Sanitize SFX cues (replace legacy "ding" with warm "accent_hit" automatically!)
    sfx = []
    for cue in (parsed.get("sfx") or []):
        if not isinstance(cue, dict):
            continue
        name = str(cue.get("name") or "pop").strip().lower()
        if name == "ding":
            name = "accent_hit"
        if name not in VALID_SFX:
            name = "pop"
        t = max(0.0, min(total_dur - 0.05, float(cue.get("time", 0.0))))
        gain = max(0.3, min(1.6, float(cue.get("gain", 1.0))))
        sfx.append({"time": round(t, 3), "name": name, "gain": round(gain, 2)})
    sfx.sort(key=lambda x: x["time"])

    # 5) Sanitize Instagram Copy (caption + hashtags + hook_titles)
    raw_copy = parsed.get("instagram_copy") if isinstance(parsed.get("instagram_copy"), dict) else {}
    ig_copy = {
        "caption": str(raw_copy.get("caption") or "").strip(),
        "hashtags": str(raw_copy.get("hashtags") or "").strip(),
        "hook_titles": [str(x).strip() for x in (raw_copy.get("hook_titles") or []) if str(x).strip()][:3],
    }

    return {
        "duration": round(total_dur, 3),
        "scenes": scenes,
        "callouts": callouts,
        "sfx": sfx,
        "caption_chunks": caption_chunks,
        "instagram_copy": ig_copy,
    }


def generate_ai_storyboard(cut_data: dict, style: dict, context_hint: str = "", preset: str = "explicativo") -> dict | None:
    """
    Uses Gemini Flash to direct a bespoke editorial storyboard tailored to ANY video topic,
    preserving the exact Editor PRO aesthetic standards.
    """
    api_key, models = _load_gemini_config()
    if not api_key:
        return None

    words = cut_data.get("words") or []
    total_dur = float(cut_data.get("cut_duration") or 0.0)
    if not words or total_dur < 1.5:
        return None

    brand = style.get("brand", {})
    brand_name = brand.get("name", "La vie en Parfum")
    speaker = brand.get("speaker", "Davi")

    # Compact indexed word list so Gemini knows exact timestamps AND can fix Whisper typos cleanly
    indexed_words = " ".join(f"[{i}@{w['start']:.2f}s]{w['word']}" for i, w in enumerate(words))
    ctx_block = f"\nCONTEXTO INFORMADO PELO CRIADOR (priorize na grafia de nomes e no foco): {context_hint.strip()}\n" if (context_hint or "").strip() else ""
    preset_key = (preset or "explicativo").strip().lower()
    preset_guide = PRESET_GUIDES.get(preset_key, PRESET_GUIDES["explicativo"])
    preset_block = f"\nDIRETRIZ DE FORMATO ({preset_key.upper()}): {preset_guide}\n"

    prompt = f"""Você é o Diretor de Arte Sênior do Editor PRO (estilo editorial luxo minimalista para Instagram Reels 9:16).
Analise a transcrição palavra por palavra abaixo (formato [índice@tempo_s]palavra) e crie um storyboard 100% ADAPTADO AO ASSUNTO REAL deste vídeo — seja qual for o tema (finanças, negócios, rotina, tecnologia, saúde, produtividade, perfumaria, curiosidades, etc.).

DURAÇÃO TOTAL CORTADA: {total_dur:.3f} segundos.
MARCA / APRESENTADOR (use o selo brand_badge SOMENTE se o falante se apresentar ou citar a marca): {brand_name} / {speaker}.{ctx_block}{preset_block}

TRANSCRIÇÃO COM TIMESTAMPS EXATOS:
{indexed_words}

ESTÉTICA OFICIAL (REGRAS INEGOCIÁVEIS):
- Simplicidade e objetividade de designer: MENOS texto, fontes limpas, ZERO cabeçalhos redundantes (deixe "eyebrow": "" nos slides gráficos e cards minimalistas).
- TEXTOS EM DESTAQUE (myth_bust, generic_full_pill, callouts): SEMPRE EM CAIXA ALTA e ULTRAOBJETIVOS com 1 a 2 palavras (no máximo 3 palavras SOMENTE se houver preposição curta como DE/DO/DA/EM). Exemplos certos: "FIXADOR MÁGICO", "SEM MITOS", "PODER DO CEDRO". Exceção: o primeiro título (hook_impact) pode ter um pouco mais de palavras e subtítulo normalmente.
- Deixe respiros com "template": "none" (1.5s–3.5s) em momentos de transição para o vídeo não ficar entupido de cards.
- Alterne com equilíbrio entre cenas "full" (~55-65%) e "split" (~35-45% nos comparativos/listas/conceitos visuais).
- NUNCA invente conteúdo de outro nicho — extraia 100% do que a pessoa REALMENTE falou.

TEMPLATES VISUAIS DISPONÍVEIS:
1. "hook_impact" (mode: "full", zoom_mode: "push_in", zoom_from: 1.0, zoom_to: 1.08):
   Use nos primeiros 1.2s–2.6s para o gancho de impacto.
   Campos: {{"eyebrow": "", "headline": "2-3 PALAVRAS FORTES", "headline_size": 130, "subheadline": "complemento curto"}}
2. "brand_badge" (mode: "full", zoom_mode: "cut", zoom: 1.10):
   Use APENAS se a pessoa se apresentar ("eu sou o Davi...").
   Campos: {{"title": "{brand_name}", "subtitle": "{speaker}"}}
3. "none" (mode: "full", zoom_mode: "push_in" ou "pull_out" ou "cut"):
   Tela limpa no rosto do apresentador (respiro visual).
4. "myth_bust" (mode: "full"):
   PADRÃO MINIMALISTA DE DIGITAÇÃO + CORTE DO MITO!
   Use quando o falante menciona um mito, erro comum ou falsa promessa e depois desmente.
   - Cena A (enquanto apresenta o termo): {{"eyebrow": "", "headline": "2-3 palavras do mito", "headline_size": 78, "subheadline": "", "typing": true, "typing_start": 0.06, "typing_duration": 1.05, "stamp_at": -1}} + sfx "typing_macbook" (gain 1.4).
   - Cena B (no segundo exato em que desmente, ex "na verdade não existe" / "isso é mentira"): {{"mode": "full", "zoom_mode": "cut", "zoom": 1.15, "eyebrow": "", "headline": "mesmo texto", "headline_size": 78, "subheadline": "", "stamp_text": "MITO", "stamped_immediately": true}} + sfx "slash_myth" (gain 1.45).
5. "generic_full_pill" (mode: "full", zoom_mode: "cut" ou "pull_out"):
   Pílula minimalista centralizada abaixo do rosto com digitação ao vivo (use para frases-chave curtas de 2-4 palavras!).
   Campos: {{"eyebrow": "", "headline": "Frase curta objetiva", "typing": true, "typing_start": 0.08, "typing_duration": 0.90}} + sfx "typing_macbook" (gain 1.25).
6. "comparison_bars" (mode: "split", split_crop_y: 115):
   Excelente para QUALQUER comparação A vs B (ex.: Antes vs Depois, Poupança vs Selic, Erro vs Acerto, Denso vs Leve).
   Campos: {{"eyebrow": "", "left": {{"label": "Opção A", "sub": "detalhe curto", "pct": 88, "badge": "valor/tempo", "reveal_at": 0.35}}, "right": {{"label": "Opção B", "sub": "detalhe curto", "pct": 26, "badge": "valor/tempo", "reveal_at": 2.5}}}}
   (reveal_at é em segundos RELATIVOS ao start da cena, sincronizado com a fala!)
7. "notes_showcase" (mode: "split", split_crop_y: 115):
   Card de 2 COLUNAS ANIMADAS — use para listas conceituais de 2 grupos (ex.: "O que funciona" vs "O que atrapalha", "Vantagens" vs "Riscos").
   ATENÇÃO PERFUMARIA: quando o falante estiver citando NOTAS/INGREDIENTES DE PERFUME (ex.: couro, cedro, vetiver, bergamota, baunilha, oud), PREFIRA usar mode: "full" com template: "none" nesse trecho para que o motor exiba automaticamente fotos editoriais em Triptych / B-Roll Fullscreen Slow! Reserve gráficos split para ciência (science_vapor), números/comparações (comparison_bars) e passos (checklist_reveal).
   Campos: {{"eyebrow": "", "strong_label": "Grupo Positivo/Forte", "light_label": "Grupo Leve/Fraco", "strong_items": [{{"name": "Item 1", "reveal_at": 0.4}}], "light_items": [{{"name": "Item A", "reveal_at": 3.5}}]}}
8. "checklist_reveal" (mode: "full" ou "split"):
   Use quando o falante lista 2 ou 3 passos, motivos ou dicas em sequência.
   Campos: {{"eyebrow": "", "items": [{{"title": "Passo curto", "sub": "opcional", "reveal_at": 0.3}}]}}
9. "quote_debunk" (mode: "full"):
   Use quando o falante cita uma frase famosa de vendedor/clichê e desmente.
   Campos: {{"eyebrow": "", "quote": "“Frase citada”", "stamp_text": "MITO", "stamp_at": 1.8}}
10. "generic_split_card" (mode: "split", split_crop_y: 115):
   Card limpo em tela dividida para um conceito central único.
   Campos: {{"eyebrow": "", "headline": "Conceito curto", "accent_word": "destaque", "subheadline": "1 linha objetiva"}}
11. "science_vapor" (mode: "split", split_crop_y: 115):
   Use APENAS se o vídeo falar especificamente de evaporação/moléculas/pressão de vapor na pele.
12. "cta_outro" (mode: "overlay", zoom: 1.0):
   Use no fechamento quando pedir para curtir/seguir/comentar.
   Campos: {{"headline": "Curtiu esse conteúdo?", "like_text": "Curtir", "follow_text": "Seguir", "like_at": <segundos relativos até a palavra curtir>, "follow_at": <segundos relativos até a palavra seguir>}}
   Coloque sfx "btn_glow" (gain 1.25) nos timestamps exatos de curtir e seguir!

ARTIFÍCIO EXTRA — "callouts" (Destaques flutuantes puros na altura do peito):
- Sempre que o falante disser um NÚMERO impactante ou expressão muito marcante (ex.: "400 horas", "R$ 10 mil", "3x mais", "80%", "Zero custo"), adicione 1 a 3 entradas em "callouts" (duração 1.3s–1.7s, texto curto de 1–3 palavras) + sfx "accent_hit" (gain 1.2) no mesmo instante!

BIBLIOTECA DE SFX PERMITIDOS:
- "typing_macbook": digitação real de teclado MacBook (use em cards com typing: true)
- "slash_myth": corte agudo + impacto (use no momento exato do carimbo MITO)
- "accent_hit": destaque quente/editorial (use em callouts de números/insights)
- "btn_glow": clique luminoso (use nos botões Curtir e Seguir do cta_outro)
- "whoosh": transição suave para tela dividida
- "pop": entrada de itens positivos / selo / pílula
- "click": entrada de itens secundários / passos
- "thud": impacto grave no gancho inicial (0.04s)

Retorne APENAS JSON válido (todas as propriedades da cena DEVEM ficar diretamente no objeto da cena, SEM aninhar em "data" ou "campos"):
{{
  "word_fixes": [{{"index": 12, "word": "PalavraCorrigida"}}],
  "scenes": [
    {{"start": 0.0, "end": 2.1, "mode": "full", "zoom_mode": "push_in", "zoom_from": 1.0, "zoom_to": 1.08, "template": "hook_impact", "eyebrow": "", "headline": "TITULO CURTO", "headline_size": 130, "subheadline": "complemento"}},
    {{"start": 2.1, "end": 5.2, "mode": "full", "zoom_mode": "push_in", "zoom_from": 1.0, "zoom_to": 1.06, "template": "myth_bust", "eyebrow": "", "headline": "Texto do Mito", "headline_size": 78, "subheadline": "", "typing": true, "typing_start": 0.06, "typing_duration": 1.05, "stamp_at": -1}}
  ],
  "callouts": [{{"start": 10.5, "end": 12.0, "text": "R$ 10 mil"}}],
  "sfx": [{{"time": 0.04, "name": "thud", "gain": 1.15}}],
  "instagram_copy": {{
    "caption": "Legenda editorial de 3 a 5 linhas no tom sofisticado da marca La vie en Parfum resumindo o vídeo + pergunta de engajamento no final.",
    "hashtags": "#lavieenparfum #perfumaria #perfumes #dicasdeperfume",
    "hook_titles": ["Título curto de capa 1", "Título curto de capa 2", "Título curto de capa 3"]
  }}
}}"""

    print("[Storyboard IA] Planejando roteiro visual sob medida com Gemini...")
    parsed, used_model = _call_gemini_json(prompt, api_key, models)
    if not parsed:
        print("[Storyboard IA] Indisponivel no momento — usando gerador local automatico.")
        return None

    sb = _sanitize_ai_storyboard(parsed, words, total_dur, style)
    if sb:
        print(
            f"[Storyboard IA] Pronto via {used_model}: "
            f"{len(sb['scenes'])} cenas, {len(sb['callouts'])} callouts, {len(sb['sfx'])} SFX."
        )
    return sb


# ==================== LOCAL OFFLINE FALLBACK ====================

def generate_auto_storyboard(cut_data: dict, style: dict) -> dict:
    """
    Fallback 100% offline caso a chave Gemini nao esteja disponivel ou falte internet.
    """
    words = cut_data["words"]
    total_dur = float(cut_data["cut_duration"])
    brand = style.get("brand", {})
    brand_name = brand.get("name", "La vie en Parfum")
    speaker = brand.get("speaker", "Davi")

    caption_chunks = build_caption_chunks(words, style)
    sents = _extract_sentences(words)

    scenes = []
    sfx = []

    if not sents:
        return {
            "duration": total_dur,
            "scenes": [{"start": 0.0, "end": total_dur, "mode": "full", "template": "none", "zoom": 1.0}],
            "callouts": [],
            "sfx": [],
            "caption_chunks": caption_chunks,
        }

    beats = []
    cur_start = 0.0
    cur_text_parts = []
    cur_words = []

    for idx, s in enumerate(sents):
        if idx == 0:
            end_t = min(total_dur, max(2.0, s["end"] + 0.08))
            beats.append({"start": 0.0, "end": end_t, "text": s["text"], "words": s["words"], "role": "hook"})
            cur_start = end_t
            continue

        if not cur_words:
            cur_start = s["start"]
        cur_text_parts.append(s["text"])
        cur_words.extend(s["words"])
        beat_dur = s["end"] - cur_start
        is_last = idx == len(sents) - 1

        if beat_dur >= 4.0 or is_last:
            text_all = " ".join(cur_text_parts)
            low = text_all.lower()
            role = "body"
            if is_last and any(k in low for k in ["curtir", "seguir", "comenta", "salva", "pagina", "página", "perfil"]):
                role = "cta"
            elif any(k in low for k in ["mito", "mentira", "não existe", "nao existe", "erro"]):
                role = "myth"
            elif any(k in low for k in ["sou o ", "eu sou", "la vie", "parfum"]):
                role = "intro"
            beats.append({
                "start": cur_start,
                "end": total_dur if is_last else s["end"],
                "text": text_all,
                "words": list(cur_words),
                "role": role,
            })
            cur_text_parts = []
            cur_words = []

    for i in range(len(beats)):
        beats[i]["start"] = 0.0 if i == 0 else beats[i - 1]["end"]
        if i == len(beats) - 1:
            beats[i]["end"] = total_dur

    full_zoom_patterns = [
        {"zoom_mode": "push_in", "zoom_from": 1.00, "zoom_to": 1.08},
        {"zoom_mode": "cut", "zoom": 1.12},
        {"zoom_mode": "pull_out", "zoom_from": 1.08, "zoom_to": 1.00},
        {"zoom_mode": "cut", "zoom": 1.00},
    ]
    body_idx = 0

    for b in beats:
        role = b["role"]
        t0, t1 = round(b["start"], 3), round(b["end"], 3)
        head, accent = _pick_headline_pair(b["text"])

        if role == "hook":
            hook_words = re.sub(r"[.?!,:]", "", b["text"]).split()
            scenes.append({
                "start": t0, "end": t1,
                "mode": "full",
                "zoom_mode": "push_in", "zoom_from": 1.00, "zoom_to": 1.08,
                "template": "hook_impact",
                "eyebrow": "",
                "headline": " ".join(hook_words[:2]).upper(),
                "subheadline": " ".join(hook_words[2:]),
            })
            sfx.append({"time": t0 + 0.04, "name": "thud", "gain": 1.12})

        elif role == "intro":
            scenes.append({
                "start": t0, "end": t1,
                "mode": "full",
                "zoom_mode": "cut", "zoom": 1.10,
                "template": "brand_badge",
                "title": brand_name,
                "subtitle": brand.get("badge_subtitle", speaker),
            })
            sfx.append({"time": t0 + 0.05, "name": "pop", "gain": 0.9})

        elif role == "myth":
            # No modo offline, nunca carimbar saudacoes ("fala galera", "eu sou") como MITO!
            low_txt = b["text"].lower()
            is_greeting = any(g in low_txt for g in ("fala galera", "oi pessoal", "ola pessoal", "eu sou", "meu nome"))
            if is_greeting:
                scenes.append({
                    "start": t0, "end": t1,
                    "mode": "full",
                    "zoom_mode": "push_in", "zoom_from": 1.00, "zoom_to": 1.08,
                    "template": "brand_badge",
                    "title": brand_name,
                    "subtitle": brand.get("badge_subtitle", speaker),
                })
                sfx.append({"time": t0 + 0.05, "name": "pop", "gain": 0.85})
            else:
                scenes.append({
                    "start": t0, "end": t1,
                    "mode": "full",
                    "zoom_mode": "cut", "zoom": 1.14,
                    "template": "none",
                })

        elif role == "cta":
            like_at = round((t1 - t0) * 0.42, 3)
            follow_at = round((t1 - t0) * 0.68, 3)
            for w in b.get("words", []):
                if "curt" in w.get("norm", ""):
                    like_at = round(max(0.15, w["start"] - t0), 3)
                elif "segu" in w.get("norm", ""):
                    follow_at = round(max(like_at + 0.25, w["start"] - t0), 3)
            scenes.append({
                "start": t0, "end": t1,
                "mode": "overlay", "zoom": 1.0,
                "template": "cta_outro",
                "headline": "Curtiu esse conteúdo?",
                "like_text": "Curtir",
                "follow_text": "Seguir",
                "like_at": like_at,
                "follow_at": follow_at,
            })
            sfx.append({"time": round(t0 + like_at, 3), "name": "btn_glow", "gain": 1.25})
            sfx.append({"time": round(t0 + follow_at, 3), "name": "btn_glow", "gain": 1.30})

        else:
            use_split = (body_idx % 3 == 1)
            if use_split:
                scenes.append({
                    "start": t0, "end": t1,
                    "mode": "split", "split_crop_y": 115,
                    "template": "generic_split_card",
                    "eyebrow": "",
                    "headline": head,
                    "accent_word": accent,
                    "subheadline": b["text"][:90],
                })
                sfx.append({"time": t0 + 0.03, "name": "whoosh", "gain": 0.85})
            else:
                zcfg = full_zoom_patterns[body_idx % len(full_zoom_patterns)]
                sc = {
                    "start": t0, "end": t1,
                    "mode": "full",
                    "template": "generic_full_pill",
                    "eyebrow": "",
                    "headline": head,
                    "typing": True,
                    "typing_duration": 0.90,
                }
                sc.update(zcfg)
                scenes.append(sc)
                sfx.append({"time": t0 + 0.08, "name": "typing_macbook", "gain": 1.2})
            body_idx += 1

    return {
        "duration": total_dur,
        "scenes": scenes,
        "callouts": [],
        "sfx": sfx,
        "caption_chunks": caption_chunks,
    }


def load_or_create_storyboard(
    cut_data: dict,
    style: dict,
    work_dir: Path,
    context_hint: str = "",
    ignore_custom: bool = False,
    preset: str = "explicativo",
) -> dict:
    custom_path = work_dir / "storyboard_custom.json"
    out_path = work_dir / "storyboard.json"
    if custom_path.exists() and not ignore_custom and not context_hint.strip():
        print(f"[Storyboard] Usando storyboard personalizado: {custom_path}")
        sb = json.loads(custom_path.read_text(encoding="utf-8"))
        if "caption_chunks" not in sb:
            sb["caption_chunks"] = build_caption_chunks(cut_data["words"], style)
        out_path.write_text(json.dumps(sb, ensure_ascii=False, indent=2), encoding="utf-8")
        return sb

    # 1) Try Gemini AI Director (100% topic-agnostic!)
    sb = generate_ai_storyboard(cut_data, style, context_hint=context_hint, preset=preset)
    # 2) Graceful offline fallback
    if not sb:
        print("[Storyboard] Gerando storyboard local baseado na Folha de Estilo...")
        sb = generate_auto_storyboard(cut_data, style)

    # 3) Pop-ups visuais automaticos de elementos da perfumaria (Biblioteca Visual)
    pop_cfg = style.get("visual_popups", {})
    if pop_cfg.get("enabled", True) and "visual_popups" not in sb:
        popups = detect_and_resolve_popups(
            words=cut_data.get("words", []),
            scenes=sb.get("scenes", []),
            style=style,
            duration=float(sb.get("duration", cut_data.get("cut_duration", 0.0))),
        )
        sb["visual_popups"] = popups
        sfx_name = pop_cfg.get("sfx", "pop")
        sfx_gain = float(pop_cfg.get("sfx_gain", 0.45))
        if sfx_name in VALID_SFX and popups:
            sb.setdefault("sfx", [])
            for p in popups:
                sb["sfx"].append({"time": round(p["start"] + 0.02, 3), "name": sfx_name, "gain": sfx_gain})

    out_path.write_text(json.dumps(sb, ensure_ascii=False, indent=2), encoding="utf-8")
    return sb
