FROM node:20-bookworm-slim

# git is needed by a few transitive dependencies resolved from source.
RUN apt-get update && apt-get install -y --no-install-recommends \
        git \
        ca-certificates \
    && rm -rf /var/lib/apt/lists/*

ENV YARN_CACHE_FOLDER=/usr/local/share/.cache/yarn \
    CHOKIDAR_USEPOLLING=true

WORKDIR /app

COPY package.json yarn.lock ./
RUN yarn install --network-timeout 600000

COPY . .

EXPOSE 8080

# node_modules is replaced by an anonymous volume at runtime (see
# docker-compose.yml) so the host bind mount cannot hide it. Install on first
# boot when that volume is still empty.
CMD ["sh", "-c", "if [ ! -d node_modules/@vue/cli-service ]; then yarn install --network-timeout 600000; fi; exec yarn serve --host 0.0.0.0 --port 8080"]
