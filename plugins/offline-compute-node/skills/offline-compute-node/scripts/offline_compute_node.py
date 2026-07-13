#!/usr/bin/env python3
"""Token-efficient SSH orchestration for an offline POSIX compute node.

Public commands are intentionally limited to six capabilities:
preflight, submit, status, debug-bundle, patch, and resume.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
import textwrap
import time
import uuid
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Iterable

VERSION = "1.0.0"
RUN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
DANGEROUS_COMMAND_RE = re.compile(
    r"(^|[;&|()\s])(?:sudo|su|rm|rmdir|mkfs(?:\.[A-Za-z0-9]+)?|fdisk|parted|"
    r"shutdown|reboot|poweroff|halt|dd|mount|umount|chown|chmod|useradd|userdel|"
    r"groupadd|groupdel|passwd|systemctl|service|iptables|nft)(?=$|[;&|()\s])",
    re.IGNORECASE,
)
SECRET_KEY_RE = re.compile(r"password|passwd|secret|token|api[_-]?key|credential|private[_-]?key", re.I)
DEFAULT_SSH_OPTIONS = [
    "-o", "BatchMode=yes",
    "-o", "ConnectTimeout=10",
    "-o", "ServerAliveInterval=15",
    "-o", "ServerAliveCountMax=2",
]


class OCNError(RuntimeError):
    pass


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def emit(data: dict[str, Any], exit_code: int = 0) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True))
    raise SystemExit(exit_code)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def safe_run_id(value: str) -> str:
    if not RUN_ID_RE.fullmatch(value) or value in {".", ".."} or ".." in value:
        raise OCNError("run_id must use 1-128 letters, numbers, dots, underscores, or hyphens; '..' is forbidden")
    return value


def safe_remote_root(value: str) -> str:
    if not value.startswith("/") or "\x00" in value or "\n" in value or "\r" in value:
        raise OCNError("remote_root must be an absolute POSIX path")
    parts = PurePosixPath(value).parts
    if ".." in parts or any(ch.isspace() for ch in value):
        raise OCNError("remote_root cannot contain '..' or whitespace")
    return str(PurePosixPath(value))


def safe_relative(value: str) -> str:
    p = PurePosixPath(value.replace("\\", "/"))
    if p.is_absolute() or not p.parts or any(part in {"", ".", ".."} for part in p.parts):
        raise OCNError(f"unsafe relative path: {value}")
    return str(p)


def validate_command(command: str) -> str:
    if not isinstance(command, str) or not command.strip():
        raise OCNError("job command is empty")
    if any(ch in command for ch in ("\x00", "\n", "\r")):
        raise OCNError("job command must be a single line")
    if DANGEROUS_COMMAND_RE.search(command):
        raise OCNError("top-level job command contains a blocked administrative or destructive command")
    return command.strip()


def trim_utf8(text: str, max_bytes: int) -> str:
    if max_bytes <= 0:
        return ""
    raw = text.encode("utf-8", errors="replace")
    if len(raw) <= max_bytes:
        return text
    marker = b"\n...[trimmed]...\n"
    if max_bytes <= len(marker):
        return marker[:max_bytes].decode("ascii", errors="ignore")
    body = raw[-(max_bytes - len(marker)):]
    while body and (body[0] & 0xC0) == 0x80:
        body = body[1:]
    result = marker + body
    return result[:max_bytes].decode("utf-8", errors="ignore")


def redact(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: ("<redacted>" if SECRET_KEY_RE.search(str(k)) else redact(v)) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v) for v in value]
    return value


def load_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise OCNError(f"file not found: {path}") from exc
    except json.JSONDecodeError as exc:
        raise OCNError(f"invalid JSON in {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise OCNError(f"JSON root must be an object: {path}")
    return data


@dataclass
class ServerConfig:
    source: Path
    host: str
    remote_root: str
    ssh_options: list[str]
    min_free_gb: float
    max_upload_mb: int
    max_patch_mb: int
    max_status_tail_lines: int
    max_status_log_bytes: int
    max_debug_log_bytes: int
    max_manifest_files: int
    patch_allowed_prefixes: list[str]

    @classmethod
    def from_path(cls, path: Path) -> "ServerConfig":
        raw = load_json(path)
        host = str(raw.get("host", "")).strip()
        if not host or any(ch in host for ch in "\r\n\x00"):
            raise OCNError("server config requires a valid SSH host or alias")
        options = raw.get("ssh_options", DEFAULT_SSH_OPTIONS)
        if not isinstance(options, list) or not all(isinstance(x, str) for x in options):
            raise OCNError("ssh_options must be a JSON string array")
        prefixes = raw.get("patch_allowed_prefixes", ["scripts/", "configs/", "job.json"])
        if not isinstance(prefixes, list) or not all(isinstance(x, str) for x in prefixes):
            raise OCNError("patch_allowed_prefixes must be a JSON string array")
        return cls(
            source=path,
            host=host,
            remote_root=safe_remote_root(str(raw.get("remote_root", ""))),
            ssh_options=list(options),
            min_free_gb=float(raw.get("min_free_gb", 10)),
            max_upload_mb=int(raw.get("max_upload_mb", 64)),
            max_patch_mb=int(raw.get("max_patch_mb", 16)),
            max_status_tail_lines=max(1, min(200, int(raw.get("max_status_tail_lines", 80)))),
            max_status_log_bytes=max(1024, min(65536, int(raw.get("max_status_log_bytes", 8192)))),
            max_debug_log_bytes=max(4096, min(262144, int(raw.get("max_debug_log_bytes", 32768)))),
            max_manifest_files=max(10, min(5000, int(raw.get("max_manifest_files", 500)))),
            patch_allowed_prefixes=prefixes,
        )


@dataclass
class JobSpec:
    source: Path
    raw: dict[str, Any]
    run_id: str
    command: str
    resume_command: str | None
    upload_paths: list[str]
    required_commands: list[str]
    expected_outputs: list[str]
    environment_probes: list[str]

    @classmethod
    def from_path(cls, path: Path) -> "JobSpec":
        raw = load_json(path)
        run_id = safe_run_id(str(raw.get("run_id", "")))
        command = validate_command(str(raw.get("command", "")))
        resume_raw = raw.get("resume_command")
        resume_command = validate_command(str(resume_raw)) if resume_raw else None
        upload_paths = raw.get("upload_paths", ["job.json", "scripts", "configs"])
        required_commands = raw.get("required_commands", ["sh"])
        expected_outputs = raw.get("expected_outputs", [])
        environment_probes = raw.get("environment_probes", [])
        for name, value in {
            "upload_paths": upload_paths,
            "required_commands": required_commands,
            "expected_outputs": expected_outputs,
            "environment_probes": environment_probes,
        }.items():
            if not isinstance(value, list) or not all(isinstance(x, str) for x in value):
                raise OCNError(f"{name} must be a JSON string array")
        upload_paths = [safe_relative(x) for x in upload_paths]
        expected_outputs = [safe_relative(x) for x in expected_outputs]
        if not all(re.fullmatch(r"[A-Za-z0-9._+:-]+", cmd) for cmd in required_commands):
            raise OCNError("required_commands contains an unsafe command name")
        for probe in environment_probes:
            validate_command(probe)
        return cls(path, raw, run_id, command, resume_command, upload_paths, required_commands, expected_outputs, environment_probes)


class Remote:
    def __init__(self, config: ServerConfig):
        self.config = config
        if shutil.which("ssh") is None:
            raise OCNError("local OpenSSH client 'ssh' was not found in PATH")
        if shutil.which("scp") is None:
            raise OCNError("local OpenSSH client 'scp' was not found in PATH")

    def ssh(self, command: str, *, input_text: str | None = None, timeout: int = 60, check: bool = True) -> subprocess.CompletedProcess[str]:
        args = ["ssh", *self.config.ssh_options, self.config.host, command]
        proc = subprocess.run(
            args,
            input=input_text,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
            encoding="utf-8",
            errors="replace",
        )
        if check and proc.returncode != 0:
            raise OCNError(f"SSH command failed ({proc.returncode}): {trim_utf8(proc.stderr or proc.stdout, 8192)}")
        return proc

    def scp_to(self, local: Path, remote_path: str, *, timeout: int = 300) -> None:
        args = ["scp", *self.config.ssh_options, str(local), f"{self.config.host}:{remote_path}"]
        proc = subprocess.run(args, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout, encoding="utf-8", errors="replace")
        if proc.returncode != 0:
            raise OCNError(f"SCP upload failed ({proc.returncode}): {trim_utf8(proc.stderr or proc.stdout, 8192)}")


def remote_job_dir(config: ServerConfig, run_id: str) -> str:
    return f"{config.remote_root}/jobs/{safe_run_id(run_id)}"


def parse_kv_lines(text: str) -> dict[str, str]:
    result: dict[str, str] = {}
    for line in text.splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            result[key.strip()] = value.strip()
    return result


def preflight_data(config: ServerConfig, job: JobSpec | None = None) -> dict[str, Any]:
    remote = Remote(config)
    required = ["sh", "tar", "nohup", "date", "tail", "wc", "df", "du", "find", "mkdir", "mv", "cp", "cat", "kill"]
    if job:
        required.extend(job.required_commands)
    required = sorted(set(required))
    checks = {
        "ssh_key_auth": False,
        "remote_os_posix": False,
        "remote_root_exists": False,
        "remote_root_writable": False,
        "free_space_ok": False,
        "required_commands_ok": False,
        "environment_probes_ok": True,
    }
    cmd_checks = " ".join(shlex.quote(x) for x in required)
    root = shlex.quote(config.remote_root)
    script = textwrap.dedent(f"""
        set -u
        printf 'user=%s\\n' "$(id -un 2>/dev/null || whoami)"
        printf 'os=%s\\n' "$(uname -s 2>/dev/null || printf unknown)"
        if [ -d {root} ]; then printf 'root_exists=1\\n'; else printf 'root_exists=0\\n'; fi
        if [ -d {root} ] && [ -w {root} ]; then printf 'root_writable=1\\n'; else printf 'root_writable=0\\n'; fi
        free_kb=$(df -Pk {root} 2>/dev/null | awk 'NR==2 {{print $4}}')
        printf 'free_kb=%s\\n' "${{free_kb:-0}}"
        missing=''
        for c in {cmd_checks}; do command -v "$c" >/dev/null 2>&1 || missing="$missing $c"; done
        printf 'missing_commands=%s\\n' "$missing"
    """).strip()
    proc = remote.ssh(script, timeout=30, check=False)
    if proc.returncode != 0:
        return {
            "ok": False,
            "capability": "preflight",
            "host": config.host,
            "checked_at": utc_now(),
            "checks": checks,
            "error": trim_utf8(proc.stderr or proc.stdout, 8192),
        }
    checks["ssh_key_auth"] = True
    values = parse_kv_lines(proc.stdout)
    checks["remote_os_posix"] = values.get("os", "").lower() not in {"", "unknown", "windows_nt"}
    checks["remote_root_exists"] = values.get("root_exists") == "1"
    checks["remote_root_writable"] = values.get("root_writable") == "1"
    free_kb = int(values.get("free_kb", "0") or 0)
    free_gb = round(free_kb / 1024 / 1024, 2)
    checks["free_space_ok"] = free_gb >= config.min_free_gb
    missing = values.get("missing_commands", "").split()
    checks["required_commands_ok"] = not missing
    probe_results: list[dict[str, Any]] = []
    if job:
        for probe in job.environment_probes:
            probe_proc = remote.ssh(f"sh -lc {shlex.quote(probe)}", timeout=30, check=False)
            probe_results.append({
                "command": probe,
                "returncode": probe_proc.returncode,
                "stdout": trim_utf8(probe_proc.stdout.strip(), 2048),
                "stderr": trim_utf8(probe_proc.stderr.strip(), 2048),
            })
        checks["environment_probes_ok"] = all(x["returncode"] == 0 for x in probe_results)
    ok = all(checks.values())
    return {
        "ok": ok,
        "capability": "preflight",
        "host": config.host,
        "remote_user": values.get("user"),
        "remote_os": values.get("os"),
        "remote_root": config.remote_root,
        "free_gb": free_gb,
        "min_free_gb": config.min_free_gb,
        "missing_commands": missing,
        "environment_probes": probe_results,
        "checks": checks,
        "checked_at": utc_now(),
        "remediation": None if ok else "Create and grant write access to remote_root, install missing POSIX utilities, or fix SSH key authentication.",
    }


def generate_runner(run_id: str, command: str, attempt: int, heartbeat_seconds: int = 30) -> str:
    safe_run_id(run_id)
    command = validate_command(command)
    command_q = shlex.quote(command)
    return textwrap.dedent(f"""\
        #!/bin/sh
        set -u
        RUN_ID={shlex.quote(run_id)}
        ATTEMPT={attempt}
        JOB_DIR=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
        STATUS_DIR="$JOB_DIR/status"
        LOG_DIR="$JOB_DIR/logs"
        mkdir -p "$STATUS_DIR" "$LOG_DIR" "$JOB_DIR/work" "$JOB_DIR/outputs" "$JOB_DIR/checkpoints"
        OUT="$LOG_DIR/stdout.attempt${{ATTEMPT}}.log"
        ERR="$LOG_DIR/stderr.attempt${{ATTEMPT}}.log"
        HEARTBEAT="$STATUS_DIR/heartbeat.txt"
        RUNNER_PID=$$
        started_at=$(date -u +%Y-%m-%dT%H:%M:%SZ)
        write_status() {{
          state=$1
          code=$2
          updated=$(date -u +%Y-%m-%dT%H:%M:%SZ)
          tmp="$STATUS_DIR/status.json.tmp.$$"
          cat > "$tmp" <<EOF
        {{"run_id":"$RUN_ID","state":"$state","attempt":$ATTEMPT,"pid":$RUNNER_PID,"exit_code":$code,"started_at":"$started_at","updated_at":"$updated","stdout":"logs/stdout.attempt${{ATTEMPT}}.log","stderr":"logs/stderr.attempt${{ATTEMPT}}.log"}}
        EOF
          mv "$tmp" "$STATUS_DIR/status.json"
        }}
        write_status running null
        (
          while kill -0 "$RUNNER_PID" 2>/dev/null; do
            date -u +%Y-%m-%dT%H:%M:%SZ > "$HEARTBEAT"
            sleep {heartbeat_seconds}
          done
        ) >/dev/null 2>&1 < /dev/null &
        HEARTBEAT_PID=$!
        cleanup() {{
          kill "$HEARTBEAT_PID" 2>/dev/null || true
          wait "$HEARTBEAT_PID" 2>/dev/null || true
        }}
        trap cleanup EXIT INT TERM
        cd "$JOB_DIR" || exit 97
        COMMAND={command_q}
        sh -lc "$COMMAND" >"$OUT" 2>"$ERR"
        rc=$?
        if [ "$rc" -eq 0 ]; then state=done; else state=failed; fi
        write_status "$state" "$rc"
        exit "$rc"
    """)


def iter_upload_files(job_dir: Path, upload_paths: Iterable[str]) -> list[Path]:
    files: list[Path] = []
    blocked_top = {"logs", "outputs", "work", "status", "checkpoints", ".git", ".ocn", "__pycache__"}
    for rel in upload_paths:
        rel_parts = PurePosixPath(rel).parts
        if rel_parts and rel_parts[0] in blocked_top:
            raise OCNError(f"runtime/output path cannot be uploaded: {rel}")
        source = job_dir / Path(rel)
        if not source.exists():
            raise OCNError(f"upload path does not exist: {source}")
        if source.is_symlink():
            raise OCNError(f"symlinks are not accepted in upload paths: {source}")
        if source.is_file():
            files.append(source)
            continue
        for path in sorted(source.rglob("*")):
            relative = path.relative_to(job_dir)
            if relative.parts and relative.parts[0] in blocked_top:
                continue
            if path.is_symlink():
                raise OCNError(f"symlinks are not accepted in job archives: {path}")
            if path.is_file():
                files.append(path)
    unique = sorted(set(files), key=lambda p: str(p.relative_to(job_dir)))
    return unique


def build_job_archive(job_dir: Path, job: JobSpec, config: ServerConfig, attempt: int = 1, command: str | None = None) -> tuple[Path, list[dict[str, Any]], tempfile.TemporaryDirectory[str]]:
    files = iter_upload_files(job_dir, job.upload_paths)
    max_bytes = config.max_upload_mb * 1024 * 1024
    total = sum(p.stat().st_size for p in files)
    if total > max_bytes:
        raise OCNError(f"job upload is {total} bytes, exceeding max_upload_mb={config.max_upload_mb}")
    temp = tempfile.TemporaryDirectory(prefix="ocn-")
    archive = Path(temp.name) / f"{job.run_id}.tar.gz"
    manifest: list[dict[str, Any]] = []
    with tarfile.open(archive, "w:gz") as tf:
        for path in files:
            rel = path.relative_to(job_dir).as_posix()
            tf.add(path, arcname=rel, recursive=False)
            manifest.append({"path": rel, "bytes": path.stat().st_size, "sha256": sha256_file(path)})
        runner = generate_runner(job.run_id, command or job.command, attempt).encode("utf-8")
        info = tarfile.TarInfo(name=f".ocn/runner.attempt{attempt}.sh")
        info.size = len(runner)
        info.mode = 0o700
        info.mtime = int(time.time())
        tf.addfile(info, io.BytesIO(runner))
        manifest_bytes = json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")
        mi = tarfile.TarInfo(name=".ocn/upload_manifest.json")
        mi.size = len(manifest_bytes)
        mi.mode = 0o600
        mi.mtime = int(time.time())
        tf.addfile(mi, io.BytesIO(manifest_bytes))
    return archive, manifest, temp


def command_preflight(args: argparse.Namespace, config: ServerConfig) -> None:
    job = JobSpec.from_path(Path(args.job).resolve()) if args.job else None
    data = preflight_data(config, job)
    emit(data, 0 if data["ok"] else 2)


def command_submit(args: argparse.Namespace, config: ServerConfig) -> None:
    job_dir = Path(args.job_dir).resolve()
    job = JobSpec.from_path(job_dir / "job.json")
    preflight = preflight_data(config, job)
    if not preflight["ok"]:
        emit({"ok": False, "capability": "submit", "stage": "preflight", "preflight": preflight}, 2)
    remote = Remote(config)
    rjob = remote_job_dir(config, job.run_id)
    exists = remote.ssh(f"test -e {shlex.quote(rjob)}", check=False).returncode == 0
    if exists:
        raise OCNError(f"remote run_id already exists and will not be overwritten: {job.run_id}")
    archive, manifest, temp = build_job_archive(job_dir, job, config)
    try:
        plan = {
            "ok": True,
            "capability": "submit",
            "mode": "execute" if args.execute else "preview",
            "run_id": job.run_id,
            "host": config.host,
            "remote_job_dir": rjob,
            "command": job.command,
            "archive_bytes": archive.stat().st_size,
            "file_count": len(manifest),
            "files": manifest,
            "requires_execute_flag": not args.execute,
        }
        if not args.execute:
            emit(plan)
        incoming = f"{config.remote_root}/incoming/{job.run_id}.{stamp()}.tar.gz"
        remote.ssh(f"mkdir -p {shlex.quote(config.remote_root + '/incoming')} {shlex.quote(config.remote_root + '/jobs')}")
        remote.scp_to(archive, incoming)
        runner = f"{rjob}/.ocn/runner.attempt1.sh"
        staging = f"{config.remote_root}/incoming/.stage-{job.run_id}-{uuid.uuid4().hex}"
        launch = textwrap.dedent(f"""
            set -eu
            test ! -e {shlex.quote(rjob)}
            test ! -e {shlex.quote(staging)}
            mkdir -p {shlex.quote(staging)}
            tar -xzf {shlex.quote(incoming)} -C {shlex.quote(staging)}
            mkdir -p {shlex.quote(staging + '/.ocn/uploads')}
            mv {shlex.quote(incoming)} {shlex.quote(staging + '/.ocn/uploads/initial.tar.gz')}
            test ! -e {shlex.quote(rjob)}
            mv {shlex.quote(staging)} {shlex.quote(rjob)}
            chmod u+x {shlex.quote(runner)}
            nohup sh {shlex.quote(runner)} > {shlex.quote(rjob + '/.ocn/launcher.attempt1.log')} 2>&1 < /dev/null &
            printf '%s\\n' "$!"
        """).strip()
        proc = remote.ssh(launch)
        plan["launcher_pid"] = proc.stdout.strip().splitlines()[-1] if proc.stdout.strip() else None
        plan["submitted_at"] = utc_now()
        plan["requires_execute_flag"] = False
        emit(plan)
    finally:
        temp.cleanup()


def fetch_status(config: ServerConfig, run_id: str, tail_lines: int | None = None, log_bytes: int | None = None) -> dict[str, Any]:
    remote = Remote(config)
    run_id = safe_run_id(run_id)
    rjob = remote_job_dir(config, run_id)
    lines = max(1, min(config.max_status_tail_lines, tail_lines or config.max_status_tail_lines))
    max_bytes = max(1024, min(config.max_debug_log_bytes, log_bytes or config.max_status_log_bytes))
    marker = f"__OCN_{uuid.uuid4().hex}__"
    qjob = shlex.quote(rjob)
    script = textwrap.dedent(f"""
        set -u
        printf '{marker}STATUS\\n'
        if [ -f {qjob}/status/status.json ]; then cat {qjob}/status/status.json; else printf '{{"run_id":"{run_id}","state":"missing"}}'; fi
        printf '\\n{marker}ALIVE\\n'
        pid=$(sed -n 's/.*"pid":\\([0-9][0-9]*\\).*/\\1/p' {qjob}/status/status.json 2>/dev/null | head -n1)
        state=$(sed -n 's/.*"state":"\\([^"]*\\)".*/\\1/p' {qjob}/status/status.json 2>/dev/null | head -n1)
        if [ "$state" = "running" ] && [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then printf '1'; else printf '0'; fi
        printf '\\n{marker}DISK\\n'
        df -Pk {shlex.quote(config.remote_root)} 2>/dev/null | awk 'NR==2 {{printf "%s\\t%s\\t%s\\t%s\\n",$2,$3,$4,$5}}'
        printf '{marker}OUTPUTS\\n'
        if [ -d {qjob}/outputs ]; then
          count=$(find {qjob}/outputs -type f 2>/dev/null | wc -l | tr -d ' ')
          kb=$(du -sk {qjob}/outputs 2>/dev/null | awk '{{print $1}}')
          printf '%s\\t%s\\n' "${{count:-0}}" "${{kb:-0}}"
        else printf '0\\t0\\n'; fi
        stdout_rel=$(sed -n 's/.*"stdout":"\\([^"]*\\)".*/\\1/p' {qjob}/status/status.json 2>/dev/null | head -n1)
        stderr_rel=$(sed -n 's/.*"stderr":"\\([^"]*\\)".*/\\1/p' {qjob}/status/status.json 2>/dev/null | head -n1)
        printf '{marker}STDOUT\\n'
        if [ -n "$stdout_rel" ] && [ -f {qjob}/"$stdout_rel" ]; then tail -n {lines} {qjob}/"$stdout_rel" | tail -c {max_bytes}; fi
        printf '\\n{marker}STDERR\\n'
        if [ -n "$stderr_rel" ] && [ -f {qjob}/"$stderr_rel" ]; then tail -n {lines} {qjob}/"$stderr_rel" | tail -c {max_bytes}; fi
        printf '\\n{marker}HEARTBEAT\\n'
        if [ -f {qjob}/status/heartbeat.txt ]; then cat {qjob}/status/heartbeat.txt; fi
    """).strip()
    proc = remote.ssh(script, check=False, timeout=45)
    if proc.returncode != 0:
        return {"ok": False, "capability": "status", "run_id": run_id, "error": trim_utf8(proc.stderr or proc.stdout, 8192)}
    sections: dict[str, str] = {}
    parts = proc.stdout.split(marker)
    for part in parts[1:]:
        key, _, value = part.partition("\n")
        sections[key.strip()] = value.rstrip("\n")
    try:
        status_obj = json.loads(sections.get("STATUS", "{}"))
    except json.JSONDecodeError:
        status_obj = {"run_id": run_id, "state": "invalid-status-json"}
    disk_parts = sections.get("DISK", "").split("\t")
    out_parts = sections.get("OUTPUTS", "").split("\t")
    data = {
        "ok": True,
        "capability": "status",
        "host": config.host,
        "run_id": run_id,
        "status": status_obj,
        "process_alive": sections.get("ALIVE", "0").strip() == "1",
        "heartbeat": sections.get("HEARTBEAT", "").strip() or None,
        "disk": {
            "total_kb": int(disk_parts[0]) if len(disk_parts) > 0 and disk_parts[0].isdigit() else None,
            "used_kb": int(disk_parts[1]) if len(disk_parts) > 1 and disk_parts[1].isdigit() else None,
            "available_kb": int(disk_parts[2]) if len(disk_parts) > 2 and disk_parts[2].isdigit() else None,
            "use_percent": disk_parts[3] if len(disk_parts) > 3 else None,
        },
        "outputs": {
            "file_count": int(out_parts[0]) if len(out_parts) > 0 and out_parts[0].isdigit() else 0,
            "size_kb": int(out_parts[1]) if len(out_parts) > 1 and out_parts[1].isdigit() else 0,
        },
        "stdout_tail": trim_utf8(sections.get("STDOUT", ""), max_bytes),
        "stderr_tail": trim_utf8(sections.get("STDERR", ""), max_bytes),
        "checked_at": utc_now(),
    }
    return data


def command_status(args: argparse.Namespace, config: ServerConfig) -> None:
    data = fetch_status(config, args.run_id, args.tail_lines)
    emit(data, 0 if data.get("ok") else 2)


def remote_diagnostics(config: ServerConfig, run_id: str, status: dict[str, Any]) -> dict[str, str]:
    remote = Remote(config)
    rjob = remote_job_dir(config, run_id)
    qjob = shlex.quote(rjob)
    pid = status.get("status", {}).get("pid")
    max_files = config.max_manifest_files
    script = textwrap.dedent(f"""
        set -u
        printf '=== system ===\\n'
        uname -a 2>/dev/null || true
        id 2>/dev/null || true
        printf 'shell=%s\\n' "${{SHELL:-unknown}}"
        printf '\\n=== disk ===\\n'
        df -h {shlex.quote(config.remote_root)} 2>/dev/null || true
        printf '\\n=== memory ===\\n'
        if command -v free >/dev/null 2>&1; then free -h; else vmstat -s 2>/dev/null | head -n 20 || true; fi
        printf '\\n=== process ===\\n'
        if [ -n {shlex.quote(str(pid or ''))} ]; then ps -p {shlex.quote(str(pid or ''))} -o pid=,ppid=,stat=,etime=,%cpu=,%mem=,cmd= 2>/dev/null || true; fi
        printf '\\n=== file-manifest ===\\n'
        if [ -d {qjob} ]; then
          find {qjob} -maxdepth 3 -type f -printf '%P\\t%s\\t%TY-%Tm-%TdT%TH:%TM:%TSZ\\n' 2>/dev/null | head -n {max_files}
        fi
        printf '\\n=== expected-outputs ===\\n'
        if [ -f {qjob}/job.json ]; then cat {qjob}/job.json; fi
    """).strip()
    proc = remote.ssh(script, check=False, timeout=60)
    return {"stdout": trim_utf8(proc.stdout, 262144), "stderr": trim_utf8(proc.stderr, 32768), "returncode": str(proc.returncode)}


def command_debug_bundle(args: argparse.Namespace, config: ServerConfig) -> None:
    run_id = safe_run_id(args.run_id)
    status = fetch_status(config, run_id, tail_lines=200, log_bytes=config.max_debug_log_bytes)
    if not status.get("ok"):
        emit(status, 2)
    diagnostics = remote_diagnostics(config, run_id, status)
    output_root = Path(args.output).resolve() if args.output else Path.cwd() / "debug-bundles"
    bundle_dir = output_root / f"{run_id}-{stamp()}"
    bundle_dir.mkdir(parents=True, exist_ok=False)
    (bundle_dir / "summary.json").write_text(json.dumps(redact(status), ensure_ascii=False, indent=2), encoding="utf-8")
    (bundle_dir / "stdout.tail.log").write_text(status.get("stdout_tail", ""), encoding="utf-8")
    (bundle_dir / "stderr.tail.log").write_text(status.get("stderr_tail", ""), encoding="utf-8")
    diag_text = diagnostics["stdout"]
    job_start = diag_text.find("=== expected-outputs ===")
    job_text = ""
    if job_start >= 0:
        job_text = diag_text[job_start + len("=== expected-outputs ==="):].strip()
        diag_text = diag_text[:job_start].rstrip()
    (bundle_dir / "remote-diagnostics.txt").write_text(diag_text, encoding="utf-8")
    if diagnostics["stderr"]:
        (bundle_dir / "diagnostic-stderr.log").write_text(diagnostics["stderr"], encoding="utf-8")
    if job_text:
        try:
            job_obj = json.loads(job_text)
            (bundle_dir / "job.redacted.json").write_text(json.dumps(redact(job_obj), ensure_ascii=False, indent=2), encoding="utf-8")
        except json.JSONDecodeError:
            (bundle_dir / "job.unparsed.txt").write_text(trim_utf8(job_text, 32768), encoding="utf-8")
    zip_path = bundle_dir.with_suffix(".zip")
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(bundle_dir.rglob("*")):
            if path.is_file():
                zf.write(path, arcname=path.relative_to(bundle_dir.parent))
    emit({
        "ok": True,
        "capability": "debug-bundle",
        "run_id": run_id,
        "bundle_directory": str(bundle_dir),
        "bundle_zip": str(zip_path),
        "zip_bytes": zip_path.stat().st_size,
        "sha256": sha256_file(zip_path),
        "model_read_order": ["summary.json", "stderr.tail.log", "remote-diagnostics.txt", "stdout.tail.log"],
        "created_at": utc_now(),
    })


def parse_patch_mapping(value: str) -> tuple[Path, str]:
    if "::" not in value:
        raise OCNError("patch mapping must use LOCAL_PATH::REMOTE_RELATIVE_PATH")
    local_raw, remote_raw = value.rsplit("::", 1)
    local = Path(local_raw).expanduser().resolve()
    if not local.is_file():
        raise OCNError(f"local patch file not found: {local}")
    return local, safe_relative(remote_raw)


def patch_path_allowed(config: ServerConfig, rel: str) -> bool:
    for prefix in config.patch_allowed_prefixes:
        if prefix.endswith("/") and rel.startswith(prefix):
            return True
        if rel == prefix:
            return True
    return False


def command_patch(args: argparse.Namespace, config: ServerConfig) -> None:
    run_id = safe_run_id(args.run_id)
    mappings = [parse_patch_mapping(v) for v in args.file]
    if not mappings:
        raise OCNError("at least one --file mapping is required")
    remote_targets = [rel for _, rel in mappings]
    if len(remote_targets) != len(set(remote_targets)):
        raise OCNError("duplicate remote patch target")
    max_bytes = config.max_patch_mb * 1024 * 1024
    for local, rel in mappings:
        if not patch_path_allowed(config, rel):
            raise OCNError(f"patch target is outside allowed prefixes: {rel}")
        if local.stat().st_size > max_bytes:
            raise OCNError(f"patch file exceeds max_patch_mb={config.max_patch_mb}: {local}")
    remote = Remote(config)
    rjob = remote_job_dir(config, run_id)
    if remote.ssh(f"test -d {shlex.quote(rjob)}", check=False).returncode != 0:
        raise OCNError(f"remote run_id does not exist: {run_id}")
    status = fetch_status(config, run_id, tail_lines=1)
    if status.get("process_alive"):
        raise OCNError("refusing to patch while the job process is alive")
    items: list[dict[str, Any]] = []
    for local, rel in mappings:
        target = f"{rjob}/{rel}"
        metadata_cmd = f"if [ -f {shlex.quote(target)} ]; then printf 'exists=1\\nbytes='; wc -c < {shlex.quote(target)}; if command -v sha256sum >/dev/null 2>&1; then printf 'sha256='; sha256sum {shlex.quote(target)} | awk '{{print $1}}'; fi; else printf 'exists=0\\n'; fi"
        metadata = parse_kv_lines(remote.ssh(metadata_cmd, check=False).stdout)
        items.append({
            "local": str(local),
            "remote_relative": rel,
            "local_bytes": local.stat().st_size,
            "local_sha256": sha256_file(local),
            "remote_exists": metadata.get("exists") == "1",
            "remote_bytes": int(metadata["bytes"]) if metadata.get("bytes", "").isdigit() else None,
            "remote_sha256": metadata.get("sha256"),
        })
    result: dict[str, Any] = {
        "ok": True,
        "capability": "patch",
        "mode": "execute" if args.execute else "preview",
        "run_id": run_id,
        "host": config.host,
        "items": items,
        "backup_root": f"{rjob}/.ocn/backups/<timestamp>/",
        "requires_execute_flag": not args.execute,
    }
    if not args.execute:
        emit(result)
    batch_stamp = stamp()
    applied = []
    for local, rel in mappings:
        target = f"{rjob}/{rel}"
        staging = f"{rjob}/.ocn/staging/{batch_stamp}/{rel}"
        backup = f"{rjob}/.ocn/backups/{batch_stamp}/{rel}"
        remote.ssh(f"mkdir -p {shlex.quote(str(PurePosixPath(staging).parent))} {shlex.quote(str(PurePosixPath(backup).parent))}")
        remote.scp_to(local, staging)
        shell = textwrap.dedent(f"""
            set -eu
            if [ -f {shlex.quote(target)} ]; then cp -p {shlex.quote(target)} {shlex.quote(backup)}; fi
            mkdir -p {shlex.quote(str(PurePosixPath(target).parent))}
            mv {shlex.quote(staging)} {shlex.quote(target)}
            case {shlex.quote(rel)} in *.sh) chmod u+x {shlex.quote(target)} ;; esac
        """).strip()
        remote.ssh(shell)
        applied.append({"remote_relative": rel, "backup": backup if next(x for x in items if x["remote_relative"] == rel)["remote_exists"] else None})
    result["applied"] = applied
    result["requires_execute_flag"] = False
    result["applied_at"] = utc_now()
    emit(result)


def fetch_remote_job(config: ServerConfig, run_id: str) -> JobSpec:
    remote = Remote(config)
    rjob = remote_job_dir(config, run_id)
    proc = remote.ssh(f"cat {shlex.quote(rjob + '/job.json')}")
    temp = tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".json", delete=False)
    try:
        temp.write(proc.stdout)
        temp.close()
        return JobSpec.from_path(Path(temp.name))
    finally:
        try:
            os.unlink(temp.name)
        except OSError:
            pass


def command_resume(args: argparse.Namespace, config: ServerConfig) -> None:
    run_id = safe_run_id(args.run_id)
    job = JobSpec.from_path(Path(args.job).resolve()) if args.job else fetch_remote_job(config, run_id)
    if job.run_id != run_id:
        raise OCNError("job.json run_id does not match --run-id")
    if not job.resume_command:
        raise OCNError("job.json does not define resume_command")
    status = fetch_status(config, run_id, tail_lines=20)
    if not status.get("ok"):
        emit(status, 2)
    if status.get("process_alive"):
        raise OCNError("refusing to resume while the previous process is alive")
    previous_attempt = int(status.get("status", {}).get("attempt") or 0)
    attempt = previous_attempt + 1
    runner_text = generate_runner(run_id, job.resume_command, attempt)
    rjob = remote_job_dir(config, run_id)
    runner = f"{rjob}/.ocn/runner.attempt{attempt}.sh"
    result: dict[str, Any] = {
        "ok": True,
        "capability": "resume",
        "mode": "execute" if args.execute else "preview",
        "run_id": run_id,
        "previous_state": status.get("status", {}).get("state"),
        "previous_attempt": previous_attempt,
        "next_attempt": attempt,
        "resume_command": job.resume_command,
        "runner": runner,
        "requires_execute_flag": not args.execute,
    }
    if not args.execute:
        emit(result)
    remote = Remote(config)
    remote.ssh(f"cat > {shlex.quote(runner)} && chmod u+x {shlex.quote(runner)}", input_text=runner_text)
    launch = f"nohup sh {shlex.quote(runner)} > {shlex.quote(rjob + f'/.ocn/launcher.attempt{attempt}.log')} 2>&1 < /dev/null & printf '%s\\n' \"$!\""
    proc = remote.ssh(launch)
    result["launcher_pid"] = proc.stdout.strip().splitlines()[-1] if proc.stdout.strip() else None
    result["requires_execute_flag"] = False
    result["resumed_at"] = utc_now()
    emit(result)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", action="version", version=f"%(prog)s {VERSION}")
    parser.add_argument(
        "--server-config",
        default=os.environ.get("OCN_SERVER_CONFIG", "server.json"),
        help="Path to server JSON config; defaults to OCN_SERVER_CONFIG or ./server.json",
    )
    sub = parser.add_subparsers(dest="capability", required=True)

    p = sub.add_parser("preflight", help="Read-only connectivity, capacity, and dependency checks")
    p.add_argument("--job", help="Optional path to job.json for job-specific checks")

    p = sub.add_parser("submit", help="Preview or submit a new isolated job")
    p.add_argument("--job-dir", required=True, help="Local job directory containing job.json")
    p.add_argument("--execute", action="store_true", help="Apply the previewed submission")

    p = sub.add_parser("status", help="Return a bounded structured status and log tail")
    p.add_argument("--run-id", required=True)
    p.add_argument("--tail-lines", type=int, help="Requested tail lines, capped by server config")

    p = sub.add_parser("debug-bundle", help="Create a bounded local diagnostic bundle for a failed job")
    p.add_argument("--run-id", required=True)
    p.add_argument("--output", help="Local parent directory for the bundle")

    p = sub.add_parser("patch", help="Preview or atomically upload approved job script/config patches with backup")
    p.add_argument("--run-id", required=True)
    p.add_argument("--file", action="append", required=True, help="LOCAL_PATH::REMOTE_RELATIVE_PATH; repeat as needed")
    p.add_argument("--execute", action="store_true", help="Apply the previewed patch")

    p = sub.add_parser("resume", help="Preview or resume a stopped job using resume_command")
    p.add_argument("--run-id", required=True)
    p.add_argument("--job", help="Optional local job.json; otherwise read remote job.json")
    p.add_argument("--execute", action="store_true", help="Apply the previewed resume")
    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    try:
        config = ServerConfig.from_path(Path(args.server_config).expanduser().resolve())
        dispatch = {
            "preflight": command_preflight,
            "submit": command_submit,
            "status": command_status,
            "debug-bundle": command_debug_bundle,
            "patch": command_patch,
            "resume": command_resume,
        }
        dispatch[args.capability](args, config)
    except OCNError as exc:
        emit({"ok": False, "capability": getattr(args, "capability", None), "error": str(exc), "at": utc_now()}, 2)
    except subprocess.TimeoutExpired as exc:
        emit({"ok": False, "capability": getattr(args, "capability", None), "error": f"operation timed out: {exc}", "at": utc_now()}, 3)
    except KeyboardInterrupt:
        emit({"ok": False, "capability": getattr(args, "capability", None), "error": "interrupted", "at": utc_now()}, 130)


if __name__ == "__main__":
    main()
