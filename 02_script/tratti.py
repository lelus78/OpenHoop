"""Stile «tratti»: filza orientata sul disegno, con stoffa visibile tra le ciocche.

I segni sottili e separati (baffi, punte del pelo) seguono il tratto originale.
Nelle zone più dense le filze seguono un campo di direzioni a più scale.
I dettagli pieni, come le iridi e le lettere, seguono la sagoma e i suoi vuoti.
"""
import math

import numpy as np
from scipy import ndimage

PAR = {
    "dens_mm": 1.0,         # sigma della densità di colore
    "soglia": 0.12,         # densità minima perché un punto sia zona di un colore
    "sep": (0.64, 1.25),    # distanza fra le linee (mm): fitta dove il colore è pieno
    "vicino": 0.45,         # una linea si ferma a sep * vicino da un'altra
    "passo": (1.7, 3.2),    # lunghezza dei punti (mm)
    "curva": 17.0,          # gradi: oltre, il punto finisce prima (in curva punti più corti)
    "lung": (8.0, 25.0),    # lunghezza massima di una linea (mm)
    "min_linea": 2.5,       # linee più corte: via
    "svolta": 15.0,         # gradi per passo: oltre, la linea si ferma (niente zig-zag)
    "sfrangia": 0.9,        # mm: sfasamento delle punte sul bordo
    "collega": 1.85,        # collegamento diretto solo tra capi vicini (mm)
    "scoperto": 2.0,        # mm di cammino non sopra punti già fatti, al massimo
    "viaggio": 25.0,        # più lontane: un cammino dentro la zona dello stesso colore fino a tanto (mm)
    "dir_mm": 1.5,          # scala della direzione (tensore di struttura)
    "dir_largo": 1.0,       # quanto conta la direzione dei dintorni (scala 3x)
    "min_mm2": 1.0,         # pezzi di zona più piccoli: via
    "dett_mm2": (2.0, 175.0),   # iridi, naso: intervallo per le forme compatte
    "dett_pieno": 0.67,        # quota dei pixel del colore prima della chiusura
    "isola_mm2": 15.0,      # pezzi staccati più piccoli: passano al colore che li circonda
    "h_mm": 0.25,           # passo d'integrazione
}


def colori_tratti(rgb, max_colori=10, seme=0):
    """Colori dei tratti, presi dal CENTRO dei tratti: l'analisi normale (zone, colori a k-medie su tutti i pixel)
    su tratti larghi 2-4 px mescolava ogni colore col nero del fondo (gatto arcobaleno: un kaki al posto di crema,
    giallo e verde). -> (col: indice del colore per pixel o -1 = stoffa, colori [(r, g, b)])."""
    from scipy.cluster.vq import kmeans2
    from skimage.color import lab2rgb, rgb2lab, deltaE_ciede2000
    lab = rgb2lab(np.asarray(rgb, np.float32) / 255.0)
    bordo = np.concatenate([lab[0], lab[-1], lab[:, 0], lab[:, -1]])
    stoffa = np.median(bordo, 0)                               # colore della stoffa = quello del bordo
    d = np.sqrt(((lab - stoffa) ** 2).sum(2))
    ink = d > 25
    if ink.sum() < 50:
        return np.full(ink.shape, -1, np.int32), []
    # centro dei tratti = pixel con tutti i vicini d'inchiostro (i bordi sono mescolati col fondo). NON i più
    # lontani dal fondo: così sparivano i colori scuri (verde petrolio di occhi e naso della volpe)
    centro = ndimage.binary_erosion(ink)
    if centro.sum() < 50:
        centro = ink
    rng = np.random.default_rng(seme)
    X = lab[centro]
    X = X[rng.choice(len(X), min(len(X), 60000), replace=False)]
    w = np.array([0.6, 1.0, 1.0], np.float32)                  # la tinta conta più della luminosità
    k = min(max_colori + 4, len(np.unique(X, axis=0)))
    C, et = kmeans2(X * w, k, minit="++", seed=seme)
    C = C / w
    # colori quasi uguali uniti (ΔE2000 < 10), quelli rari (< 0,7 % dei centri) al più vicino
    n = np.bincount(et, minlength=len(C)).astype(float)
    vivi = list(np.argsort(-n))
    tenuti = []
    for k in vivi:
        if n[k] < 0.003 * n.sum():
            continue
        # kL=3: la luminosità conta poco. Le varianti più scure di una tinta (ombre del disegno: ocra accanto al
        # giallo, verde oliva accanto al verde) facevano decine di isolette = tagli; tinte diverse restano (≥ 16)
        if tenuti and min(float(deltaE_ciede2000(C[k][None], C[j][None], kL=3)[0]) for j in tenuti) < 12:
            continue
        tenuti.append(k)
    tenuti = tenuti[:max_colori]
    Ct = C[tenuti]
    # ogni pixel d'inchiostro al colore più vicino
    Y = lab[ink] * w
    col = np.full(ink.shape, -1, np.int32)
    # Assegna a blocchi per limitare la memoria quando il disegno è grande.
    assegnati = np.empty(len(Y), np.int32)
    for i in range(0, len(Y), 100_000):
        blocco = Y[i:i + 100_000]
        dd = ((blocco[:, None, :] - (Ct * w)[None]) ** 2).sum(2)
        assegnati[i:i + len(blocco)] = dd.argmin(1)
    col[ink] = assegnati
    rgbc = (np.clip(lab2rgb(Ct[None])[0], 0, 1) * 255).round().astype(int)
    return col, [tuple(int(v) for v in c) for c in rgbc]


def zone_colore(col, ppm, par=PAR, colori=None):
    """-> (reg: colore della zona per pixel o -1, dens: quanto è pieno l'intorno 0..1)."""
    cols = [int(c) for c in np.unique(col) if c >= 0]
    if not cols:
        return np.full(col.shape, -1, np.int32), np.zeros(col.shape, np.float32)
    s = par["dens_mm"] * ppm
    dens = np.zeros(col.shape, np.float32)
    massimo = np.zeros_like(dens)
    reg = np.full(col.shape, -1, np.int32)
    for c in cols:
        d = ndimage.gaussian_filter((col == c).astype(np.float32), s)
        dens += d
        reg[d > massimo] = c
        np.maximum(massimo, d, out=massimo)
    reg[dens < par["soglia"]] = -1
    reg = np.where((reg < 0) & (col >= 0), col, reg)          # linee isolate sottili: il loro colore
    minimo = par["min_mm2"] * ppm * ppm
    isola = par["isola_mm2"] * ppm * ppm
    passa = np.zeros(reg.shape, bool)
    for c in cols:
        lab, n = ndimage.label(reg == c)
        if n:
            area = ndimage.sum(np.ones_like(lab), lab, np.arange(1, n + 1))
            piccoli = np.nonzero(area < minimo)[0] + 1
            if len(piccoli):
                reg[np.isin(lab, piccoli)] = -1
            # isolette: al colore che le circonda (ogni pezzo staccato era un taglio)
            medi = np.nonzero((area >= minimo) & (area < isola))[0] + 1
            if len(medi):
                passa |= np.isin(lab, medi)
    if passa.any() and (~passa & (reg >= 0)).any():
        altro = np.where(passa | (reg < 0), 0, 1).astype(np.uint8)
        _, (iy, ix) = ndimage.distance_transform_edt(altro == 0, return_indices=True)
        nuovo = reg[iy, ix]
        if colori:
            # un'isoletta di colore MOLTO diverso da quello intorno è un dettaglio (occhi, naso): resta
            from skimage.color import rgb2lab, deltaE_ciede2000
            labc = rgb2lab(np.array(colori, float)[None] / 255.0)[0]
            lab_i, n_i = ndimage.label(passa)
            for k, sl in enumerate(ndimage.find_objects(lab_i), 1):
                m = lab_i[sl] == k
                a = int(np.bincount(reg[sl][m]).argmax())
                b = int(np.bincount(nuovo[sl][m]).argmax())
                if float(deltaE_ciede2000(labc[a], labc[b], kL=3)) > 30:
                    passa[sl][m] = False
        reg[passa] = nuovo[passa]
    return reg.astype(np.int32), dens


def dettagli(col, colori, ppm, par=PAR):
    """Sagome di colore compatto e maschera dei vuoti da lasciare in stoffa."""
    from skimage.color import rgb2lab, deltaE_ciede2000
    protegge = np.zeros(col.shape, bool)
    if not colori:
        return [], protegge
    labc = rgb2lab(np.array(colori, float)[None] / 255.0)[0]
    r = max(1, round(0.65 * ppm))
    occupato = np.zeros_like(protegge)
    candidati = []
    struttura = np.ones((3, 3), bool)
    # La chiusura unisce le micro-interruzioni dei tratti dentro iridi e naso.
    # Il contorno si valuta sui pixel originali, prima di allargare le zone del pelo.
    for c in range(len(colori)):
        crudo = col == c
        chiusa = ndimage.binary_closing(np.pad(crudo, r), iterations=max(1, round(0.28 * ppm)))[r:-r, r:-r]
        lab, _ = ndimage.label(chiusa, structure=struttura)
        for k, sl in enumerate(ndimage.find_objects(lab), 1):
            mk = lab[sl] == k
            area = mk.sum() / ppm ** 2
            if area < 0.22:
                continue
            quota = float(crudo[sl][mk].mean())
            if quota < par["dett_pieno"]:
                continue
            bordo = tuple(slice(max(0, s.start - r), min(n, s.stop + r)) for s, n in zip(sl, col.shape))
            interno = tuple(slice(s.start - b.start, s.stop - b.start) for s, b in zip(sl, bordo))
            m = np.zeros(col[bordo].shape, bool)
            m[interno] = mk
            piena = ndimage.binary_fill_holes(m)
            vicini = ndimage.binary_dilation(piena, iterations=r) & ~piena
            campione = col[bordo][vicini]
            if not len(campione):
                continue
            stoffa = (campione < 0).mean()
            altri = campione[(campione >= 0) & (campione != c)]
            contrasto = 0.0
            if len(altri) >= 0.2 * len(campione):
                dominante = int(np.bincount(altri).argmax())
                contrasto = float(deltaE_ciede2000(labc[c], labc[dominante]))
            compatta = par["dett_mm2"][0] <= area <= par["dett_mm2"][1] and piena[interno].mean() >= 0.41
            # Caratteri e altri segni pieni isolati possono essere grandi o slanciati.
            spessore = ndimage.distance_transform_edt(m).max() / ppm
            isolata = area >= 0.4 and stoffa > 0.72 and quota > 0.9 and spessore >= 0.38
            if isolata or (compatta and spessore >= 0.55 and (stoffa > 0.54 or contrasto > 30)):
                candidati.append((c, bordo, m, piena))
                occupato[bordo] |= m

    # Lascia scoperti i solchi scuri abbastanza larghi anche quando la chiusura li
    # ha raggiunti. Conserva inoltre il bordo scuro attorno alla sagoma.
    scuro = col < 0
    netto = ndimage.binary_opening(scuro, iterations=max(1, round(0.19 * ppm)))
    out = []
    for c, sl, m, piena in candidati:
        originale = col[sl]
        m = (m | (piena & scuro[sl])) & ((originale == c) | (scuro[sl] & ~netto[sl]))
        if m.any():
            out.append((c, sl, m))
            protegge[sl] |= ndimage.binary_dilation(piena, iterations=r) & scuro[sl] & ~m

    # Un riflesso a cavallo della pupilla può stare sotto la soglia d'area di
    # un'iride. Riprendi questi punti chiari a contatto delle sagome compatte.
    accanto = ndimage.binary_dilation(occupato | protegge, iterations=r)
    for c in np.flatnonzero(labc[:, 0] > 72):
        lab, _ = ndimage.label(col == c, structure=struttura)
        for k, sl in enumerate(ndimage.find_objects(lab), 1):
            m = lab[sl] == k
            if (0.18 <= m.sum() / ppm ** 2 <= 3.0
                    and accanto[sl][m].mean() >= 0.5 and not occupato[sl][m].any()):
                out.append((int(c), sl, m))
    return out, protegge


def campo(rgb, ppm, par=PAR):
    """Direzione dei tratti in ogni pixel, in coseno e seno del doppio angolo."""
    L = ndimage.gaussian_filter(np.asarray(rgb, np.float32).mean(2), 0.7)
    gx, gy = ndimage.sobel(L, 1), ndimage.sobel(L, 0)

    def tens(s):
        jxx, jyy, jxy = (ndimage.gaussian_filter(v, s) for v in (gx * gx, gy * gy, gx * gy))
        return jyy - jxx, -2 * jxy, jxx + jyy
    s1 = par["dir_mm"] * ppm
    ca, sa, ea = tens(s1)
    cb, sb, eb = tens(3 * s1)
    cf, sf, ef = tens(0.43 * ppm)
    # I tratti ricurvi del muso predominano dove l'orientamento locale è netto.
    # Dove la trama locale è debole, usa la direzione delle ciocche circostanti.
    fiducia = np.clip((np.hypot(cf, sf) / np.maximum(ef, 1) - 0.33) / 0.52, 0, 1)
    locale = fiducia * np.clip(ef / np.maximum(0.3 * ea, 1), 0, 1)
    largo = par["dir_largo"] * (1 - 0.65 * locale)
    c2 = (1 - 0.75 * locale) * ca / np.maximum(ea, 1) + largo * cb / np.maximum(eb, 1) + 2.2 * locale * cf / np.maximum(ef, 1)
    s2 = (1 - 0.75 * locale) * sa / np.maximum(ea, 1) + largo * sb / np.maximum(eb, 1) + 2.2 * locale * sf / np.maximum(ef, 1)
    a = np.arctan2(s2, c2)
    return np.cos(a), np.sin(a)


def linee_colore(c, reg, dens, direzione, occ, ppm, rng, par=PAR, vietato=None):
    """Linee a distanza uniforme dentro la zona del colore c. occ (condiviso fra i colori) segna le linee fatte.
    -> lista di linee [(y, x) px]."""
    H, W = reg.shape
    zona = reg == c
    if not zona.any():
        return []
    dentro = ndimage.binary_dilation(zona, iterations=2)       # tolleranza: le linee sottili (baffi) sono 2-3 px
    if vietato is not None:
        dentro &= ~vietato
    h = par["h_mm"] * ppm
    s0, s1 = par["sep"][1] * ppm, par["sep"][0] * ppm

    def sep(y, x):
        d = dens[int(y), int(x)]
        return s0 - (s0 - s1) * min(1.0, max(0.0, (d - 0.15) / 0.5))

    def vicino(y, x, r):
        r = max(2, int(round(r)))
        iy, ix = int(round(y)), int(round(x))
        return occ[max(0, iy - r):iy + r + 1, max(0, ix - r):ix + r + 1].any()

    def ok(y, x):
        return 0 <= y < H - 1 and 0 <= x < W - 1 and dentro[int(round(y)), int(round(x))]

    def vers(y, x):
        iy, ix = int(y), int(x)
        fy, fx = y - iy, x - ix
        # interpolazione sul doppio angolo (c2, s2): i versi opposti non si annullano
        w0, w1, w2, w3 = (1 - fy) * (1 - fx), (1 - fy) * fx, fy * (1 - fx), fy * fx
        c = w0 * ca[iy, ix] + w1 * ca[iy, ix + 1] + w2 * ca[iy + 1, ix] + w3 * ca[iy + 1, ix + 1]
        s = w0 * sa[iy, ix] + w1 * sa[iy, ix + 1] + w2 * sa[iy + 1, ix] + w3 * sa[iy + 1, ix + 1]
        a = math.atan2(s, c) / 2
        return np.array([math.sin(a), math.cos(a)])

    ca, sa = direzione
    cos_sv = math.cos(math.radians(par["svolta"]))

    def mezza(p, d0, budget):
        """-> (punti, lunghezza); finita contro il bordo della zona: punta accorciata a caso (punte sfrangiate
        come negli schizzi veri; tutte allineate al bordo disegnavano il contorno della zona)."""
        pts, q, dprev, lung = [], np.array(p, float), d0, 0.0
        bordo = False
        while lung < budget:
            v = vers(*q)
            if v @ dprev < 0:
                v = -v
            m = q + v * h / 2
            if not ok(*m):
                bordo = True
                break
            vm = vers(*m)
            if vm @ v < 0:
                vm = -vm
            if vm @ dprev < cos_sv:
                break
            qn = q + vm * h
            if not ok(*qn):
                bordo = True
                break
            if vicino(qn[0], qn[1], par["vicino"] * sep(*qn)):
                break
            pts.append(qn)
            q, dprev = qn, vm
            lung += h
        if bordo and pts:
            togli = int(rng.uniform(0, par["sfrangia"]) * ppm / h)
            pts = pts[:max(0, len(pts) - togli)]
        return pts, len(pts) * h

    def traccia(p):
        lmax = rng.uniform(*par["lung"]) * ppm
        v = vers(*p)
        if rng.random() < 0.5:
            v = -v
        avanti, la = mezza(p, v, lmax * rng.uniform(0.4, 0.6))
        indietro, _ = mezza(p, -v, lmax - la)
        return indietro[::-1] + [np.array(p, float)] + avanti

    def segna(P):
        for y, x in P:
            occ[int(round(y)), int(round(x))] = True

    linee = []
    # semi di riserva: griglia a serpentina sulla zona (per i pezzi non raggiunti dai semi accanto alle linee)
    ys, xs = np.nonzero(zona)
    passo_g = max(2, int(s1))
    griglia = []
    for r, y in enumerate(range(ys.min(), ys.max() + 1, passo_g)):
        riga = range(xs.min(), xs.max() + 1, passo_g)
        for x in (riga if r % 2 == 0 else reversed(riga)):
            if zona[y, x]:
                griglia.append((float(y), float(x)))
    gi = 0
    coda = []
    while True:
        if coda:
            p = coda.pop()
        else:
            while gi < len(griglia) and vicino(*griglia[gi], 0.9 * sep(*griglia[gi])):
                gi += 1
            if gi >= len(griglia):
                break
            p = griglia[gi]
            gi += 1
        if not ok(*p) or not zona[int(p[0]), int(p[1])] or vicino(p[0], p[1], 0.9 * sep(*p)):
            continue
        P = traccia(p)
        if len(P) * h < par["min_linea"] * ppm:
            continue
        segna(P)
        linee.append(P)
        # semi accanto: a distanza sep, ai due lati, ogni ~sep lungo la linea (Jobard-Lefer)
        P_ = np.asarray(P)
        k = max(1, int(sep(*P[len(P) // 2]) / h))
        for i in range(0, len(P_), k):
            j = min(i + 1, len(P_) - 1)
            t = P_[j] - P_[max(0, j - 1)]
            nt = math.hypot(*t) or 1.0
            n = np.array([-t[1], t[0]]) / nt
            s = sep(*P_[i])
            coda += [tuple(P_[i] + n * s), tuple(P_[i] - n * s)]
    return linee


def punti(P, ppm, rng, par=PAR):
    """Linea (px) -> punti di ricamo (mm): lunghi sul dritto, più corti in curva."""
    P = np.asarray(P)
    out = [P[0]]
    i, arco, L = 0, 0.0, rng.uniform(*par["passo"]) * ppm
    cos_c = math.cos(math.radians(par["curva"]))
    for j in range(1, len(P)):
        arco += float(np.hypot(*(P[j] - P[j - 1])))
        d0 = P[min(i + 1, len(P) - 1)] - P[i]
        d1 = P[j] - P[j - 1]
        n0, n1 = np.hypot(*d0), np.hypot(*d1)
        storto = n0 > 0 and n1 > 0 and (d0 @ d1) / (n0 * n1) < cos_c
        if arco >= L or storto or j == len(P) - 1:
            out.append(P[j])
            i, arco, L = j, 0.0, rng.uniform(*par["passo"]) * ppm
    return [(x / ppm, y / ppm) for y, x in out]


def segni_sottili(col, dens, vietato, ppm, rng, par=PAR):
    """Ricama la mezzeria dei tratti riconoscibili prima di distribuire le filze."""
    from digitalizza import _percorsi_scheletro, _ricampiona
    from shapely.geometry import LineString

    occ = np.zeros(col.shape, bool)
    separa = max(1, round(0.31 * ppm))
    out = {}
    for c in np.unique(col[(col >= 0) & ~vietato]):
        crudo = (col == c) & ~vietato
        fine = ndimage.distance_transform_edt(crudo) <= 0.39 * ppm
        # Traccia anche le fibre sottili fra due ciocche, dove la media della
        # densità è più alta ma la linea ha ancora un centro riconoscibile.
        m = crudo & (dens < 0.56)
        rami, _ = _percorsi_scheletro(m)
        tenuti = []
        for r in sorted(rami, key=len, reverse=True):
            if len(r) < max(3, 0.9 * ppm):
                break
            P = np.asarray(r)
            lun = np.hypot(*np.diff(P, axis=0).T).sum() / ppm
            y, x = P.T
            rado = np.median(dens[y, x]) < 0.39
            if not rado and fine[y, x].mean() < 0.8:
                continue
            min_lun = 1.45 if rado else 2.65
            if lun < min_lun or occ[y, x].mean() > 0.25:
                continue
            # Liscia le scalettature della griglia senza raddrizzare la curva.
            Q = np.asarray(LineString(P / ppm).simplify(0.11).coords)
            t, _ = _ricampiona(Q, 0.24)
            t = np.vstack((t, Q[-1])) if not np.allclose(t[-1], Q[-1]) else t
            cucito = punti(t * ppm, ppm, rng, par)
            if len(cucito) < 2:
                continue
            tenuti.append(cucito)
            for yy, xx in r:
                occ[max(0, yy - separa):yy + separa + 1, max(0, xx - separa):xx + separa + 1] = True
        if tenuti:
            out[int(c)] = tenuti
    return out, occ


def punti_dettaglio(m, ppm):
    """Riempimento della sagoma fino ai contorni interni, con punti brevi."""
    from digitalizza import maschera_poligono
    from patch import tatami

    y, x = np.nonzero(m)
    q = np.column_stack((x, y)).astype(float) / ppm
    centro = q.mean(axis=0)
    _, assi = np.linalg.eigh((q - centro).T @ (q - centro))
    asse = assi[:, -1]
    ang = math.degrees(math.atan2(asse[1], asse[0])) + 90
    poli = maschera_poligono(m, ppm)
    out = []
    for p in ([poli] if poli.geom_type == "Polygon" else poli.geoms):
        if p.geom_type == "Polygon" and not p.is_empty:
            out.extend(tatami(p, ang, 0.36, 2.5))
    if not out and len(q) >= 2:
        # Un puntino più piccolo di una fila: una filza sul suo asse.
        t = (q - centro) @ asse
        a, b = q[t.argmin()], q[t.argmax()]
        if math.dist(a, b) >= 0.35:
            out.append([tuple(a), tuple(b)])
    return out


def _dentro_seg(a, b, dentro, ppm):
    """Il collegamento a-b (mm) resta nella zona?"""
    n = max(2, math.ceil(math.dist(a, b) * ppm) + 1)
    for t in np.linspace(0, 1, n):
        x, y = (a[0] + (b[0] - a[0]) * t) * ppm, (a[1] + (b[1] - a[1]) * t) * ppm
        iy, ix = int(round(y)), int(round(x))
        if not (0 <= iy < dentro.shape[0] and 0 <= ix < dentro.shape[1]) or not dentro[iy, ix]:
            return False
    return True


def _viaggio(a, b, griglia, fatto, cella, par):
    """Da a a b (mm) camminando dentro la zona del colore, preferibilmente sopra i punti già fatti (lì il filo non
    si vede): invece del taglio un tratto in più, nello stesso colore e nella stessa zona. -> punti (mm) o None."""
    from skimage.graph import route_through_array
    H, W = griglia.shape
    marg = int(4 / cella)
    r0, r1 = sorted((int(a[1] / cella), int(b[1] / cella)))
    c0, c1 = sorted((int(a[0] / cella), int(b[0] / cella)))
    r0, c0 = max(0, r0 - marg), max(0, c0 - marg)
    r1, c1 = min(H, r1 + marg + 1), min(W, c1 + marg + 1)
    g = griglia[r0:r1, c0:c1]
    costo = np.where(g, 4.0, 1e5)
    costo[g & fatto[r0:r1, c0:c1]] = 1.0

    def cel(p):
        r, c = min(max(int(p[1] / cella), r0), r1 - 1) - r0, min(max(int(p[0] / cella), c0), c1 - 1) - c0
        return (r, c) if g[r, c] else None
    s_, e_ = cel(a), cel(b)
    if s_ is None or e_ is None:
        return None
    via, tot = route_through_array(costo, s_, e_, fully_connected=True, geometric=True)
    if tot >= 1e5:
        return None
    # allo scoperto (non sopra punti già fatti) il cammino si vede come un tratto di traverso: poco, se no taglio
    scoperto = sum(1 for r, c in via if not fatto[r + r0, c + c0]) * cella
    if scoperto > par["scoperto"]:
        return None
    pts = [a] + [((c + c0 + 0.5) * cella, (r + r0 + 0.5) * cella) for r, c in via] + [b]
    from shapely.geometry import LineString
    ln = LineString(pts).simplify(0.25)
    if ln.length > par["viaggio"] or ln.length > 3 * math.dist(a, b) + 4:
        return None
    out = []
    q = list(ln.coords)
    for u, v in zip(q[:-1], q[1:]):                             # punti di al massimo 3 mm
        n = max(1, int(math.ceil(math.dist(u, v) / 3.0)))
        out += [(u[0] + (v[0] - u[0]) * k / n, u[1] + (v[1] - u[1]) * k / n) for k in range(1, n + 1)]
    return out[:-1]                                         # b è il primo punto del tratto


def catene(tratti, zona, ppm, qui, par=PAR, vietato=None, inchiostro=None, sagoma=False):
    """Ordina i tratti (sempre il capo più vicino, anche al contrario) e li collega: un punto dritto se sono
    vicini e il collegamento resta nella zona, se no un cammino dentro la zona (sopra i punti già fatti); il
    taglio solo se non c'è strada. -> (catene [[(x, y) mm]], qui)."""
    dentro = ndimage.binary_dilation(zona, iterations=1 if sagoma else 2)
    if vietato is not None:
        dentro &= ~vietato
    cella = 0.5
    f = max(1, int(round(cella * ppm)))
    H, W = zona.shape
    h, w = H // f, W // f
    griglia = dentro[:h * f, :w * f].reshape(h, f, w, f).mean(axis=(1, 3)) >= 0.3
    cella = f / ppm
    fatto = np.zeros_like(griglia)

    def segna(t):
        for u, v in zip(t[:-1], t[1:]):
            n = max(1, int(math.dist(u, v) / cella) + 1)
            for k in range(n + 1):
                x, y = u[0] + (v[0] - u[0]) * k / n, u[1] + (v[1] - u[1]) * k / n
                r, c = int(y / cella), int(x / cella)
                if 0 <= r < h and 0 <= c < w:
                    fatto[r, c] = True

    def capi_vicini(pos):
        d0 = np.hypot(capi[:, 0] - pos[0], capi[:, 1] - pos[1])
        d1 = np.hypot(capi[:, 2] - pos[0], capi[:, 3] - pos[1])
        return np.minimum(d0, d1), d1 < d0

    def collegamento(pos, dist, inversi):
        # Un capo appena più distante può essere già dal lato giusto di un vuoto.
        vicini = np.flatnonzero(dist <= limite)
        for j in vicini[np.argsort(dist[vicini])]:
            b = rest[j][-1] if inversi[j] else rest[j][0]
            maschera = dentro if dist[j] <= diretto else inchiostro
            if _dentro_seg(pos, b, maschera, ppm):
                return int(j)
        return None

    rest = [t for t in tratti if len(t) >= 2]
    out = []
    diretto = min(1.45, par["collega"]) if sagoma else par["collega"]
    limite = diretto + (0.65 if inchiostro is not None else 0)
    while rest:
        capi = np.array([[t[0][0], t[0][1], t[-1][0], t[-1][1]] for t in rest])
        dist, inversi = capi_vicini(qui)
        k = int(dist.argmin())
        via = None
        if out:
            j = collegamento(qui, dist, inversi)
            if j is None:
                inizio = out[-1][0]
                dist_inizio, inversi_inizio = capi_vicini(inizio)
                j = collegamento(inizio, dist_inizio, inversi_inizio)
                if j is not None:
                    out[-1].reverse()
                    inversi = inversi_inizio
            if j is not None:
                k, via = j, []
            elif not sagoma and dist[k] <= par["viaggio"]:
                b = rest[k][-1] if inversi[k] else rest[k][0]
                via = _viaggio(qui, b, griglia, fatto, cella, par)
                if via is not None and not all(_dentro_seg(u, v, dentro, ppm)
                                               for u, v in zip([qui] + via, via + [b])):
                    via = None
        t = rest.pop(k)
        if inversi[k]:
            t = t[::-1]
        if via is not None:
            segna([out[-1][-1]] + via + [t[0]])
            out[-1] += via + list(t)
        else:
            out.append(list(t))
        segna(t)
        qui = out[-1][-1]
    return out, qui


def scegli_fili(hexes, forzati=None):
    """Filo più vicino (tutte le marche) per ogni colore, con le alternative per la pagina; forzati =
    {"#rrggbb": numero del filo} scelti a mano (come in digitalizza.analizza)."""
    import fili as F
    from skimage.color import deltaE_ciede2000
    fl, labf = F.tabella_tutte()
    per_num = {x["num"]: k for k, x in enumerate(fl)}
    out = []
    for h in hexes:
        c = F.lab_hex([h])[0]
        d = deltaE_ciede2000(np.repeat(c[None], len(labf), 0), labf)
        ordine = np.argsort(d)
        k, scelto = int(ordine[0]), False
        if forzati and forzati.get(h) in per_num:
            k, scelto = per_num[forzati[h]], True
        out.append(dict(fl[k], originale=h, de=round(float(d[k]), 1), a_mano=scelto,
                        alternative=[dict(fl[int(j)], de=round(float(d[j]), 1)) for j in ordine[:10]]))
    return out


def digitalizza_tratti(rgb, ppm, max_colori=10, par=PAR, seme=0, forzati=None, salta=()):
    """rgb, ppm da digitalizza.carica(immagine, lato_mm). -> (EmbPattern, info); info["mappa"] = immagine delle
    zone di colore (per la vista «Analisi» della pagina)."""
    import pyembroidery as pe
    from componi import _fermo
    rng = np.random.default_rng(seme)
    col, colori = colori_tratti(rgb, max_colori, seme)
    fili = scegli_fili(["#%02x%02x%02x" % c for c in colori], forzati)
    for c, f in enumerate(fili):                              # «Non ricamare questo colore»: lì resta la stoffa
        f["saltato"] = f["originale"] in salta
        if f["saltato"]:
            col[col == c] = -1
    det, vietato = dettagli(col, colori, ppm, par)
    for _, sl, m in det:
        vietato[sl] |= m
    corpo = np.where(vietato, -1, col)
    reg, dens = zone_colore(corpo, ppm, par, colori)
    reg[vietato] = -1
    sottili, occ = segni_sottili(col, dens, vietato, ppm, rng, par)
    direzione = campo(rgb, ppm, par) if (reg >= 0).any() else None
    cols = sorted(range(len(colori)), key=lambda c: -int((reg == c).sum()))
    out = pe.EmbPattern()
    qui = (0.0, 0.0)
    tagli, n_linee, usati = 0, 0, []
    for c in cols:
        linee = linee_colore(c, reg, dens, direzione, occ, ppm, rng, par, vietato)
        tratti = sottili.get(c, []) + [punti(P, ppm, rng, par) for P in linee]
        if tratti:
            inchiostro = corpo == c
            cat, qui = catene(tratti, (reg == c) | inchiostro, ppm, qui, par, vietato, inchiostro)
        else:
            cat = []
        for cc, sl, m in det:
            if cc != c:
                continue
            x0, y0 = sl[1].start / ppm, sl[0].start / ppm
            tr = punti_dettaglio(m, ppm)
            c2, _ = catene(tr, m, ppm, (qui[0] - x0, qui[1] - y0), par, sagoma=True)
            for ch in c2:
                cat.append([(x + x0, y + y0) for x, y in ch])
                qui = cat[-1][-1]
        cucibili = []
        for ch in cat:
            pts = [ch[0]]
            for p in ch[1:]:
                if math.dist(p, pts[-1]) >= 0.34:
                    pts.append(p)
            if len(pts) >= 2:
                cucibili.append(pts)
        if not cucibili:
            continue
        f = fili[c]
        if usati:
            out.add_command(pe.COLOR_CHANGE)
        th = pe.EmbThread()
        th.set_hex_color(f["hex"])
        th.description, th.catalog_number = f.get("nome", ""), f.get("num", "")
        out.add_thread(th)
        usati.append(f)
        for k, ch in enumerate(cucibili):
            if k:
                tagli += 1
                x, y = cucibili[k - 1][-1]
                out.add_stitch_absolute(pe.TRIM, x * 10, y * 10)
            out.add_stitch_absolute(pe.JUMP, ch[0][0] * 10, ch[0][1] * 10)
            for x, y in _fermo(ch):
                out.add_stitch_absolute(pe.STITCH, x * 10, y * 10)
        qui = cucibili[-1][-1]
        out.add_stitch_absolute(pe.TRIM, qui[0] * 10, qui[1] * 10)
        n_linee += len(tratti)
    out.add_command(pe.END)
    n = sum(1 for st in out.stitches if (st[2] & 0xFF) == pe.STITCH)
    x0, y0, x1, y1 = out.bounds() if n else (0, 0, 0, 0)
    from PIL import Image
    tav = np.array([[24, 24, 28]] + [list(c) for c in colori], np.uint8)
    mappa = tav[reg + 1]
    for c, sl, m in det:
        mappa[sl][m] = (np.array(colori[c]) * 0.6 + 255 * 0.4).astype(np.uint8)
    bordo = np.concatenate([rgb[0], rgb[-1], rgb[:, 0], rgb[:, -1]]).reshape(-1, 3)
    stoffa = "#%02x%02x%02x" % tuple(int(v) for v in np.median(bordo, 0))     # il fondo dell'immagine = la stoffa
    return out, {"punti": n, "colori": len(usati), "tagli": tagli, "linee": n_linee, "stoffa": stoffa,
                 "fili": usati + [f for f in fili if f["saltato"]], "dettagli": len(det),
                 "mappa": Image.fromarray(mappa),
                 "larg": round((x1 - x0) / 10, 1), "alt": round((y1 - y0) / 10, 1)}
