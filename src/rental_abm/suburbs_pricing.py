"""Bounded, nonlinear suburbs/city rent ratio calibrated to two anchors."""
import math


def rent_ratio(occupancy, economy):
    e=economy
    if not math.isfinite(occupancy) or not 0 <= occupancy <= 1:
        raise ValueError('occupancy must be between zero and one')
    if occupancy==0:return e.suburbs_ratio_max
    if occupancy==1:return e.suburbs_ratio_min
    span=e.suburbs_ratio_max-e.suburbs_ratio_min
    a=span/(e.suburbs_ratio_at_low-e.suburbs_ratio_min)-1
    b=span/(e.suburbs_ratio_at_high-e.suburbs_ratio_min)-1
    logit=lambda o:math.log(o)-math.log1p(-o)
    curvature=math.log(b/a)/(logit(e.suburbs_ratio_occupancy_high)-logit(e.suburbs_ratio_occupancy_low))
    z=math.log(a)+curvature*(logit(occupancy)-logit(e.suburbs_ratio_occupancy_low))
    share=math.exp(-z)/(1+math.exp(-z)) if z>=0 else 1/(1+math.exp(z))
    return e.suburbs_ratio_min+span*share
