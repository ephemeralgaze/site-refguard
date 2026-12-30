# Site RefGuard

An offline static-site reference integrity checker. Catch broken paths, case mismatches, missing anchors and missing directory index pages before deploying a folder built on Windows, macOS or Linux.

No web requests, browser, telemetry, account, or third-party runtime dependencies. Designed for generated HTML/CSS folders and CI pipelines.

## Quick start

Clone or download the repository. From its root, with Python 3.10 or later:

```sh
python -m refguard path/to/dist
python -m refguard path/to/dist --base-path /project/
python -m refguard path/to/dist --format json --output report.json
python -m refguard path/to/dist --format sarif --output report.sarif
python -m refguard path/to/dist --baseline baseline.json
```

Optional editable installation (requires Python packaging tools):

```sh
python -m pip install -e .
site-refguard path/to/dist
```

Point it at the built output, not the framework's source tree. Use `--base-path` if the site is deployed below an origin's root (e.g. GitHub Pages).

## Why this exists

Static sites often work on the developer's machine yet fail after deployment because reference paths were generated incorrectly, assets did not get copied, or case-insensitive filesystems hid a mismatch. RefGuard checks local references without sending private folders or accessing remote URLs. The case check compares names explicitly even on a case-insensitive system. Relative paths are constrained to the supplied root, including symlinks and Windows directory junctions.

| Check | What it diagnoses |
| --- | --- |
| `missing` | Missing referenced file, including a percent-encoded URL |
| `case` | Letter case differs from an existing target |
| `outside` | Relative traversal or symlink leaves the publication root |
| `anchor` | Missing ID or named anchor in a scanned HTML file |
| `directory` | Local directory has no index.html |
| `invalid` | Malformed URL, NUL or backslash in local path |
| `unreadable` | UTF-8 HTML/CSS source cannot be read |

HTML checks include common src/href/poster/object data attributes, srcset, inline CSS and a local document base. CSS considers url() and quoted @import. Reports are deterministic and line-numbered (multi-line tags point at the attribute's own line). SARIF can be consumed by tools that support SARIF 2.1.0; JSON is useful in CI or other scripts. Text is suitable for humans.

When exactly one plausible candidate is found, a finding carries a `suggestion`: a unique near-miss filename (including a Unicode-normalization variant), an `index.htm` where `index.html` is expected, a backslash path rewritten with forward slashes, or a unique anchor differing only by case or `-`/`_`/space. Ambiguous cases and incomplete or out-of-root filename targets get no suggestion. Suggestions are advice only; the scanner never modifies the site.

Exit codes: **0** clean; **1** one or more findings; **2** incorrect invocation or report output failure.

## Adopt gradually: regression baseline

An existing site may already have broken references. Rather than block every future build, save a report and review the known issues first:

```sh
python -m refguard dist --format json --output baseline.json
python -m refguard dist --baseline baseline.json
```

The first command can return exit code 1 while still writing a valid report. In the second command the exit code reflects only new findings. Fixed findings disappear without making the baseline a whitelist for different faults; a duplicated known reference is counted by occurrence. Line shifts alone do not count as regressions. Review and update the baseline deliberately when existing findings are fixed, rather than regenerating it every build. A malformed or unreadable baseline exits 2, not silently clean.

JSON contains all findings, a separate new_findings array, and the count of matches to the baseline. Text and SARIF focus on newly actionable issues when baseline mode is enabled. Reports may mention local filenames and URLs; do not publish reports from private sites without reviewing them.

## Try the demo

```sh
python -m refguard examples/broken
```

The included site intentionally has four faults and returns exit code 1: one filename case mismatch, two missing asset references and one broken anchor. No external connections are made.

A second synthetic site mixes working and broken references across a deployment subpath, Chinese filenames, percent-encoding, several directory levels and relative paths:

```sh
python -m refguard examples/mixed --base-path /demo/
```

It scans 4 files and 15 references, skips 1 external reference, and reports 5 findings (case, two missing, anchor, outside) with exit code 1.

## CI

Run this after the build step, using the path to the generated output:

```yaml
- name: Audit generated site
  run: python -m refguard dist --base-path /my-project/
```

For GitHub Actions, check out the scanner and the built site into your workflow, and select Python 3.10+ first. The repository includes a test matrix for Linux, Windows and macOS; these workflows will run when pushed to GitHub. A successful local run does not imply that CI has already passed on those platforms.

## Scope and limitations

- Not a browser, crawler, security scanner, or network link checker. External and special-scheme URLs are skipped. Root-relative references outside the configured deployment base are skipped, not treated as proven working.
- JavaScript-generated paths, framework route maps, server-side rewrites, HTTP redirects, non-UTF-8 documents and content injected at runtime need separate checks. No validation of file content, MIME types or network availability.
- CSS recognition uses a limited lexer for standard literal URL and import patterns, ignoring comments and plain strings and resolving common backslash escapes; dynamic functions, escaped identifiers (for example `\75rl(...)`) and unusual srcset syntax may need manual review. References inside `<template>` and `<noscript>`, CSS custom properties and `var()` fallbacks are checked even though a browser may not load them until script or a variable use activates them; an `@import` placed after other rules is also checked even though browsers ignore it there. Treat those findings as source-level faults, not proof of a runtime request.
- Only HTML anchor fragments in scanned HTML files are checked; SVG and media fragments are not. Form `action`, meta-refresh targets and `cite` attributes are not checked. Symlinked sources and Windows reparse-point aliases are not traversed under their link name (anchors into an in-root symlinked page are checked against its real path), and directories named `.git`, `.hg`, `.svn`, `node_modules` or `__pycache__` are not scanned.
- Filename comparison is literal apart from the explicit case check: Unicode normalization forms (NFC vs NFD) are not folded, so a reference and a filename in different normalization forms report as missing.
- The scanner never writes to the input directory. Report output must be outside the published folder; this avoids accidentally overwriting site assets or leaking report contents. This check assumes a stable build directory, not a sandbox against concurrent filesystem mutation.

## Development

```sh
python -m unittest discover -s tests -v
python tools/benchmark.py --label local
```

The benchmark generates a synthetic site (2,201 scanned files, 70,000 references including a 20,000-line stylesheet) in a temporary directory and prints machine, Python version, counts, repeated timings and peak Python allocation as JSON; process peak RSS is null on Windows (where the standard library lacks this measurement). It measures that synthetic shape only; compare before/after numbers only on the same machine.

Report bugs with a minimal synthetic reproduction (no credentials, personal files or private site data). Contributions improving portable path resolution, HTML/CSS parsing and regression coverage are welcome. Prefer focused pull requests with tests demonstrating the issue.

The project is an early-stage independent utility. There are no claims about existing adoption, production deployments, or external contributors.

## Roadmap

See [ROADMAP.md](ROADMAP.md) for proposed follow-up work and real verification milestones.

## License

MIT (see LICENSE).
