# Read things that already exist in ETAIS. A data block only reads, it never creates.
data "waldur_structure_project" "this" {
  id = "5b422be809814deebdda716e6f5d3ac6" # iti8801-team-project-rebased
}

data "waldur_marketplace_offering" "taltech_cloud" {
  id = "fe0e78e05e7d4e10ae055c73619b92e4" # TalTech Cloud, not the Campus one
}

locals {
  # The offering has one plan, "Default". Picking it by name fails loudly if that ever changes.
  plan_url = one([for p in data.waldur_marketplace_offering.taltech_cloud.plans : p.url if p.name == "Default"])
}

# The team's tenant in TalTech Cloud (issue #1). Creating it places a paid order,
# billed by quota: about €26.50 a month for the limits below.
resource "waldur_openstack_tenant" "this" {
  name        = "rebased"
  description = "ITI8801 Ship Tracker, team rebased"
  project     = data.waldur_structure_project.this.url
  offering    = data.waldur_marketplace_offering.taltech_cloud.url
  plan        = local.plan_url

  # The API counts RAM and storage in MB. The portal shows them in GB (factor 1024).
  limits = {
    cores   = 8
    ram     = 16 * 1024
    storage = 160 * 1024
  }

  # The order can take a while. If Terraform gave up early, the tenant would exist outside the state.
  timeouts {
    create = "30m"
  }

  # Deleting the tenant deletes every VM and disk in it, so Terraform refuses to destroy or replace it.
  lifecycle {
    prevent_destroy = true
  }
}

# Print what we read and made.
output "project_url" {
  value = data.waldur_structure_project.this.url
}

output "offering_url" {
  value = data.waldur_marketplace_offering.taltech_cloud.url
}

output "plan_url" {
  value = local.plan_url
}

output "tenant_url" {
  value = waldur_openstack_tenant.this.url
}
