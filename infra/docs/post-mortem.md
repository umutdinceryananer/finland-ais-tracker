# Post-mortem: ingest held on to a dead connection

On 6 December 2026 we hard-rebooted the cluster's machines one after another under load (#38). After the first reboot, one of ingest's two pods answered 503 to every report for three minutes. When the second machine went down, no report was accepted for 34 seconds. **No report was lost,** because a sender that gets a 503 sends the report again.

## What happened

Estonian time. The load generator sent 50 reports a second to production.

| Time | |
|---|---|
| 23:49:35 | k3s-3 is hard-rebooted. ingest's two pods are on k3s-1 and k3s-2. The one on k3s-2 is connected to the RabbitMQ on k3s-3 |
| 23:49:40 | That pod's first reports fail. RabbitMQ does not confirm them within 5 s, so ingest answers 503. The other pod still takes reports, so about 30 a second get through instead of 50 |
| 23:50:57 | k3s-3 is healthy again. The pod on k3s-2 still waits on its old connection |
| 23:52:15 | k3s-1 is hard-rebooted, and the pod that worked goes down with it. No report is accepted any more |
| 23:52:39 | The pod on k3s-2 gives its connection up, after 183 s without a sign of life |
| 23:52:49 | It is connected to another RabbitMQ. Reports are accepted again, and 10 s later all that had waited are in |

## What a user noticed

- **Someone who sends reports:** many 503 answers. The load generator needed 5,700 extra tries.
- **Someone who looks at the ships:** no answer for 4 s at most, after each reboot. The newest positions came late.

## The cause

1. A machine that is hard-rebooted does not close its connections. The other side only hears nothing any more.
2. The only sign is a missing heartbeat. The library that ingest uses for RabbitMQ has a heartbeat of 60 s by default, and gives a connection up after (60 + 1) × 3 = 183 s without one. We had left it at that.
3. ingest's health check does not ask RabbitMQ, so Kubernetes went on sending reports to that pod. That is on purpose: a restart does not help while RabbitMQ is away.

## Why we did not see it earlier

We had hard-rebooted a machine under RabbitMQ on 2 December, and nothing was lost. But that test used a small program of its own, with a heartbeat of 5 s, and it happened to be connected to a RabbitMQ that stayed up.

## How we found it

We were watching the load generator, which showed 30 accepted reports a second instead of 50. ingest's log then said "No frames were received in 183 seconds". No alert told us, because we had none for reports that stop.

## What we changed

| Change | Where |
|---|---|
| ingest has a heartbeat of 5 s, so it gives a silent connection up after 18 s. Then it tries to connect every second | iti8801-rebased-ingest!4, in production since 7 December |
| A report that waits on a connection that is given up gets a 503 at once. The test of the fix showed that it would have got a 500 | iti8801-rebased-ingest!4 |
| tracker does the same with RabbitMQ, and closes a database connection that it does not use | iti8801-rebased-tracker!3, in production since 11 December |
| An alert, ReportsNotAccepted, fires a minute after reports stop | #36, since 7 December |
| ingest gives a connection up at the first report without a confirm, after 5 s, and Traefik tries five pods instead of three | iti8801-rebased-ingest!8 and !48, since 12 December |

**Did it help?** On 7 December we hard-rebooted k3s-3 again, in a harder case: the only ingest pod that stayed was connected to the RabbitMQ on k3s-3. ingest gave the connection up after 18 s, and reports were accepted again after 20 s. All 25,833 different reports are in the database once each.

On 12 December, with the last change in the table, the same reboot stopped reports for 15 s. Senders got 20 answers 504 instead of 77, and all 29,203 different reports are in the database once each.

## What we learned

- Test the real services together. Each part had passed its own test.
- A connection between two machines needs a limit on how long it may be silent. A library's default can be minutes.
