# Deploy

How a service gets to staging and production, and how a deploy is rolled back. This is one of the five process documents (p. 8). Every deploy has to be done by at least two different members before the demo, and GitLab's environments show who started each one (p. 6).

ingest, tracker and watch deploy with the shared template in `ci/service.yml` (#23). `ci/README.md` says how a service is set up for it. The services take the template from infra's main, so a change to it changes the pipeline of all of them at once, the deploys to production included. Like every change in infra it goes through a merge request.

## To staging

Merge a merge request into main. The pipeline builds the image, runs the tests and deploys to `staging`. Nothing else is needed.

## To production

Production gets a version that already runs in staging. Pick the commit on main whose pipeline passed, and give it a tag that starts with `v`:

```
git tag v1.2.0 <commit>
git push origin v1.2.0
```

or in GitLab: Code, Tags, New tag. The tag's pipeline runs `deploy-production`, which deploys the image that main built for that commit. Only Maintainers can push to main and make `v` tags, and only then does the deploy runner take the job.

## Check a deploy

- The job log ends with `... runs in production`.
- Operate, Environments shows every deploy with its commit and who started it.
- `kubectl -n production get pods` shows the new pods as ready.

## When a deploy fails

The old version keeps running. The job log says which step failed:

- **The image is missing**: the tag is on a commit that main never built. Tag a commit whose pipeline on main passed.
- **The migration failed**: the log shows the migration's own output. Fix the migration and deploy again.
- **The rollout failed**: the new pods did not become ready in 5 minutes, and the job put the version before back. `kubectl -n <namespace> describe pod` and `kubectl -n <namespace> logs` on the new pods say why.

## Roll back

Deploy the version before again. In GitLab, Operate, Environments, production: find the deploy of the version before and press its rollback (re-deploy) button. Or open the pipeline of the tag before and run its `deploy-production` job again. Both deploy the image of that older commit.

A rollback does not undo migrations. That is why a migration only adds (expand), and a later version removes what is no longer used (contract), so the version before still works with the new schema (`docs/decisions.md`, Schema changes).
