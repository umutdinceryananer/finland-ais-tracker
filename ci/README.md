# ci

The shared build and deploy of the services (#23). Each service's pipeline includes `service.yml`, so all three build and deploy the same way, and the cluster details stay in this one place. `example/` is a small service that uses it, with every file a service needs. Copy from it. The same service is the project [iti8801-rebased-example](https://gitlab.cs.taltech.ee/umutya/iti8801-rebased-example), whose pipelines show each step of the template at work.

## What it does

| When | Job | Runs on | What it does |
|---|---|---|---|
| A merge request or another branch | only the service's own tests | the shared runner | |
| A push to main | `build` | the shared runner | builds the image with Docker-in-Docker and pushes it to the project's registry as `<registry image>:<commit>` |
| | your `test` jobs | the shared runner | |
| | `deploy-staging` | the deploy runner on the bastion | deploys that image to the namespace `staging`, after the build and the tests passed |
| A tag `v*`, like `v1.0.0` | `deploy-production` | the deploy runner on the bastion | deploys the image of the tag's commit to `production`. It does not build again, so tag only a commit whose pipeline on main passed |

A deploy does this, and stops at the first step that fails:

1. Checks that the image of the commit is in the registry.
2. Makes the Secret `registry-<project>` in the namespace, so the cluster can pull the image with the project's deploy token.
3. If the service has `deploy/migrate/`, deletes the migration Job of the last deploy, starts the new one and waits until it succeeds.
4. Applies `deploy/staging/` or `deploy/production/`, with the image of the commit.
5. Waits until the new pods are ready, 5 minutes at most. If they do not become ready, it puts the version before back.

When a step fails, the job fails and the old version keeps running. The deploy jobs use the account `deploy` of their namespace, which may change nothing outside it. `docs/deploy.md` says how to deploy to production and how to roll back.

## What a service needs

**`.gitlab-ci.yml`** that includes the template and has its own tests in the stage `test`:

```yaml
include:
  - project: umutya/iti8801-rebased-infra
    ref: main
    file: ci/service.yml

test:
  stage: test
  image: python:3.13-slim
  script:
    - pip install -r requirements-dev.txt
    - pytest
```

Do not write a `stages:` list of your own, or keep `build`, `test` and `deploy` in it.

**`Dockerfile`** at the top of the repo. Run the program as a user that is not root, like `example/Dockerfile`.

**`deploy/`**, read by `kubectl apply -k`:

| Folder | What goes in |
|---|---|
| `base/` | The Deployment, the Service and the Ingress that staging and production share. Write the container's image as just `app`; the deploy puts in the real one. Give the container a readiness probe, so a broken version never counts as ready, and a memory limit. Set `maxUnavailable: 0` in the rolling update |
| `staging/`, `production/` | A `kustomization.yaml` with `../base` and the differences: the number of pods, the host name, settings. Production runs 2 pods on different machines |
| `migrate/` | Only for a service with a database: a Job that runs the migrations, with the image `app` and `backoffLimit: 0` |

Write no namespace anywhere; the deploy puts in `staging` or `production`. `kubectl kustomize deploy/staging` shows on your laptop what a deploy would apply.

**A deploy token** in the project: Settings, Repository, Deploy tokens, named exactly `gitlab-deploy-token`, with only `read_registry`. GitLab then gives the deploy jobs its user and password, and nobody needs to copy it anywhere.

If the Dockerfile and `deploy/` are in a folder and not at the top, set it in `.gitlab-ci.yml`:

```yaml
variables:
  SERVICE_DIR: ingest
```

`ROLLOUT_TIMEOUT` (default `300s`) and `MIGRATE_TIMEOUT_SECONDS` (default `600`) can be set the same way.

## What a service can use in the cluster

| Secret in the namespace | What | Use it with |
|---|---|---|
| `rabbitmq` | `RABBITMQ_URL`, the address of the namespace's own RabbitMQ vhost with its user and password (#21) | `envFrom: [{secretRef: {name: rabbitmq}}]` |
| `postgres-tracker` | `DATABASE_URL`, tracker's address of the namespace's own database through `pg-rw`, the primary, as the role that owns the database (#22) | tracker: `envFrom: [{secretRef: {name: postgres-tracker}}]` |
| `postgres-watch` | `DATABASE_URL`, watch's address of the same database through `pg-r`, as a role that may only read (#22) | watch: `envFrom: [{secretRef: {name: postgres-watch}}]` |

Traefik takes HTTPS on 8443 for `ships.yananer.dev` (production) and `staging.ships.yananer.dev` (staging) and sends a path to a service through its Ingress, with the entrypoint `websecure` as in `example/deploy/base/ingress.yaml` (#17).
