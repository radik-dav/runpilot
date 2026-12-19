// Фикстуры контракта docs/contracts/fixtures для тестов клиента: единственные реальные файлы,
// которые читают тесты. Каждый вызов возвращает копию, чтобы тест мог менять тело ответа.
import { readFileSync } from 'node:fs';

const FIXTURES = new URL('../../../docs/contracts/fixtures/', import.meta.url);

const read = name => JSON.parse(readFileSync(new URL(name, FIXTURES), 'utf8'));
const manifest = read('manifest.json');
const weekFixtures = manifest.success_fixtures.map(path => read(path.replace('docs/contracts/fixtures/', '')));

export function weekFixture(name) {
  const found = weekFixtures.find(fixture => fixture.meta.id === `weeks-${name}`);
  if (!found) throw new Error(`Нет фикстуры weeks/${name}.json`);
  return structuredClone(found);
}

export const errorFixtures = () => manifest.error_fixtures.map(path => read(path.replace('docs/contracts/fixtures/', '')));

// Неделя, о которой источнику неизвестно ничего: все дни missing, как отвечает демо без фикстуры.
export function emptyWeekBody() {
  const body = weekFixture('run-growth').expected.body;
  for (const week of Object.values(body.weeks)) {
    Object.assign(week, { coverage_status: 'incomplete', covered_days: 0, total_m: null, duration_s: null, sessions: 0, activities: [] });
    for (const day of week.days) {
      Object.assign(day, { state: 'missing', distance_m: null, duration_s: null, sessions: 0, activity_ids: [] });
    }
  }
  Object.assign(body.comparison, {
    status: 'incomplete', dynamics_available: false, change_m: null, change_percent: null, unavailable_reasons: ['incomplete_coverage'],
  });
  body.evidence = {};
  return body;
}
