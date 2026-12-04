# Work log

| Date | Who | What | Link |
|---|---|---|---|
| 2026-11-05 | Umut | Measured the Digitraffic feed for 13 hours to choose the stated load | |
| 2026-11-21 | Everyone | Agreed on the architecture and the decisions | docs/decisions.md |
| 2026-11-21 | Umut | Created the five repos with instance runners on | |
| 2026-11-21 | Umut | Added the milestones, labels and milestone 1 issues | |
| 2026-11-21 | Umut | Added Nastya as Maintainer to all five repos | |
| 2026-11-21 | Umut | Added the READMEs, docs/decisions.md and docs/architecture.svg | efe47512 |
| 2026-11-21 | Umut | Added Nikolai and Barış as Maintainers to all five repos | #14 |
| 2026-11-27 | Umut | Started the work log | #13 |
| 2026-11-28 | Umut | Moved the project idea, the architecture picture and the AIS probe into the repo, and translated the probe to English | docs/project-idea.md, poc/ais-probe/ |
| 2026-11-28 | Umut | Created the tenant with Terraform, read the flavors and chose four machines with 2 vCPU and 4 GB | #1 |
| 2026-11-28 | Umut | Updated the decisions for the new brief: demo on 14 December, a pause of seconds is fine during a reboot, no "backup elsewhere" | docs/decisions.md |
| 2026-11-28 | Umut | Tested the moving app address with two VMs: a keepalived VIP does not work on ETAIS, a watcher that moves the floating IP does, with a 7.7 s gap during a hard reboot. Found that TalTech blocks ports 80 and 443 to floating IPs | #2 |
| 2026-11-28 | Umut | Updated the app address and the machines in the READMEs of ingest, loadgen, tracker and watch | ingest 6896807, loadgen 2c35a8e, tracker 767bd19, watch 6cb9fc6 |
| 2026-11-29 | Umut | Made the bastion and the three k3s machines with Terraform and cloud-init. Ran the fio disk test and a hard reboot test, rotated the k3s token and stored it as a CI variable | #4, #7 |
| 2026-11-29 | Umut | Added the Terraform pipeline, and a timer on the bastion that keeps the pipeline's Waldur token alive | #5 |
| 2026-11-29 | Umut | Checked internet access from the machines, measured the shared runner's address and chose a deploy runner on the bastion | #3, #8 |
| 2026-11-29 | Umut | Wrote the load generator's replay of the recording. Tested it against ingest from !4 at 50 reports per second, also while RabbitMQ was stopped, and the queue got exactly the reports that ingest accepted | #12, iti8801-rebased-loadgen!1 |
| 2026-11-29 | Umut | Added the milestone 2 issues | #19 to #29 |
| 2026-11-29 | Umut | Set up the deploy runner on the bastion with its own account in the cluster. Tested that it takes jobs only from protected branches, and that it comes back after a reboot of the bastion | #19 |
| 2026-11-29 | Umut | Added cluster/ with the namespaces, default memory limits and deploy accounts, and a pipeline job that applies it. Gave members their own certificates for the cluster through a tunnel, made Umut's, and wrote how a new member gets one | #20 |
| 2026-11-29 | Umut | Gave Nastya SSH access: her home address in the bastion's security group with Terraform, and her key on the four machines. Wrote how a member is added and taken away | #6 |
| 2026-11-29 | Umut | Counted the reports in the recording with the same ship and time as an earlier one: 4,471 copies and 6,348 with another position. Wrote down that tracker saves a report once by ship, time and position, and made the load generator list that key | #10, iti8801-rebased-loadgen!1 |
| 2026-11-30 | Umut | Got the Waldur token's lifetime raised from one hour to 30 days through ETAIS support, so the pipeline no longer depends on the timer on the bastion. Updated the decisions and the keepalive README | #5 |
| 2026-12-01 | Umut | Set Traefik to run on every machine and serve HTTPS on 8443, each machine sending requests only to its own Traefik pod. Gave CoreDNS two pods and installed cert-manager. Tested with a test app that each machine is answered by its own Traefik pod | #17 |
| 2026-12-02 | Umut | Added the A records ships and staging.ships in Cloudflare. Made the Cloudflare token for cert-manager, limited to the DNS of yananer.dev and the tenant's two addresses, and put it in GitLab and the cluster. Got a Let's Encrypt certificate for both names, first from staging, and checked it on all three machines | #17 |
| 2026-12-02 | Umut | Installed RabbitMQ with its operator: three pods on three machines, quorum queues, a 64 MiB WAL limit and 640 MiB per pod. Made the vhosts production and staging with their own users, the passwords as hidden CI variables and each address as a Secret in its namespace | #21 |
| 2026-12-02 | Umut | Hard-rebooted the machine with the queue's leader while a test published 50 messages a second with confirms. Confirms paused for 7 s, and all 15,001 confirmed messages arrived, none twice | #21 |
| 2026-12-02 | Umut | Opened 8443 to TalTech's networks with Terraform and put the app address on k3s-1. Checked from campus and the bastion that both names answer with a valid certificate, and from five places outside TalTech that 8443 does not answer | #17 |
| 2026-12-02 | Umut | Hard-rebooted k3s-3 while the app address was asked 5 times a second through a test app on all three machines. Traefik kept answering, and 9 of 1,369 requests, the ones sent to the pod on k3s-3 while it was down, timed out | #17 |
| 2026-12-02 | Umut | Wrote the shared build and deploy for the services, ci/service.yml, with an example service, ci/README.md and docs/deploy.md. Checked that the shared runner allows Docker-in-Docker but not buildah. Gave ingest, tracker and watch the deploy token gitlab-deploy-token | #23 |
| 2026-12-02 | Umut | Tested the template in the project iti8801-rebased-example: main to staging and a tag to production, a failing migration and a version whose pods never became ready (both kept the old version running), a rollback to the tag before, and a tag on a commit that main never built | #23 |
| 2026-12-02 | Umut | Widened Umut's SSH and ping rules on the bastion to TalTech's main campus, 193.40.240.0/20, because the campus network gave him a new address and cut the tunnel to the cluster. Found that Waldur changes the order of a group's rules by itself | #6 |
| 2026-12-03 | Umut | Installed PostgreSQL with CloudNativePG: a primary and a synchronous standby on two machines, 512 MiB each. Made the databases production and staging with a tracker role that owns each and a watch role that may only read, the passwords as hidden CI variables and the addresses as Secrets in each namespace. Checked the rights from staging | #22 |
| 2026-12-03 | Umut | Deleted the primary pod while a test wrote 5 rows a second: the standby took over after 13 s, the old primary came back as the synchronous standby after 30 s, writes paused for 8 s, and all 537 confirmed writes were kept | #22 |
| 2026-12-03 | Umut | Made the load generator read from watch at 20 per second next to the 50 writes, counting the answers, errors, skipped reads and latency. Tried it against stand-ins for ingest and watch; the run against the real watch waits for #11 | #27, iti8801-rebased-loadgen!2 |
| 2026-12-03 | Umut | Scanned all six repos, every branch and every commit, with gitleaks 8.30.1 and a search for our own tokens and key files: no secret found | #29 |
| 2026-12-03 | Umut | Brought the architecture whiteboard, docs/architecture.svg and .png up to date: 8443 only from TalTech, the deploy runner, the namespaces and operators, the real machine sizes, no keepalived. Added how to work with the infra repo to its README | #29 |
| 2026-12-03 | Umut | Gave the load generator a pipeline that tests it and installs it on the bastion from main, set the bastion up for it and copied the recording there. From the bastion it reached the app address and stopped, because ingest is not deployed yet | #28, iti8801-rebased-loadgen!3 |
| 2026-12-03 | Umut | Wrote the watcher that moves the app address and installed it on the bastion as a systemd service. Tried its detection in a dry run by blocking its checks of k3s-1 with iptables, and its token alert with a wrong token | #18 |
| 2026-12-03 | Umut | Hard-rebooted k3s-1, which held the app address: the watcher moved it to k3s-2, and a laptop on campus got no answer for 5.2 s, 5 of 2,282 requests. Rebooted the bastion: back after 22 s, and the watcher started by itself | #18 |
| 2026-12-03 | Umut | Made Traefik try the next pod when it cannot connect to the one it picked within 1 s. Hard-rebooted k3s-3 while a laptop on campus asked the app address 5 times a second, through a test app with a pod on each machine: 1,386 of 1,387 requests got an answer, 17 of them after 1.1 to 2.4 s, against 1,360 of 1,369 on 2 December | #17 |
| 2026-12-03 | Umut | Found two things to fix during these tests. A rollout of Traefik drops connections on a machine for about a second, and the watcher then moved the app address. The watcher's check reaches the app's pods once an Ingress serves ships.yananer.dev | #17, #18 |
| 2026-12-03 | Umut | Made the watcher's check a request without a Host header, which Traefik answers itself, so that it no longer reaches the app's pods, and installed it on the bastion. With a test app the old check got the app's answer and the new one Traefik's, and deleting the test app no longer moved the address | #18 |
| 2026-12-03 | Umut | Made an old Traefik pod keep taking connections for 5 s after it is told to stop. In a rollout of Traefik after that, 5,389 checks of the three machines from the bastion and 1,784 requests of a laptop to the app address all got an answer | #17 |
| 2026-12-03 | Umut | Reviewed tracker's first merge request: the core saves each report once, and the asyncpg version, the size of the connection pool and a query timeout are to fix before the merge | #10, iti8801-rebased-tracker!1 |
| 2026-12-03 | Umut | Gave ais.reports a dead-letter queue in both vhosts, so that a report RabbitMQ gives up on after 20 failed deliveries is kept in ais.reports.dead instead of being dropped. In staging a test message rejected 21 times arrived there | #21 |
| 2026-12-04 | Umut | Checked Barış's fixes to tracker's first merge request, approved and merged it, and closed #10. The note on migrations went to #25 | #10, iti8801-rebased-tracker!1 |
| 2026-12-04 | Umut | Put Anastassija, Nikolai and Barış on cluster/members.yaml and applied it, and put Nikolai's key on the four machines. Barış's key waits until it is on his GitLab profile, and the certificates until each member sends a request | #20 |
| 2026-12-04 | Umut | Put Barış's key from his GitLab profile on the four machines | #20 |
