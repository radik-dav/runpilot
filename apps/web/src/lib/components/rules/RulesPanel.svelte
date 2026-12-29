<script lang="ts">
	import AiDiagnostics from '../AiDiagnostics.svelte';
	import RulesDatePicker from './RulesDatePicker.svelte';
	import type { AiTrace } from '../../domain/types.ts';
	import { publicDemo, publicSnapshot, answerPublicRules, publicRuleUrl } from '../../domain/public-demo.ts';
	import { onMount } from 'svelte';

	type Race = { id: string; title: string; revisions: string[] };
	type Answer = {
		revision: string | null;
		mode: 'extractive_rag' | 'excerpts';
		search: 'lexical' | 'hybrid';
		status: 'answered' | 'partial' | 'conflict' | 'unanswered';
		fallback: boolean;
		model: string | null;
		elapsed_ms: number;
		diagnostics?: AiTrace;
		citations: { id: string; title: string; quote: string; url: string }[];
	};

	const examples = [
		['Номер и документы', 'Успею забрать номер в день старта и что взять с собой?'],
		['Камера хранения', 'Когда открывается камера хранения?'],
		['Парковка', 'Есть ли парковка?']
	];
	let races = $state<Race[]>([]);
	let race = $state('');
	let asOf = $state('');
	let today = $state('');
	let question = $state('');
	let answer = $state<Answer | null>(null);
	let pending = $state(false);
	let catalogError = $state(false);
	let error = $state(false);
	let active: AbortController | undefined;
	const selectedRace = $derived(races.find((item) => item.id === race));
	const revision = $derived(selectedRace?.revisions.find((value) => value <= (asOf || today)));

	async function loadCatalog(signal?: AbortSignal) {
		catalogError = false;
		try {
			const data = publicDemo ? (await publicSnapshot()).catalog : await fetch('/api/v1/rules', { signal }).then(response => {
				if (!response.ok) throw new Error();
				return response.json();
			});
			races = data.races;
			race = data.races[0]?.id ?? '';
			today = data.today;
		} catch {
			if (!signal?.aborted) catalogError = true;
		}
	}

	onMount(() => {
		const catalog = new AbortController();
		void loadCatalog(catalog.signal);
		return () => {
			catalog.abort();
			active?.abort();
		};
	});

	function clearAnswer() {
		active?.abort();
		active = undefined;
		answer = null;
		pending = false;
		error = false;
	}

	async function ask(event: SubmitEvent) {
		event.preventDefault();
		if (!question.trim() || !race) return;
		clearAnswer();
		const request = new AbortController();
		active = request;
		pending = true;
		try {
			const data: Answer = publicDemo ? await answerPublicRules(race, asOf, question) : await fetch('/api/v1/rules/answer', {
				method: 'POST',
				headers: { 'Content-Type': 'application/json' },
				body: JSON.stringify({ race, question, as_of: asOf || null }),
				signal: request.signal
			}).then(response => {
				if (!response.ok) throw new Error();
				return response.json();
			});
			if (active === request) answer = data;
		} catch {
			if (active === request) error = true;
		} finally {
			if (active === request) pending = false;
		}
	}

	function formatDate(date: string) {
		return new Intl.DateTimeFormat('ru', { dateStyle: 'long', timeZone: 'UTC' }).format(
			new Date(date + 'T00:00:00Z')
		);
	}
</script>

<section id="rules" class="card rules" aria-labelledby="rules-heading">
	<header>
		<h2 id="rules-heading">Вопросы по регламенту</h2>
		<p>Задайте вопрос о старте и проверьте ответ по пунктам правил. Все старты вымышлены.</p>
	</header>

	{#if catalogError}
		<p role="alert">Каталог стартов недоступен.</p>
		<button class="chip" type="button" onclick={() => loadCatalog()}>Повторить</button>
	{:else if races.length === 0}
		<p role="status">Загружаем регламенты…</p>
	{:else}
		<form onsubmit={ask}>
			<div class="filters">
				<label>
					<span>Старт</span>
					<span class="select-field">
						<select bind:value={race} onchange={clearAnswer}>
							{#each races as item (item.id)}
								<option value={item.id}>{item.title}</option>
							{/each}
						</select>
					</span>
				</label>
				<RulesDatePicker date={asOf || today} onDateChange={(date) => {
					asOf = date;
					clearAnswer();
				}} />
			</div>
			{#if revision}
				<a class="revision" target="_blank" rel="noopener" href={publicDemo ? publicRuleUrl(race, revision) : `/api/v1/rules/${race}/${revision}`}>
					Регламент от {formatDate(revision)} ↗
				</a>
			{:else}
				<p class="revision">На эту дату редакции ещё нет.</p>
			{/if}
			<label>Ваш вопрос
				<textarea bind:value={question} oninput={clearAnswer} maxlength="400" rows="2"
					placeholder="Например, когда можно забрать номер?"></textarea>
			</label>
			<div class="examples" aria-label="Примеры вопросов">
				{#each examples as [label, example] (label)}
					<button class="chip" type="button" onclick={() => {
						clearAnswer();
						question = example;
					}}>{label}</button>
				{/each}
			</div>
			<button class="submit" disabled={pending || !question.trim()}>
				{pending ? 'Ищем в регламенте…' : 'Задать вопрос'}
			</button>
		</form>

		<div aria-live="polite">
			{#if error}
				<p class="notice" role="alert">Ответ недоступен. Попробуйте задать вопрос ещё раз.</p>
			{:else if answer}
				<div class="result">
					<div class="result-header">
						<h3>{answer.status === 'unanswered' ? 'Ответ не найден' : 'По регламенту'}</h3>
						<span>{answer.mode === 'extractive_rag' ? answer.model : 'Режим выдержек'} · {(answer.elapsed_ms / 1000).toFixed(2)} с</span>
					</div>
					{#if answer.status === 'unanswered'}
						<p>{answer.revision ? 'В этой редакции нет подтверждения для вопроса.' : 'На выбранную дату регламент не опубликован.'}</p>
					{:else if answer.status === 'partial'}
						<p class="notice">В регламенте нашёлся ответ только на часть вопроса.</p>
					{:else if answer.status === 'conflict'}
						<p class="notice">В регламенте есть расходящиеся пункты. Уточните правило у организатора.</p>
					{/if}
					{#if answer.fallback}
						<p class="notice">Локальная модель не вернула проверенный ответ. Показаны выдержки.</p>
					{/if}
					{#each answer.citations as citation (citation.id)}
						<article>
							<h4>{citation.title}</h4>
							<blockquote>{citation.quote}</blockquote>
							<a target="_blank" rel="noopener" href={citation.url}>Пункт «{citation.title}» ↗</a>
						</article>
					{/each}
					{#if answer.diagnostics}<AiDiagnostics trace={answer.diagnostics} />{/if}
				</div>
			{/if}
		</div>
	{/if}
</section>

<style>
	.rules { margin-top: 24px; scroll-margin-top: 16px; }
	header, form, label, .result { display: grid; gap: 8px; }
	h2, h3, h4, p, blockquote { margin: 0; }
	header { margin-bottom: 20px; }
	h2 { font-size: clamp(20px, 4vw, 26px); line-height: 1.2; }
	p, .result-header span { color: var(--ink-2); }
	form, .result { gap: 14px; }
	label { min-width: 0; gap: 7px; color: var(--ink-2); font-size: .875rem; font-weight: 550; }
	.filters { display: grid; gap: 12px; }
	select, textarea, button { font: inherit; }
	select, textarea, .chip {
		color: var(--ink);
		background: var(--control);
		border: 1px solid var(--baseline);
		border-radius: 12px;
		padding: 10px 12px;
		min-width: 0;
	}
	select, textarea { width: 100%; font-size: 1rem; font-weight: 400; }
	select { appearance: none; min-height: 48px; padding-right: 36px; cursor: pointer; }
	.select-field { position: relative; }
	.select-field::after {
		content: '';
		position: absolute;
		top: 50%;
		right: 16px;
		width: 8px;
		height: 8px;
		border: solid var(--ink-2);
		border-width: 0 1.5px 1.5px 0;
		transform: translateY(-70%) rotate(45deg);
		pointer-events: none;
	}
	textarea { min-height: 84px; resize: vertical; }
	textarea::placeholder { color: var(--ink-3); }
	a { color: var(--accent); text-underline-offset: .2em; }
	.revision, article a, .result-header span { font-size: .85rem; }
	.examples, .result-header { display: flex; flex-wrap: wrap; align-items: baseline; gap: 8px 14px; }
	.result-header { justify-content: space-between; }
	button { cursor: pointer; }
	.chip { min-height: 38px; border-color: var(--line); border-radius: 999px; padding-block: 6px; font-size: .85rem; }
	.chip:hover { border-color: var(--accent); }
	.submit { justify-self: start; min-height: 44px; border: 0; border-radius: 10px;
		padding: 8px 16px; background: var(--accent); color: var(--on-accent); font-weight: 650; }
	.submit:disabled { opacity: .55; cursor: default; }
	.result { margin-top: 18px; border-top: 1px solid var(--line); padding-top: 16px; }
	article { padding: 14px; background: var(--page); border-radius: 12px; overflow-wrap: anywhere; }
	blockquote { padding-left: 12px; border-left: 2px solid var(--baseline); margin: 6px 0 10px; }
	.notice { margin-top: 6px; color: var(--warning); }
	@media (min-width: 640px) {
		.filters { grid-template-columns: minmax(0, 1fr) clamp(220px, 30%, 284px); }
	}
</style>
