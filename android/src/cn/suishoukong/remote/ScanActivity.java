package cn.suishoukong.remote;

import android.app.Activity;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.graphics.ImageFormat;
import android.hardware.Camera;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.view.SurfaceHolder;
import android.view.SurfaceView;
import android.view.Surface;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.TextView;
import com.google.zxing.BarcodeFormat;
import com.google.zxing.BinaryBitmap;
import com.google.zxing.DecodeHintType;
import com.google.zxing.MultiFormatReader;
import com.google.zxing.PlanarYUVLuminanceSource;
import com.google.zxing.common.HybridBinarizer;
import java.util.Collections;
import java.util.EnumMap;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.atomic.AtomicBoolean;

/** On-device QR decoding. Frames are never saved or uploaded. */
@SuppressWarnings("deprecation")
public class ScanActivity extends Activity implements SurfaceHolder.Callback, Camera.PreviewCallback {
    private SurfaceView preview;
    private TextView status;
    private Camera camera;
    private int width, height;
    private boolean surfaceReady;
    private volatile boolean stopped = true;
    private final AtomicBoolean decoding = new AtomicBoolean();
    private final ExecutorService worker = Executors.newSingleThreadExecutor();
    private final Handler ui = new Handler(Looper.getMainLooper());
    private long lastFrame;
    private boolean permissionRequested;

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        LinearLayout root = new LinearLayout(this); root.setOrientation(LinearLayout.VERTICAL);
        root.setPadding(24, 30, 24, 24); root.setBackgroundColor(Color.rgb(16, 19, 21));
        status = new TextView(this); status.setText("扫描电脑上的随手控连接二维码\n识别地址后仍需配对，画面仅在手机本地处理。");
        status.setTextColor(Color.WHITE); status.setTextSize(16); status.setPadding(0, 12, 0, 24); root.addView(status);
        preview = new SurfaceView(this); preview.getHolder().addCallback(this);
        root.addView(preview, new LinearLayout.LayoutParams(-1, 0, 1));
        Button retry = new Button(this); retry.setText("开启相机 / 重试");
        retry.setOnClickListener(v -> { permissionRequested = false; ensureCamera(); }); root.addView(retry);
        Button back = new Button(this); back.setText("返回，改用地址或连接码"); back.setOnClickListener(v -> finish()); root.addView(back);
        setContentView(root);
    }

    private void ensureCamera() {
        if (checkSelfPermission("android.permission.CAMERA") != PackageManager.PERMISSION_GRANTED) {
            if (!permissionRequested) {
                permissionRequested = true;
                requestPermissions(new String[]{"android.permission.CAMERA"}, 30);
            }
            return;
        }
        openCamera();
    }

    private void openCamera() {
        if (!surfaceReady || camera != null || stopped) return;
        try {
            int selected = -1;
            Camera.CameraInfo info = new Camera.CameraInfo();
            for (int i = 0; i < Camera.getNumberOfCameras(); i++) {
                Camera.getCameraInfo(i, info);
                if (info.facing == Camera.CameraInfo.CAMERA_FACING_BACK) { selected = i; break; }
            }
            if (selected < 0) throw new IllegalStateException("No back camera");
            Camera.getCameraInfo(selected, info);
            camera = Camera.open(selected);
            Camera.Parameters parameters = camera.getParameters();
            Camera.Size chosen = parameters.getPreviewSize();
            int best = Integer.MAX_VALUE;
            for (Camera.Size size : parameters.getSupportedPreviewSizes()) {
                int score = Math.abs(size.width * size.height - 640 * 480);
                if (score < best) { best = score; chosen = size; }
            }
            width = chosen.width; height = chosen.height;
            parameters.setPreviewSize(width, height); parameters.setPreviewFormat(ImageFormat.NV21);
            if (parameters.getSupportedFocusModes() != null && parameters.getSupportedFocusModes().contains(Camera.Parameters.FOCUS_MODE_CONTINUOUS_PICTURE)) parameters.setFocusMode(Camera.Parameters.FOCUS_MODE_CONTINUOUS_PICTURE);
            camera.setParameters(parameters);
            int rotation = getWindowManager().getDefaultDisplay().getRotation();
            int degrees = rotation == Surface.ROTATION_90 ? 90 : rotation == Surface.ROTATION_180 ? 180 : rotation == Surface.ROTATION_270 ? 270 : 0;
            camera.setDisplayOrientation((info.orientation - degrees + 360) % 360);
            camera.setPreviewDisplay(preview.getHolder()); camera.setPreviewCallback(this); camera.startPreview();
            status.setText("将电脑二维码放入画面，保持清晰。支持应用连接码和普通地址二维码。");
        } catch (Exception error) { closeCamera(); status.setText("相机暂不可用。可点击重试，或返回粘贴电脑地址/连接码。"); }
    }

    @Override public void onPreviewFrame(byte[] data, Camera source) {
        long now = android.os.SystemClock.elapsedRealtime();
        if (stopped || now - lastFrame < 300 || !decoding.compareAndSet(false, true)) return;
        lastFrame = now;
        final int frameWidth = width, frameHeight = height;
        final byte[] frame = data.clone();
        worker.execute(() -> {
            MultiFormatReader reader = new MultiFormatReader();
            try {
                EnumMap<DecodeHintType, Object> hints = new EnumMap<>(DecodeHintType.class);
                hints.put(DecodeHintType.POSSIBLE_FORMATS, Collections.singletonList(BarcodeFormat.QR_CODE));
                reader.setHints(hints);
                PlanarYUVLuminanceSource luminance = new PlanarYUVLuminanceSource(frame, frameWidth, frameHeight, 0, 0, frameWidth, frameHeight, false);
                String value = reader.decodeWithState(new BinaryBitmap(new HybridBinarizer(luminance))).getText();
                EndpointAddress.parse(value);
                ui.post(() -> {
                    if (!stopped) { stopped = true; setResult(RESULT_OK, new Intent().putExtra("connection", value)); finish(); }
                });
            } catch (com.google.zxing.ReaderException ignored) { }
            catch (Exception error) { ui.post(() -> { if (!stopped) status.setText("此二维码不是有效的随手控连接地址，请扫描电脑提供的二维码。"); }); }
            finally { reader.reset(); decoding.set(false); }
        });
    }

    private void closeCamera() {
        Camera active = camera; camera = null;
        if (active != null) {
            try { active.setPreviewCallback(null); active.stopPreview(); } catch (RuntimeException ignored) { }
            active.release();
        }
    }
    @Override public void surfaceCreated(SurfaceHolder holder) { surfaceReady = true; ensureCamera(); }
    @Override public void surfaceChanged(SurfaceHolder holder, int format, int w, int h) { }
    @Override public void surfaceDestroyed(SurfaceHolder holder) { surfaceReady = false; closeCamera(); }
    @Override public void onResume() { super.onResume(); stopped = false; if (surfaceReady) ensureCamera(); }
    @Override public void onPause() { stopped = true; closeCamera(); super.onPause(); }
    @Override public void onRequestPermissionsResult(int request, String[] permissions, int[] results) {
        super.onRequestPermissionsResult(request, permissions, results);
        if (request == 30 && results.length > 0 && results[0] == PackageManager.PERMISSION_GRANTED) openCamera();
        else status.setText("未授予相机权限。返回后仍可粘贴连接码或填写地址。");
    }
    @Override public void onDestroy() { stopped = true; ui.removeCallbacksAndMessages(null); worker.shutdownNow(); closeCamera(); super.onDestroy(); }
}
