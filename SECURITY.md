# Security

VibeBlend runs arbitrary Python code inside Blender; that is its purpose. The server listens on `127.0.0.1` only, rejects foreign browser origins and accepts an optional token. Permission tiers (`read`, `scene`, `files`) and allowed folders limit what code may change; see [docs/rechte.md](docs/rechte.md). Do not expose the port to a network.

## Reporting a vulnerability

Please do not open a public issue. Use GitHub's private vulnerability reporting instead: the **Security** tab of this repository, then **Report a vulnerability**. Include the version, the steps to reproduce and what an attacker could do.

## Supported versions

Only the latest state of `master` gets security fixes.
