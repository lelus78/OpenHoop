package io.github.lelus78.openhoop;

import android.Manifest;
import android.annotation.SuppressLint;
import android.app.AlertDialog;
import android.app.DownloadManager;
import android.content.BroadcastReceiver;
import android.content.ClipboardManager;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.database.Cursor;
import android.graphics.Color;
import android.graphics.Typeface;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Environment;
import android.provider.MediaStore;
import android.text.InputType;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.webkit.CookieManager;
import android.webkit.DownloadListener;
import android.webkit.JavascriptInterface;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import androidx.activity.ComponentActivity;
import androidx.activity.OnBackPressedCallback;
import androidx.activity.result.ActivityResultLauncher;
import androidx.activity.result.contract.ActivityResultContracts;
import androidx.core.content.ContextCompat;
import androidx.core.content.FileProvider;

import com.journeyapps.barcodescanner.ScanContract;
import com.journeyapps.barcodescanner.ScanOptions;

import java.io.File;
import java.net.URLDecoder;
import java.nio.charset.StandardCharsets;
import java.util.HashMap;
import java.util.Map;

/**
 * OpenHoop per Android: la pagina di OpenHoop del computer di casa, a schermo intero, senza barra dell'indirizzo.
 * Il collegamento (indirizzo del computer + chiave) arriva dal QR code in Impostazioni → «Usa OpenHoop dal
 * telefono»: http://192.168.x.x:porta/?chiave=… (in casa) o https://nome.ts.net/?chiave=… (Tailscale).
 * Il resto lo fa la pagina; qui solo quello che un browser fa da sé: scaricare i file, scegliere le foto,
 * il tasto Indietro (chiude prima finestre e menu della pagina) e i link esterni nel browser.
 */
public class MainActivity extends ComponentActivity {
    private static final String PREF = "openhoop", K_LINK = "link";

    private WebView web;
    private ScrollView schermo;
    private TextView sTitolo, sTesto;
    private Button sPrimo, sSecondo, sTerzo;
    private ValueCallback<Uri[]> fileCb;
    private WebChromeClient.FileChooserParams fileParams;
    private Uri fotoUri;
    private long ultimoIndietro;
    private String[] downloadInAttesa;           // {indirizzo, nome}: aspetta il permesso (Android 7-9)
    private final Map<Long, String> scaricamenti = new HashMap<>();

    private final ActivityResultLauncher<ScanOptions> scanner = registerForActivityResult(new ScanContract(), r -> {
        if (r.getContents() != null) usaLink(r.getContents());
    });
    private final ActivityResultLauncher<Intent> sceltaFile = registerForActivityResult(
            new ActivityResultContracts.StartActivityForResult(), r -> {
                Uri[] scelti = null;
                if (r.getResultCode() == RESULT_OK) {
                    Intent d = r.getData();
                    if (d != null && d.getClipData() != null) {
                        int n = d.getClipData().getItemCount();
                        scelti = new Uri[n];
                        for (int k = 0; k < n; k++) scelti[k] = d.getClipData().getItemAt(k).getUri();
                    } else if (d != null && d.getData() != null) {
                        scelti = new Uri[]{d.getData()};
                    } else if (fotoUri != null && new File(getCacheDir(), "foto/" + fotoUri.getLastPathSegment()).length() > 0) {
                        scelti = new Uri[]{fotoUri};          // fotografia scattata ora
                    }
                }
                if (fileCb != null) fileCb.onReceiveValue(scelti);
                fileCb = null;
            });
    private final ActivityResultLauncher<String> permessoFoto = registerForActivityResult(
            new ActivityResultContracts.RequestPermission(), ok -> apriSceltaFile(ok));
    private final ActivityResultLauncher<String> permessoScrittura = registerForActivityResult(
            new ActivityResultContracts.RequestPermission(), ok -> {
                String[] d = downloadInAttesa;
                downloadInAttesa = null;
                if (ok && d != null) scarica(d[0], null, d[1], true);
                else if (d != null) avviso(getString(R.string.permesso_scrittura));
            });

    private final BroadcastReceiver finito = new BroadcastReceiver() {
        @Override
        public void onReceive(Context c, Intent i) {
            long id = i.getLongExtra(DownloadManager.EXTRA_DOWNLOAD_ID, -1);
            String nome = scaricamenti.remove(id);
            if (nome == null) return;
            DownloadManager dm = (DownloadManager) getSystemService(DOWNLOAD_SERVICE);
            boolean ok = false;
            try (Cursor cur = dm.query(new DownloadManager.Query().setFilterById(id))) {
                if (cur != null && cur.moveToFirst())
                    ok = cur.getInt(cur.getColumnIndexOrThrow(DownloadManager.COLUMN_STATUS)) == DownloadManager.STATUS_SUCCESSFUL;
            } catch (Exception ignored) {
            }
            avviso(ok ? getString(R.string.scaricato, nome) : getString(R.string.download_fallito));
        }
    };

    @Override
    protected void onCreate(Bundle stato) {
        super.onCreate(stato);
        FrameLayout radice = new FrameLayout(this);
        web = new WebView(this);
        radice.addView(web, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        schermo = costruisciSchermo();
        radice.addView(schermo, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        setContentView(radice);
        preparaWeb();

        getOnBackPressedDispatcher().addCallback(this, new OnBackPressedCallback(true) {
            @Override
            public void handleOnBackPressed() {
                indietro();
            }
        });
        ContextCompat.registerReceiver(this, finito, new IntentFilter(DownloadManager.ACTION_DOWNLOAD_COMPLETE),
                ContextCompat.RECEIVER_EXPORTED);

        if (daPagina(getIntent())) return;
        String l = link();
        if (l == null) mostraSchermo(getString(R.string.app_name), getString(R.string.benvenuto_testo), false);
        else apri(l);
    }

    @Override
    protected void onNewIntent(Intent i) {
        super.onNewIntent(i);
        setIntent(i);
        daPagina(i);
    }

    /** «Ho già l'app» nella pagina aperta in Chrome: openhoop://collega?u=<link con la chiave>. true = gestito. */
    private boolean daPagina(Intent i) {
        Uri d = i == null ? null : i.getData();
        if (d == null || !"openhoop".equalsIgnoreCase(d.getScheme()) || !"collega".equalsIgnoreCase(d.getHost())) return false;
        i.setData(null);                               // non rifarlo se Android ricrea l'attività
        Uri u;
        try {
            u = linkValido(d.getQueryParameter("u"));
        } catch (Exception e) {
            u = null;
        }
        if (u == null) {
            avviso(getString(R.string.link_non_valido));
            return false;
        }
        String l = link(), nuovo = u.toString();
        if (l == null || l.equals(nuovo)) {
            usaLink(nuovo);
            return true;
        }
        // un altro computer (o un sito qualsiasi che prova a farsi aprire dall'app): si chiede
        if (web.getUrl() == null) apri(l);             // aperta ora: intanto il computer di sempre
        new AlertDialog.Builder(this)
                .setMessage(getString(R.string.collega_conferma, u.getHost() + (u.getPort() != -1 ? ":" + u.getPort() : "")))
                .setPositiveButton(R.string.ok, (dd, w) -> usaLink(nuovo))
                .setNegativeButton(R.string.annulla, null)
                .show();
        return true;
    }

    /** Appena installata: il link l'ha messo negli appunti «Installa l'app» nella pagina (Android lascia leggere gli
     *  appunti solo all'app in primo piano, quindi qui e non in onCreate). */
    private boolean appuntiGuardati;

    @Override
    public void onWindowFocusChanged(boolean aFuoco) {
        super.onWindowFocusChanged(aFuoco);
        if (!aFuoco || appuntiGuardati || link() != null) return;
        appuntiGuardati = true;
        try {
            ClipboardManager cm = (ClipboardManager) getSystemService(CLIPBOARD_SERVICE);
            if (cm == null || !cm.hasPrimaryClip() || cm.getPrimaryClip().getItemCount() == 0) return;
            CharSequence c = cm.getPrimaryClip().getItemAt(0).coerceToText(this);
            Uri u = c == null ? null : linkValido(c.toString());
            if (u == null) return;
            usaLink(u.toString());
            avviso(getString(R.string.collegata, u.getHost() + (u.getPort() != -1 ? ":" + u.getPort() : "")));
        } catch (Exception ignored) {
        }
    }

    @Override
    protected void onDestroy() {
        try {
            unregisterReceiver(finito);
        } catch (Exception ignored) {
        }
        web.destroy();
        super.onDestroy();
    }

    @Override
    protected void onPause() {
        super.onPause();
        CookieManager.getInstance().flush();     // il cookie del collegamento resta anche se Android chiude l'app
    }

    // ---------------- collegamento ----------------
    private String link() {
        return getSharedPreferences(PREF, MODE_PRIVATE).getString(K_LINK, null);
    }

    /** Il testo del QR code è un collegamento di OpenHoop? http(s)://computer[:porta]/…?chiave=… */
    private static Uri linkValido(String testo) {
        if (testo == null) return null;
        Uri u = Uri.parse(testo.trim());
        String s = u.getScheme();
        if (s == null || u.getHost() == null || u.getHost().isEmpty()) return null;
        if (!s.equalsIgnoreCase("http") && !s.equalsIgnoreCase("https")) return null;
        String k;
        try {
            k = u.getQueryParameter("chiave");
        } catch (UnsupportedOperationException e) {
            return null;
        }
        if (k == null || k.length() < 16) return null;
        return u.buildUpon().path("/").build();
    }

    private void usaLink(String testo) {
        Uri u = linkValido(testo);
        if (u == null) {
            avviso(getString(R.string.link_non_valido));
            return;
        }
        getSharedPreferences(PREF, MODE_PRIVATE).edit().putString(K_LINK, u.toString()).apply();
        web.clearHistory();
        apri(u.toString());
    }

    private void scansiona() {
        ScanOptions o = new ScanOptions();
        o.setDesiredBarcodeFormats(ScanOptions.QR_CODE);
        o.setPrompt(getString(R.string.scan_prompt));
        o.setBeepEnabled(false);
        o.setOrientationLocked(false);
        scanner.launch(o);
    }

    private void incolla() {
        EditText e = new EditText(this);
        e.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        e.setHint("http://192.168.1.10:8766/?chiave=…");
        ClipboardManager cm = (ClipboardManager) getSystemService(CLIPBOARD_SERVICE);
        try {
            if (cm != null && cm.hasPrimaryClip() && cm.getPrimaryClip().getItemCount() > 0) {
                CharSequence c = cm.getPrimaryClip().getItemAt(0).coerceToText(this);
                if (c != null && linkValido(c.toString()) != null) e.setText(c);
            }
        } catch (Exception ignored) {
        }
        int p = dp(20);
        FrameLayout f = new FrameLayout(this);
        f.setPadding(p, dp(8), p, 0);
        f.addView(e);
        new AlertDialog.Builder(this)
                .setTitle(R.string.incolla_titolo)
                .setView(f)
                .setPositiveButton(R.string.ok, (d, w) -> usaLink(e.getText().toString()))
                .setNegativeButton(R.string.annulla, null)
                .show();
    }

    // ---------------- pagina ----------------
    @SuppressLint({"SetJavaScriptEnabled", "AddJavascriptInterface"})
    private void preparaWeb() {
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setDatabaseEnabled(true);
        s.setSupportZoom(false);
        s.setBuiltInZoomControls(false);
        s.setAllowFileAccess(false);
        s.setAllowContentAccess(false);
        s.setMediaPlaybackRequiresUserGesture(true);
        s.setUserAgentString(s.getUserAgentString() + " OpenHoopApp/" + BuildConfigVersione());
        CookieManager.getInstance().setAcceptCookie(true);
        web.setBackgroundColor(Color.rgb(243, 244, 240));

        web.addJavascriptInterface(new Ponte(), "OpenHoopApp");
        web.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest r) {
                Uri u = r.getUrl();
                if (stessoComputer(u)) return false;
                apriFuori(u);                          // Ko-fi, GitHub, siti dei disegni: nel browser
                return true;
            }

            @Override
            public void onReceivedError(WebView v, WebResourceRequest r, WebResourceError e) {
                if (r.isForMainFrame()) mostraSchermo(getString(R.string.errore_titolo), getString(R.string.errore_testo), true);
            }

            @Override
            public void onReceivedHttpError(WebView v, WebResourceRequest r, WebResourceResponse resp) {
                if (r.isForMainFrame() && resp.getStatusCode() == 403 && stessoComputer(r.getUrl()))
                    mostraSchermo(getString(R.string.scollegato_titolo), getString(R.string.scollegato_testo), false);
            }
        });
        web.setWebChromeClient(new WebChromeClient() {
            @Override
            public boolean onShowFileChooser(WebView v, ValueCallback<Uri[]> cb, FileChooserParams p) {
                if (fileCb != null) fileCb.onReceiveValue(null);
                fileCb = cb;
                fileParams = p;
                boolean immagini = false;
                for (String a : p.getAcceptTypes()) if (a != null && a.startsWith("image")) immagini = true;
                if (immagini && ContextCompat.checkSelfPermission(MainActivity.this, Manifest.permission.CAMERA)
                        != PackageManager.PERMISSION_GRANTED) {
                    permessoFoto.launch(Manifest.permission.CAMERA);   // per offrire anche «scatta una foto»
                } else {
                    apriSceltaFile(immagini);
                }
                return true;
            }
        });
        web.setDownloadListener((DownloadListener) (url, ua, disp, mime, lung) -> scarica(url, disp, null, true));
    }

    private static String BuildConfigVersione() {
        return "1.0";
    }

    private boolean stessoComputer(Uri u) {
        String l = link();
        if (l == null || u == null) return false;
        Uri b = Uri.parse(l);
        return b.getHost() != null && b.getHost().equalsIgnoreCase(u.getHost()) && porta(b) == porta(u)
                && b.getScheme() != null && b.getScheme().equalsIgnoreCase(u.getScheme());
    }

    private static int porta(Uri u) {
        if (u.getPort() != -1) return u.getPort();
        return "https".equalsIgnoreCase(u.getScheme()) ? 443 : 80;
    }

    private void apriFuori(Uri u) {
        try {
            startActivity(new Intent(Intent.ACTION_VIEW, u));
        } catch (Exception e) {
            avviso(getString(R.string.nessuna_app));
        }
    }

    private void apri(String l) {
        schermo.setVisibility(View.GONE);
        web.setVisibility(View.VISIBLE);
        web.loadUrl(l);
    }

    /** Schermata dell'app: benvenuto, computer che non risponde, telefono scollegato. */
    private void mostraSchermo(String titolo, String testo, boolean riprova) {
        sTitolo.setText(titolo);
        sTesto.setText(testo);
        sPrimo.setVisibility(riprova ? View.VISIBLE : View.GONE);
        schermo.setVisibility(View.VISIBLE);
        schermo.scrollTo(0, 0);
        web.setVisibility(View.INVISIBLE);
        web.stopLoading();
    }

    private ScrollView costruisciSchermo() {
        ScrollView sv = new ScrollView(this);
        sv.setFillViewport(true);
        sv.setBackgroundColor(Color.rgb(243, 244, 240));
        LinearLayout l = new LinearLayout(this);
        l.setOrientation(LinearLayout.VERTICAL);
        l.setGravity(Gravity.CENTER_HORIZONTAL | Gravity.CENTER_VERTICAL);
        int p = dp(28);
        l.setPadding(p, p, p, p);
        ImageView ic = new ImageView(this);
        ic.setImageResource(R.mipmap.ic_launcher_foreground);
        l.addView(ic, new LinearLayout.LayoutParams(dp(150), dp(150)));
        sTitolo = new TextView(this);
        sTitolo.setTextSize(TypedValue.COMPLEX_UNIT_SP, 22);
        sTitolo.setTypeface(Typeface.DEFAULT_BOLD);
        sTitolo.setTextColor(Color.rgb(28, 36, 32));
        sTitolo.setGravity(Gravity.CENTER);
        l.addView(sTitolo);
        sTesto = new TextView(this);
        sTesto.setTextSize(TypedValue.COMPLEX_UNIT_SP, 16);
        sTesto.setTextColor(Color.rgb(68, 68, 68));
        sTesto.setGravity(Gravity.CENTER);
        sTesto.setLineSpacing(0, 1.25f);
        LinearLayout.LayoutParams lt = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lt.setMargins(0, dp(12), 0, dp(24));
        l.addView(sTesto, lt);
        sPrimo = bottone(getString(R.string.btn_riprova), true, v -> {
            String k = link();
            if (k != null) apri(k);
        });
        sSecondo = bottone(getString(R.string.btn_scansiona), false, v -> scansiona());
        sTerzo = bottone(getString(R.string.btn_incolla), false, v -> incolla());
        l.addView(sPrimo);
        l.addView(sSecondo);
        l.addView(sTerzo);
        sv.addView(l);
        return sv;
    }

    private Button bottone(String testo, boolean pieno, View.OnClickListener cl) {
        Button b = new Button(this);
        b.setText(testo);
        b.setAllCaps(false);
        b.setTextSize(TypedValue.COMPLEX_UNIT_SP, 16);
        b.setOnClickListener(cl);
        if (pieno) {
            b.setBackgroundTintList(android.content.res.ColorStateList.valueOf(Color.rgb(44, 106, 86)));
            b.setTextColor(Color.WHITE);
        }
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(dp(280), ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.setMargins(0, dp(6), 0, dp(6));
        b.setLayoutParams(lp);
        return b;
    }

    private int dp(int v) {
        return Math.round(TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, v, getResources().getDisplayMetrics()));
    }

    private void avviso(String t) {
        Toast.makeText(this, t, Toast.LENGTH_LONG).show();
    }

    // ---------------- tasto Indietro ----------------
    private void indietro() {
        if (schermo.getVisibility() == View.VISIBLE || web.getVisibility() != View.VISIBLE) {
            esciConConferma();
            return;
        }
        // la pagina chiude prima quello che è aperto (finestra, menu, filtri): vedi ohIndietro in app.html
        web.evaluateJavascript("(function(){try{return typeof ohIndietro==='function'?(ohIndietro()?'si':'no'):'altra'}catch(e){return 'no'}})()",
                r -> {
                    if ("\"si\"".equals(r)) return;
                    if ("\"altra\"".equals(r) && web.canGoBack()) {    // una pagina diversa da OpenHoop (un allegato)
                        web.goBack();
                        return;
                    }
                    esciConConferma();
                });
    }

    private void esciConConferma() {
        long ora = System.currentTimeMillis();
        if (ora - ultimoIndietro < 2500) {
            finish();
            return;
        }
        ultimoIndietro = ora;
        Toast.makeText(this, R.string.esci_ancora, Toast.LENGTH_SHORT).show();
    }

    // ---------------- foto e file per la pagina (diario) ----------------
    private void apriSceltaFile(boolean conFotocamera) {
        if (fileCb == null) return;
        Intent scegli;
        try {
            scegli = fileParams.createIntent();
        } catch (Exception e) {
            scegli = new Intent(Intent.ACTION_GET_CONTENT).setType("*/*");
        }
        scegli.addCategory(Intent.CATEGORY_OPENABLE);
        if (fileParams.getMode() == WebChromeClient.FileChooserParams.MODE_OPEN_MULTIPLE)
            scegli.putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true);
        Intent chi = Intent.createChooser(scegli, getString(R.string.foto));
        fotoUri = null;
        if (conFotocamera && ContextCompat.checkSelfPermission(this, Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED) {
            try {
                File dir = new File(getCacheDir(), "foto");
                File[] vecchie = dir.listFiles();
                if (vecchie != null) for (File f : vecchie) //noinspection ResultOfMethodCallIgnored
                    f.delete();
                //noinspection ResultOfMethodCallIgnored
                dir.mkdirs();
                File f = new File(dir, "foto_" + System.currentTimeMillis() + ".jpg");
                fotoUri = FileProvider.getUriForFile(this, getPackageName() + ".foto", f);
                Intent scatta = new Intent(MediaStore.ACTION_IMAGE_CAPTURE);
                scatta.putExtra(MediaStore.EXTRA_OUTPUT, fotoUri);
                scatta.addFlags(Intent.FLAG_GRANT_WRITE_URI_PERMISSION | Intent.FLAG_GRANT_READ_URI_PERMISSION);
                chi.putExtra(Intent.EXTRA_INITIAL_INTENTS, new Intent[]{scatta});
            } catch (Exception e) {
                fotoUri = null;
            }
        }
        try {
            sceltaFile.launch(chi);
        } catch (Exception e) {
            fileCb.onReceiveValue(null);
            fileCb = null;
            avviso(getString(R.string.nessuna_app));
        }
    }

    // ---------------- scaricare (file per la macchina, allegati) ----------------
    /** @param nomeDato nome deciso dalla pagina (o null); avvisa = la pagina non ha già detto «Scarico…» */
    private void scarica(String url, String disp, String nomeDato, boolean avvisa) {
        Uri u = Uri.parse(url);
        if (!stessoComputer(u)) {
            apriFuori(u);
            return;
        }
        String nome = nomeDato != null && !nomeDato.trim().isEmpty() ? pulisci(nomeDato) : nomeFile(disp, u);
        if (Build.VERSION.SDK_INT < 29 && ContextCompat.checkSelfPermission(this, Manifest.permission.WRITE_EXTERNAL_STORAGE)
                != PackageManager.PERMISSION_GRANTED) {
            downloadInAttesa = new String[]{url, nome};
            permessoScrittura.launch(Manifest.permission.WRITE_EXTERNAL_STORAGE);
            return;
        }
        try {
            DownloadManager.Request r = new DownloadManager.Request(u);
            String c = CookieManager.getInstance().getCookie(url);
            if (c != null) r.addRequestHeader("Cookie", c);
            r.addRequestHeader("User-Agent", web.getSettings().getUserAgentString());
            r.setTitle(nome);
            r.setNotificationVisibility(DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED);
            r.setDestinationInExternalPublicDir(Environment.DIRECTORY_DOWNLOADS, nome);
            DownloadManager dm = (DownloadManager) getSystemService(DOWNLOAD_SERVICE);
            scaricamenti.put(dm.enqueue(r), nome);
            if (avvisa) avviso(getString(R.string.scarico, nome));
        } catch (Exception e) {
            avviso(getString(R.string.download_fallito));
        }
    }

    /** Nome dal Content-Disposition del server (filename*=UTF-8''… per accenti e giapponese) o dall'indirizzo. */
    static String nomeFile(String disp, Uri u) {
        String nome = null;
        if (disp != null) {
            for (String parte : disp.split(";")) {
                String p = parte.trim();
                if (p.toLowerCase(java.util.Locale.ROOT).startsWith("filename*=")) {
                    String v = p.substring(10).trim();
                    int q = v.indexOf("''");
                    if (q >= 0) v = v.substring(q + 2);
                    try {
                        nome = URLDecoder.decode(v.replace("+", "%2B"), StandardCharsets.UTF_8.name());
                    } catch (Exception ignored) {
                    }
                    break;
                }
                if (p.toLowerCase(java.util.Locale.ROOT).startsWith("filename=") && nome == null)
                    nome = p.substring(9).trim().replace("\"", "");
            }
        }
        if (nome == null || nome.isEmpty()) {
            String f = null;
            try {
                f = u.getQueryParameter("f");                  // allegato: /api/allegato?i=…&f=nome
            } catch (Exception ignored) {
            }
            nome = f != null ? f : "OpenHoop";
        }
        return pulisci(nome);
    }

    static String pulisci(String nome) {
        nome = nome.replaceAll("[\\\\/:*?\"<>|\\x00-\\x1f]", "_").trim();
        if (nome.isEmpty() || nome.startsWith(".")) nome = "OpenHoop" + nome;
        return nome.length() > 120 ? nome.substring(0, 120) : nome;
    }

    // ---------------- per la pagina (window.OpenHoopApp) ----------------
    private class Ponte {
        @JavascriptInterface
        public void scarica(String url, String nome) {
            runOnUiThread(() -> MainActivity.this.scarica(url, null, nome, false));
        }

        @JavascriptInterface
        public void cambiaCollegamento() {
            runOnUiThread(() -> mostraSchermo(getString(R.string.btn_cambia), getString(R.string.benvenuto_testo), false));
        }

        @JavascriptInterface
        public String versione() {
            return BuildConfigVersione();
        }
    }
}
