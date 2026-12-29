CREATE TABLE IF NOT EXISTS observations (
    series_id VARCHAR NOT NULL,
    observed_on DATE NOT NULL,
    value DECIMAL(18, 8) NOT NULL,
    PRIMARY KEY (series_id, observed_on)
);

CREATE SEQUENCE IF NOT EXISTS revision_id;

CREATE TABLE IF NOT EXISTS revisions (
    id BIGINT PRIMARY KEY DEFAULT nextval('revision_id'),
    series_id VARCHAR NOT NULL,
    observed_on DATE NOT NULL,
    previous_value DECIMAL(18, 8) NOT NULL,
    revised_value DECIMAL(18, 8) NOT NULL,
    detected_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS published_report (
    singleton BOOLEAN PRIMARY KEY CHECK (singleton),
    content VARCHAR NOT NULL
);

ALTER TABLE published_report ADD COLUMN IF NOT EXISTS validated_at TIMESTAMPTZ;

CREATE TABLE IF NOT EXISTS cpi_release_dates (
    reference_month DATE PRIMARY KEY,
    source_release_date DATE NOT NULL
);
