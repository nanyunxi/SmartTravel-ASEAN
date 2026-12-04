import { createApp } from 'vue'
import { createPinia } from 'pinia'
import Vant from 'vant'
import 'vant/lib/index.css'

import './styles/base.css'
import App from './App.vue'
import router from './router'
import { i18n } from './i18n'
import { registerServiceWorker } from './sw/register'

const app = createApp(App)
app.use(createPinia())
app.use(router)
app.use(i18n)
app.use(Vant)
app.mount('#app')

registerServiceWorker()