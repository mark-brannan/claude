"""File names shaped like a credential: the Stop hook keeps them off a remote, the view server never sends one.

Basename globs, any case, then directories whose whole content is secret by convention. The shapes are
grind's held-back set.
"""

from __future__ import annotations

import fnmatch

SECRET_NAMES = (
    ".env", ".env.*", ".envrc", "*.pem", "*.key", "*.p12", "*.pfx", "*.p8", "*.jks",
    "*.keystore", "*.ppk", "id_rsa*", "id_dsa*", "id_ecdsa*", "id_ed25519*", ".netrc",
    ".npmrc", ".pypirc", ".git-credentials", ".pgpass", ".htpasswd", "credentials",
    "credentials.json", "kubeconfig", "*secret*.json", "service-account*.json", "*.tfvars",
    "terraform.tfstate*",
)
SECRET_DIRS = ("secrets", ".aws")


def secret_shaped(path: str) -> bool:
    """Whether a ``/``-separated path looks like a credential (SECRET_NAMES)."""
    parts = path.lower().split("/")
    name = parts[-1]
    if any(d in SECRET_DIRS for d in parts[:-1]) or parts[-2:] == [".docker", "config.json"]:
        return True
    if name.startswith("id_") and name.endswith(".pub"):
        return False  # the public half of an ssh key pair; the name globs only
    if name in (".env.example", ".env.sample", ".env.template"):
        return False  # a committed placeholder, not the values
    return any(fnmatch.fnmatchcase(name, pat) for pat in SECRET_NAMES)
