# rabbitmq-reboot-test

The test from [infra issue #21](https://gitlab.cs.taltech.ee/umutya/iti8801-rebased-infra/-/issues/21): RabbitMQ keeps taking reports with confirms while a machine is hard-rebooted, and loses none. Not project code. The result is in `docs/decisions.md`, row Queue.

`reboot_test.py` publishes numbered messages to a quorum queue at 50 a second with publisher confirms, through the Service `rabbitmq`, as ingest does. A message that is not confirmed is sent again with the same number after a new connection. At the end it reads the whole queue, prints how many confirmed numbers are missing and how many came twice, and deletes the queue.

## How to run it

With the cluster tunnel open, from this folder. The pod uses staging's RabbitMQ user from the Secret `rabbitmq`.

```
kubectl -n staging create configmap rabbitmq-reboot-test --from-file=reboot_test.py --dry-run=client -o yaml | kubectl apply -f -
kubectl apply -f pod.yaml
kubectl -n staging logs -f rabbitmq-reboot-test
```

`pod.yaml` runs the pod on k3s-2 and puts the queue's leader on `rabbitmq-server-0`, so the hard reboot hits the leader. Check which machine that pod is on, and reboot that one about a minute after the start, never the test pod's own machine:

```
kubectl -n data get pod rabbitmq-server-0 -o wide
ssh -J ubuntu@193.40.156.144 ubuntu@<its address> "sudo sh -c 'echo 1 > /proc/sys/kernel/sysrq; echo b > /proc/sysrq-trigger'"
```

Afterwards delete the pod and the ConfigMap:

```
kubectl -n staging delete pod/rabbitmq-reboot-test configmap/rabbitmq-reboot-test
```

## Result on 2 December 2026

The queue's leader was on `rabbitmq-server-0` on k3s-3, and k3s-3 was hard-rebooted at 01:00:47 Estonian time, a minute into the run. Confirms stopped for 7.0 s while the two other copies chose a new leader, and then went on. The test's connection was to another pod, so it did not have to reconnect. After 300 s, 15,001 messages were confirmed, and all 15,001 were in the queue, none twice. `rabbitmq-server-0` was ready again 93 s after the reboot.
