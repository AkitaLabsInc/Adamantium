# Ordinary Linux VM. Each guest needs its own configuration and disk dataset.
vm=fedora
config=/vm/fedora/bhyve.conf
agent=managed
console=managed
shared_view=managed
shared_source=gpu
snapshot=zroot/vm/fedora
