CREATE TABLE positions (
    mmsi     integer          NOT NULL,
    time     bigint           NOT NULL,  -- epoch seconds, as in the report
    lat      double precision NOT NULL,
    lon      double precision NOT NULL,
    sog      real,
    cog      real,
    heading  smallint,
    saved_at timestamptz      NOT NULL DEFAULT now(),
    PRIMARY KEY (mmsi, time, lat, lon)
);
CREATE TABLE ship_counts (
    mmsi    integer PRIMARY KEY,
    reports bigint  NOT NULL
);
