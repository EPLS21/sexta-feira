package io.github.epls21.sextafeira

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent

/** Depois de reiniciar, o celular retransmissor volta a atender sozinho (a escuta de voz espera abrir o app). */
class BootReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action != Intent.ACTION_BOOT_COMPLETED && intent.action != Intent.ACTION_MY_PACKAGE_REPLACED) return
        if (Store(context).relay) runCatching { RelayService.start(context) }
    }
}
