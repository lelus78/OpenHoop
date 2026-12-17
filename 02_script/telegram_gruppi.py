"""Disegni da ricamo condivisi nei gruppi/canali Telegram dell'utente (Telethon, con il SUO account).

Formati da ricamo, anteprima disegnata dal
file stesso (anteprima_bella) quando nel gruppo non c'è una foto, «Metti in libreria» passa dall'importazione.
Tutto in %APPDATA%\\OpenHoop\\telegram\\: credenziali.json (api_id/api_hash da my.telegram.org), sessione,
impostazioni.json (gruppi scelti), indice.json (file trovati), registro\\ (dati grezzi dei messaggi), min\\ (anteprime).
Nei gruppi si legge soltanto: un file si scarica solo quando l'utente lo chiede.
Anteprima di un file = foto dello stesso album, o foto mandata vicino dalla stessa persona, o il disegno stesso
(scaricato se piccolo, o preso dentro lo zip), o la miniatura di Telegram.
"""
import asyncio
import collections
import io
import json
import os
import re
import threading
import time
import zipfile

import config as CONFIG

DIR = os.environ.get('OPENHOOP_TELEGRAM') or os.path.join(CONFIG.CARTELLA, 'telegram')   # variabile: prove
LATO_MIN = 520
# nomi che non dicono niente: si usa la descrizione del messaggio
GENERICO = re.compile(r'^\W*$|画板|artboard|untitled|unsaved|senza titolo|^(progetto|file|design|disegno|layer|livello|'
                      r'img|image|dsc|photo)[\s_-]*\d*$|^[0-9a-f]{16,}$|^\d+$', re.I)
_SUFFISSI = re.compile(r'[\s_\-.()]*(pes|dst|jef|exp|vp3|hus|xxx|vip|sew|pec|zip|rar|7z|png|jpe?g|webp)$', re.I)


def titolo(nome):
    s = os.path.splitext(nome)[0]
    for _ in range(2):
        s = _SUFFISSI.sub('', s)
    s = re.sub(r'[_+]+', ' ', s).strip(' -')
    return s[:1].upper() + s[1:] if s else nome


def norma(nome):
    s = os.path.splitext(nome)[0].lower()
    for _ in range(2):
        s = _SUFFISSI.sub('', s)
    return re.sub(r'[\s_\-.]+', ' ', s).strip()
DIR_MIN = os.path.join(DIR, 'min')
SESSIONE = os.path.join(DIR, 'sessione')
F_CRED = os.path.join(DIR, 'credenziali.json')
F_IMP = os.path.join(DIR, 'impostazioni.json')
F_INDICE = os.path.join(DIR, 'indice.json')
F_RIASSUNTO = os.path.join(DIR, 'indice_riassunto.json')

# formati da ricamo (gli stessi di riordina.FORMATI, più quelli che si trovano spesso nei gruppi) + archivi
RICAMO = {'.pes', '.dst', '.jef', '.exp', '.vp3', '.xxx', '.hus', '.vip', '.sew', '.pec', '.pcs', '.shv', '.jpx',
          '.tbf', '.u01', '.10o', '.100', '.pcm', '.pcq', '.dat', '.emb', '.art', '.csd', '.dsb', '.dsz', '.ksm', '.gnc'}
ARCHIVI = {'.zip', '.rar', '.7z'}
ESTENSIONI = RICAMO | ARCHIVI
LEGGIBILI = {'.pes', '.dst', '.jef', '.exp', '.vp3', '.xxx', '.hus', '.vip', '.sew', '.pec', '.pcs', '.shv', '.jpx',
             '.tbf', '.u01', '.10o', '.100', '.pcm', '.pcq', '.dsb', '.dsz', '.ksm', '.gnc'}   # pyembroidery li legge
PICCOLO_RICAMO = 3_000_000   # file da ricamo sotto questa misura: si scaricano per disegnarne l'anteprima
IMMAGINI_FILE = {'image/jpeg', 'image/png', 'image/webp'}
VERSIONE_INDICE = 9   # regole dell'abbinamento: cambiandola all'avvio si ricalcola dal registro (secondi, senza Telegram). Storia in NOTE.md
VICINI = 4            # messaggi prima/dopo in cui cercare la foto del lavoro
VICINI_SECONDI = 900  # ... mandata dalla stessa persona entro 15 minuti

STATO = {'fase': '', 'fatti': 0, 'totale': 0, 'errore': '', 'attivo': False}
SCARICO = {'nome': '', 'fatti': 0, 'totale': 0}   # «Metti in libreria»: il file che si sta scaricando
MODIFICHE = [0]   # cresce a ogni salvataggio dell'indice: il server rifà l'elenco per la pagina solo se è cambiato


def _registro():
    """Avvisi di Telethon (es. "sleeping for 60s" = attesa imposta da Telegram) in telegram\\telegram.log."""
    import logging
    import logging.handlers
    try:
        os.makedirs(DIR, exist_ok=True)
        # al massimo ~10 MB (prima cresceva per sempre: 56 MB dopo pochi giorni)
        class Ruota(logging.handlers.RotatingFileHandler):
            def doRollover(self):        # file tenuto da un altro processo (il programma vecchio che si chiude): dopo
                try:
                    super().doRollover()
                except OSError:
                    if self.stream is None:
                        self.stream = self._open()

            def handleError(self, record):
                pass                     # niente tracce di errore nel registro di OpenHoop
        h = Ruota(os.path.join(DIR, 'telegram.log'), maxBytes=5_000_000, backupCount=1, encoding='utf-8', delay=True)
        h.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(message)s'))
        lg = logging.getLogger('telethon')
        lg.setLevel(logging.INFO)
        lg.addHandler(h)
        lg.propagate = False
    except OSError:
        pass


if __import__('multiprocessing').current_process().name == 'MainProcess':
    _registro()                          # i processi del disegno non aprono il registro (la rotazione falliva)

_LOOP = None
_CLIENT = {'c': None, 'utente': '', 'telefono': ''}
_BLOCCO = threading.Lock()
_INDICE = {'file': {}, 'ultimo': {}, 'aggiornato': 0, 'riprova': 0, 'caricato': False, 'n': 0}
# L'indice (~200 MB su disco, ~800 MB in memoria) si carica solo quando serve (pagina Telegram, lettura, «Metti in
# libreria») e il programma lo rilascia dopo un po' che nessuno lo usa (rilascia()). Data dell'ultima lettura e numero
# di file stanno anche in F_RIASSUNTO (pochi byte): la ricerca automatica e lo stato non devono caricarlo.
USATO = [0.0]
_CARICA_LOCK = threading.Lock()
RIPROVA = 2          # alzandolo, le anteprime fallite (da archivio e foto del lavoro) si riprovano una volta
LIMITE_PEZZO = 120   # secondi: un pezzo di file che non arriva (DC lontano che si scollega) si salta
_DENTRO = {}   # id file -> contenuto letto prima che l'indice venisse rifatto
_MSG = {}   # (chat, id) -> messaggio già letto nella scansione: le anteprime si scaricano senza richiederlo


def disponibile():
    try:
        import telethon  # noqa: F401
        return True
    except ImportError:
        return False


try:
    import orjson                        # l'indice pesa ~200 MB: scrittura 0,4 s invece di 2,9 (e il programma non si ferma)
except ImportError:
    orjson = None


def _leggi_json(p, predef):
    try:
        if orjson:
            with open(p, 'rb') as f:
                return orjson.loads(f.read())
        with open(p, encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return predef


def _scrivi_json(p, dati):
    os.makedirs(DIR, exist_ok=True)
    tmp = p + '.tmp'
    if orjson:
        with open(tmp, 'wb') as f:
            f.write(orjson.dumps(dati, option=orjson.OPT_NON_STR_KEYS))
    else:
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(dati, f, ensure_ascii=False)
    # Windows: l'antivirus o l'indicizzazione tengono il file un attimo (WinError 32/5) e la lettura dei gruppi
    # si fermava del tutto. Si riprova per qualche secondo.
    for i in range(20):
        try:
            os.replace(tmp, p)
            return
        except PermissionError:
            if i == 19:
                raise
            time.sleep(0.25 * (i + 1) if i < 8 else 2)


def carica():
    d = _leggi_json(F_INDICE, None)
    for i in range(10):                  # file tenuto un attimo dall'antivirus: si riprova, MAI considerarlo vuoto
        if d is not None or not os.path.exists(F_INDICE):
            break
        time.sleep(0.5 * (i + 1))
        d = _leggi_json(F_INDICE, None)
    if d is None:
        if os.path.exists(F_INDICE):
            raise RuntimeError('indice di Telegram illeggibile: riprova tra poco')
        d = {}
    rifare = d.get('versione') != VERSIONE_INDICE
    if rifare and not _registro_completo():
        # manca il registro (prima volta): si tiene l'elenco vecchio finché la lettura non lo ricostruisce
        rifare = False
    if rifare:
        # regole nuove: quello che non dipende dalle regole (dentro gli archivi, anteprime da zip) si tiene
        _DENTRO.update({k: x for k, x in d.get('file', {}).items()
                        if x.get('contenuto', {}).get('v') == CONTENUTO_V or x.get('anteprima_da') == 'zip'})
        _VISTI.update({k: x['visto'] for k, x in d.get('file', {}).items() if x.get('visto')})
        d = {**d, 'file': {}}
    _INDICE.update(file=d.get('file', {}), ultimo=d.get('ultimo', {}), aggiornato=d.get('aggiornato', 0),
                   riprova=d.get('riprova', 0))
    _INDICE['caricato'] = True          # da qui si può salvare (ricalcola salva l'indice rifatto)
    if _INDICE['riprova'] < RIPROVA:
        # fino alla 1.0.19 le anteprime da zip/rar/7z usavano messaggi letti ore prima: «file reference
        # expired» su quasi tutti, segnati come fatti. Si riprovano una volta.
        for x in _INDICE['file'].values():
            if x.get('anteprima_zip') == '':
                x.pop('anteprima_zip')
                if x.get('ricamo') == {}:
                    x.pop('ricamo')
            if x.get('foto_msg') and not x.get('anteprima_da') and not x.get('miniatura'):
                x['anteprima_da'] = 'foto'     # foto «vuote» per il difetto di Telethon sulle misure: si riprovano
        _INDICE['riprova'] = RIPROVA
    _ripara_disegni()
    if rifare and ricalcola():          # dal registro, senza Telegram
        _DENTRO.clear()
    MODIFICHE[0] += 1                   # indice (ri)caricato: l'elenco per la pagina si rifà (prima restava quello vecchio)
    _INDICE.update(caricato=True, n=len(_INDICE['file']))


def caricato():
    return _INDICE['caricato']


def assicura():
    """L'indice in memoria (si carica la prima volta che serve: 1-3 s)."""
    USATO[0] = time.time()
    if not _INDICE['caricato']:
        with _CARICA_LOCK:
            if not _INDICE['caricato']:
                carica()


def rilascia():
    """Libera la memoria dell'indice (lo chiama il programma dopo un po' che nessuno lo usa). Mai durante una lettura
    o uno scaricamento."""
    if STATO['attivo'] or SCARICO.get('nome'):
        return False
    with _CARICA_LOCK:
        if not _INDICE['caricato']:
            return False
        _INDICE.update(file={}, caricato=False)
        _DENTRO.clear()
        _MSG.clear()
        MODIFICHE[0] += 1
    import gc
    gc.collect()
    return True


def _ripara_disegni():
    """Disegni (e miniature) segnati nell'indice ma non più sul disco: si tolgono, così la pagina non mostra
    riquadri vuoti, e i disegni dai punti si rifanno in sottofondo, per ultimi (vedi _anteprime_ricamo)."""
    try:
        ci_sono = set(os.listdir(DIR_MIN))
    except OSError:
        return
    n = 0
    for x in _INDICE['file'].values():
        d = x.get('disegno')
        if d and os.path.basename(d) not in ci_sono:
            x.pop('disegno')
            if x.get('miniatura') == d:
                x.pop('miniatura')
                x['anteprima_da'] = ''
            if (x.get('ricamo') or {}).get('firma'):
                x['ridisegna'] = True
            n += 1
        elif x.get('miniatura') and os.path.basename(x['miniatura']) not in ci_sono:
            x.pop('miniatura')
            if x.get('anteprima_da') == 'foto':
                pass                                        # la foto si riscarica (anteprima_da resta 'foto')
            n += 1
    if n:
        print(f'telegram: {n} anteprime mancanti sul disco, da rifare', flush=True)


def impostazioni():
    return {'gruppi': [], 'cartella': '', **_leggi_json(F_IMP, {})}


def salva_impostazioni(**k):
    imp = impostazioni()
    imp.update(k)
    _scrivi_json(F_IMP, imp)
    return imp


def cartella_download():
    """Dove arrivano i file prima di entrare in libreria (poi si cancellano: in libreria c'è la copia).
    NON la cartella Download: OpenHoop la osserva e importerebbe due volte."""
    return os.path.join(DIR, 'scaricati')


def credenziali():
    c = _leggi_json(F_CRED, {})
    return c if c.get('api_id') and c.get('api_hash') else None


def salva_credenziali(api_id, api_hash):
    api_id = str(api_id).strip()
    api_hash = str(api_hash).strip()
    if not api_id.isdigit() or not re.fullmatch(r'[0-9a-f]{32}', api_hash):
        raise ValueError('api_id deve essere un numero e api_hash 32 caratteri esadecimali (da my.telegram.org)')
    _scrivi_json(F_CRED, {'api_id': int(api_id), 'api_hash': api_hash})
    _CLIENT['c'] = None


# ---------- client in un thread con il suo event loop (il server HTTP è sincrono)

def _loop():
    global _LOOP
    if _LOOP is None:
        _LOOP = asyncio.new_event_loop()
        threading.Thread(target=_LOOP.run_forever, daemon=True, name='telegram').start()
    return _LOOP


def _esegui(coro, attesa=120):
    return asyncio.run_coroutine_threadsafe(coro, _loop()).result(attesa)


async def _client():
    from telethon import TelegramClient
    if _CLIENT['c'] is None:
        cr = credenziali()
        if not cr:
            raise RuntimeError('mancano api_id e api_hash')
        os.makedirs(DIR, exist_ok=True)
        _CLIENT['c'] = TelegramClient(SESSIONE, cr['api_id'], cr['api_hash'], flood_sleep_threshold=180,
                                      device_model='OpenHoop', app_version='1.0')
    c = _CLIENT['c']
    if not c.is_connected():
        await c.connect()
    return c


async def _a_stato():
    c = await _client()
    if not await c.is_user_authorized():
        return False
    if not _CLIENT['utente']:
        me = await c.get_me()
        _CLIENT['utente'] = ' '.join(x for x in (me.first_name, me.last_name) if x) or (me.username or '')
    return True


def stato():
    out = {'disponibile': disponibile(), 'credenziali': bool(credenziali()), 'connesso': False, 'utente': '',
           'gruppi': impostazioni()['gruppi'], 'lavoro': STATO, 'scarico': SCARICO,
           'file': len(_INDICE['file']) if _INDICE['caricato'] else _INDICE['n'], 'aggiornato': _INDICE['aggiornato']}
    if out['disponibile'] and out['credenziali']:
        try:
            out['connesso'] = _esegui(_a_stato(), 30)
            out['utente'] = _CLIENT['utente']
        except Exception as e:
            out['errore'] = str(e)
    return out


def invia_codice(telefono):
    async def f():
        c = await _client()
        await c.send_code_request(telefono)
    _CLIENT['telefono'] = telefono.strip()
    _esegui(f())


def accedi(codice='', password=''):
    """-> 'ok' | 'password' (serve la verifica in due passaggi)."""
    from telethon.errors import SessionPasswordNeededError

    async def f():
        c = await _client()
        try:
            if password:
                await c.sign_in(password=password)
            else:
                await c.sign_in(_CLIENT['telefono'], codice.strip())
        except SessionPasswordNeededError:
            return 'password'
        return 'ok'
    return _esegui(f())


def esci():
    async def f():
        c = await _client()
        await c.log_out()
    try:
        _esegui(f())
    finally:
        _CLIENT.update(c=None, utente='')


def gruppi():
    """Gruppi e canali dell'utente (non le chat private)."""
    async def f():
        c = await _client()
        out = []
        async for d in c.iter_dialogs():
            if d.is_group or d.is_channel:
                out.append({'id': d.id, 'nome': d.name or '?', 'tipo': 'canale' if d.is_channel and not d.is_group else 'gruppo'})
        return out
    return _esegui(f(), 300)


# ---------- trova altri gruppi
# Sola lettura, tranne «Iscriviti» (solo col clic dell'utente). 1) tra i SUOI gruppi quelli dove girano davvero file
# da ricamo (ricerca globale di Telegram sui suoi messaggi); 2) canali e gruppi PUBBLICI trovati per parole in più
# lingue, letti senza iscriversi (ultimi messaggi: quanti file utili, archivi, foto, quando l'ultimo).
CERCA_FILE = ('pes', 'dst', 'jef', 'vp3', 'exp', 'hus', 'xxx', 'vip')
CERCA_PAROLE = ('ricamo', 'ricami', 'ricamo a macchina', 'embroidery designs', 'machine embroidery',
                'embroidery files', 'pes embroidery', 'free embroidery', 'bordados', 'matrizes bordado',
                'matrices bordado', 'broderie machine', 'stickdateien', 'вышивка дизайны')
FILE_UTILI = RICAMO
CERCA = {'attivo': False, 'fase': '', 'fatti': 0, 'totale': 0, 'errore': '', 'tuoi': [], 'pubblici': [], 'quando': 0}


def _tipo_chat(e):
    return 'canale' if getattr(e, 'broadcast', False) else 'gruppo'


def cerca_gruppi():
    """In sottofondo (1-3 minuti). Risultato in CERCA['tuoi'] e CERCA['pubblici']."""
    if CERCA['attivo']:
        return False
    CERCA.update(attivo=True, errore='', fase='Telegram: cerco i file nei tuoi gruppi', fatti=0, totale=0)

    async def f():
        from telethon import functions, utils
        from telethon.tl.types import InputMessagesFilterDocument
        c = await _client()
        miei, ids_miei = {}, set()
        async for d in c.iter_dialogs():
            if d.is_group or d.is_channel:
                miei[d.id] = {'id': d.id, 'nome': d.name or '?', 'tipo': 'canale' if d.is_channel and not d.is_group else 'gruppo'}
                ids_miei.add(getattr(d.entity, 'id', None))
        conta = collections.Counter()
        CERCA['totale'] = len(CERCA_FILE)
        for q in CERCA_FILE:
            try:
                async for m in c.iter_messages(None, search=q, filter=InputMessagesFilterDocument, limit=300):
                    n = (m.file.name or '') if m.file else ''
                    if m.chat_id in miei and os.path.splitext(n)[1].lower() in FILE_UTILI:
                        conta[m.chat_id] += 1
            except Exception as e:
                print('trova gruppi', q, e, flush=True)
            CERCA['fatti'] += 1
        scelti = {int(g) for g in impostazioni()['gruppi']}
        CERCA['tuoi'] = [{**miei[k], 'file': n, 'scelto': k in scelti} for k, n in conta.most_common() if n >= 2]
        CERCA.update(fase='Telegram: cerco canali e gruppi pubblici', fatti=0, totale=len(CERCA_PAROLE))
        cand = {}
        for q in CERCA_PAROLE:
            try:
                r = await c(functions.contacts.SearchRequest(q=q, limit=25))
                for ch in r.chats:
                    if (getattr(ch, 'username', None) and ch.id not in ids_miei
                            and (getattr(ch, 'participants_count', 0) or 0) >= 200):
                        cand[ch.id] = ch
            except Exception as e:
                print('trova gruppi pubblici', q, e, flush=True)
            CERCA['fatti'] += 1
        cand = sorted(cand.values(), key=lambda ch: -(ch.participants_count or 0))[:40]
        CERCA.update(fase='Telegram: guardo dentro i canali pubblici', fatti=0, totale=len(cand))
        pubblici = []
        for ch in cand:
            k = collections.Counter()
            ultimo = 0
            try:
                async for m in c.iter_messages(ch, limit=150):
                    ultimo = ultimo or m.date.timestamp()
                    n = (m.file.name or '') if m.file else ''
                    e = os.path.splitext(n)[1].lower()
                    if e in FILE_UTILI:
                        k['file'] += 1
                    elif e in ARCHIVI:
                        k['archivi'] += 1
                    elif m.photo:
                        k['foto'] += 1
            except Exception as e:
                print('trova gruppi: leggo', ch.username, e, flush=True)
            CERCA['fatti'] += 1
            if k['file'] + k['archivi'] >= 5:
                pubblici.append({'username': ch.username, 'nome': ch.title, 'tipo': _tipo_chat(ch), 'id': utils.get_peer_id(ch),
                                 'iscritti': ch.participants_count or 0, 'file': k['file'], 'archivi': k['archivi'],
                                 'foto': k['foto'], 'ultimo': ultimo, 'iscritto': False})
        attivo = time.time() - 120 * 86400                 # fermi da più di 4 mesi in fondo
        pubblici.sort(key=lambda x: (x['ultimo'] < attivo, -(x['file'] + x['archivi'] / 2)))
        CERCA['pubblici'] = pubblici

    def lavoro():
        try:
            _esegui(f(), None)
            CERCA['quando'] = time.time()
        except Exception as e:
            CERCA['errore'] = str(e)
            print('trova gruppi:', e, flush=True)
        finally:
            CERCA.update(attivo=False, fase='')
    threading.Thread(target=lavoro, daemon=True).start()
    return True


def iscriviti(username):
    """Solo col clic dell'utente: si iscrive al canale/gruppo pubblico e lo aggiunge ai gruppi scelti."""
    from telethon import functions, utils

    async def f():
        c = await _client()
        ent = await c.get_entity(username)
        await c(functions.channels.JoinChannelRequest(ent))
        return utils.get_peer_id(ent)
    gid = _esegui(f(), 60)
    g = impostazioni()['gruppi']
    if gid not in g:
        salva_impostazioni(gruppi=g + [gid])
    for x in CERCA['pubblici']:
        if x['username'] == username:
            x['iscritto'] = True
    return gid


# ---------- scansione

def _link(ent, msg_id):
    u = getattr(ent, 'username', None)
    if u:
        return f'tg://resolve?domain={u}&post={msg_id}'
    if type(ent).__name__ == 'Channel':
        return f'tg://privatepost?channel={ent.id}&post={msg_id}'
    return ''


def _taglia_testo(t):
    t = re.sub(r'[ \t]+', ' ', t or '')
    return re.sub(r'\n{3,}', '\n\n', t).strip()[:1200]


def _titolo(nome, testo, canale=False):
    """Titolo dal nome del file; dalla prima riga della descrizione se il nome non dice niente ("画板 1") o, nei
    canali, se è solo una parola e un numero ("Harry potter (147)", "Yo 13", "Disney 1": la didascalia dice
    "Harry Potter - Magic - Quill")."""
    t = titolo(nome)
    riga = (testo or '').strip().split('\n')[0][:90].strip()
    if not riga:
        return t
    if GENERICO.search(t) or len(re.sub(r'[\W\d_]', '', t)) < 3:
        return riga
    parole = re.findall(r'[^\W\d_]{2,}', t)
    if canale and re.search(r'\d', t) and len(parole) <= 2 and len(riga) > len(t):
        return riga
    return t


# ---------- registro: i dati GREZZI dei messaggi utili, per chat (telegram\registro\<chat>.json). L'abbinamento
# foto/testi/file (_abbina) lavora solo su questo: cambiando le regole si ricalcola in locale, senza rileggere i
# gruppi (prima ogni correzione voleva una rilettura completa: 23.000 messaggi solo nel primo gruppo).
DIR_REG = os.path.join(DIR, 'registro')


def _f_reg(chat):
    return os.path.join(DIR_REG, f'{chat}.json')


def _leggi_reg(chat):
    return _leggi_json(_f_reg(chat), {'meta': {}, 'msg': {}})


def _scrivi_reg(chat, reg):
    os.makedirs(DIR_REG, exist_ok=True)
    tmp = _f_reg(chat) + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(reg, f, ensure_ascii=False, separators=(',', ':'))
    os.replace(tmp, _f_reg(chat))


def _grezzo(m, tipo):
    f = m.file if tipo != 'txt' else None
    return {'k': tipo, 's': m.sender_id or 0, 't': int(m.date.timestamp()), 'g': m.grouped_id or 0,
            'x': (m.message or '')[:1500], 'n': (f.name if f else '') or '', 'b': (f.size if f else 0) or 0,
            'ph': bool(m.photo), 'th': bool(getattr(m.document, 'thumbs', None)) if m.document else False}


class _Msg:
    """Messaggio ricostruito dal registro, con gli stessi attributi usati dall'abbinamento."""
    def __init__(self, i, r):
        import datetime
        self.id, self.sender_id, self.grouped_id, self.message = int(i), r['s'], r['g'] or None, r['x']
        self.date = datetime.datetime.fromtimestamp(r['t'], datetime.timezone.utc)
        self.nome, self.byte, self.thumbs = r['n'], r['b'], r['th']


async def _scansiona_chat(c, ent, nome_chat):
    """Legge da Telegram SOLO i messaggi nuovi (o tutto, la prima volta che manca il registro) e li mette nel
    registro; poi abbina in locale."""
    from telethon.tl.types import InputMessagesFilterDocument
    from telethon.utils import get_peer_id
    chat = get_peer_id(ent)              # -100... per i canali: con l'id "nudo" Telethon cercherebbe un utente
    chiave = str(chat)
    meta = {'nome': nome_chat, 'username': getattr(ent, 'username', None) or '',
            'tipo': type(ent).__name__, 'id_ent': ent.id, 'canale': bool(getattr(ent, 'broadcast', False))}
    # il registro (decine di MB nei gruppi grandi) si legge solo se arriva qualcosa di nuovo: prima a ogni
    # lettura si rileggeva, riscriveva e riabbinava tutto anche senza messaggi nuovi (~15 s a gruppo)
    reg = None
    if _INDICE['ultimo'].get(chiave) and os.path.exists(_f_reg(chat)):
        dal = _INDICE['ultimo'][chiave]
    else:
        reg = _leggi_reg(chat)
        dal = _INDICE['ultimo'].get(chiave, 0) if reg['msg'] else 0
    nuovi_doc = []
    async for m in c.iter_messages(ent, filter=InputMessagesFilterDocument, min_id=dal):
        f = m.file
        STATO['fatti'] += 1
        _MSG[(chat, m.id)] = m
        if not f:
            continue
        if reg is None:
            reg = _leggi_reg(chat)
        if _e_immagine(m):
            reg['msg'][str(m.id)] = _grezzo(m, 'img')
        elif f.name and os.path.splitext(f.name)[1].lower() in ESTENSIONI:
            reg['msg'][str(m.id)] = _grezzo(m, 'doc')
            nuovi_doc.append(m.id)
    if nuovi_doc:
        # foto e messaggi di solo testo intorno ai file nuovi, in un giro di cronologia (100 per richiesta).
        # NON get_messages(ids=...): FloodWait già al primo gruppo
        STATO['fase'] = STATO['fase'].replace('messaggi con file letti', 'cerco foto e descrizioni')
        da = max(0, min(nuovi_doc) - VICINI - 1)
        async for v in c.iter_messages(ent, min_id=da, max_id=max(nuovi_doc) + VICINI + 1, wait_time=0.5):
            STATO['fatti'] += 1
            if v.photo:
                reg['msg'][str(v.id)] = _grezzo(v, 'img')
                _MSG[(chat, v.id)] = v
            elif not v.media and (v.message or '').strip():
                reg['msg'][str(v.id)] = _grezzo(v, 'txt')
    if reg is None:
        return False                     # niente di nuovo: indice e registro restano come sono
    if reg['meta'] != meta or reg['msg'] or nuovi_doc:
        reg['meta'] = meta
        _scrivi_reg(chat, reg)
    _abbina(chat, reg)
    return True


def _link_meta(meta, msg_id):
    if meta.get('username'):
        return f'tg://resolve?domain={meta["username"]}&post={msg_id}'
    if meta.get('tipo') == 'Channel':
        return f'tg://privatepost?channel={meta["id_ent"]}&post={msg_id}'
    return ''


_VISTI = {}   # id -> quando è arrivato in OpenHoop (si tiene anche quando l'indice si rifà con regole nuove)


def _abbina(chat, reg=None, nuovi_ora=True):
    """Dal registro: per ogni file la sua foto (album, o foto/testo che lo precedono), altre foto, descrizione.
    Tiene quello che non dipende dalle regole: miniatura già scaricata (se è la stessa foto), contenuto degli
    archivi, scaricato. Nessuna richiesta a Telegram."""
    import bisect
    reg = reg or _leggi_reg(chat)
    meta = reg['meta']
    nome_chat = meta.get('nome', str(chat))
    canale = meta.get('canale', False)
    docs, vicini, testi = [], {}, {}
    for i, r in reg['msg'].items():
        m = _Msg(i, r)
        if r['k'] == 'doc':
            docs.append(m)
        elif r['k'] == 'img':
            vicini[m.id] = m
        elif r['k'] == 'txt' and canale and len(m.message.strip()) > 8:
            # canale = scrive solo chi pubblica: i testi vicini sono descrizioni. Nei gruppi di chat sono
            # chiacchiere ("Scusa ho sbagliato", "Buondì Agata…"): lì vale solo la didascalia
            testi[m.id] = m
    if not docs:
        return 0
    # «visto» = quando il file è arrivato in OpenHoop (per le Novità). Un gruppo appena aggiunto non porta novità:
    # i suoi file sono vecchi, solo nuovi per noi
    gia_letto = nuovi_ora and str(chat) in _INDICE['ultimo']
    adesso = int(time.time())
    per_album = {}
    for v in vicini.values():
        if v.grouped_id:
            per_album.setdefault(v.grouped_id, []).append(v)
    ids_doc = sorted(m.id for m in docs)
    nome_doc = {m.id: norma(m.nome) for m in docs}
    doc_per_id = {m.id: m for m in docs}

    def assegna(diz):
        """Ogni foto/album (o testo) va a UN file solo: il primo file che lo SEGUE (anteprima e poi file, come
        mandano quasi tutti i canali); il file prima solo se dopo non ce n'è. Prima si dava al file più vicino e
        l'album di "Cattivissimo me" (83-86, file 87) finiva sul Falcon (82). -> {id file: [id messaggi]}"""
        unita = {}
        for i, v in diz.items():
            unita.setdefault(('a', v.grouped_id) if v.grouped_id else ('m', i), []).append(v)
        out = {}
        for gruppo in unita.values():
            primo, ultimo = min(v.id for v in gruppo), max(v.id for v in gruppo)
            ref = gruppo[0]

            def ok(d):
                return (d.sender_id == ref.sender_id
                        and abs((d.date - ref.date).total_seconds()) <= VICINI_SECONDI)
            a = bisect.bisect_right(ids_doc, ultimo)
            dopo = [doc_per_id[j] for j in ids_doc[a:a + 1] if j - ultimo <= VICINI]
            b = bisect.bisect_left(ids_doc, primo)
            prima = [doc_per_id[j] for j in ids_doc[max(0, b - 1):b] if primo - j <= VICINI]
            scelto = next((d for d in dopo if ok(d)), None) or next((d for d in prima if ok(d)), None)
            if scelto:
                # lo stesso progetto in più formati subito dopo (svg, dxf, pdf): le foto valgono per tutti
                for j in ids_doc[bisect.bisect_left(ids_doc, scelto.id):]:
                    if nome_doc[j] != nome_doc[scelto.id] or j - scelto.id > VICINI * 3:
                        break
                    out.setdefault(j, []).extend(v.id for v in gruppo)
        return out
    foto_di, testo_di = assegna(vicini), assegna(testi)
    for m in docs:
        foto = None
        if m.grouped_id and per_album.get(m.grouped_id):
            foto = min(per_album[m.grouped_id], key=lambda v: abs(v.id - m.id))
        if foto is None and foto_di.get(m.id):
            foto = vicini[min(foto_di[m.id], key=lambda i: abs(i - m.id))]
        album = per_album.get(foto.grouped_id if foto and foto.grouped_id else m.grouped_id, []) if (foto or m.grouped_id) else []
        altre_foto = sorted(({v.id for v in album} | set(foto_di.get(m.id, []))) - {foto.id if foto else 0})[:20]
        parti = [m.message, foto.message if foto else '']
        if m.grouped_id:
            parti += [v.message for v in per_album.get(m.grouped_id, [])]
        for i in sorted(testo_di.get(m.id, []))[-2:]:
            parti.append(testi[i].message)
        testo = '\n\n'.join(dict.fromkeys(x.strip() for x in parti if x and x.strip()))
        k = f'{chat}_{m.id}'
        vecchio = _INDICE['file'].get(k) or _DENTRO.get(k) or {}
        nuovo = {
            'id': k, 'chat': chat, 'gruppo': nome_chat, 'msg': m.id, 'nome': m.nome, 'byte': m.byte,
            'data': int(m.date.timestamp()), 'testo': _taglia_testo(testo), 'titolo': _titolo(m.nome, testo, canale),
            'link': _link_meta(meta, m.id), 'foto_msg': foto.id if foto else 0, 'miniatura': '', 'altre_foto': altre_foto,
            'anteprima_da': 'foto' if foto else ('file' if m.thumbs else ''),
        }
        # 'disegno' = anteprima disegnata dai punti del file, 'ricamo' = misure/punti/colori letti dal file
        for campo in ('contenuto', 'scaricato', 'disegno', 'ricamo', 'in_libreria', 'ridisegna', 'visto'):
            if campo in vecchio:
                nuovo[campo] = vecchio[campo]
        if 'visto' not in nuovo:
            if _VISTI.get(k):
                nuovo['visto'] = _VISTI[k]
            elif gia_letto and k not in _INDICE['file']:
                nuovo['visto'] = adesso
        if vecchio.get('disegno') and not foto:                        # il disegno vale più della miniatura del file
            nuovo.update(miniatura=vecchio['disegno'], anteprima_da='ricamo')
        elif vecchio.get('anteprima_da') == 'zip' and not foto:          # anteprima presa da dentro lo zip
            for campo in ('miniatura', 'anteprima_da', 'anteprima_zip'):
                nuovo[campo] = vecchio.get(campo)
        elif 'anteprima_zip' in vecchio and not foto:
            nuovo['anteprima_zip'] = vecchio['anteprima_zip']        # già provato: niente immagini dentro
        if not nuovo['miniatura'] and nuovo['anteprima_da']:     # anteprima già scaricata: si ricollega
            n = _nome_min(nuovo)
            if os.path.exists(os.path.join(DIR_MIN, n)):
                nuovo['miniatura'] = 'tg/' + n
        _INDICE['file'][k] = nuovo
    _INDICE['ultimo'][str(chat)] = max(int(i) for i in reg['msg'])
    return len(docs)


def _registro_completo():
    scelti = [int(g) for g in impostazioni()['gruppi']]
    return bool(scelti) and all(os.path.exists(_f_reg(g)) for g in scelti)


def ricalcola():
    """Regole cambiate: si riabbina tutto dal registro, in locale. False se manca il registro di qualche gruppo."""
    chat_reg = [int(os.path.splitext(n)[0]) for n in os.listdir(DIR_REG)] if os.path.isdir(DIR_REG) else []
    scelti = [int(g) for g in impostazioni()['gruppi']]
    if not scelti or any(g not in chat_reg for g in scelti):
        return False
    for g in scelti:
        _abbina(g, nuovi_ora=False)
    _INDICE['aggiornato'] = time.time()
    _salva_indice()
    return True


def _e_immagine(v):
    """Foto, o immagine mandata "come file" (jpg/png senza compressione)."""
    if v.photo:
        return True
    f = v.file
    # solo raster: Telegram dà "image/svg+xml" agli SVG, che sono i file laser stessi, non la foto del lavoro
    return bool(v.document and f and (f.mime_type or '') in IMMAGINI_FILE and (f.size or 0) < 30_000_000)


def _scegli_misura(photo):
    """La misura più grande fino a ~800 px (non serve l'originale per una scheda)."""
    migliori = [s for s in photo.sizes if hasattr(s, 'w') and max(s.w, s.h) <= 820]
    return max(migliori, key=lambda s: s.w * s.h) if migliori else -1


async def _scarica_anteprime(c):
    from PIL import Image
    da_fare = []
    for x in _INDICE['file'].values():
        if x['anteprima_da'] and not x['miniatura']:
            nome = _nome_min(x)
            if os.path.exists(os.path.join(DIR_MIN, nome)):    # già scaricata (indice riletto da capo)
                x['miniatura'] = 'tg/' + nome
            else:
                da_fare.append(x)
    STATO.update(fase='Telegram: scarico le anteprime', fatti=0, totale=len(da_fare))
    os.makedirs(DIR_MIN, exist_ok=True)
    # messaggi già letti nella scansione; quelli mancanti (es. dopo un riavvio) si rileggono a blocchi
    # mentre si scarica (_in_parallelo con rinfresca)
    msg = _MSG
    async def uno(x):
        try:
            if x['anteprima_da'] == 'foto':
                m = msg.get((x['chat'], x['foto_msg']))
                if m and m.photo:
                    dati = await _media(c, m.photo, file=bytes, thumb=_scegli_misura(m.photo))
                    if not dati:   # Telethon: con alcune misure (PhotoSizeProgressive) torna None -> la più grande
                        dati = await _media(c, m.photo, file=bytes, thumb=-1)
                elif m and m.document:   # immagine mandata come file: la sua miniatura, o tutta se è piccola
                    dati = await _media(c, m, file=bytes, thumb=-1) if m.document.thumbs else None
                    if not dati and (m.file.size or 0) < 3_000_000:
                        dati = await _media(c, m, file=bytes)
                else:
                    dati = None
            else:
                m = msg.get((x['chat'], x['msg']))
                dati = await _media(c, m, file=bytes, thumb=-1) if m else None
            if dati:
                im = Image.open(io.BytesIO(dati))
                im.thumbnail((LATO_MIN, LATO_MIN))
                nome = _nome_min(x)
                _su_fondo(im).save(os.path.join(DIR_MIN, nome), 'WEBP', quality=82)
                x['miniatura'] = 'tg/' + nome
            else:
                x['anteprima_da'] = ''
        except Exception as e:  # una foto sparita non ferma le altre
            print('anteprima telegram', x['id'], type(e).__name__, e, flush=True)
            if not isinstance(e, (asyncio.TimeoutError, ConnectionError, OSError)):
                x['anteprima_da'] = ''      # rete lenta o scollegata: si riprova al giro dopo
    await _in_parallelo(c, da_fare, uno, 8, rinfresca=True, chiave=_chiave_anteprima, solo_mancanti=True, foto=True)


def _nome_min(x):
    """Per la foto del lavoro: chat_<msg della foto>.webp (una foto in comune si scarica una volta e un file non
    eredita la foto sbagliata di un indice vecchio); per la miniatura del file: chat_<msg>_f.webp."""
    if x['anteprima_da'] == 'foto':
        return f'{x["chat"]}_{x["foto_msg"]}.webp'
    if x['anteprima_da'] == 'zip':
        return f'{x["chat"]}_{x["msg"]}_z.webp'
    if x['anteprima_da'] == 'ricamo':
        return f'{x["chat"]}_{x["msg"]}_r.webp'
    return f'{x["chat"]}_{x["msg"]}_f.webp'


def disegna_ricamo(ext, raw):
    """Byte di un file da ricamo -> (immagine come le schede della libreria, {'misure': [l, a] mm, 'punti', 'colori'}).
    None se pyembroidery non lo legge."""
    import importa as IMP
    import anteprima_bella as AB
    pat, _ = IMP._leggi(ext, raw)
    if pat is None or not pat.stitches:
        return None
    import hashlib
    import pyembroidery as pe
    x0, y0, x1, y1 = pat.bounds()
    # misure, punti e firma calcolati come l'importazione: servono a riconoscere i disegni che hai già
    info = {'misure': [round((x1 - x0) / 10, 1), round((y1 - y0) / 10, 1)],
            'punti': sum(1 for s in pat.stitches if s[2] & pe.COMMAND_MASK == pe.STITCH),
            'colori': max(1, len(pat.threadlist) or sum(1 for _ in pat.get_as_colorblocks())),
            'firma': IMP.firma(pat), 'sha1': hashlib.sha1(raw).hexdigest()}
    im = AB.render(pat, size=LATO_MIN)
    return im, info


def _bassa_priorita():
    try:
        import ctypes
        ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), 0x4000)  # BELOW_NORMAL
    except Exception:
        pass


_POOL = []


async def _disegna(ext, raw):
    """disegna_ricamo in processi a parte: è Python puro (~0,4 s a disegno) e nel ciclo di Telegram fermava anche
    i download (45 disegni al minuto). Così usa più core, a priorità bassa, e i download vanno avanti."""
    from concurrent.futures.process import BrokenProcessPool
    try:
        if not _POOL:
            from concurrent.futures import ProcessPoolExecutor
            _POOL.append(ProcessPoolExecutor(max_workers=max(2, (os.cpu_count() or 4) - 2),
                                             initializer=_bassa_priorita))
        return await asyncio.get_running_loop().run_in_executor(_POOL[0], _disegna_webp, ext, raw)
    except (BrokenProcessPool, RuntimeError, OSError):
        _POOL.clear()
        return await asyncio.to_thread(_disegna_webp, ext, raw)


def _disegna_webp(ext, raw):
    """Per i processi del disegno: anche la WEBP si fa lì (nel processo principale era il 12% del tempo)."""
    r = disegna_ricamo(ext, raw)
    if not r:
        return None
    b = io.BytesIO()
    _su_fondo(r[0]).save(b, 'WEBP', quality=84)
    return b.getvalue(), r[1]


def _salva_disegno(x, im, info, suffisso='r', copertina=True):
    """im: immagine PIL, o la WEBP già fatta (bytes) da _disegna."""
    nome = f'{x["chat"]}_{x["msg"]}_{suffisso}.webp'
    os.makedirs(DIR_MIN, exist_ok=True)
    if isinstance(im, bytes):
        with open(os.path.join(DIR_MIN, nome), 'wb') as f:
            f.write(im)
    else:
        _su_fondo(im).save(os.path.join(DIR_MIN, nome), 'WEBP', quality=84)
    x['disegno'] = 'tg/' + nome
    x['ricamo'] = info
    if copertina and x.get('anteprima_da') != 'foto':   # la foto del lavoro finito resta la copertina
        x.update(miniatura=x['disegno'], anteprima_da='ricamo')


def _senza_firma(x):
    """Mai provato, o disegnato prima che si salvasse la firma dei punti (si riscarica: un PES pesa poco)."""
    r = x.get('ricamo')
    return r is None or (r and 'firma' not in r)


async def _anteprime_ricamo(c):
    """File da ricamo piccoli (quasi tutti: un PES pesa 20-300 KB): si scaricano e si disegnano dai punti, con
    misure, punti e colori veri. Prima quelli senza foto nel gruppo."""
    da_fare = [x for x in _INDICE['file'].values() if os.path.splitext(x['nome'])[1].lower() in LEGGIBILI
               and 0 < (x.get('byte') or 0) < PICCOLO_RICAMO and (_senza_firma(x) or x.get('ridisegna'))]
    if not da_fare:
        return
    # prima quelli senza foto nel gruppo, per ultimi i disegni da rifare (misure e punti li hanno già)
    da_fare.sort(key=lambda x: (bool(x.get('ridisegna')), x.get('anteprima_da') == 'foto'))
    STATO.update(fase='Telegram: disegno le anteprime dei ricami', fatti=0, totale=len(da_fare))
    async def uno(x):
        if x.pop('ridisegna', None):          # disegno perso: si rifà, ma misure, punti e firma restano
            prima = x.get('ricamo')
            try:
                m = _MSG.get((x['chat'], x['msg']))
                if m and m.document:
                    raw = await _media(c, m, file=bytes)
                    r = await _disegna(os.path.splitext(x['nome'])[1].lower(), raw) if raw else None
                    if r:
                        _salva_disegno(x, *r)
            except Exception as e:
                print('anteprima ricamo', x['nome'], e, flush=True)
            if not x.get('ricamo'):
                x['ricamo'] = prima
            return
        x['ricamo'] = {}                      # provato (anche se non riesce: non si riprova a ogni lettura)
        try:
            m = _MSG.get((x['chat'], x['msg']))
            if m and m.document:
                raw = await _media(c, m, file=bytes)
                r = await _disegna(os.path.splitext(x['nome'])[1].lower(), raw) if raw else None
                if r:
                    _salva_disegno(x, *r)
        except Exception as e:
            print('anteprima ricamo', x['nome'], e, flush=True)
    await _in_parallelo(c, da_fare, uno, max(12, (os.cpu_count() or 4) + 4), rinfresca=True, solo_mancanti=True)   # i disegni nei processi


def pulisci_min():
    if not _INDICE['caricato'] or not _INDICE['file']:
        return                           # con l'indice non caricato cancellerebbe tutte le anteprime
    # anche il disegno dai punti: quando la copertina è la foto del lavoro, il disegno non è la «miniatura»
    # (fino alla 1.0.30 si cancellava: ~50.000 disegni persi, vedi _ripara_disegni)
    usate = {os.path.basename(x[k]) for x in _INDICE['file'].values() for k in ('miniatura', 'disegno') if x.get(k)}
    for n in os.listdir(DIR_MIN) if os.path.isdir(DIR_MIN) else []:
        if n not in usate:
            try:
                os.remove(os.path.join(DIR_MIN, n))
            except OSError:
                pass


def _su_fondo(im):
    """Le miniature dei file (svg, pdf, dxf, ai) di Telegram sono linee su fondo TRASPARENTE: con un semplice
    convert('RGB') il fondo diventa nero e il disegno sparisce. Si appoggiano sul bianco."""
    from PIL import Image
    if im.mode in ('RGBA', 'LA', 'PA') or (im.mode == 'P' and 'transparency' in im.info):
        im = im.convert('RGBA')
        fondo = Image.new('RGB', im.size, (255, 255, 255))
        fondo.paste(im, mask=im.split()[3])
        return fondo
    return im.convert('RGB')


def _salva_indice():
    if not _INDICE['caricato']:
        return                           # MAI scrivere un indice non caricato (sarebbe vuoto sopra quello vero)
    MODIFICHE[0] += 1
    _INDICE['n'] = len(_INDICE['file'])
    try:
        _scrivi_json(F_RIASSUNTO, {'aggiornato': _INDICE['aggiornato'], 'n': _INDICE['n']})
    except OSError:
        pass
    _scrivi_json(F_INDICE, {'versione': VERSIONE_INDICE, 'file': _INDICE['file'], 'ultimo': _INDICE['ultimo'], 'aggiornato': _INDICE['aggiornato'],
                           'riprova': _INDICE.get('riprova', 0)})


def scansiona(dopo=None):
    """In sfondo: file nuovi nei gruppi scelti (solo i messaggi dopo l'ultima volta), poi le anteprime."""
    if STATO['attivo']:
        return False
    STATO.update(attivo=True, errore='', fase='Telegram: leggo i gruppi', fatti=0, totale=0)

    async def f():
        c = await _client()
        scelti = impostazioni()['gruppi']
        tolti = {str(g) for g in _INDICE['ultimo']} - {str(g) for g in scelti}   # gruppi tolti: via i loro file
        if tolti:
            _INDICE['file'] = {k: v for k, v in _INDICE['file'].items() if str(v['chat']) not in tolti}
            for g in tolti:
                _INDICE['ultimo'].pop(g, None)
        for n, gid in enumerate(scelti, 1):
            try:
                ent = await c.get_entity(gid)
            except Exception as e:
                print('gruppo telegram non trovato', gid, e, flush=True)
                continue
            nome = getattr(ent, 'title', None) or str(gid)
            STATO['fase'] = f'Telegram: gruppo {n} di {len(scelti)} · {nome} · messaggi con file letti'
            if await _scansiona_chat(c, ent, nome):
                _salva_ogni_tanto()          # l'indice pesa ~200 MB: al massimo una volta al minuto (e alla fine)
        await _scarica_anteprime(c)
        await _anteprime_ricamo(c)
        await _guarda_dentro(c)
        await _anteprime_zip(c)
        await _anteprime_rar7z(c)
        pulisci_min()

    def lavoro():
        try:
            assicura()
            with _BLOCCO:
                _esegui(f(), None)
                _INDICE['aggiornato'] = time.time()
                _salva_indice()
        except Exception as e:
            STATO['errore'] = str(e)
            print('scansione telegram:', e, flush=True)
        finally:
            STATO.update(attivo=False, fase='')
            USATO[0] = time.time()
            if _POOL:                    # i processi del disegno (cpu-2) non restano aperti dopo la lettura
                try:
                    _POOL[0].shutdown(wait=False, cancel_futures=True)
                except Exception:
                    pass
                _POOL.clear()
            if dopo:
                dopo()
    threading.Thread(target=lavoro, daemon=True).start()
    return True


# ---------- elenco per la pagina

# indizi nel nome del file e nel testo del messaggio
INDIZI_RICAMO = re.compile(r'(?<![a-z])(pes|dst|jef|vp3|hus|exp|xxx|embroider\w*|ricam\w*|bordad\w*|broder\w*|'
                           r'stick\w*|machine ?embroidery|applique|appliqu[eé]|in ?the ?hoop|ith|fsl|free ?standing ?lace|'
                           r'hoop|telaio|bastidor|tambour|punto ?croce|cross ?stitch|redwork|feltie|patch|toppa)(?![a-z])', re.I)
INDIZI_ALTRO = re.compile(r'(?<![a-z])(stl|3mf|3d ?print\w*|stampa 3d|laser|svg|dxf|cricut|silhouette|lightburn|xtool|'
                          r'sublimat\w*|dtf|png ?bundle|clipart|font|crochet|uncinetto|knit\w*|maglia|pattern ?pdf)(?![a-z])', re.I)


# famiglie di formati (per dire cosa c'è dentro un archivio)
FAMIGLIE = {
    'ricamo': RICAMO,
    '3d': {'.stl', '.3mf', '.obj', '.step', '.stp', '.blend', '.ctb', '.lys', '.gcode', '.fbx', '.ply', '.f3d'},
    'laser': {'.xs', '.xcs', '.lbrn', '.lbrn2', '.dxf', '.svg', '.ai', '.cdr', '.dwg', '.lac', '.nc', '.gc', '.studio3'},
    'grafica': {'.png', '.jpg', '.jpeg', '.eps', '.pdf', '.psd', '.tif', '.tiff', '.webp'},
}
NOMI_FAMIGLIE = {'ricamo': 'ricamo', '3d': 'stampa 3D', 'laser': 'laser / taglio', 'grafica': 'grafica / stampa'}


def famiglia_contenuto(estensioni):
    """{'.pes': 12, '.jpg': 3} -> 'ricamo' | '3d' | 'laser' | 'grafica' | None.
    Le immagini da sole = grafica; insieme ai ricami sono solo le foto del disegno. Un ricamo dentro vince sempre."""
    conta = {f: sum(n for e, n in estensioni.items() if e in v) for f, v in FAMIGLIE.items()}
    if conta['ricamo']:
        return 'ricamo'
    forti = {f: n for f, n in conta.items() if f != 'grafica' and n}
    if not forti and any(e in ARCHIVI for e in estensioni):
        return None         # i file veri stanno negli archivi interni non letti
    if forti:
        return max(forti, key=lambda f: forti[f])
    return 'grafica' if conta['grafica'] else None


def tipo(x):
    """'ricamo' | 'incerto' | '3d' | 'laser' | 'grafica'. Archivi: dal contenuto letto (elenco dei file dentro),
    poi da nome e testo. Nei gruppi di ricamo quasi tutto è ricamo: «incerto» = non si capisce senza scaricarlo."""
    ext = os.path.splitext(x['nome'])[1].lower()
    if ext in RICAMO:
        return 'ricamo'
    if x.get('contenuto'):
        f = famiglia_contenuto(x['contenuto'].get('ext', {}))
        parziale = ext != '.zip'
        if f and not (f == 'grafica' and parziale):
            return f
    t = x['nome'] + ' ' + (x.get('testo') or '')
    if INDIZI_RICAMO.search(t):
        return 'ricamo'
    if INDIZI_ALTRO.search(t):
        return 'grafica'
    return 'incerto'


# ---------- dentro gli archivi senza scaricarli: lo zip ha l'elenco dei file IN FONDO (central directory), il rar
# ha i nomi nelle intestazioni all'INIZIO. Si scaricano solo quei pezzi (256 KB).
import struct  # noqa: E402

_EST_NOMI = re.compile(rb'[^\x00-\x1f/\\:*?"<>|]{1,160}\.([A-Za-z0-9]{2,9})(?=[\x00-\x20])')


def _cd(dati):
    """Solo l'elenco dello zip ESTERNO: subito prima della firma di chiusura (EOCD) ci sono `dimensione` byte di
    elenco. Senza questo, gli elenchi degli zip interni salvati senza compressione verrebbero letti come esterni."""
    e = dati.rfind(b'PK\x05\x06')
    if e != -1 and e + 22 <= len(dati):
        dim = struct.unpack('<I', dati[e + 12:e + 16])[0]
        if 0 < dim <= e and dim != 0xFFFFFFFF:
            return dati[e - dim:e]
    return dati


def _nomi_zip(dati):
    dati = _cd(dati)
    nomi = []
    i = dati.find(b'PK\x01\x02')
    while i != -1 and i + 46 <= len(dati):
        n, ex, co = struct.unpack('<HHH', dati[i + 28:i + 34])
        flag = struct.unpack('<H', dati[i + 8:i + 10])[0]
        raw = dati[i + 46:i + 46 + n]
        try:
            nomi.append(raw.decode('utf-8' if flag & 0x800 else 'cp437'))
        except UnicodeDecodeError:
            nomi.append(raw.decode('latin-1'))
        i = dati.find(b'PK\x01\x02', i + 46 + n + ex + co)
    return nomi


def _nomi_grezzi(dati):
    """rar (e zip senza elenco leggibile): nomi di file con estensione nota trovati nei byte."""
    note = set().union(*FAMIGLIE.values())
    out = []
    for m in _EST_NOMI.finditer(dati):
        nome = m.group(0).decode('utf-8', 'ignore').strip()
        radice, est = os.path.splitext(nome.split('\\')[-1].split('/')[-1].lstrip('. -_'))
        # nei byte compressi saltano fuori nomi finti ("Q.gC", "c.Nc"): estensione tutta minuscola o tutta
        # maiuscola e almeno 3 lettere/cifre nel nome
        if est[1:] not in (est[1:].lower(), est[1:].upper()) or len(re.sub(r'[^\w]', '', radice)) < 3:
            continue
        if est.lower() in note:
            out.append(nome.split('\\')[-1].split('/')[-1].lstrip('. -_'))
    return out


CONTENUTO_V = 3   # 3: rar/7z con l'elenco vero (rarfile/py7zr); 2: 2: zip riletti con l'allineamento giusto e gli zip interni (i vecchi si rileggono da soli)
BLOCCO = 131072   # Telegram: un pezzo non può scavalcare un confine di 1 MB -> inizio multiplo di 128 KB
#                  (con multipli di 4096 un terzo degli zip non si leggeva)


def _chiave(x):
    return x['msg']


def _chiave_anteprima(x):
    return x['foto_msg'] if x['anteprima_da'] == 'foto' else x['msg']


async def _rinfresca(c, voci, chiave=_chiave, solo_mancanti=False, foto=False):
    """Rilegge i messaggi delle voci (file reference freschi: quelli letti ore prima Telegram li rifiuta).
    Si legge la storia filtrata solo tra il primo e l'ultimo id del blocco (voci ordinate per chat e id):
    get_messages(ids=...) dava FloodWait di 30 s a ogni blocco da 100, e rileggere tutta la storia prima di
    cominciare teneva fermi i download per decine di minuti."""
    from telethon.tl.types import InputMessagesFilterDocument, InputMessagesFilterPhotos
    per_chat = {}
    for x in voci:
        k = chiave(x)
        if not (solo_mancanti and (x['chat'], k) in _MSG):
            per_chat.setdefault(x['chat'], set()).add(k)
    for chat, ids in per_chat.items():
        try:
            ent = await c.get_entity(chat)
            if max(ids) - min(ids) > max(2000, 30 * len(ids)):
                # pochi messaggi sparsi in un canale lungo (gli avanzi): rileggere la storia in mezzo voleva dire
                # decine di migliaia di messaggi -> si chiedono per numero (una richiesta ogni 100)
                lista = sorted(ids)
                for i in range(0, len(lista), 100):
                    for v in await c.get_messages(ent, ids=lista[i:i + 100]):
                        if v:
                            _MSG[(chat, v.id)] = v
                continue
            for filtro in ((InputMessagesFilterPhotos, InputMessagesFilterDocument) if foto
                           else (InputMessagesFilterDocument,)):
                async for v in c.iter_messages(ent, filter=filtro, min_id=min(ids) - 1, max_id=max(ids) + 1):
                    if v.id in ids:
                        _MSG[(chat, v.id)] = v
        except Exception as e:
            print('rinfresco messaggi', chat, e, flush=True)


async def _a_blocchi(c, da_fare, quanti=100):
    """Le voci a blocchi, con i messaggi riletti prima di ogni blocco (restano freschi anche nei giri lunghi)."""
    for i in range(0, len(da_fare), quanti):
        blocco = da_fare[i:i + quanti]
        await _rinfresca(c, blocco)
        for x in blocco:
            yield x


def _segna(x):
    """Com'era la voce prima del tentativo: se fallisce si rimette così e si riprova al giro dopo (max 3)."""
    return {k: x[k] for k in ('anteprima_zip', 'ricamo') if k in x}


def _fallito(x, prima):
    x['tentativi'] = x.get('tentativi', 0) + 1
    if x['tentativi'] < 3:
        for k in ('anteprima_zip', 'ricamo'):
            x.pop(k, None)
        x.update(prima)



async def _media(c, *a, limite=LIMITE_PEZZO, **k):
    """download_media con un limite di tempo: un DC di Telegram che non risponde lasciava il download appeso
    per sempre (e con lui tutta la scansione)."""
    return await asyncio.wait_for(c.download_media(*a, **k), limite)


_ULTIMO_SALVA = [0.0]


def _salva_ogni_tanto(subito=False):
    """L'indice è grande (decine di MB): riscriverlo ogni pochi file fermava i download. Al massimo ogni 60 s."""
    if subito or time.time() - _ULTIMO_SALVA[0] > 60:
        _INDICE['aggiornato'] = time.time()      # la pagina ricarica e mostra le anteprime man mano
        try:
            _salva_indice()
        except OSError as e:                     # file occupato anche dopo i tentativi: si riprova al giro dopo
            print('indice telegram non salvato', e, flush=True)
        _ULTIMO_SALVA[0] = time.time()


async def _in_parallelo(c, voci, fn, quanti, rinfresca=False, chiave=_chiave, solo_mancanti=False, foto=False):
    """fn(x) su tutte le voci con «quanti» download insieme (Telegram li regge; uno alla volta era lentissimo).
    rinfresca: a blocchi di 100, con i messaggi riletti prima di ogni blocco (file reference freschi)."""
    if rinfresca:
        # blocchi di id vicini; prima chi non ha la foto del lavoro (si vede subito un'anteprima in più)
        voci = sorted(voci, key=lambda x: (x.get('anteprima_da') == 'foto', x['chat'], chiave(x)))
    passo = 100 if rinfresca else max(len(voci), 1)
    blocchi = [voci[i:i + passo] for i in range(0, len(voci), passo)]
    # il blocco dopo si rilegge mentre si scarica questo (prima i download aspettavano la rilettura)
    prossimo = asyncio.ensure_future(_rinfresca(c, blocchi[0], chiave, solo_mancanti, foto)) if rinfresca and blocchi else None
    for n, blocco in enumerate(blocchi):
        if prossimo:
            await prossimo
            prossimo = (asyncio.ensure_future(_rinfresca(c, blocchi[n + 1], chiave, solo_mancanti, foto))
                        if n + 1 < len(blocchi) else None)
        it = iter(blocco)

        async def lavoratore():
            for x in it:
                try:
                    await fn(x)
                except Exception as e:
                    print('telegram', x.get('nome') or x.get('id'), type(e).__name__, e, flush=True)
                STATO['fatti'] += 1
                _salva_ogni_tanto()
        await asyncio.gather(*(lavoratore() for _ in range(quanti)))
    _salva_ogni_tanto(subito=True)

async def _pezzo(c, m, inizio, quanto):
    """Byte [inizio allineato a BLOCCO, ...) del documento: almeno quanto + lo scarto dell'allineamento."""
    return await asyncio.wait_for(_pezzo_senza_limite(c, m, inizio, quanto), LIMITE_PEZZO)


async def _pezzo_senza_limite(c, m, inizio, quanto):
    vero = max(0, inizio)
    inizio = vero // BLOCCO * BLOCCO
    quanto += vero - inizio
    buf = bytearray()
    async for ch in c.iter_download(m.document, offset=inizio, request_size=131072):
        buf += ch
        if len(buf) >= quanto:
            break
    return bytes(buf)


def _voci_zip(dati):
    """Central directory -> [{nome, metodo, compresso, byte, offset}] (offset = intestazione locale nel file)."""
    dati = _cd(dati)
    voci = []
    i = dati.find(b'PK\x01\x02')
    while i != -1 and i + 46 <= len(dati):
        flag, metodo = struct.unpack('<HH', dati[i + 8:i + 12])
        comp, norm = struct.unpack('<II', dati[i + 20:i + 28])
        n, ex, co = struct.unpack('<HHH', dati[i + 28:i + 34])
        off = struct.unpack('<I', dati[i + 42:i + 46])[0]
        raw = dati[i + 46:i + 46 + n]
        nome = raw.decode('utf-8' if flag & 0x800 else 'cp437', 'replace')
        if not nome.endswith('/'):
            voci.append({'nome': nome, 'metodo': metodo, 'compresso': comp, 'byte': norm, 'offset': off,
                         'cifrato': bool(flag & 1)})
        i = dati.find(b'PK\x01\x02', i + 46 + n + ex + co)
    return voci


_PAROLE_COPERTINA = re.compile(r'preview|cover|mockup|mock-up|photo|foto|anteprima|thumb|main|final|render|example', re.I)


def _scegli_immagine(voci):
    """L'immagine che mostra meglio il lavoro: nomi da copertina prima, poi la più grande sotto i 6 MB.
    Se non ci sono immagini: un SVG/DXF piccolo da ridisegnare."""
    ok = [v for v in voci if not v['cifrato'] and v['metodo'] in (0, 8) and 0 < v['compresso'] < 6_000_000
          and '__macosx' not in v['nome'].lower()]
    # sotto i 2 KB sono icone/loghi
    img = [v for v in ok if os.path.splitext(v['nome'])[1].lower() in ('.jpg', '.jpeg', '.png', '.webp')
           and v['compresso'] > 2_000
           and not re.search(r'logo|icon|watermark|qr|banner|firma|sign(ature)?\b|thank|grazie|gracias|licen[sc]|readme|'
                             r'terms|condizion|instruc|istruz|leggimi|info\b|contact|social|follow|discount|coupon',
                             os.path.basename(v['nome']), re.I)]
    if img:
        return max(img, key=lambda v: (bool(_PAROLE_COPERTINA.search(os.path.basename(v['nome']))),
                                       os.path.splitext(v['nome'])[1].lower() != '.png', min(v['byte'], 3_000_000)))
    return None


def _ricamo_piccolo(voci):
    """Il ricamo più piccolo dell'archivio (il PES prima: ha i colori veri): si disegna e dà la firma dei punti
    per riconoscere i disegni che hai già."""
    ric = [v for v in voci if not v['cifrato'] and v['metodo'] in (0, 8) and 0 < v['compresso'] < 2_000_000
           and '__macosx' not in v['nome'].lower() and os.path.splitext(v['nome'])[1].lower() in LEGGIBILI]
    return min(ric, key=lambda v: (os.path.splitext(v['nome'])[1].lower() != '.pes', v['compresso'])) if ric else None


async def _estrai_voce(c, m, v):
    """Scarica solo i byte di un file dentro lo zip e lo decomprime."""
    import zlib
    testa = await _pezzo(c, m, v['offset'], 30 + 1024)
    k = v['offset'] - v['offset'] // BLOCCO * BLOCCO     # _pezzo parte dal multiplo di BLOCCO sotto
    if testa[k:k + 4] != b'PK\x03\x04':
        return None
    n, ex = struct.unpack('<HH', testa[k + 26:k + 30])
    inizio = v['offset'] + 30 + n + ex
    dati = await _pezzo(c, m, inizio, v['compresso'])
    j = inizio - inizio // BLOCCO * BLOCCO
    dati = dati[j:j + v['compresso']]
    if v['metodo'] == 8:
        dati = zlib.decompressobj(-15).decompress(dati)
    return dati


async def _anteprime_zip(c):
    """Zip senza foto nel gruppo (o con la sola miniatura del file): anteprima presa da DENTRO lo zip."""
    da_fare = [x for x in _INDICE['file'].values() if x['nome'].lower().endswith('.zip') and (
               ('anteprima_zip' not in x and (not x.get('miniatura') or x.get('anteprima_da') == 'file'))
               or _senza_firma(x))]   # anche con la foto: un ricamo dentro dà la firma per «ce l'hai già»
    if not da_fare:
        return
    STATO.update(fase='Telegram: cerco le anteprime dentro gli zip', fatti=0, totale=len(da_fare))
    from PIL import Image
    async def uno(x):
        serve_img = 'anteprima_zip' not in x and (not x.get('miniatura') or x.get('anteprima_da') == 'file')
        prima = _segna(x)
        x.setdefault('anteprima_zip', '')
        try:
            m = _MSG.get((x['chat'], x['msg']))
            if m is None:
                m = await c.get_messages(await c.get_entity(x['chat']), ids=x['msg'])
            if m and m.document:
                tot = m.file.size or 0
                voci = _voci_zip(await _pezzo(c, m, tot - 262144, 262144))
                if _senza_firma(x):
                    x['ricamo'] = {}                            # provato: non si riprova a ogni lettura
                    v = _ricamo_piccolo(voci)
                    dati = await _estrai_voce(c, m, v) if v else None
                    r = await _disegna(os.path.splitext(v['nome'])[1].lower(), dati) if dati else None
                    if r:                                       # disegnato dai punti, con misure, colori e firma
                        _salva_disegno(x, *r, suffisso='z', copertina=serve_img)
                        if serve_img:
                            x['anteprima_zip'] = v['nome']
                v = _scegli_immagine(voci) if serve_img else None   # la foto dentro lo zip, se c'è, è la copertina
                dati = await _estrai_voce(c, m, v) if v else None
                if dati:
                    im = Image.open(io.BytesIO(dati))
                    im.thumbnail((LATO_MIN, LATO_MIN))
                    nome = f'{x["chat"]}_{x["msg"]}_z.webp'
                    os.makedirs(DIR_MIN, exist_ok=True)
                    _su_fondo(im).save(os.path.join(DIR_MIN, nome), 'WEBP', quality=82)
                    x.update(miniatura='tg/' + nome, anteprima_da='zip', anteprima_zip=v['nome'])
        except Exception as e:
            print('anteprima dentro zip', x['nome'], type(e).__name__, e, flush=True)
            _fallito(x, prima)
    await _in_parallelo(c, da_fare, uno, 6, rinfresca=True)


async def _dentro_annidati(c, m, voci):
    """Zip dentro lo zip ("Pack Halloween/Horor_01.zip"): i file veri stanno lì. Si guarda nei primi 3:
    salvati senza compressione -> si legge solo il loro elenco in fondo; compressi e < 15 MB -> si scaricano."""
    import zlib
    out = []
    interni = [v for v in voci if v['nome'].lower().endswith('.zip') and not v['cifrato']][:3]
    for v in interni:
        try:
            testa = await _pezzo(c, m, v['offset'], 30 + 1024)
            k = v['offset'] - v['offset'] // BLOCCO * BLOCCO
            if testa[k:k + 4] != b'PK\x03\x04':
                continue
            n, ex = struct.unpack('<HH', testa[k + 26:k + 30])
            inizio = v['offset'] + 30 + n + ex
            if v['metodo'] == 0:
                fine = inizio + v['compresso']
                pezzo = await _pezzo(c, m, max(inizio, fine - 262144), min(262144, v['compresso']))
                nomi = _nomi_zip(pezzo)
            elif v['metodo'] == 8 and v['compresso'] < 15_000_000:
                dati = await _pezzo(c, m, inizio, v['compresso'])
                j = inizio - inizio // BLOCCO * BLOCCO
                interno = zlib.decompressobj(-15).decompress(dati[j:j + v['compresso']])
                nomi = _nomi_zip(interno[-262144:])
            else:
                nomi = []
            base = v['nome'].rsplit('/', 1)[-1]
            out += [f'{base} › {x}' for x in nomi if not x.endswith('/')]
        except Exception as e:
            print('zip dentro zip', v['nome'], e, flush=True)
    return out


class _FileRemoto(io.RawIOBase):
    """File di Telegram visto come file locale: ogni read() scarica solo i blocchi da 128 KB che servono.
    Così py7zr e rarfile leggono l'elenco dei file senza scaricare l'archivio (massimo `tetto` byte)."""
    def __init__(self, c, m, tetto=12_000_000):
        self.c, self.m, self.dim, self.pos, self.blocchi, self.scaricati, self.tetto = c, m, m.file.size or 0, 0, {}, 0, tetto

    def readable(self):
        return True

    def seekable(self):
        return True

    def tell(self):
        return self.pos

    def seek(self, off, da=0):
        self.pos = off if da == 0 else self.pos + off if da == 1 else self.dim + off
        return self.pos

    def _blocco(self, n):
        if n not in self.blocchi:
            if self.scaricati > self.tetto:
                raise OSError('troppi byte per leggere l\'elenco')
            dati = asyncio.run_coroutine_threadsafe(_pezzo(self.c, self.m, n * BLOCCO, BLOCCO), _loop()).result(120)
            self.blocchi[n] = dati[:BLOCCO]
            self.scaricati += len(dati)
        return self.blocchi[n]

    def readinto(self, buf):
        if self.pos >= self.dim:
            return 0
        n, off = divmod(self.pos, BLOCCO)
        dati = self._blocco(n)[off:off + len(buf)]
        buf[:len(dati)] = dati
        self.pos += len(dati)
        return len(dati)


def _elenco_remoto(c, m, ext):
    """Nomi dei file dentro un 7z o un rar, leggendo solo le intestazioni (in un thread: usa il loop di Telegram)."""
    f = io.BufferedReader(_FileRemoto(c, m), buffer_size=BLOCCO)
    if ext == '.7z':
        import py7zr
        with py7zr.SevenZipFile(f) as z:
            return [i.filename for i in z.list() if not i.is_directory]
    import rarfile
    with rarfile.RarFile(f) as z:
        return [i.filename for i in z.infolist() if not i.is_dir()]


PICCOLO_ARCHIVIO = 40_000_000


async def _anteprime_rar7z(c):
    """rar/7z senza foto e sotto i 40 MB: si scaricano interi in una cartella temporanea e si scompattano come
    fa l'importazione (7-Zip se c'è, se no il tar di Windows). Gli archivi grandi no: si dovrebbe scaricare tutto."""
    import subprocess
    import tempfile
    from PIL import Image
    import importa as IMP
    scomp = IMP._scompattatori()
    if not scomp:
        return
    def _vet(x):
        return sorted((n for n in x['contenuto'].get('nomi', []) if ' › ' not in n
                       and os.path.splitext(n)[1].lower() in LEGGIBILI),
                      key=lambda n: os.path.splitext(n)[1].lower() != '.pes')
    da_fare = [x for x in _INDICE['file'].values() if x['nome'].lower().endswith(('.rar', '.7z'))
               and x['byte'] < PICCOLO_ARCHIVIO and x.get('contenuto', {}).get('letto')
               and (('anteprima_zip' not in x and (not x.get('miniatura') or x.get('anteprima_da') == 'file'))
                    or (_senza_firma(x) and _vet(x)))]
    if not da_fare:
        return
    STATO.update(fase='Telegram: anteprime dentro rar e 7z (scarico quelli piccoli)', fatti=0, totale=len(da_fare))
    async def uno(x):
        serve_img = 'anteprima_zip' not in x and (not x.get('miniatura') or x.get('anteprima_da') == 'file')
        prima = _segna(x)
        x.setdefault('anteprima_zip', '')
        try:
            nomi = [n for n in x['contenuto'].get('nomi', []) if ' › ' not in n]
            img = [n for n in nomi if os.path.splitext(n)[1].lower() in ('.jpg', '.jpeg', '.png', '.webp')
                   and not re.search(r'logo|icon|watermark|qr|banner|thank|licen[sc]|readme|info\b', os.path.basename(n), re.I)]
            vet = _vet(x)
            foto = (max(img, key=lambda n: (bool(_PAROLE_COPERTINA.search(os.path.basename(n))),
                                            os.path.splitext(n)[1].lower() != '.png')) if img and serve_img else None)
            ric = vet[0] if vet and _senza_firma(x) else None
            scelte = [n for n in (ric, foto) if n]   # prima il ricamo (firma), poi la foto (copertina)
            m = _MSG.get((x['chat'], x['msg']))
            if m is None:
                m = await c.get_messages(await c.get_entity(x['chat']), ids=x['msg'])
            if ric:
                x['ricamo'] = {}                      # provato: non si riprova a ogni lettura
            if scelte and m and m.document:
                with tempfile.TemporaryDirectory() as td:
                    arch = os.path.join(td, 'a' + os.path.splitext(x['nome'])[1].lower())
                    # limite: 2 minuti + 1 minuto ogni 5 MB (un DC lontano che si scollega non blocca tutto)
                    await asyncio.wait_for(c.download_media(m, file=arch),
                                           LIMITE_PEZZO + 60 * (x['byte'] // 5_000_000 + 1))
                    fuori = os.path.join(td, 'fuori')
                    os.makedirs(fuori, exist_ok=True)
                    for comando in scomp:
                        await asyncio.to_thread(subprocess.run, comando(arch, fuori), capture_output=True, timeout=180,
                                       creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
                        if os.listdir(fuori):
                            break
                    for scelta in scelte:
                        estratto = os.path.join(fuori, *scelta.replace('\\', '/').split('/'))
                        if not os.path.exists(estratto):
                            continue
                        with open(estratto, 'rb') as f:
                            dati = f.read()
                        e2 = os.path.splitext(scelta)[1].lower()
                        if e2 in LEGGIBILI:
                            r = await _disegna(e2, dati)
                            if r:
                                _salva_disegno(x, *r, suffisso='z', copertina=serve_img)
                                if serve_img:
                                    x['anteprima_zip'] = scelta
                            dati = None
                        if dati:
                            im = Image.open(io.BytesIO(dati))
                            im.thumbnail((LATO_MIN, LATO_MIN))
                            nome = f'{x["chat"]}_{x["msg"]}_z.webp'
                            os.makedirs(DIR_MIN, exist_ok=True)
                            _su_fondo(im).save(os.path.join(DIR_MIN, nome), 'WEBP', quality=82)
                            x.update(miniatura='tg/' + nome, anteprima_da='zip', anteprima_zip=scelta)
        except Exception as e:
            import traceback
            print('anteprima rar/7z', x['nome'], type(e).__name__, e, traceback.format_exc(limit=-2), flush=True)
            _fallito(x, prima)
    await _in_parallelo(c, da_fare, uno, 3, rinfresca=True)


async def _guarda_dentro(c):
    da_fare = [x for x in _INDICE['file'].values()
               if os.path.splitext(x['nome'])[1].lower() in ARCHIVI
               and ('contenuto' not in x or (not x['contenuto'].get('letto') and x['nome'].lower().endswith('.zip')
                                              and not x['contenuto'].get('riprovato'))
                    # zip: buoni dalla v2; rar/7z: dalla v3 (prima letti "a occhio" o per niente)
                    or x['contenuto'].get('v', 0) < (2 if x['nome'].lower().endswith('.zip') else 3))]
    if not da_fare:
        return
    STATO.update(fase='Telegram: guardo dentro gli archivi', fatti=0, totale=len(da_fare))
    async def uno(x):
        m = _MSG.get((x['chat'], x['msg']))
        nomi = []
        try:
            if m and m.document:
                ext = os.path.splitext(x['nome'])[1].lower()
                tot = m.file.size or 0
                if ext == '.zip':
                    coda = await _pezzo(c, m, tot - 262144, 262144)
                    nomi = _nomi_zip(coda)          # niente "a occhio" sugli zip: dava nomi finti (bugs bunny = "c.Nc")
                    nomi += await _dentro_annidati(c, m, _voci_zip(coda))
                else:   # rar/7z: elenco vero con rarfile/py7zr su un file "remoto" (solo i pezzi che servono)
                    try:
                        nomi = await asyncio.get_running_loop().run_in_executor(None, _elenco_remoto, c, m, ext)
                    except Exception as e:      # intestazioni cifrate, formato strano: almeno i nomi in chiaro
                        print('elenco', x['nome'], e, flush=True)
                        testa = await _pezzo(c, m, 0, 262144) if ext == '.rar' else await _pezzo(c, m, tot - 262144, 262144)
                        nomi = _nomi_grezzi(testa)
        except Exception as e:
            print('dentro archivio', x['nome'], e, flush=True)
        conta = {}
        for n in nomi:
            e = os.path.splitext(n)[1].lower()
            if e:
                conta[e] = conta.get(e, 0) + 1
        x['contenuto'] = {'ext': conta, 'nomi': [n for n in nomi if not n.endswith('/')][:60], 'letto': bool(nomi),
                          'riprovato': 'contenuto' in x, 'annidati': any(' › ' in n for n in nomi), 'v': CONTENUTO_V}
    await _in_parallelo(c, da_fare, uno, 6, rinfresca=True, solo_mancanti=True)


def _disegni_dentro(x):
    """Quanti disegni diversi ci sono in un archivio (i formati dello stesso disegno contano uno)."""
    nomi = (x.get('contenuto') or {}).get('nomi') or []
    return len({norma(os.path.basename(n.split(' › ')[-1])) for n in nomi
                if os.path.splitext(n)[1].lower() in RICAMO}) or 1


def _nome_indicativo(n):
    """Un nome che dice qualcosa («babbo natale»), non «1», «a3» o «untitled»: solo questi valgono come indizio."""
    return len(n) >= 4 and not n.replace(' ', '').isdigit() and not GENERICO.search(n)


def elenco(norme_libreria=(), uguale=None):
    """File trovati. 'hai':
    'si'    = già in libreria: messo da qui, oppure il disegno (misure, punti e firma, come i doppioni
              dell'importazione) è uguale a uno della libreria -> 'hai_i' è il suo indice;
    'parte' = archivio con più disegni: quello controllato ce l'hai, gli altri forse no;
    'nome'  = non si è potuto controllare il disegno, ma in libreria c'è un file con lo stesso nome;
    ''      = non ce l'hai (o non lo si sa)."""
    assicura()
    out, visti = [], {}
    for x in sorted(_INDICE['file'].values(), key=lambda x: -x['data']):
        doppio = (x['nome'].lower(), x['byte'])            # stesso file in più gruppi: uno solo
        if doppio in visti:
            visti[doppio]['altri_gruppi'] = sorted(set(visti[doppio].get('altri_gruppi', [])) | {x['gruppo']})
            continue
        y = dict(x)
        y.pop('ricamo', None)
        if x.get('ricamo'):                                 # per la pagina bastano misure, punti e colori
            y['ricamo'] = {k: x['ricamo'][k] for k in ('misure', 'punti', 'colori') if k in x['ricamo']}
        if not y.get('miniatura') and y.get('disegno'):     # foto del gruppo non (ancora) scaricata: il disegno
            y['miniatura'] = y['disegno']
        j = uguale(x) if uguale and (x.get('ricamo') or {}).get('firma') else None
        if j is not None:
            y['hai_i'] = j
        if x.get('in_libreria'):
            y['hai'] = 'si'
        elif j is not None:
            y['hai'] = 'parte' if os.path.splitext(x['nome'])[1].lower() in ARCHIVI and _disegni_dentro(x) > 1 else 'si'
        elif not (x.get('ricamo') or {}).get('firma') and _nome_indicativo(norma(x['nome'])) \
                and norma(x['nome']) in norme_libreria:
            y['hai'] = 'nome'                               # col disegno controllato il nome non conta
        else:
            y['hai'] = ''
        y['est'] = os.path.splitext(x['nome'])[1].lower().lstrip('.')
        y['tipo'] = tipo(x)
        visti[doppio] = y
        out.append(y)
    return out


def file_min(nome):
    return os.path.join(DIR_MIN, os.path.basename(nome))


# ---------- scaricare (poi il server lo passa all'importazione: zip, rar e doppioni li gestisce lei)

def scarica(k):
    assicura()
    x = _INDICE['file'].get(k)
    if not x:
        raise KeyError('file non trovato')
    dest_dir = cartella_download()
    os.makedirs(dest_dir, exist_ok=True)
    nome = re.sub(r'[<>:"/\\|?*]', '_', x['nome'])
    percorso = os.path.join(dest_dir, f'{x["msg"]}_{nome}')
    SCARICO.update(nome=nome, fatti=0, totale=x['byte'] or 1)   # non STATO: la lettura dei gruppi può essere in corso

    async def f():
        c = await _client()
        # sempre riletto: quello tenuto dalla scansione ha il file reference scaduto dopo qualche ora
        m = await c.get_messages(await c.get_entity(x['chat']), ids=x['msg'])
        if not m or not m.file:
            raise RuntimeError('il messaggio non c\'è più')

        def avanza(fatti, tot):
            SCARICO.update(fatti=fatti, totale=tot)
        await c.download_media(m, file=percorso + '.parziale', progress_callback=avanza)
        os.replace(percorso + '.parziale', percorso)
    try:
        if not (os.path.exists(percorso) and os.path.getsize(percorso) == x['byte']):
            _esegui(f(), None)
    finally:
        SCARICO.update(nome='', fatti=0, totale=0)
    x['scaricato'] = int(time.time())
    _salva_indice()
    return percorso


def segna_in_libreria(k, esito):
    assicura()
    x = _INDICE['file'].get(k)
    if x:
        x['in_libreria'] = esito
        _salva_indice()


DIR_GRANDI = os.path.join(DIR, 'grandi')


def foto_grande(k, msg_id=0, lato=2600):
    """Foto del lavoro (msg_id: un'altra foto dello stesso album), scaricata solo quando serve e poi in cache.
    lato 2600 per lo zoom, 520 per la striscia delle miniature."""
    assicura()
    x = _INDICE['file'].get(k)
    if not x:
        return None
    msg_id = int(msg_id or 0)
    if msg_id and msg_id not in (x.get('altre_foto') or []) + [x.get('foto_msg')]:
        return None
    if not msg_id:
        if x.get('anteprima_da') != 'foto' or not x.get('foto_msg'):
            return None
        msg_id = x['foto_msg']
    dest = os.path.join(DIR_GRANDI, f'{x["chat"]}_{msg_id}_{lato}.jpg')
    if os.path.exists(dest):
        return dest

    async def f():
        c = await _client()
        # sempre riletto: quello tenuto dalla scansione ha il file reference scaduto dopo qualche ora
        # (la foto grande restava bianca, il download falliva)
        m = await c.get_messages(await c.get_entity(x['chat']), ids=msg_id)
        if not m:
            return None
        return await _media(c, m.photo or m, file=bytes)
    dati = _esegui(f(), 120)
    if not dati:
        return None
    from PIL import Image
    im = Image.open(io.BytesIO(dati))
    im.thumbnail((lato, lato))
    os.makedirs(DIR_GRANDI, exist_ok=True)
    _su_fondo(im).save(dest, 'JPEG', quality=90)
    return dest


def apri_in_telegram(k):
    assicura()
    x = _INDICE['file'].get(k)
    if x and x.get('link'):
        os.startfile(x['link'])
        return True
    return False


# solo nel programma: i processi che disegnano le anteprime importano questo file e caricavano anche loro
# l'indice da 200 MB (14 processi = ~14 GB e secondi di processore buttati) e aprivano telegram.log
# all'avvio solo il riassunto (data dell'ultima lettura, numero di file): l'indice vero quando serve
_r = _leggi_json(F_RIASSUNTO, {})
_INDICE.update(aggiornato=_r.get('aggiornato', 0), n=_r.get('n', 0))
