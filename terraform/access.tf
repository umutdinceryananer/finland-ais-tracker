# Who reaches the machines from outside (issues #6 and #7). p. 7 allows SSH only from TalTech,
# the VPN and the members' homes. Only the bastion takes SSH from outside; the k3s machines are
# reached through it.

locals {
  # Who may SSH to the bastion (#6). p. 7 allows TalTech, the VPN and the members' homes.
  # docs/access.md says how a member is added.
  admin = {
    umut = "193.40.240.0/20" # TalTech's main campus with the dormitories, where Umut lives
    # The campus network gives Umut a new address now and then (193.40.241.49 until 2 December,
    # then 193.40.250.230), so his rules take the whole block that RIPE lists for the main campus.
    nastya  = "203.0.113.11/32" # at home
    nikolai = "203.0.113.10/32" # at home
    # eduroam in the student village. It goes out through this address (TALTECH-DORM in RIPE),
    # which is not in local.taltech below, so SSH works from there and the app does not.
    baris = "193.40.148.244/32"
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
  # an apply that changes this list can end with "Provider produced inconsistent result",
  # although the rules in Waldur are right, and the next plan then shows the same rules in
  # another order. The pipeline does not count or apply such an update, and its job log lists
  # Waldur's order (plan-summary.jq). Before the list really changes, put it in that order, so
  # that Waldur sets only the rule that is new (docs/access.md).
  rules = [
    merge(local.ping, { cidr = local.admin.nikolai }),
    merge(local.ssh, { cidr = local.admin.nikolai }),
    merge(local.ping, { cidr = local.admin.umut }),
    merge(local.ping, { cidr = local.admin.nastya }),
    merge(local.ssh, { cidr = local.admin.umut }),
    merge(local.ssh, { cidr = local.admin.nastya }),
    merge(local.ssh, { cidr = local.admin.baris }),
    merge(local.ping, { cidr = local.admin.baris }),
  ]
}

# The app's port on the three k3s machines (#17). TalTech drops TCP 80 and 443 to our floating
# IPs, so the app is served on 8443 (#2). 8443 is open only to TalTech's networks, as Umut decided
# on 2 December: the campus, the dormitories and TalTech Cloud, where the bastion is. On the
# machines only Traefik answers on 8443 (cluster/traefik.yaml).
locals {
  # Every IPv4 block that the RIPE database lists for TalTech (ORG-TALT1-RIPE), read on
  # 2 December 2026. 193.40.240.0/20 is the main campus, 193.40.156.0/22 is TalTech Cloud.
  # In the order Waldur returns the rules, see below.
  taltech = [
    "193.40.13.80/28",
    "193.40.240.0/20",
    "193.40.102.0/24",
    "193.40.160.128/26",
    "193.40.156.0/22",
    "193.40.164.0/28",
    "193.40.183.192/28",
    "193.40.231.0/24",
  ]
}

resource "waldur_openstack_security_group" "app" {
  name        = "app"
  description = "HTTPS to the app on 8443 from TalTech"
  tenant      = waldur_openstack_tenant.this.url

  # Waldur returns these in an order of its own, and the order changes by itself: twice within
  # hours on 2 December and twice again on 4 December, with the same rule ids. The provider
  # compares the rules by position, so a plan then wants to update the group although the rules
  # are the same. Applying that makes Waldur set every rule again. The pipeline does not count or
  # apply such an update, and its job log lists Waldur's order (plan-summary.jq). From a laptop,
  # do not apply it either. Before the group really changes, put local.taltech in the order of
  # the job log, which is the order of the values on the left of the plan's arrows.
  rules = [
    for cidr in local.taltech :
    { direction = "ingress", ethertype = "IPv4", protocol = "tcp", from_port = 8443, to_port = 8443, cidr = cidr, description = "app HTTPS from TalTech" }
  ]
}
