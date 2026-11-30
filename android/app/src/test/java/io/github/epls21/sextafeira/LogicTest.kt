package io.github.epls21.sextafeira

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.net.Inet4Address
import java.net.InetAddress

class LogicTest {
    private var now = 1_000L
    private fun gate() = WakeGate(8000) { now }

    @Test fun wakeWordWithCommandInTheSameSentence() {
        assertEquals(Heard.Command("abra o bloco de notas no computador"),
            gate().hear("sexta feira abra o bloco de notas no computador"))
        assertEquals(Heard.Command("abra a calculadora"), gate().hear("Sexta-Feira, abra a calculadora"))
        assertEquals(Heard.Command("feche o explorador"), gate().hear("sextafeira feche o explorador"))
        assertEquals(Heard.Command("avise que o almoço está pronto"),
            gate().hear("sexta feira avise que o almoço está pronto"))
    }

    @Test fun ordinaryConversationIsIgnored() {
        assertEquals(Heard.Ignore, gate().hear("na sexta a gente vai na feira"))
        assertEquals(Heard.Ignore, gate().hear("abra o bloco de notas"))
        assertEquals(Heard.Ignore, gate().hear(""))
    }

    @Test fun wakeWordAloneArmsTheNextSentence() {
        val g = gate()
        assertEquals(Heard.Armed, g.hear("sexta feira"))
        now += 3000
        assertEquals(Heard.Command("abra o paint"), g.hear("abra o paint"))
        assertEquals(Heard.Ignore, g.hear("abra o paint"))   // desarmou depois do pedido
        assertEquals(Heard.Armed, g.hear("sexta feira"))
        now += 9000
        assertEquals(Heard.Ignore, g.hear("abra o paint"))   // passou o tempo
        assertEquals(Heard.Armed, g.hear("sexta feira"))
        assertEquals(Heard.Cancelled, g.hear("cancela"))
    }

    @Test fun wakePcPhrases() {
        assertTrue(isWakePcRequest("ligue o computador"))
        assertTrue(isWakePcRequest("Liga o PC"))
        assertTrue(isWakePcRequest("acorda meu notebook por favor"))
        assertTrue(isWakePcRequest("pode ligar a máquina"))
        assertFalse(isWakePcRequest("desligue o computador"))
        assertFalse(isWakePcRequest("ligue para a minha mãe"))
    }

    @Test fun magicPacketLayout() {
        val p = WakeOnLan.packet("AA:BB:CC:DD:EE:FF")
        assertEquals(102, p.size)
        assertTrue(p.take(6).all { it == 0xFF.toByte() })
        for (i in 0 until 16) assertEquals(0xAA.toByte(), p[6 + i * 6])
        assertEquals(0xFF.toByte(), p[101])
        assertEquals(102, WakeOnLan.packet("aa-bb-cc-dd-ee-ff").size)
    }

    @Test fun broadcastAndTailscaleRanges() {
        val bc = WakeOnLan.broadcast(InetAddress.getByName("192.168.0.23") as Inet4Address, 24)
        assertEquals("192.168.0.255", bc.hostAddress)
        assertEquals("10.0.15.255", WakeOnLan.broadcast(InetAddress.getByName("10.0.8.1") as Inet4Address, 20).hostAddress)
        assertTrue(WakeOnLan.isTailscale(InetAddress.getByName("100.101.102.103")))
        assertTrue(WakeOnLan.isTailscale(InetAddress.getByName("100.64.0.1")))
        assertFalse(WakeOnLan.isTailscale(InetAddress.getByName("100.128.0.1")))
        assertFalse(WakeOnLan.isTailscale(InetAddress.getByName("192.168.0.10")))
    }

    @Test fun relaySignatureWindowAndReplay() {
        val key = "ab".repeat(32)
        var t = 5_000L
        val phone = RelayAuth(key) { t }
        val relay = RelayAuth(key) { t }
        val sig = phone.sign(t, "abc123def456")
        assertTrue(relay.verify(t, "abc123def456", sig))
        assertFalse(relay.verify(t, "abc123def456", sig))                     // repetido
        assertFalse(relay.verify(t, "zzz999yyy888", sig))                     // nonce trocado
        assertFalse(RelayAuth("cd".repeat(32)) { t }.verify(t, "n0nce0001", phone.sign(t, "n0nce0001")))  // outra chave
        val old = phone.sign(t - 500, "n0nce0002")
        assertFalse(relay.verify(t - 500, "n0nce0002", old))                  // vencido
        t += 60
        assertTrue(relay.verify(t, "n0nce0003", phone.sign(t, "n0nce0003")))
    }
}

class ClapTest {
    private fun audio(events: List<Pair<Double, String>>, seconds: Double = 3.0): List<ByteArray> {
        val rnd = java.util.Random(7)
        val n = (16000 * seconds).toInt()
        val buf = DoubleArray(n) { rnd.nextGaussian() * 150 }
        for ((t, kind) in events) {
            val start = (t * 16000).toInt()
            when (kind) {
                "palma" -> for (i in 0 until 640) if (start + i < n) buf[start + i] += rnd.nextGaussian() * 14000 * Math.exp(-i / 160.0)
                "fala" -> for (i in 0 until 6400) if (start + i < n) buf[start + i] += minOf(1.0, i / 1600.0) * 9000 * Math.sin(2 * Math.PI * 180 * i / 16000)
                "porta" -> for (i in 0 until 5600) if (start + i < n) buf[start + i] += rnd.nextGaussian() * 15000 * Math.exp(-i / 2400.0)
            }
        }
        val pcm = ByteArray(n * 2)
        for (i in 0 until n) {
            val v = buf[i].toInt().coerceIn(-32768, 32767)
            pcm[2 * i] = (v and 0xFF).toByte(); pcm[2 * i + 1] = ((v shr 8) and 0xFF).toByte()
        }
        return pcm.toList().chunked(4000).map { it.toByteArray() }
    }

    private fun count(events: List<Pair<Double, String>>): Int {
        val d = ClapDetector()
        return audio(events).count { d.feed(it) }
    }

    @Test fun twoClapsWake() {
        assertEquals(1, count(listOf(0.5 to "palma", 0.9 to "palma")))
        assertEquals(1, count(listOf(0.5 to "palma", 1.2 to "palma")))
    }

    @Test fun notTwoClaps() {
        assertEquals(0, count(listOf(0.5 to "palma")))
        assertEquals(0, count(listOf(0.5 to "palma", 2.2 to "palma")))
        assertEquals(0, count(listOf(0.3 to "fala", 0.9 to "fala", 1.5 to "fala")))
        assertEquals(0, count(listOf(0.5 to "porta", 1.0 to "porta")))
        assertEquals(0, count(listOf(0.3 to "palma", 0.6 to "palma", 0.9 to "palma", 1.2 to "palma", 1.5 to "palma")))
    }

    @Test fun wakeWordDetection() {
        assertTrue(hasWakeWord("sexta feira abra o bloco de notas"))
        assertFalse(hasWakeWord("na sexta a gente vai na feira"))
        assertEquals(1.0, cosine(listOf(1.0, 2.0), listOf(2.0, 4.0)), 1e-9)
    }
}
