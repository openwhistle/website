# openwhistle.net (docs-tech/specs/2026-10-09-website-p4-design.md). Build: docker build -f website/Dockerfile .
# The site is built once on the build platform; the per-architecture stage only copies files.
FROM --platform=$BUILDPLATFORM python:3.15-slim@sha256:08a4c22c92b79ec821a7ad49768480039ee5b7accac3955228e75366e30abc8e AS site
COPY --from=ghcr.io/astral-sh/uv:0.13.13@sha256:b22461f453ec935bce4a4c3f81f6a0b108868936a28d19ba268187a561bb27af /uv /usr/local/bin/uv
# git: the sitemap's lastmod is each source's last commit (scripts/build_site.py lastmod()).
RUN apt-get update && apt-get install -y --no-install-recommends git && rm -rf /var/lib/apt/lists/*
WORKDIR /src
COPY pyproject.toml uv.lock ./
RUN uv export --frozen --only-group site --no-emit-project -o /tmp/requirements.txt \
    && uv pip install --system --no-cache -r /tmp/requirements.txt
COPY . .
# The app release the site documents: a directory in the context that the workflow filled
# (scripts/release_source.py --relative). Unset, the build fetches the latest release itself.
ARG OW_APP_SOURCE
# /security.json as the workflow fetched it with its token (scripts/security_feed.py). Unset, the
# build asks the GitHub API itself.
ARG OW_SECURITY_FEED
RUN git config --global --add safe.directory /src \
    && python scripts/build_site.py --out /out/site \
    && python scripts/package_site.py /out/site /out/redirects.map

FROM docker.io/nginxinc/nginx-unprivileged:alpine@sha256:b5047b9b76845eac124358373c6852377c52e4b05834a47647e955dd91cb8f1e
USER root
# nginx.conf loads no dynamic module and nothing runs curl; both only carry libs with CVEs (tiff via
# image-filter, brotli-libs via libcurl and freetype). Trivy flagged curl and brotli-libs on 2026-10-27.
# The base digest's own packages lag Alpine: on 2026-11-30 its newest build still had musl 1.2.6-r2 and
# zlib 1.3.2-r0, two HIGH CVEs Alpine had fixed. Upgrade them in the image instead of waiting on upstream.
RUN apk upgrade --no-cache
RUN apk del --no-cache nginx-module-geoip nginx-module-image-filter nginx-module-njs nginx-module-xslt curl \
    && rm -f /etc/nginx/conf.d/default.conf && rm -rf /usr/share/nginx/html/*
COPY website/nginx.conf /etc/nginx/nginx.conf
COPY --from=site /out/redirects.map /etc/nginx/redirects.map
COPY --from=site /out/site /usr/share/nginx/html
RUN chmod -R a+rX /usr/share/nginx/html /etc/nginx \
    && mkdir -p /usr/share/nginx/private \
    && chmod 0755 /usr/share/nginx/private
USER 101
EXPOSE 8080
# No entrypoint scripts: their stdout would mix into the counter log.
ENTRYPOINT ["nginx", "-g", "daemon off;"]
CMD []
