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
import android.graphics.Rect;
import android.hardware.ConsumerIrManager;
import android.hardware.camera2.CameraAccessException;
import android.hardware.camera2.CameraCaptureSession;
import android.hardware.camera2.CameraCharacteristics;
import android.hardware.camera2.CameraDevice;
import android.hardware.camera2.CameraManager;
import android.hardware.camera2.CaptureFailure;
import android.hardware.camera2.CaptureRequest;
import android.hardware.camera2.CaptureResult;
import android.hardware.camera2.TotalCaptureResult;
import android.hardware.camera2.params.MeteringRectangle;
import android.hardware.camera2.params.StreamConfigurationMap;
import android.media.Image;
import android.media.ImageReader;
import android.os.Bundle;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.Looper;
import android.os.SystemClock;
import android.os.VibrationEffect;
import android.os.Vibrator;
import android.os.VibratorManager;
import android.util.Log;
import android.util.Range;
import android.util.Size;
import android.view.Gravity;
import android.view.MotionEvent;
import android.view.Surface;
import android.graphics.Matrix;
import android.graphics.SurfaceTexture;
import android.media.ExifInterface;
import android.view.TextureView;
import java.io.ByteArrayInputStream;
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
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicLong;

public class MainActivity extends Activity {
    private static final String TAG = "LiveView";

    private TextureView textureView;
    private Surface previewSurface;
    private int sensorOrientation = 90;
    private int lensFacing = CameraCharacteristics.LENS_FACING_BACK;
    private volatile int lastExifTag = -1;
    private TextView statusText;
    private Button shutterBtn;
    private Button torchBtn;
    private Button vibBtn;
    private Button resBtn;
    private Button flashBtn;
    private Button zoomBtn;
    private Button switchBtn;
    private Button focusBtn;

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

    // --- 4.19 alignment: non-audio camera controls (all capability-gated) ---
    private String[] cameraIds = new String[]{"0"};
    private int cameraIdIndex = 0;
    private boolean cameraIndexInitialized = false;
    private volatile String cameraId = "0";
    private volatile Rect activeArray = null;
    private volatile float maxDigitalZoom = 1.0f;
    private volatile float zoomFactor = 1.0f;
    private volatile boolean zoomHwSupported = false;
    private volatile boolean zoomKeySupported = true;
    private volatile boolean flashHwAvailable = false;
    private volatile boolean aeAlwaysFlashSupported = false;
    private volatile boolean aeHasAutoFlashModes = false;
    private volatile boolean flashKeySupported = true;
    private volatile boolean flashOn = false;
    private volatile boolean aeRegionsSupported = false;
    private volatile boolean afRegionsSupported = false;
    private volatile boolean afAutoTriggerSupported = false;
    private volatile boolean aePrecaptureSupported = false;
    private volatile float minFocusDistance = 0f;
    private volatile boolean focusHwSupported = false;
    private volatile boolean manualFocusHwSupported = false;
    private volatile int focusStepIndex = -1; // -1 = auto; 0 = 0D (infinity); 1 = 0.5*minFocus; 2 = 0.85*minFocus
    private final float[] zoomSteps = {1.0f, 1.5f, 2.0f};
    private final Matrix transformInverse = new Matrix();
    private final Object transformLock = new Object();
    private long previewFailCount = 0;
    private volatile String lastShotZoomTag = "1.0";

    private final Runnable fpsTick = new Runnable() {
        @Override public void run() {
            if (!active || specialTestMode) return;
            long now = framesDone.get();
            previewFps = (int) (now - lastCount);
            lastCount = now;
            String s;
            if (torchPausedPreview) {
                s = "手电筒开（预览暂停） · 已拍 " + shotCount + " 张";
            } else if (cameraDevice != null) {
                s = previewFps + " fps · " + previewSize.getWidth() + "×" + previewSize.getHeight()
                        + " · " + zoomTag() + "x · 已拍 " + shotCount + " 张";
            } else {
                s = "正在启动相机...";
            }
            statusText.setText(s);
            statusText.setContentDescription("live_fps_" + previewFps + "_shots_" + shotCount
                    + "_w_" + previewSize.getWidth() + "_h_" + previewSize.getHeight()
                    + "_zoom_" + zoomTag());
            uiHandler.postDelayed(this, 1000);
        }
    };

    private String zoomTag() {
        return String.format(Locale.US, "%.1f", zoomFactor);
    }

    private boolean zoomAvailable() {
        return zoomHwSupported && zoomKeySupported;
    }

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);

        computeSizes();

        FrameLayout root = new FrameLayout(this);
        root.setLayoutParams(new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        root.setBackgroundColor(Color.BLACK);

        textureView = new TextureView(this);
        FrameLayout.LayoutParams svLp = new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT, Gravity.CENTER);
        svLp.setMargins(0, 96, 0, 300);
        textureView.setLayoutParams(svLp);
        root.addView(textureView);

        statusText = new TextView(this);
        statusText.setTextColor(Color.WHITE);
        statusText.setTextSize(15);
        statusText.setBackgroundColor(0x88000000);
        statusText.setPadding(24, 16, 24, 16);
        statusText.setSingleLine(true);
        statusText.setEllipsize(android.text.TextUtils.TruncateAt.END);
        statusText.setText("正在启动实时预览...");
        FrameLayout.LayoutParams tvLp = new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        tvLp.gravity = Gravity.TOP | Gravity.LEFT;
        tvLp.topMargin = 24;
        tvLp.leftMargin = 20;
        statusText.setLayoutParams(tvLp);
        root.addView(statusText);

        LinearLayout bar = new LinearLayout(this);
        bar.setOrientation(LinearLayout.VERTICAL);
        bar.setGravity(Gravity.CENTER);
        bar.setPadding(8, 8, 8, 8);
        bar.setBackgroundColor(0xaa151515);
        FrameLayout.LayoutParams barLp = new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        barLp.gravity = Gravity.BOTTOM | Gravity.CENTER_HORIZONTAL;
        barLp.bottomMargin = 56;
        bar.setLayoutParams(barLp);

        LinearLayout row1 = new LinearLayout(this);
        row1.setOrientation(LinearLayout.HORIZONTAL);
        row1.setGravity(Gravity.CENTER);
        LinearLayout row2 = new LinearLayout(this);
        row2.setOrientation(LinearLayout.HORIZONTAL);
        row2.setGravity(Gravity.CENTER);

        shutterBtn = makeBtn("拍照");
        shutterBtn.setContentDescription("btn_shutter");
        torchBtn = makeBtn("手电筒");
        torchBtn.setContentDescription("btn_torch");
        flashBtn = makeBtn("闪光灯:关");
        flashBtn.setContentDescription("btn_flash");
        zoomBtn = makeBtn("变焦 1.0x");
        zoomBtn.setContentDescription("btn_zoom");
        vibBtn = makeBtn("振动");
        vibBtn.setContentDescription("btn_vib");
        resBtn = makeBtn("切分辨率");
        resBtn.setContentDescription("btn_res");
        focusBtn = makeBtn("对焦:自动");
        focusBtn.setContentDescription("btn_focus");
        row1.addView(shutterBtn);
        row1.addView(torchBtn);
        row1.addView(flashBtn);
        row2.addView(zoomBtn);
        row2.addView(resBtn);
        row2.addView(vibBtn);
        row2.addView(focusBtn);
        if (cameraIds != null && cameraIds.length > 1) {
            switchBtn = makeBtn("切镜头");
            switchBtn.setContentDescription("btn_switch_camera");
            switchBtn.setOnClickListener(v -> switchCameraFromUi());
            row2.addView(switchBtn);
        }
        bar.addView(row1);
        bar.addView(row2);
        root.addView(bar);

        TextView hint = new TextView(this);
        hint.setText("闪光灯拍照 · 点按测光 · 无录音权限");
        hint.setTextColor(0xffcccccc);
        hint.setTextSize(12);
        hint.setGravity(Gravity.CENTER);
        FrameLayout.LayoutParams hLp = new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        hLp.gravity = Gravity.BOTTOM | Gravity.CENTER_HORIZONTAL;
        float density = getResources().getDisplayMetrics().density;
        hLp.leftMargin = Math.round(16 * density);
        hLp.rightMargin = Math.round(16 * density);
        hLp.bottomMargin = 8;
        hint.setLayoutParams(hLp);
        root.addView(hint);

        setContentView(root);

        updateFlashUi();
        updateZoomUi();
        updateFocusUi();

        shutterBtn.setOnClickListener(v -> takePhoto());
        torchBtn.setOnClickListener(v -> toggleTorchFromUi());
        flashBtn.setOnClickListener(v -> toggleFlashFromUi());
        zoomBtn.setOnClickListener(v -> cycleZoomFromUi());
        focusBtn.setOnClickListener(v -> cycleFocusFromUi());
        vibBtn.setOnClickListener(v -> buzzFromUi());
        resBtn.setOnClickListener(v -> toggleResolutionFromUi());
        textureView.setOnTouchListener(new View.OnTouchListener() {
            private float downX, downY;
            private long downT;
            @Override public boolean onTouch(View v, MotionEvent ev) {
                switch (ev.getActionMasked()) {
                    case MotionEvent.ACTION_DOWN:
                        downX = ev.getX();
                        downY = ev.getY();
                        downT = SystemClock.uptimeMillis();
                        break;
                    case MotionEvent.ACTION_UP:
                        float dx = ev.getX() - downX;
                        float dy = ev.getY() - downY;
                        if (Math.hypot(dx, dy) < 30f && SystemClock.uptimeMillis() - downT < 700L) {
                            onPreviewTap(ev.getX(), ev.getY(), v.getWidth(), v.getHeight());
                        }
                        break;
                    default:
                        break;
                }
                return true;
            }
        });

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
                cm.setTorchMode(cameraId, tExtra == 1);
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

        textureView.setSurfaceTextureListener(new TextureView.SurfaceTextureListener() {
            @Override public void onSurfaceTextureAvailable(SurfaceTexture st, int w, int h) {
                st.setDefaultBufferSize(previewSize.getWidth(), previewSize.getHeight());
                if (previewSurface != null) { try { previewSurface.release(); } catch (Exception ignored) {} }
                previewSurface = new Surface(st);
                configureTransform(w, h);
                tryStartCamera();
            }
            @Override public void onSurfaceTextureSizeChanged(SurfaceTexture st, int w, int h) {
                configureTransform(w, h);
            }
            @Override public boolean onSurfaceTextureDestroyed(SurfaceTexture st) {
                closeCamera();
                if (previewSurface != null) { try { previewSurface.release(); } catch (Exception ignored) {} previewSurface = null; }
                return true;
            }
            @Override public void onSurfaceTextureUpdated(SurfaceTexture st) {}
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
        b.setTextSize(13);
        b.setTextColor(Color.WHITE);
        b.setBackgroundColor(0xff2b5aa0);
        b.setPadding(12, 10, 12, 10);
        b.setSingleLine(true);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.leftMargin = 4;
        lp.rightMargin = 4;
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
            String[] ids = cm.getCameraIdList();
            if (ids != null && ids.length > 0) cameraIds = ids;
            if (!cameraIndexInitialized) {
                // Default to the rear camera regardless of libcamera camera ID ordering.
                int backIdx = 0;
                for (int i = 0; i < cameraIds.length; i++) {
                    try {
                        CameraCharacteristics c = cm.getCameraCharacteristics(cameraIds[i]);
                        Integer lf = c.get(CameraCharacteristics.LENS_FACING);
                        if (lf != null && lf == CameraCharacteristics.LENS_FACING_BACK) { backIdx = i; break; }
                    } catch (Exception ignored) {}
                }
                cameraIdIndex = backIdx;
                cameraIndexInitialized = true;
            }
            if (cameraIdIndex < 0 || cameraIdIndex >= cameraIds.length) cameraIdIndex = 0;
            cameraId = cameraIds[cameraIdIndex];
            Log.i(TAG, "CAMERA_IDS ids=" + Arrays.toString(cameraIds) + " count=" + cameraIds.length
                    + " selected=" + cameraId);
            loadCameraInfo(cm, cameraId);
        } catch (Exception e) {
            Log.e(TAG, "computeSizes error", e);
        }
    }

    private void loadCameraInfo(CameraManager cm, String id) throws CameraAccessException {
        CameraCharacteristics ch = cm.getCameraCharacteristics(id);
        sensorOrientation = 90;
        lensFacing = CameraCharacteristics.LENS_FACING_BACK;
        Integer so = ch.get(CameraCharacteristics.SENSOR_ORIENTATION);
        if (so != null) sensorOrientation = so;
        Integer lf = ch.get(CameraCharacteristics.LENS_FACING);
        if (lf != null) lensFacing = lf;
        Log.i(TAG, "CAMERA_META_INFO sensorOrientation=" + sensorOrientation + " lensFacing=" + lensFacing);
        maxNativeSize = new Size(2096, 1560);
        previewSize = new Size(1280, 960);
        useNativeRes = false;
        StreamConfigurationMap map = ch.get(CameraCharacteristics.SCALER_STREAM_CONFIGURATION_MAP);
        if (map != null) {
            Size[] js = map.getOutputSizes(ImageFormat.JPEG);
            if (js != null && js.length > 0) {
                Size best = js[0];
                for (Size s : js) {
                    if ((long) s.getWidth() * s.getHeight() > (long) best.getWidth() * best.getHeight()) best = s;
                }
                maxNativeSize = best;
                boolean found1280 = false;
                for (Size s : js) if (s.getWidth() == 1280 && s.getHeight() == 960) found1280 = true;
                previewSize = found1280 ? new Size(1280, 960) : maxNativeSize;
                Log.i(TAG, "JPEG_SIZES count=" + js.length + " maxNative=" + maxNativeSize.getWidth() + "x" + maxNativeSize.getHeight()
                        + " preview=" + previewSize.getWidth() + "x" + previewSize.getHeight());
            }
        }
        loadCapabilities(ch);
    }

    private void loadCapabilities(CameraCharacteristics ch) {
        Boolean fl = ch.get(CameraCharacteristics.FLASH_INFO_AVAILABLE);
        flashHwAvailable = fl != null && fl.booleanValue();
        int[] aeModes = ch.get(CameraCharacteristics.CONTROL_AE_AVAILABLE_MODES);
        aeAlwaysFlashSupported = false;
        aeHasAutoFlashModes = false;
        if (aeModes != null) {
            for (int m : aeModes) {
                if (m == CaptureRequest.CONTROL_AE_MODE_ON_ALWAYS_FLASH) aeAlwaysFlashSupported = true;
                if (m == CaptureRequest.CONTROL_AE_MODE_ON_AUTO_FLASH
                        || m == CaptureRequest.CONTROL_AE_MODE_ON_ALWAYS_FLASH
                        || m == CaptureRequest.CONTROL_AE_MODE_ON_AUTO_FLASH_REDEYE) aeHasAutoFlashModes = true;
            }
        }
        int[] afModes = ch.get(CameraCharacteristics.CONTROL_AF_AVAILABLE_MODES);
        boolean afAuto = false;
        boolean afManual = false;
        if (afModes != null) {
            for (int m : afModes) {
                if (m == CaptureRequest.CONTROL_AF_MODE_AUTO) { afAuto = true; afAutoTriggerSupported = true; }
                if (m == CaptureRequest.CONTROL_AF_MODE_CONTINUOUS_PICTURE) afAuto = true;
                if (m == CaptureRequest.CONTROL_AF_MODE_OFF) afManual = true;
            }
        } else {
            afAutoTriggerSupported = false;
        }
        Integer maxAe = ch.get(CameraCharacteristics.CONTROL_MAX_REGIONS_AE);
        Integer maxAf = ch.get(CameraCharacteristics.CONTROL_MAX_REGIONS_AF);
        int maxAeN = maxAe != null ? maxAe.intValue() : 0;
        int maxAfN = maxAf != null ? maxAf.intValue() : 0;
        aeRegionsSupported = maxAeN > 0;
        afRegionsSupported = maxAfN > 0 && afAuto;
        Float minFocus = ch.get(CameraCharacteristics.LENS_INFO_MINIMUM_FOCUS_DISTANCE);
        minFocusDistance = minFocus != null ? minFocus.floatValue() : 0f;
        focusHwSupported = minFocusDistance > 0.0001f;
        manualFocusHwSupported = afManual;
        focusStepIndex = -1;
        Float mz = ch.get(CameraCharacteristics.SCALER_AVAILABLE_MAX_DIGITAL_ZOOM);
        maxDigitalZoom = mz != null ? mz.floatValue() : 1.0f;
        activeArray = ch.get(CameraCharacteristics.SENSOR_INFO_ACTIVE_ARRAY_SIZE);
        zoomHwSupported = maxDigitalZoom > 1.0001f && activeArray != null && activeArray.width() > 0 && activeArray.height() > 0;
        zoomKeySupported = true;
        aePrecaptureSupported = flashHwAvailable && aeHasAutoFlashModes;
        Log.i(TAG, String.format(Locale.US,
                "CAMERA_CAPS flash_hw=%s ae_modes=%s ae_always_flash=%s ae_auto_flash_modes=%s af_modes=%s "
                        + "af_auto_trigger=%s max_ae_regions=%d max_af_regions=%d ae_regions_ok=%s af_regions_ok=%s "
                        + "min_focus=%.2f SCALER_MAX_ZOOM=%.2f active=%s ae_precapture_supported=%s focus_hw=%s manual_focus_ok=%s",
                flashHwAvailable, Arrays.toString(aeModes), aeAlwaysFlashSupported, aeHasAutoFlashModes,
                Arrays.toString(afModes), afAutoTriggerSupported, maxAeN, maxAfN, aeRegionsSupported, afRegionsSupported,
                minFocus != null ? minFocus.floatValue() : -1f, maxDigitalZoom,
                activeArray != null ? activeArray.toShortString() : "null", aePrecaptureSupported,
                focusHwSupported, manualFocusHwSupported));
    }

    @Override protected void onResume() {
        super.onResume();
        active = true;
        lastCount = framesDone.get();
        uiHandler.removeCallbacks(fpsTick);
        uiHandler.postDelayed(fpsTick, 1000);
        if (textureView != null && textureView.isAvailable()) {
            SurfaceTexture st = textureView.getSurfaceTexture();
            if (previewSurface == null && st != null) previewSurface = new Surface(st);
            if (st != null) st.setDefaultBufferSize(previewSize.getWidth(), previewSize.getHeight());
            configureTransform(textureView.getWidth(), textureView.getHeight());
        }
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
        Surface s = previewSurface;
        if (s == null || !s.isValid()) return;
        configureTransform(textureView.getWidth(), textureView.getHeight());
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
            cm.openCamera(cameraId, new CameraDevice.StateCallback() {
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

    private void applyCommonPreviewSettings(CaptureRequest.Builder rb) {
        rb.set(CaptureRequest.CONTROL_AE_TARGET_FPS_RANGE, new Range<Integer>(30, 30));
        rb.set(CaptureRequest.CONTROL_MODE, CaptureRequest.CONTROL_MODE_AUTO);
        rb.set(CaptureRequest.JPEG_ORIENTATION, computeJpegOrientation());
        try {
            rb.set(CaptureRequest.FLASH_MODE, CaptureRequest.FLASH_MODE_OFF);
        } catch (IllegalArgumentException e) {
            flashKeySupported = false;
            Log.i(TAG, "FEATURE_UNSUPPORTED reason=flash_mode_preview " + e.getMessage());
        }
        applyZoomToBuilder(rb);
        applyFocusSettings(rb);
    }

    private boolean applyZoomToBuilder(CaptureRequest.Builder rb) {
        if (!zoomAvailable() || zoomFactor <= 1.0001f) return false;
        Rect base = activeArray;
        if (base == null || base.width() <= 0 || base.height() <= 0) return false;
        float z = zoomFactor;
        int cw = Math.max(1, Math.round(base.width() / z));
        int ch = Math.max(1, Math.round(base.height() / z));
        int left = base.left + (base.width() - cw) / 2;
        int top = base.top + (base.height() - ch) / 2;
        Rect crop = new Rect(left, top, left + cw, top + ch);
        try {
            rb.set(CaptureRequest.SCALER_CROP_REGION, crop);
            return true;
        } catch (IllegalArgumentException e) {
            zoomKeySupported = false;
            Log.i(TAG, "FEATURE_UNSUPPORTED reason=scaler_crop_region " + e.getMessage());
            return false;
        }
    }

    private CaptureRequest buildPreviewRequest(CameraDevice device, Surface surface) throws CameraAccessException {
        CaptureRequest.Builder rb = device.createCaptureRequest(CameraDevice.TEMPLATE_PREVIEW);
        applyCommonPreviewSettings(rb);
        rb.addTarget(surface);
        return rb.build();
    }

    private CameraCaptureSession.CaptureCallback makePreviewCallback() {
        return new CameraCaptureSession.CaptureCallback() {
            @Override public void onCaptureCompleted(CameraCaptureSession s, CaptureRequest r, TotalCaptureResult result) {
                long fc = framesDone.incrementAndGet();
                if (fc % 30 == 15 || fc <= 4) {
                    try {
                        android.hardware.camera2.params.RggbChannelVector cg = result.get(CaptureResult.COLOR_CORRECTION_GAINS);
                        Long exp = result.get(CaptureResult.SENSOR_EXPOSURE_TIME);
                        Integer iso = result.get(CaptureResult.SENSOR_SENSITIVITY);
                        Integer aes = result.get(CaptureResult.CONTROL_AE_STATE);
                        float gr = cg != null ? cg.getRed() : 0f;
                        float gb = cg != null ? cg.getBlue() : 0f;
                        Long fdur = result.get(CaptureResult.SENSOR_FRAME_DURATION);
                        Log.i(TAG, String.format(Locale.US,
                            "A3_META f=%d awb_r=%.4f awb_b=%.4f exp_ns=%d iso=%d fdur_ns=%d ae_state=%s",
                            fc, gr, gb,
                            exp != null ? exp : -1L, iso != null ? iso : -1,
                            fdur != null ? fdur : -1L, String.valueOf(aes)));
                    } catch (Exception ignored) {}
                }
            }
            @Override public void onCaptureFailed(CameraCaptureSession s, CaptureRequest r, CaptureFailure failure) {
                long n = ++previewFailCount;
                if (n <= 5 || n % 60 == 0 || zoomFactor > 1.0f) {
                    Log.e(TAG, "PREVIEW_CAPTURE_FAILED n=" + n + " reason=" + failure.getReason()
                            + " zoom=" + zoomTag() + " flash_on=" + flashOn);
                }
            }
            @Override public void onCaptureSequenceAborted(CameraCaptureSession s, int sequenceId) {
                Log.w(TAG, "PREVIEW_SEQUENCE_ABORTED seq=" + sequenceId + " zoom=" + zoomTag());
            }
        };
    }

    private boolean startRepeating(CameraDevice device, Surface surface, CameraCaptureSession session, boolean allowZoomFallback) {
        try {
            CaptureRequest req = buildPreviewRequest(device, surface);
            session.setRepeatingRequest(req, makePreviewCallback(), cameraHandler);
            return true;
        } catch (IllegalArgumentException e) {
            Log.i(TAG, "FEATURE_UNSUPPORTED reason=preview_request_rejected " + e.getMessage());
            if (allowZoomFallback && zoomFactor > 1.0001f) {
                zoomKeySupported = false;
                zoomFactor = 1.0f;
                Log.i(TAG, "ZOOM_FALLBACK factor_reset=1.0 reason=setRepeatingRequest_rejected");
                uiHandler.post(this::updateZoomUi);
                return startRepeating(device, surface, session, false);
            }
        } catch (CameraAccessException e) {
            Log.e(TAG, "setRepeatingRequest failed", e);
        } catch (Exception e) {
            Log.e(TAG, "setRepeatingRequest exception", e);
        }
        return false;
    }

    private void createSession(final CameraDevice device, final int gen) {
        try {
            if (jpegReader != null) { try { jpegReader.close(); } catch (Exception ignored) {} }
            jpegReader = ImageReader.newInstance(previewSize.getWidth(), previewSize.getHeight(), ImageFormat.JPEG, 4);
            jpegInFlight = false;
            jpegReader.setOnImageAvailableListener(reader -> handleJpegImage(), cameraHandler);

            final Surface surface = previewSurface;
            if (surface == null || !surface.isValid()) {
                Log.e(TAG, "createSession no preview surface");
                return;
            }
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
                    if (startRepeating(device, surface, session, true)) {
                        Log.i(TAG, "PREVIEW_SESSION_OK " + previewSize.getWidth() + "x" + previewSize.getHeight()
                                + " zoom=" + zoomTag());
                    } else {
                        Log.e(TAG, "PREVIEW_REPEATING_START_FAILED " + previewSize.getWidth() + "x" + previewSize.getHeight());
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
        final boolean wantFlash = flashOn && flashHwAvailable;
        final String shotZoom = zoomTag();
        lastShotZoomTag = shotZoom;
        final Handler h = cameraHandler;
        if (h == null) { jpegInFlight = false; return; }
        h.post(() -> {
            try {
                CaptureRequest.Builder sb = cameraDevice.createCaptureRequest(CameraDevice.TEMPLATE_STILL_CAPTURE);
                sb.addTarget(jpegReader.getSurface());
                sb.set(CaptureRequest.CONTROL_MODE, CaptureRequest.CONTROL_MODE_AUTO);
                sb.set(CaptureRequest.JPEG_ORIENTATION, computeJpegOrientation());
                sb.set(CaptureRequest.JPEG_QUALITY, (byte) 92);
                boolean flashApplied = false;
                boolean aeAlwaysApplied = false;
                try {
                    sb.set(CaptureRequest.FLASH_MODE, wantFlash ? CaptureRequest.FLASH_MODE_SINGLE : CaptureRequest.FLASH_MODE_OFF);
                    flashApplied = wantFlash;
                    if (wantFlash && aeAlwaysFlashSupported) {
                        try {
                            sb.set(CaptureRequest.CONTROL_AE_MODE, CaptureRequest.CONTROL_AE_MODE_ON_ALWAYS_FLASH);
                            aeAlwaysApplied = true;
                        } catch (IllegalArgumentException e) {
                            Log.i(TAG, "FEATURE_UNSUPPORTED reason=ae_mode_on_always_flash " + e.getMessage());
                        }
                    } else if (wantFlash) {
                        Log.i(TAG, "FLASH_AE_MODE_NOTE on_always_flash_not_in_modes");
                    }
                } catch (IllegalArgumentException e) {
                    flashKeySupported = false;
                    Log.i(TAG, "FEATURE_UNSUPPORTED reason=flash_mode_still " + e.getMessage());
                    if (wantFlash) {
                        flashOn = false;
                        uiHandler.post(this::updateFlashUi);
                    }
                }
                applyFocusSettings(sb);
                boolean cropApplied = false;
                if (zoomFactor > 1.0001f && zoomAvailable()) {
                    cropApplied = applyZoomToBuilder(sb);
                    if (!cropApplied && !zoomAvailable()) {
                        zoomFactor = 1.0f;
                        uiHandler.post(this::updateZoomUi);
                    }
                }
                long pf = framesDone.get();
                final boolean fApplied = flashApplied;
                final boolean aeApplied = aeAlwaysApplied;
                final boolean cApplied = cropApplied;
                Log.i(TAG, "SHUTTER_CAPTURE_START prevFrames=" + pf + " flash=" + fApplied + " ae_always_flash=" + aeApplied
                        + " zoom=" + shotZoom + " crop_key=" + cApplied);
                captureSession.capture(sb.build(), new CameraCaptureSession.CaptureCallback() {
                    @Override public void onCaptureCompleted(CameraCaptureSession s, CaptureRequest r, TotalCaptureResult result) {
                        Log.i(TAG, "SHUTTER_CAPTURE_COMPLETED flash=" + fApplied + " ae_always_flash=" + aeApplied
                                + " zoom=" + shotZoom + " crop_key=" + cApplied);
                    }
                    @Override public void onCaptureFailed(CameraCaptureSession s, CaptureRequest r, CaptureFailure failure) {
                        jpegInFlight = false;
                        Log.e(TAG, "SHUTTER_CAPTURE_FAILED reason=" + failure.getReason()
                                + " flash=" + fApplied + " zoom=" + shotZoom + " crop_key=" + cApplied);
                    }
                    @Override public void onCaptureSequenceAborted(CameraCaptureSession s, int sequenceId) {
                        jpegInFlight = false;
                        Log.e(TAG, "SHUTTER_CAPTURE_ABORTED seq=" + sequenceId + " flash=" + fApplied + " zoom=" + shotZoom);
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
            int exifTag = -1;
            double exifFnum = Double.NaN;
            double exifFocal = Double.NaN;
            try {
                ExifInterface ex = new ExifInterface(new ByteArrayInputStream(j));
                exifTag = ex.getAttributeInt(ExifInterface.TAG_ORIENTATION, -1);
                try { exifFnum = ex.getAttributeDouble(ExifInterface.TAG_F_NUMBER, Double.NaN); } catch (Exception ignored) {}
                try { exifFocal = ex.getAttributeDouble(ExifInterface.TAG_FOCAL_LENGTH, Double.NaN); } catch (Exception ignored) {}
            } catch (Exception ignored) {}
            lastExifTag = exifTag;
            final String shotZoom = lastShotZoomTag;
            Log.i(TAG, String.format(Locale.US, "SHUTTER_JPEG_OK n=%d bytes=%d valid=%s dims=%dx%d savedToDisk=0 zoom=%s",
                    shotCount, j.length, ok, opts.outWidth, opts.outHeight, shotZoom));
            Log.i(TAG, String.format(Locale.US, "SHUTTER_EXIF_ORI tag=%d sensorOri=%d fnum=%.4f focal=%.4f",
                    exifTag, sensorOrientation, exifFnum, exifFocal));
            final String txt = (ok ? "已拍摄 " + shotCount + " 张 · " + opts.outWidth + "×" + opts.outHeight + " · " + kb + " KB" : "拍摄编码异常")
                    + " · " + shotZoom + "x";
            final int exTagF = exifTag;
            uiHandler.post(() -> {
                statusText.setText(txt);
                statusText.setContentDescription("last_shot_ok_" + ok + "_shots_" + shotCount + "_bytes_" + j.length + "_dims_" + opts.outWidth + "x" + opts.outHeight + "_exif_" + exTagF + "_zoom_" + shotZoom);
            });
        } catch (Exception e) {
            Log.e(TAG, "handleJpegImage error", e);
        } finally {
            if (img != null) try { img.close(); } catch (Exception ignored) {}
            jpegInFlight = false;
        }
    }

    // ---------------- 4.19 alignment controls ----------------

    private float focusDiopterFor(int idx) {
        if (idx == 1) return 0.5f * minFocusDistance;
        if (idx == 2) return 0.85f * minFocusDistance;
        return 0f;
    }

    private String focusDiopterTag(int idx) {
        return String.format(Locale.US, "%.4f", focusDiopterFor(idx));
    }

    private void applyFocusSettings(CaptureRequest.Builder rb) {
        int idx = focusStepIndex;
        if (idx < 0 || !focusHwSupported || !manualFocusHwSupported) return;
        try {
            rb.set(CaptureRequest.CONTROL_AF_MODE, CaptureRequest.CONTROL_AF_MODE_OFF);
            rb.set(CaptureRequest.LENS_FOCUS_DISTANCE, focusDiopterFor(idx));
        } catch (IllegalArgumentException e) {
            focusStepIndex = -1;
            Log.i(TAG, "FEATURE_UNSUPPORTED reason=focus_distance " + e.getMessage());
            Log.i(TAG, "FOCUS_FALLBACK reason=key_rejected step=" + idx + " restore=auto");
            uiHandler.post(this::updateFocusUi);
        }
    }

    private void updateFocusUi() {
        if (focusBtn == null) return;
        boolean show = focusHwSupported;
        focusBtn.setVisibility(show ? View.VISIBLE : View.GONE);
        focusBtn.setEnabled(show);
        if (!show) return;
        int idx = focusStepIndex;
        if (idx < 0) focusBtn.setText("对焦:默认");
        else if (idx == 0) focusBtn.setText("对焦:∞");
        else focusBtn.setText(String.format(Locale.US, "对焦:%.2fD", focusDiopterFor(idx)));
    }

    private int nextFocusIndex() {
        int idx = focusStepIndex;
        if (idx < 0) return 0;
        if (idx >= 2) return -1;
        return idx + 1;
    }

    private void cycleFocusFromUi() {
        uiHandler.post(() -> {
            if (!focusHwSupported) {
                Log.i(TAG, "FEATURE_UNSUPPORTED reason=lens_info_minimum_focus_distance min_focus=" + minFocusDistance);
                return;
            }
            if (!manualFocusHwSupported) {
                Log.i(TAG, "FEATURE_UNSUPPORTED reason=af_mode_off_or_manual_unsupported");
                Log.i(TAG, "FOCUS_FALLBACK reason=manual_mode_unsupported restore=auto");
                return;
            }
            int next = nextFocusIndex();
            focusStepIndex = next;
            updateFocusUi();
            Log.i(TAG, "UI_FOCUS_CLICK step=" + next + " diopter=" + (next < 0 ? "auto" : focusDiopterTag(next))
                    + " min_focus=" + minFocusDistance);
            Handler h = cameraHandler;
            if (h != null) h.post(this::reapplyFocusToPreview);
        });
    }

    private void reapplyFocusToPreview() {
        CameraDevice d = cameraDevice;
        CameraCaptureSession s = captureSession;
        Surface ps = previewSurface;
        if (d == null || s == null || ps == null || !ps.isValid()) return;
        final int requested = focusStepIndex;
        try {
            CaptureRequest req = buildPreviewRequest(d, ps);
            s.setRepeatingRequest(req, makePreviewCallback(), cameraHandler);
            if (requested >= 0 && focusStepIndex < 0) {
                Log.i(TAG, "FOCUS_FALLBACK reason=key_rejected step=" + requested + " restore=auto");
                Log.i(TAG, "FOCUS_RESTORED mode=auto");
            } else if (requested < 0) {
                Log.i(TAG, "FOCUS_APPLIED step=-1 diopter=auto");
            } else {
                Log.i(TAG, "FOCUS_APPLIED step=" + requested + " diopter=" + focusDiopterTag(requested));
            }
        } catch (IllegalArgumentException e) {
            Log.i(TAG, "FEATURE_UNSUPPORTED reason=focus_distance " + e.getMessage());
            Log.i(TAG, "FOCUS_FALLBACK reason=setRepeatingRequest_rejected step=" + requested + " restore=auto");
            focusStepIndex = -1;
            uiHandler.post(this::updateFocusUi);
            try {
                s.setRepeatingRequest(buildPreviewRequest(d, ps), makePreviewCallback(), cameraHandler);
                Log.i(TAG, "FOCUS_RESTORED mode=auto");
            } catch (Exception e2) {
                Log.e(TAG, "FOCUS_FALLBACK restore_failed", e2);
            }
        } catch (CameraAccessException e) {
            Log.e(TAG, "FOCUS_APPLY_FAILED", e);
        } catch (Exception e) {
            Log.e(TAG, "FOCUS_APPLY_EXC", e);
        }
    }

    private void updateFlashUi() {
        if (flashBtn == null) return;
        boolean hw = flashHwAvailable;
        boolean on = flashOn && hw;
        flashBtn.setText(!hw ? "闪光灯:无" : (on ? "闪光灯:开" : "闪光灯:关"));
        // Fixed content-desc (btn_flash) so UI automation never depends on toggle state.
    }

    private void toggleFlashFromUi() {
        uiHandler.post(() -> {
            if (!flashHwAvailable) {
                Log.i(TAG, "FEATURE_UNSUPPORTED reason=flash_info_available");
                statusText.setText("闪光灯硬件不可用");
                updateFlashUi();
                return;
            }
            flashOn = !flashOn;
            updateFlashUi();
            Log.i(TAG, "UI_FLASH_TOGGLE on=" + flashOn + " ae_always_flash=" + aeAlwaysFlashSupported
                    + " ae_auto_flash_modes=" + aeHasAutoFlashModes + " flash_key_supported=" + flashKeySupported);
        });
    }

    private void updateZoomUi() {
        if (zoomBtn == null) return;
        String z = zoomTag();
        zoomBtn.setText("变焦 " + z + "x");
    }

    private float nextZoomFactor() {
        float cur = zoomFactor;
        for (float z : zoomSteps) {
            if (z > cur + 0.01f && z <= maxDigitalZoom + 0.01f) return z;
        }
        return 1.0f;
    }

    private void cycleZoomFromUi() {
        uiHandler.post(() -> {
            if (!zoomAvailable()) {
                Log.i(TAG, "FEATURE_UNSUPPORTED reason=scaler_max_zoom value=" + maxDigitalZoom + " hw=" + zoomHwSupported + " key=" + zoomKeySupported);
                statusText.setText("当前相机不支持变焦 (max " + String.format(Locale.US, "%.1f", maxDigitalZoom) + "x)");
                return;
            }
            float next = nextZoomFactor();
            zoomFactor = next;
            updateZoomUi();
            Log.i(TAG, "UI_ZOOM_CLICK factor=" + zoomTag() + " max=" + maxDigitalZoom);
            Handler h = cameraHandler;
            if (h != null) h.post(this::reapplyZoomToPreview);
        });
    }

    private void reapplyZoomToPreview() {
        CameraDevice d = cameraDevice;
        CameraCaptureSession s = captureSession;
        Surface ps = previewSurface;
        if (d == null || s == null || ps == null || !ps.isValid()) return;
        boolean wantCrop = zoomFactor > 1.0001f && zoomAvailable();
        try {
            CaptureRequest req = buildPreviewRequest(d, ps);
            s.setRepeatingRequest(req, makePreviewCallback(), cameraHandler);
            Log.i(TAG, "ZOOM_APPLIED factor=" + zoomTag() + " crop_key=" + wantCrop);
        } catch (IllegalArgumentException e) {
            Log.i(TAG, "FEATURE_UNSUPPORTED reason=scaler_crop_region " + e.getMessage());
            zoomKeySupported = false;
            zoomFactor = 1.0f;
            uiHandler.post(this::updateZoomUi);
            try {
                s.setRepeatingRequest(buildPreviewRequest(d, ps), makePreviewCallback(), cameraHandler);
                Log.i(TAG, "ZOOM_FALLBACK preview_restored_no_crop factor=1.0");
            } catch (Exception e2) {
                Log.e(TAG, "ZOOM_FALLBACK restore_failed", e2);
            }
        } catch (CameraAccessException e) {
            Log.e(TAG, "ZOOM_APPLY_FAILED", e);
        } catch (Exception e) {
            Log.e(TAG, "ZOOM_APPLY_EXC", e);
        }
    }

    private void onPreviewTap(float x, float y, int viewW, int viewH) {
        if (viewW <= 0 || viewH <= 0) return;
        Rect active = activeArray;
        if (active == null || active.width() <= 0 || active.height() <= 0) {
            Log.i(TAG, "TOUCH_AE_FALLBACK reason=no_active_array");
            return;
        }
        float[] pt = new float[]{x, y};
        synchronized (transformLock) {
            transformInverse.mapPoints(pt);
        }
        float fx = clamp01(pt[0] / previewSize.getWidth());
        float fy = clamp01(pt[1] / previewSize.getHeight());
        int ax = active.left + Math.round(fx * active.width());
        int ay = active.top + Math.round(fy * active.height());
        int mw = Math.max(1, active.width() / 10);
        int mh = Math.max(1, active.height() / 10);
        int l = clampInt(ax - mw / 2, active.left, active.right - mw);
        int t = clampInt(ay - mh / 2, active.top, active.bottom - mh);
        MeteringRectangle mr = new MeteringRectangle(l, t, mw, mh, 1000);
        Log.i(TAG, String.format(Locale.US, "TOUCH_AE_TAP x=%.1f y=%.1f view=%dx%d fx=%.3f fy=%.3f rect=%s",
                x, y, viewW, viewH, fx, fy, mr.getRect().toShortString()));
        Handler h = cameraHandler;
        if (h == null) {
            Log.i(TAG, "TOUCH_AE_FALLBACK reason=no_camera_handler");
            return;
        }
        h.post(() -> submitTouchAeRequest(mr));
    }

    private void restoreRepeatingAfterTouch(AtomicBoolean restored) {
        if (!restored.compareAndSet(false, true)) return;
        CameraDevice d = cameraDevice;
        CameraCaptureSession s = captureSession;
        Surface ps = previewSurface;
        if (d == null || s == null || ps == null || !ps.isValid()) return;
        try {
            s.setRepeatingRequest(buildPreviewRequest(d, ps), makePreviewCallback(), cameraHandler);
            Log.i(TAG, "TOUCH_AE_RESTORED zoom=" + zoomTag());
        } catch (Exception e) {
            Log.e(TAG, "TOUCH_AE_RESTORE_FAILED", e);
        }
    }

    private void submitTouchAeRequest(MeteringRectangle mr) {
        CameraDevice d = cameraDevice;
        CameraCaptureSession s = captureSession;
        Surface ps = previewSurface;
        final Handler h = cameraHandler;
        if (d == null || s == null || ps == null || h == null || !ps.isValid()) {
            Log.i(TAG, "TOUCH_AE_FALLBACK reason=no_session");
            return;
        }
        if (!aeRegionsSupported) {
            Log.i(TAG, "FEATURE_UNSUPPORTED reason=ae_regions max_ae_regions=0");
            Log.i(TAG, "TOUCH_AE_FALLBACK reason=ae_regions_unsupported");
            return;
        }
        final AtomicBoolean restored = new AtomicBoolean(false);
        try {
            CaptureRequest.Builder tb = d.createCaptureRequest(CameraDevice.TEMPLATE_PREVIEW);
            applyCommonPreviewSettings(tb);
            tb.addTarget(ps);
            tb.set(CaptureRequest.CONTROL_AE_REGIONS, new MeteringRectangle[]{mr});
            boolean afSet = false;
            if (afRegionsSupported && focusStepIndex < 0) {
                try {
                    tb.set(CaptureRequest.CONTROL_AF_REGIONS, new MeteringRectangle[]{mr});
                    afSet = true;
                    if (afAutoTriggerSupported) {
                        tb.set(CaptureRequest.CONTROL_AF_TRIGGER, CaptureRequest.CONTROL_AF_TRIGGER_START);
                    }
                } catch (IllegalArgumentException e) {
                    Log.i(TAG, "FEATURE_UNSUPPORTED reason=af_regions " + e.getMessage());
                }
            }
            boolean precap = false;
            if (aePrecaptureSupported) {
                try {
                    tb.set(CaptureRequest.CONTROL_AE_PRECAPTURE_TRIGGER, CaptureRequest.CONTROL_AE_PRECAPTURE_TRIGGER_START);
                    precap = true;
                } catch (IllegalArgumentException e) {
                    aePrecaptureSupported = false;
                    Log.i(TAG, "FEATURE_UNSUPPORTED reason=ae_precapture_trigger " + e.getMessage());
                }
            }
            final boolean precapF = precap;
            final boolean afSetF = afSet;
            CaptureRequest req = tb.build();
            s.capture(req, new CameraCaptureSession.CaptureCallback() {
                @Override public void onCaptureCompleted(CameraCaptureSession cs, CaptureRequest r, TotalCaptureResult result) {
                    Log.i(TAG, "TOUCH_AE_REQUEST_DONE precapture=" + precapF);
                    restoreRepeatingAfterTouch(restored);
                }
                @Override public void onCaptureFailed(CameraCaptureSession cs, CaptureRequest r, CaptureFailure failure) {
                    Log.i(TAG, "TOUCH_AE_FALLBACK reason=on_capture_failed code=" + failure.getReason());
                    restoreRepeatingAfterTouch(restored);
                }
                @Override public void onCaptureSequenceAborted(CameraCaptureSession cs, int sequenceId) {
                    Log.i(TAG, "TOUCH_AE_FALLBACK reason=sequence_aborted seq=" + sequenceId);
                    restoreRepeatingAfterTouch(restored);
                }
            }, h);
            Log.i(TAG, "TOUCH_AE_REQUEST_SUBMITTED rect=" + mr.getRect().toShortString() + " precapture=" + precapF
                    + " af_regions=" + afSetF + " zoom=" + zoomTag());
            h.postDelayed(() -> {
                if (!restored.get()) {
                    Log.i(TAG, "TOUCH_AE_FALLBACK reason=callback_timeout");
                    restoreRepeatingAfterTouch(restored);
                }
            }, 1200L);
        } catch (Exception e) {
            Log.i(TAG, "TOUCH_AE_FALLBACK reason=exception " + e);
            restoreRepeatingAfterTouch(restored);
        }
    }

    private static float clamp01(float v) {
        return v < 0f ? 0f : (v > 1f ? 1f : v);
    }

    private static int clampInt(int v, int lo, int hi) {
        if (hi < lo) return lo;
        return v < lo ? lo : (v > hi ? hi : v);
    }

    private void switchCameraFromUi() {
        if (cameraIds == null || cameraIds.length <= 1) return;
        uiHandler.post(() -> {
            String oldId = cameraId;
            boolean wasTorch = uiTorchOn;
            closeCamera();
            torchPausedPreview = false;
            if (wasTorch) {
                try {
                    CameraManager cm = (CameraManager) getSystemService(CAMERA_SERVICE);
                    cm.setTorchMode(oldId, false);
                } catch (Exception ignored) {}
                uiTorchOn = false;
                torchBtn.setText("手电筒");
            }
            cameraIdIndex = (cameraIdIndex + 1) % cameraIds.length;
            cameraId = cameraIds[cameraIdIndex];
            zoomFactor = 1.0f;
            flashOn = false;
            focusStepIndex = -1;
            try {
                CameraManager cm = (CameraManager) getSystemService(CAMERA_SERVICE);
                loadCameraInfo(cm, cameraId);
            } catch (Exception e) {
                Log.e(TAG, "CAMERA_SWITCH_INFO_FAIL id=" + cameraId, e);
            }
            if (textureView.getSurfaceTexture() != null) {
                textureView.getSurfaceTexture().setDefaultBufferSize(previewSize.getWidth(), previewSize.getHeight());
            }
            configureTransform(textureView.getWidth(), textureView.getHeight());
            updateFlashUi();
            updateZoomUi();
            updateFocusUi();
            Log.i(TAG, "CAMERA_SWITCHED id=" + cameraId + " index=" + cameraIdIndex + " sensorOri=" + sensorOrientation + " lensFacing=" + lensFacing);
            uiHandler.postDelayed(() -> { if (active) tryStartCamera(); }, 400);
        });
    }

    private void toggleTorchFromUi() {
        uiHandler.post(() -> {
            if (uiTorchOn) {
                try {
                    CameraManager cm = (CameraManager) getSystemService(CAMERA_SERVICE);
                    cm.setTorchMode(cameraId, false);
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
                        cm.setTorchMode(cameraId, true);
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

    private int displayDegrees() {
        int r = getWindowManager().getDefaultDisplay().getRotation();
        if (r == Surface.ROTATION_90) return 90;
        if (r == Surface.ROTATION_180) return 180;
        if (r == Surface.ROTATION_270) return 270;
        return 0;
    }

    private int computeJpegOrientation() {
        // HAL SENSOR_ORIENTATION now reports CDD-correct values (back 90, front 270);
        // portrait-locked displayDegrees()==0, so EXIF orientation equals sensorOrientation.
        return (sensorOrientation + displayDegrees()) % 360;
    }

    private int cameraWindowTransform() {
        // Mirrors AOSP CameraUtils::getRotationTransform(staticInfo, MIRROR_MODE_AUTO, ...).
        // CameraDeviceClient applies this as native_window_set_buffers_transform on every preview
        // stream; SurfaceTexture sees mCurrentTransform without INVERSE_DISPLAY (0x08, stripped
        // in BufferQueueProducer). LayerDrawable then applies it inside layer->getTransform().
        final int FLIP_H = 1, FLIP_V = 2, ROT_90 = 4, ROT_180 = 3, ROT_270 = 7;
        int mirror = (lensFacing == CameraCharacteristics.LENS_FACING_FRONT) ? FLIP_H : 0;
        int orientation = sensorOrientation;
        if (mirror == 0) {
            switch (orientation) {
                case 90: return ROT_90;
                case 180: return ROT_180;
                case 270: return ROT_270;
                default: return 0;
            }
        } else {
            switch (orientation) {
                case 90: return mirror ^ ROT_270;
                case 180: return mirror ^ ROT_180;
                case 270: return mirror ^ ROT_90;
                default: return mirror;
            }
        }
    }

    private void configureTransform(int viewWidth, int viewHeight) {
        if (textureView == null || viewWidth <= 0 || viewHeight <= 0) return;
        float bw = previewSize.getWidth(), bh = previewSize.getHeight();
        if (bw <= 0 || bh <= 0) return;

        int wt = cameraWindowTransform();

        // 1. Compute where LayerDrawable's inner pipeline (before layer->getTransform()) places
        //    the four corners of the raw buffer TL, TR, BR, BL in View-local canvas space.
        //    Source truth: frameworks/base/libs/hwui/pipeline/skia/LayerDrawable.cpp DrawLayer().
        boolean innerRot90 = (wt & 4) != 0;
        float wd = innerRot90 ? viewHeight : viewWidth;
        float hd = innerRot90 ? viewWidth : viewHeight;
        float[] rawX = {0f, bw, bw, 0f};
        float[] rawY = {0f, 0f, bh, bh};
        float[] src = new float[8];
        for (int i = 0; i < 4; i++) {
            float x = rawX[i] * (wd / bw);
            float y = rawY[i] * (hd / bh);
            if ((wt & 1) != 0) x = wd - x;           // windowTransform FLIP_H
            if ((wt & 2) != 0) y = hd - y;           // windowTransform FLIP_V
            if (innerRot90) {                         // windowTransform ROT_90
                float nx = hd - y;
                float ny = x;
                x = nx;
                y = ny;
            }
            src[i * 2] = x;
            src[i * 2 + 1] = y;
        }

        // 2. Desired placement on screen: raw buffer rotated CW by rotCw into an aspect-preserving
        //    centered box. LiveView is portrait-locked (dispDeg=0); user verified raw buffer of both
        //    cameras needs +90 deg clockwise on portrait screen.
        int dispDeg = displayDegrees();
        int rotCw = ((90 - dispDeg) % 360 + 360) % 360;
        float dispW = (rotCw == 90 || rotCw == 270) ? bh : bw;
        float dispH = (rotCw == 90 || rotCw == 270) ? bw : bh;
        float scale = Math.min(viewWidth / dispW, viewHeight / dispH);
        float boxW = dispW * scale, boxH = dispH * scale;
        float left = (viewWidth - boxW) / 2f, top = (viewHeight - boxH) / 2f;
        float right = left + boxW, bottom = top + boxH;

        float[][] unit = {{0f, 0f}, {1f, 0f}, {1f, 1f}, {0f, 1f}};
        float[] dst = new float[8];
        for (int i = 0; i < 4; i++) {
            float ux = unit[i][0], uy = unit[i][1];
            float rx, ry;
            switch (rotCw) {
                case 90:  rx = 1f - uy; ry = ux; break;
                case 180: rx = 1f - ux; ry = 1f - uy; break;
                case 270: rx = uy; ry = 1f - ux; break;
                default:  rx = ux; ry = uy; break;
            }
            dst[i * 2] = left + rx * (right - left);
            dst[i * 2 + 1] = top + ry * (bottom - top);
        }
        if (lensFacing == CameraCharacteristics.LENS_FACING_FRONT) {
            // Front preview verified steps:
            // 1) +180 deg from pre-fix upright attempt -> (W - x, H - y);
            // 2) horizontal mirror on screen to restore selfie mirror motion -> net (x, H - y).
            // Apply net (x, H - y) to pre-fix dst in one explicit transform (pure vertical flip of pre-fix dst).
            for (int i = 0; i < 4; i++) {
                dst[i * 2 + 1] = viewHeight - dst[i * 2 + 1];
            }
        }

        Matrix m = new Matrix();
        m.setPolyToPoly(src, 0, dst, 0, 4);
        textureView.setTransform(m);

        // Map screen taps back to raw buffer pixel coordinates (0..bw, 0..bh) via a direct
        // buffer-corner -> dst homography, so onPreviewTap works for any windowTransform.
        Matrix bufToView = new Matrix();
        bufToView.setPolyToPoly(new float[]{0f, 0f, bw, 0f, bw, bh, 0f, bh}, 0, dst, 0, 4);
        Matrix inv = new Matrix();
        if (bufToView.invert(inv)) {
            synchronized (transformLock) { transformInverse.set(inv); }
        }
        Log.i(TAG, String.format(Locale.US,
                "PREVIEW_TRANSFORM view=%dx%d buf=%.0fx%.0f wt=%d rotCw=%d scale=%.4f box=%.1fx%.1f dst=[%.1f,%.1f..%.1f,%.1f]",
                viewWidth, viewHeight, bw, bh, wt, rotCw, scale, boxW, boxH,
                dst[0], dst[1], dst[4], dst[5]));
    }

    private void toggleResolutionFromUi() {
        torchPausedPreview = false;
        closeCamera();
        if (uiTorchOn) {
            try {
                CameraManager cm = (CameraManager) getSystemService(CAMERA_SERVICE);
                cm.setTorchMode(cameraId, false);
                uiTorchOn = false;
                torchBtn.setText("手电筒");
            } catch (Exception ignored) {}
        }
        useNativeRes = !useNativeRes;
        previewSize = useNativeRes ? maxNativeSize : new Size(1280, 960);
        if (textureView.getSurfaceTexture() != null) {
            textureView.getSurfaceTexture().setDefaultBufferSize(previewSize.getWidth(), previewSize.getHeight());
        }
        configureTransform(textureView.getWidth(), textureView.getHeight());
        Log.i(TAG, "RES_SWITCH_TO " + previewSize.getWidth() + "x" + previewSize.getHeight() + " sensorOri=" + sensorOrientation);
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
