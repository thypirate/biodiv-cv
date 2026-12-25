# API versioning and deprecation policy

The public contract of this API is version `v1`. This page says what counts as
a contract change, how a version is announced, and how a deprecated part of
`v1` is removed.

## What is versioned

- **Path prefix.** Every data route lives under `/v1`. `/health` is an
  operational probe and is not part of the data contract.
- **API version.** The string `v1` is sent as the `X-API-Version` response
  header on every response, and as `api_version` in `/health`.
- **Release version.** The package version (`settings.version`, for example
  `1.0.0`) is the OpenAPI `info.version` and the `version` field in `/health`.
  It grows with the code release; the URL prefix only changes on a breaking
  contract change.
- **Bundled datasets.** Each local dataset has its own `version` and
  `CHANGELOG.md`. A dataset publication is not an API version change; see
  [CONTRIBUTING.md](../CONTRIBUTING.md#sharing-data--partilhar-dados).

## Compatible changes (no version change)

These are added inside `v1`:

- new routes, new optional query parameters, new response headers;
- new response fields, and new optional fields in a JSON object;
- new values in a list that is documented as open-ended (new sources, new
  dataset ids, new `measurement_type`s);
- documentation, wording and example fixes.

## Breaking changes (new prefix)

These need a new path prefix, `/v2`:

- removing or renaming a route, a query parameter or a response field;
- changing the type, meaning, unit or default of an existing field or
  parameter;
- changing pagination, error shape or the meaning of `total`, `limit` or
  `offset`;
- closing a list of allowed values that was previously open-ended.

## Deprecation policy

`v1` stays available when `v2` starts. A part of `v1` is removed only after
all of these steps:

1. The change is announced in the repository README (or a linked notice) and
   an issue, with the reason and the replacement.
2. Deprecated routes or parameters answer with these response headers while
   they still work:
   - `Deprecation: true`
   - `Sunset: <date>` in HTTP-date form (for example `Wed, 30 Jun 2027 00:00:00 GMT`)
   - `Link: <successor URL>; rel="deprecation"`
   The OpenAPI entry carries `deprecated: true` and a description that names
   the successor.
3. The notice period is at least **6 months** from the first release that
   sends those headers.
4. After the sunset date, the deprecated route or parameter is removed. The
   removal is listed in the release notes.

## Monitoring

`/health` reports since-boot counters that show whether the contract still
works in production:

- `cache`: hit rate, fresh fetches, coalesced calls, writes, stale fallbacks
  and upstream errors with nothing stale to serve.
- `monitoring`: counted requests (`requests_total`, `by_status`, `rate_limited`),
  `error_rate` (share of counted requests answered with 5xx) and per-source
  `upstream_failures` (upstream calls that ended in a 502 or 504).
  `/health` probes themselves are not counted.
