# Roadmap

This is a forward-looking plan, not a record of work completed in previous weeks. Timing depends on real findings and available maintainer time.

## Week 1 — functional baseline
- [x] Offline HTML/CSS reference audit: missing paths, path case, anchors, directories and root escapes.
- [x] Text, JSON and SARIF output.
- [x] Optional baseline for CI regression checks.
- [x] Local regression tests and synthetic example.
- [ ] Run the CI matrix on GitHub and fix any platform-specific failures.
- [x] Independent code review, especially parser and symlink edge cases.

## Week 2 — parser and portability improvements
- [x] Add regression fixtures for difficult srcset, CSS escapes, HTML base paths and percent-encoded URL segments.
- [ ] Compare case-sensitive and case-insensitive behavior on real Windows, macOS and Linux runners.
- [x] Profile a synthetic static build with a repeatable script (`tools/benchmark.py`) and document performance and limitations rather than claiming unsupported scale. Real-world builds are not yet profiled.
- [x] Improve human-readable diagnostics and actionable path suggestions (unique-candidate suggestions, attribute-level line numbers).

## Week 3 — developer workflow
- [ ] Add a clean end-to-end CI example from a generated static site.
- [ ] Test installing and running the published command in isolated environments.
- [ ] Document a safe baseline adoption workflow, examples and common false positives.
- [ ] Package a tagged release only after tests are verified.

## Week 4 — maintenance and stability
- [ ] Invite real usage feedback after release.
- [ ] Triage actual bug reports and review pull requests if any arrive.
- [ ] Convert confirmed issues into reproducible tests, release notes and fixes.
- [ ] Review the documentation against actual behavior; decide if a stable release is justified.

No synthetic usage, fabricated issues or artificial submission history. Contributions will be recorded when they actually occur.
