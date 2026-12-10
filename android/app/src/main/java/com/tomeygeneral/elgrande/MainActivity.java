package com.tomeygeneral.elgrande;

import android.Manifest;
import android.app.Activity;
import android.app.AlertDialog;
import android.content.ClipData;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.provider.Settings;
import android.view.View;
import android.webkit.CookieManager;
import android.webkit.JavascriptInterface;
import android.webkit.URLUtil;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.FrameLayout;
import android.widget.ProgressBar;
import android.widget.Toast;

import androidx.core.content.ContextCompat;
import androidx.core.content.FileProvider;

import com.chaquo.python.Python;

import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.security.SecureRandom;
import java.util.ArrayList;
import java.util.List;

public class MainActivity extends Activity {
    private static final String ROOT = "http://127.0.0.1:8765";
    private static final int FILE_CHOOSER_REQUEST = 4101;
    private static final int NOTIF_PERM_REQUEST = 4102;

    private WebView web;
    private final Handler ui = new Handler(Looper.getMainLooper());
    private static String processSession;
    private String session;
    private ValueCallback<Uri[]> filePathCallback;

    @Override
    public void onCreate(Bundle state) {
        super.onCreate(state);
        synchronized (MainActivity.class) {
            if (processSession == null) {
                byte[] random = new byte[32];
                new SecureRandom().nextBytes(random);
                StringBuilder key = new StringBuilder();
                for (byte b : random) key.append(String.format(java.util.Locale.ROOT, "%02x", b & 0xff));
                processSession = key.toString();
            }
            session = processSession;
        }

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU
                && ContextCompat.checkSelfPermission(this, Manifest.permission.POST_NOTIFICATIONS)
                != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[]{Manifest.permission.POST_NOTIFICATIONS}, NOTIF_PERM_REQUEST);
        }

        FrameLayout frame = new FrameLayout(this);
        web = new WebView(this);
        frame.addView(web);
        ProgressBar loading = new ProgressBar(this);
        FrameLayout.LayoutParams lp = new FrameLayout.LayoutParams(130, 130,
                android.view.Gravity.CENTER);
        frame.addView(loading, lp);
        setContentView(frame);
        if ("suite".equals(BuildConfig.EL_GRANDE_EDITION)
                || "outreach".equals(BuildConfig.EL_GRANDE_EDITION)
                || "shop_desk".equals(BuildConfig.EL_GRANDE_EDITION)) {
            startBundledOllama(false);
        }

        WebSettings settings = web.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setAllowFileAccess(true);
        settings.setAllowContentAccess(true);
        settings.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        web.addJavascriptInterface(new OllamaBridge(), "ElGrandeNative");
        WebView.setWebContentsDebuggingEnabled(false);
        CookieManager.getInstance().setAcceptCookie(true);
        CookieManager.getInstance().setCookie(ROOT, "eg_session=" + session
                + "; Path=/; HttpOnly; SameSite=Strict", ignored -> CookieManager.getInstance().flush());
        web.setWebChromeClient(new WebChromeClient() {
            @Override
            public boolean onShowFileChooser(WebView webView, ValueCallback<Uri[]> callback,
                                             FileChooserParams params) {
                if (filePathCallback != null) {
                    filePathCallback.onReceiveValue(null);
                }
                filePathCallback = callback;
                try {
                    startActivityForResult(params.createIntent(), FILE_CHOOSER_REQUEST);
                    return true;
                } catch (Exception ex) {
                    filePathCallback = null;
                    return false;
                }
            }
        });
        web.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest req) {
                Uri uri = req.getUrl();
                if (isInternalAppUrl(uri)) return false;
                try {
                    startActivity(new Intent(Intent.ACTION_VIEW, uri));
                } catch (Exception ex) {
                    Toast.makeText(MainActivity.this, "No app available for link", Toast.LENGTH_LONG).show();
                }
                return true;
            }
        });
        web.setDownloadListener((url, userAgent, disposition, mime, length) -> {
            Uri parsed = Uri.parse(url);
            if (isInternalAppUrl(parsed)) {
                shareLocalFile(url, disposition, mime);
            } else {
                Toast.makeText(this, "Only local WALT exports and downloads are supported", Toast.LENGTH_LONG).show();
            }
        });
        try {
            copyOutreachPages();
        } catch (IOException error) {
            new AlertDialog.Builder(this)
                    .setTitle("WALT could not start")
                    .setMessage("The bundled inbox screens could not be opened: " + error.getMessage())
                    .setPositiveButton("Close", (d, w) -> finish()).show();
            return;
        }
        new Thread(() -> {
            try {
                String rawAndroidId = Settings.Secure.getString(
                        getContentResolver(), Settings.Secure.ANDROID_ID);
                String androidId = rawAndroidId != null ? rawAndroidId : "";
                Python.getInstance().getModule("mobile_server")
                        .callAttr("start", getFilesDir().getAbsolutePath(), session, BuildConfig.EL_GRANDE_EDITION, androidId);
                pollReady(0, loading);
            } catch (Exception error) {
                ui.post(() -> new AlertDialog.Builder(this)
                        .setTitle("WALT could not start")
                        .setMessage(error.toString())
                        .setPositiveButton("Close", (d, w) -> finish()).show());
            }
        }, "python-start").start();
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        if (requestCode == FILE_CHOOSER_REQUEST) {
            ValueCallback<Uri[]> cb = filePathCallback;
            filePathCallback = null;
            if (cb == null) return;
            if (resultCode != RESULT_OK || data == null) {
                cb.onReceiveValue(null);
                return;
            }
            List<Uri> uris = new ArrayList<>();
            ClipData clip = data.getClipData();
            if (clip != null) {
                for (int i = 0; i < clip.getItemCount(); i++) {
                    Uri u = clip.getItemAt(i).getUri();
                    if (u != null) uris.add(u);
                }
            } else if (data.getData() != null) {
                uris.add(data.getData());
            }
            cb.onReceiveValue(uris.isEmpty() ? null : uris.toArray(new Uri[0]));
            return;
        }
        super.onActivityResult(requestCode, resultCode, data);
    }

    private void startBundledOllama(boolean announce) {
        try {
            Intent intent = new Intent(this, OllamaRuntimeService.class);
            ContextCompat.startForegroundService(this, intent);
            if (announce) Toast.makeText(this, "Starting Ollama bundled with WALT…", Toast.LENGTH_LONG).show();
        } catch (Exception error) {
            Toast.makeText(this, "Could not start bundled Ollama: " + error.getMessage(), Toast.LENGTH_LONG).show();
        }
    }

    public final class OllamaBridge {
        @JavascriptInterface
        public void startOllama() {
            ui.post(() -> startBundledOllama(true));
        }
    }

    @Override
    protected void onResume() {
        super.onResume();
        if (web != null) {
            web.postDelayed(() -> web.evaluateJavascript(
                    "window.refreshOllamaModels && window.refreshOllamaModels()", null), 400);
        }
    }

    private void pollReady(int tries, ProgressBar loading) {
        if (tries > 120) {
            ui.post(() -> new AlertDialog.Builder(this)
                    .setTitle("WALT could not start")
                    .setMessage("The local WALT services did not respond in time.")
                    .setPositiveButton("Close", (d, w) -> finish()).show());
            return;
        }
        if (localServiceReady(8765, "/health", true) && localServiceReady(5050, "/health", false)) {
            ui.post(() -> {
                loading.setVisibility(View.GONE);
                web.loadUrl(ROOT + "/");
            });
            return;
        }
        try {
            Thread.sleep(250);
        } catch (InterruptedException ignored) {
            return;
        }
        pollReady(tries + 1, loading);
    }

    private boolean localServiceReady(int port, String path, boolean needsSession) {
        HttpURLConnection conn = null;
        try {
            conn = (HttpURLConnection) new URL("http://127.0.0.1:" + port + path).openConnection();
            conn.setConnectTimeout(1000);
            conn.setReadTimeout(1000);
            if (needsSession) conn.setRequestProperty("Cookie", "eg_session=" + session);
            return conn.getResponseCode() == 200;
        } catch (Exception ignored) {
            return false;
        } finally {
            if (conn != null) conn.disconnect();
        }
    }

    private void copyOutreachPages() throws IOException {
        File directory = new File(getFilesDir(), "outreach/webui");
        if (!directory.exists() && !directory.mkdirs()) {
            throw new IOException("Cannot create private app files");
        }
        String[] pages = {"index.html", "outreach.html", "terminal.html"};
        for (String page : pages) {
            File target = new File(directory, page);
            try (InputStream in = getAssets().open(page);
                 FileOutputStream out = new FileOutputStream(target, false)) {
                byte[] buffer = new byte[8192];
                int n;
                while ((n = in.read(buffer)) != -1) out.write(buffer, 0, n);
            }
        }
    }

    private static boolean isInternalAppUrl(Uri uri) {
        if (!"http".equals(uri.getScheme()) || !"127.0.0.1".equals(uri.getHost())) return false;
        int port = uri.getPort();
        return port == 8765 || port == 5050;
    }

    private static String resolveExportMime(String filename, String headerMime) {
        String lower = filename.toLowerCase(java.util.Locale.ROOT);
        if (lower.endsWith(".pdf")) return "application/pdf";
        if (lower.endsWith(".csv")) return "text/csv";
        if (lower.endsWith(".zip")) return "application/zip";
        if (lower.endsWith(".json")) return "application/json";
        if (lower.endsWith(".iif") || lower.endsWith(".txt")) return "text/plain";
        if (lower.endsWith(".sqlite3") || lower.endsWith(".db")) return "application/octet-stream";
        if (headerMime != null && !headerMime.isEmpty()) {
            int semi = headerMime.indexOf(';');
            return (semi > 0 ? headerMime.substring(0, semi) : headerMime).trim();
        }
        return "application/octet-stream";
    }

    private void shareLocalFile(String url, String disposition, String mime) {
        new Thread(() -> {
            try {
                HttpURLConnection conn = (HttpURLConnection) new URL(url).openConnection();
                conn.setConnectTimeout(15000);
                conn.setReadTimeout(30000);
                if (url.startsWith(ROOT + "/")) {
                    conn.setRequestProperty("Cookie", "eg_session=" + session);
                }
                if (conn.getResponseCode() != 200) {
                    throw new IllegalStateException("Export request failed (HTTP " + conn.getResponseCode() + ")");
                }
                String srvDisp = conn.getHeaderField("Content-Disposition");
                String srvMime = conn.getContentType();
                String guessed = URLUtil.guessFileName(
                        url,
                        (srvDisp != null && !srvDisp.isEmpty()) ? srvDisp : disposition,
                        (srvMime != null && !srvMime.isEmpty()) ? srvMime : mime);
                String cleaned = guessed.replaceAll("[^A-Za-z0-9._-]", "_");
                final String finalName = (cleaned.isEmpty() || cleaned.startsWith(".")) ? "walt-export.bin" : cleaned;
                File dir = new File(getCacheDir(), "invoices");
                if (!dir.exists() && !dir.mkdirs()) throw new IllegalStateException("Cannot create export cache");
                File out = new File(dir, finalName);
                try (InputStream in = conn.getInputStream(); FileOutputStream target = new FileOutputStream(out)) {
                    byte[] buffer = new byte[8192];
                    int n;
                    while ((n = in.read(buffer)) != -1) target.write(buffer, 0, n);
                } finally {
                    conn.disconnect();
                }
                String shareMime = resolveExportMime(finalName, srvMime != null ? srvMime : mime);
                Uri shareUri = FileProvider.getUriForFile(this, getPackageName() + ".files", out);
                Intent send = new Intent(Intent.ACTION_SEND);
                send.setType(shareMime);
                send.putExtra(Intent.EXTRA_STREAM, shareUri);
                send.putExtra(Intent.EXTRA_SUBJECT, finalName);
                send.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
                ui.post(() -> startActivity(Intent.createChooser(send, "Share or save " + finalName)));
            } catch (Exception error) {
                ui.post(() -> Toast.makeText(this, "Export failed: " + error.getMessage(),
                        Toast.LENGTH_LONG).show());
            }
        }, "local-export-share").start();
    }

    @Override
    public void onBackPressed() {
        if (web.canGoBack()) web.goBack();
        else super.onBackPressed();
    }

    @Override
    protected void onDestroy() {
        if (web != null) web.destroy();
        super.onDestroy();
    }
}
