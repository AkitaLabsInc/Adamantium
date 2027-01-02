# Contributing to Adamantium

Changes to Adamantium belong in this repository:

https://github.com/AkitaLabsInc/Adamantium

Open a pull request against `main`. Say what a person can do after the
change, and how you checked it.

Original Adamantium work is copyright Akita Labs Inc. and uses the
2-clause BSD terms in [LICENSE](LICENSE). Leave copyright and licence
notices in place on files you did not write. The FreeBSD compilation
keeps the terms in [COPYRIGHT](COPYRIGHT).

Match the style of the file you are editing. Shell scripts in the base
system use `/bin/sh`. C code in the base follows style(9).

The kernel, the userland, and the package ABI stay FreeBSD. A fix that
belongs in FreeBSD can also be sent to that project. FreeBSD's review
process, maintainer list, and core rules are theirs:

https://docs.freebsd.org/en/articles/contributing/
https://github.com/freebsd/freebsd-src

Pull requests on this repository are reviewed for Adamantium.

## Virtualization tests

The [virtualization guide](docs/VIRTUALIZATION.md) describes guest
recovery, hardware checks and a migration rehearsal. Use the
[report template](.github/ISSUE_TEMPLATE/virtualization.md) to share
a failure or a working configuration. Include the exact guest driver,
the number of successful cycles and the first failed check. Remove
personal details and keep RAM images and private disk contents local.

For a change that spans projects, post the vm-bhyve command or template
change in [the manager repository](https://github.com/sh4un-dot-com/vm-bhyve).
Keep bhyve or vmm changes in a separate patch with a minimal reproducer
that works outside the desktop. Link the two reviews and note any
FreeBSD revisions tested without Adamantium patches.
