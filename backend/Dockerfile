FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt .
# faker is only needed by the seed script, not by the API.
RUN pip install --no-cache-dir -r requirements.txt "faker>=30,<40"

COPY app ./app
COPY seed ./seed
COPY evals ./evals
COPY scripts ./scripts

EXPOSE 8000
CMD ["sh", "scripts/docker_entrypoint.sh"]
