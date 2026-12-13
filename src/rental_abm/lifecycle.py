"""Household-head exit hazard from SSA 2023 period table, equal male/female weights."""
import hashlib
import math
import random

# Annual death probabilities for exact ages 18 through 119.
ANNUAL_HAZARD = (
    0.0006855, 0.0007740, 0.0008380, 0.0008955, 0.0009455, 0.0009925, 0.0010455, 0.0011020,
    0.0011630, 0.0012330, 0.0013080, 0.0013890, 0.0014815, 0.0015745, 0.0016630, 0.0017480,
    0.0018220, 0.0018930, 0.0019640, 0.0020555, 0.0021510, 0.0022600, 0.0023790, 0.0024975,
    0.0026320, 0.0027770, 0.0029260, 0.0030590, 0.0031895, 0.0033415, 0.0035360, 0.0037930,
    0.0040780, 0.0043920, 0.0047355, 0.0051255, 0.0055475, 0.0060115, 0.0065480, 0.0071515,
    0.0077645, 0.0084135, 0.0091300, 0.0098935, 0.0107080, 0.0115550, 0.0124150, 0.0133215,
    0.0142270, 0.0151970, 0.0162620, 0.0174735, 0.0188360, 0.0203840, 0.0221045, 0.0240715,
    0.0263020, 0.0288240, 0.0317340, 0.0354290, 0.0392980, 0.0436640, 0.0484080, 0.0538580,
    0.0598200, 0.0663410, 0.0737355, 0.0822160, 0.0919745, 0.1030340, 0.1156110, 0.1294940,
    0.1443170, 0.1603900, 0.1778565, 0.1969605, 0.2176505, 0.2395570, 0.2625205, 0.2861515,
    0.3081120, 0.3277635, 0.3481240, 0.3691465, 0.3907760, 0.4129520, 0.4356065, 0.4595145,
    0.4847450, 0.5113730, 0.5394755, 0.5688540, 0.5972970, 0.6271620, 0.6585200, 0.6914460,
    0.7260180, 0.7623190, 0.8004350, 0.8404570, 0.8824800, 0.9266040,
)


def initialize_lifecycle(tenant, economy, seed):
    tenant.age_advances = economy.tenant_aging_enabled or economy.lifecycle_enabled
    if not economy.lifecycle_enabled:
        tenant.retirement_month = tenant.demographic_exit_month = None
        tenant.retirement_ratio = 1.
        return
    age = tenant.age_at(tenant.arrival_month)
    if age is None or tenant.demographic_exit_month is not None:
        return
    # A new older draw already has an age-conditioned income.
    to_retirement = max(0, math.ceil((economy.retirement_age - age) * 12))
    tenant.retirement_month = tenant.arrival_month + to_retirement
    tenant.retirement_ratio = economy.retirement_income_ratio if to_retirement else 1.
    key = hashlib.sha256(f"lifespan:{seed}:{tenant.id}".encode()).digest()
    threshold = random.Random(key).expovariate(1.)
    offset = 0
    while age + offset / 12 < 120:
        attained = math.floor(age + offset / 12)
        monthly_hazard = -math.log1p(-ANNUAL_HAZARD[max(0, attained-18)]) / 12
        months = max(1, math.ceil(12 * (attained + 1 - age)) - offset)
        if threshold <= months * monthly_hazard:
            offset += max(1, math.ceil(threshold / monthly_hazard))
            break
        threshold -= months * monthly_hazard
        offset += months
    tenant.demographic_exit_month = tenant.arrival_month + max(1, offset)

