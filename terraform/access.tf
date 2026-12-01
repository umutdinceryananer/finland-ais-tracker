# Who reaches the machines from outside (issues #6 and #7). p. 7 allows SSH only from TalTech,
# the VPN and the members' homes. Only the bastion takes SSH from outside; the k3s machines are
# reached through it.

locals {
  # Who may SSH to the bastion (#6). p. 7 allows TalTech, the VPN and the members' homes.
  # docs/access.md says how a member is added.
  admin = {
    umut   = "193.40.241.49/32" # at home on the campus network
    nastya = "203.0.113.11/32"  # at home
  }
  ssh  = { direction = "ingress", ethertype = "IPv4", protocol = "tcp", from_port = 22, to_port = 22, description = "SSH" }
  ping = { direction = "ingress", ethertype = "IPv4", protocol = "icmp", from_port = -1, to_port = -1, description = "ping" }

  # Every member's public key, one file each in ssh-keys/. Public keys are not secret.
  ssh_keys = [for f in sort(fileset("${path.module}/ssh-keys", "*.pub")) : trimspace(file("${path.module}/ssh-keys/${f}"))]
}

# Waldur's own ssh, rdp and web groups are open to the whole internet. Never attach them.
resource "waldur_openstack_security_group" "bastion" {
  name        = "bastion"
  description = "SSH and ping to the bastion from the admin addresses"
  tenant      = waldur_openstack_tenant.this.url

  # Waldur returns the rules in its own order, and the provider compares them by position. So
  # this list is in Waldur's order, and an apply that changes it ends with "Provider produced
  # inconsistent result", although the rules in Waldur are right. Then put the list in the order
  # that terraform state show waldur_openstack_security_group.bastion shows (docs/access.md).
  rules = [
    merge(local.ssh, { cidr = local.admin.umut }),
    merge(local.ssh, { cidr = local.admin.nastya }),
    merge(local.ping, { cidr = local.admin.nastya }),
    merge(local.ping, { cidr = local.admin.umut }),
  ]
}

# The app's port on the three k3s machines (#17). TalTech drops TCP 80 and 443 to our floating
# IPs, so the app is served on 8443 (#2). The app is public, so 8443 is open to everyone, which
# the team agreed on first. On the machines only Traefik answers on 8443 (cluster/traefik.yaml).
resource "waldur_openstack_security_group" "app" {
  name        = "app"
  description = "HTTPS to the app on 8443 from anywhere"
  tenant      = waldur_openstack_tenant.this.url

  rules = [
    { direction = "ingress", ethertype = "IPv4", protocol = "tcp", from_port = 8443, to_port = 8443, cidr = "0.0.0.0/0", description = "app HTTPS" },
  ]
}
