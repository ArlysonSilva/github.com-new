"""Remove os créditos da scan (banner do início e "Recrut Staff" do fim de cada
capítulo) gerando uma CÓPIA limpa do volume. Os originais não são alterados.

Uso:
    python remover_scan.py <pasta do volume> <capitulo de referencia> [--saida PASTA]
                           [--remover "Cap 31.5/001.jpg" ...]

Como funciona:
- Junta todas as imagens de largura igual do capítulo numa faixa só (o bloco de
  créditos às vezes vem numa imagem separada ou dividido entre duas).
- Banner do início: confere se o topo bate com o do capítulo de referência.
- Bloco do fim: procura, nas últimas linhas, o trecho mais parecido com o bloco do
  capítulo de referência; corta dali até o fim (só se a semelhança for alta).
- Grava a faixa limpa em pedaços de até ~15000 px (o conversor junta de novo).
- Imagens de outra largura (capa, páginas soltas) são copiadas como estão.
"""
import argparse
import os
import re
import shutil

import numpy as np
from PIL import Image

Image.MAX_IMAGE_PIXELS = None
TOL = 12                 # diferença média por pixel aceita como "igual"
TOP_CHECK = (540, 600)   # rodapé do banner ("SCTOON.NET /CERISESCAN")
TOP_CUT = 616            # o banner termina por volta da linha 614
END_LEN = 1136           # altura do bloco "Recrut Staff"
END_SEARCH = 6000        # procura o bloco só nas últimas linhas
CHUNK = 15000


def natural_key(s):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", s)]


def images(folder):
    exts = (".jpg", ".jpeg", ".png", ".webp")
    return sorted((f for f in os.listdir(folder) if f.lower().endswith(exts)), key=natural_key)


def load(path):
    return np.asarray(Image.open(path).convert("RGB")).astype(np.int16)


def find_block(strip, block):
    """Retorna a linha onde o bloco começa na faixa, ou None."""
    n = len(block)
    if len(strip) < n:
        return None
    lo = max(0, len(strip) - END_SEARCH)
    s = strip[lo:, ::4].mean(axis=2)          # cinza, 1 a cada 4 colunas
    b = block[:, ::4].mean(axis=2)
    rows = np.arange(16, n - 16, 8)           # amostra de linhas do bloco
    best, best_o = None, None
    for o in range(0, len(s) - n + 1, 2):
        d = np.abs(s[o + rows] - b[rows]).mean()
        if best is None or d < best:
            best, best_o = d, o
    if best is not None and best < TOL:
        # refina +-2 linhas
        return lo + best_o
    return None


_badge = os.path.join(os.path.dirname(os.path.abspath(__file__)), "selo_sctoon.png")
BADGE = np.asarray(Image.open(_badge).convert("RGB")).astype(np.int16) if os.path.exists(_badge) else None
_mask = os.path.join(os.path.dirname(os.path.abspath(__file__)), "selo_mascara.npy")
BADGE_MASK = np.load(_mask).astype(np.uint8) if os.path.exists(_mask) else None


def find_badges(strip):
    """Linhas onde aparece o selo "Leia primeiro em SCTOON.NET" (canto direito)."""
    if BADGE is None or strip.shape[1] < BADGE.shape[1]:
        return []
    bh, bw = BADGE.shape[:2]
    reg = strip[:, -bw:, :].mean(axis=2)[:, ::3]
    tpl = BADGE.mean(axis=2)[:, ::3]
    rows = np.arange(0, bh, 4)
    # pré-filtro barato: o selo tem rosa forte; só testa onde há rosa
    pink = ((strip[:, -bw:, 0] - strip[:, -bw:, 1]) > 60).sum(axis=1) > 20
    test = np.zeros(len(strip), bool)
    for y0 in np.nonzero(pink)[0]:
        test[max(0, y0 - bh):y0 + 1] = True
    test[len(strip) - bh:] = False
    hits, last = [], -10**9
    for y in np.nonzero(test)[0]:
        if y - last >= bh and np.abs(reg[y + rows] - tpl[rows]).mean() < 15:
            hits.append(int(y))
            last = y
    return hits


def erase_badge(strip, y):
    """Reconstrói a área do selo a partir do desenho ao redor (inpainting)."""
    import cv2
    bh, bw = BADGE.shape[:2]
    pad = 8
    y0, y1 = max(0, y - 60), min(len(strip), y + bh + 60)
    reg = strip[y0:y1].astype(np.uint8)
    mask = np.zeros(reg.shape[:2], np.uint8)
    my = y - y0
    big = np.zeros((bh + 2 * pad, bw + pad), np.uint8)
    big[pad:pad + bh, pad:] = BADGE_MASK * 255
    big = cv2.dilate(big, np.ones((2 * pad + 1, 2 * pad + 1), np.uint8))
    ya, yb = my - pad, my + bh + pad
    sa = max(0, -ya)
    mask[max(0, ya):yb, -(bw + pad):] = big[sa:sa + (yb - max(0, ya))]
    out = cv2.inpaint(reg[:, :, ::-1].copy(), mask, 9, cv2.INPAINT_TELEA)[:, :, ::-1]
    strip[y0:y1] = out.astype(strip.dtype)


def save_chunks(strip, odir, prefix):
    h = len(strip)
    k = max(1, -(-h // CHUNK))
    step = -(-h // k)
    names = []
    for i in range(k):
        part = strip[i * step:(i + 1) * step]
        if len(part) == 0:
            continue
        name = f"{prefix}{i + 1:02d}.jpg"
        Image.fromarray(part.astype(np.uint8)).save(
            os.path.join(odir, name), "JPEG", quality=95, subsampling=0)
        names.append(name)
    return names


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("volume")
    ap.add_argument("referencia", help="capítulo com os créditos, ex.: 'Cap 3'")
    ap.add_argument("--saida")
    ap.add_argument("--remover", nargs="*", default=[], help="imagens inteiras a descartar")
    args = ap.parse_args()

    src = os.path.abspath(args.volume)
    dst = os.path.abspath(args.saida or src + " - limpo")
    drop = {os.path.normpath(p) for p in args.remover}

    ref_dir = os.path.join(src, args.referencia)
    ref = np.concatenate([load(os.path.join(ref_dir, f)) for f in images(ref_dir)], axis=0)
    ref_top = ref[:TOP_CUT]
    ref_end = ref[-END_LEN:]
    width = ref.shape[1]

    chapters = sorted((d for d in os.listdir(src) if os.path.isdir(os.path.join(src, d))), key=natural_key)
    for cap in chapters:
        cdir, odir = os.path.join(src, cap), os.path.join(dst, cap)
        os.makedirs(odir, exist_ok=True)
        notes, run, seq = [], [], 0

        def flush():
            nonlocal run, seq
            if not run:
                return
            strip = np.concatenate(run, axis=0)
            run = []
            top, bottom = 0, len(strip)
            a, b = TOP_CHECK
            if len(strip) > b and np.abs(strip[a:b] - ref_top[a:b]).mean() < TOL:
                top = TOP_CUT
                notes.append("banner do início")
            o = find_block(strip[top:], ref_end)
            if o is None:
                # bloco cortado no fim do arquivo: procura só o cabeçalho "RECRUT STAFF"
                o = find_block(strip[top:], ref_end[:400])
                if o is not None and len(strip) - top - o > END_LEN + 50:
                    o = None  # cabeçalho achado longe demais do fim: não arrisca
            if o is not None:
                bottom = top + o
                notes.append(f"recrutamento do fim ({len(strip) - bottom} linhas)")
            strip = strip[top:bottom].copy()
            for y in find_badges(strip):
                erase_badge(strip, y)
                notes.append("selo SCTOON.NET apagado")
            seq += 1
            save_chunks(strip, odir, f"{seq:02d}-")

        for f in images(cdir):
            path = os.path.join(cdir, f)
            if os.path.normpath(os.path.join(cap, f)) in drop:
                notes.append(f"{f} descartada")
                continue
            with Image.open(path) as im:
                w = im.width
            if w == width:
                run.append(load(path))
            else:
                flush()
                seq += 1
                shutil.copy2(path, os.path.join(odir, f"{seq:02d}-{f}"))
        flush()
        print(f"{cap}: " + (", ".join(notes) if notes else "nada removido"), flush=True)
    print("cópia limpa em:", dst)


if __name__ == "__main__":
    main()
