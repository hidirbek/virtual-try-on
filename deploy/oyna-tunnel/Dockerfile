# The meeting point between the web server and the office computer.
# It runs an SSH daemon that lets exactly one thing happen: the office computer's key may
# open port 8100 inside this container. No shell, no passwords, no other forwarding.
FROM alpine:3

RUN apk add --no-cache openssh-server \
 && adduser -D -s /sbin/nologin tunnel \
 # a freshly made account is "locked", and sshd refuses locked accounts even with a key
 && echo 'tunnel:*' | chpasswd -e \
 && mkdir -p /run/sshd

COPY sshd_config /etc/ssh/sshd_config
COPY entrypoint.sh /entrypoint.sh
RUN chmod 755 /entrypoint.sh

EXPOSE 2222
ENTRYPOINT ["/entrypoint.sh"]
