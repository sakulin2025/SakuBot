<script setup lang="ts">
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import CalendarView from './calendar/App.vue'
import TimersView from './timers/App.vue'
import ArrangementsView from './arrangements/App.vue'

const route = useRoute()
const router = useRouter()
const tabs = [
  { value: 'timers', label: '定时任务' },
  { value: 'arrangements', label: '安排', separatorBefore: true },
  { value: 'calendar', label: '日历', separatorBefore: true },
  { value: 'schedules', label: '日程' },
]
const tab = computed({
  get: () => {
    const value = route.query.tab
    if (value === 'calendars' || value === 'data') return value
    if (value === 'subscriptions') return 'schedules'
    return tabs.find(item => item.value === value)?.value ?? 'timers'
  },
  set: value => { void router.push({ query: { ...route.query, tab: value } }) },
})
function closeSubscriptions() {
  if (route.query.tab === 'subscriptions') {
    void router.replace({ query: { ...route.query, tab: 'schedules' } })
  }
}
</script>

<template>
  <STabs v-model="tab" :items="tabs" variant="segmented" sticky>
    <TimersView v-if="tab === 'timers'" />
    <ArrangementsView v-else-if="tab === 'arrangements'" />
    <CalendarView v-else :tab="tab" :open-subscriptions="route.query.tab === 'subscriptions'" @subscriptions-closed="closeSubscriptions" />
  </STabs>
</template>
