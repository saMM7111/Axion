FROM node:24-bookworm-slim@sha256:57701ab7c5e907b8a28c043c4ae5dad66156fc2016bc05602f07d688cf2c0202 AS dashboard
WORKDIR /build
COPY dashboard/package.json dashboard/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY dashboard/index.html dashboard/tsconfig.json dashboard/vite.config.mjs ./
COPY dashboard/src ./src
RUN npm run build

FROM ghcr.io/astral-sh/uv:0.10.4@sha256:4cac394b6b72846f8a85a7a0e577c6d61d4e17fe2ccee65d9451a8b3c9efb4ac AS uv

FROM python:3.13-slim-bookworm@sha256:e7eb637a371cde6969075753238611dfda78dc9eeea4b5790708ebf4f1addee7 AS python-base
WORKDIR /app

FROM python-base AS dependencies
COPY --from=uv /uv /usr/local/bin/uv
COPY .python-version pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --extra server --no-python-downloads

FROM python-base
ENV PATH="/app/.venv/bin:${PATH}" PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    APP_HOST=0.0.0.0 APP_PORT=8000 AXION_RUN_DIR=/var/lib/axion
# The Linux SUMO wheel links X11 and OpenGL libraries even in headless mode.
RUN sed -i \
        -e 's|http://deb.debian.org/debian-security|https://snapshot.debian.org/archive/debian-security/20261220T000000Z|' \
        -e 's|http://deb.debian.org/debian$|https://snapshot.debian.org/archive/debian/20261220T000000Z|' \
        -e '/^Signed-By:/a Check-Valid-Until: no' /etc/apt/sources.list.d/debian.sources \
    && apt-get -o APT::Update::Error-Mode=any -o Acquire::Retries=3 update \
    && apt-get install -y --no-install-recommends libatomic1 libexpat1 libgl1 libx11-6 libxext6 libxrender1 \
    && rm -rf /var/lib/apt/lists/* \
    && install -d -o 10001 -g 10001 /var/lib/axion
COPY --from=dependencies /app/.venv ./.venv
COPY --from=dashboard /build/dist ./dashboard/dist
COPY pyproject.toml ./
COPY axion ./axion
COPY scenarios/four_way ./scenarios/four_way
COPY scenarios/grid ./scenarios/grid
USER 10001:10001
EXPOSE 8000
CMD ["python", "-m", "axion.api"]
