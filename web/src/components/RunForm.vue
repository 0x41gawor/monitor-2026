<script setup>
import { ref } from 'vue'

defineProps({ today: String, running: Object, seconds: Number, notice: Object })
const emit = defineEmits(['run'])

const date = ref('')
</script>

<template>
  <section aria-labelledby="run-title">
    <h2 id="run-title">Run</h2>
    <div class="actions">
      <button type="button" class="primary" :disabled="!!running" @click="emit('run', null)">Run today</button>
      <form class="by-date" @submit.prevent="emit('run', date)">
        <label for="date">Another day</label>
        <input id="date" v-model="date" type="date" min="2025-01-01" :max="today" required :disabled="!!running">
        <button type="submit" :disabled="!!running || !date">Run this day</button>
      </form>
    </div>

    <div aria-live="polite">
      <p v-if="running" class="notice">
        Running {{ running.label }}… {{ seconds }} s <span class="quiet">(usually under 20 s)</span>
      </p>
      <p v-else-if="notice" class="notice" :class="notice.kind">{{ notice.text }}</p>
    </div>
  </section>
</template>
