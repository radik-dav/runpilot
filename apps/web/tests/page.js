// Каркас страницы и подменяемые глобалы браузера для тестов weeks/view.js,
// weeks/app.js и weeks/activity.js. Каркас повторяет weeks/index.html: тесты не читают его с диска.
import { createDocument } from './dom.js';

export function createPage(search = '') {
  const document = createDocument();
  const h = elementFactory(document);
  const badge = h('span', { id: 'source-badge', class: 'badge', hidden: '' }, 'демо');
  document.body.append(
    h('div', { class: 'wrap' },
      h('header', { class: 'top' },
        h('strong', { class: 'brand' }, 'RunPilot'),
        h('p', { class: 'source' }, 'Источник: ', h('span', { id: 'source-name', class: 'source__name' }), ' ', badge)),
      h('main', null,
        h('h1', null, 'Сравнение недель'),
        h('div', { class: 'controls' },
          h('fieldset', { class: 'sport' },
            h('legend', null, 'Вид спорта'),
            h('label', { class: 'pill' }, h('input', { type: 'radio', name: 'sport', value: 'run', checked: '' }), h('span', null, 'Бег')),
            h('label', { class: 'pill' }, h('input', { type: 'radio', name: 'sport', value: 'bike' }), h('span', null, 'Велосипед'))),
          h('div', { class: 'week' }, h('label', { for: 'week' }, 'Неделя'), h('select', { id: 'week' }))),
        h('div', { id: 'result', class: 'result', tabindex: '-1', 'aria-busy': 'true' },
          h('div', { class: 'state' },
            h('span', { class: 'spinner', 'aria-hidden': 'true' }),
            h('h2', { class: 'state__title' }, 'Загрузка…'))))),
    h('p', { id: 'status', class: 'vh', role: 'status' }),
    h('div', { id: 'alert', class: 'vh', role: 'alert' }),
    h('dialog', { id: 'activity', class: 'activity', 'aria-labelledby': 'activity-title' },
      h('div', { class: 'activity__content', 'aria-live': 'polite' }),
      h('form', { class: 'activity__actions', method: 'dialog' },
        h('button', { class: 'btn btn--secondary', value: 'close' }, 'Закрыть'))),
  );

  const urls = [];
  const frames = [];
  return {
    document,
    urls,
    // Кадры requestAnimationFrame выполняет тест, когда содержимое уже отрисовано.
    flushFrames() {
      for (const frame of frames.splice(0)) frame();
    },
    globals: {
      document,
      window: { matchMedia: () => ({ matches: false }) },
      location: { search, pathname: '/' },
      history: { replaceState: (state, title, url) => urls.push(url) },
      requestAnimationFrame: callback => frames.push(callback),
    },
  };
}

// Подменяет глобалы до импорта модулей клиента и возвращает функцию, восстанавливающую прежние значения.
export function installGlobals(values) {
  const previous = Object.keys(values).map(name => [name, Object.getOwnPropertyDescriptor(globalThis, name)]);
  for (const [name, value] of Object.entries(values)) {
    Object.defineProperty(globalThis, name, { value, writable: true, configurable: true, enumerable: true });
  }
  return () => {
    for (const [name, descriptor] of previous) {
      if (descriptor) Object.defineProperty(globalThis, name, descriptor);
      else delete globalThis[name];
    }
  };
}

export function jsonResponse(status, body) {
  return { ok: status < 400, status, json: async () => structuredClone(body) };
}

export function textResponse(status, text) {
  return {
    ok: status < 400,
    status,
    json: async () => {
      throw new SyntaxError(`Не JSON: ${text.slice(0, 20)}`);
    },
  };
}

// Заглушка fetch: каждая ссылка проходит через respond(url, options); вызовы запоминаются.
export function createFetch(respond) {
  const calls = [];
  const fetch = async (url, options) => {
    calls.push({ url: String(url), options });
    return respond(String(url), options);
  };
  return { fetch, calls };
}

// Ждёт условия короткими шагами: асинхронная работа клиента конечна, но число тактов заранее неизвестно.
export async function waitFor(condition, { timeout = 2000, step = 2 } = {}) {
  const deadline = Date.now() + timeout;
  while (!condition()) {
    if (Date.now() > deadline) throw new Error('Условие не выполнено за отведённое время');
    await new Promise(resolve => setTimeout(resolve, step));
  }
}

function elementFactory(document) {
  return (tag, attrs, ...children) => {
    const node = document.createElement(tag);
    for (const [name, value] of Object.entries(attrs ?? {})) {
      if (value !== null && value !== undefined && value !== false) node.setAttribute(name, String(value));
    }
    node.append(...children.flat(Infinity).filter(child => child !== null && child !== undefined && child !== false));
    return node;
  };
}
