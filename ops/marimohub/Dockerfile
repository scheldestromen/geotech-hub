# The marimohub server image plus the docker CLI, which the docker compute
# backend shells out to. The daemon is the host's, reached through the mounted socket.
ARG MARIMOHUB_VERSION=0.7.4
FROM ghcr.io/marimo-team/marimohub:${MARIMOHUB_VERSION}

COPY --from=docker:29-cli /usr/local/bin/docker /usr/local/bin/docker
