"""Foglio di posizionamento a misura reale (PDF A4, scala 1:1).

Si stampa, si appoggia sulla stoffa e si segnano centro e assi prima di mettere la stoffa nel telaio. Contiene:
il disegno (punti veri, sottili), il rettangolo che lo contiene con le misure, il centro e gli assi con le tacche
ogni centimetro, il telaio scelto, la scritta ALTO e una barra di 5 cm per controllare che la stampa sia al 100%.
Se non sta in un foglio si divide in più fogli A4 che si sovrappongono di 1 cm (gli assi aiutano a riattaccarli).
"""
import math

import pyembroidery as pe
from PIL import Image, ImageDraw, ImageFont

DPI = 200
K = DPI / 25.4                                  # pixel per mm
PAG_W, PAG_H = 210, 297
MARG = 8                                        # mm di bordo (le stampanti non arrivano al bordo)
TESTA = 15                                      # mm in alto per la scritta
PIEDE = 6
SOVR = 10                                       # mm ripetuti fra un foglio e l'altro
ROSSO, GRIGIO, NERO = (200, 40, 50), (130, 130, 130), (30, 36, 33)


def _font(sz, b=False):
    for nome in (("segoeuib.ttf",) if b else ("segoeui.ttf",)) + ("DejaVuSans-Bold.ttf" if b else "DejaVuSans.ttf",):
        try:
            return ImageFont.truetype(nome, int(sz))
        except OSError:
            continue
    return ImageFont.load_default()


def _chiaro(c, f=0.4):
    return tuple(int(v + (255 - v) * f) for v in c)


def foglio(pat, titolo="", telaio=None, gira=False, stato=None, colori=None, tr=None):
    """PDF (bytes). pat: disegno in decimi di mm (già alla misura voluta). telaio: (larghezza, altezza) mm come
    sta sulla macchina, o None. gira: ruota il disegno di 90° come fa l'esportazione. stato: testo sul telaio
    («Entra», «Entra ruotato di 90°», «Non entra»). colori: {blocco: "#rrggbb"} al posto dei fili del file.
    tr: funzione che traduce le scritte fisse (italiano -> lingua scelta)."""
    import io
    T = tr or (lambda s: s)
    colori = colori or {}
    # punti in mm, centro del disegno in 0,0 (come lo mette la macchina al centro del telaio)
    seg, blocco = [], 0
    pts = []
    for st, th in pat.get_as_colorblocks():
        h = colori.get(blocco)
        c = tuple(int(h[k:k + 2], 16) for k in (1, 3, 5)) if h else \
            (((th.color >> 16) & 255, (th.color >> 8) & 255, th.color & 255) if th is not None and th.color is not None else NERO)
        prev = None
        for x, y, cmd in st:
            cmd &= pe.COMMAND_MASK
            x, y = x / 10, y / 10
            if gira:
                x, y = -y, x
            if cmd == pe.STITCH:
                if prev is not None:
                    seg.append((prev[0], prev[1], x, y, c))
                pts.append((x, y))
                prev = (x, y)
            elif cmd == pe.JUMP:
                prev = (x, y)
            elif cmd in (pe.TRIM, pe.COLOR_CHANGE, pe.STOP):
                prev = None
        blocco += 1
    if not pts:
        raise ValueError("il disegno non ha punti")
    x0, y0 = min(p[0] for p in pts), min(p[1] for p in pts)
    x1, y1 = max(p[0] for p in pts), max(p[1] for p in pts)
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    dw, dh = x1 - x0, y1 - y0
    # zona da disegnare (mm, centro in 0,0): telaio e disegno + spazio per le scritte
    mw = max(dw / 2, telaio[0] / 2 if telaio else 0) + 12
    mh = max(dh / 2, telaio[1] / 2 if telaio else 0) + 14
    W, H = 2 * mw, 2 * mh
    im = Image.new("RGB", (int(W * K) + 1, int(H * K) + 1), "white")
    d = ImageDraw.Draw(im)
    P = (lambda x, y: ((x + mw) * K, (y + mh) * K))
    f_s, f_m, f_b = _font(2.6 * K), _font(3.2 * K), _font(3.6 * K, b=True)

    # telaio
    if telaio:
        tw, th_ = telaio
        a, b = P(-tw / 2, -th_ / 2), P(tw / 2, th_ / 2)
        L, gap = 4 * K, 2.5 * K                                   # tratteggio
        for (xa, ya), (xb, yb) in (((a[0], a[1]), (b[0], a[1])), ((b[0], a[1]), (b[0], b[1])),
                                   ((b[0], b[1]), (a[0], b[1])), ((a[0], b[1]), (a[0], a[1]))):
            n = math.hypot(xb - xa, yb - ya)
            t = 0
            while t < n:
                e = min(n, t + L)
                d.line((xa + (xb - xa) * t / n, ya + (yb - ya) * t / n, xa + (xb - xa) * e / n, ya + (yb - ya) * e / n),
                       fill=GRIGIO, width=max(1, int(0.35 * K)))
                t += L + gap
        lab = f"{T('Telaio')} {tw:g} × {th_:g} mm" + (f" · {stato}" if stato else "")
        d.text((a[0], b[1] + 1.2 * K), lab, font=f_s, fill=GRIGIO)              # sotto il telaio

    # assi con tacche ogni cm (ogni 5 cm più lunghe), su tutta la zona
    lw = max(1, int(0.25 * K))
    d.line((*P(-mw, 0), *P(mw, 0)), fill=ROSSO, width=lw)
    d.line((*P(0, -mh), *P(0, mh)), fill=ROSSO, width=lw)
    for v in range(-int(mw), int(mw) + 1, 10):
        if v:
            q = 2.2 if v % 50 == 0 else 1.2
            d.line((*P(v, -q), *P(v, q)), fill=ROSSO, width=lw)
    for v in range(-int(mh), int(mh) + 1, 10):
        if v:
            q = 2.2 if v % 50 == 0 else 1.2
            d.line((*P(-q, v), *P(q, v)), fill=ROSSO, width=lw)

    # disegno: i punti veri, sottili e un po' schiariti (sopra si vede la croce)
    sw = max(1, int(0.3 * K))
    for xa, ya, xb, yb, c in seg:
        d.line((*P(xa - cx, ya - cy), *P(xb - cx, yb - cy)), fill=_chiaro(c), width=sw)

    # rettangolo che contiene il disegno, con le misure
    a, b = P(x0 - cx, y0 - cy), P(x1 - cx, y1 - cy)
    d.rectangle((a, b), outline=NERO, width=max(1, int(0.3 * K)))
    d.text((a[0] + (b[0] - a[0]) * 0.25, a[1] - 1 * K), f"{dw:.1f} mm".replace(".", ","), font=f_m, fill=NERO, anchor="md")
    tx = Image.new("RGBA", (int(40 * K), int(6 * K)), (255, 255, 255, 0))
    ImageDraw.Draw(tx).text((tx.width / 2, tx.height / 2), f"{dh:.1f} mm".replace(".", ","), font=f_m, fill=NERO, anchor="mm")
    tx = tx.rotate(90, expand=True)
    im.paste(tx, (int(a[0] - 1 * K - tx.width), int(a[1] + (b[1] - a[1]) * 0.25 - tx.height / 2)), tx)

    # centro: mirino
    c0 = P(0, 0)
    r = 3 * K
    d.ellipse((c0[0] - r, c0[1] - r, c0[0] + r, c0[1] + r), outline=ROSSO, width=max(1, int(0.35 * K)))
    d.line((c0[0] - r * 1.6, c0[1], c0[0] + r * 1.6, c0[1]), fill=ROSSO, width=max(1, int(0.35 * K)))
    d.line((c0[0], c0[1] - r * 1.6, c0[0], c0[1] + r * 1.6), fill=ROSSO, width=max(1, int(0.35 * K)))
    d.text((c0[0] + r + 1 * K, c0[1] + 1 * K), T("centro"), font=f_s, fill=ROSSO)
    # alto: sopra il disegno, sull'asse
    al = P(0, min(y0 - cy, -(telaio[1] / 2) if telaio else 0) - 6)
    d.text(al, "▲ " + T("ALTO"), font=f_b, fill=ROSSO, anchor="mm")

    # impaginazione: 1 foglio se ci sta (dritto o orizzontale), se no più fogli A4 sovrapposti di 1 cm
    pagine = []
    for pw, ph in ((PAG_W, PAG_H), (PAG_H, PAG_W)):
        uw, uh = pw - 2 * MARG, ph - 2 * MARG - TESTA - PIEDE
        if W <= uw and H <= uh:
            pagine = [(pw, ph, 0, 0, W, H, 1, 1)]
            break
    if not pagine:                                  # più fogli: dritti o orizzontali, quello che ne usa meno
        def conta(pw, ph):
            uw, uh = pw - 2 * MARG, ph - 2 * MARG - TESTA - PIEDE
            nc = max(1, math.ceil((W - SOVR) / (uw - SOVR)))
            nr = max(1, math.ceil((H - SOVR) / (uh - SOVR)))
            return nc * nr, pw, ph, uw, uh, nc, nr
        _n, pw, ph, uw, uh, nc, nr = min(conta(PAG_W, PAG_H), conta(PAG_H, PAG_W))
        for r_ in range(nr):
            for c_ in range(nc):
                ox, oy = c_ * (uw - SOVR), r_ * (uh - SOVR)
                pagine.append((pw, ph, ox, oy, min(uw, W - ox), min(uh, H - oy), nc, nr))
    fogli = []
    tot = len(pagine)
    for n, (pw, ph, ox, oy, cw, ch, nc, nr) in enumerate(pagine):
        pg = Image.new("RGB", (int(pw * K), int(ph * K)), "white")
        pd = ImageDraw.Draw(pg)
        if tot == 1:                                                  # un foglio: zona centrata
            px, py = (pw * K - cw * K) / 2, (MARG + TESTA) * K + ((ph - 2 * MARG - TESTA - PIEDE) * K - ch * K) / 2
        else:
            px, py = MARG * K, (MARG + TESTA) * K
        taglio = im.crop((int(ox * K), int(oy * K), int((ox + cw) * K), int((oy + ch) * K)))
        pg.paste(taglio, (int(px), int(py)))
        if tot > 1:                                                   # bordo della zona: per sovrapporre i fogli
            pd.rectangle((px, py, px + taglio.width, py + taglio.height), outline=(190, 190, 190), width=1)
        # testa
        pd.text((MARG * K, MARG * K), titolo or T("Foglio di posizionamento"), font=_font(4.6 * K, b=True), fill=NERO)
        sotto = f"{T('Disegno')} {dw:.1f} × {dh:.1f} mm".replace(".", ",")
        if gira:
            sotto += " · " + T("girato di 90° come nel file esportato")
        if tot > 1:
            r_, c_ = divmod(n, nc)
            sotto += " · " + T("foglio {} di {}").format(n + 1, tot) + f" ({T('riga')} {r_ + 1}, {T('colonna')} {c_ + 1})"
        pd.text((MARG * K, (MARG + 6.5) * K), sotto, font=f_m, fill=(80, 80, 80))
        # piede: barra di 5 cm per controllare la scala (solo sul primo foglio)
        yb = (ph - MARG - 2.5) * K
        if n == 0:
            xb = MARG * K
            pd.line((xb, yb, xb + 50 * K, yb), fill=NERO, width=max(1, int(0.4 * K)))
            for k in range(6):
                q = 2 if k in (0, 5) else 1.2
                pd.line((xb + k * 10 * K, yb - q * K, xb + k * 10 * K, yb), fill=NERO, width=max(1, int(0.3 * K)))
            pd.text((xb + 53 * K, yb - 3 * K),
                    T("Questa barra deve misurare 5 cm: stampa al 100% («Dimensioni effettive»), non «Adatta alla pagina»."),
                    font=f_s, fill=(80, 80, 80))
        if tot > 1 and n > 0:
            pd.text((MARG * K, yb - 3 * K), T("Sovrapponi i fogli di 1 cm facendo coincidere le linee rosse."), font=f_s, fill=(80, 80, 80))
        pd.text((pw * K - MARG * K, yb), "OpenHoop", font=f_s, fill=(160, 160, 160), anchor="rb")
        fogli.append(pg)
    buf = io.BytesIO()
    fogli[0].save(buf, "PDF", resolution=DPI, save_all=True, append_images=fogli[1:])
    return buf.getvalue()
