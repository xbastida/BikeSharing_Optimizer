# Radius Logic in the Station Optimizer

## Two independent radii

The optimizer uses two completely separate radii that serve different purposes:

| Radius | Parameter | Purpose |
|--------|-----------|---------|
| Exclusion radius | `R_REF`, `RADIUS_DECAY_EXPONENT` | Prevents stations from being placed too close to each other |
| Coverage radius | `COVERAGE_RADIUS` | Defines how far a person walks to reach a station |

---

## 1. Exclusion radius — keeping stations spread out

### Base radius at the reference scale

`R_REF` is the reference exclusion radius calibrated for `N_REF = 70` stations. At 70 stations, two candidates that are closer than `R_REF` to each other cannot both be selected.

Default: `R_REF = 170 m`

### Scaling with the number of stations N

When you simulate more stations, they naturally need to sit closer together — so the exclusion radius shrinks. The scaling formula is:

```
R_ref = R_REF × (N_REF / N) ^ RADIUS_DECAY_EXPONENT
```

The exponent controls how fast the radius shrinks:

| `RADIUS_DECAY_EXPONENT` | Meaning |
|------------------------|---------|
| `0.5` (square root) | "Constant area" — each station covers the same area regardless of N |
| `0.33` *(current)* | Slower decay — preserves more geographic spread as N grows |
| `0.25` | Even slower decay |
| `0.0` | Flat — exclusion radius never changes with N |

**Example at current settings (`R_REF=170`, `N_REF=70`, exponent=0.33):**

| N | R_ref |
|---|-------|
| 70 | 170 m |
| 90 | 158 m |
| 110 | 150 m |
| 120 | 147 m |
| 140 | 143 m |

The motivation for a sub-sqrt exponent: with more stations you want to explore more of the city geographically, not just pack stations into high-demand zones. A smaller exponent keeps the exclusion zone larger, forcing the optimizer to spread stations out even as N increases.

### Demand-adaptive per-station radius

Not all stations use the same exclusion radius. High-demand hexagons get a smaller radius (can be packed tighter); low-demand hexagons get a larger one (must stay isolated). The range is:

```
R_min = (2/3) × R_ref      ← minimum radius (highest demand hexagons)
R_max = 2 × R_ref          ← maximum radius (lowest demand hexagons)

radius[i] = R_max − (R_max − R_min) × demand_norm[i]
```

So `radius[i]` varies linearly between `R_min` and `R_max` based on normalized demand.

### Conflict criterion — strict (max of pair)

Two stations i and j conflict if their distance is less than the **larger** of their two radii:

```
conflict(i, j)  ←→  dist(i, j) < max(radius[i], radius[j])
```

This is a strict rule: the station with the larger exclusion zone wins. A low-demand station cannot be overridden by a high-demand neighbour wanting to get close. Both stations must agree on the gap.

---

## 2. Coverage radius — how far people walk

`COVERAGE_RADIUS = 200 m` defines when a building is considered "covered" by a station: a building is covered if at least one selected station hexagon lies within 200 m of the building's centroid.

This is a **fixed physical constant** — it represents a reasonable maximum walking distance to a bike station and has nothing to do with how many stations are placed. It does not scale with N.

When a coverage target is active (e.g. 85%), the ILP is forced to select stations such that at least 85% of the population inside the Accounted Area lives within 200 m of a station.

---

## Summary

```
Exclusion radius (per hexagon i):
  R_ref    = R_REF × (N_REF / N) ^ RADIUS_DECAY_EXPONENT   ← scales with N
  radius[i] = 2×R_ref − (2×R_ref − ⅔×R_ref) × demand_norm[i]  ← scales with demand

Conflict between i and j:
  dist(i,j) < max(radius[i], radius[j])  →  cannot both be selected

Coverage radius (fixed):
  COVERAGE_RADIUS = 200 m  ← independent of N
```
