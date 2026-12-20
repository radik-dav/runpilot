// Контроллер диалога карточки занятия: защита от устаревших ответов и ошибок
// по монотонному номеру запроса. Проверяется встроенным node --test.
import { SourceError } from '../../domain/errors.ts';
import type { ActivityCard } from '../../domain/types.ts';
import { asSourceError } from './controller.ts';

export interface ActivityDialogSnapshot {
	open: boolean;
	loading: boolean;
	activity: ActivityCard | null;
	error: SourceError | null;
}

export interface ActivityDialogController {
	snapshot(): ActivityDialogSnapshot;
	open(url: string): Promise<void>;
	close(): void;
}

export function createActivityController(
	load: (url: string) => Promise<ActivityCard>,
	onChange: (snapshot: ActivityDialogSnapshot) => void,
): ActivityDialogController {
	let sequence = 0;
	let state: ActivityDialogSnapshot = { open: false, loading: false, activity: null, error: null };

	function emit(patch: Partial<ActivityDialogSnapshot>): void {
		state = { ...state, ...patch };
		onChange(state);
	}

	return {
		snapshot: () => state,
		async open(url: string): Promise<void> {
			const id = ++sequence;
			emit({ open: true, loading: true, activity: null, error: null });
			try {
				const card = await load(url);
				if (id !== sequence) return;
				emit({ activity: card, loading: false });
			} catch (error) {
				if (id !== sequence) return;
				emit({ error: asSourceError(error), loading: false });
			}
		},
		close(): void {
			sequence += 1;
			emit({ open: false, loading: false, activity: null, error: null });
		},
	};
}
