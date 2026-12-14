# Prove in one image: the web app, the writing worker, the Python engine and the LaTeX engine.
# Redis is the other container (compose.yaml). Start with: docker compose up -d --build
FROM node:24-bookworm-slim AS node

FROM python:3.11-slim-bookworm
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=node /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
 && apt-get update \
 && apt-get install -y --no-install-recommends bubblewrap ca-certificates curl fontconfig \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# The LaTeX engine, checked against the SHA-256 GitHub publishes for the release file.
ARG TECTONIC=0.17.0
ARG TECTONIC_SHA256=8533d07f9ccbd7a65824b9e0459041bca34af1eb33daba48f59215593753a3b7
RUN curl -fsSL -o /tmp/tectonic.tar.gz "https://github.com/tectonic-typesetting/tectonic/releases/download/tectonic%40${TECTONIC}/tectonic-${TECTONIC}-x86_64-unknown-linux-musl.tar.gz" \
 && echo "${TECTONIC_SHA256}  /tmp/tectonic.tar.gz" | sha256sum -c - \
 && mkdir -p tools/tectonic && tar -xzf /tmp/tectonic.tar.gz -C tools/tectonic && rm /tmp/tectonic.tar.gz

# The measurement models' libraries (Scores tab) add about 1 GB: build with --build-arg INSTALL_LAB=false to skip them.
ARG INSTALL_LAB=true
COPY requirements.lock requirements-lab.lock ./
RUN if [ "$INSTALL_LAB" = "true" ]; then pip install --no-cache-dir --require-hashes -r requirements.lock -r requirements-lab.lock; \
    else pip install --no-cache-dir --require-hashes -r requirements.lock; fi

COPY package.json package-lock.json ./
RUN npm ci
COPY . .
RUN npm run build \
 && useradd --create-home prove \
 && mkdir -p outputs .cache && chown prove:prove outputs .cache

USER prove
ENV PROVE_PYTHON=/usr/local/bin/python
EXPOSE 8600
HEALTHCHECK --interval=30s --timeout=10s --start-period=40s \
  CMD node -e "fetch('http://127.0.0.1:8600/api/health').then(r=>r.json()).then(h=>process.exit(h.ok&&h.worker?0:1),()=>process.exit(1))"
CMD ["node", "server/start.ts"]
