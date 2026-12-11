# Editor PRO — La vie en Parfum (Editor Automático de Reels v2.0)

Pipeline local de edição automática para Instagram Reels (`1080×1920`, `24fps`, `1,3x`, áudio masterizado `-14 LUFS`) com direção de arte por IA (Gemini Flash) + fallback offline.

## Como usar nos próximos vídeos

### Opção A — Pela Interface (Recomendado)
1. Dê dois cliques em **`ABRIR EDITOR.bat`** (abre a interface *La vie en Parfum* no seu navegador).
2. Arraste ou selecione o vídeo bruto que você quer editar e clique em **Editar vídeo**.
3. Acompanhe o progresso por etapas, assista ao preview e clique em **Baixar vídeo pronto** (ele também fica salvo automaticamente em `Vídeo pronto/`).

### Opção B — Direto pelas pastas
1. **Grave normal** (com pausas e erros — se errar uma frase, basta falar *"corta"* e repetir).
2. **Jogue o vídeo bruto** dentro da pasta `Vídeo bruto/`.
3. **Dê dois cliques em `EDITAR.bat`** (ou peça no chat: *"edita o vídeo novo / go!"*).

O vídeo pronto para subir no Instagram aparece automaticamente em **`Vídeo pronto/<nome>_PRONTO.mp4`**.

---

## O que o Editor PRO faz automaticamente
- **Corte Inteligente + Velocidade `1,3x`**: remove pausas maiores que `0.18s`, hesitações e tomadas com *"corta"* / *"errei"*, acelerando para `1,3x` mantendo o timbre natural da voz (`atempo=1.3`).
- **Diretor de Arte com IA (Gemini Flash + Fallback Offline)**: adapta o storyboard a **qualquer assunto**, corrigindo eventuais erros de transcrição e escolhendo automaticamente respiros visuais, cards, comparativos, listas e destaques numéricos (*callouts*).
- **Estética Minimalista *La vie en Parfum***:
  - Cards em tela cheia centralizados na altura do tronco (`top: 53–55%`, rosto sempre livre).
  - Digitação analógica letra por letra com som real de teclado MacBook (`typing_macbook`) + corte/carimbo sonoro (`slash_myth`) para mitos.
  - Destaques flutuantes puros na altura do peito (`callouts` + `accent_hit`).
  - Tela dividida com zoom mínimo (`1.00x`) nos slides gráficos e mistura de zooms dinâmicos estilo Reels (`push_in`, `pull_out` e recorte `cut`) na tela cheia.
  - Fechamento CTA minimalista com **Torre Eiffel branca** e botões independentes **`Curtir`** e **`Seguir`** acendendo com som (`btn_glow`) no instante exato em que cada palavra é falada.
- **Legendas Sofisticadas (`Inter`)**: sem pular/saltar — a palavra falada acende suavemente com borda bordô (`#C22937`) na zona segura do Instagram.
- **Áudio de Estúdio (`-14 LUFS`)**: limpeza de ruído, EQ vocal, compressão, trilha ambiente discreta e biblioteca de SFX em `editor/assets/sfx/`.
- **Biblioteca Visual de Perfumaria (`Biblioteca Visual/`)**: sempre que você cita uma nota olfativa (ex.: *cedro*, *vetiver*, *couro*, *bergamota*, *baunilha*, etc.) ou um perfume presente em `Biblioteca Visual/perfumes/`, um pop-up elegante com foto + legenda aparece automaticamente no canto superior (alternando esquerda/direita). Na primeira vez que uma nota é citada, a foto é baixada automaticamente em alta resolução e salva em `Biblioteca Visual/notas/` para reuso instantâneo e offline. Você pode substituir qualquer foto manualmente a qualquer momento.

## Estrutura do Projeto
- `EDITAR.bat` — atalho de um clique para processar novos vídeos em `Vídeo bruto/`.
- `editor/estilo.json` & `editor/ESTILO.md` — folha de estilo, paleta (`#F4EDE5`, `#870812`, `#647781`), velocidade e configurações (incluindo chave liga/desliga de `virtual_background`).
- `editor/pipeline.py` — orquestrador principal.
- `editor/transcribe_and_cut.py` — Faster-Whisper + corte híbrido por energia RMS + remoção de regravações.
- `editor/storyboard_planner.py` — Diretor de Arte Gemini Flash + fallback offline.
- `editor/video_cutter.py` — cortes, velocidade `1,3x`, zooms Reels e enquadramento `full`/`split`/`overlay`.
- `editor/background_studio.py` — módulo opcional de cenário virtual (RVM ONNX, desativado por padrão).
- `editor/stage_template.html` & `editor/render_motion.py` — motor HTML5/CSS/SVG em Chrome Headless com cache inteligente de frames.
- `editor/audio_mixer.py` & `editor/sfx_generator.py` — masterização `-14 LUFS`, trilha ambiente e SFX.

## Personalização rápida
- Reprocessar um vídeo que já existe em `Vídeo pronto/`: rode `EDITAR.bat --force`.
- Chave da API Gemini (opcional para o Diretor de Arte IA): lida de `C:\Users\davir\EditorPRO_Engine\gemini_key.json` ou variável de ambiente `GEMINI_API_KEY` (nunca versionada no Git).
