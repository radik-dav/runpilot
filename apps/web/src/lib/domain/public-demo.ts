import { SourceError } from './errors.ts';
import type { ActivityCard, CalendarResponse, RunResponse, WeeksResponse } from './types.ts';

export const publicDemoBase = import.meta.env?.VITE_PUBLIC_DEMO_BASE || '';
export const publicDemo = Boolean(publicDemoBase);

type Clause = { id: string; topic: string; title: string; quote: string };
type Race = { id: string; title: string; revisions: string[] };
type Snapshot = {
	calendar: CalendarResponse;
	weeks: Record<string, WeeksResponse>;
	activities: Record<string, ActivityCard>;
	runs: Record<string, RunResponse>;
	catalog: { today: string; races: Race[] };
	revisions: Record<string, Clause[]>;
	topics: Record<string, [string, string]>;
	boundary: string;
	unsupported: string;
};

let pending: Promise<Snapshot> | undefined;
export function publicSnapshot(): Promise<Snapshot> {
	pending ??= fetch(`${publicDemoBase}/demo/data.json`).then(response => {
		if (!response.ok) throw new SourceError({ hint: 'Материалы демо временно недоступны.' });
		return response.json() as Promise<Snapshot>;
	}).catch(error => {
		pending = undefined;
		throw error;
	});
	return pending;
}

export function demoEntry<T>(value: T | undefined): T {
	if (value === undefined) throw new SourceError({ hint: 'Для выбранного периода нет примера.' });
	return value;
}

export function publicRuleUrl(race: string, revision: string): string {
	return `${publicDemoBase}/demo/rules/${encodeURIComponent(race)}/${encodeURIComponent(revision)}/`;
}

export async function answerPublicRules(race: string, date: string, question: string) {
	const start = performance.now();
	const data = await publicSnapshot();
	const selected = demoEntry(data.catalog.races.find(item => item.id === race));
	const revision = selected.revisions.find(item => item <= (date || data.catalog.today)) ?? null;
	const matches: string[] = [];
	let missing = false;
	const unsupported = new RegExp(data.unsupported, 'u');
	for (const part of question.toLowerCase().replaceAll('ё', 'е').replaceAll(',', ';')
		.split(new RegExp(data.boundary, 'u')).filter(value => value.trim())) {
		const topics = Object.entries(data.topics).filter(([, [, pattern]]) =>
			new RegExp(pattern.replaceAll('\\w', '[\\p{L}\\p{N}_]'), 'u').test(part)).map(([topic]) => topic);
		if (!topics.length || unsupported.test(part)) missing = true;
		else matches.push(...(topics.length > 1 ? topics.filter(topic => topic !== 'pickup-time') : topics));
	}
	const clauses = revision ? demoEntry(data.revisions[`${race}/${revision}`]) : [];
	const citations = revision ? Array.from(new Set(matches)).flatMap(topic => {
		const found = clauses.filter(clause => clause.topic === topic);
		if (!found.length) missing = true;
		return found.map(clause => ({ ...clause, url: `${publicRuleUrl(race, revision)}#${clause.id}` }));
	}) : [];
	const conflict = new Set(citations.map(clause => clause.topic)).size < citations.length;
	return {
		revision, citations,
		status: !citations.length ? 'unanswered' : conflict ? 'conflict' : missing ? 'partial' : 'answered',
		mode: 'excerpts', search: 'lexical', model: null, fallback: false,
		elapsed_ms: Math.round(performance.now() - start),
	} as const;
}
