ARG BASE
FROM ${BASE}
COPY --chmod=0555 verify /opt/team-room/verify
USER 65532:65532
ENTRYPOINT ["/opt/team-room/verify"]
