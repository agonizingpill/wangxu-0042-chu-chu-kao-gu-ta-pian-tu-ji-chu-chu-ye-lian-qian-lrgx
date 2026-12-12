-- Scale-aware rubbings, re-readable classification evidence and joint-page ledgers.
ALTER TABLE rubbing_dossiers
    ADD COLUMN scale_factor double precision NOT NULL DEFAULT 1.0 CHECK(scale_factor BETWEEN 0.01 AND 100);
-- A rubbing is entered from a physical paper sample, which may be enlarged; widen
-- the measured spacing envelope so the raw paper measurement stays on record.
ALTER TABLE rubbing_dossiers DROP CONSTRAINT rubbing_dossiers_spacing_mm_check;
ALTER TABLE rubbing_dossiers
    ADD CONSTRAINT rubbing_dossiers_spacing_mm_check CHECK(spacing_mm > 0 AND spacing_mm <= 2000);

-- Add the new evidence columns nullable, backfill any existing verdicts from
-- their dossier, then make them mandatory. This keeps the upgrade safe on a
-- database that already holds classification rows.
ALTER TABLE provenance_predictions
    ADD COLUMN scale_factor double precision NOT NULL DEFAULT 1.0,
    ADD COLUMN normalized_spacing_mm double precision;
UPDATE provenance_predictions p
SET normalized_spacing_mm = d.spacing_mm / p.scale_factor
FROM rubbing_dossiers d
WHERE d.code = p.dossier AND p.normalized_spacing_mm IS NULL;
ALTER TABLE provenance_predictions
    ALTER COLUMN normalized_spacing_mm SET NOT NULL,
    ADD CONSTRAINT provenance_predictions_scale_factor_check CHECK(scale_factor BETWEEN 0.01 AND 100),
    ADD CONSTRAINT provenance_predictions_normalized_spacing_mm_check CHECK(normalized_spacing_mm > 0);

-- Joint provenance pages record the reference tray version and size actually used.
ALTER TABLE provenance_pages
    ADD COLUMN descriptor_count integer;
UPDATE provenance_pages pg
SET descriptor_count = p.reference_count
FROM provenance_predictions p
WHERE p.dossier = pg.dossier AND pg.descriptor_count IS NULL;
ALTER TABLE provenance_pages
    ALTER COLUMN descriptor_count SET NOT NULL,
    ADD CONSTRAINT provenance_pages_descriptor_count_check CHECK(descriptor_count >= 15);
