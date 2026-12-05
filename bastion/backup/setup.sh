#!/bin/sh
# What the bastion needs once for the hourly backups (issue #30). Run it as root on the bastion,
# with the backup volume's device on the first run (README.md says how to find it). Running it
# again, with or without the device, changes nothing that is already right.
#
#   ssh ubuntu@193.40.156.144 'sudo sh -s /dev/sdb' < bastion/backup/setup.sh
#
# - formats the volume with the label backups, but only if it holds nothing at all, and mounts it
#   on /srv/backups at every boot
# - pg_dump and pg_restore of PostgreSQL 18 from PostgreSQL's own apt repository, because Ubuntu
#   24.04 has only 16, and pg_dump must not be older than the server
# - the user pgbackup, which owns /srv/backups/postgres and runs the dumps
#
# The script and the systemd units are installed with the commands in README.md.
set -eu

device=${1:-}

if ! blkid -L backups > /dev/null 2>&1; then
  if [ -z "$device" ]; then
    echo "No filesystem with the label backups yet: give the volume's device, such as /dev/sdb." >&2
    exit 1
  fi
  if [ -n "$(lsblk -no FSTYPE,MOUNTPOINT "$device" | tr -d ' \n')" ] || [ "$(lsblk -no NAME "$device" | wc -l)" -ne 1 ]; then
    echo "$device has a filesystem, partitions or a mount point; not formatting it." >&2
    exit 1
  fi
  mkfs.ext4 -q -L backups "$device"
fi

install -d -m 755 /srv/backups
if ! grep -q '^LABEL=backups ' /etc/fstab; then
  echo 'LABEL=backups /srv/backups ext4 defaults,nofail,x-systemd.device-timeout=30s 0 2' >> /etc/fstab
  systemctl daemon-reload
fi
mountpoint -q /srv/backups || mount /srv/backups

if ! [ -x /usr/lib/postgresql/18/bin/pg_dump ]; then
  install -d /usr/share/postgresql-common/pgdg
  curl -fsS -o /usr/share/postgresql-common/pgdg/apt.postgresql.org.asc https://www.postgresql.org/media/keys/ACCC4CF8.asc
  . /etc/os-release
  echo "deb [signed-by=/usr/share/postgresql-common/pgdg/apt.postgresql.org.asc] https://apt.postgresql.org/pub/repos/apt $VERSION_CODENAME-pgdg main" > /etc/apt/sources.list.d/pgdg.list
  # The first try ran into unattended-upgrades, which holds apt's lock for a while.
  apt-get -o DPkg::Lock::Timeout=600 update -q
  DEBIAN_FRONTEND=noninteractive apt-get -o DPkg::Lock::Timeout=600 install -y -q postgresql-client-18
fi

id pgbackup > /dev/null 2>&1 || useradd --system --no-create-home --shell /usr/sbin/nologin pgbackup
install -d -o pgbackup -g pgbackup -m 700 /srv/backups/postgres
install -d -m 700 /etc/pg-backup
echo "The bastion is ready for the backups: $(findmnt -no SOURCE,SIZE /srv/backups)."
