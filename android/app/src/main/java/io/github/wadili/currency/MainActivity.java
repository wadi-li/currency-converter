package io.github.wadili.currency;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.graphics.Color;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.system.Os;
import android.view.Gravity;
import android.view.View;
import android.view.WindowInsets;
import android.view.WindowInsetsController;
import android.webkit.JavascriptInterface;
import android.webkit.URLUtil;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.FrameLayout;
import android.widget.TextView;
import android.widget.Toast;

import com.chaquo.python.PyObject;
import com.chaquo.python.Python;
import com.chaquo.python.android.AndroidPlatform;

import java.io.File;
import java.io.InputStream;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;
import java.util.TimeZone;

public class MainActivity extends Activity {
    private static final int REQ_SAVE_CSV = 1;
    private static final int BG_LIGHT = Color.parseColor("#f5f6f8");
    private static final int BG_DARK = Color.parseColor("#15191e");

    /** Адрес локального сервера живёт столько же, сколько процесс. */
    private static volatile String serverUrl;

    private FrameLayout root;
    private WebView web;
    private TextView status;
    private byte[] pendingCsv;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        root = new FrameLayout(this);
        root.setBackgroundColor(BG_LIGHT);
        web = new WebView(this);
        web.setBackgroundColor(BG_LIGHT);
        status = new TextView(this);
        status.setText("Запуск…");
        status.setTextColor(Color.parseColor("#6b7684"));
        status.setTextSize(16);
        status.setGravity(Gravity.CENTER);
        root.addView(web, new FrameLayout.LayoutParams(-1, -1));
        root.addView(status, new FrameLayout.LayoutParams(-1, -1));
        setContentView(root);
        applyInsets();
        setDarkBars(false);
        setupWebView();

        if (serverUrl != null) {
            showPage(serverUrl);
        } else {
            new Thread(this::startServer, "py-server").start();
        }
    }

    private void applyInsets() {
        root.setOnApplyWindowInsetsListener((v, insets) -> {
            int l, t, r, b;
            if (Build.VERSION.SDK_INT >= 30) {
                android.graphics.Insets i = insets.getInsets(WindowInsets.Type.systemBars() | WindowInsets.Type.ime()
                        | WindowInsets.Type.displayCutout());
                l = i.left; t = i.top; r = i.right; b = i.bottom;
            } else {
                l = insets.getSystemWindowInsetLeft(); t = insets.getSystemWindowInsetTop();
                r = insets.getSystemWindowInsetRight(); b = insets.getSystemWindowInsetBottom();
            }
            v.setPadding(l, t, r, b);
            return insets;
        });
    }

    @SuppressWarnings("deprecation")
    private void setDarkBars(boolean dark) {
        int bg = dark ? BG_DARK : BG_LIGHT;
        root.setBackgroundColor(bg);
        web.setBackgroundColor(bg);
        getWindow().setStatusBarColor(bg);
        getWindow().setNavigationBarColor(bg);
        if (Build.VERSION.SDK_INT >= 30) {
            WindowInsetsController c = getWindow().getInsetsController();
            if (c != null) {
                int mask = WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS
                        | WindowInsetsController.APPEARANCE_LIGHT_NAVIGATION_BARS;
                c.setSystemBarsAppearance(dark ? 0 : mask, mask);
            }
        } else {
            int f = getWindow().getDecorView().getSystemUiVisibility();
            int light = View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR
                    | (Build.VERSION.SDK_INT >= 26 ? View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR : 0);
            getWindow().getDecorView().setSystemUiVisibility(dark ? (f & ~light) : (f | light));
        }
    }

    private void startServer() {
        try {
            // Часовой пояс устройства для отметок времени в истории
            Os.setenv("TZ", TimeZone.getDefault().getID(), true);
            if (!Python.isStarted()) Python.start(new AndroidPlatform(this));
            String html;
            try (InputStream in = getAssets().open("index.html")) {
                html = new String(Net.readAll(in), StandardCharsets.UTF_8);
            }
            File db = new File(getFilesDir(), "history.sqlite");
            PyObject url = Python.getInstance().getModule("android_main")
                    .callAttr("start", db.getAbsolutePath(), html);
            serverUrl = url.toString();
            runOnUiThread(() -> showPage(serverUrl));
        } catch (Throwable e) {
            runOnUiThread(() -> status.setText("Не удалось запустить программу:\n" + e));
        }
    }

    private void showPage(String url) {
        status.setVisibility(View.GONE);
        web.loadUrl(url);
    }

    private boolean isLocal(Uri u) {
        return "127.0.0.1".equals(u.getHost());
    }

    private void setupWebView() {
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setSupportMultipleWindows(false);
        s.setTextZoom(100);
        web.addJavascriptInterface(new Bridge(), "AndroidApp");
        web.setWebChromeClient(new WebChromeClient());
        web.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest req) {
                Uri u = req.getUrl();
                if (isLocal(u)) return false;
                openExternal(u);
                return true;
            }
        });
        web.setDownloadListener((url, ua, contentDisposition, mime, len) -> {
            String name = URLUtil.guessFileName(url, contentDisposition, "text/csv");
            if (!name.endsWith(".csv")) name = "history.csv";
            final String fileName = name;
            new Thread(() -> {
                try {
                    byte[] data = Net.getBytes(url, null, 30000);
                    runOnUiThread(() -> askWhereToSave(fileName, data));
                } catch (Exception e) {
                    runOnUiThread(() -> toast("Ошибка экспорта: " + e.getMessage()));
                }
            }).start();
        });
    }

    private void askWhereToSave(String name, byte[] data) {
        pendingCsv = data;
        Intent i = new Intent(Intent.ACTION_CREATE_DOCUMENT);
        i.addCategory(Intent.CATEGORY_OPENABLE);
        i.setType("text/csv");
        i.putExtra(Intent.EXTRA_TITLE, name);
        try {
            startActivityForResult(i, REQ_SAVE_CSV);
        } catch (ActivityNotFoundException e) {
            toast("На устройстве нет приложения для сохранения файлов");
        }
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode != REQ_SAVE_CSV) return;
        byte[] csv = pendingCsv;
        pendingCsv = null;
        if (resultCode != RESULT_OK || data == null || data.getData() == null || csv == null) return;
        try (OutputStream out = getContentResolver().openOutputStream(data.getData())) {
            out.write(csv);
            toast("История сохранена");
        } catch (Exception e) {
            toast("Не удалось сохранить: " + e.getMessage());
        }
    }

    private void openExternal(Uri u) {
        try {
            startActivity(new Intent(Intent.ACTION_VIEW, u));
        } catch (ActivityNotFoundException e) {
            new AlertDialog.Builder(this).setMessage("Нет браузера для открытия ссылки:\n" + u)
                    .setPositiveButton("OK", null).show();
        }
    }

    private void toast(String s) {
        Toast.makeText(this, s, Toast.LENGTH_LONG).show();
    }

    @Override
    public void onBackPressed() {
        if (web.canGoBack()) web.goBack();
        else super.onBackPressed();
    }

    private class Bridge {
        @JavascriptInterface
        public void setDark(boolean dark) {
            runOnUiThread(() -> setDarkBars(dark));
        }
    }
}
