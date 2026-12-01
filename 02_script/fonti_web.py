"""Da dove viene un disegno scaricato: la pagina del sito, con titolo, descrizione e foto.

Per ora forum.embroideres.com. Il browser (Brave, Chrome) segna nel file scaricato solo il sito di provenienza
(Zone.Identifier: HostUrl), non la pagina: la pagina si ritrova dalla mappa del sito (sitemap, permessa da
robots.txt) confrontando il nome dello zip con l'indirizzo, e tra più pagine con lo stesso nome vince quella con la
stessa dimensione del file («File Size 984.11 kB»). Si leggono solo pagine /files/file/ e le immagini /uploads/,
mai i download (?do=, vietato da robots.txt): il file lo scarica la persona nel suo browser.
Ci si presenta come «OpenHoop» (con un finto browser il sito risponde 403: non va aggirato).
"""
import json
import os
import re
import time
import urllib.parse
import urllib.request

UA = {"User-Agent": "OpenHoop"}
EMB = "forum.embroideres.com"
MAX_FOTO = 8
GIORNI_MAPPA = 7


def _leggi(url, massimo=8_000_000, timeout=30):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
        return r.read(massimo)


def sito_del_download(percorso):
    """Sito (e pagina, se il browser l'ha lasciata) da cui è stato scaricato il file. -> (host, referrer)"""
    try:
        testo = open(percorso + ":Zone.Identifier", encoding="utf-8", errors="replace").read()
    except OSError:
        return "", ""
    host = re.search(r"^HostUrl=(.+)$", testo, re.M)
    ref = re.search(r"^ReferrerUrl=(.+)$", testo, re.M)
    h = urllib.parse.urlparse(host.group(1).strip()).hostname if host else ""
    return (h or "").lower(), (ref.group(1).strip() if ref else "")


def _slug(s):
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def _mappa_embroideres(cache_dir):
    """Indirizzi di tutte le pagine dei file (/files/file/NNN-nome/), tenuti una settimana nella cache."""
    f = os.path.join(cache_dir, "embroideres_pagine2.json")        # [[indirizzo, «AAAA-MM-GG» ultima modifica]]
    try:
        if time.time() - os.path.getmtime(f) < GIORNI_MAPPA * 86400:
            return json.load(open(f, encoding="utf-8"))
    except (OSError, ValueError):
        pass
    indice = _leggi(f"https://{EMB}/sitemap.php").decode("utf-8", "replace")
    pagine = []
    for parte in re.findall(r"<loc>([^<]*sitemap_content_downloads_File_\d+)</loc>", indice):
        xml = _leggi(parte.replace("&amp;", "&")).decode("utf-8", "replace")
        pagine += [[u, d] for u, d in re.findall(
            r"<loc>(https://[^<]*/files/file/\d+-[^<]*)</loc>\s*(?:<lastmod>(\d{4}-\d\d-\d\d))?", xml)]
    os.makedirs(cache_dir, exist_ok=True)
    with open(f, "w", encoding="utf-8") as fh:
        json.dump(pagine, fh)
    return pagine


def _somiglianza(nome, slug):
    """Quanto del nome del file si ritrova nell'indirizzo, a pezzi di almeno 4 lettere: «frewalkduck1» ->
    «walk» + «duck» in «duckling-is-walking-in-the-rain…» = 1. Lo «fre»/«free» iniziale non conta."""
    n = re.sub(r"^(free?)", "", re.sub(r"[^a-z]", "", nome.lower()))
    p = re.sub(r"[^a-z]", "", slug.lower())
    if len(n) < 4:
        return 0.0
    presi, k = 0, 0
    while k < len(n):
        lung = 0
        for L in range(len(n) - k, 3, -1):           # il pezzo più lungo che parte da qui e sta nell'indirizzo
            if n[k:k + L] in p:
                lung = L
                break
        if lung:
            presi += lung
            k += lung
        else:
            k += 1
    return presi / len(n)


def _candidati(nome_file, pagine, soglia=0.6, quanti=8):
    """[(indirizzo, somiglianza, data)] dal più simile: prima i nomi identici, poi quelli abbreviati."""
    nome = os.path.splitext(os.path.basename(nome_file))[0]
    s = re.sub(r"-\d+$", "", _slug(nome))           # «nome (1).zip» del browser
    if len(s) < 4:
        return []
    out = []
    for u, data in pagine:
        m = re.search(r"/files/file/\d+-([^/]+)/?$", u)
        if not m:
            continue
        p = re.sub(r"-\d+$", "", m.group(1))         # «...-design-2»: stessa famiglia
        v = 2.0 if p == s else 1.5 if (s in p or p in s) else _somiglianza(nome, p)
        if v >= soglia:
            out.append((u, v, data))
    out.sort(key=lambda x: -x[1])
    return out[:quanti]


_MESI = {m: k for k, m in enumerate(("january", "february", "march", "april", "may", "june", "july", "august",
                                      "september", "october", "november", "december"), 1)}


def _date(testo):
    """Date «Submitted …» e «Updated …» della pagina (senza anno = quest'anno)."""
    import datetime as dt
    out = []
    for m in re.finditer(r"(?:Submitted|Updated)\s+([A-Z][a-z]+)\s+(\d{1,2})(?:,\s*(\d{4}))?", testo):
        mese = _MESI.get(m.group(1).lower())
        if mese:
            try:
                out.append(dt.date(int(m.group(3) or dt.date.today().year), mese, int(m.group(2))))
            except ValueError:
                pass
    return out


def _filtra_data(cand, dz):
    """Con la data dello zip: via le pagine ferme a prima che i file fossero preparati (la pagina nasce dopo), e a
    parità di nome prima quelle aggiornate più vicino a quella data. 55 pagine «butterfly» -> poche."""
    import datetime as dt
    if not dz:
        return cand
    def giorno(d):
        try:
            return dt.date.fromisoformat(d)
        except (TypeError, ValueError):
            return None
    tenuti = [c for c in cand if giorno(c[2]) is None or giorno(c[2]) >= dz - dt.timedelta(days=2)]
    return sorted(tenuti, key=lambda c: (-c[1], abs(((giorno(c[2]) or dz) - dz).days)))


def _data_zip(percorso):
    """Data del file più recente dentro lo zip (quando l'autore l'ha preparato)."""
    import datetime as dt
    import zipfile
    try:
        with zipfile.ZipFile(percorso) as z:
            return max(dt.date(*i.date_time[:3]) for i in z.infolist())
    except Exception:
        return None


def _byte(testo):
    m = re.search(r"File Size\s*([\d.,]+)\s*(B|kB|KB|MB|GB)", testo)
    if not m:
        return None
    n = float(m.group(1).replace(",", ""))
    return n * {"B": 1, "kB": 1024, "KB": 1024, "MB": 1024 ** 2, "GB": 1024 ** 3}[m.group(2)]


def _meta(html, k):
    import html as H
    m = re.search(rf'<meta property="og:{k}" content="([^"]*)"', html)
    return H.unescape(m.group(1)) if m else ""


def _pagina(url):
    """Le foto dei ricami fatti stanno in tre posti (il sito non è ordinato):
    - le immagini del file (lightbox «download_NNN»): ricami fatti MA anche il foglio del disegno;
    - le immagini allegate nelle recensioni e nei commenti (ipsAttachLink_image): foto di chi l'ha ricamato;
    - le immagini della galleria inserite nella descrizione (iframe «embed» -> pagina della galleria).
    Mai le miniature della colonna laterale (sono altri articoli del sito)."""
    html = _leggi(url).decode("utf-8", "replace")
    testo = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))
    galleria = re.findall(r'data-embed-src="(https://[^"]*/gallery/image/\d+-[^"/?]+)/?\?do=embed"', html)
    dirette = []
    for m in re.finditer(r'<a href="(https://[^"]*/uploads/[^"]+\.(?:jpe?g|png|webp|gif))"([^>]*)>', html):
        if "download_" in m.group(2):
            dirette.append((m.group(1), "scheda"))
        elif "ipsAttachLink_image" in m.group(2):
            dirette.append((m.group(1), "recensione"))
    return {"pagina": _meta(html, "url") or url, "titolo": _meta(html, "title"), "descrizione": _meta(html, "description"),
            "sito": EMB, "byte": _byte(testo), "date": _date(testo), "galleria": list(dict.fromkeys(galleria))[:MAX_FOTO],
            "foto": list(dict.fromkeys(dirette))[:MAX_FOTO * 2],
            "miniature": re.findall(r'data-ipslightbox-group="download_\d+"[^>]*>\s*<img[^>]*src="([^"]+)"', html)[:3]}


def _e_foglio(raw):
    """Il foglio del disegno (colori, misure: fondo e bordo bianchi), non una foto di un ricamo fatto: si tiene, ma
    si chiama «scheda» e va dopo le foto. Misurato: fogli bianco 60-64 %, bordo bianco 87-93 %; foto vere 0-10 % e 0 %."""
    try:
        import io
        import numpy as np
        from PIL import Image
        a = np.asarray(Image.open(io.BytesIO(raw)).convert("RGB").resize((96, 96))).astype(int)
    except Exception:
        return False
    bianco = (a.min(axis=2) > 232).mean()
    bordo = np.concatenate([a[:4].reshape(-1, 3), a[-4:].reshape(-1, 3), a[:, :4].reshape(-1, 3), a[:, -4:].reshape(-1, 3)])
    return bianco > 0.4 and (bordo.min(axis=1) > 232).mean() > 0.6


def _titolo_da_file(u):
    n = os.path.basename(urllib.parse.urlparse(u).path)
    n = re.sub(r"\.[0-9a-f]{20,}.*$", "", n)          # «nome.jpg.5c669…jpg» -> «nome.jpg»
    n = re.sub(r"\.(jpe?g|png|webp|gif)$", "", n, flags=re.I)
    n = re.sub(r"^(large|small|thumb)[.-]|(\.thumb)$", "", n)
    n = re.sub(r"^[0-9a-f]{20,}[-_ ]*", "", n)        # «36c64e92…-horse_flower…»
    return re.sub(r"[_\-]+", " ", n).strip()


def embroideres(percorso, cache_dir, simile=None):
    """Pagina di forum.embroideres.com del file scaricato, o None se non si trova con sicurezza.
    Prova: stessa dimensione del file (sicura), oppure nome simile + stessa data di pubblicazione dello zip
    (sulle pagine con più file la dimensione è il totale e non combacia)."""
    dim, dz = os.path.getsize(percorso), _data_zip(percorso)
    # con la data dello zip si può allargare: basta un pezzo del nome («butteflyfr10», scritto male -> «butte»),
    # tanto decide la data; le pagine più vecchie dello zip sono già scartate
    cand = _filtra_data(_candidati(percorso, _mappa_embroideres(cache_dir), soglia=0.4 if dz else 0.6, quanti=400), dz)
    if not cand:
        return None
    per_data = []
    for u, v, _d in cand[:25 if dz else 6]:
        try:
            p = _pagina(u)
        except Exception:
            continue
        if p["byte"] and abs(p["byte"] - dim) <= max(1024, dim * 0.002):
            return p                                # stessa dimensione: è lei
        time.sleep(0.2)                             # gentili col sito
        if dz and any(abs((d - dz).days) <= 2 for d in p.pop("date", [])):
            per_data.append((v, p))
        elif len(cand) == 1 and v >= 2.0:
            per_data.append((v - 1, p))             # unico nome identico: va bene anche senza data
    if per_data:
        return max(per_data, key=lambda x: x[0])[1]
    if simile:
        return _per_immagine(percorso, cache_dir, simile)
    return None


def _per_immagine(percorso, cache_dir, simile):
    """Ultima prova (nome vago come «cats_all», .pes senza data): le pagine con un nome un po' simile e le loro
    immagini confrontate col disegno (impronta SigLIP). Vince solo se somiglia chiaramente più delle altre.
    Misurato: pagina giusta 0,72-0,77, la seconda 0,03-0,06 sotto."""
    voti = []
    tutti = _candidati(percorso, _mappa_embroideres(cache_dir), soglia=0.5, quanti=400)
    for u, _v, _d in _filtra_data(tutti, _data_zip(percorso))[:30]:
        try:
            p = _pagina(u)
            v = max((simile(_leggi(x, 2_000_000)) for x in p.get("miniature", [])), default=0.0)
        except Exception:
            continue
        voti.append((v, p))
        time.sleep(0.2)                             # gentili col sito
    voti.sort(key=lambda x: -x[0])
    if voti and voti[0][0] >= 0.70 and (len(voti) == 1 or voti[0][0] - voti[1][0] >= 0.025):
        return voti[0][1]
    return None


def scarica_foto(info):
    """Foto dei ricami fatti e scheda del disegno: [(nome_file, byte, titolo, descrizione, "foto"|"scheda")]. La pagina della galleria (senza
    «?do=», permessa) dà la foto grande e chi l'ha ricamata."""
    import hashlib
    voci = []                                       # (url immagine, titolo, descrizione)
    for u in info.get("galleria", []):
        try:
            html = _leggi(u + "/").decode("utf-8", "replace")
        except Exception:
            continue
        img = _meta(html, "image")
        if img and "/uploads/" in img:
            voci.append((img, _meta(html, "title"), _meta(html, "description")))
    for img, dove in info.get("foto", []):
        voci.append((img, _titolo_da_file(img), "da una recensione" if dove == "recensione" else ""))
    out, visti, nomi = [], set(), set()
    for img, titolo, descr in voci:
        if len(out) >= MAX_FOTO:
            break
        try:
            raw = _leggi(img, 8_000_000)
        except Exception:
            continue
        h = hashlib.sha1(raw).hexdigest()
        if h in visti:
            continue
        visti.add(h)
        tipo = "scheda" if _e_foglio(raw) else "foto"
        if tipo == "scheda" and info.get("titolo"):
            titolo = info["titolo"]                 # il foglio porta il nome del disegno, non quello del file
        titolo = titolo or tipo
        est = os.path.splitext(urllib.parse.urlparse(img).path)[1].lower()
        est = est if est in (".jpg", ".jpeg", ".png", ".webp", ".gif") else ".jpg"
        base = tipo + " - " + re.sub(r'[\\/:*?"<>|]+', " ", titolo).strip()[:80]
        nome, k = base + est, 2
        while nome.lower() in nomi:
            nome, k = f"{base} ({k}){est}", k + 1
        nomi.add(nome.lower())
        out.append((nome, raw, titolo, descr, tipo))
    return sorted(out, key=lambda x: x[4] == "scheda")      # prima le foto dei ricami fatti


def da_dove(percorso, cache_dir, simile=None):
    """Informazioni sulla provenienza di un file appena scaricato (None se il sito non è tra quelli conosciuti)."""
    host, ref = sito_del_download(percorso)
    if host == EMB or EMB in ref:
        return embroideres(percorso, cache_dir, simile)
    return None
