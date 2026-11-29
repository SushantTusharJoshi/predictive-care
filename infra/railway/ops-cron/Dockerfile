# Image for the Railway cron services ops-notify, ops-monitor and ops-retrain: one script, the job is picked by
# the OPS_JOB variable of each service. Standard library only.
FROM python:3.12-slim
COPY ops.py /app/ops.py
CMD ["python", "-u", "/app/ops.py"]
