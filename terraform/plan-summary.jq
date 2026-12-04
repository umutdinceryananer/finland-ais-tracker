# What a saved plan does, for the pipeline (.gitlab-ci.yml):
#
#   terraform show -json plan.tfplan | jq -f plan-summary.jq
#
# It gives the counts in the format of GitLab's Terraform report. A replaced resource counts once
# as create and once as delete.
#
# Waldur returns a security group's rules in an order of its own, and that order changes by
# itself (docs/decisions.md, Checked risks). The provider compares the rules by position, so the
# plan then shows an update that sets the same rules again. Such an update is not counted. It is
# listed under "reordered" with the order Waldur has now, and the pipeline does not apply it.

# The parts of a rule that we write ourselves. Waldur adds the rest, like the rule's id.
def ours: map({direction, ethertype, protocol, from_port, to_port, cidr, remote_group, description});

[
  .resource_changes[]?
  | select(.type == "waldur_openstack_security_group" and .change.actions == ["update"])
  | (.change.before.rules // [] | ours) as $before
  | (.change.after.rules // [] | ours) as $after
  | select($before != $after and ($before | sort) == ($after | sort))
  | select((.change.before | {name, description}) == (.change.after | {name, description}))
  | {address, rules: [$before[] | "\(.protocol) \(.from_port)-\(.to_port) \(.cidr)"]}
] as $reordered
| [
    .resource_changes[]?
    | . as $change
    | select(any($reordered[]; .address == $change.address) | not)
    | .change.actions
  ]
| flatten
| {
    create: map(select(. == "create")) | length,
    update: map(select(. == "update")) | length,
    delete: map(select(. == "delete")) | length,
    reordered: $reordered
  }
