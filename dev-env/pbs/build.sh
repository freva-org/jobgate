#!/usr/bin/env bash
# Build OpenPBS VERSION from source into /opt/pbs (run once, as root, at
# image build). The steps of OpenPBS's INSTALL for Ubuntu 24.04; configure
# is pointed at the system Python, whose headers PBS's hooks link against.
set -euo pipefail
version=${1:?OpenPBS version, e.g. 23.06.06}

build_deps=(gcc g++ make libtool autoconf automake git ca-certificates
    libhwloc-dev libx11-dev libxt-dev libedit-dev libical-dev ncurses-dev
    perl postgresql-server-dev-all python3-dev tcl-dev tk-dev swig
    libexpat-dev libssl-dev libxext-dev libxft-dev libcjson-dev)
runtime=(expat libedit2 postgresql postgresql-contrib sendmail-bin sudo tcl
    tk libical3 libhwloc15 libcjson1 python3 python3-pip iproute2 procps)

apt-get update
apt-get install -y --no-install-recommends "${build_deps[@]}" "${runtime[@]}"
git clone --quiet --depth 1 --branch "v${version}" \
    https://github.com/openpbs/openpbs.git /tmp/openpbs
cd /tmp/openpbs
./autogen.sh
PYTHON=/usr/bin/python3 ./configure --prefix=/opt/pbs --with-python=/usr
make -j"$(nproc)"
make install
/opt/pbs/libexec/pbs_postinstall
# pbs_iff and pbs_rcp authenticate by privileged port: setuid root.
chmod 4755 /opt/pbs/sbin/pbs_iff /opt/pbs/sbin/pbs_rcp

cd /
rm -rf /tmp/openpbs
apt-get purge -y --auto-remove gcc g++ make libtool autoconf automake git swig
rm -rf /var/lib/apt/lists/*
