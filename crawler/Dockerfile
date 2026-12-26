FROM ghcr.io/openzim/zimit:3.2.0
COPY proxy.py runner.py /runner/
HEALTHCHECK --interval=30s --timeout=5s CMD find /tmp/alive -mmin -1 | grep -q . || pgrep -x zimit || pgrep -f zimit
ENTRYPOINT []
CMD ["python3", "-u", "/runner/runner.py"]
