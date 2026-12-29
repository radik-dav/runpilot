<script lang="ts">
	import AiDiagnostics from '../AiDiagnostics.svelte';
	import type { AiTrace } from '../../domain/types.ts';

	type Citation = { source: string; document: string; part: number; page: number | null; quote: string; match: string };
	type Result = { status: 'answered' | 'unanswered' | 'unavailable'; answer: string; citations: Citation[]; diagnostics: AiTrace };
	type Original = { document: string; page: number | null; body: string };

	let collection = $state('regulations');
	let file = $state<File | null>(null);
	let question = $state('');
	let busy = $state<'upload' | 'answer' | 'source' | null>(null);
	let notice = $state('');
	let error = $state('');
	let result = $state<Result | null>(null);
	let original = $state<(Original & { match: string }) | null>(null);
	let dialog: HTMLDialogElement;
	const offset = $derived(original?.body.indexOf(original.match) ?? 0);

	async function request<T>(path: string, init?: RequestInit): Promise<T> {
		const response = await fetch('/api/v1/documents/' + path, init);
		const body = await response.json();
		if (!response.ok) throw new Error(typeof body.detail === 'string' ? body.detail : 'Проверьте параметры запроса.');
		return body;
	}

	function clearResult() {
		result = null;
		notice = '';
		error = '';
	}

	async function upload(event: SubmitEvent) {
		event.preventDefault();
		if (!file || busy || !collection.trim()) return;
		clearResult();
		busy = 'upload';
		try {
			const params = new URLSearchParams({ collection, filename: file.name });
			const imported = await request<{ document: string; fragments: number }>('upload?' + params, {
				method: 'PUT', headers: { 'Content-Type': 'application/octet-stream' }, body: file
			});
			notice = `${imported.document} добавлен · фрагментов ${imported.fragments}`;
		} catch (cause) {
			error = cause instanceof Error ? cause.message : 'Не удалось загрузить документ.';
		} finally {
			busy = null;
		}
	}

	async function ask(event: SubmitEvent) {
		event.preventDefault();
		if (busy || !collection.trim() || !question.trim()) return;
		result = null;
		error = '';
		busy = 'answer';
		try {
			result = await request<Result>('answer', {
				method: 'POST', headers: { 'Content-Type': 'application/json' },
				body: JSON.stringify({ collection, question })
			});
		} catch (cause) {
			error = cause instanceof Error ? cause.message : 'Не удалось получить ответ.';
		} finally {
			busy = null;
		}
	}

	async function showSource(citation: Citation) {
		if (busy) return;
		busy = 'source';
		error = '';
		try {
			const params = new URLSearchParams({ collection, document: citation.document, part: String(citation.part) });
			const source = await request<Original>('source?' + params);
			if (source.body !== citation.quote || source.page !== citation.page) {
				throw new Error('Документ обновился. Задайте вопрос ещё раз.');
			}
			original = { ...source, match: citation.match };
			dialog.showModal();
		} catch (cause) {
			error = cause instanceof Error ? cause.message : 'Не удалось открыть источник.';
		} finally {
			busy = null;
		}
	}
</script>

<section id="documents" class="card" aria-labelledby="documents-title">
	<header>
		<h2 id="documents-title">Вопросы по своим документам</h2>
		<p>Загрузите Markdown или текстовый PDF до 8 МиБ. Для поиска нужны локальные pgvector, Nomic и Gemma.</p>
	</header>

	<label>Коллекция
		<input bind:value={collection} maxlength="80" disabled={busy !== null} oninput={clearResult} />
	</label>

	<form class="upload" onsubmit={upload}>
		<label>Документ
			<input type="file" accept=".md,.pdf" disabled={busy !== null}
				onchange={event => { file = event.currentTarget.files?.[0] ?? null; }} />
		</label>
		<button class="submit" disabled={!file || busy !== null || !collection.trim()}>{busy === 'upload' ? 'Индексируем…' : 'Загрузить'}</button>
	</form>

	<form onsubmit={ask}>
		<label>Вопрос
			<textarea bind:value={question} maxlength="400" rows="2" disabled={busy !== null}
				placeholder="Например, когда заканчивается выдача номеров?"></textarea>
		</label>
		<button class="submit" disabled={busy !== null || !question.trim() || !collection.trim()}>
			{busy === 'answer' ? 'Ищем подтверждение…' : 'Задать вопрос'}
		</button>
	</form>
	{#if notice}<p role="status">{notice}</p>{/if}
	{#if error}<p class="error" role="alert">{error}</p>{/if}
	{#if result}
		<div class="result" aria-live="polite">
			{#if result.status === 'answered'}
				<h3>Найдено в документах</h3>
				{#each result.citations as citation (citation.source)}
					<article>
						<blockquote>{citation.quote}</blockquote>
						<button class="link" disabled={busy !== null} onclick={() => showSource(citation)}>
							{citation.document}{citation.page ? ` · с. ${citation.page}` : ''} · фрагмент {citation.part} ↗
						</button>
					</article>
				{/each}
			{:else}
				<p>{result.answer}</p>
			{/if}
			<AiDiagnostics trace={result.diagnostics} />
		</div>
	{/if}
</section>

<dialog bind:this={dialog} aria-labelledby="doc-source-title">
	{#if original}
		<h3 id="doc-source-title">{original.document}{original.page ? ` · с. ${original.page}` : ''}</h3>
		<p class="original">{original.body.slice(0, offset)}<mark>{original.match}</mark>{original.body.slice(offset + original.match.length)}</p>
	{/if}
	<form method="dialog"><button class="submit">Закрыть</button></form>
</dialog>

<style>
	section { display: grid; gap: 16px; margin-top: 20px; scroll-margin-top: 16px; }
	header, form, label, .result { display: grid; gap: 8px; min-width: 0; }
	h2, h3, p, blockquote { margin: 0; overflow-wrap: anywhere; }
	header p, label { color: var(--ink-2); }
	input, textarea, button { font: inherit; }
	input, textarea { box-sizing: border-box; width: 100%; min-width: 0; min-height: 44px; padding: 8px 12px; color: var(--ink); background: var(--page); border: 1px solid var(--line); border-radius: 10px; }
	input::file-selector-button { margin-right: 8px; }
	textarea { resize: vertical; }
	.submit { justify-self: start; min-height: 44px; padding: 7px 16px; border: 0; border-radius: 10px; color: var(--page); background: var(--accent); font-weight: 650; cursor: pointer; }
	button:disabled { opacity: .55; cursor: default; }
	.link { min-height: 44px; padding: 0; text-align: left; color: var(--accent); border: 0; background: transparent; cursor: pointer; overflow-wrap: anywhere; }
	article { padding: 12px; border: 1px solid var(--line); border-radius: 10px; overflow-wrap: anywhere; }
	blockquote { white-space: pre-wrap; }
	dialog { box-sizing: border-box; width: min(94vw, 630px); max-height: 85vh; padding: 20px; background: var(--page); color: inherit; border: 1px solid var(--line); border-radius: 14px; }
	dialog::backdrop { background: #000a; }
	.original { margin: 12px 0; white-space: pre-wrap; overflow-wrap: anywhere; }
	mark { color: var(--page); background: var(--accent); }
	.error { color: #ffb4a9; }
	@media (min-width: 650px) {
		.upload { grid-template-columns: minmax(0, 1fr) auto; align-items: end; }
	}
</style>
