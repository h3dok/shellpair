# `dev`: the dependencies only; the dev stack mounts the sources and runs `next dev`.
FROM node:26-slim AS dev

# Node 25+ no longer bundles corepack.
RUN npm install -g corepack && corepack enable
ENV NEXT_TELEMETRY_DISABLED=1
WORKDIR /app
COPY package.json pnpm-lock.yaml pnpm-workspace.yaml ./
RUN corepack install && pnpm install --frozen-lockfile
EXPOSE 3000
CMD ["pnpm", "dev", "-H", "0.0.0.0"]

# The real instance (the default target): the app is built into the image, so a new container
# answers as soon as it starts and an update does not leave the page down while it builds.
FROM dev
COPY . .
# The API address the build puts into the rewrites (`next.config.ts`); the same in every stack.
ENV BACKEND_URL=http://localhost:8000
RUN pnpm build
CMD ["pnpm", "start"]
