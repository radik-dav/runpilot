// Безопасность ссылок занятия: ссылкой допускается только путь занятия
// с тем же id, что и у карточки; любое другое значение показывается текстом.
import type { ActivityRef } from './types.ts';

export const ACTIVITY_PATH = '/api/v1/activities/';

export function isSafeActivityLink(activity: ActivityRef): boolean {
	return typeof activity.id === 'string' && activity.url === `${ACTIVITY_PATH}${activity.id}`;
}

export function activityHref(activity: ActivityRef): string | null {
	return isSafeActivityLink(activity) ? activity.url : null;
}
