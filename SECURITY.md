# Security

## Supported version

Security fixes are applied to the latest released version.

## Threat model

This project assumes:

- the local Codex machine is trusted;
- the SSH private key is protected by the local operating system;
- the remote SSH server and account are administered by the user;
- the remote account is non-root and has no sudo access;
- raw data and reference data are outside the writable job tree;
- submitted scripts are reviewed before execution.

The controller narrows the public interface to six workflows and has no generic remote-exec subcommand. It blocks common destructive or administrative top-level commands, but it cannot prove that uploaded scripts are safe. A benign command such as `bash scripts/run.sh` may launch unsafe script contents.

## Recommended controls

- Restrict SSH ingress to the local management host or trusted LAN.
- Disable password authentication after public-key login is verified.
- Do not permit root SSH login.
- Use a dedicated remote account without sudo.
- Keep raw data read-only.
- Use unique run IDs and immutable input manifests.
- Review every preview before `--execute`.
- Do not place secrets in `server.json`, `job.json`, scripts, logs, or debug bundles.
- Inspect debug bundles before sharing them outside the trusted environment.

## Reporting a vulnerability

Do not publish credentials, private keys, patient identifiers, or exploitable details in a public issue. Open a minimal GitHub issue requesting a private security contact, or use GitHub private vulnerability reporting if enabled for the repository.
