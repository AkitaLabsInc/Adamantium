# Example FreeBSD host profile.  Substitute your own PCI addresses, drivers
# and storage before running vmprofile.sh check.
vm=cachyos
config=/vm/cachyos/bhyve.conf
agent=managed
# Enable with the IVSHMEM device in gaming.conf and a guest vmframe producer.
#shared_view=managed
# Optional private-network Sunshine endpoint for the GPU stream.
#stream_host=192.168.50.10
#stream_app=Desktop

# Keep two physical cores (including SMT siblings) free of guest vCPU pins.
host_cores=2
# Warm the last guest read working set when the host has spare memory.
cache_warm=2G
# Defer cache warming for other profiles while this VM is active.
latency_sensitive=yes

# Detach HDMI/DisplayPort audio before the GPU, and restore the GPU first.
device=pci0:2:0:1 hdac
device=pci0:2:0:0 vgapci
reset=pci0:2:0:0
# Optional host CPU for the GPU's MSI/MSI-X interrupts (choose an I/O CPU).
#irq_cpu=pci0:2:0:0 0
# Optional GPU VRAM aperture: mask 2 selects BAR 1 if wc_supported permits it.
#wc_bars=pci0:2:0:0 2

# A dedicated USB controller, separate from the host's keyboard and storage.
device=pci0:6:0:0 xhci
# If the controller also has a dedicated PCIe link and needs a link reset:
#reset=pci0:6:0:0

# The dataset contains the guest disk and its writable UEFI variables.
snapshot=zroot/vm/cachyos

# Optional dedicated physical network controller (already bound to ppt).
#device=pci0:8:0:0 ppt

# Optional configured FreeBSD jails.  Jails already running are kept running.
#jail=gameservices

# Optional trusted executables to release host GPU users and restore the
# desktop or switch monitor inputs.  Each restore hook must be repeatable.
#prepare=/usr/local/sbin/gaming-prepare
#restore=/usr/local/sbin/gaming-restore
