# RCPCH Digital Growth Charts API Server

Please go to <https://growth.rcpch.ac.uk/products/api-server/> for all documentation

Issues can be raised here <https://github.com/rcpch/digital-growth-charts-server/issues>

## Local development

```sh
s/up      # start the server in Docker
s/test    # run the pytest suite
s/compatibility-test  # test candidate responses against supported chart components
s/down    # stop it
```

## Chart startup and provenance

Each API worker generates and validates 164 named charts in memory during FastAPI startup. Allow about 40 seconds locally before `/` becomes ready. Leave ASGI lifespan enabled. If a chart fails validation, startup fails with the format, reference, sex and measurement method in the log. Restarting a worker rebuilds the charts from its installed `rcpchgrowth`. Custom centile and SDS lists are calculated on each request.

Chart coordinates and mid-parental height include the same `provenance` object as individual measurements: `growth_reference`, `calculation_engine` and `api_server`. Bulk and fictional responses retain provenance on each successful measurement. Keep the original request with the result to identify the requested format and any custom lines.

Every response from the API, including validation errors and the OpenAPI document, identifies the server and installed engine in `X-API-Server-Version`, `X-Git-Revision`, `X-Calculation-Engine-Version` and `X-Calculation-Engine-Commit`. Successful POST responses also include `X-Growth-Reference`, even for an empty series. These headers identify the builds handling the request. A failed request may never reach the calculation engine.

## Replacing the gateway's key

In production, the server only accepts calls that carry the key API Management adds to them. Without a key set, as in local development, it accepts any call. `/` is always open, as a health check.

| Environment variable | Purpose |
| --- | --- |
| `AUTHORIZATION_KEY` | The key in use |
| `AUTHORIZATION_KEY_NEXT` | A second key, accepted as well while the first is being replaced |

To replace the key without rejecting customers' calls:

1. Set `AUTHORIZATION_KEY_NEXT` to the new key on the Container App, stored as a secret.
2. Save `Bearer <new key>` as a secret named value in API Management, and use it for the `Authorization` header in the policy of every revision of the growth charts API.
3. Check that calls through API Management still work.
4. Set `AUTHORIZATION_KEY` to the new key, stored as a secret, and remove `AUTHORIZATION_KEY_NEXT`. The old key then stops working.

Never write a real key in this repository, an issue or a pull request.

## Checking a dependency upgrade before it ships

The pytest suite (`s/test`) proves specific, hand-picked fixtures return specific values. It does not sweep the input space, so a change in the pinned `rcpchgrowth` version could alter server behaviour somewhere the fixtures do not cover, without any test noticing.

`tests/regression/` runs hundreds of requests over HTTP against the running Dockerized server across the reference families, sexes, measurement methods, and clinically significant age boundaries. Every response is compared with a committed golden fixture in each pull request, so an observable API change must be reviewed and accepted deliberately. Dated before-and-after snapshots remain available for dependency investigations.

**Before bumping `rcpchgrowth` in `requirements/`:**

```sh
s/up
s/regression-snapshot before-bump.json
```

**Make the change** - update the pinned version, rebuild the image (`s/rebuild`, or `docker compose build`).

**After the bump:**

```sh
s/regression-snapshot after-bump.json
s/regression-diff before-bump.json after-bump.json
```

The diff prints every case whose status code or response changed, field by field, with the exact before and after value. Exit code `0` means nothing at all changed across the sweep; `1` means something did.

**Reading the result:**

- **No differences** is a strong, but not complete, signal that the upgrade is safe to merge for the cases this sweep covers. It does not prove correctness - if a case in the sweep already returns a wrong value today, an unchanged diff means the upgrade preserved that wrong value, not that it is right.
- **Differences appear** for every case this exercise expects to change. Before merging, check that every reported difference matches what the change was supposed to do, and nothing else. An unexplained difference in a case unrelated to the change is exactly the kind of silent regression this tool exists to catch.

Full detail on what is covered, how to extend the case list, how to accept an intentional response change, and the limits of what a clean run proves: [`tests/regression/README.md`](tests/regression/README.md).

## Component compatibility

`s/compatibility-test` runs the candidate API response corpus through the pinned legacy and provenance-aware React component profiles. It is the same Dockerized matrix used by `s/pr-check` in CI and does not require a sibling component checkout, although it will use one when present so committed but unpushed component work can be tested locally. See [`compatibility/README.md`](compatibility/README.md).
