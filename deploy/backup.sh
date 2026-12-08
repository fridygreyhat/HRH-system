#!/bin/sh
# Daily: the whole database (pg_dump custom format) and the payment proof files, into /backups.
# Files older than BACKUP_KEEP_DAYS are removed. The files hold bank details: readable by root only.
set -u
umask 077
KEEP="${BACKUP_KEEP_DAYS:-14}"

while true; do
  stamp=$(date +%Y%m%d-%H%M)
  if pg_dump -Fc -f "/backups/hrh-db-$stamp.dump.part" && mv "/backups/hrh-db-$stamp.dump.part" "/backups/hrh-db-$stamp.dump"; then
    echo "$(date) database backup: hrh-db-$stamp.dump"
  else
    rm -f "/backups/hrh-db-$stamp.dump.part"
    echo "$(date) database backup FAILED" >&2
  fi
  tar -czf "/backups/hrh-uploads-$stamp.tar.gz" -C /uploads . && echo "$(date) payment proofs backup: hrh-uploads-$stamp.tar.gz"
  find /backups -name 'hrh-*' -type f -mtime +"$KEEP" -delete
  sleep 86400
done
