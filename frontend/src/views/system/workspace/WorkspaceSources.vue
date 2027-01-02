<script setup lang="ts">
import ManagedStamp from '../../../components/ManagedStamp.vue'
import { onMounted, ref } from 'vue'
import UiBadge from '../../../components/UiBadge.vue'
import UiEmpty from '../../../components/UiEmpty.vue'
import { useSystemPanel } from '../panel-api'

interface WorkspaceSource {
  id: string
  name: string
  owner: string
  kind: 'local' | 'ssh'
  directory: string
  shell: 'auto' | 'posix' | 'powershell'
  status: 'unchecked' | 'ready' | 'unavailable'
}

const panel = useSystemPanel('workspace')
const rows = ref<WorkspaceSource[]>([])
const loading = ref(false)
const error = ref('')
const shellNames = { auto: '自动识别', posix: 'POSIX sh', powershell: 'PowerShell' }

async function load() {
  if (loading.value) return
  loading.value = true
  error.value = ''
  try {
    rows.value = (await panel.api<{ items: WorkspaceSource[] }>('sources')).items
  } catch {
    error.value = '无法加载工作空间列表'
  } finally {
    loading.value = false
  }
}

onMounted(load)
</script>

<template>
  <section class="workspace-sources" aria-labelledby="workspace-sources-heading">
    <div class="page-toolbar workspace-sources-toolbar">
      <h2 id="workspace-sources-heading">工作空间列表</h2>
      <SButton icon="refresh" aria-label="刷新工作空间列表" :loading="loading" @click="load" />
    </div>
    <span v-if="error" class="form-error" role="alert">{{ error }}</span>
    <SCard v-if="rows.length">
      <div class="table-scroll">
        <STable>
          <thead>
            <tr><th>名称</th><th>来源</th><th>默认目录</th><th>Shell</th><th>状态</th></tr>
          </thead>
          <tbody>
            <tr v-for="source in rows" :key="source.id">
              <td>
                <strong>{{ source.name }}</strong>
                <code class="source-id">{{ source.id }}</code>
              </td>
              <td><span v-if="source.kind === 'local'">内置</span><ManagedStamp v-else :owner="source.owner" /></td>
              <td><code>{{ source.directory }}</code></td>
              <td>{{ shellNames[source.shell] }}</td>
              <td>
                <UiBadge v-if="source.status === 'ready'" status="online" :label="source.kind === 'local' ? '可用' : '最近可达'" />
                <UiBadge v-else-if="source.status === 'unavailable'" status="unavailable" />
                <UiBadge v-else label="未检查" />
              </td>
            </tr>
          </tbody>
        </STable>
      </div>
    </SCard>
    <UiEmpty v-else-if="!error" :title="loading ? '正在加载' : '暂无工作空间'" />
  </section>
</template>

<style scoped>
.workspace-sources {
  margin-bottom: 20px;
}

.workspace-sources-toolbar {
  justify-content: space-between;
}

.workspace-sources-toolbar h2 {
  font-size: 14px;
  margin: 0;
}

.source-id {
  color: var(--muted);
  display: block;
  font-size: 11px;
}
</style>
