# Folha de Estilo — La vie en Parfum (Editor PRO v2.0)

Identidade visual, sonora e de ritmo oficial para todos os Reels da **La vie en Parfum**, construída com equilíbrio, sofisticação e dinâmica estilo Reels.

---

## 1. Paleta Oficial (Uso Suave e Equilibrado)
- **Creme Editorial (`#F4EDE5`)**: textos suaves, destaques de legenda, selos da marca e contrastes limpos.
- **Bordô Assinatura (`#870812` / brilho `#C22937`)**: acento principal em detalhes pontuais (barras de destaque, selos de mito/alerta, botão CTA, ponto de eyebrow).
- **Cinza Ardósia (`#647781`)**: subtítulos, metadados e barras secundárias (ex.: notas leves/voláteis).
- **Preto Obsidian (`#0B0A0B`) & Branco (`#FFFFFF`)**: base limpa para cards escuros e legendas de altíssima leitura.

## 2. Ativos da Marca (`editor/assets/brand/`)
- `torre.png` — ícone oficial da Torre Eiffel (usado em badges e assinatura visual).
- `logo_oficial.png` — logo completo **La vie en Parfum** (usado no CTA / fechamento).
- `logo_animacao.mp4` — vinheta animada da marca (disponível para uso pontual quando desejado).

## 3. Dinâmica de Planos, Cards Minimalistas e Zooms (Estilo Reels)
- **Cards em Tela Cheia centralizados abaixo do rosto**: quando a tela não está dividida (`full`), todos os cards, títulos e selos ficam centralizados na altura do tronco (`top: 53–55%`), deixando o rosto sempre 100% livre no terço superior.
- **Objetividade editorial & Digitação analógica**: cards minimalistas usam apenas a frase-chave em fonte grande se desenrolando letra por letra com som real de teclado MacBook (`typing_macbook`), seguido de corte/carimbo sonoro (`slash_myth`) quando desmentem um mito. Slides gráficos em tela dividida evitam cabeçalhos redundantes e priorizam tipografia limpa e legível.
- **Destaques pontuais flutuantes (`callouts`)**: números ou termos de impacto (ex.: `"400 horas"`) podem aparecer brevemente por `1.2–1.8s` em texto branco limpo (um pouco maior que a legenda, sem caixa) sempre na **altura do peito** (evitando o rosto tanto em tela cheia quanto em tela dividida), somando ao artifício da digitação.
- **Fechamento CTA minimalista**: apenas a **Torre Eiffel branca** (sem fundo branco) + dois botões independentes (**`Curtir`** e **`Seguir`**) que acendem em bordô luminoso com efeito sonoro (`btn_glow`) no instante exato em que cada palavra é falada.
- **Zooms dinâmicos na Tela Cheia**: mistura natural de **recorte (jump-cut in/out)** em viradas/frases de impacto (`1.00x ↔ 1.12x ↔ 1.16x`) com **aproximação/afastamento suave** (`push_in` / `pull_out`) durante explicações.
- **Tela Dividida com zoom mínimo (`1.00x`)**: janela arredondada mais alta (`1008×1125px`) mantendo 100% da largura original do vídeo sem aproximar demais do rosto e sem falhas nas bordas.

## 4. Ritmo, Velocidade, Legendas e Áudio
- **Velocidade padrão (`1.3x`)**: acelera fala e vídeo mantendo o tom natural da voz (sem distorcer o timbre), sincronizando automaticamente legendas, animações e SFX.
- **Cortes rápidos**: pausas maiores que `0.18s`, hesitações e tomadas com *"corta"* removidas automaticamente.
- **Legendas sérias e sofisticadas**: fonte `Inter` ExtraBold em **CAIXA ALTA**, sem caixa/retângulo e sem pular — letras brancas com contorno preto limpo nas palavras inativas, e **contorno + brilho bordô (`#870812` / `#C22937`) diretamente nas letras** da palavra falada no momento (blocos curtos de até 4 palavras em 1–2 linhas).
- **Áudio masterizado `-14 LUFS`** + trilha ambiente sutil + efeitos sonoros (`typing_macbook`, `slash_myth`, `thud`, `whoosh`, `pop`, `click`, `ding`).
