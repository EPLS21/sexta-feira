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
    private var armedUntil = 0L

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
