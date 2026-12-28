<script>
// Один микрофон на экран: когда начинают писать с другого поля, предыдущая запись останавливается.
let currentStop = null
</script>

<script setup>
/**
 * Голосовой ввод в поле (29.12.26, просьба Ярослава): маленький микрофон в правом верхнем углу
 * поля, виден пока поле в фокусе (или пока идёт запись). Нажал — пишет с микрофона и шлёт звук
 * на сервер порциями по 200 мс (16 кГц моно float32), текст появляется по мере распознавания;
 * нажал ещё раз — остановка. События: begin (запомнить курсор), text (полный текст сессии),
 * done (запись закончена), cancel (сбой старта — поле не трогаем), error (сообщение).
 * Движок — tinyasr на ПК (backend: /api/speech/start|push|stop), язык — по языку интерфейса.
 */
import { computed, onBeforeUnmount, ref } from 'vue'

const props = defineProps({
  lang: { type: String, default: 'ru' },
  shown: { type: Boolean, default: false },
})
const emit = defineEmits(['begin', 'text', 'done', 'cancel', 'error'])

const ru = computed(() => props.lang !== 'en')
const speechLang = computed(() => (props.lang === 'en' ? 'en' : 'ru'))
const recording = ref(false)
const err = ref('')

let starting = false
let dead = false
let stream = null, ctx = null, srcNode = null, procNode = null, sinkNode = null
let chain = Promise.resolve()
let failed = false
let committed = '', partial = ''
let inRate = 48000, resIn = new Float32Array(0), resPos = 0, outAcc = new Float32Array(0)
let errTimer = null

const CHUNK = 3200 // 200 мс при 16 кГц

const title = computed(() => (recording.value
  ? (ru.value ? 'Остановить запись' : 'Stop recording')
  : (ru.value ? 'Голосовой ввод' : 'Voice input')))

async function post(path, body, binary) {
  const opts = binary
    ? { method: 'POST', headers: { 'Content-Type': 'application/octet-stream' }, body }
    : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body || {}) }
  const r = await fetch(path, opts)
  let j = null
  try { j = await r.json() } catch (e) { j = null }
  if (!j) return { ok: false, error: 'HTTP ' + r.status }
  return j
}

function msgOf(e) {
  const name = e && e.name
  if (name === 'NotAllowedError' || name === 'SecurityError') {
    return ru.value ? 'Нет доступа к микрофону' : 'Microphone access denied'
  }
  if (name === 'NotFoundError' || name === 'OverconstrainedError') {
    return ru.value ? 'Микрофон не найден' : 'Microphone not found'
  }
  return (e && e.message) || (ru.value ? 'Ошибка распознавания' : 'Recognition failed')
}

function showErr(text) {
  err.value = text
  emit('error', text)
  try { clearTimeout(errTimer) } catch (e) { }
  errTimer = setTimeout(() => { err.value = '' }, 5000)
}

function joinWords(ws) {
  let out = ''
  for (const w of (ws || [])) {
    const t = String((w && w.text) || '')
    if (!t) continue
    if (out && !w.join) out += ' '
    out += t
  }
  return out
}

function combine() {
  if (!partial) return committed
  if (!committed) return partial
  return committed.endsWith(' ') ? committed + partial : committed + ' ' + partial
}

function applyEvents(evs) {
  if (!Array.isArray(evs)) return
  for (const e of evs) {
    if (!e || !e.type) continue
    if (e.type === 'commit') {
      const t = joinWords(e.words)
      if (t) {
        if (!committed) committed = t
        else committed = committed.endsWith(' ') ? committed + t : committed + ' ' + t
      }
      partial = ''
    } else if (e.type === 'replace') {
      committed = joinWords(e.words)
      partial = ''
    } else if (e.type === 'partial') {
      const a = joinWords(e.open)
      const b = joinWords(e.tail)
      partial = [a, b].filter(Boolean).join(' ')
    }
  }
  emit('text', combine())
}

function teardown() {
  try { if (srcNode) srcNode.disconnect() } catch (e) { }
  try {
    if (procNode) {
      if (procNode.port) procNode.port.onmessage = null
      procNode.onaudioprocess = null
      procNode.disconnect()
    }
  } catch (e) { }
  try { if (sinkNode) sinkNode.disconnect() } catch (e) { }
  try { if (ctx && ctx.close) ctx.close() } catch (e) { }
  try { if (stream) stream.getTracks().forEach(t => { try { t.stop() } catch (e) { } }) } catch (e) { }
  srcNode = procNode = sinkNode = ctx = stream = null
}

function onAudio(chunk) {
  if (!recording.value) return
  // ресемплинг потоком: линейная интерполяция из частоты контекста в 16 кГц
  const merged = new Float32Array(resIn.length + chunk.length)
  merged.set(resIn)
  merged.set(chunk, resIn.length)
  const ratio = inRate / 16000
  const out = []
  let pos = resPos
  while (pos + 1 < merged.length) {
    const i = Math.floor(pos)
    const fr = pos - i
    out.push(merged[i] * (1 - fr) + merged[i + 1] * fr)
    pos += ratio
  }
  const keepFrom = Math.min(Math.floor(pos), merged.length - 1)
  if (keepFrom >= 0 && keepFrom < merged.length) {
    resIn = merged.slice(keepFrom)
    resPos = pos - keepFrom
  } else {
    resIn = new Float32Array(0)
    resPos = 0
  }
  if (out.length) {
    const add = new Float32Array(out)
    const acc = new Float32Array(outAcc.length + add.length)
    acc.set(outAcc)
    acc.set(add, outAcc.length)
    outAcc = acc
  }
  while (outAcc.length >= CHUNK) {
    const part = outAcc.slice(0, CHUNK)
    outAcc = outAcc.slice(CHUNK)
    pushChunk(part)
  }
}

function pushChunk(f32) {
  if (failed || !f32.length) return
  const buf = f32.buffer.slice(f32.byteOffset, f32.byteOffset + f32.byteLength)
  chain = chain.then(async () => {
    if (failed) return
    const r = await post('/api/speech/push', buf, true)
    if (!r.ok) throw new Error(r.error || 'recognition failed')
    applyEvents(r.events)
  }).catch((e) => {
    failed = true
    showErr(msgOf(e))
    finishSilently()
  })
}

function finishSilently() {
  if (!recording.value) { emit('done', combine()); return }
  recording.value = false
  teardown()
  if (currentStop === stop) currentStop = null
  emit('done', combine())
}

async function start() {
  if (starting || recording.value) return
  starting = true
  failed = false
  committed = ''
  partial = ''
  inRate = 48000
  resIn = new Float32Array(0)
  resPos = 0
  outAcc = new Float32Array(0)
  chain = Promise.resolve()
  try {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      throw new Error(ru.value ? 'Микрофон недоступен в этом браузере' : 'Microphone is unavailable in this browser')
    }
    stream = await navigator.mediaDevices.getUserMedia({
      audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true },
    })
    if (dead) { teardown(); return }
    const r = await post('/api/speech/start', { lang: speechLang.value })
    if (!r.ok) throw new Error(r.error || 'recognition failed')
    const AC = window.AudioContext || window.webkitAudioContext
    ctx = new AC()
    if (ctx.state === 'suspended') { try { ctx.resume() } catch (e) { } }
    inRate = ctx.sampleRate || 48000
    srcNode = ctx.createMediaStreamSource(stream)
    sinkNode = ctx.createGain()
    sinkNode.gain.value = 0
    if (ctx.audioWorklet && ctx.audioWorklet.addModule) {
      const code = "class VmProc extends AudioWorkletProcessor{process(inputs){const c=inputs[0]&&inputs[0][0];if(c)this.port.postMessage(c.slice());return true}}registerProcessor('vm-proc',VmProc)"
      const url = URL.createObjectURL(new Blob([code], { type: 'application/javascript' }))
      await ctx.audioWorklet.addModule(url)
      URL.revokeObjectURL(url)
      procNode = new AudioWorkletNode(ctx, 'vm-proc')
      procNode.port.onmessage = (e) => onAudio(e.data)
    } else {
      procNode = ctx.createScriptProcessor(4096, 1, 1)
      procNode.onaudioprocess = (e) => onAudio(e.inputBuffer.getChannelData(0))
    }
    srcNode.connect(procNode)
    procNode.connect(sinkNode)
    sinkNode.connect(ctx.destination)
    if (dead) { teardown(); return }
    recording.value = true
  } catch (e) {
    teardown()
    showErr(msgOf(e))
    emit('cancel')
    try { await post('/api/speech/stop', {}) } catch (e2) { }
  } finally {
    starting = false
  }
}

async function stop() {
  if (!recording.value) return
  recording.value = false
  if (currentStop === stop) currentStop = null
  const leftover = outAcc
  outAcc = new Float32Array(0)
  teardown()
  if (!failed && leftover.length >= 16) pushChunk(leftover)
  chain = chain.then(async () => {
    if (failed) return
    const r = await post('/api/speech/stop', {})
    if (!r.ok) throw new Error(r.error || 'recognition failed')
    applyEvents(r.events)
  }).catch((e) => {
    failed = true
    showErr(msgOf(e))
  })
  try { await chain } catch (e) { }
  emit('done', combine())
}

async function onClick(e) {
  e.preventDefault()
  e.stopPropagation()
  if (recording.value) { stop(); return }
  if (starting) return
  // если пишет другой микрофон на экране — сначала дожидаемся его остановки (серверная сессия одна)
  if (currentStop && currentStop !== stop) { try { await currentStop() } catch (err) { } }
  currentStop = stop
  emit('begin')
  start()
}

onBeforeUnmount(() => {
  dead = true
  if (currentStop === stop) currentStop = null
  if (recording.value) {
    recording.value = false
    teardown()
    try {
      fetch('/api/speech/stop', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' })
    } catch (e) { }
  } else {
    teardown()
  }
})
</script>

<template>
  <button type="button" class="vm-btn" :class="{ rec: recording }" v-show="shown || recording"
          :title="title" :aria-label="title" @mousedown.prevent @click="onClick">
    <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="2"
         stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
      <path d="M12 2a3 3 0 0 0-3 3v6a3 3 0 0 0 6 0V5a3 3 0 0 0-3-3z" />
      <path d="M19 10v1a7 7 0 0 1-14 0v-1" />
      <path d="M12 18v4" />
      <path d="M8 22h8" />
    </svg>
  </button>
  <span v-if="err" class="vm-err" role="alert">{{ err }}</span>
</template>

<style>
/* Поле с голосовым вводом: обёртка .vf вокруг input/textarea, микрофон в правом верхнем углу.
   Стили общие (не scoped) — как у остальных классов панелей (LiteInspector.vue). */
.vf { position: relative; }
.vf .inp { padding-right: 28px; }
.vm-btn {
  position: absolute; top: 4px; right: 4px; z-index: 2;
  width: 22px; height: 22px; padding: 0; margin: 0;
  display: inline-flex; align-items: center; justify-content: center;
  background: transparent; border: none; border-radius: 6px;
  color: var(--muted); cursor: pointer;
}
.vf .ta + .vm-btn { top: 4px; }
.vm-btn:hover { color: var(--accent); }
.vm-btn.rec { color: #ff6b7a; }
.vm-btn.rec svg { animation: vm-pulse 1s ease-in-out infinite; }
@keyframes vm-pulse { 0%, 100% { opacity: 1; } 50% { opacity: 0.4; } }
.vm-err {
  position: absolute; right: 0; top: 30px; z-index: 6; max-width: 220px;
  padding: 4px 8px; border-radius: 6px; font-size: 11px; line-height: 1.3;
  background: var(--panel-bg); color: var(--danger-text, #ff8a94);
  border: 1px solid var(--danger-border, #7a3a41); box-shadow: var(--panel-shadow);
}
</style>
