package io.github.epls21.sextafeira

import android.content.Context
import org.json.JSONArray
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL

/** Preferências privadas do app (só este app lê). */
class Store(context: Context) {
    private val p = context.applicationContext.getSharedPreferences("sexta", Context.MODE_PRIVATE)

    var base: String?
        get() = p.getString("base", null)
        set(v) = p.edit().putString("base", v).apply()
    var token: String?
        get() = p.getString("token", null)
        set(v) = p.edit().putString("token", v).apply()
    var deviceName: String
        get() = p.getString("name", "") ?: ""
        set(v) = p.edit().putString("name", v).apply()
    var wakeWord: Boolean
        get() = p.getBoolean("wake_word", false)
        set(v) = p.edit().putBoolean("wake_word", v).apply()
    var relay: Boolean
        get() = p.getBoolean("relay", false)
        set(v) = p.edit().putBoolean("relay", v).apply()

    /** Cópia do que o PC entregou para ligá-lo depois (quando ele estiver desligado não dá para perguntar). */
    var wakeConfig: JSONObject?
        get() = p.getString("wake_cfg", null)?.let { runCatching { JSONObject(it) }.getOrNull() }
        set(v) = p.edit().putString("wake_cfg", v?.toString()).apply()

    /** Últimos ajustes de "só a minha voz" vindos do PC (para valer com o PC desligado). */
    var voiceCheck: JSONObject?
        get() = p.getString("voice_check", null)?.let { runCatching { JSONObject(it) }.getOrNull() }
        set(v) = p.edit().putString("voice_check", v?.toString()).apply()

    fun forget() = p.edit().remove("base").remove("token").remove("name").remove("wake_cfg").remove("voice_check")
        .putBoolean("wake_word", false).putBoolean("relay", false).apply()

    val paired: Boolean get() = base != null && token != null
}

class CoreError(message: String, val status: Int = 0) : Exception(message)

/** Conversa com o Core do PC por HTTPS (Tailscale) usando o token deste celular. */
class CoreApi(private val store: Store) {
    fun request(text: String): JSONObject = call("POST", "/api/device/request", JSONObject().put("text", text))
    fun command(id: String): JSONObject = call("GET", "/api/device/commands/$id")
    fun wakeConfig(): JSONObject = call("GET", "/api/device/wake")
    fun registerRelay(address: String, port: Int): JSONObject =
        call("POST", "/api/device/relay", JSONObject().put("address", address).put("port", port))
    fun unregisterRelay(): JSONObject = call("DELETE", "/api/device/relay")
    fun settings(): JSONObject = call("GET", "/api/settings")
    fun sendVoiceprint(vectors: List<List<Double>>): JSONObject =
        call("POST", "/api/settings/voiceprint", JSONObject().put("vectors", JSONArray(vectors.map { JSONArray(it) })))

    /** Áudio WAV com a voz escolhida no PC (a mesma do PC). */
    fun voiceAudio(text: String): ByteArray {
        val base = store.base ?: throw CoreError("Sem PC.")
        val c = URL("$base/api/tts").openConnection() as HttpURLConnection
        try {
            c.requestMethod = "POST"
            c.connectTimeout = 4000; c.readTimeout = 15000
            c.doOutput = true
            c.setRequestProperty("Authorization", "Bearer ${store.token}")
            c.setRequestProperty("Content-Type", "application/json")
            c.outputStream.use { it.write(JSONObject().put("text", text).toString().toByteArray()) }
            if (c.responseCode != 200) throw CoreError("O PC não gerou a voz (${c.responseCode}).", c.responseCode)
            val bytes = c.inputStream.use { it.readBytes() }
            if (bytes.size > 20_000_000) throw CoreError("Áudio grande demais.")
            return bytes
        } finally { c.disconnect() }
    }

    fun alive(timeoutMs: Int = 4000): Boolean = runCatching {
        val c = URL((store.base ?: return false) + "/health").openConnection() as HttpURLConnection
        c.connectTimeout = timeoutMs; c.readTimeout = timeoutMs
        try { c.responseCode == 200 } finally { c.disconnect() }
    }.getOrDefault(false)

    /** Atualiza a cópia local dos dados para ligar o PC. Falha em silêncio (PC desligado). */
    fun refreshWakeConfig(): JSONObject? = runCatching { wakeConfig().also { store.wakeConfig = it } }.getOrNull()

    private fun call(method: String, path: String, body: JSONObject? = null): JSONObject {
        val base = store.base ?: throw CoreError("Este celular ainda não foi conectado ao PC.")
        val token = store.token ?: throw CoreError("Abra o app uma vez para conectar este celular.")
        val c = URL(base + path).openConnection() as HttpURLConnection
        try {
            c.requestMethod = method
            c.connectTimeout = 8000
            c.readTimeout = 15000
            c.setRequestProperty("Authorization", "Bearer $token")
            c.setRequestProperty("Accept", "application/json")
            if (body != null) {
                c.doOutput = true
                c.setRequestProperty("Content-Type", "application/json")
                c.outputStream.use { it.write(body.toString().toByteArray()) }
            }
            val code = try { c.responseCode } catch (e: Exception) {
                throw CoreError("Não consegui falar com o PC. Ele está ligado e com a Sexta-Feira aberta?")
            }
            val text = (if (code < 400) c.inputStream else c.errorStream)?.bufferedReader()?.use { it.readText() } ?: "{}"
            val json = runCatching { JSONObject(text) }.getOrDefault(JSONObject())
            if (code >= 400) throw CoreError(json.optString("error", "O PC recusou o pedido ($code)."), code)
            return json
        } finally {
            c.disconnect()
        }
    }
}

fun JSONObject.stringList(key: String): List<String> {
    val a: JSONArray = optJSONArray(key) ?: return emptyList()
    return (0 until a.length()).map { a.optString(it) }.filter { it.isNotBlank() }
}
