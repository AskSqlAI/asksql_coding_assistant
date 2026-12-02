<template>
  <section class="card">
    <header class="card-head">
      <span class="title">{{ t('settings_memory') }}</span>
      <span class="spacer"></span>
      <NSwitch v-model:value="enabled" :loading="saving" @update:value="save" />
    </header>
    <p class="hint">{{ t('settings_memory_hint') }}</p>
  </section>
</template>

<script setup>
import { ref, watch } from 'vue'
import { NSwitch, useMessage } from 'naive-ui'
import { useI18n } from 'vue-i18n'
import { request } from '@/api.js'

const props = defineProps({ memory: { type: Object, default: null } })
const emit = defineEmits(['saved'])

const { t } = useI18n()
const message = useMessage()
const enabled = ref(false)
const saving = ref(false)

watch(() => props.memory, (value) => { enabled.value = Boolean(value?.enabled) }, { immediate: true })

const save = async (value) => {
  saving.value = true
  try {
    const result = await request.put('/sql_coder/settings', { memory: { enabled: value } })
    enabled.value = Boolean(result.memory?.enabled)
    emit('saved', result.memory)
  } catch (error) {
    enabled.value = Boolean(props.memory?.enabled)
    message.error(error.message)
  } finally { saving.value = false }
}
</script>

<style scoped>
.card { background: #fff; border-radius: 16px; padding: 18px 20px 14px; margin-top: 14px; }
.card-head { display: flex; align-items: center; gap: 8px; }
.title { font-size: 14px; font-weight: 500; color: #333; }
.spacer { flex: 1; }
.hint { margin: 6px 0 0; max-width: 720px; font-size: 12.5px; line-height: 1.6; color: #6b7280; }
</style>
