package io.github.epls21.sextafeira

import android.Manifest
import android.app.NotificationManager
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.content.pm.ServiceInfo
import android.media.AudioManager
import android.media.ToneGenerator
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.speech.tts.TextToSpeech
import android.speech.tts.UtteranceProgressListener
import android.util.Log
import org.json.JSONObject
import org.vosk.Model
import org.vosk.Recognizer
import org.vosk.android.RecognitionListener
import org.vosk.android.SpeechService
import java.util.Locale
import java.util.concurrent.Executors

/**
 * Fica ouvindo "Sexta-Feira" o tempo todo (também com a tela apagada) e conversa pelo próprio celular:
 * ouve o pedido, manda ao PC e fala a resposta. Tudo offline no reconhecimento (Vosk); só o texto do pedido
 * vai para o PC pela rede Tailscale.
 */
class VoiceService : Service(), RecognitionListener {
    private val store by lazy { Store(this) }
    private val api by lazy { CoreApi(store) }
    private val main = Handler(Looper.getMainLooper())
    private val worker = Executors.newSingleThreadExecutor()
    private val gate = WakeGate()
    private var model: Model? = null
    private var speech: SpeechService? = null
    private var tts: TextToSpeech? = null
    private var ttsReady = false
    private var speaking = 0
    private var pausedByApp = false
    private var starting = false

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        when (intent?.action) {
            ACTION_PAUSE -> { pausedByApp = true; applyPause(); return START_STICKY }
            ACTION_RESUME -> { pausedByApp = false; applyPause(); return START_STICKY }
        }
        if (!store.wakeWord || checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            stopSelf()
            return START_NOT_STICKY
        }
        try {
            goForeground("Preparando a voz…")
        } catch (e: Exception) {
            // Android 12+: o microfone em segundo plano só pode começar com o app aberto. Volta ao abrir o app.
            Log.w(TAG, "não pude iniciar em segundo plano: ${e.message}")
            stopSelf()
            return START_NOT_STICKY
        }
        if (speech == null && !starting) {
            starting = true
            worker.execute(::prepare)
        }
        return START_STICKY
    }

    override fun onDestroy() {
        running = false
        speech?.stop(); speech?.shutdown(); speech = null
        model?.close(); model = null
        tts?.shutdown()
        worker.shutdownNow()
        super.onDestroy()
    }

    private fun goForeground(text: String) {
        val n = notification(this, "Sexta-Feira está ouvindo", text)
        if (Build.VERSION.SDK_INT >= 30) startForeground(NOTIF_ID, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE)
        else startForeground(NOTIF_ID, n)
    }

    private fun status(text: String) {
        getSystemService(NotificationManager::class.java).notify(NOTIF_ID, notification(this, "Sexta-Feira está ouvindo", text))
        MainActivity.assistantChanged(this, text)
    }

    // ------------------------------------------------------------------ preparo
    private fun prepare() {
        try {
            val dir = VoiceModel.ensure(this) { pct -> status("Baixando a voz offline: $pct%") }
            status("Carregando a voz…")
            val m = Model(dir.absolutePath)
            main.post {
                try {
                    model = m
                    val rec = Recognizer(m, 16000.0f)
                    speech = SpeechService(rec, 16000.0f).also { it.startListening(this) }
                    running = true
                    applyPause()
                    status("Diga “Sexta-Feira” e o pedido.")
                    api.let { worker.execute { it.refreshWakeConfig() } }
                } catch (e: Exception) {
                    fail("Não consegui abrir o microfone: ${e.message}")
                } finally { starting = false }
            }
        } catch (e: Exception) {
            starting = false
            fail(e.message ?: "Falha ao preparar a voz.")
        }
    }

    private fun fail(text: String) {
        Log.w(TAG, text)
        store.wakeWord = false
        MainActivity.assistantChanged(this, text)
        main.post { stopSelf() }
    }

    /** O microfone fica pausado enquanto ela fala (para não ouvir a si mesma) ou enquanto o app usa o microfone. */
    private fun applyPause() = main.post { speech?.setPause(pausedByApp || speaking > 0) }

    // ------------------------------------------------------------------ o que ela ouve
    override fun onResult(hypothesis: String?) {
        val text = runCatching { JSONObject(hypothesis ?: "{}").optString("text") }.getOrDefault("")
        if (text.isBlank()) return
        when (val h = gate.hear(text)) {
            Heard.Ignore -> {}
            Heard.Armed -> { beep(); say("Sim?") }
            Heard.Cancelled -> say("Tudo bem.")
            is Heard.Command -> { beep(); handle(h.text) }
        }
    }

    override fun onFinalResult(hypothesis: String?) = onResult(hypothesis)
    override fun onPartialResult(hypothesis: String?) {}
    override fun onError(exception: Exception?) { fail("O microfone parou: ${exception?.message}") }
    override fun onTimeout() {}

    private fun handle(text: String) {
        status("Entendi: “$text”")
        worker.execute {
            if (isWakePcRequest(text)) {
                say(Waker(store, api).wakePc())
                return@execute
            }
            try {
                val r = api.request(text)
                val st = r.optString("status")
                val detail = r.optString("detail").takeIf { it.isNotBlank() && it != "null" }
                val summary = r.optString("summary")
                val where = r.optString("target_name").takeIf { it.isNotBlank() && it != "null" }?.let { " no $it" } ?: ""
                when (st) {
                    "rejected" -> { say(detail ?: "Não consegui fazer isso."); return@execute }
                    "pending_confirmation" -> { say("Preciso que você confirme no PC: $summary."); return@execute }
                    else -> say("Certo. $summary$where.")
                }
                follow(r.optString("id"))
            } catch (e: Exception) {
                say(e.message ?: "Não consegui falar com o PC.")
            }
        }
    }

    /** Acompanha o pedido por até 25 s e fala quando terminar. */
    private fun follow(id: String) {
        if (id.isBlank()) return
        val until = System.currentTimeMillis() + 25_000
        while (System.currentTimeMillis() < until) {
            Thread.sleep(1200)
            val c = runCatching { api.command(id) }.getOrNull() ?: continue
            when (c.optString("status")) {
                "done" -> { say("Pronto."); return }
                "failed", "lost", "expired", "cancelled", "rejected" -> {
                    say("Não deu certo. " + c.optString("detail", "")); return
                }
            }
        }
    }

    // ------------------------------------------------------------------ fala
    private fun beep() = runCatching {
        ToneGenerator(AudioManager.STREAM_NOTIFICATION, 60).startTone(ToneGenerator.TONE_PROP_ACK, 150)
    }

    private fun say(raw: String) = main.post {
        val text = forSpeech(raw)
        if (text.isEmpty()) return@post
        status(text)
        val engine = tts
        if (engine == null) {
            tts = TextToSpeech(this) { ok ->
                ttsReady = ok == TextToSpeech.SUCCESS
                if (ttsReady) {
                    tts?.language = Locale("pt", "BR")
                    tts?.setOnUtteranceProgressListener(object : UtteranceProgressListener() {
                        override fun onStart(id: String) {}
                        override fun onDone(id: String) { main.post { speaking = maxOf(0, speaking - 1); applyPause() } }
                        @Deprecated("API antiga") override fun onError(id: String) = onDone(id)
                    })
                    speakNow(text)
                }
            }
        } else if (ttsReady) speakNow(text)
    }

    private fun speakNow(text: String) {
        speaking++
        applyPause()
        tts?.speak(text, TextToSpeech.QUEUE_ADD, null, "v" + System.nanoTime())
    }

    companion object {
        const val ACTION_PAUSE = "pause"
        const val ACTION_RESUME = "resume"
        private const val NOTIF_ID = 42
        private const val TAG = "SextaVoz"
        @Volatile var running = false
            private set

        fun start(ctx: Context) = ctx.startForegroundService(Intent(ctx, VoiceService::class.java))
        fun stop(ctx: Context) { ctx.stopService(Intent(ctx, VoiceService::class.java)) }
        fun pause(ctx: Context, on: Boolean) {
            if (!running) return
            ctx.startService(Intent(ctx, VoiceService::class.java).setAction(if (on) ACTION_PAUSE else ACTION_RESUME))
        }
    }
}
