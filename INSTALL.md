# PyBitmessage Installation Instructions
- Binary (64bit, no separate installation of dependencies required)
    - Windows: https://artifacts.bitmessage.at/winebuild/
    - Linux AppImages: https://artifacts.bitmessage.at/appimage/
    - Linux snaps: https://artifacts.bitmessage.at/snap/
    - Mac (not up to date): https://github.com/Bitmessage/PyBitmessage/releases/tag/v0.6.1
- Source
    `git clone git://github.com/Bitmessage/PyBitmessage.git`

## Notes on the AppImages

The [AppImage](https://docs.appimage.org/introduction/index.html)
is a bundle, built by the
[appimage-builder](https://github.com/AppImageCrafters/appimage-builder) from
the Ubuntu Bionic deb files, the sources and `bitmsghash.so`, precompiled for
3 architectures, using the `packages/AppImage/AppImageBuilder.yml` recipe.

When you run the appimage the bundle is loop mounted to a location like
`/tmp/.mount_PyBitm97wj4K` with `squashfs-tools`.

The appimage name has several informational filds:
```
PyBitmessage-<VERSION>-g<COMMITHASH>[-alpha]-<ARCH>.AppImage
```

E.g. `PyBitmessage-0.6.3.2-ge571ba8a-x86_64.AppImage` is an appimage, built from
the `v0.6` for x86_64 and `PyBitmessage-0.6.3.2-g9de2aaf1-alpha-aarch64.AppImage`
is one, built from some development branch for arm64.

You can also build the appimage with local code. For that you need installed
docker:

```
$ docker build -t bm-appimage -f .buildbot/appimage/Dockerfile .
$ docker run -t --rm -v "$(pwd)"/dist:/out bm-appimage
```

The appimages should be in the dist dir.


## Building from source (Python 3)

PyBitmessage runs headless (daemon + API) on Python 3.10+ (developed and
tested on 3.14). The Qt GUI is still PyQt4 and does not work under Python 3
until its port lands.

System requirements: a C++ compiler and the OpenSSL headers for the
`bitmsghash` proof-of-work extension.

For Debian-based (Ubuntu, Raspbian, others)
```
build-essential libssl-dev
```
For Fedora / RHEL
```
gcc-c++ openssl-devel
```

You can check the Python-level dependencies with:
```
python3 checkdeps.py
```

## uv (recommended)

With [uv](https://docs.astral.sh/uv/) installed, from the source directory:

```
uv sync            # locked dependencies (uv.lock), builds the C extension
uv run python src/bitmessagemain.py -d
```

For development (test suite, linters):
```
uv sync --group dev
uv run pytest tests/
```

## pip venv (daemon):
Create a virtualenv with Python 3
```
python3 -m venv env
```

Activate env
```
source env/bin/activate
```

Build & run pybitmessage
```
pip install .
pybitmessage -d
```

## Alternative way to run PyBitmessage, without installing (this isn't recommended)
run `./start.sh`.
