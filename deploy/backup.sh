#!/bin/sh
# Daily: the whole database (pg_dump custom format) and the payment proof files, into /backups.
# Checks every hour and backs up once per calendar day, so a computer that sleeps or restarts still gets its daily
# copy as soon as it is running again (a plain 24-hour sleep is paused while the machine sleeps).
# Files older than BACKUP_KEEP_DAYS are removed. The files hold bank details: readable by their owner only.
set -u
umask 077
KEEP="${BACKUP_KEEP_DAYS:-14}"

backup() {
  stamp=$(date +%Y%m%d-%H%M)
  if pg_dump -Fc -f "/backups/hrh-db-$stamp.dump.part" && pg_restore --list "/backups/hrh-db-$stamp.dump.part" >/dev/null \
      && mv "/backups/hrh-db-$stamp.dump.part" "/backups/hrh-db-$stamp.dump"; then
    echo "$(date) database backup: hrh-db-$stamp.dump"
  else
    rm -f "/backups/hrh-db-$stamp.dump.part"
    echo "$(date) database backup FAILED; trying again in an hour" >&2
    return 1
  fi
  if [ -d /uploads ]; then
    tar -czf "/backups/hrh-uploads-$stamp.tar.gz" -C /uploads . && echo "$(date) payment proofs backup: hrh-uploads-$stamp.tar.gz"
  fi
  find /backups -name 'hrh-*' -type f -mtime +"$KEEP" -delete
}

while true; do
  # Today's copy is made once; a failed attempt leaves none, so the next hour tries again.
  if ! ls /backups/hrh-db-"$(date +%Y%m%d)"-*.dump >/dev/null 2>&1; then
    backup
  fi
  sleep 3600
done
