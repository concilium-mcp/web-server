# Security Policy

## Reporting a vulnerability

Please **do not open a public issue** for security problems.

Report privately through GitHub: open the repository's **Security** tab and click **Report a vulnerability** (GitHub private vulnerability reporting). Include what you found, how to reproduce it and the impact you expect.

We aim to acknowledge reports within **7 days** and will keep you updated until a fix ships. If you want to be credited, tell us the name to use.

## Supported versions

Only the latest release (the `main` branch and the `latest` container image) receives security fixes.

## Acknowledgements

Thanks to the people who reported issues responsibly:

- **Capri Security** ([caprisecurity](https://github.com/caprisecurity) on GitHub) — agents in autonomy mode could rewrite their own instructions with no human review, which made indirect prompt injection persistent. Fixed by requiring human review for every profile change except number/yes-no tweaks to existing settings (2026-12).
