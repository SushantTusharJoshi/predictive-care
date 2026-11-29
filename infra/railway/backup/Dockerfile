# Image for the Railway cron service `backup-cron`: the official Postgres 18 image for a pg_dump that matches
# the production server's major version. The server is never started; the container runs backup.sh and exits.
FROM postgres:18
COPY backup.sh /usr/local/bin/backup.sh
RUN chmod +x /usr/local/bin/backup.sh
ENTRYPOINT []
CMD ["/usr/local/bin/backup.sh"]
