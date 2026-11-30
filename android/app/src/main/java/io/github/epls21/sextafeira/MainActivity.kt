package io.github.epls21.sextafeira

import android.Manifest
import android.annotation.SuppressLint
import android.app.Activity
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.PowerManager
import android.provider.Settings
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import android.speech.tts.TextToSpeech
import android.speech.tts.UtteranceProgressListener
import android.webkit.JavascriptInterface
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebView
import android.webkit.WebViewClient
import com.google.mlkit.vision.barcode.common.Barcode
import com.google.mlkit.vision.codescanner.GmsBarcodeScannerOptions
import com.google.mlkit.vision.codescanner.GmsBarcodeScanning
import org.json.JSONObject
import java.lang.ref.WeakReference
import java.util.Locale

/**
 * App da Sexta-Feira para o celular.
 *
 * 1ª vez: lê o QR Code mostrado no PC (Sexta-Feira → Celular) e abre o link de pareamento.
 * Depois: abre direto o endereço do PC (https://seu-pc.sua-rede.ts.net/m/), pelo Tailscale.
 * A interface é a mesma do PC; este app só acrescenta o que o navegador embutido não tem:
 * reconhecimento de voz, fala e notificações do Android (ponte "SextaNative").
 * 2.1: assistente no celular (ouvir "Sexta-Feira" sempre), ligar o PC à distância e tela de PC desligado.
 */
class MainActivity : Activity() {

    private lateinit var web: WebView
    private val main = Handler(Looper.getMainLooper())
    private var recognizer: SpeechRecognizer? = null
    private var tts: TextToSpeech? = null
    private var ttsReady = false
    private val pendingSpeech = mutableListOf<Pair<String, String>>()
    private var listenAfterPermission = false
    private var wakeAfterPermission = false
    private var enrollAfterPermission = false
    private val store by lazy { Store(this) }

    private val prefs by lazy { getSharedPreferences("sexta", MODE_PRIVATE) }

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        web = WebView(this)
        web.setBackgroundColor(0xFF0B0C14.toInt())
        web.settings.apply {
            javaScriptEnabled = true
            domStorageEnabled = true
            mediaPlaybackRequiresUserGesture = false
            allowFileAccess = false
            allowContentAccess = false
        }
        web.webViewClient = object : WebViewClient() {
            override fun onReceivedError(view: WebView, request: WebResourceRequest, error: WebResourceError) {
                // PC desligado ou sem Tailscale: mostra a tela do próprio app, com "Ligar o PC"
                if (request.isForMainFrame && request.url.scheme == "https" && isOurPage(request.url)) {
                    view.loadUrl("file:///android_asset/offline.html")
                }
            }

            override fun onReceivedHttpError(view: WebView, request: WebResourceRequest,
                                             errorResponse: android.webkit.WebResourceResponse) {
                // Tailscale responde 502 quando a Sexta-Feira do PC está fechada: mesma tela de "PC não respondeu"
                if (request.isForMainFrame && errorResponse.statusCode >= 500 && isOurPage(request.url)) {
                    view.loadUrl("file:///android_asset/offline.html")
                }
            }

            override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
                val url = request.url
                if (isOurPage(url)) return false
                // links para fora (ex.: Baixar Tailscale) abrem no navegador, nunca dentro do app
                runCatching { startActivity(Intent(Intent.ACTION_VIEW, url)) }
                return true
            }
        }
        web.addJavascriptInterface(Bridge(), "SextaNative")
        setContentView(web)
        createNotificationChannel()
        if (savedInstanceState != null) web.restoreState(savedInstanceState) else openHome()
        current = WeakReference(this)
        if (store.paired) Thread { CoreApi(store).refreshWakeConfig() }.start()
        if (store.relay) RelayService.start(this)
        if (store.wakeWord && checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) {
            VoiceService.start(this)
        }
    }

    override fun onSaveInstanceState(outState: Bundle) {
        super.onSaveInstanceState(outState)
        web.saveState(outState)
    }

    @Deprecated("Usado para o botão Voltar em todas as versões do Android")
    override fun onBackPressed() {
        if (web.canGoBack()) web.goBack() else @Suppress("DEPRECATION") super.onBackPressed()
    }

    override fun onDestroy() {
        if (current?.get() === this) current = null
        recognizer?.destroy()
        tts?.shutdown()
        web.destroy()
        super.onDestroy()
    }

    // ------------------------------------------------------------------ navegação
    private fun baseUrl(): String? = prefs.getString("base", null)

    private fun isOurPage(url: Uri): Boolean {
        if (url.scheme == "file" && url.path?.startsWith("/android_asset/") == true) return true
        val base = baseUrl() ?: return false
        val b = Uri.parse(base)
        return url.scheme == b.scheme && url.host == b.host && url.port == b.port
    }

    private fun openHome() {
        val base = baseUrl()
        if (base == null) web.loadUrl("file:///android_asset/welcome.html") else web.loadUrl("$base/m/")
    }

    /** O QR do PC traz https://<pc>.<rede>.ts.net/m/#pair=XXXX-XXXX */
    private fun acceptPairingLink(raw: String): Boolean {
        val uri = runCatching { Uri.parse(raw.trim()) }.getOrNull() ?: return false
        if (uri.scheme != "https" || uri.host.isNullOrBlank()) return false
        if (uri.path?.startsWith("/m") != true) return false
        val port = if (uri.port > 0) ":${uri.port}" else ""
        prefs.edit().putString("base", "https://${uri.host}$port").apply()
        web.clearHistory()
        // carrega de verdade (se só o "#" mudasse, a página aberta não recarregaria)
        val fragment = uri.encodedFragment ?: ""
        web.loadUrl("https://${uri.host}$port/m/?r=${System.currentTimeMillis()}#$fragment")
        return true
    }

    private fun scanQr() {
        val options = GmsBarcodeScannerOptions.Builder()
            .setBarcodeFormats(Barcode.FORMAT_QR_CODE)
            .enableAutoZoom()
            .build()
        GmsBarcodeScanning.getClient(this, options).startScan()
            .addOnSuccessListener { code ->
                val raw = code.rawValue ?: ""
                if (!acceptPairingLink(raw)) emit("scan", "ok" to false, "text" to
                    "Esse QR não é da Sexta-Feira. No PC, abra Celular → Gerar código e leia de novo.")
            }
            .addOnCanceledListener { emit("scan", "ok" to false, "text" to "Leitura cancelada.") }
            .addOnFailureListener { e -> emit("scan", "ok" to false, "text" to
                "Não consegui abrir o leitor de QR: ${e.message}") }
    }

    // ------------------------------------------------------------------ ponte para a página
    private fun emit(type: String, vararg fields: Pair<String, Any?>) {
        val obj = JSONObject().put("type", type)
        for ((k, v) in fields) obj.put(k, v)
        main.post { web.evaluateJavascript("window.sextaNative && window.sextaNative($obj)", null) }
    }

    inner class Bridge {
        @JavascriptInterface fun version(): String = VERSION

        @JavascriptInterface fun scan() = main.post { scanQr() }

        @JavascriptInterface fun forget() = main.post {
            VoiceService.stop(this@MainActivity)
            RelayService.stop(this@MainActivity)
            store.forget()
            web.clearHistory()
            openHome()
        }

        @JavascriptInterface fun listen() = main.post { startListening() }

        @JavascriptInterface fun stopListening() = main.post { recognizer?.stopListening() }

        @JavascriptInterface fun speak(text: String, id: String) = main.post { say(text, id) }

        @JavascriptInterface fun notify(text: String): String = showNotification(text)

        @JavascriptInterface fun canNotify(): Boolean = notificationsAllowed()

        // ---- assistente no celular (2.1)
        @JavascriptInterface fun setDevice(json: String) {
            val o = runCatching { JSONObject(json) }.getOrNull() ?: return
            val token = o.optString("token")
            if (token.length in 20..200) store.token = token
            store.deviceName = o.optString("name").take(40)
            Thread { CoreApi(store).refreshWakeConfig() }.start()
        }

        @JavascriptInterface fun assistant(): String = assistantState(null).toString()

        @JavascriptInterface fun setWakeWord(on: Boolean) = main.post { setWake(on) }

        @JavascriptInterface fun setRelay(on: Boolean) = main.post { setRelayMode(on) }

        @JavascriptInterface fun wakePc() {
            Thread {
                val text = Waker(store).wakePc()
                emitAssistant(text)
                // o Windows leva ~30–90 s para ligar e abrir a Sexta-Feira: quando responder, abre sozinho
                if (!text.startsWith("O PC já está ligado")) {
                    val api = CoreApi(store)
                    val until = System.currentTimeMillis() + 150_000
                    while (System.currentTimeMillis() < until) {
                        Thread.sleep(5000)
                        if (api.alive(3000)) { main.post { openHome() }; return@Thread }
                    }
                    emitAssistant("O PC não ligou. Veja se ele está preparado para ligar pela rede (Wake-on-LAN).")
                }
            }.start()
        }

        @JavascriptInterface fun retry() = main.post { openHome() }

        /** Grava a voz do dono (5 frases com "Sexta-Feira"). */
        @JavascriptInterface fun enrollVoice() = main.post {
            if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
                enrollAfterPermission = true
                requestPermissions(arrayOf(Manifest.permission.RECORD_AUDIO), REQ_WAKE)
            } else VoiceService.enroll(this@MainActivity)
        }

        @JavascriptInterface fun askNotifications() = main.post {
            if (Build.VERSION.SDK_INT >= 33 && !notificationsAllowed()) {
                requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), REQ_NOTIFY)
            }
        }
    }

    // ------------------------------------------------------------------ voz (ouvir)
    private fun startListening() {
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            listenAfterPermission = true
            requestPermissions(arrayOf(Manifest.permission.RECORD_AUDIO), REQ_MIC)
            return
        }
        if (!SpeechRecognizer.isRecognitionAvailable(this)) {
            emit("listen", "state" to "error", "text" to "Este celular não tem reconhecimento de voz instalado (app Google).")
            return
        }
        recognizer?.destroy()
        VoiceService.pause(this, true) // o microfone é um só: o serviço "Sexta-Feira" espera
        recognizer = SpeechRecognizer.createSpeechRecognizer(this).apply {
            setRecognitionListener(object : RecognitionListener {
                override fun onReadyForSpeech(params: Bundle?) = emit("listen", "state" to "start")
                override fun onBeginningOfSpeech() {}
                override fun onRmsChanged(rmsdB: Float) = emit("listen", "state" to "level", "level" to rmsdB.toDouble())
                override fun onBufferReceived(buffer: ByteArray?) {}
                override fun onEndOfSpeech() {}
                override fun onError(error: Int) {
                    VoiceService.pause(this@MainActivity, false)
                    emit("listen", "state" to "error", "text" to speechError(error))
                }
                override fun onResults(results: Bundle) {
                    val text = results.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)?.firstOrNull() ?: ""
                    VoiceService.pause(this@MainActivity, false)
                    emit("listen", "state" to "final", "text" to text)
                }
                override fun onPartialResults(partial: Bundle) {
                    val text = partial.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)?.firstOrNull() ?: ""
                    if (text.isNotBlank()) emit("listen", "state" to "partial", "text" to text)
                }
                override fun onEvent(eventType: Int, params: Bundle?) {}
            })
        }
        val intent = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
            putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
            putExtra(RecognizerIntent.EXTRA_LANGUAGE, "pt-BR")
            putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true)
            putExtra(RecognizerIntent.EXTRA_PREFER_OFFLINE, true)
        }
        recognizer?.startListening(intent)
    }

    private fun speechError(code: Int): String = when (code) {
        SpeechRecognizer.ERROR_NO_MATCH, SpeechRecognizer.ERROR_SPEECH_TIMEOUT -> "Não entendi. Toque no microfone e fale de novo."
        SpeechRecognizer.ERROR_INSUFFICIENT_PERMISSIONS -> "Permita o microfone para a Sexta-Feira nas configurações do celular."
        SpeechRecognizer.ERROR_NETWORK, SpeechRecognizer.ERROR_NETWORK_TIMEOUT -> "Sem internet para reconhecer a voz."
        else -> "O reconhecimento de voz falhou (código $code)."
    }

    // ------------------------------------------------------------------ fala
    private fun say(text: String, id: String) {
        val engine = tts
        if (engine == null) {
            pendingSpeech += text to id
            tts = TextToSpeech(this) { status ->
                ttsReady = status == TextToSpeech.SUCCESS
                if (ttsReady) {
                    tts?.language = Locale("pt", "BR")
                    tts?.setOnUtteranceProgressListener(object : UtteranceProgressListener() {
                        override fun onStart(utteranceId: String) = emit("speak", "id" to utteranceId, "ok" to true)
                        override fun onDone(utteranceId: String) {}
                        @Deprecated("Exigido pela API antiga")
                        override fun onError(utteranceId: String) = emit("speak", "id" to utteranceId, "ok" to false)
                    })
                }
                val queued = pendingSpeech.toList()
                pendingSpeech.clear()
                for ((t, i) in queued) {
                    if (ttsReady) tts?.speak(t, TextToSpeech.QUEUE_ADD, null, i)
                    else emit("speak", "id" to i, "ok" to false)
                }
            }
            return
        }
        if (!ttsReady) { pendingSpeech += text to id; return }
        engine.speak(text, TextToSpeech.QUEUE_ADD, null, id)
    }

    // ------------------------------------------------------------------ notificações
    private fun createNotificationChannel() {
        val nm = getSystemService(NotificationManager::class.java)
        nm.createNotificationChannel(
            NotificationChannel(CHANNEL, getString(R.string.notif_channel), NotificationManager.IMPORTANCE_HIGH)
        )
    }

    private fun notificationsAllowed(): Boolean =
        Build.VERSION.SDK_INT < 33 ||
            checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED

    private fun showNotification(text: String): String {
        if (!notificationsAllowed()) return "denied"
        val n = Notification.Builder(this, CHANNEL)
            .setSmallIcon(R.mipmap.ic_launcher)
            .setContentTitle("Sexta-Feira")
            .setContentText(text)
            .setStyle(Notification.BigTextStyle().bigText(text))
            .setAutoCancel(true)
            .build()
        getSystemService(NotificationManager::class.java).notify((System.currentTimeMillis() % 100000).toInt(), n)
        return "ok"
    }

    override fun onRequestPermissionsResult(requestCode: Int, permissions: Array<out String>, grantResults: IntArray) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        val granted = grantResults.isNotEmpty() && grantResults[0] == PackageManager.PERMISSION_GRANTED
        if (requestCode == REQ_MIC) {
            if (granted && listenAfterPermission) startListening()
            else if (!granted) emit("listen", "state" to "error", "text" to "Sem permissão do microfone.")
            listenAfterPermission = false
        }
        if (requestCode == REQ_NOTIFY) emit("notify-permission", "ok" to granted)
        if (requestCode == REQ_WAKE) {
            if (granted && enrollAfterPermission) VoiceService.enroll(this)
            enrollAfterPermission = false
            if (granted && wakeAfterPermission) setWake(true)
            else if (!granted) emitAssistant("Sem permissão do microfone, não consigo ouvir “Sexta-Feira”.")
            wakeAfterPermission = false
        }
    }

    // ------------------------------------------------------------------ assistente (2.1)
    private fun setWake(on: Boolean) {
        if (!on) {
            store.wakeWord = false
            VoiceService.stop(this)
            emitAssistant("Não estou mais ouvindo em segundo plano.")
            return
        }
        val missing = listOfNotNull(
            Manifest.permission.RECORD_AUDIO.takeIf { checkSelfPermission(it) != PackageManager.PERMISSION_GRANTED },
            Manifest.permission.POST_NOTIFICATIONS.takeIf { Build.VERSION.SDK_INT >= 33 && !notificationsAllowed() },
        )
        if (missing.isNotEmpty()) {
            wakeAfterPermission = true
            requestPermissions(missing.toTypedArray(), REQ_WAKE)
            return
        }
        store.wakeWord = true
        askBatteryExemption()
        VoiceService.start(this)
        emitAssistant(if (SpeechModel.ready(this)) "Ouvindo “Sexta-Feira”." else
            "Baixando a voz offline (~31 MB, só na primeira vez)…")
    }

    private fun setRelayMode(on: Boolean) {
        store.relay = on
        if (!on) {
            RelayService.stop(this)
            Thread { runCatching { CoreApi(store).unregisterRelay() } }.start()
            emitAssistant("Este celular não liga mais o PC à distância.")
            return
        }
        if (Waker.tailscaleAddress() == null) {
            emitAssistant("Ligue o Tailscale neste celular; assim que ele conectar, este celular passa a ligar o PC.")
        } else emitAssistant("Este celular liga o PC. Deixe-o em casa, no Wi-Fi e no carregador.")
        askBatteryExemption()
        if (Build.VERSION.SDK_INT >= 33 && !notificationsAllowed()) {
            requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), REQ_NOTIFY)
        }
        RelayService.start(this)
    }

    /** Sem isso o Android pode suspender a escuta/o retransmissor com a tela apagada. Abre a tela do sistema. */
    @SuppressLint("BatteryLife")
    private fun askBatteryExemption() {
        val pm = getSystemService(PowerManager::class.java)
        if (pm.isIgnoringBatteryOptimizations(packageName)) return
        runCatching {
            startActivity(Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, Uri.parse("package:$packageName")))
        }
    }

    private fun assistantState(text: String?): JSONObject {
        val o = JSONObject().put("type", "assistant").put("wake", store.wakeWord).put("relay", store.relay)
        val cfg = store.wakeConfig
        val note = text ?: when {
            store.relay && cfg?.optBoolean("is_relay") == true -> "Este celular liga o PC (fica em casa)."
            store.relay -> "Este celular vai ligar o PC assim que o Tailscale conectar."
            cfg?.optString("relay_name", "")?.let { it.isNotBlank() && it != "null" } == true ->
                "Para ligar o PC fora de casa, uso o ${cfg.optString("relay_name")}."
            else -> "Para ligar o PC fora de casa, ative “Este celular fica em casa” no outro celular."
        }
        return o.put("text", note)
    }

    private fun emitAssistant(text: String) {
        val o = assistantState(text)
        main.post { web.evaluateJavascript("window.sextaNative && window.sextaNative($o)", null) }
    }

    companion object {
        private const val CHANNEL = "sexta-avisos"
        private const val REQ_MIC = 1
        private const val REQ_NOTIFY = 2
        private const val REQ_WAKE = 3
        const val VERSION = "2.2.1"

        @Volatile private var current: WeakReference<MainActivity>? = null

        /** Os serviços avisam a página (se o app estiver aberto). */
        fun assistantChanged(ctx: android.content.Context, text: String) {
            current?.get()?.emitAssistant(text)
        }

        fun enrollChanged(ctx: android.content.Context, text: String) {
            current?.get()?.emit("enroll", "text" to text)
        }
    }
}
