import { createApp } from 'vue'
import App from './App.vue'
import { installHoverRipples } from './hoverRipples.js'
import './style.css'
import './workspace.css'
import './taste/assets/motion/motion.js'

const root = document.getElementById('app')
createApp(App).mount(root)
const removeRipples = installHoverRipples(root)
if (import.meta.hot) import.meta.hot.dispose(removeRipples)
