# Native VMM memory tests

Run as root on an isolated amd64 FreeBSD host. Use matching headers,
`libvmmapi` and `vmm.ko` from this tree. The default `make` target builds
`reclaim` for balloon and page reclamation checks.

For the separate RAM restore test, load a snapshot-enabled VMM and run
these commands in this directory.

```sh
cc -O2 -Wall -Wextra -Werror restore_ram.c -lvmmapi -o restore_ram
./restore_ram
```

The test creates a disposable VM without starting any vCPUs. It restores
4 MiB into fresh RAM, overwrites resident pages above 4 GiB through an
alias and checks the surrounding bytes. It also tests a source fault
followed by a full retry, range validation, device memory, wired RAM,
read-only access and the Capsicum ioctl allowlist. It assigns no physical
devices. The test destroys the guest on exit.
