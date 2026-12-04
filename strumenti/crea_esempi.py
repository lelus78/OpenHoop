"""Crea i disegni di esempio di OpenHoop (02_script/esempi/*.pes + temi.json), tutti fatti dal digitalizzatore di
OpenHoop a partire da immagini dell'autore (generate da lui con ChatGPT e autorizzate alla pubblicazione), più due scritte
con i font da ricamo. MAI personaggi di marchi (Disney ecc.) né cose che ricordano personaggi esistenti.

Uso:
    set FONT_RICAMO=E:\\Tools\\OpenHoop\\app\\01_riferimenti\\inkstitch-fonts\\src
    python strumenti/crea_esempi.py <bozze dell'autore> http://127.0.0.1:8097 <bozze del server di prova>
- COPIA: il ricamo.pes della bozza così com'è (con le correzioni a mano già fatte);
- RIFAI: l'immagine della bozza ridigitalizzata dal server di prova con un altro stile o misura.
"""
import base64
import json
import os
import shutil
import sys
import time
import urllib.request

QUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(QUI, "..", "02_script"))
DEST = os.path.join(QUI, "..", "02_script", "esempi")

# (bozza, nome del file, tema)
COPIA = [
    ("1a205b37787", "Pupazzo di neve", "FESTE"),
    ("1a205b6d0bc", "Omino di pan di zenzero", "FESTE"),
    ("1a205c2acff", "Pallina di Natale", "FESTE"),
    ("1a205c5f6c4", "Babbo Natale", "FESTE"),
    ("1a205c7d394", "Casetta innevata", "FESTE"),
    ("1a205fa586f", "Muffola", "FESTE"),
    ("1a205f537d8", "Zampa e agrifoglio", "FESTE"),
    ("1a205f7982f", "Cagnolino", "ANIMALI"),
    ("1a205fd252d", "Volpe", "ANIMALI"),
    ("1a231f3b700", "Gatto arcobaleno (linee colorate)", "ANIMALI"),
    ("1a231ee945a", "Mamma e gatto (redwork)", "ANIMALI"),
]
# disegni già salvati nella libreria dell'autore (cartella DIGITALIZZATI): (file, nome, tema)
LIBRERIA = [
    ("Volpe a pittura ad ago.pes", "Volpe a pittura ad ago", "ANIMALI"),
    ("Ritratto di gatto a tratti a mano.pes", "Ritratto di gatto a tratti a mano", "ANIMALI"),
]
# (bozza, nome, stile, altezza mm, colori)
RIFAI = [
    ("1a20b018d41", "Renna", "pulito", 80, 12),
    ("1a205c7d394", "Casetta a punto croce", "croce", 80, 10),
]
SCRITTE = [("Ciao", "Ciao!", "emilio_20", 30), ("Handmade", "Handmade", "pacificlo", 17)]   # (file, testo, font, altezza)
TEMI_EXTRA = {"Renna": "FESTE", "Casetta a punto croce": "FESTE", "Ciao": "FRASI", "Handmade": "FRASI"}


def api(srv, path, body=None):
    req = urllib.request.Request(srv + path, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json", "Origin": srv})
    with urllib.request.urlopen(req, timeout=600) as r:
        return json.loads(r.read())


def rifai(srv, bozze_srv, img, nome, stile, alt, ncol):
    url = "data:image/png;base64," + base64.b64encode(open(img, "rb").read()).decode()
    r = api(srv, "/api/digit", {"img": url, "nome": nome, "alt": alt, "colori": ncol, "calcola": False})
    r = api(srv, "/api/digit/rifai", {"id": r["id"], "stile": stile, "alt": alt, "colori": ncol})
    pes = os.path.join(bozze_srv, r["id"], "ricamo.pes")
    for _ in range(60):
        if os.path.exists(pes):
            break
        time.sleep(1)
    shutil.copyfile(pes, os.path.join(DEST, nome + ".pes"))
    print(nome, stile, r.get("larg"), "x", r.get("alt"), "mm", r.get("punti"), "punti")


def scritta(nome, testo, font, alt):
    import pyembroidery as pe
    import lettering as LET
    if os.environ.get("FONT_RICAMO"):               # cartella dei font (in sviluppo non c'è: quella dell'app)
        LET.CARTELLA = os.environ["FONT_RICAMO"]
        LET.ELENCO = os.path.join(LET.CARTELLA, "..", "elenco_font.json")
    r = LET.testo(font, testo, altezza_mm=alt)
    pat = pe.EmbPattern()
    for k, (h, tratti) in enumerate(r["blocchi"]):
        if k:
            pat.color_change()
        for tr in tratti:
            x0, y0 = tr[0]
            pat.add_stitch_absolute(pe.JUMP, x0 * 10, y0 * 10)
            for x, y in tr:
                pat.add_stitch_absolute(pe.STITCH, x * 10, y * 10)
            pat.add_stitch_absolute(pe.TRIM, tr[-1][0] * 10, tr[-1][1] * 10)
        th = pe.EmbThread()
        th.color = int((h or "#1a5fa8").lstrip("#"), 16) if h and h != "#000000" else 0x1a5fa8
        pat.add_thread(th)
    pat.end()
    pe.write_pes(pat, os.path.join(DEST, nome + ".pes"), {"pes version": 6})
    print(nome, font, f"{r['larg']:.0f} x {r['alt']:.0f} mm")


if __name__ == "__main__":
    bozze, srv, bozze_srv = sys.argv[1:4]
    if os.path.isdir(DEST):
        for f in os.listdir(DEST):
            os.remove(os.path.join(DEST, f))
    os.makedirs(DEST, exist_ok=True)
    temi = dict(TEMI_EXTRA)
    for bid, nome, tema in COPIA:
        shutil.copyfile(os.path.join(bozze, bid, "ricamo.pes"), os.path.join(DEST, nome + ".pes"))
        temi[nome] = tema
        print(nome, "copiato")
    lib = os.path.join(bozze, "..", "..", "..", "DIGITALIZZATI")
    for f, nome, tema in LIBRERIA:
        shutil.copyfile(os.path.join(lib, f), os.path.join(DEST, nome + ".pes"))
        temi[nome] = tema
        print(nome, "copiato dalla libreria")
    for bid, nome, stile, alt, ncol in RIFAI:
        rifai(srv, bozze_srv, os.path.join(bozze, bid, "immagine.png"), nome, stile, alt, ncol)
    for nome, testo, font, alt in SCRITTE:
        scritta(nome, testo, font, alt)
    with open(os.path.join(DEST, "temi.json"), "w", encoding="utf-8") as fh:
        json.dump(temi, fh, ensure_ascii=False, indent=1)
