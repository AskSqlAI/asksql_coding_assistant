import { createApp } from 'vue'
import { createRouter, createWebHistory } from 'vue-router'
import App from './App.vue'
import i18n from './i18n.js'
import ListView from './views/ListView.vue'
import WorkspaceView from './views/WorkspaceView.vue'
import './styles.css'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', name: 'list', component: ListView },
    { path: '/w/:id', name: 'workspace', component: WorkspaceView }
  ]
})

createApp(App).use(router).use(i18n).mount('#app')
