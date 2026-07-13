# Contributing

Contributions should preserve the core boundary: exactly six public capabilities and no arbitrary remote-exec interface.

Before proposing a change:

1. Keep the remote host free of Codex and internet requirements.
2. Keep runtime dependencies limited to Python standard library plus local OpenSSH.
3. Preserve preview-before-execute for state-changing operations.
4. Keep status and debug output bounded.
5. Add or update unit tests.
6. Update both English and Chinese documentation when behavior changes.

Run the validation commands documented in the repository before opening a pull request.
