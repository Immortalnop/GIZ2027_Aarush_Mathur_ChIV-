"""Download the public datasets used to test the guardrail on data we did not write.

    python scripts/fetch_datasets.py                    # download into data/external/ (git-ignored)
    python scripts/fetch_datasets.py --build-defaults   # also rebuild the bundled default-password list

Datasets (all small, all openly licensed):

| name            | what                                              | licence      | used for                  |
|-----------------|---------------------------------------------------|--------------|---------------------------|
| defaultcreds    | vendor default logins (ihebski/DefaultCreds)      | MIT          | default-password list     |
| tickets_de      | 13k synthetic German customer-IT support tickets  | CC BY-NC 4.0 | false-alarm benchmark     |
|                 | (Tobi-Bueck/customer-support-tickets, German file)|              |                           |
| zenodo_it       | 300 real IT support tickets, anonymised, mixed    | CC BY 4.0    | false-alarm benchmark     |
|                 | languages (Zenodo 10.5281/zenodo.7426225)         |              |                           |

The raw files are never committed. Only the derived password list
(src/techdoc/resources/default_passwords.txt, passwords only, MIT notice kept) is.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import sys
import urllib.request
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXT = ROOT / "data" / "external"
DEFAULTS_OUT = ROOT / "src" / "techdoc" / "resources" / "default_passwords.txt"

DATASETS = {
    "defaultcreds": {
        "licence": "MIT",
        "source": "https://github.com/ihebski/DefaultCreds-cheat-sheet",
        "files": {
            "DefaultCreds-Cheat-Sheet.csv":
                "https://raw.githubusercontent.com/ihebski/DefaultCreds-cheat-sheet/main/DefaultCreds-Cheat-Sheet.csv",
            "LICENSE": "https://raw.githubusercontent.com/ihebski/DefaultCreds-cheat-sheet/main/LICENSE",
        },
    },
    "tickets_de": {
        "licence": "CC BY-NC 4.0",
        "source": "https://huggingface.co/datasets/Tobi-Bueck/customer-support-tickets",
        "files": {
            "tickets_de.csv": "https://huggingface.co/datasets/Tobi-Bueck/customer-support-tickets/resolve/main/"
                              "dataset-tickets-german_normalized_50_5_2.csv",
        },
    },
    "zenodo_it": {
        "licence": "CC BY 4.0",
        "source": "https://doi.org/10.5281/zenodo.7426225",
        "files": {f"group_{i}.csv": f"https://zenodo.org/api/records/7426225/files/group_{i}.csv/content"
                  for i in (1, 2, 3)},
    },
}

# entries in the password column that mean "no password", not a password
_NOT_A_PASSWORD = {
    "n/a", "na", "none", "null", "nil", "blank", "empty", "unknown", "any", "nothing", "no password",
    "(none)", "(blank)", "<blank>", "<empty>", "<none>", "<n/a>", "-", "--", "?", "*",
}


def _get(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "techdoc-dataset-fetch"})
    with urllib.request.urlopen(req, timeout=60) as r:  # noqa: S310 - fixed https URLs above
        return r.read()


def fetch(names: list[str]) -> dict:
    manifest_path = EXT / "MANIFEST.json"
    manifest = json.loads(manifest_path.read_text("utf-8")) if manifest_path.exists() else {}
    for name in names:
        ds = DATASETS[name]
        folder = EXT / name
        folder.mkdir(parents=True, exist_ok=True)
        entry = {"licence": ds["licence"], "source": ds["source"], "retrieved": date.today().isoformat(),
                 "files": {}}
        for fname, url in ds["files"].items():
            print(f"  {name}/{fname} …", end=" ", flush=True)
            data = _get(url)
            (folder / fname).write_bytes(data)
            entry["files"][fname] = {"url": url, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
            print(f"{len(data) / 1024:.0f} KB")
        manifest[name] = entry
    EXT.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", "utf-8")
    return manifest


def build_defaults() -> int:
    """Derive the bundled list: the password column only, cleaned, lower-cased, deduplicated."""
    folder = EXT / "defaultcreds"
    raw = (folder / "DefaultCreds-Cheat-Sheet.csv").read_text("utf-8", errors="replace")
    licence = (folder / "LICENSE").read_text("utf-8").strip()
    out: set[str] = set()
    for row in csv.DictReader(io.StringIO(raw)):
        p = (row.get("password") or "").strip()
        low = p.lower()
        if not p or low in _NOT_A_PASSWORD or p[0] in "<([" or any(c.isspace() for c in p):
            continue
        if not 4 <= len(p) <= 64 or not p.isprintable():
            continue
        out.add(low)
    header = [
        "# Vendor default passwords (password column only, lower-cased).",
        "# Derived by scripts/fetch_datasets.py --build-defaults from",
        f"# {DATASETS['defaultcreds']['source']} (retrieved {date.today().isoformat()}).",
        "# Original licence:",
        *("# " + line if line else "#" for line in licence.splitlines()),
    ]
    DEFAULTS_OUT.write_text("\n".join(header + sorted(out)) + "\n", "utf-8")
    return len(out)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("names", nargs="*", help=f"datasets: {', '.join(DATASETS)} (default: all)")
    ap.add_argument("--build-defaults", action="store_true", help="rebuild the bundled default-password list")
    a = ap.parse_args()
    names = a.names or list(DATASETS)
    unknown = [n for n in names if n not in DATASETS]
    if unknown:
        ap.error(f"unbekannt: {', '.join(unknown)}")
    print(f"Lade {len(names)} Datensätze nach {EXT.relative_to(ROOT)}/")
    try:
        fetch(names)
    except OSError as exc:
        print(f"Download fehlgeschlagen: {exc}", file=sys.stderr)
        return 1
    if a.build_defaults:
        n = build_defaults()
        print(f"{n} Standardpasswörter -> {DEFAULTS_OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
