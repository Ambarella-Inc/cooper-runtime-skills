---
name: cooper-remote-device
description: >-
  SSH bridge for device skills: sync skill to a target board (rsync if available,
  else tar-over-ssh; scp for single files), exec, pull results. Use when the user
  targets another board (IP, hostname, SSH, remote), or when the local machine is
  not on-device and device work is needed — even if they do not say
  "cooper-remote-device". If already on-device with no remote request, run the
  device skill locally instead.
compatibility: Machine with openssh-client; rsync preferred when present on both ends
license: Apache-2.0
---

# Cooper Remote Device

Run a **device skill** on a **target device** over SSH. The **local machine** is wherever the agent runs commands first — it may be a PC or already a Cooper board.

Device skills keep their own commands and paths; this skill only adds sync and SSH. No bundled script.

## When to use

**On-device check** (Ambarella / Cooper) — use **[cooper-system](../cooper-system/SKILL.md)** to
determine whether the local machine is a Cooper device (arch resolvable).

- **On-device** → run the device skill locally when the user did not request another board.
- **Not on-device** → use this SSH bridge.

Do not duplicate env parsing or call cooper-system scripts from this skill's docs — follow cooper-system only.

**Remote to another device** — user clearly asks to use a **different** board than the local machine, for example:

- Names an IP, hostname, or `label` from `.device_ssh` that is not “this board”
- Says remote, SSH, another board, or run on a named device

**Decision:**

| Local machine | User intent | Action |
|---------------|-------------|--------|
| On-device (arch resolvable) | No request to use another device | Run the device skill **locally** — do not use this skill |
| On-device | Explicitly operate on **another** device | Use this bridge |
| Not on-device | Device work is needed | Use this bridge (pick target from `.device_ssh` or user IP/label) |
| Not on-device | Explicit remote target | Use this bridge |

When bridging **from** one device **to** another, `HOST_SKILL_DIR` is still the skill folder on the **local** machine; sync and pull-back use that path on the machine where the agent runs.

The device skill's `compatibility` should mention device, embedded, or Cooper.

## Rules

1. **Non-interactive login only** — sync (`rsync` / tar / `scp`), `ssh`, and pull-back use `ssh -o BatchMode=yes`. Run a quick probe before each step. Never use passwords or password helpers for remote tasks or setup automation (`root` on many boards already works without installing a client key).
2. **Do not change device argv** — copy the device skill command as documented; adjust quoting or wrap in `bash -lc` only if device env vars are missing over SSH.
3. **Follow the device skill for paths** — on the **target** device, use its SKILL.md paths, not paths from the local machine.
4. **Pull small persisted files back** — after each bridge, sync skill-local dotfiles from target → local skill folder (not large model or output trees).
5. **Staging only under `/tmp`** — `REMOTE_STAGING_ROOT` and `REMOTE_SKILL` must be absolute paths under `/tmp/` (never `/tmp` itself, never outside `/tmp`). Refuse sync/clear if the check fails.

## Paths

| Variable | Meaning |
|----------|---------|
| `HOST_SKILL_DIR` | Active device skill folder on the **local** machine (contains `SKILL.md`) |
| `SSH_TARGET` | `ssh_user@ssh_host` for the **target** device (from `.device_ssh`) |
| `REMOTE_STAGING_ROOT` | Staging dir on the target (default `/tmp/skill-staging`; **must** be under `/tmp/`) |
| `REMOTE_SKILL` | Staged skill on the target; usually `REMOTE_STAGING_ROOT`, or `REMOTE_STAGING_ROOT/<skill-name>` if shared (**must** be under `/tmp/`) |

**Staging path guardrail** — before any sync, mkdir, or clear of remote staging, validate both paths (same rules). Stop and tell the user if invalid:

```bash
# Allowlist chars; under /tmp/; no /tmp itself; no ".." (blocks quote/metachar injection)
for _p in "${REMOTE_STAGING_ROOT}" "${REMOTE_SKILL}"; do
  case "${_p}" in ""|/tmp|/tmp/) echo "error: staging path empty or is /tmp"; exit 1 ;; esac
  [[ "${_p}" =~ ^/tmp/[A-Za-z0-9._/-]+$ ]] || {
    echo "error: staging path must match /tmp/[A-Za-z0-9._/-]+: ${_p}"; exit 1
  }
  case "${_p}" in */..|*/../*|../*) echo "error: staging path must not contain ..: ${_p}"; exit 1 ;; esac
done
# Resolved path on target must still be under /tmp/
ssh $SSH_OPTS "${SSH_TARGET}" \
  "mkdir -p '${REMOTE_SKILL}' && rp=\$(readlink -f '${REMOTE_SKILL}' 2>/dev/null || realpath '${REMOTE_SKILL}') && case \"\$rp\" in /tmp/*) ;; *) echo \"error: staging realpath not under /tmp: \$rp\"; exit 1 ;; esac"
```

**What gets copied**

- **Local → target:** only `HOST_SKILL_DIR`. Not `cooper-remote-device` or other skills.
- **Staging:** skill code on the target under `/tmp/…`. Large artifacts use paths from the device skill, often outside staging.
- **Target → local:** small persisted files under the skill directory (step 5).

**SSH options (all remote commands):**

`-o BatchMode=yes -o ConnectTimeout=5 -o ServerAliveInterval=30`

`ConnectTimeout` limits **connecting** only, not how long a remote command runs. `ServerAliveInterval` helps long sync/exec sessions.

**SSH_OPTS** (reuse in examples below):

```bash
SSH_OPTS="-o BatchMode=yes -o ConnectTimeout=5 -o ServerAliveInterval=30"
```

**Device environment variables:** on the target, escape as `\$VAR` from the local shell, or use `bash -lc '...'`.

## Device config (`.device_ssh`)

File: `cooper-remote-device/.device_ssh` (gitignored). Create or update after setup. Schema: [`.device_ssh.example`](.device_ssh.example) — do not ask the user to copy it.

**Choose target profile** (first match wins):

1. User names an IP or `label` for the **remote** board
2. `default_device` in `.device_ssh`
3. Only one entry in `devices`
4. Otherwise ask which board is the target

### First-time setup

1. Ask for the target IP (and staging path if not `/tmp/skill-staging`). Staging **must** stay under `/tmp/` (apply the **Staging path guardrail**); do not accept paths outside `/tmp`.

2. **Root path** — probe `root` only (no password / no local key on many boards). Use `accept-new` so `BatchMode` can store a new host key; never `StrictHostKeyChecking=no`. Do not fall through to other users in the same command:

```bash
ssh -o BatchMode=yes -o ConnectTimeout=5 -o StrictHostKeyChecking=accept-new \
  "root@${IP}" "echo ok"
```

If this succeeds, use `root` as `ssh_user`, write `.device_ssh`, and skip the steps below.

If host key changed (`REMOTE HOST IDENTIFICATION HAS CHANGED`), **stop** — do not continue to step 3. Ask the user to confirm clearing the stale entry (e.g. after reflash), then:

```bash
ssh-keygen -R "${IP}"
ssh -o BatchMode=yes -o ConnectTimeout=5 -o StrictHostKeyChecking=accept-new \
  "root@${IP}" "echo ok"
```

3. **Non-root path** — only if step 2 failed for **login/auth** (not host-key mismatch). Probe `lychee`:

```bash
ssh -o BatchMode=yes -o ConnectTimeout=5 -o StrictHostKeyChecking=accept-new \
  "lychee@${IP}" "echo ok"
```

If this succeeds, use `lychee` as `ssh_user`, write `.device_ssh`, and skip the steps below.

4. **Other username / key install** — only if step 3 also failed. **Stop** and ask the user for the SSH username (may not be `lychee`). Do not guess passwords.

Agent (local only) — ensure a key exists:

```bash
test -f ~/.ssh/id_ed25519.pub || ssh-keygen -t ed25519 -N "" -f ~/.ssh/id_ed25519
```

User (interactive) — install that pubkey; agent must **not** run this or handle the password:

```bash
ssh-copy-id -i ~/.ssh/id_ed25519.pub -o StrictHostKeyChecking=accept-new "${SSH_USER}@${IP}"
```

Or the user appends the pubkey to that account's `authorized_keys`. After they confirm, agent re-tests with `BatchMode=yes`, then writes `.device_ssh`.

5. If login fails later, **stop** and ask the user to re-trigger this skill. For a changed host key only, use step 2 recovery (`ssh-keygen -R` after user confirmation).

## Workflow

Resolve `SSH_TARGET` from `.device_ssh` (or run **First-time setup** if missing / unknown board). Set `SSH_OPTS` as above. Start each remote step with:

```bash
ssh $SSH_OPTS "${SSH_TARGET}" "echo ok"
```

If the probe fails, **stop** (see First-time setup step 5).

### 1. Sync skill to target

Prefer **rsync** when both ends have it; otherwise **tar-over-ssh** (keeps staging clean like `--delete`). Use **scp** only for a single small file, not the whole skill tree.

Run the **Staging path guardrail** first. Do not sync or clear if it fails.

**Probe transfer tools** (once per bridge):

```bash
HAVE_RSYNC=0
if command -v rsync >/dev/null 2>&1 && \
   ssh $SSH_OPTS "${SSH_TARGET}" "command -v rsync >/dev/null 2>&1"; then
  HAVE_RSYNC=1
fi
```

**A. rsync** (`HAVE_RSYNC=1`):

```bash
rsync -az --delete -e "ssh $SSH_OPTS" \
  --exclude '.git' --exclude 'references' \
  "${HOST_SKILL_DIR}/" "${SSH_TARGET}:${REMOTE_SKILL}/"
```

**B. tar-over-ssh** (fallback — clear staging contents like `--delete`; excludes match rsync):

```bash
# Guardrail + realpath already passed: clear *contents* of resolved path only
ssh $SSH_OPTS "${SSH_TARGET}" \
  "rp=\$(readlink -f '${REMOTE_SKILL}' 2>/dev/null || realpath '${REMOTE_SKILL}') && find \"\$rp\" -mindepth 1 -delete"
tar --exclude='.git' --exclude='references' -C "${HOST_SKILL_DIR}" -czf - . \
  | ssh $SSH_OPTS "${SSH_TARGET}" "tar -xzf - -C '${REMOTE_SKILL}'"
```

Requires `tar` on both ends (typical). If tar is missing, stop and tell the user.

**C. scp** (single file only, e.g. one config or script):

```bash
ssh $SSH_OPTS "${SSH_TARGET}" "mkdir -p '${REMOTE_SKILL}'"
scp $SSH_OPTS "${HOST_SKILL_DIR}/<file>" \
  "${SSH_TARGET}:${REMOTE_SKILL}/<file>"
```

Do not use `scp -r` for the skill directory — no `--delete` / exclude; stale files can remain.

Re-run sync after reboot — `/tmp` staging does not survive reboot.

### 2. Resolve config on target

Read the device skill's SKILL.md. Read skill-local dotfiles on the **target** if needed:

```bash
ssh -o BatchMode=yes "${SSH_TARGET}" \
  "cat '${REMOTE_SKILL}/<file>' 2>/dev/null || true"
```

### 3. Run the device skill command

Working directory on target: `REMOTE_SKILL`.

```bash
ssh -o BatchMode=yes -o ServerAliveInterval=30 "${SSH_TARGET}" \
  "bash -lc 'cd \"${REMOTE_SKILL}\" && <device skill command>'"
```

### 4. Read results

```bash
ssh -o BatchMode=yes "${SSH_TARGET}" "cat '<path-on-target>'"
```

Separate `ssh cat` from exec if logs would mix with JSON.

### 5. Pull persisted state to local machine

For each skill-local file from the device skill's SKILL.md (e.g. `.output_dir`). Prefer `ssh cat` or `scp` (single file):

```bash
ssh -o BatchMode=yes "${SSH_TARGET}" \
  "cat '${REMOTE_SKILL}/<skill-local-file>' 2>/dev/null" > "${HOST_SKILL_DIR}/<skill-local-file>"
```

```bash
scp $SSH_OPTS \
  "${SSH_TARGET}:${REMOTE_SKILL}/<skill-local-file>" \
  "${HOST_SKILL_DIR}/<skill-local-file>"
```

Skip large directories. Step 1 pushes updates to the target on the next bridge.
