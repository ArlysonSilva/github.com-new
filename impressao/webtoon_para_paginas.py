"""Converte capítulos de webtoon (tiras longas) em páginas A5 de 2 colunas para impressão.

Uso:
    python webtoon_para_paginas.py <pasta do volume ou do capítulo> [--saida PASTA] [--pdf]
                                   [--coluna-mm 55] [--colunas 2]

Como funciona:
- Junta as tiras de cada capítulo numa faixa só.
- Só corta em FAIXAS VAZIAS (linhas de cor uniforme entre os quadros): nenhuma fala
  ou imagem é cortada ao meio.
- Os trechos entre faixas vazias são distribuídos em colunas (lê-se a coluna da
  esquerda de cima para baixo, depois a da direita), como num jornal.
- Espaços vazios muito longos entre quadros são encurtados (economiza papel).
- Trecho sem nenhuma faixa vazia e mais alto que a coluna: é REDUZIDO para caber
  inteiro (nunca cortado).
- Imagens que não são tiras (capa, créditos) viram uma página própria.
- Cada capítulo começa numa página nova. Os arquivos originais não são alterados.
"""
import argparse
import os
import re
import sys

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageOps

Image.MAX_IMAGE_PIXELS = None

BG = (255, 255, 255)
SHARPEN = True    # realce leve de bordas (letras mais definidas na impressão)
GRAY = False      # saída em tons de cinza com contraste reforçado (impressora laser P&B)


def set_dpi(dpi, margin_mm=8.0, gutter_mm=4.0):
    """Define a resolução de saída (600 dpi preserva todo o detalhe da tira de 750 px)."""
    global DPI, MM, PAGE_W, PAGE_H, MARGIN, GUTTER, CONTENT_W, CONTENT_H
    DPI = dpi
    MM = DPI / 25.4
    PAGE_W = round(148 * MM)  # A5
    PAGE_H = round(210 * MM)
    MARGIN = round(margin_mm * MM)
    GUTTER = round(gutter_mm * MM)
    CONTENT_W = PAGE_W - 2 * MARGIN
    CONTENT_H = PAGE_H - 2 * MARGIN


set_dpi(600)

BLANK_STD = 5.0   # linha "vazia": cor praticamente uniforme na largura toda
MIN_RUN = 2       # nº mínimo de linhas vazias seguidas para valer como ponto de corte
GAP_MAX = 60      # espaço vazio máximo mantido entre trechos (px da imagem original)
FILL_MIN = 0.75   # só procura um ponto de quebra "bonito" com a coluna ao menos tão cheia
PACK_SHRINK = 1.0 # aceita reduzir a coluna até este fator para caber mais um trecho


def natural_key(s):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", s)]


def list_images(folder):
    exts = (".jpg", ".jpeg", ".png", ".webp")
    return sorted((f for f in os.listdir(folder) if f.lower().endswith(exts)), key=natural_key)


def load_chapter(folder):
    """Itens em ordem: ('strip', np.ndarray RGB) ou ('page', Image)."""
    items, parts, width = [], [], None

    def flush():
        nonlocal parts
        if parts:
            items.append(("strip", np.concatenate(parts, axis=0)))
            parts = []

    for name in list_images(folder):
        im = Image.open(os.path.join(folder, name)).convert("RGB")
        w, h = im.size
        if h < 1.6 * w:
            flush()
            items.append(("page", im))
            continue
        width = width or w
        if w != width:
            im = im.resize((width, round(h * width / w)), Image.LANCZOS)
        parts.append(np.asarray(im))
    flush()
    return items


def segments(arr):
    """Divide a tira em trechos de conteúdo separados por faixas vazias.

    Retorna [(inicio, fim, espaco_antes)], onde espaco_antes é o tamanho da faixa
    vazia original logo acima do trecho.
    """
    gray = arr.astype(np.float32).mean(axis=2)
    blank = gray.std(axis=1) < BLANK_STD
    h = len(blank)
    # faixas vazias "de verdade" (longas o bastante)
    runs, y = [], 0
    while y < h:
        if blank[y]:
            s = y
            while y < h and blank[y]:
                y += 1
            if y - s >= MIN_RUN or s == 0 or y == h:
                runs.append((s, y))
        else:
            y += 1
    out, prev_end, gap = [], 0, 0
    for s, e in runs:
        if s > prev_end:
            out.append((prev_end, s, gap))
        gap = e - s
        prev_end = e
    if prev_end < h:
        out.append((prev_end, h, gap))
    return out


def split_tall(arr, segs, col_h_src, max_shrink=0.6, piece_shrink=0.8):
    """Trecho sem faixa vazia muito mais alto que a coluna (ex.: fundo escuro com
    textura) ficaria minúsculo. Só nesses casos (redução abaixo de max_shrink)
    corta na linha MAIS LISA (fundo entre quadros), aceitando que cada pedaço
    seja reduzido até piece_shrink. Trechos menores seguem só reduzidos."""
    out = []
    limit = col_h_src / max_shrink
    piece = col_h_src / piece_shrink
    for s, e, g in segs:
        if e - s <= limit:
            out.append((s, e, g))
            continue
        cur, gap = s, g
        while e - cur > piece:
            a, b = cur + int(0.7 * col_h_src), min(e, cur + int(piece))
            gray = arr[a:b].astype(np.float32).mean(axis=2)
            # faixa de tons na linha (ignora ruído/textura fina) + mudança entre linhas
            p2, p98 = np.percentile(gray, [2, 98], axis=1)
            rough = (p98 - p2) + gray.std(axis=1) + np.abs(np.diff(gray, axis=0, append=gray[-1:])).mean(axis=1)
            rough = np.maximum.accumulate(np.lib.stride_tricks.sliding_window_view(
                np.pad(rough, 10, mode="edge"), 21), axis=1)[:, -1]  # pior linha em +-10
            cut = a + int(np.argmin(rough))
            out.append((cur, cut, gap))
            cur, gap = cut, 0
        out.append((cur, e, gap))
    return out


def layout_columns(segs, col_h_src, first_h_src=None, first_n=0):
    """Distribui os trechos em colunas. Retorna lista de colunas; cada coluna é
    uma lista de (inicio, fim, espaco_antes_mantido).

    Quando a coluna enche, volta até o MAIOR espaço vazio dentro do último quarto
    dela e quebra ali (corte entre cenas, não numa divisa fina entre quadros)."""
    cols, i, n = [], 0, len(segs)
    full_h = col_h_src
    while i < n:
        col_h_src = first_h_src if (first_h_src and len(cols) < first_n) else full_h
        used, j = 0, i
        fits = []  # (j_fim_exclusivo, altura_usada)
        while j < n:
            s, e, gap = segs[j]
            g = min(gap, GAP_MAX) if j > i else 0
            if j > i and used + g + (e - s) > col_h_src / PACK_SHRINK:
                break
            used += g + (e - s)
            j += 1
            fits.append((j, used))
        end = j
        if end < n and len(fits) > 1:
            # candidatos: quebrar antes do trecho k (k = fim), com coluna >= 75% cheia;
            # escolhe o de maior espaço vazio original antes do próximo trecho
            cands = [(segs[k][2], k) for k, u in fits if u >= FILL_MIN * col_h_src and k < n]
            if cands:
                end = max(cands)[1]
        cols.append([(s, e, (min(g, GAP_MAX) if k > i else 0))
                     for k, (s, e, g) in enumerate(segs[i:end], start=i)])
        i = end
    return cols


def render_column(arr, col, col_w, col_h):
    """Desenha uma coluna (imagem col_w × até col_h) a partir dos trechos."""
    scale = col_w / arr.shape[1]
    total_src = sum(e - s + g for s, e, g in col)
    # trecho único maior que a coluna: reduz tudo para caber (sem cortar)
    fit = min(1.0, col_h / (total_src * scale))
    pieces = []
    for s, e, g in col:
        im = Image.fromarray(arr[s:e])
        w = max(1, round(col_w * fit))
        h = max(1, round((e - s) * scale * fit))
        pieces.append((round(g * scale * fit), im.resize((w, h), Image.LANCZOS)))
    height = sum(g + p.height for g, p in pieces)
    out = Image.new("RGB", (col_w, min(col_h, height)), BG)
    y = 0
    for g, p in pieces:
        y += g
        out.paste(p, ((col_w - p.width) // 2, y))
        y += p.height
    return out, fit


HEADER_MM = 11  # faixa do título "Capítulo N" na 1ª página do capítulo


def chapter_title(name):
    m = re.match(r"(?i)cap(?:[ií]tulo)?\.?\s*([\d.]+)", name)
    return f"Capítulo {m.group(1)}" if m else name


def draw_header(page, title):
    from PIL import ImageFont
    draw = ImageDraw.Draw(page)
    h = round(HEADER_MM * MM)
    try:
        font = ImageFont.truetype("arialbd.ttf", round(5 * MM))
    except OSError:
        font = ImageFont.load_default()
    tb = draw.textbbox((0, 0), title, font=font)
    tw, th = tb[2] - tb[0], tb[3] - tb[1]
    ty = MARGIN + (h - round(3 * MM) - th) // 2 - tb[1]
    draw.text(((PAGE_W - tw) // 2, ty), title, fill=(30, 30, 30), font=font)
    ly = MARGIN + h - round(2.5 * MM)
    draw.line([(MARGIN, ly), (PAGE_W - MARGIN, ly)], fill=(120, 120, 120), width=max(2, round(0.3 * MM)))


def compose_page(columns, col_w, n_cols, title=None):
    page = Image.new("RGB", (PAGE_W, PAGE_H), BG)
    top = MARGIN
    if title:
        draw_header(page, title)
        top = MARGIN + round(HEADER_MM * MM)
    gutter = GUTTER
    block_w = n_cols * col_w + (n_cols - 1) * gutter
    x0 = (PAGE_W - block_w) // 2
    draw = ImageDraw.Draw(page)
    for i, col in enumerate(columns):
        x = x0 + i * (col_w + gutter)
        page.paste(col, (x, top))
        if i > 0:  # fio fino separando as colunas
            lx = x - gutter // 2
            draw.line([(lx, top), (lx, PAGE_H - MARGIN)], fill=(200, 200, 200), width=2)
    return page


def fit_page(im):
    page = Image.new("RGB", (PAGE_W, PAGE_H), BG)
    f = min(CONTENT_W / im.width, CONTENT_H / im.height)
    r = im.resize((round(im.width * f), round(im.height * f)), Image.LANCZOS)
    page.paste(r, ((PAGE_W - r.width) // 2, (PAGE_H - r.height) // 2))
    return page


def finish(page):
    """Nitidez e (opcional) cinza para impressão."""
    if GRAY:
        page = ImageOps.autocontrast(page.convert("L"), cutoff=0.5)
    if SHARPEN:
        page = page.filter(ImageFilter.UnsharpMask(radius=1.2, percent=70, threshold=2))
    return page


def save_page(page, path):
    # subsampling=0: sem compressão de cor (4:2:0 borra a borda das letras)
    page.save(path, "JPEG", quality=95, subsampling=0, dpi=(DPI, DPI))


def convert_chapter(src, dst, col_w, n_cols, stats, title=None):
    os.makedirs(dst, exist_ok=True)
    pages = []
    header_h = round(HEADER_MM * MM) if title else 0
    for kind, data in load_chapter(src):
        if kind == "page":
            pages.append(fit_page(data))
            continue
        scale = col_w / data.shape[1]
        col_h_src = CONTENT_H / scale
        first_h = (CONTENT_H - header_h) / scale if header_h else None
        cols = layout_columns(split_tall(data, segments(data), col_h_src), col_h_src,
                              first_h, n_cols)
        rendered = []
        for k, c in enumerate(cols):
            h = CONTENT_H - header_h if (header_h and k < n_cols) else CONTENT_H
            img, fit = render_column(data, c, col_w, h)
            if fit < 1:
                stats["reduzidos"].append(round(fit, 2))
            rendered.append(img)
        for i in range(0, len(rendered), n_cols):
            t = title if (header_h and i == 0) else None
            pages.append(compose_page(rendered[i:i + n_cols], col_w, n_cols, t))
        header_h = 0  # título só na primeira página do capítulo
    for i, p in enumerate(pages, 1):
        save_page(finish(p), os.path.join(dst, f"{i:03d}.jpg"))
    return len(pages)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("origem", help="pasta do volume (com subpastas 'Cap N') ou de um capítulo")
    ap.add_argument("--saida", help="pasta de saída (padrão: '<origem> - A5 impressao')")
    ap.add_argument("--pdf", action="store_true", help="gera também um PDF com todas as páginas")
    ap.add_argument("--coluna-mm", type=float, default=55, help="largura de cada coluna em mm (0 = a maior que cabe na página)")
    ap.add_argument("--colunas", type=int, default=2)
    ap.add_argument("--margem-mm", type=float, default=8.0, help="margem da página (a gráfica não imprime ~5 mm)")
    ap.add_argument("--vao-mm", type=float, default=4.0, help="espaço entre colunas")
    ap.add_argument("--encher", type=float, default=0.75, help="coluna mínima cheia antes de quebrar (0-1)")
    ap.add_argument("--apertar", type=float, default=1.0, help="redução máxima aceita para caber mais um trecho (ex.: 0.92)")
    ap.add_argument("--titulos", action="store_true", help="escreve 'Capítulo N' no início de cada capítulo")
    ap.add_argument("--dpi", type=int, default=600, help="resolução de saída (padrão 600)")
    ap.add_argument("--sem-nitidez", action="store_true", help="não aplica realce de bordas")
    ap.add_argument("--cinza", action="store_true", help="tons de cinza com mais contraste (laser P&B)")
    args = ap.parse_args()
    global SHARPEN, GRAY, FILL_MIN, PACK_SHRINK
    FILL_MIN, PACK_SHRINK = args.encher, args.apertar
    set_dpi(args.dpi, args.margem_mm, args.vao_mm)
    SHARPEN = not args.sem_nitidez
    GRAY = args.cinza

    if args.coluna_mm <= 0:
        col_w = (CONTENT_W - (args.colunas - 1) * GUTTER) // args.colunas
    else:
        col_w = round(args.coluna_mm * MM)
    print(f"coluna: {col_w / MM:.1f} mm x {CONTENT_H / MM:.1f} mm | margem {args.margem_mm} mm | vão {args.vao_mm} mm")
    src = os.path.abspath(args.origem)
    dst = os.path.abspath(args.saida or src + " - A5 impressao")
    subdirs = sorted((d for d in os.listdir(src) if os.path.isdir(os.path.join(src, d))), key=natural_key)
    chapters = [(d, os.path.join(src, d)) for d in subdirs] if subdirs else [(os.path.basename(src), src)]

    stats = {"reduzidos": []}
    all_pages = []
    for name, path in chapters:
        out = os.path.join(dst, name) if subdirs else dst
        n = convert_chapter(path, out, col_w, args.colunas, stats,
                            chapter_title(name) if args.titulos else None)
        all_pages += [os.path.join(out, f"{i:03d}.jpg") for i in range(1, n + 1)]
        print(f"{name}: {n} paginas", flush=True)

    if args.pdf and all_pages:
        import img2pdf
        a5 = (img2pdf.mm_to_pt(148), img2pdf.mm_to_pt(210))
        with open(dst + ".pdf", "wb") as f:
            f.write(img2pdf.convert(all_pages, layout_fun=img2pdf.get_layout_fun(a5)))
        print("PDF:", dst + ".pdf")
    r = stats["reduzidos"]
    print(f"total: {len(all_pages)} paginas | colunas reduzidas para caber sem corte: {len(r)} {sorted(r)[:10]}")


if __name__ == "__main__":
    sys.exit(main())
