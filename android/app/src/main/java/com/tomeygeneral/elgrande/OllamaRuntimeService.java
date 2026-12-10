package com.tomeygeneral.elgrande;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.Service;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.os.Build;
import android.os.IBinder;
import android.os.PowerManager;
import android.util.Base64;
import android.util.Log;

import java.io.BufferedInputStream;
import java.io.BufferedReader;
import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.security.KeyStore;
import java.security.cert.X509Certificate;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Deque;
import java.util.List;
import java.util.Map;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

import javax.net.ssl.TrustManager;
import javax.net.ssl.TrustManagerFactory;
import javax.net.ssl.X509TrustManager;

/** Runs the arm64 Ollama executable packaged in nativeLibraryDir (libollama.so). */
public class OllamaRuntimeService extends Service {
    private static final String TAG = "ElGrandeOllama";
    private static final String CHANNEL_ID = "el_grande_ollama";
    private static final int NOTIFICATION_ID = 8401;
    private static final int MAX_LOG_LINES = 12;

    private final ExecutorService worker = Executors.newSingleThreadExecutor();
    private final Deque<String> recentOutput = new ArrayDeque<>();
    private volatile Process process;
    private volatile Thread outputDrainer;
    private volatile LocalConnectProxy connectProxy;
    private PowerManager.WakeLock wakeLock;

    @Override
    public void onCreate() {
        super.onCreate();
        createNotificationChannel();
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        startForegroundCompat();
        if (!isProcessRunning()) {
            writeRuntimeStatus(
                    new File(getFilesDir(), "ollama/runtime"),
                    "starting",
                    "Starting El Grande's bundled Ollama runtime..."
            );
        }
        worker.execute(() -> startOllama(startId));
        return START_STICKY;
    }

    private void startForegroundCompat() {
        Notification notification = buildNotification();
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            startForeground(NOTIFICATION_ID, notification, ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC);
        } else {
            startForeground(NOTIFICATION_ID, notification);
        }
    }

    private void acquireWakeLock() {
        try {
            if (wakeLock == null) {
                PowerManager pm = (PowerManager) getSystemService(POWER_SERVICE);
                if (pm != null) {
                    wakeLock = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "ElGrande:OllamaRuntime");
                    wakeLock.setReferenceCounted(false);
                }
            }
            if (wakeLock != null && !wakeLock.isHeld()) {
                wakeLock.acquire(60L * 60L * 1000L);
            }
        } catch (Exception ignored) {
        }
    }

    private void releaseWakeLock() {
        try {
            if (wakeLock != null && wakeLock.isHeld()) {
                wakeLock.release();
            }
        } catch (Exception ignored) {
        }
    }

    private void startOllama(int startId) {
        File statusDir = new File(getFilesDir(), "ollama/runtime");
        if (isProcessRunning()) {
            if (isOllamaApiHealthy()) {
                writeRuntimeStatus(statusDir, "ready", "Bundled Ollama is running on 127.0.0.1:11434.");
            }
            return;
        }
        writeRuntimeStatus(statusDir, "starting", "Preparing the bundled Ollama runtime.");
        try {
            acquireWakeLock();
            if (isOllamaApiHealthy()) {
                writeRuntimeStatus(statusDir, "ready", "A local Ollama API is already responding.");
                return;
            }
            if (Build.SUPPORTED_ABIS == null || Build.SUPPORTED_ABIS.length == 0
                    || !hasArm64Support(Build.SUPPORTED_ABIS)) {
                throw new IOException("This bundled Ollama runtime requires a 64-bit ARM phone.");
            }

            File homeDir = getFilesDir();
            migrateLegacyModels();
            cleanupLegacyAssetBinary();

            File modelsDir = new File(homeDir, ".ollama/models");
            File tmpDir = new File(getCacheDir(), "ollama-tmp");
            ensureDirectory(modelsDir);
            ensureDirectory(tmpDir);

            File caBundle = exportAndroidCaBundle(new File(homeDir, "ollama/cacerts.pem"));

            if (connectProxy == null || !connectProxy.isRunning()) {
                connectProxy = new LocalConnectProxy();
                connectProxy.start();
            }
            String proxyUrl = "http://127.0.0.1:" + connectProxy.getPort();

            String nativeLibraries = getApplicationInfo().nativeLibraryDir;
            if (nativeLibraries == null || nativeLibraries.isEmpty()) {
                throw new IOException("Android nativeLibraryDir is unavailable.");
            }
            File executable = new File(nativeLibraries, "libollama.so");
            File cppRuntime = new File(nativeLibraries, "libc++_shared.so");
            if (!executable.isFile()) {
                throw new IOException("Bundled Ollama executable not found at " + executable.getAbsolutePath());
            }
            if (!cppRuntime.isFile()) {
                throw new IOException("Bundled C++ runtime not found at " + cppRuntime.getAbsolutePath());
            }
            if (!executable.canExecute()) {
                executable.setExecutable(true, false);
            }
            if (!executable.canExecute()) {
                throw new IOException("Bundled Ollama executable is not marked executable.");
            }

            ProcessBuilder builder = new ProcessBuilder(executable.getAbsolutePath(), "serve");
            builder.directory(homeDir);
            Map<String, String> env = builder.environment();
            env.put("HOME", homeDir.getAbsolutePath());
            env.put("TMPDIR", tmpDir.getAbsolutePath());
            env.put("OLLAMA_MODELS", modelsDir.getAbsolutePath());
            env.put("OLLAMA_HOST", "127.0.0.1:11434");
            env.put("OLLAMA_MAX_LOADED_MODELS", "1");
            env.put("OLLAMA_NUM_PARALLEL", "1");
            env.put("OLLAMA_CONTEXT_LENGTH", "4096");
            env.put("OLLAMA_KEEP_ALIVE", "3m");
            env.put("OLLAMA_FLASH_ATTENTION", "0");
            env.put("OLLAMA_DEBUG", "0");
            env.put("HTTP_PROXY", proxyUrl);
            env.put("HTTPS_PROXY", proxyUrl);
            env.put("http_proxy", proxyUrl);
            env.put("https_proxy", proxyUrl);
            env.put("NO_PROXY", "127.0.0.1,localhost");
            env.put("no_proxy", "127.0.0.1,localhost");

            String oldLibraryPath = env.get("LD_LIBRARY_PATH");
            env.put("LD_LIBRARY_PATH", nativeLibraries
                    + (oldLibraryPath == null || oldLibraryPath.isEmpty() ? "" : ":" + oldLibraryPath));

            if (caBundle != null && caBundle.isFile() && caBundle.length() > 1000) {
                env.put("SSL_CERT_FILE", caBundle.getAbsolutePath());
            } else {
                String certDirs = resolveCaCertDirs();
                if (!certDirs.isEmpty()) {
                    env.put("SSL_CERT_DIR", certDirs);
                }
            }

            builder.redirectErrorStream(true);

            synchronized (recentOutput) {
                recentOutput.clear();
            }
            Process started = builder.start();
            started.getOutputStream().close();
            process = started;
            writeRuntimeStatus(statusDir, "starting", "Ollama process started; waiting for its local API.");
            drainOutput(started);
            monitorReady(started, statusDir);
            monitorExit(started, startId, statusDir);
        } catch (Exception error) {
            Log.e(TAG, "Bundled Ollama failed to start", error);
            writeRuntimeStatus(statusDir, "failed", error.getClass().getSimpleName() + ": " + error.getMessage());
            stopSelf(startId);
        }
    }

    /** Export Android's system root CAs to a standard PEM bundle readable by Go and Python. */
    private File exportAndroidCaBundle(File target) {
        try {
            File parent = target.getParentFile();
            if (parent != null) ensureDirectory(parent);
            TrustManagerFactory tmf = TrustManagerFactory.getInstance(TrustManagerFactory.getDefaultAlgorithm());
            tmf.init((KeyStore) null);
            StringBuilder pem = new StringBuilder(160_000);
            int count = 0;
            for (TrustManager tm : tmf.getTrustManagers()) {
                if (tm instanceof X509TrustManager) {
                    X509Certificate[] issuers = ((X509TrustManager) tm).getAcceptedIssuers();
                    if (issuers != null) {
                        for (X509Certificate cert : issuers) {
                            pem.append("-----BEGIN CERTIFICATE-----\n");
                            String b64 = Base64.encodeToString(cert.getEncoded(), Base64.NO_WRAP);
                            for (int i = 0; i < b64.length(); i += 64) {
                                pem.append(b64, i, Math.min(i + 64, b64.length())).append('\n');
                            }
                            pem.append("-----END CERTIFICATE-----\n");
                            count++;
                        }
                    }
                }
            }
            if (count == 0) return null;
            File tmp = new File(parent, target.getName() + ".new");
            writeText(tmp, pem.toString());
            if (target.exists()) target.delete();
            if (!tmp.renameTo(target)) return null;
            Log.i(TAG, "Exported " + count + " Android system CA certificates to " + target.getAbsolutePath());
            return target;
        } catch (Exception error) {
            Log.w(TAG, "Could not export Android CA bundle", error);
            return null;
        }
    }

    private static boolean hasArm64Support(String[] abis) {
        for (String abi : abis) {
            if ("arm64-v8a".equals(abi)) return true;
        }
        return false;
    }

    private static String resolveCaCertDirs() {
        List<String> dirs = new ArrayList<>();
        String[] candidates = {
                "/apex/com.android.conscrypt/cacerts",
                "/system/etc/security/cacerts"
        };
        for (String path : candidates) {
            File dir = new File(path);
            String[] files = dir.isDirectory() ? dir.list() : null;
            if (files != null && files.length > 0) {
                dirs.add(path);
            }
        }
        return String.join(":", dirs);
    }

    private void cleanupLegacyAssetBinary() {
        try {
            File legacy = new File(getFilesDir(), "bin/arm64-v8a/ollama");
            if (legacy.isFile()) {
                legacy.delete();
            }
        } catch (Exception ignored) {
        }
    }

    private void drainOutput(Process child) {
        Thread drainer = new Thread(() -> {
            try (BufferedReader reader = new BufferedReader(new InputStreamReader(
                    child.getInputStream(), StandardCharsets.UTF_8))) {
                String line;
                while ((line = reader.readLine()) != null) {
                    String trimmed = line.trim();
                    if (!trimmed.isEmpty()) {
                        String capped = trimmed.length() > 400 ? trimmed.substring(trimmed.length() - 400) : trimmed;
                        synchronized (recentOutput) {
                            while (recentOutput.size() >= MAX_LOG_LINES) {
                                recentOutput.removeFirst();
                            }
                            recentOutput.addLast(capped);
                        }
                        Log.i(TAG, capped);
                    }
                }
            } catch (IOException ignored) {
            }
        }, "ollama-output-drain");
        drainer.setDaemon(true);
        outputDrainer = drainer;
        drainer.start();
    }

    private String recentOutputSummary() {
        synchronized (recentOutput) {
            if (recentOutput.isEmpty()) return "";
            String joined = String.join(" | ", recentOutput);
            return joined.length() > 1000 ? joined.substring(joined.length() - 1000) : joined;
        }
    }

    private void monitorReady(Process child, File statusDir) {
        Thread readiness = new Thread(() -> {
            long deadline = System.currentTimeMillis() + 45_000L;
            while (System.currentTimeMillis() < deadline && process == child && isProcessAlive(child)) {
                if (isOllamaApiHealthy()) {
                    writeRuntimeStatus(statusDir, "ready", "Bundled Ollama is running on 127.0.0.1:11434.");
                    return;
                }
                try {
                    Thread.sleep(400L);
                } catch (InterruptedException interrupted) {
                    Thread.currentThread().interrupt();
                    return;
                }
            }
        }, "ollama-ready-check");
        readiness.setDaemon(true);
        readiness.start();
    }

    private void monitorExit(Process child, int startId, File statusDir) {
        Thread monitor = new Thread(() -> {
            try {
                int code = child.waitFor();
                Thread drainer = outputDrainer;
                if (drainer != null) drainer.join(1500);
                Log.e(TAG, "Bundled Ollama exited with code " + code);
                String tail = recentOutputSummary();
                String detail = tail.isEmpty() ? "No output was produced." : "Last output: " + tail;
                writeRuntimeStatus(statusDir, "failed", "Ollama exited with code " + code + ". " + detail);
            } catch (InterruptedException interrupted) {
                Thread.currentThread().interrupt();
            } finally {
                if (process == child) {
                    process = null;
                    stopSelf(startId);
                }
            }
        }, "ollama-process-monitor");
        monitor.setDaemon(true);
        monitor.start();
    }

    private static boolean isProcessAlive(Process child) {
        if (child == null) return false;
        try {
            child.exitValue();
            return false;
        } catch (IllegalThreadStateException stillRunning) {
            return true;
        }
    }

    private boolean isProcessRunning() {
        Process current = process;
        if (!isProcessAlive(current)) {
            if (current != null) process = null;
            return false;
        }
        return true;
    }

    private boolean isOllamaApiHealthy() {
        HttpURLConnection conn = null;
        try {
            conn = (HttpURLConnection) new URL("http://127.0.0.1:11434/api/tags").openConnection();
            conn.setConnectTimeout(500);
            conn.setReadTimeout(1000);
            return conn.getResponseCode() == 200;
        } catch (IOException unavailable) {
            return false;
        } finally {
            if (conn != null) conn.disconnect();
        }
    }

    private void migrateLegacyModels() {
        File oldModels = new File(getFilesDir(), "ollama/models");
        File newModels = new File(getFilesDir(), ".ollama/models");
        if (!oldModels.isDirectory() || newModels.exists()) return;
        File parent = newModels.getParentFile();
        if (parent != null && !parent.isDirectory()) parent.mkdirs();
        if (!oldModels.renameTo(newModels)) {
            Log.w(TAG, "Could not move the existing Ollama model directory; leaving it intact.");
        }
    }

    private void writeText(File destination, String value) throws IOException {
        try (FileOutputStream output = new FileOutputStream(destination, false)) {
            output.write(value.getBytes(StandardCharsets.UTF_8));
            output.getFD().sync();
        }
    }

    private void writeRuntimeStatus(File directory, String state, String message) {
        try {
            ensureDirectory(directory);
            File temporary = new File(directory, "status.txt.new");
            File target = new File(directory, "status.txt");
            String cleanMessage = message == null ? "" : message.replace('\n', ' ').replace('\r', ' ');
            writeText(temporary, state + "\n" + cleanMessage + "\n");
            if (target.exists() && !target.delete()) throw new IOException("Cannot replace Ollama status file.");
            if (!temporary.renameTo(target)) throw new IOException("Cannot save Ollama status file.");
        } catch (Exception error) {
            Log.w(TAG, "Could not save Ollama runtime status", error);
        }
    }

    private void ensureDirectory(File directory) throws IOException {
        if (!directory.isDirectory() && !directory.mkdirs()) {
            throw new IOException("Could not create app storage for Ollama: " + directory.getAbsolutePath());
        }
    }

    private void createNotificationChannel() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            NotificationChannel channel = new NotificationChannel(
                    CHANNEL_ID, "El Grande local AI", NotificationManager.IMPORTANCE_LOW);
            channel.setDescription("Shows when El Grande's local Ollama service is running.");
            NotificationManager manager = getSystemService(NotificationManager.class);
            if (manager != null) manager.createNotificationChannel(channel);
        }
    }

    private Notification buildNotification() {
        Notification.Builder builder = Build.VERSION.SDK_INT >= Build.VERSION_CODES.O
                ? new Notification.Builder(this, CHANNEL_ID)
                : new Notification.Builder(this);
        return builder.setSmallIcon(android.R.drawable.stat_notify_sync)
                .setContentTitle("El Grande local AI")
                .setContentText("Bundled Ollama service is running on this phone")
                .setOngoing(true)
                .build();
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }

    @Override
    public void onDestroy() {
        worker.shutdownNow();
        Process current = process;
        process = null;
        if (current != null) {
            current.destroy();
            writeRuntimeStatus(new File(getFilesDir(), "ollama/runtime"), "stopped",
                    "The bundled Ollama service stopped.");
        }
        LocalConnectProxy proxy = connectProxy;
        connectProxy = null;
        if (proxy != null) {
            proxy.stop();
        }
        releaseWakeLock();
        super.onDestroy();
    }

    /** Loopback HTTP CONNECT tunnel so Go uses Android's native DNS/netd stack. */
    private static final class LocalConnectProxy {
        private ServerSocket serverSocket;
        private volatile boolean running;

        void start() throws IOException {
            serverSocket = new ServerSocket(0, 64, InetAddress.getByName("127.0.0.1"));
            running = true;
            Thread acceptThread = new Thread(this::acceptLoop, "ollama-connect-proxy");
            acceptThread.setDaemon(true);
            acceptThread.start();
        }

        boolean isRunning() {
            return running && serverSocket != null && !serverSocket.isClosed();
        }

        int getPort() {
            return serverSocket != null ? serverSocket.getLocalPort() : 0;
        }

        void stop() {
            running = false;
            try {
                if (serverSocket != null) serverSocket.close();
            } catch (IOException ignored) {
            }
        }

        private void acceptLoop() {
            while (running) {
                try {
                    Socket client = serverSocket.accept();
                    Thread handler = new Thread(() -> handleClient(client), "ollama-proxy-conn");
                    handler.setDaemon(true);
                    handler.start();
                } catch (IOException e) {
                    if (!running) break;
                }
            }
        }

        private void handleClient(Socket client) {
            try {
                client.setTcpNoDelay(true);
                client.setSoTimeout(30_000);
                BufferedInputStream in = new BufferedInputStream(client.getInputStream());
                OutputStream out = client.getOutputStream();

                String requestLine = readAsciiLine(in);
                if (requestLine == null || requestLine.isEmpty()) {
                    client.close();
                    return;
                }
                String line;
                while ((line = readAsciiLine(in)) != null && !line.isEmpty()) {
                    // consume headers
                }
                String[] parts = requestLine.split(" ");
                if (parts.length < 2 || !"CONNECT".equalsIgnoreCase(parts[0])) {
                    out.write("HTTP/1.1 405 Method Not Allowed\r\nConnection: close\r\n\r\n"
                            .getBytes(StandardCharsets.US_ASCII));
                    out.flush();
                    client.close();
                    return;
                }
                String authority = parts[1];
                int colon = authority.lastIndexOf(':');
                String host = colon > 0 ? authority.substring(0, colon) : authority;
                int port = colon > 0 ? Integer.parseInt(authority.substring(colon + 1)) : 443;
                if (host.startsWith("[") && host.endsWith("]")) {
                    host = host.substring(1, host.length() - 1);
                }

                Socket upstream = new Socket();
                upstream.setTcpNoDelay(true);
                upstream.connect(new InetSocketAddress(host, port), 25_000);
                client.setSoTimeout(0);

                out.write("HTTP/1.1 200 Connection Established\r\n\r\n"
                        .getBytes(StandardCharsets.US_ASCII));
                out.flush();

                Thread upToClient = new Thread(() -> relay(upstream, client), "ollama-proxy-down");
                upToClient.setDaemon(true);
                upToClient.start();
                relay(in, upstream.getOutputStream(), upstream, client);
                upToClient.join(2000);
            } catch (Exception error) {
                try {
                    client.getOutputStream().write(
                            "HTTP/1.1 502 Bad Gateway\r\nConnection: close\r\n\r\n"
                                    .getBytes(StandardCharsets.US_ASCII));
                } catch (Exception ignored) {
                }
                closeQuietly(client);
            }
        }

        private static String readAsciiLine(InputStream in) throws IOException {
            StringBuilder sb = new StringBuilder();
            int prev = -1;
            int b;
            while ((b = in.read()) != -1) {
                if (b == '\n') {
                    if (prev == '\r' && sb.length() > 0) sb.setLength(sb.length() - 1);
                    return sb.toString();
                }
                sb.append((char) b);
                prev = b;
                if (sb.length() > 8192) throw new IOException("Header line too long");
            }
            return sb.length() == 0 ? null : sb.toString();
        }

        private static void relay(Socket src, Socket dst) {
            try {
                relay(src.getInputStream(), dst.getOutputStream(), src, dst);
            } catch (IOException ignored) {
                closeQuietly(src);
                closeQuietly(dst);
            }
        }

        private static void relay(InputStream in, OutputStream out, Socket s1, Socket s2) {
            byte[] buf = new byte[65536];
            try {
                int n;
                while ((n = in.read(buf)) != -1) {
                    out.write(buf, 0, n);
                    out.flush();
                }
            } catch (IOException ignored) {
            } finally {
                closeQuietly(s1);
                closeQuietly(s2);
            }
        }

        private static void closeQuietly(Socket s) {
            try {
                if (s != null) s.close();
            } catch (IOException ignored) {
            }
        }
    }
}
