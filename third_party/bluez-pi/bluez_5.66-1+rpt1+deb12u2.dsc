-----BEGIN PGP SIGNED MESSAGE-----
Hash: SHA512

Format: 3.0 (quilt)
Source: bluez
Binary: libbluetooth3, libbluetooth-dev, bluetooth, bluez, bluez-cups, bluez-obexd, bluez-meshd, bluez-hcidump, bluez-test-tools, bluez-test-scripts, bluez-source
Architecture: linux-any all
Version: 5.66-1+rpt1+deb12u2
Maintainer: Debian Bluetooth Maintainers <team+pkg-bluetooth@tracker.debian.org>
Uploaders: Nobuhiro Iwamatsu <iwamatsu@debian.org>
Homepage: http://www.bluez.org
Standards-Version: 4.6.1
Vcs-Browser: https://salsa.debian.org/bluetooth-team/bluez
Vcs-Git: https://salsa.debian.org/bluetooth-team/bluez.git
Build-Depends: debhelper-compat (= 13), flex, bison, libdbus-1-dev (>= 1.6), libglib2.0-dev, libdw-dev, libudev-dev, libreadline-dev, libical-dev, libasound2-dev, libell-dev (>= 0.39), libjson-c-dev (>= 0.13), python3-docutils, udev, check <!nocheck>, systemd
Package-List:
 bluetooth deb admin optional arch=all
 bluez deb admin optional arch=linux-any
 bluez-cups deb admin optional arch=linux-any
 bluez-hcidump deb admin optional arch=linux-any
 bluez-meshd deb admin optional arch=linux-any
 bluez-obexd deb admin optional arch=linux-any
 bluez-source deb admin optional arch=all
 bluez-test-scripts deb admin optional arch=all
 bluez-test-tools deb admin optional arch=linux-any
 libbluetooth-dev deb libdevel optional arch=linux-any
 libbluetooth3 deb libs optional arch=linux-any
Checksums-Sha1:
 2ca5b7d1633695d39a69bbfefd5c0fe97d47c79a 1837964 bluez_5.66.orig.tar.xz
 38bd800a0c76ded1afd10b93b784d5cb4478e76e 44956 bluez_5.66-1+rpt1+deb12u2.debian.tar.xz
Checksums-Sha256:
 a231fb9d151780edf6d2536c81914e2dbd3daa36b68f486badaf98a7f34021e4 1837964 bluez_5.66.orig.tar.xz
 73774e687c0c6960d194b37e8a9b7ef47ce0e54beaaec690cafee499e110ad45 44956 bluez_5.66-1+rpt1+deb12u2.debian.tar.xz
Files:
 bbb7f207b9c5a5e64e0e71aab9730b54 1837964 bluez_5.66.orig.tar.xz
 3ce7397cda1d145259237a3f3cf2ae83 44956 bluez_5.66-1+rpt1+deb12u2.debian.tar.xz

-----BEGIN PGP SIGNATURE-----

iQFKBAEBCgA0FiEESAIDyRDaKQxE9wTWpByCiFSEpSUFAmadV9EWHHNlcmdlQHJh
c3BiZXJyeXBpLmNvbQAKCRCkHIKIVISlJWDwCACfzhlwBw/6TerMpjgzcrO9EHR7
fnAnUeLxldMWicscZDBa8JKi3RhXlFOqD4XFgWdEV6Zru3kOdGM9CrshyX74dbtw
lB/qBE+2nAltBuUP2Sjt07zGWG5/hInWLt4uxL91+h9CJrIjQvJ5w7mi5JqaOeXR
xzpO18RCdY5mP40+vLDhEzy8RNsKYePuWPnmZCdCu1Y/4Vb5HdciF2NOJ3q2ExcM
L296bCGhbqLvv75x6rRLLZ0Kx3JFydrVA5u9BHf6WsFD86blcW8LSpvu4ikff5DS
Ag1XlgCeeP0RK5QjH93iOgX2M2+Fkl+zuyzrex1P8IBlFzcRRdiOol6+ypzR
=te+5
-----END PGP SIGNATURE-----
