import { createApp } from 'vue'
import { createPinia } from 'pinia'
import { initTheme } from '../theme'
import ChatApp from './ChatApp.vue'
import './styles.css'

initTheme()
createApp(ChatApp).use(createPinia()).mount('#app')
