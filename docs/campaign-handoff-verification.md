# Checking the CRM handoff while campaign operations are on hold

**Owner review is pending.** The previous campaign loop made real requests. An
older service can import a pack or accept a campaign before the caller sees its
reply. The retired staging command and every other invocation of
`scripts/verify-campaign-loop.sh` now exit 2 before reading configuration or
starting any operation. A refusal, a skipped job or a missing credential leaves
the live check outstanding. Keep staging and production gates in place.

## Review a candidate image offline

Use a disposable local test machine with the separately reviewed Linux amd64
Nexus API image already available. Obtain the exact image reference and its
source revision from the approved build record. Confirm that the image and this
checkout belong to that review. The local engine must expose
`/var/run/docker.sock` and list that reference under `RepoDigests`. An archive
loaded with only a tag cannot establish the required digest. A repository label alone cannot establish the
provenance of a build. Do not use a shared runtime or a deployed container.

Set `REVIEWED_IMAGE` to the full reference from that record, in the form
`ghcr.io/madfam-org/selva-nexus-api@sha256:<64 lowercase hex digits>`. From the
root of this checkout run

```sh
python3 -I -B scripts/verify_campaign_image.py --image "$REVIEWED_IMAGE"
```

The launcher uses the local Docker socket and an empty CLI configuration. It
rejects tags, foreign repositories, missing images, unexpected image metadata
and declared volumes. It never pulls. It starts only the isolated Python check
as the unprivileged application user, with networking and health checks off, a
read-only root filesystem, no host mounts and no forwarded service settings.
The runtime receives the reviewed checker on standard input. The application
server and workers stay stopped.

The Python check has a 30-second alarm and runs under an init process. If the
client is interrupted or times out, cleanup checks the full container ID from
this run, image ID and unique run label before removing the disposable test
container. If identification or cleanup fails, leave the result unverified
and check the disposable machine before reuse.

The checker verifies the router, request schema, validation service and
idempotency helper against their reviewed contents. It also checks the router
registration in one of two known versions of the entry point. These versions
cover the joint review of #456 and #459 and the combined review of #454 through
#459. The CRM change alone lacks the required execution changes. A different
source hash requires fresh review. Never update a pin just to clear a failure.

## What the result demonstrates

The test exercises the image's FastAPI router in memory. It uses a synthetic
organization, a synthetic pack and read-only substitutes for external services.

- A fresh valid pack, with or without a new request key, must return HTTP 422
  with the reason `crm_handoff_unavailable`. A partial stored result must do
  the same.
- Missing claim restrictions must produce the separate validation error.
- A complete historical receipt must be returned unchanged. It records only
  the earlier operation. It cannot attest to a new import or an email delivery.
- Any attempted enqueue, cache write, outbox creation or import fails the check.

Record the returned image reference, local image ID, build revision, verifier
revision, time and outcome with the private review. Exit 0 establishes the
isolated result for that image only. On any failure, leave verification open
and investigate the artifact. Do not send a live request, replay a receipt or
retry a campaign to obtain evidence.

Authentication, tenant boundaries on a running service, imports, social
scheduling, human approvals, email delivery and feedback still have independent
review requirements. This test confers no release permission.

## Test the launcher without an image

```sh
python3 -I -B tests/unit/test_campaign_image.py
```

The unit tests replace the runtime and check the disabled command, argument
handling, isolation options, image selection and failure behavior. They do
not supply release evidence for an image.
