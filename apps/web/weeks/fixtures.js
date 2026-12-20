// Адаптер, отдающий ответы из фикстур контракта. Требует статический сервер
// из корня репозитория: файлы читаются по относительному пути.
import { SourceError, delayFor, parseDelaySpec } from './adapter.js';

const REPO_ROOT = new URL('../../../', import.meta.url);
const WEEKS_PATH = '/api/v1/weeks';
const ACTIVITY_PATH = '/api/v1/activities/';
// Фикстуры другого профиля (timezone-change.json) клиенту не принадлежат.
const CLIENT = 'RP-04';

const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));

export function createFixtureAdapter({ delay = parseDelaySpec('') } = {}) {
  let pending = null;

  function catalog() {
    if (!pending) {
      pending = loadCatalog().catch(error => {
        pending = null;
        throw error;
      });
    }
    return pending;
  }

  return {
    async listWeeks(sport) {
      const { success } = await catalog();
      const weeks = success
        .filter(fixture => !sport || fixture.request.sport === sport)
        .map(fixture => fixture.request.week);
      return [...new Set(weeks)].sort().reverse();
    },

    async load({ source, sport, week }) {
      await sleep(delayFor(delay, { source, sport, week }));
      const { success, errors } = await catalog();
      const query = { source, sport, week };
      const found = success.find(fixture => sameRequest(fixture.request, query));
      if (found) return found.expected.body;
      const failed = errors.find(fixture => fixture.request.path === WEEKS_PATH && rejectsQuery(fixture, query));
      if (failed) throw new SourceError({ status: failed.expected.status, envelope: failed.expected.body });
      throw new SourceError({ hint: `Для запроса source=${source}, sport=${sport}, week=${week} нет фикстуры в docs/contracts/fixtures.` });
    },

    async loadActivity(url) {
      const id = url.slice(ACTIVITY_PATH.length);
      const { success, errors } = await catalog();
      const cards = success.flatMap(fixture => ['current', 'previous'].flatMap(role => fixture.expected.body.weeks[role].activities));
      const found = cards.find(activity => activity.id === id);
      if (found) return found;
      const failed = errors.find(fixture => fixture.request.path === url);
      if (failed) throw new SourceError({ status: failed.expected.status, envelope: failed.expected.body });
      throw new SourceError({ hint: `Для занятия ${id} нет фикстуры в docs/contracts/fixtures.` });
    },
  };
}

// Фикстура ошибки относится к запросу, если в нём повторяется её неверный параметр:
// details.field и details.value для 422, details.source для 404 и 503.
function rejectsQuery(fixture, query) {
  const { details } = fixture.expected.body.error;
  const field = details.field ?? 'source';
  return query[field] === (details.value ?? details.source);
}

function sameRequest(left, right) {
  return ['source', 'sport', 'week'].every(key => left[key] === right[key]);
}

async function readJson(path) {
  const response = await fetch(new URL(path, REPO_ROOT), { cache: 'no-cache' });
  if (!response.ok) {
    throw new SourceError({ hint: `Не удалось открыть ${path} (HTTP ${response.status}). Сервер нужно запускать из корня репозитория.` });
  }
  return response.json();
}

async function loadCatalog() {
  const manifest = await readJson('docs/contracts/fixtures/manifest.json');
  const [success, errors] = await Promise.all(
    [manifest.success_fixtures, manifest.error_fixtures].map(paths => Promise.all(paths.map(readJson))),
  );
  return {
    success: success.filter(fixture => fixture.meta.consumers.includes(CLIENT)),
    // Ошибки управления источником (M2, потребители RP-11/RP-12) относятся к интерфейсу M3.
    errors: errors.filter(fixture => fixture.meta.consumers.includes(CLIENT)),
  };
}
