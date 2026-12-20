// Подменяемые глобалы браузера и заглушка fetch для тестов http.ts.

export interface StubResponse {
	ok: boolean;
	status: number;
	json: () => Promise<unknown>;
}

export function installGlobals(values: Record<string, unknown>): () => void {
	const previous = Object.keys(values).map(name =>
		[name, Object.getOwnPropertyDescriptor(globalThis, name)] as const);
	for (const [name, value] of Object.entries(values)) {
		Object.defineProperty(globalThis, name, { value, writable: true, configurable: true, enumerable: true });
	}
	return () => {
		for (const [name, descriptor] of previous) {
			if (descriptor) Object.defineProperty(globalThis, name, descriptor);
			else delete (globalThis as Record<string, unknown>)[name];
		}
	};
}

export function jsonResponse(status: number, body: unknown): StubResponse {
	return { ok: status < 400, status, json: async () => structuredClone(body) };
}

export function textResponse(status: number, text: string): StubResponse {
	return {
		ok: status < 400,
		status,
		json: async () => {
			throw new SyntaxError(`Не JSON: ${text.slice(0, 20)}`);
		},
	};
}

// Заглушка fetch: каждая ссылка проходит через respond(url, options); вызовы запоминаются.
export function createFetch(respond: (url: string, options?: RequestInit) => unknown) {
	const calls: { url: string; options?: RequestInit }[] = [];
	const fetch = async (url: string, options?: RequestInit): Promise<unknown> => {
		calls.push({ url: String(url), options });
		return respond(String(url), options);
	};
	return { fetch, calls };
}
