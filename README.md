# Offline Compute Node

[中文说明](README.zh-CN.md)

A token-efficient Codex Skill and single-skill plugin for controlling an SSH-only offline POSIX compute server from a local Codex installation.

The remote host does **not** need Codex, ChatGPT login, an API key, or internet access. It only needs key-based SSH, a POSIX shell, and standard command-line utilities.

## Why this exists

A local Codex agent can debug jobs on an offline server without repeatedly copying logs by hand. This package keeps model calls at decision points while deterministic local code handles transport, status summaries, bounded log collection, backups, and checkpoint resumes.

It deliberately exposes only six capabilities:

| Capability | Purpose | Changes remote state |
|---|---|---:|
| `preflight` | Check SSH, POSIX environment, capacity, permissions, and required commands | No |
| `submit` | Package and launch a new unique job | Yes, preview required |
| `status` | Return structured state and bounded log tails | No |
| `debug-bundle` | Create a local bounded diagnostic ZIP | No |
| `patch` | Back up and replace approved job files | Yes, preview required |
| `resume` | Launch the next checkpoint-aware attempt | Yes, preview required |

There is no arbitrary remote-exec command.

## Main design constraints

- Remote Codex installation: not required
- Remote internet access: not required
- SSH authentication: public key only; passwords are not stored
- Remote OS: POSIX/Linux shell
- Local dependencies: Python 3.10+ and OpenSSH client
- Runtime dependencies: Python standard library only
- Default remote account: non-root, no sudo
- Raw data: keep outside the writable job tree and preferably read-only
- Model context: bounded JSON summaries and debug bundles instead of complete logs

## Repository layout

```text
.agents/plugins/marketplace.json
plugins/offline-compute-node/
├── .codex-plugin/plugin.json
└── skills/offline-compute-node/
    ├── SKILL.md
    ├── agents/openai.yaml
    ├── scripts/offline_compute_node.py
    ├── references/USAGE.md
    ├── references/USAGE.zh-CN.md
    └── assets/
```

## Installation

### Direct Skill installation

Inside Codex, ask the built-in installer to install the skill folder from GitHub:

```text
$skill-installer install https://github.com/Gbighe/offline-compute-node/tree/main/plugins/offline-compute-node/skills/offline-compute-node
```

Restart Codex if the skill does not appear immediately. Invoke it explicitly with `$offline-compute-node`.

### Manual installation

Copy this directory:

```text
plugins/offline-compute-node/skills/offline-compute-node
```

into one of the supported user skill locations:

- Windows: `%USERPROFILE%\.agents\skills\offline-compute-node`
- Linux/macOS/WSL: `~/.agents/skills/offline-compute-node`

### Plugin marketplace installation

The repository also contains a single-skill plugin and marketplace manifest. Add the GitHub marketplace source:

```text
codex plugin marketplace add Gbighe/offline-compute-node --ref main
```

Then install `offline-compute-node` from the plugin directory in the ChatGPT/Codex desktop app.

## Initial setup

1. Configure an SSH alias such as `compute-node` in the local OpenSSH config.
2. Confirm `ssh compute-node true` succeeds without a password prompt.
3. On the remote host, create a writable job root such as `/srv/remotejob` for a non-root account.
4. Copy `assets/server.example.json` to a local control workspace as `server.json` and edit `host` and `remote_root`.
5. Create a job directory with `job.json`, `scripts/`, and `configs/`.
6. Ask Codex to use `$offline-compute-node` for a preflight and submission preview.

Example workspace:

```text
server-control/
├── server.json
└── jobs/
    └── analysis-001/
        ├── job.json
        ├── scripts/run.sh
        └── configs/
```

## Example Codex workflow

```text
Use $offline-compute-node to preflight jobs/analysis-001/job.json against server.json. Return only blockers.
```

```text
Use $offline-compute-node to preview submission of jobs/analysis-001. Do not execute.
```

After reviewing the preview, approve the exact execution. For routine monitoring:

```text
Use $offline-compute-node to check analysis-001 once. Do not fetch full logs.
```

If the job fails:

```text
Use $offline-compute-node to create a debug bundle for analysis-001 and diagnose the first actionable root cause.
```

Then preview a patch, approve it, and preview a resume before execution.

## Token-efficiency model

The controller reduces model context by:

- consolidating SSH checks into one structured call;
- capping status log lines and bytes;
- keeping full logs on the remote host;
- collecting a bounded debug ZIP only after failure;
- using file hashes and manifests instead of reading complete files repeatedly;
- separating preview from state-changing execution;
- avoiding generic shell exploration.

The package cannot guarantee a fixed token reduction. Savings depend on task complexity, model, conversation history, and how often status/debug actions are invoked.

## Security model

This is an orchestration helper, not a sandbox. Review every job script before submission.

The controller itself blocks common administrative or destructive top-level commands, refuses overwrite of an existing run ID, rejects symlinks in job uploads, limits upload/patch size, restricts patch destinations, backs up replaced files, and refuses patch/resume while the tracked process is alive.

It does not inspect every command inside an uploaded script. Use a dedicated remote account with no sudo and keep raw data read-only.

See [SECURITY.md](SECURITY.md) for the threat model and reporting process.

## Validation

The package includes unit tests for path validation, blocked command detection, redaction, UTF-8 trimming, and archive behavior. It also validates JSON manifests and compiles the controller with Python.

## License

MIT. See [LICENSE](LICENSE).
