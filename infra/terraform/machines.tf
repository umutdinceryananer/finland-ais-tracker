# The four machines (issue #7): three k3s servers and the bastion, each 2 vCPU and 4 GB.
# Lessons from the test VMs in #2, see docs/decisions.md:
# - a VM gets its port from the subnet; an order that names a port made beforehand gets HTTP 500
# - system_volume_type must be rbd, the tenant's only disk type
# - release_floating_ips = false, or deleting a VM also deletes the floating IP on its port
# - user_data goes through trimspace, because Waldur drops the final newline

data "waldur_marketplace_offering" "vm" {
  id = "4f8729e69da44bbd9438983f7f649f86" # Virtual machine in rebased
}

data "waldur_openstack_image" "ubuntu" {
  filters = {
    tenant_uuid = local.tenant_uuid
    name_exact  = "Ubuntu 24.04 x86_64"
  }
}

data "waldur_openstack_flavor" "medium" {
  filters = {
    tenant_uuid = local.tenant_uuid
    name_exact  = "g1.medium2" # 2 vCPU, 4 GB. g1.medium3 differs only in a disk we do not use
  }
}

data "waldur_openstack_volume_type" "rbd" {
  filters = {
    tenant_uuid = local.tenant_uuid
    name        = "rbd"
  }
}

locals {
  k3s_version = "v1.37.2+k3s1"

  # The API counts disk in MiB. 3 x 40 + 20 GB, and 20 GB stay for the backup volume.
  k3s_disk     = 40 * 1024
  bastion_disk = 20 * 1024
}

# The cluster's server token. It ends up in cloud-init, which Waldur keeps unencrypted and any
# process on the machine can read. So after the cluster was up it was rotated with
# `k3s token rotate` (issue #7), and this variable holds the token after the rotation. A machine
# rebuilt later gets it in its cloud-init again: rotate once more after a rebuild.
# Locally it comes from k3s.auto.tfvars, which git ignores; in a pipeline from TF_VAR_k3s_token.
variable "k3s_token" {
  type      = string
  sensitive = true
}

resource "waldur_openstack_instance" "bastion" {
  name                 = "bastion"
  description          = "SSH entry, monitoring, backups and the load generator"
  project              = data.waldur_structure_project.this.url
  offering             = data.waldur_marketplace_offering.vm.url
  flavor               = data.waldur_openstack_flavor.medium.url
  image                = data.waldur_openstack_image.ubuntu.url
  system_volume_size   = local.bastion_disk
  system_volume_type   = data.waldur_openstack_volume_type.rbd.url
  delete_volumes       = true
  release_floating_ips = false

  ports = [{
    subnet = data.waldur_openstack_subnet.internal.url
  }]

  floating_ips = [{
    subnet     = data.waldur_openstack_subnet.internal.url
    ip_address = waldur_openstack_floating_ip.bastion.address
  }]

  # Waldur adds the default group to every port anyway; naming it keeps Terraform's view the same.
  security_groups = [
    { url = waldur_openstack_security_group.bastion.url },
    { url = data.waldur_openstack_security_group.default.url },
  ]

  user_data = trimspace(templatefile("${path.module}/cloud-init/bastion.yaml.tftpl", {
    ssh_keys = local.ssh_keys
  }))

  # A machine is built once. A new Ubuntu image in TalTech Cloud or a change to cloud-init must not
  # replace it on the next apply; rebuild on purpose with terraform apply -replace.
  # floating_ips is used when the bastion is made. Afterwards the provider compares it wrongly (Waldur
  # returns more fields than were set) and would detach and attach the address on every apply.
  lifecycle {
    ignore_changes = [image, user_data, floating_ips]
  }
}

# The backups' own disk on the bastion (#30), the last 20 GB of the tenant's quota. The hourly
# dumps of PostgreSQL go there (bastion/backup/), so they are neither on the database's machines
# nor on the bastion's system disk. It outlives the bastion: rebuilding the bastion detaches it,
# and the new bastion gets it again. Formatting and mounting it is in bastion/backup/README.md.
data "waldur_marketplace_offering" "volume" {
  id = "122e086afcda4e5288a91261f4100db0" # Volume in rebased
}

resource "waldur_openstack_volume" "backups" {
  name        = "backups"
  description = "Hourly dumps of PostgreSQL, mounted on the bastion at /srv/backups"
  project     = data.waldur_structure_project.this.url
  offering    = data.waldur_marketplace_offering.volume.url
  size        = 20 * 1024
  type        = data.waldur_openstack_volume_type.rbd.url

  lifecycle {
    prevent_destroy = true
  }
}

resource "waldur_openstack_volume_attachment" "backups" {
  volume   = waldur_openstack_volume.backups.id
  instance = waldur_openstack_instance.bastion.url
}

# The first k3s server starts the cluster.
resource "waldur_openstack_instance" "k3s_first" {
  name                 = "k3s-1"
  description          = "k3s server, starts the cluster"
  project              = data.waldur_structure_project.this.url
  offering             = data.waldur_marketplace_offering.vm.url
  flavor               = data.waldur_openstack_flavor.medium.url
  image                = data.waldur_openstack_image.ubuntu.url
  system_volume_size   = local.k3s_disk
  system_volume_type   = data.waldur_openstack_volume_type.rbd.url
  delete_volumes       = true
  release_floating_ips = false

  ports = [{
    subnet = data.waldur_openstack_subnet.internal.url
  }]

  # No public address of its own. The default group lets the machines and the bastion reach each
  # other, and the group app lets TalTech's networks reach the app on 8443 (#17). Nothing else
  # from outside reaches the machine. A change here updates the machine's ports in place.
  security_groups = [
    { url = waldur_openstack_security_group.app.url },
    { url = data.waldur_openstack_security_group.default.url },
  ]

  user_data = trimspace(templatefile("${path.module}/cloud-init/k3s.yaml.tftpl", {
    ssh_keys    = local.ssh_keys
    k3s_version = local.k3s_version
    token       = var.k3s_token
    server_url  = ""
    tls_sans    = [waldur_openstack_floating_ip.app.address]
  }))

  lifecycle {
    ignore_changes = [image, user_data]
  }
}

# The other two k3s servers join the first one with the token.
resource "waldur_openstack_instance" "k3s_join" {
  for_each = toset(["k3s-2", "k3s-3"])

  name                 = each.key
  description          = "k3s server, joins k3s-1"
  project              = data.waldur_structure_project.this.url
  offering             = data.waldur_marketplace_offering.vm.url
  flavor               = data.waldur_openstack_flavor.medium.url
  image                = data.waldur_openstack_image.ubuntu.url
  system_volume_size   = local.k3s_disk
  system_volume_type   = data.waldur_openstack_volume_type.rbd.url
  delete_volumes       = true
  release_floating_ips = false

  ports = [{
    subnet = data.waldur_openstack_subnet.internal.url
  }]

  security_groups = [
    { url = waldur_openstack_security_group.app.url },
    { url = data.waldur_openstack_security_group.default.url },
  ]

  user_data = trimspace(templatefile("${path.module}/cloud-init/k3s.yaml.tftpl", {
    ssh_keys    = local.ssh_keys
    k3s_version = local.k3s_version
    token       = var.k3s_token
    server_url  = "https://${waldur_openstack_instance.k3s_first.internal_ips[0]}:6443"
    tls_sans    = [waldur_openstack_floating_ip.app.address]
  }))

  lifecycle {
    ignore_changes = [image, user_data]
  }
}

output "k3s_addresses" {
  value = merge(
    { "k3s-1" = waldur_openstack_instance.k3s_first.internal_ips },
    { for name, m in waldur_openstack_instance.k3s_join : name => m.internal_ips },
  )
}
