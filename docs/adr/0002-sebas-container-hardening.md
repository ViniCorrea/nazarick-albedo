# ADR 0002: Sebas container hardening (proof of concept)

Status: superseded by ADR 0005 (Sebas moved to its own repository).

Before that: accepted for the proof of concept. Sebas's capabilities (toolsets, MCP, voice) are not
decided here; they get their own ADR with the prompt-injection threat model (planned 0003).

## Context

Sebas is Hermes Agent (`nousresearch/hermes-agent`, v1.0.0) answering the couple on WhatsApp
through its built-in Baileys bridge. Conversations will include financial details, so they must
not persist to disk, while the couple wants Sebas to remember how they talk. The image was
inspected and run before writing this (behaviour quoted below is from v1.0.0).

## Image facts that shaped the design

- It boots as root under s6-overlay, fixes ownership of `HERMES_HOME=/opt/data`, seeds
  `config.yaml`/`SOUL.md`/`.env` there when missing, then drops every service to `hermes`
  (uid 10000) with `s6-setuidgid`. `--user` is refused by design.
- Hermes rewrites `config.yaml` with an atomic rename, which fails on a read-only bind mount.
- The WhatsApp bridge has no `node_modules` in the image. On every start it runs `npm install`
  with semver ranges and no lockfile (and first downloads npm, which the image lacks), into
  `HERMES_HOME` when the install tree is read-only.
- First start installs "default plugins" from a live catalog (`google`, `qqbot`, `weixin`, a
  mobile connector) unless `HERMES_DISABLE_LAZY_INSTALLS=1`.
- The WhatsApp preset toolset (`hermes-whatsapp`) includes terminal, file, web, browser, skills,
  cronjob and send_message.
- OpenRouter edge response caching is on by default (`openrouter.response_cache`).

## Decisions

- **Derived image** (`sebas/Dockerfile`): the pinned Hermes image plus the bridge's
  `node_modules`, installed at build time by `npm ci --ignore-scripts` from the committed
  `sebas/whatsapp-bridge/package-lock.json` (167 packages with integrity hashes; none declares an
  install script), with the adapter's hash stamp so it never reinstalls at runtime. `npm ci`
  fails when a Hermes bump changes the bridge's `package.json`: regenerate the lockfile then.
- **Config from git**: `config.yaml` and `SOUL.md` are mounted read-only at `/etc/sebas/` and
  copied into the tmpfs home by a cont-init hook (`sebas/seed.sh`) on every boot, so git stays
  the source of truth and Hermes can still rewrite its working copy.
- **RAM-only by default**: `/opt/data` is a tmpfs (512 MB). `state.db` (all conversations),
  logs, caches, pending approvals and the mirrored bridge are lost on restart. Docker logging is
  `none`, so nothing reaches the host's disk through the logging driver either.
- **Two volumes only**: `sebas_memories` (`/opt/data/memories`: `MEMORY.md`, `USER.md`) and
  `sebas_whatsapp` (`/opt/data/whatsapp/session`: device keys, so a restart does not need a new
  QR scan). That is the legacy path: `hermes whatsapp` always pairs into it, and the gateway
  prefers it over `platforms/whatsapp/session` whenever it holds a session, so both agree.
  Pairing was exercised in the hardened container up to the QR code (bridge dependencies came
  from the image; nothing was installed). Neither is backed up: losing them costs re-pairing and relearning style.
- **Memory with approval**: `memory_enabled` and `user_profile_enabled` are on,
  `write_approval: true` stages each write for review instead of committing it; `SOUL.md`
  restricts memory to communication preferences and forbids financial data.
- **Minimal toolsets**: `platform_toolsets.whatsapp: [memory, clarify, todo]`; skills nudges off;
  STT off; groups disabled; only `WHATSAPP_ALLOWED_USERS` are answered, others ignored silently.
- **Privacy routing**: OpenRouter `data_collection: deny`, response cache off,
  `privacy.redact_pii: true`. Zero data retention is enforced on the OpenRouter account
  (Hermes has no ZDR key).
- **Container**: read-only root (`S6_READ_ONLY_ROOT=1`, tmpfs `/run` and `/tmp`), `cap_drop: ALL`
  plus `CHOWN, DAC_OVERRIDE, FOWNER, SETUID, SETGID` (the root bootstrap needs exactly these;
  the agent itself runs unprivileged), `no-new-privileges`, memory/CPU/PID limits, no published
  ports (Hermes's API server listens on the container's loopback only), joined to `nazarick-net`
  only. No updates checks, telemetry or runtime installs.

## Open items

- Threat model and capability ADR (0003) before enabling MCP, voice, reminders or any web tool.
- How staged memory writes are approved from WhatsApp (pending approvals live in the tmpfs and
  are dropped on restart, which fails safe).
- Egress allowlist (only OpenRouter and WhatsApp) as an extra layer against exfiltration.
