-- What the ship says it is doing, as AIS numbers it: 0 under way, 1 at anchor, 5 moored, 15 not
-- defined. It stays empty for the reports that were saved before, and for those that the old
-- version still saves while this one is deployed.
ALTER TABLE positions ADD COLUMN nav_status smallint;
