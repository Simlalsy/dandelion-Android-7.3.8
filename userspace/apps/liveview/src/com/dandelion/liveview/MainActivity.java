package com.dandelion.liveview;

import android.Manifest;
import android.app.Activity;
import android.content.Context;
import android.location.Location;
import android.location.LocationListener;
import android.location.LocationManager;
import android.content.pm.PackageManager;
import android.graphics.BitmapFactory;
import android.graphics.Color;
import android.graphics.ImageFormat;
import android.hardware.camera2.CameraAccessException;
import android.hardware.camera2.CameraCaptureSession;
import android.hardware.camera2.CameraCharacteristics;
import android.hardware.camera2.CameraDevice;
import android.hardware.camera2.CameraManager;
import android.hardware.camera2.CaptureRequest;
import android.hardware.camera2.TotalCaptureResult;
import android.hardware.camera2.params.StreamConfigurationMap;
import android.media.Image;
import android.media.ImageReader;
import android.os.Bundle;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.Looper;
import android.os.VibrationEffect;
import android.os.Vibrator;
import android.os.VibratorManager;
import android.util.Log;
import android.util.Range;
import android.util.Size;
import android.view.Gravity;
import android.view.Surface;
import android.view.SurfaceHolder;
import android.view.SurfaceView;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowManager;
import android.widget.Button;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.TextView;

import java.nio.ByteBuffer;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import java.util.Locale;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicLong;

public class MainActivity extends Activity {
    private static final String TAG = "LiveView";

    private SurfaceView surfaceView;
    private TextView statusText;
    private Button shutterBtn;
    private Button torchBtn;
    private Button vibBtn;
    private Button resBtn;

    private CameraDevice cameraDevice;
    private CameraCaptureSession captureSession;
    private ImageReader jpegReader;
    private HandlerThread cameraThread;
    private Handler cameraHandler;
    private final Handler uiHandler = new Handler(Looper.getMainLooper());

    private final AtomicLong framesDone = new AtomicLong(0);
    private long lastCount = 0;
    private int previewFps = 0;

    private volatile boolean active = false;
    private boolean opening = false;
    private int generation = 0;

    private volatile boolean specialTestMode = false;
    private volatile boolean torchPausedPreview = false;
    private volatile boolean uiTorchOn = false;
    private volatile boolean jpegInFlight = false;

    private Size previewSize = new Size(1280, 960);
    private Size maxNativeSize = new Size(2096, 1560);
    private boolean useNativeRes = false;
    private int shotCount = 0;

    private final Runnable fpsTick = new Runnable() {
        @Override public void run() {
            if (!active || specialTestMode) return;
            long now = framesDone.get();
            previewFps = (int) (now - lastCount);
            lastCount = now;
            String s;
            if (torchPausedPreview) {
                s = "手电筒已开启（预览暂停） · 已拍 " + shotCount + " 张";
            } else if (cameraDevice != null) {
                s = "实时预览 " + previewFps + " fps · " + previewSize.getWidth() + "×" + previewSize.getHeight()
                        + " · 已拍 " + shotCount + " 张";
            } else {
                s = "正在启动相机...";
            }
            statusText.setText(s);
            statusText.setContentDescription("live_fps_" + previewFps + "_shots_" + shotCount
                    + "_w_" + previewSize.getWidth() + "_h_" + previewSize.getHeight());
            uiHandler.postDelayed(this, 1000);
        }
    };

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);

        computeSizes();

        FrameLayout root = new FrameLayout(this);
        root.setLayoutParams(new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        root.setBackgroundColor(Color.BLACK);

        surfaceView = new SurfaceView(this);
        SurfaceHolder holder = surfaceView.getHolder();
        holder.setFormat(ImageFormat.YUV_420_888);
        holder.setFixedSize(previewSize.getWidth(), previewSize.getHeight());
        int[] disp = displayDims(previewSize);
        FrameLayout.LayoutParams svLp = new FrameLayout.LayoutParams(disp[0], disp[1], Gravity.CENTER);
        svLp.topMargin = -60;
        surfaceView.setLayoutParams(svLp);
        root.addView(surfaceView);

        statusText = new TextView(this);
        statusText.setTextColor(Color.WHITE);
        statusText.setTextSize(16);
        statusText.setBackgroundColor(0x88000000);
        statusText.setPadding(24, 18, 24, 18);
        statusText.setText("正在启动实时预览...");
        FrameLayout.LayoutParams tvLp = new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        tvLp.gravity = Gravity.TOP | Gravity.LEFT;
        tvLp.topMargin = 36;
        tvLp.leftMargin = 20;
        statusText.setLayoutParams(tvLp);
        root.addView(statusText);

        LinearLayout bar = new LinearLayout(this);
        bar.setOrientation(LinearLayout.HORIZONTAL);
        bar.setGravity(Gravity.CENTER);
        bar.setPadding(12, 12, 12, 12);
        bar.setBackgroundColor(0xaa151515);
        FrameLayout.LayoutParams barLp = new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        barLp.gravity = Gravity.BOTTOM | Gravity.CENTER_HORIZONTAL;
        barLp.bottomMargin = 48;
        bar.setLayoutParams(barLp);

        shutterBtn = makeBtn("拍照");
        torchBtn = makeBtn("手电筒");
        vibBtn = makeBtn("振动");
        resBtn = makeBtn("切分辨率");
        bar.addView(shutterBtn);
        bar.addView(torchBtn);
        bar.addView(vibBtn);
        bar.addView(resBtn);
        root.addView(bar);

        TextView hint = new TextView(this);
        hint.setText("OSS libcamera · 30fps 预览与 JPEG 快门 · 无音频权限");
        hint.setTextColor(0xffcccccc);
        hint.setTextSize(13);
        FrameLayout.LayoutParams hLp = new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        hLp.gravity = Gravity.BOTTOM | Gravity.CENTER_HORIZONTAL;
        hLp.bottomMargin = 12;
        hint.setLayoutParams(hLp);
        root.addView(hint);

        setContentView(root);

        shutterBtn.setOnClickListener(v -> takePhoto());
        torchBtn.setOnClickListener(v -> toggleTorchFromUi());
        vibBtn.setOnClickListener(v -> buzzFromUi());
        resBtn.setOnClickListener(v -> toggleResolutionFromUi());

        int vibExtra = getIntent() != null ? getIntent().getIntExtra("vib_test", -1) : -1;
        int tExtra = getIntent() != null ? getIntent().getIntExtra("torch_test", -1) : -1;
        int shootExtra = getIntent() != null ? getIntent().getIntExtra("shoot_test", 0) : 0;
        if (vibExtra >= 1) {
            specialTestMode = true;
            runBuzz(vibExtra, false);
            return;
        }
        if (tExtra == 0 || tExtra == 1) {
            specialTestMode = true;
            try {
                CameraManager cm = (CameraManager) getSystemService(CAMERA_SERVICE);
                cm.setTorchMode("0", tExtra == 1);
                uiTorchOn = (tExtra == 1);
                statusText.setText("手电筒测试调用成功 torch=" + uiTorchOn);
                Log.i(TAG, "TORCH_TEST_OK on=" + uiTorchOn);
            } catch (Exception e) {
                statusText.setText("手电筒测试失败: " + e.getMessage());
                Log.e(TAG, "TORCH_TEST_FAIL", e);
            }
            return;
        }

        if (getIntent() != null && getIntent().getBooleanExtra("gnss_test", false)) {
            specialTestMode = true;
            startGnssSubscription();
            return;
        }

        holder.addCallback(new SurfaceHolder.Callback() {
            @Override public void surfaceCreated(SurfaceHolder h) { tryStartCamera(); }
            @Override public void surfaceChanged(SurfaceHolder h, int f, int w, int ch) { tryStartCamera(); }
            @Override public void surfaceDestroyed(SurfaceHolder h) { closeCamera(); }
        });

        if (shootExtra > 0) {
            specialTestMode = false;  // normal preview, auto click shutter
            for (int i = 0; i < shootExtra; i++) {
                final int idx = i;
                uiHandler.postDelayed(() -> {
                    if (!active) return;
                    Log.i(TAG, "AUTO_CLICK_SHUTTER idx=" + (idx + 1));
                    shutterBtn.performClick();
                }, 3500L + idx * 1800L);
            }
        }
    }

    private int gnssFixCount = 0;

    private void startGnssSubscription() {
        try {
            if (checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION) != PackageManager.PERMISSION_GRANTED) {
                statusText.setText("GNSS 测试缺少定位权限");
                statusText.setContentDescription("gnss_no_permission");
                return;
            }
            final LocationManager lm = (LocationManager) getSystemService(Context.LOCATION_SERVICE);
            LocationListener lis = new LocationListener() {
                @Override public void onLocationChanged(Location loc) {
                    gnssFixCount++;
                    float acc = loc.getAccuracy();
                    String prov = loc.getProvider();
                    long ageMs = System.currentTimeMillis() - loc.getTime();
                    statusText.setContentDescription("gnss_fix_count_" + gnssFixCount + "_prov_" + prov
                            + "_acc_x10_" + Math.round(acc * 10f) + "_age_ms_" + ageMs);
                    statusText.setText("GNSS 真实定位 #" + gnssFixCount + " (" + prov + ") 精度 " + String.format(Locale.US, "%.1f", acc) + "m");
                    Log.i("LiveViewGnss", "GNSS_FIX_CB count=" + gnssFixCount + " provider=" + prov
                            + " acc=" + acc + " age_ms=" + ageMs);
                }
                @Override public void onStatusChanged(String provider, int status, Bundle extras) {}
                @Override public void onProviderEnabled(String provider) {
                    Log.i("LiveViewGnss", "GNSS_PROVIDER_ENABLED " + provider);
                }
                @Override public void onProviderDisabled(String provider) {
                    Log.i("LiveViewGnss", "GNSS_PROVIDER_DISABLED " + provider);
                }
            };
            lm.requestLocationUpdates("gps", 1000L, 0f, lis, Looper.getMainLooper());
            try {
                lm.registerGnssStatusCallback(new android.location.GnssStatus.Callback() {
                    private int svCbCount = 0;
                    @Override public void onSatelliteStatusChanged(android.location.GnssStatus st) {
                        svCbCount++;
                        int n = st.getSatelliteCount();
                        int used = 0;
                        float maxCn = 0f;
                        for (int i = 0; i < n; i++) {
                            if (st.usedInFix(i)) used++;
                            if (st.getCn0DbHz(i) > maxCn) maxCn = st.getCn0DbHz(i);
                        }
                        statusText.setContentDescription("gnss_sv_cb_" + svCbCount + "_inview_" + n
                                + "_used_" + used + "_maxcn0_x10_" + Math.round(maxCn * 10f) + "_fixes_" + gnssFixCount);
                        if (svCbCount % 5 == 0) {
                            Log.i("LiveViewGnss", "GNSS_SV_STATUS_CB count=" + svCbCount + " inview=" + n
                                    + " used=" + used + " max_cn0=" + maxCn);
                        }
                    }
                    @Override public void onFirstFix(int ttffMillis) {
                        Log.i("LiveViewGnss", "GNSS_ON_FIRST_FIX_TTFF_MS=" + ttffMillis);
                    }
                });
            } catch (Exception e) {
                Log.e("LiveViewGnss", "GNSS_SV_CB_REGISTER_FAIL", e);
            }
            Log.i("LiveViewGnss", "GNSS_SUBSCRIBE_OK gps enabled=" + lm.isProviderEnabled("gps"));
            statusText.setContentDescription("gnss_waiting_first_fix");
            statusText.setText("已订阅系统 GPS 定位，等待真实卫星定位...");
            uiHandler.postDelayed(new Runnable() {
                @Override public void run() {
                    if (!specialTestMode) return;
                    Location last = lm.getLastKnownLocation("gps");
                    String info = last != null ? ("last_gps_present_acc_x10_" + Math.round(last.getAccuracy() * 10f)) : "last_gps_null";
                    Log.i("LiveViewGnss", "GNSS_HEARTBEAT " + info + " cb=" + gnssFixCount);
                    uiHandler.postDelayed(this, 3000);
                }
            }, 3000);
        } catch (Exception e) {
            Log.e("LiveViewGnss", "GNSS_SUBSCRIBE_FAIL", e);
            statusText.setContentDescription("gnss_subscribe_error");
        }
    }

    private Button makeBtn(String label) {
        Button b = new Button(this);
        b.setText(label);
        b.setTextSize(14);
        b.setTextColor(Color.WHITE);
        b.setBackgroundColor(0xff2b5aa0);
        b.setPadding(18, 14, 18, 14);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.leftMargin = 5;
        lp.rightMargin = 5;
        b.setLayoutParams(lp);
        return b;
    }

    private int[] displayDims(Size s) {
        int maxW = 680, maxH = 680;
        float scale = Math.min((float) maxW / s.getWidth(), (float) maxH / s.getHeight());
        return new int[]{ Math.round(s.getWidth() * scale), Math.round(s.getHeight() * scale) };
    }

    private void computeSizes() {
        try {
            CameraManager cm = (CameraManager) getSystemService(CAMERA_SERVICE);
            String id = cm.getCameraIdList()[0];
            StreamConfigurationMap map = cm.getCameraCharacteristics(id)
                    .get(CameraCharacteristics.SCALER_STREAM_CONFIGURATION_MAP);
            Size[] js = map.getOutputSizes(ImageFormat.JPEG);
            if (js != null && js.length > 0) {
                for (Size s : js) {
                    if ((long) s.getWidth() * s.getHeight() > (long) maxNativeSize.getWidth() * maxNativeSize.getHeight())
                        maxNativeSize = s;
                }
                boolean found1280 = false;
                for (Size s : js) if (s.getWidth() == 1280 && s.getHeight() == 960) found1280 = true;
                previewSize = found1280 ? new Size(1280, 960) : maxNativeSize;
            }
        } catch (Exception e) {
            Log.e(TAG, "computeSizes error", e);
        }
    }

    @Override protected void onResume() {
        super.onResume();
        active = true;
        lastCount = framesDone.get();
        uiHandler.removeCallbacks(fpsTick);
        uiHandler.postDelayed(fpsTick, 1000);
        tryStartCamera();
    }

    @Override protected void onPause() {
        active = false;
        uiHandler.removeCallbacks(fpsTick);
        closeCamera();
        super.onPause();
    }

    private synchronized void tryStartCamera() {
        if (specialTestMode || torchPausedPreview || !active || opening || cameraDevice != null) return;
        Surface s = surfaceView.getHolder().getSurface();
        if (s == null || !s.isValid()) return;
        if (checkSelfPermission(Manifest.permission.CAMERA) != PackageManager.PERMISSION_GRANTED) {
            statusText.setText("缺少 CAMERA 权限");
            return;
        }
        opening = true;
        final int gen = generation;
        try {
            CameraManager cm = (CameraManager) getSystemService(CAMERA_SERVICE);
            cameraThread = new HandlerThread("LiveViewCam");
            cameraThread.start();
            cameraHandler = new Handler(cameraThread.getLooper());
            cm.openCamera("0", new CameraDevice.StateCallback() {
                @Override public void onOpened(CameraDevice device) {
                    synchronized (MainActivity.this) {
                        if (gen != generation || !active) {
                            device.close();
                            return;
                        }
                        opening = false;
                        cameraDevice = device;
                    }
                    createSession(device, gen);
                }
                @Override public void onDisconnected(CameraDevice device) {
                    device.close();
                    synchronized (MainActivity.this) {
                        if (gen == generation) { closeCamera(); uiHandler.post(() -> statusText.setText("相机已断开")); }
                    }
                }
                @Override public void onError(CameraDevice device, int error) {
                    device.close();
                    synchronized (MainActivity.this) {
                        if (gen == generation) { closeCamera(); uiHandler.post(() -> statusText.setText("相机错误 code=" + error)); }
                    }
                }
            }, cameraHandler);
        } catch (Exception e) {
            opening = false;
            statusText.setText("打开相机失败: " + e.getMessage());
            Log.e(TAG, "openCamera failed", e);
        }
    }

    private void createSession(final CameraDevice device, final int gen) {
        try {
            if (jpegReader != null) { try { jpegReader.close(); } catch (Exception ignored) {} }
            jpegReader = ImageReader.newInstance(previewSize.getWidth(), previewSize.getHeight(), ImageFormat.JPEG, 4);
            jpegInFlight = false;
            jpegReader.setOnImageAvailableListener(reader -> handleJpegImage(), cameraHandler);

            Surface surface = surfaceView.getHolder().getSurface();
            final CaptureRequest.Builder rb = device.createCaptureRequest(CameraDevice.TEMPLATE_PREVIEW);
            rb.set(CaptureRequest.CONTROL_AE_TARGET_FPS_RANGE, new Range<Integer>(30, 30));
            rb.addTarget(surface);

            List<Surface> targets = new ArrayList<>();
            targets.add(surface);
            targets.add(jpegReader.getSurface());

            device.createCaptureSession(targets, new CameraCaptureSession.StateCallback() {
                @Override public void onConfigured(CameraCaptureSession session) {
                    synchronized (MainActivity.this) {
                        if (gen != generation || !active || cameraDevice != device) {
                            session.close();
                            return;
                        }
                        captureSession = session;
                    }
                    try {
                        session.setRepeatingRequest(rb.build(), new CameraCaptureSession.CaptureCallback() {
                            @Override public void onCaptureCompleted(CameraCaptureSession s, CaptureRequest r, TotalCaptureResult result) {
                                framesDone.incrementAndGet();
                            }
                        }, cameraHandler);
                        Log.i(TAG, "PREVIEW_SESSION_OK " + previewSize.getWidth() + "x" + previewSize.getHeight());
                    } catch (CameraAccessException e) {
                        Log.e(TAG, "setRepeatingRequest failed", e);
                    }
                }
                @Override public void onConfigureFailed(CameraCaptureSession session) {
                    session.close();
                    Log.e(TAG, "SESSION_CONFIGURE_FAILED " + previewSize);
                    uiHandler.post(() -> statusText.setText("预览会话配置失败"));
                }
            }, cameraHandler);
        } catch (Exception e) {
            Log.e(TAG, "createSession exception", e);
        }
    }

    private void takePhoto() {
        if (jpegInFlight || captureSession == null || jpegReader == null || cameraDevice == null) return;
        jpegInFlight = true;
        cameraHandler.post(() -> {
            try {
                CaptureRequest.Builder sb = cameraDevice.createCaptureRequest(CameraDevice.TEMPLATE_STILL_CAPTURE);
                sb.addTarget(jpegReader.getSurface());
                sb.set(CaptureRequest.CONTROL_MODE, CaptureRequest.CONTROL_MODE_AUTO);
                sb.set(CaptureRequest.JPEG_ORIENTATION, 0);
                sb.set(CaptureRequest.JPEG_QUALITY, (byte) 92);
                sb.set(CaptureRequest.FLASH_MODE, CaptureRequest.FLASH_MODE_OFF);
                long pf = framesDone.get();
                Log.i(TAG, "SHUTTER_CAPTURE_START prevFrames=" + pf);
                captureSession.capture(sb.build(), new CameraCaptureSession.CaptureCallback() {
                    @Override public void onCaptureFailed(CameraCaptureSession s, CaptureRequest r, android.hardware.camera2.CaptureFailure failure) {
                        jpegInFlight = false;
                        Log.e(TAG, "SHUTTER_CAPTURE_FAILED reason=" + failure.getReason());
                    }
                }, cameraHandler);
            } catch (Exception e) {
                jpegInFlight = false;
                Log.e(TAG, "SHUTTER_CAPTURE_EXC", e);
            }
        });
    }

    private void handleJpegImage() {
        Image img = null;
        try {
            img = jpegReader.acquireLatestImage();
            if (img == null) { jpegInFlight = false; return; }
            ByteBuffer buf = img.getPlanes()[0].getBuffer();
            int rem = buf.remaining();
            byte[] raw = new byte[rem];
            buf.get(raw);
            int soiOff = -1, eoiEnd = -1;
            for (int i = 0; i + 1 < raw.length && i < 32; i++) {
                if ((raw[i] & 0xff) == 0xff && (raw[i + 1] & 0xff) == 0xd8) { soiOff = i; break; }
            }
            for (int i = raw.length - 2; i >= 0; i--) {
                if ((raw[i] & 0xff) == 0xff && (raw[i + 1] & 0xff) == 0xd9) { eoiEnd = i + 2; break; }
            }
            int len = (soiOff >= 0 && eoiEnd > soiOff) ? (eoiEnd - soiOff) : rem;
            byte[] j = (soiOff > 0 || len != raw.length) && soiOff >= 0
                    ? Arrays.copyOfRange(raw, soiOff, soiOff + len) : raw;
            BitmapFactory.Options opts = new BitmapFactory.Options();
            opts.inJustDecodeBounds = true;
            BitmapFactory.decodeByteArray(j, 0, j.length, opts);
            boolean ok = soiOff >= 0 && eoiEnd > soiOff && opts.outWidth > 0 && opts.outHeight > 0;
            shotCount++;
            int kb = j.length / 1024;
            Log.i(TAG, String.format(Locale.US, "SHUTTER_JPEG_OK n=%d bytes=%d valid=%s dims=%dx%d savedToDisk=0",
                    shotCount, j.length, ok, opts.outWidth, opts.outHeight));
            final String txt = (ok ? "已拍摄 " + shotCount + " 张 · " + opts.outWidth + "×" + opts.outHeight + " (" + kb + " KB)" : "拍摄编码异常")
                    + (torchPausedPreview ? "" : " · 预览中");
            uiHandler.post(() -> {
                statusText.setText(txt);
                statusText.setContentDescription("last_shot_ok_" + ok + "_shots_" + shotCount + "_bytes_" + j.length + "_dims_" + opts.outWidth + "x" + opts.outHeight);
            });
        } catch (Exception e) {
            Log.e(TAG, "handleJpegImage error", e);
        } finally {
            if (img != null) try { img.close(); } catch (Exception ignored) {}
            jpegInFlight = false;
        }
    }

    private void toggleTorchFromUi() {
        uiHandler.post(() -> {
            if (uiTorchOn) {
                try {
                    CameraManager cm = (CameraManager) getSystemService(CAMERA_SERVICE);
                    cm.setTorchMode("0", false);
                    uiTorchOn = false;
                    torchBtn.setText("手电筒");
                    torchPausedPreview = false;
                    Log.i(TAG, "UI_TORCH_OFF_OK");
                    if (active) tryStartCamera();
                } catch (Exception e) {
                    Log.e(TAG, "UI_TORCH_OFF_FAIL", e);
                }
            } else {
                torchPausedPreview = true;
                closeCamera();
                uiHandler.postDelayed(() -> {
                    try {
                        CameraManager cm = (CameraManager) getSystemService(CAMERA_SERVICE);
                        cm.setTorchMode("0", true);
                        uiTorchOn = true;
                        torchBtn.setText("手电筒:开");
                        statusText.setText("手电筒已开启（预览暂停，再按手电筒恢复取景）");
                        Log.i(TAG, "UI_TORCH_ON_OK");
                    } catch (Exception e) {
                        torchPausedPreview = false;
                        Log.e(TAG, "UI_TORCH_ON_FAIL", e);
                        statusText.setText("手电筒开启失败: " + e.getMessage());
                    }
                }, 600);
            }
        });
    }

    private void buzzFromUi() {
        runBuzz(35, true);
    }

    private void runBuzz(int ms, boolean uiMode) {
        try {
            VibratorManager vm = (VibratorManager) getSystemService(VIBRATOR_MANAGER_SERVICE);
            Vibrator v = vm != null ? vm.getDefaultVibrator() : null;
            boolean has = v != null && v.hasVibrator();
            if (has) v.vibrate(VibrationEffect.createOneShot(ms, VibrationEffect.DEFAULT_AMPLITUDE));
            Log.i(TAG, "VIB_OK has=" + has + " ms=" + ms);
            if (uiMode) {
                statusText.setText("马达振动 " + ms + " ms · 预览继续中");
            } else {
                statusText.setText("振动测试调用成功 ms=" + ms);
                statusText.setContentDescription("vib_ok_" + has);
            }
        } catch (Exception e) {
            Log.e(TAG, "VIB_FAIL", e);
        }
    }

    private void toggleResolutionFromUi() {
        torchPausedPreview = false;
        closeCamera();
        if (uiTorchOn) {
            try {
                CameraManager cm = (CameraManager) getSystemService(CAMERA_SERVICE);
                cm.setTorchMode("0", false);
                uiTorchOn = false;
                torchBtn.setText("手电筒");
            } catch (Exception ignored) {}
        }
        useNativeRes = !useNativeRes;
        previewSize = useNativeRes ? maxNativeSize : new Size(1280, 960);
        surfaceView.getHolder().setFixedSize(previewSize.getWidth(), previewSize.getHeight());
        int[] disp = displayDims(previewSize);
        FrameLayout.LayoutParams lp = (FrameLayout.LayoutParams) surfaceView.getLayoutParams();
        lp.width = disp[0];
        lp.height = disp[1];
        lp.gravity = Gravity.CENTER;
        surfaceView.setLayoutParams(lp);
        Log.i(TAG, "RES_SWITCH_TO " + previewSize.getWidth() + "x" + previewSize.getHeight());
        uiHandler.postDelayed(() -> { if (active) tryStartCamera(); }, 400);
    }

    private synchronized void closeCamera() {
        generation++;
        opening = false;
        jpegInFlight = false;
        CameraCaptureSession s = captureSession;
        CameraDevice d = cameraDevice;
        HandlerThread t = cameraThread;
        ImageReader r = jpegReader;
        captureSession = null;
        cameraDevice = null;
        cameraThread = null;
        cameraHandler = null;
        jpegReader = null;
        if (s != null) {
            try { s.stopRepeating(); } catch (Exception ignored) {}
            try { s.close(); } catch (Exception ignored) {}
        }
        if (d != null) {
            try { d.close(); } catch (Exception ignored) {}
        }
        if (r != null) {
            try { r.close(); } catch (Exception ignored) {}
        }
        if (t != null) {
            try { t.quitSafely(); } catch (Exception ignored) {}
        }
    }

    @Override protected void onDestroy() {
        closeCamera();
        super.onDestroy();
    }
}
