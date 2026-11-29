# Who reaches the machines from outside (issues #6 and #7). p. 7 allows SSH only from TalTech,
# the VPN and the members' homes. Only the bastion takes SSH from outside; the k3s machines are
# reached through it.

locals {
  # For now only Umut's address on campus. Issue #6 adds TalTech, the VPN and our homes.
  admin_cidrs = ["193.40.241.49/32"]

  # Every member's public key, one file each in ssh-keys/. Public keys are not secret.
  ssh_keys = [for f in sort(fileset("${path.module}/ssh-keys", "*.pub")) : trimspace(file("${path.module}/ssh-keys/${f}"))]
}

# Waldur's own ssh, rdp and web groups are open to the whole internet. Never attach them.
resource "waldur_openstack_security_group" "bastion" {
  name        = "bastion"
  description = "SSH and ping to the bastion from the admin addresses"
  tenant      = waldur_openstack_tenant.this.url

  rules = flatten([for cidr in local.admin_cidrs : [
    { direction = "ingress", ethertype = "IPv4", protocol = "tcp", from_port = 22, to_port = 22, cidr = cidr, description = "SSH" },
    { direction = "ingress", ethertype = "IPv4", protocol = "icmp", from_port = -1, to_port = -1, cidr = cidr, description = "ping" },
  ]])
}
