# gitlab-runner

The deploy runner (#19). The deploy jobs of all five repos run here, on the bastion, because only the bastion reaches the cluster API, over the internal network (#8). The runner connects out to GitLab and asks for jobs, so no port opens for it. Builds and tests stay on the shared TalTech runner.

| | |
|---|---|
| Runner | #3735 in the infra project, also enabled in ingest, tracker, watch, loadgen and example, and locked to these six. example holds the example service of `ci/README.md` (#23) |
| Takes | only jobs with the tag `deploy`, and only from protected branches and tags, which are `main` and `v*` |
| Runs them | with the shell executor, on the bastion as the user `gitlab-runner`, one job at a time, at most an hour each |
| Cluster access | the ServiceAccount `kube-system/deploy-runner`, which may change anything in the cluster (`cluster/deploy-runner.yaml`). Only the job for `cluster/` uses it. A service deploy uses the account `deploy` in `staging` or `production`, which may change only that namespace (`cluster/deploy-accounts.yaml`, #20) |

On 29 November no shared runner had the tag `deploy`, so a deploy job lands only here. A job uses the runner like this:

```yaml
deploy:
  tags: [deploy]
  rules:
    - if: $CI_COMMIT_BRANCH == $CI_DEFAULT_BRANCH
  script:
    - kubectl get nodes
```

A job from an unprotected branch or a merge request never starts here. It waits until it is cancelled. Tested on 29 November with the same job on two test branches. On an unprotected one it waited 4 minutes without a runner and was cancelled (pipeline 185033). On a protected one it started on the bastion within a second and listed the three machines (pipeline 185035). After a reboot of the bastion the runner started by itself and was online in GitLab again 20 seconds after the reboot command.

Every job on this runner can read what the user `gitlab-runner` can read, the cluster token too. That is why only protected branches and tags reach it, and only Maintainers can push to them.

## Secrets

| Secret | Where |
|---|---|
| Runner token | `/etc/gitlab-runner/config.toml` on the bastion, readable only by root |
| Cluster tokens | the Secrets `kube-system/deploy-runner-token`, `staging/deploy-token` and `production/deploy-token` in the cluster, and on the bastion `/home/gitlab-runner/.kube/config`, `.kube/staging` and `.kube/production`, readable only by `gitlab-runner` |

Neither is in git or in a CI variable, and none of the commands below prints them.

## Install

From the `infra` directory, on a network that may SSH to the bastion. A rebuilt bastion needs all five steps again.

1. Install GitLab Runner and kubectl. The script checks every download against the SHA-256 in it, skips binaries already at the requested version, and can run again without stopping an up-to-date runner:
   ```
   ssh ubuntu@193.40.156.144 'sudo sh -s' < bastion/gitlab-runner/install.sh
   ```
2. Make the runner in GitLab: in the infra project, Settings, CI/CD, Runners, New project runner. Tag `deploy`, Protected on, Run untagged jobs off, Maximum job timeout 3600. Then register it on the bastion. This asks for the token without showing it:
   ```
   read -rs -p 'Runner token: ' t; echo; printf '%s' "$t" |
     ssh ubuntu@193.40.156.144 "sudo sh -c 'CI_SERVER_TOKEN=\$(cat) gitlab-runner register --non-interactive --url https://gitlab.cs.taltech.ee --executor shell --name bastion-deploy'"; unset t
   ```
3. Enable it in ingest, tracker, watch, loadgen and example: in each, Settings, CI/CD, Runners, Other available project runners. Then lock it in the infra project, Settings, CI/CD, Runners, edit the runner, Lock to current projects.
4. Give it cluster access. The first command makes the runner's account and its token on k3s-1. The job for `cluster/` keeps the account in place later, but it needs the account to run, so the first time is by hand. The second command makes the kubeconfig there with `kubeconfig.sh` and writes it on the bastion, without printing it:
   ```
   ssh -J ubuntu@193.40.156.144 ubuntu@192.168.42.218 'sudo k3s kubectl apply -f -' < cluster/deploy-runner.yaml

   ssh -J ubuntu@193.40.156.144 ubuntu@192.168.42.218 'sudo sh -s' < bastion/gitlab-runner/kubeconfig.sh |
     ssh ubuntu@193.40.156.144 "sudo -u gitlab-runner -H sh -c 'umask 077 && mkdir -p ~/.kube && cat > ~/.kube/config'"
   ```
5. Once the job `cluster` has applied `cluster/`, write the kubeconfigs of the two deploy accounts the same way:
   ```
   for env in staging production; do
     ssh -J ubuntu@193.40.156.144 ubuntu@192.168.42.218 "sudo sh -s -- $env deploy" < bastion/gitlab-runner/kubeconfig.sh |
       ssh ubuntu@193.40.156.144 "sudo -u gitlab-runner -H sh -c 'umask 077 && cat > ~/.kube/$env'"
   done
   ```
   A deploy job picks one with `KUBECONFIG=$HOME/.kube/staging` or `KUBECONFIG=$HOME/.kube/production`.

The kubeconfigs point at k3s-1. While k3s-1 is down, deploys fail and need a second start once it is back.

## Check

```
ssh ubuntu@193.40.156.144 'systemctl is-active gitlab-runner; sudo -u gitlab-runner -H kubectl auth whoami'
```

The runner works when GitLab shows it as online in Settings, CI/CD, Runners, and `kubectl auth whoami` answers `system:serviceaccount:kube-system:deploy-runner`.

The runner's log says `Long polling issues detected` after every start. That matters for runners with many jobs. With one job at a time it delays nothing here.

## Put in a new token

For example when a token may have leaked:

- Runner token: GitLab makes a new one, the runner writes it into its configuration, and the old one stops working at once. Done once on 29 November, and the runner was online again 4 seconds later.
  ```
  ssh ubuntu@193.40.156.144 'sudo gitlab-runner reset-token --name bastion-deploy'
  ```
  If the old token does not work any more, this fails. Then delete the runner in GitLab and do steps 2 and 3 again.
- Cluster token: delete it as below, then do step 4 again, or step 5 for a deploy account.

## Take the access away

- Cluster token: `sudo k3s kubectl -n kube-system delete secret deploy-runner-token` on a k3s machine, or `-n staging delete secret deploy-token` for a deploy account. The token stops working at once.
- Runner: delete it in GitLab, in the infra project under Settings, CI/CD, Runners, and run `sudo gitlab-runner unregister --all-runners` on the bastion.

## Upgrade

GitLab Runner should stay on the same major.minor as gitlab.cs.taltech.ee, and kubectl on the version of k3s. Change the version and its SHA-256 at the top of `install.sh` and run step 1 again. The SHA-256 values come from:

- GitLab Runner: `https://gitlab-runner-downloads.s3.amazonaws.com/<version>/release.sha256`, the line for `binaries/gitlab-runner-linux-amd64`. The file is signed with GitLab's key `931D A69C FA3A FEBB C97D  AA8C 6C57 C29C 6BA7 5A4E`, in `release.sha256.asc`.
- kubectl: `https://dl.k8s.io/release/<version>/bin/linux/amd64/kubectl.sha256`.
