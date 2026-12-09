# ADR 0001: Edge proxy and the shared network

Status: accepted.

Since ADR 0005, Sebas is no longer part of this repository and does not join `nazarick-net`.

## Context

nazarick-treasury shipped its own Caddy, publishing host ports 80 and 443. A second service
(Sebas) and future domains need the same host, so one component has to own the edge, and
services in different compose projects need a way to reach each other without exposing their
internal networks.

## Decisions

- **One edge**: albedo's `caddy` is the only container that publishes host ports (TCP 80 and
  443; HTTP/3 off as in treasury ADR 0004). Each domain gets a site block in `Caddyfile`. The
  image and digest match nazarick-treasury so both stacks run the same audited build (and the
  same hybrid post-quantum TLS behaviour, treasury ADR 0011).
- **Shared network**: `nazarick-net` is an external bridge network, created once per host by
  `scripts/network.sh` with a fixed subnet (default 172.30.77.0/24). Neither compose project owns
  it, so either can be brought down or redeployed without disturbing the other.
- **Who joins**: albedo's `caddy` and `sebas`, and from each domain only its HTTP-facing service
  under a stable alias (`treasury-server` for treasury's `server`). Databases and backup
  services stay on their domain's `internal: true` network: no albedo container has a route to
  `treasury-postgres`.
- **Fixed Caddy address**: `caddy` has `172.30.77.10` on `nazarick-net` (`CADDY_IPV4`).
  Treasury trusts `X-Forwarded-For` only from that address (`TREASURY_TRUSTED_PROXIES`), and the
  host firewall lets only that address reach the deploy webhook's port (Message, ADR 0003). Nothing else on the
  network may be trusted as a proxy; Sebas talks to `treasury-server` directly and is treated as
  an ordinary client.
- **Log redaction**: the global Caddy log filter that rewrites `/hooks/pluggy/<secret>` moved
  verbatim; `scripts/stack-smoke.sh` keeps treasury's check (no secret in the logs, also on 502).
- **Standalone domains**: nazarick-treasury keeps its Caddy behind a `standalone` compose profile
  for local and staging runs; production runs without the profile and albedo serves the edge.

## Consequences

- The 172.30.77.0/24 subnet, `CADDY_IPV4`, treasury's `TREASURY_TRUSTED_PROXIES` and the
  firewall rule (`caddy_ipv4` in `infra/ansible/great-tomb.yml`) change together.
- A domain's stack fails to start until `nazarick-net` exists: run `scripts/network.sh` first on
  every new host.
- Certificates live in albedo's `caddy_data` volume.
