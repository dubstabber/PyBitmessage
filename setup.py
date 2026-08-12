#!/usr/bin/env python3
"""Build script for PyBitmessage.

All static packaging metadata lives in ``pyproject.toml`` (PEP 621). Only
what cannot be expressed there remains here:

* the C proof-of-work extension ``bitmsghash``;
* the freedesktop ``data_files`` (menu entry + icons) and the build-time
  preparation of the icon copies they reference. The old code prepared the
  icons in a custom ``install`` command, which never runs in PEP 517
  wheel builds -- prepare them at build time instead.
"""

import os
import shutil

from setuptools import Extension, setup

ICONS = (
    ('desktop/can-icon.svg', 'desktop/icons/scalable/pybitmessage.svg'),
    ('desktop/icon24.png', 'desktop/icons/24x24/pybitmessage.png'),
)


def prepare_icons():
    """Create the generated icon copies the data_files point at"""
    here = os.path.abspath(os.path.dirname(__file__))
    for source, target in ICONS:
        source = os.path.join(here, source)
        target = os.path.join(here, target)
        if os.path.isfile(source):
            os.makedirs(os.path.dirname(target), exist_ok=True)
            shutil.copyfile(source, target)


if __name__ == '__main__':
    prepare_icons()
    setup(
        ext_modules=[
            Extension(
                'pybitmessage.bitmsghash.bitmsghash',
                sources=['src/bitmsghash/bitmsghash.cpp'],
                libraries=['pthread', 'crypto'],
            ),
        ],
        data_files=[
            ('share/applications/',
             ['desktop/pybitmessage.desktop']),
            ('share/icons/hicolor/scalable/apps/',
             ['desktop/icons/scalable/pybitmessage.svg']),
            ('share/icons/hicolor/24x24/apps/',
             ['desktop/icons/24x24/pybitmessage.png']),
        ],
    )
