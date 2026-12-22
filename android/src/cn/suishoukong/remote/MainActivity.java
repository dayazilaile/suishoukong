package cn.suishoukong.remote;

import android.app.Activity;
import android.app.AlertDialog;
import android.graphics.Color;
import android.net.ConnectivityManager;
import android.net.LinkAddress;
import android.net.LinkProperties;
import android.net.Network;
import android.net.NetworkCapabilities;
import android.net.nsd.NsdManager;
import android.net.nsd.NsdServiceInfo;
import android.net.wifi.WifiManager;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.webkit.CookieManager;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.net.DatagramPacket;
import java.net.HttpURLConnection;
import java.net.Inet4Address;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.MulticastSocket;
import java.net.NetworkInterface;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.atomic.AtomicInteger;

public class MainActivity extends Activity {
    private static final String SERVICE = "_suishoukong._tcp.";
    private final ExecutorService workers = new java.util.concurrent.ThreadPoolExecutor(8, 8, 30,
        java.util.concurrent.TimeUnit.SECONDS, new java.util.concurrent.ArrayBlockingQueue<>(128),
        new java.util.concurrent.ThreadPoolExecutor.AbortPolicy());
    private final Handler ui = new Handler(Looper.getMainLooper());
    private final Map<String, Device> devices = new LinkedHashMap<>();
    private ConnectivityManager connectivity;
    private NsdManager nsd;
    private NsdManager.DiscoveryListener discovery;
    private WifiManager.MulticastLock multicastLock;
    private LinearLayout deviceList;
    private TextView status;
    private WebView web;
    private String autoId;
    private boolean connecting;
    private volatile boolean destroyed;
    private volatile int generation;
    private String selectedId;
    private String manualTarget;
    private boolean manualSucceeded;
    private String manualError;
    private java.util.Set<String> tlsDevices = new java.util.HashSet<>();
    private final java.util.Set<String> attempted = java.util.Collections.synchronizedSet(new java.util.HashSet<>());
    private String manualExpectedId;
    private boolean foreground;
    private ConnectivityManager.NetworkCallback networkCallback;
    private Endpoint activeEndpoint;
    private final Map<String, Long> failedRoutes = new java.util.concurrent.ConcurrentHashMap<>();
    private final Runnable networkRefresh = () -> {
        if (destroyed || !foreground) return;
        if (web == null && !connecting) showDiscovery();
        else if (web != null) web.evaluateJavascript("window.dispatchEvent(new Event('online'))", null);
    };

    private static class Endpoint {
        String url;
        Network network;
        long verifiedAt, latency;
        Endpoint(String url, Network network, long latency) {
            this.url = url; this.network = network; this.latency = latency;
            this.verifiedAt = android.os.SystemClock.elapsedRealtime();
        }
    }

    private static class Device {
        String id, name;
        List<Endpoint> endpoints = new ArrayList<>();
    }

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        connectivity = (ConnectivityManager) getSystemService(CONNECTIVITY_SERVICE);
        nsd = (NsdManager) getSystemService(NSD_SERVICE);
        WifiManager wifi = (WifiManager) getApplicationContext().getSystemService(WIFI_SERVICE);
        if (wifi != null) {
            multicastLock = wifi.createMulticastLock("suishoukong-discovery");
            multicastLock.setReferenceCounted(false);
            multicastLock.acquire();
        }
        autoId = getPreferences(MODE_PRIVATE).getString("lastDevice", null);
        tlsDevices = new java.util.HashSet<>(getPreferences(MODE_PRIVATE).getStringSet("httpsDevices", java.util.Collections.emptySet()));
        String previousTls = getPreferences(MODE_PRIVATE).getString("httpsDevice", null);
        if (previousTls != null) tlsDevices.add(previousTls);
        observeNetworks();
        if (getIntent().getDataString() != null) acceptConnection(getIntent().getDataString());
        else showDiscovery();
    }

    private TextView text(String value, int size, int color) {
        TextView view = new TextView(this);
        view.setText(value);
        view.setTextSize(size);
        view.setTextColor(color);
        view.setPadding(0, 16, 0, 16);
        return view;
    }

    private void showDiscovery() {
        if (multicastLock != null && !multicastLock.isHeld()) multicastLock.acquire();
        generation++;
        attempted.clear();
        ((java.util.concurrent.ThreadPoolExecutor) workers).getQueue().clear();
        connecting = false;
        connectivity.bindProcessToNetwork(null);
        if (web != null) { web.destroy(); web = null; }
        ScrollView scroll = new ScrollView(this);
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setPadding(dp(22), dp(28), dp(22), dp(26));
        root.setBackgroundColor(Color.rgb(16, 19, 21));
        String appTitle;
        try {
            appTitle = "随手控 v" + getPackageManager().getPackageInfo(getPackageName(), 0).versionName;
        } catch (android.content.pm.PackageManager.NameNotFoundException error) {
            appTitle = "随手控";
        }
        root.addView(text(appTitle + " · DIRECT REMOTE", 14, Color.rgb(153, 172, 151)));
        TextView heading = text("连接你的电脑", 29, Color.WHITE);
        heading.setTypeface(android.graphics.Typeface.DEFAULT_BOLD); root.addView(heading);
        root.addView(text("自动寻找可达路径，选择电脑后安全配对。", 14, Color.LTGRAY));
        LinearLayout actions = new LinearLayout(this); actions.setOrientation(LinearLayout.HORIZONTAL);
        Button scan = makeButton("▣ 扫码连接", true);
        scan.setOnClickListener(v -> startActivityForResult(new android.content.Intent(this, ScanActivity.class), 41));
        Button manual = makeButton("⌁ 地址 / 连接码", false); manual.setOnClickListener(v -> manualAddress());
        actions.addView(scan, new LinearLayout.LayoutParams(0, -2, 1));
        LinearLayout.LayoutParams actionParams = new LinearLayout.LayoutParams(0, -2, 1); actionParams.leftMargin = dp(8);
        actions.addView(manual, actionParams); root.addView(actions);
        status = text("正在自动查找可连接的电脑…", 14, Color.rgb(192, 241, 125));
        status.setPadding(dp(14), dp(15), dp(14), dp(15));
        status.setBackground(card(Color.rgb(30, 43, 33))); root.addView(status);
        renderHistory(root);
        root.addView(text("附近的电脑", 19, Color.WHITE));
        deviceList = new LinearLayout(this); deviceList.setOrientation(LinearLayout.VERTICAL); root.addView(deviceList);
        Button refresh = makeButton("重新查找 ↻", false);
        refresh.setOnClickListener(v -> { autoId = null; manualTarget = null; manualExpectedId = null; failedRoutes.clear(); showDiscovery(); }); root.addView(refresh);
        Button bluetooth = makeButton("蓝牙直连 · 已配对设备", false);
        bluetooth.setOnClickListener(v -> startActivity(new android.content.Intent(this, BluetoothActivity.class))); root.addView(bluetooth);
        Button help = makeButton("连接诊断与帮助 ↗", false); help.setOnClickListener(v -> connectionHelp()); root.addView(help);
        root.addView(text("网线、Wi-Fi、热点和已有网络均会尝试。网络需要允许互访，蓝牙直连需要双方硬件。", 12, Color.rgb(137, 153, 143)));
        scroll.addView(root);
        setContentView(scroll);
        devices.clear();
        startScan(generation);
    }

    private List<Network> networks() {
        List<Network> result = new ArrayList<>();
        for (Network network : connectivity.getAllNetworks()) {
            NetworkCapabilities capabilities = connectivity.getNetworkCapabilities(network);
            if (capabilities != null) result.add(network);
        }
        // The default route also exposes hotspot and USB-tether downstream interfaces.
        result.add(null);
        return result;
    }

    private void startScan(int scanGeneration) {
        stopNsd();
        discovery = new NsdManager.DiscoveryListener() {
            public void onDiscoveryStarted(String type) { }
            public void onDiscoveryStopped(String type) { }
            public void onStartDiscoveryFailed(String type, int code) { }
            public void onStopDiscoveryFailed(String type, int code) { }
            public void onServiceLost(NsdServiceInfo info) { }
            public void onServiceFound(NsdServiceInfo info) {
                // Serialize resolves because Android rejects simultaneous legacy NSD resolves.
                resolve(info, scanGeneration);
            }
        };
        try { nsd.discoverServices(SERVICE, NsdManager.PROTOCOL_DNS_SD, discovery); }
        catch (RuntimeException ignored) { }
        for (Network network : networks()) {
            NetworkCapabilities caps = network == null ? null : connectivity.getNetworkCapabilities(network);
            if (caps == null || !caps.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR)) {
                submit(() -> scanUdp(network, scanGeneration));
            }
        }
        // Previously verified addresses can still work when multicast/broadcast is filtered.
        String saved = getPreferences(MODE_PRIVATE).getString("lastUrl", "");
        if (manualTarget != null) {
            final String target = manualTarget;
            manualSucceeded = false; manualError = null;
            probeAllNetworks(target, manualExpectedId, scanGeneration);
            ui.postDelayed(() -> {
                if (generation == scanGeneration && web == null && target.equals(manualTarget)) {
                    status.setText(manualSucceeded ? "地址已验证，请选择电脑。" : manualError == null ? "暂时无法连接此地址。请查看连接诊断，或切换网络后重试。" : manualError);
                }
            }, 6500);
        } else if (autoId != null) {
            boolean restored = false;
            JSONArray history = history();
            for (int i = 0; i < history.length(); i++) {
                JSONObject entry = history.optJSONObject(i);
                if (entry != null && autoId.equals(entry.optString("id"))) {
                    JSONArray urls = entry.optJSONArray("urls");
                    if (urls != null) for (int j = 0; j < Math.min(4, urls.length()); j++) probeAllNetworks(urls.optString(j), autoId, scanGeneration);
                    restored = true; break;
                }
            }
            if (!restored && !saved.isEmpty()) probeAllNetworks(saved, autoId, scanGeneration);
        }
        ui.postDelayed(() -> {
            if (generation == scanGeneration && web == null && !connecting && manualTarget == null) {
                status.setText(devices.isEmpty() ? "暂未发现电脑。请检查电脑服务、防火墙及网络互访权限，也可补充电脑地址。" : "已找到 " + devices.size() + " 台电脑。选择电脑后输入配对码。");
            }
        }, 5000);
    }

    private final List<NsdServiceInfo> resolveQueue = new ArrayList<>();
    private boolean resolving;
    private int resolvingGeneration;
    private void resolve(NsdServiceInfo info, int scanGeneration) {
        ui.post(() -> {
            if (generation != scanGeneration) return;
            resolveQueue.add(info);
            resolveNext(scanGeneration);
        });
    }

    private void resolveNext(int scanGeneration) {
        if (resolving || resolveQueue.isEmpty() || generation != scanGeneration) return;
        resolving = true;
        resolvingGeneration = scanGeneration;
        NsdServiceInfo next = resolveQueue.remove(0);
        try {
            nsd.resolveService(next, new NsdManager.ResolveListener() {
                public void onResolveFailed(NsdServiceInfo service, int code) { finished(); }
                public void onServiceResolved(NsdServiceInfo service) {
                    if (generation == scanGeneration && service.getHost() != null) {
                        byte[] protocol = service.getAttributes().get("scheme");
                        String scheme = protocol != null && "https".equals(new String(protocol, StandardCharsets.UTF_8)) ? "https" : "http";
                        probeAllNetworks(urlFor(service.getHost(), service.getPort()).replaceFirst("^http:", scheme + ":"), null, scanGeneration);
                    }
                    finished();
                }
                private void finished() {
                    ui.post(() -> { if (resolvingGeneration == scanGeneration) { resolving = false; resolveNext(scanGeneration); } });
                }
            });
        } catch (RuntimeException error) {
            resolving = false;
            resolveNext(scanGeneration);
        }
    }

    private String urlFor(InetAddress address, int port) {
        String host = address.getHostAddress();
        if (host.indexOf(':') >= 0) host = "[" + host.replace("%", "%25") + "]";
        return "http://" + host + ":" + port;
    }

    private void scanUdp(Network network, int scanGeneration) {
        String nonce = UUID.randomUUID().toString().replace("-", "");
        try (MulticastSocket socket = new MulticastSocket(null)) {
            if (network != null) network.bindSocket(socket);
            socket.setBroadcast(true);
            socket.setTimeToLive(1);
            socket.setSoTimeout(250);
            socket.bind(new InetSocketAddress(0));
            List<InetAddress> targets = new ArrayList<>();
            targets.add(InetAddress.getByName("239.255.77.77"));
            LinkProperties properties = network == null ? null : connectivity.getLinkProperties(network);
            if (properties != null) {
                NetworkInterface nic = NetworkInterface.getByName(properties.getInterfaceName());
                if (nic != null) {
                    socket.setNetworkInterface(nic);
                    byte[] group = new byte[16]; group[0] = (byte)0xff; group[1] = 2; group[14] = 1; group[15] = 0x14;
                    targets.add(java.net.Inet6Address.getByAddress(null, group, nic.getIndex()));
                }
                for (LinkAddress link : properties.getLinkAddresses()) {
                    if (link.getAddress() instanceof Inet4Address && link.getPrefixLength() < 31) {
                        byte[] bytes = link.getAddress().getAddress();
                        int ip = ((bytes[0] & 255) << 24) | ((bytes[1] & 255) << 16) | ((bytes[2] & 255) << 8) | (bytes[3] & 255);
                        int broadcast = ip | (int)(0xffffffffL >>> link.getPrefixLength());
                        targets.add(InetAddress.getByAddress(new byte[]{(byte)(broadcast >>> 24), (byte)(broadcast >>> 16), (byte)(broadcast >>> 8), (byte)broadcast}));
                    }
                }
            }
            if (network == null) {
                java.util.Enumeration<NetworkInterface> adapters = NetworkInterface.getNetworkInterfaces();
                while (adapters.hasMoreElements()) {
                    NetworkInterface adapter = adapters.nextElement();
                    if (!adapter.isUp() || adapter.isLoopback()) continue;
                    for (java.net.InterfaceAddress address : adapter.getInterfaceAddresses()) {
                        if (address.getBroadcast() != null) targets.add(address.getBroadcast());
                    }
                    if (adapter.supportsMulticast()) {
                        try {
                            socket.setNetworkInterface(adapter);
                            byte[] request = new JSONObject().put("service", "suishoukong").put("version", 1).put("nonce", nonce).toString().getBytes(StandardCharsets.UTF_8);
                            socket.send(new DatagramPacket(request, request.length, InetAddress.getByName("239.255.77.77"), 48765));
                            byte[] group = new byte[16]; group[0] = (byte)0xff; group[1] = 2; group[14] = 1; group[15] = 0x14;
                            InetAddress address6 = java.net.Inet6Address.getByAddress(null, group, adapter.getIndex());
                            socket.send(new DatagramPacket(request, request.length, address6, 48765));
                        } catch (Exception ignored) { }
                    }
                }
            }
            targets.add(InetAddress.getByName("255.255.255.255"));
            byte[] request = new JSONObject().put("service", "suishoukong").put("version", 1).put("nonce", nonce).toString().getBytes(StandardCharsets.UTF_8);
            for (InetAddress target : targets) {
                try { socket.send(new DatagramPacket(request, request.length, target, 48765)); }
                catch (Exception ignored) { }
            }
            long deadline = android.os.SystemClock.elapsedRealtime() + 3000;
            while (!destroyed && generation == scanGeneration && android.os.SystemClock.elapsedRealtime() < deadline) {
                DatagramPacket packet = new DatagramPacket(new byte[8192], 8192);
                try {
                    socket.receive(packet);
                    JSONObject response = new JSONObject(new String(packet.getData(), 0, packet.getLength(), StandardCharsets.UTF_8));
                    if (!nonce.equals(response.optString("nonce")) || !"suishoukong".equals(response.optString("service"))) continue;
                    String id = response.getString("id");
                    UUID.fromString(id);
                    int port = response.getInt("port");
                    if (port < 1 || port > 65535) continue;
                    String url = urlFor(packet.getAddress(), port);
                    if ("https".equals(response.optString("scheme"))) url = url.replaceFirst("^http:", "https:");
                    final String candidateUrl = url;
                    queueProbe(candidateUrl, id, network, scanGeneration);
                } catch (java.net.SocketTimeoutException ignored) { }
                catch (Exception ignored) { }
            }
        } catch (Exception ignored) { }
    }

    private void probeAllNetworks(String url, String expectedId, int scanGeneration) {
        for (Network network : networks()) queueProbe(url, expectedId, network, scanGeneration);
    }

    private boolean validUrl(String value) {
        try { return value.startsWith("http") && EndpointAddress.parse(value).deviceId == null; }
        catch (Exception error) { return false; }
    }

    private boolean submit(Runnable task) {
        if (destroyed) return false;
        try { workers.execute(task); return true; }
        catch (java.util.concurrent.RejectedExecutionException error) { return false; }
    }

    private void queueProbe(String supplied, String id, Network network, int scanGeneration) {
        if (destroyed || generation != scanGeneration) return;
        try {
            EndpointAddress address = EndpointAddress.parse(supplied);
            if (address.deviceId != null) return;
            final String target = address.url;
            Long blocked = failedRoutes.get(target + "|" + network);
            if (blocked != null && blocked > android.os.SystemClock.elapsedRealtime()) return;
            String key = scanGeneration + ":" + network + ":" + target;
            synchronized (attempted) {
                if (attempted.size() >= 256 || !attempted.add(key)) return;
            }
            submit(() -> probe(target, id, network, scanGeneration));
        } catch (Exception ignored) { }
    }

    private void probe(String url, String expectedId, Network network, int scanGeneration) {
        if (destroyed || generation != scanGeneration || !validUrl(url)) return;
        HttpURLConnection connection = null;
        final long started = android.os.SystemClock.elapsedRealtime();
        try {
            URL target = new URL(url + "/.well-known/suishoukong");
            connection = (HttpURLConnection) (network == null ? target.openConnection() : network.openConnection(target));
            connection.setConnectTimeout(2500);
            connection.setReadTimeout(2000);
            connection.setInstanceFollowRedirects(false);
            if (connection.getResponseCode() != 200) throw new java.io.IOException("HTTP " + connection.getResponseCode());
            ByteArrayOutputStream bytes = new ByteArrayOutputStream();
            try (InputStream input = connection.getInputStream()) {
                byte[] block = new byte[1024];
                int count;
                while ((count = input.read(block)) != -1) {
                    bytes.write(block, 0, count);
                    if (bytes.size() > 8192) return;
                }
            }
            JSONObject identity = new JSONObject(bytes.toString("UTF-8"));
            if (!"suishoukong".equals(identity.optString("service")) || !identity.optBoolean("controllable")) return;
            String id = identity.getString("id");
            UUID.fromString(id);
            if (expectedId != null && !expectedId.equals(id)) return;
            String name = identity.optString("name", "电脑");
            ui.post(() -> {
                if (generation == scanGeneration && url.equals(manualTarget)) { manualSucceeded = true; autoId = id; }
                record(id, name, new Endpoint(url, network, android.os.SystemClock.elapsedRealtime() - started), scanGeneration);
            });
            // Verify other addresses on the same advertised computer automatically.
            JSONArray urls = identity.optJSONArray("urls");
            if (urls != null && expectedId == null) {
                for (int i = 0; i < Math.min(urls.length(), 16); i++) {
                    String candidate = urls.optString(i);
                    if (!candidate.equals(url) && validUrl(candidate)
                            && (!url.startsWith("https://") || candidate.startsWith("https://"))) {
                        queueProbe(candidate, id, network, scanGeneration);
                    }
                }
            }
        } catch (Exception error) {
            final String message = error instanceof javax.net.ssl.SSLException ? "HTTPS 证书或 TLS 验证失败。请确认域名与受信任证书。" :
                error instanceof java.net.UnknownHostException ? "域名无法解析。请检查 DNS 或改用电脑 IP。" :
                error instanceof java.net.ConnectException ? "连接被拒绝或不可达。请检查电脑服务、端口和路由。" :
                error instanceof java.net.SocketTimeoutException ? "连接超时。请检查网络隔离、防火墙和电脑服务。" :
                "没有返回有效的随手控设备信息，请核对地址、协议与端口。";
            ui.post(() -> { if (generation == scanGeneration && url.equals(manualTarget)) manualError = message; });
        }
        finally { if (connection != null) connection.disconnect(); }
    }

    private void record(String id, String name, Endpoint endpoint, int scanGeneration) {
        if (destroyed || generation != scanGeneration) return;
        if ((tlsDevices.contains(id) || (id.equals(manualExpectedId) && manualTarget != null && manualTarget.startsWith("https://")))
                && !endpoint.url.startsWith("https://")) return;
        Device device = devices.get(id);
        if (device == null) {
            if (devices.size() >= 64) return;
            device = new Device();
            device.id = id; device.name = name;
            devices.put(id, device);
            Device selected = device;
            Button button = makeButton(name + "  ↗\n已验证可达 · " + (endpoint.url.startsWith("https") ? "HTTPS" : "HTTP") + " · " + endpoint.latency + " ms", false);
            button.setOnClickListener(v -> connectDevice(selected));
            deviceList.addView(button);
        }
        for (Endpoint old : device.endpoints) if (old.url.equals(endpoint.url) && java.util.Objects.equals(old.network, endpoint.network)) return;
        if (device.endpoints.size() >= 24) return;
        device.endpoints.add(endpoint);
        if (web == null && !connecting) status.setText("已找到 " + devices.size() + " 台电脑，点击即可连接。");
        if (id.equals(autoId) && web == null && !connecting) connectDevice(device);
    }

    private void connectDevice(Device device) {
        if (connecting || destroyed) return;
        if (device.endpoints.isEmpty()) return;
        java.util.Collections.sort(device.endpoints, (a, b) -> Long.compare(a.latency, b.latency));
        Endpoint fastest = device.endpoints.get(0);
        if (android.os.SystemClock.elapsedRealtime() - fastest.verifiedAt < 5000) { open(device, fastest); return; }
        connecting = true;
        status.setText("正在自动选择可用连接…");
        List<Endpoint> candidates = new ArrayList<>(device.endpoints);
        int connectionGeneration = generation;
        ui.postDelayed(() -> {
            if (generation == connectionGeneration && connecting && web == null) {
                connecting = false; status.setText("没有可达路径。可重新查找，或打开连接诊断检查网络。");
            }
        }, 6500);
        AtomicInteger pending = new AtomicInteger(candidates.size());
        java.util.concurrent.atomic.AtomicBoolean selected = new java.util.concurrent.atomic.AtomicBoolean();
        for (Endpoint candidate : candidates) {
            submit(() -> {
                boolean reachable = reachable(candidate, device.id);
                if (reachable && selected.compareAndSet(false, true)) ui.post(() -> { if (generation == connectionGeneration && connecting) open(device, candidate); });
                if (pending.decrementAndGet() == 0 && !selected.get()) ui.post(() -> {
                    if (generation != connectionGeneration || destroyed) return;
                    connecting = false;
                    status.setText("连接暂不可达。请重新查找或检查网络互访权限。");
                });
            });
        }
    }

    private boolean reachable(Endpoint endpoint, String id) {
        HttpURLConnection connection = null;
        try {
            URL url = new URL(endpoint.url + "/.well-known/suishoukong");
            connection = (HttpURLConnection)(endpoint.network == null ? url.openConnection() : endpoint.network.openConnection(url));
            connection.setConnectTimeout(1200);
            connection.setReadTimeout(1200);
            connection.setInstanceFollowRedirects(false);
            if (connection.getResponseCode() != 200) return false;
            byte[] bytes = new byte[8192];
            int count;
            int total = 0;
            try (InputStream input = connection.getInputStream()) {
                while (total < bytes.length && (count = input.read(bytes, total, bytes.length - total)) > 0) total += count;
            }
            JSONObject data = new JSONObject(new String(bytes, 0, total, StandardCharsets.UTF_8));
            return "suishoukong".equals(data.optString("service")) && id.equals(data.optString("id"));
        } catch (Exception error) { return false; }
        finally { if (connection != null) connection.disconnect(); }
    }

    private void open(Device device, Endpoint endpoint) {
        if (destroyed) return;
        generation++;
        stopNsd();
        if (multicastLock != null && multicastLock.isHeld()) multicastLock.release();
        connecting = false;
        autoId = null;
        selectedId = device.id;
        if (endpoint.url.startsWith("https://")) {
            tlsDevices.add(device.id);
            getPreferences(MODE_PRIVATE).edit().putStringSet("httpsDevices", new java.util.HashSet<>(tlsDevices)).apply();
        }
        manualTarget = null; manualExpectedId = null;
        activeEndpoint = endpoint;
        saveHistory(device, endpoint);
        if (!connectivity.bindProcessToNetwork(endpoint.network)) {
            connecting = false; status.setText("网络已变化，请重新查找。"); return;
        }
        getPreferences(MODE_PRIVATE).edit().putString("lastDevice", device.id).putString("lastUrl", endpoint.url).apply();
        web = new WebView(this);
        web.setBackgroundColor(Color.rgb(16, 19, 21));
        web.getSettings().setUserAgentString(web.getSettings().getUserAgentString() + " Suishoukong/2");
        web.getSettings().setJavaScriptEnabled(true);
        web.getSettings().setDomStorageEnabled(true);
        web.getSettings().setAllowFileAccess(false);
        web.getSettings().setAllowContentAccess(false);
        CookieManager.getInstance().setAcceptCookie(true);
        web.setWebViewClient(new WebViewClient() {
            @Override public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                if ("suishoukong".equals(request.getUrl().getScheme())) { acceptConnection(request.getUrl().toString()); return true; }
                try {
                    URL allowed = new URL(endpoint.url);
                    String host = request.getUrl().getHost();
                    int port = request.getUrl().getPort();
                    if (port == -1) port = "https".equals(request.getUrl().getScheme()) ? 443 : 80;
                    if (!allowed.getProtocol().equals(request.getUrl().getScheme()) || host == null
                            || !allowed.getHost().replace("[", "").replace("]", "").equalsIgnoreCase(host.replace("[", "").replace("]", ""))
                            || allowed.getPort() != port) return true;
                } catch (Exception error) { return true; }
                if ("/devices".equals(request.getUrl().getPath())) {
                    autoId = "1".equals(request.getUrl().getQueryParameter("reconnect")) ? selectedId : null;
                    showDiscovery();
                    return true;
                }
                return false;
            }
            @Override public void onPageFinished(WebView view, String url) { CookieManager.getInstance().flush(); }
            @Override public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
                if (request.isForMainFrame()) {
                    recoverWebEndpoint(view, endpoint, "当前路径暂时无法打开，正在尝试其他地址。可重新查找或查看连接诊断。");
                }
            }
            @Override public void onReceivedSslError(WebView view, android.webkit.SslErrorHandler handler, android.net.http.SslError error) {
                handler.cancel();
                recoverWebEndpoint(view, endpoint, "HTTPS 证书验证失败，已拒绝连接且不会降级。请检查证书与访问域名。");
            }
        });
        setContentView(web);
        web.loadUrl(endpoint.url + "/");
    }

    private void manualAddress() {
        EditText input = new EditText(this);
        input.setHint("IP、域名或随手控连接码"); input.setSingleLine(false); input.setMinLines(2);
        input.setInputType(android.text.InputType.TYPE_CLASS_TEXT | android.text.InputType.TYPE_TEXT_FLAG_MULTI_LINE);
        input.setTextColor(Color.WHITE);
        new AlertDialog.Builder(this).setTitle("地址 / 连接码").setMessage("可以直接粘贴电脑提供的连接码，也支持 IPv4、IPv6 和 HTTPS 域名。")
            .setView(input).setPositiveButton("检测并连接", (dialog, which) -> acceptConnection(input.getText().toString()))
            .setNegativeButton("取消", null).show();
    }

    private void acceptConnection(String supplied) {
        try {
            EndpointAddress address = EndpointAddress.parse(supplied);
            failedRoutes.clear();
            manualTarget = address.url; manualExpectedId = address.deviceId; autoId = address.deviceId;
            showDiscovery();
            status.setText("正在验证电脑地址与身份…");
        } catch (Exception error) {
            if (status == null) showDiscovery();
            new AlertDialog.Builder(this).setTitle("连接地址无效").setMessage("请输入电脑 IP、域名或有效的随手控连接码。不要填写账号、配对码或文件路径。")
                .setPositiveButton("知道了", null).show();
        }
    }

    @Override protected void onActivityResult(int request, int result, android.content.Intent data) {
        super.onActivityResult(request, result, data);
        if (request == 41 && result == RESULT_OK && data != null && data.getStringExtra("connection") != null) acceptConnection(data.getStringExtra("connection"));
    }

    @Override protected void onNewIntent(android.content.Intent intent) {
        super.onNewIntent(intent); setIntent(intent);
        if (intent.getDataString() != null) acceptConnection(intent.getDataString());
    }

    private int dp(int value) { return (int)(value * getResources().getDisplayMetrics().density + 0.5f); }
    private android.graphics.drawable.GradientDrawable card(int color) {
        android.graphics.drawable.GradientDrawable background = new android.graphics.drawable.GradientDrawable();
        background.setColor(color); background.setCornerRadius(dp(12)); background.setStroke(dp(1), Color.rgb(49, 65, 53)); return background;
    }
    private Button makeButton(String label, boolean primary) {
        Button button = new Button(this); button.setText(label); button.setAllCaps(false); button.setTextSize(14);
        button.setTextColor(primary ? Color.rgb(28, 45, 22) : Color.rgb(227, 237, 224));
        button.setBackground(card(primary ? Color.rgb(192, 241, 125) : Color.rgb(29, 39, 32)));
        button.setPadding(dp(13), dp(11), dp(13), dp(11)); button.setMinHeight(dp(50));
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(-1, -2); params.topMargin = dp(9); button.setLayoutParams(params);
        return button;
    }

    private JSONArray history() {
        try {
            JSONArray saved = new JSONArray(getPreferences(MODE_PRIVATE).getString("recentDevices", "[]"));
            if (saved.length() == 0) {
                String id = getPreferences(MODE_PRIVATE).getString("lastDevice", "");
                String url = getPreferences(MODE_PRIVATE).getString("lastUrl", "");
                if (!id.isEmpty() && validUrl(url)) {
                    UUID.fromString(id);
                    saved.put(new JSONObject().put("id", id).put("name", "上次连接的电脑").put("urls", new JSONArray().put(url)));
                    getPreferences(MODE_PRIVATE).edit().putString("recentDevices", saved.toString()).apply();
                }
            }
            return saved;
        }
        catch (Exception error) { return new JSONArray(); }
    }
    private void renderHistory(LinearLayout root) {
        JSONArray history = history();
        if (history.length() == 0) return;
        root.addView(text("最近连接", 19, Color.WHITE));
        for (int i = 0; i < Math.min(12, history.length()); i++) {
            JSONObject entry = history.optJSONObject(i);
            if (entry == null || entry.optString("id").isEmpty()) continue;
            final String id = entry.optString("id");
            LinearLayout row = new LinearLayout(this); row.setOrientation(LinearLayout.HORIZONTAL);
            Button connect = makeButton(entry.optString("name", "电脑") + "  ↗\n点击验证已保存的连接路径", false);
            connect.setOnClickListener(v -> { manualTarget = null; manualExpectedId = null; autoId = id; showDiscovery(); });
            row.addView(connect, new LinearLayout.LayoutParams(0, -2, 1));
            Button forget = makeButton("移除", false); forget.setOnClickListener(v -> {
                JSONArray remaining = new JSONArray(); JSONArray saved = history();
                for (int j = 0; j < saved.length(); j++) {
                    JSONObject old = saved.optJSONObject(j);
                    if (old != null && !id.equals(old.optString("id"))) remaining.put(old);
                }
                getPreferences(MODE_PRIVATE).edit().putString("recentDevices", remaining.toString()).apply();
                if (id.equals(getPreferences(MODE_PRIVATE).getString("lastDevice", ""))) getPreferences(MODE_PRIVATE).edit().remove("lastDevice").remove("lastUrl").apply();
                if (id.equals(autoId)) autoId = null;
                showDiscovery();
            });
            LinearLayout.LayoutParams removeParams = new LinearLayout.LayoutParams(dp(66), -2); removeParams.leftMargin = dp(8);
            row.addView(forget, removeParams); root.addView(row);
        }
    }
    private void saveHistory(Device device, Endpoint endpoint) {
        try {
            JSONArray saved = history(), remaining = new JSONArray();
            java.util.LinkedHashSet<String> urls = new java.util.LinkedHashSet<>(); urls.add(endpoint.url);
            for (Endpoint candidate : device.endpoints) if (urls.size() < 4 && (!tlsDevices.contains(device.id) || candidate.url.startsWith("https://"))) urls.add(candidate.url);
            for (int i = 0; i < saved.length(); i++) {
                JSONObject old = saved.optJSONObject(i);
                if (old == null || !device.id.equals(old.optString("id"))) continue;
                JSONArray previous = old.optJSONArray("urls");
                if (previous != null) for (int j = 0; j < previous.length() && urls.size() < 4; j++) {
                    String candidate = previous.optString(j);
                    if (validUrl(candidate) && (!tlsDevices.contains(device.id) || candidate.startsWith("https://"))) urls.add(candidate);
                }
            }
            JSONObject current = new JSONObject().put("id", device.id).put("name", device.name).put("urls", new JSONArray(urls)); remaining.put(current);
            for (int i = 0; i < saved.length() && remaining.length() < 12; i++) {
                JSONObject old = saved.optJSONObject(i);
                if (old != null && !device.id.equals(old.optString("id"))) remaining.put(old);
            }
            getPreferences(MODE_PRIVATE).edit().putString("recentDevices", remaining.toString()).apply();
        } catch (Exception ignored) { }
    }

    private void observeNetworks() {
        networkCallback = new ConnectivityManager.NetworkCallback() {
            @Override public void onAvailable(Network network) { changed(); }
            @Override public void onLost(Network network) { changed(); }
            @Override public void onLinkPropertiesChanged(Network network, LinkProperties properties) { changed(); }
            private void changed() { ui.removeCallbacks(networkRefresh); ui.postDelayed(networkRefresh, 900); }
        };
        try { connectivity.registerNetworkCallback(new android.net.NetworkRequest.Builder().clearCapabilities().build(), networkCallback); }
        catch (RuntimeException error) { networkCallback = null; }
    }
    private void recoverWebEndpoint(WebView view, Endpoint endpoint, String message) {
        failedRoutes.put(endpoint.url + "|" + endpoint.network, android.os.SystemClock.elapsedRealtime() + 30000);
        ui.post(() -> {
            if (!destroyed && web == view) { autoId = selectedId; showDiscovery(); status.setText(message); }
        });
    }
    @Override public void onResume() { super.onResume(); foreground = true; }
    @Override public void onPause() { foreground = false; super.onPause(); }

    private void connectionHelp() {
        StringBuilder report = new StringBuilder();
        for (Network network : connectivity.getAllNetworks()) {
            NetworkCapabilities caps = connectivity.getNetworkCapabilities(network);
            LinkProperties links = connectivity.getLinkProperties(network);
            if (caps == null) continue;
            String type = caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) ? "Wi-Fi" :
                caps.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR) ? "移动网络" :
                caps.hasTransport(NetworkCapabilities.TRANSPORT_ETHERNET) ? "有线/USB" :
                caps.hasTransport(NetworkCapabilities.TRANSPORT_BLUETOOTH) ? "蓝牙 PAN" : "其他/VPN";
            report.append(type).append(links == null ? "" : " · " + links.getInterfaceName()).append("\n");
            if (links != null) for (LinkAddress link : links.getLinkAddresses()) report.append(link.toString()).append("\n");
        }
        report.append("\n有线、Wi-Fi、热点、USB 共享、蓝牙 PAN 和已有 VPN 通过可达 IP 网络连接。\n\n")
            .append("跨网或移动数据可通过手动地址连接，但目标电脑必须有可达路由；fc00::/7、fe80::/10 不能作为公网地址。\n\n")
            .append("HTTPS 使用系统受信任证书，不忽略证书错误。蓝牙直连需要双方硬件、系统配对和电脑端启用。\n\n")
            .append("没有自动发现不一定不能连接，可补充电脑地址。学校网络完全隔离且没有其他通道时，本软件无法直连，不含公网中继。");
        new AlertDialog.Builder(this).setTitle("连接诊断与帮助").setMessage(report.toString()).setPositiveButton("知道了", null).show();
    }

    private void stopNsd() {
        if (discovery != null) {
            try { nsd.stopServiceDiscovery(discovery); } catch (RuntimeException ignored) { }
            discovery = null;
        }
        resolveQueue.clear();
        resolving = false;
    }

    @Override public void onBackPressed() {
        if (web != null) { autoId = null; showDiscovery(); }
        else super.onBackPressed();
    }

    @Override public void onDestroy() {
        destroyed = true;
        ui.removeCallbacksAndMessages(null);
        if (networkCallback != null) try { connectivity.unregisterNetworkCallback(networkCallback); } catch (RuntimeException ignored) { }
        generation++;
        stopNsd();
        workers.shutdownNow();
        if (multicastLock != null && multicastLock.isHeld()) multicastLock.release();
        if (web != null) web.destroy();
        connectivity.bindProcessToNetwork(null);
        super.onDestroy();
    }
}
