"""Optional Apple Metal starting estimates for the matched-household income solve."""
import logging
import os
import platform
import sys
from functools import lru_cache

import numpy as np

_LOG = logging.getLogger(__name__)


# The shader only proposes where to search. The utility and the reported dollars
# are always evaluated by the original double-precision CPU calculation.
_SOURCE = """
#include <metal_stdlib>
using namespace metal;
kernel void spending_hint(device const float *fields [[buffer(0)]],
                          device float *result [[buffer(1)]],
                          uint row [[thread_position_in_grid]], uint n [[threads_per_grid]]) {
    device const float *a = fields + row;
    float k=a[0], amenity=a[n], other=a[2*n], commute=a[3*n], reference=a[4*n];
    float exponent=a[5*n], sensitivity=a[6*n], expenses=a[7*n], rent=a[8*n];
    float high=a[9*n], quality=a[10*n], intercept=a[11*n], lower=a[12*n], upper=a[13*n];
    float knot=a[14*n], weight=a[15*n], softness=a[16*n], target=a[17*n];
    float low=0;
    for (uint round=0; round<22; ++round) {
        float spending=(low+high)*0.5f, ratio=(spending+rent+expenses)/reference;
        float x=log(ratio);
        float center=clamp(intercept+lower*min(x,knot)+upper*max(0.f,x-knot),1.f,10.f);
        float value=k*log(spending)+amenity*pow(ratio,exponent)+other
            -commute*log(1.f+sensitivity*ratio)+weight*(quality-center)/(quality+softness);
        if (value<target) low=spending; else high=spending;
    }
    result[row]=(low+high)*0.5f;
}
"""


@lru_cache(maxsize=1)
def _pipeline(pid):
    # Each process owns its Metal queue. Import lazily on supported machines.
    try:
        import Metal
        import objc
    except ImportError:
        return None
    device = Metal.MTLCreateSystemDefaultDevice()
    if device is None:
        return None
    library, _ = device.newLibraryWithSource_options_error_(_SOURCE, None, None)
    if library is None:
        return None
    function = library.newFunctionWithName_("spending_hint")
    pipeline, _ = device.newComputePipelineStateWithFunction_error_(function, None)
    queue = device.newCommandQueue()
    if pipeline is None or queue is None:
        return None
    return Metal, objc, device, pipeline, queue


def spending_hint(terms, high, target):
    """Return one rough spending estimate per row, or None for the CPU solver."""
    if (len(high) < 32768 or sys.platform != "darwin" or platform.machine() != "arm64"
            or os.environ.get("RENTAL_ABM_METAL", "auto").lower() in ("0", "off")):
        return None
    try:
        context = _pipeline(os.getpid())
        if context is None:
            return None
        Metal, objc, device, pipeline, queue = context
        with objc.autorelease_pool(), np.errstate(over="ignore", invalid="ignore"):
            # Columns are contiguous across households for adjacent GPU threads.
            fields = np.empty((18, len(high)), dtype=np.float32)
            fields[:9] = terms[:9]
            fields[9] = high
            fields[10:17] = terms[9:]
            fields[17] = target
            if not np.isfinite(fields).all():
                return None
            shared = Metal.MTLResourceStorageModeShared
            inputs = device.newBufferWithBytes_length_options_(
                memoryview(fields).cast("B"), fields.nbytes, shared)
            size = len(high) * fields.itemsize
            output = device.newBufferWithLength_options_(size, shared)
            if inputs is None or output is None:
                return None
            command = queue.commandBuffer()
            encoder = command.computeCommandEncoder()
            encoder.setComputePipelineState_(pipeline)
            encoder.setBuffer_offset_atIndex_(inputs, 0, 0)
            encoder.setBuffer_offset_atIndex_(output, 0, 1)
            group = min(128, pipeline.maxTotalThreadsPerThreadgroup())
            encoder.dispatchThreads_threadsPerThreadgroup_(
                Metal.MTLSizeMake(len(high), 1, 1), Metal.MTLSizeMake(group, 1, 1))
            encoder.endEncoding()
            command.commit()
            command.waitUntilCompleted()
            if command.status() != Metal.MTLCommandBufferStatusCompleted:
                return None
            return np.frombuffer(output.contents().as_buffer(size), np.float32).astype(float)
    # An unavailable driver, device allocation or bridge method only affects
    # acceleration. Callers still have all inputs for the full CPU calculation.
    except Exception:
        # PyObjC driver exceptions also derive directly from Exception.
        _LOG.debug("Metal welfare acceleration unavailable", exc_info=True)
        return None
