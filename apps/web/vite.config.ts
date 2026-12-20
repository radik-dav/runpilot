import adapter from '@sveltejs/adapter-static';
import { sveltekit } from '@sveltejs/kit/vite';
import { defineConfig } from 'vite';

// Конфигурация SvelteKit 3 живёт в Vite-плагине: svelte.config.js больше не поддерживается.
export default defineConfig({
	plugins: [
		sveltekit({
			adapter: adapter({
				pages: 'build',
				assets: 'build',
				fallback: 'index.html'
			})
		})
	],
	server: {
		proxy: {
			// Режим разработки: Vite на 127.0.0.1:5173 проксирует API на FastAPI без CORS.
			'/api': 'http://127.0.0.1:8765'
		}
	}
});
