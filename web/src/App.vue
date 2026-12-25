<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { forgetKey, getReady, getRuns, saveKey, savedKey, startRun } from './api'
import { formatDay, today } from './dates'
import KeyForm from './components/KeyForm.vue'
import RunForm from './components/RunForm.vue'
import RunList from './components/RunList.vue'

const REFRESH_MS = 30_000
const PAGE = 20
const MOST = 200 // what /api/v1/runs gives at most

const key = ref(savedKey())
const checkingKey = ref(false)
const keyError = ref('')

const health = ref(null)
const healthError = ref('')

const runs = ref(null)
const runsError = ref('')
const limit = ref(PAGE)

const running = ref(null) // { date, label } of the run started here
const seconds = ref(0)
const notice = ref(null) // { kind: 'ok' | 'fail', text }

const timeZone = computed(() => health.value?.timezone ?? 'Europe/Warsaw')
const currentDay = ref(today(timeZone.value)) // kept fresh in a tab left open
const dailyAt = computed(() => {
  const { schedule_hour: h, schedule_minute: m } = health.value
  return `${String(h).padStart(2, '0')}:${String(m).padStart(2, '0')}`
})

async function loadHealth() {
  try {
    health.value = await getReady()
    healthError.value = ''
  } catch (error) {
    healthError.value = error.message
  }
  currentDay.value = today(timeZone.value)
}

async function loadRuns() {
  if (!key.value) return
  try {
    runs.value = await getRuns(key.value, limit.value)
    runsError.value = ''
  } catch (error) {
    if (error.status === 401) return signOut('Monitor no longer accepts this key. Enter the current one.')
    runsError.value = error.message
  }
}

async function signIn({ value, remember }) {
  checkingKey.value = true
  keyError.value = ''
  try {
    runs.value = await getRuns(value, limit.value)
    saveKey(value, remember)
    key.value = value
  } catch (error) {
    keyError.value = error.status === 401
      ? 'Monitor does not accept this key. It is API_KEY in Monitor’s .env file.'
      : error.message
  } finally {
    checkingKey.value = false
  }
}

function signOut(reason = '') {
  forgetKey()
  key.value = ''
  runs.value = null
  notice.value = null
  keyError.value = reason
}

async function run(date) {
  if (running.value) return
  const label = formatDay(date ?? today(timeZone.value))
  running.value = { date, label }
  notice.value = null
  const started = Date.now()
  seconds.value = 0
  const clock = setInterval(() => { seconds.value = Math.round((Date.now() - started) / 1000) }, 1000)
  const firstLook = setTimeout(loadRuns, 1000) // shows the new row as running

  try {
    await startRun(key.value, date)
    notice.value = { kind: 'ok', text: `${label} is in the sheet.` }
  } catch (error) {
    if (error.status === 401) return signOut('Monitor no longer accepts this key. Enter the current one.')
    notice.value = {
      kind: 'fail',
      text: error.status === 409
        ? 'Another run is still going. Wait until it ends, then start this one.'
        : error.status === 0
          ? 'The connection broke before Monitor answered. The run may still be going: look at the list below.'
          : `The run for ${label} failed: ${error.message}`,
    }
  } finally {
    clearInterval(clock)
    clearTimeout(firstLook)
    running.value = null
    loadRuns()
  }
}

function showMore() {
  limit.value = Math.min(limit.value * 2, MOST)
  loadRuns()
}

function refresh() {
  if (document.hidden) return
  loadHealth()
  loadRuns()
}

let timer
onMounted(() => {
  refresh()
  timer = setInterval(refresh, REFRESH_MS)
  document.addEventListener('visibilitychange', refresh)
})
onUnmounted(() => {
  clearInterval(timer)
  document.removeEventListener('visibilitychange', refresh)
})
</script>

<template>
  <div class="page">
    <header>
      <span class="eye" aria-hidden="true"></span>
      <h1>Monitor<span class="dash">–</span>2026</h1>
      <p v-if="healthError" class="health bad" role="status">Not ready: {{ healthError }}</p>
      <p v-else-if="health" class="health" role="status">
        Ready. Runs by itself every day at {{ dailyAt }}, {{ timeZone }} time.
      </p>
      <p v-else class="health" role="status">Asking Monitor how it is…</p>
    </header>

    <main>
      <KeyForm v-if="!key" :busy="checkingKey" :error="keyError" @submit="signIn" />

      <template v-else>
        <RunForm
          :today="currentDay"
          :running="running"
          :seconds="seconds"
          :notice="notice"
          @run="run"
        />
        <RunList
          :runs="runs"
          :error="runsError"
          :time-zone="timeZone"
          :busy="!!running"
          :can-show-more="!!runs && runs.length >= limit && limit < MOST"
          @run="run"
          @more="showMore"
          @retry="loadRuns"
        />
        <footer>
          <button type="button" class="link" @click="signOut()">Forget the key on this device</button>
        </footer>
      </template>
    </main>
  </div>
</template>
