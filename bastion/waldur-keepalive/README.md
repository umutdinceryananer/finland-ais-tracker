# waldur-keepalive

Keeps one member's Waldur API token alive, so that the Terraform pipeline (#5) can use it. A systemd timer on the bastion makes one request every 10 minutes. A token dies when it is not used for its lifetime, and a request after half that time renews it.

Since 30 November the timer is only a backup. Umut's token used to live one hour, and we cannot change the lifetime ourselves: ETAIS asks for a step-up login, and a MyAccessID account cannot do one. ETAIS support set it to 30 days on request, so the token lasts past the demo even without the timer. Personal access tokens need the same step-up, so they are not possible yet.

The same token is in three places, because Waldur gives each user one token:

- `terraform/waldur.auto.tfvars` on the laptop of the member whose token it is. Git ignores it
- the masked CI variable `TF_VAR_waldur_token`
- `/etc/waldur/token` on the bastion, readable only by root

The token is also the member's browser session on minu.etais.ee, so it dies when they log out of the portal. Closing the tab does not log out. Then the pipeline fails with `401 Invalid token`, and a member puts in a new token as below.

## Install

From the `infra` directory, on a network that may SSH to the bastion. Put in the token first, as below, because the timer runs once as soon as it is installed. Then:

```
scp bastion/waldur-keepalive/waldur-keepalive* ubuntu@193.40.156.144:/tmp/
ssh ubuntu@193.40.156.144 'sudo install -m 755 /tmp/waldur-keepalive /usr/local/bin/ &&
  sudo install -m 644 /tmp/waldur-keepalive.service /tmp/waldur-keepalive.timer /etc/systemd/system/ &&
  rm /tmp/waldur-keepalive* && sudo systemctl daemon-reload && sudo systemctl enable --now waldur-keepalive.timer'
```

## Put in a new token

When the token died, log in to minu.etais.ee again and take the new one from the API token page of your profile. Any project administrator can use their own token instead. ETAIS sets the lifetime per account and changed only Umut's, so another member's token may live only an hour, and then the timer matters again. Then:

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
