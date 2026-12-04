# Log retention, rotation, access and encryption

Implementation of the operational half of OpenSpec `security-hardening` task 7.3 / 12.6 and of the
`data-protection` requirement "retention, access and encryption SHALL be defined"
(`openspec/changes/security-hardening/specs/data-protection/spec.md:79-99`). The application half —
which fields a log record may contain — is in [`data-handling.md`](data-handling.md#1-logging-allowlist-not-redaction).
This page covers what happens to those records once they leave the process: how long they live, how
the files rotate, who can read them, how to export them, and where encryption actually lives.

Decision D-06 in [`security-traceability.md`](security-traceability.md) tracks the gap this page
closes. Read the limitations in §5.4 and §7 before treating the numbers below as a guarantee:
**`json-file` rotation is size-based — it has no age-based deletion — and the driver does not
encrypt.** Encryption at rest is a property of the filesystem under `DockerRootDir`, and this page
now ships the executable check for it: `scripts/verify-log-encryption.sh` (§5.2), which is a mandatory
gate before a production stack is started.

## 1. Policy

| Stream | Target retention | Enforced by | Where it lives |
|---|---|---|---|
| Development stack (`docker compose up`) | 14 days | size cap: 20 MiB × 5 files per container | Docker host, `/var/lib/docker/containers/<id>/` |
| Production host buffer (`docker-compose.prod.yml`) | 14 days | size cap: 50 MiB × 5 files per service | Docker host, `/var/lib/docker/containers/<id>/` |
| Central collector | **90 days** | the collector's own ILM/retention policy (not in this repository) | operator-chosen log store |
| `security_audit_event` (MySQL) | 90 days | none yet — see §7 | MySQL `mysql-data` volume |

The 14-day figure is the local/debug window and the 90-day figure is the audit window. They are not
two settings of the same knob: the host buffer is a bounded ring of files, the collector is a real
store with a retention policy. Ship to the collector for anything you would need to answer "what
happened on 12 November".

Fourteen days is the **design point at the expected rate, not a guarantee**. The production ring holds
250 MiB per service — roughly 1.2 million 200-byte records — which is well over two weeks at this
platform's traffic. Under a flood the ring evicts the oldest file first; that is the correct failure
mode for a debug buffer, and the collector is the copy that survives. Do not size the ring down and do
not shorten `max-file` to save disk: the cost of the cap is a few hundred MiB, the cost of an
unbounded file is the host.

`security_audit_event` is a separate stream. It records login, password reset, registration, KYC
submission, invest scope and KYC document access (see
[`data-handling.md`](data-handling.md#1-logging-allowlist-not-redaction)), and it has no purge job: it
currently grows without a retention limit. That is a database control, not a Docker logging-driver
control, and it is listed as a residual risk in §7 rather than claimed as done here.

## 2. Configuration

Both compose files define one anchor and apply it to every service. Coverage is per service, not
inherited: Compose has no file-wide logging default, so a service added later must include
`logging: *default-logging` or it silently gets the driver defaults. The anchor makes that a one-line
copy and reviewable in the diff; it does not make omission impossible.

Belt and braces on the host: set the same values as the daemon default in `/etc/docker/daemon.json`
so containers started outside Compose (a one-off `docker run`, a debugging container) are bounded too:

```json
{ "log-driver": "json-file", "log-opts": { "max-size": "50m", "max-file": "5" } }
```

### Development — `docker-compose.yml`

```yaml
x-default-logging: &default-logging
  driver: json-file
  options:
    max-size: "20m"
    max-file: "5"
```

Applied to `vault`, `mysql`, `api-migrate`, `api-init`, `api-seed`, `vault-seed`, `api`, `admin` and
`investor` — every service in the file, including the one-shot jobs. A crash-looping migration job is
exactly the kind of container that fills a disk, so the jobs are not exempt.

### Production — `docker-compose.prod.yml`

```yaml
x-default-logging: &default-logging
  driver: json-file
  options:
    max-size: "50m"
    max-file: "5"
```

Applied to `mysql`, `api-migrate`, `api-init` and `api`. The production stack has no frontend or Vault
services (they are served elsewhere, see [`production-containers.md`](production-containers.md)); if
one is added to this file, give it the same anchor.

Why the numbers differ: the development stack is chatty (`uvicorn --reload`, Vue dev-server output,
MySQL startup) and short-lived, so 100 MiB per container covers a comfortable debugging window without
being felt on a laptop; production keeps 250 MiB per service to cover a longer local debugging window
between shipments. Neither number is a retention period. They are the maximum bytes a service can hold
on the host disk.

**Do not add a networked driver to the compose files without removing the anchor.** An explicit
`logging:` block wins over the daemon default; a `fluentd`/`syslog` driver there silently disables
whatever the host has configured. The supported pattern is: keep `json-file` as the local buffer and
have a host agent (Fluent Bit, Vector, Promtail) tail
`/var/lib/docker/containers/*/*-json.log` and ship to the collector. That keeps `docker logs` working
as the break-glass path.

## 3. Access control

There is no log ACL in this repository, and the driver cannot provide one. What exists is the host's
Docker permissions:

| Principal | Can read | How |
|---|---|---|
| `root` | every container log file | direct read of `/var/lib/docker/containers/<id>/<id>-json.log` |
| members of the `docker` group | every container log file | `docker logs`, `docker compose logs`; the group can also start a container that mounts the host, so treat it as root-equivalent |
| everyone else | nothing | the files are `0600 root:root` under a `0700` tree by default; no mount, no route, no HTTP endpoint exposes them |

Consequences to accept explicitly:

- **`docker` group membership is a log-read grant.** It is also a host-root grant in practice. Keep
  the group small; do not add application users or CI runners to it.
- **There is no per-service or per-invest isolation.** Anyone who can read `mysql` logs can read
  `api` logs. The allowlisted request record has `user_id`, so the stream is pseudonymised personal
  data, not anonymous telemetry (see §4).
- **The development stack leaks more than production.** Dev-only material appears in `docker inspect`
  (environment variables including `VAULT_DEV_TOKEN`, MySQL passwords) and in startup output. Never
  paste `docker inspect` output, `docker compose config` output or a full log dump into a ticket, chat
  or commit. Production passes the Vault token as a file, not an environment variable, precisely so
  `docker inspect` stays clean there; see
  [`production-containers.md`](production-containers.md#4-vault-one-token-per-workload).
- **Application-level access to logs** is not a feature: there is no endpoint that serves log files,
  and none should be added. The only read paths are the Docker CLI and the host filesystem.

## 4. Export and handling

```bash
# Follow one service.
docker compose -f docker-compose.prod.yml logs -f --tail=200 api

# Bounded export: a time window, timestamps preserved, no colour codes.
# (`--until` exists in newer Compose releases; without it, cut the file by timestamp.)
docker compose -f docker-compose.prod.yml logs --no-color --timestamps \
  --since 2026-12-01T00:00:00 api > api-since-2026-12-01.log

# Where the file actually is, and how big the ring currently is.
docker inspect --format '{{.LogPath}}' eara-api
docker inspect --format '{{json .HostConfig.LogConfig}}' eara-api
sudo ls -lh "$(docker inspect --format '{{.LogPath}}' eara-api)"

# From the central collector (example: Loki, adjust to the store in use).
logcli query '{container="eara-api"}' --since=24h --limit=5000 > api-24h.log
```

Rules for an export:

1. **Treat the file as sensitive personal data.** It contains `user_id`, request paths and timestamps.
   A path can carry an order or invest identifier, so a log export can be joined back to a person.
2. **Keep it inside a controlled store.** If an export leaves the host, put it on an encrypted volume
   or an encrypted bucket, and delete it when the investigation ends. Do not email it, attach it to a
   GitHub issue, or drop it in a shared drive.
3. **Redact before sharing.** Replace `user_id` values with stable placeholders, keep the `request_id`
   (it is the join key to the audit row) and strip file paths that name a person. `path` never
   includes the query string by design, so there is no token to strip from it — if you see a query
   string in a log line, that is a bug in the request-logging middleware, not a normal record.
4. **Do not widen the collection to make an investigation easier.** Turning on SQLAlchemy echo,
   uvicorn access-log duplication, MySQL general query log or a verbose Vault audit device writes
   bodies, statements or token metadata to disk. If it is genuinely needed, enable it for the
   shortest window that answers the question and delete the output afterwards.

## 5. Encryption at rest

`json-file` writes **plaintext** lines to the host filesystem. There is no `encrypt` option, no key
management and no access check beyond filesystem permissions. Encrypting logs is therefore a control
on the filesystem that holds `DockerRootDir`, and on the destination of any export — not a setting in
this repository.

### 5.1 The model

```
container stdout/stderr
        |
        v
json-file driver  ->  <DockerRootDir>/containers/<id>/<id>-json.log     (plaintext, §2 rotation)
        |
        v
filesystem under DockerRootDir  ->  LUKS/dm-crypt device                (this section)
```

The model has four parts, and only one of them is a host-encryption question:

1. **The volume is LUKS/dm-crypt.** `DockerRootDir` (ask the daemon:
   `docker info --format '{{.DockerRootDir}}'`) resolves, through `findmnt -T`, to a device that is a
   dm-crypt mapping — directly (`/dev/mapper/luks-…`) or anywhere below it in the stack
   (LVM-on-LUKS, `/dev/dm-N` naming).
2. **The mapping is transparent when the host is running.** LUKS is unlocked at boot by the host (key
   file, TPM, passphrase at the console). While it is open, the files are plaintext to anything that
   can read them: `root` and members of the `docker` group (§3). This control protects a powered-off
   machine, a stolen disk or a detached backup volume — **not** a live host or a root shell.
3. **Rotation still bounds the volume.** The byte caps in §2 decide how much plaintext sits on that
   filesystem at any moment; encryption decides what an attacker gets when the filesystem is offline.
   They are complementary, not alternatives.
4. **Anything that leaves the host needs its own encryption.** A collector receives the stream over
   TLS and stores it on an encrypted volume or bucket; the host LUKS does not follow the data. If
   `--log-driver` were switched to a networked driver, the anchor in §2 would have to go — that is
   why the supported pattern is a local buffer plus a shipping agent.

| Layer | Control | Owner |
|---|---|---|
| Host log files | LUKS/dm-crypt on the volume holding `DockerRootDir` — verified by `scripts/verify-log-encryption.sh` | host provisioning |
| Central collector in transit | TLS from the shipping agent to the collector, certificate verified | collector config |
| Central collector at rest | encrypted volume, or object storage with SSE-KMS and a bucket policy that denies unencrypted PUT | collector config |
| Backups of either | encrypted archive; the same rule as the KYC backup in [`data-handling.md`](data-handling.md#4-kyc-documents) | host/collector ops |

### 5.2 Verification

`scripts/verify-log-encryption.sh` is the executable half of D-06. It is read-only, needs no root
(the Docker socket plus `findmnt`/`lsblk` are enough), prints nothing sensitive, and answers exactly
one question: *is the filesystem under `DockerRootDir` backed by dm-crypt?*

```bash
# From the repository root, on the Docker host. Human-readable verdict.
scripts/verify-log-encryption.sh
# PASS  /home/docker_data/docker is on /dev/mapper/luks-… (ext4, mounted at /home), backed by dm-crypt/LUKS.

# For automation (valid JSON on stdout in every outcome, including "no daemon").
scripts/verify-log-encryption.sh --json
# {"check":"log-encryption","status":"pass","docker_root_dir":"…","device":"/dev/mapper/luks-…",
#  "filesystem":"ext4","mountpoint":"/home","crypt":true,"detail":"…","remediation":null}

# Silence and exit code only.
scripts/verify-log-encryption.sh --quiet && echo encrypted
```

| Exit | Meaning | What to do |
|---|---|---|
| `0` | PASS — dm-crypt under `DockerRootDir` | none |
| `2` | FAIL — not encrypted, not a block device, or the device cannot be established (fail-closed) | remediation printed; move the root to an encrypted volume (§5.3) |
| `3` | Docker unavailable (no CLI, or `docker info` fails) | run on the host that runs the daemon, as a user that can reach the socket |
| `64` | usage error | `scripts/verify-log-encryption.sh --help` |

`make verify-log-encryption` wraps the script. It is **not** in `make verify`: a laptop and CI have no
encrypted `DockerRootDir`, and a gate that fails on every developer machine gets disabled.

The check is also covered by a host-independent test — `docker/tests/verify_log_encryption_test.sh`
puts `docker`, `findmnt` and `lsblk` shims on `PATH` and asserts LUKS PASS, plaintext FAIL, LVM-on-LUKS
PASS, network-storage FAIL, absent-daemon exit 3, fail-closed on missing tooling, and valid JSON in
each case. It needs neither Docker nor root.

### 5.3 Moving `DockerRootDir` onto an encrypted volume

Not performed by this repository, and not something to do with the stack running. Outline for a host
whose `/var/lib/docker` sits on a plaintext filesystem:

1. Create the encrypted volume and open it: `cryptsetup luksFormat` + `cryptsetup open` (or the
   installer's encrypted-partition option), then `mkfs.ext4` on `/dev/mapper/<name>`.
2. Mount it at the intended path (`/home/docker_data`, `/var/lib/docker`, …) and make the mount
   durable in `/etc/fstab` **with the LUKS mapping in `/etc/crypttab`**, so an unattended reboot does
   not come up with an unmounted, empty `DockerRootDir`.
3. Stop the daemon (`systemctl stop docker docker.socket`), then copy the existing tree preserving
   ownership and hard links: `rsync -aHAX --numeric-ids /var/lib/docker/ /mnt/enc/docker/`.
4. Point the daemon at the new path in `/etc/docker/daemon.json`
   (`{"data-root": "/home/docker_data/docker"}`), start it, and confirm
   `docker info --format '{{.DockerRootDir}}'` and `docker images` still see the old content.
5. Run `scripts/verify-log-encryption.sh` and require `PASS`. Keep the old directory until a
   container has started, logged, rotated and been read back from the new location, then remove it.
6. Re-check that the mapping opens on reboot. An encrypted volume that requires a passphrase nobody
   is present to type is an availability incident, not a security win.

### 5.4 Limits

- **It protects data at rest, nothing else.** An unlocked volume, a live root shell, a `docker` group
  member, a core dump or a `docker logs` call all return plaintext. Encryption does not replace §3.
- **It is whole-filesystem, not per-file or per-invest.** There is no per-stream key and no per-tenant
  isolation; one mapping covers `mysql`, `api` and every other container's logs.
- **It does not cover exports, backups or swap.** A log export copied to an unencrypted USB stick, an
  unencrypted host backup, or a swap file holding log pages are outside the control.
- **It does not prove retention.** Encryption says nothing about age-based deletion (§7) or about
  `security_audit_event` having no purge job.
- **A deployment without it still rotates logs.** Rotation and access control work on a plaintext
  filesystem; the "encryption SHALL be defined" half of the requirement is what is missing. Record
  which of the two you have — an unrecorded plaintext host is the failure mode, not the plaintext
  itself.


## 6. Verification

Run from the repository root. The commands are read-only; they do not create or recreate containers.

```bash
# 1. The compose model resolves and every service carries the driver + caps.
JWT_SECRET_KEY=x MYSQL_ROOT_PASSWORD=x MYSQL_APP_PASSWORD=x MYSQL_MIGRATE_PASSWORD=x \
VAULT_DEV_TOKEN=x ADMIN_USER=x ADMIN_PASSWORD=x \
  docker compose -f docker-compose.yml config --format json |
python3 -c 'import json,sys; d=json.load(sys.stdin); [print(n, (s.get("logging") or {}).get("driver"), (s.get("logging") or {}).get("options")) for n,s in sorted(d["services"].items())]'
# expect: json-file {'max-file': '5', 'max-size': '20m'} for all nine services

JWT_SECRET_KEY=x MYSQL_ROOT_PASSWORD=x MYSQL_APP_PASSWORD=x MYSQL_MIGRATE_PASSWORD=x \
STELLAR_NETWORK=testnet CORS_ALLOWED_ORIGINS='["https://example.invalid"]' \
VAULT_ADDR=http://vault:8200 VAULT_API_TOKEN_FILE=/tmp/vault-token \
ADMIN_USER=x ADMIN_PASSWORD=x \
  docker compose -f docker-compose.prod.yml config --format json |
python3 -c 'import json,sys; d=json.load(sys.stdin); [print(n, (s.get("logging") or {}).get("driver"), (s.get("logging") or {}).get("options")) for n,s in sorted(d["services"].items())]'
# expect: json-file {'max-file': '5', 'max-size': '50m'} for mysql, api, api-migrate, api-init
```

`config --format json` needs Compose v2.14 or newer; `docker compose version` first. Older clients
print the same information as YAML with plain `docker compose config`.

```bash
# 2. A running container reports the effective config (daemon wins over guesses).
#    Re-export the same variables the compose file requires, and skip this if the
#    stack is not running: `ps -q` would be empty.
docker inspect --format '{{.Name}} {{json .HostConfig.LogConfig}}' \
  $(docker compose -f docker-compose.prod.yml ps -q) | sed 's/^/  /'
# expect Type "json-file" and Config {"max-file":"5","max-size":"50m"}

# 3. Rotation actually happened, and the ring is bounded.
docker inspect --format '{{.LogPath}}' eara-api | xargs sudo ls -lh
# expect <id>-json.log plus <id>-json.log.1 … .4, none larger than the cap
# (20M on the development stack, 50M on production)

# 4. The filesystem under DockerRootDir is encrypted (D-06 gate).
scripts/verify-log-encryption.sh
# expect exit 0 and "PASS". Exit 2 means plaintext (or undeterminable) and is a
# release blocker for production; exit 3 means run it where the daemon lives.
make verify-log-encryption     # same thing, from the repository root
```

The container names differ: the development stack pins `container_name` (`eara-api`), the production
stack does not, so use `ps -q` there. On a host where `/var/lib/docker` is not at the default path,
read `.LogPath` from `docker inspect` instead of guessing.

## 7. Limitations and residual risks

- **No time-based deletion.** `max-file` counts files, not days. A service that logs little keeps
  fewer than 14 days' worth; a service that logs a lot evicts older entries sooner. The 14-day target
  is a sizing assumption, not an enforced window. The 90-day window exists only in the collector.
- **No compression.** The `json-file` driver stores raw lines; 50 MiB is 50 MiB on disk. The `local`
  driver compresses and has the same knobs, but its files are not plain text, which breaks the
  "read the file on the host" break-glass path and the tailing agent in §2. That trade-off was
  chosen deliberately.
- **Plaintext on disk until the host encrypts the volume.** The driver has no encryption option; see
  §5 for the model, the gate and the migration outline. The gate proves the filesystem, not the
  absence of plaintext: a live root shell or a `docker` group member still reads the stream.
- **No redaction at the driver.** Nothing filters a line after the process writes it. The allowlist in
  `main.py` is the only redaction control, and it covers the request record — not startup tracebacks,
  third-party library output, MySQL's error log or an operator-enabled query log. Treat the whole
  stream as sensitive.
- **`security_audit_event` has no purge job.** It is the longer-lived audit trail and it grows
  without a limit. It is out of scope for a Docker logging driver, but it is inside the 90-day policy
  above, so it cannot be marked complete.
- **No alerting.** Rotation prevents a full disk; it does not notice that a service stopped logging.
  Volume-based alerting on the collector is the control that closes that, and it is not in this
  repository.

## 8. Checklist

For any deployment that is not a throwaway local stack:

- [ ] `docker compose config` resolves for both compose files and every service shows `json-file`
      with the expected `max-size`/`max-file` (§6, step 1).
- [ ] A running container confirms the same through `docker inspect` (§6, step 2).
- [ ] `scripts/verify-log-encryption.sh` exits `0` on the Docker host (LUKS/dm-crypt under
      `DockerRootDir`, §5.2). Exit `2` blocks the deployment; "we think it is encrypted" is not a
      substitute for the gate.
- [ ] The LUKS mapping is in `/etc/crypttab` and opens unattended, and the log volume is in the
      host backup scope (§5.3, §5.4).
- [ ] A shipping agent tails the container logs into the central collector, and the collector's
      retention policy is set to 90 days.
- [ ] TLS to the collector is verified, and the collector's store is encrypted at rest.
- [ ] `docker` group membership is reviewed: every member can read every log and is root-equivalent.
- [ ] Exports follow §4: encrypted destination, `user_id` redacted before sharing, deleted after use.
- [ ] `security_audit_event` has an owner and a purge decision, even if the decision is "retain
      indefinitely for audit" — an unowned table is not a policy.
- [ ] Nobody has enabled SQLAlchemy echo, the MySQL general query log or a verbose Vault audit device
      in production to debug something and left it on.

## Related documents

- [`data-handling.md`](data-handling.md) — the allowlisted log fields and the rest of the data rules.
- [`environments.md`](environments.md) — which variables exist, where secrets live, and the
  local-versus-runtime split that explains why dev logs are noisier.
- [`production-containers.md`](production-containers.md) — the production compose constraints,
  read-only root filesystem and the Vault token file that keeps `docker inspect` free of secrets.
- [`security-traceability.md`](security-traceability.md) — decision 15 and deviation D-06.
