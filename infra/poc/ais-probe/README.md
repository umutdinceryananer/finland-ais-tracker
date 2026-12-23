# ais-probe

A one-off feasibility tool from before the project started. It is not project code.

On 5 November 2026 it recorded the Digitraffic AIS feed for 13 hours, to choose the stated load. The feed sent about 41 messages per second, and the busiest minute was 45 per second. That is where the stated 50 writes per second comes from, see [docs/project-idea.md](../../docs/project-idea.md) and [docs/decisions.md](../../docs/decisions.md).

The recording it wrote is what the load generator replays, see [infra issue #12](https://gitlab.cs.taltech.ee/umutya/iti8801-rebased-infra/-/issues/12). Umut has the files.

## What it measures

- the message rate, on average and per minute
- the number of ships, in total and in the Gulf of Finland
- duplicates in the feed, and reports that arrive out of order
- how late the reports arrive

## How to run it

```
pip install -r requirements.txt
python ais_probe.py --hours 13 --live
```

It connects to `meri.digitraffic.fi` with MQTT over WebSockets, subscribes to `vessels-v2/#`, and sends only the app name in the `Digitraffic-User` header.

`paho-mqtt` is pinned to 2.2.0, because the script patches how that version builds WebSocket frames. The comment at the top of the script explains why.

## Output

Everything goes to the `--out` folder, `ais-recording` by default.

- `ais-<start>-<part>.tsv.gz`, one part per hour. Each line is the receive time in milliseconds, the MQTT topic and the raw JSON, separated by tabs
- `summary.json`, the measurements, updated every minute

The 5 November run used an earlier Turkish version of this script, so its `summary.json` has Turkish keys. The recording files have the same format.

Source: Fintraffic / digitraffic.fi, license CC 4.0 BY
