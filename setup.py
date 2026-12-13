import sys

from setuptools import Extension, setup


# Keep both kernels' rounding identical to the portable implementations.
setup(ext_modules=[Extension(
    f"rental_abm.{name}",
    [f"src/rental_abm/{name}.c"],
    extra_compile_args=["/fp:strict"] if sys.platform == "win32" else ["-ffp-contract=off"],
    optional=True,
) for name in ("_calendar_accel", "_pricing_accel")])
