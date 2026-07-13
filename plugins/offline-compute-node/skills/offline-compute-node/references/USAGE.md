# Usage reference

## Scope

`offline-compute-node` lets a local Codex instance operate an SSH-only POSIX compute node without installing Codex or granting internet access on the remote host. It exposes exactly six controller capabilities:

1. `preflight`
2. `submit`
3. `status`
4. `debug-bundle`
5. `patch`
6. `resume`

There is deliberately no arbitrary `exec` capability.

## Requirements

Local machine:

- Python 3.10 or newer
- OpenSSH client commands `ssh` and `scp`
- Key-based login through an SSH host alias
- Codex CLI, IDE extension, or desktop app with this skill installed

Remote machine:

- POSIX system such as Ubuntu, Debian, Rocky Linux, AlmaLinux, or another Linux distribution
- `sshd` reachable from the local network
- `sh`, `tar`, `nohup`, `date`, `tail`, `wc`, `df`, `du`, `find`, `mkdir`, `mv`, `cp`, `cat`, and `kill`
- A pre-created writable remote root such as `/srv/remotejob`
- No Codex installation required
- No internet connection required

The controller is not intended for a native Windows remote shell. A Windows host may be used when SSH lands in WSL or another POSIX environment.

## SSH setup

Create and test an SSH alias before using the skill. The controller relies on the alias and does not store passwords, private-key passphrases, or API credentials.

Example alias concept:

- Host alias: `compute-node`
- Remote user: a non-root account such as `remotejob`
- Identity file: a local private key
- Authentication: public key

The following must work without an interactive password prompt from the local terminal:

`ssh compute-node true`

## Remote-root policy

The remote administrator should create the configured root once and grant the SSH user write access. The controller then creates only these subpaths:

- `incoming/`
- `jobs/<run_id>/`
- job-local `.ocn/`, `logs/`, `status/`, `work/`, `outputs/`, and `checkpoints/`

Keep raw data outside this tree and mount or permission it read-only when possible. Put only scripts, small configs, and manifests in job uploads.

## Local layout

Recommended control workspace:

```text
server-control/
├── server.json
└── jobs/
    └── analysis-001/
        ├── job.json
        ├── scripts/
        │   └── run.sh
        └── configs/
```

Copy `assets/server.example.json` to `server.json`. Copy `assets/job.example.json` into a job directory as `job.json`, then edit it.

## Server configuration

Required fields:

- `host`: SSH alias or `user@host`
- `remote_root`: absolute POSIX path

Important limits:

- `min_free_gb`: preflight capacity threshold
- `max_upload_mb`: maximum total uncompressed job upload
- `max_patch_mb`: maximum size of each patch file
- `max_status_tail_lines`: hard cap on status log lines
- `max_status_log_bytes`: byte cap per status log tail
- `max_debug_log_bytes`: byte cap per debug log tail
- `max_manifest_files`: file-manifest cap in debug bundles
- `patch_allowed_prefixes`: paths that `patch` may replace

Keep `BatchMode=yes` in `ssh_options`. This ensures a missing key or authentication failure is reported instead of hanging for a password.

## Job definition

Required:

- `run_id`: unique identifier using letters, numbers, dots, underscores, or hyphens
- `command`: one-line top-level command, normally a script entry point such as `bash scripts/run.sh`

Recommended:

- `resume_command`: checkpoint-aware resume entry point
- `upload_paths`: small paths included in the job archive
- `required_commands`: remote executables checked during preflight
- `expected_outputs`: relative output paths used for human/model review
- `environment_probes`: safe version commands documented with the job

The controller blocks destructive or administrative commands at the top-level command. Put the real workflow in a reviewed script rather than constructing a long inline shell command.

## Controller invocation

The controller path inside the skill is:

`scripts/offline_compute_node.py`

Use `--server-config` before the capability name.

### Preflight

```text
python scripts/offline_compute_node.py --server-config /path/to/server.json preflight --job /path/to/job.json
```

Read-only checks return one JSON object. Fix missing root permissions or dependencies outside the controller.

### Submit

Preview:

```text
python scripts/offline_compute_node.py --server-config /path/to/server.json submit --job-dir /path/to/jobs/analysis-001
```

Execute after approval:

```text
python scripts/offline_compute_node.py --server-config /path/to/server.json submit --job-dir /path/to/jobs/analysis-001 --execute
```

A `run_id` is immutable. The controller refuses to overwrite an existing remote job.

### Status

```text
python scripts/offline_compute_node.py --server-config /path/to/server.json status --run-id analysis-001
```

Status returns structured state, heartbeat, process liveness, disk use, output count/size, and bounded log tails. Do not replace this with repeated full-log retrieval.

### Debug bundle

```text
python scripts/offline_compute_node.py --server-config /path/to/server.json debug-bundle --run-id analysis-001 --output /path/to/debug-bundles
```

The output is a local directory plus ZIP. Start diagnosis with `summary.json` and `stderr.tail.log`.

### Patch

Use `::` between the local path and remote path so Windows drive letters remain unambiguous.

Preview:

```text
python scripts/offline_compute_node.py --server-config /path/to/server.json patch --run-id analysis-001 --file "D:\work\run.sh::scripts/run.sh"
```

Execute after approval:

```text
python scripts/offline_compute_node.py --server-config /path/to/server.json patch --run-id analysis-001 --file "D:\work\run.sh::scripts/run.sh" --execute
```

The previous remote file is copied into `.ocn/backups/<timestamp>/` before replacement. Patching is refused while the tracked process is alive.

### Resume

Preview:

```text
python scripts/offline_compute_node.py --server-config /path/to/server.json resume --run-id analysis-001
```

Execute after approval:

```text
python scripts/offline_compute_node.py --server-config /path/to/server.json resume --run-id analysis-001 --execute
```

Resume reads `resume_command`, creates a new attempt, and writes separate attempt logs.

## Suggested Codex prompts

- `Use $offline-compute-node to preflight compute-node for jobs/analysis-001/job.json. Return only blockers and remediation.`
- `Use $offline-compute-node to preview submission of jobs/analysis-001. Do not execute yet.`
- `Use $offline-compute-node to check analysis-001 once. Do not fetch full logs.`
- `Use $offline-compute-node to create a debug bundle for analysis-001 and diagnose the first actionable root cause.`
- `Use $offline-compute-node to preview replacing scripts/run.sh for analysis-001. Show hashes and backup path; do not execute.`
- `Use $offline-compute-node to preview checkpoint resume for analysis-001. Verify the previous process is not alive.`

## Token-control practices

- Keep `SKILL.md` short and put detailed material here.
- Use one structured controller call instead of several exploratory SSH calls.
- Use `status` only when a decision is needed.
- Generate `debug-bundle` only on failure or inconsistent state.
- Keep large raw logs on the server.
- Patch only relevant files, then resume once.
- Start a new Codex thread after a long debugging episode and carry forward only the debug summary, current job definition, and accepted patch.

## Safety boundaries

The controller does not:

- provide arbitrary remote command execution;
- store SSH passwords;
- use sudo;
- install software;
- change system services;
- mount disks;
- reboot hosts;
- delete remote files or raw data;
- patch outside the configured job allowlist;
- overwrite an existing run ID.

Review job scripts before submission. A script can still contain unsafe logic even when its top-level launch command is benign.
