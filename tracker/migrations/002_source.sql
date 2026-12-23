-- Where the report came from, "recording" or "live". It stays empty for the reports that were
-- saved before, and for those that the old version still saves while this one is deployed.
ALTER TABLE positions ADD COLUMN source text;
