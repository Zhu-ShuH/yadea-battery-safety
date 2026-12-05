package cn.dianan.owner;

import android.app.Activity;
import android.content.res.ColorStateList;
import android.content.res.Configuration;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.view.Gravity;
import android.view.View;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.TextView;

final class OwnerUi {
    /* 配色与网页端 tokens.css 同源：亮/暗两套，按系统深浅色模式选取。
     * 字段在构造时赋值，不再是编译期常量。 */
    static int INK, GREEN, MUTED, BG, LINE, WHITE, DARK, ERROR;
    static int CARD, SECONDARY_BG, FIELD_BG, ON_DEEP, ON_DEEP_MUTED;

    private final Activity activity;

    OwnerUi(Activity activity) {
        this.activity = activity;
        applyPalette();
    }

    private void applyPalette() {
        boolean night = (activity.getResources().getConfiguration().uiMode & Configuration.UI_MODE_NIGHT_MASK)
                == Configuration.UI_MODE_NIGHT_YES;
        if (night) {
            INK = 0xffe3ede9;
            GREEN = 0xff62d0a2;
            MUTED = 0xff9db3ac;
            BG = 0xff0e1614;
            LINE = 0xff263630;
            WHITE = 0xffffffff;
            DARK = 0xff172a25;
            ERROR = 0xfff09a8e;
            CARD = 0xff16211e;
            SECONDARY_BG = 0xff24342e;
            FIELD_BG = 0xff1b2723;
            ON_DEEP = 0xffdfeae5;
            ON_DEEP_MUTED = 0xff9ab3aa;
        } else {
            INK = 0xff142e2b;
            GREEN = 0xff116047;
            MUTED = 0xff4f6560;
            BG = 0xffeef3f1;
            LINE = 0xffd9e5df;
            WHITE = 0xffffffff;
            DARK = 0xff112f2a;
            ERROR = 0xffa53026;
            CARD = 0xffffffff;
            SECONDARY_BG = 0xffe5f3eb;
            FIELD_BG = 0xfff7faf8;
            ON_DEEP = 0xffe4f2eb;
            ON_DEEP_MUTED = 0xffa4c3b3;
        }
    }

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

    /** 输入框底色：跟随深浅色，避免暗色模式里出现系统默认的浅色输入框。 */
    GradientDrawable fieldBackground() {
        return surface(FIELD_BG, 9, true);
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
        card.setBackground(surface(CARD, 12, true));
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
        b.setBackgroundTintList(ColorStateList.valueOf(primary ? GREEN : SECONDARY_BG));
        b.setOnClickListener(action);
        return b;
    }

    void heading(LinearLayout parent, String name) { add(parent, text(name, 19, INK, true), 22); }
}
