# voltems.pl: static site (D-148). Build context = repository root:
#   docker build -f site/Dockerfile -t voltems-site .
# Coolify: build pack "Dockerfile", base directory "/", Dockerfile location "/site/Dockerfile".
# Optional build arg CF_BEACON_TOKEN adds the cookieless Cloudflare Web Analytics beacon.

FROM node:24-alpine AS build
# sim/pack.py zips the simulator's Python (standard library only); the wheels come from the
# Pyodide CDN during the build, checked against pyodide-lock.json (site/scripts/pyodide.ts).
RUN apk add --no-cache python3
WORKDIR /repo
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY custom_components custom_components
COPY sim sim
COPY frontend frontend
COPY site site
ARG CF_BEACON_TOKEN=""
ENV CF_BEACON_TOKEN=${CF_BEACON_TOKEN}
RUN npm run site:build

FROM nginx:1.29-alpine
COPY site/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /repo/dist/site /usr/share/nginx/html
EXPOSE 80
HEALTHCHECK --interval=30s --timeout=3s CMD wget -qO- http://127.0.0.1/healthz || exit 1
