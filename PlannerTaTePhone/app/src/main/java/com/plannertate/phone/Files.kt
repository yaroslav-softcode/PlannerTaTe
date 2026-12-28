package com.plannertate.phone

import android.content.ContentValues
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Environment
import android.provider.DocumentsContract
import android.provider.MediaStore
import android.webkit.MimeTypeMap
import androidx.core.content.FileProvider
import org.json.JSONObject
import java.io.File

/**
 * «Файлы с компьютера» (06.10.26, просьба Ярослава): принятые файлы сохраняем в общую папку
 * «Загрузки/PlannerTaTe» — файл видно и вне приложения, а на главном экране появляется
 * строка-ссылка с местом на диске. Реестр files_index.json не даёт скачивать дважды.
 */
object Files {
    private const val DIR_NAME = "PlannerTaTe"

    private fun indexFile(ctx: Context) = File(ctx.filesDir, "files_index.json")

    fun loadIndex(ctx: Context): JSONObject = try {
        val f = indexFile(ctx)
        if (f.exists()) JSONObject(f.readText()) else JSONObject()
    } catch (e: Exception) {
        JSONObject()
    }

    private fun saveIndex(ctx: Context, o: JSONObject) {
        try {
            indexFile(ctx).writeText(o.toString())
        } catch (e: Exception) {
        }
    }

    /** Уже скачивали? (по имени из очереди компьютера). Пометка «качается» — ещё НЕ скачано. */
    fun has(ctx: Context, name: String): Boolean {
        val rec = loadIndex(ctx).optJSONObject(name) ?: return false
        return rec.optString("state") != "queued"
    }

    /** Как путь показывается человеку — его же увидит и файловый менеджер. */
    fun displayPath(name: String): String = "Загрузки/$DIR_NAME/$name"

    private fun mimeOf(name: String): String =
        MimeTypeMap.getSingleton()
            .getMimeTypeFromExtension(name.substringAfterLast('.', "").lowercase())
            ?: "application/octet-stream"

    /**
     * Сохранить принятый файл в «Загрузки/PlannerTaTe». Android 10+ — через MediaStore
     * (папку видно в системных «Загрузках»), Android 8–9 — обычной записью (нужно разрешение,
     * спрашивается на главном экране). null — не получилось (попробуем в следующий раз).
     */
    fun saveIncoming(ctx: Context, name: String, data: ByteArray): Uri? {
        return try {
            if (Build.VERSION.SDK_INT >= 29) {
                val res = ctx.contentResolver
                val values = ContentValues().apply {
                    put(MediaStore.Downloads.DISPLAY_NAME, name)
                    put(MediaStore.Downloads.MIME_TYPE, mimeOf(name))
                    put(MediaStore.Downloads.RELATIVE_PATH,
                        Environment.DIRECTORY_DOWNLOADS + "/" + DIR_NAME)
                }
                val uri = res.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values) ?: return null
                res.openOutputStream(uri)?.use { it.write(data) } ?: return null
                uri
            } else {
                @Suppress("DEPRECATION")
                val dir = File(Environment.getExternalStoragePublicDirectory(
                    Environment.DIRECTORY_DOWNLOADS), DIR_NAME)
                if (!dir.exists()) dir.mkdirs()
                val f = File(dir, name)
                f.writeBytes(data)
                FileProvider.getUriForFile(ctx, ctx.packageName + ".files", f)
            }
        } catch (e: Exception) {
            null
        }
    }

    /** Запомнить принятый файл: путь для человека и ссылку для открытия. */
    fun remember(ctx: Context, name: String, size: Long, display: String, uri: String) {
        val idx = loadIndex(ctx)
        idx.put(name, JSONObject().apply {
            put("size", size)
            put("path", display)
            put("uri", uri)
            put("ts", System.currentTimeMillis())
            put("state", "done")
        })
        saveIndex(ctx, idx)
    }

    /** Открыть файл стандартной программой. false — программы нет или файл не найден. */
    fun open(ctx: Context, name: String): Boolean {
        val rec = loadIndex(ctx).optJSONObject(name) ?: return false
        val s = rec.optString("uri")
        if (s.isEmpty()) return false
        val mime = MimeTypeMap.getSingleton()
            .getMimeTypeFromExtension(name.substringAfterLast('.', "").lowercase()) ?: "*/*"
        return try {
            ctx.startActivity(Intent(Intent.ACTION_VIEW).apply {
                setDataAndType(Uri.parse(s), mime)
                addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
            })
            true
        } catch (e: Exception) {
            false
        }
    }

    /** Скрыть файл из списка на главном экране (06.10.26, просьба Ярослава).
     *  Сам файл в «Загрузки/PlannerTaTe» остаётся, повторно он уже не скачивается. */
    fun hide(ctx: Context, name: String) {
        val idx = loadIndex(ctx)
        val rec = idx.optJSONObject(name) ?: return
        try {
            rec.put("hidden", true)
            saveIndex(ctx, idx)
        } catch (e: Exception) {
        }
    }

    /** Пометить файл «качается с компьютера» (06.10.26): строка на экране получает статус,
     *  а реестр не считает файл скачанным. Уже скачанный файл пометкой не портим. */
    fun markQueued(ctx: Context, name: String) {
        try {
            val idx = loadIndex(ctx)
            val rec = idx.optJSONObject(name)
            if (rec != null && rec.optString("state") != "queued") return
            if (rec == null) {
                idx.put(name, JSONObject().apply {
                    put("state", "queued")
                    put("ts", System.currentTimeMillis())
                })
            }
            saveIndex(ctx, idx)
        } catch (e: Exception) {
        }
    }

    /** Убрать пометки «качается» для файлов, которых уже нет в очереди компьютера —
     *  чтобы статус «Ждёт связи» не висел вечно после переименования/удаления на ПК. */
    fun pruneQueued(ctx: Context, onPc: Set<String>) {
        try {
            val idx = loadIndex(ctx)
            val it = idx.keys()
            val drop = ArrayList<String>()
            while (it.hasNext()) {
                val nm = it.next()
                val rec = idx.optJSONObject(nm) ?: continue
                if (rec.optString("state") == "queued" && !onPc.contains(nm)) drop.add(nm)
            }
            if (drop.isNotEmpty()) {
                for (nm in drop) idx.remove(nm)
                saveIndex(ctx, idx)
            }
        } catch (e: Exception) {
        }
    }

    /** Открыть папку «Загрузки/PlannerTaTe» в файловом менеджере (06.10.26, каскад по жалобе
     *  Ярослава «не удалось открыть папку»). Причины были две: (1) разным менеджерам нужны
     *  разные сочетания «адрес папки + её тип», двух попыток не хватало; (2) лишний
     *  FLAG_GRANT_READ_URI_PERMISSION на чужом (системном) адресе на части Android роняет
     *  запуск SecurityException'ом — он здесь не нужен вовсе. Пробуем по очереди все известные
     *  сочетания: адрес-документ и адрес-дерево × четыре типа. Первое принятое — успех. */
    fun openFolder(ctx: Context): Boolean {
        val dirId = "primary:Download/" + DIR_NAME
        val uris = listOf(
            DocumentsContract.buildDocumentUri("com.android.externalstorage.documents", dirId),
            DocumentsContract.buildTreeDocumentUri("com.android.externalstorage.documents", dirId)
        )
        val types: List<String?> = listOf(
            DocumentsContract.Document.MIME_TYPE_DIR,   // «Файлы», Files by Google, штатные менеджеры
            "resource/folder",                          // сторонние: Solid, ES, X-plore и подобные
            "inode/directory",                          // ещё один известный тип папки
            null                                        // и вариант совсем без типа
        )
        for (u in uris) {
            for (t in types) {
                try {
                    val it = Intent(Intent.ACTION_VIEW)
                    if (t == null) it.setData(u) else it.setDataAndType(u, t)
                    ctx.startActivity(it)
                    return true
                } catch (e: Exception) {
                    // Этот вариант не приняли — пробуем следующий.
                }
            }
        }
        return false
    }
}
