# Архив OpenSpec

Исторические изменения и capability-спецификации RunPilot до перехода на GitHub
Spec Kit. Каталог сохраняется как read-only архив для трассировки решений и старых
ссылок из документации и roadmap.

Новые изменения и крупные фичи идут через Spec Kit:

- конституция — `.specify/memory/constitution.md`;
- артефакты фичи — `specs/<NNN>-<slug>/` (`spec.md` → `plan.md` → `tasks.md`);
- скиллы — `.agents/skills/speckit-*/SKILL.md` (устанавливаются `specify` CLI,
  интеграция `codex` кладёт их в `.agents/skills`).

Новые изменения в `openspec/` не добавлять. Продуктовые документы остаются в `docs/`
(`PRD.md`, `architecture.md`, `data-model.md`, `agents.md`, `roadmap.md`).
