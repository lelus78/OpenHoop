"""Copia di sicurezza dell'archivio (Impostazioni → Copia di sicurezza) e ripristino.

Nella cartella scelta dall'utente (disco esterno, chiavetta, NAS, cartella di rete \\\\NAS\\Backup, cartella di
OneDrive…) crea «OpenHoop - copia di sicurezza\\»:
  archivio\\            stessa struttura dell'archivio (temi, disegni, _catalogo, _cestino)
  copia.json           quando, versione, archivio d'origine, quanti file
  config_utente.json   impostazioni dell'utente senza le chiavi dei servizi
  _tolti\\AAAA-MM-GG\\   file che non ci sono più nell'archivio: restano 30 giorni, poi si cancellano

Ogni volta copia solo i file nuovi o cambiati (misura o data diversa). Non cancella mai subito niente.
cosa: «tutto» = disegni + dati del catalogo; «dati» = solo il catalogo (preferiti, raccolte, diario,
digitalizzati…), senza disegni, miniature e impronte della ricerca.
Le cache che OpenHoop rifà da solo non si copiano mai (miniature grandi, ricerche web, importazioni in attesa).
"""
import json
import os
import shutil
import time

NOME = "OpenHoop - copia di sicurezza"
SOTTO = "archivio"
TOLTI = "_tolti"
GIORNI_TOLTI = 30
TMP = ".oh-tmp"
PRIMA_DEL_RIPRISTINO = os.path.join("_catalogo", "prima_del_ripristino")

# percorsi relativi all'archivio, con «/» e in minuscolo
MAI = {"_catalogo/cerca_cache", "_catalogo/img_hd", "_catalogo/img_xl", "_catalogo/importa",
       "_catalogo/importa_coda", "_catalogo/prima_del_ripristino"}
SOLO_TUTTO = {"_catalogo/img", "_catalogo/sistema_backup", "_catalogo/colori_backup", "_catalogo/scuola",
              "_catalogo/clip.npy", "_catalogo/clip_extra.npy", "_catalogo/clip_extra.json", "_catalogo/clip_n.txt",
              "_catalogo/clip_modello.txt"}
FILE_MAI = (".log", ".tmp", TMP)


class Fermata(Exception):
    pass


def cartella_copia(dest):
    return os.path.join(dest, NOME)


def _rel(p):
    return p.replace("\\", "/").lower()


def _escluso(rel, cosa, e_dir):
    r = _rel(rel)
    if r in MAI or (cosa == "dati" and r in SOLO_TUTTO):
        return True
    if cosa == "dati" and not (r == "_catalogo" or r.startswith("_catalogo/")):
        return True
    return not e_dir and r.endswith(FILE_MAI)


def _elenco(radice, cosa=None, ferma=None):
    """{percorso relativo: (byte, mtime)} dei file sotto radice (senza le parti escluse se cosa è dato)."""
    out = {}
    pila = [""]
    while pila:
        if ferma and ferma.is_set():
            raise Fermata()
        rel = pila.pop()
        try:
            voci = list(os.scandir(os.path.join(radice, rel)))
        except FileNotFoundError:
            continue
        for x in voci:
            r = os.path.join(rel, x.name) if rel else x.name
            try:
                if x.is_dir(follow_symlinks=False):
                    if cosa is None or not _escluso(r, cosa, True):
                        pila.append(r)
                elif x.is_file(follow_symlinks=False):
                    if cosa is None or not _escluso(r, cosa, False):
                        st = x.stat()
                        out[r] = (st.st_size, st.st_mtime)
            except OSError:
                continue
    return out


def _uguale(a, b):
    """Stessa misura e stessa data (tolleranza 2 s per chiavette FAT e NAS; 1 h per l'ora legale su FAT)."""
    if a[0] != b[0]:
        return False
    d = abs(a[1] - b[1])
    return d <= 2 or abs(d - 3600) <= 2


def _copia_file(src, dst):
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    tmp = dst + TMP
    shutil.copy2(src, tmp)                       # copia anche la data: la prossima volta risulta uguale
    os.replace(tmp, dst)


def _sposta(src, dst):
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    if os.path.exists(dst):
        os.remove(dst)
    os.replace(src, dst)


def stesso_disco(a, b):
    da, db = os.path.splitdrive(os.path.abspath(a))[0], os.path.splitdrive(os.path.abspath(b))[0]
    return bool(da) and da.lower() == db.lower()


def dentro(figlio, padre):
    f, p = os.path.normcase(os.path.abspath(figlio)), os.path.normcase(os.path.abspath(padre))
    return f == p or f.startswith(p.rstrip("\\/") + os.sep)


def controlla_destinazione(archivio, dest):
    """Errore se la cartella non va bene; altrimenti un avviso (o "")."""
    if not dest:
        raise ValueError("scegli dove tenere la copia")
    if not os.path.isdir(dest):
        raise ValueError("cartella non trovata o non raggiungibile: se è una cartella di rete, aprila prima "
                         "una volta da Esplora file e salva la password")
    if archivio and (dentro(dest, archivio) or dentro(archivio, cartella_copia(dest))):
        raise ValueError("la copia non può stare dentro l'archivio")
    if archivio and stesso_disco(dest, archivio):
        return "è sullo stesso disco dell'archivio: se il disco si rompe perdi anche la copia"
    return ""


def _pulisci_tolti(base):
    d = os.path.join(base, TOLTI)
    limite = time.time() - GIORNI_TOLTI * 86400
    try:
        for x in os.scandir(d):
            try:
                quando = time.mktime(time.strptime(x.name[:10], "%Y-%m-%d"))
            except ValueError:
                continue
            if quando < limite:
                shutil.rmtree(x.path, ignore_errors=True)
    except FileNotFoundError:
        pass


def _avanza(stato, **k):
    if stato is not None:
        stato.update(k)


def fai_copia(archivio, dest, cosa="tutto", stato=None, ferma=None, info=None):
    """Copia l'archivio in dest\\NOME\\archivio. stato (dict) riceve l'avanzamento; ferma (Event) la interrompe.
    Torna il riassunto {copiati, byte, file, byte_totali, tolti, errori, esempi, durata, avviso}."""
    t0 = time.time()
    if not archivio or not os.path.isdir(os.path.join(archivio, "_catalogo")):
        raise ValueError("archivio non trovato")
    avviso = controlla_destinazione(archivio, dest)
    base = cartella_copia(dest)
    radice = os.path.join(base, SOTTO)
    _avanza(stato, fase="conto", fatti=0, totale=0, byte_fatti=0, byte_totale=0, msg="")
    src = _elenco(archivio, cosa, ferma)
    if len(src) < 2:
        raise ValueError("l'archivio sembra vuoto o non raggiungibile: non tocco la copia")
    os.makedirs(radice, exist_ok=True)
    gia = _elenco(radice, cosa, ferma)
    da_copiare = [r for r, v in src.items() if r not in gia or not _uguale(v, gia[r])]
    via = [r for r in gia if r not in src]
    if len(via) > 200 and len(via) > 0.5 * len(gia):
        raise ValueError(f"nell'archivio mancano {len(via):,} file che sono nella copia (più della metà): "
                         "l'archivio è completo? Per sicurezza non tocco la copia".replace(",", "."))
    serve = sum(src[r][0] for r in da_copiare) - sum(gia[r][0] for r in da_copiare if r in gia)
    libero = shutil.disk_usage(base).free
    if serve > libero - 200 * 2**20:
        raise ValueError(f"spazio insufficiente: servono {serve / 2**30:.1f} GB, liberi {libero / 2**30:.1f} GB")
    tot_b = sum(src[r][0] for r in da_copiare)
    _avanza(stato, fase="copio", totale=len(da_copiare), byte_totale=tot_b)
    errori, esempi, fatti, fatti_b = 0, [], 0, 0
    for r in da_copiare:
        if ferma and ferma.is_set():
            raise Fermata()
        try:
            _copia_file(os.path.join(archivio, r), os.path.join(radice, r))
        except OSError as e:
            errori += 1
            if len(esempi) < 8:
                esempi.append([r, str(e)[:200]])
        fatti += 1
        fatti_b += src[r][0]
        _avanza(stato, fatti=fatti, byte_fatti=fatti_b, msg=r)
    # file che non ci sono più nell'archivio: da parte per 30 giorni, non cancellati
    giorno = time.strftime("%Y-%m-%d")
    _avanza(stato, fase="tolti", msg="")
    for r in via:
        try:
            _sposta(os.path.join(radice, r), os.path.join(base, TOLTI, giorno, r))
        except OSError:
            pass
    _pulisci_tolti(base)
    riassunto = {"copiati": fatti - errori, "byte": fatti_b, "file": len(src), "byte_totali": sum(v[0] for v in src.values()),
                 "tolti": len(via), "errori": errori, "esempi": esempi, "durata": round(time.time() - t0), "avviso": avviso}
    meta = dict(info or {}, quando=time.time(), cosa=cosa, archivio=os.path.abspath(archivio), file=len(src),
                byte=riassunto["byte_totali"])
    with open(os.path.join(base, "copia.json" + TMP), "w", encoding="utf-8") as fh:
        json.dump(meta, fh, ensure_ascii=False, indent=1)
    os.replace(os.path.join(base, "copia.json" + TMP), os.path.join(base, "copia.json"))
    return riassunto


def scrivi_config(dest, config):
    """Impostazioni dell'utente nella copia (senza chiavi): servono per ripristinare su un computer nuovo."""
    base = cartella_copia(dest)
    c = {k: v for k, v in config.items() if not k.startswith("chiave_")}
    os.makedirs(base, exist_ok=True)
    with open(os.path.join(base, "config_utente.json"), "w", encoding="utf-8") as fh:
        json.dump(c, fh, ensure_ascii=False, indent=1)


def trova_copia(p):
    """Accetta la cartella scelta, «OpenHoop - copia di sicurezza» o la sua «archivio»: torna la base o None."""
    for b in (p, os.path.join(p, NOME), os.path.dirname(p)):
        if b and os.path.isfile(os.path.join(b, "copia.json")) and os.path.isdir(os.path.join(b, SOTTO)):
            return b
    return None


def leggi_copia(p):
    base = trova_copia(p)
    if not base:
        raise ValueError("qui non c'è una copia di sicurezza di OpenHoop")
    meta = json.load(open(os.path.join(base, "copia.json"), encoding="utf-8"))
    try:
        meta["config"] = json.load(open(os.path.join(base, "config_utente.json"), encoding="utf-8"))
    except (OSError, ValueError):
        meta["config"] = {}
    meta["base"] = base
    return meta


def ripristina(base, archivio, stato=None, ferma=None):
    """Rimette nell'archivio i file della copia. I file dell'archivio che verrebbero sostituiti vanno prima in
    _catalogo\\prima_del_ripristino\\<data e ora>\\ (niente si perde). I file che ci sono solo nell'archivio restano."""
    radice = os.path.join(base, SOTTO)
    if not os.path.isfile(os.path.join(radice, "_catalogo", "dati.js")):
        raise ValueError("la copia non contiene il catalogo (dati.js)")
    if dentro(archivio, base) or dentro(base, archivio):
        raise ValueError("l'archivio e la copia devono essere cartelle separate")
    _avanza(stato, fase="conto", fatti=0, totale=0, byte_fatti=0, byte_totale=0, msg="")
    src = _elenco(radice, None, ferma)
    os.makedirs(archivio, exist_ok=True)
    gia = _elenco(archivio, "tutto", ferma)
    da_copiare = [r for r, v in src.items() if r not in gia or not _uguale(v, gia[r])]
    serve = sum(src[r][0] for r in da_copiare)
    libero = shutil.disk_usage(archivio).free
    if serve > libero - 200 * 2**20:
        raise ValueError(f"spazio insufficiente: servono {serve / 2**30:.1f} GB, liberi {libero / 2**30:.1f} GB")
    parte = os.path.join(archivio, PRIMA_DEL_RIPRISTINO, time.strftime("%Y-%m-%d %H.%M"))
    _avanza(stato, fase="ripristino", totale=len(da_copiare), byte_totale=serve)
    errori, esempi, fatti, fatti_b, messi_da_parte = 0, [], 0, 0, 0
    for r in da_copiare:
        if ferma and ferma.is_set():
            raise Fermata()
        dst = os.path.join(archivio, r)
        try:
            if r in gia:
                _sposta(dst, os.path.join(parte, r))
                messi_da_parte += 1
            _copia_file(os.path.join(radice, r), dst)
        except OSError as e:
            errori += 1
            if len(esempi) < 8:
                esempi.append([r, str(e)[:200]])
        fatti += 1
        fatti_b += src[r][0]
        _avanza(stato, fatti=fatti, byte_fatti=fatti_b, msg=r)
    return {"copiati": fatti - errori, "byte": fatti_b, "da_parte": messi_da_parte, "cartella_da_parte": parte if messi_da_parte else "",
            "errori": errori, "esempi": esempi}
