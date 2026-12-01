import { createApp } from 'vue'
import { createRouter, createWebHistory } from 'vue-router'
import App from './App.vue'
import i18n from './i18n.js'
import ListView from './views/ListView.vue'
import WorkspaceView from './views/WorkspaceView.vue'
import SettingsView from './views/SettingsView.vue'
import DataStructureView from './views/DataStructureView.vue'
import './styles.css'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', name: 'list', component: ListView },
    { path: '/settings', name: 'settings', component: SettingsView },
    { path: '/w/:id', name: 'workspace', component: WorkspaceView },
    { path: '/structure', name: 'structure', component: DataStructureView, meta: { standalone: true } }
  ]
})

createApp(App).use(router).use(i18n).mount('#app')
