<script lang="ts">
	import type { SourceStore } from '../../stores/sources.svelte.ts';
	import type { SourceChoice } from '../../stores/source-model.ts';

	let { store }: { store: SourceStore } = $props();

	// До первого чтения Garmin показываем всегда; дальше список строится из API.
	const providers = $derived<{ id: SourceChoice; label: string }[]>(
		store.sources.length > 0
			? store.sources.map(source => ({
				id: source.id as SourceChoice,
				label: source.id === 'garmin' ? 'Garmin' : source.id,
			}))
			: [{ id: 'garmin', label: 'Garmin' }],
	);
</script>

<fieldset class="switcher">
	<legend class="vh">Источник данных</legend>
	<label class="pill">
		<input
			type="radio"
			name="source"
			value="demo"
			checked={store.selected === 'demo'}
			onchange={() => store.select('demo')}
		/>
		<span>Демо</span>
	</label>
	{#each providers as provider (provider.id)}
		<label class="pill">
			<input
				type="radio"
				name="source"
				value={provider.id}
				checked={store.selected === provider.id}
				onchange={() => store.select(provider.id)}
			/>
			<span>{provider.label}</span>
		</label>
	{/each}
</fieldset>

<style>
	/* Токены тёмной темы берутся из недель/app.css; значения — запасные fallback. */
	.switcher {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 8px 10px;
		margin: 0;
		padding: 0;
		border: 0;
	}

	.vh {
		position: absolute;
		width: 1px;
		height: 1px;
		margin: -1px;
		padding: 0;
		overflow: hidden;
		clip-path: inset(50%);
		white-space: nowrap;
		border: 0;
	}

	.pill {
		position: relative;
		display: inline-flex;
	}

	.pill input {
		position: absolute;
		inset: 0;
		width: 100%;
		height: 100%;
		margin: 0;
		opacity: 0;
		cursor: pointer;
	}

	.pill span {
		display: inline-flex;
		align-items: center;
		min-height: 40px;
		padding: 0 16px;
		border: 1px solid var(--line, #2f3b36);
		border-radius: 999px;
		background: var(--control, #27352e);
		color: var(--ink, #fafcf6);
		font-weight: 600;
	}

	.pill input:checked + span {
		border-color: var(--accent, #c0fa68);
		background: var(--accent, #c0fa68);
		color: var(--on-accent, #111111);
	}

	.pill input:focus-visible + span {
		outline: 2px solid var(--accent, #c0fa68);
		outline-offset: 3px;
	}
</style>
