// Фикстуры контракта docs/contracts/fixtures для тестов доменной логики:
// единственные реальные файлы, которые читают тесты. Каждый вызов возвращает копию.
import { readFileSync } from 'node:fs';
import type { ErrorEnvelope, WeeksResponse } from '../../src/lib/domain/types.ts';

const FIXTURES = new URL('../../../../docs/contracts/fixtures/', import.meta.url);

export interface FixtureMeta {
	id: string;
	title: string;
	consumers: string[];
}

export interface Fixture<Body = unknown> {
	meta: FixtureMeta;
	request: {
		method?: string;
		path?: string;
		source?: string;
		sport?: string;
		week?: string;
		query?: Record<string, string>;
		body?: Record<string, unknown>;
	};
	expected: { status: number; body: Body };
}

interface Manifest {
	success_fixtures: string[];
	error_fixtures: string[];
}

const read = (name: string): unknown =>
	JSON.parse(readFileSync(new URL(name, FIXTURES), 'utf8')) as unknown;

const manifest = read('manifest.json') as Manifest;
const successFixtures = manifest.success_fixtures.map(path => read(path.replace('docs/contracts/fixtures/', '')) as Fixture);
const errorFixtureList = manifest.error_fixtures.map(path => read(path.replace('docs/contracts/fixtures/', '')) as Fixture);

/** Фикстура недель из docs/contracts/fixtures/weeks/. */
export function weekFixture(name: string): Fixture<WeeksResponse> {
	const found = successFixtures.find(fixture => fixture.meta.id === `weeks-${name}`);
	if (!found) throw new Error(`Нет фикстуры weeks/${name}.json`);
	return structuredClone(found) as Fixture<WeeksResponse>;
}

/** Все фикстуры ошибок контракта (M1 errors/ и M2 source-errors/). */
export function errorFixtures(): Fixture<ErrorEnvelope>[] {
	return errorFixtureList.map(fixture => structuredClone(fixture) as Fixture<ErrorEnvelope>);
}

/** Фикстура успешного ответа M2 (sources/ или syncs/) по идентификатору meta.id. */
export function sourceFixture<Body = unknown>(id: string): Fixture<Body> {
	const found = successFixtures.find(fixture => fixture.meta.id === id);
	if (!found) throw new Error(`Нет фикстуры ${id}.json`);
	return structuredClone(found) as Fixture<Body>;
}
