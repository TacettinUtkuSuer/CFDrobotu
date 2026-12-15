# CFD_ENGINE sabit motor: OpenFOAM ESI v2406 + OpenCASCADE/OSMesa + Python araclari
FROM opencfd/openfoam-default:2406

USER root
ENV DEBIAN_FRONTEND=noninteractive \
    OMPI_ALLOW_RUN_AS_ROOT=1 \
    OMPI_ALLOW_RUN_AS_ROOT_CONFIRM=1 \
    OMPI_MCA_btl_vader_single_copy_mechanism=none \
    PYVISTA_OFF_SCREEN=true \
    MPLBACKEND=Agg \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    VIRTUAL_ENV=/opt/venv \
    PATH=/opt/venv/bin:$PATH

RUN (apt-get update || true) && apt-get install -y --no-install-recommends \
        python3 python3-venv python3-pip \
        libgl1 libglu1-mesa libxrender1 libxmu6 libxi6 libosmesa6 xvfb \
        libxcursor1 libxft2 libxinerama1 libxkbcommon0 libegl1 \
    && rm -rf /var/lib/apt/lists/*

# Istege bagli kurumsal kok sertifikalari (SSL denetimli sirket aglari icin): docker/certs/*.crt
COPY docker/certs/ /usr/local/share/ca-certificates/cfd/
RUN find /usr/local/share/ca-certificates/cfd -type f ! -name '*.crt' -delete; update-ca-certificates >/dev/null 2>&1 || true
ENV PIP_CERT=/etc/ssl/certs/ca-certificates.crt \
    REQUESTS_CA_BUNDLE=/etc/ssl/certs/ca-certificates.crt \
    SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt

COPY requirements.txt /tmp/requirements.txt
RUN python3 -m venv /opt/venv \
    && pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir -r /tmp/requirements.txt

COPY entrypoint.sh /usr/local/bin/cfd-entrypoint.sh
RUN sed -i 's/\r$//' /usr/local/bin/cfd-entrypoint.sh && chmod +x /usr/local/bin/cfd-entrypoint.sh

WORKDIR /workspace
EXPOSE 8501
ENTRYPOINT ["/usr/local/bin/cfd-entrypoint.sh"]
CMD []
