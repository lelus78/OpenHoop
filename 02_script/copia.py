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
import threading
import time
from concurrent.futures import ThreadPoolExecutor

# Quanti file si copiano insieme si regola da solo (Regolatore): su un NAS ogni file costa giri di rete e uno
# alla volta è lentissimo, ma troppi insieme affaticano un NAS con poca RAM.
PARTENZA, MINIMO, MASSIMO = 16, 2, 32
BLOCCO = 500            # file per giro: ogni giro è una misura di velocità (e fra un giro e l'altro si controlla «Ferma»)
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


def di_rete(p):
    """True se p è una cartella di rete (\\\\nas\\cartella o lettera di unità collegata a una cartella di rete)."""
    p = os.path.abspath(p)
    if p.startswith("\\\\") or p.startswith("//"):
        return True
    if os.name == "nt":
        try:
            import ctypes
            return ctypes.windll.kernel32.GetDriveTypeW(os.path.splitdrive(p)[0] + "\\") == 4   # DRIVE_REMOTE
        except Exception:
            return False
    return False


class Lentezza:
    """Si accorge del NAS Samba che rallenta nelle cartelle con moltissimi file: con «case sensitive» automatico
    Samba, a ogni file nuovo, rilegge tutta la cartella per cercare lo stesso nome con maiuscole diverse; con
    100.000 file si scende a pochi file al secondo mentre i dischi restano fermi. Segno: pochi file al secondo e
    pochi MB al secondo (non è la rete né la grandezza dei file), per due misure di fila, oppure un quarto della
    velocità migliore vista in questa copia."""
    FINESTRA = 30.0

    def __init__(self):
        self.acc, self.migliore, self.di_fila, self.lento = [0, 0, 0.0], 0.0, 0, False

    def misura(self, nfile, byte, secondi):
        a = self.acc
        a[0] += nfile
        a[1] += byte
        a[2] += secondi
        if a[2] < self.FINESTRA:
            return self.lento
        fs, mbs = a[0] / a[2], a[1] / 2**20 / a[2]
        self.acc = [0, 0, 0.0]
        self.migliore = max(self.migliore, fs)
        piano = mbs < 2 and (fs < 8 or fs < self.migliore / 4)
        self.di_fila = self.di_fila + 1 if piano else 0
        if self.di_fila >= 2:
            self.lento = True
        return self.lento


def _piu_piena(rels):
    """Quanti file ha la cartella che ne ha di più (fra i percorsi relativi dati)."""
    n = {}
    for r in rels:
        d = os.path.dirname(r)
        n[d] = n.get(d, 0) + 1
    return max(n.values(), default=0)


PIENA = 20000                                           # da quanti file in una cartella può pesare su Samba


def _copia_molti(lavori, stato, ferma, sorveglia=False):
    """lavori: [(rel, src, dst, byte, prima)]; prima() si fa prima della copia (es. mettere da parte), o None.
    Copia diretta senza file temporaneo: un file interrotto a metà ha misura e data diverse e la volta dopo si
    ricopia. copy2 copia anche la data, così la volta dopo risulta uguale.
    sorveglia: cartella di rete con cartelle piene: se la copia crolla si segna «lento» (consiglio per Samba)."""
    fatte, lock = set(), threading.Lock()
    tot = {"fatti": 0, "byte": 0, "errori": 0, "esempi": [], "lento": False}
    lentezza = Lentezza() if sorveglia else None

    def uno(lav):
        rel, src, dst, b, prima = lav
        if ferma and ferma.is_set():
            return
        err = None
        try:
            if prima:
                prima()
            d = os.path.dirname(dst)
            if d not in fatte:
                os.makedirs(d, exist_ok=True)
                fatte.add(d)
            shutil.copy2(src, dst)
        except OSError as e:
            err = str(e)[:200]
        with lock:
            tot["fatti"] += 1
            tot["byte"] += b
            if err:
                tot["errori"] += 1
                if len(tot["esempi"]) < 8:
                    tot["esempi"].append([rel, err])
            _avanza(stato, fatti=tot["fatti"], byte_fatti=tot["byte"], msg=rel)

    reg = Regolatore()
    with ThreadPoolExecutor(MASSIMO) as ex:
        for k in range(0, len(lavori), BLOCCO):
            if ferma and ferma.is_set():
                break
            blocco = lavori[k:k + BLOCCO]
            n, t0, err0 = reg.n, time.time(), tot["errori"]
            # solo n file in volo alla volta, anche se l'esecutore ha MASSIMO thread
            sem = threading.Semaphore(n)

            def limitato(lav):
                with sem:
                    uno(lav)
            list(ex.map(limitato, blocco))
            if tot["errori"] - err0 >= max(3, len(blocco) // 20):     # la destinazione cede: si rallenta
                reg.errori()
            else:
                reg.misura(len(blocco), sum(x[3] for x in blocco), time.time() - t0)
            if lentezza and not tot["lento"] and \
                    lentezza.misura(len(blocco), sum(x[3] for x in blocco), time.time() - t0):
                tot["lento"] = True
                _avanza(stato, lento=True)
            _avanza(stato, paralleli=reg.n)
    if ferma and ferma.is_set():
        raise Fermata()
    tot["paralleli"] = reg.storia[-30:]
    return tot


class Regolatore:
    """Sceglie quanti file copiare insieme guardando la velocità di ogni giro (file + MB al secondo).
    Ogni tanto prova a raddoppiare (o a dimezzare) e tiene il cambio solo se quel giro va davvero meglio (+10%)
    del giro appena prima; altrimenti torna com'era. Se la destinazione rallenta per conto suo (NAS con poca RAM
    che usa lo swap, altri lavori) non si scende alla cieca: si scende solo se scendendo va meglio."""
    OGNI = 6                                            # misure normali fra una prova e l'altra
    FINESTRA = 15.0                                     # secondi per misura: gli sbalzi del NAS si compensano

    def __init__(self):
        self.n, self.base, self.prima, self.su, self.giri = PARTENZA, None, None, True, self.OGNI - 1
        self.storia = [PARTENZA]
        self.acc = [0, 0, 0.0]                          # file, byte, secondi della misura in corso

    def errori(self):
        """La destinazione dà errori (NAS senza memoria, rete che cede): metà dei file insieme, subito."""
        if self.n > MINIMO:
            self.n = max(self.n // 2, MINIMO)
            self.storia.append(self.n)
        self.base, self.prima, self.su, self.giri, self.acc = None, None, False, 0, [0, 0, 0.0]

    def misura(self, nfile, byte, secondi):
        a = self.acc
        a[0] += nfile
        a[1] += byte
        a[2] += secondi
        if a[2] < self.FINESTRA:
            return
        v = (a[0] + a[1] / 2**20) / a[2]
        self.acc = [0, 0, 0.0]
        if self.base is None and self.prima is not None:       # prova senza riferimento (dopo errori): si annulla
            self.n, self.prima = self.prima, None
        if self.prima is not None:                      # questo giro era una prova
            if v > self.base * 1.1:                     # meglio: si tiene e si riprova subito nella stessa direzione
                self.base, self.giri = v, self.OGNI
            else:                                       # non meglio: si torna indietro, la prossima volta l'altra direzione
                self.n, self.su, self.giri = self.prima, not self.su, 0
            self.prima = None
        else:
            self.base = v
            self.giri += 1
        if self.prima is None and self.giri >= self.OGNI:
            nuovo = min(self.n * 2, MASSIMO) if self.su else max(self.n // 2, MINIMO)
            if nuovo == self.n:                         # al limite: si prova dall'altra parte
                self.su = not self.su
                nuovo = min(self.n * 2, MASSIMO) if self.su else max(self.n // 2, MINIMO)
            if nuovo != self.n:
                self.prima, self.n = self.n, nuovo
        if self.n != self.storia[-1]:
            self.storia.append(self.n)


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
    _avanza(stato, fase="conto", fatti=0, totale=0, byte_fatti=0, byte_totale=0, msg="", lento=False, piena=0)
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
    piena = _piu_piena(src)
    _avanza(stato, piena=piena)
    t = _copia_molti([(r, os.path.join(archivio, r), os.path.join(radice, r), src[r][0], None) for r in da_copiare],
                     stato, ferma, sorveglia=piena >= PIENA and di_rete(dest))
    errori, esempi, fatti, fatti_b = t["errori"], t["esempi"], t["fatti"], t["byte"]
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
                 "tolti": len(via), "errori": errori, "esempi": esempi, "durata": round(time.time() - t0), "avviso": avviso,
                 "paralleli": t.get("paralleli"), "lento": t.get("lento", False), "piena": piena}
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
    lavori = []
    for r in da_copiare:
        dst = os.path.join(archivio, r)
        prima = (lambda d=dst, p=os.path.join(parte, r): _sposta(d, p)) if r in gia else None
        lavori.append((r, os.path.join(radice, r), dst, src[r][0], prima))
    messi_da_parte = sum(1 for r in da_copiare if r in gia)
    t = _copia_molti(lavori, stato, ferma)
    errori, esempi, fatti, fatti_b = t["errori"], t["esempi"], t["fatti"], t["byte"]
    return {"copiati": fatti - errori, "byte": fatti_b, "da_parte": messi_da_parte, "cartella_da_parte": parte if messi_da_parte else "",
            "errori": errori, "esempi": esempi}
