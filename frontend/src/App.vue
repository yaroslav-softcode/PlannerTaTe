<script setup>
import { ref, computed, reactive, nextTick, onMounted, onBeforeUnmount, toRaw, watch } from 'vue'
import { LGraph, LGraphCanvas, LGraphNode, LiteGraph } from 'litegraph.js'
import { NODE_COLORS, COLOR_NAMES, L18N, STATUS_SHORT, REPEATS, REPEATS_SHORT } from './i18n.js'
import { THEMES, THEME_IDS, CUSTOM_ID, setActiveTheme, theme, themeId, accentOf, linkColorOf, statusColorOf, STATUS_COLOR, rgba, customCfg, setCustom } from './themes.js'
import DescReader from './components/DescReader.vue'
import LiteInspector from './components/LiteInspector.vue'
import ReminderList from './components/ReminderList.vue'
import CalendarPanel from './components/CalendarPanel.vue'
import ReminderPanel from './components/ReminderPanel.vue'
import LicensePanel from './components/LicensePanel.vue'
import AboutPanel from './components/AboutPanel.vue'
import PhoneInstallPanel from './components/PhoneInstallPanel.vue'
import RestorePanel from './components/RestorePanel.vue'
import { installTouchSupport } from './touch.js'

// --- Регистрация кастомного прямоугольного узла (PlannerTaTe) ---
// Скруглённый rect как standalone-хелпер: roundRect(ctx, x, y, w, h, r).
// Работает в любом canvas-контексте — рисует по moveTo/lineTo/arcTo, не зависит от ctx.roundRect.
function roundRect(ctx, x, y, w, h, r) {
  const rad = typeof r === 'number' ? [r, r, r, r] : (r || [])
  const [tl, tr, br, bl] = rad.length >= 4 ? rad : [0, 0, 0, 0]
  ctx.beginPath()
  ctx.moveTo(x + tl, y)
  ctx.lineTo(x + w - tr, y)
  ctx.arcTo(x + w, y, x + w, y + tr, tr)
  ctx.lineTo(x + w, y + h - br)
  ctx.arcTo(x + w, y + h, x + w - br, y + h, br)
  ctx.lineTo(x + bl, y + h)
  ctx.arcTo(x, y + h, x, y + h - bl, bl)
  ctx.lineTo(x, y + tl)
  ctx.arcTo(x, y, x + tl, y, tl)
  ctx.closePath()
}

// 'YYYY-MM-DD' (значение <input type="date">) -> 'DD.MM.YY' для карточки.
function shortDate(iso) {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso || '')
  return m ? `${m[3]}.${m[2]}.${m[1].slice(2)}` : (iso || '')
}

// Значения по умолчанию для новой карточки-напоминания: сегодняшняя дата и ближайший круглый
// час (напоминание «через час», а не «в полночь») — так панель открывается с осмысленным сроком.
function todayISO() {
  const d = new Date()
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}
function defaultRemindTime() {
  const d = new Date(Date.now() + 3600 * 1000)
  return `${String(d.getHours()).padStart(2, '0')}:00`
}

// Разбивает текст на строки по ширине maxW (с учётом \n). Шрифт должен быть уже выставлен.
function wrapText(ctx, text, maxW) {
  const lines = []
  for (const paragraph of String(text || '').split('\n')) {
    let cur = ''
    for (const word of paragraph.split(' ')) {
      const test = cur ? cur + ' ' + word : word
      if (ctx.measureText(test).width > maxW && cur) { lines.push(cur); cur = word } else cur = test
    }
    if (cur || lines.length === 0) lines.push(cur)
  }
  return lines
}

// Быстрый перенос для ДЛИННЫХ текстов (описание карточки) — просьба Ярослава 05.10.26:
// на телефоне при приближении карточки с описанием в 5 000 знаков падали кадры.
// Отличия от wrapText: слова мерятся по отдельности и КЭШируются по шрифту (было — растущая
// строка на каждое слово), и есть ранняя остановка — больше maxLines строк не нужно, лишнее
// всё равно уходит под «…». Короткие тексты (название) по-прежнему идут через wrapText.
const WORD_W = new Map()
function wordWidth(ctx, word) {
  const k = ctx.font + '\u0001' + word
  let w = WORD_W.get(k)
  if (w === undefined) {
    w = ctx.measureText(word).width
    if (WORD_W.size > 40000) WORD_W.clear()   // страховка от бесконечного роста
    WORD_W.set(k, w)
  }
  return w
}

// Ширина самого ДЛИННОГО слова при текущем шрифте ctx. Нужна, чтобы кегль названия
// уменьшался и по ШИРИНЕ: wrapText переносит только по пробелам, а длинное слово
// («Вайбкодинг», время «15:00» на узкой карточке) иначе вылезало за края (Ярослав 10.10.26).
function widestWord(ctx, text) {
  let w = 0
  for (const para of String(text || '').split('\n')) {
    for (const word of para.split(' ')) {
      if (!word) continue
      const ww = wordWidth(ctx, word)
      if (ww > w) w = ww
    }
  }
  return w
}
function wrapTextLimited(ctx, text, maxW, maxLines) {
  const lines = []
  const sp = wordWidth(ctx, ' ')
  for (const paragraph of String(text || '').split('\n')) {
    let cur = '', curW = 0
    for (const word of paragraph.split(' ')) {
      if (!word) continue
      const ww = wordWidth(ctx, word)
      const test = cur ? curW + sp + ww : ww
      if (test > maxW && cur) {
        lines.push(cur)
        if (lines.length >= maxLines) return lines
        cur = word; curW = ww
      } else { cur = cur ? cur + ' ' + word : word; curW = test }
    }
    if (cur) lines.push(cur)
    if (lines.length >= maxLines) return lines
  }
  return lines.length ? lines : ['']
}

// Обрезает текст по ширине maxW, добавляя «…» (для нижних углов карточки).
const MAX_DESC_LINES = 3   // сколько строк описания помещаем в карточку 100×56
// Отрисовка карточки зависит от зума холста (просьба Ярослава 30.09.26):
//  • средний/дальний план (зум < zoomDetail()) — видно только НАЗВАНИЕ крупным кеглем
//    во всю карточку (мелкое описание на таком расстоянии всё равно не читается),
//    снизу остаются статус и срок, если они заданы;
//  • ближний план (зум ≥ zoomDetail(), то есть почти максимум — максимум холста 10) —
//    название уходит в шапку сверху, под ним описание ЦЕЛИКОМ: кегль подбирается так,
//    чтобы весь текст влез в карточку (вблизи мелкий шрифт уже читается).
// Порог перехода «средний → ближний план» — ОДИН на всё: по нему и показывается описание,
// и затеняется рисунок в авто-режиме (просьба Ярослава 05.10.26: «всё вместе»). Было 5.
// Теперь компьютер 4, телефон 3 — показывать раньше (экран телефона маленький: уже на ~3
// карточка занимает почти всю ширину, мелкий кегль читается). Телефон — по «грубому» указателю.
const ZOOM_DETAIL_DESKTOP = 4
const ZOOM_DETAIL_PHONE = 3
const IS_PHONE = (() => {
  try { return window.matchMedia('(pointer: coarse)').matches } catch (e) { return false }
})()
const zoomDetail = () => (IS_PHONE ? ZOOM_DETAIL_PHONE : ZOOM_DETAIL_DESKTOP)
const ZOOM_TITLE_MAX = 26   // крупное название на среднем плане: диапазон подбора кегля
const ZOOM_TITLE_MIN = 10
// Ниже этого кегля название не мельчим даже ради ширины: нечитаемо — тогда строка
// честно обрезается многоточием (fitText). Просьба Ярослава 10.10.26.
const ZOOM_TITLE_FIT_MIN = 7
const MIN_DESC_SIZE = 2.6   // мельче описание не читается даже вблизи

// --- Активное окно: рабочая область холста, ограниченная рамкой -----------------
// Ярослав 01.10.26: сначала собрали область вчетверо больше окна (стороны вдвое), потом откатили,
// затем «Сделай активное окно восемь раз больше» → площадь в 8 раз больше окна, то есть стороны
// в √8 ≈ 2.83 раза (карточки при этом того же размера). Внутри области рисуется сетка, по периметру
// идёт тонкая линия-рамка, панорама зажимается её краями, а отпущенные за границей карточки
// возвращаются внутрь — иначе их было бы не достать: за границу не уехать.
const FIELD_AREA_X = 8
const FIELD_SIDE_X = Math.sqrt(FIELD_AREA_X)    // ≈2.83 — во сколько раз сторона больше окна
const FIELD = { x: 0, y: 0, w: 1200, h: 800 }   // пересчитывается под окно в updateField()
function updateField() {
  const w = (canvasEl.value && canvasEl.value.clientWidth) || 1200
  const h = (canvasEl.value && canvasEl.value.clientHeight) || 800
  FIELD.w = Math.round(w * FIELD_SIDE_X)
  FIELD.h = Math.round(h * FIELD_SIDE_X)
}
let viewScale = 1           // текущий зум холста (обновляет хук onDrawBackground)
const ARROW_LEN = 9        // длина треугольника-указателя направления связи (координаты графа)

// Порты карточки — просьба Ярослава 06.10.26: вход — КОЛЬЦО, выход — ТОЧКА; оба стоят НА СЕРЕДИНЕ
// СТОРОН и всегда на ПРОТИВОПОЛОЖНЫХ сторонах. «Флип» — это когда вход и выход МЕНЯЮТСЯ МЕСТАМИ:
// подзадача уехала левее родителя — у родителя выход уезжает налево, вход направо; у подзадачи
// вход направо, выход налево (расчёт сторон — portSides). Одна формула на всё: отрисовку, концы
// связей (getConnectionPos) и попадание мышью.
const PORT = {
  r: 4.2,                 // радиус порта (координаты графа)
  ring: 2.2,              // толщина кольца на входе
}
// Плитка «Дом» (Ярослав 09.10.26): в 1.5 раза больше планшета, входов нет, ЧЕТЫРЕ выхода —
// слева, справа, сверху, снизу. Индекс слота = индекс стороны в HOME_SIDES.
const HOME_SIDE = 84
const HOME_SIDES = ['left', 'right', 'top', 'bottom']
// «Синхронизация» в центре «Дома» (Ярослав 15.10.26): радиус зоны клика значка обновления (F5).
const HOME_REFRESH_R = 13
// Значок (и зона клика) поднят на 5 px от центра плитки (3 px + 2 % высоты плитки, ~1.7 px)
// — просьбы Ярослава 15.10.26. Ещё +5 % высоты плитки (4.2 px) ВВЕРХ (Ярослав: «выше его
// положение на пять процентов» — поднимать, не увеличивая сам значок), затем −2 % (1.7 px)
// ВНИЗ (Ярослав 15.10.26: «сделай на два процента ниже»). Итого 9.2 − 1.7 = 7.5.
const HOME_REFRESH_DY = 7.5
// Кнопка «открыть описание целиком» — лупа с плюсом внутри (просьба Ярослава 05.10.26).
// Рисуем линиями, цветом текста карточки: у эмодзи на Windows свои цвета, а карточка должна
// жить в палитре темы (как будильник и значки вложений).
function drawZoomBtn(ctx, cx, cy, size, color) {
  const r = size * 0.33
  ctx.save()
  ctx.strokeStyle = color
  ctx.lineWidth = Math.max(1, size * 0.09)
  ctx.lineCap = 'round'
  ctx.beginPath()
  ctx.arc(cx, cy, r, 0, Math.PI * 2)               // линза
  ctx.stroke()
  const a = Math.PI * 0.25                          // рукоятка — вниз-вправо
  ctx.beginPath()
  ctx.moveTo(cx + Math.cos(a) * r, cy + Math.sin(a) * r)
  ctx.lineTo(cx + Math.cos(a) * (r + size * 0.28), cy + Math.sin(a) * (r + size * 0.28))
  ctx.stroke()
  const p = r * 0.52                                // плюс внутри линзы
  ctx.beginPath()
  ctx.moveTo(cx - p, cy); ctx.lineTo(cx + p, cy)
  ctx.moveTo(cx, cy - p); ctx.lineTo(cx, cy + p)
  ctx.stroke()
  ctx.restore()
}

// Локальная точка порта: СЕРЕДИНА стороны (side: 'left' | 'right' | 'top' | 'bottom').
// 'top'/'bottom' нужны плитке «Дом» — у неё выходы и на верхней, и на нижней грани.
function portLocalPos(node, side) {
  const w = node.size[0], h = node.size[1]
  if (side === 'top') return [w / 2, 0]
  if (side === 'bottom') return [w / 2, h]
  return side === 'left' ? [0, h / 2] : [w, h / 2]
}
// Стороны портов карточки: у неё ОДИН вход (кольцо) и ОДИН выход (точка), и они всегда на
// противоположных сторонах. Стороны считаем по связям: вход «смотрит» на свои источники (если
// все источники слева — кольцо слева; если подзадача левее родителя — у родителя кольцо уезжает
// направо), выход — на свои цели. Пустой порт встаёт напротив занятого; если и вход, и выход
// указывают в одну сторону — вход уступает выходу и уезжает на противоположную (так на карточке
// всегда видны ОБА порта, без наложений). Возвращает { in, out, hasIn, hasOut }.
function portSides(node) {
  const g = node.graph
  let inL = 0, inR = 0, outL = 0, outR = 0
  if (g) {
    const ins = node.inputs || []
    for (const s of ins) {
      const l = (s && s.link != null) ? g.links[s.link] : null
      const o = l ? g.getNodeById(l.origin_id) : null
      if (o) { if (o.pos[0] < node.pos[0]) inL++; else inR++ }
    }
    const outs = node.outputs || []
    for (const s of outs) {
      for (const lid of ((s && s.links) || [])) {
        const l = g.links[lid]
        const t = l ? g.getNodeById(l.target_id) : null
        if (t) { if (t.pos[0] < node.pos[0]) outL++; else outR++ }
      }
    }
  }
  const hasIn = (inL + inR) > 0, hasOut = (outL + outR) > 0
  let inSide = hasIn ? (inL > inR ? 'left' : inR > inL ? 'right' : 'left') : null
  let outSide = hasOut ? (outL > outR ? 'left' : outR > outL ? 'right' : 'right') : null
  if (!inSide && !outSide) { inSide = 'left'; outSide = 'right' }
  else if (!inSide) inSide = (outSide === 'left') ? 'right' : 'left'
  else if (!outSide) outSide = (inSide === 'left') ? 'right' : 'left'
  if (inSide === outSide) inSide = (outSide === 'left') ? 'right' : 'left'   // вход уступает выходу
  return { in: inSide, out: outSide, hasIn, hasOut }
}
// Будильник для монохромной темы: чашечка-циферблат, две «ножки», кнопка и стрелки — всё линиями
// цветом текста карточки (эмодзи ⏰ в Windows всегда цветной, поэтому знак рисуем сами).
function drawBellMono(ctx, cx, top, size, color) {
  const r = size * 0.33
  const cy = top + size * 0.64
  ctx.save()
  ctx.strokeStyle = color
  ctx.lineWidth = Math.max(1, size * 0.085)
  ctx.lineCap = 'round'
  ctx.beginPath(); ctx.arc(cx, cy, r, 0, Math.PI * 2); ctx.stroke()          // корпус
  ctx.beginPath(); ctx.arc(cx - r, cy - r, r * 0.45, Math.PI * 1.08, Math.PI * 1.92); ctx.stroke()  // левая ножка
  ctx.beginPath(); ctx.arc(cx + r, cy - r, r * 0.45, Math.PI * 1.08, Math.PI * 1.92); ctx.stroke()  // правая ножка
  ctx.beginPath();                                                          // стрелки
  ctx.moveTo(cx, cy); ctx.lineTo(cx, cy - r * 0.6)
  ctx.moveTo(cx, cy); ctx.lineTo(cx + r * 0.48, cy + r * 0.2)
  ctx.stroke()
  ctx.beginPath(); ctx.moveTo(cx, cy - r * 1.5); ctx.lineTo(cx, cy - r * 1.06); ctx.stroke()  // кнопка
  ctx.restore()
}

// Цвет порта: вход — цвет входящей связи ЭТОГО слота, выход — акцент самой карточки.
// Свободный порт (нет связей) отдаём теме — см. portIdle в themes.js.
function portColor(node, isInput, slot) {
  const g = node.graph
  if (!g) return null
  if (!isInput) return linkColorOf(node.color)
  const il = node.inputs && node.inputs[slot]
  const l = (il && il.link != null) ? g.links[il.link] : null
  if (l) {
    const src = g.getNodeById(l.origin_id)
    if (src) return linkColorOf(src.color)
  }
  return null
}
function fitText(ctx, text, maxW) {
  if (ctx.measureText(text).width <= maxW) return text
  let s = text
  while (s.length > 1 && ctx.measureText(s + '…').width > maxW) s = s.slice(0, -1)
  return s + '…'
}

// --- Рисунки на карточках ---------------------------------------------------
// Картинка хранится как data-URL прямо в узле (и, значит, в graph.json).
// Кеш: один HTMLImageElement на каждый data-URL, иначе Image() создавался бы каждый кадр.
const IMG_CACHE = new Map()
function getImage(src) {
  let img = IMG_CACHE.get(src)
  if (!img) {
    img = new Image()
    img.onload = () => { if (liteCanvas) liteCanvas.setDirty(true, true) }
    img.onerror = () => { if (liteCanvas) liteCanvas.setDirty(true, true) }
    img.src = src
    IMG_CACHE.set(src, img)
  }
  return img
}

// Уменьшает картинку до maxSide по большей стороне; отдаёт { blob, w, h } — JPEG-копию
// (её сохраняем в папку blobs отдельным файлом, а в графе держим только ссылку: иначе
// graph.json распухнет от оригиналов и каждое автосохранение будет гонять мегабайты)
// и размеры уменьшенной копии в тех же пропорциях, что оригинал (нужны карточке-рисунку —
// см. createImageCard). Прозрачность заливаем фоном.
function shrinkImage(src, maxSide = 360, quality = 0.85) {
  return new Promise((resolve) => {
    const img = new Image()
    img.onload = () => {
      try {
        const k = Math.min(1, maxSide / Math.max(img.width || 1, img.height || 1))
        const w = Math.max(1, Math.round((img.width || 1) * k))
        const h = Math.max(1, Math.round((img.height || 1) * k))
        const c = document.createElement('canvas')
        c.width = w; c.height = h
        const cx = c.getContext('2d')
        cx.fillStyle = '#1e1e2e'; cx.fillRect(0, 0, w, h)
        cx.drawImage(img, 0, 0, w, h)
        c.toBlob((b) => resolve(b ? { blob: b, w, h } : null), 'image/jpeg', quality)
      } catch (e) { console.error(e); resolve(null) }
    }
    img.onerror = () => resolve(null)
    img.src = src
  })
}

// Кладёт уменьшенную картинку на сервер (папка blobs рядом с graph.json) и возвращает
// ссылку вида /images/<хэш>.jpg. Старые карточки с data-URL работают как прежде —
// пересылать их не нужно.
async function saveImageBlob(blob) {
  try {
    const fd = new FormData()
    fd.append('file', blob, 'image.jpg')
    const r = await fetch('/api/image/save', { method: 'POST', body: fd })
    const j = await r.json()
    return (j && j.status === 'ok') ? j.url : null
  } catch (e) { console.error(e); return null }
}

class RectNode extends LGraphNode {
  constructor() {
    super()
    // Название новой карточки — по языку интерфейса (Ярослав 08.10.26: при английском
    // английском и писать; раньше здесь стоял русский «Задача» мимо i18n).
    this.title = t('taskTitle')
    // Вид карточки: 'task' — задача, 'notify' — напоминание (значок ⏰ и свой цвет).
    // Ярослав 01.10.26: «В левом меню там, где у нас плюс задача ниже сделай кнопку + уведомление» (так он называл её до переименования в напоминание).
    this.kind = 'task'
    this.color = '#5b8fd9'
    // Заливку и рамку карточки рисует тема (onDrawBackground), поэтому штатный фон
    // LiteGraph держим прозрачным: иначе он перекрывает полупрозрачное «стекло»
    // и градиент холста, который должен просвечивать сквозь карточку.
    this.bgcolor = 'rgba(0,0,0,0)'
    this.tags = []
    this.status = ''
    this.description = ''
    this.due = ''
    this.image = ''   // ФОН карточки: data-URL (копия внутри узла; «рисунок» → «фон», 03.10.26)
    // ССЫЛКИ НА ФАЙЛЫ в системе — массив ПОЛНЫХ путей, не больше MAX_FILES (файлы НЕ копируем).
    this.files = []
    this._badges = []   // места значков вложения в локальных координатах — для попадания мышью
    // Затенение рисунка: 'auto' — как раньше (затемняем только на среднем/дальнем плане),
    // 'on' — всегда включено, 'off' — всегда выключено. Выбирается в панели карточки.
    this.dimMode = 'auto'
    // --- Поля НАПОМИНАНИЯ (используются только при kind = 'notify') ---
    // Когда и как прозвучит: дата лежит в общем поле due, время — своё поле.
    // Частота («повторения») и каналы доставки заполняются в панели напоминания
    // (ReminderPanel.vue). Само срабатывание в срок — следующий шаг, здесь только данные и вид.
    // Отдельного «количества» нет: сколько раз — задаёт частота (Ярослав 01.10.26: «количество
    // повторений вообще убери»).
    this.remindTime = '09:00'    // 'HH:MM' — во сколько прозвучит
    this.repeatMode = 'once'     // once | daily | weekly | weekdays | monthly
    // Куда придёт напоминание: pc (Windows) | phone (телефон) | tablet (планшет). По умолчанию
    // включены ВСЕ ТРИ (просьба Ярослава 06.10.26) — лишний канал снимается галочкой в панели.
    this.channels = ['pc', 'phone', 'tablet']
    this.inputs = [{ name: 'вход', type: '*', link: null, label: '' }]
    this.outputs = [{ name: 'выход', type: '*', links: null, label: '' }]
    this.hideSlotDots()
    // Убираем встроенную шапку LiteGraph (заголовок над карточкой), чтобы задача не дублировалась.
    this.constructor.title_mode = LiteGraph.NO_TITLE
    // БАГ (нашёл Ярослав 01.10.26): шапки у карточки нет, но LiteGraph всё равно держал
    // невидимую кнопку сворачивания в полосе NODE_TITLE_HEIGHT (30 px) НАД карточкой у левого
    // края. Клик по верхней кромке рядом с левым углом попадал в неё -> карточка сворачивалась
    // («рамка смещается и выделяет только верхнюю часть панельки»). Гасим сворачивание класса.
    this.constructor.collapsable = false
    this.size = [100, 56] // ~16:9 (ширина = высота * 16/9), та же высота, короче длина
  }

  // Зона нажатия — ровно карточка. Библиотека (LGraphNode.isPointInside) добавляет сверху
  // полосу под несуществующий заголовок (NODE_TITLE_HEIGHT = 30 px, холст не в live-режиме) и
  // почти срезает нижнюю кромку: клик ВЫШЕ карточки выбирал её, а по нижней границе — не
  // выбирал (жалоба Ярослава 01.10.26: «смести область нажатия вниз»). По бокам оставляем
  // библиотечные ±4 px, сверху и снизу — по 2 px, чтобы кромки уверенно брались мышью.
  // Угловой ресайз (см. обёртку processMouseDown): пока угол зажат, карточку НЕ тащим —
  // LiteGraph видит true и не начинает перетаскивание (block_drag_node).
  onMouseDown(e, pos, canvas) {
    // «Синхронизация» в центре «Дома»: клик по значку = перезагрузка страницы (как F5).
    // Зона активна и с фоновой картинкой (значок скрыт, клик остаётся) — Ярослав 15.10.26.
    if (this.device === 'home' && pos) {
      const dx = pos[0] - this.size[0] / 2, dy = pos[1] - (this.size[1] / 2 - HOME_REFRESH_DY)
      if (dx * dx + dy * dy <= HOME_REFRESH_R * HOME_REFRESH_R) { location.reload(); return true }
    }
    // Полоса перемотки видео (08.11.26): нажатие по ней — перемотка; возврат true запрещает
    // LiteGraph тащить карточку (block_drag_node), как и при угловом ресайзе.
    if (e.which === 1 && pos && canvas && this._seekBar) {
      const b = this._seekBar
      if (pos[0] >= b.x && pos[0] <= b.x + b.w && pos[1] >= b.y && pos[1] <= b.y + b.h) {
        videoSeekStart(this, canvas, pos[0])
        return true
      }
    }
    return !!(canvas && canvas._ptCorner)
  }
  isPointInside(x, y, margin) {
    const m = margin || 0
    const px = this.pos[0], py = this.pos[1], w = this.size[0], h = this.size[1]
    return x > px - 4 - m && x < px + w + 4 + m && y > py - 2 - m && y < py + h + 2 + m
  }
  // Узел удалён из графа (Delete, корзина, подмена графа): гасим плеер этой карточки, иначе
  // звук продолжил бы играть после удаления.
  onRemoved() {
    stopVideoOn(this)
  }
  // Текст «во сколько прозвучит» для карточки-напоминания. «×N» больше нет: количество убрано,
  // частоту задаёт поле «Повторения» (Ярослав 01.10.26).
  reminderTimeText() {
    return String(this.remindTime || '').trim() || '--:--'
  }
  // Подпись повторения для нижней строки карточки. На карточке — КОРОТКАЯ форма
  // («ежеднев.», «еженед.», «ежемес.»): полные слова упирались в дату и обрезались многоточием
  // (Ярослав 01.10.26). В панели напоминания остаются полные слова (REPEATS).
  // Каналы доставки на карточку НЕ выводим: на 100 px она влезает только с повторением и датой,
  // каналы видны и выбираются в панели напоминания (решение после замера 01.10.26).
  repeatLabel() {
    const loc = (lang && lang.value) === 'en' ? 'en' : 'ru'
    const dict = REPEATS_SHORT[loc] || REPEATS_SHORT.ru
    return dict[this.repeatMode] || dict.once
  }
  // Кастомные поля (статус / описание / срок / теги) LiteGraph сам не сохраняет —
  // дописываем их в объект сериализации. Обратно они восстанавливаются автоматически
  // (LGraphNode.configure копирует все ключи из info), отдельный onConfigure не нужен.
  onSerialize(o) {
    o.status = this.status || ''
    o.description = this.description || ''
    o.due = this.due || ''
    o.tags = this.tags || []
    o.image = this.image || ''
    // Ссылки на файлы. Граф, сохранённый прошлой версией, держал одну ссылку в поле file —
    // не теряем её: переводим в список.
    const fLinks = Array.isArray(this.files) ? this.files.filter(Boolean).slice(0, MAX_FILES) : []
    if (!fLinks.length && this.file) fLinks.push(this.file)
    o.files = fLinks
    o.dimMode = this.dimMode || 'auto'
    o.kind = this.kind || 'task'
    // Панель устройства: 'phone' | 'tablet' — по нему рисуется глиф устройства и привязываются
    // задачи, пришедшие с устройства синхронизацией (06.10.26).
    // 29.11.26: пользовательские устройства (d3, d4, …) хранят ещё тип и своё название.
    if (this.kind === 'device') {
      o.device = this.device || 'phone'
      if (this.deviceType) o.deviceType = this.deviceType
      if (this.deviceName) o.deviceName = this.deviceName
    }
    // Поля напоминания — чтобы не потерялись при сохранении в graph.json.
    o.remindTime = this.remindTime || ''
    o.repeatMode = this.repeatMode || 'once'
    o.channels = Array.isArray(this.channels) ? this.channels.slice() : []
  }
  // Старые графы хранят непрозрачный bgcolor: на загрузке сбрасываем его в прозрачный,
  // чтобы карточку всегда рисовала активная тема, а не «зашитый» в файл цвет.
  // Там же гасим заводские точки портов (их мог восстановить configure из файла).
  onConfigure() {
    this.bgcolor = 'rgba(0,0,0,0)'
    this.hideSlotDots()
    // Панель устройства — системная плитка: вход ей не нужен (кольца нет), ресайз запрещён
    // (LiteGraph эти поля из файла не восстанавливает — задаём при каждой загрузке графа).
    // «Дом» (Ярослав 09.10.26): кроме отсутствия входа — ЧЕТЫРЕ выхода (слева, справа, сверху,
    // снизу); индекс слота = индекс стороны в HOME_SIDES.
    if ((this.kind || 'task') === 'device') {
      this.resizable = false; this.inputs = []
      // Выходы «Дома» привязаны к сторонам НАВСЕГДА (индекс слота = HOME_SIDES), но ссылки
      // из сохранённого графа бережём: перекладываем их в слоты той же стороны.
      if (this.device === 'home' && Array.isArray(this.outputs) && this.outputs.length) {
        const old = this.outputs
        this.outputs = HOME_SIDES.map((_, i) => old[i] || { name: 'выход', type: '*', links: null, label: '' })
      }
    }
  }
  // Заводские точки портов LiteGraph рисует своим зелёным (#7F7). Гасим их прозрачным
  // цветом слота — свои порты (кольцо на входе, точка на выходе) рисует тема.
  hideSlotDots() {
    for (const list of [this.inputs, this.outputs]) {
      if (!list) continue
      for (const s of list) {
        s.color_on = 'rgba(0,0,0,0)'; s.color_off = 'rgba(0,0,0,0)'
        s.label = ''   // иначе LiteGraph пишет у слота его имя — «вход»/«выход» (замечание Ярослава)
      }
    }
  }
  // LiteGraph.addInput() внутри делает setSize(this.computeSize()) — это пересчитывает размер
  // и превращает его в Float32Array, ломая утверждённый размер карточки 100×56 (видно при fan-in,
  // когда к занятому входу добавляется второй). После вызова возвращаем фиксированный размер.
  addInput(name, type, extra_info) {
    const input = super.addInput(name, type, extra_info)
    this.size = [100, 56]
    this.hideSlotDots()   // новый слот тоже не должен рисовать заводскую зелёную точку
    return input
  }
  // Симметрично: LiteGraph.addOutput() тоже внутри пересчитывает размер (setSize(computeSize())),
  // ломая утверждённый размер карточки 100×56 и плитки 56×56. Возвращаем размер как был.
  addOutput(name, type, extra_info) {
    const keep = [this.size[0], this.size[1]]
    const output = super.addOutput(name, type, extra_info)
    this.size = keep
    this.hideSlotDots()
    return output
  }
  // Минимум РЕСАЙЗА: LiteGraph при перетаскивании уголка берёт минимум из computeSize().
  // У обычной карточки он статический — RectNode.size = [100, 28] (ниже по файлу).
  // У карточки-напоминания (kind 'notify') минимальная ШИРИНА меньше — 56; высота та же
  // (просьба Ярослава 10.10.26). Увеличивать можно как и раньше, без ограничений.
  computeSize(out) {
    // Пол высоты напоминания — 56, как у плиток «Смартфон»/«Планшет» (Ярослав 12.10.26):
    // ниже значки, время и дата не помещаются.
    if ((this.kind || 'task') === 'notify') return [56, 56]
    // Пол плитки устройства (Ярослав 15.10.26): «Смартфон»/«Планшет» можно растягивать
    // больше минимума 56×56; «Дом» не тянется вовсе (resizable = false).
    if ((this.kind || 'task') === 'device') {
      const s = this.device === 'home' ? HOME_SIDE : DEVICE_SIDE
      return [s, s]
    }
    return super.computeSize(out)
  }
  // Несколько карточек на один вход: при подключении к уже занятому слоту создаём новый пустой.
  onBeforeConnectInput(target_slot) {
    // Проверка дупликата ДО создания точки-призрака.
    // Источник перетаскиваемой связи — на канвасе (драг). Отменяем попытку,
    // если между этим источником и текущей задачей связь уже есть —
    // тогда LiteGraph не создаст вторую точку и вторую линию.
    const src = liteCanvas && liteCanvas.connecting_node ? toRaw(liteCanvas.connecting_node) : null
    if (src) {
      for (const id in this.graph.links) {
        const link = this.graph.links[id]
        if (link && link.origin_id == src.id && link.target_id == this.id) {
          return false
        }
      }
    }
    if (this.inputs[target_slot] && this.inputs[target_slot].link != null) {
      const idx = this.inputs.length + 1
      const slot = this.addInput(`вход ${idx}`, '*')
      slot.label = ''
      return this.inputs.length - 1
    }
    return target_slot
  }
  // Одна связь между двумя задачами: отменяем попытку повторно привязать тот же узел к тому же целевому.
  // Работает как для драг-дропа, так и для программного connect(). Разные узлы на один приёмник (fan-in) не блокируются — у них другой origin_id.
  onConnectOutput(slot, inputType, input, target_node) {
    if (!this.graph || !target_node) return true
    for (const id in this.graph.links) {
      const link = this.graph.links[id]
      if (link && link.origin_id == this.id && link.target_id == target_node.id) {
        return false
      }
    }
    return true
  }
  // Раскладывать исходящие связи по слотам больше не нужно: сторона порта общая на карточку
  // (см. portSides), все выходные слоты рисуются в ОДНУ точку-выход.
  // Дубль «этот же источник → этот же приёмник» отбивает onConnectOutput выше, остальное —
  // заводское поведение LiteGraph.
  // Вся внешность карточки берётся из активной темы (палитра — src/themes.js),
  // цвет-акцент — это выбор пользователя (node.color), он же рамка и полоса.
  onDrawBackground(ctx) {
    const w = this.size[0], h = this.size[1]
    const t = theme().node
    const acc = accentOf(this.color)
    const r = Math.max(2, Math.min(t.radius, h / 2, w / 2))
    if ((this.kind || 'task') === 'device') { this.drawDeviceTile(ctx, t, acc, r); return }
    const statusColor = statusColorOf(this.status || 'none')

    // 1. Тело карточки: градиент темы (у «стекла» полупрозрачный — сквозь него виден холст).
    ctx.save()
    if (t.shadow) { ctx.shadowColor = t.shadow.color; ctx.shadowBlur = t.shadow.blur; ctx.shadowOffsetY = t.shadow.oy || 0 }
    roundRect(ctx, 0, 0, w, h, r)
    const g = ctx.createLinearGradient(0, 0, 0, h)
    g.addColorStop(0, t.fillTop(acc))
    g.addColorStop(1, t.fillBot(acc))
    ctx.fillStyle = g
    ctx.fill()
    ctx.restore()

    // 2. Рисунок = фон карточки (object-fit: cover) + затемнение, чтобы текст читался.
    if (this.image) {
      const img = getImage(this.image)
      if (img.complete && img.naturalWidth) {
        const k = Math.max(w / img.naturalWidth, h / img.naturalHeight)
        const dw = img.naturalWidth * k, dh = img.naturalHeight * k
        ctx.save()
        roundRect(ctx, 0, 0, w, h, r); ctx.clip()
        ctx.drawImage(img, (w - dw) / 2, (h - dh) / 2, dw, dh)
        // Затенение рисунка. По умолчанию ('auto') затемняем только на среднем/дальнем плане:
        // там на карточке лишь название, и оно должно читаться по рисунку, а вблизи появляется
        // описание и рисунок показывается как есть. В панели карточки это можно переключить
        // на «всегда включено» / «всегда выключено» (просьба Ярослава 01.10.26).
        const dimMode = this.dimMode || 'auto'
        if (dimMode === 'on' || (dimMode === 'auto' && viewScale < zoomDetail())) {
          ctx.fillStyle = t.imgDim
          ctx.fillRect(0, 0, w, h)
        }
        ctx.restore()
      }
    }

    // 2б. Живое видео карточки (06.11.26): пока включено — вместо постера рисуем КАДР видео
    // в тех же границах (object-fit: cover). Покадрово, потому что холст — это canvas, а кадры
    // отдаёт скрытый <video>, который тянет файл потоком с /api/media (см. toggleVideoOn).
    if (this._videoEl && this._videoEl.videoWidth) {
      const v = this._videoEl
      const k = Math.max(w / v.videoWidth, h / v.videoHeight)
      const dw = v.videoWidth * k, dh = v.videoHeight * k
      ctx.save()
      roundRect(ctx, 0, 0, w, h, r); ctx.clip()
      ctx.drawImage(v, (w - dw) / 2, (h - dh) / 2, dw, dh)
      ctx.restore()
    }

    // 3. Рамка: цвет — акцент узла, свечение — из темы (у неона сильное, у светлой темы нет).
    ctx.save()
    if (t.glowBlur) { ctx.shadowColor = t.glowColor(acc); ctx.shadowBlur = t.glowBlur; ctx.shadowOffsetY = t.glowOffsetY || 0 }
    roundRect(ctx, t.borderW / 2, t.borderW / 2, w - t.borderW, h - t.borderW, r)
    ctx.lineWidth = t.borderW
    ctx.strokeStyle = t.border(acc)
    ctx.stroke()
    ctx.restore()

    // 4. Блик по верху внутри — «стекло» (тема A).
    if (t.inner) {
      ctx.save()
      roundRect(ctx, 0, 0, w, h, r); ctx.clip()
      ctx.strokeStyle = t.inner; ctx.lineWidth = 1
      ctx.beginPath(); ctx.moveTo(r * 0.7, 1.2); ctx.lineTo(w - r * 0.7, 1.2); ctx.stroke()
      ctx.restore()
    }

    // 5. Полоса статуса слева (её цвет — статус, а не акцент карточки).
    // Без выбранного статуса полосы НЕТ (просьба Ярослава 07.10.26: серая плашка при пустом
    // статусе не рисовалась — полоса только для «Готово»/«В работе»/«Ожидание»/«Проблема»).
    const st = t.stripe
    if (this.status && st && st.w) {
      ctx.save()
      roundRect(ctx, 0, 0, w, h, r); ctx.clip()
      if (st.glow) { ctx.shadowColor = statusColor; ctx.shadowBlur = st.glow }
      ctx.fillStyle = statusColor
      const inset = st.inset || 0
      if (st.radius) roundRect(ctx, 0, inset, st.w, h - inset * 2, st.radius)
      else { ctx.beginPath(); ctx.rect(0, 0, st.w, h) }
      ctx.fill()
      ctx.restore()
    }
  }
  // --- Панель устройства («Смартфон»/«Планшет»), 06.10.26 ----------------------------------
  // Квадратная плитка 56×56: тело как у карточки (палитра активной темы), внутри — глиф
  // устройства и подпись. Глиф рисуем ЛИНИЯМИ, как значки вложений и будильник: эмодзи
  // в Windows всегда цветные и не слушаются тем. Порт-точка — на середине обращённой стороны,
  // onDrawForeground. Плитку нельзя удалить (deleteSelected/duplicateNode не трогают),
  // задачи с устройства встают к ней детьми, файл с плитки уезжает на устройство.
  // Параметр темы зовём tm: имя t внутри занято функцией перевода (иначе на каждом кадре
  // падало «I is not a function» — подпись панели не рисовалась. Баг найден и исправлен 06.10.26).
  drawDeviceTile(ctx, tm, acc, r) {
    const w = this.size[0], h = this.size[1]
    const isHome = this.device === 'home'
    // Тип значка: у пользовательских устройств он в deviceType (d3, d4, …),
    // у старых плиток тип совпадает с самим device (29.11.26).
    const isTab = (this.deviceType ? this.deviceType === 'tablet' : this.device === 'tablet')
    // 1. Тело: градиент темы + тень (как у карточки).
    ctx.save()
    if (tm.shadow) { ctx.shadowColor = tm.shadow.color; ctx.shadowBlur = tm.shadow.blur; ctx.shadowOffsetY = tm.shadow.oy || 0 }
    roundRect(ctx, 0, 0, w, h, r)
    const g = ctx.createLinearGradient(0, 0, 0, h)
    g.addColorStop(0, tm.fillTop(acc))
    g.addColorStop(1, tm.fillBot(acc))
    ctx.fillStyle = g
    ctx.fill()
    ctx.restore()
    // 2. Фон, брошенный на «Дом» перетаскиванием (Ярослав 09.10.26): картинка перекрывает
    // плитку, и домик-глиф перестаёт быть виден (подпись остаётся). Рисуем ДО рамки, чтобы
    // рамка и свечение плитки оставались поверх картинки (как у обычной карточки).
    const cx = w / 2
    const homeBg = isHome && this.image && getImage(this.image).complete && getImage(this.image).naturalWidth
    if (homeBg) {
      const img = getImage(this.image)
      const k = Math.max(w / img.naturalWidth, h / img.naturalHeight)
      const dw = img.naturalWidth * k, dh = img.naturalHeight * k
      ctx.save()
      roundRect(ctx, 0, 0, w, h, r); ctx.clip()
      ctx.drawImage(img, (w - dw) / 2, (h - dh) / 2, dw, dh)
      // Затемнения НЕТ: «фон должен быть не затемнённый» (Ярослав 09.10.26).
      ctx.restore()
    }
    // 3. Рамка: цвет — акцент темы, свечение — из темы (у светлых тем его нет).
    ctx.save()
    if (tm.glowBlur) { ctx.shadowColor = tm.glowColor(acc); ctx.shadowBlur = tm.glowBlur; ctx.shadowOffsetY = tm.glowOffsetY || 0 }
    roundRect(ctx, tm.borderW / 2, tm.borderW / 2, w - tm.borderW, h - tm.borderW, r)
    ctx.lineWidth = tm.borderW
    ctx.strokeStyle = tm.border(acc)
    ctx.stroke()
    ctx.restore()
    // 4. Блик по верху внутри — «стекло».
    if (tm.inner) {
      ctx.save()
      roundRect(ctx, 0, 0, w, h, r); ctx.clip()
      ctx.strokeStyle = tm.inner; ctx.lineWidth = 1
      ctx.beginPath(); ctx.moveTo(r * 0.7, 1.2); ctx.lineTo(w - r * 0.7, 1.2); ctx.stroke()
      ctx.restore()
    }
    // 5. Глиф устройства: корпус, экран (подкрашен акцентом), детали.
    ctx.save()
    ctx.lineJoin = 'round'
    ctx.strokeStyle = tm.titleColor
    ctx.fillStyle = tm.titleColor
    ctx.lineWidth = 1.3
    if (isHome) {
      // Ярослав 23.10.26: «Дом» теперь можно РАСТЯГИВАТЬ — HOME_SIDE это МИНИМУМ. Глиф рисуем
      // в его родной системе 84×84 и масштабируем к центру плитки: домик и стрелки растут
      // вместе с ней и остаются по центру (раньше координаты были жёстко в пикселях).
      const hk = Math.max(1, Math.min(w / HOME_SIDE, h / HOME_SIDE))
      ctx.save()
      ctx.translate(w / 2, h / 2)
      ctx.scale(hk, hk)
      ctx.translate(-HOME_SIDE / 2, -HOME_SIDE / 2)
      const hcx = HOME_SIDE / 2
      if (!homeBg) {
      // «Дом» — вариант Ярослава 09.10.26: крыша опущена ниже (свесы на середине высоты,
      // стены начинаются чуть выше линии свеса, скат проходит вплотную над углами стен).
      // ТОЛЬКО контуры (никакой заливки), симметричен. Подписи нет — глиф по центру плитки.
      ctx.lineWidth = 1.6
      const top = 18, eave = top + 24, base = top + 48   // H=48, свес ровно на 0.5H
      const roofHalf = 24, wallHalf = 17
      const wallTop = top + 20                            // стены чуть выше свеса
      ctx.beginPath()   // крыша со свесом (опущена)
      ctx.moveTo(hcx - roofHalf, eave); ctx.lineTo(hcx, top); ctx.lineTo(hcx + roofHalf, eave); ctx.stroke()
      ctx.beginPath()   // стены и пол
      ctx.moveTo(hcx - wallHalf, wallTop); ctx.lineTo(hcx - wallHalf, base)
      ctx.lineTo(hcx + wallHalf, base); ctx.lineTo(hcx + wallHalf, wallTop); ctx.stroke()
      ctx.beginPath()   // дверь по центру
      ctx.moveTo(hcx - 4.5, base); ctx.lineTo(hcx - 4.5, base - 14)
      ctx.lineTo(hcx + 4.5, base - 14); ctx.lineTo(hcx + 4.5, base); ctx.stroke()
      const ws = 8, wy = top + 26   // два окна
      ctx.beginPath(); ctx.rect(hcx - 14.5, wy, ws, ws); ctx.stroke()
      ctx.beginPath(); ctx.rect(hcx + 6.5, wy, ws, ws); ctx.stroke()
      }
      // «Синхронизация» в центре «Дома» (Ярослав 15.10.26): кнопка обновления (F5), значок №2.
      // С фоновой картинкой значок СКРЫТ (как глиф домика), зона клика остаётся активной.
      // Подложки и обводки НЕТ для всех тем (Ярослав 15.10.26): только стрелки акцентным цветом.
      if (!homeBg) {
        const cy0 = HOME_SIDE / 2 - HOME_REFRESH_DY
        const s = 13 / 24
        ctx.save()
        ctx.translate(hcx - 12 * s, cy0 - 12 * s); ctx.scale(s, s)
        ctx.lineWidth = 2.6; ctx.lineCap = 'round'; ctx.lineJoin = 'round'
        ctx.strokeStyle = acc
        ctx.stroke(new Path2D('M3.51 9a9 9 0 0 1 14.85-3.36L23 10'))
        ctx.stroke(new Path2D('M1 14l4.64 4.36A9 9 0 0 0 20.49 15'))
        ctx.beginPath(); ctx.moveTo(23, 4); ctx.lineTo(23, 10); ctx.lineTo(17, 10); ctx.stroke()
        ctx.beginPath(); ctx.moveTo(1, 20); ctx.lineTo(1, 14); ctx.lineTo(7, 14); ctx.stroke()
        ctx.restore()
      }
      ctx.restore()                     // конец масштабирования глифа «Дома»
      this.tooltip = t('refreshTip')   // LiteGraph покажет подсказку при наведении
    } else if (isTab) {
      const bw = 28, bh = 21, bx = cx - bw / 2, by = 10
      roundRect(ctx, bx, by, bw, bh, 3); ctx.stroke()
      ctx.save(); ctx.globalAlpha = 0.30; ctx.fillStyle = acc
      roundRect(ctx, bx + 2.2, by + 2.2, bw - 4.4, bh - 6.2, 1.5); ctx.fill(); ctx.restore()
      ctx.beginPath(); ctx.arc(cx, by + bh - 2, 0.9, 0, Math.PI * 2); ctx.fill()
    } else {
      const bw = 20, bh = 30, bx = cx - bw / 2, by = 4
      roundRect(ctx, bx, by, bw, bh, 3.8); ctx.stroke()
      ctx.save(); ctx.globalAlpha = 0.30; ctx.fillStyle = acc
      roundRect(ctx, bx + 2, by + 2.8, bw - 4, bh - 8.6, 2); ctx.fill(); ctx.restore()
      ctx.beginPath(); ctx.moveTo(cx - 3.4, by + 1.6); ctx.lineTo(cx + 3.4, by + 1.6); ctx.stroke()
      ctx.beginPath(); ctx.arc(cx, by + bh - 2.8, 1.1, 0, Math.PI * 2); ctx.stroke()
    }
    ctx.restore()
    // 6. Подпись: кегль не больше 10 (плитка маленькая), КАПС — как у названий темы.
    // У «Дома» подписи НЕТ вообще (Ярослав 09.10.26: «надпись дом убрать полностью») —
    // поэтому глиф центрирован по плитке.
    if (!isHome) {
      ctx.save()
      ctx.font = `${tm.titleWeight} ${Math.min(isHome ? 12 : 10, tm.titleSize)}px ${tm.titleFamily}`
      ctx.fillStyle = tm.titleColor
      ctx.textAlign = 'center'
      ctx.textBaseline = 'alphabetic'
      // Подпись: у пользовательского устройства — заданное имя, у «Смартфона»/«Планшета» —
      // локализованный текст (29.11.26).
      let label = String(this.deviceName || '').trim()
      if (!label) label = t(isHome ? 'deviceHome' : (isTab ? 'deviceTablet' : 'devicePhone'))
      if (tm.titleUp) label = label.toUpperCase()
      ctx.fillText(label, cx, h - 6)
      ctx.restore()
    }
  }
  // Порт панели устройства: точка на СЕРЕДИНЕ ОБРАЩЁННОЙ СТОРОНЫ (кольца нет — решение Ярослава
  // 06.10.26; место перенесено с верхнего центра 06.10.26 по его же просьбе: у «Смартфона» точка
  // справа по центру, у «Планшета» — слева, а если задача уехала на другую сторону — плитка
  // переворачивается, как обычная карточка). Задач с двух сторон — две точки.
  drawDeviceDot(ctx, t) {
    const color = linkColorOf(this.color)
    for (const pt of this.portPoints(false)) {
      ctx.save()
      ctx.shadowBlur = 0
      ctx.shadowColor = 'transparent'
      if (t.portGlow) { ctx.shadowColor = color; ctx.shadowBlur = t.portGlow }
      ctx.beginPath()
      ctx.arc(pt.lx, pt.ly, PORT.r, 0, Math.PI * 2)
      ctx.fillStyle = color
      ctx.fill()
      if (t.portOutline) {   // тонкий контур, чтобы точка читалась на светлой плитке
        ctx.shadowBlur = 0
        ctx.lineWidth = 1
        ctx.strokeStyle = t.portOutline
        ctx.stroke()
      }
      ctx.restore()
    }
  }
  // Концы связей и точки портов. Сторона порта — общая на карточку (portSides): вход всегда на
  // одной стороне, выход — на противоположной; все входящие сходятся в КОЛЬЦО, все исходящие
  // выходят из ТОЧКИ. «Флип» (вход и выход поменялись местами) пересчитывается на лету из
  // расположения карточек. Плитка устройства: точка-выход на обращённой стороне (без связей
  // базово: «Смартфон» — справа, «Планшет» — слева, просьба Ярослава 06.10.26).
  // Пока тянется новая связь, вход без единой входящей показываем на стороне драга — бросить
  // связь можно с любой стороны; после создания она встанет по общему правилу.
  getConnectionPos(is_input, slot_number, out) {
    const dst = out || [0, 0]
    const isDevice = (this.kind || 'task') === 'device'
    const isHome = isDevice && this.device === 'home'
    const ps = portSides(this)
    let side = is_input ? ps.in : ps.out
    if (isHome && !is_input) {
      // «Дом»: выход НАВСЕГДА привязан к слоту — 0 слева, 1 справа, 2 сверху, 3 снизу
      // (Ярослав 09.10.26). Карточка цепляется к БЛИЖАЙШЕМУ выходу: слот выбираем по тому,
      // с какой стороны дома стоит целевая карточка (см. homeSlotFor).
      side = HOME_SIDES[Math.max(0, Math.min(3, slot_number | 0))]
    } else if (isDevice) side = ps.hasOut ? ps.out : (((this.deviceType || this.device) === 'tablet') ? 'left' : 'right')
    if (is_input && !ps.hasIn && liteCanvas && liteCanvas.connecting_output &&
        liteCanvas.connecting_node && liteCanvas.connecting_node !== this) {
      const c = liteCanvas.connecting_node
      side = (c.pos[0] < this.pos[0]) ? 'left' : 'right'   // целимся туда, откуда тянут
    }
    const [lx, ly] = portLocalPos(this, side)
    dst[0] = this.pos[0] + lx
    dst[1] = this.pos[1] + ly
    // Направление конца линии — по стороне порта: линия из левого края сначала уходит ВЛЕВО и
    // лишь потом изгибается к задаче (поправка Ярослава 06.10.26 — сплайн загибался не туда).
    const slot = is_input ? (this.inputs || [])[slot_number] : (this.outputs || [])[slot_number]
    if (slot) slot.dir = (side === 'left') ? LiteGraph.LEFT : (side === 'top') ? LiteGraph.UP : (side === 'bottom') ? LiteGraph.DOWN : LiteGraph.RIGHT
    return dst
  }
  // Уникальные локальные точки портов (для отрисовки): входы или выходы. Несколько слотов,
  // сходящихся в одну точку (fan-in), дают одну точку; цвет берём у первого слота со связью.
  portPoints(isInput) {
    const list = isInput ? this.inputs : this.outputs
    const seen = new Map()
    if (list) {
      for (let i = 0; i < list.length; i++) {
        const p = this.getConnectionPos(!!isInput, i)
        const lx = Math.round(p[0] - this.pos[0]), ly = Math.round(p[1] - this.pos[1])
        const k = lx + ':' + ly
        const filled = isInput ? (list[i].link != null) : !!(list[i].links && list[i].links.length)
        const prev = seen.get(k)
        if (!prev) seen.set(k, { lx, ly, slot: i, filled })
        else if (filled && !prev.filled) { prev.slot = i; prev.filled = true }
      }
    }
    return Array.from(seen.values())
  }
  onDrawForeground(ctx) {
    const w = this.size[0], h = this.size[1]
    const t = theme().node

    // Панель устройства: кроме точки-порта на середине обращённой стороны ничего не рисуем (кольца нет).
    if ((this.kind || 'task') === 'device') { this.drawDeviceDot(ctx, t); return }

    // Разметка карточки сверху вниз: название (по центру), описание, нижняя строка —
    // статус слева и срок справа. Каждая зона отъедает высоту у той, что выше, поэтому
    // ничего не наезжает друг на друга. Шрифты/цвета — из темы.
    // План отображения выбирается по зуму холста: на среднем плане — только крупное
    // название (см. zoomDetail()), вблизи — шапка сверху и описание целиком мелким шрифтом.
    // Карточка-напоминание: значок ⏰ стоит СВЕРХУ ПО ЦЕНТРУ, поэтому текст вправо не сдвигаем
    // (Ярослав 01.10.26: «значок будильника должен быть сверху по центру» + «центрирование
    // основного названия проверь»).
    const bellPad = 0
    const titleCx = w / 2
    const loc = (lang && lang.value) === 'en' ? 'en' : 'ru'
    // Карточка-напоминания (kind 'notify') вместо названия показывает ЧТО и КОГДА прозвучит:
    // в слоте названия — время, в нижней строке СЛЕВА — ЗНАЧОК повторения (12.10.26, вместо
    // слов; эталон repeat-icons-final-11.html), СПРАВА — дата, как у задачи (Ярослав 01.10.26).
    const isRem = this.kind === 'notify'
    const statusText = isRem ? this.repeatLabel() : (STATUS_SHORT[loc][this.status] || '')
    // Сторона плашки-значка ≈ кегль подписей (как значок вложения). Слово остаётся в тултипе
    // и в панели напоминания (ReminderPanel — решение не менять).
    // Ярослав 12.10.26: плашка повтора +20%, затем ещё +40% к кеглю подписей; с вечера 12.10.26
    // плашка стоит В ЛЕВОМ ВЕРХНЕМ УГЛУ (нижняя строка целиком принадлежит дате).
    const repIcon = isRem ? Math.round(t.statusSize * 1.68) : 0
    const dueText = this.due ? shortDate(this.due) : ''   // у напоминания здесь дата срока
    // Описание: переносы строк, которые поставил пользователь, сохраняем (схлопываем
    // только пробелы внутри строки) — тогда карточка повторяет то, что видно в поле.
    const descText = isRem ? '' : (this.description || '')
      .split('\n').map(s => s.replace(/[ \t]+/g, ' ').trim()).filter(Boolean).join('\n')

    // Значки вложений стоят МЕЖДУ статусом и датой, поэтому их полосу отнимаем у подписей:
    // иначе статус и дата занимают всю ширину, коридора в середине нет — и значков не видно
    // (замер 03.10.26: на карточке со статусом и сроком значок не рисовался вовсе).
    // Высота значка — как у даты (просьба Ярослава 03.10.26), отсюда и небольшой размер.
    // ВАЖНО: объявлять badges/badgeS/badgeW ДО hasBadgeFile — иначе обращение до инициализации
    // и отрисовка падает с «Cannot access before initialization» (наступил 03.10.26).
    const badges = filesOf(this)
    const badgeS = badges.length ? t.statusSize : 0
    const badgeW = badgeS ? Math.round(badgeS * 0.82) : 0
    const badgeGap = badges.length > 3 ? 1 : 2     // чем больше ссылок, тем плотнее ряд
    const badgeZone = badgeS ? badges.length * badgeW + (badges.length - 1) * badgeGap + 8 : 0

    // Значки вложения (если к карточке приложены ссылки на файлы) занимают место в нижней
    // строке — значит, она существует, даже когда нет ни статуса, ни срока.
    const hasBadgeFile = badges.length > 0
    const hasFooter = !!(statusText || dueText || hasBadgeFile)
    // Нижняя строка (статус слева, срок справа) прижата к НИЖНЕЙ ГРАНИ карточки: зазор считаем
    // по чернилам глифов (actualBoundingBox*), а не по строчному боксу, — так надписи стоят
    // максимально близко к грани при любом шрифте (просьба Ярослава 01.10.26). Отсюда же берём
    // полосу footerH, которую нельзя занимать названию и описанию.
    const footerPad = 6                       // поля слева/справа у надписей
    const maxSide = Math.max(14, (w - badgeZone) / 2 - footerPad - 2)   // столько места каждому углу
    const footerBottomPad = 2                 // зазор от чернил до нижней грани карточки
    let footerAsc = Math.round(t.statusSize * 0.72)
    let footerDesc = Math.round(t.statusSize * 0.2)
    let statusShown = ''
    let dueShown = ''
    if (hasFooter) {
      // Раскладка нижней строки. Приоритет (просьба Ярослава 03.10.26): ДАТА -> ЗНАЧКИ -> СТАТУС.
      // Значки важнее статуса: если на всё места не хватает, они занимают полосу статуса, а сам
      // статус убирается целиком — от обрезанного «В…» толку нет, а дата остаётся целой.
      // Без значков всё как было: подписи делят ширину пополам (maxSide).
      const availW = w - footerPad * 2
      const GAP = 5, MIN_STATUS = 14
      let stNat = 0, duNat = 0
      if (!isRem && statusText) { ctx.font = `${t.statusWeight} ${t.statusSize}px ${t.statusFamily}`; stNat = ctx.measureText(statusText).width }
      if (dueText) { ctx.font = `${t.statusSize}px ${t.statusFamily}`; duNat = ctx.measureText(dueText).width }
      // С 12.10.26 (правка Ярослава) плашка повтора стоит В ЛЕВОМ ВЕРХНЕМ УГЛУ — нижняя строка
      // целиком принадлежит дате: лимит ей — вся ширина строки (плашку снизу не резервируем).
      let duLim = isRem ? availW : maxSide, stLim = maxSide
      if (badges.length) {
        // Значки занимают полосу ТОЙ подписи, которой нет: нет даты — берут и её место
        // (просьба Ярослава 03.10.26), поэтому под отсутствующую подпись ничего не резервируем.
        // У напоминания в этой полосе ещё и плашка повторения слева — отнимаем и её.
        duLim = dueText ? Math.max(16, Math.min(duNat, availW - badgeZone - GAP - (isRem ? stNat + GAP : 0))) : 0
        // Статусу — остаток; мало места, значит значки его вытеснили.
        const rest = availW - (duLim ? duLim + GAP : 0) - badgeZone
        stLim = stNat ? (rest >= MIN_STATUS ? Math.min(stNat, rest) : 0) : 0
      }
      if (!isRem && statusText && stLim > 0) {
        // Слово повторения с 12.10.26 на карточке НЕ рисуется — вместо него значок
        // (drawRepeatIcon), поэтому ветка isRem сюда не заходит. Для задач — как было.
        let leftLim = stLim
        statusShown = fitText(ctx, t.titleUp ? statusText.toUpperCase() : statusText, leftLim)
        const mSt = ctx.measureText(statusShown)
        if (mSt.actualBoundingBoxAscent > 0) footerAsc = mSt.actualBoundingBoxAscent
        if (mSt.actualBoundingBoxDescent > 0) footerDesc = mSt.actualBoundingBoxDescent
      }
      if (dueText) {
        dueShown = fitText(ctx, dueText, duLim)
        const mDue = ctx.measureText(dueShown)
        if (mDue.actualBoundingBoxAscent > 0) footerAsc = Math.max(footerAsc, mDue.actualBoundingBoxAscent)
        if (mDue.actualBoundingBoxDescent > 0) footerDesc = Math.max(footerDesc, mDue.actualBoundingBoxDescent)
      }
    }
    // Высота нижней полосы: по чернилам подписей, но не ниже значка (он выше строки текста).
    const footerH = hasFooter
      ? Math.round(Math.max(footerAsc + footerDesc + footerBottomPad + 4, badgeS ? badgeS + 5 : 0))
      : 0
    const footerBaseline = h - footerBottomPad - footerDesc
    // Вечер 12.10.26 (просьба Ярослава): у напоминания ВЕРХНЕЕ ПОЛЕ под плашку повтора и
    // будильник — то же, что нижнее поле под дату. Плашка/будильник стоят от верха на 3 px,
    // их низ = 3 + repIcon (плашка крупнее будильника), плюс тот же зазор 2 снизу.
    const headerH = isRem ? 3 + repIcon + 2 : 0
    // Высота, доступная названию и описанию (низ карточки отдаём под статус/срок,
    // у напоминания и верх — под плашку с будильником).
    const availH = Math.max(0, h - footerH - headerH)
    // Низ содержимого (шапка либо описание). Нижняя строка теперь у самой грани, но содержимое
    // всё равно не должно её задевать — эту полосу стерегут clamp'ы по footerH ниже.
    let contentBottom = 0

    // Название: в неоне — капсом. Сначала ставим шрифт, потом меряем (иначе перенос
    // считался по шрифту прошлого кадра).
    const raw = isRem ? this.reminderTimeText() : (t.titleUp ? String(this.title || '').toUpperCase() : String(this.title || ''))
    const setTitleFont = (size) => { ctx.font = `${t.titleWeight} ${size}px ${t.titleFamily}` }

    ctx.fillStyle = t.titleColor
    ctx.textBaseline = 'middle'
    ctx.textAlign = 'center'

    this._zoomBtn = null   // кнопка-лупа (телефон, ближний план) — пересчитывается ветками ниже
    // Видео (08.11.26): полоса перемотки видна только в ближнем плане — в среднем и дальнем
    // её не рисуем, а прошлую зону попадания снимаем (клик по ней не должен перематывать).
    this._seekBar = null
    if (viewScale < zoomDetail() || isRem) {   // напоминание всегда рисуем «крупно по центру»
      // СРЕДНИЙ/ДАЛЬНИЙ ПЛАН: название крупно, во всю карточку; описание не показываем.
      // Берём максимальный кегль из диапазона, при котором строки ещё влезают.
      const txtW = w - 14 - bellPad
      let size = ZOOM_TITLE_MAX, lines = [], lineHeight = 0
      for (; size >= ZOOM_TITLE_MIN; size -= 1) {
        setTitleFont(size)
        lines = wrapText(ctx, raw, txtW)
        lineHeight = Math.round(size * 1.12)
        if (lines.length * lineHeight <= availH - 2) break
      }
      // Второй проход — по ШИРИНЕ (просьба Ярослава 10.10.26): если слово шире полосы,
      // мельчим дальше (до ZOOM_TITLE_FIT_MIN), чтобы текст не вылезал за края карточки.
      for (let guard = 0; guard < 25 && size > ZOOM_TITLE_FIT_MIN && widestWord(ctx, raw) > txtW; guard++) {
        size -= 1
        setTitleFont(size)
        lines = wrapText(ctx, raw, txtW)
        lineHeight = Math.round(size * 1.12)
      }
      if (lines.length * lineHeight > availH - 2) {   // совсем длинное имя — режем строки
        if (size < ZOOM_TITLE_MIN) {                  // цикл дошёл до минимума, не уложившись
          size = ZOOM_TITLE_MIN
          setTitleFont(size)
          lines = wrapText(ctx, raw, txtW)
          lineHeight = Math.round(size * 1.12)
        }
        const keep = Math.max(1, Math.floor((availH - 2) / lineHeight))
        const rest = lines.slice(keep - 1).join(' ')
        lines = lines.slice(0, keep - 1)
        lines.push(fitText(ctx, rest, txtW))
      }
      setTitleFont(size)
      // Страховка: если даже минимальным кеглем строка шире полосы — обрезаем многоточием,
      // за края карточки не вылезаем никогда.
      lines = lines.map(line => (ctx.measureText(line).width > txtW ? fitText(ctx, line, txtW) : line))
      // Название — по центру КАРТОЧКИ, а не области без нижней строки (просьба Ярослава
      // 01.10.26): статус и срок на центровку не влияют. Ограничение одно — блок не должен
      // зайти в полосу нижней строки, иначе последняя строка ляжет на статус/срок.
      // Напоминание (вечер 12.10.26): сверху своё поле под плашку и будильник (headerH),
      // снизу — под дату (footerH); время центрируется ПОСЕРЕДИНЕ между этими полями.
      const blockH = lines.length * lineHeight
      const cy = isRem
        ? Math.max(headerH + blockH / 2, Math.min((headerH + h - footerH) / 2, h - footerH - blockH / 2))
        : Math.min(h / 2, h - footerH - blockH / 2)
      let y = Math.max(isRem ? headerH + 2 : 2, cy - blockH / 2) + lineHeight / 2
      for (const line of lines) {
        ctx.fillText(line, titleCx, y)
        y += lineHeight
      }
      contentBottom = y - lineHeight / 2
    } else {
      // БЛИЖНИЙ ПЛАН: название — в шапке сверху (как у обычной карточки).
      const top = 3
      const txtN = w - 24 - bellPad
      let fontSize = t.titleSize, lineHeight = t.titleLine
      setTitleFont(fontSize)
      let lines = wrapText(ctx, raw, txtN)
      if (lines.length * lineHeight > availH - 2) {   // очень длинное имя — чуть мельче
        fontSize = Math.max(9, t.titleSize - 2)
        lineHeight = Math.max(11, t.titleLine - 2)
        setTitleFont(fontSize)
        lines = wrapText(ctx, raw, txtN)
      }
      // Ширина (просьба Ярослава 10.10.26): длинное слово не должно вылезать за края —
      // мельчим кегль до ZOOM_TITLE_FIT_MIN.
      for (let guard = 0; guard < 25 && fontSize > ZOOM_TITLE_FIT_MIN && widestWord(ctx, raw) > txtN; guard++) {
        fontSize -= 1
        lineHeight = Math.max(8, lineHeight - 1)
        setTitleFont(fontSize)
        lines = wrapText(ctx, raw, txtN)
      }
      // Шапка не должна съесть всю карточку: если есть описание — отдаём под неё не больше
      // половины высоты, а слишком длинное имя режем многоточием (иначе описание вылезало).
      const titleMax = descText ? Math.max(lineHeight, Math.floor((availH - top) * 0.5)) : availH - top - 1
      if (lines.length * lineHeight > titleMax) {
        const keep = Math.max(1, Math.floor(titleMax / lineHeight))
        const rest = lines.slice(keep - 1).join(' ')
        lines = lines.slice(0, keep - 1)
        lines.push(fitText(ctx, rest, txtN))
        setTitleFont(fontSize)
      }
      // Страховка: строка шире полосы — обрезаем многоточием, за края не вылезаем.
      lines = lines.map(line => (ctx.measureText(line).width > txtN ? fitText(ctx, line, txtN) : line))
      let y = top + lineHeight / 2
      for (const line of lines) {
        ctx.fillText(line, titleCx, y)
        y += lineHeight
      }
      contentBottom = y - lineHeight / 2   // низ шапки — от него считаем положение надписей

      // Описание целиком: уменьшаем кегль от тематического, пока все строки не влезут.
      // Раскладка КЭШируется на карточке (05.10.26): при перетаскивании холста кадр берёт готовые
      // строки, а не раскладывает описание заново. На 5 000 знаков это было ~8 300 замеров текста
      // на каждый кадр — на телефоне при приближении карточки кадры проваливались.
      if (descText) {
        const descAvail = Math.max(0, availH - top - lines.length * lineHeight - 1)
        const layKey = [descText.length, descText.slice(0, 24), descText.slice(-24),
                        Math.round(w), Math.round(descAvail), t.descFamily, t.descSize].join('\u0001')
        let lay = this._descLayout
        if (!lay || lay.key !== layKey) {
          let size = t.descSize, dl = [], lh = 0
          for (; size >= MIN_DESC_SIZE; size = Math.round((size - 0.4) * 10) / 10) {
            ctx.font = `${size}px ${t.descFamily}`
            lh = Math.max(3, size * 1.16)
            const fits = Math.max(1, Math.floor(descAvail / lh))
            dl = wrapTextLimited(ctx, descText, w - 12, fits + 1)   // лишние строки не считаем
            if (dl.length <= fits) break
          }
          if (dl.length * lh > descAvail) {   // не влезло даже минимальным кеглем — обрезаем «…»
            const keep = Math.max(1, Math.floor(descAvail / lh))
            const ell = '…'
            ctx.font = `${size}px ${t.descFamily}`
            const tail = dl.slice(keep - 1).join(' ')
            dl = dl.slice(0, keep - 1)
            const fitted = fitText(ctx, tail, w - 12 - ctx.measureText(ell).width)
            dl.push(fitted.endsWith(ell) ? fitted : fitted + ell)   // «…» — признак обрезки
          }
          lay = { key: layKey, lines: dl, size, lh }
          this._descLayout = lay
        }
        const dl = lay.lines, size = lay.size, lh = lay.lh
        if (descAvail >= lh) {   // если места под описание не осталось — просто не рисуем
          ctx.font = `${size}px ${t.descFamily}`
          ctx.fillStyle = t.descColor
          // Описание — с левым выравниванием (просьба Ярослава 05.10.26: «обычное равнение
          // налево, а не по центру»). Отступ совпадает с боковым полем переноса (w - 12).
          ctx.textAlign = 'left'
          const descPadL = 6
          let dy = top + lines.length * lineHeight + lh / 2
          for (const line of dl) {
            ctx.fillText(line, descPadL, dy)
            dy += lh
          }
          contentBottom = dy - lh / 2   // низ описания — надписи идут следом за ним
        }
      }
    }

    // Кнопка-лупа «открыть описание целиком» (просьба Ярослава 05.10.26) — в ближнем плане,
    // когда описание уже показано. Левый верхний угол карточки.
    // 1.10 (Ярослав 06.11.26): кнопка нужна и на компьютере — вблизи описание влезает не всегда,
    // а в читалке оно полным текстом и со ссылками, по которым можно кликнуть. Значок Ярослав
    // выбрал тот же, что на телефоне (лупа с плюсом, №1 из предложенных) — код не меняем.
    // 06.11.26: Ярослав просил прижать ещё левее. Порты тут ни при чём — вход и выход стоят
    // ПОСЕРЕДИНЕ сторон (PORT.r = 4.2), в углу свободно. Левее всех — полоса статуса, она
    // широкая максимум на 3 единицы (themes.js: w: 2..3), поэтому значок начинается с 4-й:
    // между полосой и текстом шапки (шапка отступает от края на 12) зазора больше нет.
    if (viewScale >= zoomDetail() && !isRem && descText) {
      const bs = 11                       // размер значка в единицах карточки (телефон ×3, ПК ×4)
      const bx = 4, by = 1.5              // впритык к полосе статуса, в полосе шапки
      drawZoomBtn(ctx, bx + bs / 2, by + bs / 2, bs, t.titleColor)
      const pad = 3                       // запас под палец (мишень мелкая)
      this._zoomBtn = { x: bx - pad, y: by - pad, w: bs + pad * 2, h: bs + pad * 2 }
    }

    if (hasFooter) {
      // Надписи посчитаны выше и прижаты к нижней грани (footerBaseline) — здесь только рисуем:
      // кегль не пересчитывается дважды и положение не «прыгает» между кадрами.
      ctx.textBaseline = 'alphabetic'
      if (statusShown) {
        ctx.font = `${t.statusWeight} ${t.statusSize}px ${t.statusFamily}`
        ctx.fillStyle = statusColorOf(isRem ? '' : (this.status || 'none'))
        ctx.textAlign = 'left'
        ctx.fillText(statusShown, footerPad, footerBaseline)
      }
      if (isRem) {
        // Плашка-значок повтора — В ЛЕВОМ ВЕРХНЕМ УГЛУ карточки (Ярослав 12.10.26 вечером:
        // «перенеси значок снизу-слева наверх, а вся нижняя панель будет за датой»).
        // Вырезки — тем же градиентом, что тело карточки (onDrawBackground), поэтому
        // прорезь не «пятно», а реальное окно в фон. Чернила плашки — t.titleColor:
        // в светлых темах он тёмный, в тёмных светлый (требование Ярослава; единый вид
        // «как в Неоне» для всех тем 12.10.26 отменён — была ошибка, откатили).
        const accR = accentOf(this.color)
        let gR
        // Тема «Своя» наследует палитру БАЗОВОЙ темы (id у неё 'my') — смотрим на базовую,
        // иначе в своей теме на базе Стекля/Сияния/… вырезка осталась бы бледной.
        if (REP_CUT_SOLID.has(theme().base || theme().id)) {
          // Ярослав 12.10.26: в полупрозрачных темах вырезка градиентом тела бледнеет на
          // светлой плашке («1» еле видна). Берём ТОТ ЖЕ оттенок карточки, но плотный —
          // чистый акцент темы без прозрачности.
          gR = accR
        } else {
          gR = ctx.createLinearGradient(0, 0, 0, h)
          gR.addColorStop(0, t.fillTop(accR))
          gR.addColorStop(1, t.fillBot(accR))
        }
        drawRepeatIcon(ctx, REPEAT_ICON_MODES.includes(this.repeatMode) ? this.repeatMode : 'once',
                       footerPad + repIcon / 2, 3 + repIcon / 2, repIcon, t.titleColor, gR)
      }
      if (dueShown) {
        ctx.font = `${t.statusSize}px ${t.statusFamily}`
        ctx.fillStyle = t.dueColor
        if (isRem) {
          // Ярослав 12.10.26: нижняя строка напоминания целиком за датой — выравниваем её
          // ПО ЦЕНТРУ строки (плашка повтора ушла в левый верхний угол, край слева свободен).
          ctx.textAlign = 'center'
          ctx.fillText(dueShown, w / 2, footerBaseline)
        } else {
          ctx.textAlign = 'right'
          ctx.fillText(dueShown, w - footerPad, footerBaseline)
        }
      }
      // Значок вложения — МЕЖДУ статусом и датой: ставим его в центр свободного промежутка
      // между ними, поэтому он никогда не наезжает на подписи. Не влез — не рисуем совсем
      // (место важнее значка), но тогда и клика по нему нет.
      if (badges.length) {
        // Размеры (badgeS/badgeW) посчитаны выше — вместе с полосой, которую мы уже отняли
        // у подписей. Здесь выбираем место: ряд значков по центру свободного коридора.
        ctx.font = `${t.statusWeight} ${t.statusSize}px ${t.statusFamily}`
        // Плашка повтора в ЛЕВОМ ВЕРХНЕМ УГЛУ — слева нижней строки ничего нет (у напоминаний
        // вложений и так не бывает: ссылка на файл в напоминание запрещена).
        const stW = statusShown ? ctx.measureText(statusShown).width : 0
        ctx.font = `${t.statusSize}px ${t.statusFamily}`
        const duW = dueShown ? ctx.measureText(dueShown).width : 0
        const gapL = footerPad + stW + (stW ? 4 : 0)
        const gapR = w - footerPad - duW - (duW ? 4 : 0)
        const rowW = badges.length * badgeW + (badges.length - 1) * badgeGap
        // Не влез в коридор (статус и дата широкие) — центруем по карточке: подписи обрежутся
        // многоточием (fitText), а значки важнее и рисуются поверх всей нижней строки.
        let bx0 = (gapR - gapL >= rowW) ? (gapL + gapR) / 2 - rowW / 2 : w / 2 - rowW / 2
        bx0 = Math.max(2, Math.min(bx0, w - rowW - 2))
        // Опорная линия — по чернилам нижней строки, но с зажимом, иначе значки нижним краем
        // вылезали за грань карточки (замер 03.10.26: низ 57.3 при высоте 56).
        const cyb = Math.min(footerBaseline - (footerAsc - footerDesc) / 2, h - badgeS / 2 - 3)
        this._badges = []
        badges.forEach((p, i) => {
          const cx = bx0 + i * (badgeW + badgeGap) + badgeW / 2
      const kind = fileKind(p)
          drawFileBadge(ctx, kind, cx, cyb, badgeS, badgeTint(t, kind))
          // Область попадания: по 2px запаса (мишень мелкая), но СТРОГО внутри карточки.
          const rx = Math.max(0, cx - badgeW / 2 - 2), ry = Math.max(0, cyb - badgeS / 2 - 2)
          this._badges.push({ x: rx, y: ry, path: p,
                              w: Math.min(w, cx + badgeW / 2 + 2) - rx,
                              h: Math.min(h, cyb + badgeS / 2 + 2) - ry })
        })
      } else {
        this._badges = []
      }
    }

    // Значок напоминания: будильник СВЕРХУ ПО ЦЕНТРУ карточки (Ярослав 01.10.26).
    // Рисуем последним по тексту, но до портов: ширина глифа ⏰ ~16.5 px в 12px.
    // Вечер 12.10.26: будильник опущен — его НИЖНЯЯ грань на одном уровне с нижней гранью
    // плашки повтора в левом верхнем углу (обе = 3 + repIcon; глиф ⏰ ≈12 px высотой).
    // В монохромных темах (Чёрно-Белая, Мрамор) — наоборот ПОДНЯТ: верх будильника на одном
    // уровне с верхом плашки (оба от верха карточки на 3, просьба Ярослава 12.10.26).
    if (this.kind === 'notify') {
      const bellTop = theme().mono ? 3 : 3 + repIcon - 12
      ctx.save()
      if (theme().mono) {
        // В монохромной теме эмодзи ⏰ остаётся цветным при любом шрифте — рисуем будильник линиями.
        drawBellMono(ctx, w / 2, bellTop, 12, t.titleColor)
      } else {
        ctx.font = '12px "Segoe UI Emoji", "Noto Color Emoji", sans-serif'
        ctx.textAlign = 'center'
        ctx.textBaseline = 'top'
        ctx.fillText('⏰', w / 2, bellTop)
      }
      ctx.restore()
    }

    // Полоса перемотки видео в ближнем плане (Ярослав 08.11.26): появляется на том же
    // приближении, где видно описание (viewScale ≥ zoomDetail()) — издалека карточка-видео
    // выглядит чистым кадром. Значка ▶ на карточке НЕТ вовсе (Ярослав 08.11.26 вечером:
    // «значок плей вообще удали» — клик по карточке и так играет/ставит паузу).
    // Единственный орган управления — полоса (клик/драг перематывает, см. videoSeekStart).
    if (!isRem && (this.kind || 'task') === 'task' && videoPathOf(this) &&
        viewScale >= zoomDetail()) {
      const vel = this._videoEl
      const zoneH = 12                                 // высота зоны перемотки (единицы карточки)
      const zoneBottom = h - (dueShown ? footerH : 0) - 2
      const zoneTop = Math.max(2, zoneBottom - zoneH)
      // Дорожка + заполненная часть + ползунок. Цвета — белое на тёмной подложке:
      // читается и на светлом, и на тёмном кадре видео.
      const trH = 4.5
      const trX0 = 6, trX1 = w - 6
      const trY = zoneTop + (zoneH - trH) / 2
      // Пока тянут ползунок — позиция от мыши (_seekDrag), иначе следим за текущим временем.
      if (!this._seekDrag && vel && isFinite(vel.duration) && vel.duration > 0)
        this._seekRatio = vel.currentTime / vel.duration
      const ratio = Math.max(0, Math.min(1, this._seekRatio || 0))
      ctx.save()
      ctx.fillStyle = 'rgba(8, 12, 18, 0.5)'
      roundRect(ctx, trX0 - 1.5, trY - 1.5, (trX1 - trX0) + 3, trH + 3, (trH + 3) / 2)
      ctx.fill()
      ctx.strokeStyle = 'rgba(255, 255, 255, 0.45)'
      ctx.lineWidth = 1
      ctx.stroke()
      const fillW = (trX1 - trX0) * ratio
      if (fillW > 0.5) {
        ctx.fillStyle = 'rgba(255, 255, 255, 0.92)'
        roundRect(ctx, trX0, trY, Math.max(fillW, trH * 0.4), trH, trH / 2)
        ctx.fill()
      }
      ctx.beginPath()
      ctx.arc(trX0 + fillW, trY + trH / 2, trH * 0.95, 0, Math.PI * 2)
      ctx.fillStyle = 'rgba(255, 255, 255, 0.95)'
      ctx.fill()
      ctx.restore()
      this._seekBar = { x: trX0 - 2.5, y: zoneTop, w: (trX1 - trX0) + 5, h: zoneH }
    }

    // Порты (06.10.26): вход — кольцо, выход — точка, оба НА СЕРЕДИНЕ СТОРОН и всегда на
    // ПРОТИВОПОЛОЖНЫХ сторонах: при перетаскивании вход и выход «флипаются» — меняются местами
    // (см. portSides/getConnectionPos; у плиток свои базовые стороны). Рисуем последними, чтобы
    // были поверх текста и по ним удобно было тянуть связь.
    const drawPortAt = (isInput, pt) => {
      const color = portColor(this, isInput, pt.slot) || t.portIdle
      ctx.save()
      // Тени/свечения у портов нет (portGlow = 0 в темах, просьба Ярослава): гасим явно,
      // чтобы порт не подхватил тень от карточки, нарисованной до него.
      ctx.shadowBlur = 0
      ctx.shadowColor = 'transparent'
      if (t.portGlow) { ctx.shadowColor = color; ctx.shadowBlur = t.portGlow }
      ctx.beginPath()
      if (isInput) {
        // Кольцо вписываем так, чтобы его ВНЕШНИЙ край совпал с внешним краем точки на выходе
        // (у точки в темах A/B есть ещё тонкий контур 1px, поэтому внешний радиус = r + 0.5).
        // Раньше обводка шла по радиусу r и кольцо выглядело крупнее точки.
        const dotOuter = PORT.r + (t.portOutline ? 0.5 : 0)
        ctx.arc(pt.lx, pt.ly, dotOuter - PORT.ring / 2, 0, Math.PI * 2)
        ctx.lineWidth = PORT.ring
        ctx.strokeStyle = color
        ctx.stroke()
      } else {
        ctx.arc(pt.lx, pt.ly, PORT.r, 0, Math.PI * 2)
        ctx.fillStyle = color
        ctx.fill()
        if (t.portOutline) {   // тонкий контур, чтобы точка читалась на светлой карточке
          ctx.shadowBlur = 0
          ctx.lineWidth = 1
          ctx.strokeStyle = t.portOutline
          ctx.stroke()
        }
      }
      ctx.restore()
    }
    for (const pt of this.portPoints(true)) drawPortAt(true, pt)
    for (const pt of this.portPoints(false)) drawPortAt(false, pt)

    ctx.textAlign = 'left'
    ctx.textBaseline = 'alphabetic'
  }
}
// Минимальный размер карточки = размер при создании.
// LiteGraph при перетаскивании уголка обрезает размер по computeSize():
//   desired_size[0] = Math.max(min_size[0], desired_size[0])
// а computeSize() без статического `size` считает минимум сам:
//   size[0] = max(вход+выход+10, ширина названия, LiteGraph.NODE_WIDTH = 140)
//   size[1] = кол-во слотов * NODE_SLOT_HEIGHT   (4 входа → 80)
// Отсюда симптом «растянул карточку — обратно к 100 она уже не возвращается».
// Со статическим `size` computeSize() сразу возвращает его (LiteGraph, строка 3677),
// поэтому минимум ресайза задаётся этой парой, а увеличивать по-прежнему можно сколько угодно.
// 01.10.26 (просьба Ярослава): минимальная ВЫСОТА уменьшена вдвое — 56 -> 28. Минимальная
// ширина осталась 100. Размер СОЗДАНИЯ новой карточки не меняется (см. this.size в конструкторе).
// 10.10.26 (просьба Ярослава): у карточки-напоминания минимум по ШИРИНЕ — 56 (см. computeSize()
// у RectNode); у задач минимум прежний. Минимальная высота — как и была, 28.
RectNode.size = [100, 28]
// Цвет карточки-напоминания по умолчанию (у задачи — '#5b8fd9').
const NOTIFY_COLOR = '#9b7bd9'
// В монохромной теме новая карточка-напоминания тоже серая (иначе в «Чёрно-Белой» фиолетовое пятно).
function notifyColor() { return theme().mono ? '#8e949c' : NOTIFY_COLOR }
LiteGraph.registerNodeType('rectnode', RectNode)

// --- Ресайз карточки за ЛЮБОЙ из четырёх углов (просьба Ярослава 15.10.26) ----------------
// LiteGraph натаскивает только нижний правый угол: processMouseDown берёт зону 10×10 у него,
// processMouseMove считает размер как «мышь − pos». Мы добавляем три остальных угла:
// нажатие запоминает угол и НЕПОДВИЖНЫЙ противоположный угол прямоугольника, драг пересчитывает
// pos и size от неподвижного угла, клампя по computeSize() — тот же пол, что у нативного ресайза.
// node_modules не правим: точечная обёртка трёх методов LGraphCanvas.prototype.
const RESIZE_CORNER = 5   // половина зоны 10×10 — как у нативного угла LiteGraph
function cornerOfNode(node, x, y) {
  // [dx, dy]: 0 — двигается левый/верхний край, 1 — правый/нижний; null — не у угла
  const L = node.pos[0], T = node.pos[1], R = L + node.size[0], B = T + node.size[1]
  const inL = Math.abs(x - L) <= RESIZE_CORNER, inR = Math.abs(x - R) <= RESIZE_CORNER
  const inT = Math.abs(y - T) <= RESIZE_CORNER, inB = Math.abs(y - B) <= RESIZE_CORNER
  if (inL && inT) return [0, 0]
  if (inR && inT) return [1, 0]
  if (inL && inB) return [0, 1]
  if (inR && inB) return [1, 1]
  return null
}
const _origPMD = LGraphCanvas.prototype.processMouseDown
LGraphCanvas.prototype.processMouseDown = function (e) {
  this._ptCorner = null
  // e.canvasX/canvasY считает ТОЛЬКО adjustMouseEvent (её зовёт оригинал ниже) — до вызова
  // они undefined, угол бы не распознался никогда.
  if (this.graph && this.adjustMouseEvent) this.adjustMouseEvent(e)
  if (!this.read_only && !this.live_mode && e.which === 1 && !this.pointer_is_double &&
      !e.ctrlKey && !e.altKey && !this.connecting_node && this.graph) {
    const node = this.graph.getNodeOnPos(e.canvasX, e.canvasY, this.visible_nodes, 5)
    if (node && node.resizable !== false && !node.flags.collapsed) {
      const c = cornerOfNode(node, e.canvasX, e.canvasY)
      // Нижний правый угол ведёт нативный LiteGraph — берём только три остальных.
      if (c && !(c[0] && c[1])) {
        this._ptCorner = c
        // Неподвижный угол — противоположный тому, за который тянем.
        this._ptFixed = [c[0] ? node.pos[0] : node.pos[0] + node.size[0],
                         c[1] ? node.pos[1] : node.pos[1] + node.size[1]]
        this.graph.beforeChange()
        this.resizing_node = node
        this.canvas.style.cursor = (c[0] === c[1]) ? 'nwse-resize' : 'nesw-resize'
      }
    }
  }
  // Ярослав 22.10.26: запоминаем нажатие правой кнопки: протяжка = рамка выделения,
  // клик без движения = открыть панель (разбираем в processMouseUp).
  this._ptRmb = (e.which === 3 && this.graph && !this.live_mode)
    ? { x: e.canvasX, y: e.canvasY, moved: false }
    : null
  // 06.11.26: запоминаем начало ЛКМ-клика — «клик без движения по карточке с видео» станет
  // play/pause (разбор в processMouseUp).
  this._ptClick = (e.which === 1 && this.graph && !this.live_mode && !this.connecting_node)
    ? { x: e.canvasX, y: e.canvasY, moved: false }
    : null
  return _origPMD.call(this, e)
}
const _origPMM = LGraphCanvas.prototype.processMouseMove
LGraphCanvas.prototype.processMouseMove = function (e) {
  if (this.graph && this.adjustMouseEvent) this.adjustMouseEvent(e)   // canvasX/Y, см. выше
  // Клик превратился в драг (сдвиг > 4) — play/pause на отпускании уже не сработает.
  if (this._ptClick && !this._ptClick.moved &&
      Math.abs(e.canvasX - this._ptClick.x) + Math.abs(e.canvasY - this._ptClick.y) > 4)
    this._ptClick.moved = true
  // Ярослав 22.10.26: рамка выделения правой кнопкой. Отвели больше ~6px от точки нажатия —
  // начинаем штатную рамку LiteGraph (dragging_rectangle): библиотека сама её рисует и
  // растягивает. Пока не отвели — это ещё «правый клик», и холст скроллится как обычно
  // (начатый прокруткой drag гасим, иначе холст уедет вместе с рамкой).
  const rmb = this._ptRmb
  if (rmb && !rmb.moved && this.graph && !this.live_mode &&
      (e.buttons === undefined || (e.buttons & 2)) &&   // правая кнопка всё ещё держится
      Math.abs(e.canvasX - rmb.x) + Math.abs(e.canvasY - rmb.y) > 6) {
    rmb.moved = true
    this.dragging_rectangle = new Float32Array([rmb.x, rmb.y, 1, 1])
    this.dragging_canvas = false
    this.dirty_canvas = this.dirty_bgcanvas = true
  }
  const rn = this.resizing_node, c = this._ptCorner
  if (rn && c && !(c[0] && c[1])) {
    this.resizing_node = null            // прячем наш угол от нативной ветки ресайза
    const r = _origPMM.call(this, e)
    this.resizing_node = rn
    const min = rn.computeSize()
    const fx = this._ptFixed[0], fy = this._ptFixed[1]
    let x = rn.pos[0], y = rn.pos[1], w = rn.size[0], h = rn.size[1]
    if (c[0] === 0) { x = Math.min(e.canvasX, fx - min[0]); w = fx - x }
    else { w = Math.max(min[0], e.canvasX - rn.pos[0]) }
    if (c[1] === 0) { y = Math.min(e.canvasY, fy - min[1]); h = fy - y }
    else { h = Math.max(min[1], e.canvasY - rn.pos[1]) }
    rn.pos[0] = x; rn.pos[1] = y
    rn.setSize([w, h])
    this.canvas.style.cursor = (c[0] === c[1]) ? 'nwse-resize' : 'nesw-resize'
    this.dirty_canvas = true; this.dirty_bgcanvas = true
    return r
  }
  const r2 = _origPMM.call(this, e)
  // Курсор наведения: LiteGraph знает только «se-resize» у нижнего правого угла — добавляем остальные.
  if (this.canvas && this.canvas.style.cursor === 'crosshair' && this.graph &&
      !this.read_only && !this.live_mode) {
    const node = this.graph.getNodeOnPos(e.canvasX, e.canvasY, this.visible_nodes, 5)
    // Значок обновления в центре «Дома»: курсор-рука (зона активна и под фоновой картинкой).
    if (node && node.device === 'home') {
      const dx = e.canvasX - (node.pos[0] + node.size[0] / 2), dy = e.canvasY - (node.pos[1] + node.size[1] / 2 - HOME_REFRESH_DY)
      if (dx * dx + dy * dy <= HOME_REFRESH_R * HOME_REFRESH_R) this.canvas.style.cursor = 'pointer'
    }
    // Кнопка-лупа «открыть описание» (1.10): рука именно на значке, а не на всей карточке,
    // иначе она спорет перетаскивание карточки. Зона та же, что записала отрисовка.
    const zb = node && node._zoomBtn
    if (zb) {
      const lx = e.canvasX - node.pos[0], ly = e.canvasY - node.pos[1]
      if (lx >= zb.x && lx <= zb.x + zb.w && ly >= zb.y && ly <= zb.y + zb.h) this.canvas.style.cursor = 'pointer'
    }
    // Полоса перемотки видео (08.11.26): курсор-рука и над ней.
    const sb2 = node && node._seekBar
    if (sb2) {
      const lx = e.canvasX - node.pos[0], ly = e.canvasY - node.pos[1]
      if (lx >= sb2.x && lx <= sb2.x + sb2.w && ly >= sb2.y && ly <= sb2.y + sb2.h) this.canvas.style.cursor = 'pointer'
    }
    if (node && node.resizable !== false && !node.flags.collapsed) {
      const c2 = cornerOfNode(node, e.canvasX, e.canvasY)
      if (c2) this.canvas.style.cursor = (c2[0] === c2[1]) ? 'nwse-resize' : 'nesw-resize'
    }
  }
  return r2
}
const _origPMU = LGraphCanvas.prototype.processMouseUp
LGraphCanvas.prototype.processMouseUp = function (e) {
  const rmb = this._ptRmb
  this._ptRmb = null
  const r = _origPMU.call(this, e)
  this._ptCorner = null; this._ptFixed = null
  // Ярослав 22.10.26: отпустили правую кнопку. Если была протяжка — дорисована рамка:
  // выделяем карточки внутри неё (а рамка на пустом месте — предложить создать область).
  // Если не двигались — обычный правый клик: открыть панель под курсором (сам event
  // contextmenu панель больше не открывает, чтобы не выпрыгивал из-под рамки).
  if (rmb && e.which === 3) {
    const rect = this.dragging_rectangle
    this.dragging_rectangle = null
    ptRmbUp = true                          // event contextmenu не должен дублировать
    ptLastUp = { x: e.clientX, y: e.clientY }   // где именно отпустили — туда и панель
    if (rmb.moved && rect && rect.length === 4 && Math.abs(rect[2]) + Math.abs(rect[3]) > 8)
      ptMarqueeSelect(this, rect[0], rect[1], rect[0] + rect[2], rect[1] + rect[3])
    else if (!rmb.moved)
      openCanvasMenu(e)
    this.setDirty(true, true)
  }
  // 06.11.26: клик ЛКМ БЕЗ перетаскивания по карточке с видео-ссылкой — включить/пауза прямо
  // на холсте. Клики по значкам файлов и лупе не трогаем (там свои действия), модификаторы
  // (Ctrl-копирование и т.п.) — тоже мимо.
  const clk = this._ptClick
  this._ptClick = null
  if (clk && e.which === 1 && !clk.moved && this.graph && !this.live_mode &&
      !e.ctrlKey && !e.metaKey && !e.shiftKey && !e.altKey) {
    const node = this.graph.getNodeOnPos(clk.x, clk.y, this.visible_nodes, 5)
    if (node && !fileBadgeAt(clk.x, clk.y) && !zoomBtnNodeAt(clk.x, clk.y)) toggleVideoOn(node)
  }
  return r
}

// Ярослав 22.10.26: перемещение ВСЕГО выделения. Обвели рамкой правой кнопки несколько
// карточек — теперь берём любую из них и едет вся группа: LiteGraph в processMouseMove
// сдвигает все selected_nodes разом, но processNodeSelected по дороге сваливает выделение
// в одну схваченную карточку. Если карточка уже в выделении — выделение не пересобираем
// (выделение НЕвыделенной карточки и Ctrl+клик-переключение работают как раньше).
;(() => {
  const _origPNS = LGraphCanvas.prototype.processNodeSelected
  LGraphCanvas.prototype.processNodeSelected = function (node, e) {
    if (node && node.is_selected && this.selected_nodes && this.selected_nodes[node.id] &&
        Object.keys(this.selected_nodes).length > 1 &&
        e && !(e.shiftKey || e.ctrlKey || e.metaKey)) return
    return _origPNS.call(this, node, e)
  }
})()
// ПУСТОЙ заголовок карточки должен честно оставаться пустым и после перезагрузки. Библиотека
// при загрузке графа подставляет в пустое поле имя класса: `configure` → `this.title =
// this.constructor.title`, а registerNodeType выше записывает сюда `base_class.name`
// (у минифицированной сборки это одна буква, например «q» — так пустая карточка-рисунок,
// брошенная на холст 07.10.26, превращалась в карточку с заголовком «q»). Пустая строка
// задаётся ПОСЛЕ регистрации: registerNodeType перезаписывает title только если оно пустое.
RectNode.title = ''

// --- State ---
// Язык интерфейса помним между запусками, как тему и сайдбар (localStorage['plannertate_lang']).
// Раньше он сбрасывался на русский при каждой перезагрузке — из-за этого, например, календарь
// после обновления страницы снова становился русским (замечание Ярослава 01.10.26).
// Язык: сохранённый выбор помним; если выбора ещё НЕ было (первый запуск/чистый профиль) —
// берём язык системы, чтобы на английской Windows приложение само открывалось английским
// (просьба Ярослава 04.10.26). Раньше всегда стартовал русский.
const savedLang = localStorage.getItem('plannertate_lang')
const lang = ref(
  (savedLang === 'en' || savedLang === 'ru') ? savedLang
    : (String(navigator.language || navigator.userLanguage || '').toLowerCase().indexOf('en') === 0 ? 'en' : 'ru')
)
watch(lang, (v) => {
  const code = v === 'en' ? 'en' : 'ru'
  try { localStorage.setItem('plannertate_lang', code) } catch (e) {}
  document.documentElement.lang = code        // и сама страница объявляет свой язык
}, { immediate: true })
// Язык уезжает серверу (30.10.26, просьба Ярослава): страница установки по QR и сообщение
// «Установить MCP на Hermes» печатаются на языке компьютера. Тот же POST, что и у темы
// (на телефоне pushThemeToServer молчит — язык компьютера с телефона не меняется).
watch(lang, () => pushThemeToServer(themeName.value))
// Только просмотр (04.10.26, просьба Ярослава): на телефоне/планшете открывается СОХРАНЁННАЯ копия
// страницы (origin appassets.androidplatform.net) — сохранить правки она всё равно не может, поэтому
// поля карточки и кнопки «Сохранить/Удалить» там неактивны. На компьютере всё как было.
const readOnly = ref(
  location.origin.indexOf('appassets.androidplatform.net') >= 0 ||
  localStorage.getItem('plannertate_readonly') === '1'
)

// ── Одно окно (14.11.26, просьба Ярослава) ──────────────────────────────────────────────────
// Каждая вкладка держит граф в памяти и сохраняет его целиком: два окна = две «правды»,
// из-за чего связи и карточки переезжали друг на друга. Сервер выдаёт «аренду» первой
// вкладке; вторая открывается только для просмотра и показывает плашку с кнопкой
// «Работать здесь» (тогда главной становится она, а прежнее окно — только просмотр).
const isPhoneView = location.origin.indexOf('appassets.androidplatform.net') >= 0
const tabId = (() => {
  try {
    const k = 'plannertate_tab_id'
    let v = sessionStorage.getItem(k)
    if (!v) {
      v = Math.random().toString(36).slice(2) + Date.now().toString(36)
      sessionStorage.setItem(k, v)
    }
    return v
  } catch (e) { return 'tab-' + Math.random().toString(36).slice(2) }
})()
const tabNotice = ref(false)
const tabBusy = ref(false)

async function claimTab() {
  if (isPhoneView) return
  try {
    const r = await fetch('/api/tab/claim', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ tab: tabId })
    })
    const j = await r.json().catch(() => ({}))
    if (j && j.ok === false) {
      readOnly.value = true
      tabNotice.value = true
    }
  } catch (e) { /* сервер недоступен — не блокируем работу */ }
}

async function takeTab() {
  tabBusy.value = true
  try {
    const r = await fetch('/api/tab/take', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ tab: tabId })
    })
    const j = await r.json().catch(() => ({}))
    if (j && j.ok) {
      readOnly.value = false
      tabNotice.value = false
      lastRev = null            // граф перечитаем заново — как после F5
      if (graph && autoSaveArmed) armAutoSave()
    }
  } catch (e) { flash(t('saveFailed')) } finally { tabBusy.value = false }
}

// «Закрыть» в плашке: браузер закрывает вкладку, только если её открыли скриптом;
// не вышло — просто убираем плашку, окно остаётся просмотром.
function closeTabWindow() {
  tabNotice.value = false
  try { window.close() } catch (e) {}
}

// Это окно перестало быть главным (аренду забрало другое) — только просмотр.
function tabLost() {
  if (isPhoneView) return
  readOnly.value = true
  tabNotice.value = true
}

function releaseTab() {
  if (isPhoneView) return
  try {
    navigator.sendBeacon('/api/tab/release',
      new Blob([JSON.stringify({ tab: tabId })], { type: 'application/json' }))
  } catch (e) {}
}
window.addEventListener('pagehide', releaseTab)
// Только просмотр (сохранённая копия на телефоне/планшете): правка всё равно не сохраняется.
// Ярослав 04.10.26: по «Сохранить/Удалить» (и остальным действиям) карточка просто ЗАКРЫВАЕТСЯ,
// без уведомлений — и так видно, что менять нельзя, раз все поля неактивны.
function roBlocked() {
  selectedNode.value = null
  if (liteCanvas && liteCanvas.selectNode) liteCanvas.selectNode(null, false)
}
const selectedNode = ref(null)
const inspectorPos = ref({ x: 12, y: 12 })
const showNotify = ref(false)
// Левый сайдбар сворачивается кнопкой «Свернуть» (просьба Ярослава 01.10.26).
// Состояние помним между запусками, как тему: localStorage['plannertate_side'] = '1' | '0'.
const sideOpen = ref(localStorage.getItem('plannertate_side') !== '0')
function setSideOpen(v) {
  sideOpen.value = !!v
  localStorage.setItem('plannertate_side', sideOpen.value ? '1' : '0')
  // Место освободившегося холста подхватит ResizeObserver на #canvasWrap (см. initCanvas).
}
const viewImage = ref('')   // data-URL рисунка, открытого на весь экран
// Узел, чьё описание открыто в полноэкранной читалке (кнопка-лупа на карточке, телефон).
const descReaderNode = ref(null)
const canvasEl = ref(null)
// Подсказка у значка ссылки: { x, y, name, path } или null (Ярослав 03.10.26).
const fileTip = ref(null)
// Тема: 'a' — стекло, 'b' — неон, 'c' — светлая. Выбор запоминается в localStorage.
// Тема по умолчанию — «Неон» (b; просьба Ярослава 06.10.26). Если сохранена тема, которой
// больше нет в списке выбора (спрятана) — стартуем с темы по умолчанию.
const savedTheme = localStorage.getItem('plannertate_theme')
// Был ли у ЭТОГО браузера свой выбор темы. Нужно, чтобы сообщать телефону тему только со своего
// компьютера и только когда выбор действительно сделан: иначе чужой браузер в сети (или свежий
// профиль) при открытии страницы затёр бы тему хозяина своей, по умолчанию (03.10.26).
const hadSavedTheme = THEME_IDS.includes(savedTheme)
const themeName = ref(hadSavedTheme ? savedTheme : 'b')
// 30.09.26: тем стало 12, поэтому в сайдбаре видна только активная, а полный список
// (все 12 с мини-превью) открывается по клику. Просьба Ярослава: «сделать так, чтобы
// они все не представлялись, а там можно было выбирать какую тему».
const themeOpen = ref(false)
// Настройки «Своей» темы показываются при её выборе и прячутся кнопкой «Сохранить»
// (Ярослав 03.10.26). Повторный выбор «Своей» в списке — снова раскрывает.
const customOpen = ref(false)
function pickTheme(id) { themeName.value = id; themeOpen.value = false; customOpen.value = id === CUSTOM_ID }

// Открывая список тем, подкручиваем его так, чтобы ВЫБРАННАЯ тема встала первой видимой строкой,
// а темы выше просто ушли за верхний край (просьба Ярослава 03.10.26: «чтобы колесо прокрутки
// было настроено на текущую тему»). Список уже отсортирован по THEME_IDS — порядок не меняем.
const themePopEl = ref(null)
function toggleThemeList() {
  themeOpen.value = !themeOpen.value
  if (!themeOpen.value) return
  // Ждём отрисовки списка (v-if) — до неё элементов ещё нет в DOM.
  nextTick(() => {
    const box = themePopEl.value
    if (!box) return
    const el = box.querySelector('.theme-item.on')
    if (!el) return
    // offsetTop пункта отсчитывается от padding-края .theme-pop (она position:absolute —
    // offsetParent). Вычитаем только внутренний отступ: тогда выбираемая тема встаёт ровно на
    // ту же линию, где стоит первый пункт неоткрытого списка (без сдвига на рамку).
    const pad = parseFloat(getComputedStyle(box).paddingTop) || 0
    box.scrollTop = Math.max(0, el.offsetTop - pad)
  })
}

// --- «Своя» тема (конструктор) ----------------------------------------------
// Ярослав 03.10.26: «последней темой добавь свою — выбираешь интерфейс из существующих тем
// и шрифт любой из системы, размер, жирность и капслок для названий карточек».
// Палитра — у выбранной базовой темы; шрифт/размер/жирность/капс названий — свои.
const custom = ref(customCfg())
const fontBusy = ref(false)
// Базовый набор (Windows). Кнопкой «Загрузить шрифты системы» список пополняется всеми
// установленными шрифтами через Local Font Access API (secure context; localhost подходит,
// браузер спросит разрешение). Если API нет/отказано — остаётся этот набор.
const FONTS_BASE = ['Segoe UI', 'Arial', 'Calibri', 'Cambria', 'Candara', 'Consolas', 'Constantia',
  'Corbel', 'Courier New', 'Franklin Gothic Medium', 'Gabriola', 'Georgia', 'Impact', 'Lucida Console',
  'Lucida Sans Unicode', 'Microsoft Sans Serif', 'Palatino Linotype', 'Segoe Print', 'Segoe Script',
  'Sylfaen', 'Tahoma', 'Times New Roman', 'Trebuchet MS', 'Verdana', 'Bahnschrift', 'Cascadia Code',
  'Cascadia Mono', 'Century Gothic', 'Comic Sans MS', 'Garamond', 'Rockwell', 'Arial Black', 'Arial Narrow']
const fontList = ref(FONTS_BASE.slice())
function customSet(p) {
  custom.value = setCustom(p)
  pushThemeToServer(themeName.value)   // настройки «Своей» темы тоже уезжают телефону
  applyTheme(themeName.value)      // пересобрать холст (data-theme/--ui-font + титулы)
}
async function loadSystemFonts() {
  if (fontBusy.value) return
  fontBusy.value = true
  try {
    if (typeof window.queryLocalFonts !== 'function') throw new Error('no-api')
    const list = await window.queryLocalFonts()
    const fams = [...new Set(list.map(f => f && f.family).filter(Boolean))].sort((a, b) => a.localeCompare(b))
    fontList.value = [...new Set([...fams, ...FONTS_BASE])]
  } catch (e) {
    fontList.value = FONTS_BASE.slice()
  } finally { fontBusy.value = false }
}
// Пикер шрифта — СВОЙ выпадающий список, а не <datalist>: нативный datalist в Chrome после
// выбора значения повторно не раскрывается (баг, замечен Ярославом 03.10.26). Здесь список
// открывается по клику всегда; сверху — поиск, снизу — подтяжка системных шрифтов.
const fontOpen = ref(false)
const fontQuery = ref('')
const fontShown = computed(() => {
  const q = fontQuery.value.trim().toLowerCase()
  const l = q ? fontList.value.filter(f => f.toLowerCase().includes(q)) : fontList.value
  return l.slice(0, 300)
})
function pickFont(f) {
  customSet({ font: String(f || '').trim() })
  fontOpen.value = false
  fontQuery.value = ''
}
let liteCanvas = null, graph = null
let removeTouchSupport = null   // снятие обработчиков касаний (см. src/touch.js)

function t(k) { return L18N[lang.value][k] }

async function initCanvas() {
  if (!canvasEl.value) return
  // Холст ещё не расcтанован (width < 10): ждём layout, а не прерываемся — иначе приложение "мёртво".
  if (canvasEl.value.clientWidth < 10) {
    requestAnimationFrame(() => setTimeout(initCanvas, 30))
    return
  }

  graph = new LGraph()
  // Касания на телефоне: LiteGraph по умолчанию слушает только мышь ("mouse"),
  // а от пальца приходят Pointer Events — переключаемся на них ПЕРЕД созданием
  // холста (имя события берётся в момент подписки). Мышь pointer-события тоже
  // шлёт, поэтому на компьютере поведение прежнее. Щипок двумя пальцами в
  // библиотеке не реализован — его доводит src/touch.js.
  LiteGraph.pointerevents_method = 'pointer'
  liteCanvas = new LGraphCanvas(canvasEl.value, graph)
  // Маячок для автопроверок (Иришка 22.10.26): доступ к графу/холсту из консоли DevTools.
  window.__ptDebug = () => ({ g: graph, c: liteCanvas, ac: areaColor.value, ap: areaPanel.value, th: themeName.value,
                             sq: searchQ.value, sh: searchHits.value.length })
  removeTouchSupport = installTouchSupport(canvasEl.value, liteCanvas)
  // Зум колесом: снимаем мёртвый библиотечный 'mousewheel' (иначе, если браузер пришлёт оба
  // события, холст прыгнет на двойной шаг) и ведём колесо сами по современному 'wheel'.
  // passive: false обязателен — processMouseWheel зовёт preventDefault, чтобы страница не ехала.
  canvasEl.value.removeEventListener('mousewheel', liteCanvas._mousewheel_callback)
  canvasEl.value.removeEventListener('DOMMouseScroll', liteCanvas._mousewheel_callback)
  canvasEl.value.addEventListener('wheel', onCanvasWheel, { passive: false })
  // Подсказка у значков ссылок (Ярослав 03.10.26). Прячем при уходе курсора и нажатии.
  canvasEl.value.addEventListener('mousemove', onCanvasHover)
  canvasEl.value.addEventListener('mouseleave', hideFileTip)
  canvasEl.value.addEventListener('mousedown', hideFileTip)
  liteCanvas.clear()
  resizeCanvas()
  const ro = new ResizeObserver(() => resizeCanvas())
  ro.observe(document.getElementById('canvasWrap'))

  // setTheme — для верификаторов из workspace/ (кликать по выпадающему списку
  // из Playwright неудобно: список нужно сначала раскрыть).
  window.__plannertate = { graph, liteCanvas, field: FIELD, setTheme: (id) => { themeName.value = id },
                           fitCardToTitle: (n) => fitCardToTitle(n) }

  // Применяем тему к холсту (фоновая сетка, стиль связей, радиус скругления).
  applyCanvasTheme(liteCanvas)

  // Сначала пробуем поднять последний сохранённый граф (graph.json через /api/load).
  // Демо-узлы создаём только если сохранения нет — иначе они перекрыли бы данные.
  const loaded = await loadGraph()
  const demoRoot = loaded ? null : createDemoNodes()
  // Графы прошлых версий держали одну ссылку в поле file — переводим её в список files
  // и убираем старое поле, чтобы оно не тянулось дальше.
  for (const n of (graph._nodes || [])) {
    if (!Array.isArray(n.files)) n.files = n.file ? [n.file] : []
    if (n.file) delete n.file
  }

  // Панели устройств («Дом»/«Смартфон»/«Планшет») — системные плитки: создаём при загрузке,
  // если их ещё нет (см. ensureDevicePanels). После — обновляем список устройств для
  // панели напоминания (свои устройства из графа).
  ensureDevicePanels()
  refreshDevices()

  // Первый запуск: стартовые задачи по умолчанию цепляются к плитке «Дом» (просьба Ярослава
  // 09.10.26: «к нему должны привязываться первые задачи, которые у нас по умолчанию возникают
  // при первом запуске»). Выход выбирается ближайший — как у любой привязанной карточки.
  if (demoRoot) {
    const home = (graph._nodes || []).find((n) => (n.kind || 'task') === 'device' && n.device === 'home')
    if (home) setTimeout(() => { try { home.connect(0, demoRoot, 0) } catch (e) {} }, 90)
  }

  // Активное окно в 8 раз больше + содержимое в его середине (см. FIELD_AREA_X).
  applyFieldView()
  armAutoSave()   // с этого момента любое изменение карточек сохраняется автоматически

  // Авторазгрузка окна (1.10): раз в 2,5 с сверяем версию графа на сервере — чтобы карточки,
  // приехавшие с телефона/планшета/Hermes, появлялись здесь сами, без F5.
  setInterval(pollRemoteGraph, REV_POLL_MS)

  // Двойной щелчок по пустому месту — НИЧЕГО не создаётся (по карточке — подзадача, см. onDblClick).
  // Отключаем ВНУТРЕННИЙ обработчик LiteGraph: по умолчанию двойной щелчок по
  // пустому месту вызывает showSearchBox (палитра/окно с типами нодов + нижняя
  // тёмно-синяя панель). onDblClick = () => {} глушит и двойной щелчок по узлу.
  liteCanvas.allow_searchbox = false
  liteCanvas.onDblClick = () => {}

  // Правый клик по карточке обслуживает НАШ inspector, поэтому встроенное меню
  // LiteGraph (Inputs / Properties / Title / Mode / Resize / Collapse / Pin /
  // Colors / Shapes / Remove / Clone) гасим — иначе оно перекрывает панель.
  // Выделение узла при этом остаётся: его делает processMouseDown до этого вызова.
  liteCanvas.processContextMenu = () => {}

  // Панель открывается ТОЛЬКО правым кликом (см. onContextMenu). Левый клик по карточке
  // её не открывает (раньше вылезала на любое выделение); клик по пустому месту — закрывает.
  liteCanvas.onSelectionChange = (sel) => {
    const arr = Object.keys(sel || {})
    if (!arr.length) selectedNode.value = null
  }

  // Двойной клик по карточке создаёт подзадачу со связью (см. onDblClick), по пустому месту —
  // ничего; узел добавляется кнопкой «+ Задача» в сайдбаре.
  canvasEl.value.addEventListener('dblclick', onDblClick)
  // Двойной клик начинается с обычного нажатия: снимаем «верёвочку», чтобы ветка,
  // отпущенная перед упорядочиванием, не доехала обратно к старым позициям (15.10.26).
  document.addEventListener('dblclick', () => { dragFollow = null }, true)
  // правый клик по карточке — открыть редактирование в инспекторе
  document.addEventListener('contextmenu', onContextMenu, true)
  // рисунки: перетаскивание файла прямо на карточку (Ctrl+V обрабатывается на уровне документа)
  canvasEl.value.addEventListener('dragover', onDragOver)
  canvasEl.value.addEventListener('drop', onCanvasDrop)
  // БАГ (нашёл Ярослав 07.10.26): библиотека litegraph сама создаёт ноды из брошенных файлов
  // (.jpg/.jpeg/.png/.gif → «Image», .mp3/.wav/.ogg → «Source») — чужие ноды с чужим видом.
  // Возвращаем true — «бросок обрабатываем сами»: библиотека больше ничего не создаёт; картинку
  // на пустом месте превращает в свою карточку наш onCanvasDrop (createImageCard), остальные
  // файлы, включая музыку, — просто игнорируются.
  liteCanvas.onDropItem = () => true
  // клик по треугольнику на середине связи — удаление связи (+ подсветка при наведении)
  liteCanvas.onMouse = onMouse
  canvasEl.value.addEventListener('pointermove', onCanvasMouseMove)
  canvasEl.value.addEventListener('pointerleave', () => setHoveredLink(null))
  // подзадачи едут за перетаскиваемым родителем (см. onDocMouseMove)
  // capture: наш обработчик обязан отработать ДО обработчиков LiteGraph, иначе точка отсчёта
  // не будет выставлена к моменту, как библиотека начнёт двигать карточку.
  // ВАЖНО (02.10.26): здесь именно pointer-события, а НЕ мышиные. Холст работает на pointer
  // (иначе не работают касания), и LiteGraph гасит pointerdown через preventDefault — после этого
  // браузер не присылает совместимые mousedown/mousemove, и «верёвочка» молча переставала
  // работать на компьютере. Замер: pointerdown 1, mousedown 0, mousemove 0.
  canvasEl.value.addEventListener('pointerdown', onCanvasMouseDown, true)
  document.addEventListener('pointerdown', onDocMouseDownCapture, true)   // Ctrl+клик — копия карточки
  document.addEventListener('pointermove', onDocMouseMove)
  document.addEventListener('pointerup', onDocMouseUp)

  animate()
}

// Демо-граф: показывается только при первом запуске, когда graph.json ещё пуст.
// bgcolor не задаём — заливку карточки рисует активная тема (см. onDrawBackground).
function createDemoNodes() {
  // Названия — на языке интерфейса: на английском приложение показывает Project / Stage 1 / Stage 2
  // (просьба Ярослава 04.10.26). Раньше были жёстко русскими.
  const n1 = graph.add(new RectNode()); n1.pos = [120, 200]; n1.title = t('demoRoot')
  n1.color = '#5b8fd9'; n1.status = 'wip'; n1.due = '2026-10-10'
  const n2 = graph.add(new RectNode()); n2.pos = [460, 130]; n2.title = t('demoStage') + ' 1'
  n2.color = '#7bc67b'; n2.status = 'done'
  const n3 = graph.add(new RectNode()); n3.pos = [460, 320]; n3.title = t('demoStage') + ' 2'
  n3.color = '#e6c34a'; n3.status = 'waiting'; n3.due = '2026-10-25'

  const mkLink = (from, to) => { try { from.connect(0, to, 0) } catch (e) {} }
  setTimeout(() => { mkLink(n1, n2); mkLink(n1, n3) }, 60)
  return n1   // корневая карточка — к ней при первом запуске цепляется плитка «Дом»
}

function resizeCanvas() {
  if (!liteCanvas || !canvasEl.value) return
  const w = canvasEl.value.clientWidth, h = canvasEl.value.clientHeight
  liteCanvas.resize(w, h)
  updateField()   // область меряется от окна: при изменении размера пересчитывается
}

// Ставит вид на середину содержимого графа (масштаб 1 — карточки прежнего размера).
// screenX = (graphX + ds.offset[0]) * ds.scale  =>  offset = размер/(2*scale) - центр содержимого.
function applyFieldView() {
  if (!liteCanvas || !canvasEl.value || !graph) return
  updateField()
  const ds = liteCanvas.ds
  ds.scale = 1
  const w = canvasEl.value.clientWidth, h = canvasEl.value.clientHeight
  const nodes = graph._nodes || []
  let bx = 0, by = 0
  if (nodes.length) {
    let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity
    for (const n of nodes) {
      const [x, y] = n.pos, [nw, nh] = n.size
      x0 = Math.min(x0, x); y0 = Math.min(y0, y)
      x1 = Math.max(x1, x + nw); y1 = Math.max(y1, y + nh)
    }
    bx = (x0 + x1) / 2; by = (y0 + y1) / 2
  }
  ds.offset = [w / (2 * ds.scale) - bx, h / (2 * ds.scale) - by]
}

// Экран -> координаты графа (та же формула, что у LiteGraph.adjustMouseEvent).
// canvasX = (clientX - rect.left) / ds.scale - ds.offset[0]
function screenToGraph(px, py) {
  if (!liteCanvas || !canvasEl.value) return [px, py]
  const ds = liteCanvas.ds
  const rect = canvasEl.value.getBoundingClientRect()
  const x = px - rect.left, y = py - rect.top
  return [x / (ds.scale || 1) - (ds.offset[0] || 0),
          y / (ds.scale || 1) - (ds.offset[1] || 0)]
}

// --- Тема оформления ---------------------------------------------------------
// Интерфейс (сайдбар, панели, кнопки) переключается атрибутом data-theme на <html>:
// значения переменных лежат в styles.css. Canvas (карточки, связи, фоновая сетка)
// читает палитру из themes.js, поэтому тему надо «применить» и к холсту.
const THEME_KEY = 'plannertate_theme'

function applyTheme(id) {
  const t = setActiveTheme(id)
  // У «Своей» темы (CUSTOM_ID) своего CSS-блока нет: палитру берём у БАЗОВОЙ темы (t.base),
  // а шрифт интерфейса подставляем переменной --ui-font. Прочие темы работают как раньше.
  document.documentElement.dataset.theme = t.base || t.id
  applyUiFont(t)
  try { localStorage.setItem(THEME_KEY, t.id) } catch (e) {}
  if (liteCanvas) { applyCanvasTheme(liteCanvas); liteCanvas.setDirty(true, true) }
}

// Тема уезжает на телефон (03.10.26, просьба Ярослава): телефону тему из браузера не видно,
// поэтому компьютер отдаёт выбранную тему серверу, а телефон забирает её при синхронизации.
// Ошибку глотаем: упавшая отправка темы не повод мешать работе.
function pushThemeToServer(id) {
  // На ТЕЛЕФОНЕ тему на сервер НЕ отправляем (просьба Ярослава 05.10.26): выбор темы на телефоне —
  // это выбор самого телефона, он не должен менять тему компьютера.
  if (IS_PHONE) return
  // Кто «свой», решает СЕРВЕР по адресу запроса (см. _owner_machine в backend.py): страницу
  // можно открыть и по сетевому адресу, а браузер этого не различает — из-за этой проверки
  // тема могла не уезжать вовсе (разбор бага 03.10.26).
  try {
    fetch('/api/ui_state', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ theme: id, custom: customCfg(), lang: (lang.value === 'en' ? 'en' : 'ru') }),
    }).catch(() => {})
  } catch (e) {}
}

// Шрифт интерфейса для «Своей» темы — выбранный в настройках (иначе переменную снимаем).
function applyUiFont(t) {
  const fam = (t.id === CUSTOM_ID && t.custom && t.custom.font) ? String(t.custom.font).replace(/"/g, '') : ''
  if (fam) document.documentElement.style.setProperty('--ui-font', '"' + fam + '", "Segoe UI", system-ui, sans-serif')
  else document.documentElement.style.removeProperty('--ui-font')
}

function applyCanvasTheme(lc) {
  const t = theme()
  // Фон холста рисуем сами: градиент/пятна — CSS (.canvas-wrap), а сетку — onDrawBackground
  // (он вызывается внутри трансформации графа, поэтому сетка панорамируется вместе с ним).
  lc.clear_background = true        // штатная очистка фонового слоя — нужна, иначе сетка «размазывается»
  lc.clear_background_color = null  // …но серый прямоугольник LiteGraph не рисуем
  lc.background_image = null        // и его картинку-сетку тоже выключаем
  // LiteGraph по умолчанию обводит холст рамкой по периметру:
  //   if (this.render_canvas_border) { ctx.strokeStyle = "#235"; ctx.strokeRect(0,0,canvas.width,canvas.height) }
  // (litegraph.core.js, ~8502). Линия в 1 px лежит ровно на границе канваса, поэтому видна
  // половинкой пикселя (замер: rgba(34,50,84,0.5) по всем четырём сторонам) — на светлой теме
  // это заметный серый прямоугольник вокруг всего фона. Флаг выключаем целиком.
  lc.render_canvas_border = false
  // Ещё один служебный рисунок LiteGraph — серая строка статистики внизу холста
  // («Nodes: …», «FPS: …»): renderInfo() рисует её шрифтом 10px Arial цветом #888
  // в точке (0, height-80) и включается флагом show_info (по умолчанию true, ~5373).
  // На светлой теме это единственные серые пятна на ровном фоне — гасим.
  lc.show_info = false
  lc.round_radius = t.canvas.roundRadius
  lc.connections_width = t.canvas.linkWidth
  lc.render_connections_border = !!t.canvas.linkBorder
  lc.default_link_color = '#8892b0'
  // Заводские цвета портов и «призрака» перетаскиваемой связи у LiteGraph зелёные (#7F7):
  // сами точки гасим (их рисует тема), а призрак красим в цвет темы.
  const ghost = t.canvas.ghost || '#8fa4c8'
  lc.default_connection_color = {
    input_off: 'rgba(0,0,0,0)', input_on: 'rgba(0,0,0,0)',
    output_off: 'rgba(0,0,0,0)', output_on: 'rgba(0,0,0,0)',
  }
  lc.default_connection_color_byType = { '*': ghost }
  lc.default_connection_color_byTypeOff = { '*': ghost }
  lc.onDrawBackground = (ctx) => {
    viewScale = (lc.ds && lc.ds.scale) || 1   // нужен карточкам: выбор плана отображения
    // Рамку вокруг всей рабочей области убрали 01.10.26 (просьба Ярослава: «удали ещё границы,
    // которые вокруг всей области») — холст теперь ровный, сетка идёт по всей видимой части.
    drawThemeGrid(ctx, lc)

    // Ярослав 22.10.26: цветные области (graph.extra.areas) — под карточками
    ptDrawAreas(ctx, lc)
    // Ярослав 23.10.26: подсветка найденных карточек
    ptDrawSearchHits(ctx, lc)
  }
  // Связи: цвет — от узла-источника, свечение — из темы. Оборачиваем renderLink один раз.
  // Заодно меняем заводской кружок на середине связи: LiteGraph рисует его через ctx.arc,
  // поэтому на время штатной отрисовки глушим arc (у связи arc больше нигде не нужен —
  // линия рисуется кривыми и отрезками) и вместо кружка рисуем закрашенный ТРЕУГОЛЬНИК,
  // повёрнутый по касательной в середине связи, то есть остриём туда, куда связь идёт.
  if (!lc.__plannertateLinkWrap) {
    lc.__plannertateLinkWrap = true
    const orig = lc.renderLink.bind(lc)
    lc.renderLink = function (ctx, a, b, link, skip_border, flow, color, start_dir, end_dir, num_sublines) {
      const th = theme()
      const origin = link && link.origin_id != null ? this.graph.getNodeById(link.origin_id) : null
      const c0 = color || (origin ? linkColorOf(origin.color) : '#8892b0')
      // Цвет связи. Тема задаёт СВОЙ цвет связи, а цвет карточки-источника остаётся в нём лишь
      // оттенком (linkCardMix) — так видно, от кого идёт связь, но линия читается как часть темы.
      // Просьба Ярослава 02.10.26: связи во всех темах были одного цвета (цвет карточки).
      // У темы без linkColor (Неон) всё как было — цвет карточки целиком.
      const thLink = th.canvas.linkColor
      const keep = th.canvas.linkCardMix == null ? 1 : th.canvas.linkCardMix
      const c = (thLink && !color && typeof c0 === 'string' && c0[0] === '#') ? tintHex(c0, thLink, keep) : c0
      const glow = th.canvas.linkGlow
      const la = th.canvas.linkAlpha == null ? 1 : th.canvas.linkAlpha
      ctx.save()
      ctx.globalAlpha = la
      if (glow) {
        ctx.shadowBlur = glow
        ctx.shadowColor = (typeof c === 'string' && c[0] === '#') ? rgba(c, th.canvas.linkGlowAlpha) : c
      }
      // Призрак новой связи при перетаскивании: LiteGraph зовёт renderLink без направлений —
      // подставляем сторону выхода карточки, откуда тянут (левый порт тянет линию влево).
      if (start_dir == null && this.connecting_output && this.connecting_node) {
        const ps = portSides(this.connecting_node)
        start_dir = (ps.out === 'left') ? LiteGraph.LEFT : LiteGraph.RIGHT
      }
      const realArc = ctx.arc
      ctx.arc = () => {}   // заводской кружок в середине связи не рисуем
      try {
        orig(ctx, a, b, link, skip_border, flow, c, start_dir, end_dir, num_sublines)
      } finally {
        ctx.arc = realArc
      }
      ctx.restore()

      if (link && link._pos) {
        // направление: касательная в середине связи (по ней же LiteGraph считает link._pos)
        const p0 = this.computeConnectionPoint(a, b, 0.45, start_dir, end_dir)
        const p1 = this.computeConnectionPoint(a, b, 0.55, start_dir, end_dir)
        const ang = Math.atan2(p1[1] - p0[1], p1[0] - p0[0])
        const L = ARROW_LEN   // длина треугольника в координатах графа
        ctx.save()
        ctx.globalAlpha = la
        ctx.translate(link._pos[0], link._pos[1])
        ctx.rotate(ang)
        ctx.beginPath()
        ctx.moveTo(L * 0.6, 0)              // острие — вперёд по направлению связи
        ctx.lineTo(-L * 0.4, -L * 0.45)
        ctx.lineTo(-L * 0.4, L * 0.45)
        ctx.closePath()
        ctx.fillStyle = c
        ctx.fill()
        if (th.canvas.linkBorder) {          // тонкий контур — чтобы треугольник читался на линии
          ctx.lineWidth = 1
          ctx.strokeStyle = th.canvas.linkBorder
          ctx.stroke()
        }
        ctx.restore()
      }
    }
  }
}

// Смешивание двух цветов '#rrggbb': keep — доля первого (базового) цвета, остальное — от target.
// Нужно для связей: цвет карточки-источника остаётся оттенком в цвете темы.
function tintHex(base, target, keep) {
  const parse = (h) => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16))
  const a = parse(base), b = parse(target)
  return '#' + a.map((v, i) => {
    const m = Math.round(v * keep + b[i] * (1 - keep))
    return Math.max(0, Math.min(255, m)).toString(16).padStart(2, '0')
  }).join('')
}

// Фоновая сетка: точки (темы A и C) или тонкие линии (тема B), в координатах графа.
function drawThemeGrid(ctx, lc) {
  const spec = theme().grid
  // Тема может выключить сетку совсем: type 'none' (светлая тема — ровный фон,
  // просьба Ярослава 30.09.26: «убери точки, сделай одним цветом»).
  if (!spec || spec.type === 'none') return
  const scale = (lc.ds && lc.ds.scale) || 1
  if (!spec.screen && scale < spec.minScale) return
  const va = lc.visible_area
  if (!va) return
  // Сетка, закреплённая В ОКНЕ (тема «Чертёж», 01.10.26, просьба Ярослава: «в видимой части и стоит
  // на месте при панораме — за ней пусто»). Рисуется в экранных координатах: шаг задан в пикселях
  // окна, положение отсчитывается от левого верхнего угла холста, поэтому сетка не едет вместе с
  // графом при панораме и не меняет шаг при зуме — она работает как линейка окна. Толщина линии
  // пересчитывается в 1/scale, чтобы на экране оставался ровно 1 px.
  if (spec.screen) {
    const ds = lc.ds || { scale: 1, offset: [0, 0] }
    const sc = ds.scale || 1
    const cw = ctx.canvas.clientWidth || ctx.canvas.width
    const chh = ctx.canvas.clientHeight || ctx.canvas.height
    const gx0 = -ds.offset[0], gy0 = -ds.offset[1]
    const gx1 = gx0 + cw / sc, gy1 = gy0 + chh / sc
    ctx.save()
    ctx.strokeStyle = spec.color
    ctx.lineWidth = 1 / sc
    ctx.beginPath()
    for (let sx = 0; sx <= cw; sx += spec.spacing) { const x = gx0 + sx / sc; ctx.moveTo(x, gy0); ctx.lineTo(x, gy1) }
    for (let sy = 0; sy <= chh; sy += spec.spacing) { const y = gy0 + sy / sc; ctx.moveTo(gx0, y); ctx.lineTo(gx1, y) }
    ctx.stroke()
    ctx.restore()
    return
  }
  // Сетка рисуется по ВСЕЙ видимой части холста: внутри рамки активного окна и за ней — одинаково
  // (просьба Ярослава 01.10.26: «Сделай фон в рамке и за рамкой одинаковой»). Раньше сетку я обрезал
  // по рамке, и за линией фон выглядел иначе. Рамка остаётся только как линия-ориентир.
  const bx0 = va[0], by0 = va[1]
  const bx1 = va[0] + va[2], by1 = va[1] + va[3]
  const step = spec.spacing
  const x1 = bx1, y1 = by1
  const x0 = Math.floor(bx0 / step) * step, y0 = Math.floor(by0 / step) * step
  ctx.save()
  if (spec.type === 'lines') {
    ctx.strokeStyle = spec.color
    ctx.lineWidth = 1 / scale
    ctx.beginPath()
    for (let x = x0; x <= x1; x += step) { ctx.moveTo(x, by0); ctx.lineTo(x, y1) }
    for (let y = y0; y <= y1; y += step) { ctx.moveTo(bx0, y); ctx.lineTo(x1, y) }
    ctx.stroke()
  } else {
    // при мелком зуме прореживаем, чтобы не рисовать десятки тысяч точек
    let s = step
    let r = spec.r / scale
    const cols = Math.ceil((x1 - x0) / step) + 1
    const rows = Math.ceil((y1 - y0) / step) + 1
    if (cols * rows > 9000) { s = step * 2; r = r * 1.6 }
    const sx = Math.floor(bx0 / s) * s, sy = Math.floor(by0 / s) * s
    ctx.fillStyle = spec.color
    for (let x = sx; x <= x1; x += s) {
      for (let y = sy; y <= y1; y += s) { ctx.beginPath(); ctx.arc(x, y, r, 0, Math.PI * 2); ctx.fill() }
    }
  }
  ctx.restore()
}

// --- Клик по треугольнику на середине связи удаляет связь -------------------
// LiteGraph кладёт середину связи в link._pos (renderLink → computeConnectionPoint(a,b,0.5,…)),
// а сам кружок в этом месте мы заменили закрашенным треугольником по направлению связи
// (см. обёртку renderLink выше) — цель клика та же: середина связи.
// Ловим клик по нему в хуке onMouse: он вызывается в начале processMouseDown уже
// ПОСЛЕ adjustMouseEvent (значит canvasX/canvasY — координаты графа), а return true
// отменяет штатную обработку LiteGraph (выделение, старт перетаскивания связи).
const LINK_DOT_RADIUS = 10   // пиксели экрана

// Значок вложения на карточке: попадание считаем по прямоугольнику, который записала
// отрисовка (в ЛОКАЛЬНЫХ координатах узла) — так же, как LiteGraph ищет свои области.
function fileBadgeAt(gx, gy) {
  if (!graph) return ''
  for (const n of (graph._nodes || [])) {
    const bs = n._badges
    if (!bs || !bs.length) continue
    const lx = gx - n.pos[0], ly = gy - n.pos[1]
    for (const b of bs) {
      if (lx >= b.x && lx <= b.x + b.w && ly >= b.y && ly <= b.y + b.h) return b.path
    }
  }
  return ''
}

// Подсказка при наведении на значок ссылки: имя файла и путь целиком (просьба Ярослава 03.10.26).
// Своя подсказка, а не библиотечная: у LiteGraph подсказка одна на узел, а значков на карточке
// до пяти — попадание по каждому у нас уже есть (fileBadgeAt), остаётся показать текст.
function hideFileTip() { if (fileTip.value) fileTip.value = null }
// ЗУМ КОЛЕСОМ. LiteGraph 0.7.18 вешает приближение ТОЛЬКО на устаревшее событие 'mousewheel',
// которое Chrome больше не присылает: событие 'wheel' до холста доходило, а масштаб не менялся
// (проверено пробой 03.10.26; прямой вызов liteCanvas.processMouseWheel при этом работал).
// Поэтому библиотечный обработчик снимаем и отдаём событие ему же сами — по 'wheel'.
function onCanvasWheel(ev) {
  hideFileTip()
  if (!liteCanvas) return
  // processMouseWheel читает wheelDeltaY (устаревшее поле), знак — как у wheelDelta: вверх = плюс.
  const k = ev.deltaMode === 1 ? 16 : (ev.deltaMode === 2 ? 100 : 1)
  const wd = (typeof ev.wheelDelta === 'number' && ev.wheelDelta) ? ev.wheelDelta : -ev.deltaY * k
  // Свойство у WheelEvent только для чтения — подставляем через defineProperty, иначе в строгом
  // режиме (ES-модуль) обычное присваивание бросает исключение.
  try { Object.defineProperty(ev, 'wheelDeltaY', { value: wd, writable: true, configurable: true }) } catch (e) {}
  liteCanvas.processMouseWheel(ev)
}
function onCanvasHover(ev) {
  if (!graph || !liteCanvas) { hideFileTip(); return }
  // Во время перетаскивания карточки или тяги связи подсказка только мешает.
  if (liteCanvas.node_dragged || liteCanvas.connecting_node) { hideFileTip(); return }
  const [gx, gy] = screenToGraph(ev.clientX, ev.clientY)
  const path = fileBadgeAt(gx, gy)
  if (!path) { hideFileTip(); return }
  // Держим подсказку внутри окна: у правого/нижнего края разворачиваем её в другую сторону.
  const x = Math.min(ev.clientX + 14, Math.max(4, window.innerWidth - 340))
  const y = Math.min(ev.clientY + 18, Math.max(4, window.innerHeight - 64))
  const cur = fileTip.value
  if (cur && cur.path === path && cur.x === x && cur.y === y) return   // зря не дёргаем реактивность
  fileTip.value = { x, y, name: shortFileName(path), path }
}

// Кнопка-лупа на карточке (телефон, ближний план): попадание — по прямоугольнику, который записала
// отрисовка (локальные координаты узла). Возвращаем сам узел: его описание открываем в читалке.
function zoomBtnNodeAt(gx, gy) {
  if (!graph) return null
  for (const n of (graph._nodes || [])) {
    const b = n._zoomBtn
    if (!b) continue
    const lx = gx - n.pos[0], ly = gy - n.pos[1]
    if (lx >= b.x && lx <= b.x + b.w && ly >= b.y && ly <= b.y + b.h) return n
  }
  return null
}

function linkDotAt(gx, gy) {
  if (!graph || !liteCanvas) return null
  const scale = (liteCanvas.ds && liteCanvas.ds.scale) || 1
  const r = LINK_DOT_RADIUS / scale
  let best = null, bestD = r
  for (const id in graph.links) {
    const link = graph.links[id]
    if (!link) continue
    let p = link._pos
    if (!p || (p[0] === 0 && p[1] === 0)) {
      // _pos заполняется при отрисовке; если связи ещё не рисовались — считаем сами
      const a = graph.getNodeById(link.origin_id), b = graph.getNodeById(link.target_id)
      if (!a || !b) continue
      const p0 = a.getConnectionPos(false, link.origin_slot)
      const p1 = b.getConnectionPos(true, link.target_slot)
      p = [(p0[0] + p1[0]) / 2, (p0[1] + p1[1]) / 2]
    }
    const d = Math.hypot(gx - p[0], gy - p[1])
    if (d < bestD) { bestD = d; best = link }
  }
  return best
}

let hoveredLink = null
function setHoveredLink(link) {
  if (!liteCanvas) return
  liteCanvas.highlighted_links = liteCanvas.highlighted_links || {}
  if (hoveredLink === link) return
  if (hoveredLink) delete liteCanvas.highlighted_links[hoveredLink.id]
  hoveredLink = link || null
  if (hoveredLink) liteCanvas.highlighted_links[hoveredLink.id] = true   // LiteGraph красит такую связь белым
  liteCanvas.setDirty(true, true)
}

// Наведение: подсвечиваем связь и треугольник (связь становится белой — «клик удалит»).
function onCanvasMouseMove(ev) {
  if (!graph || !liteCanvas) return
  const [gx, gy] = screenToGraph(ev.clientX, ev.clientY)
  setHoveredLink(linkDotAt(gx, gy))
}

// Клик по треугольнику — удаляем связь.
function onMouse(ev) {
  if (ev.which !== 1) return false
  // Клик по значку вложения — открыть ИМЕННО ЭТОТ файл системной программой (Ярослав 03.10.26).
  const badgePath = fileBadgeAt(ev.canvasX, ev.canvasY)
  if (badgePath) { openFileLink(badgePath, nodeWithFile(badgePath)); return true }
  // Кнопка-лупа (телефон): открыть описание целиком в полноэкранной читалке.
  const zoomNode = zoomBtnNodeAt(ev.canvasX, ev.canvasY)
  if (zoomNode) { descReaderNode.value = zoomNode; return true }
  // Полоса перемотки видео (08.11.26): нажатие по ней — только перемотка. Возврат true гасит
  // processMouseDown (карточка не выделится и не поедет), а клик-переключение play/pause
  // на отпускании отменяем — гасим запомненный клик.
  const seekNode = seekBarNodeAt(ev.canvasX, ev.canvasY)
  if (seekNode) {
    videoSeekStart(seekNode, liteCanvas, ev.canvasX - seekNode.pos[0])
    liteCanvas._ptClick = null
    return true
  }
  const link = linkDotAt(ev.canvasX, ev.canvasY)
  if (!link) return false
  setHoveredLink(null)
  graph.removeLink(link.id)   // сам снимает и с выхода, и со входа
  onNodeChange()
  return true                 // штатную обработку LiteGraph пропускаем
}

// Создаёт карточку с центром в точке графа (cx, cy). Возвращает узел.
function createNode(cx, cy) {
  if (!graph || !liteCanvas) return null
  const n = graph.add(new RectNode())
  const [w, h] = n.size
  n.pos = [cx - w / 2, cy - h / 2]
  selectedNode.value = n
  return n
}

// --- Панели устройств («Дом», «Смартфон» и «Планшет»), 06.10.26 / «Дом» 09.10.26 -----------
// Просьба Ярослава: системные плитки на холсте. Их нельзя удалить; задача, пришедшая
// с устройства синхронизацией, встаёт к своей панели РЕБЁНКОМ (связь «панель → задача» ставит
// backend при приёме задачи, см. _add_phone_task); файл, брошенный на плитку, уезжает на
// устройство (sendFilesToDevice). Плитки создаются ОДИН раз при загрузке графа, если их ещё нет;
// место — слева от самой левой карточки, чтобы глаз сразу их находил; если слева места нет
// (карточки стоят у самого края), плитки встают НИЖЕ всего плана, чтобы ничего не накрывать
// (просьба Ярослава 06.10.26: под «Смартфоном» карточки быть не должно).
// «Дом» (Ярослав 09.10.26): в 1.5 раза больше планшета (84×84), входов НЕТ, ЧЕТЫРЕ выхода —
// слева, справа, сверху, снизу; привязанные карточки цепляются к БЛИЖАЙШЕМУ выходу
// (сторона считается по положению карточки — homeSideFor). На «Дом» можно бросить КАРТИНКУ —
// она становится фоном плитки, и домик-глиф перестаёт быть виден.
const DEVICE_SIDE = 56
function homeSideFor(home, target) {
  const hx = home.pos[0] + home.size[0] / 2, hy = home.pos[1] + home.size[1] / 2
  const ts = Array.isArray(target.size) ? target.size : [0, 0]
  const dx = target.pos[0] + ts[0] / 2 - hx, dy = target.pos[1] + ts[1] / 2 - hy
  if (Math.abs(dx) >= Math.abs(dy)) return dx < 0 ? 'left' : 'right'
  return dy < 0 ? 'top' : 'bottom'
}
function ensureDevicePanels() {
  if (!graph || readOnly.value) return
  const have = new Set()
  let minX = Infinity, minY = Infinity, maxBottom = -Infinity
  for (const n of (graph._nodes || [])) {
    if ((n.kind || 'task') === 'device') { have.add(n.device || 'phone'); continue }
    minX = Math.min(minX, n.pos[0])
    minY = Math.min(minY, n.pos[1])
    maxBottom = Math.max(maxBottom, n.pos[1] + (Array.isArray(n.size) ? n.size[1] : DEVICE_SIDE))
  }
  const leftRoom = isFinite(minX) ? minX - 150 : Infinity   // есть ли ~150 px слева от плана
  let baseX = leftRoom >= 20 ? leftRoom : (isFinite(minX) ? minX : 20)
  let baseY = leftRoom >= 20 ? (isFinite(minY) ? minY : 60)
                              : (isFinite(maxBottom) ? maxBottom + 40 : 60)
  // Если на холсте УЖЕ стоят панели (граф без «Дома»), новую плитку ставим СЛЕВА от них,
  // в их верхнем ряду — иначе она легла бы ровно на «Смартфон» (баг места, найдено 09.10.26).
  let tileX = Infinity, tileY = Infinity
  for (const n of (graph._nodes || [])) {
    if ((n.kind || 'task') !== 'device') continue
    tileX = Math.min(tileX, n.pos[0]); tileY = Math.min(tileY, n.pos[1])
  }
  if (isFinite(tileX)) { baseX = tileX - HOME_SIDE - 20; baseY = tileY }
  let made = false
  let y = baseY
  for (const dev of ['home', 'phone', 'tablet']) {
    if (have.has(dev)) continue
    const side = dev === 'home' ? HOME_SIDE : DEVICE_SIDE
    const n = new RectNode()
    n.kind = 'device'
    n.device = dev
    n.size = [side, side]
    // 15.10.26 (просьба Ярослава): «Смартфон»/«Планшет» можно растягивать за угол больше
    // минимума 56×56 (пол — в computeSize). 23.10.26: «Дом» тоже тянется — HOME_SIDE (84)
    // стал его МИНИМУМОМ, глиф масштабируется вместе с плиткой (см. drawDeviceTile).
    n.resizable = true
    n.inputs = []                       // кольца нет — панель только источник связей
    if (dev === 'home') {
      // Четыре выхода: 0 — слева, 1 — справа, 2 — сверху, 3 — снизу (сторона в
      // getConnectionPos считается по карточке, «ближайший выход»).
      n.outputs = HOME_SIDES.map(() => ({ name: 'выход', type: '*', links: null, label: '' }))
    }
    n.hideSlotDots()
    n.title = t(dev === 'home' ? 'deviceHome' : (dev === 'tablet' ? 'deviceTablet' : 'devicePhone'))
    n.color = '#5b8fd9'
    graph.add(n)
    n.pos = [baseX, y]
    y += side + 20
    made = true
  }
  if (made) {
    liteCanvas.setDirty(true, true)
    onNodeChange()
    // Панели фиксируем в graph.json СРАЗУ (находка 06.10.26): armAutoSave «подписывает» граф уже
    // с панелями, и автосохранение больше не видит изменений — панели могли лежать в памяти
    // незаписанными. Тогда первая же задача с телефона могла получить id, как у панели, и при
    // следующем сохранении браузером потерялась бы (слияние считало бы её «усвоенной»).
    saveGraph(true)
  }
}

// --- Пользовательские устройства уведомлений (29.11.26) -----------------------------------
// Каналы раньше были жёсткими (ПК, Смартфон, Планшет). Теперь из панели напоминания можно
// добавить своё устройство: тип (смартфон/планшет) задаёт значок, имя — подпись на плитке.
// Новые устройства получают id d3, d4, …; «Смартфон» и «Планшет» остаются неприкосновенными.
// Ограничения на количество своих устройств НЕТ (просьба Ярослава 29.11.26).
const NEW_DEVICE_RE = /^d\d+$/

// Устройства держим в ref и обновляем ЯВНО: граф LiteGraph не реактивен, computed по нему
// не пересчитывался (поймано на стенде 29.11.26 — новая плитка не попадала в список).
const devices = ref([])

function refreshDevices() {
  const out = []
  for (const n of (graph && graph._nodes) || []) {
    if ((n.kind || '') !== 'device') continue
    const dev = String(n.device || 'phone')
    if (dev === 'home') continue
    out.push({
      id: dev,
      type: String(n.deviceType || (dev === 'tablet' ? 'tablet' : 'phone')),
      name: String(n.deviceName || '').trim(),
      removable: NEW_DEVICE_RE.test(dev),
    })
  }
  devices.value = out
  return out
}

function nextDeviceId() {
  let maxN = 2
  for (const d of devices.value) {
    const m = /^d(\d+)$/.exec(d.id)
    if (m) maxN = Math.max(maxN, parseInt(m[1], 10))
  }
  return 'd' + (maxN + 1)
}

// Создать устройство. Возвращает id или null. Плитка встаёт СПРАВА от существующих.
function addDevice(type, name) {
  if (readOnly.value) { roBlocked(); return null }
  const nm = String(name || '').trim()
  if (!nm) { flash(t('devNameEmpty')); return null }
  refreshDevices()
  const dtype = type === 'tablet' ? 'tablet' : 'phone'
  const id = nextDeviceId()
  const n = new RectNode()
  n.kind = 'device'
  n.device = id
  n.deviceType = dtype
  n.deviceName = nm
  n.size = [DEVICE_SIDE, DEVICE_SIDE]
  n.resizable = true
  n.inputs = []
  n.hideSlotDots()
  n.title = nm
  n.color = '#5b8fd9'
  graph.add(n)
  let maxRight = -Infinity, topY = Infinity
  for (const o of graph._nodes || []) {
    if ((o.kind || '') !== 'device' || o === n) continue
    maxRight = Math.max(maxRight, o.pos[0] + (o.size ? o.size[0] : DEVICE_SIDE))
    topY = Math.min(topY, o.pos[1])
  }
  n.pos = [isFinite(maxRight) ? maxRight + 20 : 40, isFinite(topY) ? topY : 60]
  refreshDevices()
  liteCanvas.setDirty(true, true)
  onNodeChange()
  saveGraph(true)
  return id
}

function renameDevice(id, name) {
  if (readOnly.value) { roBlocked(); return }
  const nm = String(name || '').trim()
  if (!nm) { flash(t('devNameEmpty')); return }
  const node = (graph._nodes || []).find(n => (n.kind || '') === 'device' && String(n.device) === String(id))
  if (!node) return
  reactive(node).deviceName = nm
  refreshDevices()
  liteCanvas.setDirty(true, true)
  onNodeChange()
  saveGraph(true)
}

// Удалить МОЖНО ТОЛЬКО своё устройство: «Смартфон» и «Планшет» не трогаем (Ярослав 29.11.26).
// Канал убирается из всех напоминаний, связи плитки — тоже.
function removeDevice(id) {
  if (readOnly.value) { roBlocked(); return }
  const dev = String(id || '')
  if (!NEW_DEVICE_RE.test(dev)) { flash(t('devKeepStandard')); return }
  const node = (graph._nodes || []).find(n => (n.kind || '') === 'device' && String(n.device) === dev)
  if (!node) return
  for (const n of graph._nodes || []) {
    if ((n.kind || '') !== 'notify') continue
    if (Array.isArray(n.channels) && n.channels.indexOf(dev) >= 0) {
      reactive(n).channels = n.channels.filter(c => c !== dev)
    }
  }
  for (const l of Object.values(graph.links || {})) {
    if (l && (l.origin_id === node.id || l.target_id === node.id)) {
      try { graph.removeLink(l.id) } catch (e) {}
    }
  }
  graph.remove(node)
  selectedNode.value = null
  refreshDevices()
  liteCanvas.setDirty(true, true)
  onNodeChange()
  saveGraph(true)
}

// Двойной клик по КАРТОЧКЕ — создать пустую подзадачу и связать её с основной
// (просьба Ярослава 01.10.26: «при двойном клике по задаче создавалась пустая
// подчинённая задача со связью»). По пустому месту, как и раньше, ничего не создаётся.
function onDblClick(ev) {
  if (!graph || !liteCanvas || !canvasEl.value) return
  const [gx, gy] = screenToGraph(ev.clientX, ev.clientY)   // screenToGraph сам вычитает rect.left
  let parent = null
  try { parent = graph.getNodeOnPos(gx, gy) } catch (e) {}
  if (!parent) return                 // клик по пустому месту — ничего не создаём
  parent = toRaw(parent)
  // Полоса перемотки видео (08.11.26): двойной клик по ней — не подзадача (это орган управления).
  const sbD = parent._seekBar
  if (sbD) {
    const lx = gx - parent.pos[0], ly = gy - parent.pos[1]
    if (lx >= sbD.x && lx <= sbD.x + sbD.w && ly >= sbD.y && ly <= sbD.y + sbD.h) return
  }
  // Двойной клик по плашке связей родителя (точка-порт) = автораскладка детей (Ярослав 15.10.26):
  // ровная колонка справа от родителя (порт слева — колонка слева), порядок по времени сверху вниз.
  if (autoLayoutChildren(parent, gx, gy)) return
  if ((parent.kind || 'task') === 'device') {
    // По плиткам «Смартфон»/«Планшет» подзадача не создаётся. По «Дому» — создаётся:
    // «при двойном нажатии ЛКМ должна появляться новая задача и связь к ней» (Ярослав 09.10.26).
    if (parent.device !== 'home') return
    selectedNode.value = null
    const child = createSubtask(parent)
    if (!child) return
    rehomeLinks()                     // связь садится на выход «Дома» со стороны новой карточки
    liteCanvas.selectNode(child)
    liteCanvas.setDirty(true, true)
    onNodeChange()
    return
  }
  selectedNode.value = null           // панель по двойному клику НЕ открываем: она только по ПКМ
  const child = createSubtask(parent)
  if (!child) return
  liteCanvas.selectNode(child)        // новая карточка подсвечена — видно, что она появилась
  liteCanvas.setDirty(true, true)
  onNodeChange()                      // автосохранение подхватит карточку и связь
}

// Автораскладка детей (Ярослав 15.10.26): двойной клик ЛКМ по плашке-порту родителя.
// Дети = карточки на концах связей, выходящих из этой плашки; порядок — по сроку и времени
// (тот же ключ, что в списке напоминаний: due + remindTime, без срока — в конец).
// Колонка справа от родителя; если порт на левой стороне — колонка слева. У «Дома» четыре
// порта: верх/низ дают ряд (слева направо по времени), лево/право — колонку.
// Возвращает true, если клик пришёлся на плашку (подзадача при этом НЕ создаётся).
function autoLayoutChildren(parent, gx, gy) {
  if (!graph || !parent || typeof parent.portPoints !== 'function') return false
  const outs = parent.portPoints(false) || []
  const hit = outs.find(pt => Math.hypot(gx - (parent.pos[0] + pt.lx), gy - (parent.pos[1] + pt.ly)) <= PORT.r + 4)
  if (!hit) return false
  const w = parent.size[0], h = parent.size[1]
  let side = hit.lx > w / 2 ? 'right' : 'left'
  if (parent.device === 'home') {
    if (hit.ly <= 1) side = 'top'
    else if (hit.ly >= h - 1) side = 'bottom'
    else side = hit.lx <= 1 ? 'left' : 'right'
  }
  const kids = []
  const out = (parent.outputs || [])[hit.slot]
  for (const lid of ((out && out.links) || [])) {
    const L = graph.links[lid]
    const t = L && graph.getNodeById(L.target_id)
    if (t && t !== parent && (t.kind || 'task') !== 'device' && !kids.includes(t)) kids.push(t)
  }
  if (kids.length) {
    const key = n => `${n.due || '9999-01-01'} ${String(n.remindTime || '99:99')}`
    kids.sort((a, b) => (key(a) < key(b) ? -1 : key(a) > key(b) ? 1 : 0))
    // Зазоры минимальные (Ярослав 15.10.26: «между вкладками зазоры очень маленькие»);
    // в ряд по горизонтали оставляем 46 — там подписи и связи, вертикальный столбик плотнее.
    const GAP_X = 46, GAP_Y = 6
    if (side === 'left' || side === 'right') {
      // Колонка центрируется по родителю: одинаково вверх и вниз от его уровня,
      // порядок по времени сверху вниз (Ярослав 15.10.26).
      let total = 0
      for (const k of kids) total += k.size[1]
      total += GAP_Y * (kids.length - 1)
      let y = parent.pos[1] + (h - total) / 2
      for (const k of kids) {
        k.pos[0] = side === 'right' ? parent.pos[0] + w + GAP_X : parent.pos[0] - GAP_X - k.size[0]
        k.pos[1] = y
        y += k.size[1] + GAP_Y
      }
    } else {
      let x = parent.pos[0]
      for (const k of kids) {
        k.pos[1] = side === 'bottom' ? parent.pos[1] + h + GAP_Y : parent.pos[1] - GAP_Y - k.size[1]
        k.pos[0] = x
        x += k.size[0] + GAP_X
      }
    }
    liteCanvas.setDirty(true, true)
    onNodeChange()
  }
  return true
}

// Подзадача: пустая карточка справа от основной + связь «основная → подзадача».
// Место ищем свободное (сначала на уровне основной, затем стопкой вверх/вниз, затем
// следующий столбец правее) — иначе вторая и третья подзадачи легли бы на первую.
function createSubtask(parent, index = 0, total = 1) {
  if (!graph || !parent) return null
  const [w, h] = RectNode.size
  const GAP_X = 46, GAP_Y = 26
  const sx = w + GAP_X, sy = h + GAP_Y
  const cx0 = parent.pos[0] + parent.size[0] + GAP_X + w / 2
  const cy0 = parent.pos[1] + parent.size[1] / 2 + (index - (total - 1) / 2) * sy
  const busy = (cx, cy) => (graph._nodes || []).some(o => o !== parent &&
    Math.abs(o.pos[0] + o.size[0] / 2 - cx) < w * 0.9 && Math.abs(o.pos[1] + o.size[1] / 2 - cy) < h * 0.9)
  let cx = cx0, cy = cy0
  outer:
  for (let col = 0; col < 6; col++) {
    for (const dy of [0, 1, -1, 2, -2]) {
      const tx = cx0 + col * sx, ty = cy0 + dy * sy
      if (!busy(tx, ty)) { cx = tx; cy = ty; break outer }
    }
  }
  const n = graph.add(new RectNode())
  // 15.10.26 (просьба Ярослава): карточка, созданная из уже имеющейся (двойной клик),
  // наследует её цвет; у родителя цвета нет — остаётся заводской.
  if (parent.color) n.color = parent.color
  n.pos = [cx - w / 2, cy - h / 2]
  try { parent.connect(0, n, 0) } catch (e) {}   // выход основной → вход подзадачи
  n._fitOnce = true                              // размер под название подберётся при первой правке
  return n
}

// Копия карточки (Ctrl+клик): переносим её данные, но НЕ связи — Ярослав выбрал вариант
// «только саму карточку» (01.10.26). Копия встаёт в первое свободное место справа от исходной.
function freeSpotNear(src, skip) {
  const w = src.size[0], h = src.size[1]
  const GAP_X = 46, GAP_Y = 26
  const cx0 = src.pos[0] + w + GAP_X + w / 2          // сразу правее исходной карточки
  const cy0 = src.pos[1] + h / 2
  const busy = (cx, cy) => (graph._nodes || []).some(o => o !== skip &&
    Math.abs(o.pos[0] + o.size[0] / 2 - cx) < w * 0.9 && Math.abs(o.pos[1] + o.size[1] / 2 - cy) < h * 0.9)
  for (const dy of [0, 1, -1, 2, -2]) {
    const cy = cy0 + dy * (h + GAP_Y)
    if (!busy(cx0, cy)) return [cx0, cy]
  }
  return [cx0, cy0 + 3 * (h + GAP_Y)]
}
function duplicateNode(n) {
  if (!graph || !liteCanvas || !n) return null
  const s = toRaw(n)
  if ((s.kind || 'task') === 'device') { flash(t('deviceNoDelete')); return null }   // системную панель не копируем
  const copy = graph.add(new RectNode())
  copy.title = s.title
  copy.kind = s.kind || 'task'
  copy.color = s.color
  copy.status = s.status || ''
  copy.description = s.description || ''
  copy.due = s.due || ''
  copy.tags = Array.isArray(s.tags) ? s.tags.slice() : []
  copy.image = s.image || ''
  copy.files = (Array.isArray(s.files) ? s.files.slice(0, MAX_FILES) : (s.file ? [s.file] : []))
  copy.dimMode = s.dimMode || 'auto'
  copy.remindTime = s.remindTime || '09:00'
  copy.repeatMode = s.repeatMode || 'once'
  copy.channels = Array.isArray(s.channels) ? s.channels.slice() : ['pc', 'phone', 'tablet']
  copy.size = [s.size[0], s.size[1]]                  // размер уже подогнан под название
  const [cx, cy] = freeSpotNear(s, copy)
  copy.pos = [cx - copy.size[0] / 2, cy - copy.size[1] / 2]
  if (liteCanvas.selectNode) liteCanvas.selectNode(copy)   // выделяем копию, как при создании
  liteCanvas.setDirty(true, true)
  onNodeChange()                                      // автосохранение подхватит копию
  return copy
}

// --- Подзадачи едут за родителем («как на верёвочке») ------------------------------
// Просьба Ярослава 01.10.26: «при движении карточки, если у неё есть подчинённые, связь
// не удлинялась бы, а они двигались за ней»; а если тянуть саму подзадачу — она уходит
// свободно, и связь удлиняется.
// LiteGraph двигает только ВЫДЕЛЕННЫЕ карточки, поэтому потомков смещаем сами — на то же
// смещение мыши в координатах графа (LiteGraph двигает выделенные на delta/scale, то есть
// ровно на эту же величину). Карточку, которая выделена и едет сама, пропускаем — иначе
// смещение применилось бы к ней дважды.
function buildChildrenMap() {
  const map = new Map()
  if (!graph) return map
  for (const id in graph.links) {
    const l = graph.links[id]
    if (!l) continue
    if (!map.has(l.origin_id)) map.set(l.origin_id, [])
    map.get(l.origin_id).push(l.target_id)
  }
  return map
}
function isNodeSelected(n) {
  return !!(liteCanvas && liteCanvas.selected_nodes && liteCanvas.selected_nodes[n.id])
}
// «Верёвочка» с лёгким натяжением. Потомков ведём не жёстко, а через ЦЕЛЬ: цель — жёсткое
// смещение (позиция родителя + смещение, снятое на старте), а карточка догоняет цель в каждом
// кадре (stepFollowLag). Из-за этого при движении подзадача чуть отстаёт и связь слегка
// растягивается, а после остановки ветка сходится в ту же геометрию, что была до
// перетаскивания, — в покое длина связи прежняя, пиксель в пиксель.
const FOLLOW_EASE = 0.275  // доля пути до цели за кадр: меньше — сильнее отставание (0.275 = вдвое мягче прежних 0.55)
const FOLLOW_EPS = 0.35    // ближе этого — доводим позицию точно и успокаиваемся

// Цели для всей ветки под перетаскиваемым узлом (пересчитываются на каждом движении мыши).
function updateFollowTargets(st) {
  const parent = graph.getNodeById(st.id)
  if (!parent) return
  const targets = new Map()
  const seen = new Set()
  const walk = (node, tx, ty) => {
    for (const id of st.kids.get(node.id) || []) {
      if (seen.has(id)) continue          // защита от цикла в связях
      seen.add(id)
      const child = graph.getNodeById(id)
      const base = st.base.get(id)
      if (!child || !base) continue
      if (isNodeSelected(child)) continue // едет сама — её ветку тянет её собственное перемещение
      targets.set(id, [tx + base[0], ty + base[1]])
      walk(child, tx + base[0], ty + base[1])
    }
  }
  walk(parent, parent.pos[0], parent.pos[1])
  st.targets = targets
}

// Кадр «догоняния» (зовётся из animate() до отрисовки): карточки идут к своим целям,
// поэтому связь во время движения слегка натягивается, а не рвётся жёстко.
function stepFollowLag() {
  const lc = liteCanvas
  if (!lc || !graph || !dragFollow) return
  let busy = false
  for (const [id, t] of dragFollow.targets) {
    const n = graph.getNodeById(id)
    if (!n) continue
    const dx = t[0] - n.pos[0], dy = t[1] - n.pos[1]
    if (Math.abs(dx) < FOLLOW_EPS && Math.abs(dy) < FOLLOW_EPS) { n.pos[0] = t[0]; n.pos[1] = t[1]; continue }
    n.pos[0] += dx * FOLLOW_EASE
    n.pos[1] += dy * FOLLOW_EASE
    busy = true
  }
  if (busy) lc.setDirty(true, true)
  if (!busy && !lc.node_dragged) finishFollow()   // отпустили и всё сошлось — фиксируем точно
}
// Смещения потомков относительно их родителей на начало перетаскивания: по ним в конце
// восстанавливаем геометрию точно (LiteGraph в конце округляет позицию карточки — без этого
// накопился бы субпиксельный сдвиг, а связи поехали бы на доли пикселя).
function collectBase(node, kids, seen, out) {
  for (const id of kids.get(node.id) || []) {
    if (seen.has(id)) continue
    seen.add(id)
    const c = graph.getNodeById(id)
    if (!c) continue
    out.set(id, [c.pos[0] - node.pos[0], c.pos[1] - node.pos[1]])
    collectBase(c, kids, seen, out)
  }
}

// Ярослав 22.10.26: перетаскивание ВСЕГО мультивыделения (рамка правой кнопки). Выбранные
// карточки едут вместе по штатной логике LiteGraph (processMouseMove сдвигает все
// selected_nodes), поэтому «верёвочка» такой карточке не нужна — иначе её дети получили бы
// двойное смещение. Остальным — обычная верёвка.
function ropeFor(n) {
  const sel = liteCanvas && liteCanvas.selected_nodes
  if (n.is_selected && sel && sel[n.id] && Object.keys(sel).length > 1)
    return { id: n.id, lastPos: [n.pos[0], n.pos[1]], kids: new Map(), base: new Map(), targets: new Map() }
  const kids = buildChildrenMap()
  const base = new Map()
  collectBase(n, kids, new Set(), base)
  return { id: n.id, lastPos: [n.pos[0], n.pos[1]], kids, base, targets: new Map() }
}
// Финал «верёвочки»: когда ветка сошлась, ставим позиции РОВНО по целям. Цели считаем от
// ТЕКУЩЕЙ позиции родителя (LiteGraph на отпускании округляет её) — поэтому в покое смещения
// потомков совпадают с исходными до пикселя и длина связи та же, что была до перетаскивания.
function finishFollow() {
  if (!dragFollow || !graph) return
  const st = dragFollow
  updateFollowTargets(st)
  for (const [id, t] of st.targets) {
    const n = graph.getNodeById(id)
    if (!n) continue
    n.pos[0] = t[0]
    n.pos[1] = t[1]
  }
  dragFollow = null
  if (liteCanvas) liteCanvas.setDirty(true, true)
}
// Начало перетаскивания: LiteGraph выставил node_dragged прямо в этом же mousedown, а наш
// слушатель висит на том же элементе ниже по регистрации — значит карточка уже известна.
// Точку отсчёта берём по ПОЗИЦИИ КАРТОЧКИ, а не по координатам мыши: так смещение потомков
// совпадает с движением родителя пиксель в пиксель, чем бы ни двигался сам LiteGraph.
let dragFollow = null   // { id, lastPos: [x, y], kids, base, targets }
function onCanvasMouseDown(ev) {
  // Ярослав 22.10.26: любой левый клик прячет панели областей (превью и панель области)
  if (ev.button === 0 && (areaPanel.value || areaEdit.value)) {
    areaPanel.value = null
    areaEdit.value = null
    if (liteCanvas) liteCanvas.setDirty(true, true)
  }
  if (ev.button !== 0) return
  dragFollow = null
  if (!liteCanvas || !graph) return
  // Кнопка-лупа на карточке (телефон, ближний план): открываем описание в читалке и гасим событие,
  // чтобы карточка не выделилась и холст не поехал. Ловим ЗДЕСЬ, потому что касания (в отличие от
  // мыши) до liteCanvas.onMouse не доходят — замер 05.10.26: у тапа по холсту onMouse пуст.
  const [bx, by] = screenToGraph(ev.clientX, ev.clientY)
  const zoomNode = zoomBtnNodeAt(bx, by)
  if (zoomNode) {
    ev.preventDefault()
    ev.stopImmediatePropagation()
    descReaderNode.value = zoomNode
    return
  }
  // Полоса перемотки видео (08.11.26): тап/клик по нижней зоне карточки-видео — перемотка.
  // Как и у лупы: гасим событие, чтобы карточка не выделилась и «верёвочка» не подхватилась.
  const seekNode = seekBarNodeAt(bx, by)
  if (seekNode) {
    ev.preventDefault()
    ev.stopImmediatePropagation()
    videoSeekStart(seekNode, liteCanvas, bx - seekNode.pos[0])
    return
  }
  // LiteGraph начинает перетаскивание НЕ в mousedown, а на первом движении мыши, поэтому
  // node_dragged тут ещё пуст — карточку под курсором определяем сами тем же hit-тестом.
  let n = liteCanvas.node_dragged
  if (!n) {
    const [mx, my] = screenToGraph(ev.clientX, ev.clientY)
    try { n = graph.getNodeOnPos(mx, my) } catch (e) {}
  }
  if (!n) return
  dragFollow = ropeFor(n)
}
// Ctrl+клик по карточке — её копия рядом (просьба Ярослава 01.10.26: «чтобы она копировалась»).
// Слушаем на документе в фазе ПЕРЕХВАТА: событие не дойдёт до обработчиков холста, поэтому
// LiteGraph не выделит и не потащит исходную карточку вместе с копированием.
function onDocMouseDownCapture(ev) {
  if (!IS_PHONE && showAbout.value) return
  if (ev.button !== 0 || !(ev.ctrlKey || ev.metaKey)) return
  if (!graph || !liteCanvas) return
  const [gx, gy] = screenToGraph(ev.clientX, ev.clientY)
  let n = null
  try { n = graph.getNodeOnPos(gx, gy) } catch (e) {}
  if (!n) return                      // по пустому месту Ctrl+клик ничего не делает
  ev.preventDefault()
  ev.stopPropagation()
  duplicateNode(n)
}
// Слушаем на документе, а не на холсте: при быстром перетаскивании курсор выходит за холст,
// события на самом холсте пропадают — подзадачи тогда отстали бы от родителя.
function onDocMouseMove(ev) {
  if (!liteCanvas || !graph) return
  // Полоса перемотки видео (08.11.26): пока жест держится, ведём перемотку за курсором/пальцем.
  // Слушатель на документе — курсор может выйти за холст в любой момент.
  const sk = liteCanvas._ptSeek
  if (sk && ev) {
    const held = ev.buttons === undefined ? true : !!(ev.buttons & 1)
    const n = graph.getNodeById(sk.id)
    if (held && n && n._seekBar) {
      const [gx] = screenToGraph(ev.clientX, ev.clientY)
      seekVideoAt(n, gx - n.pos[0])
    } else if (!held) {
      finishSeek(liteCanvas)        // кнопку отпустили мимо канваса — перемотка закончена
    }
  }
  const dragged = liteCanvas.node_dragged
  if (!dragged) return                        // отпустили: ветку догонит stepFollowLag (см. animate)
  if (!dragFollow || dragFollow.id !== dragged.id) {
    // Подстраховка, если mousedown прошёл мимо (например, перетаскивание начал сам LiteGraph):
    // принимаем текущее положение за точку отсчёта, цели посчитаем на следующем движении.
    dragFollow = ropeFor(dragged)
    return
  }
  dragFollow.lastPos = [dragged.pos[0], dragged.pos[1]]
  updateFollowTargets(dragFollow)   // цели на этот кадр; позиции догоняют их в animate()
}
// Конец перетаскивания: LiteGraph округлил позицию карточки — возвращаем потомкам ровно те
// смещения, что были в начале, чтобы связь не удлинилась ни на пиксель.
function onDocMouseUp() {
  finishSeek(liteCanvas)   // перемотка видео (08.11.26): отпускание где угодно завершает жест
  // Сразу не снапим: ветка должна догнать родителя плавно (это и есть «слегка тянется»).
  // Точные позиции выставит finishFollow(), когда кадры догоняния успокоятся. Если мышь
  // отпустили без движения (целей нет) — доводим сразу.
  if (dragFollow && !dragFollow.targets.size) finishFollow()
}

// --- Рамка выделения правой кнопкой и цветные области (Ярослав 22.10.26) -----------
// Зажать правую кнопку мыши и протянуть — штатная рамка выделения LiteGraph
// (dragging_rectangle): библиотека сама её рисует и растягивает, а обёртка
// processMouseUp решает по итогам отпускания: карточки внутри рамки выделяются —
// после этого вся выделенная группа перемещается вместе (схвачена любая карточка:
// processMouseMove LiteGraph сдвигает все selected_nodes; обёртка
// processNodeSelected не даёт выделению «схлопнуться», ropeFor отключает верёвочку).
// Если рамка прошла по пустому месту (ни одной карточки внутри) — в правом верхнем
// углу экрана появляется кнопка «Создать область» с палитрой из шести цветов.
// Область — полупрозрачный прямоугольник на холсте, НЕ карточка: живёт в
// graph.extra.areas, рисуется под карточками (onDrawBackground), сохраняется вместе
// с графом (saveGraph отдаёт graph.serialize() как есть — extra входит) и не мешает
// выделять и перемещать карточки. Правый клик по готовой области открывает панель
// «сменить цвет / удалить» (Ярослав 22.10.26: вместо двойного клика).
let ptRmbUp = false       // правый клик разобран на отпускании — event contextmenu не должен дублировать
let ptLastUp = null       // экранные координаты отпускания правой кнопки — панели ставим у курсора
const areaPanel = ref(null)        // рамка на пустом месте { x, y, w, h } в координатах графа
const areaEdit = ref(null)         // правый клик по готовой области: { r, color, px, py } — панель «цвет / удалить» у курсора
const areaColor = ref('#3f7fd6')
// Ярослав 23.10.26: палитра расширена до десяти цветов.
const AREA_COLORS = [
  '#d0454c', '#d98f2b', '#d9c04a', '#7aa93c', '#3fa66a',
  '#2fa5a0', '#3f7fd6', '#6a6fd8', '#a05fd0', '#cf5fa8',
]

// Куда поставить всплывающую панель у курсора (Ярослав 23.10.26): обычно чуть правее-ниже
// клика, а если там не помещается — зеркально слева/сверху. Так панель всегда РЯДОМ с мышью,
// а не в углу экрана.
function ptMenuPos(x, y, w = 172, h = 175) {
  let px = x + 8
  let py = y + 8
  if (px + w > window.innerWidth - 8) px = Math.max(8, x - w - 8)
  if (py + h > window.innerHeight - 8) py = Math.max(8, y - h - 8)
  return { px, py }
}

// Клик по свотчу в панели «Создать область»: цвет применяется к РАМКЕ-превью сразу
// (Ярослав 23.10.26 — просил предпросмотр до нажатия «Создать область»).
function pickAreaColor(c) {
  areaColor.value = c
  if (liteCanvas) liteCanvas.setDirty(true, true)
}

function ensureAreas() {
  if (!graph) return []
  if (!graph.extra || typeof graph.extra !== 'object') graph.extra = {}
  if (!Array.isArray(graph.extra.areas)) graph.extra.areas = []
  return graph.extra.areas
}

// В какой области точка (при наложении — та, что рисуется выше, т.е. последняя).
function ptAreaHit(gx, gy) {
  const arr = ensureAreas()
  for (let i = arr.length - 1; i >= 0; i--) {
    const r = arr[i]
    if (r && r.w > 0 && r.h > 0 && gx >= r.x && gx <= r.x + r.w && gy >= r.y && gy <= r.y + r.h)
      return { r, i }
  }
  return null
}

// Выделение рамкой: захвачены карточки — выделяем; пустая рамка — панель создания области.
function ptMarqueeSelect(lc, x0, y0, x1, y1) {
  const a = Math.min(x0, x1), b = Math.max(x0, x1)
  const c = Math.min(y0, y1), d = Math.max(y0, y1)
  areaPanel.value = null
  areaEdit.value = null
  const hit = []
  for (const n of (graph._nodes || [])) {
    if ((n.kind || 'task') === 'device') continue     // системные плитки не участвуют
    const w = n.size ? n.size[0] : 0, h = n.size ? n.size[1] : 0
    if (n.pos[0] + w >= a && n.pos[0] <= b && n.pos[1] + h >= c && n.pos[1] <= d) hit.push(n)
  }
  if (hit.length) {
    // Новая рамка заменяет прежнее выделение. Флаг этой сборки LiteGraph — is_selected:
    // без него ветка перетаскивания считает карточки «не выделенными» и по дороге
    // пересобирает выделение в одну схваченную карточку (группа перестаёт ехать).
    if (lc.deselectAllNodes) lc.deselectAllNodes()
    for (const n of hit) {
      n.is_selected = true
      lc.selected_nodes[n.id] = n
      if (n.onSelected) n.onSelected()
    }
    if (hit.length === 1) selectedNode.value = toRaw(hit[0])  // для одной карточки панель как обычно
  } else {
    areaPanel.value = {                                        // пустая рамка — предложим область
      x: a, y: c, w: b - a, h: d - c,
      // Ярослав 23.10.26: панель «Создать область» тоже у курсора (раньше стояла в углу экрана).
      ...ptMenuPos(ptLastUp ? ptLastUp.x : 200, ptLastUp ? ptLastUp.y : 200),
    }
  }
}

function createArea() {
  if (readOnly.value || !areaPanel.value) return
  const p = areaPanel.value
  ensureAreas().push({ x: p.x, y: p.y, w: p.w, h: p.h, color: areaColor.value })
  areaPanel.value = null
  areaEdit.value = null
  if (liteCanvas) liteCanvas.setDirty(true, true)
  pushUndoStep()     // шаг отмены (Ярослав 23.10.26)
  saveGraph(true)    // автосохранение следит только за карточками — области сохраняем сразу
}

// Правый клик по готовой области: сменить цвет (клик по образцу применяется сразу)
// и удалить область кнопкой «Удалить». Панель закрывается левым кликом мимо.
function areaPickColor(c) {
  if (readOnly.value || !areaEdit.value) return
  areaEdit.value.color = c
  areaEdit.value.r.color = c
  if (liteCanvas) liteCanvas.setDirty(true, true)
  pushUndoStep()     // шаг отмены (Ярослав 23.10.26)
  saveGraph(true)
}
function areaDelete() {
  if (readOnly.value || !areaEdit.value) return
  const arr = ensureAreas()
  // ref() оборачивает r в прокси — в массиве лежат сырые объекты, ищем через toRaw.
  const i = arr.indexOf(toRaw(areaEdit.value.r))
  if (i >= 0) arr.splice(i, 1)
  areaEdit.value = null
  if (liteCanvas) liteCanvas.setDirty(true, true)
  pushUndoStep()     // шаг отмены (Ярослав 23.10.26)
  saveGraph(true)
  flash(t('areaRemoved'))
}

// Области и их превью на фоновом холсте (под карточками): onDrawBackground вызывается
// уже с применёнными трансформациями холста — координаты в пространстве графа.
// Жёлтые кольца вокруг карточек, совпавших с поиском (Ярослав 23.10.26).
function ptDrawSearchHits(ctx, lc) {
  const hits = searchHits.value
  if (!hits || !hits.length) return
  const s = (lc.ds && lc.ds.scale) || 1
  ctx.save()
  ctx.strokeStyle = '#ffd166'
  ctx.lineWidth = 3 / s
  for (const n of hits) {
    if (!n.pos) continue
    const w = (n.size && n.size[0]) || 140
    const h = (n.size && n.size[1]) || 56
    if (ctx.roundRect) {
      ctx.beginPath(); ctx.roundRect(n.pos[0] - 4, n.pos[1] - 4, w + 8, h + 8, 10); ctx.stroke()
    } else ctx.strokeRect(n.pos[0] - 4, n.pos[1] - 4, w + 8, h + 8)
  }
  ctx.restore()
}

function ptDrawAreas(ctx, lc) {
  const arr = (graph && graph.extra && graph.extra.areas) || null
  const sc = (lc && lc.ds && lc.ds.scale) || 1
  const rr = 10 / sc
  const path = (x, y, w, h) => {
    ctx.beginPath()
    if (typeof ctx.roundRect === 'function') ctx.roundRect(x, y, w, h, rr)
    else ctx.rect(x, y, w, h)
  }
  if (arr) for (const r of arr) {
    if (!r || !(r.w > 0) || !(r.h > 0)) continue
    const col = r.color || '#3f7fd6'
    ctx.save()
    ctx.fillStyle = rgba(col, 0.13)          // полупрозрачная заливка: карточки поверх читаются
    ctx.strokeStyle = rgba(col, 0.5)
    ctx.lineWidth = 1.5 / sc
    path(r.x, r.y, r.w, r.h)
    ctx.fill()
    ctx.stroke()
    ctx.restore()
  }
  const p = areaPanel.value                  // превью ещё не созданной области
  if (p) {
    ctx.save()
    ctx.globalAlpha = 0.7
    ctx.fillStyle = rgba(areaColor.value, 0.10)
    ctx.strokeStyle = rgba(areaColor.value, 0.8)
    ctx.lineWidth = 1.2 / sc
    ctx.setLineDash([6 / sc, 4 / sc])
    path(p.x, p.y, p.w, p.h)
    ctx.fill()
    ctx.stroke()
    ctx.restore()
  }
}

// --- Файлы-ссылки на карточке -------------------------------------------------------
// Ярослав 03.10.26: в карточке хранится ТОЛЬКО ПУТЬ к файлу (сами файлы не копируются),
// а по клику на значок файл открывается стандартной программой системы.
const MAX_FILES = 5   // максимум ссылок на файлы в одной карточке (Ярослав 03.10.26)
// Виды значков ссылок — по типу файла (Ярослав 03.10.26: «добавь больше значков по видам файлов»).
// Всё, что не попало ни в один список, — обычный документ (лист с загнутым углом).
const AUDIO_EXT = ['mp3', 'wav', 'flac', 'ogg', 'm4a', 'aac', 'wma', 'opus', 'aiff', 'mid', 'midi']
const VIDEO_EXT = ['mp4', 'avi', 'mkv', 'mov', 'wmv', 'webm', 'm4v', 'mpg', 'mpeg', 'flv', '3gp', 'ts']
const IMAGE_EXT = ['png', 'jpg', 'jpeg', 'gif', 'webp', 'bmp', 'svg', 'tif', 'tiff', 'heic', 'heif', 'avif', 'ico', 'raw', 'psd', 'ai', 'eps']
const SHEET_EXT = ['xlsx', 'xls', 'xlsm', 'csv', 'tsv', 'ods', 'numbers']
const SLIDES_EXT = ['pptx', 'ppt', 'pps', 'pptm', 'odp', 'key']
const ARCHIVE_EXT = ['zip', 'rar', '7z', 'tar', 'gz', 'tgz', 'bz2', 'xz', 'zst', 'iso', 'cab', 'lzma']
const CODE_EXT = ['js', 'mjs', 'cjs', 'ts', 'tsx', 'jsx', 'py', 'pyw', 'java', 'c', 'h', 'cpp', 'hpp', 'cc', 'cs', 'go', 'rs', 'rb', 'php', 'pl', 'lua', 'swift', 'kt', 'scala', 'dart', 'html', 'htm', 'css', 'scss', 'less', 'json', 'xml', 'yml', 'yaml', 'toml', 'ini', 'sh', 'bash', 'sql', 'vue', 'svelte', 'ipynb', 'asm']
const APP_EXT = ['exe', 'msi', 'msix', 'appx', 'bat', 'cmd', 'com', 'ps1', 'vbs', 'apk', 'jar', 'dmg', 'deb', 'rpm', 'appimage']
function fileExt(p) {
  const s = String(p || '')
  const i = s.lastIndexOf('.')
  return i > 0 ? s.slice(i + 1).toLowerCase() : ''
}
// Вид значка по расширению: отсюда берётся и рисунок на карточке, и подпись в разговоре.
// Порядок проверок = приоритет; списки не пересекаются, поэтому порядок не важен.
function fileKind(p) {
  const e = fileExt(p)
  if (AUDIO_EXT.indexOf(e) >= 0) return 'audio'
  if (VIDEO_EXT.indexOf(e) >= 0) return 'video'
  if (IMAGE_EXT.indexOf(e) >= 0) return 'image'
  if (SHEET_EXT.indexOf(e) >= 0) return 'sheet'
  if (SLIDES_EXT.indexOf(e) >= 0) return 'slides'
  if (ARCHIVE_EXT.indexOf(e) >= 0) return 'archive'
  if (CODE_EXT.indexOf(e) >= 0) return 'code'
  if (APP_EXT.indexOf(e) >= 0) return 'app'
  return 'file'
}
function shortFileName(p) { return String(p || '').split(/[\\/]/).pop() || String(p || '') }

// Ссылки карточки: массив путей (не больше MAX_FILES). Прошлая версия держала одну ссылку
// в поле file — такое значение читаем как список из одного элемента.
function filesOf(n) {
  const a = n && Array.isArray(n.files) ? n.files.filter(Boolean) : []
  if (!a.length && n && n.file) a.push(n.file)
  return a.slice(0, MAX_FILES)
}

// Карточка, которой принадлежит эта ссылка (нужна, когда по ссылке-имени надо выбрать файл).
function nodeWithFile(path) {
  const p = String(path || '')
  for (const n of (graph && graph._nodes) || []) if (filesOf(n).indexOf(p) >= 0) return n
  return null
}

// Путь из данных перетаскивания. Chrome путь файла НЕ отдаёт (приватность); если система всё же
// положила file:///C:/... — берём его, и тогда перетаскивание прикладывает ссылку напрямую.
function localPathFromUri(s) {
  // Путь из данных перетаскивания. Chrome путь файла обычно НЕ отдаёт (приватность), но если
  // система его всё же положила — берём сразу, без поиска и диалога. Принимаем ОБЕ формы:
  // file:///G:/папка/файл.txt и обычный путь G:\папка\файл.txt (в такой форме его отдаёт
  // проводник Windows) — 05.10.26.
  const first = String(s || '').split('\n')[0].trim().replace(/^"(.*)"$/, '$1')
  if (!first) return ''
  const m = /^file:\/\/(.+)$/i.exec(first)
  let p = m ? decodeURIComponent(m[1]) : first
  p = p.replace(/^\/([A-Za-z]:)/, '$1')            // file:///C:/... → C:/...
  if (!/^[A-Za-z]:[\\/]/.test(p)) return ''        // только полный путь с буквой диска
  return p.replace(/\//g, '\\')
}

// Значок вложения: лист / нота / плёнка. Рисуем ЛИНИЯМИ, а не эмодзи: на мелком кегле (≈11px
// в нижней строке) эмодзи мутнеют, а в монохромных темах ещё и остаются цветными. Цвет —
// t.dueColor (как у даты): значок читается как служебная метка, а не как элемент статуса.
// Значок ссылки на карточке. Девять видов (просьба Ярослава 03.10.26): лист (обычный документ),
// картинка, таблица, архив, презентация, код, программа, нота, плёнка. Рисуем ЛИНИЯМИ, а не
// эмодзи: на кегле ≈8px эмодзи мутнеют, а в монохромных темах остаются цветными.
// --- Значки повторения на карточке-напоминании (12.10.26, kanban t_32eb0b33) -------------
// Утверждённый набор: «борд 2, вариант 11 + правки» — repeat-icons-final-11.html.
// Это ЗАЛИТОЙ скруглённый квадрат (viewBox 24×24, rect 3,3,18,18 rx 5.5) с «вырезками»
// цвета фона карточки: once — «1», daily — солнце (круг r=3 + 8 лучей), weekly — «7»,
// weekdays — портфель, monthly — луна-серп. Квадрат — чернильным цветом темы (в светлых
// темах t.titleColor тёмный, в тёмных — светлый), вырезки — тот же градиент, что и тело
// карточки, поэтому прорезь буквально «дышит» фоном. Рисуется по той же схеме, что и
// drawFileBadge (доли от стороны значка, одна система координат).
const REPEAT_ICON_MODES = ['once', 'daily', 'weekly', 'weekdays', 'monthly', 'yearly']
// Темы с полупрозрачным телом карточки (fillTop/fillBot с альфой ~0.3–0.8): вырезка значка
// повтора градиентом тела в них бледнеет (Ярослав 12.10.26: «1», «7» еле видны в Стекле,
// Сиянии, Космосе, Магме, Прессе, Кобальте). В этих темах вырезка — плотный акцент карточки.
const REP_CUT_SOLID = new Set(['a', 'k', 'o', 'q', 's', 'ab'])
function drawRepeatIcon(ctx, mode, cx, cy, s, ink, cut) {
  const x = cx - s / 2, y = cy - s / 2
  const X = (v) => x + s * v / 24
  const Y = (v) => y + s * v / 24
  ctx.save()
  // Ярослав 23.10.26: на СВЕТЛЫХ темах плашка инвертируется — светлый фон карточки и тёмный
  // значок (было наоборот: светлый значок на почти чёрном квадрате и смотрелось чужеродно).
  const inv = !!theme().light
  const bg = inv ? cut : ink      // фон плашки
  const fg = inv ? ink : cut      // сам значок
  // Квадрат-плашка: чернильный цвет темы (на светлых — фон карточки).
  ctx.fillStyle = bg
  roundRect(ctx, X(3), Y(3), s * 18 / 24, s * 18 / 24, s * 5.5 / 24)
  ctx.fill()
  // Всё рисуемое сверху — «вырезка» (цвет фона карточки), на светлых темах — чернила.
  ctx.fillStyle = fg
  ctx.strokeStyle = fg
  ctx.lineCap = 'round'
  ctx.lineJoin = 'round'
  if (mode === 'daily') {
    // Солнце: круг r=3 + 8 лучей (r+1.3..r+2.6, ширина 1.6, round caps) — как в эталоне.
    ctx.beginPath(); ctx.arc(cx, cy, s * 3 / 24, 0, Math.PI * 2); ctx.fill()
    ctx.lineWidth = s * 1.6 / 24
    ctx.beginPath()
    for (let a = 0; a < 360; a += 45) {
      const rad = a * Math.PI / 180
      ctx.moveTo(cx + (s * 4.3 / 24) * Math.cos(rad), cy + (s * 4.3 / 24) * Math.sin(rad))
      ctx.lineTo(cx + (s * 5.6 / 24) * Math.cos(rad), cy + (s * 5.6 / 24) * Math.sin(rad))
    }
    ctx.stroke()
  } else if (mode === 'weekdays') {
    // Портфель: ручка-дуга (w1.7), корпус rect(6.6,9.4,10.8,8.6) rx1.6 обводкой,
    // ремень — линия y=12.6 (w1.4), защёлка rect(11.1,11.9,1.8,1.6) — координаты эталона.
    ctx.lineWidth = s * 1.7 / 24
    ctx.beginPath()
    ctx.moveTo(X(9.6), Y(9.4)); ctx.lineTo(X(9.6), Y(7.9))
    ctx.arc(X(11.1), Y(7.9), s * 1.5 / 24, Math.PI, Math.PI * 1.5)
    ctx.arc(X(12.9), Y(7.9), s * 1.5 / 24, Math.PI * 1.5, Math.PI * 2)
    ctx.lineTo(X(14.4), Y(9.4))
    ctx.stroke()
    ctx.beginPath(); roundRect(ctx, X(6.6), Y(9.4), s * 10.8 / 24, s * 8.6 / 24, s * 1.6 / 24); ctx.stroke()
    ctx.lineWidth = s * 1.4 / 24
    ctx.beginPath(); ctx.moveTo(X(6.6), Y(12.6)); ctx.lineTo(X(17.4), Y(12.6)); ctx.stroke()
    ctx.beginPath(); roundRect(ctx, X(11.1), Y(11.9), s * 1.8 / 24, s * 1.6 / 24, s * 0.5 / 24); ctx.fill()
  } else if (mode === 'monthly') {
    // Луна: серп из эталона (path M21 12.79A9 9...), transform как в HTML:
    // translate(12 12) scale(.78) translate(-12 -12.5).
    if (!drawRepeatIcon._moon) drawRepeatIcon._moon = new Path2D('M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z')
    ctx.save()
    ctx.translate(cx, cy)
    ctx.scale(0.78 * s / 24, 0.78 * s / 24)
    ctx.translate(-12, -12.5)
    ctx.fill(drawRepeatIcon._moon)
    ctx.restore()
  } else if (mode === 'yearly') {
    // Подарок с лентой (выбран Ярославом 29.11.26): короб обводкой, лента крест-накрест,
    // бант — две ромбовидные петли. Координаты — в системе 24, как у остальных значков.
    // 29.11.26: глиф стоял ниже центра (верх 7.6, низ 19.0 при плашке 3..21 — отступы 4.6 и 2.0).
    // Ярослав попросил равные отступы сверху и снизу — поднимаем на 1.3: стало 6.3..17.7, по 3.3.
    ctx.save()
    ctx.translate(0, -s * 1.3 / 24)
    ctx.lineWidth = s * 1.5 / 24
    ctx.beginPath(); roundRect(ctx, X(5.4), Y(10.2), s * 13.2 / 24, s * 8.8 / 24, s * 1.2 / 24); ctx.stroke()
    ctx.lineWidth = s * 1.3 / 24
    ctx.beginPath(); ctx.moveTo(X(5.6), Y(12.2)); ctx.lineTo(X(18.4), Y(12.2)); ctx.stroke()
    ctx.beginPath(); ctx.moveTo(X(12), Y(10.4)); ctx.lineTo(X(12), Y(18.8)); ctx.stroke()
    ctx.lineWidth = s * 1.5 / 24
    ctx.beginPath()
    ctx.moveTo(X(12), Y(9.8)); ctx.lineTo(X(8.6), Y(7.6)); ctx.lineTo(X(8.6), Y(9.8)); ctx.closePath(); ctx.stroke()
    ctx.beginPath()
    ctx.moveTo(X(12), Y(9.8)); ctx.lineTo(X(15.4), Y(7.6)); ctx.lineTo(X(15.4), Y(9.8)); ctx.closePath(); ctx.stroke()
    ctx.restore()
  } else {
    // once — «1», weekly — «7»: Arial 800, базовая линия y=17.5 в системе 24 (как в эталоне).
    ctx.font = `800 ${Math.max(6, Math.round(s * 15 / 24))}px Arial`
    ctx.textAlign = 'center'
    ctx.textBaseline = 'alphabetic'
    ctx.fillText(mode === 'weekly' ? '7' : '1', cx, y + s * 17.5 / 24)
  }
  ctx.restore()
}

// Цвет значка ссылки — по ТИПУ файла (03.10.26, просьба Ярослава: «линии, но цвет по типу файла,
// в монотемах — серые»). Два набора: на светлой карточке нужен насыщенный тон, на тёмной — светлый,
// иначе значок сливается с фоном. В монотемах (Чёрно-Белая, Мрамор) остаётся прежний цвет темы.
const BADGE_TINT_LIGHT = {
  file: '#3f6ea8', image: '#c06f8f', sheet: '#2f8f6f', archive: '#a8811f', slides: '#b0604a',
  code: '#2f6f88', app: '#5f5f6b', audio: '#8351a8', video: '#c0564a',
}
const BADGE_TINT_DARK = {
  file: '#7ea8e0', image: '#e0a0bb', sheet: '#6dc9a6', archive: '#dfc06a', slides: '#e0937a',
  code: '#7fc4d8', app: '#b9bcc7', audio: '#bda0e0', video: '#e88f7d',
}
function badgeTint(t, kind) {
  // ВАЖНО: t здесь — стиль УЗЛА (theme().node), у него нет флагов light/mono.
  // Флаги живут на самой теме, поэтому читаем их через theme().
  const th = theme()
  if (th.mono) return t.dueColor
  return (th.light ? BADGE_TINT_LIGHT : BADGE_TINT_DARK)[kind] || t.dueColor
}

function drawFileBadge(ctx, kind, cx, cy, s, color) {
  const w = s * 0.82, h = s
  const x = cx - w / 2, y = cy - h / 2
  ctx.save()
  ctx.strokeStyle = color
  ctx.fillStyle = color
  ctx.lineWidth = Math.max(1, Math.round(s * 0.14 * 10) / 10)
  ctx.lineJoin = 'round'
  ctx.lineCap = 'round'
  // Короткие помощники: у всех значков одна система координат (доли w/h), иначе пропорции
  // разъезжаются при смене размера значка.
  const M = (px, py) => ctx.moveTo(x + w * px, y + h * py)
  const L = (px, py) => ctx.lineTo(x + w * px, y + h * py)
  const box = (px, py, pw, ph) => ctx.rect(x + w * px, y + h * py, w * pw, h * ph)
  const dot = (px, py, r) => { ctx.beginPath(); ctx.arc(x + w * px, y + h * py, Math.max(0.8, w * r), 0, Math.PI * 2); ctx.fill() }
  if (kind === 'audio') {
    ctx.beginPath(); ctx.moveTo(x + w * 0.72, y + h * 0.04); ctx.lineTo(x + w * 0.72, y + h * 0.72); ctx.stroke()
    ctx.beginPath(); ctx.moveTo(x + w * 0.72, y + h * 0.04)
    ctx.quadraticCurveTo(x + w, y + h * 0.14, x + w, y + h * 0.34); ctx.stroke()
    ctx.beginPath(); ctx.ellipse(x + w * 0.46, y + h * 0.76, w * 0.26, h * 0.2, -0.35, 0, Math.PI * 2); ctx.fill()
  } else if (kind === 'video') {
    // Видео: кадр с треугольником «играть» (03.10.26, выбор Ярослава — плёнка не нравилась).
    ctx.beginPath(); box(0.04, 0.14, 0.92, 0.72); ctx.stroke()
    ctx.beginPath(); M(0.41, 0.31); L(0.41, 0.69); L(0.72, 0.5); ctx.closePath(); ctx.fill()
  } else if (kind === 'image') {
    // Картинка: рамка, солнце и горы.
    ctx.beginPath(); box(0, 0.08, 1, 0.84); ctx.stroke()
    dot(0.27, 0.31, 0.1)
    ctx.beginPath(); M(0.12, 0.86); L(0.4, 0.5); L(0.6, 0.7); L(0.74, 0.58); L(0.9, 0.86); ctx.stroke()
  } else if (kind === 'sheet') {
    // Таблица: лист с таблицей внутри (03.10.26, выбор Ярослава — прежняя сетка не нравилась).
    // Уголок загнут, внутри — сетка 2x2: силуэт «лист» отличает значок от документа.
    ctx.beginPath()
    M(0.1, 0); L(0.68, 0); L(1, 0.3); L(1, 1); L(0.1, 1); ctx.closePath(); ctx.stroke()
    ctx.beginPath(); M(0.68, 0); L(0.68, 0.3); L(1, 0.3); ctx.stroke()
    ctx.beginPath(); box(0.24, 0.46, 0.6, 0.4)
    M(0.24, 0.62); L(0.84, 0.62); M(0.54, 0.46); L(0.54, 0.86)
    ctx.stroke()
  } else if (kind === 'archive') {
    // Архив: коробка с молнией по центру.
    ctx.beginPath(); box(0.08, 0.06, 0.84, 0.88); ctx.stroke()
    ctx.beginPath()
    for (let i = 0; i < 4; i++) { M(0.5, 0.16 + i * 0.2); L(0.5, 0.2 + i * 0.2) }
    ctx.stroke()
  } else if (kind === 'slides') {
    // Презентация: доска на стойке со столбиками.
    ctx.beginPath(); box(0.06, 0.06, 0.88, 0.6); ctx.stroke()
    ctx.beginPath(); M(0.5, 0.66); L(0.5, 0.84); M(0.3, 0.92); L(0.7, 0.92); ctx.stroke()
    ctx.beginPath()
    M(0.2, 0.56); L(0.2, 0.4); M(0.38, 0.56); L(0.38, 0.26); M(0.56, 0.56); L(0.56, 0.46)
    ctx.stroke()
  } else if (kind === 'code') {
    // Код: угловые скобки и косая черта.
    ctx.beginPath(); M(0.34, 0.26); L(0.12, 0.5); L(0.34, 0.74); ctx.stroke()
    ctx.beginPath(); M(0.66, 0.26); L(0.88, 0.5); L(0.66, 0.74); ctx.stroke()
    ctx.beginPath(); M(0.58, 0.18); L(0.42, 0.82); ctx.stroke()
  } else if (kind === 'app') {
    // Программа: окно с полосой заголовка и двумя кнопками.
    ctx.beginPath(); box(0.02, 0.12, 0.96, 0.76); ctx.stroke()
    ctx.beginPath(); M(0.02, 0.36); L(0.98, 0.36); ctx.stroke()
    dot(0.13, 0.24, 0.06); dot(0.28, 0.24, 0.06)
  } else {
    // Обычный документ: лист с загнутым углом и строками текста.
    const fold = h * 0.32
    ctx.beginPath()
    ctx.moveTo(x + w * 0.18, y); ctx.lineTo(x + w * 0.66, y); ctx.lineTo(x + w, y + fold)
    ctx.lineTo(x + w, y + h); ctx.lineTo(x + w * 0.18, y + h); ctx.closePath(); ctx.stroke()
    ctx.beginPath(); ctx.moveTo(x + w * 0.66, y); ctx.lineTo(x + w * 0.66, y + fold)
    ctx.lineTo(x + w, y + fold); ctx.stroke()
    ctx.beginPath()
    ctx.moveTo(x + w * 0.34, y + h * 0.58); ctx.lineTo(x + w * 0.84, y + h * 0.58)
    ctx.moveTo(x + w * 0.34, y + h * 0.78); ctx.lineTo(x + w * 0.72, y + h * 0.78); ctx.stroke()
  }
  ctx.restore()
}

// --- Рисунки: приём картинки (кнопка в инспекторе / Ctrl+V / перетаскивание на карточку) ---
async function attachImage(node, blob) {
  if (!node || !blob) return null
  const url = URL.createObjectURL(blob)
  try {
    const shr = await shrinkImage(url)
    if (!shr || !shr.blob) { flash('Не удалось прочитать картинку'); return null }
    const ref = await saveImageBlob(shr.blob)
    if (!ref) { flash('Не удалось сохранить картинку в папку приложения'); return null }
    // Пишем ЧЕРЕЗ reactive(): узел может быть «сырым» объектом LiteGraph, и присваивание
    // в него напрямую Vue не замечает — карточка перерисуется, а инспектор нет
    // (не появятся превью и кнопка «Убрать»). reactive() вернёт тот же прокси, что уже
    // отслеживает панель, если она открыта на этом узле.
    reactive(node).image = ref
    onNodeChange()
    return { w: shr.w, h: shr.h }   // пропорции рисунка — для карточки-рисунка (createImageCard)
  } finally { URL.revokeObjectURL(url) }
}

// Картинка, брошенная на ПУСТОЕ место холста: обычная карточка с рисунком-фоном и ПУСТЫМ
// заголовком (просьба Ярослава 07.10.26: «наименование задачи пустое»). Раньше на этом месте
// библиотека создавала чужую ноду «Image» — бросок перехвачен (liteCanvas.onDropItem в
// initCanvas), карточку делаем сами.
// Размер — ПО ПРОПОРЦИЯМ рисунка (просьба Ярослава 07.10.26: «создавалась по пропорциям этого
// рисунка»): так делала и прежняя нода библиотеки — высота = пропорция, ширина фиксированная
// (140, как была у той ноды). Центр остаётся в точке броска; дальше карточка тянется как любая.
// Ссылка на исходный файл после дропа картинки на пустое место (просьба Ярослава 29.11.26):
// карточка получает и фон, и ссылку на эту фотографию. Файл на диске не копируем — ищем его
// через /api/locate_file (по имени/размеру/дате). Не нашли — молча остаёмся с одним фоном:
// диалог выбора файла при дропе не открываем.
async function linkDroppedFileQuiet(node, f) {
  const n = node && toRaw(node)
  if (!n || !f) return false
  if (filesOf(n).length >= MAX_FILES) return false
  const name = String(f.name || '').trim()
  if (!name) return false
  try {
    const r = await fetch('/api/locate_file', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Plannertate-Client': '1' },
      body: JSON.stringify({ name, size: f.size || 0, mtime: (f.lastModified || 0) / 1000 }),
    })
    const j = await r.json().catch(() => ({}))
    if (j.status === 'ok' && j.path) return addFileLink(n, String(j.path))
  } catch (e) { /* нет ссылки — не страшно */ }
  return false
}

const IMG_CARD_W = 140
async function createImageCard(cx, cy, f) {
  const node = createNode(cx, cy)
  if (!node) return
  // Панель редактирования сразу НЕ открываем (просьба Ярослава 07.10.26): createNode выделяет
  // узел, а панель открывается на выделении — снимаем выделение до отрисовки.
  selectedNode.value = null
  node.title = ''
  // Затемнение фона у такой карточки ВЫКЛЮЧЕНО (просьба Ярослава 07.10.26): рисунок виден
  // как есть, без тёмной плёнки; в панели карточки это можно переключить как обычно.
  node.dimMode = 'off'
  const dims = await attachImage(node, f)
  if (!dims) return                                  // картинка не прочиталась — размер не трогаем
  const W = IMG_CARD_W
  const H = Math.max(28, Math.round(W * (dims.h / Math.max(1, dims.w))))   // 28 — минимум карточки
  node.pos = [cx - W / 2, cy - H / 2]
  node.size = [W, H]
  // Ссылка на исходную фотографию — только для новой карточки (дроп на пустое место).
  // На существующую карточку картинка кладётся просто фоном, без ссылки (Ярослав 29.11.26).
  await linkDroppedFileQuiet(node, f)
  onNodeChange()                                     // перерисовать; размер попадёт в автосохранение
}

// --- Видео на холсте: скриншот первого кадра (06.11.26) ---------------------------------------
// Ярослав: «перетаскиваю видео на холст — делается скриншот первого кадра, карточка с этим
// фото, и внизу приложено это видео». Кадр снимаем НА КЛИЕНТЕ (<video> + canvas): декодер у
// браузера уже есть, файл никуда не загружается. На СУЩЕСТВУЮЩУЮ карточку видео по-прежнему
// кладётся только ссылкой — фон в этом случае не трогаем (уточнение Ярослава 06.11.26).
function isVideoFile(f) {
  if (!f) return false
  if (f.type && f.type.indexOf('video/') === 0) return true
  return VIDEO_EXT.indexOf(fileExt(String(f.name || ''))) >= 0
}

// Первый кадр видео → JPEG-blob { blob, w, h } или null (формат браузеру не по силам).
function videoFirstFrame(file) {
  return new Promise((resolve) => {
    const url = URL.createObjectURL(file)
    const v = document.createElement('video')
    v.muted = true
    v.preload = 'auto'
    v.playsInline = true
    let done = false
    const finish = (res) => {
      if (done) return
      done = true
      try { v.removeAttribute('src'); v.load() } catch (e) {}
      URL.revokeObjectURL(url)
      resolve(res)
    }
    const shot = () => {
      try {
        if (!v.videoWidth || !v.videoHeight) { finish(null); return }
        const c = document.createElement('canvas')
        c.width = v.videoWidth
        c.height = v.videoHeight
        c.getContext('2d').drawImage(v, 0, 0)
        c.toBlob((b) => finish(b ? { blob: b, w: v.videoWidth, h: v.videoHeight } : null), 'image/jpeg', 0.85)
      } catch (e) { console.error(e); finish(null) }
    }
    v.onerror = () => finish(null)
    v.onloadeddata = () => {
      // Обычно кадр готов уже тут; если позиция успела уехать — вернёмся к началу, снимем на seeked.
      if (!v.videoWidth) return
      if (v.currentTime > 0.001) { try { v.currentTime = 0; return } catch (e) {} }
      shot()
    }
    v.onseeked = () => shot()
    setTimeout(() => { if (!done && v.videoWidth) shot(); else finish(null) }, 4000)   // страховка от «тихого» зависания
    v.src = url
  })
}

// Видео, брошенное на ПУСТОЕ место холста: карточка с фоном-скриншотом первого кадра и
// приложенным видео (просьба Ярослава 06.11.26). Кадр не снялся — всё равно создаём карточку:
// заголовок = имя файла, видео прикладываем, честно предупреждаем.
async function createVideoCard(cx, cy, f) {
  const node = createNode(cx, cy)
  if (!node) return
  // Панель редактирования сразу НЕ открываем — как у карточки-рисунка: снимаем выделение.
  selectedNode.value = null
  node.title = ''
  node.dimMode = 'off'
  const frame = await videoFirstFrame(f)
  const dims = (frame && frame.blob) ? await attachImage(node, frame.blob) : null
  if (dims && frame) {
    const W = IMG_CARD_W
    const H = Math.max(28, Math.round(W * (frame.h / Math.max(1, frame.w))))   // 28 — минимум карточки
    node.pos = [cx - W / 2, cy - H / 2]
    node.size = [W, H]
  } else {
    // Первый кадр браузер не декодировал — карточка-ссылка с именем файла, без фона.
    node.title = String(f.name || '').replace(/\.[^.]+$/, '').trim() || t('taskTitle')
    flash(t('videoFrameFail'))
  }
  // Видео прикладываем ссылкой на файл в системе — как и любой другой файл (locate_file по приметам).
  await attachDroppedFile(node, f)
  onNodeChange()                                     // перерисовать; размер попадёт в автосохранение
}

// --- Живое видео в карточке (06.11.26, просьба Ярослава) --------------------------------------
// Клик по карточке с видео-ссылкой включает/ставит паузу; кадры рисуются прямо В карточке на
// холсте (onDrawBackground), поэтому видео едет и зумится вместе с холстом. Играет ОДНО видео
// за раз; файл тянется потоком с /api/media (браузерный декодер сам буферизует и перематывает).
let videoNode = null        // карточка, на которой сейчас открыт плеер (в т.ч. на паузе)
let videoRAF = 0            // цикл перерисовки, пока видео играет

// Первая видео-ссылка карточки (по расширению); '' — видео нет (карточка ведёт себя как обычно).
function videoPathOf(n) {
  if (!n || (n.kind || 'task') !== 'task') return ''
  for (const p of filesOf(n)) if (VIDEO_EXT.indexOf(fileExt(p)) >= 0) return p
  return ''
}

// Гасит плеер карточки: пауза, отвязка src, остановка цикла перерисовки. Постер (кадр) остаётся.
function stopVideoOn(node) {
  const n = node && toRaw(node)
  if (!n || !n._videoEl) return
  const el = n._videoEl
  n._videoEl = null
  n._videoBusy = false
  try { el.pause() } catch (e) {}
  try { el.removeAttribute('src'); el.load() } catch (e) {}
  if (videoNode === n) videoNode = null
  if (videoRAF) { cancelAnimationFrame(videoRAF); videoRAF = 0 }
  if (liteCanvas) liteCanvas.setDirty(true, true)
}

// Полная остановка (подмена графа): на холсте видео больше ничего не играет.
function stopAnyVideo() {
  if (videoNode) stopVideoOn(videoNode)
  if (videoRAF) { cancelAnimationFrame(videoRAF); videoRAF = 0 }
}

// Перерисовывает холст кадр за кадром, пока видео играет (canvas сам себя не обновит).
function videoTick() {
  videoRAF = 0
  const n = videoNode
  if (!n || !n._videoEl) return
  if (liteCanvas) liteCanvas.setDirty(true, true)
  if (!n._videoEl.paused && !n._videoEl.ended) videoRAF = requestAnimationFrame(videoTick)
}

// Открывает поток файла и создаёт <video> БЕЗ запуска (нужно для перемотки до первого play).
// Возвращает элемент или null. Одно видео за раз: чужой играющий плеер гасим.
async function createVideoEl(n) {
  if (n._videoEl) return n._videoEl
  if (n._videoBusy) return null
  const path = videoPathOf(n)
  if (!path) return null
  if (videoNode && videoNode !== n) stopVideoOn(videoNode)   // одно видео за раз
  n._videoBusy = true
  let url = ''
  try {
    const r = await fetch('/api/media/open', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Plannertate-Client': '1' },
      body: JSON.stringify({ path }),
    })
    const j = await r.json().catch(() => ({}))
    url = j && j.status === 'ok' ? String(j.url || '') : ''
  } catch (e) {}
  n._videoBusy = false
  if (!url) { flash(t('videoPlayFail')); return null }
  const el = document.createElement('video')
  el.muted = false
  el.playsInline = true
  el.preload = 'auto'
  el.src = url
  n._videoEl = el
  videoNode = n
  el.onended = () => stopVideoOn(n)                        // досмотрели — снова постер
  el.onerror = () => { stopVideoOn(n); flash(t('videoPlayFail')) }
  // Метаданные пришли — досылаем отложенную перемотку (клик по полосе до открытия потока).
  el.addEventListener('loadedmetadata', () => {
    if (n._videoEl === el && n._seekRatio != null && isFinite(el.duration) && el.duration > 0) {
      try { el.currentTime = n._seekRatio * el.duration } catch (e) {}
      if (liteCanvas) liteCanvas.setDirty(true, true)
    }
  })
  return el
}

// Клик по карточке: нет плеера — включаем; играет — пауза; на паузе — продолжаем с того же места.
async function toggleVideoOn(node) {
  const n = node && toRaw(node)
  if (!n || n._videoBusy) return
  if (!videoPathOf(n)) return
  const v = n._videoEl
  if (v) {
    if (v.paused) {
      try { await v.play() } catch (e) { stopVideoOn(n); flash(t('videoPlayFail')) }
    } else {
      v.pause()
    }
    if (liteCanvas) liteCanvas.setDirty(true, true)
    if (!videoRAF && n._videoEl && !n._videoEl.paused) videoTick()
    return
  }
  const el = await createVideoEl(n)
  if (!el) return
  try { await el.play() } catch (e) { stopVideoOn(n); flash(t('videoPlayFail')); return }
  if (!videoRAF) videoTick()
  if (liteCanvas) liteCanvas.setDirty(true, true)
}

// --- Полоса перемотки видео в карточке (Ярослав 08.11.26) ------------------------------------
// Полоса видна вместе со значком ▶ только в ближнем плане (onDrawForeground). Мишень записывает
// сама отрисовка (node._seekBar); клик/драг по ней ведёт позицию, play/pause при этом не трогаем.
function seekBarNodeAt(gx, gy) {
  if (!graph) return null
  for (const n of (graph._nodes || [])) {
    const b = n._seekBar
    if (!b) continue
    const lx = gx - n.pos[0], ly = gy - n.pos[1]
    if (lx >= b.x && lx <= b.x + b.w && ly >= b.y && ly <= b.y + b.h) return n
  }
  return null
}

// Перемотать к доле полосы: сразу двигаем currentTime; нет потока — доля запомнится и применится,
// когда придут метаданные (createVideoEl). Кадр перерисует ближайший setDirty.
function seekVideoAt(n, localX) {
  const b = n && n._seekBar
  if (!b) return
  const r = Math.max(0, Math.min(1, (localX - b.x) / b.w))
  n._seekRatio = r
  const v = n._videoEl
  if (v && isFinite(v.duration) && v.duration > 0) {
    try { v.currentTime = r * v.duration } catch (e) {}
  }
  if (liteCanvas) liteCanvas.setDirty(true, true)
}

// Начало перемотки: запоминаем жест и открываем поток БЕЗ запуска — видео встанет кадром.
function videoSeekStart(node, canvas, localX) {
  const n = node && toRaw(node)
  if (!n || !n._seekBar) return
  n._seekDrag = true
  if (canvas) { canvas._ptClick = null; canvas._ptSeek = { id: n.id } }
  seekVideoAt(n, localX)
  const p = n._videoEl ? null : createVideoEl(n)   // поток откроется на паузе
  if (p && p.catch) p.catch(() => {})
}

// Конец жеста перемотки (кнопку/палец отпустили или жест сорвался).
function finishSeek(canvas) {
  const c = canvas || liteCanvas
  if (!c || !c._ptSeek) return
  const n = graph && graph.getNodeById(c._ptSeek.id)
  c._ptSeek = null
  if (n) n._seekDrag = false
}

// --- Ссылка на файл: приложить (нативный диалог) и открыть -------------------
// Путь выбранного файла знает только СЕРВЕР — он работает на этом же компьютере, а браузер
// путь не отдаёт (приватность). Поэтому выбор идёт через /api/pick_file (диалог Windows).
// Добавить ссылку в карточку (список, не больше MAX_FILES). true — добавили (или уже была).
function addFileLink(node, path) {
  const n = node && toRaw(node)
  const p = String(path || '').trim()
  if (!n || !p) return false
  const cur = filesOf(n).slice()
  if (cur.indexOf(p) >= 0) { reactive(n).files = cur; return true }    // такая ссылка уже есть
  if (cur.length >= MAX_FILES) { flash(t('fileLimit')); return false }
  cur.push(p)
  reactive(n).files = cur
  onNodeChange()
  return true
}

async function pickFileLink(node, initialName = '') {
  const n = node && toRaw(node)
  if (!n) return
  if (filesOf(n).length >= MAX_FILES) { flash(t('fileLimit')); return }
  try {
    const r = await fetch('/api/pick_file', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Plannertate-Client': '1' },
      body: JSON.stringify({ name: initialName || '' }),
    })
    const j = await r.json().catch(() => ({}))
    if (j.status === 'cancel') return                       // закрыл диалог — ничего не делаем
    if (j.status !== 'ok' || !j.path) { flash(j.error || t('filePickFail')); return }
    addFileLink(n, j.path)
  } catch (e) { console.error(e); flash(t('filePickFail')) }
}

// Бросок файла на карточку. Путь браузер не отдаёт (защита Chrome), но отдаёт приметы файла:
// имя, размер и время изменения. Сервер по трём приметам сам находит файл (/api/locate_file)
// — в ссылку пишется ПОЛНЫЙ путь, без диалогов и ручных действий (просьба Ярослава 06.10.26:
// «Я не должен совершать каких-либо дополнительных действий — автоматически»). Не нашлось —
// прежний диалог выбора с подставленным именем (последний шанс); отмена — ссылка не добавляется.
async function attachDroppedFile(node, f) {
  const n = node && toRaw(node)
  if (!n || !f) return
  if (filesOf(n).length >= MAX_FILES) { flash(t('fileLimit')); return }
  const name = String(f.name || '').trim()
  if (!name) return
  try {
    const r = await fetch('/api/locate_file', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Plannertate-Client': '1' },
      body: JSON.stringify({ name, size: f.size || 0, mtime: (f.lastModified || 0) / 1000 }),
    })
    const j = await r.json().catch(() => ({}))
    if (j.status === 'ok' && j.path) { addFileLink(n, String(j.path)); return }
  } catch (e) { /* не вышло — ниже диалог */ }
  pickFileLink(n, name)
}

// Поддержка автора. На компьютере логотип открывает «О приложении» (24.11.26).
// Кнопка поддержки и прежний сценарий телефона остаются без изменений.
// человек выбирает оценку, а внизу панели видно сумму. Сумму DonationAlerts из ссылки НЕ принимает
// (проверено 03.10.26: ни ?amount, ни ?sum, ни /nick/250 — страница всегда показывает свои 10 ₽),
// поэтому сумма показывается в панели, а страница открывается как есть.
// После «Оплатить» флаг уходит на сервер (license.json) — кнопка больше не показывается никогда,
// в том числе после перезапуска сервера.
const DONATE_URL = 'https://www.donationalerts.com/r/yaroslav_khmelev'
const showLicense = ref(false)
const showAbout = ref(false)
// На телефоне прежнее действие не меняем: эта доработка — только для компьютера.
function openAppInfo() {
  if (IS_PHONE) { openDonate(); return }
  showAbout.value = true
}

// Плашка «доступно обновление» (29.11.26, просьба Ярослава). При запуске приложение само
// спрашивает GitHub; если версия новее — внизу окна появляется полоса с кнопкой «Обновить»
// (открывает «О приложении»), крестиком (скрыть до следующего запуска) и отметкой
// «больше не напоминать об этом обновлении» (запоминается на сервере для этой версии).
const updateBanner = ref(null)
const updateBannerHidden = ref(false)
const updateBannerBusy = ref(false)
let updateBannerTimer = null
function bannerText() {
  const data = updateBanner.value || {}
  const ver = data.latest_version || ''
  if (data.state === 'ready') return t('updBannerReady').replace('{v}', ver)
  return t('updBannerText').replace('{v}', ver)
}
function bannerSize() {
  const size = (updateBanner.value && updateBanner.value.download_size) || 0
  return size ? Math.max(1, Math.round(size / 1048576)) + ' МБ' : ''
}
async function updateBannerFetch(check, muteVersion) {
  // Тело POST сервер обновления не принимает (защита от подмены) — версия идёт в путь.
  const path = muteVersion ? '/api/updates/banner/mute/' + encodeURIComponent(muteVersion)
                            : (check ? '/api/updates/banner/check' : '/api/updates/banner')
  const post = Boolean(check || muteVersion)
  const r = await fetch(path, {
    method: post ? 'POST' : 'GET', cache: 'no-store',
    ...(post ? { headers: { 'X-Plannertate-Client': '1' } } : {})
  })
  if (!r.ok) throw new Error('banner_error')
  return r.json()
}
async function checkUpdateBanner() {
  if (IS_PHONE || readOnly.value) return
  try {
    const data = await updateBannerFetch(true)
    if (data && data.show_banner) updateBanner.value = data
  } catch (e) { /* молча: нет сети или проверка занята — попробуем в следующий запуск */ }
}
function openUpdatesFromBanner() {
  updateBannerHidden.value = true
  showAbout.value = true
}
async function muteUpdateBanner() {
  const ver = updateBanner.value && updateBanner.value.latest_version
  if (!ver || updateBannerBusy.value) return
  updateBannerBusy.value = true
  try {
    await updateBannerFetch(false, ver)
    updateBannerHidden.value = true
  } catch (e) { /* не смогли сохранить — оставляем плашку, попробуем позже */ }
  finally { updateBannerBusy.value = false }
}
async function prepareDesktopUpdate() {
  if (readOnly.value) return true
  // Обычные saveGraph по-прежнему возвращают результат своего запроса. Только обновление
  // ждёт всю цепочку pendingSave и сверяет снимок: правка могла ещё не попасть в автосохранение.
  const until = Date.now() + 15000
  while (Date.now() < until) {
    if (!saveDrain) saveGraph(true)
    const drain = saveDrain
    if (!drain) return false
    let timer
    let result
    try {
      result = await Promise.race([drain.promise, new Promise(resolve => {
        timer = setTimeout(() => resolve(null), Math.max(0, until - Date.now()))
      })])
    } finally { clearTimeout(timer) }
    if (!result?.saved) return false
    if (!saveDrain && !pendingSave && graphSnapshot() === result.snapshot) return true
  }
  return false
}

// --- Установка приложения на телефон (03.10.26, просьба Ярослава) ---------------------------
// При первом запуске (файла ключа ещё не было) предлагаем поставить приложение на телефон;
// «Позже» запоминается на компьютере, а кнопка внизу боковой панели остаётся навсегда.
const phoneState = ref(null)
const showPhone = ref(false)
const showPhoneAsk = ref(false)
const installDevice = ref('phone')     // 'phone' | 'tablet' — какая панель установки открыта
function openInstall(dev) { installDevice.value = dev === 'tablet' ? 'tablet' : 'phone'; showPhone.value = true }

// --- «Установить MCP на Hermes» (06.10.26, просьба Ярослава) ---------------------------------
// Приложение не ставит MCP само: кнопка показывает готовое сообщение с путями к файлам —
// его копируют и отправляют Hermes, и тот всё устанавливает своим ходом.
const showMcp = ref(false)
const mcpInfo = ref(null)
async function openMcpPanel() {
  showMcp.value = true
  mcpInfo.value = null
  openCodexInfo()
  try {
    const r = await fetch('/api/mcp/info')
    mcpInfo.value = await r.json()
  } catch (e) {
    mcpInfo.value = { installed: false, text: '', error: true }
  }
}
// --- «Установить MCP на Codex» (23.11.26, просьба Ярослава) ----------------------------------
// В отличие от Hermes, здесь приложение ставит сервер САМО: зовёт `codex mcp add` и пишет
// блок в ~/.codex/config.toml, затем показывает результат.
const codexInfo = ref(null)
const codexBusy = ref(false)
const showMcpCodex = ref(false)
async function openMcpCodexPanel() {
  showMcpCodex.value = true
  openCodexInfo()
}
async function openCodexInfo() {
  codexInfo.value = null
  try {
    const r = await fetch('/api/mcp/codex')
    codexInfo.value = await r.json()
  } catch (e) {
    codexInfo.value = { available: false, installed: false, error: true }
  }
}
async function installCodexMcp() {
  if (codexBusy.value) return
  codexBusy.value = true
  try {
    const r = await fetch('/api/mcp/codex', { method: 'POST' })
    const j = await r.json()
    codexInfo.value = j
    flash(j.ok ? t('mcpCodexDone') : t('mcpCodexFail') + ' ' + (j.detail || ''))
  } catch (e) {
    flash(t('mcpCodexFail'))
  } finally {
    codexBusy.value = false
  }
}
async function copyMcpText() {
  const s = mcpInfo.value && mcpInfo.value.text
  if (!s) return
  let ok = false
  try { await navigator.clipboard.writeText(s); ok = true } catch (e) { ok = false }
  if (!ok) {
    try {
      const ta = document.createElement('textarea')
      ta.value = s
      ta.style.position = 'fixed'
      ta.style.opacity = '0'
      document.body.appendChild(ta)
      ta.select()
      ok = document.execCommand('copy')
      ta.remove()
    } catch (e) { ok = false }
  }
  flash(ok ? t('mcpCopied') : t('mcpCopyFail'))
}
// Восстановление из копии (04.10.26, просьба Ярослава): кнопка-значок рядом с «создать копию».
// Сервер сначала сохраняет текущий граф отдельной копией, потом подменяет файл; после успеха
// перезагружаем страницу, иначе браузер (он держит граф в памяти) затрёт восстановленное.
const showRestore = ref(false)
async function doRestore(file) {
  try {
    const r = await fetch('/api/restore', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Plannertate-Client': '1' },
      body: JSON.stringify({ file }),
    })
    const j = await r.json().catch(() => ({}))
    if (r.ok && j && j.status === 'ok') {
      showRestore.value = false
      flash(t('restoreDone'))
      setTimeout(() => location.reload(), 1200)
    } else flash(t('restoreFail'))
  } catch (e) { flash(t('restoreFail')) }
}

// Резервная копия графа: кнопка-значок рядом со «Свернуть» (просьба Ярослава 04.10.26).
async function makeBackup() {
  try {
    const r = await fetch('/api/backup', { method: 'POST', headers: { 'X-Plannertate-Client': '1' } })
    const j = await r.json().catch(() => ({}))
    if (r.ok && j && j.status === 'ok') flash(t('backupDone') + (j.file ? ' · ' + j.file : ''))
    else flash(t('backupFail'))
  } catch (e) { flash(t('backupFail')) }
}

async function loadPhoneState() {
  try {
    const r = await fetch('/api/phone/state')
    if (!r.ok) return
    phoneState.value = await r.json()
    if (phoneState.value.firstRun && !phoneState.value.promptSeen) showPhoneAsk.value = true
  } catch (e) { console.error(e) }
}

async function phoneAskLater() {
  showPhoneAsk.value = false
  if (phoneState.value) phoneState.value.promptSeen = true
  try { await fetch('/api/phone/prompt_seen', { method: 'POST' }) } catch (e) { /* окно уже закрыто */ }
}

function phoneAskYes() {
  showPhone.value = true
  phoneAskLater()      // окно показано — при следующем запуске не всплывает
}
// null — состояние ЕЩЁ НЕ спросили у сервера: до ответа кнопку не показываем.
// Иначе у тех, кто уже оплатил, она мелькает при каждой перезагрузке страницы (Ярослав, 03.10.26).
const licenseDone = ref(null)

async function loadLicense() {
  try {
    const r = await fetch('/api/license')
    const j = await r.json().catch(() => ({}))
    licenseDone.value = !!j.done
  } catch (e) { console.error(e) }
}

// Ссылку открывает сервер: окно приложения может быть без вкладок, а система откроет браузер.
async function openUrl(url) {
  try {
    const r = await fetch('/api/open_url', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Plannertate-Client': '1' },
      body: JSON.stringify({ url }),
    })
    const j = await r.json().catch(() => ({}))
    if (j.status !== 'ok') { flash(j.error || t('licOpenFail')); return false }
    return true
  } catch (e) { console.error(e); flash(t('licOpenFail')); return false }
}

function openDonate() { openUrl(DONATE_URL) }   // клик по логотипу программы

async function onLicensePay(row) {
  showLicense.value = false
  try {
    await fetch('/api/license_done', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Plannertate-Client': '1' },
      body: JSON.stringify({ amount: row && row.rub, usd: row && row.usd, text: row && row.text, currency: 'RUB' }),
    })
  } catch (e) { console.error(e) }
  licenseDone.value = true
  await openUrl(DONATE_URL)
  flash(t('licThanks'))
}

// имя → путь в списке ссылок карточки: в следующий раз файл откроется сразу (06.10.26).
function replaceFileInNode(n, name, p) {
  const cur = filesOf(n).slice()
  const i = cur.indexOf(name)
  if (i < 0) return
  if (cur.indexOf(p) >= 0) cur.splice(i, 1)
  else cur[i] = p
  reactive(n).files = cur
  onNodeChange()
}

// Ссылка-ИМЯ осталась только у СТАРЫХ карточек (новые ссылки сразу получают полный путь — см.
// attachDroppedFile). Клик по такому имени просит указать файл (диалог откроется с этим
// именем), заменяет имя на выбранный полный путь и открывает файл сразу.
async function resolveFileLink(n, name) {
  const target = shortFileName(name)
  try {
    const r = await fetch('/api/pick_file', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Plannertate-Client': '1' },
      body: JSON.stringify({ name: target }),
    })
    const j = await r.json().catch(() => ({}))
    if (j.status === 'cancel') return                       // закрыл диалог — ничего не делаем
    if (j.status !== 'ok' || !j.path) { flash(j.error || t('filePickFail')); return }
    const p = String(j.path)
    replaceFileInNode(n, name, p)
    await openFileLink(p, n)
  } catch (e) { console.error(e); flash(t('filePickFail')) }
}

// Клик по значку на карточке (и по ссылке в панели) — открыть файл стандартной программой.
async function openFileLink(path, node = null) {
  const p = String(path || '')
  if (!p) return
  // Ссылка-ИМЯ (так приходит перетаскивание: браузер путь не отдаёт — решение Ярослава 05.10.26).
  // Клик по ней уточняет путь (диалог откроется с этим именем) и открывает файл — resolveFileLink.
  if (!/^[A-Za-z]:[\\/]/.test(p) && !p.startsWith('\\\\') && !p.startsWith('/')) {
    const n = node || nodeWithFile(p)
    if (!n) { flash(t('fileOpenFail')); return }
    await resolveFileLink(n, p)
    return
  }
  try {
    const r = await fetch('/api/open_file', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Plannertate-Client': '1' },
      body: JSON.stringify({ path: p }),
    })
    const j = await r.json().catch(() => ({}))
    if (j.status !== 'ok') flash(j.error || t('fileOpenFail'))
  } catch (e) { console.error(e); flash(t('fileOpenFail')) }
}

// Ctrl+V: картинка из буфера уходит в открытую карточку.
// В текстовом поле пропускаем вставку только если в буфере есть ещё и обычный текст.
function onPaste(ev) {
  if (!IS_PHONE && showAbout.value) return
  // Карточка — как в deleteSelected: сначала Vue-реф (после ПКМ/панели), затем выделение самого
  // холста (после обычного ЛКМ: LiteGraph хранит выделенное в liteCanvas.selected_nodes, а реф
  // при ЛКМ не обновляется — только сбрасывается на пустом выделении).
  const node = (selectedNode.value && toRaw(selectedNode.value))
    || Object.values((liteCanvas && liteCanvas.selected_nodes) || {})[0]
  if (!node) return
  const t = ev.target
  const inField = !!(t && t.matches && t.matches('input,textarea'))
  const items = Array.prototype.slice.call((ev.clipboardData && ev.clipboardData.items) || [])
  const img = items.find((it) => it.kind === 'file' && it.type && it.type.indexOf('image/') === 0)
  if (!img) {
    // Картинки нет — может, в буфере АДРЕС файла (скопирован из адресной строки браузера:
    // file:///C:/…, или путь вида C:\…)? Тогда Ctrl+V при выделенной карточке записывает его
    // в ссылку (просьба Ярослава 06.10.26: «скопировать адрес файла и записать его в этот
    // значок»). В текстовом поле не мешаем обычной вставке текста.
    if (inField) return
    const txt = (ev.clipboardData && ev.clipboardData.getData('text/plain')) || ''
    const p = localPathFromUri(txt)
    if (!p) return
    if ((node.kind || 'task') === 'notify') { flash(t('fileNoReminder')); return }
    ev.preventDefault()
    addFileLink(node, p)
    return
  }
  const hasText = items.some((it) => it.kind === 'string' && it.type === 'text/plain')
  if (inField && hasText) return
  const f = img.getAsFile()
  if (!f) return
  ev.preventDefault()
  attachImage(node, f)
}

// Перетаскивание картинки на карточку: смотрим, над какой нодой бросили.
function onDragOver(ev) {
  const types = ev.dataTransfer && ev.dataTransfer.types
  if (types && Array.prototype.indexOf.call(types, 'Files') !== -1) ev.preventDefault()
}
function onCanvasDrop(ev) {
  const dt = ev.dataTransfer
  const f = dt && dt.files && dt.files[0]
  if (!f) {
    // Файла в данных нет — возможно, перетащили АДРЕС (ссылку) из адресной строки браузера
    // (file:///C:/…). Тогда путь записывается в ссылку карточки (06.10.26). Панели устройств
    // адрес не принимают — им бросают файлы.
    const txt = dt ? ((dt.getData && (dt.getData('text/uri-list') || dt.getData('text/plain'))) || '') : ''
    const p = localPathFromUri(txt)
    if (!p) return
    ev.preventDefault()
    const [gx0, gy0] = screenToGraph(ev.clientX, ev.clientY)
    const node0 = graph.getNodeOnPos(gx0, gy0)
    if (!node0 || (node0.kind || 'task') === 'device') return
    if (node0.kind === 'notify') { flash(t('fileNoReminder')); return }
    addFileLink(node0, p)
    return
  }
  // Гасим drop ВСЕГДА, для любого файла: иначе браузер уходит со страницы и открывает файл сам
  // (это был реальный баг — 03.10.26).
  ev.preventDefault()
  const [gx, gy] = screenToGraph(ev.clientX, ev.clientY)
  const node = graph.getNodeOnPos(gx, gy)
  if (!node) {
    // Пустое место холста: КАРТИНКА → своя карточка с рисунком-фоном и пустым заголовком
    // (просьба Ярослава 07.10.26); остальные файлы, включая музыку, — просто ничего.
    // Раньше здесь библиотека рисовала свои ноды «Image»/«Source» — бросок перехвачен.
    // ВИДЕО (06.11.26): карточка со скриншотом первого кадра, видео прикладывается ссылкой снизу.
    // На СУЩЕСТВУЮЩУЮ карточку видео по-прежнему кладётся только ссылкой — фон не трогаем.
    if (f.type && f.type.indexOf('image/') === 0) createImageCard(gx, gy, f)
    else if (isVideoFile(f)) createVideoCard(gx, gy, f)
    return
  }
  // Панель устройства: ЛЮБОЙ файл, брошенный на плитку, уезжает на устройство (06.10.26).
  // «Дом» (Ярослав 09.10.26): КАРТИНКА, брошенная на него, становится ФОНОМ плитки —
  // домик-глиф при этом перестаёт быть виден. Прочие файлы «Дом» не принимает.
  if ((node.kind || 'task') === 'device') {
    const dev = toRaw(node).device
    if (dev === 'home') {
      if (f.type && f.type.indexOf('image/') === 0) attachImage(node, f)
      else flash(t('deviceHomeImageOnly'))
      return
    }
    sendFilesToDevice(node, dt.files); return
  }
  if (f.type && f.type.indexOf('image/') === 0) { attachImage(node, f); return }
  // У напоминания нижнюю строку целиком занимает подпись повторения — значку там нет места,
  // и ссылка была бы невидимой и некликабельной. Говорим прямо, а не делаем вид.
  if (node.kind === 'notify') { flash(t('fileNoReminder')); return }
  // Не картинка — прикладываем как ССЫЛКУ на файл (файл на диске остаётся на месте).
  // Адрес берём из данных перетаскивания; если адреса нет — сразу откроется диалог выбора
  // файла, и в ссылку попадёт ПОЛНЫЙ путь (просьба Ярослава 06.10.26).
  const uri = (dt.getData && (dt.getData('text/uri-list') || dt.getData('text/plain'))) || ''
  const local = localPathFromUri(uri)
  if (local) { addFileLink(node, local); return }
  attachDroppedFile(node, f)
}

// Файл, брошенный на панель устройства: копируем его на сервер в очередь устройства
// (папка device_files/<phone|tablet> рядом с graph.json). Устройство заберёт файл при
// ближайшей синхронизации — приём добавим в приложение телефона отдельным шагом
// (просьба Ярослава 06.10.26: «перетаскиваешь любой файл — он начинает копироваться»).
async function sendFilesToDevice(node, files) {
  if (readOnly.value) { roBlocked(); return }
  const dev = toRaw(node).device === 'tablet' ? 'tablet' : 'phone'
  const list = Array.prototype.slice.call(files || [])
  if (!list.length) return
  let ok = 0
  for (const f of list) {
    try {
      const fd = new FormData()
      fd.append('file', f, f.name || 'file')
      const r = await fetch('/api/device/file?device=' + dev, {
        method: 'POST', body: fd, headers: { 'X-Plannertate-Client': '1' },
      })
      const j = await r.json().catch(() => null)
      if (j && j.status === 'ok') ok++
    } catch (e) { /* неудача — посчитаем ниже */ }
  }
  const devName = t(dev === 'tablet' ? 'deviceTablet' : 'devicePhone')
  if (ok) flash(t('deviceFileOk').replace('{dev}', devName) + (ok > 1 ? ' ×' + ok : ''))
  else flash(t('deviceFileFail'))
}

// Правый клик по карточке: выделить её и открыть inspector с автофокусом на задачу.
// Ярослав 22.10.26: панель больше не открывается из этого события — браузер шлёт contextmenu
// сразу при нажатии правой кнопки, и при протяжке рамки выделения панель выпрыгивал из-под
// рамки. Обработчик только глушит системное меню; панель открывается на отпускании кнопки
// (обёртка processMouseUp → openCanvasMenu).
// Правый клик: карточки и панели нарисованы/разложены поверх canvas, поэтому системное меню
// глушим для ВСЕЙ поверхности приложения (Ярослав 23.10.26: «по карточке вылезает меню
// Перезагрузить/Печать — этого быть не должно»), а не только когда target === canvas:
// раньше клик по оверлею (панель карточки, меню области) не гасил меню браузера.
// В полях ввода системное меню оставляем — там нужны «Вставить»/«Копировать».
function onContextMenu(ev) {
  const el = ev.target
  if (el && el.closest && el.closest('input,textarea,select,[contenteditable="true"]')) return
  if (!el || !el.closest || !el.closest('.app')) return
  ev.preventDefault()
  ev.stopPropagation()
  if (ptRmbUp) ptRmbUp = false                   // клик уже разобран на отпускании — не дублируем
}

function openCanvasMenu(ev) {
  const [gx, gy] = screenToGraph(ev.clientX, ev.clientY)   // screenToGraph уже вычитает rect.left
  let found = null
  try {
    found = graph.getNodeOnPos(gx, gy)   // LiteGraph hit-test over _nodes (top-most wins)
  } catch (e) {}
  if (!found) {
    homeMenu.value = null
    // Ярослав 22.10.26: правый клик по цветной области — панель «сменить цвет / удалить».
    const hit = readOnly.value ? null : ptAreaHit(gx, gy)
    if (hit) {
      areaPanel.value = null
      // Ярослав 23.10.26: панель «цвет / удалить» появляется в точке клика (с поправкой,
      // чтобы не вылезала за край окна).
      areaEdit.value = {
        r: hit.r,
        color: hit.r.color || '#3f7fd6',
        ...ptMenuPos(ev.clientX, ev.clientY, 172, 140),
      }
      if (liteCanvas) liteCanvas.setDirty(true, true)
    } else areaEdit.value = null
    return
  }
  // Панель устройства: панель карточки для неё не открываем — системной плитке править нечего.
  if ((found.kind || 'task') === 'device') {
    ev.preventDefault(); ev.stopPropagation()
    // «Дом» (Ярослав 09.10.26): правый клик — маленькое меню «Добавить фон» / «Убрать фон».
    if (toRaw(found).device === 'home' && !readOnly.value) {
      homeMenu.value = { node: toRaw(found), x: ev.clientX, y: ev.clientY }
      nextTick(() => clampHomeMenu())
    } else if (NEW_DEVICE_RE.test(String(toRaw(found).device)) && !readOnly.value) {
      // Своё устройство (29.11.26): правый клик — переименовать или удалить.
      devicePanel.value = { node: toRaw(found), x: ev.clientX, y: ev.clientY }
      devicePanelName.value = String(toRaw(found).deviceName || '')
      nextTick(() => clampDevicePanel())
    } else homeMenu.value = null
    return
  }
  homeMenu.value = null
  devicePanel.value = null
  ev.preventDefault()
  ev.stopPropagation()   // не даём LiteGraph-обработчику очистить выделение после правого клика
  liteCanvas.selectNode(found)
  selectedNode.value = toRaw(found)
  inspectorPos.value = { x: ev.clientX, y: ev.clientY }
  nextTick(() => {
    clampInspector(ev.clientX, ev.clientY)   // панель подросла (поле рисунка) — прижимаем к экрану по реальному размеру
    // Автофокус на «Задачу» нужен только для правки. В режиме просмотра (сохранённая копия
    // на телефоне/планшете) НЕ фокусируем: иначе сфокусированное поле можно набирать, и
    // блокировка кликов не помогает — «остальные неактивны, а название правится» (Ярослав 04.10.26).
    if (readOnly.value) return
    const inp = document.getElementById('insp-' + found.id)
    // Выделяем текст целиком (Ярослав 15.10.26): открыл карточку правым кликом — и сразу
    // печатаешь своё название вместо старого, без Ctrl+A.
    if (inp) { inp.focus(); inp.select() }
  })
}

// Панель должна быть целиком на экране: меряем её фактический размер и поджимаем позицию.
function clampInspector(cx, cy) {
  const el = document.querySelector('.inspector')
  if (!el) return
  const r = el.getBoundingClientRect()
  const x = Math.min(Math.max(4, cx), Math.max(4, window.innerWidth - r.width - 4))
  const y = Math.min(Math.max(4, cy), Math.max(4, window.innerHeight - r.height - 4))
  if (x !== inspectorPos.value.x || y !== inspectorPos.value.y) inspectorPos.value = { x, y }
}

// --- Меню «Дома» по правому клику (Ярослав 09.10.26) ------------------------------------
// Две кнопки: «Добавить фон» (диалог выбора картинки) и «Убрать фон» (снова видно домик и
// подпись). Панель оформлена в стиле активной темы (те же CSS-переменные, что у .inspector).
const homeMenu = ref(null)          // { node, x, y } | null

// Добавили устройство из панели напоминания: создаём плитку и сразу ставим галочку канала
// у открытого напоминания (просьба Ярослава 29.11.26).
function onAddDevice(cfg) {
  const id = addDevice(cfg && cfg.type, cfg && cfg.name)
  if (!id) return
  const node = selectedNode.value
  if (node && node.kind === 'notify') {
    const cur = Array.isArray(node.channels) ? node.channels.slice() : []
    if (cur.indexOf(id) < 0) {
      cur.push(id)
      reactive(node).channels = [...channelOrderForDevices()].filter(c => cur.indexOf(c) >= 0)
    }
    onNodeChange()
    saveGraph(true)
  }
}

// Полный порядок каналов: ПК, все устройства, затем скрытые боты (чтобы не терялись).
function channelOrderForDevices() {
  return ['pc', ...devices.value.map(d => d.id), 'telegram', 'vkmax']
}

// --- Панель СВОЕГО устройства (29.11.26) --------------------------------------------------
// Правый клик по новой плитке: переименовать или удалить. У «Смартфона» и «Планшета»
// такой панели нет — их удалять нельзя (просьба Ярослава).
const devicePanel = ref(null)        // { node, x, y } | null
const devicePanelName = ref('')

function clampDevicePanel() {
  const el = document.querySelector('.dev-panel')
  if (!el || !devicePanel.value) return
  const r = el.getBoundingClientRect()
  const x = Math.min(Math.max(4, devicePanel.value.x), Math.max(4, window.innerWidth - r.width - 4))
  const y = Math.min(Math.max(4, devicePanel.value.y), Math.max(4, window.innerHeight - r.height - 4))
  if (x !== devicePanel.value.x || y !== devicePanel.value.y) {
    devicePanel.value = { ...devicePanel.value, x, y }
  }
}

function openDevicePanelName() {
  devicePanelName.value = String(devicePanel.value?.node?.deviceName || '')
}

function saveDevicePanel() {
  if (!devicePanel.value) return
  const id = String(devicePanel.value.node.device || '')
  renameDevice(id, devicePanelName.value)
  devicePanel.value = null
}

function deleteDeviceFromPanel() {
  if (!devicePanel.value) return
  const id = String(devicePanel.value.node.device || '')
  const name = String(devicePanel.value.node.deviceName || id)
  if (!window.confirm(t('devDeleteAsk').replace('{name}', name))) return
  devicePanel.value = null
  removeDevice(id)
}

function clampHomeMenu() {
  const el = document.querySelector('.home-menu')
  if (!el || !homeMenu.value) return
  const r = el.getBoundingClientRect()
  const x = Math.min(Math.max(4, homeMenu.value.x), Math.max(4, window.innerWidth - r.width - 4))
  const y = Math.min(Math.max(4, homeMenu.value.y), Math.max(4, window.innerHeight - r.height - 4))
  if (x !== homeMenu.value.x || y !== homeMenu.value.y) homeMenu.value = { ...homeMenu.value, x, y }
}

// Клик мимо меню — закрываем (ловушка на capture: LiteGraph не должен её «съесть»).
function onDocMouseDownCloseHomeMenu(ev) {
  if (!homeMenu.value) return
  const el = ev.target && ev.target.closest ? ev.target.closest('.home-menu') : null
  if (!el) homeMenu.value = null
}

// «Добавить фон»: нативный диалог Windows (/api/pick_file — браузер путь не отдаёт),
// выбранную картинку сервер кладёт в blobs/ (/api/image/from_path), и она становится фоном.
async function homeAddBackground() {
  const n = homeMenu.value && toRaw(homeMenu.value.node)
  homeMenu.value = null
  if (!n || readOnly.value) return
  try {
    const r = await fetch('/api/pick_file', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Plannertate-Client': '1' },
      body: JSON.stringify({}),
    })
    const j = await r.json().catch(() => ({}))
    if (j.status === 'cancel') return                        // закрыл диалог — ничего не делаем
    if (j.status !== 'ok' || !j.path) { flash(j.error || t('filePickFail')); return }
    const r2 = await fetch('/api/image/from_path', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Plannertate-Client': '1' },
      body: JSON.stringify({ path: j.path }),
    })
    const j2 = await r2.json().catch(() => ({}))
    if (j2.status !== 'ok' || !j2.url) { flash(j2.error || t('deviceHomeImageOnly')); return }
    reactive(n).image = j2.url
    onNodeChange()
  } catch (e) { console.error(e); flash(t('filePickFail')) }
}

// «Убрать фон»: снимаем ссылку — плитка снова рисуется с домиком и подписью.
function homeRemoveBackground() {
  const n = homeMenu.value && toRaw(homeMenu.value.node)
  homeMenu.value = null
  if (!n || readOnly.value) return
  reactive(n).image = ''
  onNodeChange()
}

// Удаление: работаем с тем, что выбрано в Vue-рефе, а если его нет — с выделением LiteGraph.
// ВНИМАНИЕ: выделенные узлы LiteGraph хранит на канвасе (liteCanvas.selected_nodes), не на graph.
function deleteSelected() {
  if (readOnly.value) { roBlocked(); return }
  const n = toRaw(selectedNode.value) || Object.values((liteCanvas && liteCanvas.selected_nodes) || {})[0]
  if (!n) return
  // Панели устройств («Смартфон»/«Планшет») — системные: удалить нельзя (просьба Ярослава 06.10.26).
  if ((n.kind || 'task') === 'device') { flash(t('deviceNoDelete')); return }
  graph.remove(n)
  selectedNode.value = null
}

// --- Список напоминаний (кнопка «⏰ Список напоминаний» в сайдбаре) ------------------------
// Просьба Ярослава 01.10.26: таблица ВСЕХ активных напоминаний (задача, время, дата, повторение,
// доставка); по строке можно нажать (показать карточку) и удалить ненужное напоминание.
// Строки собираем из ЖИВОГО графа при каждом открытии и после каждого удаления: graph._nodes не
// реактивен, вычисляемого свойства тут мало.
const reminderRows = ref([])
const CH_REM_KEY = { pc: 'rlChPc', phone: 'rlChPhone', tablet: 'rlChTablet', telegram: 'rlChTg', vkmax: 'rlChVk' }

function buildReminderRows() {
  const d = L18N[(lang && lang.value) === 'en' ? 'en' : 'ru']
  const rows = []
  for (const n of (graph._nodes || [])) {
    if ((n.kind || 'task') !== 'notify') continue
    const repWord = (REPEATS[(lang && lang.value) === 'en' ? 'en' : 'ru'] || REPEATS.ru)[n.repeatMode] ||
                    REPEATS[(lang && lang.value) === 'en' ? 'en' : 'ru'].once
    // new Set — канал не должен писаться дважды (Ярослав 15.10.26: «на телефоне, на планшете
    // и ещё раз на планшете»); дубли чиним и при загрузке графа, и на приёме с телефона.
    // Колонка «Доставка»: ПК и боты — по ключам, устройства — по названию плитки
    // (у «Смартфона»/«Планшета» — локализованное слово, у своих — заданное имя).
    const devNames = {}
    for (const dv of devices.value) {
      devNames[dv.id] = (dv.name || '').trim() || d[dv.type === 'tablet' ? 'rlChTablet' : 'rlChPhone']
    }
    const chans = [...new Set(n.channels || [])]
      .filter(c => CH_REM_KEY[c] || devNames[c])
      .map(c => devNames[c] || d[CH_REM_KEY[c]])
    rows.push({
      id: n.id,
      title: String(n.title || '').trim(),
      time: String(n.remindTime || '').trim() || '--:--',
      date: n.due ? shortDate(n.due) : '—',
      repeat: repWord,
      channels: chans.length ? chans.join(', ') : '—',
      color: n.color ? accentOf(n.color) : '',   // цвет точки: в монохромной теме станет серым
      // сортировка: сначала ближайшие по дате, внутри даты — по времени
      _k: `${n.due || '9999-99-99'} ${String(n.remindTime || '99:99')}`,
    })
  }
  rows.sort((a, b) => (a._k < b._k ? -1 : a._k > b._k ? 1 : 0))
  for (const r of rows) delete r._k
  reminderRows.value = rows
}

function toggleReminderList() {
  showNotify.value = !showNotify.value
  if (showNotify.value) buildReminderRows()
}

// Нажатие по строке: показываем карточку на холсте (центрируем) и выделяем её — панель открывается
// сама. Список при этом НЕ закрывается, чтобы можно было удалить несколько подряд.
function revealReminder(id, openPanel = true) {
  const n = graph.getNodeById(id)
  if (!n || !liteCanvas) return
  const ds = liteCanvas.ds, sc = ds.scale
  ds.offset[0] = liteCanvas.canvas.width / (2 * sc) - (n.pos[0] + n.size[0] / 2)
  ds.offset[1] = liteCanvas.canvas.height / (2 * sc) - (n.pos[1] + n.size[1] / 2)
  // Выделение ставим И в LiteGraph (иначе карточка не подсветится на холсте), И в Vue-реф
  // (по нему открывается панель карточки). Из календаря — openPanel=false: клик по карточке
  // дня только НАХОДИТ её на графе, редактирование само не открывается (Ярослав 15.10.26).
  if (liteCanvas.selectNodes) liteCanvas.selectNodes([n], false)
  else if (liteCanvas.selected_nodes) liteCanvas.selected_nodes[n.id] = true
  if (openPanel) selectedNode.value = n
  liteCanvas.setDirty(true, true)
}

// Перенос срока перетаскиванием плашки в календаре (Ярослав 01.12.26, версия 2.3).
// Меняется ТОЛЬКО дата срока карточки: время напоминания, повтор, каналы, цвет и связи не трогаем.
// Напоминания, привязанные к задаче, остаются на своих датах — у них собственный срок.
// Плашку календаря присылает CalendarPanel (событие move) — {id, due}.
function moveCardDue(payload) {
  if (readOnly.value) return                       // окно-просмотр данные не меняет
  const id = payload && payload.id
  const due = String((payload && payload.due) || '')
  if (!/^\d{4}-\d{2}-\d{2}$/.test(due)) return     // пустые клетки и промахи мимо дней — отмена
  const n = graph.getNodeById(id)
  if (!n) return
  const raw = toRaw(n)
  if ((raw.due || '') === due) return              // та же дата — ничего не меняем
  // Если карточка открыта в панели, пишем через ref: правка в сырой объект Vue-реактивность
  // не разбудит, и в панели осталась бы старая дата.
  const sel = selectedNode.value && toRaw(selectedNode.value)
  if (sel && sel.id === id) selectedNode.value.due = due
  else raw.due = due
  buildCalendarRows()                              // плашка сразу переезжает в новую ячейку
  if (showNotify.value) buildReminderRows()        // открытый список напоминаний — свежие даты
  if (liteCanvas) liteCanvas.setDirty(true, true)
  saveGraph(true)                                  // перенос фиксируем сразу, не ждём автосейва
}

function deleteReminder(id) {
  const n = graph.getNodeById(id)
  if (!n) return
  graph.remove(n)                                   // связи LiteGraph чистит сам
  if (selectedNode.value && toRaw(selectedNode.value).id === id) selectedNode.value = null
  if (liteCanvas) liteCanvas.setDirty(true, true)
  buildReminderRows()
  saveGraph(true)                                   // удаление сразу на сервер: подпись автосохранения
                                                    // не следит за полями напоминания
}

// --- Календарь (кнопка «📅 Календарь» в сайдбаре) ---------------------------------------------
// Просьба Ярослава 15.10.26: два месяца сразу (текущий + следующий) и листание; в дне — до трёх
// цветных плашек в цвет карточек; наведение на плашку показывает настоящую карточку, клик по дню
// открывает вертикальный список карточек дня в полный размер. В календарь попадают карточки
// с заполненным сроком (due); напоминания — тоже, но узкой карточкой «под время» (дополнение
// Ярослава в тот же день). Строки собираются из живого графа
// при каждом открытии (как reminderRows), картинка карточки рендерится offscreen LiteGraph’ом.
const calendarRows = ref([])
const showCalendar = ref(false)
const CARD_IMG_CACHE = new Map()   // id узла -> { sig, url } — кэш картинк, сбрасывается подписью

// Подпись карточки: любой меняемый на виду признак + активная тема (смена темы перерисовывает)
// + целевой единый размер дня (с ним меняется и картинка).
function cardSig(n, w, h) {
  return [n.title, n.description || '', n.color || '', n.status || '', n.kind || 'task', n.due || '',
          n.image || '', n.dimMode || 'auto', w, h, themeId()].join('\u0001')
}

// Настоящая карточка в PNG: offscreen-полотно + тот же RectNode и та же тема.
// Масштаб 2 (чёткость), вокруг прозрачные CARD_PAD px — тематическое свечение не обрезается;
// панель рисует картинку в 1x. Размер задаёт вызывающий (w, h): в пределах одного дня все
// карточки рисуем одинаковыми по высоте и длине (Ярослав 15.10.26) — берём максимумы дня,
// чтобы ни один титул не обрезался.
const CARD_PAD = 16
function renderCardImage(n, w, h) {
  const sig = cardSig(n, w, h)
  const cached = CARD_IMG_CACHE.get(n.id)
  if (cached && cached.sig === sig) return cached.url
  const SC = 2
  const cv = document.createElement('canvas')
  cv.width = Math.ceil((w + CARD_PAD * 2) * SC)
  cv.height = Math.ceil((h + CARD_PAD * 2) * SC)
  const g = new LGraph()
  const clone = new RectNode()
  for (const k of ['title', 'description', 'color', 'status', 'kind', 'due', 'tags', 'image',
                   'files', 'dimMode', 'remindTime', 'repeatMode', 'channels', 'device']) {
    const v = n[k]
    if (v !== undefined) clone[k] = Array.isArray(v) ? v.slice() : v
  }
  clone.size = [w, h]
  clone.pos = [0, 0]
  // Титул в календаре — максимум ДВЕ СТРОКИ (Ярослав 15.10.26): переносим тематическим
  // шрифтом титула, всё, что не влезло, режем многоточием. wrapText разбивает и по \n —
  // значит рендерер нарисует ровно заданные строки и не вытянет карточку выше.
  const th = theme()
  const mctx = cv.getContext('2d')
  mctx.font = `${th.titleWeight} ${th.titleSize}px ${th.titleFamily}`
  const tl = wrapText(mctx, clone.title || '', w - 24)
  if (tl.length > 2) clone.title = tl[0] + '\n' + fitText(mctx, tl.slice(1).join(' '), w - 24)
  g.add(clone)
  const off = new LGraphCanvas(cv, g, { skip_render: true, skip_events: true })
  off.show_info = false
  off.background_image = null
  off.render_canvas_border = false
  off.ds.scale = SC
  off.ds.offset = [CARD_PAD, CARD_PAD]
  const savedScale = viewScale                 // карточки выбирают план отрисовки по глобальному viewScale
  viewScale = SC
  try {
    off.setDirty(true, true)
    off.draw(true, true)
  } finally { viewScale = savedScale }
  const url = cv.toDataURL('image/png')
  CARD_IMG_CACHE.set(n.id, { sig, url })
  // Фон карточки мог ещё не загрузиться: первый рендер без него, по готовности перестроим строки.
  if (n.image) {
    const im = getImage(n.image)
    if (!im.complete) im.addEventListener('load', () => buildCalendarRows(), { once: true })
  }
  return url
}

function buildCalendarRows() {
  // Группируем по дате срока: в пределах дня все карточки рисуем ОДНАКОВЫМИ по высоте и
  // длине (Ярослав 15.10.26) — единый размер = максимумы дня, но не больше компактных рамок.
  const groups = new Map()                            // due -> [узлы дня]
  for (const n of (graph._nodes || [])) {
    if ((n.kind || 'task') === 'device') continue     // плитки-устройства — не в календарь
    if (!/^\d{4}-\d{2}-\d{2}$/.test(n.due || '')) continue  // только карточки с заполненным сроком
    let a = groups.get(n.due)
    if (!a) { a = []; groups.set(n.due, a) }
    a.push(n)
  }
  const rows = []
  // Родитель напоминания — источник его входной связи (addNotifyFrom: карточка → напоминание).
  // В списке дня напоминания рисуем СПРАВА от своей карточки (Ярослав 15.10.26, связи не рисуем).
  const linkOrigin = (n) => {
    const s = (n.inputs || [])[0]
    const l = (s && s.link != null) ? graph.links[s.link] : null
    return l ? l.origin_id : null
  }
  // Компактный календарь (Ярослав 15.10.26): единый размер дня, но не больше CAL_MAX_W на
  // CAL_MAX_H — длинные карточки урезаем, титул рендерится максимум в две строки.
  // Напоминания (Ярослав 15.10.26, дополнение) в календарь попадают, но карточка их УЖЕ
  // задачи: на ней вмещать нужно только время.
  const CAL_MAX_W = 220, CAL_MAX_H = 56
  const CAL_REM_W = 110
  for (const [due, arr] of groups) {
    const tasks = arr.filter(n => (n.kind || 'task') !== 'notify')
    const rems = arr.filter(n => (n.kind || 'task') === 'notify')
    const push = (list, W, H, notify) => {
      for (const n of list) rows.push({
        id: n.id, due, notify,
        parent: notify ? linkOrigin(n) : null,
        color: n.color ? accentOf(n.color) : '',              // плашка в цвет карточки (моно-тема → серый)
        w: W, h: H,
        img: renderCardImage(n, W, H),
      })
    }
    if (tasks.length)
      push(tasks, Math.min(CAL_MAX_W, Math.max(...tasks.map(n => n.size[0]))),
                 Math.min(CAL_MAX_H, Math.max(...tasks.map(n => n.size[1]))), false)
    if (rems.length)
      push(rems, Math.min(CAL_REM_W, Math.max(...rems.map(n => n.size[0]))),
                 Math.min(CAL_MAX_H, Math.max(...rems.map(n => n.size[1]))), true)
  }
  calendarRows.value = rows
}

function toggleCalendar() {
  showCalendar.value = !showCalendar.value
  if (showCalendar.value) buildCalendarRows()
}

// Новая карточка — в середине видимой части активного окна. Ярослав 01.10.26: «чтобы новые
// карточки создавались по центру». Если там уже стоит карточка, шагаем каскадом (вправо-вниз
// на четверть карточки), иначе несколько новых легли бы идеально друг на друга.
// kind: 'task' — задача («+ Задача»), 'notify' — напоминание («+ Напоминание», значок ⏰).
// Ярослав 08.10.26 (уточнение после первой проверки): центр — СЕРЕДИНА СУЩЕСТВУЮЩИХ КАРТОЧЕК,
// ровно как ставит вид F5 (applyFieldView считает bounding box всех узлов и его середину).
// Середина поля FIELD не годилась: на большом листе она далеко от задач, и новая карточка
// уезжала «очень далеко внизу». Каскад вправо-вниз оставлен: несколько новых подряд не должны
// ложиться идеально друг на друга.
function contentCenter() {
  // Середина содержимого графа — та же формула, что у applyFieldView (вид после F5).
  const nodes = (graph && graph._nodes) || []
  if (!nodes.length) return [FIELD.x + FIELD.w / 2, FIELD.y + FIELD.h / 2]
  let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity
  for (const n of nodes) {
    const [x, y] = n.pos, [nw, nh] = n.size
    x0 = Math.min(x0, x); y0 = Math.min(y0, y)
    x1 = Math.max(x1, x + nw); y1 = Math.max(y1, y + nh)
  }
  return [(x0 + x1) / 2, (y0 + y1) / 2]
}
function addCardAtCenter(kind = 'task') {
  if (!liteCanvas || !canvasEl.value) return
  const [w, h] = RectNode.size
  const [gx, gy] = contentCenter()
  const busy = (cx, cy) => (graph._nodes || []).some(o =>
    Math.abs(o.pos[0] + o.size[0] / 2 - cx) < 24 && Math.abs(o.pos[1] + o.size[1] / 2 - cy) < 18)
  let step = 0
  while (step < 24 && busy(gx + step * w * 0.26, gy + step * h * 0.36)) step++
  const node = createNode(gx + step * w * 0.26, gy + step * h * 0.36)
  if (node) {
    if (kind === 'notify') {
      // ОТДЕЛЬНОЕ напоминание (Ярослав 08.10.26): создаётся без задачи-родителя, поэтому
      // заполняем только его собственные поля — срок сегодня, ближайший круглый час,
      // однократно, все три канала. Задача и описание остаются пустыми: их впишет
      // пользователь в панели, которая откроется сразу (createNode выделяет карточку).
      node.kind = 'notify'
      node.color = notifyColor()
      // Задачу вписывает пользователь: поле оставляем пустым (в панели и на карточке
      // стоит подсказка «Задача»/«Task»), название по умолчанию здесь только для
      // привязанного напоминания — см. fillReminderDefaults.
      node.title = ''
      node.due = todayISO()
      node.remindTime = defaultRemindTime()
      node.repeatMode = 'once'
      node.channels = ['pc', 'phone', 'tablet']
      // Ширина сразу МИНИМАЛЬНАЯ по умолчанию (Ярослав 12.10.26): расчёт по времени и дате
      // (название на карточке-напоминании не рисуется), пол 56 px — как у ресайза.
      // _fitOnce=true на время расчёта — чтобы fitCardToTitle поставил точную ширину даже
      // меньше текущих 100 px; дальше не ставим: правки только увеличивают.
      node._fitOnce = true
      fitCardToTitle(node)
      node._fitOnce = false
    } else {
      // Новая карточка-задача: при первой правке подберём размер под название (см. fitCardToTitle).
      node._fitOnce = true
    }
  }
}
function onAddTask() { if (readOnly.value) return roBlocked(); addCardAtCenter('task') }
// «+ Напоминание» из сайдбара — не пустая карточка в центре холста, а напоминание к ВЫДЕЛЕННОЙ
// задаче (см. onAddNotify ниже): так выполняется «задача и описание копируются с основной карточки».

// --- save / load ---
// pos/size в LiteGraph могут быть Float32Array, и JSON.stringify превращает их
// в {"0":645,"1":522,"2":0,...}. Приводим к обычным массивам [x, y]:
// и при сохранении, и при загрузке старого файла.
function normalizeVec(obj, key) {
  const v = obj && obj[key]
  if (!v || Array.isArray(v)) return
  obj[key] = [Number(v[0]) || 0, Number(v[1]) || 0]
}
function normalizeNode(n) { normalizeVec(n, 'pos'); normalizeVec(n, 'size') }

// silent = true — автосохранение: пишем на сервер без всплывающего окна (иначе оно вылезало
// бы после каждого изменения карточки). Ярослав 01.10.26: «чтобы при любом изменении карточки
// автоматически сохранялось».
let savingNow = false      // защита от гонки: автосохранение может стартовать, пока идёт предыдущее
let pendingSave = false
let saveDrain = null       // общий результат цепочки; ждёт только prepareDesktopUpdate
// Номера карточек, которые эта вкладка видела при загрузке (03.11.26). Сервер по ним понимает,
// что пользователь удалил сам, а что создали другие (телефон, другая вкладка, MCP) уже ПОСЛЕ
// загрузки, — и не даёт первому же автосохранению стереть чужое. После каждого сохранения
// список обновляется: свои новые карточки вкладка «знает» и удалить их сможет.
let baseIds = []
async function saveGraph(silent = false) {
  if (readOnly.value) return true                // вторая вкладка только смотрит — не пишет
  if (savingNow) { pendingSave = true; return false } // второй запрос не шлём — перезапишем после первого
  savingNow = true
  if (!saveDrain) {
    let resolve
    const promise = new Promise(done => { resolve = done })
    saveDrain = { promise, resolve, saved: true }
  }
  const drain = saveDrain
  let saved = false
  let snapshot = ''
  try {
    snapshot = graphSnapshot()
    const data = graph.serialize()
    if (Array.isArray(data.nodes)) data.nodes.forEach(normalizeNode)
    data.baseIds = baseIds      // что вкладка знала при загрузке — сервер не даст стереть чужое
    // Явное сохранение (Ctrl+S, silent=false) — force: пользователь сознательно пишет
    // любой граф, даже если карточек стало резко меньше. Автосохранение — без force.
    const url = '/api/save' + (silent ? '' : '?force=1')
    const res = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data) })
    // Сервер может ОТКЛОНИТЬ сохранение (409): карточек стало подозрительно меньше —
    // молча принять это нельзя, иначе правка «исчезнет» без объяснения.
    if (res.status === 409) {
      const j = await res.json().catch(() => ({}))
      flash(t('saveRejected') + (j.error ? ': ' + j.error : ''))
    } else if (res.ok) {
      saved = true
      // Сервер мог вернуть карточки, созданные после загрузки этой вкладки (телефон, другая
      // вкладка, MCP). В памяти вкладки их нет — увидеть их можно после перезагрузки страницы.
      const j = await res.json().catch(() => ({}))
      baseIds = (graph._nodes || []).map(n => n.id)
      // Сервер вернул карточки, созданные в другом месте, — тянем их в окно СРАЗУ, не дожидаясь
      // тика опроса (1.10). Не вышло только тогда честно просим F5 (текст saveKept).
      if (j && j.kept) {
        const added = await applyRemoteGraph()
        if (added === false) flash(String(t('saveKept')).replace('{n}', j.kept))
        else lastRev = await fetchRev()
      } else if (j && typeof j.rev === 'string') {
        lastRev = j.rev          // наше собственное сохранение чужой правкой не считается
      }
    }
    // Успех не сообщаем: автосохранение работает само, а всплывающее «Сохранено» мешало.
    // Об ошибке всё равно говорим — молча терять правки нельзя.
  } catch (e) { console.error(e); flash(t('saveFailed')) }
  finally {
    drain.saved = drain.saved && saved
    savingNow = false
    if (pendingSave) { pendingSave = false; saveGraph(true) }
    else {
      saveDrain = null
      drain.resolve({ saved: drain.saved, snapshot })
    }
  }
  return saved
}

// --- Автосохранение -----------------------------------------------------------
// Любое изменение карточки (перетаскивание, ресайз, правка полей, цвет, рисунок,
// создание/удаление, связи) уходит на сервер само. Следим за «подписью» графа —
// дёшево (для 1000 карточек ~несколько мс) и не требует ловить все события LiteGraph.
// Проверка не чаще раза в 700 мс, запись — через 600 мс после последнего изменения
// (чтобы не слать запрос на каждый кадр перетаскивания).
let autoSaveArmed = false
let lastGraphSig = null
let autoSaveTimer = null
function graphSignature() {
  if (!graph || !graph._nodes) return ''
  const parts = []
  for (const n of graph._nodes) {
    const img = n.image || ''
    parts.push(n.id, n.pos[0], n.pos[1], n.size[0], n.size[1], n.title || '', n.description || '',
               n.status || '', n.due || '', n.color || '', img.length, img.slice(0, 24), img.slice(-24),
               n.tags ? n.tags.join(',') : '',
               // Ссылки на файлы ОБЯЗАТЕЛЬНО в подписи (найдено 05.10.26): без них приложение файл
               // прикладывало, но автосохранение не срабатывало — ссылка пропадала после перезапуска.
               filesOf(n).join('|'))
  }
  const links = []
  for (const id in graph.links) {
    const l = graph.links[id]
    if (l) links.push(l.origin_id + '>' + l.target_id + '@' + l.origin_slot + ':' + l.target_slot)
  }
  return parts.join('\u001f') + '\u001e' + links.sort().join(',')
}
function armAutoSave() {
  lastGraphSig = graphSignature()
  baseIds = (graph._nodes || []).map(n => n.id)   // что эта вкладка знает с момента загрузки
  autoSaveArmed = true
  // Ярослав 23.10.26: точка отсчёта для отмены — состояние после загрузки графа.
  undoBase = graphSnapshot()
  undoStack.length = 0
  redoStack.length = 0
  undoBytes = 0
}
let lastSigCheck = 0
function watchAutoSave() {
  if (!autoSaveArmed || !graph) return
  if (readOnly.value) return                 // окно-просмотр не сохраняет
  const now = (typeof performance !== 'undefined' ? performance.now() : Date.now())
  if (now - lastSigCheck < 700) return
  lastSigCheck = now
  const sig = graphSignature()
  if (sig === lastGraphSig) return
  lastGraphSig = sig
  if (autoSaveTimer) clearTimeout(autoSaveTimer)
  autoSaveTimer = setTimeout(() => { autoSaveTimer = null; pushUndoStep(); saveGraph(true) }, 600)
}

// ── Отмена / повтор действий (Ярослав 23.10.26) ─────────────────────────────
// История — снимки graph.serialize(): так отменяются и карточки, и связи, и области.
// Снимок пишется не на каждый кадр, а когда правка «устоялась» (тот же таймер, что
// у автосохранения), поэтому перетаскивание даёт ОДИН шаг отмены, а не сотню.
const UNDO_MAX = 40                        // шагов истории
const UNDO_BYTES = 24 * 1024 * 1024        // предохранитель: карточки с картинками тяжёлые
const undoStack = []
const redoStack = []
let undoBase = ''          // снимок стабильного состояния — его вернёт Ctrl+Z
let undoBytes = 0
let undoLock = false       // идёт восстановление — новые шаги не пишем

function graphSnapshot() {
  if (!graph) return ''
  try { return JSON.stringify(graph.serialize()) } catch (e) { return '' }
}

function pushUndoStep() {
  if (undoLock || !graph) return
  const cur = graphSnapshot()
  if (!cur) return
  if (undoBase && undoBase !== cur) {
    undoStack.push(undoBase)
    undoBytes += undoBase.length
    while (undoStack.length > UNDO_MAX || undoBytes > UNDO_BYTES) undoBytes -= undoStack.shift().length
    redoStack.length = 0
  }
  undoBase = cur
}

function restoreSnapshot(json) {
  undoLock = true
  try {
    const data = JSON.parse(json)
    if (!data || !Array.isArray(data.nodes)) return false
    data.nodes.forEach(normalizeNode)
    stopAnyVideo()                 // подмена графа: гасим играющее видео (06.11.26)
    graph.configure(data)          // configure сам чистит старый граф
    for (const n of graph._nodes || []) if (isDeviceFileCard(n)) fitFileCard(n)
    selectedNode.value = null
    areaPanel.value = null
    areaEdit.value = null
    if (liteCanvas) {
      if (liteCanvas.deselectAllNodes) liteCanvas.deselectAllNodes()
      liteCanvas.setDirty(true, true)
    }
    graph.setDirtyCanvas(true, true)
    lastGraphSig = graphSignature()
    undoBase = json
    runSearch()
    saveGraph(true)                // отмена сразу уходит на сервер — телефон увидит то же
    return true
  } catch (e) { return false } finally {
    setTimeout(() => { undoLock = false }, 200)
  }
}

function doUndo() {
  if (!graph) return
  if (!undoStack.length) return flash(t('undoEmpty'))
  const cur = graphSnapshot()
  const prev = undoStack.pop()
  undoBytes -= prev.length
  redoStack.push(cur)
  if (restoreSnapshot(prev)) flash(t('undoDone'))
}

function doRedo() {
  if (!graph) return
  if (!redoStack.length) return flash(t('redoEmpty'))
  const cur = graphSnapshot()
  const next = redoStack.pop()
  undoStack.push(cur)              // текущее — обратно в историю
  undoBytes += cur.length
  if (restoreSnapshot(next)) flash(t('redoDone'))
}

// ── Поиск по карточкам (Ярослав 23.10.26) ───────────────────────────────────
// Ctrl+F открывает окно поиска: совпавшие карточки подсвечиваются жёлтым кольцом
// на холсте, в списке — прыжок к карточке по клику (центрирует вид и открывает её).
const searchOpen = ref(false)
const searchQ = ref('')
const searchHits = ref([])
const searchInput = ref(null)

function runSearch() {
  const q = searchQ.value.trim().toLowerCase()
  if (!q || !graph) { searchHits.value = []; if (liteCanvas) liteCanvas.setDirty(true, true); return }
  const out = []
  for (const n of graph._nodes || []) {
    if ((n.kind || 'task') === 'device') continue        // плитки «Дом»/«Смартфон» не ищем
    const tt = String(n.title || '').toLowerCase()
    const dd = String(n.description || '').toLowerCase()
    if (tt.includes(q) || dd.includes(q)) out.push(n)
    if (out.length >= 50) break
  }
  searchHits.value = out
  // Холст перерисовываем сразу: иначе жёлтые кольца появляются только со следующим
  // изменением графа (найдено автотестом 23.10.26).
  if (liteCanvas) liteCanvas.setDirty(true, true)
}

function openSearch() {
  searchOpen.value = true
  nextTick(() => {
    if (searchInput.value) { searchInput.value.focus(); searchInput.value.select() }
  })
}

// Закрытие поиска полностью сбрасывает его состояние (Ярослав 23.10.26): иначе текст
// оставался в поле, а жёлтые кольца продолжали висеть на карточках.
function closeSearch() {
  searchOpen.value = false
  searchQ.value = ''
  searchHits.value = []
  if (liteCanvas) liteCanvas.setDirty(true, true)   // перерисовать холст без подсветки
}

function jumpToNode(n) {
  if (!n || !liteCanvas) return
  liteCanvas.centerOnNode(n)
  if (liteCanvas.selectNode) liteCanvas.selectNode(n, false)
  else { n.is_selected = true; liteCanvas.selected_nodes[n.id] = n }
  // Ярослав 23.10.26: прыжок из поиска только ПОКАЗЫВАЕТ карточку — панель редактирования
  // не открываем (раньше здесь выставлялся selectedNode, и выезжал инспектор).
  selectedNode.value = null
  liteCanvas.setDirty(true, true)
}

// Возвращает true, если сохранённый граф найден и загружен.
async function loadGraph() {
  try {
    const data = await fetchGraphPayload()
    if (!data) return false
    return applyGraphPayload(data)
  } catch (e) { console.error(e); return false }
}

// Ответ /api/load: серверный граф или null (графа нет / сервер недоступен).
async function fetchGraphPayload() {
  try {
    const res = await fetch('/api/load')
    if (!res.ok) return null
    const data = await res.json()
    if (!data || !Array.isArray(data.nodes) || !data.nodes.length) return null
    return data
  } catch (e) { console.error(e); return null }
}

// Ставит серверный граф в ХОЛСТ. Порядок ровно тот, что при загрузке страницы: нормализация
// координат, дубли каналов, пол высоты напоминаний (56), autoFit-ширины, resizable плиток.
// Точка ОДНА на загрузку и авторазгрузку (1.10), иначе авторазгрузка «забудет» один из шагов
// и карточки поедут. true — граф применён.
function applyGraphPayload(data) {
  try {
    data.nodes.forEach(normalizeNode)
    stopAnyVideo()                        // авторазгрузка подменяет граф: гасим видео (06.11.26)
    graph.configure(data)                 // configure сам чистит старый граф (keep_old не задан)
    graph.setDirtyCanvas(true, true)
    if (liteCanvas) liteCanvas.setDirty(true, true)
    // Файловые карточки от устройств сразу сжимаем до «максимально низкой» высоты (06.10.26):
    // название при этом остаётся целым — расчёт см. в fitFileCard.
    for (const n of graph._nodes || []) if (isDeviceFileCard(n)) fitFileCard(n)
    // Пол высоты напоминаний — 56, как у плиток «Смартфон»/«Планшет» (Ярослав 12.10.26):
    // старые карточки из графа (47–54 px) приподнимаем до пола, ширину не трогаем.
    let autoFixSeen = false
    for (const n of graph._nodes || []) {
      const kind = n.kind || 'task'
      if (kind === 'device') { n.resizable = true; continue }   // «Дом» тоже тянется (23.10.26)
      if (kind !== 'notify') continue
      // Дубли каналов (Ярослав 15.10.26: «на телефоне, на планшете и ещё раз на планшете»):
      // телефон прислал список с повтором — оставляем каждый канал один раз.
      if (Array.isArray(n.channels)) {
        const uniq = [...new Set(n.channels)]
        if (uniq.length !== n.channels.length) { n.channels = uniq; autoFixSeen = true }
      }
      if (n.size && n.size[1] < 56) { n.size = [n.size[0], 56]; autoFixSeen = true }
    }
    // Напоминания, созданные автоматически (телефон/MCP — см. autoFit в backend._phone_card):
    // ставим МИНИМАЛЬНУЮ ширину по умолчанию (Ярослав 12.10.26). Флаг одноразовый: снимаем
    // сразу, чтобы ручные размеры пользователя больше никогда не перезаписывались.
    let autoFitSeen = false
    for (const n of graph._nodes || []) {
      if (!n.autoFit) continue
      delete n.autoFit
      if ((n.kind || 'task') !== 'notify') continue
      n._fitOnce = true
      fitCardToTitle(n)
      n._fitOnce = false
      autoFitSeen = true
    }
    if (autoFitSeen || autoFixSeen) { graph.setDirtyCanvas(true, true); saveGraph(true) }   // фиксируем размеры
    return true
  } catch (e) { console.error(e); return false }
}

// --- Авторазгрузка окна (решение Ярослава 06.11.26, версия 1.10) ------------------
// Карточка, созданная телефоном/планшетом (POST /api/task/add), Hermes (MCP пишет
// graph.json напрямую) или второй вкладкой, появляется на сервере, а открытое окно держит
// СВОЙ граф в памяти. Раньше это выглядело так: «окно не обновилось, я начинаю вводить —
// и получается две разные версии карточек». Ярослав решил: окно обновляется само (как F5),
// только без руки: граф подменяем в том же окне, камера и зум остаются где были.
const REV_POLL_MS = 2500
let lastRev = null      // версия графа, которая УЖЕ лежит в этом окне (null — ещё не спрашивали)
let revBusy = false     // запрос в полёте — следующий тик не наслаиваем

// Версия графа на сервере — подпись graph.json и списка задач устройств. null означает, что
// сервер её не отдаёт: в WebView телефона /api/rev локальным загрузчиком не перехвачен, и это
// правильно — на телефоне граф обновляет своя синхронизация, а не страница.
async function fetchRev() {
  try {
    const r = await fetch('/api/rev?tab=' + encodeURIComponent(tabId), { cache: 'no-store' })
    if (!r.ok) return null
    const j = await r.json()
    if (j && j.tabMine === false) tabLost()   // аренду забрало другое окно — только просмотр
    return typeof j.rev === 'string' ? j.rev : null
  } catch (e) { return null }
}

// Правки этого окна ещё не доехали до сервера: подмена графа их сотрёт — ждём своего save.
function localEditsPending() {
  return savingNow || pendingSave || graphSignature() !== lastGraphSig
}

// Пользователь прямо сейчас что-то делает: печатает в поле, тянет карточку/уголок/рамку,
// идёт восстановление Undo. В этот момент граф подменять нельзя.
function userBusy() {
  const el = document.activeElement
  if (el && (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA' || el.tagName === 'SELECT' || el.isContentEditable)) return true
  const lc = liteCanvas
  if (lc && (lc.resizing_node || lc.dragging_node || lc.dragging_canvas || lc.dragging_rectangle || lc._ptCorner || lc._ptRmb)) return true
  return !!undoLock
}

// Ставит серверный граф в это окно и возвращает число ПРИШЕДШИХ карточек (false — не вышло).
// Выделение и открытая читалка держат ССЫЛКИ на узлы старого графа: после configure они
// мертвы, поэтому снимаем заранее и возвращаем по номеру карточки.
async function applyRemoteGraph() {
  const data = await fetchGraphPayload()
  if (!data) return false
  const before = (graph._nodes || []).length
  const keepSel = selectedNode.value ? selectedNode.value.id : null
  const keepReader = descReaderNode.value ? descReaderNode.value.id : null
  if (liteCanvas && liteCanvas.deselectAllNodes) liteCanvas.deselectAllNodes()
  selectedNode.value = null
  descReaderNode.value = null
  if (!applyGraphPayload(data)) return false
  const byId = (id) => { try { return graph.getNodeById(id) || null } catch (e) { return null } }
  const nSel = keepSel === null ? null : byId(keepSel)
  if (nSel && liteCanvas) {
    nSel.is_selected = true                                  // флаг выделения в этом форке litegraph
    liteCanvas.selected_nodes = liteCanvas.selected_nodes || {}
    liteCanvas.selected_nodes[nSel.id] = nSel
  }
  selectedNode.value = nSel
  descReaderNode.value = keepReader === null ? null : byId(keepReader)
  // Подписи и история отсчитываются от нового состояния. Прежний вид в стек Undo НЕ кладём:
  // Ctrl+Z после авторазгрузки не должен случайно вычеркнуть чужие карточки с сервера.
  lastGraphSig = graphSignature()
  baseIds = (graph._nodes || []).map((n) => n.id)
  undoBase = graphSnapshot()
  redoStack.length = 0
  if (searchQ.value) runSearch()                             // кольца поиска — по новым узлам
  graph.setDirtyCanvas(true, true)
  if (liteCanvas) liteCanvas.setDirty(true, true)
  return (graph._nodes || []).length - before
}

// Тик опроса: появилась запись на сервере — окно сразу её показывает. Молча и только когда
// это безопасно: не во время ввода/драга и когда наши правки уже записаны.
async function pollRemoteGraph() {
  if (!graph || !autoSaveArmed || revBusy) return
  if (document.hidden || userBusy() || localEditsPending()) return
  revBusy = true
  try {
    const rev = await fetchRev()
    if (rev === null) return
    if (lastRev === null) { lastRev = rev; return }          // первая версия — точка отсчёта
    if (rev === lastRev) return
    const added = await applyRemoteGraph()
    if (added === false) return
    lastRev = await fetchRev()                               // /api/load сам дописывает граф
    if (added > 0) flash(String(t('remoteUpdated')).replace('{n}', added))
  } finally { revBusy = false }
}

// --- Подбор ширины новой задачи под название --------------------------------------
// Ярослав 01.10.26: «при первом сохранении новой задачи подбирая её ширину, чтобы текст шапки
// полностью влезал; если название длинное — допускается перенос на две строки».
// Делается один раз для только что созданной карточки (флаг _fitOnce с момента создания):
//   • влезает в одну строку  -> ширина = сколько нужно тексту (не меньше 100, не больше 200);
//   • не влезает и в 200     -> ширина 200, название переносится на две строки, карточка выше на строку.
const FIT_W_MIN = 100    // минимум ширины (совпадает с минимальным ресайзом)
const FIT_W_MAX = 200    // максимум ширины: длинное название уходит на несколько строк
const FIT_PAD = 24       // тот же боковой отступ, что при отрисовке названия (w - 24)
const FIT_FOOTER = 13    // нижняя полоса карточки (статус/срок)
const FIT_H_MAX = 420    // предохранитель: выше карточку автоматом не растягиваем
// Подбор размера карточки под название: ширина — под самую длинную строку (100…200),
// высота — под ВСЕ строки названия (при описании шапке отдают половину высоты, см. отрисовку).
// Размер только УВЕЛИЧИВАЕТСЯ: если текущий уже вмещает название, карточку не трогаем —
// поэтому ручной ресайз пользователя автоподбор никогда не ломает.
// Ставится: 1) при первой правке только что созданной задачи (флаг _fitOnce);
//           2) по кнопке «Сохранить» в панели карточки (просьба Ярослава 01.10.26).
function fitCardToTitle(node) {
  if (!node || !liteCanvas) return
  if ((node.kind || 'task') === 'device') return   // системная плитка свой размер не меняет
  const t = theme().node
  const ctx = liteCanvas.ctx
  // Напоминание: на карточке НЕТ названия — в слоте названия стоит время, снизу дата и каналы.
  // Поэтому считаем ширину по ним (иначе карточка растянулась бы под скопированное название задачи).
  if ((node.kind || 'task') === 'notify') {
    const keep = ctx.font
    ctx.font = `${t.titleWeight} ${t.titleSize}px ${t.titleFamily}`
    const timeW = ctx.measureText(node.reminderTimeText ? node.reminderTimeText() : '').width
    // Дата — обычным шрифтом: иначе замер выходит меньше реального и подпись обрезается.
    ctx.font = `${t.statusSize}px ${t.statusFamily}`
    const dateW = node.due ? ctx.measureText(shortDate(node.due)).width : 0
    ctx.font = keep
    // Нижняя строка с вечера 12.10.26 ЦЕЛИКОМ за датой (плашка повтора — в левом верхнем
    // углу): карточке нужно вмещать дату с полями 6+6.
    const need = dateW + 12
    // Минимум ширины напоминания — 56 (тот же пол, что у ресайза в computeSize), а НЕ 100:
    // слово-повтор ушло в маленький значок, и карточка перестала нуждаться в 100 px
    // (Ярослав 12.10.26: новая или автоматически созданная карточка-напоминание должна
    // быть минимальной ширины по умолчанию).
    const REM_MIN_W = 56
    const wWanted = Math.min(FIT_W_MAX, Math.max(REM_MIN_W, Math.ceil(Math.max(timeW + 20, need))))
    const cur = node.size || [REM_MIN_W, 56]
    // Свежесозданную карточку (_fitOnce) ставим В ТОЧНОСТИ по расчёту, даже уже текущих 100
    // (дефолт RectNode.size) — иначе «минимальная ширина по умолчанию» не получится.
    // Уже тронутую пользователем карточку — только увеличиваем (ручной ресайз не ломаем).
    const W = node._fitOnce ? wWanted : Math.max(cur[0], wWanted)
    const H = Math.max(cur[1], 56)      // ниже 56 значок, время и нижняя строка не поместятся
    if (Math.abs(W - cur[0]) > 0.5 || Math.abs(H - cur[1]) > 0.5) {
      node.size = [Math.round(W), Math.round(H)]
      liteCanvas.setDirty(true, true)
    }
    return
  }
  const title = String(node.title || '').trim()
  if (!title) return                    // название ещё не ввели — подберём позже
  const keepFont = ctx.font
  ctx.font = `${t.titleWeight} ${t.titleSize}px ${t.titleFamily}`
  const text = t.titleUp ? title.toUpperCase() : title
  const natural = ctx.measureText(text).width + FIT_PAD
  const wWanted = Math.min(FIT_W_MAX, Math.max(FIT_W_MIN, Math.ceil(natural)))
  const cur = node.size || [FIT_W_MIN, 56]
  const W = Math.max(cur[0], wWanted)                              // ширина не уменьшается
  const lines = wrapText(ctx, text, Math.max(20, W - FIT_PAD)).length
  ctx.font = keepFont
  const hasDesc = String(node.description || '').trim().length > 0
  const titleBlock = lines * Math.max(t.titleLine || 15, 12)
  const hNeeded = FIT_FOOTER + titleBlock * (hasDesc ? 2 : 1) + 4
  const H = Math.max(cur[1], Math.min(FIT_H_MAX, hNeeded))
  if (Math.abs(W - cur[0]) > 0.5 || Math.abs(H - cur[1]) > 0.5) {
    node.size = [Math.round(W), Math.round(H)]
    liteCanvas.setDirty(true, true)
  }
}

// --- Файловые карточки от устройств: «максимально низко, но название целиком» (06.10.26) ---
// Карточка-ссылка на файл, приехавший с телефона/планшета (files = путь в device_files/inbox).
// Высота ставится МИНИМАЛЬНОЙ, при которой по формулам отрисовки название НЕ обрезается:
// при описании заголовку отдаётся половина высоты (см. отрисовку ближнего плана), поэтому
// запаса нужно вдвое больше строк названия. Отличие от fitCardToTitle: высота может УМЕНЬШАТЬСЯ.
function isDeviceFileCard(n) {
  if (!n || (n.kind || 'task') === 'device') return false
  const f = filesOf(n)
  if (f.length !== 1) return false
  return /device_files[\\/]inbox[\\/]/i.test(String(f[0]))
}

function fitFileCard(node) {
  if (!node || !liteCanvas) return
  const t = theme().node
  const ctx = liteCanvas.ctx
  const keepFont = ctx.font
  const w = Math.max(FIT_W_MIN, Math.round(node.size ? node.size[0] : FIT_W_MIN))
  const raw = t.titleUp ? String(node.title || '').toUpperCase() : String(node.title || '')
  if (!raw.trim()) return

  // Нижняя полоса (статус + значок вложения) — теми же формулами, что в отрисовке.
  const loc = (lang && lang.value) === 'en' ? 'en' : 'ru'
  const statusText = (STATUS_SHORT[loc] || {})[node.status] || ''
  const badgeS = t.statusSize            // у карточек-файлов всегда есть значок вложения
  let footerAsc = Math.round(t.statusSize * 0.72)
  let footerDesc = Math.round(t.statusSize * 0.2)
  if (statusText) {
    ctx.font = `${t.statusWeight} ${t.statusSize}px ${t.statusFamily}`
    const m = ctx.measureText(statusText)
    if (m.actualBoundingBoxAscent > 0) footerAsc = m.actualBoundingBoxAscent
    if (m.actualBoundingBoxDescent > 0) footerDesc = m.actualBoundingBoxDescent
  }
  const footerH = Math.round(Math.max(footerAsc + footerDesc + 2 + 4, badgeS ? badgeS + 5 : 0))

  // Название: строки считаем тем же шрифтом и полем, что ближний план (w - 24).
  ctx.font = `${t.titleWeight} ${t.titleSize}px ${t.titleFamily}`
  const lines = wrapText(ctx, raw, w - 24).length
  const titleBlock = lines * Math.max(t.titleLine || 15, 12)
  ctx.font = keepFont
  // Надпись «Файл с телефона/планшета» не нужна (просьба Ярослава 06.10.26: связь с панелью
  // и так показывает источник) — у старых карточек из графа убираем её здесь же.
  const d = String(node.description || '').trim()
  if (d === 'Файл с телефона' || d === 'Файл с планшета' ||
      d === 'File from phone' || d === 'File from tablet') node.description = ''
  const hasDesc = String(node.description || '').trim().length > 0
  // Заголовку при описании отрисовка отдаёт половину доступной высоты — отсюда ×2 (+4 — запас).
  const need = hasDesc ? 2 * titleBlock + 4 : titleBlock + 4
  const H = Math.max(28, Math.round(footerH + need))
  const cur = node.size || [w, H]
  if (Math.abs(H - cur[1]) > 0.5 || Math.abs(w - cur[0]) > 0.5) {
    node.size = [w, H]
    liteCanvas.setDirty(true, true)
  }
}

function onNodeChange() {
  // any node mutation (color / title / status / tags) -> force LiteGraph repaint.
  // ВНИМАНИЕ: у LGraphCanvas метод называется setDirty (setDirtyCanvas есть только у LGraph/LGraphNode),
  // иначе здесь летел TypeError «liteCanvas.setDirtyCanvas is not a function» на каждое изменение в инспекторе.
  if (liteCanvas) liteCanvas.setDirty(true, true)
  // Новая карточка подбирает размер под название при первой же правке (в т.ч. при первом сохранении).
  const fresh = selectedNode.value && toRaw(selectedNode.value)
  if (fresh && fresh._fitOnce) {
    if (String(fresh.title || '').trim()) { fitCardToTitle(fresh); fresh._fitOnce = false }
  }
}

// Кнопка «Сохранить» в панели карточки: сохранить и ЗАКРЫТЬ панель.
// Ярослав 01.10.26: «после кнопки сохранить это окно должно пропадать».
// Само сохранение и так идёт автоматом, кнопка остаётся как привычный жест «готово».
function saveAndCloseInspector(payload) {
  if (readOnly.value) { roBlocked(); return }
  // Перед сохранением подгоняем карточку под название, чтобы заголовок влез целиком
  // (Ярослав 01.10.26: «после нажатия кнопки сохранить подбирай высоту/ширину, чтобы весь текст заголовка влез»).
  const n = selectedNode.value && toRaw(selectedNode.value)
  if (n) fitCardToTitle(n)
  // Поле «Подзадачи» в панели (Ярослав 01.10.26): по названию в строке — карточки создаются
  // сразу и привязываются к основной. Само поле не сохраняется: после панель закрывается,
  // а подзадачи живут на холсте своими карточками.
  const names = (payload && Array.isArray(payload.subtasks)) ? payload.subtasks : []
  if (n && names.length) {
    names.forEach((name, i) => {
      const child = createSubtask(n, i, names.length)
      if (!child) return
      child.title = name
      fitCardToTitle(child)     // подзадача сразу подбирает размер под своё название
      child._fitOnce = false
    })
    if (liteCanvas) liteCanvas.setDirty(true, true)
  }
  saveGraph()
  selectedNode.value = null                                  // закрывает панель (v-if="selectedNode")
  if (liteCanvas && liteCanvas.selectNode) liteCanvas.selectNode(null, false)   // снять и выделение на холсте
}

// Сохранение описания из полноэкранной читалки (Ярослав 08.11.26, кнопка «Правка» — только ПК):
// пишем в карточку через ref (реактивность увидит и читалка, и панель), перерисовываем холст
// и сохраняем граф — тот же жест, что «Сохранить» в панели карточки.
function saveReaderDesc(text) {
  if (readOnly.value || !descReaderNode.value) return
  descReaderNode.value.description = String(text == null ? '' : text)
  onNodeChange()
  saveGraph()
}

// Кнопка «+⏰» в панели карточки (между «Сохранить» и «Удалить»): создаёт карточку-напоминание,
// СВЯЗАННУЮ с редактируемой задачей — ставим её в свободное место справа и привязываем
// родитель → напоминание (просьба Ярослава 01.10.26). Панель остаётся открытой на исходной
// карточке, чтобы можно было продолжать её править.
// Наполнение новой карточки-напоминания. Задача и описание КОПИРУЮТСЯ с основной карточки
// (Ярослав 01.10.26: «описания и задача должны копироваться с основной карточки») — это снимок
// на момент создания: дальше напоминание живёт своей жизнью. Срок — сегодня + ближайший круглый час.
function fillReminderDefaults(node, src) {
  node.kind = 'notify'
  // Цвет наследуется с исходной карточки (Ярослав 15.10.26); у напоминания без родителя — свой цвет по умолчанию.
  node.color = (src && src.color) || notifyColor()
  node.title = (src && String(src.title || '').trim()) || t('notifyTitle')
  node.description = (src && src.description) || ''
  node.due = todayISO()
  node.remindTime = defaultRemindTime()
  node.repeatMode = 'once'
  // Все три канала по умолчанию (просьба Ярослава 06.10.26): компьютер + телефон + планшет;
  // ненужные снимаются галочками в панели напоминания.
  node.channels = ['pc', 'phone', 'tablet']
}
// Создать напоминание рядом с исходной карточкой и связать их (родитель → напоминание).
function addNotifyFrom(src) {
  if (!graph || !src) return null
  const child = createSubtask(toRaw(src), 0, 1)    // свободное место справа + связь с родителем
  if (!child) return null
  fillReminderDefaults(child, toRaw(src))
  // Ширина сразу минимальная по умолчанию (Ярослав 12.10.26): _fitOnce на время расчёта,
  // чтобы карточка встала точно по времени/дате, а не по наследным 100 px.
  child._fitOnce = true
  fitCardToTitle(child)
  child._fitOnce = false
  if (liteCanvas) liteCanvas.setDirty(true, true)
  saveGraph()                                      // сразу фиксируем в graph.json
  return child
}
// Закрыть панель карточки — ровно так же, как после «Сохранить»: снять selectedNode (по нему
// v-if у панели) и снять выделение на холсте.
function closeInspectorPanel() {
  selectedNode.value = null
  if (liteCanvas && liteCanvas.selectNode) liteCanvas.selectNode(null, false)
}
// Кнопка «+⏰» в панели задачи: напоминание к РЕДАКТИРУЕМОЙ карточке. Панель ЗАКРЫВАЕТСЯ
// (просьба Ярослава 01.10.26: «когда в карточке задачи нажимаешь кнопку добавить напоминание,
// меню должно закрываться») — раньше оставалась открытой.
function inspAddNotify() {
  if (readOnly.value) { roBlocked(); return }
  const parent = selectedNode.value && toRaw(selectedNode.value)
  if (!parent) return
  const child = addNotifyFrom(parent)
  if (!child) return
  closeInspectorPanel()
}
// Кнопка сайдбара «+ Напоминание» (Ярослав 08.10.26): есть выделенная карточка — напоминание
// К НЕЙ (задача и описание копируются, связь родитель → напоминание, как раньше);
// выделено пустое место — отдельное напоминание в центре холста, без задачи-родителя:
// пользователь сам впишет задачу и описание в открывшейся панели.
function onAddNotify() {
  if (readOnly.value) { roBlocked(); return }
  const sel = (liteCanvas && liteCanvas.selected_nodes && Object.values(liteCanvas.selected_nodes)[0])
    || (selectedNode.value && toRaw(selectedNode.value))
  if (!sel) { addCardAtCenter('notify'); return }
  const child = addNotifyFrom(sel)
  if (child) closeInspectorPanel()          // и открытая панель карточки закрывается — как у «+⏰»
}

async function notify(channel, text) {
  try {
    const res = await fetch('/api/notify', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ channel, text }) })
    const data = await res.json()
    if (data.status === 'ok') flash('Отправлено в ' + channel)
    else flash(data.error || 'Ошибка отправки')
  } catch (e) { flash('Нет подключения к backend.py') }
}

// Сообщения больше НЕ всплывающим окном: оно перекрывало работу и требовало нажатия «ОК».
// Теперь это плашка внизу экрана, которая сама исчезает через 2.6 с.
// Ярослав 01.10.26: «кнопка закрыть это уведомление ... только мешается».
const toastMsg = ref('')
let toastTimer = null
function flash(msg) {
  toastMsg.value = msg
  if (toastTimer) clearTimeout(toastTimer)
  toastTimer = setTimeout(() => { toastMsg.value = '' }, 2600)
}

window.addEventListener('keydown', (ev) => {
  if (!IS_PHONE && showAbout.value) {
    // Отключённая кнопка обновления может отдать фокус body: Escape всё равно закрывает окно.
    if (ev.key === 'Escape') { ev.preventDefault(); showAbout.value = false }
    return
  }
  const inField = !!(ev.target && ev.target.matches && ev.target.matches('input,textarea,[contenteditable="true"]'))
  // Ярослав 23.10.26: отмена/повтор (Ctrl+Z / Ctrl+Y) и поиск (Ctrl+F). В поле ввода
  // Ctrl+Z отдаём браузеру — там своя отмена текста.
  if ((ev.ctrlKey || ev.metaKey) && ev.code === 'KeyF') { ev.preventDefault(); openSearch(); return }
  if ((ev.ctrlKey || ev.metaKey) && ev.code === 'KeyZ' && !ev.shiftKey && !inField) { ev.preventDefault(); doUndo(); return }
  if ((ev.ctrlKey || ev.metaKey) && (ev.code === 'KeyY' || (ev.code === 'KeyZ' && ev.shiftKey)) && !inField) { ev.preventDefault(); doRedo(); return }
  if (ev.key === 'Escape' && searchOpen.value) { closeSearch(); return }
  if (ev.key === 'Escape' && showCalendar.value) { showCalendar.value = false; return }
  if (ev.key === 'Escape' && descReaderNode.value) { descReaderNode.value = null; return }
  if (ev.key === 'Escape' && viewImage.value) { viewImage.value = ''; return }
  if ((ev.ctrlKey || ev.metaKey) && ev.key === 's') { ev.preventDefault(); saveGraph() }
  if ((ev.ctrlKey || ev.metaKey) && ev.key === 'o') { ev.preventDefault(); loadGraph() }
  if ((ev.key === 'Delete' || ev.key === 'Backspace') && selectedNode.value && !ev.target.matches('input,textarea')) { ev.preventDefault(); deleteSelected() }
})

// Ctrl+V с картинкой в буфере — в открытую карточку (см. onPaste).
document.addEventListener('paste', onPaste)



// «Дом»: связь всегда уходит в выход ТОЙ СТОРОНЫ, к которой ближе целевая карточка
// (Ярослав 09.10.26: «карточки, которые к ней привязаны, чтобы они цеплялись к ближайшему
// выходу»). Слот = сторона: 0 слева, 1 справа, 2 сверху, 3 снизу. Если карточка переехала
// на другую сторону дома — связь перекладываем в выход этой стороны: сам link не трогаем,
// меняем только origin_slot (он входит в подпись графа, поэтому автосохранение подхватит).
function rehomeLinks() {
  if (!graph) return
  for (const n of (graph._nodes || [])) {
    if ((n.kind || 'task') !== 'device' || n.device !== 'home' || !n.outputs) continue
    for (let s = 0; s < n.outputs.length; s++) {
      const links = n.outputs[s].links
      if (!links || !links.length) continue
      for (const lid of links.slice()) {
        const l = graph.links[lid]
        if (!l) continue
        const tgt = graph.getNodeById(l.target_id)
        if (!tgt) continue
        const want = HOME_SIDES.indexOf(homeSideFor(n, tgt))
        if (want === s || want < 0) continue
        n.outputs[s].links = n.outputs[s].links.filter((x) => x !== lid)
        if (!Array.isArray(n.outputs[want].links)) n.outputs[want].links = []
        n.outputs[want].links.push(lid)
        l.origin_slot = want
      }
    }
  }
}

// Рамка активного окна: тонкая линия по периметру, толщина постоянна на экране (1 px).
function animate() {
  watchAutoSave()
  stepFollowLag()                     // «верёвочка»: подзадачи догоняют перетаскиваемую карточку
  rehomeLinks()                       // «Дом»: связи переезжают на ближайший выход
  if (liteCanvas) liteCanvas.draw()
  requestAnimationFrame(animate)
}

// Ждём, пока холст станет в layout, затем инициализируем LiteGraph (и поднимаем сохранённый граф).
onMounted(async () => {
  applyTheme(themeName.value)          // тема ставится до initCanvas: холст сразу создаётся в ней
  await claimTab()                     // одно окно: вторая вкладка сразу уходит в просмотр
  if (hadSavedTheme) pushThemeToServer(themeName.value)   // тему своего браузера отдаём телефону
  // Первый запуск после появления этой возможности: сервер темы ещё не знает — отдаём свою.
  fetch('/api/ui_state', { cache: 'no-store' }).then(r => r.json())
    .then(s => { if (s && (!s.theme || s.lang !== (lang.value === 'en' ? 'en' : 'ru'))) pushThemeToServer(themeName.value) }).catch(() => {})
  initCanvas().catch(e => console.error('[plannertate] init failed', e))
  document.addEventListener('mousedown', onDocMouseDownCloseHomeMenu, true)   // клик мимо меню «Дома» — закрыть
  loadLicense()                        // кнопку «Лицензия» показываем, только если её ещё не оплатили
  loadPhoneState()                     // первый запуск: предложить поставить приложение на телефон
  // Плашка обновления — через 5 секунд после запуска, чтобы проверка GitHub не тормозила
  // загрузку графа. Нет сети или версия та же — плашки просто не будет (29.11.26).
  updateBannerTimer = setTimeout(checkUpdateBanner, 5000)
})

// Переключение темы из сайдбара: и CSS-интерфейс, и отрисовка холста.
watch(themeName, (id) => { applyTheme(id); pushThemeToServer(id) })

// Тема отправляется не только при изменении: пока окно открыто, обновляем запись при возврате
// на вкладку и раз в пять минут. Так телефон рано или поздно получит верную тему сам, даже если
// страницу не перезагружали (разбор бага 03.10.26: без F5 тема не уезжала).
const themePushTimer = setInterval(() => pushThemeToServer(themeName.value), 5 * 60 * 1000)
document.addEventListener('visibilitychange', () => {
  if (!document.hidden) pushThemeToServer(themeName.value)
})

onBeforeUnmount(() => {
  clearInterval(themePushTimer)
  clearTimeout(updateBannerTimer)
  hideFileTip()
  document.removeEventListener('mousedown', onDocMouseDownCloseHomeMenu, true)
  if (canvasEl.value) {
    canvasEl.value.removeEventListener('mousemove', onCanvasHover)
    canvasEl.value.removeEventListener('mouseleave', hideFileTip)
    canvasEl.value.removeEventListener('wheel', onCanvasWheel)
    canvasEl.value.removeEventListener('mousedown', hideFileTip)
  }
  document.removeEventListener('pointermove', onDocMouseMove)
  document.removeEventListener('pointerup', onDocMouseUp)
  document.removeEventListener('pointerdown', onDocMouseDownCapture, true)
  if (removeTouchSupport) { removeTouchSupport(); removeTouchSupport = null }
  graph = null; liteCanvas = null
})
</script>

<template>
  <div class="app" :class="{ ro: readOnly }">
    <!-- Второе окно (14.11.26): граф только для просмотра, чтобы два окна не спорили за связи -->
    <div v-if="tabNotice" class="tab-lock">
      <div class="tab-lock-box">
        <div class="tab-lock-title">{{ t('tabLockTitle') }}</div>
        <p class="tab-lock-text">{{ t('tabLockText') }}</p>
        <div class="tab-lock-actions">
          <button class="btn primary" :disabled="tabBusy" @click="takeTab">{{ t('tabLockTake') }}</button>
          <button class="btn" @click="closeTabWindow">{{ t('tabLockClose') }}</button>
        </div>
      </div>
    </div>
    <!-- Сайдбар -->
    <aside class="side" :class="{ 'side-hidden': !sideOpen }">
      <div class="side-head">
        <!-- Название: на ПК — «О приложении»; поведение телефона остаётся прежним. -->
          <div class="logo" role="button" tabindex="0" :title="IS_PHONE ? t('licLogo') : (lang === 'en' ? 'About' : 'О приложении')"
               :aria-label="IS_PHONE ? t('licLogo') : (lang === 'en' ? 'About PlannerTaTe' : 'О приложении PlannerTaTe')"
               @click="openAppInfo" @keydown.enter.prevent="openAppInfo" @keydown.space.prevent="openAppInfo"><span class="lg-app">Planner</span><span class="lg-ma">Ta</span><span class="lg-te">Te</span></div>
          <button v-if="licenseDone === false" class="lic-btn" @click="showLicense = true">{{ t('licBtn') }}</button>
      </div>

      <button class="btn primary center" @click="onAddTask">{{ t('addTask') }}</button>
      <button class="btn center" @click="onAddNotify">{{ t('addNotify') }}</button>

      <div class="divider"></div>

      <!-- Интерфейс: 10 тем (палитры — src/themes.js, переменные — styles.css).
           Показываем только активную; остальные — в списке ниже (клик по фону закрывает). -->
      <div class="field">
        <label class="label">{{ t('themeLabel') }}</label>
        <div class="theme-picker">
          <button class="theme-trigger" :title="THEMES[themeName].hint" @click="toggleThemeList">
            <span class="theme-prev" :style="{ background: THEMES[themeName].preview.bg }">
              <span class="tp-card" :style="{ background: THEMES[themeName].preview.card, borderColor: THEMES[themeName].preview.border }"></span>
              <span class="tp-stripe" :style="{ background: THEMES[themeName].preview.stripe }"></span>
            </span>
            <span class="theme-name">{{ THEMES[themeName].label[lang] || THEMES[themeName].label.ru }}</span>
            <span class="theme-caret">▾</span>
          </button>
          <template v-if="themeOpen">
            <div class="theme-backdrop" @click="themeOpen = false"></div>
            <div ref="themePopEl" class="theme-pop">
              <button v-for="id in THEME_IDS" :key="id" class="theme-item"
                      :class="{ on: themeName === id }" :data-theme-key="id"
                      :title="THEMES[id].hint" @click="pickTheme(id)">
                <span class="theme-prev" :style="{ background: THEMES[id].preview.bg }">
                  <span class="tp-card" :style="{ background: THEMES[id].preview.card, borderColor: THEMES[id].preview.border }"></span>
                  <span class="tp-stripe" :style="{ background: THEMES[id].preview.stripe }"></span>
                </span>
                <span class="theme-name">{{ THEMES[id].label[lang] || THEMES[id].label.ru }}</span>
              </button>
            </div>
          </template>
        </div>

        <!-- «Своя» тема: настройки показываем только когда она выбрана -->
        <div v-if="themeName === CUSTOM_ID && customOpen" class="custom-theme">
          <label class="label">{{ t('thPalette') }}</label>
          <select class="select" :value="custom.base" @change="customSet({ base: $event.target.value })">
            <option v-for="id in THEME_IDS.filter(x => x !== CUSTOM_ID)" :key="id" :value="id">
              {{ THEMES[id].label[lang] || THEMES[id].label.ru }}
            </option>
          </select>

          <label class="label">{{ t('thFont') }}</label>
          <div class="font-picker">
            <button class="theme-trigger" @click="fontOpen = !fontOpen">
              <span class="fname" :style="custom.font ? { fontFamily: custom.font } : null">
                {{ custom.font || t('thFontPh') }}
              </span>
              <span class="theme-caret">▾</span>
            </button>
            <template v-if="fontOpen">
              <div class="theme-backdrop" @click="fontOpen = false"></div>
              <div class="font-pop">
                <input class="inp" v-model="fontQuery" :placeholder="t('thFontSearch')"
                       @keydown.enter="pickFont(fontQuery)">
                <div class="font-list">
                  <button class="theme-item" @click="pickFont('')">
                    <span class="theme-name">{{ t('thFontDef') }}</span>
                  </button>
                  <button v-for="f in fontShown" :key="f" class="theme-item"
                          :class="{ on: f === custom.font }" @click="pickFont(f)">
                    <span class="theme-name" :style="{ fontFamily: f }">{{ f }}</span>
                  </button>
                  <div v-if="!fontShown.length" class="font-empty">{{ t('thFontNone') }}</div>
                </div>
                <button class="btn center" :disabled="fontBusy" @click="loadSystemFonts">
                  {{ fontBusy ? '…' : t('thFontLoad') }}
                </button>
              </div>
            </template>
          </div>

          <label class="ct-check">
            <input type="checkbox" :checked="custom.weight >= 600"
                   @change="customSet({ weight: $event.target.checked ? 700 : 400 })">
            <span>{{ t('thWeight') }}</span>
          </label>
          <label class="ct-check">
            <input type="checkbox" :checked="custom.caps" @change="customSet({ caps: $event.target.checked })">
            <span>{{ t('thCaps') }}</span>
          </label>

          <button class="btn primary center" @click="customOpen = false">{{ t('thSave') }}</button>
        </div>
      </div>

      <div class="divider"></div>

      <!-- Выбор языка перенесён в один ряд с кнопкой «Свернуть» (просьба Ярослава 03.10.26):
           кнопка слева, язык справа; подпись «Язык» убрана — и так понятно, что это язык. -->

      <!-- Кнопка «Сохранить» убрана 01.10.26 (просьба Ярослава): автосохранение включено,
           а Ctrl+S на всякий случай остался. -->

      <button class="btn" @click="toggleReminderList"><span class="emo">⏰</span> {{ t('notify') }}</button>
      <button class="btn" @click="toggleCalendar"><span class="emo">📅</span> {{ t('calBtn') }}</button>

      <!-- Подпись «PlannerTaTe v0.5 — LiteGraph / Прямоугольные узлы + коннекторы» удалена 01.10.26
           по просьбе Ярослава. -->

      <!-- Низ панели: кнопка «Свернуть» и подсказка по управлению карточками.
           Кнопка именно здесь: панель карточки (правый клик) перекрывает ВЕРХ сайдбара. -->
      <div class="side-foot">
        <!-- Установка на телефон — доступна в любой момент (03.10.26). Оформление — общий класс
             .btn, как у «Списка напоминаний»: раньше своя раскраска в светлых темах сливалась
             с фоном панели (просьба Ярослава 03.10.26). -->
        <button class="btn" @click="openInstall('phone')"><span class="emo">📱</span> {{ t('phoneBtn') }}</button>
        <button class="btn" @click="openInstall('tablet')"><span class="emo">📟</span> {{ t('phoneBtnTab') }}</button>

        <!-- «Установить MCP на Hermes» (06.10.26, просьба Ярослава): готовое сообщение с файлами —
             его копируют и отправляют Hermes, тот подключает сервер сам. -->
        <button class="btn" @click="openMcpPanel"><span class="emo mcp-girl" aria-hidden="true"></span> {{ t('mcpBtn') }}</button>
        <!-- Отдельная кнопка MCP для Codex (23.11.26): свой сервер, автономный exe -->
        <button class="btn" @click="openMcpCodexPanel"><span class="emo mcp-codex-ico" aria-hidden="true"></span> {{ t('mcpCodexBtn') }}</button>

        <div class="foot-row">
          <button v-if="!readOnly" class="icon-btn" :title="t('backupTitle')" @click="makeBackup"><span class="emo">💾</span></button>
          <button v-if="!readOnly" class="icon-btn" :title="t('restoreTitle')" @click="showRestore = true"><span class="emo">♻️</span></button>
          <span class="lang-lbl">{{ t('lang_label') }}</span>
          <select v-model="lang" class="select lang-sel">
            <option value="ru">Русский</option>
            <option value="en">English</option>
          </select>
        </div>
        <div class="side-hint">
          <div v-for="(h, i) in t('selectHint')" :key="i" class="hint-line">{{ h }}</div>
        </div>
        <!-- «Свернуть» — в САМОМ НИЗУ панели (просьба Ярослава 04.10.26): в одном ряду
             с копией и выбором языка ей не хватало места. -->
        <button class="collapse-btn" @click="setSideOpen(false)">‹ {{ t('collapse') }}</button>
      </div>
    </aside>

    <!-- Кнопка на левой кромке: возвращает свёрнутую панель -->
    <button v-if="!sideOpen" class="side-restore" :title="t('expand')" @click="setSideOpen(true)">›</button>

    <!-- Подсказка у значка ссылки: имя файла и путь целиком. Позиция — по курсору (fixed),
       кликам не мешает (pointer-events: none). -->
    <div v-if="fileTip" class="file-tip" :style="{ left: fileTip.x + 'px', top: fileTip.y + 'px' }">
    <b>{{ fileTip.name }}</b>
    <span>{{ fileTip.path }}</span>
    </div>

    <!-- Холст -->
    <div id="canvasWrap" class="canvas-wrap">
      <canvas id="canvasEl" ref="canvasEl"></canvas>
      <LiteInspector v-if="selectedNode && selectedNode.kind !== 'notify' && selectedNode.kind !== 'device'" :node="selectedNode" :lang="lang" :x="inspectorPos.x" :y="inspectorPos.y" @delete="deleteSelected" @save="saveAndCloseInspector" @notify="inspAddNotify" @change="onNodeChange" @view="viewImage = $event" @image="attachImage(selectedNode, $event)"
                 @pick="pickFileLink(selectedNode)" @open="(p) => openFileLink(p, selectedNode)" />
      <!-- Напоминание редактируется СВОЕЙ панелью: нет подзадач, рисунка и статуса; есть дата/время,
           повторения, каналы доставки, и поля «Задача»/«Описание» — редактируемые (08.10.26). -->
      <ReminderPanel v-else-if="selectedNode && selectedNode.kind !== 'device'" :node="selectedNode" :lang="lang" :x="inspectorPos.x" :y="inspectorPos.y" :devices="devices" @add-device="onAddDevice" @delete="deleteSelected" @save="saveAndCloseInspector" @change="onNodeChange" />
      <!-- Панель лицензии: «Оцените приложение», четыре строки с выбором, внизу сумма и «Оплатить». -->
    <LicensePanel v-if="showLicense" :lang="lang" :x="24" :y="70"
                  @close="showLicense = false" @pay="onLicensePay" />
    <!-- Установка на телефон: свой адрес в сети, QR-код, ключ (03.10.26) -->
    <PhoneInstallPanel v-if="showPhone" :lang="lang" :device="installDevice" :state="phoneState" :x="24" :y="70"
                       @close="showPhone = false" @refresh="loadPhoneState" />
    <!-- Восстановление графа из резервной копии (04.10.26) -->
    <RestorePanel v-if="showRestore" :lang="lang" :x="24" :y="70"
                  @close="showRestore = false" @restore="doRestore" />

    <!-- Меню «Дома» по правому клику (Ярослав 09.10.26): две кнопки — добавить/убрать фон.
         «Убрать фон» неактивна, пока фона нет. -->
    <div v-if="homeMenu" class="home-menu" :style="{ left: homeMenu.x + 'px', top: homeMenu.y + 'px' }">
      <button @click="homeAddBackground"><span class="hm-ico">🖼</span>{{ t('homeBgAdd') }}</button>
      <button :disabled="!homeMenu.node.image" @click="homeRemoveBackground"><span class="hm-ico">✕</span>{{ t('homeBgRemove') }}</button>
    </div>

    <!-- Своё устройство уведомлений (29.11.26): правый клик по новой плитке — переименовать
         или удалить. У «Смартфона» и «Планшета» этой панели нет. -->
    <div v-if="devicePanel" class="dev-panel" :style="{ left: devicePanel.x + 'px', top: devicePanel.y + 'px' }">
      <div class="dev-head">📱 {{ t('devPanelTitle') }}</div>
      <input class="dev-inp" type="text" :value="devicePanelName" :placeholder="t('devNamePlaceholder')"
             @input="devicePanelName = $event.target.value" @keydown.enter.prevent="saveDevicePanel" />
      <div class="dev-types">
        <label class="dev-type"><input type="radio" value="phone" :checked="devicePanel.node.deviceType !== 'tablet'"
                 @change="devicePanel.node.deviceType = 'phone'; onNodeChange(); saveGraph(true)" />{{ t('devTypePhone') }}</label>
        <label class="dev-type"><input type="radio" value="tablet" :checked="devicePanel.node.deviceType === 'tablet'"
                 @change="devicePanel.node.deviceType = 'tablet'; onNodeChange(); saveGraph(true)" />{{ t('devTypeTablet') }}</label>
      </div>
      <div class="dev-btns">
        <button class="sb-save" @click="saveDevicePanel">{{ t('devSaveBtn') }}</button>
        <button class="sb-del" @click="deleteDeviceFromPanel">{{ t('devDelete') }}</button>
      </div>
    </div>

    <!-- Ярослав 23.10.26: окно поиска по карточкам (Ctrl+F). Совпавшие подсвечиваются
         на холсте жёлтым кольцом, клик по строке — прыжок к карточке. -->
    <div v-if="searchOpen" class="search-box">
      <div class="sb-head">
        <input ref="searchInput" v-model="searchQ" class="sb-input" :placeholder="t('searchPh')"
               @input="runSearch" @keydown.enter.prevent="jumpToNode(searchHits[0])" />
        <button class="sb-close" :aria-label="t('searchClose')" @click="closeSearch">×</button>
      </div>
      <div v-if="searchQ.trim()" class="sb-list">
        <button v-for="n in searchHits" :key="n.id" class="sb-item" @click="jumpToNode(n)">
          <span class="sb-t">{{ n.title || t('taskTitle') }}</span>
          <span v-if="n.description" class="sb-d">{{ n.description }}</span>
        </button>
        <div v-if="!searchHits.length" class="sb-empty">{{ t('searchNothing') }}</div>
      </div>
    </div>

    <!-- Ярослав 22.10.26: панель рамки правой кнопки по пустому месту: «Создать область»
         + палитра цвета. Сама рамка (пунктирный прямоугольник) рисуется на холсте. -->
    <div v-if="areaPanel" class="area-menu" :style="{ left: areaPanel.px + 'px', top: areaPanel.py + 'px' }">
      <div class="am-title">{{ t('areaCreate') }}</div>
      <div class="am-swatches">
        <button v-for="c in AREA_COLORS" :key="c" class="am-swatch"
                :class="{ on: areaColor === c }" :style="{ background: c }"
                :aria-label="c" @click="pickAreaColor(c)"></button>
      </div>
      <button class="am-create" :disabled="readOnly" @click="createArea">{{ t('areaCreate') }}</button>
      <div class="am-hint">{{ t('areaHint') }}</div>
    </div>

    <!-- Ярослав 22.10.26: правый клик по готовой области — сменить цвет (образец
         применяется сразу) или удалить кнопкой «Удалить область». -->
    <div v-if="areaEdit" class="area-menu" :style="{ left: areaEdit.px + 'px', top: areaEdit.py + 'px' }">
      <div class="am-title">{{ t('areaEditTitle') }}</div>
      <div class="am-swatches">
        <button v-for="c in AREA_COLORS" :key="c" class="am-swatch"
                :class="{ on: areaEdit.color === c }" :style="{ background: c }"
                :aria-label="c" @click="areaPickColor(c)"></button>
      </div>
      <button class="am-create am-del" :disabled="readOnly" @click="areaDelete">{{ t('areaDelete') }}</button>
    </div>

    <AboutPanel v-if="showAbout && !IS_PHONE" :lang="lang" :prepare-update="prepareDesktopUpdate"
                @close="showAbout = false" @openlink="openUrl" />

    <!-- Плашка обновления (29.11.26): проверка при запуске, «больше не напоминать» хранится
         на сервере для конкретной версии; при открытом окне «О приложении» не мешает. -->
    <div v-if="updateBanner && !updateBannerHidden && !showAbout && !IS_PHONE"
         class="upd-banner" role="status" data-testid="update-banner">
      <span class="upd-ico">⬆</span>
      <span class="upd-text">{{ bannerText() }}<span v-if="bannerSize()" class="upd-size"> · {{ bannerSize() }}</span></span>
      <button class="upd-go" data-testid="update-banner-go" @click="openUpdatesFromBanner">
        {{ updateBanner.state === 'ready' ? t('updBannerInstall') : t('updBannerUpdate') }}
      </button>
      <label class="upd-mute" :title="t('updBannerMuteHint')">
        <input type="checkbox" :disabled="updateBannerBusy" data-testid="update-banner-mute"
               @change="muteUpdateBanner" />
        <span>{{ t('updBannerMute') }}</span>
      </label>
      <button class="upd-close" :title="t('updBannerHide')" :aria-label="t('updBannerHide')"
              data-testid="update-banner-close" @click="updateBannerHidden = true">×</button>
    </div>

    <!-- Окно первого запуска: предлагаем поставить приложение на телефон -->
    <div v-if="showPhoneAsk" class="phone-ask-wrap">
      <div class="phone-ask">
        <div class="phone-ask-q">{{ t('phoneAsk') }}</div>
        <div class="phone-ask-btns">
          <button class="phone-ask-yes" @click="phoneAskYes">{{ t('phoneAskYes') }}</button>
          <button class="phone-ask-later" @click="phoneAskLater">{{ t('phoneAskLater') }}</button>
        </div>
      </div>
    </div>

    <!-- «Установить MCP на Hermes»: статус и готовое сообщение для Hermes (06.10.26) -->
    <div v-if="showMcp" class="phone-ask-wrap" @click.self="showMcp = false">
      <div class="phone-ask mcp-ask">
        <div class="phone-ask-q">{{ t('mcpTitle') }}</div>
        <div class="mcp-status" :class="{ ok: mcpInfo && mcpInfo.installed }">
          {{ mcpInfo == null ? t('mcpChecking') : (mcpInfo.installed ? t('mcpInstalled') : t('mcpNotInstalled')) }}
        </div>
        <div class="mcp-about">{{ t('mcpAbout') }}</div>
        <pre v-if="mcpInfo && mcpInfo.text" class="mcp-text">{{ mcpInfo.text }}</pre>
        <div class="phone-ask-btns">
          <button v-if="mcpInfo && mcpInfo.text" class="phone-ask-yes" @click="copyMcpText">{{ t('mcpCopy') }}</button>
          <button class="phone-ask-later" @click="showMcp = false">{{ t('close') }}</button>
        </div>
      </div>
    </div>

    <!-- «Установить MCP на Codex»: ОТДЕЛЬНОЕ окно со своей кнопкой в панели (23.11.26).
         Сервер — автономный exe, Hermes и Python на машине не нужны. -->
    <div v-if="showMcpCodex" class="phone-ask-wrap" @click.self="showMcpCodex = false">
      <div class="phone-ask mcp-ask">
        <div class="phone-ask-q">{{ t('mcpCodexTitle') }}</div>
        <div class="mcp-status" :class="{ ok: codexInfo && codexInfo.installed }">
          {{ codexInfo == null ? t('mcpChecking')
             : (!codexInfo.available ? t('mcpCodexNoCodex')
                : (codexInfo.installed ? t('mcpCodexInstalled') : t('mcpCodexNotInstalled'))) }}
        </div>
        <div class="mcp-about">{{ t('mcpCodexAbout') }}</div>
        <pre v-if="codexInfo && codexInfo.command" class="mcp-text">{{ codexInfo.command }}</pre>
        <div class="phone-ask-btns">
          <button v-if="codexInfo && codexInfo.available" class="phone-ask-yes"
                  :disabled="codexBusy" @click="installCodexMcp">
            {{ codexBusy ? t('mcpCodexInstalling') : t('mcpCodexBtn') }}
          </button>
          <button class="phone-ask-later" @click="showMcpCodex = false">{{ t('close') }}</button>
        </div>
      </div>
    </div>

    <!-- Список напоминаний: таблица всех напоминаний. Заменил прежнюю панель отправки
           в Telegram/Макс (NotifyPanel.vue больше не открывается — файл оставлен). -->
      <div class="rlist-wrap">
        <ReminderList v-if="showNotify" :lang="lang" :rows="reminderRows"
                      @close="showNotify = false" @delete="deleteReminder" @reveal="revealReminder" />
      </div>

      <!-- Календарь (Ярослав 15.10.26): два месяца, плашки карточек по дням; клик по дню —
           вертикальный список карточек дня в полный размер; клик по карточке — показать на поле
           (revealReminder работает по любому id узла, не только напоминания). -->
      <div v-if="showCalendar" class="cal-wrap" @click.self="showCalendar = false">
        <CalendarPanel :lang="lang" :rows="calendarRows" :read-only="readOnly"
                       @close="showCalendar = false"
                       @reveal="(id) => { revealReminder(id, false); showCalendar = false }"
                       @move="moveCardDue" />
      </div>

      <!-- Пометка «только просмотр» (сохранённая копия на телефоне/планшете) -->
      <!-- Пометка «только просмотр»: на телефоне/планшете прячем её, когда открыта боковая
           панель — там она перекрывается панелью (просьба Ярослава 04.10.26). -->
      <div v-if="readOnly && !sideOpen" class="ro-badge">{{ t('roNotice') }}</div>

    <!-- Просмотр рисунка на весь экран: клик по фону или Esc закрывает -->
      <!-- Полноэкранная читалка описания: открывается кнопкой-лупой на карточке (телефон) -->
      <DescReader v-if="descReaderNode" :title="String(descReaderNode.title || '')"
                  :text="String(descReaderNode.description || '')" :lang="lang"
                  :editable="!IS_PHONE && !readOnly"
                  @openlink="openUrl" @save="saveReaderDesc" @close="descReaderNode = null" />

      <div v-if="viewImage" class="img-modal" @click="viewImage = ''">
        <img :src="viewImage" alt="" />
      </div>
    </div>
  </div>
  <!-- Плашка сообщений (например, «Не удалось сохранить»): не блокирует работу. -->
  <div v-if="toastMsg" class="toast">{{ toastMsg }}</div>
</template>

<style>
/* Своей раскраски у кнопки установки на телефон больше нет (03.10.26). Была .phone-btn с
   background: var(--card) — в светлых темах этот цвет совпадает с фоном панели, и кнопка
   становилась невидимой. Теперь это обычный .btn, как у «Списка напоминаний»: цвета берутся
   из темы (--btn-bg / --btn-text / --btn-border), поэтому кнопка видна в любой теме. */

/* Окно первого запуска «Установить приложение на телефон Android?» */
.phone-ask-wrap {
  position: fixed;
  inset: 0;
  background: rgba(0, 0, 0, 0.35);
  display: flex;
  align-items: center;
  justify-content: center;
  z-index: 60;
}
.phone-ask {
  max-width: 420px;
  padding: 22px 22px 16px;
  border-radius: 14px;
  /* Цвета — из темы приложения (06.10.26, просьба Ярослава): как у панелей (.inspector/.ph).
     Раньше здесь стояли имена --card/--border/--foreground, которых нет ни в одной теме, —
     окно всегда рисовалось запасными тёмными цветами и выбивалось из светлых тем. */
  background: var(--panel-bg, #2a2a2e);
  border: 1px solid var(--panel-border, rgba(127, 127, 127, 0.35));
  color: var(--text, #e8e8e8);
  box-shadow: var(--panel-shadow, 0 18px 48px rgba(0, 0, 0, 0.45));
  backdrop-filter: var(--panel-blur, none);
}
.phone-ask-q { font-size: 16px; line-height: 1.4; margin-bottom: 16px; }
.phone-ask-btns { display: flex; gap: 10px; justify-content: flex-end; }
.phone-ask-yes, .phone-ask-later {
  padding: 9px 16px;
  border-radius: 10px;
  font-size: 14px;
  cursor: pointer;
}
/* Кнопки меню — в цветах темы, как .btn.primary / .btn (06.10.26, просьба Ярослава). */
.phone-ask-yes {
  border: none; font-weight: 600;
  background: linear-gradient(135deg, var(--accent), var(--accent2));
  color: var(--primary-text, #fff);
  box-shadow: var(--shadow-primary);
}
.phone-ask-yes:hover { filter: brightness(1.1); }
.phone-ask-later {
  border: 1px solid var(--btn-border, rgba(127, 127, 127, 0.4));
  background: var(--btn-bg, transparent);
  color: var(--btn-text, #e8e8e8);
}
.phone-ask-later:hover { background: var(--btn-hover, rgba(127, 127, 127, 0.15)); }
/* Окно «Установить MCP на Hermes» (06.10.26): шире обычного, текст сообщения — моноширинный */
.mcp-ask { max-width: 640px; }
.mcp-status { font-size: 13px; color: #e08a3c; margin-bottom: 8px; }
.mcp-status.ok { color: #7bc67b; }
.mcp-about { font-size: 13px; line-height: 1.45; color: var(--muted, #99a0c0); margin-bottom: 10px; }
/* Значок «Hermes» у кнопки MCP (06.10.26, просьба Ярослава): чёрно-белая «девочка» из логотипа
   Hermes. Цвет берём от текста кнопки (маска + currentColor) — читается в любой из тем. */
.mcp-girl {
  display: inline-block; width: 1.15em; height: 1.15em; background: currentColor;
  vertical-align: -0.18em;
  -webkit-mask: url(/hermes-girl.png) center / contain no-repeat;
  mask: url(/hermes-girl.png) center / contain no-repeat;
}
/* Официальный значок приложения Codex у его кнопки MCP (23.11.26): взят из ресурсов
   Codex (chatgpt-app-dark.ico), альфа-канал → маска. Один файл читается и на тёмной,
   и на светлой теме — цвет берётся от текста кнопки, как у значка Hermes. */
.mcp-codex-ico {
  display: inline-block; width: 1.15em; height: 1.15em; background: currentColor;
  vertical-align: -0.18em;
  -webkit-mask: url(/codex-mark.png) center / contain no-repeat;
  mask: url(/codex-mark.png) center / contain no-repeat;
}
.mcp-text {
  white-space: pre-wrap; word-break: break-word; text-align: left;
  font: 12px/1.5 ui-monospace, Consolas, monospace;
  background: var(--input-bg, rgba(127, 127, 127, 0.10));
  border: 1px solid var(--input-border, rgba(127, 127, 127, 0.35));
  border-radius: 8px; padding: 10px; margin: 0 0 14px 0;
  max-height: 300px; overflow: auto;
}
/* Все стили интерфейса — в src/styles.css (переменные трёх тем + классы).
   Здесь оставлено только то, что относится к самому компоненту. */
canvas#canvasEl { width: 100%; height: 100%; display: block; touch-action: none; }

/* Подсказка у значка ссылки: имя файла и путь целиком (Ярослав 03.10.26).
   Позиция — fixed, по курсору; pointer-events: none, чтобы не мешать клику по значку. */
.file-tip {
  position: fixed; z-index: 60; pointer-events: none; max-width: 360px;
  padding: 5px 8px; border-radius: 6px;
  background: var(--input-bg); border: 1px solid var(--input-border);
  box-shadow: 0 4px 14px rgba(0, 0, 0, .3);
  font-size: 11px; line-height: 1.35; color: var(--text);
}
.file-tip b { display: block; font-weight: 600; word-break: break-all; }
.file-tip span { display: block; margin-top: 2px; font-size: 10px; color: var(--muted); word-break: break-all; }
/* Второе окно (14.11.26): плашка «только просмотр» в стиле панелей приложения */
.tab-lock { position: fixed; inset: 0; z-index: 100000; background: rgba(0,0,0,.55); display: flex; align-items: center; justify-content: center; padding: 20px; }
.tab-lock-box { max-width: 540px; width: 100%; background: var(--panel-bg); border: 1px solid var(--panel-border); box-shadow: var(--panel-shadow); backdrop-filter: var(--panel-blur); border-radius: 16px; padding: 22px 24px; color: var(--text); }
.tab-lock-title { font-size: 18px; font-weight: 700; margin-bottom: 8px; }
.tab-lock-text { font-size: 14px; line-height: 1.45; color: var(--muted); margin: 0 0 18px; }
.tab-lock-actions { display: flex; gap: 10px; flex-wrap: wrap; }
</style>
