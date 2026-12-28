package com.plannertate.phone

import android.content.Context
import java.io.File
import java.io.FileOutputStream

/**
 * Мост к tinyasr (28.12.26): распознавание речи на устройстве, модель en-ru-uk (RU/EN/UK).
 * Нативная библиотека — libtinyasr_jni.so (исходники: native/tinyasr_jni), модель и Silero VAD
 * лежат в APK (assets/speech; сборщик сам распаковывает .gz): при первом обращении копируются
 * в files/speech и загружаются один раз на процесс.
 */
object TinyAsr {
    init { System.loadLibrary("tinyasr_jni") }

    external fun nativeVersion(): Int
    external fun nativeLastError(): String
    external fun nativeLoad(asrPath: String, vadPath: String): Long
    external fun nativeFree(models: Long)
    external fun nativeSessionNew(models: Long, lang: String): Long
    external fun nativeSessionPush(session: Long, pcm: FloatArray, len: Int): String
    external fun nativeSessionFinish(session: Long): String
    external fun nativeSessionFree(session: Long)

    private const val ASR_NAME = "en-ru-uk.tzf"
    private const val VAD_NAME = "silero_vad.onnx"
    private const val MODEL_MARK = "speech_model_v1"

    @Volatile private var models = 0L

    fun isLoaded(): Boolean = models != 0L

    /** Готовит модели (первый раз — распаковка из APK и загрузка) и возвращает их указатель. */
    @Synchronized
    fun ensureModels(ctx: Context): Long {
        if (models != 0L) return models
        val dir = File(ctx.filesDir, "speech").apply { mkdirs() }
        val asr = File(dir, ASR_NAME)
        val vad = File(dir, VAD_NAME)
        val prefs = ctx.getSharedPreferences("plannertate", Context.MODE_PRIVATE)
        val ready = prefs.getString(MODEL_MARK, "") == "ok" && asr.exists() && vad.exists()
        if (!ready) {
            unpack(ctx, "speech/$ASR_NAME", asr)
            unpack(ctx, "speech/$VAD_NAME", vad)
            prefs.edit().putString(MODEL_MARK, "ok").apply()
        }
        val m = nativeLoad(asr.absolutePath, vad.absolutePath)
        if (m == 0L) throw IllegalStateException(nativeLastError())
        models = m
        return m
    }

    private fun unpack(ctx: Context, asset: String, dst: File) {
        val tmp = File(dst.parentFile, dst.name + ".tmp")
        ctx.assets.open(asset, android.content.res.AssetManager.ACCESS_STREAMING).use { input ->
            FileOutputStream(tmp).use { out ->
                val buf = ByteArray(1 shl 16)
                while (true) {
                    val n = input.read(buf)
                    if (n < 0) break
                    if (n > 0) out.write(buf, 0, n)
                }
            }
        }
        if (dst.exists()) dst.delete()
        if (!tmp.renameTo(dst)) {
            tmp.copyTo(dst, overwrite = true)
            tmp.delete()
        }
    }
}
