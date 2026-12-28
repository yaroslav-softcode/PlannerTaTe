package com.plannertate.phone

import java.io.BufferedReader
import java.net.HttpURLConnection
import java.net.Inet4Address
import java.net.InetSocketAddress
import java.net.NetworkInterface
import java.net.Socket
import java.net.URL
import java.util.Collections
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicReference

/**
 * Поиск компьютера в домашней сети (03.10.26, просьба Ярослава).
 *
 * У другого человека вайфай другой, и адрес компьютера в нём другой, поэтому зашивать адрес
 * в приложение нельзя: при первом запуске приложение само прощупывает свою подсеть на порт 5001
 * и у каждого отозвавшегося спрашивает /ping. Отвечает «planermate» — значит это PlannerTaTe,
 * а не чужой сервер на том же порту.
 *
 * Ничего наружу не уходит: перебираются только адреса своей подсети, свой адрес и маска берутся
 * у самого телефона, без интернета и без геолокации.
 */
object Discovery {
    private const val PORT = 5001
    private const val CONNECT_MS = 350      // щуп на один адрес — короткий, иначе перебор затянется
    private const val HTTP_MS = 900         // ответ на /ping
    private const val THREADS = 32          // параллельные щупы
    private const val MAX_HOSTS = 254       // больше в домашней сети не бывает

    /** Свой адрес и длина маски, например 192.168.0.101 и 24. */
    private fun myAddress(): Pair<String, Int>? {
        try {
            for (ni in Collections.list(NetworkInterface.getNetworkInterfaces())) {
                try {
                    if (!ni.isUp || ni.isLoopback) continue
                    for (ia in ni.interfaceAddresses) {
                        val a = ia.address
                        if (a is Inet4Address && a.isSiteLocalAddress) {
                            val host = a.hostAddress ?: continue
                            return host to ia.networkPrefixLength.toInt()
                        }
                    }
                } catch (e: Exception) {
                    continue
                }
            }
        } catch (e: Exception) {
            return null
        }
        return null
    }

    private fun ping(ip: String): Boolean = try {
        Socket().use { it.connect(InetSocketAddress(ip, PORT), CONNECT_MS) }
        true
    } catch (e: Exception) {
        false
    }

    /** Наш ли это компьютер: сервер отвечает на /ping словом planermate. Ключ тут не нужен. */
    private fun isOurs(ip: String): Boolean = try {
        val c = URL("http://$ip:$PORT/ping").openConnection() as HttpURLConnection
        c.connectTimeout = HTTP_MS
        c.readTimeout = HTTP_MS
        c.requestMethod = "GET"
        val body = c.inputStream.bufferedReader().use(BufferedReader::readText)
        c.disconnect()
        body.contains("plannertate", ignoreCase = true)
    } catch (e: Exception) {
        false
    }

    /** Адреса своей подсети: 192.168.0.1 … 192.168.0.254 (или сколько влезет при другой маске). */
    private fun hostsOfSubnet(myIp: String, prefix: Int): List<String> {
        val parts = myIp.split(".")
        if (parts.size != 4) return emptyList()
        val hostBits = 32 - prefix
        if (hostBits < 1 || hostBits > 16) return emptyList()   // /16 — это уже 65 тысяч адресов
        val base = (parts[0].toInt() shl 24) or (parts[1].toInt() shl 16) or
                   (parts[2].toInt() shl 8) or parts[3].toInt()
        val mask = -1 shl hostBits
        val net = base and mask
        val last = net or mask.inv()
        val out = ArrayList<String>()
        var n = net + 1
        while (n < last && out.size < MAX_HOSTS) {
            out.add("${(n ushr 24) and 255}.${(n ushr 16) and 255}.${(n ushr 8) and 255}.${n and 255}")
            n++
        }
        return out
    }

    /** Ищем компьютер: «http://192.168.0.101:5001» или null, если не нашли. */
    fun findPc(): String? {
        val me = myAddress() ?: return null
        val (myIp, prefix) = me
        val hosts = hostsOfSubnet(myIp, prefix)
        if (hosts.isEmpty()) return null

        val found = AtomicReference<String?>(null)
        val latch = CountDownLatch(1)
        // Каждый поток идёт по своей дорожке: 0, 32, 64… и 1, 33, 65… — так вся подсеть
        // проверяется за время одного прохода, а не выстраивается в одну нитку.
        for (k in 0 until minOf(THREADS, hosts.size)) {
            Thread {
                var i = k
                while (i < hosts.size && found.get() == null) {
                    val ip = hosts[i]
                    i += THREADS
                    if (found.get() != null) break
                    if (ping(ip) && isOurs(ip)) found.compareAndSet(null, "http://$ip:$PORT")
                }
                latch.countDown()
            }.also { it.isDaemon = true; it.start() }
        }
        // Ждём не дольше, чем нужно на полный перебор одной ниткой
        val perThread = (hosts.size + THREADS - 1) / THREADS
        latch.await((perThread * (CONNECT_MS + HTTP_MS) + 1500).toLong(),
            TimeUnit.MILLISECONDS)
        return found.get()
    }
}
