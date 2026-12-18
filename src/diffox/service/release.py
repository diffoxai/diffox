"""The release this installation is, named `v<major>.<minor>`, or `None` where nobody named it.

The deploy names a release BEFORE it builds the wheel, writes the name into the package as `release.txt` beside this
module, and the job that tags the served commit afterwards is handed that same name and mints no other. So the name a
console shows and the tag on the commit are one value, resolved once.

`None` IS AN ANSWER OF ITS OWN, and it is not "v0.0" or "unknown": a checkout, a wheel built by hand, CI's own wheel
and the public tree carry no file, and a console says nothing about a release rather than something false.

A FILE THAT IS THERE AND IS NO RELEASE NAME IS SAID on the service's error stream and is then no name, rather than a
reason for the service not to start: a release's name is not worth stopping reviews for. Who hears it is the deploy,
which asks the restarted box for `GET /api/v1/meta` and goes red on any answer but the name it wrote, so a damaged file
never ships quietly. The console builds a link from the name, so only the shape the deploy writes, `v<major>.<minor>`,
is ever answered.
"""
from __future__ import annotations

import re
import sys
from importlib import resources
from typing import Optional

#: The file the deploy writes into the package, beside this module.
FILE = "release.txt"
#: The one shape a release is named in: the deploy counts no tag of any other shape as a release.
_NAME = re.compile(r"v[0-9]{1,6}\.[0-9]{1,6}")


def _file():
    """Where the name is in this installation: beside this module, in the package."""
    return resources.files("diffox.service").joinpath(FILE)


def packaged() -> Optional[str]:
    """The release name this installation carries, or `None` where it carries none."""
    found = _file()
    if not found.is_file():
        return None
    try:
        text = found.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError) as broken:
        print(f"release: {FILE} is present and unreadable, no release is named: {type(broken).__name__}",
              file=sys.stderr)
        return None
    if _NAME.fullmatch(text) is None:
        print(f"release: {FILE} holds no release name ({len(text)} characters), no release is named", file=sys.stderr)
        return None
    return text
