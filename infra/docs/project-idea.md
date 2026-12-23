# Ship Tracker Project Idea

Nov 21, 2026 · @Umut Dinçer Yananer

We are building a website that shows ships in the Baltic Sea on a live map. The app itself stays small. The points come from keeping it running while we break things on purpose.

## What the app does

Large ships must carry a radio that keeps sending their ID, position and speed. This system is called AIS. Coast stations pick up these messages, and Finland publishes them for free through a service called [Digitraffic](https://digitraffic.fi/en/marine-traffic) (Fintraffic, license [CC 4.0 BY](https://www.digitraffic.fi/en/terms-of-service)).

Our app takes in these position reports, saves them and shows each ship on a map. It also marks two simple events, a ship that goes silent for a long time and a ship moving slowly inside an area we choose.

There is no AI and the interface is basic, because the brief says the points are not on the UI. Most teams will probably build a forum or a shop. This one uses real data from our own region.

## How it works

A report's path, from the coast station to the map:

```
coast station → Digitraffic → load generator or live bridge → ingest → RabbitMQ → tracker → PostgreSQL → watch → map
```

If `tracker` or the database stops for a while, reports wait in the queue. When they come back, `tracker` carries on from where it stopped. If the database is down, `watch` can keep showing the last known positions.

## Why it fits the course

The demo asks us to prove each point below, and this app gives each one a simple test.

| What the course wants | How we show it |
| --- | --- |
| It works under load | Our load generator sends real recorded ship traffic at a rate we state |
| An accepted write is never lost | The generator lists every accepted report. That list must match the database |
| A write is never applied twice | Some reports arrive twice, as if two stations heard one ship. Each is saved once |
| It survives a machine reboot and a database restart | Reports wait in the queue, and the map can show the last known positions |
| A schema change goes through under load | We add a column for the sending station while the generator keeps running |
| We can see whether it works | We track how long a report takes to reach the map, and an alert fires if reports stop |

## What we already know

Digitraffic sends about 41 messages per second, and each message is about one write for us. I recorded it for 13 hours on 5 November, and the busiest minute was 45. We state 50 writes and 20 reads per second, as the brief asks, and test writes at 100.

The load generator replays the recording, and a bridge adds the live feed. The demo also works from the recording alone.

Compared to a forum, this idea adds a map and code that reads the ship data and plays back the recording. My rough guess is 3 to 5 extra person-days in total. The cluster, pipelines, monitoring and backups are the same work for any idea.

## Where we are

The code review is in week 15, around 7 December. The demo is by 18 December.

- [x] Agree on this idea
- [x] Split the work into GitLab milestones and issues
- [x] Find out whether TalTech Cloud has a load balancer

  It has none, so the app address is a VIP that moves between the machines.
- [x] Decide where backups go

  An hourly dump goes to a separate volume on the bastion, so there is nothing to ask the teachers.
- [ ] Start the work log
- [ ] When the tenant opens, check the VM sizes

The full decisions are in `docs/decisions.md` in the [infra repo](https://gitlab.cs.taltech.ee/umutya/iti8801-rebased-infra), and the work is in its milestones and issues.
