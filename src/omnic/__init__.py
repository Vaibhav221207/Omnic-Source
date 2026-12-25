"""Omnic: run one program made of blocks in several languages."""

__version__ = "0.8.0"

# Version of the JSON interface that editors and scripts rely on
# (`omnic inspect --json`, `omnic run --events`, `omnic doctor --json`).
# It changes only when a field is removed or changes meaning.
INTERFACE_VERSION = 1

__all__ = ["__version__", "INTERFACE_VERSION"]
