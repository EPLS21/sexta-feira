package io.github.epls21.sextafeira

import android.content.Context
import java.io.File
import java.net.HttpURLConnection
import java.net.URL
import java.util.zip.ZipInputStream

/**
 * Modelo de voz offline (Vosk, português, ~31 MB). É baixado uma vez e fica no armazenamento privado do app.
 * O reconhecimento roda no próprio celular: o áudio não sai do aparelho.
 */
/** Modelo de reconhecimento de locutor (~13 MB): só a voz do dono ativa a Sexta-Feira. */
object SpeakerModel : VoiceModel(
    "vosk-model-spk-0.4",
    listOf("https://alphacephei.com/vosk/models/vosk-model-spk-0.4.zip"),
    "a74d8f51144484813e16af689bb0f916b7a111e2347f467c4933c1166097b5a7",
    listOf("final.ext.raw", "mean.vec"),
)

/** Modelo de fala em português (~31 MB). */
object SpeechModel : VoiceModel(
    "vosk-model-small-pt-0.3",
    listOf("https://alphacephei.com/vosk/models/vosk-model-small-pt-0.3.zip",
        "https://huggingface.co/rhasspy/vosk-models/resolve/main/pt/vosk-model-small-pt-0.3.zip"),
    "6e1ce909032e1afa7a88e68a3d628ecafff302bdf195befab308826c395e93b7",
    listOf("final.mdl", "ivector"),
)

open class VoiceModel(val NAME: String, private val URLS: List<String>, private val SHA256: String,
                      private val required: List<String>) {

    fun dir(ctx: Context) = File(ctx.filesDir, NAME)

    fun ready(ctx: Context): Boolean = required.all { File(dir(ctx), it).exists() }

    /** Baixa e extrai se ainda não existir. [progress] recebe 0..100. Lança exceção com mensagem em português. */
    fun ensure(ctx: Context, progress: (Int) -> Unit): File {
        if (ready(ctx)) return dir(ctx)
        val zip = File(ctx.cacheDir, "$NAME.zip")
        var last: Exception? = null
        for (url in URLS) {
            try {
                download(url, zip, progress)
                if (sha256(zip) != SHA256) throw IllegalStateException("o arquivo baixado não confere")
                extract(zip, ctx.filesDir)
                zip.delete()
                if (ready(ctx)) return dir(ctx)
                throw IllegalStateException("o arquivo baixado não tem o modelo esperado")
            } catch (e: Exception) {
                last = e
                zip.delete()
            }
        }
        throw IllegalStateException("Não consegui baixar o modelo de voz (${last?.message}). Verifique a internet.")
    }

    private fun download(url: String, to: File, progress: (Int) -> Unit) {
        var c = URL(url).openConnection() as HttpURLConnection
        var hops = 0
        while (c.responseCode in 301..308 && hops++ < 5) {
            val next = c.getHeaderField("Location") ?: break
            c.disconnect()
            val target = URL(URL(url), next)
            require(target.protocol == "https") { "redirecionamento inseguro" }
            c = target.openConnection() as HttpURLConnection
        }
        try {
            c.connectTimeout = 15000; c.readTimeout = 30000
            if (c.responseCode != 200) throw IllegalStateException("servidor respondeu ${c.responseCode}")
            val total = c.contentLengthLong.takeIf { it > 0 } ?: 32_000_000L
            if (total > 200_000_000L) throw IllegalStateException("arquivo grande demais")
            var done = 0L
            var lastPct = -1
            c.inputStream.use { input ->
                to.outputStream().use { out ->
                    val buf = ByteArray(64 * 1024)
                    while (true) {
                        val n = input.read(buf)
                        if (n < 0) break
                        out.write(buf, 0, n)
                        done += n
                        if (done > 200_000_000L) throw IllegalStateException("arquivo grande demais")
                        val pct = (done * 100 / total).toInt().coerceIn(0, 100)
                        if (pct != lastPct) { lastPct = pct; progress(pct) }
                    }
                }
            }
        } finally {
            c.disconnect()
        }
    }

    private fun sha256(f: File): String {
        val md = java.security.MessageDigest.getInstance("SHA-256")
        f.inputStream().use { input ->
            val buf = ByteArray(64 * 1024)
            while (true) { val n = input.read(buf); if (n < 0) break; md.update(buf, 0, n) }
        }
        return md.digest().joinToString("") { "%02x".format(it) }
    }

    /** Extrai só caminhos dentro da pasta de destino (protege contra "../" no zip). */
    private fun extract(zip: File, into: File) {
        val root = into.canonicalFile
        ZipInputStream(zip.inputStream().buffered()).use { zin ->
            while (true) {
                val e = zin.nextEntry ?: break
                if (!e.name.startsWith("$NAME/")) continue
                val out = File(root, e.name).canonicalFile
                if (!out.path.startsWith(root.path + File.separator)) throw IllegalStateException("zip inválido")
                if (e.isDirectory) out.mkdirs()
                else {
                    out.parentFile?.mkdirs()
                    out.outputStream().use { zin.copyTo(it) }
                }
            }
        }
    }
}
