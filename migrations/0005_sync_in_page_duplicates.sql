-- Повтор внешнего идентификатора внутри одной страницы (duplicate_record) делает импорт
-- неполным, но в отличие от повтора или пересечения страниц не отменяет подтверждение покрытия.
ALTER TABLE syncs
    ADD COLUMN in_page_duplicates integer NOT NULL DEFAULT 0,
    DROP CONSTRAINT syncs_counters,
    ADD CONSTRAINT syncs_counters CHECK (
        offset_count >= 0
        AND records_received >= 0
        AND records_saved >= 0
        AND duplicates_skipped >= 0
        AND in_page_duplicates >= 0
        AND records_skipped >= 0
    );
