# Changelog

All notable changes to this project are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Added

- Roku driver over the External Control Protocol: keys, text input, apps, launch, device info.
- SSDP discovery of Roku devices on the local network (`tvpilot discover`).
- Simulated TV (home grid, nested settings menu, apps) served over ECP, for demos and CI
  (`--device sim`, `tvpilot sim`).
- YAML test specs with `press`, `wait`, `launch`, `type`, and `assert_app` steps, validated with
  step-numbered error messages.
- Deterministic runner and `tvpilot run`, plus `press`, `apps`, and `info` commands.
- Example specs, run end to end against the simulator in the test suite.
- Project scaffold: packaging, CLI entry point (`tvpilot --version`, `tvpilot doctor`), lint, type
  checking, tests, and CI.
