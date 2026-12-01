#!/usr/bin/env python3
"""foundry -- CLI for Foundry VTT

Manages journal entries in a running Foundry world via Socket.io.
Credentials are loaded from .env (or env vars):
  FOUNDRY_URL, FOUNDRY_BASIC_USER, FOUNDRY_BASIC_PASS,
  FOUNDRY_WORLD, FOUNDRY_GM_USER, FOUNDRY_GM_PASSWORD
"""

from foundry_cli.cli import cli

if __name__ == "__main__":
    cli()
