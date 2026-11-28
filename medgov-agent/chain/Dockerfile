# MultiChain 2.3.3 Community (the version used throughout the course), x86-64 build.
# On Apple Silicon it runs under amd64 emulation, so stream filters get longer time limits in chain.sh.
FROM --platform=linux/amd64 ubuntu:22.04
RUN apt-get update \
 && apt-get install -y --no-install-recommends wget ca-certificates \
 && rm -rf /var/lib/apt/lists/*
RUN cd /tmp \
 && wget -q https://www.multichain.com/download/multichain-2.3.3.tar.gz \
 && tar -xzf multichain-2.3.3.tar.gz \
 && mv multichain-2.3.3/multichaind multichain-2.3.3/multichain-cli multichain-2.3.3/multichain-util /usr/local/bin/ \
 && rm -rf /tmp/multichain-2.3.3*
CMD ["sleep", "infinity"]
