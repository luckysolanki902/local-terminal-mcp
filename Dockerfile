ARG BASE=python:3.13-alpine@sha256:2dafa4c95926379dcc636436837cce19e084c7c42cf65f141e011529febca06e
FROM ${BASE} AS build
WORKDIR /opt/terminal
COPY pyproject.toml README.md LICENSE ./
COPY src src
RUN pip install --no-cache-dir --prefix=/runtime .

FROM ${BASE}
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HOME=/tmp
RUN apk upgrade --no-cache && apk add --no-cache git ripgrep \
    && python -m pip uninstall -y pip && mkdir /workspace
COPY --from=build /runtime /usr/local
WORKDIR /workspace
USER 65532:65532
ENTRYPOINT ["local-terminal-mcp","--root","/workspace","--compact"]
