<script setup>
import { computed, ref } from 'vue'
import { L18N, MONTHS, WD_SHORT } from '../i18n.js'

/* Календарь — открывается кнопкой «📅 Календарь» в сайдбаре (просьба Ярослава 15.10.26).
   Показывает ДВА месяца сразу (текущий + следующий), стрелки листают, «Сегодня» возвращает.
   В дне — до восьми цветных плашек в цвет карточек: сетка на 4 колонки, полоска задачи
   = 2 колонки, кружок напоминания = 1 (Ярослав 15.10.26: «два кружка могут занимать одно
   место»; если плашек больше — счётчик «+N»);
   наведение на плашку — увеличенная настоящая
   карточка (картинку готовит App.vue: renderCardImage, offscreen LiteGraph); клик по дню —
   вертикальный список карточек этого дня в полный размер. Клик по карточке списка — показать
   её на поле (reveal). В календарь идут задачи и напоминания с заполненным сроком (due) —
   напоминания узкой карточкой «под время»; строки приходят готовыми из App.vue (buildCalendarRows). */
const props = defineProps({
  lang: { type: String, default: 'ru' },
  rows: { type: Array, default: () => [] },   // {id, due, color, w, h, img}
  readOnly: { type: Boolean, default: false }, // окно-просмотр: срок переносить нельзя
})
const emit = defineEmits(['close', 'reveal', 'move'])

const loc = computed(() => (props.lang === 'en' ? 'en' : 'ru'))
function t(k) {
  const d = L18N[loc.value]
  return d[k] || k
}

// Прозрачная рамка вокруг карточки в картинке (должна совпадать с CARD_PAD в App.vue):
// картинку показываем с этим запасом, чтобы свечение темы не обрезалось.
const IMG_PAD = 16

const now = new Date()
function isoOf(y, m, d) { return `${y}-${String(m + 1).padStart(2, '0')}-${String(d).padStart(2, '0')}` }
const todayIso = isoOf(now.getFullYear(), now.getMonth(), now.getDate())

// Первый из двух показываемых месяцев.
const base = ref({ y: now.getFullYear(), m: now.getMonth() })
function shift(delta) {
  const d = new Date(base.value.y, base.value.m + delta, 1)
  base.value = { y: d.getFullYear(), m: d.getMonth() }
}
function goToday() {
  base.value = { y: now.getFullYear(), m: now.getMonth() }
  day.value = ''
}

const cap = (s) => s.charAt(0).toUpperCase() + s.slice(1)

const months = computed(() => {
  const out = []
  for (let i = 0; i < 2; i++) {
    const d = new Date(base.value.y, base.value.m + i, 1)
    const y = d.getFullYear(), m = d.getMonth()
    const lead = (d.getDay() + 6) % 7                 // неделя с ПОНЕДЕЛЬНИКА (WD_SHORT так же)
    const days = new Date(y, m + 1, 0).getDate()
    const cells = []
    for (let k = 0; k < lead; k++) cells.push(null)
    for (let dd = 1; dd <= days; dd++) cells.push({ iso: isoOf(y, m, dd), d: dd })
    // Сетка ВСЕГДА шесть рядов (Ярослав 15.10.26: «всегда шесть рядов, чтобы высота не гуляла»):
    // пустые хвосты до 42 ячеек.
    while (cells.length % 7) cells.push(null)
    while (cells.length < 42) cells.push(null)
    out.push({ label: `${cap(MONTHS[loc.value][m])} ${y}`, cells })
  }
  return out
})

// Группировка карточек по дате срока.
const byDay = computed(() => {
  const m = new Map()
  for (const r of props.rows) {
    let a = m.get(r.due)
    if (!a) { a = []; m.set(r.due, a) }
    a.push(r)
  }
  return m
})
const day = ref('')                                  // '' — режим месяцев, иначе iso-дата дня
function openDay(iso) {
  if (!byDay.value.has(iso)) return
  // Гасим увеличную плашку: клик по дню часто приходится по плашке, её mouseleave при
  // перерисовке не выстрелит — и призрак карточки наехал бы на список дня (замер 15.10.26).
  hover.value = null
  day.value = iso
}
const chips = (iso) => byDay.value.get(iso) || []   // пустые дни: [] а не undefined (иначе .slice падает)
// В ячейке дня восемь мест: 2×4 ряда. До восьми — все плашки; больше — семь и счётчик «+N»
// в восьмом месте, чтобы рядов всегда было четыре и высота ячейки не менялась.
const shownChips = (iso) => { const a = chips(iso); return a.length > 8 ? a.slice(0, 7) : a }

// Список дня: напоминание встаёт СПРАВА от карточки, к которой привязано связью
// (Ярослав 15.10.26: «просто размещать карточку и напоминания справа от неё», линий не рисуем).
const dayGroups = computed(() => {
  const list = chips(day.value)
  const rems = list.filter(r => r.notify)
  const used = new Set()
  const out = []
  for (const r of list) {
    if (r.notify) continue
    const kids = rems.filter(k => k.parent === r.id && !used.has(k.id))
    kids.forEach(k => used.add(k.id))
    out.push({ main: r, kids })
  }
  for (const k of rems) if (!used.has(k.id)) out.push({ main: k, kids: [] })   // висящие — отдельно
  return out
})

function dayLabel(iso) {
  const [y, m, d] = iso.split('-').map(Number)
  const dt = new Date(y, m - 1, d)
  return `${d} ${cap(MONTHS[loc.value][m - 1])} ${y}, ${WD_SHORT[loc.value][(dt.getDay() + 6) % 7]}`
}

// Увеличенная карточка при наведении на плашку: картинка уже отрендерена App.vue.
// Позиция (просьба Ярослава 29.11.26): НЕ у края экрана, а рядом с плашкой —
//   • день в первых трёх неделях месяца → карточка ПОД плашкой (число сверху не закрывает);
//   • день в последних неделях → карточка НАД плашкой (иначе уходила бы за нижний край).
// По горизонтали центрируем по плашке и держим в пределах окна.
// Превью уезжает в <Teleport to="body">: внутри календаря оно меняло его прокрутку и
// заставляло окно «дёргаться» (баг Ярослава 29.11.26).
const hover = ref(null)
function onChipEnter(ev, r) {
  if (drag.value) return                      // идёт перенос — превью не показываем
  const rc = ev.currentTarget.getBoundingClientRect()
  const pw = r.w + IMG_PAD * 2, ph = r.h + IMG_PAD * 2
  // Ряд ячейки в сетке месяца: 0 — первая неделя. В сетке 7 колонок.
  const cell = ev.currentTarget.closest('.cal-cell')
  const row = cell && cell.parentElement ? Math.floor([...cell.parentElement.children].indexOf(cell) / 7) : 0
  let x = rc.left + rc.width / 2 - pw / 2
  let y = row <= 2 ? rc.bottom + 8 : rc.top - ph - 8
  // Не влезает снизу — показываем сверху; не влезает сверху — снизу.
  if (y + ph > window.innerHeight - 6) y = rc.top - ph - 8
  if (y < 6) y = rc.bottom + 8
  if (x + pw > window.innerWidth - 6) x = window.innerWidth - pw - 6
  if (x < 6) x = 6
  if (y + ph > window.innerHeight - 6) y = window.innerHeight - ph - 6
  if (y < 6) y = 6
  hover.value = { row: r, x, y }
}

// --- Перенос срока карточки перетаскиванием плашки (Ярослав 01.12.26, версия 2.3) ------------
// Плашку дня — полоску задачи или кружок напоминания — можно перетащить на другой день:
// у карточки меняется ТОЛЬКО дата срока (App.vue: moveCardDue). Клик без движения работает
// как раньше — открывает день. Порог движения 4 px, как у клика по видео-карточке на холсте.
const DRAG_PX = 4
const drag = ref(null)        // { id, due, color, notify, w, h, x, y, target }
let press = null              // { r, iso, x0, y0, w, h }
let suppressClick = false     // клик, который браузер выдаёт после переноса, день не открывает

function onChipDown(ev, r, iso) {
  if (props.readOnly) return                     // окно-просмотр данные не меняет
  if (ev.button !== undefined && ev.button !== 0) return
  // Протяжка мышью не должна «выделять» цифры дат, как при выделении текста на странице
  // (баг Ярослава 01.12.26). Снимаем уже начатое выделение; новому не даёт начаться
  // user-select: none на .cal в стилях.
  const sel = window.getSelection && window.getSelection()
  if (sel && sel.rangeCount) sel.removeAllRanges()
  const rc = ev.currentTarget.getBoundingClientRect()
  press = { r, iso, x0: ev.clientX, y0: ev.clientY, w: rc.width, h: rc.height }
  window.addEventListener('pointermove', onChipMove)
  window.addEventListener('pointerup', onChipUp)
  window.addEventListener('pointercancel', onChipUp)
}

// День под точкой экрана: пустая клетка-заглушка и место вне календаря дают '' — перенос отменяется.
function dayAt(x, y) {
  const el = document.elementFromPoint(x, y)
  const cell = el && el.closest ? el.closest('.cal-cell') : null
  return (cell && cell.dataset && cell.dataset.iso) || ''
}

function onChipMove(ev) {
  if (!press) return
  if (!drag.value) {
    if (Math.abs(ev.clientX - press.x0) < DRAG_PX && Math.abs(ev.clientY - press.y0) < DRAG_PX) return
    hover.value = null                           // увеличенное превью на время переноса не нужно
    drag.value = { id: press.r.id, due: press.iso, color: press.r.color, notify: !!press.r.notify,
                   w: press.w, h: press.h, x: ev.clientX, y: ev.clientY, target: press.iso }
    document.body.style.cursor = 'grabbing'
  }
  drag.value.x = ev.clientX
  drag.value.y = ev.clientY
  drag.value.target = dayAt(ev.clientX, ev.clientY)
}

function endChipPress() {
  window.removeEventListener('pointermove', onChipMove)
  window.removeEventListener('pointerup', onChipUp)
  window.removeEventListener('pointercancel', onChipUp)
}

function onChipUp(ev) {
  const d = drag.value
  endChipPress()
  press = null
  document.body.style.cursor = ''
  if (!d) return
  drag.value = null
  // Клик, который браузер выдаст после pointerup, день не открывает (флаг снимается сам).
  suppressClick = true
  setTimeout(() => { suppressClick = false }, 300)
  const iso = d.target || dayAt(ev.clientX, ev.clientY) || ''
  if (iso && iso !== d.due) emit('move', { id: d.id, due: iso })
}

function onChipClick(iso) {
  if (suppressClick) { suppressClick = false; return }
  openDay(iso)
}
</script>

<template>
  <div class="cal" :class="{ daymode: !!day }">
    <div class="cal-head">
      <div class="cal-title"><span class="emo">📅</span> {{ t('calTitle') }}</div>
      <template v-if="!day">
        <button class="cal-nav" title="‹" @click="shift(-1)">‹</button>
        <button class="cal-nav" title="›" @click="shift(1)">›</button>
        <button class="cal-today" @click="goToday">{{ t('calToday') }}</button>
      </template>
      <button class="cal-x" :title="t('close')" @click="emit('close')">✕</button>
    </div>

    <!-- Режим месяцев: два месяца рядом -->
    <div v-if="!day" class="cal-body">
      <div class="cal-hint">{{ t('calHint') }}</div>
      <div class="cal-months">
        <div v-for="(mo, mi) in months" :key="mi" class="cal-month">
          <div class="cal-mtitle">{{ mo.label }}</div>
          <div class="cal-wd"><span v-for="(w, wi) in WD_SHORT[loc]" :key="wi">{{ w }}</span></div>
          <div class="cal-grid">
            <div v-for="(cell, ci) in mo.cells" :key="ci" class="cal-cell"
                 :class="{ empty: !cell, today: cell && cell.iso === todayIso,
                          has: cell && byDay.has(cell.iso),
                          drop: cell && drag && drag.target === cell.iso }"
                 :data-iso="cell ? cell.iso : ''"
                 @click="cell && openDay(cell.iso)">
              <template v-if="cell">
                <div class="cal-date">{{ cell.d }}</div>
                <div class="cal-chips">
                  <i v-for="r in shownChips(cell.iso)" :key="r.id" class="cal-chip"
                     :class="{ rem: r.notify, dragging: drag && drag.id === r.id }"
                     :style="{ background: r.color || 'var(--muted)' }"
                     @mouseenter="onChipEnter($event, r)" @mouseleave="hover = null"
                     @pointerdown="onChipDown($event, r, cell.iso)"
                     @click.stop="onChipClick(cell.iso)"></i>
                  <span v-if="chips(cell.iso).length > 8" class="cal-more">+{{ chips(cell.iso).length - 7 }}</span>
                </div>
              </template>
            </div>
          </div>
        </div>
      </div>
      <div v-if="!rows.length" class="cal-nodata">{{ t('calNoDue') }}</div>
    </div>

    <!-- Режим дня: все карточки дня вертикальным списком в полный размер (Ярослав 15.10.26) -->
    <div v-else class="cal-day">
      <div class="cal-daybar">
        <button class="cal-back" @click="day = ''">‹ {{ t('calBack') }}</button>
        <div class="cal-daytitle">{{ dayLabel(day) }}</div>
        <div class="cal-count">{{ chips(day).length }}</div>
      </div>
      <div v-if="!chips(day).length" class="cal-nodata">{{ t('calDayEmpty') }}</div>
      <div v-else class="cal-daylist">
        <div v-for="g in dayGroups" :key="g.main.id" class="cal-row">
          <img class="cal-card" :data-id="g.main.id" :src="g.main.img" :title="t('calReveal')"
               :style="{ width: (g.main.w + IMG_PAD * 2) + 'px', height: (g.main.h + IMG_PAD * 2) + 'px' }"
               @click="emit('reveal', g.main.id)" />
          <img v-for="r in g.kids" :key="r.id" class="cal-card" :data-id="r.id" :src="r.img" :title="t('calReveal')"
               :style="{ width: (r.w + IMG_PAD * 2) + 'px', height: (r.h + IMG_PAD * 2) + 'px' }"
               @click="emit('reveal', r.id)" />
        </div>
      </div>
    </div>

    <!-- Увеличенная карточка при наведении на плашку. В body, чтобы не влиять на прокрутку
         календаря и не дёргать окно (29.11.26). -->
    <Teleport to="body">
      <img v-if="hover" class="cal-preview" :src="hover.row.img"
           :style="{ left: hover.x + 'px', top: hover.y + 'px',
                     width: (hover.row.w + IMG_PAD * 2) + 'px', height: (hover.row.h + IMG_PAD * 2) + 'px' }" />
    </Teleport>

    <!-- Плашка-призрак при переносе срока на другой день (версия 2.3): едет за курсором,
         pointer-events: none — иначе перекрывала бы день под собой при поиске цели. -->
    <Teleport to="body">
      <div v-if="drag" class="cal-ghost" :class="{ rem: drag.notify }"
           :style="{ left: drag.x + 'px', top: drag.y + 'px', width: drag.w + 'px',
                     height: drag.h + 'px', background: drag.color || 'var(--muted)' }"></div>
    </Teleport>
  </div>
</template>

<style>
/* Календарь — цвета только из переменных активной темы, как у остальных панелей.
   Позицию центра задаёт .cal-wrap (styles.css). */
.cal {
  width: 880px; max-width: calc(100vw - 32px); max-height: calc(100vh - 32px); overflow: auto;
  background: var(--panel-bg); color: var(--text); border: 1px solid var(--panel-border);
  border-radius: var(--radius); box-shadow: var(--panel-shadow); backdrop-filter: var(--panel-blur);
  /* Календарь — не текст: протяжка мышью (перенос плашки) не должна выделять цифры дат.
     Ярослав 01.12.26: при переносе «все ячейки выделялись, как текст». */
  -webkit-user-select: none; user-select: none;
}
/* Режим дня: карточки идут столбцом, широкая модалка не нужна — вдвое уже (Ярослав 15.10.26) */
.cal.daymode { width: 440px; }
.cal-head {
  display: flex; align-items: center; gap: 8px; padding: 10px 12px;
  border-bottom: 1px solid var(--panel-border); position: sticky; top: 0; z-index: 2;
  background: var(--panel-bg);
}
.cal-title { font-size: 13.5px; font-weight: 700; }
.cal-nav {
  width: 26px; height: 26px; cursor: pointer; font-family: inherit; font-size: 15px; line-height: 1;
  background: var(--input-bg); color: var(--text); border: 1px solid var(--input-border); border-radius: 6px;
}
.cal-nav:hover { border-color: var(--accent); }
.cal-today {
  cursor: pointer; font-family: inherit; font-size: 11.5px; padding: 5px 10px; border-radius: 6px;
  background: var(--input-bg); color: var(--text); border: 1px solid var(--input-border);
}
.cal-today:hover { border-color: var(--accent); }
.cal-x {
  margin-left: auto; width: 22px; height: 22px; cursor: pointer; font-family: inherit; font-size: 12px;
  background: var(--input-bg); color: var(--text); border: 1px solid var(--input-border); border-radius: 6px;
}
.cal-x:hover { border-color: var(--accent); }
.cal-hint { padding: 8px 12px 0; font-size: 10.5px; color: var(--muted); }

.cal-months { display: flex; flex-wrap: wrap; gap: 16px; padding: 8px 12px 12px; }
.cal-month { flex: 1 1 390px; min-width: 280px; }
.cal-mtitle { font-size: 12.5px; font-weight: 700; margin: 6px 0; }
.cal-wd { display: grid; grid-template-columns: repeat(7, 1fr); gap: 4px; margin-bottom: 3px; }
.cal-wd span { text-align: center; font-size: 10px; color: var(--muted); }
.cal-grid { display: grid; grid-template-columns: repeat(7, 1fr); grid-auto-rows: 76px; gap: 4px; } /* 6 рядов по 76px — высота не гуляет */
.cal-cell {
  padding: 3px 4px 4px; border: 1px solid var(--panel-border); border-radius: 6px;
}
.cal-cell.empty { opacity: .35; }
.cal-cell.has { cursor: pointer; }
.cal-cell.has:hover { border-color: var(--accent); }
.cal-cell.today { border-color: var(--accent); box-shadow: inset 0 0 0 1px var(--accent); }
.cal-date { font-size: 10.5px; line-height: 1; color: var(--muted); }
/* Плашки дня: сетка на 4 колонки — полоска задачи = 2 колонки, кружок напоминания = 1
   (Ярослав 15.10.26: «кружки маленькие, два кружка могут занимать одно место»:
   ряд = 2 полоски, или 4 кружка, или полоска + два кружка). */
.cal-chips { display: grid; grid-template-columns: repeat(4, 1fr); gap: 3px; margin-top: 3px; align-items: center; }
.cal-chip { display: block; height: 8px; border-radius: 3px; cursor: pointer; grid-column: span 2; touch-action: none; }
.cal-chip:hover { filter: brightness(1.25); }
/* Перенос срока (2.3): исходная плашка гаснет, день-цель подсвечивается рамкой акцента,
   за курсором едет полупрозрачный призрак. */
.cal-chip.dragging { opacity: .3; }
.cal-cell.drop { border-color: var(--accent); box-shadow: inset 0 0 0 2px var(--accent); }
.cal-ghost {
  position: fixed; z-index: 90; pointer-events: none; transform: translate(-50%, -50%);
  border-radius: 3px; opacity: .8; box-shadow: 0 0 0 2px var(--panel-bg);
}
.cal-ghost.rem { border-radius: 50%; }
/* напоминание — кружок, а не полоска (выбор Ярослава 15.10.26): форма сразу говорит «это время» */
.cal-chip.rem { width: 10px; height: 10px; border-radius: 50%; grid-column: span 1; justify-self: center; align-self: center; }
.cal-more { font-size: 9.5px; line-height: 10px; color: var(--muted); align-self: center; grid-column: span 1; }

.cal-daybar { display: flex; align-items: center; gap: 10px; padding: 10px 12px 0; }
.cal-back {
  cursor: pointer; font-family: inherit; font-size: 11.5px; padding: 5px 10px; border-radius: 6px;
  background: var(--input-bg); color: var(--text); border: 1px solid var(--input-border);
}
.cal-back:hover { border-color: var(--accent); }
.cal-daytitle { font-size: 13px; font-weight: 700; }
.cal-count { font-size: 11px; color: var(--muted); }
.cal-daylist { display: flex; flex-direction: column; gap: 2px; padding: 8px 14px 14px; }
.cal-row { display: flex; align-items: center; }
/* PNG карточки несёт прозрачное поле 16 px с каждой стороны — гасим его отрицательными
   полями, чтобы визуальный зазор между соседними карточками был ~6-8 px (Ярослав 15.10.26). */
.cal-card { cursor: pointer; margin: -13px; }

.cal-preview { position: fixed; z-index: 80; pointer-events: none; }
.cal-nodata { padding: 0 12px 12px; font-size: 11.5px; color: var(--muted); }
</style>
