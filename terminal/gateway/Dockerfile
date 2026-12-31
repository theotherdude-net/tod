FROM debian:13-slim
RUN apt-get update && apt-get install -y --no-install-recommends openssh-server ca-certificates \
    && rm -f /etc/ssh/ssh_host_* && rm -rf /var/lib/apt/lists/* \
    && useradd -m -s /bin/sh -u 12005 tod && passwd -d tod && mkdir -p /run/sshd
COPY tod /usr/local/bin/tod
COPY sshd_config /etc/ssh/tod_config
ENTRYPOINT ["/usr/sbin/sshd","-D","-e","-f","/etc/ssh/tod_config"]
