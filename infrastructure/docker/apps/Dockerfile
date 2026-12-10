# python 3.13 slim
FROM python@sha256:1f3781f578e17958f55ada96c0a827bf279a11e10d6a458ecb8bde667afbb669 AS base

ARG APP
ENV SERVICE=${APP}
ARG UID=1000
ENV UID=${UID}

RUN \
    groupadd -g $UID engineer && \
    useradd -ms /bin/bash engineer --uid $UID --gid $UID && chown engineer:engineer /home/engineer

RUN apt-get update && apt-get install -y curl && \
    curl -LsSf https://astral.sh/uv/install.sh | sh

COPY control-plane/pyproject.toml /home/engineer/control-plane/pyproject.toml
COPY control-plane/control_plane/__init__.py /home/engineer/control-plane/control_plane/__init__.py
RUN touch /home/engineer/control-plane/README.md
COPY library/pyproject.toml /home/engineer/library/pyproject.toml
COPY library/library/__init__.py /home/engineer/library/library/__init__.py
RUN touch /home/engineer/library/README.md

COPY apps/${APP}/pyproject.toml /home/engineer/apps/${APP}/pyproject.toml
COPY apps/${APP}/uv.lock /home/engineer/apps/${APP}/uv.lock
RUN \
    cd /home/engineer/apps/${APP} && \
    touch README.md && mkdir ${APP}_app && touch ${APP}_app/__init__.py && \
    /root/.local/bin/uv sync --frozen --no-editable

COPY control-plane/providers /home/engineer/control-plane/providers
RUN for manifest in /home/engineer/control-plane/providers/*/pyproject.toml; do \
        [ -e "$manifest" ] || continue; \
        /root/.local/bin/uv pip install --no-editable \
            --python /home/engineer/apps/${APP}/.venv "$(dirname "$manifest")"; \
    done

ENV PATH=/home/engineer/.local/bin:/home/engineer/apps/${APP}/.venv/bin:${PATH}
ENV VIRTUAL_ENV=/home/engineer/apps/${APP}/.venv
ENV PYTHONWARNINGS="ignore::DeprecationWarning"

COPY --chown=engineer:engineer apps/${APP}/README.md /home/engineer/apps/${APP}/README.md
COPY --chown=engineer:engineer apps/${APP}/${APP}_app /home/engineer/apps/${APP}/${APP}_app
COPY --chown=engineer:engineer apps/${APP}/${APP}_app /home/engineer/apps/${APP}/.venv/lib/python3.13/site-packages/${APP}_app
COPY --chown=engineer:engineer control-plane/control_plane /home/engineer/apps/${APP}/.venv/lib/python3.13/site-packages/control_plane
COPY --chown=engineer:engineer library/library /home/engineer/apps/${APP}/.venv/lib/python3.13/site-packages/library
WORKDIR /home/engineer/apps/${APP}

ARG FEATURE_ENVIRONMENT=
ENV FEATURE_ENVIRONMENT=${FEATURE_ENVIRONMENT}

USER engineer
CMD ["python", "-m", "http.server", "8080"]
