<script setup lang="ts">
import PluginWorkbench from '../plugin-sdk/PluginWorkbench.vue'
import { useConsole } from '../stores/console'
import { useRouter } from 'vue-router'
const store = useConsole()
const router = useRouter()
</script>
<template><PluginWorkbench endpoint="mcp" :poll-interval="4000" :notify="store.toast" :navigate="path => router.push(path)" /></template>
