"""Importazione di disegni nuovi nel catalogo (file trascinati, una cartella, un link).

Legge zip, RAR, 7z, LHA (anche uno dentro l'altro), progetti xTool Studio (.xs, vedi xs_in_pes.py) e tutti i formati da ricamo
che legge pyembroidery (stessa preferenza di riordina.py: se lo stesso disegno c'è in più formati vince il PES).
Per ogni disegno: PES con l'angolo in alto a sinistra a 0,0 (Innov-is), misure, colori, punti, sequenza dei fili e
«firma» (densità dei punti su una griglia 8×8, la stessa di riordina.py per riconoscere i doppioni).

Il server (catalogo_server.py) tiene i disegni in attesa in _catalogo/importa/<id>/ finché non si confermano.
"""
import hashlib
import io
import ipaddress
import os
import re
import shutil
import socket
import subprocess
import tempfile
import urllib.parse
import urllib.request
import zipfile

import pyembroidery as pe

import pes_brother  # noqa: F401  -- niente n. 64 «Applique» nella tabella colori PEC
import riordina as RI
import xs_in_pes as XS

FORMATI = set(RI.FORMATI) | {".xs"}
# archivi: lo zip si legge con Python; gli altri (RAR, 7z, LHA dei siti giapponesi, tar…) si scompattano con il tar di
# Windows (libarchive, c'è da Windows 10) o con 7-Zip se installato, e si riscrivono come zip (archivio_in_zip)
ALTRI_ARCHIVI = {".rar", ".7z", ".lzh", ".lha", ".tar", ".tgz", ".cab"}
ARCHIVI = {".zip"} | ALTRI_ARCHIVI
ACCETTATI = FORMATI | ARCHIVI
MAX_FILE = 3000                      # disegni di uno zip scaricato da un link (in memoria)
MAX_CARTELLA = 200_000               # file di una cartella del disco (vanno in coda uno alla volta)
BLOCCO = 300                         # disegni letti insieme da uno zip del disco (gli zip grandi non stanno in memoria)
MAX_BYTE = 400_000_000               # zip scompattati in tutto
UA = {"User-Agent": "archivio-ricami/1.0 (uso personale)"}
# istruzioni, tabelle dei colori, PDF di montaggio: vanno con i disegni della loro cartella (o di quelle sotto)
COLORI_ESTERNI = {".rgb"}             # file dei colori accanto ai DST (4 byte per colore: R, G, B, 0)
SENZA_COLORI = {".dst", ".exp", ".u01", ".tap", ".dsb", ".dsz", ".tbf"}   # formati che non dicono i colori
ALLEGATI = {".pdf", ".txt", ".rtf", ".doc", ".docx", ".odt", ".htm", ".html", ".jpg", ".jpeg", ".png", ".gif", ".bmp"}
IMMAGINI = {".jpg", ".jpeg", ".png", ".gif", ".bmp"}
MAX_ALLEGATO = 20_000_000
MAX_ALLEGATI = 150_000_000           # in tutto, per importazione


PREFERITO = ".pes"                  # formato della macchina dell'utente (config «formato»): vince sugli altri


def prio(e):
    """Ordine dei formati quando lo stesso disegno c'è in più formati: prima quello della macchina dell'utente
    (i suoi colori sono quelli pensati per i suoi fili), poi l'ordine solito di riordina."""
    return 0 if e == PREFERITO else RI.PRIO.get(e, 98) + 1


MIN_DISEGNO = 300                    # byte: sotto, un file da ricamo è vuoto o troncato (un PES vero ne ha più di 500)


def scelta(e, dim):
    """Chiave per scegliere il formato di un disegno: prima quelli non vuoti, poi il formato preferito."""
    return (dim < MIN_DISEGNO, prio(e))


def nome_zip(i):
    """Nome di un file nello zip. Senza il segno «UTF-8» Python lo legge come DOS occidentale (cp437): gli zip fatti
    su Windows russi (cp866) diventano «╜½·½Γ┐╗δ» invece di «логотипы». Si prova UTF-8, poi il cirillico DOS se
    dà parole intere in cirillico (almeno 3 lettere di fila), altrimenti resta com'è (accenti occidentali)."""
    if i.flag_bits & 0x800 or i.filename.isascii():
        return i.filename
    try:
        b = i.filename.encode("cp437")
    except UnicodeEncodeError:
        return i.filename
    try:
        return b.decode("utf-8")
    except UnicodeDecodeError:
        pass
    ru = b.decode("cp866", "replace")
    alti = [c for c in ru if not c.isascii()]
    if alti and all("Ѐ" <= c <= "ӿ" or c == "№" for c in alti) and re.search("[Ѐ-ӿ]{3}", ru):
        return ru
    return i.filename


def _nomi_zip(z):
    for i in z.infolist():
        i.filename = nome_zip(i)    # si legge sempre con l'oggetto ZipInfo: l'intestazione usa orig_filename
    return z


def _scompattatori():
    """Programmi per scompattare: prima 7-Zip se c'è (legge anche i nomi giapponesi), poi il tar di Windows
    (libarchive, c'è da Windows 10: RAR, 7z, LHA, CAB, tar; salta i nomi fuori dalla codifica di Windows).
    -> [funzione(src, cartella) -> comando]"""
    out = []
    s = next((p for p in (shutil.which("7z"), *(os.path.join(os.environ[v], "7-Zip", "7z.exe")
              for v in ("ProgramFiles", "ProgramFiles(x86)") if os.environ.get(v))) if p and os.path.isfile(p)), None)
    if s:
        out.append(lambda src, cart: [s, "x", "-y", "-p-", "-o" + cart, src])   # -p-: con password non resta in attesa
    win = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "tar.exe")
    t = win if os.path.isfile(win) else shutil.which("bsdtar")
    if t:
        out.append(lambda src, cart: [t, "-x", "-f", src, "-C", cart])   # non scrive fuori da cart («..», assoluti)
    return out


MAX_SCOMPATTATO = 8_000_000_000


def archivio_in_zip(src, dst):
    """RAR, 7z, LHA… sul disco -> zip in dst (senza comprimere: è solo un passaggio verso ZipDisco/_zip).
    Se un programma ne apre solo una parte (errore a metà) si prova il prossimo e si tiene quello con più file."""
    progr = _scompattatori()
    if os.path.splitext(src)[1].lower() in (".tar", ".tgz"):
        progr.reverse()                                         # 7-Zip toglierebbe solo il gzip, lasciando un .tar
    if not progr:
        raise ValueError("per questo archivio serve 7-Zip (7-zip.org): installalo, oppure scompatta l'archivio e importa la cartella")
    with tempfile.TemporaryDirectory(prefix="openhoop_arch_") as base:
        migliore = None                                         # (n. file, cartella)
        for k, comando in enumerate(progr):
            cart = os.path.join(base, str(k))
            os.makedirs(cart)
            try:
                r = subprocess.run(comando(src, cart), capture_output=True, timeout=1800, stdin=subprocess.DEVNULL,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            except (OSError, subprocess.TimeoutExpired):
                continue
            n = sum(len(fn) for _dp, _dn, fn in os.walk(cart))
            if n and (migliore is None or n > migliore[0]):
                migliore = (n, cart)
            if n and r.returncode == 0:
                break
        if migliore is None:
            raise ValueError("archivio rovinato, incompleto o con password: non si riesce ad aprirlo")
        cart = migliore[1]
        voci = [os.path.join(dp, f) for dp, _dn, fn in os.walk(cart) for f in fn]
        voci = [p for p in voci if os.path.isfile(p) and not os.path.islink(p)]
        if sum(os.path.getsize(p) for p in voci) > MAX_SCOMPATTATO:
            raise ValueError("archivio troppo grande")
        with zipfile.ZipFile(dst, "w", zipfile.ZIP_STORED, allowZip64=True) as z:
            for p in voci:
                z.write(p, os.path.relpath(p, cart).replace("\\", "/"))
    return dst


def archivio_byte_in_zip(nome, raw):
    """Come archivio_in_zip ma in memoria (archivio dentro uno zip, o scaricato da un link)."""
    with tempfile.TemporaryDirectory(prefix="openhoop_arch_") as d:
        b, e = os.path.splitext(os.path.basename(nome.replace("\\", "/")))
        src = os.path.join(d, (re.sub(r'[<>:"/\|?*]', "_", b)[:80] or "a") + e.lower())
        with open(src, "wb") as fh:
            fh.write(raw)
        dst = archivio_in_zip(src, os.path.join(d, "a.zip"))
        with open(dst, "rb") as fh:
            return fh.read()


def _zip(nome, raw, out, prof=0, tot=None, allegati=None):
    """Scompatta in memoria (anche zip dentro zip, fino a 3 livelli). out: [(percorso_relativo, byte)].
    allegati (lista o None): ci finiscono [(percorso_relativo, byte)] di PDF, istruzioni, tabelle dei colori."""
    tot = tot if tot is not None else [0, 0]
    try:
        z = _nomi_zip(zipfile.ZipFile(io.BytesIO(raw)))
    except zipfile.BadZipFile:
        if prof == 0:                   # prima si scartava in silenzio: l'utente non capiva perché non entrava niente
            raise ValueError("zip rovinato o incompleto (si sta ancora scaricando?)")
        return
    base = os.path.splitext(os.path.basename(nome))[0]
    if allegati is not None:
        for i in z.infolist():
            e = os.path.splitext(i.filename)[1].lower()
            if not i.is_dir() and e in ALLEGATI and 0 < i.file_size <= MAX_ALLEGATO and "__macosx" not in i.filename.lower()                     and tot[1] + i.file_size <= MAX_ALLEGATI:
                tot[1] += i.file_size
                allegati.append((base + "/" + i.filename, z.read(i)))
    # dello stesso disegno in più formati (raccolte vendute con PES, DST, JEF, VP3… di ognuno) si legge solo il
    # formato migliore: lo zip pesa un settimo e non sfora il limite
    migliore, col = {}, {}
    for i in z.infolist():
        e = os.path.splitext(i.filename)[1].lower()
        if i.is_dir() or "__macosx" in i.filename.lower():
            continue
        if e in COLORI_ESTERNI:
            col[_chiave(i.filename)] = i
            continue
        if e not in ACCETTATI:
            continue
        k = i.filename if e in ARCHIVI or e == ".xs" else _chiave(i.filename)
        if k not in migliore or scelta(e, i.file_size) < scelta(os.path.splitext(migliore[k].filename)[1].lower(), migliore[k].file_size):
            migliore[k] = i
    for k, i in list(migliore.items()):
        if os.path.splitext(i.filename)[1].lower() in SENZA_COLORI and k in col:
            out.append((base + "/" + col[k].filename, z.read(col[k])))
    for i in migliore.values():
        if len(out) >= MAX_FILE:
            raise ValueError(f"più di {MAX_FILE} disegni: importa una parte alla volta")
        e = os.path.splitext(i.filename)[1].lower()
        tot[0] += i.file_size
        if tot[0] > MAX_BYTE:
            raise ValueError("archivio troppo grande")
        dati = z.read(i)
        rel = base + "/" + i.filename
        if e in ARCHIVI:
            if prof < 3:
                _archivio(rel, dati, out, prof + 1, tot, allegati)
        else:
            out.append((rel, dati))


def _archivio(nome, raw, out, prof, tot, allegati):
    """Zip, RAR, 7z… dentro un altro archivio: un archivio rovinato si salta, il resto va avanti."""
    try:
        if os.path.splitext(nome)[1].lower() in ALTRI_ARCHIVI:
            raw = archivio_byte_in_zip(nome, raw)
        _zip(nome, raw, out, prof, tot, allegati)
    except ValueError as e:
        if "disegni" in str(e) or "grande" in str(e):
            raise


_SUFF_FORMATO = re.compile(r"(?:[\s_.\-]+in)?[\s_.\-]+(?:" + "|".join(sorted((e.strip(".") for e in FORMATI), key=len, reverse=True))
                           + r")(?:[\s_\-]*(?:format|file|files))?$", re.I)


def _nome_pulito(b):
    """«4 in pes» / «rose_dst» / «cat-PES» -> «4» / «rose» / «cat» (il formato scritto nel nome non conta)."""
    p = _SUFF_FORMATO.sub("", b).strip(" _-.")
    return p or b


def _chiave(rel):
    """Stesso disegno = stessa cartella (senza le cartelle «PES», «DST»…) + stesso nome pulito."""
    parti = [p for p in re.split(r"[\\/]", rel) if p]
    cart = [p for p in parti[:-1] if not RI.tecnica(p)]
    return ("/".join(cart).lower(), _nome_pulito(os.path.splitext(parti[-1])[0]).lower())


def espandi(nome, raw, allegati=None):
    """Un file (o un archivio) -> [(percorso_relativo, byte)] dei soli file da ricamo (allegati: vedi _zip)."""
    e = os.path.splitext(nome)[1].lower()
    if e in ARCHIVI:
        out = []
        _zip(nome, archivio_byte_in_zip(nome, raw) if e in ALTRI_ARCHIVI else raw, out, allegati=allegati)
        return out
    return [(nome, raw)] if e in FORMATI else []


def _dir(rel):
    return "/".join(p for p in re.split(r"[\\/]", rel)[:-1] if p).lower()


def allegati_vicini(percorso, cache=None):
    """Disegno preso da una cartella del disco: gli allegati della sua cartella (o di quella sopra, se nella sua
    non ce ne sono: «Baby Dinosaur/istruzioni.pdf» per «Baby Dinosaur/1/4 in.pes»). -> [(percorso_rel, byte)]"""
    cache = {} if cache is None else cache
    d = os.path.dirname(os.path.abspath(percorso))
    for cart in (d, os.path.dirname(d)):
        if cart not in cache:
            trovati = []
            try:
                for f in sorted(os.listdir(cart)):
                    p = os.path.join(cart, f)
                    if os.path.splitext(f)[1].lower() in ALLEGATI and os.path.isfile(p) and 0 < os.path.getsize(p) <= MAX_ALLEGATO:
                        trovati.append((f, p))
            except OSError:
                pass
            cache[cart] = trovati
        if cache[cart]:
            return [(os.path.basename(d) + "/" + f, open(p, "rb").read()) for f, p in cache[cart]]
    return []


def assegna_allegati(gruppi, allegati):
    """Mette in ogni disegno (d["allegati"] = [(nome, byte)]) gli allegati della sua cartella o, se non ce ne sono,
    di quella sopra (PDF di una raccolta con i disegni divisi in sottocartelle per misura o per formato).
    Le immagini che sono solo le anteprime dei disegni (stesso nome) o troppe (una per disegno) si scartano."""
    per_cart = {}
    for rel, raw in allegati:
        per_cart.setdefault(_dir(rel), []).append((re.split(r"[\\/]", rel)[-1], raw))
    nomi_per_cart = {}
    for d in gruppi:
        for rel, _raw in d["file"].values():
            nomi_per_cart.setdefault(_dir(rel), set()).add(_nome_pulito(os.path.splitext(re.split(r"[\\/]", rel)[-1])[0]).lower())
    for d in gruppi:
        rel = next(iter(d["file"].values()))[0]
        c = _dir(rel)
        scelti = []
        for _ in range(3):                                   # la sua cartella, poi su di due livelli al massimo
            cand = per_cart.get(c)
            if cand:
                imm = [n for n, _r in cand if os.path.splitext(n)[1].lower() in IMMAGINI]
                nomi = nomi_per_cart.get(c, set())
                scelti = [(n, r) for n, r in cand if os.path.splitext(n)[1].lower() not in IMMAGINI
                          or (len(imm) <= 10 and _nome_pulito(os.path.splitext(n)[0]).lower() not in nomi)]
                break
            if "/" not in c:
                break
            c = c.rsplit("/", 1)[0]
        d["allegati"] = scelti


def raggruppa(files):
    """Stesso disegno in più formati (cartella + nome uguali, anche in sottocartelle «PES», «DST»…) -> uno solo.
    Restituisce [{"nome", "raccolta", "file": {ext: (percorso, byte)}}]."""
    disegni = {}
    for rel, raw in files:
        parti = [p for p in re.split(r"[\\/]", rel) if p]
        b, e = os.path.splitext(parti[-1])
        cart = [p for p in parti[:-1] if not RI.tecnica(p)]
        k = _chiave(rel)
        nb = _nome_pulito(b)
        # «4», «4 in», «5x7», «10 cm» da soli non dicono niente: «Baby Dinosaur 4 in»
        if len(nb) <= 16 and re.fullmatch(r"[\d\s_.\-x×]*(?:in|inch|inches|cm|mm|\")?[\d\s_.\-x×]*", nb, re.I) and re.search(r"\d", nb):
            parola = next((c for c in reversed(cart) if not re.fullmatch(r"[\d\s_.\-]+", c)), "")
            nb = f"{parola} {nb}".strip()
        d = disegni.setdefault(k, {"nome": nb, "raccolta": " - ".join(cart[-2:]) if cart else "", "file": {}})
        d["file"][e.lower()] = (rel, raw)
    return list(disegni.values())


def _leggi(ext, raw):
    """Byte di un file -> (EmbPattern, extra). pyembroidery legge da file: passa da un file temporaneo.
    extra (solo .xs): {"avviso": testo, "stampa": PNG da stampare (progetti ricamo + stampa DTG)}."""
    fd, tmp = tempfile.mkstemp(suffix=ext)
    extra = {}
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(raw)
        if ext == ".xs":
            blocchi, info = XS.leggi_xs(tmp)
            for _ in range(5):                               # meno cambi di filo, come in xs_in_pes.converti
                nuovi = XS.raggruppa_colori(blocchi)
                if len(nuovi) == len(blocchi) and _cambi(nuovi) >= _cambi(blocchi):
                    break
                blocchi = nuovi
            png = tmp + ".stampa.png"
            try:
                st = XS.stampa_xs(tmp, png)
                if st:
                    extra["stampa"] = open(png, "rb").read()
                    bianco = len({b["colore"] for b in blocchi}) == 1 and \
                        min(int(blocchi[0]["colore"][k:k + 2], 16) for k in (1, 3, 5)) > 200
                    if bianco:                               # progetti DT (solo base bianca): si scartano
                        raise ValueError("progetto ricamo + stampa (xTool DT): il ricamo è solo la base bianca sotto "
                                         "la stampa a colori, sulla Brother da solo non serve. Non importato.")
                    else:
                        extra["avviso"] = (f"Contiene anche l'immagine a colori del disegno ({st[0]:g} × {st[1]:g} mm, "
                                           f"es. quella del generatore Atomm), salvata accanto al PES; il ricamo a "
                                           f"colori è completo da solo.")
            finally:
                try:
                    os.remove(png)
                except OSError:
                    pass
            if info.get("modo", "").startswith("forme"):
                extra["avviso"] = (extra.get("avviso", "") + " Punti calcolati qui dalle forme di xTool: "
                                   "fai una prova su un ritaglio.").strip()
            return XS.in_pattern(blocchi), extra
        return pe.read(tmp), extra
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass


def _cambi(bl):
    return sum(1 for a, b in zip(bl, bl[1:]) if a["colore"] != b["colore"])



def priorita_bassa():
    """Per i processi di calcolo in sottofondo: il PC resta reattivo (Windows: sotto la normale)."""
    try:
        import ctypes
        ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), 0x4000)
    except Exception:
        try:
            os.nice(5)
        except Exception:
            pass


def firma_file(percorso):
    """Firma 8×8 di un file da ricamo (None se non si legge): per i processi in parallelo del catalogo."""
    try:
        import pyembroidery
        return firma(pyembroidery.read(percorso))
    except Exception:
        return None


def firma(pat):
    """Densità dei punti su una griglia 8×8 (come riordina.py)."""
    x0, y0, x1, y1 = pat.bounds()
    g = [0] * 64
    gx, gy = max(x1 - x0, 1) / 8, max(y1 - y0, 1) / 8
    n = 0
    for x, y, c in pat.stitches:
        if c & pe.COMMAND_MASK == pe.STITCH:
            g[min(7, int((y - y0) / gy)) * 8 + min(7, int((x - x0) / gx))] += 1
            n += 1
    return [round(v / max(1, n), 4) for v in g]


def colori_rgb(pat, raw):
    """Colori di un file .rgb (Tajima: 4 byte per colore, R G B 0) messi nel disegno, uno per blocco."""
    cols = [(raw[k] << 16) | (raw[k + 1] << 8) | raw[k + 2] for k in range(0, len(raw) - 3, 4)]
    if not cols:
        return
    n = sum(1 for _ in pat.get_as_colorblocks()) or 1
    pat.threadlist = []
    for k in range(max(n, 1)):
        th = pe.EmbThread()
        th.color = cols[k % len(cols)]
        pat.threadlist.append(th)


def prepara(d):
    """Un disegno raggruppato -> (EmbPattern pronto per la Brother, info) o eccezione se nessun formato si legge."""
    errore = None
    for ext in sorted((e for e in d["file"] if e not in COLORI_ESTERNI), key=lambda e: prio(e) if e != ".xs" else 999):
        rel, raw = d["file"][ext]
        try:
            pat, extra = _leggi(ext, raw)
            if pat is None or not any(s[2] & pe.COMMAND_MASK == pe.STITCH for s in pat.stitches):
                raise ValueError("nessun punto")
            break
        except Exception as ex:                              # un formato rotto: provo gli altri
            errore = (str(ex) if isinstance(ex, ValueError) else f"{ext}: {type(ex).__name__} {ex}")[:300]
    else:
        raise ValueError(errore or "illeggibile")
    if ".rgb" in d["file"] and (ext in SENZA_COLORI or not pat.threadlist):
        colori_rgb(pat, d["file"][".rgb"][1])
    for th in pat.threadlist:                                # fili senza colore fanno cadere write_pes
        if th.color is None:
            th.color = 0x333333
    x0, y0, x1, y1 = pat.bounds()
    pat.translate(-x0, -y0)                                  # angolo in alto a sinistra a 0,0 (Innov-is)
    seq, colori = [], 0
    for _, filo in pat.get_as_colorblocks():
        colori += 1
        if len(seq) < 40:
            seq.append(filo.hex_color() if filo is not None and filo.color is not None else "#333333")
    info = {"nome": d["nome"], "raccolta": d["raccolta"], "origine": rel, "formato": ext,
            "larg": round((x1 - x0) / 10, 1), "alt": round((y1 - y0) / 10, 1), "colori": colori,
            "punti": sum(1 for s in pat.stitches if s[2] & pe.COMMAND_MASK == pe.STITCH),
            "sequenza": seq, "firma": firma(pat), "sha1": hashlib.sha1(raw).hexdigest()}
    if extra.get("avviso"):
        info["avviso"] = extra["avviso"]
    if extra.get("stampa"):
        info["_stampa"] = extra["stampa"]                    # byte del PNG: il server lo salva accanto, non nel JSON
    return pat, info


def miniatura_semplice(pat, S=160):
    """Come le miniature di riordina.py (linee dei punti su bianco): le impronte SigLIP del catalogo sono fatte su
    queste, quindi per confrontare un disegno nuovo con i 260k serve lo stesso tipo d'immagine."""
    from PIL import Image, ImageDraw
    x0, y0, x1, y1 = pat.bounds()
    k = (S - 8) / max(x1 - x0, y1 - y0, 1)
    img = Image.new("RGB", (S, S), "white")
    dr = ImageDraw.Draw(img)
    for blocco, filo in pat.get_as_colorblocks():
        col = filo.hex_color() if filo is not None and filo.color is not None else "#333333"
        prev = None
        for st in blocco:
            c = st[2] & 0xFF
            p = (4 + (st[0] - x0) * k, 4 + (st[1] - y0) * k)
            if c == 0 and prev is not None:
                dr.line([prev, p], fill=col, width=1)
            prev = p if c in (0, 1) else None
    return img


def pes_bytes(pat):
    b = io.BytesIO()
    pe.write_pes(pat, b, {"pes version": 6})
    return b.getvalue()


def _dim(p):
    try:
        return os.path.getsize(p)
    except OSError:
        return 0


def file_in_cartella(cartella, giorni=None):
    """File da ricamo/zip in una cartella (e sottocartelle); `giorni`: solo quelli scaricati di recente."""
    import time
    if not os.path.isdir(cartella):
        raise ValueError("cartella non trovata")
    limite = time.time() - giorni * 86400 if giorni else 0
    out = []
    for dp, dn, fn in os.walk(cartella):
        dn[:] = [x for x in dn if not x.startswith((".", "$"))]
        for f in fn:
            p = os.path.join(dp, f)
            if os.path.splitext(f)[1].lower() in ACCETTATI:
                try:
                    if os.path.getmtime(p) >= limite and (os.path.splitext(p)[1].lower() in ARCHIVI or os.path.getsize(p) < MAX_BYTE):
                        out.append(p)
                except OSError:
                    pass
    # stesso disegno in più formati (cartella estratta da una raccolta PES+DST+JEF…): solo il formato migliore
    migliore = {}
    for p in out:
        e = os.path.splitext(p)[1].lower()
        k = p if e in ARCHIVI or e == ".xs" else _chiave(os.path.relpath(p, cartella))
        if k not in migliore or scelta(e, _dim(p)) < scelta(os.path.splitext(migliore[k])[1].lower(), _dim(migliore[k])):
            migliore[k] = p
    out = list(migliore.values())
    if len(out) > MAX_CARTELLA:
        raise ValueError(f"più di {MAX_CARTELLA} file in questa cartella: importa una sottocartella alla volta")
    return out


class CartellaDisco:
    """Cartella enorme sul disco (centinaia di migliaia di file sciolti) letta a blocchi come ZipDisco: un solo
    lavoro in coda invece di un elemento per file. Gli zip dentro la cartella NON sono compresi (vanno in coda a
    parte). fonte(rel) = prima sottocartella: il filtro «da dove vengono» mostra le raccolte, non i file."""

    def __init__(self, cartella, giorni=None):
        import time
        if not os.path.isdir(cartella):
            raise ValueError("cartella non trovata")
        self.cartella = cartella
        limite = time.time() - giorni * 86400 if giorni else 0
        migliore, col, self.all_dir = {}, {}, {}
        for dp, dn, fn in os.walk(cartella):
            dn[:] = [x for x in dn if not x.startswith((".", "$", "_"))]
            for f in fn:
                e = os.path.splitext(f)[1].lower()
                p = os.path.join(dp, f)
                rel = os.path.relpath(p, cartella).replace("\\", "/")
                if e in COLORI_ESTERNI:
                    col[_chiave(rel)] = p
                    continue
                if e in ALLEGATI:
                    self.all_dir.setdefault(_dir(rel), []).append((rel, p))
                    continue
                if e not in FORMATI:
                    continue
                try:
                    if limite and os.path.getmtime(p) < limite:
                        continue
                    dim = os.path.getsize(p)
                except OSError:
                    continue
                k = _chiave(rel)
                if k not in migliore or scelta(e, dim) < scelta(migliore[k][2], migliore[k][3]):
                    migliore[k] = (rel, p, e, dim)
        self.col = col
        self.voci = sorted(migliore.values(), key=lambda v: (_dir(v[0]), v[0].lower()))
        self.totale = len(self.voci)

    @staticmethod
    def fonte(rel):
        parti = [x for x in rel.split("/") if x]
        return parti[0] if len(parti) > 1 else "."

    def blocchi(self, n=BLOCCO):
        """-> (files [(rel, byte)], allegati [(rel, byte)], voci del blocco)."""
        for a in range(0, len(self.voci), n):
            files, allegati, dirs = [], [], set()
            for rel, p, e, _dim in self.voci[a:a + n]:
                try:
                    files.append((rel, open(p, "rb").read()))
                except OSError:
                    continue
                c = self.col.get(_chiave(rel)) if e in SENZA_COLORI else None
                if c:
                    try:
                        files.append((os.path.relpath(c, self.cartella).replace("\\", "/"), open(c, "rb").read()))
                    except OSError:
                        pass
                d = _dir(rel)
                for _ in range(3):
                    dirs.add(d)
                    if "/" not in d:
                        break
                    d = d.rsplit("/", 1)[0]
            tot = 0
            for d in sorted(dirs):
                for rel, p in self.all_dir.get(d, []):
                    try:
                        dim = os.path.getsize(p)
                        if not 0 < dim <= MAX_ALLEGATO or tot + dim > MAX_ALLEGATI:
                            continue
                        allegati.append((rel, open(p, "rb").read()))
                        tot += dim
                    except OSError:
                        pass
            yield files, allegati, len(self.voci[a:a + n])


class ZipDisco:
    """Zip sul disco letto a blocchi (raccolte da 1 GB e 50.000 disegni): solo l'elenco resta in memoria.
    Di ogni disegno in più formati si legge solo il formato migliore (prio). Gli zip dentro lo zip si scompattano
    in memoria come prima (_zip)."""

    def __init__(self, percorso, nome_rel):
        try:
            self.z = _nomi_zip(zipfile.ZipFile(percorso))
        except zipfile.BadZipFile:
            raise ValueError("zip rovinato o incompleto (si sta ancora scaricando?)")
        self.base = os.path.splitext(os.path.basename(nome_rel))[0]
        migliore, self.all_dir, self.col = {}, {}, {}
        for i in self.z.infolist():
            e = os.path.splitext(i.filename)[1].lower()
            if i.is_dir() or "__macosx" in i.filename.lower():
                continue
            if e in COLORI_ESTERNI:
                self.col[_chiave(i.filename)] = i
                continue
            if e in ALLEGATI and 0 < i.file_size <= MAX_ALLEGATO:
                self.all_dir.setdefault(_dir(i.filename), []).append(i)
            if e not in ACCETTATI:
                continue
            k = i.filename if e in ARCHIVI or e == ".xs" else _chiave(i.filename)
            if k not in migliore or scelta(e, i.file_size) < scelta(os.path.splitext(migliore[k].filename)[1].lower(), migliore[k].file_size):
                migliore[k] = i
        self.voci = sorted(migliore.values(), key=lambda i: (_dir(i.filename), i.filename.lower()))
        self.totale = len(self.voci)

    def blocchi(self, n=BLOCCO):
        """-> (files [(rel, byte)], allegati [(rel, byte)], voci del blocco) un blocco alla volta."""
        for a in range(0, len(self.voci), n):
            files, allegati, dirs = [], [], set()
            for i in self.voci[a:a + n]:
                e = os.path.splitext(i.filename)[1].lower()
                rel = self.base + "/" + i.filename
                try:
                    dati = self.z.read(i)
                except Exception:
                    continue                                  # voce rovinata: si salta, il resto va avanti
                if e in ARCHIVI:
                    try:
                        _archivio(rel, dati, files, 1, [0, 0], allegati)
                    except ValueError:
                        pass
                else:
                    files.append((rel, dati))
                    c = self.col.get(_chiave(i.filename)) if e in SENZA_COLORI else None
                    if c is not None:
                        try:
                            files.append((self.base + "/" + c.filename, self.z.read(c)))
                        except Exception:
                            pass
                d = _dir(i.filename)
                for _ in range(3):                            # la sua cartella e due sopra (come assegna_allegati)
                    dirs.add(d)
                    if "/" not in d:
                        break
                    d = d.rsplit("/", 1)[0]
            tot = 0
            for d in sorted(dirs):
                for i in self.all_dir.get(d, []):
                    if tot + i.file_size > MAX_ALLEGATI:
                        break
                    try:
                        allegati.append((self.base + "/" + i.filename, self.z.read(i)))
                        tot += i.file_size
                    except Exception:
                        pass
            yield files, allegati, len(self.voci[a:a + n])


def scarica_link(url):
    """Scarica un file da un link diretto (https, mai indirizzi della rete di casa). -> (nome_file, byte)."""
    u = urllib.parse.urlparse(url.strip())
    if u.scheme not in ("http", "https") or not u.hostname:
        raise ValueError("serve un link http(s)")
    for info in socket.getaddrinfo(u.hostname, 443):
        if not ipaddress.ip_address(info[4][0]).is_global:
            raise ValueError("indirizzo non ammesso")
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60) as r:
        raw = r.read(MAX_BYTE + 1)
        cd = r.headers.get("Content-Disposition") or ""
        ct = (r.headers.get("Content-Type") or "").lower()
        finale = r.geturl()
    if len(raw) > MAX_BYTE:
        raise ValueError("file troppo grande")
    m = re.search(r"filename\*?=(?:UTF-8'')?\"?([^\";]+)", cd, re.I)
    nome = urllib.parse.unquote(m.group(1)) if m else os.path.basename(urllib.parse.urlparse(finale).path)
    nome = nome or "scaricato"
    if os.path.splitext(nome)[1].lower() not in ACCETTATI:
        if raw[:2] == b"PK":
            nome += ".zip"
        elif raw[:4] == b"Rar!":
            nome += ".rar"
        elif raw[:6] == bytes.fromhex("377abcaf271c"):
            nome += ".7z"
        elif "html" in ct:
            raise ValueError("il link porta a una pagina, non a un file: su siti come Atomm scarica il file a mano "
                             "(serve il tuo accesso) e trascinalo qui, o usa la cartella Download")
        else:
            raise ValueError("il file scaricato non è un formato da ricamo")
    return nome, raw
