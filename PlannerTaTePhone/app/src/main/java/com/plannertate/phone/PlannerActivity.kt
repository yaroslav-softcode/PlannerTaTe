package com.plannertate.phone

import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.view.View
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebView
import android.widget.TextView
import androidx.appcompat.app.AppCompatActivity
import androidx.webkit.WebViewAssetLoader
import androidx.webkit.WebViewClientCompat
import java.io.ByteArrayInputStream
import java.io.File

/**
 * «Планировщик» — сохранённая копия страницы PlannerTaTe, открытая без компьютера.
 * Страница живёт на https://appassets.androidplatform.net/files/index.html (виртуальный адрес
 * внутри приложения), а запросы к /api/load перехватываются и отдаются из сохранённых данных.
 * Сохранение (/api/save) запрещено: телефон только смотрит, правки — на компьютере.
 */
class PlannerActivity : AppCompatActivity() {
    /**
     * Режим «только просмотр» доводим ЖЁСТКО со стороны приложения (04.10.26): правки на телефоне
     * всё равно не сохраняются (/api/save закрыт), поэтому поля карточки получают НАТИВНУЮ блокировку
     * (`disabled`) и свой стиль — это работает независимо от того, какую версию страницы скачал телефон.
     * Кнопки «Сохранить/Удалить/+⏰» остаются нажимаемыми: страница сама закрывает карточку.
     * С 06.10.26 в режиме просмотра запрещено и ВЫДЕЛЕНИЕ ТЕКСТА: долгое нажатие (например,
     * на карточке) запускало Android-выделение для «Копировать» и «залипала» плашка
     * «Просмотр: правка карточек — на компьютере».
     */
    private val READONLY_JS = """
(function(){
  var SEL='.inspector input,.inspector textarea,.inspector select,.inspector .mini,.inspector .link-x,.inspector .df-btn,.inspector .dim-range';
  function mark(){
    var d=document;
    var els=d.querySelectorAll(SEL);
    for(var i=0;i<els.length;i++){ try{ els[i].disabled=true; }catch(e){} }
    var app=d.querySelector('.app'); if(app&&!app.classList.contains('ro')) app.classList.add('ro');
  }
  var st=document.getElementById('plannertate-ro-style');
  if(!st){ st=document.createElement('style'); st.id='plannertate-ro-style';
    st.textContent=SEL.replace(/,/g,'{pointer-events:none!important;opacity:.55!important},')+'{pointer-events:none!important;opacity:.55!important}'+'.app.ro,.app.ro *{-webkit-user-select:none!important;user-select:none!important}';
    if(document.head) document.head.appendChild(st); }
  if(!window.__plannertateRo){ window.__plannertateRo=1; try{ new MutationObserver(mark).observe(document.documentElement,{childList:true,subtree:true}); }catch(e){} }
  mark();
})()
""".trimIndent()

    /** Включить режим просмотра сейчас (зовём после загрузки страницы и при возврате в неё). */
    private fun applyReadOnly(view: WebView) {
        try { view.evaluateJavascript(READONLY_JS, null) } catch (e: Exception) { }
    }


    private lateinit var store: Store
    private lateinit var web: WebView

    // Что должно стоять в сохранённой странице: язык, тема и настройки «Своей» темы.
    // Поля, а не местные переменные: сверять нужно ещё раз при возврате в планировщик.
    private var pageReady = false
    private var wantLang = "ru"
    private var wantThemeJs = ""
    private var wantCustomJs = "null"

    override fun onCreate(savedInstanceState: Bundle?) {
        Store.applyLang(this)
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_planner)
        store = Store(this)
        findViewById<TextView>(R.id.btnBack).setOnClickListener { finish() }

        web = findViewById(R.id.web)
        web.settings.javaScriptEnabled = true
        web.settings.domStorageEnabled = true
        web.settings.useWideViewPort = true
        web.settings.loadWithOverviewMode = true
        web.settings.builtInZoomControls = true
        web.settings.displayZoomControls = false

        store.siteDir.mkdirs()
        File(store.siteDir, "assets").mkdirs()
        File(store.siteDir, "images").mkdirs()   // картинки карточек (07.10.26)
        val loader = WebViewAssetLoader.Builder()
            .addPathHandler("/files/", WebViewAssetLoader.InternalStoragePathHandler(this, store.siteDir))
            .addPathHandler("/assets/", WebViewAssetLoader.InternalStoragePathHandler(this, File(store.siteDir, "assets")))
            .addPathHandler("/images/", WebViewAssetLoader.InternalStoragePathHandler(this, File(store.siteDir, "images")))
            .build()

        // Язык и тему переносим на сохранённую страницу: она помнит их в localStorage
        // ('plannertate_lang', 'plannertate_theme'). Если что-то не совпало — один раз перезагружаем, и весь
        // планировщик открывается на выбранном языке и в теме, которая стоит на компьютере.
        // Тема приходит от сервера, поэтому в строку для JS пускаем только буквы и цифры.
        wantLang = store.lang
        wantThemeJs = store.theme.filter { it.isLetterOrDigit() || it == '_' || it == '-' }
        // Настройки «Своей» темы — строка JSON с кавычками, поэтому подставляем её в JS через
        // JSONObject.quote (он сам экранирует кавычки и слеши), а пустую заменяем на null.
        wantCustomJs = if (store.themeCustom.isBlank()) "null" else org.json.JSONObject.quote(store.themeCustom)

        web.webViewClient = object : WebViewClientCompat() {
            override fun onPageFinished(view: WebView, url: String) {
                super.onPageFinished(view, url)
                pageReady = true
                adoptManualThemeThenApply(view)
                applyReadOnly(view)
            }

            override fun shouldInterceptRequest(view: WebView, request: WebResourceRequest): WebResourceResponse? {
                val path = request.url.path ?: ""
                if (path.startsWith("/api/load")) return json(store.graphText())
                if (path.startsWith("/api/save")) return json("{\"ok\":false,\"error\":\"read-only\"}", 403)
                // Авторазгрузка страницы (1.10) на телефоне не нужна: здесь граф обновляет
                // синхронизация приложения, а не страница. Отвечаем «версии нет» (rev = null),
                // чтобы страница не перезаписывала свой холст и не гоняла 404 каждые 2,5 с.
                if (path.startsWith("/api/rev")) return json("{\"rev\":null}")
                // Ссылки на компьютере открывает сервер; на телефоне их перехватывает
                // shouldOverrideUrlLoading ниже — серверный путь здесь только для порядка,
                // чтобы случайный вызов не выглядел как ошибка сети.
                if (path.startsWith("/api/open_url")) return json("{\"ok\":false,\"error\":\"phone\"}", 403)
                return loader.shouldInterceptRequest(request.url)
            }

            /**
             * Ссылки в описании карточки (просьба Ярослава 06.11.26, версия 1.10): в читалке они
             * стали кликабельными. Наш виртуальный сайт (appassets.androidplatform.net) ведём как
             * раньше, а любой внешний адрес (http/https, mailto и т.п.) уходит в браузер системы:
             * иначе WebView полез бы на локальный загрузчик, получил 404 и ушёл с планировщика.
             */
            override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
                val url = request.url ?: return false
                if (url.host == "appassets.androidplatform.net") return false
                return openExternal(url.toString())
            }
        }

        if (store.hasSite()) {
            web.loadUrl("https://appassets.androidplatform.net/files/index.html")
        } else {
            web.loadDataWithBaseURL(null, hintHtml(), "text/html", "utf-8", null)
        }
    }

    /**
     * Если тему выбрали НА ТЕЛЕФОНЕ (в боковой панели планировщика) — запоминаем её как выбор
     * телефона и больше не затираем темой компьютера (просьба Ярослава 05.10.26). Признак:
     * страница показывает НЕ ту тему, которую мы сами в неё вписывали последний раз.
     */
    private fun adoptManualThemeThenApply(view: WebView, includeSide: Boolean = true) {
        view.evaluateJavascript(
            "(function(){try{return localStorage.getItem('plannertate_theme')||''}catch(e){return ''}})()"
        ) { raw ->
            val page = (raw ?: "").trim().trim('"')
            val applied = store.themeApplied
            if (page.isNotEmpty() && applied.isNotEmpty() && page != applied) {
                store.theme = page                 // выбор сделан на телефоне
                store.themeApplied = page
                store.themeManual = true
                wantThemeJs = page.filter { it.isLetterOrDigit() || it == '_' || it == '-' }
            }
            applyLangThemeToPage(view, includeSide)
        }
    }

    /**
     * Перевести сохранённую страницу в наш язык, нашу тему и наши настройки «Своей» темы.
     * Строка для страницы одна на всё: два отдельных прохода дали бы два перезапуска подряд.
     * Перезапускаем только при отличии, поэтому повторов не будет.
     */
    private fun applyLangThemeToPage(view: WebView, includeSide: Boolean) {
        // При ОТКРЫТИИ планировщика сворачиваем боковую панель (просьба Ярослава 04.10.26):
        // на телефоне она съедает пол-экрана. Делаем это только при загрузке страницы, чтобы
        // открытая пользователем панель не схлопывалась при каждом возврате в приложение.
        val sideJs = if (includeSide)
            "if(localStorage.getItem('plannertate_side')!=='0'){localStorage.setItem('plannertate_side','0');r='reload';}" else ""
        view.evaluateJavascript(
            "(function(){try{var r='ok';" +
            "if(localStorage.getItem('plannertate_lang')!=='" + wantLang + "'){localStorage.setItem('plannertate_lang','" + wantLang + "');r='reload';}" +
            sideJs +
            "var th='" + wantThemeJs + "';" +
            "if(th.length&&localStorage.getItem('plannertate_theme')!==th){localStorage.setItem('plannertate_theme',th);r='reload';}" +
            "var cu=" + wantCustomJs + ";" +
            "if(cu&&cu.length>2&&localStorage.getItem('plannertate_custom')!==cu){localStorage.setItem('plannertate_custom',cu);r='reload';}" +
            "return r;}catch(e){return 'err';}})()"
        ) { res -> if (res != null && res.contains("reload")) view.reload() }
        // Помним, какую тему мы сами вписали в страницу: по этому признаку отличаем выбор человека.
        if (wantThemeJs.isNotEmpty()) store.themeApplied = wantThemeJs
    }

    override fun onResume() {
        super.onResume()
        // Вернулись в планировщик — сверяем ещё раз: тему и настройки могли обновить
        // в синхронизации, пока он был открыт (нашёл Ярослав 03.10.26).
        if (pageReady) {
            // Сначала проверяем, не выбрал ли человек тему на телефоне (05.10.26), и только потом
            // переводим страницу на сохранённую тему.
            adoptManualThemeThenApply(web, false)
            applyReadOnly(web)
        }
    }

    /** Открыть адрес ВНЕ приложения (браузер, почта, карта). false — открывать нечем. */
    private fun openExternal(url: String): Boolean = try {
        startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
        true
    } catch (e: Exception) {
        false
    }

    private fun json(s: String, code: Int = 200): WebResourceResponse =
        WebResourceResponse("application/json", "utf-8", code, if (code == 200) "OK" else "Read only",
            mapOf("Cache-Control" to "no-store", "Access-Control-Allow-Origin" to "*"),
            ByteArrayInputStream(s.toByteArray(Charsets.UTF_8)))

    private fun hintHtml(): String =
        "<html><body style='background:#101726;color:#e8ebff;font-family:sans-serif;padding:26px;line-height:1.55'>" +
        "<h2 style='margin:0 0 10px'>PlannerTaTe</h2><p>" +
        getString(R.string.planner_need_sync).replace("\n", "<br>") + "</p></body></html>"
}
