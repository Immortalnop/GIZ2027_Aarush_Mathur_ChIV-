# Supply chain

What runs in the container is exactly what was tested, and every dependency is checked.

| Measure | Where | What it guards against |
|---|---|---|
| `uv.lock`: every package, version and file hash | repo | silent upgrades between test and build |
| `requirements.lock`: hashed export used by the Docker build (`pip install --require-hashes`) | `Dockerfile` | a tampered or swapped package file on PyPI or a mirror |
| CI checks both locks are current (`uv lock --check`, diff of the export) | `.github/workflows/tests.yml` | a lock that drifted from `pyproject.toml` |
| `pip-audit` against PyPI/OSV advisories, all extras | CI job `supply-chain`, `make audit` | known vulnerable versions |
| Container scan (Trivy), fails on HIGH/CRITICAL with a fix available, and on secrets baked into the image | CI job `container` | vulnerable OS packages in the base image; a key copied into the image |
| SBOM in CycloneDX: Python dependencies and the whole image | CI artifacts, `make sbom` | not knowing what is deployed (needed for CRA / NIS2-style reporting) |
| Actions pinned to commit SHAs, `permissions: contents: read` | workflow | a moved tag or a compromised action with write access |
| Dependabot weekly (uv, actions, base image) | `.github/dependabot.yml` | falling behind on fixes |
| Container runs as a non-root user (uid 10001) | `Dockerfile` | a compromise getting root in the container |

## Status (20 Dec 2026)

- 66 packages locked; `pip-audit`: **no known vulnerabilities** (runtime and all extras).
- Later the same day the optional `[claude]` extra added `anthropic` 2.23 and `docstring-parser` to `uv.lock`
  (runtime lock `requirements.lock` and the image unchanged); `pip-audit` over all extras re-run: **no known
  vulnerabilities**.
- SBOM: CycloneDX 1.6, 53 runtime components.
- Image built locally with `pip install --require-hashes`; Trivy with the CI settings: **0 fixable
  HIGH/CRITICAL vulnerabilities** (Debian 13.8 base and all Python packages), exit code 0.
- Trivy's secret scanner flags 5 files in `/app/data/variants`: the synthetic keys of the adversarial
  test variants, planted on purpose. Only that folder is skipped; the rest of the image is still
  scanned for secrets.

## Production (designed, see the report)

- Images built once in CI, pushed to Azure Container Registry, **signed** (Notation/cosign)
  and only signed images admitted to Azure Container Apps; the Proxmox VM pulls the same
  digest, never a tag.
- Microsoft Defender for Containers rescans the registry daily, so a new CVE in an image
  that is already deployed is reported without a new build.
- Models: Ollama model files pulled by digest and their SHA-256 recorded next to the SBOM.
