package ks.volosd;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.database.ContentObserver;
import android.graphics.Color;
import android.graphics.PixelFormat;
import android.graphics.drawable.GradientDrawable;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.provider.Settings;
import android.view.Gravity;
import android.view.View;
import android.view.WindowManager;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.TextView;

/**
 * Lenovo Smart Display: show a volume bar whenever the music volume changes.
 *
 * This display's SystemUI has no volume panel, so a volume key changes the volume and nothing
 * is drawn. This watches the same setting the volume buttons end up changing
 * (Settings.System volume_music_speaker, 0..100) and draws a bar over whatever is on screen
 * for a moment. It does not care where the change came from.
 */
public final class VolumeOsdService extends Service {
    private static final String SETTING = "volume_music_speaker";
    private static final int MAX = 100;
    private static final long SHOW_MS = 1500;
    private static final String CHANNEL = "volosd";

    private final Handler main = new Handler(Looper.getMainLooper());
    private WindowManager windows;
    private View panel;
    private ProgressBar bar;
    private TextView label;
    private boolean shown;
    private int last = -1;

    private final Runnable hide = new Runnable() {
        @Override public void run() {
            if (shown) {
                windows.removeView(panel);
                shown = false;
            }
        }
    };

    private final ContentObserver observer = new ContentObserver(main) {
        @Override public void onChange(boolean selfChange) {
            int level = level();
            if (level == last) return;
            last = level;
            show(level);
        }
    };

    @Override public void onCreate() {
        super.onCreate();
        NotificationManager nm = getSystemService(NotificationManager.class);
        nm.createNotificationChannel(
                new NotificationChannel(CHANNEL, "Volume bar", NotificationManager.IMPORTANCE_MIN));
        startForeground(1, new Notification.Builder(this, CHANNEL)
                .setSmallIcon(android.R.drawable.ic_lock_silent_mode_off)
                .setContentTitle("Volume bar")
                .build());

        windows = (WindowManager) getSystemService(Context.WINDOW_SERVICE);
        panel = build();
        last = level();
        getContentResolver().registerContentObserver(
                Settings.System.getUriFor(SETTING), false, observer);
    }

    @Override public int onStartCommand(Intent intent, int flags, int startId) {
        return START_STICKY;
    }

    @Override public void onDestroy() {
        getContentResolver().unregisterContentObserver(observer);
        main.removeCallbacks(hide);
        hide.run();
        super.onDestroy();
    }

    @Override public IBinder onBind(Intent intent) {
        return null;
    }

    private int level() {
        return Settings.System.getInt(getContentResolver(), SETTING, 0);
    }

    private int dp(int v) {
        return Math.round(v * getResources().getDisplayMetrics().density);
    }

    private View build() {
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setGravity(Gravity.CENTER_HORIZONTAL);
        box.setPadding(dp(24), dp(16), dp(24), dp(16));
        GradientDrawable bg = new GradientDrawable();
        bg.setColor(Color.argb(220, 20, 20, 20));
        bg.setCornerRadius(dp(16));
        box.setBackground(bg);

        label = new TextView(this);
        label.setTextColor(Color.WHITE);
        label.setTextSize(22);
        label.setGravity(Gravity.CENTER);
        box.addView(label);

        bar = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal);
        bar.setMax(MAX);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(dp(280), dp(12));
        lp.topMargin = dp(8);
        box.addView(bar, lp);
        return box;
    }

    private void show(int level) {
        level = Math.max(0, Math.min(MAX, level));
        label.setText("Volume " + level + "%");
        bar.setProgress(level);
        if (!shown) {
            WindowManager.LayoutParams p = new WindowManager.LayoutParams(
                    WindowManager.LayoutParams.WRAP_CONTENT,
                    WindowManager.LayoutParams.WRAP_CONTENT,
                    WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
                    WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE
                            | WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE
                            | WindowManager.LayoutParams.FLAG_LAYOUT_NO_LIMITS,
                    PixelFormat.TRANSLUCENT);
            p.gravity = Gravity.BOTTOM | Gravity.CENTER_HORIZONTAL;
            p.y = dp(48);
            windows.addView(panel, p);
            shown = true;
        }
        main.removeCallbacks(hide);
        main.postDelayed(hide, SHOW_MS);
    }
}
