# Security

Please report a security problem in private, in French or English, with GitHub's [private vulnerability report](https://github.com/vincentlauriat/marcel/security/advisories/new). Do not open a public issue for it.

Fixes go into the latest version only.

## What is worth reporting

Marcel runs on your computer with Claude Code's permissions. These are the promises it makes, described in the [README](README.md):

- the control room listens on `127.0.0.1` only, asks for the run's random key, is read-only and serves a closed list of files;
- the documents it shows are treated as untrusted text;
- values that look like secrets are masked in the run journal;
- the hooks do nothing outside a folder that holds a Marcel run.

A way around any of them is a security problem.
