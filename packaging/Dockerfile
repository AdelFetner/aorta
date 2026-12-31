# The image holds the program and a C library, and no shell. Build it from the files of a release:
#   packaging/build.sh
#   docker buildx build -f packaging/Dockerfile --platform linux/amd64,linux/arm64 -t aorta .
FROM --platform=$BUILDPLATFORM debian:12-slim AS unpack
ARG TARGETARCH
COPY dist/*.tar.gz /
RUN mkdir -p /out/data && tar -xzf /aorta-*-linux-$(echo $TARGETARCH | sed s/amd64/x64/).tar.gz -C /out --strip-components=1

FROM gcr.io/distroless/base-debian12:nonroot
COPY --from=unpack /out/aorta /usr/local/bin/aorta
COPY --from=unpack /out/examples/docker.toml /etc/aorta/aorta.toml
COPY --from=unpack /out/LICENSE /out/THIRD-PARTY-NOTICES.txt /usr/share/doc/aorta/
COPY --from=unpack --chown=nonroot /out/data /data
VOLUME /data
EXPOSE 1883 8080 5683/udp
ENTRYPOINT ["/usr/local/bin/aorta"]
CMD ["/etc/aorta/aorta.toml"]
