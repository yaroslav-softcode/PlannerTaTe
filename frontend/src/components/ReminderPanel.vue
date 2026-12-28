<script setup>
import { computed, nextTick, ref } from 'vue'
import { COLOR_NAMES, COLOR_NAMES_EN, L18N, NODE_COLORS, REPEAT_ORDER, REPEATS } from '../i18n.js'
import DateField from './DateField.vue'
import VoiceMic from './VoiceMic.vue'

/* Панель НАПОМИНАНИЯ (вид карточки 'notify'). Основа — панель задачи (LiteInspector.vue):
   те же классы оформления (.inspector/.lbl/.inp/.sel/.row2/.btn-row/...), поэтому вид один.
   Отличия (просьба Ярослава 01.10.26):
     • нет полей «Подзадачи», «Рисунок», «Затенение рисунка» и «Статус» — у напоминания их нет;
     • «Задача» и «Описание» — РЕДАКТИРУЕМЫЕ поля (Ярослав 08.10.26): у привязанного напоминания
       их копирует основная карточка, у отдельного — пустые, и править можно и там, и там;
     • вместо статуса — дата и время, когда напоминание прозвучит, плюс количество и повторения;
     • «Куда придёт» — НЕСКОЛЬКО вариантов сразу (галочки): компьютер / телефон
       (02.10.26 Telegram и Макс временно убраны из списка — данные карточек не тронуты);
     • цвет — как в панели задачи. */
const props = defineProps({ node: Object, lang: String, x: Number, y: Number, devices: { type: Array, default: () => [] } })
const emit = defineEmits(['delete', 'save', 'change', 'add-device'])

const ru = computed(() => props.lang === 'ru')
const t = (k) => L18N[ru.value ? 'ru' : 'en'][k]

// Каналы уведомления (29.11.26): компьютер + ВСЕ устройства из графа. Раньше список был
// жёстким (pc/phone/tablet), теперь к нему добавляются пользовательские устройства.
const channelList = computed(() => {
  const out = [{ id: 'pc', label: t('remPc'), removable: false }]
  for (const d of props.devices || []) {
    const fallback = t(d.type === 'tablet' ? 'remTablet' : 'remPhone')
    out.push({ id: d.id, label: (d.name || '').trim() || fallback, removable: !!d.removable })
  }
  return out
})
// Полный порядок каналов для нормализации: скрытый канал (telegram/vkmax) у карточки
// сохраняется, иначе первая же галочка стёрла бы его из graph.json.
const channelAll = computed(() => [...channelList.value.map(c => c.id), 'telegram', 'vkmax'])

// Добавление устройства: маленькая форма прямо в панели (кнопка «+» справа от «Куда»).
const addOpen = ref(false)
const newName = ref('')
const newType = ref('phone')
function openAdd() { addOpen.value = true; newName.value = ''; newType.value = 'phone' }
function cancelAdd() { addOpen.value = false }
function submitAdd() {
  const nm = String(newName.value || '').trim()
  if (!nm) return
  emit('add-device', { type: newType.value, name: nm })
  addOpen.value = false
}

const repeatOptions = computed(() => REPEAT_ORDER.map(k => [k, REPEATS[ru.value ? 'ru' : 'en'][k]]))
const colorOptions = computed(() => COLOR_NAMES.map((key, i) => ({
  key,
  value: NODE_COLORS[key],
  label: (ru.value ? COLOR_NAMES : COLOR_NAMES_EN)[i] || key,
})))
// Подпись канала — по имени канала (раньше был хвост из тернарников: новый канал молча
// получил бы подпись «Макс»). Неизвестное имя показываем как есть.
const CH_LABEL_KEY = { pc: 'remPc', phone: 'remPhone', tablet: 'remTablet', telegram: 'remTg', vkmax: 'remVk' }
const chLabel = (ch) => { const k = CH_LABEL_KEY[ch]; return k ? t(k) : ch }

function setLabel(e) { props.node.title = e.target.value; emit('change') }
function setDesc(e) { props.node.description = e.target.value; emit('change') }

// Голосовой ввод (29.12.26, просьба Ярослава): микрофон в правом верхнем углу поля «Задача» и
// «Описание», когда поле в фокусе. Текст распознаётся tinyasr на ПК и вставляется с курсора.
const focused = ref('')
const titleEl = ref(null)
const descEl = ref(null)
let voice = null
function vEl(key) { return key === 'title' ? titleEl.value : descEl.value }
function vVal(key) { return key === 'title' ? (props.node.title || '') : (props.node.description || '') }
function vSet(key, v) {
  if (key === 'title') props.node.title = v
  else props.node.description = v
  emit('change')
}
function voiceBegin(key) {
  const el = vEl(key)
  const base = vVal(key)
  const pos = el && typeof el.selectionStart === 'number' ? Math.min(el.selectionStart, base.length) : base.length
  voice = { key, base, pos }
}
function voiceText(text) {
  if (!voice) return
  const { key, base, pos } = voice
  vSet(key, base.slice(0, pos) + text + base.slice(pos))
  const caret = pos + text.length
  nextTick(() => {
    const el = vEl(key)
    if (el && document.activeElement === el) { try { el.setSelectionRange(caret, caret) } catch (e) { } }
  })
}
function voiceEnd() { voice = null }
// Дата приходит из DateField строкой 'YYYY-MM-DD' (свой календарь: нативный подписывался на
// языке браузера) ; пустая строка — очистка. Формат хранения в graph.json не менялся.
function setDate(v) { props.node.due = v || ''; emit('change') }
// Время — ВСЕГДА 24 часа (Ярослав 01.10.26). Нативный <input type="time"> показывает формат по
// локали браузера (у него выходило с «AM/PM»), поэтому поле текстовое с разбором ввода:
// принимаем «9», «930», «9:30», «09.30», «0930» — на выходе всегда «HH:MM».
function setTime(e) {
  const prev = props.node.remindTime || '09:00'
  const digits = String(e.target.value || '').replace(/\D/g, '')
  let hh = NaN, mm = NaN
  if (digits.length <= 2) { hh = parseInt(digits, 10); mm = 0 }
  else if (digits.length === 3) { hh = parseInt(digits.slice(0, 1), 10); mm = parseInt(digits.slice(1), 10) }
  else if (digits.length >= 4) { hh = parseInt(digits.slice(0, 2), 10); mm = parseInt(digits.slice(2, 4), 10) }
  const ok = Number.isFinite(hh) && Number.isFinite(mm) && hh >= 0 && hh <= 23 && mm >= 0 && mm <= 59
  props.node.remindTime = ok ? `${String(hh).padStart(2, '0')}:${String(mm).padStart(2, '0')}` : prev
  e.target.value = props.node.remindTime          // показываем нормализованное значение
  emit('change')
}
function setRepeat(e) { props.node.repeatMode = e.target.value; emit('change') }
function hasCh(ch) { return Array.isArray(props.node.channels) && props.node.channels.indexOf(ch) >= 0 }
// Галочки каналов: можно отметить несколько сразу. Порядок всегда как в CHANNEL_ORDER,
// чтобы в graph.json не было случайного порядка (иначе файлы «дрожат»).
function toggleCh(ch) {
  const cur = Array.isArray(props.node.channels) ? props.node.channels.slice() : []
  const i = cur.indexOf(ch)
  if (i >= 0) cur.splice(i, 1); else cur.push(ch)
  // нормализуем по ПОЛНОМУ списку (channelAll): канал, убранный из панели, у карточки
  // сохраняется — иначе первое же нажатие галочки молча стёрло бы его из graph.json
  props.node.channels = channelAll.value.filter(c => cur.indexOf(c) >= 0)
  emit('change')
}
function setColor(c) {
  if (props.node.color === c) return
  props.node.color = c
  emit('change')
}
</script>

<template>
  <div class="inspector rem" :style="{ '--ox': (x ?? 0) + 'px', '--oy': (y ?? 0) + 'px' }">
    <div class="rem-head"><span class="emo">⏰</span> {{ t('notifyTitle') }}</div>

    <!-- Задача и описание. У привязанного напоминания их копирует основная карточка при
         создании, у отдельного (Ярослав 08.10.26) их нет вовсе — поэтому поля РЕДАКТИРУЕМЫЕ
         в обоих случаях: пользователь правит что хочет, связь с задачей этого не запрещает. -->
    <label class="lbl">{{ ru ? 'Задача' : 'Task' }}</label>
    <div class="vf">
      <input ref="titleEl" class="inp" :value="node.title || ''" @input="setLabel($event)"
             @focus="focused = 'title'" @blur="focused = ''"
             :placeholder="ru ? 'Задача' : 'Task'" />
      <VoiceMic :lang="lang" :shown="focused === 'title'" @begin="voiceBegin('title')" @text="voiceText"
                @done="voiceEnd" @cancel="voiceEnd" />
    </div>

    <label class="lbl">{{ ru ? 'Описание' : 'Description' }}</label>
    <div class="vf">
      <textarea ref="descEl" class="inp ta" rows="3" :value="node.description || ''" @input="setDesc($event)"
                @focus="focused = 'desc'" @blur="focused = ''"
                :placeholder="ru ? 'Что нужно сделать…' : 'What to do…'"></textarea>
      <VoiceMic :lang="lang" :shown="focused === 'desc'" @begin="voiceBegin('desc')" @text="voiceText"
                @done="voiceEnd" @cancel="voiceEnd" />
    </div>

    <div class="row2">
      <div class="cell">
        <label class="lbl">{{ t('remDate') }}</label>
        <DateField :model="node.due || ''" :lang="lang" @change="setDate" />
      </div>
      <div class="cell">
        <label class="lbl">{{ t('remTime') }}</label>
        <input class="inp date" type="text" inputmode="numeric" maxlength="5" :placeholder="ru ? 'ЧЧ:ММ' : 'HH:MM'"
               :value="node.remindTime || '09:00'" @change="setTime" />
      </div>
    </div>

    <!-- Поля «количество» нет: сколько раз — задаёт частота (Ярослав 01.10.26). -->
    <label class="lbl">{{ t('remRepeat') }}</label>
    <select class="sel" :value="node.repeatMode || 'once'" @change="setRepeat">
      <option v-for="([val, lbl]) in repeatOptions" :key="val" :value="val">{{ lbl }}</option>
    </select>

    <div class="rem-to-row">
      <label class="lbl">{{ t('remTo') }}</label>
      <button class="rem-add" type="button" :title="t('devAdd')" @click="openAdd">+</button>
    </div>
    <!-- Максимум пять устройств на виду, остальные — прокруткой (просьба Ярослава 29.11.26). -->
    <div class="rem-chk-list">
      <label class="rem-chk" v-for="ch in channelList" :key="ch.id">
        <input type="checkbox" :checked="hasCh(ch.id)" @change="toggleCh(ch.id)" />
        <span>{{ ch.label }}</span>
      </label>
    </div>

    <div v-if="addOpen" class="rem-add-box">
      <input class="inp" type="text" :placeholder="t('devNamePlaceholder')" :value="newName"
             @input="newName = $event.target.value" @keydown.enter="submitAdd" />
      <div class="rem-add-types">
        <label class="rem-chk">
          <input type="radio" value="phone" :checked="newType === 'phone'" @change="newType = 'phone'" />
          <span>{{ t('devTypePhone') }}</span>
        </label>
        <label class="rem-chk">
          <input type="radio" value="tablet" :checked="newType === 'tablet'" @change="newType = 'tablet'" />
          <span>{{ t('devTypeTablet') }}</span>
        </label>
      </div>
      <div class="btn-row">
        <button class="save-btn" type="button" @click="submitAdd">{{ t('devAddBtn') }}</button>
        <button class="del-btn" type="button" @click="cancelAdd">{{ t('devCancel') }}</button>
      </div>
    </div>

    <label class="lbl">{{ ru ? 'Цвет' : 'Color' }}</label>
    <select class="sel" :value="node.color" @change="setColor($event.target.value)">
      <option v-for="opt in colorOptions" :key="opt.key" :value="opt.value">{{ opt.label }}</option>
    </select>

    <div class="btn-row">
      <button class="save-btn" @click="$emit('save')">{{ ru ? 'Сохранить' : 'Save' }}</button>
      <button class="del-btn" @click="$emit('delete')">{{ ru ? 'Удалить' : 'Delete' }}</button>
    </div>
  </div>
</template>

<style>
/* Оформление берём из общего набора классов (задан в LiteInspector.vue, стили не scoped),
   здесь — только то, чего у задачи нет. Классы с префиксом rem- , чтобы не задеть чужие. */
.rem-head { font-size: 13px; font-weight: 700; margin: 0 0 2px; }
/* Предел для верха: панель напоминания — ~502 px (замер), поэтому при клике внизу экрана
   кнопки «Сохранить/Удалить» уехали бы за край. Внешний max(4px, …) страхует короткие окна,
   где 100vh - 515px уходит в минус. */
.inspector.rem { top: max(4px, min(max(var(--oy), 4px), calc(100vh - 515px))); }
.rem-ro {
  font-size: 12px; color: var(--muted); background: var(--input-bg);
  border: 1px dashed var(--input-border); border-radius: 6px; padding: 5px 8px;
  max-height: 54px; overflow: hidden; white-space: pre-wrap; word-break: break-word;
}
.rem-chk {
  display: flex; align-items: center; gap: 7px; font-size: 12px; color: var(--text);
  margin: 5px 0; cursor: pointer;
}
.rem-chk input { width: 14px; height: 14px; margin: 0; accent-color: var(--accent); cursor: pointer; }

/* Список устройств (29.11.26): на виду максимум 5 строк, остальные — прокруткой.
   Строка .rem-chk ≈ 27 px (14 px галочка + отступы 5+5), отсюда 136 px. */
.rem-to-row { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.rem-add {
  width: 22px; height: 22px; padding: 0; margin-top: 2px; line-height: 1;
  font-size: 15px; font-weight: 700; cursor: pointer;
  color: var(--text); background: var(--input-bg);
  border: 1px solid var(--input-border, var(--panel-border)); border-radius: 6px;
}
.rem-add:hover { border-color: var(--accent); }
.rem-chk-list { max-height: 136px; overflow-y: auto; padding-right: 2px; }
.rem-add-box {
  margin: 4px 0 2px; padding: 7px; display: flex; flex-direction: column; gap: 6px;
  border: 1px solid var(--panel-border); border-radius: 8px; background: var(--input-bg);
}
.rem-add-types { display: flex; gap: 14px; }
</style>
