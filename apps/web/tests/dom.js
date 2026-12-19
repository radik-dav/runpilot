// Подставной DOM для тестов клиента: ровно то, что используют weeks/view.js, weeks/app.js
// и weeks/activity.js, и селекторы, которыми их проверяют тесты. Без зависимостей.
// Поддерживаемые селекторы: тег, .класс, #id, [атрибут], [атрибут="значение"],
// [атрибут^="значение"], [атрибут$="значение"], [атрибут*="значение"] и комбинатор потомка.

// Object.assign вычисляет аксессоры, поэтому свойства переносятся вместе с дескрипторами.
const mixin = (target, ...sources) => Object.defineProperties(target, Object.assign({}, ...sources.map(Object.getOwnPropertyDescriptors)));

const ATTRIBUTE_NAME = '[\\w-]+';
const SIMPLE = new RegExp(`([a-zA-Z][\\w-]*)|#([\\w-]+)|\\.([\\w-]+)|\\[(${ATTRIBUTE_NAME})(?:([\\^$*]?=)"([^"]*)")?\\]`, 'g');

class FakeNode {
  constructor() {
    this.parentNode = null;
    this.childNodes = [];
  }

  get textContent() {
    return this.childNodes.map(child => child.textContent).join('');
  }
}

export class Text extends FakeNode {
  constructor(data) {
    super();
    this.nodeType = 3;
    this.data = String(data);
  }

  get textContent() {
    return this.data;
  }
}

export class FakeEvent {
  constructor(type, { target, bubbles = true } = {}) {
    this.type = type;
    this.target = target;
    this.bubbles = bubbles;
    this.button = 0;
    this.defaultPrevented = false;
    this.metaKey = false;
    this.ctrlKey = false;
    this.shiftKey = false;
    this.altKey = false;
  }

  preventDefault() {
    this.defaultPrevented = true;
  }
}

// Слушатели есть у элементов и у документа: событие поднимается до него.
const EVENTS = {
  addEventListener(type, handler) {
    this.listeners.set(type, [...(this.listeners.get(type) ?? []), handler]);
  },

  dispatchEvent(event) {
    event.target ??= this;
    for (let node = this; node; node = node.parentNode) {
      event.currentTarget = node;
      for (const handler of node.listeners.get(event.type) ?? []) handler.call(node, event);
      if (!event.bubbles) break;
    }
    return !event.defaultPrevented;
  },
};

const TREE = {
  append(...nodes) {
    for (const node of nodes) {
      const child = node instanceof FakeNode ? node : new Text(node);
      child.parentNode?.removeChild(child);
      child.parentNode = this;
      this.childNodes.push(child);
    }
  },

  replaceChildren(...nodes) {
    this.childNodes = [];
    this.append(...nodes);
  },

  removeChild(child) {
    this.childNodes = this.childNodes.filter(node => node !== child);
    child.parentNode = null;
    return child;
  },

  get children() {
    return this.childNodes.filter(child => child.nodeType === 1);
  },

  contains(node) {
    for (let current = node; current; current = current.parentNode) {
      if (current === this) return true;
    }
    return false;
  },

  querySelectorAll(selector) {
    const found = [];
    const visit = node => {
      for (const child of node.children) {
        if (matches(child, selector)) found.push(child);
        visit(child);
      }
    };
    visit(this);
    return found;
  },

  querySelector(selector) {
    return this.querySelectorAll(selector)[0] ?? null;
  },
};

export class Element extends FakeNode {
  constructor(tag, ownerDocument, namespaceURI = null) {
    super();
    this.nodeType = 1;
    this.tagName = tag.toUpperCase();
    this.ownerDocument = ownerDocument;
    this.namespaceURI = namespaceURI;
    this.attributes = new Map();
    this.listeners = new Map();
    this.styleValues = new Map();
    this.disabled = false;
    this.checked = false;
    this.scrollIntoViewCalls = 0;
  }

  // hidden и open, как в браузере, отражают одноимённые атрибуты.
  get hidden() {
    return this.attributes.has('hidden');
  }

  set hidden(value) {
    if (value) this.setAttribute('hidden', '');
    else this.removeAttribute('hidden');
  }

  get open() {
    return this.attributes.has('open');
  }

  set open(value) {
    if (value) this.setAttribute('open', '');
    else this.removeAttribute('open');
  }

  get id() {
    return this.attributes.get('id') ?? '';
  }

  set id(value) {
    this.setAttribute('id', value);
  }

  get className() {
    return this.attributes.get('class') ?? '';
  }

  set className(value) {
    this.setAttribute('class', value);
  }

  get classList() {
    const classes = () => this.className.split(/\s+/).filter(Boolean);
    return {
      contains: name => classes().includes(name),
      add: (...names) => this.setAttribute('class', [...new Set([...classes(), ...names])].join(' ')),
      remove: (...names) => this.setAttribute('class', classes().filter(name => !names.includes(name)).join(' ')),
    };
  }

  get dataset() {
    const toAttribute = key => `data-${String(key).replace(/[A-Z]/g, letter => `-${letter.toLowerCase()}`)}`;
    return new Proxy({}, {
      get: (_, key) => this.attributes.get(toAttribute(key)),
      set: (_, key, value) => {
        this.setAttribute(toAttribute(key), value);
        return true;
      },
      has: (_, key) => this.attributes.has(toAttribute(key)),
    });
  }

  // Значение — свойство, пока его не задали, берётся из одноимённого атрибута.
  get textContent() {
    return super.textContent;
  }

  set textContent(value) {
    this.replaceChildren(...(value === '' ? [] : [value]));
  }

  get value() {
    return this.ownValue ?? this.attributes.get('value') ?? '';
  }

  set value(value) {
    this.ownValue = String(value);
  }

  get style() {
    return {
      setProperty: (name, value) => this.styleValues.set(name, String(value)),
      getPropertyValue: name => this.styleValues.get(name) ?? '',
    };
  }

  setAttribute(name, value) {
    this.attributes.set(name, String(value));
    if (name === 'checked') this.checked = true;
  }

  getAttribute(name) {
    return this.attributes.get(name) ?? null;
  }

  hasAttribute(name) {
    return this.attributes.has(name);
  }

  removeAttribute(name) {
    this.attributes.delete(name);
  }

  matches(selector) {
    return matches(this, selector);
  }

  closest(selector) {
    for (let node = this; node; node = node.parentNode) {
      if (node instanceof Element && matches(node, selector)) return node;
    }
    return null;
  }

  click() {
    return this.dispatchEvent(new FakeEvent('click', { target: this }));
  }

  focus() {
    this.ownerDocument.activeElement = this;
  }

  scrollIntoView() {
    this.scrollIntoViewCalls += 1;
  }

  showModal() {
    this.open = true;
  }

  close() {
    this.open = false;
  }
}

mixin(Element.prototype, EVENTS, TREE);

export class Document extends FakeNode {
  constructor() {
    super();
    this.nodeType = 9;
    this.listeners = new Map();
    this.activeElement = null;
    this.documentElement = this.createElement('html');
    this.body = this.createElement('body');
    this.append(this.documentElement);
    this.documentElement.append(this.body);
    this.activeElement = this.body;
  }

  createElement(tag) {
    return new Element(tag, this);
  }

  createElementNS(namespace, tag) {
    return new Element(tag, this, namespace);
  }

  get textContent() {
    return super.textContent;
  }
}

mixin(Document.prototype, EVENTS, TREE);

export function createDocument() {
  return new Document();
}

// Составной селектор разбирается на простые части; всё, что не описано выше, — ошибка теста.
function parseCompound(selector) {
  const parts = [];
  SIMPLE.lastIndex = 0;
  let match;
  let end = 0;
  while ((match = SIMPLE.exec(selector))) {
    if (match.index !== end) throw new Error(`Селектор не поддерживается: ${selector}`);
    end = SIMPLE.lastIndex;
    parts.push(match);
  }
  if (end !== selector.length) throw new Error(`Селектор не поддерживается: ${selector}`);
  return parts;
}

function matchesCompound(element, parts) {
  return parts.every(([whole, tag, id, className, name, operator, value]) => {
    if (tag) return element.tagName === tag.toUpperCase();
    if (id) return element.id === id;
    if (className) return element.classList.contains(className);
    const actual = element.getAttribute(name);
    if (actual === null) return false;
    if (!operator) return true;
    const expected = value;
    return operator === '=' ? actual === expected
      : operator === '^=' ? actual.startsWith(expected)
        : operator === '$=' ? actual.endsWith(expected)
          : actual.includes(expected);
  });
}

function matches(element, selector) {
  if (/[>+~]/.test(selector)) throw new Error(`Комбинатор не поддерживается: ${selector}`);
  const [last, ...ancestors] = selector.trim().split(/\s+/).reverse().map(parseCompound);
  if (!matchesCompound(element, last)) return false;
  let node = element.parentNode;
  for (const compound of ancestors) {
    while (node && !(node instanceof Element && matchesCompound(node, compound))) node = node.parentNode;
    if (!node) return false;
    node = node.parentNode;
  }
  return true;
}
