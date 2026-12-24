package io.github.djesjay322beep.djpendrive;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.content.UriPermission;
import android.database.Cursor;
import android.net.Uri;
import android.os.Bundle;
import android.os.ParcelFileDescriptor;
import android.provider.DocumentsContract;
import android.provider.DocumentsContract.Document;
import android.text.InputType;
import android.util.Base64;
import android.util.Log;
import android.view.Gravity;
import android.view.View;
import android.webkit.JavascriptInterface;
import android.webkit.RenderProcessGoneDetail;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.TextView;

import androidx.webkit.WebViewCompat;
import androidx.webkit.WebViewFeature;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.FileNotFoundException;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** Shows the DJ's private page, and lets that page, and only that page, use the pendrive the DJ chose. */
public class MainActivity extends Activity {
    private static final int PICK = 1, CHOOSE_FILE = 2, LIMIT = 64 << 20;
    private WebView web;
    private Uri home;
    private ValueCallback<Uri[]> chooser;

    @Override
    protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        if (!useShared(getIntent())) {
            String link = getPreferences(MODE_PRIVATE).getString("link", "");
            if (link.isEmpty()) askForLink(""); else open(Uri.parse(link));
        }
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        useShared(intent);
    }

    private boolean useShared(Intent intent) {
        if (!Intent.ACTION_SEND.equals(intent.getAction())) return false;
        String text = intent.getStringExtra(Intent.EXTRA_TEXT);
        askForLink(text == null ? "" : text); // shown first, so another app cannot switch the page unseen
        return true;
    }

    /** The private page's address from what was pasted: also a whole message, or the link for the AI app. */
    static Uri pageOf(String text) {
        Matcher m = Pattern.compile("(https://[^\\s/]+|http://localhost(?::\\d+)?)/([A-Za-z0-9_-]{32,})(?:/|\\b)").matcher(text);
        return m.find() ? Uri.parse(m.group(1) + "/" + m.group(2) + "/") : null;
    }

    private void askForLink(String known) {
        closeWeb();
        int gap = (int) (24 * getResources().getDisplayMetrics().density);
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setGravity(Gravity.CENTER_VERTICAL);
        box.setPadding(gap, gap, gap, gap);
        TextView head = new TextView(this);
        head.setText("Paste your private DJ link");
        head.setTextSize(24);
        TextView note = new TextView(this);
        note.setText("You get it from the person who set up your DJ server. Keep it private, like a password.");
        note.setTextSize(16);
        note.setPadding(0, gap / 3, 0, gap / 2);
        EditText field = new EditText(this);
        field.setHint("https://");
        field.setText(known);
        field.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI | InputType.TYPE_TEXT_FLAG_MULTI_LINE);
        Button go = new Button(this);
        go.setText("Open");
        go.setOnClickListener(v -> {
            Uri page = pageOf(field.getText().toString());
            if (page == null) {
                field.setError("That is not a private DJ link. It starts with https:// and has a long code in it.");
                return;
            }
            getPreferences(MODE_PRIVATE).edit().putString("link", page.toString()).apply();
            open(page);
        });
        for (View v : new View[] {head, note, field, go}) box.addView(v);
        setContentView(box);
    }

    private void closeWeb() {
        if (web != null) web.destroy();
        web = null;
    }

    private boolean isHome(Uri u) {
        return home != null && home.getScheme().equals(u.getScheme()) && home.getEncodedAuthority().equals(u.getEncodedAuthority());
    }

    private void open(Uri page) {
        closeWeb();
        home = page;
        web = new WebView(this);
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setAllowFileAccess(false);
        s.setAllowContentAccess(false);
        web.setWebChromeClient(new WebChromeClient() { // also shows the page's own questions
            @Override
            public boolean onShowFileChooser(WebView v, ValueCallback<Uri[]> done, FileChooserParams params) {
                if (chooser != null) chooser.onReceiveValue(null);
                chooser = done;
                try {
                    startActivityForResult(params.createIntent(), CHOOSE_FILE);
                } catch (ActivityNotFoundException e) {
                    chooser = null;
                    return false;
                }
                return true;
            }
        });
        web.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest r) {
                if (isHome(r.getUrl())) return false;
                String scheme = r.getUrl().getScheme();
                if ("https".equals(scheme) || "http".equals(scheme)) {
                    try {
                        startActivity(new Intent(Intent.ACTION_VIEW, r.getUrl()));
                    } catch (ActivityNotFoundException ignored) { }
                }
                return true; // no other site is ever shown here, because it could then reach the pendrive
            }

            @Override
            public void onReceivedError(WebView v, WebResourceRequest r, WebResourceError e) {
                if (r.isForMainFrame()) askForLink(home.toString());
            }

            @Override
            public boolean onRenderProcessGone(WebView v, RenderProcessGoneDetail detail) {
                Log.w("DjPendrive", "the page was stopped by the phone, crashed=" + detail.didCrash());
                if (v == web) open(home); // without this, Android closes the whole app
                return true;
            }
        });
        if (!WebViewFeature.isFeatureSupported(WebViewFeature.DOCUMENT_START_SCRIPT)) {
            TextView old = new TextView(this);
            old.setText("Update \"Android System WebView\" in the Play Store, then open this app again.");
            old.setTextSize(20);
            old.setPadding(60, 200, 60, 60);
            setContentView(old);
            return;
        }
        web.addJavascriptInterface(new Phone(), "DjPhone");
        String origin = home.getScheme() + "://" + home.getEncodedAuthority();
        WebViewCompat.addDocumentStartJavaScript(web, asset("folder.js"), Collections.singleton(origin));
        setContentView(web);
        web.loadUrl(home.toString());
    }

    private String asset(String name) {
        try (InputStream in = getAssets().open(name)) {
            return new String(all(in), StandardCharsets.UTF_8);
        } catch (IOException e) {
            throw new IllegalStateException(e);
        }
    }

    private static byte[] all(InputStream in) throws IOException {
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        byte[] part = new byte[1 << 16];
        for (int n; (n = in.read(part)) > 0; ) {
            out.write(part, 0, n);
            if (out.size() > LIMIT) throw new IOException("The file is too large.");
        }
        return out.toByteArray();
    }

    @Override
    protected void onActivityResult(int request, int result, Intent data) {
        super.onActivityResult(request, result, data);
        if (request == CHOOSE_FILE && chooser != null) {
            chooser.onReceiveValue(WebChromeClient.FileChooserParams.parseResult(result, data));
            chooser = null;
        } else if (request == PICK) {
            Uri tree = result == RESULT_OK && data != null ? data.getData() : null;
            if (tree == null) { answer("{\"error\":\"AbortError\"}"); return; }
            getContentResolver().takePersistableUriPermission(tree,
                Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_GRANT_WRITE_URI_PERMISSION);
            picked(tree);
        }
    }

    private void answer(String json) {
        if (web != null) web.evaluateJavascript("window.djPicked(" + json + ")", null);
    }

    private void picked(Uri tree) {
        try {
            Uri top = DocumentsContract.buildDocumentUriUsingTree(tree, DocumentsContract.getTreeDocumentId(tree));
            String name = "";
            try (Cursor c = getContentResolver().query(top, new String[] {Document.COLUMN_DISPLAY_NAME}, null, null, null)) {
                if (c != null && c.moveToFirst() && c.getString(0) != null) name = c.getString(0);
            }
            answer(new JSONObject().put("name", name).put("uri", top.toString()).toString());
        } catch (Exception e) {
            answer("{\"error\":\"NotFoundError\"}");
        }
    }

    /** The pendrive chosen earlier, when it is plugged in again. */
    private Uri remembered() {
        List<Uri> here = new ArrayList<>();
        for (UriPermission p : getContentResolver().getPersistedUriPermissions()) {
            if (!p.isWritePermission() || !DocumentsContract.isTreeUri(p.getUri())) continue;
            Uri top = DocumentsContract.buildDocumentUriUsingTree(p.getUri(), DocumentsContract.getTreeDocumentId(p.getUri()));
            try {
                if (!children(top).isEmpty()) here.add(p.getUri());
            } catch (Exception gone) { /* not plugged in */ }
        }
        return here.size() == 1 ? here.get(0) : null;
    }

    private static final class Child {
        String id, name;
        boolean folder;
    }

    private List<Child> children(Uri folder) throws IOException {
        Uri list = DocumentsContract.buildChildDocumentsUriUsingTree(folder, DocumentsContract.getDocumentId(folder));
        List<Child> out = new ArrayList<>();
        try (Cursor c = getContentResolver().query(list, new String[] {Document.COLUMN_DOCUMENT_ID,
                Document.COLUMN_DISPLAY_NAME, Document.COLUMN_MIME_TYPE}, null, null, null)) {
            if (c == null) throw new IOException("The pendrive does not answer.");
            while (c.moveToNext()) {
                Child f = new Child();
                f.id = c.getString(0);
                f.name = c.getString(1);
                f.folder = Document.MIME_TYPE_DIR.equals(c.getString(2));
                out.add(f);
            }
        }
        return out;
    }

    private interface Work { Object run() throws Exception; }

    private static String reply(Work work) {
        JSONObject out = new JSONObject();
        try {
            try {
                out.put("value", work.run());
            } catch (FileNotFoundException e) {
                out.put("error", "NotFoundError").put("message", String.valueOf(e.getMessage()));
            } catch (SecurityException e) {
                out.put("error", "NotAllowedError").put("message", String.valueOf(e.getMessage()));
            } catch (Exception e) {
                out.put("error", "OperationError").put("message", "The pendrive did not answer. " + e.getMessage());
            }
        } catch (org.json.JSONException e) {
            return "{\"error\":\"OperationError\"}";
        }
        return out.toString();
    }

    /** What the page can do. Android itself refuses every place the DJ did not choose. */
    private final class Phone {
        @JavascriptInterface
        public void pick() {
            runOnUiThread(() -> {
                Uri known = remembered();
                if (known != null) { picked(known); return; }
                // Android can refuse the top of a drive, so ask for the folder inside it.
                new AlertDialog.Builder(MainActivity.this)
                    .setTitle("Choose your pendrive")
                    .setMessage("On the next screen:\n\n1. Open the menu (\u2630) and tap your pendrive.\n"
                        + "2. Tap the PIONEER folder.\n3. Tap \"Use this folder\", then \"Allow\".")
                    .setPositiveButton("Next", (d, w) -> choose())
                    .setOnCancelListener(d -> answer("{\"error\":\"AbortError\"}"))
                    .show();
            });
        }

        private void choose() {
            Intent ask = new Intent(Intent.ACTION_OPEN_DOCUMENT_TREE);
            ask.addFlags(Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION | Intent.FLAG_GRANT_READ_URI_PERMISSION
                | Intent.FLAG_GRANT_WRITE_URI_PERMISSION);
            try {
                startActivityForResult(ask, PICK);
            } catch (ActivityNotFoundException e) {
                answer("{\"error\":\"NotAllowedError\"}");
            }
        }

        @JavascriptInterface
        public String names(String folder) {
            return reply(() -> {
                JSONArray out = new JSONArray();
                for (Child c : children(Uri.parse(folder))) out.put(c.name);
                return out;
            });
        }

        @JavascriptInterface
        public String find(String folder, String name, boolean wantFolder, boolean create) {
            return reply(() -> {
                Uri parent = Uri.parse(folder);
                for (Child c : children(parent)) { // names on a pendrive do not tell capitals apart
                    if (c.folder == wantFolder && c.name.equalsIgnoreCase(name)) {
                        return DocumentsContract.buildDocumentUriUsingTree(parent, c.id).toString();
                    }
                }
                if (!create) throw new FileNotFoundException(name);
                Uri made = DocumentsContract.createDocument(getContentResolver(), parent,
                    wantFolder ? Document.MIME_TYPE_DIR : "application/octet-stream", name);
                if (made == null) throw new IOException("Could not make " + name);
                return made.toString();
            });
        }

        @JavascriptInterface
        public String read(String file) {
            return reply(() -> {
                try (InputStream in = getContentResolver().openInputStream(Uri.parse(file))) {
                    if (in == null) throw new IOException("Could not open the file.");
                    return Base64.encodeToString(all(in), Base64.NO_WRAP);
                }
            });
        }

        @JavascriptInterface
        public String write(String file, String text) {
            return reply(() -> {
                byte[] bytes = Base64.decode(text, Base64.NO_WRAP);
                try (ParcelFileDescriptor fd = getContentResolver().openFileDescriptor(Uri.parse(file), "rwt")) {
                    if (fd == null) throw new IOException("Could not open the file.");
                    FileOutputStream out = new FileOutputStream(fd.getFileDescriptor());
                    out.write(bytes);
                    out.flush();
                    fd.getFileDescriptor().sync(); // really on the pendrive before the page says so
                }
                return true;
            });
        }
    }

    @Override
    protected void onDestroy() {
        closeWeb();
        super.onDestroy();
    }
}
