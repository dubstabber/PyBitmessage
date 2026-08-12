# A container for the headless PyBitmessage daemon (Python 3.14 + uv)

FROM python:3.14-slim-bookworm AS builder

COPY --from=ghcr.io/astral-sh/uv:0.11 /uv /usr/local/bin/uv

# C++ toolchain + OpenSSL headers for the bitmsghash PoW extension
RUN apt-get update && apt-get install -yq \
    --no-install-suggests --no-install-recommends \
    build-essential libssl-dev \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY . /app

# Use the image's CPython 3.14 instead of downloading a managed build
ENV UV_PYTHON_DOWNLOADS=never

# The json extra provides jsonrpclib-pelix: launcher.sh switches the
# API to apivariant=json (the old image pip2-installed jsonrpclib)
RUN uv sync --frozen --no-dev --no-editable --extra json


FROM python:3.14-slim-bookworm

EXPOSE 8444 8442

ENV HOME=/home/bitmessage
ENV BITMESSAGE_HOME=${HOME}
ENV PATH="/app/.venv/bin:${PATH}"

COPY --from=builder /app/.venv /app/.venv
COPY packages/docker/launcher.sh /usr/bin/

# Create a user
RUN useradd -r -m -d ${HOME} bitmessage
USER bitmessage
WORKDIR ${HOME}

# Generate default config (the -t run stops itself), but don't keep
# anything else
RUN pybitmessage -t \
    && rm -f knownnodes.dat messages.dat debug.log singleton.lock

ENTRYPOINT ["launcher.sh"]
# -f, not -d: detaching would leave the fork grandfather as PID 1, where
# a default-disposition SIGTERM is ignored by the kernel, so `docker stop`
# could only ever SIGKILL the container and no clean shutdown ran.
CMD ["-f"]
