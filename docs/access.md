# Access

How a member gets into the repositories, the tenant and the cluster. This is one of the five process documents (p. 8). Every access change has to be done by at least two different members before the demo, and the work log shows who did it (p. 6).

## Repositories

Every member is a Maintainer in the five repos (#14). A Maintainer adds a new member in each of the five, under Manage, Members.

## Tenant and SSH

Only the bastion takes SSH from outside, on 193.40.156.144, and only from the addresses in `terraform/access.tf` (#6). p. 7 allows TalTech, the VPN and the members' homes. The k3s machines are reached through the bastion. Everyone logs in as `ubuntu`, each with their own key. Umut and Nastya since 29 November, Nikolai and Barış since 4 December, each with a key from their GitLab profile; Nikolai's is the one there that has not expired. Nikolai and Barış come in from the campus network, which `admin.umut` already allows, until they send their home addresses.

The machines take the keys in `terraform/ssh-keys/` only when they are made. They ignore later cloud-init changes on purpose, so that a change never rebuilds a machine. So adding a member takes three steps:

1. In a merge request, add the member's public key as `terraform/ssh-keys/<name>.pub`, copied from their GitLab profile. Public keys are not secret. Add their home address to `admin` in `terraform/access.tf`, and their two rules to the bastion's `rules` list. Another member reviews it.
2. Merge it. The job `apply` of the pipeline on main applies it (#5). Waldur returns the rules in an order of its own, and the provider compares them by position, so two things can happen. Both are harmless, and the rules in Waldur are right:
   - The job `plan` of the merge request says that Waldur has the rules of a group in another order. Then put that group's list in `terraform/access.tf` in the order of the job log before the merge, with the new rules last. Otherwise the apply makes Waldur set every rule of the group again, or `apply` stops because of a group that the merge request does not touch.
   - `apply` ends with `Provider produced inconsistent result`. Start the job again. It then finds the same rules in another order, which it does not apply, and ends well.
3. Put the key on the four running machines. Running it again adds nothing:
   ```
   key=$(cat terraform/ssh-keys/<name>.pub)
   add="grep -qxF '$key' ~/.ssh/authorized_keys || echo '$key' >> ~/.ssh/authorized_keys"
   ssh ubuntu@193.40.156.144 "$add"
   for ip in 192.168.42.218 192.168.42.29 192.168.42.95; do ssh -J ubuntu@193.40.156.144 ubuntu@$ip "$add"; done
   ```

To take a member away, remove their key from the four machines the same way, with `del` instead of `add`, and their key file, address and rules from Terraform:
```
del="grep -vxF '$key' ~/.ssh/authorized_keys > /tmp/keys; cat /tmp/keys > ~/.ssh/authorized_keys; rm /tmp/keys"
```

The ETAIS project itself takes new members through an organization owner, a project manager or a principal investigator (`docs/decisions.md`, Open items).

## Cluster

Every member has their own certificate for the cluster API. The API is not open to the internet: a member reaches it through an SSH tunnel to the bastion, so the new member needs SSH to the bastion first. The certificate only says who the member is. What they may do comes from the list in `cluster/members.yaml`, so taking a name off that list takes the rights away at once, even though the certificate stays valid until 31 December 2026.

Set up on 29 November (#20). Umut signed his own certificate as root on k3s-1. When another member does steps 3 and 4 for the next member, two members will have done this access change. On 4 December all four members were put on `cluster/members.yaml`. A name on the list gives nothing until its member has a signed certificate.

### The new member

1. Make a key and a certificate request on your laptop. The key never leaves it. `<you>` is your GitLab username:
   ```
   mkdir -p ~/.kube/rebased
   openssl req -new -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes \
     -keyout ~/.kube/rebased/<you>.key -out ~/.kube/rebased/<you>.csr -subj "/CN=<you>"
   ```
   In Git Bash on Windows, write `-subj "//CN=<you>"`, or the path conversion breaks it.
2. Send `~/.kube/rebased/<you>.csr` to a member who already has access. It holds only your public key, so any channel is fine.

### A member who already has access

3. Add the new member to `cluster/members.yaml` in a merge request. Another member reviews it. Until main applies it, apply `cluster/` with the command at the top of `cluster/kustomization.yaml`.
4. Sign the request on k3s-1, and send back the certificate and the cluster's CA certificate. Neither is secret:
   ```
   ssh -J ubuntu@193.40.156.144 ubuntu@192.168.42.218 "sudo sh -s -- <user> $(base64 < <user>.csr | tr -d '\n')" < scripts/sign-member.sh > <user>.crt
   ssh -J ubuntu@193.40.156.144 ubuntu@192.168.42.218 'sudo cat /var/lib/rancher/k3s/server/tls/server-ca.crt' > ca.crt
   ```
   `sign-member.sh` checks that the request is for `CN=<user>` before it approves it.

### The new member again

5. Put both files into `~/.kube/rebased/` and write your kubeconfig. It is a file of its own, so it does not touch other clusters you use:
   ```
   export KUBECONFIG=~/.kube/rebased.yaml
   kubectl config set-cluster rebased --server=https://127.0.0.1:16443 --certificate-authority=$HOME/.kube/rebased/ca.crt --embed-certs=true
   kubectl config set-credentials <you> --client-certificate=$HOME/.kube/rebased/<you>.crt --client-key=$HOME/.kube/rebased/<you>.key --embed-certs=true
   kubectl config set-context rebased --cluster=rebased --user=<you>
   kubectl config use-context rebased
   ```
   `rebased.yaml` now holds your key too, so keep it to yourself.
6. Open the tunnel and keep it open while you work. It uses port 16443 on your laptop, because Docker Desktop's Kubernetes can take 6443:
   ```
   ssh -N -L 16443:192.168.42.218:6443 ubuntu@193.40.156.144
   ```
7. In another terminal, with `KUBECONFIG` set as in step 5:
   ```
   kubectl auth whoami
   kubectl get pods -A
   ```
   `auth whoami` shows your GitLab username.

### Taking it away

Take the member off `cluster/members.yaml` in a merge request. Their rights end as soon as the list is applied. Their certificate can still log in until 31 December, but may do nothing.

## RabbitMQ

The management UI and AMQP have no address outside the cluster (#21). With the cluster tunnel open, forward the UI to your laptop and open http://localhost:15672:

```
kubectl -n data port-forward svc/rabbitmq 15672
```

The admin user is the operator's own, in the Secret `rabbitmq-default-user`. These print its name and password in your terminal:

```
kubectl -n data get secret rabbitmq-default-user -o jsonpath='{.data.username}' | base64 -d
kubectl -n data get secret rabbitmq-default-user -o jsonpath='{.data.password}' | base64 -d
```

The services do not use it. Each of `production` and `staging` has its own vhost and user, and a service there reads its address from the Secret `rabbitmq` with `envFrom`, as `RABBITMQ_URL`. The passwords are the hidden CI variables `RABBITMQ_PRODUCTION_PASSWORD` and `RABBITMQ_STAGING_PASSWORD`, and `scripts/rabbitmq_users.sh` puts them into RabbitMQ and the Secrets. To change one, overwrite the variable and retry the last `cluster` job on main, then restart that namespace's services.

A report that RabbitMQ gave up on, after 20 failed deliveries, waits in the queue `ais.reports.dead` of its vhost instead of being dropped (`scripts/rabbitmq_dead_letter.sh`). The queue should stay empty. This shows how many are there:

```
kubectl -n data exec rabbitmq-server-0 -c rabbitmq -- rabbitmqctl list_queues -p production name messages
```

In the management UI, under Queues and Streams, `ais.reports.dead` and Get messages show them, and the header `x-death` says why and from which queue. A report can be published again to the exchange `ais.reports` with the routing key `report`. tracker saves each report once, so a report that is already saved is not counted twice.

## PostgreSQL

The database has no address outside the cluster either (#22). With the cluster tunnel open, a member opens `psql` as the superuser inside the primary:

```
primary=$(kubectl -n data get cluster pg -o jsonpath='{.status.currentPrimary}')
kubectl -n data exec -it "$primary" -c postgres -- psql -d production
```

The services do not use the superuser. tracker and watch each have a role in each environment, and their addresses are the Secrets `postgres-tracker` and `postgres-watch` in `production` and `staging`. The passwords are the hidden CI variables `POSTGRES_TRACKER_PRODUCTION_PASSWORD`, `POSTGRES_WATCH_PRODUCTION_PASSWORD`, `POSTGRES_TRACKER_STAGING_PASSWORD` and `POSTGRES_WATCH_STAGING_PASSWORD`, and `scripts/postgres_users.sh` puts them into the roles and the Secrets. To change one, overwrite the variable and retry the last `cluster` job on main, then restart that service.
