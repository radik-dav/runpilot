"""Раннер миграций: идемпотентность, транзакция на файл, схема по модели данных, команда."""

import io
import os
import subprocess
import sys
import unittest
from collections.abc import Iterator
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from packages.storage import connect
from packages.storage.errors import MigrationError
from packages.storage.migrate import FAILED, NOT_CONFIGURED, apply_migrations, main, migration_files
from packages.storage.tests.support import (
    SENTINELS,
    UNREACHABLE_URL,
    DatabaseTestCase,
    empty_database,
    run_concurrently,
    scratch_migrations,
)

ALL_MIGRATIONS = [
    "0001_users.sql",
    "0002_sources.sql",
    "0003_syncs.sql",
    "0004_activities.sql",
    "0005_sync_in_page_duplicates.sql",
    "0006_runs.sql",
]
REPO_ROOT = Path(__file__).resolve().parents[3]
CONSTRAINTS = (
    "SELECT conrelid::regclass::text AS table, conname AS name, pg_get_constraintdef(oid) AS definition "
    "FROM pg_constraint WHERE connamespace = 'public'::regnamespace AND contype = '{kind}'"
)
PUBLIC_TABLES = "SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY 1"


@contextmanager
def captured_output() -> Iterator[tuple[io.StringIO, io.StringIO]]:
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        yield out, err


class MigrationFileNameTests(unittest.TestCase):
    def test_files_are_ordered_by_number(self) -> None:
        files = {"0003_c.sql": "", "0001_a.sql": "", "0002_b.sql": ""}
        with scratch_migrations(files) as directory:
            names = [path.name for path in migration_files(directory)]
        self.assertEqual(names, ["0001_a.sql", "0002_b.sql", "0003_c.sql"])

    def test_name_must_be_number_prefix_and_snake_case(self) -> None:
        names = ("1_a.sql", "0001-b.sql", "0001_A.sql", "a_0001.sql", "0001.sql", "000001_a.sql")
        for name in names:
            with self.subTest(name=name), scratch_migrations({name: ""}) as directory:
                with self.assertRaises(MigrationError) as caught:
                    migration_files(directory)
                self.assertEqual(caught.exception.file, name)

    def test_files_other_than_sql_are_ignored(self) -> None:
        files = {"0001_a.sql": "", "notes.txt": "", "README.md": ""}
        with scratch_migrations(files) as directory:
            self.assertEqual([path.name for path in migration_files(directory)], ["0001_a.sql"])

    def test_number_must_be_unique(self) -> None:
        with scratch_migrations({"0001_a.sql": "", "0001_b.sql": ""}) as directory:
            with self.assertRaises(MigrationError) as caught:
                migration_files(directory)
        self.assertEqual(caught.exception.file, "0001_b.sql")

    def test_missing_directory_is_an_error(self) -> None:
        with self.assertRaises(MigrationError):
            migration_files(Path("migrations_absent"))


class MigrationRunnerTests(DatabaseTestCase):
    def setUp(self) -> None:
        self.database = self.enterContext(empty_database())

    def query(self, sql_text: str) -> list[dict]:
        with self.database.open() as conn:
            return conn.execute(sql_text).fetchall()

    def recorded(self) -> list[str]:
        return [row["name"] for row in self.query("SELECT name FROM schema_migrations ORDER BY name")]

    def tables(self) -> list[str]:
        return [row["tablename"] for row in self.query(PUBLIC_TABLES)]

    def constraints(self, kind: str) -> dict[tuple[str, str], str]:
        return {(row["table"], row["name"]): row["definition"] for row in self.query(CONSTRAINTS.format(kind=kind))}

    def schema_snapshot(self) -> list[tuple]:
        rows = self.query(
            "SELECT 'table', tablename FROM pg_tables WHERE schemaname = 'public' "
            "UNION ALL SELECT 'index', indexdef FROM pg_indexes WHERE schemaname = 'public' "
            "UNION ALL SELECT 'constraint', conrelid::regclass::text || ': ' || conname || ' ' "
            "    || pg_get_constraintdef(oid) FROM pg_constraint WHERE connamespace = 'public'::regnamespace "
            "UNION ALL SELECT 'column', table_name || '.' || column_name || ' ' || data_type || ' ' || is_nullable "
            "    || ' ' || coalesce(numeric_precision::text, '') || ' ' || coalesce(numeric_scale::text, '') "
            "FROM information_schema.columns WHERE table_schema = 'public' "
            "ORDER BY 1, 2"
        )
        return [tuple(row.values()) for row in rows]

    def test_empty_database_gets_all_tables(self) -> None:
        self.assertEqual(self.database.apply_migrations(), ALL_MIGRATIONS)
        self.assertEqual(self.recorded(), ALL_MIGRATIONS)
        self.assertEqual(
            self.tables(),
            ["activities", "evidence", "feedback", "run_events", "runs", "schema_migrations", "sources", "syncs", "users"],
        )

    def test_second_application_changes_nothing(self) -> None:
        self.database.apply_migrations()
        before = self.schema_snapshot()
        self.assertEqual(self.database.apply_migrations(), [])
        self.assertEqual(self.schema_snapshot(), before)
        self.assertEqual(self.recorded(), ALL_MIGRATIONS)

    def test_dependent_tables_reference_owner_and_source_with_cascade(self) -> None:
        self.database.apply_migrations()
        to_source = "FOREIGN KEY (user_id, source_id) REFERENCES sources(user_id, id) ON DELETE CASCADE"
        to_run = "FOREIGN KEY (user_id, run_id) REFERENCES runs(user_id, id) ON DELETE CASCADE"
        self.assertEqual(
            self.constraints("f"),
            {
                ("sources", "sources_user_id_fkey"): "FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE",
                ("syncs", "syncs_user_id_source_id_fkey"): to_source,
                ("activities", "activities_user_id_source_id_fkey"): to_source,
                ("runs", "runs_user_id_source_id_fkey"): to_source,
                ("run_events", "run_events_user_id_run_id_fkey"): to_run,
                ("evidence", "evidence_user_id_run_id_fkey"): to_run,
                ("evidence", "evidence_user_id_activity_id_fkey"):
                    "FOREIGN KEY (user_id, activity_id) REFERENCES activities(user_id, id) ON DELETE CASCADE",
                ("feedback", "feedback_user_id_run_id_fkey"): to_run,
            },
        )

    def test_unique_keys_match_data_model(self) -> None:
        self.database.apply_migrations()
        self.assertEqual(
            self.constraints("u"),
            {
                ("sources", "sources_user_id_id_key"): "UNIQUE (user_id, id)",
                ("sources", "sources_user_id_provider_account_ref_key"): "UNIQUE (user_id, provider, account_ref)",
                ("activities", "activities_user_id_id_key"): "UNIQUE (user_id, id)",
                ("activities", "activities_source_id_external_id_key"): "UNIQUE (source_id, external_id)",
                ("runs", "runs_user_id_id_key"): "UNIQUE (user_id, id)",
            },
        )

    def test_one_running_import_per_source_and_read_indexes(self) -> None:
        self.database.apply_migrations()
        query = "SELECT indexname, indexdef FROM pg_indexes WHERE schemaname = 'public'"
        indexes = {row["indexname"]: row["indexdef"] for row in self.query(query)}
        self.assertEqual(
            indexes["syncs_one_running_idx"],
            "CREATE UNIQUE INDEX syncs_one_running_idx ON public.syncs USING btree (source_id) "
            "WHERE (state = 'running'::text)",
        )
        self.assertEqual(
            indexes["activities_read_idx"],
            "CREATE INDEX activities_read_idx ON public.activities USING btree (user_id, source_id, sport, started_at)",
        )
        self.assertEqual(
            indexes["syncs_read_idx"],
            "CREATE INDEX syncs_read_idx ON public.syncs USING btree (source_id, started_at DESC)",
        )
        self.assertEqual(
            indexes["runs_read_idx"],
            "CREATE INDEX runs_read_idx ON public.runs USING btree (user_id, created_at DESC)",
        )
        self.assertEqual(
            indexes["runs_source_idx"],
            "CREATE INDEX runs_source_idx ON public.runs USING btree (source_id)",
        )

    def test_columns_follow_data_model(self) -> None:
        self.database.apply_migrations()
        columns = {
            (row["table_name"], row["column_name"]): (row["data_type"], row["is_nullable"])
            for row in self.query(
                "SELECT table_name, column_name, data_type, is_nullable "
                "FROM information_schema.columns WHERE table_schema = 'public' "
                "AND numeric_scale IS NOT NULL "
                "UNION ALL "
                "SELECT table_name, column_name, data_type, is_nullable "
                "FROM information_schema.columns WHERE table_schema = 'public' "
                "AND table_name <> 'schema_migrations' AND data_type <> 'numeric'"
            )
        }
        self.assertEqual(columns[("activities", "distance_m")], ("numeric", "YES"))
        self.assertEqual(columns[("activities", "duration_s")], ("numeric", "YES"))
        nullable = {
            ("activities", "distance_m"),
            ("activities", "duration_s"),
            ("sources", "last_success_at"),
            ("syncs", "finished_at"),
            ("syncs", "covered_from"),
            ("syncs", "covered_until"),
            ("syncs", "error_code"),
            ("runs", "source_id"),
            ("runs", "sport"),
            ("runs", "week_start"),
            ("runs", "outcome"),
            ("runs", "question"),
            ("runs", "snapshot"),
            ("runs", "result"),
            ("runs", "model"),
            ("runs", "template_version"),
            ("runs", "error_code"),
            ("runs", "clarification"),
            ("runs", "started_at"),
            ("runs", "finished_at"),
            ("feedback", "reason"),
        }
        self.assertEqual({key for key, (_, is_nullable) in columns.items() if is_nullable == "YES"}, nullable)
        self.assertEqual(columns[("syncs", "diagnostics")], ("jsonb", "NO"))
        self.assertEqual(columns[("sources", "created_at")], ("timestamp with time zone", "NO"))
        self.assertEqual(columns[("activities", "created_at")], ("timestamp with time zone", "NO"))
        self.assertEqual(columns[("runs", "state")], ("text", "NO"))
        self.assertEqual(columns[("runs", "metrics")], ("jsonb", "NO"))
        self.assertEqual(columns[("runs", "week_start")], ("date", "YES"))
        self.assertEqual(columns[("run_events", "seq")], ("integer", "NO"))
        self.assertEqual(columns[("run_events", "payload")], ("jsonb", "NO"))
        self.assertEqual(columns[("feedback", "helpful")], ("boolean", "NO"))

    def test_each_file_runs_in_one_transaction(self) -> None:
        keep = "CREATE TABLE kept (id int PRIMARY KEY);"
        broken = "CREATE TABLE broken (id int PRIMARY KEY);\nSELECT 1 / 0;\n"
        with scratch_migrations({"0001_keep.sql": keep, "0002_break.sql": broken}) as directory:
            with self.assertRaises(MigrationError) as caught:
                self.database.apply_migrations(directory)
        self.assertEqual(caught.exception.file, "0002_break.sql")
        self.assertEqual(self.recorded(), ["0001_keep.sql"])
        self.assertEqual(self.tables(), ["kept", "schema_migrations"])
        fixed = "CREATE TABLE broken (id int PRIMARY KEY);"
        with scratch_migrations({"0001_keep.sql": keep, "0002_break.sql": fixed}) as directory:
            self.assertEqual(self.database.apply_migrations(directory), ["0002_break.sql"])
        self.assertEqual(self.recorded(), ["0001_keep.sql", "0002_break.sql"])

    def test_recorded_migration_missing_from_directory_is_an_error(self) -> None:
        first = {"0001_first.sql": "CREATE TABLE first (id int);"}
        both = {**first, "0002_second.sql": "CREATE TABLE second (id int);"}
        with scratch_migrations(first) as directory:
            self.assertEqual(self.database.apply_migrations(directory), ["0001_first.sql"])
        with scratch_migrations({"0002_second.sql": both["0002_second.sql"]}) as directory:
            with self.assertRaises(MigrationError) as caught:
                self.database.apply_migrations(directory)
        self.assertEqual(caught.exception.file, "0001_first.sql")
        self.assertEqual(self.recorded(), ["0001_first.sql"])
        with scratch_migrations(both) as directory:
            self.assertEqual(self.database.apply_migrations(directory), ["0002_second.sql"])

    def test_concurrent_runners_apply_each_file_once(self) -> None:
        applied: dict[str, list[str]] = {}

        def runner(name: str) -> None:
            with connect(self.database.url, autocommit=True) as conn:
                applied[name] = apply_migrations(conn)

        run_concurrently(lambda: runner("first"), sessions=1)
        self.assertEqual(applied, {"first": ALL_MIGRATIONS})
        self.assertEqual(self.recorded(), ALL_MIGRATIONS)

    def test_simultaneous_runners_do_not_conflict(self) -> None:
        applied: list[str] = []

        def runner() -> None:
            with connect(self.database.url, autocommit=True) as conn:
                applied.extend(apply_migrations(conn))

        run_concurrently(runner, sessions=3)
        self.assertEqual(sorted(applied), ALL_MIGRATIONS)
        self.assertEqual(self.recorded(), ALL_MIGRATIONS)


class MigrationCommandTests(DatabaseTestCase):
    def setUp(self) -> None:
        self.database = self.enterContext(empty_database())

    def test_url_argument_applies_migrations_once(self) -> None:
        with captured_output() as (out, err):
            self.assertEqual(main([self.database.url]), 0)
        self.assertEqual(out.getvalue().strip(), "Применены миграции: " + ", ".join(ALL_MIGRATIONS))
        self.assertEqual(err.getvalue(), "")
        with captured_output() as (out, err):
            self.assertEqual(main([self.database.url]), 0)
        self.assertEqual(out.getvalue().strip(), "Новых миграций нет: схема базы актуальна.")

    def test_url_comes_from_environment(self) -> None:
        with patch.dict(os.environ, {"RUNPILOT_DB_URL": self.database.url}):
            with captured_output() as (out, _):
                self.assertEqual(main([]), 0)
        self.assertIn("Применены миграции", out.getvalue())

    def test_without_url_storage_is_not_configured(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            with captured_output() as (out, err):
                self.assertEqual(main([]), NOT_CONFIGURED)
        self.assertIn("RUNPILOT_DB_URL", err.getvalue())
        self.assertEqual(out.getvalue(), "")

    def test_unreachable_database_fails_without_leaking_address(self) -> None:
        with captured_output() as (out, err):
            self.assertEqual(main([UNREACHABLE_URL]), FAILED)
        self.assertIn("Миграции не применялись: сервер не отвечает", err.getvalue())
        self.assertEqual(out.getvalue(), "")
        for sentinel in SENTINELS:
            self.assertNotIn(sentinel, err.getvalue())

    def test_failing_migration_is_reported_with_its_file(self) -> None:
        with self.database.open() as conn:
            conn.execute("CREATE TABLE users (id int)")
        with captured_output() as (out, err):
            self.assertEqual(main([self.database.url]), FAILED)
        self.assertIn("0001_users.sql", err.getvalue())
        self.assertIn("Миграции не применены", err.getvalue())
        self.assertEqual(out.getvalue(), "")

    def test_module_command_applies_migrations_without_warnings(self) -> None:
        command = [sys.executable, "-m", "packages.storage.migrate", self.database.url]
        result = subprocess.run(
            command,
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=120,
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Применены миграции: " + ", ".join(ALL_MIGRATIONS), result.stdout)
        self.assertEqual(result.stderr, "")


if __name__ == "__main__":
    unittest.main()
