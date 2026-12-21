"""`loadgen <recording> ...` replays the recording (replay.py).
`loadgen check <run> ...` checks a run against the database (check.py).
`loadgen live ...` sends the live Digitraffic feed to ingest (live.py)."""

import sys

if len(sys.argv) > 1 and sys.argv[1] == "check":
    from loadgen.check import main

    main(sys.argv[2:])
elif len(sys.argv) > 1 and sys.argv[1] == "live":
    from loadgen.live import main

    main(sys.argv[2:])
else:
    from loadgen.replay import main

    main()
