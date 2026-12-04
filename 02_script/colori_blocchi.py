"""Blocchi di colore di un disegno: unire i colori uguali (meno cambi di filo) e togliere un blocco.

Unire: un blocco si sposta subito dopo un blocco precedente dello STESSO colore solo se non tocca nessuno dei blocchi
che stanno in mezzo (con 1 mm di margine). Così cambia l'ordine ma non cosa sta sopra a cosa: il ricamo viene uguale,
con meno cambi di filo (al posto del cambio c'è un taglio e un salto dentro lo stesso colore).
Se due blocchi dello stesso colore si sovrappongono, le fermate del disegno sono volute (applicazioni) e non si unisce niente.
"""
import numpy as np
import pyembroidery as pe

CELLA = 5          # griglia di controllo: 0,5 mm (unità pyembroidery = 0,1 mm)
MARGINE = 2        # celle: 1 mm intorno a ogni blocco
_TIENI = (pe.STITCH, pe.JUMP, pe.TRIM)


def blocchi(pat):
    """[(punti, filo)]: un elemento per blocco di colore (come get_as_colorblocks), solo punti, salti e tagli."""
    out = []
    for st, th in pat.get_as_colorblocks():
        out.append(([list(s) for s in st if (s[2] & pe.COMMAND_MASK) in _TIENI], th))
    return out


class _M:
    """Zona toccata da un blocco: griglia ritagliata sul suo rettangolo (celle da 0,5 mm, già allargata di 1 mm)."""
    __slots__ = ("x0", "y0", "x1", "y1", "m")

    def tocca(self, o):
        x0, y0, x1, y1 = max(self.x0, o.x0), max(self.y0, o.y0), min(self.x1, o.x1), min(self.y1, o.y1)
        if x0 >= x1 or y0 >= y1:
            return False
        if self.m is None or o.m is None:      # blocco enorme (file rovinato): basta il rettangolo
            return True
        return bool((self.m[y0 - self.y0:y1 - self.y0, x0 - self.x0:x1 - self.x0] &
                     o.m[y0 - o.y0:y1 - o.y0, x0 - o.x0:x1 - o.x0]).any())


def _maschera(b):
    from scipy import ndimage
    a = np.array([s[:2] for s in b], float) if b else np.zeros((0, 2))
    if len(a) < 2:
        return None
    cmd = np.array([s[2] & pe.COMMAND_MASK for s in b])
    k = np.nonzero(cmd[1:] == pe.STITCH)[0] + 1            # segmento da k-1 a k cucito
    if not len(k):
        return None
    p0, p1 = a[k - 1], a[k]
    n = np.maximum(1, (np.hypot(*(p1 - p0).T) / (CELLA / 2)).astype(int))
    idx = np.repeat(np.arange(len(k)), n + 1)
    t = np.concatenate([np.linspace(0, 1, m + 1) for m in n]) if len(n) < 2000 else         (np.arange(len(idx)) - np.repeat(np.cumsum(n + 1) - (n + 1), n + 1)) / np.repeat(n, n + 1)
    pts = p0[idx] + (p1[idx] - p0[idx]) * t[:, None]
    c = np.floor(pts / CELLA).astype(int)
    M = _M()
    M.x0, M.y0 = int(c[:, 0].min()) - MARGINE, int(c[:, 1].min()) - MARGINE
    M.x1, M.y1 = int(c[:, 0].max()) + MARGINE + 1, int(c[:, 1].max()) + MARGINE + 1
    if (M.y1 - M.y0) * (M.x1 - M.x0) > 4_000_000:          # oltre 1 m di lato: file rovinato, niente griglia
        M.m = None
        return M
    g = np.zeros((M.y1 - M.y0, M.x1 - M.x0), bool)
    g[c[:, 1] - M.y0, c[:, 0] - M.x0] = True
    M.m = ndimage.binary_dilation(g, np.ones((2 * MARGINE + 1, 2 * MARGINE + 1), bool))
    return M


def piano_unione(pat, chiavi=None):
    """Gruppi di blocchi (indici) da ricamare con lo stesso filo, nell'ordine nuovo.
    chiavi[k]: cosa deve essere uguale per unire i blocchi k (di base il colore; con più versioni dei colori, il
    colore in tutte le versioni)."""
    bl = blocchi(pat)
    if chiavi is None:
        chiavi = [((t.color if t is not None and t.color is not None else 0) & 0xFFFFFF) for _, t in bl]
    if len(bl) < 3 or len(set(chiavi)) == len(chiavi):     # niente da unire
        return [[k] for k in range(len(bl))]
    mas = [_maschera(b) for b, _ in bl]
    gruppi = []
    for k in range(len(bl)):
        dove = None
        for g in range(len(gruppi) - 1, -1, -1):
            if chiavi[gruppi[g][0]] == chiavi[k]:
                # stesso colore sovrapposto: le fermate sono volute (applicazioni: linea di posa, si appoggia la
                # stoffa, fissaggio sopra, si rifila...). In quel disegno non si unisce niente.
                if mas[k] is not None and any(mas[j] is not None and mas[k].tocca(mas[j]) for j in gruppi[g]):
                    return [[j] for j in range(len(bl))]      # fermate volute: non si tocca niente
                dove = g
                break
            if mas[k] is not None and any(mas[j] is not None and mas[k].tocca(mas[j]) for j in gruppi[g]):
                break                           # tocca un blocco che sta in mezzo: lì l'ordine conta
        if dove is not None:
            gruppi[dove].append(k)
        else:
            gruppi.append([k])
    return gruppi


def riscrivi(pat, gruppi):
    """Disegno nuovo con i blocchi in questi gruppi (un filo per gruppo); i blocchi non elencati si tolgono."""
    bl = blocchi(pat)
    nuovo = pe.EmbPattern()
    nuovo.extras.update(getattr(pat, "extras", {}) or {})
    S = nuovo.stitches
    for gi, g in enumerate(gruppi):
        for bi, k in enumerate(g):
            st = bl[k][0]
            if not st:
                continue
            if bi and S:                        # stesso filo, blocco lontano: taglio e salto all'inizio del prossimo
                S.append([S[-1][0], S[-1][1], pe.TRIM])
                S.append([st[0][0], st[0][1], pe.JUMP])
            S.extend([list(s) for s in st])
        th = bl[g[0]][1]
        nuovo.threadlist.append(th if th is not None else pe.EmbThread())
        if gi < len(gruppi) - 1 and S:
            S.append([S[-1][0], S[-1][1], pe.COLOR_CHANGE])
    S.append([S[-1][0], S[-1][1], pe.END] if S else [0, 0, pe.END])
    return nuovo


def conta_punti(pat):
    return sum(1 for s in pat.stitches if (s[2] & pe.COMMAND_MASK) == pe.STITCH)


def applicazione(pat, nome=""):
    """Sembra un'applicazione (appliqué)? Allora i cambi di colore sono fermate per posare e rifilare la stoffa e
    non vanno toccati. Indizi: il nome, oppure una «linea di posa» (blocco di sola filza, punti lunghi e pochi)
    seguita da un blocco sullo stesso contorno (stesso rettangolo entro 1,5 mm)."""
    n = (nome or "").lower()
    if any(p in n for p in ("appli", "applic", "aplic", "appliq")):
        return True
    bl = [b for b, _ in blocchi(pat)]
    rett = []
    for b in bl:
        st = [s for s in b if (s[2] & pe.COMMAND_MASK) == pe.STITCH]
        if len(st) < 2:
            rett.append(None)
            continue
        a = np.array([s[:2] for s in st], float)
        lung = np.hypot(*np.diff(a, axis=0).T)
        rett.append((a.min(0), a.max(0), len(st), float(np.median(lung))))
    for k in range(len(bl) - 1):
        r0, r1 = rett[k], rett[k + 1]
        if r0 is None or r1 is None:
            continue
        lato = max(r0[1] - r0[0])
        if (r0[2] < 400 and r0[3] >= 15 and lato > 100 and r1[2] > r0[2]
                and np.abs(r0[0] - r1[0]).max() <= 15 and np.abs(r0[1] - r1[1]).max() <= 15):
            return True
    return False
