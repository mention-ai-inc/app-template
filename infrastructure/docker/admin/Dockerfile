FROM python@sha256:1f3781f578e17958f55ada96c0a827bf279a11e10d6a458ecb8bde667afbb669 AS base

ARG UID=1000
ENV UID=${UID}

RUN \
    groupadd -g $UID engineer && \
    useradd -ms /bin/bash engineer --uid $UID --gid $UID && chown engineer:engineer /home/engineer

RUN apt-get update && apt-get install -y curl && \
    curl -LsSf https://astral.sh/uv/install.sh | sh

COPY control-plane/pyproject.toml /home/engineer/control-plane/pyproject.toml
COPY control-plane/uv.lock /home/engineer/control-plane/uv.lock
COPY control-plane/control_plane/__init__.py /home/engineer/control-plane/control_plane/__init__.py
RUN touch /home/engineer/control-plane/README.md

COPY internal/admin/pyproject.toml /home/engineer/internal/admin/pyproject.toml
COPY internal/admin/uv.lock /home/engineer/internal/admin/uv.lock
RUN \
    cd /home/engineer/internal/admin && \
    touch README.md && mkdir admin && touch admin/__init__.py && \
    /root/.local/bin/uv sync --frozen --no-editable

COPY control-plane/providers /home/engineer/control-plane/providers
RUN for manifest in /home/engineer/control-plane/providers/*/pyproject.toml; do \
        [ -e "$manifest" ] || continue; \
        /root/.local/bin/uv pip install --no-editable --python /home/engineer/internal/admin/.venv "$(dirname "$manifest")"; \
    done

ENV PATH=/home/engineer/.local/bin:/home/engineer/internal/admin/.venv/bin:${PATH}
ENV VIRTUAL_ENV=/home/engineer/internal/admin/.venv

ENV PYTHONWARNINGS="ignore::DeprecationWarning"

COPY --chown=engineer:engineer control-plane/control_plane /home/engineer/internal/admin/.venv/lib/python3.13/site-packages/control_plane
COPY --chown=engineer:engineer internal/admin/admin /home/engineer/internal/admin/.venv/lib/python3.13/site-packages/admin
WORKDIR /home/engineer
RUN mkdir -p internal/admin/data && chown -R engineer:engineer internal/admin/data

ARG FEATURE_ENVIRONMENT=
ENV FEATURE_ENVIRONMENT=${FEATURE_ENVIRONMENT}

USER engineer
