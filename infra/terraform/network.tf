# The app address (issue #2). TalTech Cloud gives tenants no load balancer, and a VIP moved by
# keepalived does not work on ETAIS (see docs/decisions.md). The public floating IP sits on the
# own port of one machine. When that machine stops answering, a watcher on the bastion moves the
# floating IP to another machine with one Waldur API call, attach_to_port.

locals {
  tenant_uuid = waldur_openstack_tenant.this.id
}

# Waldur made this network and subnet together with the tenant.
data "waldur_openstack_network" "internal" {
  filters = {
    tenant_uuid = local.tenant_uuid
    name_exact  = "rebased-int-net"
  }
}

data "waldur_openstack_subnet" "internal" {
  filters = {
    tenant_uuid = local.tenant_uuid
    name_exact  = "rebased-sub-net"
  }
}

# Every port gets the tenant's default group as well. It lets the machines reach each other.
data "waldur_openstack_security_group" "default" {
  filters = {
    tenant_uuid = local.tenant_uuid
    name_exact  = "default"
  }
}

# The app's public address. Terraform cannot put it on a port, so scripts/attach_floating_ip.py
# does that with one Waldur API call, attach_to_port.
resource "waldur_openstack_floating_ip" "app" {
  tenant = waldur_openstack_tenant.this.url
}

# The second public address, for administration: SSH to the bastion (issue #6). It is put on the
# bastion when the bastion is made, in machines.tf, and never moves.
resource "waldur_openstack_floating_ip" "bastion" {
  tenant = waldur_openstack_tenant.this.url
}

output "bastion_address" {
  value = waldur_openstack_floating_ip.bastion.address
}

output "app_address" {
  value = waldur_openstack_floating_ip.app.address
}

output "app_floating_ip_url" {
  value = waldur_openstack_floating_ip.app.url
}
