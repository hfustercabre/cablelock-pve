# Security

Found a security hole? Report it in private, not in an issue: [Report a vulnerability](https://github.com/hfustercabre/cablelock-pve/security/advisories/new). Only you and the maintainer see it.

Say which version you have (`dpkg -s cable-lock`) and how to make it happen. Leave out your real addresses, MACs and keys.

You'll get the answer there, and credit in the advisory if you want it. Only the latest release gets fixes.

## In scope

- A device that isn't on a locked cable's list, or uses a VLAN that isn't its own, and gets through.
- What a device at the other end of a cable can make the machine do, or believe, when its key is checked.
- The UniFi API key or the saved keys, readable by anyone but `root`.
- The package, `install.sh` and how they update.

## Not in scope

What the README lists under [What it doesn't do](README.md#what-it-doesnt-do) is known.
