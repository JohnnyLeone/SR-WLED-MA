ARG BUILD_FROM
FROM $BUILD_FROM

# Install deps for squeezelite build
RUN apk add --no-cache git build-base alsa-lib-dev flac-dev libmad-dev libvorbis-dev libfaad2-dev libmpg123-dev libopus-dev opusfile-dev soxr-dev avahi-dev libconfig-dev pcre2-dev

# Build squeezelite
RUN git clone https://github.com/ralph-irving/squeezelite.git && \
    cd squeezelite && \
    make -j4 OPTS="-DNO_FAAD" && \
    cp squeezelite /usr/bin/ && \
    cd .. && rm -rf squeezelite

RUN apk add --no-cache python3 py3-pip py3-numpy py3-scipy

COPY run.sh /
COPY wled_sync.py /

RUN chmod a+x /run.sh

CMD [ "/run.sh" ]
