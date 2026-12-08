# Node image. BUILD FROM THE REPOSITORY ROOT:
#
#   docker build -f packages/node/Dockerfile -t public-intelligence-node .
#
# The context must be the root because the node depends on public-intelligence-shared,
# which exists only at packages/shared and has no presence on any index. This is the
# same recipe docker-compose.test.yml builds inline, and CI exercises that one.
FROM python:3.12-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends build-essential \
    && rm -rf /var/lib/apt/lists/*

COPY packages/shared /tmp/build/shared
COPY packages/node /tmp/build/node
# shared FIRST, both in one pip call: installing the node alone sends pip to the index
# looking for public-intelligence-shared, where it does not exist.
RUN python -m venv /opt/venv \
    && /opt/venv/bin/pip install --no-cache-dir --upgrade pip setuptools wheel \
    && /opt/venv/bin/pip install --no-cache-dir /tmp/build/shared /tmp/build/node \
    && rm -rf /tmp/build

ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    NODE_HOST=0.0.0.0

RUN groupadd --system app && useradd --system --gid app --create-home app
USER app
WORKDIR /home/app

# The node's default NODE_PORT.
EXPOSE 8080

CMD ["python", "-m", "node.main"]
