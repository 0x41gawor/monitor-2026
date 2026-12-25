<script setup>
import { ref } from 'vue'
import { formatDay, formatMoment, isSunday } from '../dates'

defineProps({ runs: Array, error: String, timeZone: String, busy: Boolean, canShowMore: Boolean })
const emit = defineEmits(['run', 'more', 'retry'])

const STATUS = { ok: 'Done', fail: 'Failed', running: 'Running' }
const TRIGGER = { scheduler: 'daily', manual: 'by hand', cli: 'terminal' }

const asking = ref(null) // id of the Sunday row that waits for a second click

function again(run) {
  if (isSunday(run.run_date) && asking.value !== run.id) {
    asking.value = run.id
    return
  }
  asking.value = null
  emit('run', run.run_date.slice(0, 10))
}
</script>

<template>
  <section aria-labelledby="runs-title">
    <h2 id="runs-title">Past runs</h2>

    <p v-if="error" class="notice fail" role="alert">
      {{ error }} <button type="button" class="link" @click="emit('retry')">Try again</button>
    </p>
    <p v-if="!runs && !error" class="quiet">Loading the runs…</p>
    <p v-else-if="runs && !runs.length" class="quiet">No runs yet. Start one above, or wait for the daily one.</p>

    <ul v-if="runs?.length" class="runs">
      <li v-for="run in runs" :key="run.id" :class="run.status">
        <span class="status">{{ STATUS[run.status] ?? run.status }}</span>
        <span class="day">{{ formatDay(run.run_date) }}</span>
        <span class="when">
          {{ formatMoment(run.started_at, timeZone) }}, {{ TRIGGER[run.trigger] ?? run.trigger
          }}<template v-if="run.duration_s != null">, {{ run.duration_s }} s</template>
        </span>
        <button
          v-if="run.status !== 'running'" type="button" class="link again" :disabled="busy"
          :aria-label="`Run ${formatDay(run.run_date)} again`" @click="again(run)"
        >Run again</button>
        <p v-if="run.error" class="error">{{ run.error }}</p>
        <p v-if="asking === run.id" class="hint" role="alert">
          This is a Sunday, so the run also adds one more week at the bottom of the sheet.
          <button type="button" class="link" :disabled="busy" @click="again(run)">Run it anyway</button>
          <button type="button" class="link" @click="asking = null">Cancel</button>
        </p>
      </li>
    </ul>

    <button v-if="canShowMore" type="button" class="more" @click="emit('more')">Show more</button>
  </section>
</template>
