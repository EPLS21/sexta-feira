package io.github.epls21.sextafeira

import java.net.Inet4Address
import java.net.InetAddress
import java.text.Normalizer
import javax.crypto.Mac
import javax.crypto.spec.SecretKeySpec

/**
 * Regras puras (sem Android), testadas na JVM: palavra de ativação, frase "ligar o PC",
 * pacote mágico do Wake-on-LAN e a assinatura dos pedidos ao retransmissor.
 */

fun fold(text: String): String =
    Normalizer.normalize(text.lowercase(), Normalizer.Form.NFD)
        .replace(Regex("\\p{Mn}+"), "")
        .replace(Regex("[^a-z0-9 ]"), " ")
        .replace(Regex("\\s+"), " ")
        .trim()

/** Resultado de uma frase ouvida pelo serviço de voz. */
sealed class Heard {
    /** Conversa comum perto do celular: ignorada. */
    object Ignore : Heard()
    /** Só "Sexta-Feira": fica esperando o pedido. */
    object Armed : Heard()
    object Cancelled : Heard()
    data class Command(val text: String) : Heard()
}

/**
 * Mesmas regras da voz do PC: "Sexta-Feira" (ou "sexta feira", "sextafeira") abre a escuta; "sexta" sozinho
 * não. Depois de "Sexta-Feira" sem pedido, a próxima frase em até [armedMs] é o pedido.
 */
class WakeGate(private val armedMs: Long = 8000, private val clock: () -> Long = System::currentTimeMillis) {
    @Volatile private var armedUntil = 0L

    /** Duas palmas: a próxima frase é o pedido, sem precisar dizer "Sexta-Feira". */
    fun armNow() { armedUntil = clock() + armedMs }
    fun disarm() { armedUntil = 0 }

    fun hear(raw: String): Heard {
        // palavras originais (com acento) e a versão sem acento, alinhadas uma a uma
        val tokens = raw.split(Regex("[\\s\\-]+")).map { it to fold(it).replace(" ", "") }.filter { it.second.isNotEmpty() }
        val words = tokens.map { it.second }
        if (words.isEmpty()) return Heard.Ignore
        var end = -1
        for (i in words.indices) {
            val w = words[i]
            if (w == "sextafeira") { end = i + 1; break }
            if (i + 1 < words.size && (w to words[i + 1]) in PAIRS) { end = i + 2; break }
        }
        val armed = clock() < armedUntil
        if (end < 0 && !armed) return Heard.Ignore
        val start = maxOf(end, 0)
        val rest = words.drop(start)
        if (rest.isNotEmpty() && rest[0] in CANCEL && rest.size <= 2) { armedUntil = 0; return Heard.Cancelled }
        if (rest.isEmpty()) { armedUntil = clock() + armedMs; return Heard.Armed }
        armedUntil = 0
        val text = tokens.drop(start).joinToString(" ") { it.first }.trim(' ', ',', '.', '!', '?', ':', ';')
        return Heard.Command(text)
    }

    companion object {
        val PAIRS = setOf("sexta" to "feira", "sexta" to "fera", "sexto" to "feira")
        val CANCEL = setOf("cancela", "cancelar", "cancele", "esquece", "esqueca", "deixa", "para")
    }
}

/** "ligue o computador", "liga o pc", "acorda o notebook"... (é resolvido no celular: o PC pode estar desligado). */
fun isWakePcRequest(text: String): Boolean =
    Regex("^(?:(?:por favor|pode)\\s+)?(?:lig\\w*|acord\\w*)\\s+(?:(?:o|a|meu|minha)\\s+)?(?:computador|pc|notebook|maquina)(?:\\s+por favor)?$")
        .matches(fold(text))

object WakeOnLan {
    private val MAC = Regex("^[0-9A-Fa-f]{2}([:-][0-9A-Fa-f]{2}){5}$")

    fun macBytes(mac: String): ByteArray {
        require(MAC.matches(mac.trim())) { "MAC inválido: $mac" }
        return mac.trim().split(':', '-').map { it.toInt(16).toByte() }.toByteArray()
    }

    /** 6 bytes 0xFF seguidos de 16 repetições do MAC. */
    fun packet(mac: String): ByteArray {
        val m = macBytes(mac)
        return ByteArray(6) { 0xFF.toByte() } + ByteArray(16 * 6) { m[it % 6] }
    }

    /** Endereço de broadcast de uma rede IPv4 (ex.: 192.168.0.23/24 -> 192.168.0.255). */
    fun broadcast(address: Inet4Address, prefix: Int): Inet4Address {
        val ip = address.address.fold(0L) { acc, b -> (acc shl 8) or (b.toLong() and 0xFF) }
        val mask = if (prefix == 0) 0L else (0xFFFFFFFFL shl (32 - prefix)) and 0xFFFFFFFFL
        val bc = (ip and mask) or (mask.inv() and 0xFFFFFFFFL)
        val bytes = ByteArray(4) { ((bc shr (24 - 8 * it)) and 0xFF).toByte() }
        return InetAddress.getByAddress(bytes) as Inet4Address
    }

    /** Rede do Tailscale: 100.64.0.0/10. */
    fun isTailscale(address: InetAddress): Boolean {
        if (address !is Inet4Address) return false
        val b = address.address
        return (b[0].toInt() and 0xFF) == 100 && (b[1].toInt() and 0xC0) == 64
    }
}

/**
 * Pedido "ligue o PC" do celular para o retransmissor: HMAC-SHA256 com a chave que o PC entregou aos dois
 * celulares. Vale por 2 minutos e cada nonce só uma vez.
 */
class RelayAuth(private val keyHex: String, private val clock: () -> Long = { System.currentTimeMillis() / 1000 }) {
    private val seen = LinkedHashMap<String, Long>()

    fun sign(ts: Long, nonce: String): String = hmac("wake-v1|$ts|$nonce")

    fun body(nonce: String): String {
        val ts = clock()
        return """{"ts":$ts,"nonce":"$nonce","sig":"${sign(ts, nonce)}"}"""
    }

    @Synchronized
    fun verify(ts: Long, nonce: String, sig: String): Boolean {
        val now = clock()
        if (keyHex.length < 32 || nonce.length !in 8..64 || !nonce.all { it.isLetterOrDigit() }) return false
        if (kotlin.math.abs(now - ts) > WINDOW) return false
        if (!constantEquals(sign(ts, nonce), sig.lowercase())) return false
        seen.entries.removeAll { now - it.value > WINDOW * 2 }
        if (seen.containsKey(nonce)) return false
        seen[nonce] = now
        return true
    }

    private fun hmac(text: String): String {
        val mac = Mac.getInstance("HmacSHA256")
        mac.init(SecretKeySpec(hexToBytes(keyHex), "HmacSHA256"))
        return mac.doFinal(text.toByteArray()).joinToString("") { "%02x".format(it) }
    }

    companion object {
        const val WINDOW = 120L

        fun hexToBytes(hex: String): ByteArray {
            require(hex.length % 2 == 0 && hex.all { it in "0123456789abcdefABCDEF" }) { "chave inválida" }
            return ByteArray(hex.length / 2) { hex.substring(it * 2, it * 2 + 2).toInt(16).toByte() }
        }

        fun constantEquals(a: String, b: String): Boolean {
            if (a.length != b.length) return false
            var r = 0
            for (i in a.indices) r = r or (a[i].code xor b[i].code)
            return r == 0
        }
    }
}

/** Frases que a Sexta-Feira fala no celular. Sem «» para a voz não ler os símbolos. */
fun forSpeech(text: String): String = text.replace(Regex("[«»“”]"), "").trim()

/**
 * Duas palmas seguidas acordam a Sexta-Feira (mesma regra do PC, ver voice.py ClapDetector).
 * Palma = estalo que sobe de repente bem acima do ruído e some em menos de ~90 ms; a 2ª entre 0,15 e
 * 0,9 s depois da 1ª; uma 3ª logo em seguida (aplauso) anula. Áudio: PCM 16 bits, 16 kHz, mono.
 */
class ClapDetector(private val minLevel: Double = 1800.0, private val ratio: Double = 7.0) {
    private var floor = 300.0
    private var prev = 0.0
    private var t = 0
    private var peakAt = -1
    private var peak = 0.0
    private val claps = ArrayList<Int>()
    private var cooldownUntil = 0
    private var pendingAt = -1

    fun feed(pcm: ByteArray, length: Int = pcm.size): Boolean {
        var fired = false
        var i = 0
        while (i + WIN * 2 <= length) {
            var sum = 0.0
            for (k in 0 until WIN) {
                val lo = pcm[i + 2 * k].toInt() and 0xFF
                val hi = pcm[i + 2 * k + 1].toInt()
                val x = (hi shl 8) or lo
                sum += x.toDouble() * x
            }
            if (window(kotlin.math.sqrt(sum / WIN))) fired = true
            i += WIN * 2
        }
        return fired
    }

    private fun window(rms: Double): Boolean {
        t++
        if (peakAt >= 0) {
            if (rms > peak) peak = rms
            else if (rms < peak * 0.3) {
                if (t - peakAt <= 9) clap()
                peakAt = -1
            } else if (t - peakAt > 9) peakAt = -1
        } else if (rms > maxOf(minLevel, floor * ratio) && prev < rms * 0.35) {
            peakAt = t; peak = rms
        }
        if (peakAt < 0 && rms < floor * 3) floor = 0.97 * floor + 0.03 * maxOf(rms, 50.0)
        prev = rms
        if (pendingAt >= 0 && t - pendingAt >= 35) {
            pendingAt = -1
            cooldownUntil = t + 150
            return true
        }
        return false
    }

    private fun clap() {
        if (t < cooldownUntil) return
        if (pendingAt >= 0) { pendingAt = -1; claps.clear(); cooldownUntil = t + 150; return }
        claps.removeAll { t - it > 90 }
        claps.add(t)
        if (claps.size >= 2 && (claps[claps.size - 1] - claps[claps.size - 2]) in 15..90) {
            pendingAt = t
            claps.clear()
        }
    }

    companion object { const val WIN = 160 }
}

fun cosine(a: List<Double>, b: List<Double>): Double {
    var dot = 0.0; var na = 0.0; var nb = 0.0
    for (i in 0 until minOf(a.size, b.size)) { dot += a[i] * b[i]; na += a[i] * a[i]; nb += b[i] * b[i] }
    return if (na > 0 && nb > 0) dot / (kotlin.math.sqrt(na) * kotlin.math.sqrt(nb)) else 0.0
}

/** Frases para gravar a voz do dono (iguais às do PC). */
val ENROLL_PHRASES = listOf(
    "Sexta-Feira, abra o bloco de notas", "Sexta-Feira, que horas são", "Sexta-Feira, abra a calculadora",
    "Sexta-Feira, feche todas as janelas", "Sexta-Feira, abra o explorador de arquivos",
)

fun hasWakeWord(text: String): Boolean {
    val w = fold(text).split(' ')
    return "sextafeira" in w || w.zipWithNext().any { it in WakeGate.PAIRS }
}
