FROM python:3.11-slim

ARG VERSION=latest
ENV VERSION=$VERSION

RUN apt-get update && apt-get install -y --no-install-recommends curl && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY . /temp/pytradingbot

RUN pip install --no-cache-dir --upgrade pip uv && \
    if [ "$VERSION" = "latest" ]; then \
        uv pip install /temp/pytradingbot --system; \
    else \
        uv pip install "pytradingbot==$VERSION" --system; \
    fi && \
    rm -rf /temp/pytradingbot

COPY healthcheck.sh /healthcheck.sh
RUN chmod +x /healthcheck.sh

HEALTHCHECK --start-period=2s --interval=5s --timeout=3s \
    CMD /healthcheck.sh || exit 1

ENTRYPOINT ["pytradingbot", "start"]
