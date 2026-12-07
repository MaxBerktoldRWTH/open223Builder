"""Compatibility entry point: ``python -m open223Builder.validation`` (moved to ``core.validation``)."""
import sys

from open223Builder.core import validation as _validation

if __name__ == "__main__":
    sys.exit(_validation.main())
else:
    sys.modules[__name__] = _validation
