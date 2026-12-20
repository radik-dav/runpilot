// Безопасность ссылок links.ts: допускается только путь занятия с тем же id.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { ACTIVITY_PATH, activityHref, isSafeActivityLink } from '../../src/lib/domain/links.ts';
import type { ActivityRef } from '../../src/lib/domain/types.ts';

const UNSAFE: { id: unknown; url: unknown }[] = [
	{ id: 'demo:current:7', url: 'javascript:alert(1)' },
	{ id: 'demo:current:7', url: 'JAVASCRIPT:alert(1)' },
	{ id: 'demo:current:7', url: ' javascript:alert(1)' },
	{ id: 'demo:current:7', url: 'data:text/html,<script>alert(1)</script>' },
	{ id: 'demo:current:7', url: 'https://evil.example/api/v1/activities/demo:current:7' },
	{ id: 'demo:current:7', url: '//evil.example/api/v1/activities/demo:current:7' },
	{ id: 'demo:current:7', url: 'http://127.0.0.1:8765/api/v1/activities/demo:current:7' },
	{ id: 'demo:current:7', url: '/api/v1/activities/demo:previous:7' },
	{ id: 'demo:current:7', url: '/api/v1/activities/' },
	{ id: 'demo:current:7', url: null },
	{ id: 'demo:current:7', url: 123 },
	{ id: 'demo:current:7', url: undefined },
	{ id: 7, url: '/api/v1/activities/7' },
	{ id: null, url: '/api/v1/activities/demo:current:7' },
];

test('небезопасная ссылка занятия отклоняется', () => {
	for (const activity of UNSAFE) {
		const ref = activity as unknown as ActivityRef;
		assert.equal(isSafeActivityLink(ref), false, JSON.stringify(activity));
		assert.equal(activityHref(ref), null, JSON.stringify(activity));
	}
});

test('безопасная ссылка принимается только для /api/v1/activities/{id} с тем же id', () => {
	const ref: ActivityRef = { id: 'demo:current:7', url: `${ACTIVITY_PATH}demo:current:7` };
	assert.equal(isSafeActivityLink(ref), true);
	assert.equal(activityHref(ref), '/api/v1/activities/demo:current:7');
});
