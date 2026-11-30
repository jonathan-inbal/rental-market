def uniform_search(apartments, limit, rng, *, context=None):
    apartments = sorted(apartments, key=lambda a: a.id)
    if limit == "all" or limit >= len(apartments):
        return apartments
    indices = rng.choice(len(apartments), size=limit, replace=False)
    return sorted((apartments[int(i)] for i in indices), key=lambda a: a.id)
