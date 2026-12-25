package ks.volosd;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

/** Starts the volume bar service at boot. */
public final class BootReceiver extends BroadcastReceiver {
    @Override public void onReceive(Context context, Intent intent) {
        context.startForegroundService(new Intent(context, VolumeOsdService.class));
    }
}
