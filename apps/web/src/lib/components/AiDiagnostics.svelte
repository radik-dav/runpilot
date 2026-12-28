<script lang="ts">
	import type { AiTrace } from '../domain/types.ts';

	let { trace }: { trace: AiTrace } = $props();

	const stageLabels: Record<string, string> = {
		scope: 'Выбор редакции', snapshot: 'Чтение снимка', facts: 'Расчёт фактов',
		hybrid_search: 'Гибридный поиск', lexical_search: 'Поиск по тексту', retrieve: 'Поиск документов',
		generate: 'Вызов модели', compose: 'Подбор цитат', validate: 'Проверка', template: 'Шаблон',
	};
	const validationLabels: Record<string, string> = {
		not_run: 'Проверка не запускалась', accepted: 'Ответ модели принят', rejected: 'Ответ модели отклонён',
		no_evidence: 'Подтверждений для ответа нет', conflict: 'Найдены противоречия',
		source_excerpts: 'Показаны исходные выдержки', source_template: 'Ответ собран по шаблону',
	};
	const reasonLabels: Record<string, string> = {
		model_disabled: 'Модель выключена', model_busy: 'Модель занята',
		hybrid_search_failed: 'Гибридный поиск недоступен', retrieval_failed: 'Поиск недоступен',
		generation_failed: 'Вызов модели завершился ошибкой', model_timeout: 'Модель не ответила вовремя',
		invalid_response: 'Формат ответа модели неверен', validation_failed: 'Ответ не прошёл проверку',
		budget_timeout: 'Исчерпан бюджет времени',
	};
	const operationLabels: Record<string, string> = { embed: 'Эмбеддинги', generate: 'Ответ' };
	const formatter = new Intl.NumberFormat('ru', { maximumFractionDigits: 2 });
	const time = (ms: number) => `${formatter.format(ms)} мс`;
</script>

<details class="trace">
	<summary>Диагностика ответа</summary>
	<div class="trace__body">
		<p>{validationLabels[trace.validation] ?? trace.validation}</p>
		{#if trace.fallback_reason}
			<p>{reasonLabels[trace.fallback_reason] ?? trace.fallback_reason}</p>
		{/if}
		{#if trace.stages.length}
			<ol aria-label="Этапы">
				{#each trace.stages as stage, index (`${stage.name}-${index}`)}
					<li>{stageLabels[stage.name] ?? stage.name} · {time(stage.elapsed_ms)}{stage.status === 'failed' ? ' · ошибка' : ''}</li>
				{/each}
			</ol>
		{/if}
		{#if trace.models.length}
			<ul aria-label="Вызовы моделей">
				{#each trace.models as call, index (`${call.operation}-${index}`)}
					<li>{operationLabels[call.operation] ?? call.operation} · {call.model ?? 'Имя модели недоступно'} · {time(call.elapsed_ms)}{call.status === 'failed' ? ' · ошибка' : ''}
						<span class="tokens">Токены · вход {call.input_tokens ?? '—'}, выход {call.output_tokens ?? '—'}</span>
					</li>
				{/each}
			</ul>
		{/if}
		{#if trace.fragments.length}
			<ol aria-label="Найденные фрагменты">
				{#each trace.fragments as fragment (fragment.ref)}
					<li value={fragment.rank}><code>{fragment.ref}</code>{fragment.selected ? ' · в ответе' : ''}</li>
				{/each}
			</ol>
		{/if}
	</div>
</details>

<style>
	.trace { margin-top: 12px; padding: 10px 0 0; border-top: 1px solid var(--line); }
	summary { color: var(--ink-2); cursor: pointer; font-size: .9rem; }
	.trace__body { display: grid; gap: 8px; margin-top: 10px; font-size: .85rem; overflow-wrap: anywhere; }
	p, ol, ul { margin: 0; }
	ol, ul { padding-inline-start: 1.4rem; }
	.tokens { display: block; color: var(--ink-2); }
</style>
