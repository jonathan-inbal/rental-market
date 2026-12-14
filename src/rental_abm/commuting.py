"""Fixed workplace geography and income-dependent commute disutility."""
import hashlib
import math
import numpy as np


def seeded_rng(seed, label):
    digest = hashlib.sha256(f"commuting:{seed}:{label}".encode()).digest()
    return np.random.default_rng(int.from_bytes(digest[:16], "big"))


def initialize_commuting(city, economy, seed):
    if not economy.commuting_enabled:
        return
    ids = sorted(city.neighborhoods)
    if not city.commute_initialized:
        if economy.core_neighborhood_id is not None:
            if economy.core_neighborhood_id not in city.neighborhoods:
                raise ValueError("core_neighborhood_id must identify an existing neighborhood")
            core = economy.core_neighborhood_id
        else:
            spatial = [n for n in city.neighborhoods.values() if n.grid_x is not None and n.grid_y is not None]
            if spatial:
                cx = (min(n.grid_x for n in spatial)+max(n.grid_x for n in spatial))/2
                cy = (min(n.grid_y for n in spatial)+max(n.grid_y for n in spatial))/2
                core = min(spatial, key=lambda n:((n.grid_x-cx)**2+(n.grid_y-cy)**2,n.id)).id
            else:
                core = max(city.neighborhoods.values(),key=lambda n:(n.base_desirability or 0,n.reference_rent,n.id)).id
        city.core_neighborhood_id = core
        rng = seeded_rng(seed, "network")
        matrix = {nid:{} for nid in [*ids,"suburbs"]}
        spokes = {nid:float(rng.uniform(economy.core_commute_min,economy.core_commute_max))
                  for nid in ids if nid != core}
        for i, a in enumerate(ids):
            for b in ids[i:]:
                if a == b:
                    minutes = economy.same_neighborhood_commute
                elif core in (a,b):
                    minutes = spokes[b if a == core else a]
                else:
                    x,y = city.neighborhoods[a],city.neighborhoods[b]
                    adjacent = False
                    if x.grid_x is not None and y.grid_x is not None:
                        dx,dy = abs(x.grid_x-y.grid_x),abs(x.grid_y-y.grid_y)
                        adjacent = max(dx,dy)==1 if economy.commute_diagonal_adjacency else dx+dy==1
                    minutes = float(rng.uniform(economy.adjacent_commute_min,economy.adjacent_commute_max)) if adjacent else spokes[a]+spokes[b]
                matrix[a][b] = matrix[b][a] = minutes
        for nid in ids:
            matrix["suburbs"][nid] = matrix[nid]["suburbs"] = (
                economy.suburbs_core_commute if nid == core else economy.suburbs_peripheral_commute)
        matrix["suburbs"]["suburbs"] = economy.same_neighborhood_commute
        city.commute_times = matrix
        city.commute_initialized = True
    # Tenants and landlords are separate populations: 75% of each initial cohort
    # works in the core, with balanced counts across peripheral workplaces.
    for label, agents in (("tenants",city.tenants),("landlords",city.landlords)):
        people = [agents[key] for key in sorted(agents)]
        for person in people:
            if person.work_neighborhood_id is not None and person.work_neighborhood_id not in ids:
                raise ValueError(f"Unknown workplace for {person.id}")
        missing = [p for p in people if p.work_neighborhood_id is None]
        if not missing:
            continue
        core = city.core_neighborhood_id
        peripheral = [nid for nid in ids if nid != core]
        count = max(0,min(len(missing),math.floor(len(people)*economy.core_workplace_share+.5)
                         -sum(p.work_neighborhood_id==core for p in people))) if peripheral else len(missing)
        jobs = [core]*count
        jobs += [peripheral[k%len(peripheral)] for k in range(len(missing)-count)]
        rng = seeded_rng(seed,label)
        rng.shuffle(jobs)
        for person, workplace in zip(missing,jobs):person.work_neighborhood_id=workplace


def assign_entrant_workplace(city, tenant, economy, seed):
    if not economy.commuting_enabled or tenant.work_neighborhood_id is not None:
        return
    rng = seeded_rng(seed,f"entrant:{tenant.id}")
    peripheral = sorted(n for n in city.neighborhoods if n!=city.core_neighborhood_id)
    tenant.work_neighborhood_id = (city.core_neighborhood_id if not peripheral or rng.random()<economy.core_workplace_share
                                  else peripheral[int(rng.integers(len(peripheral)))])


def commute_minutes(city, tenant, apartment_id, month=None):
    if tenant.retirement_month is not None and (city.month if month is None else month) >= tenant.retirement_month:
        return 0.0
    if not city.commute_initialized or tenant.work_neighborhood_id is None:
        return 0.0
    home = city.apartments[apartment_id].neighborhood_id if apartment_id is not None else "suburbs"
    return city.commute_times[home][tenant.work_neighborhood_id]


def commute_weight(minutes, alpha, strength):
    scaled_time = strength * (minutes / 60)
    return (1 - alpha) * (1 - 1 / (1 + scaled_time))


def commute_disutility(minutes, alpha, income, reference, strength, sensitivity):
    """Disutility for one household across scalar or array-valued journey times."""
    return commute_weight(minutes, alpha, strength) * math.log1p(sensitivity * income / reference)


def commute_reference(city, economy):
    if economy.income_reference_mode == "current":
        return city.current_mean_income
    return getattr(city, "utility_income_reference", None) or city.current_mean_income


def commute_penalty(city, tenant, apartment_id, total_monthly_income, economy, month=None):
    """Finite nonmonetary disutility; it never changes the rent budget.

    The bounded time weight and consumption-utility coefficient keep the penalty's
    income derivative below the consumption gain from additional compensation.
    """
    if not economy.commuting_enabled:
        return 0.0
    minutes = commute_minutes(city,tenant,apartment_id,month)
    income = max(0.0,total_monthly_income)
    reference = commute_reference(city, economy)
    if reference is None or reference <= 0:
        reference = income if income > 0 else 1.0
    return commute_disutility(minutes, tenant.alpha, income, reference, economy.commute_utility_strength,
                              economy.commute_income_sensitivity)
