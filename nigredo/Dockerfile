FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7

RUN groupadd -g 10002 nigredo \
    && useradd -u 10002 -g 10002 -d /nonexistent -s /usr/sbin/nologin -M nigredo \
    && install -d -o root -g root -m 0755 /app \
    && install -d -o 10002 -g 10002 -m 0700 /data

COPY --chown=root:root --chmod=0644 server.py /app/server.py

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

USER 10002:10002
EXPOSE 8090

CMD ["python3", "/app/server.py"]
