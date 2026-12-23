# Developer path

How a developer works on the Ship Tracker: from a clone on your laptop to your change on staging. This is one of the five process documents (p. 8), and part 2 of the demo, "How a developer works". It is written for someone who joins the team tomorrow. It links to the READMEs and does not copy them, so when a command here and a README disagree, the README is right, and this document needs a fix.

The whole path in short:

1. Get access and clone the repo.
2. Run the service on your laptop.
3. Run its tests.
4. Make a branch named after the issue, commit, push, open a merge request with a reviewer.
5. Merge. The pipeline on main builds, tests and deploys to staging by itself.
6. Look at your change on https://staging.ships.yananer.dev:8443, from a TalTech network.
7. Production only with a tag.

## 1. Get the code

The project has five repos on [gitlab.cs.taltech.ee](https://gitlab.cs.taltech.ee/umutya). Each is changed, tested and deployed on its own.

| Repo | Change it when you work on | Needs on your laptop |
|---|---|---|
| [watch](https://gitlab.cs.taltech.ee/umutya/iti8801-rebased-watch) | The map page and the read API | Python 3.13. Nothing else in demo mode |
| [ingest](https://gitlab.cs.taltech.ee/umutya/iti8801-rebased-ingest) | The public write API | Python 3.11, Docker for RabbitMQ |
| [tracker](https://gitlab.cs.taltech.ee/umutya/iti8801-rebased-tracker) | Saving each report once | Python, Docker for RabbitMQ and PostgreSQL |
| [loadgen](https://gitlab.cs.taltech.ee/umutya/iti8801-rebased-loadgen) | The load generator | See its README |
| [infra](https://gitlab.cs.taltech.ee/umutya/iti8801-rebased-infra) | Terraform, the cluster, the shared pipeline, the process documents. Also holds the milestones and issues of all five repos | See its README |

**Access.** You must be a Maintainer in the repo. A member who already is one adds you under Manage, Members, in each of the five repos (`docs/access.md`, Repositories). You do not need SSH to the machines or a cluster certificate for this path. They are for looking at the running cluster (`docs/access.md`, Tenant and SSH, and Cluster).

**Clone.** Add your SSH key to GitLab under Preferences, SSH Keys, then clone. watch is the best repo to start with, and the rest of this document uses it:

```
git clone git@gitlab.cs.taltech.ee:umutya/iti8801-rebased-watch.git
cd iti8801-rebased-watch
```

**Pick an issue** from the [milestones in infra](https://gitlab.cs.taltech.ee/umutya/iti8801-rebased-infra/-/milestones). Its number goes into your branch name in step 4.

## 2. Run it on your laptop

**watch** is the easiest. It needs no database and no cluster. With `WATCH_DEMO=1` it shows 200 made-up ships on the Gulf of Finland. The full commands for Windows, Linux and macOS are in the [watch README](https://gitlab.cs.taltech.ee/umutya/iti8801-rebased-watch#how-to-run-it), How to run it. In bash:

```
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
WATCH_DEMO=1 python -m watch     # PowerShell: $env:WATCH_DEMO = "1"; python -m watch
```

Open http://localhost:8080. You should see the map with ships that move. http://localhost:8080/docs lets you try each request of the API. The map page is `watch/static/index.html`, with `map.js` and `map.css` next to it. It has no build step: save a file, reload the page.

**ingest** needs RabbitMQ in Docker. See the [ingest README](https://gitlab.cs.taltech.ee/umutya/iti8801-rebased-ingest#run-it-locally), Run it locally. It also shows how to send a test report with `curl` and what you should get back.

**tracker** needs RabbitMQ and PostgreSQL, both from its `docker compose up -d`. See its [README](https://gitlab.cs.taltech.ee/umutya/iti8801-rebased-tracker#readme). With tracker running, watch can show real reports instead of made-up ones ([watch README](https://gitlab.cs.taltech.ee/umutya/iti8801-rebased-watch#how-to-run-it), With real reports).

Nothing on your laptop talks to staging or production. In the cluster the services get their RabbitMQ and PostgreSQL addresses from Secrets (`ci/README.md`, What a service can use in the cluster).

## 3. Run the tests

In the repo you changed, with the virtual environment on:

```
pytest
```

| Repo | What the tests need |
|---|---|
| watch | Nothing for most. The tests of the two database queries are **skipped** unless you give them a PostgreSQL of their own (watch README, Tests) |
| ingest | Nothing. RabbitMQ is replaced by a fake |
| tracker | The tests that need RabbitMQ or PostgreSQL are **skipped** unless `docker compose up -d --wait` runs (tracker README, Tests) |

A skipped test is not a failed one, but it also did not check anything. The pipeline runs `pytest` with a PostgreSQL of its own, so the database tests of watch and tracker do run there. The tests through a real RabbitMQ (tracker) run only on a laptop. If a test passes on your laptop and fails in the pipeline, write in Discord (see Stuck below).

## 4. Make a change

1. Make a branch from an up-to-date main. Its name starts with the number of the issue, then a few words: `32-show-the-ships-on-a-map`.
   ```
   git switch main && git pull
   git switch -c 32-show-the-ships-on-a-map
   ```
2. Make the change. For a first try, change a word in the `<h1>` of `watch/static/index.html`. Run the tests again.
3. Commit with a message that says what changed and why, and push:
   ```
   git add -A
   git commit -m "Say what changed and why"
   git push -u origin 32-show-the-ships-on-a-map
   ```
   GitLab prints a link to open a merge request. Use it.
4. In the merge request: say what it does, mention the issue (`Closes #32`; an issue that lives in infra is `iti8801-rebased-infra#32`), and choose a **reviewer**, a member other than you.
5. Merge when the pipeline is green and the reviewer is happy.

Leave main alone: a Maintainer can push to it, but the way to change it is a merge request. This matters most in infra: a change to `ci/service.yml` changes the pipeline of all three services at once, production deploys included.

Add a line to `WORKLOG.md` in infra for every piece of work (infra README, How we work).

## 5. The pipeline

The full list of jobs is in [`ci/README.md`](../ci/README.md), What it does. In short:

- **On every push to your branch, and so in the merge request**, only the repo's own tests run. Nothing is built or deployed.
- **After the merge**, the pipeline on main runs `build`, which builds the image and pushes it to the project's registry, then the tests again, then `deploy-staging`. The deploy waits for the new pods to be ready, and puts the old version back if they are not ready in 5 minutes. Only one deploy to staging runs at a time, so a second merge waits for the first.
- **When a job fails**, the old version keeps running. Open the failed job in the pipeline and read its log. `docs/deploy.md`, When a deploy fails, lists the usual causes.

Infra has its own pipelines: a merge request that changes `terraform/` shows a plan, and a merge that changes `cluster/` applies it (infra README, How to work with it).

## 6. See your change on staging

When `deploy-staging` is green, open https://staging.ships.yananer.dev:8443 and reload. Your change is there.

Staging answers **only from TalTech's networks**: the campus, the dormitories, TalTech Cloud and the colleges. From home the page does not load, and that is not a bug (`docs/decisions.md`, HTTPS name). The port 8443 is part of the address, because TalTech drops 80 and 443.

If you cannot see your change, check in this order:

1. The `deploy-staging` job is green.
2. You are on a TalTech network.
3. You reloaded without the browser's cache (Ctrl+F5).
4. Operate, Environments, staging in the service's GitLab project shows which commit staging runs now.

## 7. Production

Nothing reaches production by a merge. Production gets a version that already runs in staging, and only when someone gives that commit a tag that starts with `v`. See `docs/deploy.md`, To production, and Roll back.

## Stuck?

Write in Discord what you tried and what you saw. A screenshot or the error text helps most. Umut is happy to look at it with you.

If a step of this document did not work for you, fix it in a merge request.