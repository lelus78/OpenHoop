"""Varianti di misura dello stesso disegno (Hdsmm4a/4b/4c, Butterfly/Butterflylg, Rose_5x7/Rose_4x4…).

Due file sono varianti solo se TUTTE queste cose sono vere:
  1. stessa raccolta d'origine (stessa cartella, tema escluso);
  2. stesso nome "base" dopo aver tolto un suffisso di misura riconosciuto
     (lettera finale a-f dopo una cifra o un separatore, s/m/l/lg/sm/med/big/small/large, 4x4, 5x7, 130x180…);
     il suffisso è obbligatorio per almeno uno dei due: "123" e "124" non vengono mai uniti;
  3. le immagini si somigliano davvero: SigLIP E pixel sovrapposti d'accordo (vedi decidi());
  4. proporzioni simili (lato lungo/lato corto entro ±20%).
Uso come modulo: gruppi(DATI, EMB, n_emb) -> {indice: id_gruppo} solo per i disegni che hanno varianti.
Uso da riga di comando: python varianti.py <Ricami_ordinati>  => statistiche + foglio di controllo.
"""
import os
import re
from collections import defaultdict

import numpy as np

_FORME = {}


def forma(cat, i, N=32):
    """Il disegno in scala di grigi, ritagliato sul filo e portato a NxN (sfumato): sovrapponendo due misure
    dello stesso disegno i pixel coincidono. Il filo è ciò che differisce dallo sfondo (angolo)."""
    if i in _FORME:
        return _FORME[i]
    from PIL import Image
    from scipy import ndimage
    try:
        im = np.asarray(Image.open(os.path.join(cat, "img", f"{i}.webp")).convert("RGB"), dtype=np.float32)
    except OSError:
        _FORME[i] = None
        return None
    m = np.abs(im - im[2, 2]).sum(2) > 30
    ys, xs = np.where(m)
    if len(xs) < 20:
        _FORME[i] = None
        return None
    c = im[ys.min():ys.max() + 1, xs.min():xs.max() + 1].astype(np.uint8)
    g = np.asarray(Image.fromarray(c).convert("L").resize((N, N), Image.BILINEAR), dtype=np.float32)
    g = ndimage.gaussian_filter(g, 1.0)
    g -= g.mean()
    _FORME[i] = g / (np.linalg.norm(g) + 1e-6)
    return _FORME[i]


def pixel(cat, i, j):
    """Correlazione dei pixel sovrapposti (1 = identici, 0 = niente a che vedere)."""
    a, b = forma(cat, i), forma(cat, j)
    return float((a * b).sum()) if a is not None and b is not None else 0.0


def decidi(c, pr, px, taglia=False, copia=False):
    """PRUDENTE: unisce solo se immagine (SigLIP) e pixel sono d'accordo con margine.
    Tarato su coppie vere (Hdsmm 4a/4c, 8a/8b, 12a/12b, 6a/6c, orsetto 105x7/104x4) e false
    (lettere A/B in riquadri uguali, vetrate gatto/uccello, fata/ballerina Schiaccianoci cos 0.98 pixel 0.45,
    scene di Halloween diverse cos 0.898 pixel 0.98). Una variante persa = una scheda in più; un'unione
    sbagliata nasconderebbe un disegno => meglio perdere."""
    if not 0.8 <= pr <= 1.25:
        return False
    if taglia and c >= 0.93 and px >= 0.5:      # il nome dice la misura (Lg/Sm, 5x7, S/M/L): è già una prova
        return True
    # nome con la misura + stessa cartella + immagine quasi identica: basta. I pixel qui sbagliano spesso (miniature
    # con lo sfondo «stoffa»: il ritaglio prende la trama; misurato RM-Urso/Rena/Treno cos 0,98-0,999, px 0,02-0,45)
    if taglia and c >= 0.97:
        return True
    # copie numerate «(2)»: unite solo se quasi identiche (misurato: stesso disegno 0,997-0,999, disegni diversi con
    # lo stesso schema di nome come «Natal Varal (1)…(7)» 0,82-0,90, due fiocchi «Sc2m» 0,985)
    if copia and c >= 0.99:                    # 0,985: due fiocchi di neve diversi (Sc2m)
        return True
    return (c >= 0.92 and px >= 0.85) or (c >= 0.97 and px >= 0.65)


_NUM = r"\d{1,3}(?:[.,]\d{1,2})?"
# 130x180, 5x7, 10x8, 12x11, 6.5x10, 13x18cm, 4x4in; e da sole: 14cm, 130mm
_MIS = rf"(?:{_NUM}\s*[x×]\s*{_NUM}\s*(?:mm|cm|in|\")?|{_NUM}\s*(?:mm|cm|in))"      # anche Bear_3in
_TAGLIE = r"(?:xs|s|m|l|xl|xxl|sm|sml|med|lg|lrg|big|small|medium|large|mini|grande|piccolo|medio)"
RX_SUFF = [
    re.compile(r"^(.*?)[\s_\-.]*" + _MIS + r"$", re.I),                        # rose_5x7
    re.compile(r"^(.*?)[\s_\-.]+" + _TAGLIE + r"$", re.I),                     # rose_lg, rose-small
    re.compile(r"^(.*?[a-z])(?:lg|lrg|sm|sml|med|big|small|large)$", re.I),    # butterflylg (solo parole lunghe)
    re.compile(r"^(.*\d)([a-f])$", re.I),                                      # hdsmm4a
    re.compile(r"^(.*?)[\s_\-.]+([a-f])$", re.I),                              # rose_a
]


RX_MEZZO = re.compile(r"(?<![a-z0-9])" + _MIS + r"(?![a-z0-9])", re.I)    # PapaiNoel_14cm_DuhBordados


def base_variante(nome, w=None, h=None):
    """(base, tipo): tipo "taglia" se il nome dice la misura (lg, 5x7, s/m/l, 14cm anche in mezzo), "lettera" se è
    a-f, "" se niente. Con w, h (mm): anche il numero finale da solo («_130», «-14») se è davvero il lato lungo in mm
    o in cm, mai «rosa_2»."""
    n = os.path.splitext(nome)[0].lower().strip()
    m = re.match(r"^(.*?)\s*\((\d{1,2})\)$", n)          # «hohoho (3)»: copia numerata (Windows, browser)
    if m and len(m.group(1)) >= 2:
        b, t = base_variante(m.group(1), w, h)
        if t:                                       # «cuore6x10 (2)»: con la misura, il (2) è un'altra versione
            return f"{b} ({m.group(2)})", t
        return b, "copia"
    for k, rx in enumerate(RX_SUFF):
        m = rx.match(n)
        if m and len(m.group(1)) >= 2:
            return m.group(1).rstrip(" _-."), ("taglia" if k < 3 else "lettera")
    if RX_MEZZO.search(n):
        b = re.sub(r"[\s_\-.]{2,}", "_", RX_MEZZO.sub("", n)).strip(" _-.")
        if len(b) >= 2:
            return b, "taglia"
    # numero finale, anche attaccato («RENA10», «guirlanda14», «nome_130»): vale solo se è il lato lungo in cm o in mm
    # Codici, non misure: numeri con lo zero davanti («trucker09») e numeri attaccati letti come mm («Faces62»,
    # facce diverse di ~60 mm). Attaccato = solo centimetri; i millimetri solo dopo un separatore («nome_130»).
    m = re.match(r"^(.*?[^\s_\-])([\s_\-]+)([1-9]\d{0,2})$", n) or re.match(r"^(.*?[a-z])()([1-9]\d{0,2})$", n)
    if m and w and h and len(m.group(1)) >= 2:
        lungo, v, sep = max(w, h), int(m.group(3)), bool(m.group(2))
        cm = 3 <= v <= 40 and abs(lungo - v * 10) <= max(8, v * 1.2)
        mm = sep and v >= 40 and abs(lungo - v) <= max(6, v * 0.06)
        if cm or mm:
            return m.group(1).rstrip(" _-."), "taglia"
    return n, ""


def _raccolta(percorso):
    parti = percorso.replace("/", "\\").split("\\")
    return "\\".join(parti[1:-1]).lower()


def _prop(d):
    a, b = sorted((max(d[2], 0.1), max(d[3], 0.1)))
    return b / a


def gruppi(DATI, EMB, n_emb, cat, diag=None, tolti=()):
    cand = defaultdict(list)
    for i, d in enumerate(DATI):
        if i in tolti:                          # eliminati o voce vecchia di un file reimportato
            continue
        base, suff = base_variante(os.path.basename(d[0]), d[2], d[3])
        cand[(_raccolta(d[0]), base)].append((i, suff))
    out, gid = {}, 0
    for (_, _), membri in cand.items():
        if len(membri) < 2 or not any(s for _, s in membri) or len(membri) > 12:
            continue
        tipo = dict(membri)
        ii = [i for i, _ in membri if EMB is not None and i < n_emb]    # senza impronta non rischio
        capo = {i: i for i in ii}

        def radice(x):
            while capo[x] != x:
                capo[x] = capo[capo[x]]
                x = capo[x]
            return x
        for x in range(len(ii)):
            for y in range(x + 1, len(ii)):
                i, j = ii[x], ii[y]
                c = float(EMB[i] @ EMB[j])
                pr = _prop(DATI[i]) / _prop(DATI[j])
                taglia = "lettera" not in (tipo[i], tipo[j]) and "taglia" in (tipo[i], tipo[j])
                copia = "lettera" not in (tipo[i], tipo[j]) and "copia" in (tipo[i], tipo[j])
                px = pixel(cat, i, j) if c >= 0.92 and 0.8 <= pr <= 1.25 else 0.0
                ok = decidi(c, pr, px, taglia, copia)
                # stessa misura: non sono «lo stesso disegno in altre misure» (blocchi quilt 305 mm tutti diversi,
                # lettere con riempimenti diversi); al massimo copie quasi identiche
                la, lb = max(DATI[i][2], DATI[i][3]), max(DATI[j][2], DATI[j][3])
                if abs(la - lb) <= 0.02 * max(la, lb, 1) or (copia and not taglia):
                    # e le copie «(n)» passano SOLO dalla soglia delle copie (due fiocchi «Sc2m» 0,985 passavano
                    # dalla regola generica)
                    ok = copia and c >= 0.99 and 0.8 <= pr <= 1.25
                if diag is not None:
                    diag.append((c, ok, i, j, px, pr))
                if ok:
                    capo[radice(i)] = radice(j)
        comp = defaultdict(list)
        for i in ii:
            comp[radice(i)].append(i)
        for tenuti in comp.values():
            if len(tenuti) > 1:
                for i in tenuti:
                    out[i] = gid
                gid += 1
    return out


if __name__ == "__main__":
    import json
    import random
    import sys
    OUT = sys.argv[1]
    CAT = os.path.join(OUT, "_catalogo")
    t = open(os.path.join(CAT, "dati.js"), encoding="utf-8").read()
    DATI = json.loads(t.split("const DATI=", 1)[1].rstrip().rstrip(";"))
    n = int(open(os.path.join(CAT, "clip_n.txt")).read())
    E = np.load(os.path.join(CAT, "clip.npy"))[:n].astype(np.float32)
    # come il server: dopo dati.js i digitalizzati e gli importati, con le loro impronte (clip_extra) alla loro
    # posizione; prima i 126.000 importati restavano fuori e le loro misure non si raggruppavano mai
    # ATTENZIONE ai numeri: miniature (img/<n>.webp) e varianti.json usano il NUMERO del disegno nel server, che
    # mette gli aggiunti nell'ordine di ordine_extra.txt (lo riscrive a ogni avvio). Un altro ordine = gruppi e
    # miniature sui disegni sbagliati (01/12/2026: unite squadre, lettere e case diverse).
    gia = {d[0] for d in DATI}
    per = {}
    for f in ("digitalizzati.json", "importati.json"):
        try:
            for d in json.load(open(os.path.join(CAT, f), encoding="utf-8")):
                if d[0] not in gia:
                    per.setdefault(d[0], []).append(d)
        except (OSError, ValueError):
            pass
    try:
        for p in json.load(open(os.path.join(CAT, "patch.json"), encoding="utf-8")):
            if p["voce"][0] not in gia:
                per.setdefault(p["voce"][0], []).append(p["voce"])
    except (OSError, ValueError, KeyError, TypeError):
        pass
    try:
        ordine = [r for r in open(os.path.join(CAT, "ordine_extra.txt"), encoding="utf-8").read().splitlines() if r]
    except OSError:
        ordine = []
    if not ordine:
        sys.exit("manca ordine_extra.txt: avvia OpenHoop una volta, poi riprova")
    for r in ordine:
        DATI.append(per[r].pop(0) if per.get(r) else [r, "", 0, 0])
    try:
        ex = np.load(os.path.join(CAT, "clip_extra.npy")).astype(np.float32)
        perc = json.load(open(os.path.join(CAT, "clip_extra.json"), encoding="utf-8"))
        if n >= len(DATI) - len(perc) - 1000 and len(DATI) > n:
            idx = {d[0]: i for i, d in enumerate(DATI)}
            E2 = np.zeros((len(DATI), E.shape[1]), np.float32)
            E2[:n] = E
            for k, p in enumerate(perc):
                if idx.get(p, -1) >= n:
                    E2[idx[p]] = ex[k]
            E, n = E2, len(DATI)
    except (OSError, ValueError):
        pass
    E /= np.linalg.norm(E, axis=1, keepdims=True) + 1e-8
    diag = []
    # come carica_tolti() del server: via gli eliminati e, per un file reimportato, le voci vecchie (vale l'ultima);
    # senza, 10 misure eliminate + 10 reimportate = 20 «varianti» e il gruppo veniva scartato (> 12)
    try:
        via = set(json.load(open(os.path.join(CAT, "eliminati.json"), encoding="utf-8")))
    except (OSError, ValueError):
        via = set()
    ultimo = {d[0]: k for k, d in enumerate(DATI)}
    tolti = {k for k, d in enumerate(DATI) if ultimo[d[0]] != k or d[0] in via}
    g = gruppi(DATI, E, n, CAT, diag=diag, tolti=tolti)
    print("coppie candidate", len(diag), "unite", sum(1 for x in diag if x[1]))
    if "--json" in sys.argv:                    # OpenHoop: solo il risultato (dopo l'analisi delle immagini)
        json.dump({str(k): v for k, v in g.items()}, open(os.path.join(CAT, "varianti.json"), "w"))
        print("disegni in gruppi", len(g), "gruppi", len(set(g.values())))
        sys.exit(0)
    from PIL import Image, ImageDraw
    rr = random.Random(1)
    S = 110
    righe = [("UNITE al limite: cos 0.92-0.94", [x for x in diag if x[1] and x[0] < 0.94]),
             ("UNITE al limite: pixel 0.65-0.85", [x for x in diag if x[1] and x[4] < 0.85]),
             ("NON unite: cos >= 0.95, pixel 0.5-0.65", [x for x in diag if not x[1] and x[0] >= 0.95 and 0.5 <= x[4] < 0.65])]
    img = Image.new("RGB", (8 * 2 * S + 7 * 10, len(righe) * 3 * (S + 18) + 40), "white")
    dr = ImageDraw.Draw(img)
    y = 0
    for tit, xs in righe:
        dr.text((4, y + 2), tit, fill="red"); y += 16
        for r in range(3):
            for c in range(8):
                if not xs:
                    break
                cos_, _, a, b, det_, _ = xs.pop(rr.randrange(len(xs)))
                x0 = c * (2 * S + 10)
                for k, i in enumerate((a, b)):
                    f = os.path.join(CAT, "img", f"{i}.webp")
                    if os.path.exists(f):
                        im = Image.open(f).convert("RGB"); im.thumbnail((S - 2, S - 2)); img.paste(im, (x0 + k * S, y))
                dr.text((x0, y + S), f"{cos_:.2f} px{det_:.2f} {os.path.basename(DATI[a][0])[:10]}/{os.path.basename(DATI[b][0])[:10]}", fill="black")
            y += S + 18
    ante = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "04_anteprima", "varianti")
    os.makedirs(ante, exist_ok=True)
    img.save(os.path.join(ante, "soglia_forma.jpg"), quality=85)
    print("disegni in gruppi", len(g), "gruppi", len(set(g.values())))
    json.dump({str(k): v for k, v in g.items()}, open(os.path.join(CAT, "varianti.json"), "w"))
