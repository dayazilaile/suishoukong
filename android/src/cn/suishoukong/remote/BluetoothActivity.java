package cn.suishoukong.remote;

import android.app.Activity;
import android.app.AlertDialog;
import android.bluetooth.BluetoothAdapter;
import android.bluetooth.BluetoothDevice;
import android.bluetooth.BluetoothSocket;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.provider.Settings;
import android.text.InputType;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import org.json.JSONArray;
import org.json.JSONObject;
import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.util.UUID;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/** Secure, system-paired RFCOMM. Does not request location or perform device inquiry. */
public class BluetoothActivity extends Activity {
    private static final UUID SERVICE = UUID.fromString("bc2aebd0-d23e-4df1-a7b6-f974112eb0c7");
    private final Handler ui = new Handler(Looper.getMainLooper());
    private final ExecutorService worker = Executors.newSingleThreadExecutor();
    private volatile BluetoothSocket socket;
    private volatile boolean destroyed;
    private int ticket;
    private int linkGeneration;
    private boolean busy;
    private LinearLayout root;
    private TextView status;
    private LinearLayout windowList;
    private String computer = "电脑";
    private boolean inputAllowed;
    private int moveX, moveY;

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        showDevices();
    }

    private TextView label(String text, int size) {
        TextView view = new TextView(this);
        view.setText(text); view.setTextSize(size); view.setTextColor(Color.WHITE);
        view.setPadding(0, 16, 0, 16);
        return view;
    }

    private void page(String title) {
        ScrollView scroll = new ScrollView(this);
        root = new LinearLayout(this); root.setOrientation(LinearLayout.VERTICAL);
        root.setPadding(28, 40, 28, 32); root.setBackgroundColor(Color.rgb(16, 19, 21));
        root.addView(label(title, 25));
        status = label("", 14); root.addView(status);
        scroll.addView(root); setContentView(scroll);
    }

    private Button button(LinearLayout parent, String text, Runnable action) {
        Button button = new Button(this); button.setText(text);
        button.setAllCaps(false); button.setTextSize(14);
        button.setTextColor(Color.rgb(225, 241, 215));
        android.graphics.drawable.GradientDrawable background = new android.graphics.drawable.GradientDrawable();
        background.setColor(Color.rgb(33, 49, 37)); background.setCornerRadius(12 * getResources().getDisplayMetrics().density);
        background.setStroke(1, Color.rgb(61, 83, 60)); button.setBackground(background);
        button.setMinHeight((int)(48 * getResources().getDisplayMetrics().density));
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(-1, -2); params.topMargin = 10;
        button.setLayoutParams(params);
        button.setOnClickListener(view -> action.run()); parent.addView(button);
        return button;
    }

    private boolean permitted() {
        return Build.VERSION.SDK_INT < 31 || checkSelfPermission("android.permission.BLUETOOTH_CONNECT") == PackageManager.PERMISSION_GRANTED;
    }

    private void showDevices() {
        page("蓝牙直连 · 实验性");
        root.addView(label("无需 Wi-Fi 或局域网。电脑和手机都必须有蓝牙，并先在系统设置中配对；电脑端需启用蓝牙直连并启动服务。", 14));
        button(root, "打开系统蓝牙设置", () -> {
            try { startActivity(new Intent(Settings.ACTION_BLUETOOTH_SETTINGS)); }
            catch (RuntimeException error) { status.setText("请从手机系统设置中打开蓝牙。"); }
        });
        button(root, "重新读取已配对电脑", () -> showDevices());
        button(root, "返回网络连接", () -> finish());
        if (!permitted()) {
            status.setText("需要附近设备连接权限，授权后仅读取已配对设备，不搜索位置。");
            button(root, "允许蓝牙连接权限", () -> requestPermissions(new String[]{"android.permission.BLUETOOTH_CONNECT"}, 20));
            return;
        }
        BluetoothAdapter adapter = BluetoothAdapter.getDefaultAdapter();
        if (adapter == null) { status.setText("手机没有可用蓝牙适配器，请使用网络连接。"); return; }
        try {
            if (!adapter.isEnabled()) { status.setText("蓝牙已关闭，请在系统设置中打开。"); return; }
            if (adapter.getBondedDevices().isEmpty()) status.setText("没有已配对设备。先在系统设置中与电脑配对，再返回刷新。");
            else status.setText("选择已配对电脑。无线耳机等设备不提供随手控服务。");
            for (BluetoothDevice device : adapter.getBondedDevices()) {
                String name = device.getName();
                button(root, (name == null ? "已配对设备" : name) + " · " + device.getAddress(), () -> connect(device));
            }
        } catch (SecurityException error) { status.setText("蓝牙权限已撤销，请重新授权。"); }
    }

    private interface Completion { void done(JSONObject data) throws Exception; }
    private interface Operation { JSONObject run() throws Exception; }

    private void perform(Operation operation, Completion completion) {
        if (busy || destroyed) return;
        busy = true;
        int current = ++ticket;
        status.setText("正在连接或执行…");
        ui.postDelayed(() -> {
            if (!destroyed && busy && ticket == current) {
                ticket++; busy = false; closeLink();
                status.setText("蓝牙请求超时，连接已关闭。请返回重新连接；控制操作不会自动重发。");
            }
        }, 15000);
        worker.execute(() -> {
            try {
                JSONObject data = operation.run();
                ui.post(() -> {
                    if (destroyed || ticket != current) return;
                    busy = false;
                    try { completion.done(data); }
                    catch (Exception error) { status.setText("电脑返回的数据无效，请重新连接。"); }
                });
            } catch (Exception error) {
                ui.post(() -> {
                    if (destroyed || ticket != current) return;
                    busy = false; closeLink();
                    status.setText("蓝牙连接失败。请确认电脑服务、系统配对和蓝牙开关，然后返回重新连接。");
                });
            }
        });
    }

    private void connect(BluetoothDevice device) {
        if (busy) return;
        closeLink();
        perform(() -> {
            BluetoothSocket candidate = device.createRfcommSocketToServiceRecord(SERVICE);
            socket = candidate;
            candidate.connect();
            return exchange("GET", "/.well-known/suishoukong", new JSONObject());
        }, response -> {
            JSONObject data = response.getJSONObject("data");
            if (response.optInt("status") != 200 || !"suishoukong".equals(data.optString("service"))) {
                closeLink(); status.setText("这台设备没有提供随手控蓝牙服务。"); return;
            }
            UUID.fromString(data.getString("id"));
            computer = data.optString("name", "电脑");
            showPair();
        });
    }

    private JSONObject exchange(String method, String path, JSONObject body) throws Exception {
        BluetoothSocket active = socket;
        if (active == null || !active.isConnected()) throw new java.io.IOException("Disconnected");
        byte[] request = (new JSONObject().put("method", method).put("path", path).put("body", body).toString() + "\n").getBytes(StandardCharsets.UTF_8);
        if (request.length > 16384) throw new java.io.IOException("Request too large");
        active.getOutputStream().write(request); active.getOutputStream().flush();
        ByteArrayOutputStream output = new ByteArrayOutputStream();
        InputStream input = active.getInputStream();
        int value;
        while ((value = input.read()) != -1 && value != '\n') {
            if (output.size() >= 1048576) throw new java.io.IOException("Response too large");
            output.write(value);
        }
        if (value != '\n') throw new java.io.IOException("Incomplete response");
        return new JSONObject(output.toString("UTF-8"));
    }

    private void send(String method, String path, JSONObject body, Completion completion) {
        perform(() -> exchange(method, path, body), response -> {
            JSONObject data = response.optJSONObject("data");
            if (data == null) { status.setText("电脑返回的数据无效。"); return; }
            if (response.optInt("status") != 200) {
                status.setText(data.optString("error", "操作失败，请重新连接。")); return;
            }
            status.setText("已连接 " + computer);
            completion.done(data);
        });
    }

    private JSONObject body(String key, String value) {
        JSONObject result = new JSONObject();
        try { result.put(key, value); } catch (Exception ignored) { }
        return result;
    }

    private void showPair() {
        page("连接 " + computer);
        status.setText("系统蓝牙已连接，请输入电脑随手控窗口的 8 位配对码。");
        EditText code = new EditText(this); code.setSingleLine(true);
        code.setInputType(InputType.TYPE_CLASS_NUMBER | InputType.TYPE_NUMBER_VARIATION_PASSWORD);
        code.setHint("8 位配对码"); code.setTextColor(Color.WHITE); root.addView(code);
        button(root, "配对并控制", () -> {
            String value = code.getText().toString();
            if (!value.matches("[0-9]{8}")) { status.setText("请输入 8 位数字配对码。"); return; }
            send("POST", "/api/pair", body("code", value), data -> {
                code.setText("");
                send("GET", "/api/status", new JSONObject(), state -> { inputAllowed = state.optBoolean("allow_input", false); showControls(); });
            });
        });
        button(root, "断开并返回", () -> { closeLink(); showDevices(); });
    }

    private void action(String name) { send("POST", "/api/action", body("action", name), data -> { }); }

    private void row(String first, String action1, String second, String action2) {
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        Button left = button(row, first, () -> action(action1));
        Button right = button(row, second, () -> action(action2));
        left.setLayoutParams(new LinearLayout.LayoutParams(0, -2, 1));
        right.setLayoutParams(new LinearLayout.LayoutParams(0, -2, 1));
        root.addView(row);
    }

    private void showControls() {
        page(computer + " · 蓝牙控制");
        status.setText("已配对。操作控制当前活动窗口，请先选择要控制的文稿窗口。");
        row("上一页", "page_previous", "下一页", "page_next");
        row("开始放映", "present_start", "退出放映", "present_exit");
        row("上个窗口", "window_previous", "下个窗口", "window_next");
        row("上一曲", "track_previous", "下一曲", "track_next");
        row("播放 / 暂停", "play_pause", "静音", "mute");
        row("音量减", "volume_down", "音量加", "volume_up");
        if (inputAllowed) inputControls();
        button(root, "刷新窗口列表", () -> windows());
        windowList = new LinearLayout(this); windowList.setOrientation(LinearLayout.VERTICAL); root.addView(windowList);
        root.addView(label("蓝牙页提供基础控制与窗口操作。PPT 图片预览和共享文件浏览请使用网络连接页。", 13));
        button(root, "断开蓝牙并返回", () -> { closeLink(); showDevices(); });
        windows(); heartbeat();
    }

    private void inputControls() {
        root.addView(label("触控板与文字输入", 19));
        TextView pad = label("⌁\n在这里滑动，移动电脑光标\n轻点左键", 16);
        pad.setGravity(android.view.Gravity.CENTER); pad.setBackgroundColor(Color.rgb(35, 53, 37));
        pad.setMinHeight((int)(190 * getResources().getDisplayMetrics().density)); root.addView(pad);
        final float[] previous = new float[2]; final float[] travel = new float[1]; final long[] began = new long[1];
        pad.setOnTouchListener((view, event) -> {
            if (socket == null) return false;
            int action = event.getActionMasked();
            if (event.getPointerCount() > 1) { travel[0] = Float.MAX_VALUE; return true; }
            if (action == android.view.MotionEvent.ACTION_DOWN) {
                view.getParent().requestDisallowInterceptTouchEvent(true);
                previous[0] = event.getX(); previous[1] = event.getY(); travel[0] = 0; began[0] = android.os.SystemClock.elapsedRealtime();
            } else if (action == android.view.MotionEvent.ACTION_MOVE && event.getPointerCount() == 1) {
                float dx = event.getX() - previous[0], dy = event.getY() - previous[1];
                previous[0] = event.getX(); previous[1] = event.getY(); travel[0] += Math.abs(dx) + Math.abs(dy);
                moveX = Math.max(-500, Math.min(500, moveX + Math.round(dx)));
                moveY = Math.max(-500, Math.min(500, moveY + Math.round(dy)));
            } else if (action == android.view.MotionEvent.ACTION_UP || action == android.view.MotionEvent.ACTION_CANCEL) {
                view.getParent().requestDisallowInterceptTouchEvent(false);
                if (action == android.view.MotionEvent.ACTION_CANCEL) moveX = moveY = 0;
                if (action == android.view.MotionEvent.ACTION_UP && travel[0] < 10 && android.os.SystemClock.elapsedRealtime() - began[0] < 250) {
                    JSONObject data = body("kind", "click"); try { data.put("button", "left"); } catch (Exception ignored) { }
                    send("POST", "/api/input", data, result -> { });
                }
            }
            return true;
        });
        LinearLayout clicks = new LinearLayout(this); clicks.setOrientation(LinearLayout.HORIZONTAL);
        for (String name : new String[]{"left", "right", "double"}) {
            Button control = button(clicks, name.equals("left") ? "左键" : name.equals("right") ? "右键" : "双击", () -> {
                JSONObject data = body("kind", "click"); try { data.put("button", name); } catch (Exception ignored) { }
                send("POST", "/api/input", data, result -> { });
            });
            control.setLayoutParams(new LinearLayout.LayoutParams(0, -2, 1));
        }
        root.addView(clicks);
        EditText input = new EditText(this); input.setTextColor(Color.WHITE); input.setHint("发送文字到电脑当前输入位置"); input.setMinLines(2);
        input.setFilters(new android.text.InputFilter[]{new android.text.InputFilter.LengthFilter(2000)}); root.addView(input);
        button(root, "发送文字（不自动回车）", () -> {
            if (input.getText().length() == 0) return;
            final String value = input.getText().toString(); JSONObject data = body("kind", "text");
            try { data.put("text", value); } catch (Exception ignored) { }
            send("POST", "/api/input", data, result -> { if (value.equals(input.getText().toString())) input.setText(""); });
        });
        LinearLayout keys = new LinearLayout(this); keys.setOrientation(LinearLayout.HORIZONTAL);
        for (String name : new String[]{"enter", "backspace", "tab"}) {
            Button control = button(keys, name.equals("enter") ? "回车" : name.equals("backspace") ? "退格" : "Tab", () -> {
                JSONObject data = body("kind", "key"); try { data.put("key", name); } catch (Exception ignored) { }
                send("POST", "/api/input", data, result -> { });
            }); control.setLayoutParams(new LinearLayout.LayoutParams(0, -2, 1));
        }
        root.addView(keys); flushMoves(linkGeneration);
    }

    private void flushMoves(int epoch) {
        ui.postDelayed(() -> {
            if (destroyed || socket == null || epoch != linkGeneration) return;
            if (!busy && (moveX != 0 || moveY != 0)) {
                JSONObject data = body("kind", "move");
                try { data.put("dx", moveX); data.put("dy", moveY); } catch (Exception ignored) { }
                moveX = moveY = 0;
                send("POST", "/api/input", data, result -> { });
            }
            flushMoves(epoch);
        }, 90);
    }

    private void windows() {
        send("GET", "/api/windows", new JSONObject(), data -> {
            windowList.removeAllViews();
            JSONArray windows = data.getJSONArray("windows");
            for (int i = 0; i < Math.min(windows.length(), 200); i++) {
                JSONObject entry = windows.getJSONObject(i);
                String id = entry.getString("id");
                windowList.addView(label(entry.optString("title", "窗口"), 15));
                button(windowList, "切换到此窗口", () -> send("POST", "/api/activate", body("id", id), result -> { }));
                if (entry.has("fingerprint")) {
                    String fingerprint = entry.getString("fingerprint");
                    button(windowList, "关闭此窗口", () -> new AlertDialog.Builder(this).setTitle("关闭窗口？")
                        .setMessage("电脑上的应用可能会弹出保存提示。")
                        .setPositiveButton("关闭", (dialog, which) -> {
                            JSONObject request = body("id", id);
                            try { request.put("fingerprint", fingerprint); } catch (Exception ignored) { }
                            send("POST", "/api/window/close", request, result -> windows());
                        }).setNegativeButton("取消", null).show());
                }
                String process = entry.optString("process", "").toLowerCase(java.util.Locale.ROOT);
                if (process.equals("wpp.exe") || process.equals("wps.exe") || process.equals("powerpnt.exe")) {
                    for (String direction : new String[]{"previous", "next"}) {
                        button(windowList, direction.equals("next") ? "下个文档" : "上个文档", () -> {
                            JSONObject request = body("id", id);
                            try { request.put("direction", direction); } catch (Exception ignored) { }
                            send("POST", "/api/window/tab", request, result -> { });
                        });
                    }
                }
            }
        });
    }

    private void heartbeat() {
        int current = linkGeneration;
        ui.postDelayed(() -> {
            if (!destroyed && current == linkGeneration && socket != null && windowList != null) {
                if (!busy) send("GET", "/api/status", new JSONObject(), data -> { });
                heartbeat();
            }
        }, 40000);
    }

    private void closeLink() {
        linkGeneration++;
        moveX = moveY = 0;
        BluetoothSocket active = socket; socket = null; windowList = null;
        if (active != null) try { active.close(); } catch (Exception ignored) { }
    }

    @Override public void onRequestPermissionsResult(int request, String[] permissions, int[] results) {
        super.onRequestPermissionsResult(request, permissions, results);
        if (request == 20) showDevices();
    }

    @Override public void onDestroy() {
        destroyed = true; ticket++; ui.removeCallbacksAndMessages(null);
        closeLink(); worker.shutdownNow(); super.onDestroy();
    }
}
