"""Modelli pesanti (SigLIP per la ricerca per significato, opus-mt per tradurre le ricerche) in un PROCESSO A PARTE,
che parte alla prima richiesta e si chiude da solo dopo INATTIVO secondi senza richieste.

Perché: caricati nel programma restavano in memoria finché OpenHoop era aperto (~3 GB di RAM e ~2,3 GB di scheda
video per SigLIP, più le impronte di Telegram sulla scheda video), e Python non restituisce la RAM a Windows nemmeno
scaricandoli. Un processo che si chiude invece la restituisce tutta.

Uso dal programma:  modelli.testo("volpe") -> vettore float32 normalizzato
                    modelli.immagine(img_PIL) -> idem
                    modelli.file([percorsi]) -> (indici riusciti, matrice float16 normalizzata)
                    modelli.punteggi(percorso_npy, v) -> coseni con tutte le righe del file (.npy float16)
                    modelli.traduci(nome_modello, testo) -> testo inglese
Le richieste arrivano in parallelo (un thread per richiesta): sulla scheda video un calcolo alla volta, sul
processore insieme (una ricerca non aspetta i secondi di un'immagine in sottofondo).
"""
import os
import secrets
import subprocess
import sys
import threading
import time
from multiprocessing.connection import Client, Listener

INATTIVO = int(os.environ.get("OPENHOOP_MODELLI_INATTIVO") or 300)   # secondi senza richieste: poi si chiude
MODELLO = "google/siglip2-so400m-patch16-384"
_S = {"proc": None, "ind": None, "chiave": None, "dev": None}
_LOCK = threading.Lock()


# ---------------- lato programma ----------------
def _avvia():
    with _LOCK:
        p = _S["proc"]
        if p is not None and p.poll() is None:
            return _S["ind"], _S["chiave"]
        # un programma a sé (non multiprocessing: su Windows ricaricherebbe tutto il programma principale, ~10 s in più)
        import socket
        chiave = secrets.token_bytes(24)
        with socket.socket() as so:                         # una porta libera, scelta qui
            so.bind(("127.0.0.1", 0))
            porta = so.getsockname()[1]
        p = subprocess.Popen([sys.executable, os.path.abspath(__file__), "--servi", str(porta)], stdin=subprocess.PIPE,
                             stdout=subprocess.DEVNULL, cwd=os.path.dirname(os.path.abspath(__file__)),
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        p.stdin.write(chiave.hex().encode() + b"\n")
        p.stdin.flush()                                     # stdin resta aperto: quando il programma muore, lui esce
        ind = ("127.0.0.1", porta)
        for _ in range(600):                                # pronto quando accetta collegamenti (~1-3 s)
            if p.poll() is not None:
                raise RuntimeError("il processo dei modelli si è chiuso subito")
            try:
                with socket.create_connection(ind, timeout=0.5):
                    break
            except OSError:
                time.sleep(0.1)
        _S.update(proc=p, ind=ind, chiave=chiave)
        return ind, chiave


def chiedi(cosa, *args):
    for tentativo in range(3):
        ind, chiave = _avvia()
        try:
            with Client(ind, authkey=chiave) as c:
                c.send((cosa, args))
                ok, ris = c.recv()
        except (ConnectionError, EOFError, OSError):
            # si era appena chiuso per inattività (o è caduto): si aspetta che esca e si riparte
            p = _S["proc"]
            if p is not None:
                try:
                    p.wait(5)
                except subprocess.TimeoutExpired:
                    p.kill()
            continue
        if ok:
            return ris
        raise RuntimeError(ris)
    raise RuntimeError("il processo dei modelli non risponde")


def attivo():
    p = _S["proc"]
    return p is not None and p.poll() is None


def testo(q):
    return chiedi("testo", q)


def immagine(img):
    return chiedi("immagine", img.convert("RGB"))


def file(percorsi):
    return chiedi("file", list(percorsi))


def punteggi(percorso, v):
    return chiedi("punteggi", percorso, v)


def traduci(nome_modello, t):
    return chiedi("traduci", nome_modello, t)


def dispositivo():
    if _S["dev"] is None:
        _S["dev"] = chiedi("dispositivo")
    return _S["dev"]


def chiudi():
    """All'uscita del programma (il processo è daemon: si chiude comunque col programma)."""
    p = _S["proc"]
    if p is not None and p.poll() is None:
        p.terminate()


# ---------------- lato processo dei modelli ----------------
def _servi():
    import numpy as np
    chiave = bytes.fromhex(sys.stdin.readline().strip())
    # librerie pesanti nel thread PRINCIPALE, prima di accettare richieste: caricate dentro un thread secondario
    # (la prima richiesta) le DLL di scipy/BLAS si bloccavano per sempre su Windows (visto con faulthandler)
    import torch  # noqa: F401
    import scipy.linalg  # noqa: F401
    import transformers.modeling_utils  # noqa: F401
    from transformers import AutoModel, AutoProcessor, MarianMTModel, MarianTokenizer  # noqa: F401
    from PIL import Image  # noqa: F401
    lst = Listener(("127.0.0.1", int(sys.argv[sys.argv.index("--servi") + 1])), authkey=chiave)

    def guardia():                                         # il programma si è chiuso (stdin finito): si esce
        try:
            sys.stdin.read()
        finally:
            os._exit(0)
    threading.Thread(target=guardia, daemon=True).start()
    st = {"ultimo": time.time(), "attivi": 0, "siglip": None, "trad": {}, "E": {}}
    lk = threading.Lock()
    gpu = threading.Lock()
    carica = threading.Lock()

    def custode():
        while True:
            time.sleep(10)
            with lk:
                fermo = st["attivi"] == 0 and time.time() - st["ultimo"] > INATTIVO
            if fermo:
                os._exit(0)
    threading.Thread(target=custode, daemon=True).start()

    def siglip():
        import torch
        with carica:
            if st["siglip"] is None:
                from transformers import AutoModel, AutoProcessor
                dev = "cuda" if torch.cuda.is_available() else "cpu"
                if dev == "cpu":
                    torch.set_num_threads(max(2, (os.cpu_count() or 4) // 2))
                tipo = torch.float16 if dev == "cuda" else torch.float32
                m = AutoModel.from_pretrained(MODELLO, dtype=tipo).to(dev, dtype=tipo).eval()
                st["siglip"] = (m, AutoProcessor.from_pretrained(MODELLO), dev)
        return st["siglip"]

    def vett(o):
        import torch
        return o if torch.is_tensor(o) else (o.pooler_output if getattr(o, "pooler_output", None) is not None else o[0])

    def blocco(dev):                                       # scheda video: uno alla volta; processore: insieme
        import contextlib
        return gpu if dev == "cuda" else contextlib.nullcontext()

    def emb_testo(q):
        import torch
        m, p, dev = siglip()
        x = p(text=[q.lower()], padding="max_length", max_length=64, return_tensors="pt").to(dev)
        with blocco(dev), torch.no_grad():
            v = vett(m.get_text_features(**x)).float().cpu().numpy()[0]
        return (v / np.linalg.norm(v)).astype(np.float32)

    def emb_immagine(img):
        import torch
        m, p, dev = siglip()
        x = p(images=[img], return_tensors="pt")
        with blocco(dev), torch.no_grad():
            v = vett(m.get_image_features(pixel_values=x["pixel_values"].to(dev, m.dtype))).float().cpu().numpy()[0]
        return (v / np.linalg.norm(v)).astype(np.float32)

    def emb_file(percorsi):
        """Miniature dal disco: 384×384 bilineare come il processore SigLIP (coseno 0,9999), normalizzate sulla
        scheda video: ~120 immagini/s invece di ~50 col processore ufficiale."""
        import torch
        from concurrent.futures import ThreadPoolExecutor
        from PIL import Image
        m, _p, dev = siglip()

        def apri(f):
            try:
                im = Image.open(f)
                im.draft("RGB", (384, 384))
                return np.asarray(im.convert("RGB").resize((384, 384), Image.BILINEAR))
            except Exception:
                return None
        with ThreadPoolExecutor(6) as ex:
            imm = list(ex.map(apri, percorsi))
        ok = [k for k, a in enumerate(imm) if a is not None]
        if not ok:
            return [], np.zeros((0, 1152), np.float16)
        x = torch.from_numpy(np.stack([imm[k] for k in ok])).to(dev).permute(0, 3, 1, 2)
        with blocco(dev), torch.no_grad():
            v = vett(m.get_image_features(pixel_values=x.to(m.dtype).div_(127.5).sub_(1))).float().cpu().numpy()
        return ok, (v / np.linalg.norm(v, axis=1, keepdims=True)).astype(np.float16)

    def punt(percorso, v):
        """Coseni con tutte le impronte di un file .npy (float16). Sulla scheda video il file resta caricato finché
        il processo vive (~10 ms a ricerca); sul processore a pezzi, senza copia float32 intera.
        Letto tutto e richiuso, MAI mappato: su Windows un file mappato non si può sostituire (le impronte nuove
        di Telegram non si salvavano: «Accesso negato» su significato.npy)."""
        import torch
        _m, _p, dev = siglip()
        firma = (os.path.getmtime(percorso), os.path.getsize(percorso))
        c = st["E"].get(percorso)
        if c is None or c[0] != firma:
            st["E"].pop(percorso, None)
            E = np.load(percorso)
            T = torch.from_numpy(E).to("cuda") if dev == "cuda" else None
            if T is not None:
                E = None                                   # sulla scheda video basta la copia lì
            st["E"][percorso] = c = (firma, E, T)
        _f, E, T = c
        if T is not None:
            with gpu:
                return (T @ torch.from_numpy(np.asarray(v, np.float16)).to("cuda")).float().cpu().numpy()
        v = np.asarray(v, np.float32)
        return np.concatenate([np.asarray(E[i:i + 20000], np.float32) @ v for i in range(0, len(E), 20000)]) if len(E) else np.zeros(0, np.float32)

    def traduci(nome, t):
        import torch
        with carica:
            if nome not in st["trad"]:
                from transformers import MarianMTModel, MarianTokenizer
                st["trad"][nome] = (MarianTokenizer.from_pretrained(nome), MarianMTModel.from_pretrained(nome).float().eval())
        tok, m = st["trad"][nome]
        with torch.no_grad():
            out = m.generate(**tok([t], return_tensors="pt"), max_new_tokens=32, num_beams=4)
        return tok.decode(out[0], skip_special_tokens=True)

    def dispositivo():
        import torch
        return "cuda" if torch.cuda.is_available() else "cpu"

    FUN = {"testo": emb_testo, "immagine": emb_immagine, "file": emb_file, "punteggi": punt, "traduci": traduci,
           "dispositivo": dispositivo}

    def gestisci(conn):
        with lk:
            st["attivi"] += 1
        try:
            cosa, args = conn.recv()
            try:
                conn.send((True, FUN[cosa](*args)))
            except Exception as e:
                conn.send((False, f"{type(e).__name__}: {e}"))
        except (EOFError, OSError):
            pass
        finally:
            conn.close()
            with lk:
                st["attivi"] -= 1
                st["ultimo"] = time.time()

    while True:
        try:
            conn = lst.accept()
        except Exception:
            continue
        threading.Thread(target=gestisci, args=(conn,), daemon=True).start()


if __name__ == "__main__" and "--servi" in sys.argv:
    _servi()
