# waldur-keepalive

Keeps one member's Waldur API token alive, so that the Terraform pipeline (#5) can use it. An ETAIS token dies after one hour without use, and every request after half that time renews it. A systemd timer on the bastion makes one request every 10 minutes.

We cannot make the token live longer ourselves: ETAIS asks for a step-up login to change the lifetime, and a MyAccessID account cannot do one (29 November 2026). Only ETAIS support can change it. The watcher from #18 will take over this job.

The same token is in three places, because Waldur gives each user one token:

- `terraform/waldur.auto.tfvars` on the laptop of the member whose token it is. Git ignores it
- the masked CI variable `TF_VAR_waldur_token`
- `/etc/waldur/token` on the bastion, readable only by root

If the bastion is off for more than an hour, the token dies. Then the pipeline fails with `401 Invalid token`.

## Install

From the `infra` directory, on a network that may SSH to the bastion. Put in the token first, as below, because the timer runs once as soon as it is installed. Then:

```
scp bastion/waldur-keepalive/waldur-keepalive* ubuntu@193.40.156.144:/tmp/
ssh ubuntu@193.40.156.144 'sudo install -m 755 /tmp/waldur-keepalive /usr/local/bin/ &&
  sudo install -m 644 /tmp/waldur-keepalive.service /tmp/waldur-keepalive.timer /etc/systemd/system/ &&
  rm /tmp/waldur-keepalive* && sudo systemctl daemon-reload && sudo systemctl enable --now waldur-keepalive.timer'
```

## Put in a new token

When the token died, take a new one from the API token page of your profile on minu.etais.ee. Any project administrator can use their own token instead. Then:

1. Paste it into `terraform/waldur.auto.tfvars`.
2. Copy it to the bastion. This reads it from the file and does not print it:
   ```
   sed -n 's/^waldur_token *= *"\(.*\)"/\1/p' terraform/waldur.auto.tfvars |
     ssh ubuntu@193.40.156.144 "sudo sh -c 'umask 077 && mkdir -p /etc/waldur && cat > /etc/waldur/token'"
   ```
3. Paste it into the CI variable `TF_VAR_waldur_token` in Settings, CI/CD, Variables. Keep it masked.

## Check

```
ssh ubuntu@193.40.156.144 'systemctl list-timers waldur-keepalive.timer; journalctl -u waldur-keepalive -n 5 --no-pager'
```

A run that ends with `Deactivated successfully` worked. `curl: (22) ... 401` means the token is dead.
