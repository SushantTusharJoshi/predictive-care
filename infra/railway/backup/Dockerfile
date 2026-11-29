# Image for the Railway cron service `backup-cron`: the official Postgres 18 image for a pg_dump that matches
# the production server's major version. The server is never started; the container runs backup.sh and exits.
# curl and jq send the failure alert through the Brevo HTTPS API.
FROM postgres:18
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl jq \
    && rm -rf /var/lib/apt/lists/*
COPY backup.sh /usr/local/bin/backup.sh
RUN chmod +x /usr/local/bin/backup.sh
ENTRYPOINT []
CMD ["/usr/local/bin/backup.sh"]
