package io.github.epls21.sextafeira

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder
import android.os.PowerManager
import android.util.Log
import org.json.JSONObject
import java.io.BufferedInputStream
import java.net.InetAddress
import java.net.ServerSocket
import java.net.Socket
import java.util.concurrent.Executors

/**
 * Retransmissor: o celular que fica em casa (ex.: S20 FE no carregador) recebe, pela rede Tailscale,
 * o pedido assinado "ligue o PC" do outro celular e manda o pacote mágico na rede Wi-Fi de casa.
 *
 * Segurança: escuta SÓ no endereço do Tailscale (nunca no Wi-Fi nem na internet), aceita só
 * POST /wake com assinatura válida (chave entregue pelo PC), e não faz mais nada.
 */
class RelayService : Service() {
    private val store by lazy { Store(this) }
    private val pool = Executors.newFixedThreadPool(3)
    @Volatile private var running = false
    @Volatile private var server: ServerSocket? = null
    private var auth: RelayAuth? = null
    private var authKey = ""
    private var serverThread: Thread? = null

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP || !store.relay) {
            stopSelf()
            return START_NOT_STICKY
        }
        try {
            goForeground("Pronto para ligar o PC quando você pedir.")
        } catch (e: Exception) {
            Log.w(TAG, "não pude iniciar: ${e.message}")
            stopSelf()
            return START_NOT_STICKY
        }
        if (!running) {
            running = true
            serverThread = Thread(::serve, "sexta-relay").also { it.start() }
        }
        return START_STICKY
    }

    override fun onDestroy() {
        running = false
        runCatching { server?.close() }
        pool.shutdownNow()
        super.onDestroy()
    }

    private fun goForeground(text: String) {
        val n = notification(this, "Sexta-Feira liga o PC", text)
        if (Build.VERSION.SDK_INT >= 34) startForeground(NOTIF_ID, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE)
        else startForeground(NOTIF_ID, n)
    }

    private fun update(text: String) = getSystemService(NotificationManager::class.java)
        .notify(NOTIF_ID, notification(this, "Sexta-Feira liga o PC", text))

    private fun serve() {
        var lastRegister = 0L
        while (running) {
            val addr = Waker.tailscaleAddress()
            if (addr == null) {
                update("Aguardando o Tailscale ligar neste celular…")
                sleep(15_000)
                continue
            }
            if (System.currentTimeMillis() - lastRegister > REGISTER_EVERY_MS) {
                if (register(addr)) lastRegister = System.currentTimeMillis()
            }
            try {
                ServerSocket(PORT, 8, addr).use { ss ->
                    server = ss
                    ss.soTimeout = 60_000 // acorda de tempos em tempos para conferir o endereço e renovar o registro
                    update("Pronto para ligar o PC (${addr.hostAddress}).")
                    while (running) {
                        val client = try { ss.accept() } catch (e: java.net.SocketTimeoutException) { null }
                        if (client != null) pool.execute { handle(client) }
                        if (Waker.tailscaleAddress() != addr) break
                        if (System.currentTimeMillis() - lastRegister > REGISTER_EVERY_MS && register(addr)) {
                            lastRegister = System.currentTimeMillis()
                        }
                    }
                }
            } catch (e: Exception) {
                if (!running) break
                Log.w(TAG, "servidor parou: ${e.message}")
                update("Não consegui abrir a porta $PORT: ${e.message}")
                sleep(10_000)
            }
        }
    }

    /** Conta ao PC (se estiver ligado) onde este celular atende e pega a chave/MAC atualizados. */
    private fun register(addr: InetAddress): Boolean = runCatching {
        val res = CoreApi(store).registerRelay(addr.hostAddress ?: return false, PORT)
        store.wakeConfig = res
        true
    }.getOrDefault(false)

    private fun handle(sock: Socket) {
        val wl = getSystemService(PowerManager::class.java)
            .newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "sexta:relay").apply { acquire(10_000) }
        try {
            sock.use { s ->
                s.soTimeout = 5000
                val input = BufferedInputStream(s.getInputStream())
                val head = readHead(input) ?: return respond(s, 400, false, "Pedido inválido.")
                val requestLine = head.lineSequence().firstOrNull() ?: ""
                if (!requestLine.startsWith("POST /wake ")) return respond(s, 404, false, "Não encontrado.")
                val length = Regex("(?im)^content-length:\\s*(\\d+)").find(head)?.groupValues?.get(1)?.toIntOrNull() ?: 0
                if (length !in 1..2048) return respond(s, 413, false, "Pedido grande demais.")
                val body = ByteArray(length)
                var read = 0
                while (read < length) {
                    val n = input.read(body, read, length - read)
                    if (n < 0) break
                    read += n
                }
                val json = runCatching { JSONObject(String(body, 0, read)) }.getOrNull()
                    ?: return respond(s, 400, false, "Pedido inválido.")
                val cfg = store.wakeConfig ?: return respond(s, 503, false, "Este celular ainda não sabe ligar o PC.")
                val key = cfg.optString("key")
                if (key != authKey) { auth = RelayAuth(key); authKey = key }
                val ok = auth!!.verify(json.optLong("ts"), json.optString("nonce"), json.optString("sig"))
                if (!ok) {
                    Log.w(TAG, "pedido recusado (assinatura inválida) de ${s.inetAddress.hostAddress}")
                    return respond(s, 401, false, "Assinatura inválida.")
                }
                val sent = Waker.sendLocal(cfg.stringList("macs"))
                update("Último pedido: ligar o PC (${java.text.DateFormat.getTimeInstance().format(java.util.Date())}).")
                if (sent > 0) respond(s, 200, true, "Sinal enviado ao PC.")
                else respond(s, 503, false, "Estou sem Wi-Fi em casa.")
            }
        } catch (e: Exception) {
            Log.w(TAG, "falha ao atender: ${e.message}")
        } finally {
            if (wl.isHeld) wl.release()
        }
    }

    private fun readHead(input: BufferedInputStream): String? {
        val buf = StringBuilder()
        while (buf.length < 4096) {
            val c = input.read()
            if (c < 0) return null
            buf.append(c.toChar())
            if (buf.endsWith("\r\n\r\n")) return buf.toString()
        }
        return null
    }

    private fun respond(s: Socket, code: Int, ok: Boolean, detail: String) {
        val body = JSONObject().put("ok", ok).put("detail", detail).toString().toByteArray()
        val reason = mapOf(200 to "OK", 400 to "Bad Request", 401 to "Unauthorized", 404 to "Not Found",
            413 to "Payload Too Large", 503 to "Service Unavailable")[code] ?: "Error"
        val head = "HTTP/1.1 $code $reason\r\nContent-Type: application/json\r\nContent-Length: ${body.size}\r\n" +
            "Connection: close\r\n\r\n"
        s.getOutputStream().apply { write(head.toByteArray()); write(body); flush() }
    }

    private fun sleep(ms: Long) = runCatching { Thread.sleep(ms) }

    companion object {
        const val PORT = 8799
        const val ACTION_STOP = "stop"
        private const val NOTIF_ID = 41
        private const val REGISTER_EVERY_MS = 30 * 60_000L
        private const val TAG = "SextaRelay"

        fun start(ctx: Context) = ctx.startForegroundService(Intent(ctx, RelayService::class.java))
        fun stop(ctx: Context) { ctx.stopService(Intent(ctx, RelayService::class.java)) }
    }
}

const val SERVICE_CHANNEL = "sexta-servico"

fun ensureServiceChannel(ctx: Context) {
    ctx.getSystemService(NotificationManager::class.java).createNotificationChannel(
        NotificationChannel(SERVICE_CHANNEL, "Sexta-Feira em segundo plano", NotificationManager.IMPORTANCE_LOW)
    )
}

fun notification(ctx: Context, title: String, text: String): Notification {
    ensureServiceChannel(ctx)
    val open = PendingIntent.getActivity(ctx, 0, Intent(ctx, MainActivity::class.java),
        PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
    return Notification.Builder(ctx, SERVICE_CHANNEL)
        .setSmallIcon(R.mipmap.ic_launcher)
        .setContentTitle(title)
        .setContentText(text)
        .setContentIntent(open)
        .setOngoing(true)
        .build()
}
