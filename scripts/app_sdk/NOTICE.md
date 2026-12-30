# RK3506 application SDK

This Linux x86-64 cross SDK targets ARM hard-float applications. It does not include a system image,
the EScreen project, a developer identity, or the complete board SDK. Components remain under their
respective licenses. See `manifest.csv`, `host-manifest.csv`, `licenses/` and `host-licenses/` in this
directory, including the GCC runtime exception and Linux syscall note. GnuTLS includes its upstream public cryptographic
self-test fixtures; these are not application signing credentials and must not be used as identities.

The companion `rk3506-sdk-sources.tar.zst` on the same release contains the component source archives,
patches, build configuration, export scripts and notices. The build uses the following public revisions:

- [SDK manifest](https://github.com/PhageStudioEscreen/sdk/tree/76c0c450194a99b6b110b81183852e4cfb0f06d9)
- [Buildroot, including toolchain wrapper and package recipes](https://github.com/PhageStudioEscreen/buildroot/tree/5c723f9dc33ca47207627a3c08fe62da4ff73508)
- [Linux UAPI header sources](https://github.com/PhageStudioEscreen/kernel/tree/58d56f50f417d6dc9adb417ec9eadc6d125491ad)

The application SDK is a separate download from the firmware source seed. BoardDuet verifies the binary
archive against the SHA-256 and byte length in its distribution manifest before importing a new volume.
