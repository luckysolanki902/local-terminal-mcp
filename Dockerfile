FROM python:3.13-slim@sha256:8ecf205d1da0963036b80808e1d91b2a92c6eb305ecf9e663b5b4934e33d0f1f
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
