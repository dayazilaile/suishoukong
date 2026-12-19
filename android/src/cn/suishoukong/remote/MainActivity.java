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
        new java.util.concurrent.ThreadPoolExecutor.DiscardPolicy());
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
    private String tlsDeviceId;

    private static class Endpoint {
        String url;
        Network network;
        Endpoint(String url, Network network) { this.url = url; this.network = network; }
    }

    private static class Device {
        String id;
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
        tlsDeviceId = getPreferences(MODE_PRIVATE).getString("httpsDevice", null);
        showDiscovery();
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
        connecting = false;
        connectivity.bindProcessToNetwork(null);
        if (web != null) { web.destroy(); web = null; }
        ScrollView scroll = new ScrollView(this);
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setPadding(40, 64, 40, 40);
        root.setBackgroundColor(Color.rgb(16, 19, 21));
        String appTitle;
        try {
            appTitle = "随手控 v" + getPackageManager().getPackageInfo(getPackageName(), 0).versionName;
        } catch (android.content.pm.PackageManager.NameNotFoundException error) {
            appTitle = "随手控";
        }
        root.addView(text(appTitle, 30, Color.WHITE));
        root.addView(text("附近的电脑", 22, Color.rgb(192, 241, 125)));
        status = text("正在自动查找可连接的电脑…", 14, Color.LTGRAY);
        root.addView(status);
        deviceList = new LinearLayout(this);
        deviceList.setOrientation(LinearLayout.VERTICAL);
        root.addView(deviceList);
        Button refresh = new Button(this);
        refresh.setText("重新查找");
        refresh.setOnClickListener(v -> { autoId = null; showDiscovery(); });
        root.addView(refresh);
        Button manual = new Button(this);
        manual.setText("通过电脑地址补充查找");
        manual.setOnClickListener(v -> manualAddress());
        root.addView(manual);
        Button bluetooth = new Button(this);
        bluetooth.setText("蓝牙直连（已配对设备）");
        bluetooth.setOnClickListener(v -> startActivity(new android.content.Intent(this, BluetoothActivity.class)));
        root.addView(bluetooth);
        Button help = new Button(this);
        help.setText("连接诊断与帮助");
        help.setOnClickListener(v -> connectionHelp());
        root.addView(help);
        root.addView(text("电脑接入网线、Wi-Fi、手机热点或 USB 网络共享时，均会自动尝试可用路径。\n\n请在电脑上启动随手控，并允许专用网络通信。网络设备需允许两端互访。", 13, Color.GRAY));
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
                workers.execute(() -> scanUdp(network, scanGeneration));
            }
        }
        // Previously verified addresses can still work when multicast/broadcast is filtered.
        String saved = getPreferences(MODE_PRIVATE).getString("lastUrl", "");
        if (!saved.isEmpty()) probeAllNetworks(saved, autoId, scanGeneration);
        ui.postDelayed(() -> {
            if (generation == scanGeneration && web == null && !connecting) {
                status.setText(devices.isEmpty() ? "暂未发现电脑。请检查电脑服务、防火墙及网络互访权限，也可补充电脑地址。" : "已找到 " + devices.size() + " 台电脑。选择电脑后输入配对码。");
            }
        }, 5000);
    }

    private final List<NsdServiceInfo> resolveQueue = new ArrayList<>();
    private boolean resolving;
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
        NsdServiceInfo next = resolveQueue.remove(0);
        try {
            nsd.resolveService(next, new NsdManager.ResolveListener() {
                public void onResolveFailed(NsdServiceInfo service, int code) { finished(); }
                public void onServiceResolved(NsdServiceInfo service) {
                    if (service.getHost() != null) {
                        byte[] protocol = service.getAttributes().get("scheme");
                        String scheme = protocol != null && "https".equals(new String(protocol, StandardCharsets.UTF_8)) ? "https" : "http";
                        probeAllNetworks(urlFor(service.getHost(), service.getPort()).replaceFirst("^http:", scheme + ":"), null, scanGeneration);
                    }
                    finished();
                }
                private void finished() {
                    ui.post(() -> { resolving = false; resolveNext(generation); });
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
            socket.setSoTimeout(250);
            socket.bind(new InetSocketAddress(0));
            List<InetAddress> targets = new ArrayList<>();
            targets.add(InetAddress.getByName("239.255.77.77"));
            LinkProperties properties = network == null ? null : connectivity.getLinkProperties(network);
            if (properties != null) {
                NetworkInterface nic = NetworkInterface.getByName(properties.getInterfaceName());
                if (nic != null) socket.setNetworkInterface(nic);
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
                    workers.execute(() -> probe(candidateUrl, id, network, scanGeneration));
                } catch (java.net.SocketTimeoutException ignored) { }
                catch (Exception ignored) { }
            }
        } catch (Exception ignored) { }
    }

    private void probeAllNetworks(String url, String expectedId, int scanGeneration) {
        for (Network network : networks()) workers.execute(() -> probe(url, expectedId, network, scanGeneration));
    }

    private boolean validUrl(String value) {
        try {
            URL url = new URL(value);
            if ((!"http".equals(url.getProtocol()) && !"https".equals(url.getProtocol()))
                    || url.getUserInfo() != null || url.getQuery() != null || url.getRef() != null
                    || (!url.getPath().isEmpty() && !"/".equals(url.getPath()))) return false;
            String host = url.getHost().replace("[", "").replace("]", "");
            if (host.isEmpty() || host.length() > 253 || !host.matches("[a-zA-Z0-9:.%_-]+")) return false;
            if (url.getPort() < -1 || url.getPort() == 0 || url.getPort() > 65535) return false;
            // Resolve names on the selected Network in the background, not on the UI thread.
            if (host.indexOf(':') < 0 && !host.matches("[0-9.]+")) {
                if (host.equalsIgnoreCase("localhost")) return false;
                for (String label : host.split("\\.", -1)) {
                    if (!label.matches("[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?")) return false;
                }
                return true;
            }
            InetAddress address = InetAddress.getByName(host.replace("%25", "%"));
            return !address.isAnyLocalAddress() && !address.isMulticastAddress() && !address.isLoopbackAddress();
        } catch (Exception error) { return false; }
    }

    private void probe(String url, String expectedId, Network network, int scanGeneration) {
        if (destroyed || generation != scanGeneration || !validUrl(url)) return;
        HttpURLConnection connection = null;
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
            if (!"suishoukong".equals(identity.optString("service"))) return;
            String id = identity.getString("id");
            UUID.fromString(id);
            if (expectedId != null && !expectedId.equals(id)) return;
            String name = identity.optString("name", "电脑");
            ui.post(() -> {
                if (generation == scanGeneration && url.equals(manualTarget)) manualSucceeded = true;
                record(id, name, new Endpoint(url, network), scanGeneration);
            });
            // Verify other addresses on the same advertised computer automatically.
            JSONArray urls = identity.optJSONArray("urls");
            if (urls != null && expectedId == null) {
                for (int i = 0; i < Math.min(urls.length(), 16); i++) {
                    String candidate = urls.optString(i);
                    if (!candidate.equals(url) && validUrl(candidate)
                            && (!url.startsWith("https://") || candidate.startsWith("https://"))) {
                        workers.execute(() -> probe(candidate, id, network, scanGeneration));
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
        if (id.equals(tlsDeviceId) && !endpoint.url.startsWith("https://")) return;
        Device device = devices.get(id);
        if (device == null) {
            if (devices.size() >= 64) return;
            device = new Device();
            device.id = id;
            devices.put(id, device);
            Device selected = device;
            Button button = new Button(this);
            button.setText(name + "  →");
            button.setOnClickListener(v -> connectDevice(selected));
            deviceList.addView(button);
        }
        for (Endpoint old : device.endpoints) if (old.url.equals(endpoint.url) && java.util.Objects.equals(old.network, endpoint.network)) return;
        device.endpoints.add(endpoint);
        if (web == null && !connecting) status.setText("已找到 " + devices.size() + " 台电脑，点击即可连接。");
        if (id.equals(autoId) && web == null && !connecting) connectDevice(device);
    }

    private void connectDevice(Device device) {
        if (connecting || destroyed) return;
        connecting = true;
        status.setText("正在自动选择可用连接…");
        List<Endpoint> candidates = new ArrayList<>(device.endpoints);
        int connectionGeneration = generation;
        AtomicInteger pending = new AtomicInteger(candidates.size());
        java.util.concurrent.atomic.AtomicBoolean selected = new java.util.concurrent.atomic.AtomicBoolean();
        for (Endpoint candidate : candidates) {
            workers.execute(() -> {
                boolean reachable = reachable(candidate, device.id);
                if (reachable && selected.compareAndSet(false, true)) ui.post(() -> { if (generation == connectionGeneration) open(device, candidate); });
                if (pending.decrementAndGet() == 0 && !selected.get()) ui.post(() -> {
                    if (generation != connectionGeneration || destroyed) return;
                    connecting = false;
                    status.setText("连接暂不可达，正在重新查找…");
                    autoId = device.id;
                    showDiscovery();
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
            tlsDeviceId = device.id;
            getPreferences(MODE_PRIVATE).edit().putString("httpsDevice", device.id).apply();
        }
        connectivity.bindProcessToNetwork(endpoint.network);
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
                if (request.getUrl().getPath().equals("/devices")) {
                    autoId = "1".equals(request.getUrl().getQueryParameter("reconnect")) ? selectedId : null;
                    showDiscovery();
                    return true;
                }
                return !request.getUrl().toString().startsWith(endpoint.url + "/");
            }
            @Override public void onPageFinished(WebView view, String url) { CookieManager.getInstance().flush(); }
            @Override public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
                if (request.isForMainFrame()) {
                    autoId = selectedId;
                    ui.post(() -> { if (!destroyed && web == view) showDiscovery(); });
                }
            }
        });
        setContentView(web);
        web.loadUrl(endpoint.url + "/");
    }

    private void manualAddress() {
        EditText input = new EditText(this);
        input.setHint("IP:8765 或 https://电脑域名:8765");
        input.setSingleLine(true);
        new AlertDialog.Builder(this).setTitle("补充电脑地址").setView(input)
            .setPositiveButton("查找", (dialog, which) -> {
                String value = input.getText().toString().trim();
                if (!value.contains("://")) value = "http://" + value;
                value = value.replaceAll("/+$", "");
                try {
                    URL parsed = new URL(value);
                    if (parsed.getPort() == -1 && "http".equals(parsed.getProtocol())) value += ":8765";
                } catch (Exception ignored) { }
                if (!validUrl(value)) { status.setText("请输入有效的电脑 IP、域名和端口。"); return; }
                status.setText("正在验证电脑地址…");
                final String target = value;
                final int current = generation;
                manualTarget = target;
                manualSucceeded = false;
                manualError = null;
                probeAllNetworks(target, null, current);
                ui.postDelayed(() -> {
                    if (generation == current && web == null && target.equals(manualTarget)) {
                        status.setText(manualSucceeded ? "电脑地址验证成功，请在列表中选择电脑。" :
                            (manualError == null ? "地址尚未验证成功。请查看连接诊断，检查电脑服务和网络互访权限。" : manualError));
                    }
                }, 6000);
            }).setNegativeButton("取消", null).show();
    }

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
    }

    @Override public void onBackPressed() {
        if (web != null) { autoId = null; showDiscovery(); }
        else super.onBackPressed();
    }

    @Override public void onDestroy() {
        destroyed = true;
        generation++;
        stopNsd();
        workers.shutdownNow();
        if (multicastLock != null && multicastLock.isHeld()) multicastLock.release();
        if (web != null) web.destroy();
        connectivity.bindProcessToNetwork(null);
        super.onDestroy();
    }
}
