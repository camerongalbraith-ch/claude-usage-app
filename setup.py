"""
py2app build configuration for Claude Usage menu bar app.

Usage:
    python setup.py py2app

Or just run:
    ./build_app.sh
"""

from setuptools import setup

APP = ["menu_bar.py"]

OPTIONS = {
    "argv_emulation": False,
    "plist": {
        # LSUIElement = True → background app: appears only in the menu bar,
        # no Dock icon, no app switcher entry.
        "LSUIElement": True,
        "CFBundleName": "Claude Usage",
        "CFBundleDisplayName": "Claude Usage",
        "CFBundleIdentifier": "com.claudeusage.menubar",
        "CFBundleVersion": "1.0.0",
        "CFBundleShortVersionString": "1.0",
        "NSHumanReadableCopyright": "",
        # Allow outbound HTTPS to claude.ai
        "NSAppTransportSecurity": {
            "NSAllowsArbitraryLoads": True,
        },
    },
    "packages": [
        "rumps",
        "requests",
        "certifi",
        "charset_normalizer",
        "idna",
        "urllib3",
    ],
    "includes": ["claude_usage"],
}

setup(
    app=APP,
    name="Claude Usage",
    data_files=[],
    options={"py2app": OPTIONS},
    setup_requires=["py2app"],
)
