# Implementation Plan: Неделя по часовому поясу профиля

**Branch**: main | **Date**: 2026-12-27 | **Spec**: [spec.md](spec.md)

## Summary

Сервер возвращает независимый от хранения календарь профиля выбранного источника. Клиент загружает его перед обзором, сохраняет явную неделю и защищает оба запроса от гонок. Ошибку календаря показывает с повтором.

## Technical Context

Python 3.11+ / FastAPI, SvelteKit / TypeScript; существующее хранилище и единицы не меняются. Тесты Python unittest, node --test и браузерные сценарии. Локальная работа без ключей и базы.

## Constitution Check

PASS: демо синтетическое и без ключей; Garmin только чтение; отсутствующие данные не подменяются; календарные расчёты выполняются на сервере; без новых внешних зависимостей. Проверить P1–P6, контракты и evals.

## Project Structure

`apps/api/main.py` — календарь; `apps/web/src/lib/domain/http.ts` и `types.ts` — клиент; `apps/web/src/lib/components/weeks/controller.ts` — загрузка и гонки; тесты в `apps/api/tests` и `apps/web/tests`; контракт в `docs/contracts/` и данной спецификации.

## Complexity Tracking

Нарушений конституции нет.
