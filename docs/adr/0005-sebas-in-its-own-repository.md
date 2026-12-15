# ADR 0005: Sebas in its own repository

Status: accepted. Supersedes ADR 0002; updated by ADR 0008.

## Context

Albedo is public and holds shared infrastructure. Sebas started here as a test version, and what
comes next (his behaviour, tools and household data) is private and changes on its own schedule.

## Decision

- Sebas lives in the private repository `nazarick-sebas`, one compose project, deployed by Gate
  as `gate@sebas` like any other project.
- Albedo's stack is `caddy` only, and builds nothing on the host. *(Updated by ADR 0008: albedo
  also builds and runs `nigredo`, Nazarick's shared presence service, on `albedo-internal` and
  `--internal` `nigredo-net`.)*
- Sebas does not join `nazarick-net`. How a service in `nazarick-sebas` reaches shared
  infrastructure is decided per integration (for presence, `--internal` `nigredo-net` under
  ADR 0008), keeping ADR 0001's rule that nothing outside a domain reaches its database.

## Consequences

- The host needs a second deploy key and clone, and `sebas` in the playbook's project list.
- The old volumes `albedo_sebas_*` are removed by hand once checked to be empty.
