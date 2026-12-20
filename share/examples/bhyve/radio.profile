# Example of an already reserved, independently assignable Wi-Fi adapter.
# A controller used by the host's active Wi-Fi must use its actual driver name.
vm=radio
config=/vm/radio/bhyve.conf
agent=managed
console=managed
host_cores=2
device=pci0:7:0:0 ppt
snapshot=zroot/vm/radio
# Automatic placement avoids the vCPU pins already reserved by gaming.
# Omit host_cores to choose manual vcpu.N.cpuset and io.cpuset values.
