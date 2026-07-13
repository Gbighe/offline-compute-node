---
name: offline-compute-node
description: Control an SSH-only offline POSIX compute server from local Codex without installing Codex on the remote host. Use for six bounded workflows only: preflight, submit, status, debug-bundle, patch, and resume. Designed for token-efficient batch analysis, bioinformatics, database builds, and long-running jobs. Do not use for arbitrary remote administration, interactive shell work, software installation, deletion, privilege changes, or hosts that require password-based SSH.
license: MIT
compatibility: Local Python 3.10+ and OpenSSH client; key-based SSH to a remote POSIX host with sh, tar, nohup, and core utilities. Remote Codex and remote internet access are not required.
metadata:
  author: Gbighe
  version: "1.0.0"
---

# Offline Compute Node

Use the bundled deterministic controller to operate an offline compute node through an SSH alias. Keep model involvement at decision points; let the script perform bounded transport, polling, log trimming, backups, and resumptions.

Controller:

`scripts/offline_compute_node.py`

Configuration references:

- `references/USAGE.md`
- `references/USAGE.zh-CN.md`
- `assets/server.example.json`
- `assets/job.example.json`

## Required operating rules

1. Use key-based SSH. Never store or request an SSH password in this skill's files.
2. Keep the remote host offline if required. The remote host needs no Codex installation and no model API access.
3. Operate only inside the configured `remote_root` and a single `run_id` directory.
4. Do not replace this controller with ad hoc `ssh`, `scp`, or `rsync` commands unless the user explicitly asks or the controller reports an unsupported condition.
5. Treat `submit`, `patch`, and `resume` as two-phase operations. Run preview first, summarize the exact effect, obtain approval for the state-changing action, then rerun with `--execute`.
6. Never add a generic remote-exec pathway. The public interface must remain limited to the six capabilities below.
7. Do not install packages, use sudo, modify services, change permissions recursively, mount storage, reboot, or delete remote data.
8. Do not upload raw datasets by default. Job archives should contain scripts, configuration, and small manifests only.
9. Keep outputs concise. Read structured JSON before requesting more evidence.
10. Do not repeatedly poll in a tight model loop. One status check should answer one decision question.

## Capability routing

### 1. `preflight`

Use before the first job on a host and when connectivity or environment assumptions may have changed.

Expected behavior:

- Verify non-interactive key authentication.
- Verify a POSIX remote OS.
- Verify `remote_root` exists and is writable.
- Check free space and required commands.
- Return one compact JSON result.

This capability is read-only. If the root or software is missing, report the remediation; do not install or create privileged paths automatically.

### 2. `submit`

Use to stage and launch a new unique job.

Workflow:

- Read `<job-dir>/job.json`.
- Run the preview without `--execute`.
- Inspect run ID, command, remote path, file manifest, archive size, and preflight result.
- Ask for approval if the user has not already approved this exact submission.
- Run again with `--execute`.

The controller refuses to overwrite an existing `run_id`, excludes runtime directories, rejects symlinks, and caps upload size.

### 3. `status`

Use to answer whether a job is running, done, failed, or missing.

Consume only:

- structured status;
- process-alive flag;
- heartbeat;
- disk and output summary;
- bounded stdout/stderr tails.

Do not request full logs unless a bounded status cannot support the next decision.

### 4. `debug-bundle`

Use only after failure, inconsistent state, or insufficient status evidence.

The controller creates a local ZIP with bounded logs, system diagnostics, a limited file manifest, and a redacted job definition. Read files in this order:

1. `summary.json`
2. `stderr.tail.log`
3. `remote-diagnostics.txt`
4. `stdout.tail.log`
5. `job.redacted.json` when needed

Diagnose from the bundle. Do not paste the complete ZIP contents into the conversation.

### 5. `patch`

Use to replace approved files under the configured patch allowlist, normally `scripts/`, `configs/`, or `job.json`.

Workflow:

- Refuse while the job process is alive.
- Preview local and remote hashes and sizes.
- Explain which remote files will change and where backups will be stored.
- Obtain approval for the exact mappings.
- Apply with `--execute`.

The controller stages each file, backs up the previous remote file, and then moves the replacement into place. It does not delete files.

### 6. `resume`

Use after a failed or stopped job has a valid `resume_command` in `job.json`.

Workflow:

- Confirm the previous process is not alive.
- Preview the next attempt number and resume command.
- Confirm checkpoints or expected prerequisites from the debug evidence.
- Obtain approval.
- Apply with `--execute`.

Each attempt uses separate stdout/stderr logs. Never silently restart from the beginning when the defined action is resume.

## Token-control policy

- Prefer one consolidated script invocation over several exploratory shell calls.
- Keep the stable server configuration outside prompts.
- Use `status` for routine checks and `debug-bundle` only on failure.
- Do not include unchanged logs in later turns.
- After resolving a recurring fault, update the job template or local operational notes rather than re-diagnosing it from full logs.
- Escalate to a stronger model only for novel code logic, scientific validity, schema changes, sample mapping, or destructive-risk decisions.

## Completion reporting

At the end of an operation, report only:

- capability used;
- host and run ID;
- preview or executed state;
- current job state or files changed;
- relevant backup/debug-bundle path;
- one next action when required.
