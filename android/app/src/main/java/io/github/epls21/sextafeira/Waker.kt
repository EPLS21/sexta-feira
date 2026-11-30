package io.github.epls21.sextafeira

import org.json.JSONObject
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.Inet4Address
import java.net.InetAddress
import java.net.InetSocketAddress
import java.net.NetworkInterface
import java.net.Socket
import java.net.URL
import java.security.SecureRandom

/** Liga o PC: manda o pacote mágico na rede local e/ou pede ao celular retransmissor que fica em casa. */
class Waker(private val store: Store, private val api: CoreApi = CoreApi(store)) {

    /** Faz tudo e devolve a frase para mostrar/falar. Roda fora da thread principal. */
    fun wakePc(): String {
        if (api.alive(2500)) {
            api.refreshWakeConfig()
            return "O PC já está ligado."
        }
        val cfg = store.wakeConfig
            ?: return "Ainda não sei ligar o seu PC. Abra a Sexta-Feira no celular uma vez com o PC ligado."
        val macs = cfg.stringList("macs")
        if (macs.isEmpty()) return "O PC ainda não informou a placa de rede. Atualize e abra a Sexta-Feira no PC."
        val local = sendLocal(macs)
        val relayUrl = cfg.optString("relay_url", "").takeIf { it.isNotBlank() && it != "null" }
        val relayName = cfg.optString("relay_name", "o outro celular")
        if (cfg.optBoolean("is_relay") || relayUrl == null) {
            return if (local > 0) "Sinal enviado. Se o PC estiver preparado para ligar pela rede, ele liga em instantes."
            else "Não achei a rede Wi-Fi de casa. Conecte o celular ao Wi-Fi ou ative o retransmissor no outro celular."
        }
        return try {
            val res = askRelay(relayUrl, cfg.optString("key"))
            if (res.optBoolean("ok")) "Pedi ao $relayName para ligar o PC. Ele liga em instantes."
            else "O $relayName recusou: ${res.optString("detail")}"
        } catch (e: Exception) {
            if (local > 0) "Mandei o sinal pela rede daqui, mas o $relayName não respondeu."
            else "O $relayName não respondeu. Ele está em casa, ligado, com o Tailscale ativo?"
        }
    }

    /**
     * Pedido ao retransmissor. Vai por socket simples dentro da VPN Tailscale (que já é criptografada) e só
     * para endereços do Tailscale: nunca sai pela internet aberta.
     */
    private fun askRelay(url: String, key: String): JSONObject {
        val u = URL(url)
        val host = InetAddress.getByName(u.host.trim('[', ']'))
        require(WakeOnLan.isTailscale(host)) { "endereço do retransmissor fora do Tailscale" }
        val nonce = ByteArray(12).also { SecureRandom().nextBytes(it) }.joinToString("") { "%02x".format(it) }
        val body = RelayAuth(key).body(nonce).toByteArray()
        Socket().use { s ->
            s.connect(InetSocketAddress(host, u.port), 7000)
            s.soTimeout = 7000
            val head = "POST /wake HTTP/1.1\r\nHost: ${u.host}\r\nContent-Type: application/json\r\n" +
                "Content-Length: ${body.size}\r\nConnection: close\r\n\r\n"
            s.getOutputStream().apply { write(head.toByteArray()); write(body); flush() }
            val text = s.getInputStream().readBytes().toString(Charsets.UTF_8)
            return JSONObject(text.substringAfter("\r\n\r\n", "{}"))
        }
    }

    companion object {
        private val LOCAL_NICS = listOf("wlan", "eth", "swlan", "wifi")

        /** Manda o pacote mágico em todas as redes locais (Wi-Fi) deste aparelho. Devolve quantos envios deram certo. */
        fun sendLocal(macs: List<String>): Int {
            val targets = mutableSetOf<InetAddress>(InetAddress.getByName("255.255.255.255"))
            runCatching {
                for (nic in NetworkInterface.getNetworkInterfaces()) {
                    if (!nic.isUp || nic.isLoopback || nic.isVirtual) continue
                    // só Wi-Fi/cabo: nunca a rede da operadora (rmnet...) nem a VPN
                    if (!LOCAL_NICS.any { nic.name.startsWith(it) }) continue
                    for (ia in nic.interfaceAddresses) {
                        val a = ia.address as? Inet4Address ?: continue
                        if (WakeOnLan.isTailscale(a)) continue
                        targets += ia.broadcast ?: WakeOnLan.broadcast(a, ia.networkPrefixLength.toInt())
                    }
                }
            }
            if (targets.size == 1) return 0 // sem rede local: só o 255.255.255.255 não chega a lugar nenhum
            var sent = 0
            DatagramSocket().use { sock ->
                sock.broadcast = true
                for (mac in macs) {
                    val pkt = runCatching { WakeOnLan.packet(mac) }.getOrNull() ?: continue
                    for (t in targets) for (port in intArrayOf(9, 7)) {
                        if (runCatching { sock.send(DatagramPacket(pkt, pkt.size, t, port)) }.isSuccess) sent++
                    }
                }
            }
            return sent
        }

        /** Endereço deste aparelho na rede Tailscale (100.x.y.z), se o Tailscale estiver ligado. */
        fun tailscaleAddress(): Inet4Address? = runCatching {
            NetworkInterface.getNetworkInterfaces().toList()
                .filter { it.isUp }
                .flatMap { it.inetAddresses.toList() }
                .filterIsInstance<Inet4Address>()
                .firstOrNull { WakeOnLan.isTailscale(it) }
        }.getOrNull()
    }
}
