# Changelog

All notable changes, newest first. Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versions: [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added

- A proof of origin for the package: `gh attestation verify` says whether GitHub built it from this code.

## [0.2.1] - 2027-01-02

Your settings and keys stay as they are.

### Fixed

- The cables lock again by themselves after Debian's `nftables` service empties all rules. Before, they stayed open until you acted on the email.
- An SSH key that `ssh` can't confirm is no longer saved: it would only give warnings.
- A device renamed in the settings file keeps its saved key.
- `cable-lock status` is right while a change waits for your answer.
- The install line also updates on a later Proxmox VE.

### Changed

- Clearer emails when nothing is locked, when UniFi refuses the API key and when a device has a new address.
- The list of ports is live, so you can find one by unplugging its cable.
- The README says more: port names that change, which key check to choose, devices that sleep.

## [0.2.0] - 2026-12-30

The program is the same as in 0.1.0.

### Changed

- The licence is the GNU General Public License, version 3. 0.1.0 stays MIT.
- The install line runs the `install.sh` of the latest release, no longer the one in `main`.
- The README says that it was tried on Proxmox VE 9.3. `SECURITY.md` says where to report a security hole.

## [0.1.0] - 2026-12-30

The first release, for Proxmox VE 9.

### Added

- Each network cable of the machine lets in only the devices that you choose, by their MAC address and VLAN.
- Every 4 minutes it checks the key of each device, and an email warns when one no longer shows its own.
- New rules undo themselves after 2 minutes unless you say that everything still works.
- Everything is set up from a menu: `cable-lock`.

[Unreleased]: https://github.com/hfustercabre/cablelock-pve/compare/v0.2.1...dev
[0.2.1]: https://github.com/hfustercabre/cablelock-pve/compare/v0.2.0...v0.2.1
[0.2.0]: https://github.com/hfustercabre/cablelock-pve/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/hfustercabre/cablelock-pve/releases/tag/v0.1.0
