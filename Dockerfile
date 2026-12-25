FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HOME=/tmp
RUN apt-get update && apt-get install -y --no-install-recommends git ripgrep \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /opt/terminal
COPY pyproject.toml README.md LICENSE ./
COPY src src
RUN pip install --no-cache-dir . && mkdir /workspace
WORKDIR /workspace
USER 65532:65532
ENTRYPOINT ["local-terminal-mcp","--root","/workspace","--compact"]
