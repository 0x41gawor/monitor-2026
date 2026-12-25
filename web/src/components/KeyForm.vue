<script setup>
import { ref } from 'vue'

defineProps({ busy: Boolean, error: String })
const emit = defineEmits(['submit'])

const value = ref('')
const remember = ref(false)

function submit() {
  const key = value.value.trim()
  if (key) emit('submit', { value: key, remember: remember.value })
}
</script>

<template>
  <section aria-labelledby="key-title">
    <h2 id="key-title">Enter your key</h2>
    <form class="stack" @submit.prevent="submit">
      <label for="key">API key</label>
      <input
        id="key" v-model="value" type="password" autocomplete="current-password" required
        :aria-invalid="!!error" :aria-describedby="error ? 'key-error' : undefined"
      >
      <label class="check">
        <input v-model="remember" type="checkbox"> Remember it on this device
      </label>
      <p v-if="error" id="key-error" class="notice fail" role="alert">{{ error }}</p>
      <button type="submit" class="primary" :disabled="busy">{{ busy ? 'Checking…' : 'Open Monitor' }}</button>
    </form>
  </section>
</template>
