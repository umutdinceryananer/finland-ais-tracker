# vip-test

The tools from the moving app address test, [infra issue #2](https://gitlab.cs.taltech.ee/umutya/iti8801-rebased-infra/-/issues/2), on 28 November 2026. They are not project code. The results are in the issue and in [docs/decisions.md](../../docs/decisions.md).

In short: a VIP moved by keepalived does not work on ETAIS, so the app's floating IP sits on one machine's own port, and a watcher moves it to another machine when that machine stops answering. During a hard reboot the address did not answer for 7.7 s.

The two test VMs and their security group were made with Terraform and deleted after the test.

## Files

- `measure_gap.py` asks the app address ten times a second and prints every gap in the answers. With `--tcp PORT` it only checks that the port accepts connections, which is how it was used, because TalTech blocks port 80 to floating IPs
- `fip_watcher.py` is the prototype of the watcher. It checks the address twice a second, and after three failures in a row it moves the floating IP to the next port with Waldur's `attach_to_port`. Every ten minutes it makes one API request, which keeps the Waldur token alive. The real one runs on the bastion, see #7
- `keepalived.conf.template` is the keepalived setup from the VIP attempt. keepalived itself worked, but traffic to the VIP was dropped, see the issue for why. Kept in case ETAIS fixes it

## How to run them

Both read the Waldur token from `WALDUR_TOKEN` or `terraform/waldur.auto.tfvars`, and never print it.

```
python measure_gap.py <floating IP> --tcp 22 --minutes 4
python fip_watcher.py <floating IP url> <port url of machine a> <port url of machine b> --minutes 4
```

The test started both, then hard-rebooted the machine that held the address with `echo b > /proc/sysrq-trigger`.
