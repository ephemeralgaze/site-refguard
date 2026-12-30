# Contributing

1. Reproduce a problem using a minimal HTML or CSS fixture.
2. Add a regression test in `tests/test_audit.py`.
3. Run `python -m unittest discover -s tests -v`.
4. Document any parsing limitation or behavior change in README.md.
5. Open a pull request with the problem, fix, tests, and tradeoffs.

Keep reference audit work offline. Do not make HTTP calls or follow symlinks that escape the supplied site root. Please do not submit private directories, authentication secrets, copyrighted assets you cannot redistribute, or real visitor records. Synthetic fixtures are preferred.

We welcome bug reports, portability fixes, and documented enhancements.
