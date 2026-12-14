"""OpenHoop dal telefono: il server ascolta anche sulla rete di casa (e su Tailscale), ma risponde solo ai telefoni
collegati con la chiave del QR code (Impostazioni → Telefono).

- Dal computer stesso (127.0.0.1 / localhost) tutto come prima, senza chiave.
- Da un altro apparecchio: serve la chiave, nell'indirizzo (?chiave=…, quello del QR code) o nel cookie che il
  server dà la prima volta. «Scollega i telefoni» cambia la chiave: i vecchi link non funzionano più.
- Dal telefono non si possono fare le cose che agiscono sul computer (aprire Esplora file, chiudere OpenHoop,
  impostazioni, sfogliare le cartelle del PC): VIETATI_GET / VIETATI_POST.
"""
import base64
import hmac
import ipaddress
import json
import secrets
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
from http.cookies import SimpleCookie

COOKIE = "openhoop_tel"
APK = "https://github.com/lelus78/OpenHoop/releases/latest/download/OpenHoop-Android.apk"   # app Android (cartella android/)
VIETATI_GET = {"/api/apri", "/api/cestino", "/api/cartelle", "/api/telefono/qr.svg", "/api/copia"}
VIETATI_POST = {"/api/esci", "/api/setup", "/api/aggiornamento", "/api/setup/avvia", "/api/sistema",
                "/api/importa/cartella", "/api/telefono", "/api/copia",
                "/api/importa/osserva", "/api/telegram/credenziali", "/api/telegram/codice",
                "/api/telegram/accedi", "/api/telegram/esci", "/api/telegram/apri",
                "/api/telegram/trova", "/api/telegram/iscriviti"}
_NO_FINESTRA = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_TAILSCALE = ipaddress.ip_network("100.64.0.0/10")


def nuova_chiave():
    return secrets.token_urlsafe(24)


def _host_locale(h):
    """«127.0.0.1:8766», «localhost», «[::1]:8766» -> True. Un sito con un DNS truccato che punta a 127.0.0.1 ha un
    altro nome nell'intestazione Host: non passa per il computer."""
    h = (h or "").strip().lower()
    if h.startswith("["):
        h = h[1:h.find("]")] if "]" in h else h[1:]
    elif h.count(":") == 1:
        h = h.split(":", 1)[0]
    return h in ("127.0.0.1", "localhost", "::1")


def dal_computer(ip, headers, attivo=None):
    """La richiesta viene dal computer stesso? Indirizzo 127.0.0.1, nome (Host) del computer e niente proxy davanti
    (tailscale serve dell'app https, un reverse proxy) che farebbe sembrare locale una richiesta che arriva da
    fuori. Sempre, anche con il telefono spento: tailscale serve resta acceso e passa da 127.0.0.1."""
    try:
        lo = ipaddress.ip_address(ip.split("%")[0]).is_loopback
    except ValueError:
        lo = False
    return lo and _host_locale(headers.get("Host")) and not any(
        headers.get(k) for k in ("X-Forwarded-For", "X-Forwarded-Host", "X-Forwarded-Proto", "Forwarded",
                                 "X-Real-IP", "Tailscale-User-Login", "Tailscale-Headers-Info"))


def chiave_valida(chiave, query, cookie_header):
    """-> (ok, da_query): la chiave è nell'indirizzo (QR code, icona sulla schermata Home) o nel cookie."""
    if not chiave:
        return False, False
    q = dict(urllib.parse.parse_qsl(query or "")).get("chiave", "")
    if q and hmac.compare_digest(q, chiave):
        return True, True
    try:
        c = SimpleCookie(cookie_header or "")
        v = c[COOKIE].value if COOKIE in c else ""
    except Exception:
        v = ""
    return bool(v) and hmac.compare_digest(v, chiave), False


def intestazione_cookie(chiave):
    return f"{COOKIE}={chiave}; Path=/; Max-Age=31536000; HttpOnly; SameSite=Lax"


PAGINA_NON_COLLEGATO = """<!doctype html><html lang="it"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>OpenHoop</title>
<style>body{font-family:system-ui,sans-serif;background:#f3f4f0;color:#1c2420;display:grid;place-items:center;min-height:100vh;margin:0;padding:20px;box-sizing:border-box}
div{max-width:420px;background:#fff;border:1px solid #dde1da;border-radius:16px;padding:22px}h1{font-size:1.2rem;margin:0 0 10px}p{line-height:1.45;margin:8px 0;color:#444}</style></head>
<body><div><h1>OpenHoop: questo telefono non è collegato</h1>
<p>Sul computer apri OpenHoop → <b>Impostazioni → Usa OpenHoop dal telefono</b> e inquadra il QR code con la fotocamera.</p>
<p lang="en">This phone is not connected. On the computer open OpenHoop → <b>Settings → Use OpenHoop from your phone</b> and scan the QR code.</p>
</div></body></html>"""


# ---------------- indirizzi del computer ----------------
def indirizzi():
    """[(tipo, ip)]: «casa» = la scheda di rete che porta a internet (Wi-Fi o cavo), «tailscale» = 100.64.0.0/10
    (raggiungibile anche fuori casa). Le schede virtuali (VMware, VirtualBox, Hyper-V) non c'entrano."""
    out = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("192.0.2.1", 9))         # UDP: non parte niente, serve solo a sapere quale scheda si userebbe
            ip = s.getsockname()[0]
        finally:
            s.close()
        a = ipaddress.ip_address(ip)
        if not (a.is_loopback or a.is_link_local or a in _TAILSCALE):
            out.append(("casa", ip))
    except OSError:
        pass
    try:
        tutti = {i[4][0] for i in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)}
    except OSError:
        tutti = set()
    for ip in sorted(tutti):
        if ipaddress.ip_address(ip) in _TAILSCALE:
            out.append(("tailscale", ip))
    return out


def qr_svg(testo):
    """QR code in SVG (segno); None se la libreria manca (si mostra solo l'indirizzo da scrivere)."""
    try:
        import segno
    except ImportError:
        return None
    import io
    b = io.BytesIO()                 # file SVG completo (con xmlns): svg_inline va solo dentro una pagina HTML
    segno.make(testo, error="m").save(b, kind="svg", scale=6, border=2, dark="#1c2420", light="#ffffff", xmldecl=False)
    return b.getvalue()


# ---------------- Windows: firewall e tipo di rete ----------------
def nome_regola(porta):
    return f"OpenHoop (telefono, porta {porta})"


def _ps(script, timeout=20):
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], capture_output=True,
                       timeout=timeout, creationflags=_NO_FINESTRA, stdin=subprocess.DEVNULL)
    return r.stdout.decode("utf-8", "replace").strip()


def exe_processo():
    """Il programma che ascolta davvero (con un venv di Windows python.exe del venv avvia quello di base: le regole
    del firewall valgono per quest'ultimo)."""
    try:
        import ctypes
        from ctypes import wintypes
        k = ctypes.WinDLL("kernel32")           # istanza propria: i tipi dichiarati qui non toccano windll.kernel32
        k.GetCurrentProcess.restype = wintypes.HANDLE
        k.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                 ctypes.POINTER(wintypes.DWORD)]
        k.QueryFullProcessImageNameW.restype = wintypes.BOOL
        buf = ctypes.create_unicode_buffer(2048)
        n = wintypes.DWORD(2048)
        if k.QueryFullProcessImageNameW(k.GetCurrentProcess(), 0, buf, ctypes.byref(n)):
            return buf.value
    except Exception:
        pass
    return sys.executable


_STATO = {"t": 0, "v": None}
_STATO_LOCK = threading.Lock()


def stato_rete(porta, ips, forza=False):
    """{regola: bool, bloccato: bool, reti: {ip: "Private"|"Public"|"DomainAuthenticated"}} (None se non si sa).
    Una chiamata a PowerShell (~1 s): si tiene per 30 s."""
    if sys.platform != "win32":
        return None
    with _STATO_LOCK:
        if not forza and _STATO["v"] is not None and time.time() - _STATO["t"] < 30:
            return _STATO["v"]
        exe = exe_processo().replace("'", "''")
        lista = ",".join("'" + ip + "'" for ip in ips) or "''"
        script = (
            "$ErrorActionPreference='SilentlyContinue';"
            f"$r = [bool](Get-NetFirewallRule -DisplayName '{nome_regola(porta)}' | Where-Object {{ $_.Enabled -eq 'True' }});"
            f"$b = [bool](Get-NetFirewallApplicationFilter -Program '{exe}' | Get-NetFirewallRule | "
            "Where-Object { $_.Direction -eq 'Inbound' -and $_.Action -eq 'Block' -and $_.Enabled -eq 'True' });"
            "$n = @{}; foreach ($ip in @(" + lista + ")) { if ($ip) { $i = (Get-NetIPAddress -IPAddress $ip).InterfaceIndex;"
            " if ($i) { $n[$ip] = [string](Get-NetConnectionProfile -InterfaceIndex $i).NetworkCategory } } };"
            "@{regola=$r; bloccato=$b; reti=$n} | ConvertTo-Json -Compress")
        try:
            v = json.loads(_ps(script) or "null")
        except (OSError, ValueError, subprocess.TimeoutExpired):
            v = None
        _STATO.update(t=time.time(), v=v)
        return v


def sblocca_firewall(porta):
    """Chiede a Windows (finestra di conferma dell'amministratore) di lasciar entrare i telefoni: toglie i blocchi
    messi su OpenHoop se all'avviso del firewall si era premuto «Annulla» e apre la porta sulle reti private.
    -> True se fatto, False se annullato."""
    exe = exe_processo().replace("'", "''")
    nome = nome_regola(porta)
    dentro = (
        "$ErrorActionPreference='SilentlyContinue';"
        f"Get-NetFirewallApplicationFilter -Program '{exe}' | Get-NetFirewallRule | "
        "Where-Object { $_.Direction -eq 'Inbound' -and $_.Action -eq 'Block' } | Remove-NetFirewallRule;"
        f"Remove-NetFirewallRule -DisplayName '{nome}';"
        f"New-NetFirewallRule -DisplayName '{nome}' -Direction Inbound -Action Allow -Protocol TCP "
        f"-LocalPort {int(porta)} -Profile Private,Domain | Out-Null")
    enc = base64.b64encode(dentro.encode("utf-16-le")).decode()
    fuori = ("try { Start-Process powershell -Verb RunAs -Wait -WindowStyle Hidden "
             f"-ArgumentList '-NoProfile','-NonInteractive','-EncodedCommand','{enc}'; 'ok' }} catch {{ 'no' }}")
    try:
        esito = _ps(fuori, timeout=300)
    except (OSError, subprocess.TimeoutExpired):
        esito = "no"
    _STATO["v"] = None                          # da rileggere
    return esito.endswith("ok")


# ---------------- App vera sul telefono: https con Tailscale ----------------
# Chrome su Android installa le app (senza barra dell'indirizzo) solo in https. Tailscale dà a ogni computer un nome
# …ts.net con un certificato vero e con «tailscale serve» fa da tramite https -> http://127.0.0.1:porta (niente
# firewall, niente amministratore). Le richieste che arrivano così hanno X-Forwarded-For: per dal_computer sono
# del telefono (serve la chiave).
_TS = {"t": 0, "v": None}


def _tailscale_exe():
    import os
    import shutil
    p = shutil.which("tailscale")
    if p:
        return p
    for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)")):
        if base and os.path.exists(os.path.join(base, "Tailscale", "tailscale.exe")):
            return os.path.join(base, "Tailscale", "tailscale.exe")
    return None


def _ts(args, timeout=15):
    exe = _tailscale_exe()
    if not exe:
        return None
    try:
        r = subprocess.run([exe] + args, capture_output=True, timeout=timeout, creationflags=_NO_FINESTRA,
                           stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.returncode, (r.stdout + r.stderr).decode("utf-8", "replace").strip()


def app_https(porta, forza=False):
    """None = Tailscale non c'è / non è collegato. Altrimenti {nome, https (certificati attivi nella rete Tailscale),
    stato: "acceso" (porta 443 -> questo OpenHoop) | "spento" | "occupato" (443 usata da altro), altro}.
    Si tiene per 30 s."""
    if not forza and _TS["v"] is not None and time.time() - _TS["t"] < 30:
        return _TS["v"]["info"]
    info = None
    r = _ts(["status", "--json"])
    try:
        d = json.loads(r[1]) if r and r[0] == 0 else None
    except ValueError:
        d = None
    if d and d.get("BackendState") == "Running":
        nome = ((d.get("Self") or {}).get("DNSName") or "").rstrip(".")
        if nome:
            info = {"nome": nome, "https": nome in (d.get("CertDomains") or []), "stato": "spento", "altro": ""}
            s = _ts(["serve", "status", "--json"])
            try:
                cfg = json.loads(s[1]) if s and s[0] == 0 and s[1].startswith("{") else {}
            except ValueError:
                cfg = {}
            radice = (((cfg.get("Web") or {}).get(f"{nome}:443") or {}).get("Handlers") or {}).get("/")
            if radice:                                  # conta solo «/»: altre cartelle servite non danno noia
                dest = radice.get("Proxy") or radice.get("Path") or radice.get("Text") or "?"
                ok = dest.rstrip("/") in (f"http://127.0.0.1:{porta}", f"http://localhost:{porta}")
                info.update(stato="acceso" if ok else "occupato", altro="" if ok else dest)
    _TS.update(t=time.time(), v={"info": info})
    return info


def app_accendi(porta):
    """tailscale serve --bg: resta acceso anche dopo il riavvio del computer. -> (ok, messaggio)"""
    r = _ts(["serve", "--bg", "--https=443", f"http://127.0.0.1:{int(porta)}"], timeout=40)
    _TS["v"] = None
    if r is None:
        return False, "Tailscale non risponde"
    return r[0] == 0, r[1]


def app_spegni(porta):
    """Solo se «/» della porta 443 di Tailscale porta a questo OpenHoop (le altre cartelle servite restano)."""
    i = app_https(porta, forza=True)
    if i and i["stato"] == "acceso":
        _ts(["serve", "--https=443", "--set-path=/", "off"])
    _TS["v"] = None


def nome_scaricato(nome):
    """Content-Disposition con nome non solo ASCII (accenti, giapponese) e ripiego ASCII per i browser vecchi."""
    asc = "".join(c if 32 <= ord(c) < 127 and c not in '"\\' else "_" for c in nome) or "ricamo"
    return f"attachment; filename=\"{asc}\"; filename*=UTF-8''{urllib.parse.quote(nome, safe='')}"
