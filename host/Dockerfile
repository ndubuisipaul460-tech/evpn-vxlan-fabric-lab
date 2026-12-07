# Test host: alpine plus the real iputils ping (BusyBox ping has no '-M do' for DF tests)
FROM alpine:3.22
RUN apk add --no-cache iputils iproute2 tcpdump
CMD ["sleep", "infinity"]
