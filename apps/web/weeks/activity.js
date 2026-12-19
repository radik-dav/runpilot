// Карточка занятия: диалог открывается по ссылке из списка занятий дня,
// данные приходят из GET /api/v1/activities/{id}.
import { buildActivity, buildActivityFailure, buildActivityPending } from './view.js';

// Модификаторы клика оставляем браузеру: ссылка открывается как JSON в новой вкладке.
const isPlainClick = event => !event.defaultPrevented && event.button === 0
  && !event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey;

export function mountActivity(dialog, { load, timeZone }) {
  const content = dialog.querySelector('.activity__content');
  // Номер последнего открытия: карточка более раннего запроса не заменяет свежую.
  let sequence = 0;

  document.addEventListener('click', event => {
    const link = event.target.closest('a[href^="/api/v1/activities/"]');
    if (link && isPlainClick(event)) {
      event.preventDefault();
      open(link);
    }
  });

  async function open(link) {
    const id = ++sequence;
    // Зона профиля — из ответа, который отрисовал ссылку: пока карточка грузится, неделя может смениться.
    const zone = timeZone();
    content.replaceChildren(...buildActivityPending());
    if (!dialog.open) dialog.showModal();
    let nodes;
    try {
      nodes = buildActivity(await load(link.getAttribute('href')), zone);
    } catch (error) {
      nodes = buildActivityFailure(error);
    }
    if (id === sequence) content.replaceChildren(...nodes);
  }
}
