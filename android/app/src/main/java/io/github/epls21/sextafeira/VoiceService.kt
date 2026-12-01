package io.github.epls21.sextafeira

import android.Manifest
import android.annotation.SuppressLint
import android.app.NotificationManager
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.content.pm.ServiceInfo
import android.media.AudioFormat
import android.media.AudioManager
import android.media.AudioRecord
import android.media.MediaPlayer
import android.media.MediaRecorder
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
import org.vosk.SpeakerModel as SpkModel
import java.io.File
import java.util.Locale
import java.util.concurrent.Executors

/**
 * Fica ouvindo "Sexta-Feira" (ou duas palmas) o tempo todo, também com a tela apagada, e conversa pelo
 * próprio celular: ouve o pedido, manda ao PC e fala a resposta com a MESMA voz escolhida no PC.
 * Reconhecimento offline (Vosk) e, se ligado nos Ajustes, só a voz do dono ativa (vetor de locutor).
 */
class VoiceService : Service() {
    private val store by lazy { Store(this) }
    private val api by lazy { CoreApi(store) }
    private val main = Handler(Looper.getMainLooper())
    private val worker = Executors.newSingleThreadExecutor()
    private val gate = WakeGate()
    private val claps = ClapDetector()
    @Volatile private var loop: Thread? = null
    @Volatile private var mutedUntil = 0L
    @Volatile private var pausedByApp = false
    private var starting = false
    private var tts: TextToSpeech? = null
    private var ttsReady = false
    private var player: MediaPlayer? = null

    // "só a minha voz" (vem do PC; guardado para funcionar com o PC desligado)
    @Volatile private var check: JSONObject? = null
    @Volatile private var checkAt = 0L
    @Volatile private var enrolling: MutableList<List<Double>>? = null

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        when (intent?.action) {
            ACTION_PAUSE -> { pausedByApp = true; return START_STICKY }
            ACTION_RESUME -> { pausedByApp = false; return START_STICKY }
        }
        val enroll = intent?.action == ACTION_ENROLL
        if ((!store.wakeWord && !enroll && loop == null) ||
            checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            stopSelf()
            return START_NOT_STICKY
        }
        try {
            goForeground(if (enroll) "Gravando a sua voz…" else "Preparando a voz…")
        } catch (e: Exception) {
            // Android 12+: o microfone em segundo plano só pode começar com o app aberto. Volta ao abrir o app.
            Log.w(TAG, "não pude iniciar em segundo plano: ${e.message}")
            stopSelf()
            return START_NOT_STICKY
        }
        if (enroll) {
            enrolling = mutableListOf()
            enrollStatus()
        }
        if (loop == null && !starting) {
            starting = true
            worker.execute(::prepare)
        }
        return START_STICKY
    }

    override fun onDestroy() {
        running = false
        loop?.interrupt()
        loop = null
        tts?.shutdown()
        player?.release()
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
            val dir = SpeechModel.ensure(this) { pct -> status("Baixando a voz offline: $pct%") }
            val spkDir: File? = runCatching { SpeakerModel.ensure(this) { pct -> status("Baixando o reconhecimento da sua voz: $pct%") } }
                .onFailure { Log.w(TAG, "modelo de locutor indisponível: ${it.message}") }.getOrNull()
            status("Carregando a voz…")
            val model = Model(dir.absolutePath)
            val spk = spkDir?.let { SpkModel(it.absolutePath) }
            refreshCheck(force = true)
            val t = Thread({ listen(model, spk) }, "sexta-ouvido")
            loop = t
            running = true
            t.start()
            status(if (enrolling != null) enrollPrompt() else "Diga “Sexta-Feira” ou bata duas palmas.")
        } catch (e: Exception) {
            fail(e.message ?: "Falha ao preparar a voz.")
        } finally {
            starting = false
        }
    }

    private fun fail(text: String) {
        Log.w(TAG, text)
        store.wakeWord = false
        MainActivity.assistantChanged(this, text)
        main.post { stopSelf() }
    }

    @SuppressLint("MissingPermission") // conferida em onStartCommand
    private fun listen(model: Model, spk: SpkModel?) {
        val rate = 16000
        val min = AudioRecord.getMinBufferSize(rate, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT)
        val rec = AudioRecord(MediaRecorder.AudioSource.VOICE_RECOGNITION, rate, AudioFormat.CHANNEL_IN_MONO,
            AudioFormat.ENCODING_PCM_16BIT, maxOf(min, 8000))
        val recognizer = if (spk != null) Recognizer(model, rate.toFloat(), spk) else Recognizer(model, rate.toFloat())
        val buf = ByteArray(4000)
        try {
            rec.startRecording()
            if (rec.recordingState != AudioRecord.RECORDSTATE_RECORDING) throw IllegalStateException("o microfone está em uso")
            while (!Thread.currentThread().isInterrupted) {
                val n = rec.read(buf, 0, buf.size)
                if (n <= 0) continue
                if (pausedByApp || System.currentTimeMillis() < mutedUntil) continue
                if (enrolling == null && claps.feed(buf, n)) {
                    gate.armNow()
                    main.post { onClap() }
                    continue
                }
                if (recognizer.acceptWaveForm(buf, n)) {
                    val res = JSONObject(recognizer.result)
                    val text = res.optString("text")
                    if (text.isNotBlank()) {
                        val vec = res.optJSONArray("spk")?.let { a -> (0 until a.length()).map { a.getDouble(it) } }
                        main.post { onSentence(text, vec) }
                    }
                }
            }
        } catch (e: Exception) {
            if (!Thread.currentThread().isInterrupted) fail("O microfone parou: ${e.message}")
        } finally {
            runCatching { rec.stop() }
            rec.release()
            recognizer.close()
            spk?.close()
            model.close()
        }
    }

    // ------------------------------------------------------------------ o que ela ouve
    private fun onClap() {
        beep()
        say(reply())
    }

    private fun reply(): String {
        val nome = check?.optString("call_name")?.takeIf { it.isNotBlank() } ?: "senhor"
        return listOf("Às suas ordens, $nome.", "Pois não, $nome?", "Estou ouvindo, $nome.", "Sim, $nome?").random()
    }

    private fun onSentence(text: String, vec: List<Double>?) {
        enrolling?.let { list ->
            if (hasWakeWord(text) && vec != null) {
                list += vec
                if (list.size >= ENROLL_PHRASES.size) finishEnroll(list) else enrollStatus()
            }
            return
        }
        val h = gate.hear(text)
        if (h == Heard.Ignore) return
        if (!isOwner(vec)) {
            gate.disarm()
            status("Ouvi “Sexta-Feira”, mas não reconheci a sua voz.")
            return
        }
        when (h) {
            Heard.Armed -> { beep(); say(reply()) }
            Heard.Cancelled -> say("Tudo bem.")
            is Heard.Command -> { beep(); handle(h.text) }
            Heard.Ignore -> {}
        }
    }

    private fun isOwner(vec: List<Double>?): Boolean {
        refreshCheck()
        val c = check?.optJSONObject("check") ?: return true
        if (!c.optBoolean("only_my_voice")) return true
        val p = c.optJSONArray("print") ?: return true
        if (vec == null) return false
        val print = (0 until p.length()).map { p.getDouble(it) }
        return cosine(vec, print) >= c.optDouble("threshold", 0.6)
    }

    /** Pega no PC os ajustes de "só a minha voz" a cada 5 min (e guarda para quando o PC estiver desligado). */
    private fun refreshCheck(force: Boolean = false) {
        if (check == null) check = store.voiceCheck
        if (!force && System.currentTimeMillis() - checkAt < 5 * 60_000) return
        checkAt = System.currentTimeMillis()
        worker.execute {
            runCatching { api.settings() }.getOrNull()?.let { check = it; store.voiceCheck = it }
        }
    }

    // ------------------------------------------------------------------ gravar a voz do dono
    private fun enrollPrompt(): String {
        val n = enrolling?.size ?: 0
        return "Diga: “${ENROLL_PHRASES[n % ENROLL_PHRASES.size]}” (${n}/${ENROLL_PHRASES.size})"
    }

    private fun enrollStatus() {
        val p = enrollPrompt()
        status(p)
        MainActivity.enrollChanged(this, p)
    }

    private fun finishEnroll(vectors: List<List<Double>>) {
        enrolling = null
        worker.execute {
            val msg = try {
                api.sendVoiceprint(vectors)
                checkAt = 0; refreshCheck(force = true)
                "Pronto! Sua voz foi gravada."
            } catch (e: Exception) { "Não consegui salvar a sua voz: ${e.message}" }
            MainActivity.enrollChanged(this, msg)
            say(msg.substringBefore(":"))
            if (!store.wakeWord) main.postDelayed({ stopSelf() }, 4000)
            else status("Diga “Sexta-Feira” ou bata duas palmas.")
        }
    }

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
                    "done", "failed" -> { say(detail ?: "Pronto."); return@execute }   // respostas da própria Sexta-Feira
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

    // ------------------------------------------------------------------ fala (voz do PC; Android se o PC estiver fora)
    private fun beep() = runCatching {
        ToneGenerator(AudioManager.STREAM_NOTIFICATION, 60).startTone(ToneGenerator.TONE_PROP_ACK, 150)
    }

    private fun say(raw: String) {
        val text = forSpeech(raw)
        if (text.isEmpty()) return
        main.post { status(text) }
        Thread {
            val audio = runCatching { api.voiceAudio(text) }.getOrNull()
            main.post { if (audio != null) playPcVoice(audio, text) else sayAndroid(text) }
        }.start()
    }

    private fun playPcVoice(audio: ByteArray, text: String) {
        try {
            val f = File(cacheDir, "fala.wav").apply { writeBytes(audio) }
            player?.release()
            player = MediaPlayer().apply {
                setDataSource(f.absolutePath)
                prepare()
                mutedUntil = System.currentTimeMillis() + duration + 500
                setOnCompletionListener { mutedUntil = System.currentTimeMillis() + 300 }
                start()
            }
        } catch (e: Exception) {
            sayAndroid(text)
        }
    }

    private fun sayAndroid(text: String) {
        val engine = tts
        if (engine == null) {
            tts = TextToSpeech(this) { ok ->
                ttsReady = ok == TextToSpeech.SUCCESS
                if (ttsReady) {
                    tts?.language = Locale("pt", "BR")
                    tts?.setOnUtteranceProgressListener(object : UtteranceProgressListener() {
                        override fun onStart(id: String) {}
                        override fun onDone(id: String) { mutedUntil = System.currentTimeMillis() + 300 }
                        @Deprecated("API antiga") override fun onError(id: String) = onDone(id)
                    })
                    speakNow(text)
                }
            }
        } else if (ttsReady) speakNow(text)
    }

    private fun speakNow(text: String) {
        mutedUntil = System.currentTimeMillis() + 60_000   // até terminar de falar (onDone libera)
        tts?.speak(text, TextToSpeech.QUEUE_ADD, null, "v" + System.nanoTime())
    }

    companion object {
        const val ACTION_PAUSE = "pause"
        const val ACTION_RESUME = "resume"
        const val ACTION_ENROLL = "enroll"
        private const val NOTIF_ID = 42
        private const val TAG = "SextaVoz"
        @Volatile var running = false
            private set

        fun start(ctx: Context) = ctx.startForegroundService(Intent(ctx, VoiceService::class.java))
        fun stop(ctx: Context) { ctx.stopService(Intent(ctx, VoiceService::class.java)) }
        fun enroll(ctx: Context) = ctx.startForegroundService(Intent(ctx, VoiceService::class.java).setAction(ACTION_ENROLL))
        fun pause(ctx: Context, on: Boolean) {
            if (!running) return
            ctx.startService(Intent(ctx, VoiceService::class.java).setAction(if (on) ACTION_PAUSE else ACTION_RESUME))
        }
    }
}
