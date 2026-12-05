package cn.dianan.owner;

import android.app.Activity;
import android.content.Context;
import android.content.res.Configuration;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.text.InputType;
import android.view.View;
import android.view.inputmethod.EditorInfo;
import android.view.inputmethod.InputMethodManager;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;
import java.io.IOException;
import java.text.DateFormat;
import java.util.Date;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;

import static cn.dianan.owner.OwnerUi.*;

public final class MainActivity extends Activity {
    private static final int REFRESH_MS = 5000;
    private final Handler handler = new Handler(Looper.getMainLooper());
    private final ExecutorService network = Executors.newFixedThreadPool(2);
    private final Runnable poll = this::refresh;
    private OwnerUi ui;
    private OwnerApi api;
    private String ticketId, lastData, addressDraft;
    private Future<?> current;
    private int generation;
    private boolean foreground, busy, submitting;
    private LinearLayout shell, body, records;
    private ScrollView scroll;
    private TextView notice, overviewSyncTime;

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        ui = new OwnerUi(this);
        applySystemBars();
        addressDraft = getPreferences(MODE_PRIVATE).getString("origin", OwnerApi.DEFAULT_ORIGIN);
        getWindow().getDecorView().setSystemUiVisibility(View.SYSTEM_UI_FLAG_LAYOUT_STABLE |
                View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN | View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION);
        login("");
    }

    /** 系统栏跟随深浅色模式。 */
    private void applySystemBars() {
        boolean night = (getResources().getConfiguration().uiMode & Configuration.UI_MODE_NIGHT_MASK)
                == Configuration.UI_MODE_NIGHT_YES;
        int bar = night ? 0xff0e1614 : 0xff112f2a;
        getWindow().setStatusBarColor(bar);
        getWindow().setNavigationBarColor(bar);
    }

    @Override protected void onResume() {
        super.onResume();
        foreground = true;
        if (api != null && !busy) refresh();
    }

    @Override protected void onPause() {
        foreground = false;
        handler.removeCallbacks(poll);
        super.onPause();
    }

    @Override protected void onDestroy() {
        invalidate();
        api = null;
        network.shutdownNow();
        super.onDestroy();
    }

    @Override public void onBackPressed() {
        if (api != null && ticketId != null) open(null);
        else super.onBackPressed();
    }

    private void invalidate() {
        generation++;
        handler.removeCallbacks(poll);
        if (current != null) current.cancel(true);
        current = null;
        busy = false;
        submitting = false;
    }

    private void screen(String title, boolean signedIn) {
        checkButtons.clear();
        shell = ui.column();
        shell.setBackgroundColor(DARK);
        shell.setOnApplyWindowInsetsListener((v, insets) -> {
            v.setPadding(insets.getSystemWindowInsetLeft(), insets.getSystemWindowInsetTop(),
                    insets.getSystemWindowInsetRight(), insets.getSystemWindowInsetBottom());
            return insets;
        });
        setContentView(shell);
        shell.requestApplyInsets();
        LinearLayout bar = ui.row();
        ui.pad(bar, 18, 6, 6);
        ui.weighted(bar, ui.text("电安卫士", 21, WHITE, true));
        if (signedIn) bar.addView(ui.button("退出", false, v -> login("已退出车主账号。")));
        ui.add(shell, bar, 0);
        scroll = new ScrollView(this);
        scroll.setFillViewport(true);
        scroll.setBackgroundColor(BG);
        shell.addView(scroll, new LinearLayout.LayoutParams(-1, 0, 1));
        body = ui.column();
        ui.pad(body, 18, 18, 28);
        scroll.addView(body);
        if (signedIn && ticketId != null) {
            Button back = ui.button("返回我的电池", false, v -> open(null));
            body.addView(back, new LinearLayout.LayoutParams(-2, -2));
        }
        LinearLayout heading = ui.row();
        ui.weighted(heading, ui.text(title, 29, INK, true));
        if (signedIn) heading.addView(ui.button("刷新", false, v -> {
            if (!submitting) {
                feedback("正在刷新…", false);
                refresh();
            }
        }));
        ui.add(body, heading, 6);
        notice = ui.text("", 14, MUTED, false);
        notice.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        ui.add(body, notice, 7);
        overviewSyncTime = null;
        if (signedIn && ticketId == null) {
            overviewSyncTime = ui.text("", 14, MUTED, false);
            overviewSyncTime.setVisibility(View.GONE);
            ui.add(body, overviewSyncTime, 4);
        }
        records = ui.column();
        ui.add(body, records, 0);
    }

    private EditText field(LinearLayout card, String caption, String value, boolean secret) {
        ui.add(card, ui.text(caption, 14, INK, true), 10);
        EditText edit = new EditText(this);
        edit.setSingleLine(true);
        edit.setTextSize(16);
        edit.setTextColor(INK);
        edit.setBackground(ui.fieldBackground());
        edit.setPadding(ui.dp(12), ui.dp(12), ui.dp(12), ui.dp(12));
        edit.setMinHeight(ui.dp(48));
        edit.setInputType(InputType.TYPE_CLASS_TEXT | (secret ? InputType.TYPE_TEXT_VARIATION_PASSWORD :
                InputType.TYPE_TEXT_VARIATION_URI) | InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS);
        edit.setImeOptions((secret ? EditorInfo.IME_ACTION_DONE : EditorInfo.IME_ACTION_NEXT) |
                EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING);
        edit.setContentDescription(caption);
        edit.setSaveEnabled(false);
        if (Build.VERSION.SDK_INT >= 26) edit.setImportantForAutofill(View.IMPORTANT_FOR_AUTOFILL_NO);
        edit.setText(value);
        ui.add(card, edit, 2);
        return edit;
    }

    private void login(String message) {
        invalidate();
        api = null;
        ticketId = null;
        lastData = null;
        screen("车主登录", false);
        notice.setText(message.isEmpty() ? "使用车主访问凭据查看本人电池和服务工单。" : message);
        LinearLayout card = ui.card(records);
        EditText address = field(card, "服务地址", addressDraft, false);
        EditText credential = field(card, "车主访问凭据", "", true);
        credential.setHint("输入车主凭据");
        Button signIn = ui.button("登录并查看电池", true, v -> {
            try {
                OwnerApi client = new OwnerApi(address.getText().toString(), credential.getText().toString().trim());
                addressDraft = client.origin;
                credential.getText().clear();
                getPreferences(MODE_PRIVATE).edit().putString("origin", addressDraft).apply();
                ((InputMethodManager) getSystemService(Context.INPUT_METHOD_SERVICE))
                        .hideSoftInputFromWindow(credential.getWindowToken(), 0);
                api = client;
                open(null);
            } catch (OwnerApi.Failure error) {
                feedback(error.getMessage(), true);
            }
        });
        ui.add(card, signIn, 12);
        credential.setOnEditorActionListener((v, action, event) -> {
            if (action != EditorInfo.IME_ACTION_DONE) return false;
            signIn.performClick();
            return true;
        });
        ui.add(records, ui.text("独立服务器使用 HTTPS。USB 联调时，服务地址保留为本机回环地址。", 13, MUTED, false), 12);
        shell.setFocusableInTouchMode(true);
        shell.requestFocus();
    }

    private void open(String id) {
        invalidate();
        ticketId = id;
        lastData = null;
        screen(id == null ? "我的电池" : "工单详情", true);
        refresh();
    }

    private void feedback(String text, boolean error) {
        notice.setTextColor(error ? ERROR : MUTED);
        if (!text.contentEquals(notice.getText())) notice.setText(text);
    }

    private interface Read { JSONObject run(OwnerApi api) throws IOException, JSONException; }
    private interface Show { void accept(JSONObject data) throws JSONException; }

    private void refresh() {
        if (api == null || !foreground || submitting) return;
        final String id = ticketId;
        if (id == null) execute(OwnerApi::overview, this::overview, false);
        else execute(client -> client.ticket(id), data -> detail(id, data), false);
    }

    private void requestCheck(String eventId, Button button) {
        if (api == null || submitting) return;
        button.setEnabled(false);
        execute(client -> client.requestCheck(eventId), data -> {
            String id = required(data, "id");
            ticketId = id;
            lastData = null;
            screen("工单详情", true);
            detail(id, data);
        }, true);
    }

    private void execute(Read work, Show show, boolean post) {
        invalidate();
        final int requestId = generation;
        final OwnerApi client = api;
        busy = true;
        submitting = post;
        if (post || lastData == null) feedback(post ? "正在提交核查申请…" : "正在读取服务记录…", false);
        current = network.submit(() -> {
            JSONObject data = null;
            Exception failure = null;
            try { data = work.run(client); }
            catch (IOException | JSONException error) { failure = error; }
            final JSONObject result = data;
            final Exception error = failure;
            handler.post(() -> {
                if (generation != requestId || api != client) return;
                current = null;
                busy = submitting = false;
                if (error == null) {
                    try {
                        show.accept(result);
                        if (overviewSyncTime != null) {
                            String receivedAt = DateFormat.getDateTimeInstance().format(new Date());
                            overviewSyncTime.setText("风险摘要上次同步：" + receivedAt + "（手机本地时间）");
                            overviewSyncTime.setVisibility(View.VISIBLE);
                        }
                        feedback("已同步 · 页面停留时每 5 秒更新", false);
                    } catch (JSONException invalid) {
                        clearRecords();
                        feedback("服务记录格式异常，请刷新后重试。", true);
                    }
                } else if (error instanceof OwnerApi.Failure && ((OwnerApi.Failure) error).status == 401) {
                    login(error.getMessage());
                    return;
                } else {
                    String note = error instanceof OwnerApi.Failure ? error.getMessage() :
                            error instanceof JSONException ? "服务记录格式异常。" : "连接失败，请检查网络、服务地址或 USB 转发。";
                    if (error instanceof OwnerApi.Failure &&
                            (((OwnerApi.Failure) error).status == 403 || ((OwnerApi.Failure) error).status == 404)) {
                        clearRecords();
                    }
                    if (post) note += " 请刷新工单记录确认申请结果。";
                    else if (lastData != null) note += " 当前显示上次同步的记录。";
                    feedback(note, true);
                }
                if (post && ticketId == null) {
                    // A retry uses the same event. The backend returns its one existing ticket.
                    for (Button action : checkButtons) action.setEnabled(true);
                }
                if (api != null && foreground) handler.postDelayed(poll, REFRESH_MS);
            });
        });
    }

    private final java.util.List<Button> checkButtons = new java.util.ArrayList<>();

    private void clearRecords() {
        lastData = null;
        checkButtons.clear();
        records.removeAllViews();
        if (overviewSyncTime != null) {
            overviewSyncTime.setText("");
            overviewSyncTime.setVisibility(View.GONE);
        }
    }

    private static String value(JSONObject item, String key) {
        return item.isNull(key) ? "" : item.optString(key, "");
    }

    private static String required(JSONObject item, String key) throws JSONException {
        String text = value(item, key);
        if (text.isEmpty()) throw new JSONException("missing field");
        return text;
    }

    private static String status(String code) {
        switch (code) {
            case "pending": return "待处理";
            case "assigned": return "已指派";
            case "reviewed": return "已核查";
            case "closed": return "已结案";
            default: return "状态待确认";
        }
    }

    private static String time(String timestamp) {
        return timestamp.isEmpty() ? "更新时间待同步" : timestamp.replace('T', ' ').replace("+00:00", " UTC").replace("Z", " UTC");
    }

    private boolean changed(JSONObject data) {
        String encoded = data.toString();
        if (encoded.equals(lastData)) return false;
        lastData = encoded;
        checkButtons.clear();
        records.removeAllViews();
        return true;
    }

    private void overview(JSONObject data) throws JSONException {
        JSONArray packs = data.getJSONArray("batteries"), tickets = data.getJSONArray("tickets");
        if (!changed(data)) return;
        ui.heading(records, "已绑定电池 · " + packs.length());
        if (packs.length() == 0) ui.add(records, ui.text("该账号尚无绑定电池。", 15, MUTED, false), 8);
        for (int i = 0; i < packs.length(); i++) {
            JSONObject pack = packs.getJSONObject(i);
            String battery = required(pack, "battery_id"), severity = value(pack, "severity");
            LinearLayout card = ui.card(records), heading = ui.row();
            ui.weighted(heading, ui.text(battery, 23, INK, true));
            String quality = value(pack, "data_status");
            boolean hasTelemetry = "valid".equals(quality);
            String risk;
            int color;
            switch (severity) {
                case "red": risk = "高风险提醒"; color = ERROR; break;
                case "yellow": risk = "风险提醒"; color = 0xff89601b; break;
                case "normal":
                    risk = hasTelemetry ? "暂无规则提醒" : "风险待确认";
                    color = hasTelemetry ? GREEN : MUTED;
                    break;
                default: risk = "风险待确认"; color = MUTED;
            }
            heading.addView(ui.text(risk, 15, color, true));
            ui.add(card, heading, 0);
            if (!hasTelemetry) {
                String note = "waiting".equals(quality) ? "遥测数据不足，正在等待首个窗口" : "遥测数据不足，当前窗口缺少有效采样";
                ui.add(card, ui.text(note, 15, MUTED, true), 6);
            }
            String ticket = value(pack, "ticket_id"), event = value(pack, "event_id");
            if (!ticket.isEmpty()) ui.add(card, ui.button("查看本次工单", false, v -> open(ticket)), 8);
            else if (!event.isEmpty()) {
                Button request = ui.button("申请核查", true, v -> requestCheck(event, (Button) v));
                checkButtons.add(request);
                ui.add(card, request, 8);
            }
        }
        ui.heading(records, "历史工单 · " + tickets.length());
        if (tickets.length() == 0) ui.add(records, ui.text("暂无工单。申请核查后可在这里查看进度。", 15, MUTED, false), 8);
        for (int i = 0; i < tickets.length(); i++) {
            JSONObject ticket = tickets.getJSONObject(i);
            String id = required(ticket, "id");
            LinearLayout card = ui.card(records);
            ui.add(card, ui.text(value(ticket, "battery_id") + "  ·  " + status(value(ticket, "status")), 18, INK, true), 0);
            ui.add(card, ui.text("工单 " + id, 14, MUTED, false), 4);
            ui.add(card, ui.text(time(value(ticket, "updated_at")), 14, MUTED, false), 2);
            ui.add(card, ui.button("查看进度", false, v -> open(id)), 6);
        }
    }

    private void detail(String id, JSONObject ticket) throws JSONException {
        if (!id.equals(required(ticket, "id"))) throw new JSONException("ticket mismatch");
        JSONArray history = ticket.getJSONArray("history");
        if (!changed(ticket)) return;
        LinearLayout summary = ui.card(records);
        ui.add(summary, ui.text(status(value(ticket, "status")), 25, GREEN, true), 0);
        ui.add(summary, ui.text("电池 " + value(ticket, "battery_id"), 16, INK, false), 6);
        TextView number = ui.text("工单 " + id, 14, MUTED, false);
        number.setTextIsSelectable(true);
        ui.add(summary, number, 4);
        ui.add(summary, ui.text(time(value(ticket, "updated_at")), 14, MUTED, false), 4);
        ui.heading(records, "办理记录");
        LinearLayout timeline = ui.card(records);
        if (history.length() == 0) ui.add(timeline, ui.text("暂无公开记录。", 15, MUTED, false), 0);
        for (int i = 0; i < history.length(); i++) {
            JSONObject step = history.getJSONObject(i);
            ui.add(timeline, ui.text(status(value(step, "status")), 17, INK, true), i == 0 ? 0 : 14);
            ui.add(timeline, ui.text(time(value(step, "ts")), 14, MUTED, false), 2);
        }
    }
}
