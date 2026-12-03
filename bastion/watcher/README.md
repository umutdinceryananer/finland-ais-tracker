# watcher

Keeps the app address on a machine that answers (#18). The app's floating IP, 193.40.156.41, sits on the own port of one k3s machine, because TalTech Cloud has no load balancer for tenants and a VIP moved by keepalived does not work on ETAIS (`docs/decisions.md`, App address). When the machine that holds the address stops answering, the watcher moves the address to a healthy machine with one Waldur API call, `attach_to_port`.

| | |
|---|---|
| Checks | Four times a second the holder, once a second the others: an HTTPS request to the machine's Traefik on its internal address and port 8443, with the TLS name `ships.yananer.dev` and no Host header. Traefik answers it itself with 400 and never passes it on to the app, so a pod on a machine that is down cannot fail the check of a healthy machine. Any HTTP answer counts, so a machine is healthy when its Traefik answers, not when SSH does |
| Moves | After three failed checks in a row, about 1 s, to the healthy machine with the longest run of good checks. Then it waits until Waldur has moved the address, about 4 s, before it would move it again. The address does not go back when the old machine returns |
| Token | The Waldur token in `/etc/waldur/token`, the same one that `bastion/waldur-keepalive/` keeps alive. Every 10 minutes it makes one request of its own |
| Alerts | To Discord through the webhook in `/etc/watcher/discord-webhook`: when Waldur refuses the token, when it moves the address or cannot, and when no machine is healthy. The same failure is posted once in 5 minutes. Without a webhook the alerts go only to the journal |
| Runs | As the systemd service `watcher`, with its own user that exists only while it runs. systemd starts it again 2 s after it stops, and after a reboot of the bastion. The token and the webhook reach it as systemd credentials and are never printed |

`config.json` holds the floating IP and the three machines with their internal addresses and Waldur port URLs. A rebuilt machine gets a new port: read its URL from Waldur and change it there.

## Install

From the `infra` directory, on a network that may SSH to the bastion. The token must be in `/etc/waldur/token` already (`bastion/waldur-keepalive/README.md`).

```
scp bastion/watcher/watcher.py bastion/watcher/config.json bastion/watcher/watcher.service ubuntu@193.40.156.144:/tmp/
ssh ubuntu@193.40.156.144 'sudo install -d -m 755 /usr/local/lib/watcher &&
  sudo install -m 644 /tmp/watcher.py /tmp/config.json /usr/local/lib/watcher/ &&
  sudo install -d -m 700 /etc/watcher && sudo touch /etc/watcher/discord-webhook && sudo chmod 600 /etc/watcher/discord-webhook &&
  sudo install -m 644 /tmp/watcher.service /etc/systemd/system/ && rm /tmp/watcher.py /tmp/config.json /tmp/watcher.service &&
  sudo systemctl daemon-reload && sudo systemctl enable --now watcher && sudo systemctl restart watcher'
```

The same commands install a new version. To try a change first, `--dry-run` checks and decides but moves nothing and posts nothing:

```
ssh ubuntu@193.40.156.144 'sudo python3 /usr/local/lib/watcher/watcher.py --config /usr/local/lib/watcher/config.json --dry-run'
```

## Discord webhook

In Discord, the channel's settings, Integrations, Webhooks, New Webhook, Copy Webhook URL. The URL lets anyone post to the channel, so it goes only into the file. This reads it from the clipboard on Windows and does not print it:

```
powershell -NoProfile -Command Get-Clipboard |
  ssh ubuntu@193.40.156.144 "sudo sh -c 'umask 077 && cat > /etc/watcher/discord-webhook' && sudo systemctl restart watcher"
```

## After a new token

The watcher reads the token when it starts. After a member put in a new one, restart it:

```
ssh ubuntu@193.40.156.144 'sudo systemctl restart watcher'
```

## Check

```
ssh ubuntu@193.40.156.144 'systemctl is-active watcher; journalctl -u watcher -n 20 --no-pager'
```

The log names the machine that holds the address after every start, and every move with how long Waldur took.
