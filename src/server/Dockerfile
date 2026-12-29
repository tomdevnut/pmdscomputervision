FROM python:3.12-slim

# Shared libraries that Open3D and the CAD kernel load at runtime.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
       libegl1 libgfortran5 libgl1 libglib2.0-0 libgomp1 libidn2-0 libusb-1.0-0 libx11-6 \
       libxext6 libxrender1 \
    && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /bin/uv
WORKDIR /srv
ENV UV_NO_CACHE=1 UV_COMPILE_BYTECODE=1 PATH="/srv/.venv/bin:$PATH"

# Dependencies first: they change rarely and take minutes to install.
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --extra backend --no-install-project
COPY cadmatch cadmatch
COPY app app
RUN uv sync --frozen --no-dev --extra backend

RUN useradd --system --create-home worker
USER worker
HEALTHCHECK --interval=60s --timeout=10s --start-period=90s CMD ["python", "-m", "app.health"]
CMD ["python", "-m", "app.worker"]
