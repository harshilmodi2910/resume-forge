# Known issues

Problems that are known and not fixed yet, for the next audit. Take a line out when its fix is in.

- **Pillow 13.0.0** has a known security problem (CVE-2026-137940, GHSA-rr9w-vmjp-9cg9): a number overflow in its
  `ImageMath` module. resume-forge doesn't use that module, only Pillow's fonts for measuring lines, so it isn't
  affected. There is no fixed version yet. When one is released, put it in `requirements.txt` and run the tests.
