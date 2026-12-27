<script lang="ts">
	import RulesPanel from '../lib/components/rules/RulesPanel.svelte';
	import { page } from '$app/state';
	import SourceSwitcher from '../lib/components/sources/SourceSwitcher.svelte';
	import SourcePanel from '../lib/components/sources/SourcePanel.svelte';
	import WeekComparisonView from '../lib/components/weeks/WeekComparisonView.svelte';
	import { SourceStore } from '../lib/stores/sources.svelte.ts';

	// Единый экземпляр хранилища источника на всю страницу; dispose() при уничтожении.
	const store = new SourceStore();
	let weeksVersion = $state(0);

	// Восстановление источника из адреса (?source=garmin) при загрузке.
	const initialSource = page.url.searchParams.get('source');
	if (initialSource === 'demo' || initialSource === 'garmin') {
		if (store.selected !== initialSource) store.select(initialSource);
	}

	$effect(() => {
		return () => store.dispose();
	});

	// После завершения импорта перечитываем обзор недель, если выбран garmin.
	function onSnapshotChanged(): void {
		if (store.selected === 'garmin') weeksVersion += 1;
	}
</script>

<div class="wrap">
	<header class="top">
		<strong class="brand">RunPilot</strong>
		<a class="rules-link" href="#rules">Регламенты стартов</a>
		<SourceSwitcher {store} />
	</header>

	<SourcePanel {store} onSnapshotChanged={onSnapshotChanged} />

	<WeekComparisonView
		source={store.selected}
		reloadToken={weeksVersion}
		onResetSource={() => store.select('demo')}
	/>
	<RulesPanel />
</div>

<style>
	.wrap {
		max-width: 980px;
		margin: 0 auto;
		padding: 20px 14px 56px;
	}

	@media (min-width: 720px) {
		.wrap {
			padding: 32px 24px 64px;
		}
	}

	.top {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		justify-content: space-between;
		gap: 8px 16px;
		border-bottom: 1px solid var(--line);
		padding-bottom: 12px;
	}

	.rules-link {
		color: var(--ink-2);
		font-size: .875rem;
		text-underline-offset: .2em;
	}

	.brand {
		color: var(--accent);
		font: bold italic 22px system-ui, sans-serif;
	}
</style>
