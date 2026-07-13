import importlib.util
import json
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "plugins" / "offline-compute-node" / "skills" / "offline-compute-node" / "scripts" / "offline_compute_node.py"
spec = importlib.util.spec_from_file_location("offline_compute_node", SCRIPT)
ocn = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = ocn
assert spec.loader is not None
spec.loader.exec_module(ocn)


class ValidationTests(unittest.TestCase):
    def test_run_id(self):
        self.assertEqual(ocn.safe_run_id("analysis-001"), "analysis-001")
        for bad in ("", "../x", "x/y", "..", "a..b", " space"):
            with self.assertRaises(ocn.OCNError):
                ocn.safe_run_id(bad)

    def test_relative_path(self):
        self.assertEqual(ocn.safe_relative("scripts/run.sh"), "scripts/run.sh")
        self.assertEqual(ocn.safe_relative(r"configs\main.json"), "configs/main.json")
        for bad in ("/etc/passwd", "../x", "scripts/../x", ""):
            with self.assertRaises(ocn.OCNError):
                ocn.safe_relative(bad)

    def test_command_blocking(self):
        self.assertEqual(ocn.validate_command("bash scripts/run.sh"), "bash scripts/run.sh")
        for bad in ("sudo bash run.sh", "rm -rf outputs", "bash x; reboot", "chmod -R 777 ."):
            with self.assertRaises(ocn.OCNError):
                ocn.validate_command(bad)

    def test_utf8_trim(self):
        source = "甲" * 100
        trimmed = ocn.trim_utf8(source, 40)
        self.assertLessEqual(len(trimmed.encode("utf-8")), 40)
        self.assertIn("trimmed", trimmed)

    def test_redaction(self):
        value = {"api_key": "abc", "nested": {"password": "x", "safe": 1}}
        redacted = ocn.redact(value)
        self.assertEqual(redacted["api_key"], "<redacted>")
        self.assertEqual(redacted["nested"]["password"], "<redacted>")
        self.assertEqual(redacted["nested"]["safe"], 1)

    def test_patch_mapping_windows_path(self):
        with tempfile.TemporaryDirectory() as td:
            local = Path(td) / "run.sh"
            local.write_text("echo ok\n", encoding="utf-8")
            parsed, remote = ocn.parse_patch_mapping(f"{local}::scripts/run.sh")
            self.assertEqual(parsed, local.resolve())
            self.assertEqual(remote, "scripts/run.sh")

    def test_runtime_path_upload_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "outputs").mkdir()
            (root / "outputs" / "x.txt").write_text("x", encoding="utf-8")
            with self.assertRaises(ocn.OCNError):
                ocn.iter_upload_files(root, ["outputs/x.txt"])



class ArchiveTests(unittest.TestCase):
    def test_generated_runner_completes_and_writes_status(self):
        import subprocess
        with tempfile.TemporaryDirectory() as td:
            job = Path(td) / "job"
            (job / ".ocn").mkdir(parents=True)
            (job / "scripts").mkdir()
            (job / "scripts" / "run.sh").write_text(
                "#!/bin/sh\nset -eu\nmkdir -p outputs\nprintf ok > outputs/result.txt\n",
                encoding="utf-8",
            )
            runner = job / ".ocn" / "runner.attempt1.sh"
            runner.write_text(ocn.generate_runner("runner-test", "sh scripts/run.sh", 1), encoding="utf-8")
            proc = subprocess.run(["sh", str(runner)], capture_output=True, text=True, timeout=10)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            status = json.loads((job / "status" / "status.json").read_text(encoding="utf-8"))
            self.assertEqual(status["state"], "done")
            self.assertEqual(status["exit_code"], 0)
            self.assertEqual((job / "outputs" / "result.txt").read_text(encoding="utf-8"), "ok")

    def test_archive_contains_only_upload_paths_and_runner(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "scripts").mkdir()
            (root / "configs").mkdir()
            (root / "outputs").mkdir()
            (root / "scripts" / "run.sh").write_text("echo ok\n", encoding="utf-8")
            (root / "configs" / "x.json").write_text("{}\n", encoding="utf-8")
            (root / "outputs" / "large.bin").write_bytes(b"x" * 100)
            job_json = {
                "run_id": "archive-test",
                "command": "bash scripts/run.sh",
                "resume_command": "bash scripts/run.sh --resume",
                "upload_paths": ["job.json", "scripts", "configs"],
                "required_commands": ["bash"],
                "expected_outputs": ["outputs/result.json"],
                "environment_probes": [],
            }
            (root / "job.json").write_text(json.dumps(job_json), encoding="utf-8")
            server_json = {
                "host": "unused",
                "remote_root": "/srv/remotejob",
                "max_upload_mb": 1,
            }
            server_path = root / "server.json"
            server_path.write_text(json.dumps(server_json), encoding="utf-8")
            job = ocn.JobSpec.from_path(root / "job.json")
            config = ocn.ServerConfig.from_path(server_path)
            archive, manifest, temp = ocn.build_job_archive(root, job, config)
            try:
                names = set()
                with tarfile.open(archive, "r:gz") as tf:
                    names = set(tf.getnames())
                self.assertIn("job.json", names)
                self.assertIn("scripts/run.sh", names)
                self.assertIn("configs/x.json", names)
                self.assertIn(".ocn/runner.attempt1.sh", names)
                self.assertNotIn("outputs/large.bin", names)
                self.assertTrue(any(x["path"] == "scripts/run.sh" for x in manifest))
            finally:
                temp.cleanup()


if __name__ == "__main__":
    unittest.main()
