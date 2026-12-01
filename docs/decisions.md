# Ship tracker, decisions

Team rebased, four members. Last updated on 2 December 2026. Page numbers refer to the course brief, `8801-project.pdf`, in the version that sets the demo on 14 December. The diagram `architecture.svg` and the whiteboard "Ship Tracker Architecture" show the same design. Issue numbers refer to the infra repo.

Where this file and an older note disagree, this file is the current one.

## Application

| Item | Decision |
|---|---|
| Idea | A live map of ships in the Baltic, built on AIS data from Digitraffic |
| Features | Map, two events (a ship goes silent, a ship moves slowly inside an area), watch areas that users draw, a switch between the live feed and the replayed recording |
| Services | `ingest` is the public write API. `tracker` saves each report once and finds events. `watch` serves the map page, the read API and the watch areas. Each has its own repo, pipeline and deployment |
| Saving a report once | `tracker` saves a report once by its MMSI, time and position, the fields `mmsi`, `time`, `lat` and `lon` of the message body. In the recording of 5 November, 4,471 reports are exact copies of an earlier one, as if two stations heard one ship, and are saved once. 6,348 more, from 157 ships, have the MMSI and time of an earlier report but another position. Most are less than 10 m away, and 295 come from one MMSI that is sent from two places about 110 km apart. With the MMSI and the time alone, `ingest` would accept these and `tracker` would drop them. The load generator lists the key of every accepted report, so a test can compare the list with the database. Decided on 29 November (#10, iti8801-rebased-loadgen!1) |
| Language | Python with FastAPI by default. Go only where it is really needed |
| Map page | Plain HTML and JavaScript with Leaflet, served by `watch` |
| Data sources | The 13 hour Digitraffic recording, replayed by the load generator, and the live Digitraffic feed through a bridge. Each report carries its source |
| Stated load | 50 writes and 20 reads per second. Writes are also tested at 100 per second. The recording and the live feed together are about 90 writes per second |
| Data retention | Positions are kept for 7 days |

## Platform

| Item | Decision |
|---|---|
| Tenant | ETAIS project `iti8801-team-project-rebased`. 8 vCPU, 16 GB RAM, 160 GB disk, 2 public addresses. Ends on 31 December 2026. The tenant `rebased` was created with Terraform on 28 November (#1) |
| Machines | Four VMs with 2 vCPU and 4 GB each, the flavor `g1.medium2` or `g1.medium3`: three k3s machines, all k3s servers, and the bastion. TalTech has no flavor with 4.5 GB or 2.5 GB, and four times 4 GB uses exactly the 16 GB (#1). Made with Terraform on 29 November with `g1.medium2` (#7): k3s-1, k3s-2 and k3s-3 with a 40 GB disk each and no public address, and the bastion with 20 GB on the second public address. 20 GB of the quota stay free for the backup volume |
| Cluster install | cloud-init from Terraform. The first machine starts the cluster, the other two join it with a token. Done on 29 November (#7): k3s `v1.37.2+k3s1`, three servers with embedded etcd, all Ready. The first token sits unencrypted in Waldur's cloud-init data, so it was rotated with `k3s token rotate` once the cluster was up, and the servers were restarted one at a time. The old token now gets 401 from every server. A machine rebuilt later gets the current token in its cloud-init again, so rotate once more after a rebuild. Snapshots taken before a rotation need the old token to restore |
| Queue | RabbitMQ 4.3 with quorum queues, three copies, run by the RabbitMQ Cluster Operator from `cluster/rabbitmq/`. One pod on each machine, on that machine's own disk through local-path. Each pod gets 640 MiB, and the quorum queues' write-ahead log is held to 64 MiB instead of 512 MiB. The vhosts `production` and `staging` each have their own user, and make every new queue a quorum queue. A service reads its address from the Secret `rabbitmq` in its namespace, as `RABBITMQ_URL`. `scripts/rabbitmq_users.sh` makes the vhosts, the users and the Secrets from the hidden CI variables `RABBITMQ_PRODUCTION_PASSWORD` and `RABBITMQ_STAGING_PASSWORD` (#21). Tested on 2 December: while the machine with the queue's leader was hard-rebooted, publishing 50 messages a second with confirms paused for at most 7 s, and all 15,001 confirmed messages were in the queue afterwards, none twice (`poc/rabbitmq-reboot-test/`) |
| Database | PostgreSQL with CloudNativePG, a primary and a standby, with synchronous replication and `dataDurability: required`. While either PostgreSQL machine is down, writes to the database pause and the reports wait in RabbitMQ. One copy if memory runs short |
| Disk | Each machine's own disk, through k3s local-path |
| App address | The app's floating IP sits on the own port of one of the three machines. Since 2 December it is on k3s-1, put there by hand with `scripts/attach_floating_ip.py` until the watcher runs (#17, #18). A watcher on the bastion checks the machines, and when the machine holding the address stops answering, it moves the floating IP to a healthy machine with one Waldur API call, `attach_to_port`. Measured with two test VMs on 28 November: 7.7 s without an answer during a hard reboot, 3.3 s to notice and 4.2 s for Waldur to move it (#2). The watcher uses a member's Waldur token. Umut's dies only after 30 days without use since 30 November, so a stopped bastion does not kill it. TalTech Cloud offers no load balancer to tenants. A VIP moved by keepalived does not work on ETAIS: Waldur writes the allowed address pair as `192.168.42.10/32`, Neutron's OVN driver looks for the VIP port by the exact string `192.168.42.10`, so the VIP port is never marked virtual and traffic to the VIP is dropped (#2) |
| Ingress | Traefik, which k3s installs, with our settings in `cluster/traefik.yaml`. One Traefik pod runs on every machine, and each machine passes what reaches it on 8443 only to its own pod (`externalTrafficPolicy: Local`). A machine that goes down then takes only its own pod with it. With the default policy the other machines would still send part of the requests to its dead pod until Kubernetes notices that the machine is gone. CoreDNS runs two pods on different machines. k3s starts both with one pod (#17) |
| HTTPS name | `ships.yananer.dev` for production and `staging.ships.yananer.dev` for staging, subdomains of yananer.dev, Umut's domain. Both are A records in Cloudflare to the app's floating IP 193.40.156.41, not proxied by Cloudflare, and the app is on port 8443. 8443 is open only to TalTech's networks, every IPv4 block that the RIPE database lists for TalTech: the campus, the dormitories, TalTech Cloud with the bastion, and the colleges. Umut decided this on 2 December instead of opening 8443 to everyone (`terraform/access.tf`). Applied on 2 December: from campus and from the bastion both names answer with a valid certificate, and from five places outside TalTech 8443 does not answer. TalTech drops TCP 80 and 443 to tenant floating IPs before they reach the machine, from the campus network and from a mobile network, while 22, 6443, 8080, 8443 and 30443 pass from campus (tested 28 November, #2). cert-manager gets one Let's Encrypt certificate for both names over DNS-01 with a Cloudflare API token, because HTTP-01 needs port 80. The certificate is Traefik's default certificate, so a service's Ingress needs no tls section. The token belongs to Umut's Cloudflare account. It may only edit the DNS of yananer.dev, only from the tenant's two outgoing addresses, 193.40.156.139 for a machine without a floating IP and 193.40.156.41 for the machine with the app address, and only until 1 January 2027. Cloudflare's `/user/tokens/verify` answers from any address, so check the address filter with another call, such as `/zones`. The token is the hidden, masked and protected CI variable `CLOUDFLARE_API_TOKEN`, so nobody can read it back from GitLab. To change it, make a new token, overwrite the variable and retry the last `cluster` job on main. The records, the token and the certificate were made on 2 December, and from the bastion all three machines served the certificate as valid (#17). A new setup uses the Let's Encrypt staging server first, because a certificate for the same names can be issued only 5 times a week. .dev is on the browsers' HSTS preload list, so browsers allow only HTTPS with a valid certificate. Test a staging certificate with curl, not a browser. Not used: nip.io and sslip.io, which share one Let's Encrypt limit because they are not on the Public Suffix List, and DuckDNS, which Fortinet filters block as Dynamic DNS |
| Admin access | SSH bastion on the second public address. SSH only from TalTech, the VPN and the members' homes, as listed in `terraform/access.tf`. Each member logs in as `ubuntu` with their own key. A machine takes the keys in `terraform/ssh-keys/` only when it is made, because the machines ignore later cloud-init changes, so a new key is put on the running machines with one command (`docs/access.md`). Umut and Nastya on 29 November (#6) |
| Cluster access | Every member has their own certificate for the cluster API, signed by the cluster's own signer and valid until 31 December 2026. The certificate only says who the member is. `cluster/members.yaml` gives the rights, `cluster-admin`, so taking a name off it takes the rights away at once. Members reach the API through an SSH tunnel to the bastion, so 6443 stays closed. A service deploy uses the account `deploy` in its namespace, which may change only that namespace, and only the job for `cluster/` uses the runner's own account. All jobs on the bastion run as one user, so this keeps a mistake away from other namespaces, but it is not a wall. Set up on 29 November with Umut's certificate (#20). How a new member gets in is in `docs/access.md` |
| Monitoring | Prometheus, Loki, Grafana and Alertmanager on the bastion. An agent in the cluster sends metrics and logs |
| Alerts | A Discord channel, through a webhook |
| Backups | A CronJob in the cluster takes a `pg_dump` of the database every hour and copies it over SSH to a separate Waldur volume attached to the bastion, so the dumps survive replacing the bastion VM. A restore uses the newest dump and loses at most the last hour of reports. S3 is not used, because the course gives the team only the tenant and p. 2 rules out other clouds. ETAIS snapshots are not used either. A snapshot makes a new image of the VM, and restoring one needs three times the disk free in the quota, while the machines use 140 of the 160 GB |
| Load generator and live bridge | On the bastion, sending to the public app address |
| Cost | The TalTech Cloud order form prices a tenant by its quota, €1.44 per core, €0.72 per GB of RAM and €0.0216 per GB of storage a month (read from the offering on 28 November). The full quota of 8 cores, 16 GB and 160 GB comes to €26.50 a month |

## Delivery

| Item | Decision |
|---|---|
| Code hosting | gitlab.cs.taltech.ee. Our accounts cannot create groups there (`can_create_group` is false, checked on 21 November), and we do not ask Siim for one, so the five repos are private projects in Umut's namespace. Every member joins them as a Maintainer |
| Terraform provider | Siim Rebane's fork of the Waldur provider, `siimrebane/waldur` at `~> 0.3`. It fixes security groups not reaching the VM ports and was checked against ETAIS on 26 October 2026 |
| Repos | `umutya/iti8801-rebased-infra` for Terraform, cluster add-ons, the work log and the process documents. `umutya/iti8801-rebased-ingest`, `-tracker` and `-watch` for the services, and `-loadgen` for the load generator and the live bridge. Created on 21 November with instance runners turned on |
| Images | The GitLab container registry |
| Deploys to the cluster | The deploy jobs run on a GitLab runner of our own on the bastion, chosen with a tag, and reach the cluster API over the internal network. Builds and tests stay on the shared TalTech runner. The runner connects out to GitLab, so no port opens to the internet, and the cluster credentials stay on the bastion. The shared runner reaches the internet from 193.40.157.178, which every project on gitlab.cs.taltech.ee shares, so opening 6443 or 22 to it would open them to other people's jobs too. While the bastion is off, deploys wait (#8). Set up on 29 November (#19): runner #3735 takes only jobs tagged `deploy`, and only from protected branches and tags, so a merge request cannot reach the cluster. It is enabled in the five repos and locked to them, and no shared runner has the tag. It reaches the cluster as its own ServiceAccount `deploy-runner` through k3s-1, so deploys also wait while k3s-1 is down |
| Terraform state and secrets | GitLab-managed Terraform state. Passwords in masked CI variables, never in git. On a laptop they sit in `*.tfvars` files, which git ignores. The Terraform tokens are the masked CI variables `TF_VAR_waldur_token` and `TF_VAR_k3s_token`. They are not protected, because a merge request pipeline cannot read protected variables, and all four of us are Maintainers who can read them anyway (#5, #7) |
| Terraform pipeline | A merge request that changes `terraform/` shows the plan as counts on the merge request page, with the full plan in the job log. A merge to main applies it, unless the plan deletes or replaces something. Then a member reads the plan and starts the manual job `apply-with-deletions`. The member who approves the merge request is the second person that every deploy needs. The plan file is never kept, because it holds the tokens in plain text (#5) |
| Pipeline's Waldur token | Umut's personal token. Nastya agreed, Nikolai and Barış have not answered yet. Since 30 November it dies only after 30 days without use. It used to die after an hour, and a MyAccessID account cannot change that itself, so ETAIS support changed it on request. The token is also Umut's browser session on minu.etais.ee, so it dies if he logs out of the portal. Closing the tab is fine. Then a member puts in a new token, as `bastion/waldur-keepalive/` says. A timer on the bastion still uses the token every 10 minutes, as a backup. Personal access tokens are not possible yet for MyAccessID accounts (#5) |
| Environments | The namespaces `production` and `staging` for the services, and `data` for RabbitMQ and PostgreSQL. Staging runs one pod per service, with its own RabbitMQ vhost and database. A merge to main deploys to staging, a tag deploys to production. In each namespace, a container without its own memory limit gets 256 MiB and asks for 128 MiB and 0.05 CPU, and no container gets a CPU limit, because that slows a pod down even when CPU is free. Set up on 29 November (#20) |
| Cluster parts | `cluster/` in the infra repo holds the namespaces, the limits, the accounts and later the add-ons. A merge to main that changes it applies it with `kubectl apply --server-side` from the deploy runner, and the job prints a diff first. A merge request cannot reach the cluster, so a reviewer reads the YAML. Removing a file from `cluster/` does not delete what it made (#20) |
| Schema changes | A migration job runs before each deploy. Expand first, contract in a later deploy |
| Reads during failover | `watch` serves the latest positions from memory |
| Work split | The four milestones and all issues live in the infra repo, with one label per area. Members pick issues |

## Memory estimate

These numbers are estimates. Replace them with measurements from the real cluster.

| Case | Needed | Available | Use |
|---|---:|---:|---:|
| Cluster, all machines up | 10.7 GB | 12.0 GB | 89 % |
| Cluster, one machine rebooting | 7.5 GB | 8.0 GB | 94 % |
| Bastion | 2.2 GB | 4.0 GB | 55 % |

First measurement on 29 November, with k3s only and no workload (#7). Each machine shows 3916 MiB to the system, not 4096. A k3s server uses 0.8 to 1.0 GiB in all, of which the k3s process is 0.55 to 0.7 GiB, less than the 1.6 GB in the k3s measurements. The bastion uses 0.45 GiB.

Second measurement on 2 December, with Traefik on every machine, two CoreDNS pods and cert-manager (#17), still without the app. A machine uses 0.9 to 1.25 GiB. Traefik uses 20 MiB per pod, CoreDNS 12 to 70 MiB per pod and cert-manager 59 MiB in all.

Third measurement on 2 December, with RabbitMQ (#21), right after the reboot test, still without the app. A machine uses 1.3 to 1.55 GiB. RabbitMQ uses 120 to 150 MiB per pod, also while it takes 50 messages a second, far under its 640 MiB. Its operator uses 17 to 68 MiB.

The plan uses all 16 GB of RAM and all 8 vCPU of the tenant. With 4 GB machines the cluster fits only if RabbitMQ runs with a lower WAL limit than its default 512 MiB, which alone would need about 1.6 GB per machine. That limit is set (#21). Set a memory limit on every pod from the start, and measure again as soon as PostgreSQL and the app run. If it is still tight, run one PostgreSQL copy, keep staging small, and give RabbitMQ less than 640 MiB.

## Open items

| Item | Next step |
|---|---|
| Ingress (#17) | Traefik, CoreDNS, the certificate and 8443 for TalTech are done, and the app address is on k3s-1. Check whether the TalTech VPN reaches the app. While a pod's machine is down, Traefik still sends that pod its share of the requests, and they wait (Checked risks, One Traefik and one CoreDNS pod). Decide whether Traefik tries another pod after a short wait instead |
| Watcher on the bastion (#18) | Turn the prototype `poc/vip-test/fip_watcher.py` into a service on the bastion. A machine counts as healthy only when its Traefik answers on 8443, not when SSH does. The watcher moves the address only to a healthy machine and notices a failure in about 1 s instead of 3.3 s. The machines have `release_floating_ips = false`: by default Waldur deletes the floating IP together with the machine it sits on, which happened to the test address on 28 November |
| Internet access from the tenant (#3) | Needed by the live bridge and for pulling images. Check once the tenant exists |
| ETAIS project members | On 21 November only Umut and Anastassija were in the ETAIS project, both as project administrators. Adding members needs an organization owner, a project manager or a principal investigator. Nikolai and Barış asked Siim by email themselves on 21 November. p. 7 asks for every member to have their own access |
| Demo slot (#15) | Not booked. The demo is 30 minutes on Monday 14 December, in one of the three sessions that day, booked in Moodle. 18 December only if the slot is missed. The processes, the post-mortem and the cost report must be in the repository before it (p. 9) |

## Questions for the teachers

None for now. Nikolai and Barış asked Siim themselves to be added to the ETAIS project. Research answered the load balancer, HTTPS and bastion questions, recorded in this file. Our reading of two other points in the brief is recorded here. p. 7 says a pause of seconds is fine while a machine is hard-rebooted, so a short gap while the app address moves is allowed. The load generator still retries and the SLO counts it, see Checked risks. Digitraffic is a data source, not a cloud the system runs on (p. 2), and the demo also works from the recording alone. Not asked yet: whether TalTech blocks TCP 80 and 443 to tenant floating IPs on purpose. The app is served on 8443 meanwhile, see HTTPS name.

## Checked risks

| Risk | What the sources say | Check |
|---|---|---|
| Disk shared by etcd, RabbitMQ and PostgreSQL | etcd is "very sensitive to disk write latency". Red Hat says not to put heavy workloads on etcd drives. k3s puts local-path volumes under `/var/lib/rancher/k3s/storage` on the same disk unless `--default-local-storage-path` moves them | On each VM run `fio --rw=write --ioengine=sync --fdatasync=1 --directory=<dir> --size=22m --bs=3200 --name=mytest`. The 99th percentile of fdatasync must be under 10 ms. Done on 29 November (#4): 5.4 to 6.2 ms on all four VMs, at night with no workload. Single writes took up to 100 to 200 ms. Run again in the daytime and under load in milestone 3 |
| Memory | RabbitMQ recommends at least three times the WAL limit, and the default WAL limit is 512 MiB, about 1.6 GB per node. A k3s server with embedded etcd used about 1.6 GB in the k3s measurements | Done for RabbitMQ (#21): a 64 MiB WAL limit and 640 MiB per pod, and it measured 120 to 150 MiB per pod on 2 December, see Memory estimate. Set memory limits on every other pod, and measure again with PostgreSQL and the app |
| Synchronous replication with two copies | CloudNativePG recommends three instances for synchronous replication. With two, writes to the database pause while either PostgreSQL machine is down | Accepted. RabbitMQ holds the reports, and `watch` serves the last positions from memory |
| Bastion as a single point | If the bastion is rebooted, dashboards, alerts, the load generator and the live bridge stop together, and deploys wait. p. 7 asks the system to stay up "while any one of its machines is hard-rebooted", and whether the bastion counts is a reading of the brief | The load generator writes its list of accepted reports to disk as it goes. A laptop is ready to run the load generator. This covers both readings |
| cloud-init data is not secret | The Waldur provider says `user_data` is stored unencrypted in Waldur's database and any process on the VM can read it from the metadata service. The k3s join token would sit there | Done (#7): the token was rotated after the cluster was up, and the old token in the metadata gets 401. Blocking pods from the metadata address is optional (#16) |
| Hard reboot of a k3s server | p. 7 asks the system to keep working while any one machine is hard-rebooted. Two of three etcd members keep a majority, but when the leader goes, the other two first elect a new one | Done on 29 November (#7): k3s-1 was reset with sysrq while k3s-2 created a ConfigMap every 0.7 s. 147 of 150 writes went through. Writes paused about 11 s (three timed out after 3 s each), k3s-1 came back by itself, and all three were Ready again. No workload yet, so measure again with the app in milestone 3 |
| Backups inside the tenant | p. 7 asks for "a backup on a schedule". An earlier version of the brief asked for "a backup elsewhere". The dumps sit on another machine and another disk than the database, but in the same tenant | Accepted. If the whole tenant is lost, the backups go with it, and a rebuild from the repositories brings the system back without its data |
| Gap while the app address moves | p. 7 asks the system to answer and take writes while any one machine is hard-rebooted, and says "a pause of seconds there is fine". An earlier version asked for writes "all the time". Requests to the app address fail until another machine takes it over | Measured 7.7 s with the watcher prototype during a hard reboot (#2). Measure it again under load on the real cluster. The load generator retries with the same key, and the SLO counts the gap |
| One Traefik and one CoreDNS pod | k3s starts each with one pod. When a machine stays down, Kubernetes waits 5 minutes before it moves that machine's pods, so the app is down that long if its only Traefik pod was there. In the reboot test in #7 k3s-1 came back in seconds, so it did not show | Done on 1 December (#17): a Traefik pod on every machine, and each machine sends what reaches it on 8443 only to its own pod. Tested with a test app behind an Ingress: each machine's address was answered only by its own Traefik pod. CoreDNS runs two pods on different machines. The watcher moves the address only to a machine whose Traefik answers (#18). Hard reboot on 2 December: k3s-3 was reset with sysrq while a laptop on campus asked the app address 5 times a second, with a test app that had a pod on each machine. Traefik on k3s-1 answered all the time, and 1,360 of 1,369 requests got an answer. The 9 others were the requests that Traefik sent to the pod on k3s-3 while it was down, about 30 s, and each waited until the laptop's 3 s timeout. k3s-3 came back before Kubernetes marked it down, and its pod was ready again after 55 s |
| Scope | p. 3 says the points are not on the UI | Mark the events, watch areas, the live/replay switch and the live bridge as stretch goals |

## Sources

- [CloudNativePG, replication](https://raw.githubusercontent.com/cloudnative-pg/cloudnative-pg/main/docs/src/replication.md)
- [etcd, hardware recommendations](https://etcd.io/docs/v3.5/op-guide/hardware/)
- [Red Hat, recommended etcd practices](https://docs.redhat.com/en/documentation/openshift_container_platform/4.20/html/etcd/etcd-practices)
- [Nokia, verifying disk performance for etcd](https://documentation.nokia.com/nsp/24-8/Troubleshooting_Guide/verifydiskperformance.html)
- [k3s, requirements](https://docs.k3s.io/installation/requirements)
- [k3s, storage](https://docs.k3s.io/add-ons/storage)
- [k3s, resource profiling](https://docs.k3s.io/reference/resource-profiling)
- [RabbitMQ, quorum queues](https://www.rabbitmq.com/docs/quorum-queues)
- [Waldur Terraform provider](https://github.com/waldur/terraform-provider-waldur)
- [Waldur provider, port resource](https://raw.githubusercontent.com/waldur/terraform-provider-waldur/main/docs/resources/openstack_port.md)
- [Siim Rebane's fork of the Waldur provider](https://github.com/siimrebane/terraform-provider-waldur)
- [Waldur OpenStack plugin, Octavia LBaaS](https://docs.waldur.com/latest/developer-guide/plugins/openstack/)
- [Waldur API, OpenStack instances](https://api-docs.waldur.com/latest/cloud-and-hpc-providers/openstack/instances/)
- [Waldur API, OpenStack floating IPs](https://api-docs.waldur.com/latest/cloud-and-hpc-providers/openstack/floating-ips/)
- [Waldur API, OpenStack ports](https://api-docs.waldur.com/latest/cloud-and-hpc-providers/openstack/ports/)
- [ETAIS public OpenStack offerings](https://minu.etais.ee/api/marketplace-public-offerings/?type=OpenStack.Tenant)
- [Let's Encrypt, rate limits](https://letsencrypt.org/docs/rate-limits/)
- [Public Suffix List](https://publicsuffix.org/list/public_suffix_list.dat)
- [Google, HSTS for the .dev domain](https://security.googleblog.com/2017/09/broadening-hsts-to-secure-more-of-web.html)
- [ETAIS overview](https://docs.hpc.ut.ee/public/ETAIS/overview)
- [ETAIS, snapshots](https://docs.hpc.ut.ee/public/ETAIS/snapshots/)
- [ETAIS, adding a VM, with the predefined security groups](https://docs.hpc.ut.ee/public/ETAIS/adding_vm/)
- [TalTech HPC, cloud quickstart](https://docs.hpc.taltech.ee/cloud.html)
- [Highly available VIPs on OpenStack VMs with VRRP](https://www.codecentric.de/en/knowledge-hub/blog/highly-available-vips-openstack-vms-vrrp)
- [Neutron, virtual IPs with ML2/OVN](https://docs.openstack.org/neutron/latest/ovn/virtual_ips.html)
- [Neutron, OVN client, virtual port detection](https://opendev.org/openstack/neutron/src/branch/master/neutron/plugins/ml2/drivers/ovn/mech_driver/ovsdb/ovn_client.py)
- [Waldur, allowed address pair validation](https://github.com/waldur/waldur-mastermind/blob/develop/src/waldur_openstack/serializers.py)
- [Waldur, token renewal on use](https://github.com/waldur/waldur-mastermind/blob/develop/src/waldur_core/core/authentication.py)

## Milestones

| Milestone | Dates | Done when |
|---|---|---|
| 1. Foundation | 21-29 Nov | Day-one checks are done first, the Waldur provider creating a tenant and a VM, a moving app address between two VMs, and the fio disk test. A pipeline builds the tenant and the VMs with Terraform. Everyone can SSH in with their own key, only from allowed addresses. k3s runs on all three machines. Each service and the load generator run on a laptop |
| 2. Write path | 30 Nov-6 Dec | RabbitMQ and PostgreSQL run in the cluster. Each service deploys from its own pipeline. A report goes from the load generator through all three services onto the map. The repos are ready for the code review |
| 3. Resilience | 7-13 Dec | Under load, a hard reboot, a database restart and a schema change lose nothing. Dashboards, SLO, both alerts, central logs with request ids, scheduled backups and a tested restore are in place. Events and watch areas work |
| 4. Demo | 14 Dec, 18 Dec only if the slot is missed | Before the demo: five process documents are written. Every deploy, restore and access change has been done by two people. The post-mortem and the cost report are written. The demo is rehearsed |
