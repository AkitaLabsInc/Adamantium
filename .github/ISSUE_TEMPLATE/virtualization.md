---
name: Virtualization hardware or migration report
about: Share a reproducible result, including failed boots or recovery attempts
title: "[Virtualization] "
---

## Result

What did you expect, what happened and how often? Include the first
failed step and whether the host and guest recovered.

## Environment

- Adamantium and vm-bhyve revisions, kernel configuration and architecture
- Host board, firmware, CPU, memory and IOMMU configuration
- Guest OS, kernel, firmware, device models and driver versions
- For GPU tests, display and audio PCI IDs, interrupt mode, Vulkan device
  and the number of reboot, power-cycle and host recovery attempts
- For migration, both hosts, disk backing, network layout and guest RAM

## Reproduction and evidence

Include the smallest guest configuration and command sequence that
reproduces the result. For migration include the preflight result, RAM
bytes written, last verified snapshot, observer gap and service checks.
For recovery identify which datasets, files and guest identities were
checked. Note the outcome on stock FreeBSD if tested.

Review logs before posting. Remove private addresses, serial numbers,
access details, personal paths and tokens. Keep RAM and disk images local.
