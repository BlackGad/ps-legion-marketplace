# Legion's paths start empty, whatever the base image holds there.
RUN rm -rf /opt/legion /work && mkdir -p /opt/legion

# Both coding tools stay on the versions installed here: self-updates are off.
COPY check.sh /opt/legion/check.sh
RUN /bin/sh -e /opt/legion/check.sh prepare
ENV DISABLE_AUTOUPDATER=1 \
    DISABLE_TELEMETRY=1

# The member skills, session-start hooks and the code they import sit together at a path that exists inside the container.
# The hooks are registered into a guest account when its plugin is installed there (see the qualification notes).
COPY skills /opt/legion/plugin/skills
COPY hooks /opt/legion/plugin/hooks
COPY plugin.json /opt/legion/plugin/plugin.json
COPY legion /opt/legion/plugin/src/legion
COPY guest.py /opt/legion/guest.py

HEALTHCHECK NONE
ENTRYPOINT []
LABEL devcontainer.metadata='[{"remoteUser": "member"}]'
USER member
WORKDIR /work
ENV HOME=/home/member PATH=/usr/local/bin:/usr/bin:/bin
RUN ["/usr/bin/env", "-i", "HOME=/home/member", "PATH=/usr/local/bin:/usr/bin:/bin", "/bin/sh", "-e", "/opt/legion/check.sh", "verify"]
