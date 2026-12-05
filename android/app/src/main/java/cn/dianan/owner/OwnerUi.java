package cn.dianan.owner;

import android.app.Activity;
import android.content.res.ColorStateList;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.view.Gravity;
import android.view.View;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.TextView;

final class OwnerUi {
    static final int INK = 0xff163b30, GREEN = 0xff096549, MUTED = 0xff53695f;
    static final int BG = 0xfff0f5f1, LINE = 0xffd4e0d8, WHITE = 0xffffffff;
    static final int DARK = 0xff12382d, ERROR = 0xff983d32;
    private final Activity activity;

    OwnerUi(Activity activity) { this.activity = activity; }
    int dp(float n) { return Math.round(n * activity.getResources().getDisplayMetrics().density); }

    void pad(View v, int h, int top, int bottom) { v.setPadding(dp(h), dp(top), dp(h), dp(bottom)); }

    LinearLayout column() {
        LinearLayout view = new LinearLayout(activity);
        view.setOrientation(LinearLayout.VERTICAL);
        return view;
    }

    LinearLayout row() {
        LinearLayout row = new LinearLayout(activity);
        row.setGravity(Gravity.CENTER_VERTICAL);
        return row;
    }

    GradientDrawable surface(int color, int radius, boolean border) {
        GradientDrawable shape = new GradientDrawable();
        shape.setColor(color);
        shape.setCornerRadius(dp(radius));
        if (border) shape.setStroke(dp(1), LINE);
        return shape;
    }

    TextView text(String value, int sp, int color, boolean bold) {
        TextView v = new TextView(activity);
        v.setText(value);
        v.setTextSize(sp);
        v.setTextColor(color);
        if (bold) v.setTypeface(Typeface.DEFAULT, Typeface.BOLD);
        return v;
    }

    void add(LinearLayout parent, View child, int topMargin) {
        LinearLayout.LayoutParams layout = new LinearLayout.LayoutParams(-1, -2);
        layout.topMargin = dp(topMargin);
        parent.addView(child, layout);
    }

    void weighted(LinearLayout row, View child) { row.addView(child, new LinearLayout.LayoutParams(0, -2, 1f)); }

    LinearLayout card(LinearLayout parent) {
        LinearLayout card = column();
        pad(card, 16, 15, 15);
        card.setBackground(surface(WHITE, 12, true));
        add(parent, card, 9);
        return card;
    }

    Button button(String text, boolean primary, View.OnClickListener action) {
        Button b = new Button(activity);
        b.setText(text);
        b.setAllCaps(false);
        b.setTextSize(15);
        b.setMinHeight(dp(48));
        b.setTextColor(primary ? WHITE : GREEN);
        b.setBackgroundTintList(ColorStateList.valueOf(primary ? GREEN : 0xffe3eee7));
        b.setOnClickListener(action);
        return b;
    }

    void heading(LinearLayout parent, String name) { add(parent, text(name, 19, INK, true), 22); }
}
